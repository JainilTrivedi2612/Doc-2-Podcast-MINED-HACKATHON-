"""Explicit speech configuration; constructing or planning it performs no network I/O."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, model_validator

from doc2podcast.errors import ConfigurationError, ContractError
from doc2podcast.grounding import readable_evidence, verify_checks
from doc2podcast.models import Contract, Dialogue, Text, Transcript

GTTS_ACCENTS = ["us", "co.uk", "com.au", "ca", "co.in", "ie"]


class AudioConfig(Contract):
    provider: Literal["gtts", "elevenlabs"]
    voices: dict[Text, Text] = Field(min_length=2, max_length=5)
    model: Text | None = None
    language: Literal["en"] = "en"
    pause_ms: int = Field(default=300, ge=0, le=2000)
    timeout_seconds: float = Field(default=60, ge=1, le=120)
    max_synthesis_seconds: float = Field(default=180, ge=1, le=600)
    max_retries: int = Field(default=2, ge=0, le=3)
    max_retry_delay_seconds: float = Field(default=30, ge=0, le=60)
    max_characters: int = Field(default=100000, ge=1, le=200000)
    max_audio_bytes_per_turn: int = Field(default=20 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024)
    max_source_bytes: int = Field(default=512 * 1024 * 1024, ge=1024, le=1024 * 1024 * 1024)
    max_output_bytes: int = Field(default=256 * 1024 * 1024, ge=1024, le=512 * 1024 * 1024)
    max_duration_seconds: int = Field(default=7200, ge=1, le=10800)
    max_turn_seconds: int = Field(default=900, ge=1, le=1800)
    processing_timeout_seconds: float = Field(default=300, ge=1, le=1800)
    sample_rate: Literal[24000, 44100] = 44100
    bitrate_kbps: Literal[64, 96, 128, 192] = 128

    @model_validator(mode="after")
    def explicit_distinct_voices(self) -> AudioConfig:
        if len(set(self.voices.values())) != len(self.voices):
            raise ValueError("Assign a distinct voice setting to every speaker.")
        if self.provider == "gtts":
            if self.model is not None or not set(self.voices.values()) <= set(GTTS_ACCENTS):
                raise ValueError("gTTS uses explicit supported accent domains and no model ID.")
        elif self.model is None or any(
            not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", v) for v in self.voices.values()
        ):
            raise ValueError("ElevenLabs requires a model ID and safe voice IDs.")
        return self


def audio_plan(transcript: Transcript, config: AudioConfig) -> dict:
    ids = {speaker.id for speaker in transcript.speakers}
    if set(config.voices) != ids:
        raise ConfigurationError("Voice mapping must match every configured speaker exactly.")
    verify_checks(
        [Dialogue(turns=s.turns) for s in transcript.segments],
        transcript.claims,
        transcript.paper.chunks,
        transcript.grounding_checks,
    )
    if any(check.model == transcript.model for check in transcript.grounding_checks):
        raise ContractError(
            "Audio requires evidence review by a different model from the generator."
        )
    turns = [turn for segment in transcript.segments for turn in segment.turns]
    if any(not readable_evidence(turn.text) for turn in turns):
        raise ContractError("Dense table/formula fragments must be edited before audio planning.")
    if any(check.policy_version != 3 for check in transcript.grounding_checks):
        raise ContractError("Regenerate this older transcript with the current grounding policy.")
    characters = sum(len(turn.text) for turn in turns)
    if characters > config.max_characters:
        raise ConfigurationError("Transcript exceeds the audio character budget.")
    return {
        "provider": config.provider,
        "model": config.model,
        "voices": config.voices,
        "turns": len(turns),
        "characters": characters,
        "pause_ms": config.pause_ms,
        "transcript_review_status": transcript.review_status,
        "voice_note": "Distinct accent settings; unique voice identities are not guaranteed."
        if config.provider == "gtts"
        else "Explicit ElevenLabs voice IDs.",
        "network_requests_performed": 0,
        "voice_ids_configured": not any(
            v.startswith("SET_VOICE_FOR_") for v in config.voices.values()
        ),
        "credential_required": "ELEVENLABS_API_KEY" if config.provider == "elevenlabs" else None,
    }


def config_template(transcript: Transcript, provider: str) -> AudioConfig:
    ids = [speaker.id for speaker in transcript.speakers]
    if provider == "gtts":
        return AudioConfig(provider="gtts", voices=dict(zip(ids, GTTS_ACCENTS, strict=False)))
    return AudioConfig(
        provider="elevenlabs",
        model="eleven_multilingual_v2",
        voices={sid: f"SET_VOICE_FOR_{sid}" for sid in ids},
    )
