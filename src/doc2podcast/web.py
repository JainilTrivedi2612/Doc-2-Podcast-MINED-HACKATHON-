"""Authenticated single-workspace job API and the bundled React application."""

from __future__ import annotations

import hmac
import importlib.util
import re
import secrets
import shutil
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from filelock import FileLock, Timeout
from pydantic import Field, SecretStr, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.formparsers import MultiPartException
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from doc2podcast import __version__
from doc2podcast.audio import audio_identity, validate_audio
from doc2podcast.audio_config import GTTS_ACCENTS, AudioConfig, audio_plan
from doc2podcast.config import Settings
from doc2podcast.errors import ConfigurationError, InputError, PipelineError
from doc2podcast.extraction import extract_pdf
from doc2podcast.jobs import ACTIVE, JobService, JobStore
from doc2podcast.media import MediaTools
from doc2podcast.models import Contract, EpisodeConfig, Transcript
from doc2podcast.storage import RunStore
from doc2podcast.web_settings import WebSettings


class Login(Contract):
    token: SecretStr = Field(min_length=1, max_length=512)


class AudioRequest(Contract):
    provider: Literal["gtts", "elevenlabs"]
    voices: dict[str, str] = Field(min_length=2, max_length=5)
    model: str | None = None
    pause_ms: int = Field(default=300, ge=0, le=2000)
    reviewed: Literal[True]


class BodyLimitMiddleware:
    """Bound streamed multipart bodies before Starlette can spool unlimited data."""

    def __init__(self, app, limit: int):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        multipart = b"multipart/form-data" in headers.get(b"content-type", b"")
        limit = self.limit if multipart else 65536
        try:
            declared = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared = limit + 1
        if declared > limit or headers.get(b"content-encoding", b"identity") != b"identity":
            return await JSONResponse({"detail": "Request exceeds the upload limit."}, 413)(
                scope, receive, send
            )
        count, overflow = 0, False

        async def bounded_receive():
            nonlocal count, overflow
            message = await receive()
            count += len(message.get("body", b""))
            if count > limit:
                overflow = True
                if multipart:
                    # The multipart parser closes its temporary uploads on this exception.
                    raise MultiPartException("Request exceeds the upload limit.")
                raise HTTPException(413, "Request exceeds the upload limit.")
            return message

        async def bounded_send(message):
            if overflow and message["type"] == "http.response.start":
                message["status"] = 413
            await send(message)

        await self.app(scope, bounded_receive, bounded_send)


class AccessMiddleware:
    """Authenticate before request-body parsing or upload spooling."""

    def __init__(self, app, token: str, local_access: bool):
        self.app, self.token, self.local_access = app, token, local_access

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] == "http"
            and scope["path"].startswith("/api/")
            and scope["path"] not in {"/api/health", "/api/session"}
        ):
            headers = dict(scope.get("headers", []))
            bearer = headers.get(b"authorization", b"").decode("latin-1")
            allowed = (
                self.local_access
                or scope.get("session", {}).get("authenticated") is True
                or (
                    bool(self.token)
                    and bearer.startswith("Bearer ")
                    and hmac.compare_digest(bearer[7:], self.token)
                )
            )
            if not allowed:
                return await JSONResponse({"detail": "Enter your workspace access key."}, 401)(
                    scope, receive, send
                )
        await self.app(scope, receive, send)


def create_app(
    settings: Settings | None = None,
    web_settings: WebSettings | None = None,
    local_access: bool = False,
    start_workers: bool = True,
    transcript_factory=None,
    speech_factory=None,
) -> FastAPI:
    settings, web_settings = settings or Settings.load(), web_settings or WebSettings.load()
    token = web_settings.api_token.get_secret_value()
    if not local_access and len(token) < 24:
        raise ConfigurationError(
            "Set DOC2PODCAST_WEB_TOKEN to at least 24 random characters for network access."
        )
    store = JobStore(web_settings)
    service = JobService(store, settings, transcript_factory, speech_factory)
    server_lock = FileLock(store.root / ".server.lock", timeout=0)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            server_lock.acquire()
        except Timeout:
            raise ConfigurationError(
                "One web server may own a data directory. Use one Uvicorn worker."
            ) from None
        try:
            if start_workers:
                service.start()
            yield
        finally:
            await run_in_threadpool(service.close)
            server_lock.release()

    app = FastAPI(
        title="Doc to Podcast",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.store, app.state.service = store, service
    app.add_middleware(BodyLimitMiddleware, limit=web_settings.max_upload_bytes + 512 * 1024)
    app.add_middleware(AccessMiddleware, token=token, local_access=local_access)
    if local_access:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])
    app.add_middleware(
        SessionMiddleware,
        secret_key=token or secrets.token_urlsafe(32),
        session_cookie="podcast_session",
        max_age=8 * 60 * 60,
        same_site="strict",
        https_only=web_settings.secure_cookies and not local_access,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if origin and urlsplit(origin).netloc != request.headers.get("host"):
                return JSONResponse({"detail": "Cross-origin requests are not allowed."}, 403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; media-src 'self' blob:; object-src 'none'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable"
            if request.url.path.startswith("/assets/")
            else "no-store"
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        # Never echo login tokens or raw uploaded values in validation diagnostics.
        return JSONResponse(
            {
                "detail": [
                    {"loc": item["loc"], "msg": item["msg"], "type": item["type"]}
                    for item in error.errors()
                ]
            },
            422,
        )

    @app.exception_handler(PipelineError)
    async def pipeline_error(request: Request, error: PipelineError):
        return JSONResponse({"detail": str(error)}, 400)

    def authenticated(request: Request) -> bool:
        bearer = request.headers.get("authorization", "")
        return (
            local_access
            or request.session.get("authenticated") is True
            or (
                bool(token)
                and bearer.startswith("Bearer ")
                and hmac.compare_digest(bearer[7:], token)
            )
        )

    def require_auth(request: Request) -> None:
        if not authenticated(request):
            raise HTTPException(401, "Enter your workspace access key.")

    def get_job(job_id: str) -> dict:
        try:
            return store.get(job_id)
        except InputError:
            raise HTTPException(404, "Episode not found.") from None

    def submit(job_id: str) -> None:
        if start_workers:
            service.submit(job_id)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": __version__}

    @app.get("/api/session")
    def session(request: Request):
        return {
            "authenticated": authenticated(request),
            "authentication_required": not local_access,
        }

    attempts: dict[str, deque] = defaultdict(deque)

    @app.post("/api/session")
    async def login(request: Request, body: Login):
        identity = request.client.host if request.client else "unknown"
        cutoff = time.monotonic() - 300
        queue = attempts[identity]
        while queue and queue[0] < cutoff:
            queue.popleft()
        if len(queue) >= 10:
            raise HTTPException(
                429,
                "Too many access attempts. Try again in five minutes.",
                headers={"Retry-After": "300"},
            )
        if not token or not hmac.compare_digest(body.token.get_secret_value(), token):
            queue.append(time.monotonic())
            if len(attempts) > 4096:
                attempts.clear()
            raise HTTPException(401, "The workspace access key is incorrect.")
        attempts.pop(identity, None)
        request.session.clear()
        request.session["authenticated"] = True
        return {"authenticated": True}

    @app.delete("/api/session")
    def logout(request: Request):
        request.session.clear()
        return {"authenticated": False}

    api = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])

    @api.get("/capabilities")
    def capabilities():
        audio_ready = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
        try:
            gtts_ready = importlib.util.find_spec("gtts") is not None
        except (ImportError, ValueError):
            gtts_ready = False
        schema = EpisodeConfig.model_json_schema()["properties"]
        return {
            "generation_ready": bool(
                settings.api_key.get_secret_value()
                and settings.model
                and settings.review_model
                and settings.model != settings.review_model
            ),
            "gtts_ready": audio_ready and gtts_ready,
            "elevenlabs_ready": audio_ready
            and bool(settings.elevenlabs_api_key.get_secret_value()),
            "max_upload_bytes": web_settings.max_upload_bytes,
            "defaults": EpisodeConfig().model_dump(),
            "tones": schema["tone"]["enum"],
            "audiences": schema["audience"]["enum"],
            "styles": schema["style"]["enum"],
            "gtts_accents": GTTS_ACCENTS,
        }

    @api.get("/jobs")
    def jobs(limit: int = 50, offset: int = 0):
        if not 1 <= limit <= 100 or offset < 0:
            raise HTTPException(422, "Invalid pagination.")
        return store.list(limit, offset)

    @api.post("/jobs", status_code=202)
    async def create_job(
        file: Annotated[UploadFile, File()],
        config: Annotated[str, Form(max_length=16384)] = "{}",
    ):
        settings.require_generation()
        if not settings.review_model or settings.review_model == settings.model:
            raise ConfigurationError("Configure a different Groq reviewer model before generation.")
        try:
            episode = EpisodeConfig.model_validate_json(config)
        except ValidationError:
            raise HTTPException(422, "Episode settings are invalid.") from None
        filename = re.sub(r"[\x00-\x1f\x7f]", "", Path(file.filename or "paper.pdf").name)[:160]
        if not filename.lower().endswith(".pdf"):
            raise HTTPException(422, "Upload a PDF research paper.")
        job = store.create(filename, episode)
        directory = store.directory(job["id"])
        try:
            directory.mkdir(mode=0o700)
            size = 0
            with (directory / "source.pdf").open("xb") as output:
                while block := await file.read(64 * 1024):
                    size += len(block)
                    if size > web_settings.max_upload_bytes:
                        raise HTTPException(413, "The PDF exceeds the 20 MiB limit.")
                    output.write(block)
            await run_in_threadpool(extract_pdf, directory / "source.pdf")
            store.enqueue(job["id"], "transcript")
            submit(job["id"])
            return store.get(job["id"])
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            store.delete(job["id"])
            raise
        finally:
            await file.close()

    @api.get("/jobs/{job_id}")
    def job(job_id: str):
        return get_job(job_id)

    @api.get("/jobs/{job_id}/transcript")
    def transcript(job_id: str):
        get_job(job_id)
        result = RunStore(store.directory(job_id) / "transcript").read(
            "transcript.json", Transcript
        )
        if result is None:
            raise HTTPException(409, "The transcript is not ready yet.")
        return result.model_dump(mode="json") | {
            "word_count": result.word_count,
            "estimated_minutes": result.estimated_minutes,
        }

    @api.post("/jobs/{job_id}/audio", status_code=202)
    def create_audio(job_id: str, body: AudioRequest):
        current = get_job(job_id)
        if current["state"] in ACTIVE:
            raise HTTPException(409, "Generation is already in progress.")
        result = RunStore(store.directory(job_id) / "transcript").read(
            "transcript.json", Transcript
        )
        if result is None:
            raise HTTPException(409, "Generate and review a transcript first.")
        try:
            config = AudioConfig.model_validate(body.model_dump(exclude={"reviewed"}))
        except ValidationError:
            raise HTTPException(422, "Voice settings are invalid.") from None
        plan = audio_plan(result, config)
        if not plan["voice_ids_configured"]:
            raise HTTPException(422, "Assign actual ElevenLabs voice IDs to every speaker.")
        if config.provider == "elevenlabs" and not settings.elevenlabs_api_key.get_secret_value():
            raise HTTPException(409, "ElevenLabs is not connected on this server.")
        # Preflight before queuing remote synthesis or consuming provider quota.
        MediaTools().preflight()
        fingerprint = audio_identity(result, config)
        audio_dir = store.directory(job_id) / "audio"
        previous = RunStore(audio_dir).manifest()
        if previous and previous.get("fingerprint") != fingerprint:
            raise HTTPException(
                409,
                "This episode already has different audio settings. "
                "Create a new episode to change voices.",
            )
        try:
            store.enqueue(job_id, "audio", config, fingerprint)
        except InputError as error:
            raise HTTPException(409, str(error)) from None
        submit(job_id)
        return store.get(job_id)

    @api.post("/jobs/{job_id}/retry", status_code=202)
    def retry(job_id: str):
        current = get_job(job_id)
        if current["state"] not in {"failed", "cancelled"}:
            raise HTTPException(409, "Only stopped episodes can be resumed.")
        store.enqueue(job_id, current["task"])
        submit(job_id)
        return store.get(job_id)

    @api.post("/jobs/{job_id}/cancel", status_code=202)
    def cancel(job_id: str):
        get_job(job_id)
        try:
            store.cancel(job_id)
        except InputError as error:
            raise HTTPException(409, str(error)) from None
        return store.get(job_id)

    @api.delete("/jobs/{job_id}")
    def delete(job_id: str):
        get_job(job_id)
        try:
            store.begin_delete(job_id)
        except InputError as error:
            raise HTTPException(409, str(error)) from None
        try:
            shutil.rmtree(store.directory(job_id))
            store.delete(job_id)
        except OSError:
            store.update(
                job_id, state="failed", error="Could not delete all episode files. Retry deletion."
            )
            raise HTTPException(500, "Could not delete episode files.") from None
        return {"deleted": True}

    @api.get("/jobs/{job_id}/artifacts/{artifact}")
    def artifact(
        job_id: str,
        artifact: Literal[
            "audio", "captions", "timeline", "transcript", "transcript_json", "source"
        ],
    ):
        current = get_job(job_id)
        directory = store.directory(job_id)
        mapping = {
            "audio": ("audio/episode.mp3", "audio/mpeg", "episode.mp3"),
            "captions": ("audio/episode.vtt", "text/vtt", "episode.vtt"),
            "timeline": ("audio/episode.json", "application/json", "episode.json"),
            "transcript": ("transcript/transcript.md", "text/markdown", "transcript.md"),
            "transcript_json": (
                "transcript/transcript.json",
                "application/json",
                "transcript.json",
            ),
            "source": ("source.pdf", "application/pdf", current["filename"]),
        }
        if artifact in {"audio", "captions", "timeline"}:
            if not current["audio_stats"]:
                raise HTTPException(409, "Podcast audio is not ready yet.")
            # Hashes bind delivered files to the reviewed episode; no provider request.
            validate_audio(directory / "audio")
        relative, content_type, name = mapping[artifact]
        path = directory / relative
        if not path.is_file() or path.is_symlink():
            raise HTTPException(404, "Artifact not found.")
        return FileResponse(
            path,
            media_type=content_type,
            filename=name,
            content_disposition_type="inline" if artifact == "audio" else "attachment",
        )

    app.include_router(api)
    static = Path(__file__).parent / "static"
    if (static / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

    @app.get("/")
    def index():
        if not (static / "index.html").is_file():
            raise HTTPException(
                503, "Build the frontend with npm ci and npm run build in frontend/."
            )
        return FileResponse(static / "index.html", media_type="text/html")

    return app
