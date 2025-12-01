"""Exercise the installed CLI, real parser/pipeline and Groq HTTP serialization together."""

import json

import httpx

from doc2podcast.cli import main
from doc2podcast.models import (
    Dialogue,
    EvidenceSelection,
    Outline,
    ReviewSelection,
    Selection,
    Transcript,
)
from doc2podcast.providers import GroqProvider
from tests.fakes import FixtureProvider


def test_cli_to_transcript_through_groq_transport(research_pdf, tmp_path, monkeypatch):
    fake = FixtureProvider()
    schemas = {
        "summarize": EvidenceSelection,
        "select": Selection,
        "outline": Outline,
        "dialogue": Dialogue,
        "review": ReviewSelection,
    }

    def handler(request):
        if request.method == "GET":
            return httpx.Response(
                200, json={"data": [{"id": "fixture-model"}, {"id": "independent-fixture"}]}
            )
        body = json.loads(request.content)
        task = json.loads(body["messages"][1]["content"])
        output = fake.generate(
            schemas[task["task"]],
            task["task"],
            task["data"],
            body["messages"][0]["content"],
            body["max_completion_tokens"],
        )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"finish_reason": "stop", "message": {"content": output.model_dump_json()}}
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
        )

    monkeypatch.setenv("GROQ_API_KEY", "integration-test-key")
    monkeypatch.setenv("GROQ_MODEL", "fixture-model")
    monkeypatch.setenv("GROQ_REVIEW_MODEL", "independent-fixture")
    run = tmp_path / "run"
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(
            "doc2podcast.cli.GroqProvider", lambda settings: GroqProvider(settings, client)
        )
        assert (
            main(
                [
                    "generate",
                    str(research_pdf),
                    "--words",
                    "600",
                    "--host",
                    "Alex",
                    "--guest",
                    "Sam",
                    "--guest",
                    "Riley",
                    "--run-dir",
                    str(run),
                    "--cache-dir",
                    str(tmp_path / "request-cache"),
                ]
            )
            == 0
        )
    transcript = Transcript.model_validate_json((run / "transcript.json").read_text())
    assert transcript.word_count == 600
    assert len(transcript.speakers) == 3
    assert transcript.provider == "groq"
    assert transcript.usage.requests + transcript.review_usage.requests == len(fake.calls) + 2
    assert all(c.model == "independent-fixture" for c in transcript.grounding_checks)
    assert "integration-test-key" not in (run / "manifest.json").read_text()
    assert main(["validate", str(run / "transcript.json")]) == 0
