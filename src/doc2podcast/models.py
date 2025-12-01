"""Versioned contracts shared by the CLI and future HTTP/audio adapters."""

from __future__ import annotations

import math
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


def normalize(text: str) -> str:
    return " ".join(text.split())


def count_words(text: str) -> int:
    return len(text.split())


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EpisodeConfig(Contract):
    title: Name = "Research in Conversation"
    host: Name = "Alex"
    guests: list[Name] = Field(default_factory=lambda: ["Sam"], min_length=1, max_length=4)
    tone: Literal[
        "conversational",
        "curious",
        "witty",
        "analytical",
        "storytelling",
        "reflective",
        "energetic",
        "relaxed",
        "motivational",
        "balanced",
    ] = "conversational"
    audience: Literal["general", "students", "experts", "youth"] = "general"
    style: Literal["interview", "panel", "narrative", "debate"] = "interview"
    target_words: int = Field(default=1200, ge=200, le=12000, strict=True)
    words_per_minute: int = Field(default=145, ge=100, le=200, strict=True)
    word_tolerance: float = Field(default=0.2, ge=0.05, le=0.3)

    @model_validator(mode="after")
    def unique_names(self) -> EpisodeConfig:
        names = [self.host, *self.guests]
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError("Host and guest names must be distinct (ignoring case).")
        if any(re.search(r"[\x00-\x1f\x7f]", name) for name in names):
            raise ValueError("Speaker names cannot contain control characters.")
        return self

    def word_bounds(self, target: int | None = None) -> tuple[int, int]:
        target = target or self.target_words
        return math.ceil(target * (1 - self.word_tolerance)), math.floor(
            target * (1 + self.word_tolerance)
        )

    def speakers(self) -> list[Speaker]:
        return [Speaker(id="host", name=self.host, role="host")] + [
            Speaker(id=f"guest_{i}", name=name, role="guest")
            for i, name in enumerate(self.guests, 1)
        ]


class Speaker(Contract):
    id: Text
    name: Name
    role: Literal["host", "guest"]


class SourceChunk(Contract):
    id: Text
    section: Text
    page: int = Field(ge=1)
    text: Text


class Paper(Contract):
    filename: Text
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    page_count: int = Field(ge=1)
    chunks: list[SourceChunk] = Field(min_length=1)
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_chunks(self) -> Paper:
        if len({c.id for c in self.chunks}) != len(self.chunks):
            raise ValueError("Duplicate source chunk IDs.")
        if any(c.page > self.page_count for c in self.chunks):
            raise ValueError("Source chunk references a nonexistent page.")
        return self


class Fact(Contract):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=12, max_length=400)]


class SummaryResponse(Contract):
    facts: list[Fact] = Field(min_length=1, max_length=3)


class EvidenceSelection(Contract):
    span_ids: list[Text] = Field(max_length=3)


class Claim(Fact):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
    quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=12, max_length=600)]
    id: Text
    source_id: Text


class Selection(Contract):
    claim_ids: list[Text] = Field(min_length=1, max_length=24)


class SegmentPlan(Contract):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    claim_ids: list[Text] = Field(min_length=1, max_length=24)


class Outline(Contract):
    segments: list[SegmentPlan] = Field(min_length=1, max_length=30)


class Turn(Contract):
    speaker_id: Text
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000)]
    claim_ids: list[Text] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def spoken_text(self) -> Turn:
        if not re.search(r"\w", self.text) or re.fullmatch(r"\[[^\]]*\]", self.text):
            raise ValueError("A turn must contain spoken dialogue, not only a stage direction.")
        if len(set(self.claim_ids)) != len(self.claim_ids):
            raise ValueError("Duplicate claim IDs in a turn.")
        return self


class Dialogue(Contract):
    turns: list[Turn] = Field(min_length=2, max_length=60)


class ReviewIssue(Contract):
    turn_index: int = Field(ge=0, strict=True)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


class EvidenceReview(Contract):
    issues: list[ReviewIssue] = Field(max_length=20)


class EvidenceSpan(Contract):
    source_id: Text
    quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=12, max_length=1200)]


class SentenceVerdict(Contract):
    sentence_id: Text
    verdict: Literal["supported", "unsupported", "uncertain", "nonfactual"]
    evidence: list[EvidenceSpan] = Field(max_length=6)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class SentenceReview(Contract):
    verdicts: list[SentenceVerdict] = Field(min_length=1, max_length=120)


class SentenceDecision(Contract):
    sentence_id: Text
    verdict: Literal["supported", "unsupported", "uncertain", "nonfactual"]
    evidence_ids: list[Text] = Field(max_length=6)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class ReviewSelection(Contract):
    verdicts: list[SentenceDecision] = Field(min_length=1, max_length=120)


class GroundingCheck(Contract):
    dialogue_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewer: Text
    model: Text
    policy_version: Literal[1, 2, 3] = 3
    verdicts: list[SentenceVerdict] = Field(min_length=1)


class EpisodeSegment(Contract):
    title: Text
    target_words: int = Field(ge=1)
    turns: list[Turn] = Field(min_length=2)


class Usage(Contract):
    requests: int = Field(default=0, ge=0)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)


class Transcript(Contract):
    schema_version: Literal[1] = 1
    review_status: Literal["needs_human_review"] = "needs_human_review"
    config: EpisodeConfig
    paper: Paper
    speakers: list[Speaker]
    claims: list[Claim] = Field(min_length=1)
    segments: list[EpisodeSegment] = Field(min_length=1)
    provider: Text
    model: Text
    usage: Usage
    review_usage: Usage = Field(default_factory=Usage)
    grounding_checks: list[GroundingCheck] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @property
    def word_count(self) -> int:
        return sum(count_words(t.text) for s in self.segments for t in s.turns)

    @property
    def estimated_minutes(self) -> float:
        return round(self.word_count / self.config.words_per_minute, 2)

    @model_validator(mode="after")
    def validate_graph(self) -> Transcript:
        if self.speakers != self.config.speakers():
            raise ValueError("Speakers do not match episode configuration.")
        if "synthetic presenters" not in self.segments[0].turns[0].text.lower():
            raise ValueError("The opening turn must disclose synthetic presenters.")
        source_map = {c.id: c for c in self.paper.chunks}
        claims = {c.id: c for c in self.claims}
        if len(claims) != len(self.claims):
            raise ValueError("Duplicate claim IDs.")
        for claim in self.claims:
            if claim.source_id not in source_map:
                raise ValueError("Claim references an unknown source chunk.")
            if normalize(claim.quote) not in normalize(source_map[claim.source_id].text):
                raise ValueError("Claim evidence is not an exact source excerpt.")
        used = set()
        if sum(s.target_words for s in self.segments) != self.config.target_words:
            raise ValueError("Segment word budgets do not sum to the episode target.")
        for segment in self.segments:
            segment_words = sum(count_words(t.text) for t in segment.turns)
            low, high = self.config.word_bounds(segment.target_words)
            if not low <= segment_words <= high:
                raise ValueError("Segment does not satisfy its spoken word budget.")
            for turn in segment.turns:
                if turn.speaker_id not in {s.id for s in self.speakers}:
                    raise ValueError("Turn references an unknown speaker.")
                if not set(turn.claim_ids) <= claims.keys():
                    raise ValueError("Turn references an unknown claim.")
                used.add(turn.speaker_id)
        if used != {s.id for s in self.speakers}:
            raise ValueError("Every configured speaker must participate.")
        low, high = self.config.word_bounds()
        if not low <= self.word_count <= high:
            raise ValueError(f"Transcript must contain {low}-{high} spoken words.")
        if self.grounding_checks:
            from doc2podcast.errors import ContractError
            from doc2podcast.grounding import verify_checks

            try:
                verify_checks(
                    [Dialogue(turns=s.turns) for s in self.segments],
                    self.claims,
                    self.paper.chunks,
                    self.grounding_checks,
                )
            except ContractError as error:
                raise ValueError(str(error)) from None
        return self
