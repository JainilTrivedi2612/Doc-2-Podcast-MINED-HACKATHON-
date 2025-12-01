import json
import sys
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from doc2podcast.audio_config import AudioConfig, audio_plan, config_template
from doc2podcast.cli import main
from doc2podcast.errors import ConfigurationError, ContractError, ProviderError
from doc2podcast.models import EpisodeConfig
from doc2podcast.pipeline import Pipeline
from doc2podcast.speech import ElevenLabsSpeech, GoogleSpeech
from tests.fakes import FixtureProvider


@pytest.fixture
def reviewed(research_pdf, tmp_path):
    reviewer = FixtureProvider()
    reviewer.model = "independent-fixture"
    return Pipeline(FixtureProvider(), reviewer=reviewer).run(
        research_pdf, EpisodeConfig(target_words=300), tmp_path / "transcript"
    )


def test_audio_configuration_and_planning_are_offline(reviewed, tmp_path, monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("Configuration/planning must not contact any provider")

    monkeypatch.setattr("httpx.Client.request", forbidden)
    config = config_template(reviewed, "gtts")
    plan = audio_plan(reviewed, config)
    assert plan["network_requests_performed"] == 0
    assert plan["voices"] == {"host": "us", "guest_1": "co.uk"}
    transcript = tmp_path / "transcript.json"
    transcript.write_text(reviewed.model_dump_json())
    output = tmp_path / "speech.json"
    assert (
        main(
            [
                "init-audio-config",
                "--transcript",
                str(transcript),
                "--provider",
                "gtts",
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert main(["audio-plan", str(transcript), "--config", str(output)]) == 0
    assert '"network_requests_performed": 0' in capsys.readouterr().out


@pytest.mark.parametrize(
    "change",
    [
        {"voices": {"host": "us", "guest_1": "us"}},
        {"voices": {"host": "unrecognized", "guest_1": "co.uk"}},
        {"model": "some-model"},
        {"pause_ms": -1},
        {"max_retries": 500},
    ],
)
def test_invalid_gtts_configuration_rejected(change):
    data = {"provider": "gtts", "voices": {"host": "us", "guest_1": "co.uk"}, **change}
    with pytest.raises(ValidationError):
        AudioConfig.model_validate(data)


def test_audio_gate_rejects_old_unreviewed_changed_or_nonindependent_transcripts(reviewed):
    config = config_template(reviewed, "gtts")
    for change in ["missing", "same_model", "changed", "old_policy"]:
        transcript = reviewed.model_copy(deep=True)
        if change == "missing":
            transcript.grounding_checks = []
        elif change == "same_model":
            transcript.grounding_checks[0].model = transcript.model
        elif change == "old_policy":
            transcript.grounding_checks[0].policy_version = 1
        else:
            transcript.segments[0].turns[0].text += " An invented assertion."
        with pytest.raises(ContractError):
            audio_plan(transcript, config)
    with pytest.raises(ConfigurationError, match="mapping"):
        audio_plan(reviewed, AudioConfig(provider="gtts", voices={"host": "us", "other": "ca"}))
    with pytest.raises(ConfigurationError, match="budget"):
        audio_plan(reviewed, config.model_copy(update={"max_characters": 1}))


def test_elevenlabs_template_requires_real_configuration_before_synthesis(reviewed):
    config = config_template(reviewed, "elevenlabs")
    assert config.model == "eleven_multilingual_v2"
    assert audio_plan(reviewed, config)["voice_ids_configured"] is False
    with pytest.raises(ConfigurationError, match="API_KEY"):
        ElevenLabsSpeech(config, "")
    with pytest.raises(ConfigurationError, match="placeholders"):
        ElevenLabsSpeech(config, "local-fixture-key")


def test_elevenlabs_adapter_uses_explicit_voice_and_never_logs_key(tmp_path):
    config = AudioConfig(
        provider="elevenlabs",
        model="chosen-model",
        voices={"host": "voiceHost", "guest_1": "voiceGuest"},
    )

    def handler(request):
        assert request.url.host == "api.elevenlabs.io"
        assert request.url.path.endswith("/voiceHost")
        assert request.headers["xi-api-key"] == "fixture-key"
        assert json.loads(request.content) == {
            "text": "Fixture speech.",
            "model_id": "chosen-model",
        }
        return httpx.Response(
            200, content=b"fixture-audio-bytes", headers={"content-type": "audio/mpeg"}
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = ElevenLabsSpeech(config, "fixture-key", client)
        out = tmp_path / "voice.mp3"
        provider.synthesize("Fixture speech.", "voiceHost", out)
        assert out.read_bytes() == b"fixture-audio-bytes"


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429, 500])
def test_elevenlabs_failures_do_not_echo_credentials(status, tmp_path, monkeypatch):
    monkeypatch.setattr("doc2podcast.speech.time.sleep", lambda delay: None)
    config = AudioConfig(
        provider="elevenlabs",
        model="model",
        max_retries=0,
        voices={"host": "hostVoice", "guest_1": "guestVoice"},
    )
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(status, text="fixture-key private transcript")
        )
    ) as client:
        with pytest.raises((ProviderError, ConfigurationError)) as error:
            ElevenLabsSpeech(config, "fixture-key", client).synthesize(
                "Text", "hostVoice", tmp_path / "x"
            )
        assert "fixture-key" not in str(error.value) and "private transcript" not in str(
            error.value
        )
        assert not (tmp_path / "x").exists()


@pytest.mark.parametrize("body,limit", [(b"", 1024), (b"x" * 1025, 1024)])
def test_invalid_audio_response_leaves_no_partial_file(body, limit, tmp_path):
    config = AudioConfig(
        provider="elevenlabs",
        model="model",
        max_audio_bytes_per_turn=limit,
        voices={"host": "hostVoice", "guest_1": "guestVoice"},
    )
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, content=body, headers={"content-type": "audio/mpeg"})
        )
    ) as client:
        with pytest.raises(ProviderError):
            ElevenLabsSpeech(config, "key", client).synthesize("Text", "hostVoice", tmp_path / "x")
    assert list(tmp_path.iterdir()) == []


def test_gtts_adapter_uses_explicit_accent_without_live_service(tmp_path, monkeypatch):
    seen = []

    class FakeSpeech:
        def __init__(self, **kwargs):
            seen.append(kwargs)

        def stream(self):
            return iter([b"fixture", b"-audio"])

    monkeypatch.setitem(sys.modules, "gtts", SimpleNamespace(gTTS=FakeSpeech))
    config = AudioConfig(provider="gtts", voices={"host": "us", "guest_1": "co.uk"})
    path = tmp_path / "audio.mp3"
    GoogleSpeech(config).synthesize("Test text.", "co.uk", path)
    assert path.read_bytes() == b"fixture-audio"
    assert seen[0]["tld"] == "co.uk" and seen[0]["lang_check"] is False
    assert seen[0]["timeout"] == 60


def test_missing_gtts_dependency_reports_install_command(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "gtts", None)
    config = AudioConfig(provider="gtts", voices={"host": "us", "guest_1": "co.uk"})
    with pytest.raises(ConfigurationError, match="uv sync --extra audio"):
        GoogleSpeech(config).synthesize("Test text", "us", tmp_path / "x")
