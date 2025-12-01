"""Versioned speech checkpoints and playable episode metadata."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from doc2podcast.models import Contract, Text

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Seconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class ClipCheckpoint(Contract):
    request_sha256: Digest
    status: Literal["pending", "completed"]
    sha256: Digest | None = None
    bytes: int = Field(default=0, ge=0)
    duration_seconds: Seconds = 0

    @model_validator(mode="after")
    def completed_clip(self) -> ClipCheckpoint:
        if self.status == "completed" and (
            self.sha256 is None or self.bytes == 0 or self.duration_seconds <= 0
        ):
            raise ValueError("A completed clip needs a digest, bytes and positive duration.")
        return self


class AudioCue(Contract):
    index: int = Field(ge=0)
    segment_index: int = Field(ge=0)
    speaker_id: Text
    speaker_name: Text
    text: Text
    start_seconds: Seconds
    end_seconds: Seconds

    @model_validator(mode="after")
    def positive_span(self) -> AudioCue:
        if self.end_seconds <= self.start_seconds:
            raise ValueError("Audio cues must have positive duration.")
        return self


class AudioEpisode(Contract):
    schema_version: Literal[1] = 1
    input_sha256: Digest
    title: Text
    provider: Literal["gtts", "elevenlabs"]
    model: Text | None
    voices: dict[Text, Text]
    audio_file: Literal["episode.mp3"] = "episode.mp3"
    captions_file: Literal["episode.vtt"] = "episode.vtt"
    sha256: Digest
    captions_sha256: Digest
    bytes: int = Field(gt=0)
    duration_seconds: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    pcm_duration_seconds: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    sample_rate: Literal[24000, 44100]
    channels: Literal[1] = 1
    bitrate_kbps: Literal[64, 96, 128, 192]
    transcript_review_status: Literal["needs_human_review"] = "needs_human_review"
    cues: list[AudioCue] = Field(min_length=2, max_length=1800)

    @model_validator(mode="after")
    def continuous_timeline(self) -> AudioEpisode:
        previous = 0.0
        for index, cue in enumerate(self.cues):
            if cue.index != index or cue.start_seconds < previous - 0.00001:
                raise ValueError("Audio cue indices and timing must be ordered without overlap.")
            if cue.speaker_id not in self.voices:
                raise ValueError("Every audio cue needs a configured speaker voice.")
            previous = cue.end_seconds
        if self.cues[0].start_seconds != 0 or abs(previous - self.pcm_duration_seconds) > 0.001:
            raise ValueError("The cue timeline must cover the complete decoded episode.")
        if abs(self.duration_seconds - self.pcm_duration_seconds) > 0.3:
            raise ValueError("Encoded duration differs from the assembled audio timeline.")
        return self
