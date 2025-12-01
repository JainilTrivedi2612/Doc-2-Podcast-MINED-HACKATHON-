import importlib
import json
import os

import pytest
from pydantic import ValidationError

from doc2podcast.cli import main
from doc2podcast.config import Settings
from doc2podcast.errors import ConfigurationError
from doc2podcast.models import EpisodeConfig, Transcript, Turn
from doc2podcast.pipeline import Pipeline
from tests.fakes import FixtureProvider


def test_dotenv_does_not_mutate_or_override_environment(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("GROQ_API_KEY=file-secret\nGROQ_MODEL=file-model\n")
    monkeypatch.setenv("GROQ_API_KEY", "process-secret")
    monkeypatch.setenv("GROQ_MODEL", "process-model")
    before = dict(os.environ)
    settings = Settings.load(env)
    assert settings.api_key.get_secret_value() == "process-secret"
    assert settings.model == "process-model"
    assert "process-secret" not in repr(settings)
    assert dict(os.environ) == before


def test_missing_and_invalid_settings(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    with pytest.raises(ConfigurationError, match="API_KEY"):
        Settings.load(tmp_path / "absent").require_generation()
    with pytest.raises(ConfigurationError, match="GROQ_MODEL"):
        Settings(api_key="key").require_generation()
    env = tmp_path / "bad.env"
    env.write_text("DOC2PODCAST_MAX_CALLS=not-an-integer\nGROQ_API_KEY=never-print-me\n")
    with pytest.raises(ConfigurationError) as error:
        Settings.load(env)
    assert "never-print-me" not in str(error.value)


@pytest.mark.parametrize(
    "data",
    [
        {"host": "Alex", "guests": ["alex"]},
        {"guests": []},
        {"guests": ["a"] * 5},
        {"target_words": 0},
        {"target_words": 12001},
        {"target_words": True},
        {"tone": "unrecognized"},
        {"host": "Alex\nImpersonator"},
        {"made_up": 1},
    ],
)
def test_invalid_episode_options_rejected(data):
    with pytest.raises(ValidationError):
        EpisodeConfig.model_validate(data)


def test_imports_do_not_start_interactive_work_or_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Importing modules must not prompt or start network work")

    monkeypatch.setattr("builtins.input", forbidden)
    monkeypatch.setattr("httpx.Client.request", forbidden)
    before = dict(os.environ)
    for module in ["config", "extraction", "pipeline", "providers", "cli"]:
        importlib.reload(importlib.import_module(f"doc2podcast.{module}"))
    assert dict(os.environ) == before


def test_extract_and_validate_cli_without_credentials(research_pdf, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    out = tmp_path / "extracted.json"
    assert main(["extract", str(research_pdf), "--output", str(out)]) == 0
    assert json.loads(out.read_text())["page_count"] == 2
    run = tmp_path / "run"
    Pipeline(FixtureProvider()).run(research_pdf, EpisodeConfig(target_words=300), run)
    assert main(["validate", str(run / "transcript.json")]) == 0
    assert main(["inspect", str(run)]) == 0
    assert "completed" in capsys.readouterr().out


def test_config_cli_and_source_overwrite_protection(research_pdf, tmp_path):
    config = tmp_path / "episode.json"
    assert main(["init-config", "--output", str(config)]) == 0
    assert EpisodeConfig.model_validate_json(config.read_text()).host == "Alex"
    original = research_pdf.read_bytes()
    assert main(["extract", str(research_pdf), "--output", str(research_pdf)]) == 1
    assert research_pdf.read_bytes() == original


def test_cli_reports_missing_credentials_without_creating_run(
    research_pdf, tmp_path, monkeypatch, capsys
):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    directory = tmp_path / "run"
    assert (
        main(
            [
                "--env-file",
                str(tmp_path / "absent"),
                "generate",
                str(research_pdf),
                "--run-dir",
                str(directory),
            ]
        )
        == 1
    )
    assert "GROQ_API_KEY" in capsys.readouterr().err
    assert not directory.exists()


def test_cli_minutes_and_speaker_configuration(research_pdf, tmp_path, monkeypatch):
    seen = []

    class ContextProvider(FixtureProvider):
        def __init__(self, settings):
            super().__init__()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    class CapturePipeline:
        def __init__(self, provider, progress, reviewer, cache_directory):
            pass

        def run(self, paper, config, directory, resume):
            seen.append(config)
            return type("Result", (), {"word_count": 580, "estimated_minutes": 4})()

    monkeypatch.setattr("doc2podcast.cli.GroqProvider", ContextProvider)
    monkeypatch.setattr("doc2podcast.cli.Pipeline", CapturePipeline)
    monkeypatch.setenv("GROQ_API_KEY", "test")
    monkeypatch.setenv("GROQ_MODEL", "test")
    monkeypatch.setenv("GROQ_REVIEW_MODEL", "independent-test")
    assert (
        main(
            [
                "generate",
                str(research_pdf),
                "--minutes",
                "4",
                "--host",
                "Taylor",
                "--guest",
                "Casey",
                "--guest",
                "Morgan",
                "--run-dir",
                str(tmp_path / "run"),
            ]
        )
        == 0
    )
    assert seen[0].target_words == 580
    assert seen[0].guests == ["Casey", "Morgan"]


def test_transcript_rejects_tampered_graph(research_pdf, tmp_path):
    transcript = Pipeline(FixtureProvider()).run(
        research_pdf, EpisodeConfig(target_words=300), tmp_path / "run"
    )
    for mutate in [
        lambda x: x["segments"][0]["turns"][0].update(speaker_id="unknown"),
        lambda x: x["segments"][0]["turns"][0].update(claim_ids=["unknown"]),
        lambda x: x["claims"][0].update(quote="Made up evidence absent from the original paper."),
        lambda x: x["claims"][0].update(source_id="unknown"),
        lambda x: x["segments"][0].update(target_words=500),
    ]:
        data = transcript.model_dump(mode="json")
        mutate(data)
        with pytest.raises(ValidationError):
            Transcript.model_validate(data)


def test_dialogue_keeps_multiline_text_in_structured_turn():
    turn = Turn(
        speaker_id="host",
        text="First line.\nA continuation with a colon: still spoken.",
        claim_ids=["src_0001_c1"],
    )
    assert "A continuation with a colon:" in turn.text
    with pytest.raises(ValidationError):
        Turn(speaker_id="host", text="[INTRO MUSIC]", claim_ids=["src_0001_c1"])


def test_reviewer_reasoning_does_not_inherit_incompatible_generation_mode():
    settings = Settings(model="qwen", review_model="gpt-oss", reasoning_effort="none")
    assert settings.for_review().reasoning_effort is None
    assert (
        settings.model_copy(update={"review_reasoning_effort": "low"}).for_review().reasoning_effort
        == "low"
    )
