from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from examples.realtime_voice_chat import AddressivityVerdict, _check_addressed_to_columbina


def _base_args(**overrides) -> SimpleNamespace:
    defaults = dict(cloud_critique_model="openai/gpt-oss-20b", addressivity_check_timeout_seconds=1.5)
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


class _FakeResponse:
    def __init__(self, payload: dict):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self._payload).encode("utf-8")


def _fake_urlopen_returning(content: str):
    def fake_urlopen(request, timeout):
        return _FakeResponse({"choices": [{"message": {"content": content}}]})

    return fake_urlopen


def test_addressivity_verdict_parses_valid_json():
    verdict = AddressivityVerdict.model_validate_json('{"directed_at_columbina": false, "confidence": 0.9}')
    assert verdict.directed_at_columbina is False
    assert verdict.confidence == 0.9


def test_addressivity_verdict_rejects_malformed_json():
    with pytest.raises(Exception):
        AddressivityVerdict.model_validate_json("not json")


def test_check_addressed_fails_open_when_no_api_key(monkeypatch):
    for name in ("GROQ_RESPONDER_API_KEY", "GROK_RESPONDER_API_KEY", "GROQ_API_KEY", "GROK_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("network should not be called without an api key")

    monkeypatch.setattr("examples.realtime_voice_chat.urllib.request.urlopen", fail_if_called)

    result = _check_addressed_to_columbina(user_text="whatever someone nearby said", history=[], args=_base_args())

    assert result is True


def test_check_addressed_true_when_classifier_says_directed(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(
        "examples.realtime_voice_chat.urllib.request.urlopen",
        _fake_urlopen_returning('{"directed_at_columbina": true, "confidence": 0.9}'),
    )

    result = _check_addressed_to_columbina(
        user_text="What do you think about that?", history=[], args=_base_args()
    )

    assert result is True


def test_check_addressed_false_on_confident_background_chatter(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(
        "examples.realtime_voice_chat.urllib.request.urlopen",
        _fake_urlopen_returning('{"directed_at_columbina": false, "confidence": 0.85}'),
    )

    result = _check_addressed_to_columbina(
        user_text="yeah I'll grab dinner later, see you then", history=[], args=_base_args()
    )

    assert result is False


def test_check_addressed_true_when_confidence_below_threshold(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(
        "examples.realtime_voice_chat.urllib.request.urlopen",
        _fake_urlopen_returning('{"directed_at_columbina": false, "confidence": 0.4}'),
    )

    result = _check_addressed_to_columbina(user_text="ambiguous mumbling", history=[], args=_base_args())

    assert result is True


def test_check_addressed_fails_open_on_malformed_response(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(
        "examples.realtime_voice_chat.urllib.request.urlopen",
        _fake_urlopen_returning("not valid json"),
    )

    result = _check_addressed_to_columbina(user_text="anything", history=[], args=_base_args())

    assert result is True


def test_check_addressed_includes_recent_history_as_context(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    captured = {}

    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return _FakeResponse({"choices": [{"message": {"content": '{"directed_at_columbina": true, "confidence": 0.9}'}}]})

    monkeypatch.setattr("examples.realtime_voice_chat.urllib.request.urlopen", fake_urlopen)

    history = [
        {"role": "user", "content": "Tell me about the moon."},
        {"role": "assistant", "content": "It's lovely tonight."},
    ]
    _check_addressed_to_columbina(user_text="What else?", history=history, args=_base_args())

    user_message = next(m["content"] for m in captured["body"]["messages"] if m["role"] == "user")
    assert "Tell me about the moon." in user_message
    assert "What else?" in user_message
