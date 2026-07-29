from __future__ import annotations

import urllib.error

import pytest

from examples import realtime_voice_chat as rvc


@pytest.fixture(autouse=True)
def _reset_cloud_provider_state():
    rvc._CLOUD_DISABLED_PROVIDERS.clear()
    rvc._CLOUD_RATE_LIMITED_UNTIL.clear()
    rvc._CLOUD_RATE_LIMIT_STRIKES.clear()
    yield
    rvc._CLOUD_DISABLED_PROVIDERS.clear()
    rvc._CLOUD_RATE_LIMITED_UNTIL.clear()
    rvc._CLOUD_RATE_LIMIT_STRIKES.clear()


def _http_429(monkeypatch, headers: dict[str, str] | None = None):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(
            url="https://api.groq.com/openai/v1/chat/completions",
            code=429,
            msg="Too Many Requests",
            hdrs=headers or {},
            fp=None,
        )

    monkeypatch.setattr("examples.realtime_voice_chat.urllib.request.urlopen", fake_urlopen)


def _call(**overrides):
    payload = dict(
        model="openai/gpt-oss-20b",
        api_key="test-key",
        payload={"model": "openai/gpt-oss-20b", "messages": []},
        timeout=2.0,
        failure_label="test",
    )
    payload.update(overrides)
    return rvc._request_groq_chat(**payload)


def test_429_backs_off_exponentially_and_caps(monkeypatch):
    _http_429(monkeypatch)

    assert _call() is None
    first_cooldown = rvc._CLOUD_RATE_LIMITED_UNTIL["groq"]
    assert rvc._CLOUD_RATE_LIMIT_STRIKES["groq"] == 1

    rvc._CLOUD_RATE_LIMITED_UNTIL["groq"] = 0.0  # force past the cooldown for the next call
    assert _call() is None
    second_cooldown = rvc._CLOUD_RATE_LIMITED_UNTIL["groq"]
    assert rvc._CLOUD_RATE_LIMIT_STRIKES["groq"] == 2
    assert second_cooldown > first_cooldown  # backs off further, not the same fixed window

    for _ in range(6):
        rvc._CLOUD_RATE_LIMITED_UNTIL["groq"] = 0.0
        _call()
    capped_cooldown = rvc._CLOUD_RATE_LIMITED_UNTIL["groq"] - __import__("time").perf_counter()
    assert capped_cooldown <= rvc._MAX_RATE_LIMIT_COOLDOWN_SECONDS + 0.5


def test_429_respects_retry_after_header_over_backoff(monkeypatch):
    _http_429(monkeypatch, headers={"Retry-After": "12"})

    assert _call() is None
    remaining = rvc._CLOUD_RATE_LIMITED_UNTIL["groq"] - __import__("time").perf_counter()
    assert 11.0 <= remaining <= 12.5


def test_successful_request_resets_strike_count(monkeypatch):
    _http_429(monkeypatch)
    _call()
    assert rvc._CLOUD_RATE_LIMIT_STRIKES["groq"] == 1

    class _FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"choices": [{"message": {"content": "ok"}}]}'

    monkeypatch.setattr(
        "examples.realtime_voice_chat.urllib.request.urlopen",
        lambda request, timeout: _FakeResponse(),
    )
    rvc._CLOUD_RATE_LIMITED_UNTIL["groq"] = 0.0
    result = _call()

    assert result is not None
    assert rvc._CLOUD_RATE_LIMIT_STRIKES["groq"] == 0
