"""Portable, checkpointed paper-to-transcript orchestration."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from doc2podcast.errors import (
    CancelledError,
    ContractError,
    InputError,
    PipelineError,
    ResponseError,
)
from doc2podcast.extraction import ExtractionLimits, extract_pdf
from doc2podcast.grounding import (
    BRIDGES,
    REVIEW_INSTRUCTIONS,
    attribute_source_voice,
    complete_from_evidence,
    dialogue_digest,
    evidence_context,
    issues,
    materialize_review,
    missing_subject_scope,
    missing_time_scope,
    readable_evidence,
    remove_rejected_sentences,
    review_batches,
    review_payload,
    sentences,
    source_spans,
    validate_review,
)
from doc2podcast.models import (
    Claim,
    Dialogue,
    EpisodeConfig,
    EpisodeSegment,
    EvidenceSelection,
    GroundingCheck,
    Outline,
    ReviewSelection,
    Selection,
    SentenceReview,
    Transcript,
    Usage,
    count_words,
)
from doc2podcast.providers import Provider
from doc2podcast.rendering import markdown
from doc2podcast.storage import RunStore

Result = TypeVar("Result", bound=BaseModel)
PIPELINE_VERSION = 9


class CachedResponse(BaseModel):
    request_sha256: str
    response: dict


def _ids(actual: list[str], allowed: set[str]) -> None:
    if len(set(actual)) != len(actual) or not set(actual) <= allowed:
        raise ContractError("Use only distinct IDs from the supplied data.")


class Pipeline:
    def __init__(
        self,
        provider: Provider,
        limits: ExtractionLimits | None = None,
        progress: Callable[[str], None] | None = None,
        reviewer: Provider | None = None,
        cache_directory: Path | None = None,
        cancel_check: Callable[[], None] | None = None,
    ):
        self.cancel_check = cancel_check or (lambda: None)
        self.provider = provider
        self.limits = limits or ExtractionLimits()
        self.progress = progress or (lambda stage: None)
        self.reviewer = reviewer or provider
        self.cache = RunStore(cache_directory) if cache_directory else None

    def _obtain(
        self,
        store: RunStore,
        name: str,
        schema: type[Result],
        purpose: str,
        payload: dict,
        instructions: str,
        validate: Callable[[Result], None],
        max_tokens: int = 1800,
        provider: Provider | None = None,
        prepare: Callable[[Result], Result] | None = None,
    ) -> Result:
        self.cancel_check()
        active_provider = provider or self.provider
        identity = {
            "schema": schema.model_json_schema(),
            "payload": payload,
            "instructions": instructions,
            "provider": active_provider.name,
            "model": active_provider.model,
            "request_options": getattr(active_provider, "request_options", {}),
            "max_tokens": max_tokens,
        }
        if prepare is not None:
            identity["preparation_policy"] = PIPELINE_VERSION
        request_digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        cached = store.read(f"checkpoints/{name}.json", CachedResponse)
        if cached is None and self.cache is not None:
            cached = self.cache.read(f"{request_digest}.json", CachedResponse)
        if cached is not None:
            if cached.request_sha256 != request_digest:
                raise InputError(f"Checkpoint '{name}' context changed. Start a fresh run.")
            try:
                result = schema.model_validate(cached.response)
                validate(result)
            except (ContractError, ValidationError):
                raise InputError(
                    f"Checkpoint '{name}' violates its contract. Start a new run."
                ) from None
            store.write(f"checkpoints/{name}.json", cached)
            return result
        feedback = ""
        retry_payload = payload
        for attempt in range(2):
            result = None
            try:
                self.cancel_check()
                if purpose == "review":
                    self.progress("reviewing")
                result = active_provider.generate(
                    schema, purpose, retry_payload, instructions + feedback, max_tokens
                )
                if prepare is not None:
                    result = prepare(result)
                validate(result)
                entry = CachedResponse(
                    request_sha256=request_digest, response=result.model_dump(mode="json")
                )
                store.write(f"checkpoints/{name}.json", entry)
                if self.cache is not None:
                    self.cache.write(f"{request_digest}.json", entry)
                return result
            except (ContractError, ResponseError) as error:
                if result is not None:
                    store.write(
                        f"rejected/{name}_attempt{attempt}.json",
                        {
                            "validation_error": str(error),
                            "response": result.model_dump(mode="json"),
                        },
                    )
                if attempt == 1:
                    raise ContractError(
                        f"{purpose} failed validation after two attempts: {error}"
                    ) from None
                feedback = f"\nPrevious attempt was rejected: {error}. Correct it."
                if schema in (Dialogue, ReviewSelection, Outline) and result is not None:
                    retry_payload = {
                        **payload,
                        "previous_invalid_attempt": result.model_dump(),
                        "validation_feedback": str(error),
                    }
            finally:
                manifest = store.manifest()
                if manifest:
                    manifest["usage"] = self.provider.usage.model_dump()
                    manifest["review_usage"] = self.reviewer.usage.model_dump()
                    store.write("manifest.json", manifest)
        raise ContractError("Generation failed validation.")

    def run(
        self, source: Path, config: EpisodeConfig, directory: Path, resume: bool = False
    ) -> Transcript:
        store = RunStore(directory)
        with store.locked():
            previous = store.manifest()
            if previous and not resume:
                raise InputError("Run already exists. Use --resume or choose a new --run-dir.")
            if not previous and resume:
                raise InputError("No run manifest exists to resume.")
            # Never reuse orphaned artifacts after an interrupted initial write.
            if not previous and any(p.name != ".lock" for p in directory.iterdir()):
                raise InputError("Run directory is not empty. Choose a fresh directory.")
            self.progress("extracting")
            paper = extract_pdf(source, self.limits)
            identity = {
                "pipeline_version": PIPELINE_VERSION,
                "sha256": paper.sha256,
                "filename": paper.filename,
                "config": config.model_dump(mode="json"),
                "provider": self.provider.name,
                "model": self.provider.model,
                "reviewer": self.reviewer.name,
                "review_model": self.reviewer.model,
                "generation_options": getattr(self.provider, "request_options", {}),
                "review_options": getattr(self.reviewer, "request_options", {}),
                "extraction_limits": asdict(self.limits),
            }
            fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
            if previous and previous.get("fingerprint") != fingerprint:
                raise InputError("Source, settings, model or pipeline changed. Start a new run.")
            if previous:
                try:
                    self.provider.usage = Usage.model_validate(previous["usage"])
                    if self.reviewer is not self.provider:
                        self.reviewer.usage = Usage.model_validate(previous["review_usage"])
                except (KeyError, ValidationError):
                    raise InputError("Run usage checkpoint is invalid. Start a new run.") from None
            manifest = {
                **identity,
                "fingerprint": fingerprint,
                "started_at": (previous or {}).get("started_at", datetime.now(UTC).isoformat()),
                "status": "extracting",
                "error": None,
            }

            def stage(name: str) -> None:
                manifest.update(
                    status=name,
                    usage=self.provider.usage.model_dump(),
                    review_usage=self.reviewer.usage.model_dump(),
                    updated_at=datetime.now(UTC).isoformat(),
                )
                store.write("manifest.json", manifest)
                self.progress(name)

            try:
                stage("extracting")
                store.write("paper.json", paper)
                if previous and previous.get("status") == "completed":
                    transcript = store.read("transcript.json", Transcript)
                    if (
                        transcript is None
                        or transcript.config != config
                        or transcript.paper != paper
                    ):
                        raise InputError(
                            "Completed transcript is missing or inconsistent. Start a new run."
                        )
                    store.write_text("transcript.md", markdown(transcript))
                    manifest.update(
                        word_count=transcript.word_count,
                        estimated_minutes=transcript.estimated_minutes,
                    )
                    stage("completed")
                    return transcript
                self.provider.check_model()
                if self.reviewer is not self.provider:
                    self.reviewer.check_model()
                stage("summarizing")
                claims = self._summarize(store, paper.chunks)
                if not claims:
                    raise ContractError("No supported research claims found in the document.")
                store.write("claims.json", [claim.model_dump() for claim in claims])
                stage("selecting")
                selected = self._select(store, claims)
                stage("outlining")
                budgets = self._budgets(config.target_words)
                outline = self._outline(store, config, selected, len(budgets))
                evidence_words = {c.id: count_words(c.quote) for c in selected}
                budgets = self._budgets(
                    config.target_words,
                    [
                        sum(evidence_words[cid] for cid in segment.claim_ids)
                        for segment in outline.segments
                    ],
                )
                store.write("outline.json", outline)
                stage("scripting")
                segments, checks = self._dialogue(
                    store, config, selected, outline, budgets, paper.chunks
                )
                transcript = Transcript(
                    config=config,
                    paper=paper,
                    speakers=config.speakers(),
                    claims=claims,
                    segments=segments,
                    provider=self.provider.name,
                    model=self.provider.model,
                    usage=self.provider.usage.model_copy(),
                    review_usage=self.reviewer.usage.model_copy(),
                    grounding_checks=checks,
                    warnings=[
                        *paper.warnings,
                        "Presenters are synthetic and are not the paper's authors.",
                        "Quotes and citation IDs are validated; human review is required "
                        "for factual accuracy and faithful explanation.",
                        "Complete sentence evidence checks passed; "
                        "semantic review is probabilistic.",
                        "Speaking time is an estimate; no audio has been generated.",
                        f"Selected {len(selected)} of {len(claims)} extracted claims; "
                        "the episode is not an exhaustive paper reproduction.",
                    ],
                )
                store.write("transcript.json", transcript)
                store.write_text("transcript.md", markdown(transcript))
                manifest.update(
                    word_count=transcript.word_count, estimated_minutes=transcript.estimated_minutes
                )
                stage("completed")
                return transcript
            except CancelledError:
                manifest["error"] = "Cancelled at a generation checkpoint."
                stage("cancelled")
                raise
            except KeyboardInterrupt:
                manifest["error"] = "Interrupted. Re-run the same command with --resume."
                stage("interrupted")
                raise
            except Exception as error:
                manifest["error"] = (
                    str(error)
                    if isinstance(error, PipelineError)
                    else "Internal error. Check local installation and checkpoints."
                )
                stage("failed")
                if isinstance(error, ValidationError):
                    raise ContractError(
                        "Final transcript failed validation; no output accepted."
                    ) from None
                raise

    @staticmethod
    def _budgets(total: int, weights: list[int] | None = None) -> list[int]:
        count = math.ceil(total / 450)
        if weights is None:
            base, remainder = divmod(total, count)
            return [base + (i < remainder) for i in range(count)]
        if len(weights) != count or any(weight <= 0 for weight in weights):
            raise ContractError("Each outline segment needs positive evidence weight.")
        # Bounded proportional allocation: preserve the total and avoid tiny segments.
        minimum = min(100, total // count)
        low, high = 0.0, float(total)
        for _ in range(64):
            scale = (low + high) / 2
            if sum(min(450, max(minimum, scale * weight)) for weight in weights) < total:
                low = scale
            else:
                high = scale
        exact = [min(450, max(minimum, high * weight)) for weight in weights]
        budgets = [int(value) for value in exact]
        remaining = total - sum(budgets)
        order = sorted(range(count), key=lambda i: (exact[i] - budgets[i], -i), reverse=True)
        for index in order:
            if remaining and budgets[index] < 450:
                budgets[index] += 1
                remaining -= 1
        if remaining or sum(budgets) != total:
            raise ContractError("Cannot allocate the requested word budget.")
        return budgets

    def _summarize(self, store: RunStore, chunks) -> list[Claim]:
        claims = []
        for chunk in chunks:
            spans = source_spans(chunk)
            if not spans:
                continue
            by_id = {span["id"]: span["text"] for span in spans}

            allowed_ids = frozenset(by_id)

            def validate(result: EvidenceSelection, allowed=allowed_ids) -> None:
                _ids(result.span_ids, allowed)

            result = self._obtain(
                store,
                f"summary_{chunk.id}",
                EvidenceSelection,
                "summarize",
                {
                    "source": {
                        "id": chunk.id,
                        "section": chunk.section,
                        "page": chunk.page,
                        "spans": spans,
                    }
                },
                "Select up to three existing span IDs containing important research evidence. "
                "Prefer whole findings with their methods, numeric results, qualifiers and "
                "limitations. Select zero spans for author metadata, page furniture or fragments "
                "that cannot support a useful research assertion. Return IDs only; never write "
                "a claim, quote, new ID or explanation. Selected text will be copied by the app.",
                validate,
            )
            claims.extend(
                Claim(
                    text=by_id[span_id],
                    quote=by_id[span_id],
                    id=f"{chunk.id}_c{i}",
                    source_id=chunk.id,
                )
                for i, span_id in enumerate(result.span_ids, 1)
            )
        return claims

    def _select(self, store: RunStore, claims: list[Claim]) -> list[Claim]:
        current = claims
        iteration = 0
        # Selection is hierarchical and bounded; it never invents new claims/quotes.
        while len(current) > 24:
            next_claims = []
            for offset in range(0, len(current), 24):
                batch = current[offset : offset + 24]
                limit = max(1, len(batch) // 2)
                allowed = {claim.id for claim in batch}

                def validate(result: Selection, allowed=allowed, limit=limit) -> None:
                    _ids(result.claim_ids, allowed)
                    if len(result.claim_ids) > limit:
                        raise ContractError(f"Select at most {limit} claims.")

                selection = self._obtain(
                    store,
                    f"selection_{iteration}_{offset}",
                    Selection,
                    "select",
                    {"claims": [{"id": c.id, "text": c.text} for c in batch], "max_claims": limit},
                    "Select the most important complementary claims, retaining results, methods, "
                    "uncertainty and limitations when present. Return only existing claim IDs. "
                    "Do not invent or rewrite claims.",
                    validate,
                )
                selected = set(selection.claim_ids)
                next_claims.extend(c for c in batch if c.id in selected)
            current = next_claims
            iteration += 1
        return current

    def _outline(
        self, store: RunStore, config: EpisodeConfig, claims: list[Claim], segment_count: int
    ) -> Outline:
        allowed = {c.id for c in claims}

        def validate(result: Outline) -> None:
            if len(result.segments) != segment_count:
                raise ContractError(f"Return exactly {segment_count} outline segments.")
            for segment in result.segments:
                _ids(segment.claim_ids, allowed)
            if {cid for s in result.segments for cid in s.claim_ids} != allowed:
                raise ContractError("The outline must cover all supplied selected claims.")

        def complete_coverage(value: Outline) -> Outline:
            if len(value.segments) != segment_count:
                return value
            result = value.model_copy(deep=True)
            for segment in result.segments:
                _ids(segment.claim_ids, allowed)
            assigned = {cid for segment in result.segments for cid in segment.claim_ids}
            weights = {claim.id: count_words(claim.quote) for claim in claims}
            for claim in claims:
                if claim.id not in assigned:
                    segment = min(
                        result.segments, key=lambda s: sum(weights[cid] for cid in s.claim_ids)
                    )
                    segment.claim_ids.append(claim.id)
            return result

        return self._obtain(
            store,
            "outline",
            Outline,
            "outline",
            {
                "config": config.model_dump(),
                "segment_count": segment_count,
                "claims": [{"id": c.id, "text": c.text} for c in claims],
            },
            "Plan a coherent introduction, explanation, results/limitations discussion "
            "and conclusion "
            "using exactly the requested number of segments (combine purposes for short episodes). "
            "Cover every supplied claim at least once. Each segment lists only existing claim IDs. "
            "The presenters discuss others' research, never impersonate its authors.",
            validate,
            max_tokens=2000,
            prepare=complete_coverage,
        )

    def _dialogue(
        self,
        store: RunStore,
        config: EpisodeConfig,
        claims: list[Claim],
        outline: Outline,
        budgets: list[int],
        chunks,
    ) -> tuple[list[EpisodeSegment], list[GroundingCheck]]:
        claim_map = {claim.id: claim for claim in claims}
        speakers = config.speakers()
        result = []
        checks = []
        for index, (plan, budget) in enumerate(zip(outline.segments, budgets, strict=True)):
            allowed = set(plan.claim_ids)
            low, high = config.word_bounds(budget)
            segment_context = evidence_context([claim_map[cid] for cid in plan.claim_ids], chunks)

            def validate(
                dialogue: Dialogue,
                allowed=allowed,
                low=low,
                high=high,
                segment_index=index,
                context=segment_context,
            ) -> None:
                if {t.speaker_id for t in dialogue.turns} != {s.id for s in speakers}:
                    raise ContractError(
                        "Every configured speaker must participate; no unknown IDs."
                    )
                scope_issues = []
                for turn_index, turn in enumerate(dialogue.turns):
                    _ids(turn.claim_ids, allowed)
                    for sentence in sentences(turn.text):
                        if sentence in BRIDGES:
                            continue
                        scope_issue = missing_time_scope(
                            sentence, [claim_map[cid].quote for cid in turn.claim_ids]
                        ) or missing_subject_scope(sentence, turn.claim_ids, context)
                        if scope_issue:
                            scope_issues.append(f"Turn {turn_index}: {scope_issue}")
                    if not readable_evidence(turn.text):
                        raise ContractError(
                            f"Turn {turn_index}: use readable prose, with at least four words; "
                            "no isolated acknowledgements or flattened table/formula rows."
                        )
                if scope_issues:
                    raise ContractError("; ".join(dict.fromkeys(scope_issues))[:2400])
                if {cid for t in dialogue.turns for cid in t.claim_ids} != allowed:
                    missing = sorted(allowed - {cid for t in dialogue.turns for cid in t.claim_ids})
                    raise ContractError(
                        "Dialogue must cover all assigned claims; missing IDs: "
                        + ", ".join(missing)
                    )
                words = sum(count_words(t.text) for t in dialogue.turns)
                if not low <= words <= high:
                    raise ContractError(f"Return {low}-{high} spoken words; received {words}.")
                if (
                    segment_index == 0
                    and "synthetic presenters" not in dialogue.turns[0].text.lower()
                ):
                    raise ContractError(
                        "The first turn must explicitly say 'synthetic presenters'."
                    )

            payload = {
                "config": config.model_dump(),
                "speakers": [s.model_dump() for s in speakers],
                "outline": outline.model_dump(),
                "segment_index": index,
                "segment": plan.model_dump(),
                "target_words": budget,
                "min_words": low,
                "max_words": high,
                "claims": [claim_map[cid].model_dump() for cid in plan.claim_ids],
                "source_context": segment_context,
                "previous_segment_ending": [t.model_dump() for t in result[-1].turns[-2:]]
                if result
                else [],
            }
            instructions = (
                "Write only this segment as natural spoken dialogue with all configured speakers. "
                "Use the requested tone, audience and style. Obey the spoken word bounds. "
                "Each turn has speaker_id, text and relevant existing claim_ids, "
                "including questions. "
                "Cover every assigned claim. State only what the evidence supports. "
                "Do not add assumptions, benefits, motivations, methods or numeric claims that "
                "are absent from the evidence. Do not invent general background to fill time. "
                "Expand by explaining the supplied findings/limits, asking careful questions, "
                "or explicitly noting what the paper does not establish. "
                "No music/stage directions, speaker prefixes or author impersonation. "
                "Every turn must contain at least four words of readable prose. "
                "Do not recite symbolic formulas or table rows; quote readable source prose. "
                "Start segment zero with the exact sentence: "
                "'We are synthetic presenters discussing this paper.' "
                "Keep sentences short, with one factual assertion each. Every assertion must "
                "be entailed by its cited source quote. Quote unfamiliar technical details "
                "rather than explaining them using knowledge absent from the evidence. "
                "Resolve subjects from source_context. Name the specific language or "
                "algorithm when describing its properties or benchmark results; do not "
                "use an ambiguous 'it' or attribute a component's results to the library. "
                "Use explicit source nouns for pronoun subjects. Object pronouns are fine "
                "when their referent is named in the sentence. Numeric results must name "
                "the inline source "
                "subsection subject supplied in source_context.claim_subjects. "
                "Preserve every release/version, date and experimental qualification. "
                "Report historical measurements as historical, never as current statistics. "
                "Use only these exact neutral bridges for unsupported framing: "
                "'What does the paper report?', 'Let's look at the reported findings.', "
                "'What limitations do the authors state?', 'Let's continue with the source.', "
                "'That concludes our discussion of this paper.' "
                "Only segment zero opens the show, only the final segment closes it. "
                "Continue from the previous ending without reintroducing the show. "
                "If review_feedback is present, correct every issue from previous_attempt."
                " If previous_invalid_attempt is present, revise that dialogue to satisfy "
                "validation_feedback. For a short draft, expand using additional details in "
                "the supplied evidence; never pad with unsupported background or assumptions."
            )
            segment_claims = tuple(claim_map[cid] for cid in plan.claim_ids)

            def prepare(
                value: Dialogue,
                selected=segment_claims,
                low=low,
                high=high,
                context=segment_context,
            ) -> Dialogue:
                return complete_from_evidence(
                    attribute_source_voice(value, selected),
                    selected,
                    [s.id for s in speakers],
                    low,
                    high,
                    contexts=context,
                )

            # JSON framing and spoken text scale with segment size, not paper size.
            dialogue_tokens = min(4000, max(1800, high * 4 + 400))
            dialogue = self._obtain(
                store,
                f"dialogue_{index:03}_draft",
                Dialogue,
                "dialogue",
                payload,
                instructions,
                validate,
                max_tokens=dialogue_tokens,
                prepare=prepare,
            )
            for revision in range(3):
                evidence_payload = review_payload(
                    dialogue, [claim_map[cid] for cid in plan.claim_ids], chunks
                )
                verdicts = []
                batches = review_batches(evidence_payload)
                for batch_index, packet in enumerate(batches):
                    name = f"review_{index:03}_{revision}"
                    if len(batches) > 1:
                        name += f"_batch{batch_index:03}"
                    batch_review = self._obtain(
                        store,
                        name,
                        ReviewSelection,
                        "review",
                        packet,
                        REVIEW_INSTRUCTIONS,
                        lambda response, packet=packet: materialize_review(response, packet),
                        max_tokens=2000,
                        provider=self.reviewer,
                    )
                    verdicts.extend(materialize_review(batch_review, packet).verdicts)
                review = SentenceReview(verdicts=verdicts)
                validate_review(review, evidence_payload)
                feedback = issues(review)
                if not feedback:
                    break
                if revision == 2:
                    raise ContractError(
                        f"Segment {index + 1} failed evidence review after two revisions. "
                        "Review the source and use a new run or a more capable model."
                    )
                try:
                    repaired = prepare(remove_rejected_sentences(dialogue, review))
                    validate(repaired)
                    if dialogue_digest(repaired) == dialogue_digest(dialogue):
                        repaired = None
                except (ContractError, ValidationError):
                    repaired = None
                if repaired is not None:
                    store.write(
                        f"checkpoints/local_repair_{index:03}_{revision}.json",
                        {
                            "method": "remove rejected sentences; "
                            "complete with attributed evidence",
                            "input_sha256": dialogue_digest(dialogue),
                            "output_sha256": dialogue_digest(repaired),
                            "removed": feedback,
                            "dialogue": repaired.model_dump(),
                        },
                    )
                    dialogue = repaired
                    continue
                payload = {
                    **payload,
                    "previous_attempt": dialogue.model_dump(),
                    "review_feedback": {"issues": feedback},
                }
                dialogue = self._obtain(
                    store,
                    f"dialogue_{index:03}_revised_{revision}",
                    Dialogue,
                    "dialogue",
                    payload,
                    instructions,
                    validate,
                    max_tokens=dialogue_tokens,
                    prepare=prepare,
                )
            store.write(f"checkpoints/dialogue_{index:03}.json", dialogue)
            checks.append(
                GroundingCheck(
                    dialogue_sha256=dialogue_digest(dialogue),
                    reviewer=self.reviewer.name,
                    model=self.reviewer.model,
                    verdicts=review.verdicts,
                )
            )
            result.append(
                EpisodeSegment(title=plan.title, target_words=budget, turns=dialogue.turns)
            )
        return result, checks
