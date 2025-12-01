"""Durable SQLite job queue and a bounded background worker for a single workspace."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from doc2podcast.audio import AudioPipeline, audio_identity
from doc2podcast.audio_config import AudioConfig
from doc2podcast.config import Settings
from doc2podcast.errors import CancelledError, InputError, PipelineError
from doc2podcast.media import MediaTools
from doc2podcast.models import EpisodeConfig, Transcript
from doc2podcast.pipeline import Pipeline
from doc2podcast.providers import GroqProvider
from doc2podcast.speech import speech_provider
from doc2podcast.storage import RunStore
from doc2podcast.web_settings import WebSettings

ACTIVE = {"uploading", "queued", "generating_transcript", "generating_audio"}


def now() -> str:
    return datetime.now(UTC).isoformat()


class JobStore:
    def __init__(self, settings: WebSettings):
        self.settings = settings
        self.root = settings.data_dir.resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.database = self.root / "jobs.sqlite3"
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                state TEXT NOT NULL, stage TEXT NOT NULL, task TEXT NOT NULL,
                title TEXT NOT NULL, filename TEXT NOT NULL, config TEXT NOT NULL,
                audio_config TEXT, review_digest TEXT, transcript_stats TEXT, audio_stats TEXT,
                error TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0
            )""")
        os.chmod(self.database, 0o600)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def directory(self, job_id: str) -> Path:
        if len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
            raise InputError("Job not found.")
        path = self.root / job_id
        if path.is_symlink():
            raise InputError("Invalid job directory.")
        return path

    def _capacity(self, db: sqlite3.Connection) -> None:
        count = db.execute(
            "SELECT count(*) FROM jobs WHERE state IN "
            "('uploading','queued','generating_transcript','generating_audio')"
        ).fetchone()[0]
        if count >= self.settings.max_queue:
            raise InputError("The generation queue is full. Wait for an episode to finish.")

    def create(self, filename: str, config: EpisodeConfig) -> dict:
        job_id, timestamp = uuid4().hex, now()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._capacity(db)
            if db.execute("SELECT count(*) FROM jobs").fetchone()[0] >= self.settings.max_jobs:
                raise InputError("Episode storage is full. Delete an old episode first.")
            db.execute(
                """INSERT INTO jobs
                (id,created_at,updated_at,state,stage,task,title,filename,config)
                VALUES (?,?,?,'uploading','Reading paper','transcript',?,?,?)""",
                (job_id, timestamp, timestamp, config.title, filename, config.model_dump_json()),
            )
        return self.get(job_id)

    def get(self, job_id: str) -> dict:
        self.directory(job_id)
        with self.connection() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise InputError("Job not found.")
        result = dict(row)
        for key in ("config", "audio_config", "transcript_stats", "audio_stats"):
            result[key] = json.loads(result[key]) if result[key] else None
        result["cancel_requested"] = bool(result["cancel_requested"])
        result.pop("review_digest", None)
        return result

    def review_digest(self, job_id: str) -> str | None:
        with self.connection() as db:
            row = db.execute("SELECT review_digest FROM jobs WHERE id=?", (job_id,)).fetchone()
        return row[0] if row else None

    def list(self, limit: int = 50, offset: int = 0) -> dict:
        with self.connection() as db:
            ids = db.execute(
                "SELECT id FROM jobs ORDER BY created_at DESC LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
            total = db.execute("SELECT count(*) FROM jobs").fetchone()[0]
        return {"items": [self.get(row[0]) for row in ids], "total": total}

    def update(self, job_id: str, **values) -> None:
        allowed = {"state", "stage", "error", "cancel_requested", "transcript_stats", "audio_stats"}
        if not values or not values.keys() <= allowed:
            raise ValueError("Invalid job update.")
        values["updated_at"] = now()
        with self.connection() as db:
            db.execute(
                "UPDATE jobs SET " + ",".join(key + "=?" for key in values) + " WHERE id=?",
                [*values.values(), job_id],
            )

    def enqueue(
        self,
        job_id: str,
        task: str,
        config: AudioConfig | None = None,
        review_digest: str | None = None,
    ) -> None:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise InputError("Job not found.")
            if row[0] not in {"uploading", "ready", "completed", "failed", "cancelled"}:
                raise InputError("This episode already has an active operation.")
            if row[0] != "uploading":
                self._capacity(db)
            db.execute(
                """UPDATE jobs SET state='queued',stage='Waiting in queue', task=?,
                cancel_requested=0,error=NULL,updated_at=?,
                audio_config=COALESCE(?,audio_config),review_digest=COALESCE(?,review_digest)
                WHERE id=?""",
                (task, now(), config.model_dump_json() if config else None, review_digest, job_id),
            )

    def claim(self, job_id: str) -> dict | None:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT task FROM jobs WHERE id=? AND state='queued' AND cancel_requested=0",
                (job_id,),
            ).fetchone()
            if not row:
                return None
            state = "generating_audio" if row[0] == "audio" else "generating_transcript"
            db.execute(
                "UPDATE jobs SET state=?,stage='Starting generation',updated_at=? WHERE id=?",
                (state, now(), job_id),
            )
        return self.get(job_id)

    def recover(self) -> list[str]:
        with self.connection() as db:
            db.execute(
                "UPDATE jobs SET state='failed',error='Upload was interrupted',updated_at=? "
                "WHERE state='uploading'",
                (now(),),
            )
            db.execute(
                "UPDATE jobs SET state='queued',stage='Resuming saved checkpoints',updated_at=? "
                "WHERE state IN ('generating_transcript','generating_audio')",
                (now(),),
            )
            db.execute(
                "UPDATE jobs SET state='cancelled' WHERE state='queued' AND cancel_requested=1"
            )
            rows = db.execute(
                "SELECT id FROM jobs WHERE state='queued' ORDER BY created_at"
            ).fetchall()
        return [row[0] for row in rows]

    def cancel(self, job_id: str) -> None:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row or row[0] not in ACTIVE - {"uploading"}:
                raise InputError("This episode has no operation to cancel.")
            state = "cancelled" if row[0] == "queued" else row[0]
            db.execute(
                "UPDATE jobs SET state=?,cancel_requested=1,stage='Cancellation requested',"
                "updated_at=? WHERE id=?",
                (state, now(), job_id),
            )

    def begin_delete(self, job_id: str) -> None:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row or row[0] in ACTIVE:
                raise InputError("Cancel generation before deleting this episode.")
            db.execute("UPDATE jobs SET state='deleting' WHERE id=?", (job_id,))

    def delete(self, job_id: str) -> None:
        with self.connection() as db:
            db.execute("DELETE FROM jobs WHERE id=?", (job_id,))


class JobService:
    def __init__(
        self,
        store: JobStore,
        settings: Settings,
        transcript_factory: Callable | None = None,
        speech_factory: Callable | None = None,
    ):
        self.store, self.settings = store, settings
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="podcast")
        self.stopping = threading.Event()
        self.transcript_factory = transcript_factory
        self.speech_factory = speech_factory

    def start(self) -> None:
        for job_id in self.store.recover():
            self.submit(job_id)

    def submit(self, job_id: str) -> None:
        self.pool.submit(self._run, job_id)

    def close(self) -> None:
        self.stopping.set()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def _run(self, job_id: str) -> None:
        job = self.store.claim(job_id)
        if not job:
            return
        directory = self.store.directory(job_id)

        def check() -> None:
            if self.stopping.is_set() or self.store.get(job_id)["cancel_requested"]:
                raise CancelledError("Generation cancelled at a safe checkpoint.")

        def progress(stage: str) -> None:
            check()
            self.store.update(job_id, stage=stage[:160])

        try:
            check()
            if job["task"] == "transcript":
                config = EpisodeConfig.model_validate(job["config"])
                run = directory / "transcript"
                if self.transcript_factory:
                    transcript = self.transcript_factory(
                        directory / "source.pdf", config, run, progress, check
                    )
                else:
                    self.settings.require_generation()
                    if (
                        not self.settings.review_model
                        or self.settings.model == self.settings.review_model
                    ):
                        raise InputError(
                            "Configure a different Groq reviewer model before generation."
                        )
                    with (
                        GroqProvider(self.settings, cancel_check=check) as provider,
                        GroqProvider(self.settings.for_review(), cancel_check=check) as reviewer,
                    ):
                        transcript = Pipeline(
                            provider,
                            reviewer=reviewer,
                            progress=progress,
                            cache_directory=directory / "request-cache",
                            cancel_check=check,
                        ).run(
                            directory / "source.pdf", config, run, (run / "manifest.json").exists()
                        )
                check()
                self.store.update(
                    job_id,
                    state="ready",
                    stage="Transcript ready for review",
                    transcript_stats=json.dumps(
                        {
                            "words": transcript.word_count,
                            "speakers": len(transcript.speakers),
                            "estimated_minutes": transcript.estimated_minutes,
                            "pages": transcript.paper.page_count,
                        }
                    ),
                )
            else:
                transcript = RunStore(directory / "transcript").read("transcript.json", Transcript)
                if transcript is None:
                    raise InputError("Generate a transcript before creating audio.")
                config = AudioConfig.model_validate(job["audio_config"])
                if audio_identity(transcript, config) != self.store.review_digest(job_id):
                    raise InputError(
                        "Transcript changed after review. Review it again before audio."
                    )
                run = directory / "audio"

                def factory():
                    return (
                        self.speech_factory(config)
                        if self.speech_factory
                        else speech_provider(config, self.settings, check)
                    )

                episode = AudioPipeline(
                    factory, media=MediaTools(check), progress=progress, cancel_check=check
                ).run(transcript, config, run, (run / "manifest.json").exists())
                check()
                self.store.update(
                    job_id,
                    state="completed",
                    stage="Podcast ready",
                    audio_stats=json.dumps(
                        {
                            "duration_seconds": episode.duration_seconds,
                            "bytes": episode.bytes,
                            "provider": episode.provider,
                            "turns": len(episode.cues),
                        }
                    ),
                )
        except CancelledError:
            self.store.update(
                job_id,
                state="queued" if self.stopping.is_set() else "cancelled",
                stage="Saved for resume" if self.stopping.is_set() else "Cancelled",
            )
        except Exception as error:
            self.store.update(
                job_id,
                state="failed",
                stage="Generation stopped",
                error=str(error)
                if isinstance(error, PipelineError)
                else "Generation failed. Check server configuration and retry.",
            )
