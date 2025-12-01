"""Bounded local audio decoding and MP3 encoding; never invokes a shell or network input."""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
import sys
import time
import wave
from array import array
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from doc2podcast.audio_config import AudioConfig
from doc2podcast.errors import ConfigurationError, InputError, PipelineError


class MediaError(PipelineError):
    """A safe diagnostic without raw FFmpeg output or provider content."""


def file_digest(path: Path, limit: int) -> str:
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise InputError("Audio artifact is missing, linked, empty or exceeds its byte budget.")
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while block := stream.read(64 * 1024):
            size += len(block)
            if size > limit:
                raise InputError("Audio artifact exceeds its byte budget.")
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class MediaInfo:
    duration: float
    sample_rate: int
    channels: int


class MediaTools:
    def __init__(self, cancel_check: Callable[[], None] | None = None):
        self.cancel_check = cancel_check or (lambda: None)
        self.ffmpeg = shutil.which("ffmpeg")
        self.ffprobe = shutil.which("ffprobe")
        if not self.ffmpeg or not self.ffprobe:
            raise ConfigurationError(
                "Install FFmpeg and ffprobe before generating audio "
                "(macOS: brew install ffmpeg; Debian/Ubuntu: apt-get install ffmpeg)."
            )

    def _run(self, command: list[str], timeout: float) -> bytes:
        self.cancel_check()
        try:
            with subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
            ) as process:
                deadline = time.monotonic() + timeout
                try:
                    while True:
                        self.cancel_check()
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise subprocess.TimeoutExpired(command, timeout)
                        try:
                            output, _ = process.communicate(timeout=min(remaining, 0.5))
                            if process.returncode:
                                raise MediaError(
                                    "Audio processing failed. "
                                    "Check the file and FFmpeg installation."
                                )
                            if len(output) > 4 * 1024 * 1024:
                                raise MediaError("Audio tool output exceeded its budget.")
                            return output
                        except subprocess.TimeoutExpired:
                            if time.monotonic() >= deadline:
                                raise
                except BaseException:
                    if process.poll() is None:
                        process.kill()
                    process.communicate()
                    raise
        except subprocess.TimeoutExpired:
            raise MediaError(
                "Audio processing exceeded its timeout; resume the audio run."
            ) from None
        except (OSError, subprocess.CalledProcessError):
            raise MediaError(
                "Audio processing failed. Check the audio file and FFmpeg installation."
            ) from None

    def preflight(self) -> None:
        for binary in (self.ffmpeg, self.ffprobe):
            self._run([binary, "-version"], 10)
        encoders = self._run([self.ffmpeg, "-hide_banner", "-encoders"], 10)
        if b"libmp3lame" not in encoders:
            raise ConfigurationError("FFmpeg must include the libmp3lame encoder.")

    def probe(
        self, path: Path, byte_limit: int, duration_limit: float, timeout: float
    ) -> MediaInfo:
        file_digest(path, byte_limit)
        raw = self._run(
            [
                self.ffprobe,
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-f",
                "mp3",
                "-show_entries",
                "stream=codec_name,sample_rate,channels:format=duration",
                "-of",
                "json",
                str(path.resolve()),
            ],
            timeout,
        )
        try:
            data = json.loads(raw)
            streams = data["streams"]
            stream = streams[0]
            duration = float(data["format"]["duration"])
            rate, channels = int(stream["sample_rate"]), int(stream["channels"])
            if (
                len(streams) != 1
                or stream["codec_name"] != "mp3"
                or not math.isfinite(duration)
                or not 0 < duration <= duration_limit
                or not 8000 <= rate <= 192000
                or channels not in (1, 2)
            ):
                raise ValueError
            return MediaInfo(duration, rate, channels)
        except (ValueError, TypeError, KeyError, IndexError):
            raise MediaError(
                "Speech must be a valid MP3 within the configured duration budget."
            ) from None

    def decode(self, source: Path, output: Path, config: AudioConfig) -> None:
        self._run(
            [
                self.ffmpeg,
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-protocol_whitelist",
                "file,pipe",
                "-f",
                "mp3",
                "-i",
                str(source.resolve()),
                "-map",
                "0:a:0",
                "-vn",
                "-map_metadata",
                "-1",
                "-t",
                str(min(config.max_turn_seconds, config.max_duration_seconds) + 1),
                "-ac",
                "1",
                "-ar",
                str(config.sample_rate),
                "-c:a",
                "pcm_s16le",
                "-f",
                "wav",
                str(output.resolve()),
            ],
            config.processing_timeout_seconds,
        )

    def encode(self, source: Path, output: Path, config: AudioConfig, title: str) -> None:
        self._run(
            [
                self.ffmpeg,
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-protocol_whitelist",
                "file,pipe",
                "-f",
                "wav",
                "-i",
                str(source.resolve()),
                "-map",
                "0:a:0",
                "-vn",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-ac",
                "1",
                "-ar",
                str(config.sample_rate),
                "-c:a",
                "libmp3lame",
                "-b:a",
                f"{config.bitrate_kbps}k",
                "-write_xing",
                "1",
                "-metadata",
                f"title={title}",
                "-fs",
                str(config.max_output_bytes + 1),
                "-f",
                "mp3",
                str(output.resolve()),
            ],
            config.processing_timeout_seconds,
        )


def append_pcm(source: Path, target: wave.Wave_write, config: AudioConfig, remaining: int) -> int:
    """Stream one normalized turn into the episode and reject silent or overlong audio."""
    try:
        with wave.open(str(source), "rb") as stream:
            frames = stream.getnframes()
            if (
                stream.getnchannels() != 1
                or stream.getsampwidth() != 2
                or stream.getframerate() != config.sample_rate
                or not 0 < frames <= min(config.max_turn_seconds * config.sample_rate, remaining)
            ):
                raise MediaError("Decoded speech exceeds its format or duration budget.")
            minimum, maximum, copied = 32767, -32768, 0
            while block := stream.readframes(32768):
                samples = array("h", block)
                if sys.byteorder != "little":
                    samples.byteswap()
                minimum = min(minimum, min(samples))
                maximum = max(maximum, max(samples))
                target.writeframesraw(block)
                copied += len(samples)
            if copied != frames or maximum - minimum < 32:
                raise MediaError("Speech is truncated, silent or has no usable audio signal.")
            return frames
    except (wave.Error, EOFError):
        raise MediaError("Normalized speech is not a valid PCM audio stream.") from None
