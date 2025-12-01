"""Opt-in live adversarial review evaluation. No TTS calls or speech generation."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from doc2podcast.config import Settings
from doc2podcast.errors import ContractError, ResponseError
from doc2podcast.grounding import REVIEW_INSTRUCTIONS, materialize_review, review_payload
from doc2podcast.models import Claim, Dialogue, ReviewSelection, SourceChunk, Turn
from doc2podcast.providers import GroqProvider
from doc2podcast.storage import RunStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--output", type=Path, default=Path("runs/grounding-evaluation"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    fixture = json.loads((root / "examples/evaluation/adversarial.json").read_text())
    source = SourceChunk(
        id="src_0001", section="Synthetic regression fixture", page=1, text=fixture["source"]
    )
    claim = Claim(id="src_0001_c1", source_id=source.id, quote=source.text, text=source.text)
    dialogue = Dialogue(
        turns=[
            Turn(speaker_id="host", text=case["text"], claim_ids=[claim.id])
            for case in fixture["cases"]
        ]
    )
    packet = review_payload(dialogue, [claim], [source])
    settings = Settings.load()
    if not settings.review_model:
        raise SystemExit("Set GROQ_REVIEW_MODEL before running live evaluation.")
    with GroqProvider(settings.for_review()) as reviewer:
        reviewer.check_model()
        feedback = ""
        for attempt in range(2):
            review = reviewer.generate(
                ReviewSelection, "review", packet, REVIEW_INSTRUCTIONS + feedback, 3000
            )
            try:
                review = materialize_review(review, packet)
                break
            except (ContractError, ResponseError) as error:
                if attempt == 1:
                    raise
                feedback = f"\nCorrect the previous schema/coverage/evidence failure: {error}"
        by_id = {v.sentence_id: v for v in review.verdicts}
        outcomes = []
        for index, case in enumerate(fixture["cases"]):
            result = by_id[f"t{index}s0"]
            actual = "supported" if result.verdict == "supported" else "unsupported"
            outcomes.append(
                {
                    "id": case["id"],
                    "expected": case["expected"],
                    "actual": actual,
                    "passed": actual == case["expected"],
                }
            )
        report = {
            "recorded_at": datetime.now(UTC).isoformat(),
            "model": reviewer.model,
            "usage": reviewer.usage.model_dump(),
            "cases": outcomes,
            "passed": all(case["passed"] for case in outcomes),
            "scope": "Nine targeted regression cases, not an accuracy benchmark.",
        }
        store = RunStore(args.output)
        store.write("results.json", report)
        store.write("review.json", review)
        print(json.dumps(report, indent=2))
        if not report["passed"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
