"""Complete sentence coverage and evidence validation, independent of reviewer prose."""

from __future__ import annotations

import hashlib
import json
import re

from doc2podcast.errors import ContractError
from doc2podcast.models import (
    Claim,
    Dialogue,
    GroundingCheck,
    ReviewSelection,
    SentenceReview,
    SourceChunk,
    Turn,
    count_words,
    normalize,
)

# Only these non-research sentences can bypass factual evidence. Questions containing
# invented premises, or an arbitrary assertion labelled "nonfactual", cannot bypass review.
BRIDGES = {
    "We are synthetic presenters discussing this paper.",
    "What does the paper report?",
    "Let's look at the reported findings.",
    "What limitations do the authors state?",
    "Let's continue with the source.",
    "That concludes our discussion of this paper.",
}


def dialogue_digest(dialogue: Dialogue) -> str:
    return hashlib.sha256(
        json.dumps(dialogue.model_dump(mode="json"), sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def sentences(text: str) -> list[str]:
    """Conservative boundaries: no text is discarded; decimal points remain intact."""
    return [
        part.strip()
        for part in re.split(r'(?<=[.!?])\s+(?=[A-Z0-9“"\'])', text.strip())
        if part.strip()
    ]


def source_spans(chunk: SourceChunk) -> list[dict]:
    spans = []
    for sentence in sentences(normalize(chunk.text)):
        while sentence:
            end = len(sentence)
            if end > 600:
                end = sentence.rfind(" ", 300, 600)
                if end < 0:
                    end = 600
            text = sentence[:end].strip()
            if len(text) >= 12:
                spans.append({"id": f"{chunk.id}_s{len(spans)}", "text": text})
            sentence = sentence[end:].strip()
    return [span for span in spans if readable_evidence(span["text"])]


def readable_evidence(text: str) -> bool:
    """Conservatively exclude obvious flattened tables/formula dumps from narration.

    The unfiltered PDF text is retained in Paper; this is not a table understanding model.
    """
    tokens = text.split()
    if len(tokens) < 4:
        return False
    prose_words = re.findall(r"[A-Za-z]{3,}", text)
    numeric = sum(bool(re.fullmatch(r"[\d.,%+−–-]+", token)) for token in tokens)
    math_symbols = len(re.findall(r"[()·√^=∈∑Σ_]", text))
    return (
        len(prose_words) / len(tokens) >= 0.55
        and numeric / len(tokens) <= 0.25
        and math_symbols / len(tokens) <= 0.35
    )


def attribute_source_voice(dialogue: Dialogue, claims: list[Claim]) -> Dialogue:
    """Keep first-person research statements inside attributed source quotations."""
    by_id = {claim.id: claim for claim in claims}
    result = dialogue.model_copy(deep=True)
    for turn in result.turns:
        parts = []
        for sentence in sentences(turn.text):
            first_person = re.search(r"\b(?:we|our|us|I|my)\b", sentence, re.IGNORECASE)
            disclosure = sentence.startswith("We are synthetic presenters")
            attributed = sentence.startswith(("The authors write:", "The paper states:"))
            if first_person and not disclosure and not attributed:
                if any(
                    normalize(sentence) in normalize(by_id[cid].quote)
                    for cid in turn.claim_ids
                    if cid in by_id
                ):
                    sentence = f"The authors write: “{sentence}”"
                else:
                    replacements = {
                        "we": "the authors",
                        "our": "their",
                        "us": "them",
                        "i": "the author",
                        "my": "their",
                    }
                    sentence = re.sub(
                        r"\b(?:we|our|us|I|my)\b",
                        lambda match, words=replacements: words[match.group().lower()],
                        sentence,
                        flags=re.IGNORECASE,
                    )
                    sentence = "According to the paper, " + sentence
            parts.append(sentence)
        turn.text = " ".join(parts)
    return result


def units(dialogue: Dialogue) -> list[dict]:
    return [
        {"sentence_id": f"t{i}s{j}", "text": sentence, "claim_ids": turn.claim_ids}
        for i, turn in enumerate(dialogue.turns)
        for j, sentence in enumerate(sentences(turn.text))
    ]


def complete_from_evidence(
    dialogue: Dialogue, claims: list[Claim], speaker_ids: list[str], low: int, high: int
) -> Dialogue:
    """Repair modest length shortfalls with bounded, explicitly attributed source quotations.

    Never invent background, repeat an already quoted passage or rescue an empty draft.
    The resulting text still undergoes complete independent sentence review.
    """
    result = dialogue.model_copy(deep=True)
    words = sum(count_words(turn.text) for turn in result.turns)
    used = {cid for turn in result.turns for cid in turn.claim_ids}
    missing = {claim.id for claim in claims} - used
    if (words >= low and not missing) or words < low * 0.6:
        return result
    existing = normalize(" ".join(turn.text for turn in result.turns))
    candidates = [
        claim
        for claim in claims
        if normalize(claim.quote) not in existing and readable_evidence(claim.quote)
    ]
    candidates.sort(
        key=lambda claim: (
            claim.id not in missing,
            abs(count_words(claim.quote) + 4 - (low - words)),
        )
    )
    added = 0
    for claim in candidates:
        if len(result.turns) >= 60:
            break
        text = f"The authors write: “{normalize(claim.quote)}”"
        if words + count_words(text) > high:
            continue
        speaker = min(
            speaker_ids,
            key=lambda sid: sum(count_words(t.text) for t in result.turns if t.speaker_id == sid),
        )
        position = len(result.turns)
        if result.turns[-1].text == "That concludes our discussion of this paper.":
            position -= 1
        result.turns.insert(position, Turn(speaker_id=speaker, text=text, claim_ids=[claim.id]))
        words += count_words(text)
        added += 1
        missing.discard(claim.id)
        if (words >= low and not missing) or added == 3:
            break
    return result


def numeric_tokens(text: str) -> set[str]:
    return {
        re.sub(r"[\s,]", "", number).lower()
        for number in re.findall(r"(?<![\w.])\d+(?:[.,]\d+)*(?:\s*%)?", text)
    }


def review_payload(dialogue: Dialogue, claims: list[Claim], chunks: list[SourceChunk]) -> dict:
    by_source = {source.id: source for source in chunks}
    contexts = {}
    for claim in claims:
        source = by_source[claim.source_id]
        text, quote = normalize(source.text), normalize(claim.quote)
        start = text.find(quote)
        if start < 0:
            raise ContractError("Claim quotation is missing from its source.")
        # Include surrounding qualifications, not just the selected positive result.
        context = text[max(0, start - 350) : start + len(quote) + 350]
        contexts.setdefault(source.id, []).append(context)
    return {
        "sentences": units(dialogue),
        "claims": [c.model_dump() for c in claims],
        "source_context": [
            {"source_id": key, "page": by_source[key].page, "excerpts": list(dict.fromkeys(value))}
            for key, value in contexts.items()
        ],
        "permitted_nonfactual_sentences": sorted(BRIDGES),
    }


def materialize_review(selection: ReviewSelection, payload: dict) -> SentenceReview:
    """Copy immutable source quotes selected by the independent reviewer."""
    claims = {claim["id"]: claim for claim in payload["claims"]}
    sentences_by_id = {unit["sentence_id"]: unit for unit in payload["sentences"]}
    verdicts = []
    for item in selection.verdicts:
        sentence = sentences_by_id.get(item.sentence_id)
        if sentence is None:
            raise ContractError("Review contains an unknown sentence ID.")
        if len(set(item.evidence_ids)) != len(item.evidence_ids) or not set(
            item.evidence_ids
        ) <= set(sentence["claim_ids"]):
            raise ContractError(
                f"Sentence {item.sentence_id}: select distinct evidence IDs "
                "only from its cited claim_ids."
            )
        verdicts.append(
            {
                "sentence_id": item.sentence_id,
                "verdict": item.verdict,
                "reason": item.reason,
                "evidence": [
                    {"source_id": claims[cid]["source_id"], "quote": claims[cid]["quote"]}
                    for cid in item.evidence_ids
                ],
            }
        )
    result = SentenceReview.model_validate({"verdicts": verdicts})
    validate_review(result, payload)
    return result


def validate_review(review: SentenceReview, payload: dict) -> None:
    expected = {unit["sentence_id"]: unit for unit in payload["sentences"]}
    ids = [item.sentence_id for item in review.verdicts]
    if len(ids) != len(set(ids)) or set(ids) != expected.keys():
        raise ContractError("Review must cover every sentence exactly once with no unknown IDs.")
    claims = {claim["id"]: claim for claim in payload["claims"]}
    contexts = {item["source_id"]: item["excerpts"] for item in payload["source_context"]}
    for item in review.verdicts:
        sentence = expected[item.sentence_id]
        if item.verdict == "nonfactual":
            if sentence["text"] not in BRIDGES or item.evidence:
                raise ContractError("Only enumerated neutral bridges can be labelled nonfactual.")
        elif item.verdict == "supported":
            if not item.evidence:
                raise ContractError("Supported sentences require exact source evidence.")
            allowed = {claims[cid]["source_id"] for cid in sentence["claim_ids"]}
            for span in item.evidence:
                if span.source_id not in allowed or not any(
                    normalize(span.quote) in text for text in contexts.get(span.source_id, [])
                ):
                    raise ContractError(
                        f"Sentence {item.sentence_id}: evidence source_id must be cited by this "
                        "sentence and quote must be a contiguous exact substring of that "
                        "source_context excerpt; no paraphrases, corrections or ellipses."
                    )
            evidence_numbers = numeric_tokens(" ".join(e.quote for e in item.evidence))
            if not numeric_tokens(sentence["text"]) <= evidence_numbers:
                raise ContractError("A spoken number or percentage is absent from its evidence.")


def review_batches(payload: dict, max_sentences: int = 6, max_bytes: int = 14000) -> list[dict]:
    """Bound reviewer input without dropping qualifications or unreviewed sentences."""
    claims = {claim["id"]: claim for claim in payload["claims"]}

    def project(selected):
        ids = {cid for unit in selected for cid in unit["claim_ids"]}
        sources = {claims[cid]["source_id"] for cid in ids}
        return {
            **payload,
            "sentences": selected,
            "claims": [claim for claim in payload["claims"] if claim["id"] in ids],
            "source_context": [
                item for item in payload["source_context"] if item["source_id"] in sources
            ],
        }

    batches, current = [], []
    for unit in payload["sentences"]:
        candidate = project([*current, unit])
        if current and (
            len(current) >= max_sentences or len(json.dumps(candidate).encode()) > max_bytes
        ):
            batches.append(project(current))
            current = []
        current.append(unit)
        if len(json.dumps(project(current)).encode()) > max_bytes * 1.5:
            raise ContractError(
                "One sentence cites too much evidence; shorten its source references."
            )
    if current:
        batches.append(project(current))
    return batches


def issues(review: SentenceReview) -> list[dict]:
    return [
        {"sentence_id": v.sentence_id, "reason": v.reason}
        for v in review.verdicts
        if v.verdict in {"unsupported", "uncertain"}
    ]


def remove_rejected_sentences(dialogue: Dialogue, review: SentenceReview) -> Dialogue:
    rejected = {
        item.sentence_id for item in review.verdicts if item.verdict in {"unsupported", "uncertain"}
    }
    turns = []
    for i, turn in enumerate(dialogue.turns):
        kept = [text for j, text in enumerate(sentences(turn.text)) if f"t{i}s{j}" not in rejected]
        if kept:
            turns.append(
                Turn(speaker_id=turn.speaker_id, text=" ".join(kept), claim_ids=turn.claim_ids)
            )
    return Dialogue(turns=turns)


def verify_checks(
    dialogues: list[Dialogue],
    claims: list[Claim],
    chunks: list[SourceChunk],
    checks: list[GroundingCheck],
) -> None:
    if len(checks) != len(dialogues):
        raise ContractError("Every segment needs a complete grounding report.")
    for dialogue, check in zip(dialogues, checks, strict=True):
        if check.dialogue_sha256 != dialogue_digest(dialogue):
            raise ContractError("Transcript changed after grounding review; review it again.")
        payload = review_payload(dialogue, claims, chunks)
        validate_review(SentenceReview(verdicts=check.verdicts), payload)
        if issues(SentenceReview(verdicts=check.verdicts)):
            raise ContractError("Unsupported or uncertain sentences cannot pass the audio gate.")


REVIEW_INSTRUCTIONS = (
    "Independently verify EVERY sentence against ORIGINAL source excerpts, never against "
    "claim text alone. Return exactly one verdict for each sentence_id, including questions. "
    "A supported verdict means ALL factual clauses, causal links, assumptions, motivations, "
    "quantities, units, comparisons, populations, uncertainty and scope are entailed by the "
    "specific cited source evidence. For supported verdicts select existing claim IDs in "
    "evidence_ids, ONLY from that sentence's claim_ids. The application copies their exact "
    "quotes; do not generate quotations or new IDs. Verify each selected quote against "
    "source_context and surrounding qualifications. The selected quotes must support all "
    "clauses; nearby context may qualify or contradict them but cannot replace missing "
    "evidence. For unsupported, uncertain or nonfactual verdicts use empty evidence_ids. "
    "A generally true or plausible statement is still unsupported when this paper does not "
    "state it. Do not fill gaps with world knowledge. Preserve simulation versus observation, "
    "correlation versus causation, proposed versus proven, and experiment-specific scope. "
    "Inspect every clause even if another clause is supported. Questions with invented "
    "premises are unsupported. Mark uncertain when support is ambiguous; this blocks export. "
    "Nonfactual is allowed ONLY for the enumerated neutral bridge sentences, with no evidence. "
    "Everything else needs evidence, even statements about missing details. Never omit a sentence."
)
