from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from examples.realtime_voice_chat import CritiqueVerdict, _critique_reply


def _base_args(**overrides) -> SimpleNamespace:
    defaults = dict(
        cloud_critique_enabled=True,
        cloud_critique_timeout_seconds=0.4,
        cloud_dialogue_timeout_seconds=3.0,
        cloud_critique_model="openai/gpt-oss-20b",
    )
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


def test_critique_verdict_parses_ok_true():
    verdict = CritiqueVerdict.model_validate_json('{"ok": true}')
    assert verdict.ok is True
    assert verdict.revised_text is None


def test_critique_verdict_parses_ok_false_with_revision():
    verdict = CritiqueVerdict.model_validate_json('{"ok": false, "revised_text": "Fixed line."}')
    assert verdict.ok is False
    assert verdict.revised_text == "Fixed line."


def test_critique_verdict_rejects_malformed_json():
    with pytest.raises(Exception):
        CritiqueVerdict.model_validate_json("not json at all")


def test_critique_reply_skipped_when_disabled(monkeypatch):
    called = False

    def fail_if_called(*_args, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("network should not be called when critique is disabled")

    monkeypatch.setattr("examples.realtime_voice_chat.urllib.request.urlopen", fail_if_called)
    args = _base_args(cloud_critique_enabled=False)

    result = _critique_reply(
        text="Original reply.",
        user_input="Hi.",
        api_key="test-key",
        args=args,
        elapsed_in_envelope=0.1,
    )

    assert result == "Original reply."
    assert called is False


def test_critique_reply_skipped_when_envelope_exhausted(monkeypatch):
    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("network should not be called with no budget left")

    monkeypatch.setattr("examples.realtime_voice_chat.urllib.request.urlopen", fail_if_called)
    args = _base_args()

    result = _critique_reply(
        text="Original reply.",
        user_input="Hi.",
        api_key="test-key",
        args=args,
        elapsed_in_envelope=2.99,  # only 0.01s left of the 3.0s envelope
    )

    assert result == "Original reply."


def test_critique_reply_uses_revision_when_flagged(monkeypatch):
    monkeypatch.setattr(
        "examples.realtime_voice_chat.urllib.request.urlopen",
        _fake_urlopen_returning('{"ok": false, "revised_text": "A cleaner reply."}'),
    )
    args = _base_args()

    result = _critique_reply(
        text="A gar bled, reply.",
        user_input="Hi.",
        api_key="test-key",
        args=args,
        elapsed_in_envelope=0.1,
    )

    assert result == "A cleaner reply."


def test_critique_reply_keeps_original_when_ok(monkeypatch):
    monkeypatch.setattr(
        "examples.realtime_voice_chat.urllib.request.urlopen",
        _fake_urlopen_returning('{"ok": true}'),
    )
    args = _base_args()

    result = _critique_reply(
        text="A perfectly fine reply.",
        user_input="Hi.",
        api_key="test-key",
        args=args,
        elapsed_in_envelope=0.1,
    )

    assert result == "A perfectly fine reply."


def test_critique_reply_fails_open_on_malformed_response(monkeypatch):
    monkeypatch.setattr(
        "examples.realtime_voice_chat.urllib.request.urlopen",
        _fake_urlopen_returning("not valid json"),
    )
    args = _base_args()

    result = _critique_reply(
        text="Original reply.",
        user_input="Hi.",
        api_key="test-key",
        args=args,
        elapsed_in_envelope=0.1,
    )

    assert result == "Original reply."
