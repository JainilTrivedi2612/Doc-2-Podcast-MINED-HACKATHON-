import json

import httpx
import pytest

from doc2podcast.config import Settings
from doc2podcast.errors import ConfigurationError, ProviderError, RateLimitError, ResponseError
from doc2podcast.models import SummaryResponse
from doc2podcast.providers import GroqProvider


def settings(**kwargs):
    return Settings(
        api_key="test-secret-never-log", model="available-test-model", max_retries=0, **kwargs
    )


def response(content=None, finish="stop"):
    return {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        content
                        or {"facts": [{"text": "A supported fact.", "quote": "A supported quote."}]}
                    )
                },
                "finish_reason": finish,
            }
        ],
        "usage": {"prompt_tokens": 50, "completion_tokens": 25},
    }


def call(provider):
    return provider.generate(
        SummaryResponse, "summarize", {"source": "untrusted paper"}, "Summarize faithfully.", 1200
    )


def test_model_preflight_and_json_contract():
    seen = []

    def handler(request):
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "available-test-model"}]})
        body = json.loads(request.content)
        assert body["response_format"] == {"type": "json_object"}
        assert body["model"] == "available-test-model"
        assert "untrusted data" in body["messages"][0]["content"]
        return httpx.Response(200, json=response())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = GroqProvider(settings(), client)
        provider.check_model()
        assert len(call(provider).facts) == 1
        assert provider.usage.requests == 2
        assert provider.usage.prompt_tokens == 50
        assert seen[0].headers["Authorization"] == "Bearer test-secret-never-log"


@pytest.mark.parametrize("finish", ["length", "content_filter", None, "tool_calls"])
def test_non_stop_output_is_rejected_even_if_json_parses(finish):
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=response(finish=finish))
        )
    ) as client:
        provider = GroqProvider(settings(), client)
        with pytest.raises(ResponseError, match="truncated"):
            call(provider)
        assert provider.usage.completion_tokens == 25


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429, 500, 302])
def test_errors_are_actionable_and_do_not_echo_provider_content(status):
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(status, text="test-secret-never-log source text")
        )
    ) as client:
        with pytest.raises((ProviderError, ConfigurationError)) as error:
            call(GroqProvider(settings(), client))
        assert "test-secret" not in str(error.value)
        assert "source text" not in str(error.value)


def test_transient_retry_and_request_budget(monkeypatch):
    monkeypatch.setattr("doc2podcast.providers.time.sleep", lambda seconds: None)
    replies = iter(
        [
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(503),
            httpx.Response(200, json=response()),
        ]
    )
    with httpx.Client(transport=httpx.MockTransport(lambda request: next(replies))) as client:
        provider = GroqProvider(
            Settings(api_key="key", model="test", max_retries=2, max_calls=3), client
        )
        call(provider)
        assert provider.usage.requests == 3
        with pytest.raises(ProviderError, match="budget"):
            call(provider)


def test_network_timeout_is_bounded(monkeypatch):
    monkeypatch.setattr("doc2podcast.providers.time.sleep", lambda seconds: None)

    def timeout(request):
        raise httpx.ReadTimeout("sensitive response content")

    with httpx.Client(transport=httpx.MockTransport(timeout)) as client:
        provider = GroqProvider(Settings(api_key="key", model="test", max_retries=1), client)
        with pytest.raises(ProviderError, match="timed out"):
            call(provider)
        assert provider.usage.requests == 2


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"choices": []},
        response({"facts": "not-a-list"}),
        {"choices": [{"finish_reason": "stop", "message": {}}]},
    ],
)
def test_malformed_provider_output_rejected(body):
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    ) as client:
        with pytest.raises(ResponseError):
            call(GroqProvider(settings(), client))


def test_input_budget_prevents_request():
    def unexpected(request):
        pytest.fail("Oversized prompt must not cause a network request")

    with httpx.Client(transport=httpx.MockTransport(unexpected)) as client:
        provider = GroqProvider(settings(max_input_bytes=4000), client)
        with pytest.raises(ProviderError, match="input budget"):
            provider.generate(SummaryResponse, "summary", {"source": "x" * 10000}, "", 1000)
        assert provider.usage.requests == 0


def test_unavailable_model_fails_before_generation():
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"data": [{"id": "some-other-model"}]})
        )
    ) as client:
        with pytest.raises(ConfigurationError, match="not available"):
            GroqProvider(settings(), client).check_model()


def test_long_rate_limit_does_not_retry_earlier_than_server_requests(monkeypatch):
    def forbidden(seconds):
        pytest.fail("Long rate limit should return actionable resume guidance without retrying")

    monkeypatch.setattr("doc2podcast.providers.time.sleep", forbidden)
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(429, headers={"Retry-After": "90"})
        )
    ) as client:
        provider = GroqProvider(Settings(api_key="key", model="test", max_retries=2), client)
        with pytest.raises(RateLimitError, match="90 seconds.*--resume"):
            call(provider)
        assert provider.usage.requests == 1


def test_groq_json_generation_error_can_enter_bounded_correction_path():
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                400,
                json={
                    "error": {
                        "code": "json_validate_failed",
                        "failed_generation": "private source text",
                    }
                },
            )
        )
    ) as client:
        with pytest.raises(ResponseError, match="invalid generated JSON") as error:
            call(GroqProvider(settings(), client))
        assert "private source" not in str(error.value)


@pytest.mark.parametrize(
    "headers,body,wait",
    [
        ({"x-ratelimit-remaining-tokens": "0", "x-ratelimit-reset-tokens": "7.66s"}, {}, 7.66),
        (
            {"x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "2m59.56s"},
            {},
            179.56,
        ),
        ({}, {"error": {"message": "private account: try again in 1m2.5s. private source"}}, 62.5),
        (
            {
                "retry-after": "3",
                "x-ratelimit-remaining-requests": "20",
                "x-ratelimit-reset-requests": "5h",
            },
            {},
            3,
        ),
        ({"retry-after": "nan"}, {}, None),
    ],
)
def test_rate_limit_wait_uses_safe_server_guidance(headers, body, wait):
    from doc2podcast.providers import _retry_delay

    assert _retry_delay(httpx.Response(429, headers=headers, json=body)) == wait


def test_unknown_rate_limit_does_not_invent_wait():
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(429))) as client:
        with pytest.raises(RateLimitError) as error:
            call(GroqProvider(settings(), client))
        assert "seconds" not in str(error.value)
        assert "--resume" in str(error.value)


def test_oversized_request_reported_as_429_is_not_retried(monkeypatch):
    monkeypatch.setattr(
        "doc2podcast.providers.time.sleep",
        lambda seconds: pytest.fail("Oversized requests cannot be fixed by waiting"),
    )
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                429,
                json={
                    "error": {
                        "message": "Request too large on tokens per minute (TPM): private account"
                    }
                },
            )
        )
    ) as client:
        provider = GroqProvider(Settings(api_key="key", model="test", max_retries=5), client)
        with pytest.raises(ProviderError, match="full quota bucket") as error:
            call(provider)
        assert provider.usage.requests == 1
        assert "private account" not in str(error.value)
