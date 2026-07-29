from __future__ import annotations

import asyncio
import time

import numpy as np
import pytest
import websockets

from examples.realtime_voice_chat import PcmAudio, _compute_mouth_envelope
from webviewer.avatar_bridge import AvatarBridgeServer


def _tone_pcm(*, seconds: float, amplitude: int, sample_rate: int = 32000) -> PcmAudio:
    frame_count = int(sample_rate * seconds)
    samples = np.full((frame_count, 1), amplitude, dtype=np.int16)
    return PcmAudio(samples=samples, sample_rate=sample_rate, channels=1)


def test_mouth_envelope_empty_for_empty_audio():
    silent = PcmAudio(samples=np.zeros((0, 1), dtype=np.int16), sample_rate=32000, channels=1)
    assert _compute_mouth_envelope(silent) == []


def test_mouth_envelope_near_zero_for_silence():
    silence = _tone_pcm(seconds=0.5, amplitude=0)
    envelope = _compute_mouth_envelope(silence)
    assert len(envelope) > 0
    assert all(value == 0.0 for value in envelope)


def test_mouth_envelope_near_one_for_loud_constant_tone():
    loud = _tone_pcm(seconds=0.3, amplitude=20000)
    envelope = _compute_mouth_envelope(loud)
    assert len(envelope) > 0
    assert all(value == pytest.approx(1.0, abs=0.01) for value in envelope)


def test_mouth_envelope_frame_count_matches_duration():
    audio = _tone_pcm(seconds=0.5, amplitude=5000, sample_rate=32000)
    envelope = _compute_mouth_envelope(audio, frame_ms=50)
    # 0.5s / 50ms = 10 windows.
    assert len(envelope) == 10


def test_bridge_broadcast_is_a_no_op_with_no_clients_and_before_start():
    server = AvatarBridgeServer(port=8795)
    server.broadcast_mouth_envelope(turn=1, envelope=[0.5], frame_ms=50)  # must not raise
    server.broadcast_expression(turn=1, expression="happy")  # must not raise

    server.start()
    try:
        server.broadcast_mouth_envelope(turn=1, envelope=[0.5], frame_ms=50)  # still must not raise
        server.broadcast_expression(turn=1, expression="happy")  # still must not raise
    finally:
        server.stop()


def test_bridge_delivers_expression_to_connected_client():
    server = AvatarBridgeServer(port=8793)
    server.start()
    try:
        async def run():
            async with websockets.connect("ws://127.0.0.1:8793/") as client:
                await asyncio.sleep(0.2)
                server.broadcast_expression(turn=3, expression="sad")
                return await asyncio.wait_for(client.recv(), timeout=3.0)

        raw = asyncio.run(run())
        import json

        message = json.loads(raw)
        assert message == {"type": "expression", "turn": 3, "expression": "sad"}
    finally:
        server.stop()


def test_bridge_delivers_envelope_to_connected_client():
    server = AvatarBridgeServer(port=8794)
    server.start()
    try:
        async def run():
            async with websockets.connect("ws://127.0.0.1:8794/") as client:
                await asyncio.sleep(0.2)
                server.broadcast_mouth_envelope(turn=7, envelope=[0.1, 0.9], frame_ms=40)
                return await asyncio.wait_for(client.recv(), timeout=3.0)

        raw = asyncio.run(run())
        import json

        message = json.loads(raw)
        assert message == {"type": "mouth", "turn": 7, "envelope": [0.1, 0.9], "frame_ms": 40}
    finally:
        server.stop()
