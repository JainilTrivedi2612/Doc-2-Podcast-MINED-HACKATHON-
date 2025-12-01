"""Audio assembly tests. They use a locally generated tone instead of a speech service."""

import json
import shutil
import subprocess

import pytest

from doc2podcast.audio import AudioPipeline, validate_audio
from doc2podcast.audio_config import AudioConfig
from doc2podcast.cli import main
from doc2podcast.errors import CancelledError, InputError, ProviderError
from doc2podcast.media import MediaError, MediaTools
from doc2podcast.models import EpisodeConfig
from doc2podcast.pipeline import Pipeline
from tests.fakes import FixtureProvider


class ToneSpeech:
    name = "gtts"

    def __init__(self, source, fail_at=None):
        self.source, self.fail_at, self.calls = source, fail_at, []

    def synthesize(self, text, voice, output):
        self.calls.append((text, voice))
        if self.fail_at == len(self.calls):
            raise ProviderError("Simulated speech outage.")
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.source, output)


@pytest.fixture
def audio_input(research_pdf, tmp_path):
    reviewer = FixtureProvider()
    reviewer.model = "independent-reviewer"
    transcript = Pipeline(FixtureProvider(), reviewer=reviewer).run(
        research_pdf, EpisodeConfig(target_words=300), tmp_path / "transcript"
    )
    config = AudioConfig(provider="gtts", voices={"host": "us", "guest_1": "co.uk"})
    return transcript, config


def test_complete_audio_timeline_captions_and_offline_resume(audio_input, tone_mp3, tmp_path):
    transcript, config = audio_input
    provider = ToneSpeech(tone_mp3)
    run = tmp_path / "audio"
    episode = AudioPipeline(lambda: provider).run(transcript, config, run)
    turns = [turn for segment in transcript.segments for turn in segment.turns]
    assert provider.calls == [(t.text, config.voices[t.speaker_id]) for t in turns]
    assert episode.duration_seconds > 0
    assert episode.cues[0].start_seconds == 0
    for before, after in zip(episode.cues[:-1], episode.cues[1:], strict=True):
        assert after.start_seconds - before.end_seconds == pytest.approx(0.3)
    assert (run / "episode.vtt").read_text().startswith("WEBVTT\n")
    assert validate_audio(run) == episode
    assert json.loads((run / "manifest.json").read_text())["status"] == "completed"
    assert not list(run.glob(".assembly-*"))
    assert (
        AudioPipeline(lambda: pytest.fail("Completed resume must not call TTS")).run(
            transcript, config, run, True
        )
        == episode
    )
    assert main(["validate-audio", str(run)]) == 0
    with pytest.raises(InputError, match="already exists"):
        AudioPipeline(lambda: provider).run(transcript, config, run)


def test_audio_failure_reuses_completed_turns(audio_input, tone_mp3, tmp_path):
    transcript, config = audio_input
    provider = ToneSpeech(tone_mp3, fail_at=2)
    run = tmp_path / "audio"
    with pytest.raises(ProviderError, match="outage"):
        AudioPipeline(lambda: provider).run(transcript, config, run)
    assert json.loads((run / "manifest.json").read_text())["status"] == "failed"
    assert not (run / "episode.mp3").exists()
    continuation = ToneSpeech(tone_mp3)
    episode = AudioPipeline(lambda: continuation).run(transcript, config, run, True)
    assert len(continuation.calls) == len(episode.cues) - 1
    assert continuation.calls[0] != provider.calls[0]


def test_resume_recovers_atomically_written_pending_clip(audio_input, tone_mp3, tmp_path):
    transcript, config = audio_input

    class Interrupted(ToneSpeech):
        def synthesize(self, text, voice, output):
            super().synthesize(text, voice, output)
            raise KeyboardInterrupt

    run = tmp_path / "audio"
    with pytest.raises(KeyboardInterrupt):
        AudioPipeline(lambda: Interrupted(tone_mp3)).run(transcript, config, run)
    assert json.loads((run / "manifest.json").read_text())["status"] == "interrupted"
    continuation = ToneSpeech(tone_mp3)
    episode = AudioPipeline(lambda: continuation).run(transcript, config, run, True)
    assert len(continuation.calls) == len(episode.cues) - 1


def test_changed_audio_settings_and_corrupt_artifacts_are_not_reused(
    audio_input, tone_mp3, tmp_path
):
    transcript, config = audio_input
    run = tmp_path / "audio"
    AudioPipeline(lambda: ToneSpeech(tone_mp3)).run(transcript, config, run)
    changed = config.model_copy(update={"pause_ms": 600})
    with pytest.raises(InputError, match="settings changed"):
        AudioPipeline(lambda: pytest.fail()).run(transcript, changed, run, True)
    (run / "episode.mp3").write_bytes(b"corrupted")
    with pytest.raises(InputError, match="changed"):
        AudioPipeline(lambda: pytest.fail()).run(transcript, config, run, True)
    assert (run / "episode.mp3").read_bytes() == b"corrupted"


def test_bad_cached_clip_blocks_resume_without_paid_request(audio_input, tone_mp3, tmp_path):
    transcript, config = audio_input
    run = tmp_path / "audio"
    with pytest.raises(ProviderError):
        AudioPipeline(lambda: ToneSpeech(tone_mp3, fail_at=2)).run(transcript, config, run)
    (run / "clips/00000.mp3").write_bytes(b"bad")
    with pytest.raises(InputError, match="changed"):
        AudioPipeline(lambda: pytest.fail()).run(transcript, config, run, True)


def test_missing_export_and_changed_timeline_fail_validation(audio_input, tone_mp3, tmp_path):
    transcript, config = audio_input
    run = tmp_path / "audio"
    AudioPipeline(lambda: ToneSpeech(tone_mp3)).run(transcript, config, run)
    metadata = json.loads((run / "episode.json").read_text())
    metadata["cues"][0]["speaker_name"] = "A different presenter"
    (run / "episode.json").write_text(json.dumps(metadata))
    with pytest.raises(InputError, match="timeline differs"):
        validate_audio(run)
    metadata["cues"][0]["speaker_name"] = transcript.speakers[0].name
    (run / "episode.json").write_text(json.dumps(metadata))
    (run / "episode.mp3").unlink()
    with pytest.raises(InputError, match="missing"):
        validate_audio(run)


def test_duration_budget_cancellation_and_invalid_directories(audio_input, tone_mp3, tmp_path):
    transcript, config = audio_input
    short = config.model_copy(update={"max_duration_seconds": 1})
    with pytest.raises((InputError, MediaError)):
        AudioPipeline(lambda: ToneSpeech(tone_mp3)).run(transcript, short, tmp_path / "short")

    def cancelled():
        raise CancelledError("Cancelled by the user.")

    run = tmp_path / "cancel"
    with pytest.raises(CancelledError):
        AudioPipeline(lambda: pytest.fail(), cancel_check=cancelled).run(transcript, config, run)
    with pytest.raises(InputError, match="No audio checkpoint"):
        AudioPipeline(lambda: pytest.fail()).run(transcript, config, tmp_path / "missing", True)
    other = tmp_path / "other"
    other.mkdir()
    (other / "notes.txt").write_text("User notes")
    with pytest.raises(InputError, match="empty"):
        AudioPipeline(lambda: pytest.fail()).run(transcript, config, other)


def test_silent_or_non_audio_response_never_publishes_episode(audio_input, tone_mp3, tmp_path):
    transcript, config = audio_input
    silent = tmp_path / "silent.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=mono",
            "-t",
            "0.25",
            "-c:a",
            "libmp3lame",
            str(silent),
        ],
        check=True,
    )
    run = tmp_path / "silent"
    with pytest.raises(MediaError, match="silent"):
        AudioPipeline(lambda: ToneSpeech(silent)).run(transcript, config, run)
    assert not (run / "episode.mp3").exists()
    assert not list(run.glob(".assembly-*"))
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"<html>This is not audio</html>")
    with pytest.raises(MediaError):
        AudioPipeline(lambda: ToneSpeech(bad)).run(transcript, config, tmp_path / "bad")


def test_dependency_checks_and_configuration_output_safety(audio_input, tmp_path, monkeypatch):
    transcript, _ = audio_input
    path = tmp_path / "transcript.json"
    path.write_text(transcript.model_dump_json())
    before = path.read_bytes()
    assert (
        main(
            [
                "init-audio-config",
                "--provider",
                "gtts",
                "--transcript",
                str(path),
                "--output",
                str(path),
            ]
        )
        == 1
    )
    assert path.read_bytes() == before
    monkeypatch.setattr("doc2podcast.media.shutil.which", lambda name: None)
    with pytest.raises(Exception, match="Install FFmpeg"):
        MediaTools()


def test_media_timeout_and_invalid_configured_provider(audio_input, tone_mp3, tmp_path):
    transcript, config = audio_input
    media = MediaTools()
    with pytest.raises(MediaError, match="timeout"):
        import sys

        media._run([sys.executable, "-c", "import time; time.sleep(2)"], 0.01)
    provider = ToneSpeech(tone_mp3)
    provider.name = "elevenlabs"
    with pytest.raises(InputError, match="does not match"):
        AudioPipeline(lambda: provider).run(transcript, config, tmp_path / "wrong")
