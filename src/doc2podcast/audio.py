"""Resumable per-speaker synthesis, streamed assembly and atomic episode exports."""

from __future__ import annotations

import hashlib
import html
import json
import os
import tempfile
import wave
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from doc2podcast.audio_config import AudioConfig, audio_plan
from doc2podcast.audio_models import AudioCue, AudioEpisode, ClipCheckpoint
from doc2podcast.errors import CancelledError, InputError, PipelineError
from doc2podcast.media import MediaError, MediaTools, append_pcm, file_digest
from doc2podcast.models import Transcript
from doc2podcast.speech import SpeechProvider
from doc2podcast.storage import RunStore

AUDIO_VERSION = 1


def digest(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def audio_identity(transcript: Transcript, config: AudioConfig) -> str:
    return digest(
        {
            "version": AUDIO_VERSION,
            "transcript": transcript.model_dump(mode="json"),
            "config": config.model_dump(mode="json"),
        }
    )


def captions(cues: list[AudioCue]) -> str:
    def timestamp(seconds: float) -> str:
        milliseconds = round(seconds * 1000)
        hours, milliseconds = divmod(milliseconds, 3600000)
        minutes, milliseconds = divmod(milliseconds, 60000)
        seconds, milliseconds = divmod(milliseconds, 1000)
        return f"{hours:02}:{minutes:02}:{seconds:02}.{milliseconds:03}"

    blocks = ["WEBVTT\n"]
    for cue in cues:
        text = html.escape(" ".join(cue.text.split()))
        name = html.escape(cue.speaker_name)
        blocks.append(
            f"{cue.index + 1}\n{timestamp(cue.start_seconds)} --> "
            f"{timestamp(cue.end_seconds)}\n{name}: {text}\n"
        )
    return "\n".join(blocks)


def validate_audio(directory: Path, media: MediaTools | None = None) -> AudioEpisode:
    store = RunStore(directory)
    transcript = store.read("transcript.json", Transcript)
    config = store.read("audio-config.json", AudioConfig)
    episode = store.read("episode.json", AudioEpisode)
    manifest = store.manifest()
    if not transcript or not config or not episode or not manifest:
        raise InputError("Completed audio metadata is missing.")
    fingerprint = audio_identity(transcript, config)
    if (
        manifest.get("kind") != "podcast_audio"
        or manifest.get("status") != "completed"
        or manifest.get("fingerprint") != fingerprint
        or episode.input_sha256 != fingerprint
    ):
        raise InputError("Audio metadata does not match the completed run.")
    audio_plan(transcript, config)
    expected = [
        (segment_index, turn)
        for segment_index, segment in enumerate(transcript.segments)
        for turn in segment.turns
    ]
    speaker_names = {speaker.id: speaker.name for speaker in transcript.speakers}
    if len(expected) != len(episode.cues) or any(
        cue.segment_index != index
        or cue.speaker_id != turn.speaker_id
        or cue.speaker_name != speaker_names[turn.speaker_id]
        or cue.text != turn.text
        for cue, (index, turn) in zip(episode.cues, expected, strict=True)
    ):
        raise InputError("Audio timeline differs from its reviewed transcript.")
    audio_hash = file_digest(directory / "episode.mp3", config.max_output_bytes)
    captions_hash = file_digest(directory / "episode.vtt", 2 * 1024 * 1024)
    if (
        episode.provider != config.provider
        or episode.model != config.model
        or episode.voices != config.voices
        or episode.sample_rate != config.sample_rate
        or episode.bitrate_kbps != config.bitrate_kbps
        or episode.pcm_duration_seconds > config.max_duration_seconds
        or episode.bytes != (directory / "episode.mp3").stat().st_size
        or audio_hash != episode.sha256
        or captions_hash != episode.captions_sha256
        or (directory / "episode.vtt").read_text(encoding="utf-8") != captions(episode.cues)
    ):
        raise InputError("Completed audio artifacts were changed or exceed their budgets.")
    info = (media or MediaTools()).probe(
        directory / "episode.mp3",
        config.max_output_bytes,
        config.max_duration_seconds + 0.3,
        config.processing_timeout_seconds,
    )
    if (
        info.channels != 1
        or info.sample_rate != config.sample_rate
        or abs(info.duration - episode.duration_seconds) > 0.01
    ):
        raise InputError("Completed audio format or duration differs from its metadata.")
    return episode


class AudioPipeline:
    def __init__(
        self,
        provider_factory: Callable[[], SpeechProvider],
        media: MediaTools | None = None,
        progress: Callable[[str], None] | None = None,
        cancel_check: Callable[[], None] | None = None,
    ):
        self.provider_factory = provider_factory
        self.media = media
        self.progress = progress or (lambda _: None)
        self.cancel_check = cancel_check or (lambda: None)

    def run(
        self,
        transcript: Transcript,
        config: AudioConfig,
        directory: Path,
        resume: bool = False,
    ) -> AudioEpisode:
        transcript = Transcript.model_validate(transcript.model_dump(mode="json"))
        plan = audio_plan(transcript, config)
        if not plan["voice_ids_configured"]:
            raise InputError("Replace the ElevenLabs voice placeholders before generating speech.")
        media = self.media or MediaTools(self.cancel_check)
        media.preflight()
        fingerprint = audio_identity(transcript, config)
        turns = [
            (index, turn)
            for index, segment in enumerate(transcript.segments)
            for turn in segment.turns
        ]
        with RunStore(directory).locked() as store:
            previous = store.manifest()
            if previous:
                if previous.get("kind") != "podcast_audio":
                    raise InputError(
                        "Choose a separate audio directory; this directory belongs to another job."
                    )
                if not resume:
                    raise InputError(
                        "Audio run already exists; use --resume or a new run directory."
                    )
                if previous.get("fingerprint") != fingerprint:
                    raise InputError("Transcript or audio settings changed; start a new audio run.")
                if previous.get("status") == "completed":
                    return validate_audio(directory, media)
            elif resume:
                raise InputError("No audio checkpoint exists in the supplied directory.")
            elif any(path.name != ".lock" for path in directory.iterdir()):
                raise InputError("Audio run directory must be empty.")
            manifest = {
                "kind": "podcast_audio",
                "version": AUDIO_VERSION,
                "fingerprint": fingerprint,
                "provider": config.provider,
                "started_at": (previous or {}).get("started_at", datetime.now(UTC).isoformat()),
                "status": "validating",
                "completed_turns": 0,
                "total_turns": len(turns),
                "provider_invocations": (previous or {}).get("provider_invocations", 0),
                "error": None,
            }

            def save(status: str) -> None:
                manifest.update(status=status, updated_at=datetime.now(UTC).isoformat())
                store.write("manifest.json", manifest)

            try:
                save("validating")
                store.write("transcript.json", transcript)
                store.write("audio-config.json", config)
                provider = None
                source_bytes, source_duration = 0, 0.0
                paths = []
                for index, (_, turn) in enumerate(turns):
                    self.cancel_check()
                    save("synthesizing")
                    self.progress(f"Synthesizing turn {index + 1} of {len(turns)}")
                    path = directory / "clips" / f"{index:05}.mp3"
                    checkpoint_name = f"checkpoints/{index:05}.json"
                    request = digest({"input": fingerprint, "index": index})
                    checkpoint = store.read(checkpoint_name, ClipCheckpoint)
                    if checkpoint and checkpoint.request_sha256 != request:
                        raise InputError("Speech checkpoint belongs to a different request.")
                    if checkpoint and checkpoint.status == "completed":
                        if (
                            file_digest(path, config.max_audio_bytes_per_turn) != checkpoint.sha256
                            or path.stat().st_size != checkpoint.bytes
                        ):
                            raise InputError(
                                "A cached speech clip was changed; use a new audio directory."
                            )
                    else:
                        # Pending + atomically written output recovers a crash after synthesis.
                        if not checkpoint or not path.exists():
                            store.write(
                                checkpoint_name,
                                ClipCheckpoint(
                                    request_sha256=request,
                                    status="pending",
                                ),
                            )
                            if provider is None:
                                provider = self.provider_factory()
                                if provider.name != config.provider:
                                    raise InputError(
                                        "Speech provider does not match the audio configuration."
                                    )
                            self.cancel_check()
                            manifest["provider_invocations"] += 1
                            save("synthesizing")
                            provider.synthesize(turn.text, config.voices[turn.speaker_id], path)
                        info = media.probe(
                            path,
                            config.max_audio_bytes_per_turn,
                            min(config.max_turn_seconds, config.max_duration_seconds),
                            config.processing_timeout_seconds,
                        )
                        checkpoint = ClipCheckpoint(
                            request_sha256=request,
                            status="completed",
                            sha256=file_digest(path, config.max_audio_bytes_per_turn),
                            bytes=path.stat().st_size,
                            duration_seconds=info.duration,
                        )
                        if source_bytes + checkpoint.bytes > config.max_source_bytes:
                            path.unlink(missing_ok=True)
                            raise InputError("Combined speech clips exceed the audio byte budget.")
                        store.write(checkpoint_name, checkpoint)
                    source_bytes += checkpoint.bytes
                    source_duration += checkpoint.duration_seconds
                    if source_bytes > config.max_source_bytes:
                        raise InputError("Combined speech clips exceed the audio byte budget.")
                    if source_duration > config.max_duration_seconds + len(turns) * 0.1:
                        raise InputError("Speech clips exceed the episode duration budget.")
                    paths.append(path)
                    manifest["completed_turns"] = index + 1
                    save("synthesizing")
                self.cancel_check()
                save("assembling")
                self.progress("Assembling podcast audio")
                speakers = {speaker.id: speaker.name for speaker in transcript.speakers}
                cues = []
                frame_count, limit = 0, config.sample_rate * config.max_duration_seconds
                with tempfile.TemporaryDirectory(prefix=".assembly-", dir=directory) as work:
                    work = Path(work)
                    wav_path, output = work / "episode.wav", work / "episode.mp3"
                    with wave.open(str(wav_path), "wb") as master:
                        master.setparams((1, 2, config.sample_rate, 0, "NONE", "not compressed"))
                        for index, (path, (segment_index, turn)) in enumerate(
                            zip(paths, turns, strict=True)
                        ):
                            self.cancel_check()
                            decoded = work / "turn.wav"
                            media.decode(path, decoded, config)
                            start = frame_count / config.sample_rate
                            frame_count += append_pcm(decoded, master, config, limit - frame_count)
                            decoded.unlink()
                            cues.append(
                                AudioCue(
                                    index=index,
                                    segment_index=segment_index,
                                    speaker_id=turn.speaker_id,
                                    speaker_name=speakers[turn.speaker_id],
                                    text=turn.text,
                                    start_seconds=start,
                                    end_seconds=frame_count / config.sample_rate,
                                )
                            )
                            if index < len(turns) - 1:
                                pause = config.pause_ms * config.sample_rate // 1000
                                if frame_count + pause > limit:
                                    raise MediaError(
                                        "Speech and pauses exceed the duration budget."
                                    )
                                master.writeframesraw(b"\0\0" * pause)
                                frame_count += pause
                    self.cancel_check()
                    media.encode(wav_path, output, config, transcript.config.title)
                    info = media.probe(
                        output,
                        config.max_output_bytes,
                        config.max_duration_seconds + 0.3,
                        config.processing_timeout_seconds,
                    )
                    caption_text = captions(cues)
                    episode = AudioEpisode(
                        input_sha256=fingerprint,
                        title=transcript.config.title,
                        provider=config.provider,
                        model=config.model,
                        voices=config.voices,
                        sha256=file_digest(output, config.max_output_bytes),
                        bytes=output.stat().st_size,
                        captions_sha256=hashlib.sha256(caption_text.encode()).hexdigest(),
                        duration_seconds=info.duration,
                        pcm_duration_seconds=frame_count / config.sample_rate,
                        sample_rate=config.sample_rate,
                        bitrate_kbps=config.bitrate_kbps,
                        cues=cues,
                    )
                    if info.sample_rate != config.sample_rate or info.channels != 1:
                        raise MediaError("Assembled MP3 has an unexpected output format.")
                    self.cancel_check()
                    with output.open("rb") as stream:
                        os.fsync(stream.fileno())
                    os.replace(output, directory / "episode.mp3")
                    store.write_text("episode.vtt", caption_text)
                    store.write("episode.json", episode)
                manifest["duration_seconds"] = episode.duration_seconds
                save("completed")
                return episode
            except KeyboardInterrupt:
                manifest["error"] = "Interrupted; resume this audio run."
                save("interrupted")
                raise
            except Exception as error:
                manifest["error"] = (
                    str(error) if isinstance(error, PipelineError) else "Audio processing failed."
                )
                save("cancelled" if isinstance(error, CancelledError) else "failed")
                if isinstance(error, PipelineError):
                    raise
                if isinstance(error, ValidationError):
                    raise InputError(
                        "Audio metadata failed validation; no completed episode accepted."
                    ) from None
                raise PipelineError(
                    "Audio processing failed; completed clips were retained."
                ) from None
