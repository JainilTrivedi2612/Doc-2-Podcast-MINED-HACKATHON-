import copy

import pytest

from doc2podcast.errors import ContractError
from doc2podcast.grounding import (
    attribute_source_voice,
    complete_from_evidence,
    dialogue_digest,
    evidence_context,
    issues,
    materialize_review,
    missing_subject_scope,
    missing_time_scope,
    readable_evidence,
    review_batches,
    review_payload,
    sentences,
    source_spans,
    units,
    validate_review,
    verify_checks,
)
from doc2podcast.models import (
    Claim,
    Dialogue,
    EvidenceSpan,
    GroundingCheck,
    ReviewSelection,
    SentenceReview,
    SourceChunk,
    Turn,
)


@pytest.fixture
def example():
    text = (
        "All data are synthetic. The simulated sensor group used 18% less water. "
        "No field measurements were collected. Performance across climates is not established."
    )
    source = SourceChunk(id="src_0001", section="Results", page=1, text=text)
    claim = Claim(id="src_0001_c1", source_id=source.id, text=text, quote=text)
    dialogue = Dialogue(
        turns=[
            Turn(
                speaker_id="host",
                text="We are synthetic presenters discussing this paper.",
                claim_ids=[claim.id],
            ),
            Turn(
                speaker_id="guest_1",
                text="The simulated sensor group used 18% less water.",
                claim_ids=[claim.id],
            ),
        ]
    )
    packet = review_payload(dialogue, [claim], [source])
    review = SentenceReview.model_validate(
        {
            "verdicts": [
                {
                    "sentence_id": "t0s0",
                    "verdict": "nonfactual",
                    "evidence": [],
                    "reason": "Disclosure.",
                },
                {
                    "sentence_id": "t1s0",
                    "verdict": "supported",
                    "evidence": [
                        {
                            "source_id": source.id,
                            "quote": "The simulated sensor group used 18% less water.",
                        }
                    ],
                    "reason": "Direct numerical result with simulation scope preserved.",
                },
            ]
        }
    )
    return dialogue, [claim], [source], packet, review


def test_complete_sentence_evidence_and_digest(example):
    dialogue, claims, sources, packet, review = example
    validate_review(review, packet)
    check = GroundingCheck(
        dialogue_sha256=dialogue_digest(dialogue),
        reviewer="groq",
        model="independent-reviewer",
        verdicts=review.verdicts,
    )
    verify_checks([dialogue], claims, sources, [check])
    changed = dialogue.model_copy(deep=True)
    changed.turns[1].text += " Sensors were perfectly accurate."
    with pytest.raises(ContractError, match="changed"):
        verify_checks([changed], claims, sources, [check])


@pytest.mark.parametrize(
    ("quote", "spoken", "scope"),
    [
        ("As of release 2.4, coverage was 47%.", "Coverage is 47%.", "2.4"),
        ("In 2012, the solver ran 3 times faster.", "The solver ran 3 times faster.", "2012"),
        ("During 2018, the library had 12 contributors.", "It had 12 contributors.", "2018"),
    ],
)
def test_historical_scope_cannot_be_dropped_even_if_reviewer_accepts(quote, spoken, scope):
    source = SourceChunk(id="source", section="Results", page=1, text=quote)
    claim = Claim(id="claim", source_id=source.id, text=quote, quote=quote)
    dialogue = Dialogue(
        turns=[
            Turn(speaker_id="host", text="What does the paper report?", claim_ids=[claim.id]),
            Turn(speaker_id="guest_1", text=spoken, claim_ids=[claim.id]),
        ]
    )
    packet = review_payload(dialogue, [claim], [source])
    selection = ReviewSelection.model_validate(
        {
            "verdicts": [
                {
                    "sentence_id": "t0s0",
                    "verdict": "nonfactual",
                    "evidence_ids": [],
                    "reason": "Permitted transition.",
                },
                {
                    "sentence_id": "t1s0",
                    "verdict": "supported",
                    "evidence_ids": [claim.id],
                    "reason": "Incorrectly accepted by critic.",
                },
            ]
        }
    )
    review = materialize_review(selection, packet)
    assert review.verdicts[1].verdict == "unsupported"
    assert scope in review.verdicts[1].reason
    review.verdicts[1].verdict = "supported"
    review.verdicts[1].evidence = [EvidenceSpan(source_id=source.id, quote=quote)]
    with pytest.raises(ContractError, match="qualification"):
        validate_review(review, packet)


def test_temporal_scope_allows_explicit_versions_and_ignores_reference_years():
    assert (
        missing_time_scope(
            "Release v2.4 had 47% coverage.", ["As of release 2.4, coverage was 47%."]
        )
        is None
    )
    assert (
        missing_time_scope(
            "The solver ran 3 times faster in 2012.", ["In 2012, the solver ran 3 times faster."]
        )
        is None
    )
    assert (
        missing_time_scope(
            "The solver ran 3 times faster.", ["The solver ran 3 times faster (Example, 2012). "]
        )
        is None
    )


def test_review_batch_retains_spoken_antecedents_across_boundaries(example):
    dialogue, claims, sources, _, _ = example
    dialogue.turns.append(
        Turn(speaker_id="host", text="It used less water in simulation.", claim_ids=[claims[0].id])
    )
    packets = review_batches(review_payload(dialogue, claims, sources), max_sentences=2)
    assert len(packets) == 2
    assert packets[1]["preceding_dialogue"] == [dialogue.turns[0].text, dialogue.turns[1].text]


def test_inline_benchmark_subject_must_survive_sentence_selection():
    quote = "Updating cached state gave a 2 times improvement over the baseline."
    source = SourceChunk(
        id="s",
        section="Benchmarks",
        page=1,
        text="Solver A. " + quote + "\nSolver B. A different implementation was used.",
    )
    claim = Claim(id="c", source_id="s", text=quote, quote=quote)
    contexts = evidence_context([claim], [source])
    assert missing_subject_scope(quote, [claim.id], contexts) is not None
    assert (
        missing_subject_scope(
            "Solver A gave a 2 times improvement over the baseline.", [claim.id], contexts
        )
        is None
    )
    assert (
        missing_subject_scope(
            "Solver B gave a 2 times improvement over the baseline.", [claim.id], contexts
        )
        is not None
    )


@pytest.mark.parametrize(
    "text",
    [
        "It has a consistent interface.",
        "Thanks to its design, it is interactive.",
        "They benchmarked the library.",
    ],
)
def test_factual_pronouns_require_an_explicit_subject(text):
    assert missing_subject_scope(text, [], []) is not None


@pytest.mark.parametrize("unsafe", [False, True])
def test_length_repair_preserves_benchmark_subject_and_skips_ambiguous_quotes(unsafe):
    quote = (
        "Thanks to its cached state, it is faster in the reported experiment."
        if unsafe
        else "Updating cached state gave a 2 times improvement over the baseline."
    )
    source = SourceChunk(id="s", section="Results", page=1, text="Solver A. " + quote)
    claim = Claim(id="c", source_id="s", text=quote, quote=quote)
    dialogue = Dialogue(
        turns=[
            Turn(
                speaker_id="host",
                text="Here is a careful summary of the tested system and source evidence.",
                claim_ids=[claim.id],
            ),
            Turn(
                speaker_id="guest_1",
                text="More details follow from the reported experiment.",
                claim_ids=[claim.id],
            ),
        ]
    )
    contexts = evidence_context([claim], [source])
    repaired = complete_from_evidence(dialogue, [claim], ["host", "guest_1"], 30, 100, contexts)
    if unsafe:
        assert repaired == dialogue
    else:
        assert len(repaired.turns) == 3
        assert "write about Solver A" in repaired.turns[-1].text
        assert missing_subject_scope(repaired.turns[-1].text, [claim.id], contexts) is None


def test_named_referent_can_be_followed_by_an_object_pronoun():
    assert (
        missing_subject_scope(
            "The authors used the Delta dataset, describing it as compact.", [], []
        )
        is None
    )


def test_presenter_signoff_is_not_rewritten_as_an_author_claim(example):
    dialogue, claims, *_ = example
    dialogue.turns[-1].text = "That concludes our discussion of this paper."
    assert attribute_source_voice(dialogue, claims).turns[-1].text == dialogue.turns[-1].text


def test_contact_blocks_are_not_offered_as_narration_evidence():
    source = SourceChunk(
        id="contact",
        section="Authors",
        page=1,
        text="Alice Example ALICE@EXAMPLE.ORG Bob Example BOB@EXAMPLE.ORG Example Lab.",
    )
    assert source_spans(source) == []
    assert "ALICE@EXAMPLE.ORG" in source.text


@pytest.mark.parametrize("variant", ["missing", "duplicate", "unknown"])
def test_review_cannot_omit_or_double_count_sentences(example, variant):
    _, _, _, packet, review = example
    if variant == "missing":
        review.verdicts.pop()
    if variant == "duplicate":
        review.verdicts.append(review.verdicts[0])
    if variant == "unknown":
        review.verdicts[0].sentence_id = "invented"
    with pytest.raises(ContractError, match="every sentence"):
        validate_review(review, packet)


@pytest.mark.parametrize(
    "text",
    [
        "The model assumes perfect sensors.",
        "Synthetic data were chosen to protect participant privacy.",
        "Why did the system save 90% of water?",
    ],
)
def test_unsupported_assertions_cannot_be_hidden_as_framing(example, text):
    _, _, _, packet, review = example
    packet = copy.deepcopy(packet)
    packet["sentences"][0]["text"] = text
    with pytest.raises(ContractError, match="neutral bridges"):
        validate_review(review, packet)


@pytest.mark.parametrize(
    "text",
    [
        "The sensor group saved 81% of water.",
        "The sensor group used 18% less water across 500 farms.",
    ],
)
def test_numeric_inventions_rejected_even_when_reviewer_says_supported(example, text):
    _, _, _, packet, review = example
    packet["sentences"][1]["text"] = text
    with pytest.raises(ContractError, match="number or percentage"):
        validate_review(review, packet)


@pytest.mark.parametrize("variant", ["missing", "wrong_source", "invented_quote"])
def test_supported_label_requires_real_cited_evidence(example, variant):
    _, _, _, packet, review = example
    if variant == "missing":
        review.verdicts[1].evidence = []
    if variant == "wrong_source":
        review.verdicts[1].evidence[0].source_id = "other_source"
    if variant == "invented_quote":
        review.verdicts[1].evidence[0].quote = "Measurements were collected from 500 actual farms."
    with pytest.raises(ContractError):
        validate_review(review, packet)


@pytest.mark.parametrize("status", ["unsupported", "uncertain"])
def test_unresolved_sentence_blocks_downstream_audio(example, status):
    dialogue, claims, sources, _, review = example
    review.verdicts[1].verdict = status
    review.verdicts[1].evidence = []
    assert len(issues(review)) == 1
    check = GroundingCheck(
        dialogue_sha256=dialogue_digest(dialogue),
        reviewer="groq",
        model="critic",
        verdicts=review.verdicts,
    )
    with pytest.raises(ContractError, match="audio gate"):
        verify_checks([dialogue], claims, sources, [check])


def test_legacy_or_partial_report_cannot_pass_gate(example):
    dialogue, claims, sources, _, _ = example
    with pytest.raises(ContractError, match="Every segment"):
        verify_checks([dialogue], claims, sources, [])


def test_sentence_splitting_preserves_numbers_and_all_text():
    text = "The score is 28.4 BLEU. No field data were collected. Why?"
    assert sentences(text) == ["The score is 28.4 BLEU.", "No field data were collected.", "Why?"]
    assert " ".join(sentences(text)) == text


def test_review_context_includes_neighboring_qualifications(example):
    _, _, _, packet, _ = example
    context = packet["source_context"][0]["excerpts"][0]
    assert "synthetic" in context and "No field measurements" in context
    assert len(units(example[0])) == 2


def test_source_spans_are_bounded_exact_substrings_and_keep_uncertainty():
    source = SourceChunk(
        id="src_0001",
        section="Results",
        page=1,
        text="Under these simulation assumptions, the effect may be small. "
        + "This long scientific sentence contains important qualifications " * 40,
    )
    spans = source_spans(source)
    assert spans and all(12 <= len(span["text"]) <= 600 for span in spans)
    assert all(span["text"] in source.text for span in spans)
    assert "may be small" in spans[0]["text"]
    assert len({span["id"] for span in spans}) == len(spans)


def test_presenters_do_not_claim_source_authorship(example):
    dialogue, claims, _, _, _ = example
    source_quote = "We trained our model using a synthetic dataset."
    claims[0].quote = source_quote
    claims[0].text = source_quote
    dialogue.turns[1].text = source_quote
    corrected = attribute_source_voice(dialogue, claims)
    assert corrected.turns[1].text == f"The authors write: “{source_quote}”"
    assert corrected.turns[0].text == dialogue.turns[0].text
    assert dialogue.turns[1].text == source_quote  # No mutation of the raw model response.


def test_first_person_paraphrase_is_attributed_but_not_presented_as_verbatim(example):
    dialogue, claims, _, _, _ = example
    dialogue.turns[1].text = "Our simulation tested a sensor system."
    corrected = attribute_source_voice(dialogue, claims)
    assert corrected.turns[1].text.startswith("According to the paper,")
    assert "their simulation" in corrected.turns[1].text
    assert "The authors write:" not in corrected.turns[1].text


def test_short_draft_uses_only_bounded_source_quotations_not_invented_padding(example):
    dialogue, claims, _, _, _ = example
    dialogue.turns[0].text = " ".join(["discussion"] * 15)
    dialogue.turns[1].text = " ".join(["context"] * 15)
    completed = complete_from_evidence(dialogue, claims, ["host", "guest_1"], 50, 110)
    words = sum(len(turn.text.split()) for turn in completed.turns)
    assert 50 <= words <= 110
    assert len(completed.turns) == len(dialogue.turns) + 1
    assert completed.turns[-1].text == f"The authors write: “{claims[0].quote}”"
    assert completed.turns[-1].claim_ids == [claims[0].id]
    assert len(dialogue.turns) == 2


def test_empty_or_already_quoted_draft_is_not_padded(example):
    dialogue, claims, _, _, _ = example
    dialogue.turns[0].text = "Short."
    dialogue.turns[1].text = "Empty."
    assert complete_from_evidence(dialogue, claims, ["host", "guest_1"], 50, 110) == dialogue
    dialogue.turns[1].text = claims[0].quote
    low = sum(len(turn.text.split()) for turn in dialogue.turns) + 5
    assert complete_from_evidence(dialogue, claims, ["host", "guest_1"], low, low + 80) == dialogue


def test_batched_reviews_cover_every_sentence_and_keep_qualifiers(example):
    _, _, _, packet, review = example
    batches = review_batches(packet, max_sentences=1)
    assert len(batches) == 2
    ids = [unit["sentence_id"] for batch in batches for unit in batch["sentences"]]
    assert ids == [unit["sentence_id"] for unit in packet["sentences"]]
    for batch in batches:
        subset = SentenceReview(
            verdicts=[
                verdict
                for verdict in review.verdicts
                if verdict.sentence_id in {u["sentence_id"] for u in batch["sentences"]}
            ]
        )
        validate_review(subset, batch)
        assert "No field measurements" in batch["source_context"][0]["excerpts"][0]


def test_batches_do_not_send_unrelated_evidence(example):
    _, claims, _, packet, _ = example
    packet = copy.deepcopy(packet)
    packet["claims"].append({**claims[0].model_dump(), "id": "unrelated", "source_id": "other"})
    packet["source_context"].append(
        {"source_id": "other", "page": 2, "excerpts": ["Unrelated scientific source material."]}
    )
    for batch in review_batches(packet):
        assert {source["source_id"] for source in batch["source_context"]} == {"src_0001"}
        assert {claim["id"] for claim in batch["claims"]} == {"src_0001_c1"}


def test_individually_oversized_sentence_fails_instead_of_dropping_context(example):
    _, _, _, packet, _ = example
    with pytest.raises(ContractError, match="too much evidence"):
        review_batches(packet, max_bytes=10)


@pytest.mark.parametrize(
    "text",
    [
        "N dmodel dff h dk dv Pdrop 6 512 2048 8 64 64 0.1 0.1 "
        "100K 4.92 25.8 65 1 512 512 5.29 24.9",
        "Layer Type Complexity per Layer Sequential Maximum Path Length Operations "
        "Self-Attention O(n2 · d) O(1) O(1) Recurrent O(n · d2) O(n) O(n) "
        "Convolutional O(k · n · d2) O(1) O(logk(n)) Self-Attention O(r · n · d) O(1) O(n/r)",
    ],
)
def test_table_and_formula_dumps_are_not_narration_candidates(text):
    assert not readable_evidence(text)
    chunk = SourceChunk(id="src_0001", section="Table", page=1, text=text)
    assert source_spans(chunk) == []


def test_prose_with_scientific_numbers_is_preserved():
    assert readable_evidence("The model achieved 28.4 BLEU after 3.5 days of training.")
    assert readable_evidence(
        "Recurrent layers require O(n) sequential operations for this comparison."
    )


def test_review_ids_copy_source_quotes_and_cannot_invent_evidence(example):
    _, claims, _, packet, _ = example
    selected = ReviewSelection.model_validate(
        {
            "verdicts": [
                {
                    "sentence_id": "t0s0",
                    "verdict": "nonfactual",
                    "evidence_ids": [],
                    "reason": "Disclosure.",
                },
                {
                    "sentence_id": "t1s0",
                    "verdict": "supported",
                    "evidence_ids": [claims[0].id],
                    "reason": "Source supports the simulated result.",
                },
            ]
        }
    )
    actual = materialize_review(selected, packet)
    assert actual.verdicts[1].evidence[0].quote == claims[0].quote
    selected.verdicts[1].evidence_ids = ["invented"]
    with pytest.raises(ContractError, match="cited claim_ids"):
        materialize_review(selected, packet)


def test_review_ids_reject_unknown_sentences_and_duplicate_evidence(example):
    _, claims, _, packet, _ = example
    selected = ReviewSelection.model_validate(
        {
            "verdicts": [
                {
                    "sentence_id": "unknown",
                    "verdict": "supported",
                    "evidence_ids": [claims[0].id],
                    "reason": "Source.",
                },
            ]
        }
    )
    with pytest.raises(ContractError, match="unknown sentence"):
        materialize_review(selected, packet)
    selected.verdicts[0].sentence_id = "t1s0"
    selected.verdicts[0].evidence_ids *= 2
    with pytest.raises(ContractError, match="distinct evidence"):
        materialize_review(selected, packet)
