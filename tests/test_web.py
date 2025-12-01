"""Exercise the real job API with isolated model/speech fixtures and real media assembly."""

import json
import time

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from doc2podcast.config import Settings
from doc2podcast.errors import ConfigurationError, InputError, ProviderError
from doc2podcast.jobs import JobStore
from doc2podcast.pipeline import Pipeline
from doc2podcast.web import create_app
from doc2podcast.web_settings import WebSettings
from tests.fakes import FixtureProvider
from tests.test_audio_pipeline import ToneSpeech

TOKEN = "local-workspace-fixture-key-not-a-real-secret"


def generated_transcript(source, config, run, progress, check):
    reviewer = FixtureProvider()
    reviewer.model = "independent-reviewer"
    return Pipeline(
        FixtureProvider(), reviewer=reviewer, progress=progress, cancel_check=check
    ).run(source, config, run, (run / "manifest.json").exists())


def wait_for(client, job_id, states):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["state"] in states:
            return job
        time.sleep(0.03)
    pytest.fail(f"Job did not reach {states}: {job}")


@pytest.fixture
def web_config(tmp_path):
    return WebSettings(data_dir=tmp_path / "web", api_token=TOKEN, secure_cookies=False)


@pytest.fixture
def settings():
    return Settings(
        api_key="fixture-groq", model="fixture-generator", review_model="fixture-reviewer"
    )


def upload(client, path):
    with path.open("rb") as stream:
        return client.post(
            "/api/jobs",
            files={"file": (path.name, stream, "application/pdf")},
            data={"config": json.dumps({"target_words": 300})},
        )


def test_authenticated_pdf_to_transcript_to_playable_audio(
    settings, web_config, research_pdf, tone_mp3
):
    provider = ToneSpeech(tone_mp3)
    app = create_app(
        settings,
        web_config,
        transcript_factory=generated_transcript,
        speech_factory=lambda config: provider,
    )
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/jobs").status_code == 401
        assert client.post("/api/session", json={"token": TOKEN}).status_code == 200
        assert client.get("/api/session").json()["authenticated"]
        assert client.get("/api/capabilities").json()["generation_ready"]
        response = upload(client, research_pdf)
        assert response.status_code == 202, response.text
        job_id = response.json()["id"]
        job = wait_for(client, job_id, {"ready", "failed"})
        assert job["state"] == "ready", job.get("error")
        transcript = client.get(f"/api/jobs/{job_id}/transcript").json()
        assert transcript["word_count"] == 300
        assert (
            client.get(f"/api/jobs/{job_id}/artifacts/source").content == research_pdf.read_bytes()
        )
        values = {"provider": "gtts", "voices": {"host": "us", "guest_1": "co.uk"}}
        assert client.post(f"/api/jobs/{job_id}/audio", json=values).status_code == 422
        values["reviewed"] = True
        response = client.post(f"/api/jobs/{job_id}/audio", json=values)
        assert response.status_code == 202, response.text
        job = wait_for(client, job_id, {"completed", "failed"})
        assert job["state"] == "completed", job.get("error")
        audio = client.get(f"/api/jobs/{job_id}/artifacts/audio")
        assert audio.status_code == 200 and audio.headers["content-type"].startswith("audio/mpeg")
        partial = client.get(f"/api/jobs/{job_id}/artifacts/audio", headers={"range": "bytes=0-63"})
        assert partial.status_code == 206 and len(partial.content) == 64
        assert client.get(f"/api/jobs/{job_id}/artifacts/captions").text.startswith("WEBVTT")
        assert client.get(f"/api/jobs/{job_id}/artifacts/timeline").json()["cues"]
        assert client.get(f"/api/jobs/{job_id}/artifacts/transcript").status_code == 200
        assert client.get(f"/api/jobs/{job_id}/artifacts/transcript_json").status_code == 200
        assert client.get("/api/jobs").json()["total"] == 1
        assert client.delete(f"/api/jobs/{job_id}").status_code == 200
        assert client.get(f"/api/jobs/{job_id}").status_code == 404
        assert client.delete("/api/session").status_code == 200
        assert client.get("/api/jobs").status_code == 401


def test_tokens_csrf_and_request_limits(settings, web_config):
    app = create_app(settings, web_config, start_workers=False)
    with TestClient(app) as client:
        assert client.post("/api/session", json={"token": "incorrect"}).status_code == 401
        assert TOKEN not in client.post("/api/session", json={"token": "x" * 600}).text
        assert (
            client.post(
                "/api/session",
                json={"token": TOKEN},
                headers={"Origin": "https://elsewhere.example"},
            ).status_code
            == 403
        )
        headers = {"Authorization": "Bearer " + TOKEN}
        response = client.get("/api/jobs", headers=headers)
        assert response.status_code == 200
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
        assert client.get("/api/jobs?limit=1000", headers=headers).status_code == 422
        assert client.get("/api/jobs/not-a-job", headers=headers).status_code == 404
        assert (
            client.post(
                "/api/jobs", headers=headers | {"Content-Length": "30000000"}, content=b""
            ).status_code
            == 413
        )
        assert client.get("/api/capabilities", headers=headers).status_code == 200
        assert "fixture-groq" not in client.get("/api/capabilities", headers=headers).text
        for _ in range(10):
            client.post("/api/session", json={"token": "wrong"})
        assert client.post("/api/session", json={"token": "wrong"}).status_code == 429
    with pytest.raises(ConfigurationError, match="24 random"):
        create_app(settings, web_config.model_copy(update={"api_token": SecretStr("")}))


def test_upload_validation_queue_cancellation_and_recovery(settings, web_config, research_pdf):
    web_config.max_queue = 1
    app = create_app(settings, web_config, start_workers=False)
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer " + TOKEN
        assert client.post("/api/jobs", files={"file": ("paper.txt", b"text")}).status_code == 422
        assert (
            client.post("/api/jobs", files={"file": ("paper.pdf", b"not a pdf")}).status_code == 400
        )
        assert client.get("/api/jobs").json()["total"] == 0
        response = upload(client, research_pdf)
        assert response.status_code == 202
        job_id = response.json()["id"]
        assert upload(client, research_pdf).status_code == 400
        assert client.delete(f"/api/jobs/{job_id}").status_code == 409
        assert client.get(f"/api/jobs/{job_id}/transcript").status_code == 409
        assert client.get(f"/api/jobs/{job_id}/artifacts/audio").status_code == 409
        assert client.post(f"/api/jobs/{job_id}/retry").status_code == 409
        assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 202
        assert client.get(f"/api/jobs/{job_id}").json()["state"] == "cancelled"
        assert client.post(f"/api/jobs/{job_id}/retry").status_code == 202
        store = app.state.store
        store.update(job_id, state="generating_transcript")
        assert store.recover() == [job_id]
        assert store.get(job_id)["state"] == "queued"
        assert store.claim(job_id)["state"] == "generating_transcript"
        assert store.claim(job_id) is None
        with pytest.raises(InputError):
            store.enqueue(job_id, "transcript")
        store.update(job_id, state="failed")
        assert client.delete(f"/api/jobs/{job_id}").status_code == 200
        assert not store.directory(job_id).exists()


def test_failed_worker_can_be_retried(settings, web_config, research_pdf):
    calls = []

    def factory(*args):
        calls.append(True)
        if len(calls) == 1:
            raise ProviderError("Controlled provider outage.")
        return generated_transcript(*args)

    with TestClient(create_app(settings, web_config, transcript_factory=factory)) as client:
        client.headers["Authorization"] = "Bearer " + TOKEN
        job_id = upload(client, research_pdf).json()["id"]
        assert wait_for(client, job_id, {"failed"})["error"] == "Controlled provider outage."
        assert client.post(f"/api/jobs/{job_id}/retry").status_code == 202
        assert wait_for(client, job_id, {"ready", "failed"})["state"] == "ready"


def test_job_storage_limit_and_invalid_settings(web_config):
    web_config.max_jobs = 1
    store = JobStore(web_config)
    from doc2podcast.models import EpisodeConfig

    job = store.create("source.pdf", EpisodeConfig())
    store.update(job["id"], state="failed")
    with pytest.raises(InputError, match="storage is full"):
        store.create("another.pdf", EpisodeConfig())
    with pytest.raises(ValueError):
        store.update(job["id"], unsafe="value")
    with pytest.raises(InputError):
        store.get("0" * 32)
    with pytest.raises(InputError):
        store.directory("../outside")
