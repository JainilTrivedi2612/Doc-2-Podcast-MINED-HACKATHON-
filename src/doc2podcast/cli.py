"""Thin CLI adapter over the reusable pipeline; no Colab dependency."""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from doc2podcast import __version__
from doc2podcast.audio import AudioPipeline, validate_audio
from doc2podcast.audio_config import AudioConfig, audio_plan, config_template
from doc2podcast.config import Settings
from doc2podcast.errors import ConfigurationError, InputError, PipelineError
from doc2podcast.extraction import extract_pdf
from doc2podcast.models import EpisodeConfig, Transcript
from doc2podcast.pipeline import Pipeline
from doc2podcast.providers import GroqProvider
from doc2podcast.speech import speech_provider
from doc2podcast.storage import RunStore


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Research PDFs to source-linked podcasts.")
    root.add_argument("--version", action="version", version=__version__)
    root.add_argument(
        "--env-file", type=Path, help="Explicit dotenv file; process env takes precedence."
    )
    commands = root.add_subparsers(dest="command", required=True)
    extract = commands.add_parser(
        "extract", help="Extract a PDF without an API key or network call."
    )
    extract.add_argument("paper", type=Path)
    extract.add_argument("--output", type=Path, required=True)
    generate = commands.add_parser(
        "generate", help="Generate and checkpoint a transcript using Groq."
    )
    generate.add_argument("paper", type=Path)
    generate.add_argument("--config", type=Path)
    generate.add_argument("--host")
    generate.add_argument("--guest", action="append", help="Repeat for multiple guests.")
    length = generate.add_mutually_exclusive_group()
    length.add_argument("--words", type=int)
    length.add_argument(
        "--minutes", type=float, help="Speaking-time target; converted using config WPM."
    )
    generate.add_argument("--run-dir", type=Path)
    generate.add_argument("--resume", action="store_true")
    generate.add_argument("--cache-dir", type=Path, default=Path("runs/request-cache"))
    generate.add_argument("--no-cache", action="store_true")
    generate.add_argument(
        "--audio-config", type=Path, help="Also synthesize and assemble podcast audio."
    )
    commands.add_parser("models", help="List models visible to your Groq account.")
    config = commands.add_parser("init-config", help="Write an editable episode configuration.")
    config.add_argument("--output", type=Path, required=True)
    inspect = commands.add_parser("inspect", help="Read run state without provider credentials.")
    inspect.add_argument("run_dir", type=Path)
    validate = commands.add_parser(
        "validate", help="Validate an exported transcript and its source links."
    )
    validate.add_argument("transcript", type=Path)
    audio_config = commands.add_parser(
        "init-audio-config", help="Write speech settings without TTS calls."
    )
    audio_config.add_argument("--transcript", type=Path, required=True)
    audio_config.add_argument("--provider", choices=["gtts", "elevenlabs"], required=True)
    audio_config.add_argument("--output", type=Path, required=True)
    plan = commands.add_parser(
        "audio-plan", help="Validate voices and grounding without generating speech."
    )
    plan.add_argument("transcript", type=Path)
    plan.add_argument("--config", type=Path, required=True)
    audio = commands.add_parser(
        "audio", help="Synthesize speaker turns and assemble an MP3 episode."
    )
    audio.add_argument("transcript", type=Path)
    audio.add_argument("--config", type=Path, required=True)
    audio.add_argument("--run-dir", type=Path)
    audio.add_argument("--resume", action="store_true")
    audio_validate = commands.add_parser(
        "validate-audio", help="Verify an episode and its source-bound timeline."
    )
    audio_validate.add_argument("run_dir", type=Path)
    commands.add_parser(
        "doctor", help="Check local dependencies and configuration without provider calls."
    )
    serve = commands.add_parser(
        "serve", help="Start the web application and persistent job worker."
    )
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--data-dir", type=Path)
    return root


def _read_json(path: Path) -> dict:
    try:
        if path.stat().st_size > 10 * 1024 * 1024:
            raise InputError("JSON input exceeds 10 MiB.")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (OSError, ValueError):
        raise InputError("Cannot read a valid JSON object from the supplied path.") from None


def execute(args: argparse.Namespace) -> None:
    if args.command == "init-config":
        if args.output.exists():
            raise InputError("Configuration output already exists; choose a new path.")
        RunStore(args.output.parent).write(args.output.name, EpisodeConfig())
        print(f"Configuration written to {args.output}")
    elif args.command == "extract":
        if args.paper.resolve() == args.output.resolve():
            raise InputError("Extraction output must not overwrite the input PDF.")
        paper = extract_pdf(args.paper)
        RunStore(args.output.parent).write(args.output.name, paper)
        print(f"Extracted {len(paper.chunks)} chunks from {paper.page_count} pages: {args.output}")
    elif args.command == "inspect":
        data = RunStore(args.run_dir).manifest()
        if data is None:
            raise InputError("Run manifest not found.")
        print(json.dumps(data, indent=2))
    elif args.command == "validate":
        transcript = Transcript.model_validate(_read_json(args.transcript))
        print(
            f"Valid transcript: {transcript.word_count} words, "
            f"{len(transcript.speakers)} speakers, "
            f"{transcript.estimated_minutes} estimated minutes."
        )
    elif args.command == "models":
        with GroqProvider(Settings.load(args.env_file)) as provider:
            print("\n".join(provider.list_models()))
    elif args.command == "init-audio-config":
        if args.output.exists() or args.output.resolve() == args.transcript.resolve():
            raise InputError("Audio configuration output must be a new file.")
        transcript = Transcript.model_validate(_read_json(args.transcript))
        config = config_template(transcript, args.provider)
        RunStore(args.output.parent).write(args.output.name, config)
        print(f"Audio configuration written to {args.output}; no speech service was called.")
    elif args.command == "audio-plan":
        transcript = Transcript.model_validate(_read_json(args.transcript))
        config = AudioConfig.model_validate(_read_json(args.config))
        print(json.dumps(audio_plan(transcript, config), indent=2))
    elif args.command == "validate-audio":
        episode = validate_audio(args.run_dir)
        print(
            f"Valid podcast: {episode.duration_seconds:.2f} seconds, "
            f"{len(episode.cues)} speaker turns."
        )
    elif args.command == "audio":
        if args.resume and args.run_dir is None:
            raise InputError("--resume requires the original audio --run-dir.")
        transcript = Transcript.model_validate(_read_json(args.transcript))
        config = AudioConfig.model_validate(_read_json(args.config))
        directory = args.run_dir or args.transcript.parent / "audio"
        _synthesize(transcript, config, directory, args.env_file, args.resume)
    elif args.command == "doctor":
        settings = Settings.load(args.env_file)
        report = {
            "ffmpeg": bool(shutil.which("ffmpeg")),
            "ffprobe": bool(shutil.which("ffprobe")),
            "gtts": importlib.util.find_spec("gtts") is not None,
            "web": importlib.util.find_spec("fastapi") is not None,
            "groq_configured": bool(
                settings.api_key.get_secret_value()
                and settings.model
                and settings.review_model
                and settings.model != settings.review_model
            ),
            "elevenlabs_configured": bool(settings.elevenlabs_api_key.get_secret_value()),
            "frontend_built": (Path(__file__).parent / "static" / "index.html").is_file(),
        }
        print(json.dumps(report, indent=2))
    elif args.command == "serve":
        try:
            import uvicorn

            from doc2podcast.web import create_app
            from doc2podcast.web_settings import WebSettings
        except ImportError:
            raise ConfigurationError(
                "Install the web application with 'uv sync --extra web --extra audio'."
            ) from None
        if not 1 <= args.port <= 65535:
            raise InputError("Port must be between 1 and 65535.")
        web_settings = WebSettings.load(args.env_file)
        if args.data_dir:
            web_settings.data_dir = args.data_dir
        local = args.host in {"127.0.0.1", "localhost", "::1"}
        app = create_app(Settings.load(args.env_file), web_settings, local_access=local)
        uvicorn.run(app, host=args.host, port=args.port, workers=1)
    elif args.command == "generate":
        if args.resume and args.run_dir is None:
            raise InputError("--resume requires the original --run-dir.")
        config = EpisodeConfig.model_validate(_read_json(args.config) if args.config else {})
        values = config.model_dump()
        if args.host is not None:
            values["host"] = args.host
        if args.guest is not None:
            values["guests"] = args.guest
        if args.words is not None:
            values["target_words"] = args.words
        if args.minutes is not None:
            try:
                values["target_words"] = round(args.minutes * config.words_per_minute)
            except (ValueError, OverflowError):
                raise InputError("--minutes must be a finite positive number.") from None
        config = EpisodeConfig.model_validate(values)
        settings = Settings.load(args.env_file)
        settings.require_generation()
        if (
            not settings.review_model.strip()
            or settings.review_model.strip() == settings.model.strip()
        ):
            raise ConfigurationError("Set GROQ_REVIEW_MODEL to a different available text model.")
        directory = args.run_dir or Path("runs") / (
            datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8]
        )
        with (
            GroqProvider(settings) as provider,
            GroqProvider(settings.for_review()) as reviewer,
        ):
            transcript = Pipeline(
                provider,
                progress=lambda s: print(f"Stage: {s}", file=sys.stderr),
                reviewer=reviewer,
                cache_directory=None if args.no_cache else args.cache_dir,
            ).run(args.paper, config, directory, args.resume)
        print(f"Transcript: {directory / 'transcript.json'}")
        print(f"Readable export: {directory / 'transcript.md'}")
        print("Review source evidence and factual accuracy before publication.")
        print(
            f"{transcript.word_count} spoken words; "
            f"{transcript.estimated_minutes} estimated minutes."
        )
        if args.audio_config:
            audio_config = AudioConfig.model_validate(_read_json(args.audio_config))
            audio_dir = directory / "audio"
            _synthesize(
                transcript,
                audio_config,
                audio_dir,
                args.env_file,
                args.resume and (audio_dir / "manifest.json").exists(),
            )


def _synthesize(
    transcript: Transcript,
    config: AudioConfig,
    directory: Path,
    env_file: Path | None,
    resume: bool,
) -> None:
    settings = Settings.load(env_file)
    episode = AudioPipeline(
        lambda: speech_provider(config, settings),
        progress=lambda stage: print(stage, file=sys.stderr),
    ).run(transcript, config, directory, resume)
    print(f"Podcast: {directory / episode.audio_file}")
    print(f"Captions: {directory / episode.captions_file}")
    print(f"{episode.duration_seconds:.2f} seconds of assembled audio.")


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        execute(args)
        return 0
    except ValidationError as error:
        details = "; ".join(
            ".".join(map(str, item["loc"])) + ": " + item["msg"]
            for item in error.errors(include_input=False, include_url=False)
        )
        print(f"Invalid input: {details}", file=sys.stderr)
        return 2
    except PipelineError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted; checkpoints were retained. Re-run with --resume.", file=sys.stderr)
        return 130
    except OSError:
        print(
            "File operation failed. Check paths, permissions and available disk space.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
