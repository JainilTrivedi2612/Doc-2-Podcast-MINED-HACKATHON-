import json

import pytest
from filelock import FileLock

from doc2podcast.errors import ContractError, InputError, ProviderError
from doc2podcast.models import EpisodeConfig, Transcript
from doc2podcast.pipeline import Pipeline
from tests.fakes import FixtureProvider


def test_real_pdf_to_validated_transcript(research_pdf, tmp_path):
    provider = FixtureProvider()
    config = EpisodeConfig(
        target_words=950,
        guests=["Sam", "Riley"],
        tone="analytical",
        audience="students",
        style="panel",
    )
    run = tmp_path / "run"
    transcript = Pipeline(provider).run(research_pdf, config, run)
    assert transcript.word_count == 950
    assert len(transcript.segments) == 3
    assert transcript.config == config
    assert Transcript.model_validate_json((run / "transcript.json").read_text()) == transcript
    assert {c.page for c in transcript.paper.chunks} == {1, 2}
    assert "EXCLUDED CITATION" not in (run / "transcript.json").read_text()
    assert "Source evidence" in (run / "transcript.md").read_text()
    assert "not its authors" in (run / "transcript.md").read_text()
    manifest = json.loads((run / "manifest.json").read_text())
    assert manifest["status"] == "completed"
    assert manifest["word_count"] == 950
    assert manifest["usage"]["requests"] == len(provider.calls)


def test_resume_reuses_valid_checkpoints(research_pdf, tmp_path):
    class FailingProvider(FixtureProvider):
        def generate(self, schema, purpose, payload, instructions, max_tokens):
            if purpose == "dialogue" and payload["segment_index"] == 1:
                raise ProviderError("Simulated temporary outage.")
            return super().generate(schema, purpose, payload, instructions, max_tokens)

    run = tmp_path / "resumable"
    config = EpisodeConfig(target_words=900)
    with pytest.raises(ProviderError, match="outage"):
        Pipeline(FailingProvider()).run(research_pdf, config, run)
    assert (run / "checkpoints/dialogue_000.json").exists()
    assert json.loads((run / "manifest.json").read_text())["status"] == "failed"
    provider = FixtureProvider()
    transcript = Pipeline(provider).run(research_pdf, config, run, resume=True)
    assert transcript.word_count == 900
    assert [purpose for purpose, _ in provider.calls] == ["dialogue", "review"]
    assert transcript.usage.requests > len(provider.calls)


def test_complete_resume_is_offline_and_idempotent(research_pdf, tmp_path):
    run = tmp_path / "run"
    config = EpisodeConfig(target_words=300)
    initial = Pipeline(FixtureProvider()).run(research_pdf, config, run)
    provider = FixtureProvider()
    resumed = Pipeline(provider).run(research_pdf, config, run, resume=True)
    assert resumed == initial
    assert provider.calls == [] and provider.checked == 0


def test_changed_config_and_source_cannot_reuse_run(research_pdf, tmp_path, pdf_factory):
    run = tmp_path / "run"
    config = EpisodeConfig(target_words=300)
    Pipeline(FixtureProvider()).run(research_pdf, config, run)
    with pytest.raises(InputError, match="changed"):
        Pipeline(FixtureProvider()).run(research_pdf, EpisodeConfig(target_words=500), run, True)
    other = pdf_factory(
        ["A different source paper contains different study results and limitations."], "other.pdf"
    )
    with pytest.raises(InputError, match="changed"):
        Pipeline(FixtureProvider()).run(other, config, run, True)
    with pytest.raises(InputError, match="already exists"):
        Pipeline(FixtureProvider()).run(research_pdf, config, run)


@pytest.mark.parametrize("defect", ["speaker", "claim", "length", "coverage"])
def test_invalid_dialogue_rejected_and_retried(research_pdf, tmp_path, defect):
    class InvalidProvider(FixtureProvider):
        attempts = 0

        def generate(self, schema, purpose, payload, instructions, max_tokens):
            result = super().generate(schema, purpose, payload, instructions, max_tokens)
            if purpose == "dialogue":
                self.attempts += 1
                if defect == "speaker":
                    result.turns[0].speaker_id = "invented_person"
                elif defect == "claim":
                    result.turns[0].claim_ids = ["invented_claim"]
                elif defect == "length":
                    for turn in result.turns:
                        turn.text = "Too short."
                else:
                    for turn in result.turns:
                        turn.claim_ids = [payload["segment"]["claim_ids"][0]]
            return result

    provider = InvalidProvider()
    run = tmp_path / defect
    with pytest.raises(ContractError, match="two attempts"):
        Pipeline(provider).run(research_pdf, EpisodeConfig(target_words=300), run)
    assert provider.attempts == 2
    rejected = json.loads((run / "rejected/dialogue_000_draft_attempt1.json").read_text())
    assert rejected["validation_error"] and rejected["response"]["turns"]
    assert not (run / "transcript.json").exists()
    assert json.loads((run / "manifest.json").read_text())["status"] == "failed"


def test_bad_evidence_quote_rejected(research_pdf, tmp_path):
    class BadQuote(FixtureProvider):
        def generate(self, schema, purpose, payload, instructions, max_tokens):
            result = super().generate(schema, purpose, payload, instructions, max_tokens)
            if purpose == "summarize":
                result.span_ids = ["invented_span_id"]
            return result

    provider = BadQuote()
    with pytest.raises(ContractError, match="distinct IDs"):
        Pipeline(provider).run(research_pdf, EpisodeConfig(target_words=300), tmp_path / "bad")
    assert len(provider.calls) == 2


def test_invalid_response_can_be_repaired(research_pdf, tmp_path):
    class Repairable(FixtureProvider):
        broken = False

        def generate(self, schema, purpose, payload, instructions, max_tokens):
            result = super().generate(schema, purpose, payload, instructions, max_tokens)
            if purpose == "dialogue" and not self.broken:
                self.broken = True
                result.turns[0].speaker_id = "wrong"
            return result

    provider = Repairable()
    result = Pipeline(provider).run(
        research_pdf, EpisodeConfig(target_words=300), tmp_path / "good"
    )
    assert 240 <= result.word_count <= 360
    assert [purpose for purpose, _ in provider.calls].count("dialogue") == 2


def test_long_form_is_segmented_and_word_target_is_honored(research_pdf, tmp_path):
    provider = FixtureProvider()
    result = Pipeline(provider).run(
        research_pdf, EpisodeConfig(target_words=10000), tmp_path / "long"
    )
    assert result.word_count == 10000
    assert len(result.segments) == 23
    assert sum(s.target_words for s in result.segments) == 10000
    assert all(
        payload["target_words"] <= 450
        for purpose, payload in provider.calls
        if purpose == "dialogue"
    )


def test_hierarchical_selection_bounds_context(pdf_factory, tmp_path):
    paper = pdf_factory(
        [
            f"Page {i} describes a distinct fictional observation with important limitations. "
            "The material here is intended only for pipeline testing."
            for i in range(35)
        ]
    )
    provider = FixtureProvider()
    result = Pipeline(provider).run(paper, EpisodeConfig(target_words=500), tmp_path / "large")
    assert len(result.claims) == 35
    selections = [payload for purpose, payload in provider.calls if purpose == "select"]
    assert selections and all(len(p["claims"]) <= 24 for p in selections)
    assert all(len(p["claims"]) <= 24 for purpose, p in provider.calls if purpose == "outline")


def test_corrupted_checkpoint_cannot_be_silently_reused(research_pdf, tmp_path):
    class Fail(FixtureProvider):
        def check_model(self):
            raise ProviderError("Unavailable")

    directory = tmp_path / "run"
    config = EpisodeConfig(target_words=300)
    with pytest.raises(ProviderError):
        Pipeline(Fail()).run(research_pdf, config, directory)
    cache = directory / "checkpoints"
    cache.mkdir()
    (cache / "summary_src_0001.json").write_text('{"span_ids": "corrupt"}')
    with pytest.raises(InputError, match="checkpoint"):
        Pipeline(FixtureProvider()).run(research_pdf, config, directory, resume=True)


def test_parallel_runs_require_separate_directories(research_pdf, tmp_path):
    directory = tmp_path / "locked"
    directory.mkdir()
    with FileLock(directory / ".lock", timeout=0):
        with pytest.raises(InputError, match="Another process"):
            Pipeline(FixtureProvider()).run(research_pdf, EpisodeConfig(), directory)


def test_interrupt_is_checkpointed(research_pdf, tmp_path):
    class Interrupt(FixtureProvider):
        def check_model(self):
            raise KeyboardInterrupt

    directory = tmp_path / "interrupted"
    with pytest.raises(KeyboardInterrupt):
        Pipeline(Interrupt()).run(research_pdf, EpisodeConfig(), directory)
    assert json.loads((directory / "manifest.json").read_text())["status"] == "interrupted"


def test_evidence_review_revises_unsupported_dialogue(research_pdf, tmp_path):
    class ReviewProvider(FixtureProvider):
        reviews = 0

        def generate(self, schema, purpose, payload, instructions, max_tokens):
            result = super().generate(schema, purpose, payload, instructions, max_tokens)
            if purpose == "review":
                self.reviews += 1
                if self.reviews == 1:
                    result.verdicts[0].verdict = "unsupported"
                    result.verdicts[0].reason = "Unsupported assumption about perfect sensors."
                    result.verdicts[0].evidence_ids = []
            return result

    provider = ReviewProvider()
    run = tmp_path / "reviewed"
    result = Pipeline(provider).run(research_pdf, EpisodeConfig(target_words=300), run)
    assert 240 <= result.word_count <= 360
    assert provider.reviews == 2
    revised = [
        p for purpose, p in provider.calls if purpose == "dialogue" and "review_feedback" in p
    ]
    assert len(revised) == 0
    assert (run / "checkpoints/local_repair_000_0.json").exists()
    assert (run / "checkpoints/review_000_1.json").exists()


def test_failed_evidence_review_cannot_publish_transcript(research_pdf, tmp_path):
    class Rejected(FixtureProvider):
        def generate(self, schema, purpose, payload, instructions, max_tokens):
            result = super().generate(schema, purpose, payload, instructions, max_tokens)
            if purpose == "review":
                result.verdicts[0].verdict = "unsupported"
                result.verdicts[0].reason = "Invented findings unsupported by quoted evidence."
                result.verdicts[0].evidence_ids = []
            return result

    run = tmp_path / "rejected"
    with pytest.raises(ContractError, match="evidence review"):
        Pipeline(Rejected()).run(research_pdf, EpisodeConfig(target_words=300), run)
    assert not (run / "transcript.json").exists()
    assert json.loads((run / "manifest.json").read_text())["status"] == "failed"


def test_ambiguous_subject_gets_writer_feedback_before_semantic_review(research_pdf, tmp_path):
    class Ambiguous(FixtureProvider):
        drafts = 0

        def generate(self, schema, purpose, payload, instructions, max_tokens):
            result = super().generate(schema, purpose, payload, instructions, max_tokens)
            if purpose == "dialogue":
                self.drafts += 1
                if self.drafts == 1:
                    result.turns[-1].text = "It " + result.turns[-1].text.partition(" ")[2]
            return result

    provider = Ambiguous()
    transcript = Pipeline(provider).run(
        research_pdf, EpisodeConfig(target_words=300), tmp_path / "subject"
    )
    attempts = [payload for purpose, payload in provider.calls if purpose == "dialogue"]
    assert len(attempts) == 2
    assert "Name the source subject" in attempts[1]["validation_feedback"]
    assert all(
        not turn.text.startswith("It ") for segment in transcript.segments for turn in segment.turns
    )


def test_unchanged_local_repair_falls_back_to_generator(research_pdf, tmp_path, monkeypatch):
    class RejectedOnce(FixtureProvider):
        reviews = 0

        def generate(self, schema, purpose, payload, instructions, max_tokens):
            result = super().generate(schema, purpose, payload, instructions, max_tokens)
            if purpose == "review":
                self.reviews += 1
                if self.reviews == 1:
                    result.verdicts[0].verdict = "unsupported"
                    result.verdicts[0].reason = "The statement requires a corrected subject."
                    result.verdicts[0].evidence_ids = []
            return result

    monkeypatch.setattr(
        "doc2podcast.pipeline.remove_rejected_sentences", lambda dialogue, review: dialogue
    )
    provider = RejectedOnce()
    run = tmp_path / "repair"
    Pipeline(provider).run(research_pdf, EpisodeConfig(target_words=300), run)
    rewrites = [
        payload
        for purpose, payload in provider.calls
        if purpose == "dialogue" and "review_feedback" in payload
    ]
    assert len(rewrites) == 1
    assert not (run / "checkpoints/local_repair_000_0.json").exists()


def test_stale_request_context_cannot_reuse_valid_looking_checkpoint(research_pdf, tmp_path):
    class Fail(FixtureProvider):
        def check_model(self):
            raise ProviderError("Unavailable")

    run = tmp_path / "stale"
    config = EpisodeConfig(target_words=300)
    with pytest.raises(ProviderError):
        Pipeline(Fail()).run(research_pdf, config, run)
    cache = run / "checkpoints"
    cache.mkdir()
    (cache / "summary_src_0001.json").write_text(
        json.dumps({"request_sha256": "0" * 64, "response": {"span_ids": ["src_0001_s0"]}})
    )
    with pytest.raises(InputError, match="context changed"):
        Pipeline(FixtureProvider()).run(research_pdf, config, run, resume=True)


def test_claim_text_is_copied_from_source_spans(research_pdf, tmp_path):
    transcript = Pipeline(FixtureProvider()).run(
        research_pdf, EpisodeConfig(target_words=300), tmp_path / "source-spans"
    )
    by_id = {source.id: source for source in transcript.paper.chunks}
    for claim in transcript.claims:
        assert claim.text == claim.quote
        assert claim.quote in " ".join(by_id[claim.source_id].text.split())


def test_shared_cache_reuses_only_identical_validated_requests(research_pdf, tmp_path):
    cache = tmp_path / "request-cache"
    config = EpisodeConfig(target_words=300)
    first = FixtureProvider()
    Pipeline(first, cache_directory=cache).run(research_pdf, config, tmp_path / "first")
    assert first.calls
    second = FixtureProvider()
    Pipeline(second, cache_directory=cache).run(research_pdf, config, tmp_path / "second")
    assert second.calls == []
    other = FixtureProvider()
    other.model = "different-model"
    Pipeline(other, cache_directory=cache).run(research_pdf, config, tmp_path / "other")
    assert other.calls


def test_invalid_review_receives_exact_failure_and_previous_attempt(research_pdf, tmp_path):
    class RepairableReview(FixtureProvider):
        reviews = 0

        def generate(self, schema, purpose, payload, instructions, max_tokens):
            result = super().generate(schema, purpose, payload, instructions, max_tokens)
            if purpose == "review":
                self.reviews += 1
                if self.reviews == 1:
                    result.verdicts[0].evidence_ids = ["invented_evidence_id"]
                else:
                    assert "cited claim_ids" in payload["validation_feedback"]
                    assert payload["previous_invalid_attempt"]["verdicts"][0]["evidence_ids"] == [
                        "invented_evidence_id"
                    ]
            return result

    provider = RepairableReview()
    transcript = Pipeline(provider).run(
        research_pdf, EpisodeConfig(target_words=300), tmp_path / "repair-review"
    )
    assert transcript.word_count == 300
    assert provider.reviews == 2


def test_changed_request_options_invalidate_cache_and_resume(research_pdf, tmp_path):
    cache = tmp_path / "cache"
    config = EpisodeConfig(target_words=300)
    initial = FixtureProvider()
    initial.request_options = {"reasoning_effort": "low"}
    run = tmp_path / "initial"
    Pipeline(initial, cache_directory=cache).run(research_pdf, config, run)
    changed = FixtureProvider()
    changed.request_options = {"reasoning_effort": "high"}
    with pytest.raises(InputError, match="changed"):
        Pipeline(changed, cache_directory=cache).run(research_pdf, config, run, resume=True)
    Pipeline(changed, cache_directory=cache).run(research_pdf, config, tmp_path / "changed")
    assert changed.calls


@pytest.mark.parametrize(
    "total,weights",
    [
        (600, [479, 187]),
        (600, [295, 85]),
        (451, [10000, 1]),
        (1000, [900, 50, 50]),
        (12000, [1] * 26 + [10000]),
        (200, [1]),
    ],
)
def test_evidence_weighted_word_budgets_preserve_total_and_caps(total, weights):
    budgets = Pipeline._budgets(total, weights)
    assert sum(budgets) == total
    assert len(budgets) == len(weights)
    assert all(min(100, total // len(weights)) <= b <= 450 for b in budgets)
    if total == 600 and weights == [479, 187]:
        assert budgets == [432, 168]


def test_invalid_evidence_weights_fail_before_dialogue():
    with pytest.raises(ContractError, match="positive evidence"):
        Pipeline._budgets(600, [0, 1])


def test_outline_repairs_missing_known_claims_without_inventing_ids(research_pdf, tmp_path):
    class IncompleteOutline(FixtureProvider):
        def generate(self, schema, purpose, payload, instructions, max_tokens):
            result = super().generate(schema, purpose, payload, instructions, max_tokens)
            if purpose == "outline":
                assert len(result.segments[0].claim_ids) > 1
                result.segments[0].claim_ids.pop()
            return result

    provider = IncompleteOutline()
    run = tmp_path / "outline"
    transcript = Pipeline(provider).run(research_pdf, EpisodeConfig(target_words=300), run)
    outline = json.loads((run / "outline.json").read_text())
    assert set(outline["segments"][0]["claim_ids"]) == {c.id for c in transcript.claims}
    assert sum(purpose == "outline" for purpose, _ in provider.calls) == 1


def test_outline_never_repairs_invented_claim_ids(research_pdf, tmp_path):
    class InventedOutline(FixtureProvider):
        def generate(self, schema, purpose, payload, instructions, max_tokens):
            result = super().generate(schema, purpose, payload, instructions, max_tokens)
            if purpose == "outline":
                result.segments[0].claim_ids.append("invented_claim")
            return result

    with pytest.raises(ContractError, match="distinct IDs"):
        Pipeline(InventedOutline()).run(
            research_pdf, EpisodeConfig(target_words=300), tmp_path / "outline"
        )
