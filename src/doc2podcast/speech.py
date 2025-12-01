"""Speech adapters. Imports/configuration never call a speech service."""

from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Protocol

import httpx

from doc2podcast.audio_config import AudioConfig
from doc2podcast.config import Settings
from doc2podcast.errors import ConfigurationError, PipelineError, ProviderError


class SpeechProvider(Protocol):
    name: str

    def synthesize(self, text: str, voice: str, output: Path) -> None: ...


def _write_bounded(
    chunks: Iterable[bytes],
    output: Path,
    limit: int,
    cancel_check: Callable[[], None] = lambda: None,
    deadline: float | None = None,
) -> None:
    count = 0
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as stream:
            temporary = stream.name
            for chunk in chunks:
                cancel_check()
                if deadline is not None and time.monotonic() >= deadline:
                    raise ProviderError("Speech synthesis exceeded its time budget; resume later.")
                count += len(chunk)
                if count > limit:
                    raise ProviderError("Speech response exceeds the configured byte budget.")
                stream.write(chunk)
            if deadline is not None and time.monotonic() >= deadline:
                raise ProviderError("Speech synthesis exceeded its time budget; resume later.")
            if count == 0:
                raise ProviderError("Speech provider returned empty audio.")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


class GoogleSpeech:
    name = "gtts"

    def __init__(self, config: AudioConfig, cancel_check: Callable[[], None] | None = None):
        if config.provider != self.name:
            raise ConfigurationError("GoogleSpeech requires a gTTS audio configuration.")
        self.config = config
        self.cancel_check = cancel_check or (lambda: None)

    def synthesize(self, text: str, voice: str, output: Path) -> None:
        if voice not in self.config.voices.values() or len(text) > self.config.max_characters:
            raise ConfigurationError(
                "Speech text/voice does not match the configured budget/mapping."
            )
        try:
            from gtts import gTTS
        except ImportError:
            raise ConfigurationError(
                "Install speech dependencies with 'uv sync --extra audio'."
            ) from None
        deadline = time.monotonic() + self.config.max_synthesis_seconds
        for attempt in range(self.config.max_retries + 1):
            self.cancel_check()
            if time.monotonic() >= deadline:
                raise ProviderError("Speech synthesis exceeded its time budget; resume later.")
            try:
                # Disable language discovery so only the explicit synthesis operation contacts TTS.
                speech = gTTS(
                    text=text,
                    lang=self.config.language,
                    tld=voice,
                    lang_check=False,
                    timeout=self.config.timeout_seconds,
                )
                _write_bounded(
                    speech.stream(),
                    output,
                    self.config.max_audio_bytes_per_turn,
                    self.cancel_check,
                    deadline,
                )
                return
            except PipelineError:
                raise
            except Exception:
                if attempt == self.config.max_retries:
                    raise ProviderError(
                        "gTTS synthesis failed; audio checkpoints were retained."
                    ) from None
                time.sleep(min(2**attempt, 4))


class ElevenLabsSpeech:
    name = "elevenlabs"

    def __init__(
        self,
        config: AudioConfig,
        api_key: str,
        client: httpx.Client | None = None,
        cancel_check: Callable[[], None] | None = None,
    ):
        if config.provider != self.name:
            raise ConfigurationError("ElevenLabsSpeech requires an ElevenLabs audio configuration.")
        if not api_key.strip():
            raise ConfigurationError("Set ELEVENLABS_API_KEY locally before speech generation.")
        if any(v.startswith("SET_VOICE_FOR_") for v in config.voices.values()):
            raise ConfigurationError(
                "Replace the ElevenLabs voice placeholders with actual voice IDs."
            )
        self.config, self._key = config, api_key
        self._client = client
        self.cancel_check = cancel_check or (lambda: None)

    def synthesize(self, text: str, voice: str, output: Path) -> None:
        if voice not in self.config.voices.values() or len(text) > self.config.max_characters:
            raise ConfigurationError(
                "Speech text/voice does not match the configured budget/mapping."
            )
        owned = self._client is None
        client = self._client or httpx.Client(
            follow_redirects=False, timeout=self.config.timeout_seconds
        )
        try:
            deadline = time.monotonic() + self.config.max_synthesis_seconds
            for attempt in range(self.config.max_retries + 1):
                self.cancel_check()
                if time.monotonic() >= deadline:
                    raise ProviderError("Speech synthesis exceeded its time budget; resume later.")
                try:
                    with client.stream(
                        "POST",
                        f"https://api.elevenlabs.io/v1/text-to-speech/{voice}",
                        params={"output_format": "mp3_44100_128"},
                        headers={"xi-api-key": self._key},
                        json={"text": text, "model_id": self.config.model},
                        timeout=self.config.timeout_seconds,
                    ) as response:
                        if response.status_code in (401, 403):
                            raise ConfigurationError(
                                "ElevenLabs denied key, model or voice access."
                            )
                        if response.status_code == 404:
                            raise ConfigurationError("ElevenLabs model or voice ID was not found.")
                        if response.status_code == 402:
                            raise ConfigurationError(
                                "ElevenLabs requires available account credits."
                            )
                        if response.status_code == 429 or response.status_code >= 500:
                            try:
                                delay = float(response.headers.get("retry-after", 2**attempt))
                            except ValueError:
                                delay = 2**attempt
                            if not 0 <= delay <= self.config.max_retry_delay_seconds:
                                raise ProviderError(
                                    "Speech provider requested a long wait; resume later."
                                )
                            if attempt < self.config.max_retries:
                                self.cancel_check()
                                time.sleep(delay)
                                continue
                        if response.status_code != 200:
                            raise ProviderError(f"ElevenLabs returned HTTP {response.status_code}.")
                        if not response.headers.get("content-type", "").startswith("audio/"):
                            raise ProviderError("ElevenLabs did not return an audio response.")
                        _write_bounded(
                            response.iter_bytes(),
                            output,
                            self.config.max_audio_bytes_per_turn,
                            self.cancel_check,
                            deadline,
                        )
                        return
                except httpx.TransportError:
                    if attempt == self.config.max_retries:
                        raise ProviderError(
                            "ElevenLabs connection failed; retry with --resume."
                        ) from None
                    time.sleep(min(2**attempt, 4))
        finally:
            if owned:
                client.close()


def speech_provider(
    config: AudioConfig,
    settings: Settings,
    cancel_check: Callable[[], None] | None = None,
) -> SpeechProvider:
    if config.provider == "gtts":
        try:
            import gtts  # noqa: F401
        except ImportError:
            raise ConfigurationError(
                "Install speech dependencies with 'uv sync --extra audio'."
            ) from None
        return GoogleSpeech(config, cancel_check)
    return ElevenLabsSpeech(
        config,
        settings.elevenlabs_api_key.get_secret_value(),
        cancel_check=cancel_check,
    )
