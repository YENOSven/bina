from __future__ import annotations

import functools
import http.server
import json
import mimetypes
import threading
import webbrowser
from pathlib import Path

VIEWER_DIR = Path(__file__).resolve().parent

mimetypes.add_type("model/gltf-binary", ".glb")
mimetypes.add_type("model/gltf-binary", ".vrm")
mimetypes.add_type("text/javascript", ".js")


class _ViewerRequestHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, model_path: Path, model_route: str, bridge_port: int | None, **kwargs):
        self._model_path = model_path
        self._model_route = model_route
        self._bridge_port = bridge_port
        super().__init__(*args, directory=str(VIEWER_DIR), **kwargs)

    def translate_path(self, path: str) -> str:
        if path.split("?", 1)[0] == self._model_route:
            return str(self._model_path)
        return super().translate_path(path)

    def do_GET(self) -> None:  # noqa: N802 -- http.server's naming convention
        if self.path.split("?", 1)[0] == "/config.json":
            body = json.dumps({"bridge_port": self._bridge_port, "model_path": self._model_route}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, format: str, *args) -> None:
        pass  # Keep the voice-chat console output focused on the conversation.


class AvatarViewerServer:
    """Serves the static Three.js viewer, the configured avatar model (any
    glTF-based format -- .glb or .vrm, both are binary glTF underneath), and
    a /config.json telling the page the model's URL path and which port (if
    any) the lip-sync WebSocket bridge (see avatar_bridge.py) is listening on.
    """

    def __init__(
        self,
        *,
        model_path: Path,
        host: str = "127.0.0.1",
        port: int = 8765,
        bridge_port: int | None = None,
    ):
        self.model_path = Path(model_path)
        self.model_route = f"/model{self.model_path.suffix or '.glb'}"
        self.host = host
        self.port = port
        self.bridge_port = bridge_port
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def start(self, *, open_browser: bool = True) -> None:
        if not self.model_path.is_file():
            raise FileNotFoundError(f"Avatar model not found: {self.model_path}")
        handler = functools.partial(
            _ViewerRequestHandler,
            model_path=self.model_path,
            model_route=self.model_route,
            bridge_port=self.bridge_port,
        )
        self._httpd = http.server.ThreadingHTTPServer((self.host, self.port), handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="avatar-viewer", daemon=True)
        self._thread.start()
        if open_browser:
            webbrowser.open(self.url)

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
