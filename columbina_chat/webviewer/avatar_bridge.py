from __future__ import annotations

import asyncio
import json
import threading


class AvatarBridgeServer:
    """One-way WebSocket bridge: Python pushes mouth-envelope messages to
    whatever browser tab has the avatar viewer open, so the jaw bone can be
    driven in sync with audio that's actually playing through the speakers.

    Runs its own asyncio event loop on a dedicated thread so the rest of the
    app (plain threads, no asyncio) can call `broadcast_mouth_envelope`
    synchronously from anywhere -- including from RealtimeSpeech's playback
    thread -- without needing to be async itself.
    """

    def __init__(self, *, host: str = "127.0.0.1", port: int = 8766):
        self.host = host
        self.port = port
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._server = None
        self._clients: set = set()
        self._ready = threading.Event()

    @property
    def url(self) -> str:
        return f"ws://{self.host}:{self.port}/"

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run_loop, name="avatar-bridge", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5.0)

    def _run_loop(self) -> None:
        try:
            import websockets
        except ModuleNotFoundError:
            print(
                "Avatar lip-sync unavailable: the 'websockets' package is not installed "
                '(pip install -e ".[avatar]"). Continuing without it.'
            )
            self._ready.set()
            return

        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)

        async def _handler(websocket) -> None:
            self._clients.add(websocket)
            try:
                async for _message in websocket:
                    pass  # Browser -> Python messages aren't used; connection is one-way.
            except Exception:
                pass
            finally:
                self._clients.discard(websocket)

        async def _serve() -> None:
            self._server = await websockets.serve(_handler, self.host, self.port)
            self._ready.set()
            await self._server.wait_closed()

        try:
            self._loop.run_until_complete(_serve())
        except Exception as exc:
            print(f"Avatar lip-sync bridge failed to start: {type(exc).__name__}: {exc}")
            self._ready.set()  # Unblock start() even if serve() failed to bind.
        finally:
            self._loop.close()

    def broadcast_mouth_envelope(self, *, turn: int, envelope: list[float], frame_ms: int) -> None:
        """Fire-and-forget; safe to call even if the bridge never started,
        has no connected clients, or the event loop has already stopped."""
        if self._loop is None or self._loop.is_closed():
            return
        message = json.dumps({"type": "mouth", "turn": turn, "envelope": envelope, "frame_ms": frame_ms})
        try:
            asyncio.run_coroutine_threadsafe(self._broadcast(message), self._loop)
        except RuntimeError:
            pass

    def broadcast_expression(self, *, turn: int, expression: str) -> None:
        """Tells the avatar which VRM facial expression matches the mood of
        the reply now being spoken for `turn`. Same fire-and-forget contract
        as broadcast_mouth_envelope."""
        if self._loop is None or self._loop.is_closed():
            return
        message = json.dumps({"type": "expression", "turn": turn, "expression": expression})
        try:
            asyncio.run_coroutine_threadsafe(self._broadcast(message), self._loop)
        except RuntimeError:
            pass

    async def _broadcast(self, message: str) -> None:
        if not self._clients:
            return
        for client in list(self._clients):
            try:
                await client.send(message)
            except Exception:
                self._clients.discard(client)

    def stop(self) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        if self._server is not None:
            self._loop.call_soon_threadsafe(self._server.close)
        if self._thread is not None:
            self._thread.join(timeout=3)
