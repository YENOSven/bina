from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from examples.realtime_voice_chat import ConversationStateVerdict, _check_conversation_ended


def _base_args(**overrides) -> SimpleNamespace:
    defaults = dict(cloud_critique_model="openai/gpt-oss-20b")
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


def test_conversation_state_verdict_parses_valid_json():
    verdict = ConversationStateVerdict.model_validate_json(
        '{"conversation_ended": true, "confidence": 0.9, "reasoning": "User said goodbye."}'
    )
    assert verdict.conversation_ended is True
    assert verdict.confidence == 0.9


def test_conversation_state_verdict_rejects_malformed_json():
    with pytest.raises(Exception):
        ConversationStateVerdict.model_validate_json("not json")


def test_check_conversation_ended_false_when_no_api_key(monkeypatch):
    for name in ("GROQ_RESPONDER_API_KEY", "GROK_RESPONDER_API_KEY", "GROQ_API_KEY", "GROK_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("network should not be called without an api key")

    monkeypatch.setattr("examples.realtime_voice_chat.urllib.request.urlopen", fail_if_called)

    result = _check_conversation_ended(user_text="Bye Columbina", reply_text="Goodbye.", args=_base_args())

    assert result is False


def test_check_conversation_ended_true_on_high_confidence_farewell(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(
        "examples.realtime_voice_chat.urllib.request.urlopen",
        _fake_urlopen_returning('{"conversation_ended": true, "confidence": 0.9, "reasoning": "Farewell."}'),
    )

    result = _check_conversation_ended(
        user_text="Alright, talk to you later Columbina.",
        reply_text="Goodnight.",
        args=_base_args(),
    )

    assert result is True


def test_check_conversation_ended_false_below_confidence_threshold(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(
        "examples.realtime_voice_chat.urllib.request.urlopen",
        _fake_urlopen_returning('{"conversation_ended": true, "confidence": 0.4, "reasoning": "Unclear."}'),
    )

    result = _check_conversation_ended(user_text="Hmm, maybe.", reply_text="Okay.", args=_base_args())

    assert result is False


def test_check_conversation_ended_false_when_still_ongoing(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(
        "examples.realtime_voice_chat.urllib.request.urlopen",
        _fake_urlopen_returning('{"conversation_ended": false, "confidence": 0.95, "reasoning": "Still chatting."}'),
    )

    result = _check_conversation_ended(user_text="What else can you do?", reply_text="Lots of things.", args=_base_args())

    assert result is False


def test_check_conversation_ended_fails_open_on_malformed_response(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(
        "examples.realtime_voice_chat.urllib.request.urlopen",
        _fake_urlopen_returning("not valid json"),
    )

    result = _check_conversation_ended(user_text="Anything.", reply_text="Sure.", args=_base_args())

    assert result is False
