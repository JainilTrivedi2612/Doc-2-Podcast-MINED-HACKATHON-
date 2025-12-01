"""Deterministic transport-independent test data, not an alternate generation mode."""

from doc2podcast.models import ReviewSelection, Usage


class FixtureProvider:
    name = "test-fixture"
    model = "deterministic-contract-fixture"

    def __init__(self):
        self.usage = Usage()
        self.calls = []
        self.checked = 0

    def check_model(self):
        self.checked += 1

    def generate(self, schema, purpose, payload, instructions, max_tokens):
        self.calls.append((purpose, payload))
        self.usage.requests += 1
        self.usage.prompt_tokens += 100
        self.usage.completion_tokens += 50
        if purpose == "summarize":
            result = {"span_ids": [payload["source"]["spans"][0]["id"]]}
        elif purpose == "select":
            result = {"claim_ids": [c["id"] for c in payload["claims"][: payload["max_claims"]]]}
        elif purpose == "outline":
            ids = [c["id"] for c in payload["claims"]]
            count = payload["segment_count"]
            result = {
                "segments": [
                    {
                        "title": f"Discussion {i + 1}",
                        "claim_ids": ids[i::count] or [ids[i % len(ids)]],
                    }
                    for i in range(count)
                ]
            }
        elif purpose == "dialogue":
            speakers = payload["speakers"]
            ids = payload["segment"]["claim_ids"]
            count = max(len(speakers), len(ids))
            base, remainder = divmod(payload["target_words"], count)
            seed = (
                "The synthetic source evidence frames this illustrative discussion carefully"
            ).split()
            if payload["segment_index"] == 0:
                seed = ["We", "are", "synthetic", "presenters", *seed]
            result = {
                "turns": [
                    {
                        "speaker_id": speakers[i % len(speakers)]["id"],
                        "text": " ".join(seed[j % len(seed)] for j in range(base + (i < remainder)))
                        + ".",
                        "claim_ids": [ids[i % len(ids)]],
                    }
                    for i in range(count)
                ]
            }
        elif purpose == "review":
            from doc2podcast.grounding import BRIDGES

            claims = {c["id"]: c for c in payload["claims"]}
            result = {
                "verdicts": [
                    {
                        "sentence_id": sentence["sentence_id"],
                        "verdict": "nonfactual" if sentence["text"] in BRIDGES else "supported",
                        "evidence": []
                        if sentence["text"] in BRIDGES
                        else [
                            {
                                "source_id": claims[sentence["claim_ids"][0]]["source_id"],
                                "quote": claims[sentence["claim_ids"][0]]["quote"],
                            }
                        ],
                        "reason": "Controlled fixture verdict; not a semantic model.",
                    }
                    for sentence in payload["sentences"]
                ]
            }
            if schema is ReviewSelection:
                for sentence, verdict in zip(payload["sentences"], result["verdicts"], strict=True):
                    verdict["evidence_ids"] = (
                        [sentence["claim_ids"][0]] if verdict.pop("evidence") else []
                    )
        else:
            raise AssertionError(purpose)
        return schema.model_validate(result)
