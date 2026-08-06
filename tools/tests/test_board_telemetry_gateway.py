from __future__ import annotations

# @req SR-BRIDGE-TELEM-006

import importlib.util
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
GATEWAY_PATH = ROOT / "tools" / "board_telemetry_gateway.py"


def _load_gateway():
    spec = importlib.util.spec_from_file_location(
        "board_telemetry_gateway_under_test", GATEWAY_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_post_frames_uses_one_bounded_binary_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = _load_gateway()
    captured: dict[str, object] = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def fake_urlopen(req, timeout):
        captured["data"] = req.data
        captured["content_type"] = req.get_header("Content-type")
        captured["authorization"] = req.get_header("Authorization")
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr(gateway.request, "urlopen", fake_urlopen)
    status = gateway._post_frames(
        "http://gcs.test/board-telemetry",
        "secret",
        [b"frame-a", b"frame-b"],
        0.25,
    )

    assert status == 200
    assert captured == {
        "data": b"frame-aframe-b",
        "content_type": "application/octet-stream",
        "authorization": "Bearer secret",
        "timeout": 0.25,
    }


def test_post_frames_rejects_empty_batch() -> None:
    gateway = _load_gateway()
    with pytest.raises(ValueError, match="empty"):
        gateway._post_frames("http://gcs.test", "secret", [], 0.25)


def test_cli_bounds_batch_size_and_latency() -> None:
    gateway = _load_gateway()
    parser = gateway._parser()
    args = parser.parse_args(["--port", "/dev/null", "--flight-id", "f"])
    assert args.baud == 115200
    with pytest.raises(SystemExit):
        parser.parse_args(["--port", "/dev/null", "--flight-id", "f", "--batch-frames", "11"])
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                "--port",
                "/dev/null",
                "--flight-id",
                "f",
                "--batch-latency-ms",
                "0",
            ]
        )
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                "--port",
                "/dev/null",
                "--flight-id",
                "f",
                "--http-timeout",
                "0",
            ]
        )
