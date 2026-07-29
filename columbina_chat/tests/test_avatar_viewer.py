from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

from webviewer.viewer_server import AvatarViewerServer


@pytest.fixture
def dummy_model(tmp_path):
    model_path = tmp_path / "dummy.glb"
    model_path.write_bytes(b"glTF-fake-binary-content")
    return model_path


def test_start_raises_when_model_missing(tmp_path):
    server = AvatarViewerServer(model_path=tmp_path / "missing.glb", port=0)
    with pytest.raises(FileNotFoundError):
        server.start(open_browser=False)


def test_serves_index_and_model(dummy_model):
    server = AvatarViewerServer(model_path=dummy_model, port=8798)
    server.start(open_browser=False)
    try:
        with urllib.request.urlopen(server.url) as response:
            assert response.status == 200
            assert response.headers.get("Content-Type", "").startswith("text/html")
            assert b"<html" in response.read().lower()

        with urllib.request.urlopen(server.url + "model.glb") as response:
            assert response.status == 200
            assert response.headers.get("Content-Type") == "model/gltf-binary"
            assert response.read() == dummy_model.read_bytes()
    finally:
        server.stop()


def test_config_json_reports_bridge_port(dummy_model):
    server = AvatarViewerServer(model_path=dummy_model, port=8793, bridge_port=8766)
    server.start(open_browser=False)
    try:
        with urllib.request.urlopen(server.url + "config.json") as response:
            assert response.status == 200
            assert response.headers.get("Content-Type") == "application/json"
            assert json.loads(response.read()) == {"bridge_port": 8766, "model_path": "/model.glb"}
    finally:
        server.stop()


def test_config_json_reports_null_bridge_port_when_lip_sync_disabled(dummy_model):
    server = AvatarViewerServer(model_path=dummy_model, port=8792, bridge_port=None)
    server.start(open_browser=False)
    try:
        with urllib.request.urlopen(server.url + "config.json") as response:
            assert json.loads(response.read()) == {"bridge_port": None, "model_path": "/model.glb"}
    finally:
        server.stop()


def test_config_json_reports_vrm_model_route(tmp_path):
    model_path = tmp_path / "avatar.vrm"
    model_path.write_bytes(b"glTF-fake-binary-content")
    server = AvatarViewerServer(model_path=model_path, port=8791)
    server.start(open_browser=False)
    try:
        with urllib.request.urlopen(server.url + "config.json") as response:
            assert json.loads(response.read())["model_path"] == "/model.vrm"
        with urllib.request.urlopen(server.url + "model.vrm") as response:
            assert response.read() == model_path.read_bytes()
    finally:
        server.stop()


def test_stop_closes_the_server(dummy_model):
    server = AvatarViewerServer(model_path=dummy_model, port=8797)
    server.start(open_browser=False)
    server.stop()

    with pytest.raises(urllib.error.URLError):
        urllib.request.urlopen(server.url, timeout=1)
