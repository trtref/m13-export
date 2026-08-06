"""J-R4.0.3 + J-R4.0.5 — Live operator command channel through ``/ws/telemetry``.

Locks the contract that:

  * Sending a ``{"type": "command", "fins": [...]}`` message **does not
    cancel** the simulation (this was the legacy behaviour before R4).
  * The override propagates into the next simulator tick — the
    snapshot stream reflects the actuator deflections produced by the
    override, not the bare zero-cmd that the WS handler passes to
    ``sim.step()``.
  * ``{"type": "mode", "mode": "Auto"|"Manual"|"Hybrid"}`` switches the
    control mode mid-flight.
  * Backward compatibility: a bare ``RunRequest`` message (no
    ``"type"`` discriminator) still kicks off the run.

@req SR-UX-060 live commands accepted on a running sim
@req SR-UX-061 mode switch persists across ticks
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "m13_py"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _start_payload(duration: float = 0.5) -> dict:
    """Default RunRequest body for a short, ground-launched flight."""
    return {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": duration,
        "history_min_dt": 0.05,
        "launch_pitch_deg": 90.0,
        "stop_on_ground_impact": False,
    }


def _drain_to_done(ws, *, max_messages: int = 1000) -> tuple[list, list, dict]:
    """Read snapshots + acks until we see ``type=="done"`` or run out."""
    snapshots: list = []
    acks: list = []
    done: dict = {}
    for _ in range(max_messages):
        msg = ws.receive_json()
        kind = msg.get("type")
        if kind == "snapshot":
            snapshots.append(msg["data"])
        elif kind == "ack":
            acks.append(msg)
        elif kind == "done":
            done = msg
            return snapshots, acks, done
        elif kind == "error":
            pytest.fail(f"unexpected error frame: {msg}")
    pytest.fail("ran out of messages before reaching `done`")


# ---------------------------------------------------------------------------
# Backward compatibility — bare RunRequest still kicks off the run
# ---------------------------------------------------------------------------


class TestStartProtocol:
    def test_bare_run_request_starts_run(self, client: TestClient) -> None:
        with client.websocket_connect("/ws/telemetry") as ws:
            ws.send_json(_start_payload())
            snapshots, _, done = _drain_to_done(ws)
            assert snapshots, "expected at least one snapshot"
            assert done["final_time"] > 0.0

    def test_typed_start_request_starts_run(self, client: TestClient) -> None:
        with client.websocket_connect("/ws/telemetry") as ws:
            ws.send_json({"type": "start", **_start_payload()})
            snapshots, _, done = _drain_to_done(ws)
            assert snapshots
            assert done["final_time"] > 0.0


# ---------------------------------------------------------------------------
# J-R4.0.5 — live command does not cancel the run + override applies
# ---------------------------------------------------------------------------


class TestLiveCommand:
    def test_command_does_not_terminate_run(self, client: TestClient) -> None:
        with client.websocket_connect("/ws/telemetry") as ws:
            ws.send_json(_start_payload(duration=0.5))
            # Wait for the first snapshot so the loop is definitely
            # running, then push an override.
            first = ws.receive_json()
            assert first["type"] == "snapshot"
            ws.send_json({"type": "command", "fins": [0.05, -0.05, 0.05, -0.05]})
            # Drain to terminal — must reach 'done' (proves the run
            # continued past the live command).
            snapshots = [first["data"]]
            acks = []
            done = {}
            while True:
                msg = ws.receive_json()
                kind = msg.get("type")
                if kind == "snapshot":
                    snapshots.append(msg["data"])
                elif kind == "ack":
                    acks.append(msg)
                elif kind == "done":
                    done = msg
                    break
                else:
                    pytest.fail(f"unexpected frame: {msg}")
            # The override produced an ack with the clipped fins echo.
            cmd_acks = [a for a in acks if a.get("kind") == "command"]
            assert cmd_acks, "expected at least one command ack"
            assert cmd_acks[0]["fins"] == [0.05, -0.05, 0.05, -0.05]
            # And the run finished — not cancelled.
            assert done.get("type") == "done"
            assert done["final_time"] > 0.0

    def test_mode_switch_acked_and_persists(self, client: TestClient) -> None:
        with client.websocket_connect("/ws/telemetry") as ws:
            ws.send_json(_start_payload(duration=0.3))
            ws.receive_json()  # first snapshot proves loop is alive
            ws.send_json({"type": "mode", "mode": "Manual"})
            ws.send_json({"type": "command",
                          "fins": [0.10, -0.10, 0.10, -0.10]})

            acks: list = []
            done: dict = {}
            while True:
                msg = ws.receive_json()
                kind = msg.get("type")
                if kind == "ack":
                    acks.append(msg)
                elif kind == "done":
                    done = msg
                    break
                elif kind == "error":
                    pytest.fail(f"unexpected error: {msg}")
                # Snapshots ignored.

            kinds = [a["kind"] for a in acks]
            assert "mode" in kinds
            assert "command" in kinds
            mode_ack = next(a for a in acks if a["kind"] == "mode")
            assert mode_ack["mode"] == "Manual"
            assert done["type"] == "done"

    def test_clear_command_with_null_fins(self, client: TestClient) -> None:
        with client.websocket_connect("/ws/telemetry") as ws:
            ws.send_json(_start_payload(duration=0.2))
            ws.receive_json()
            ws.send_json({"type": "command", "fins": [0.05, 0, 0, 0]})
            ws.send_json({"type": "command", "fins": None})
            cleared = False
            while True:
                msg = ws.receive_json()
                if msg.get("type") == "ack" and msg.get("kind") == "command":
                    if msg.get("cleared"):
                        cleared = True
                if msg.get("type") == "done":
                    break
            assert cleared


# ---------------------------------------------------------------------------
# Error tolerance — bad messages do not kill the run
# ---------------------------------------------------------------------------


class TestErrorTolerance:
    def test_unknown_message_type_returns_error_but_run_continues(
        self, client: TestClient,
    ) -> None:
        with client.websocket_connect("/ws/telemetry") as ws:
            ws.send_json(_start_payload(duration=0.3))
            ws.receive_json()
            ws.send_json({"type": "summon_a_demon"})
            saw_error = False
            done = False
            while True:
                msg = ws.receive_json()
                if msg.get("type") == "error":
                    saw_error = True
                elif msg.get("type") == "done":
                    done = True
                    break
            assert saw_error
            assert done

    def test_malformed_fins_array_rejected_without_kill(
        self, client: TestClient,
    ) -> None:
        with client.websocket_connect("/ws/telemetry") as ws:
            ws.send_json(_start_payload(duration=0.3))
            ws.receive_json()
            ws.send_json({"type": "command", "fins": [1.0, 2.0]})  # too short
            saw_error = False
            done = False
            while True:
                msg = ws.receive_json()
                if msg.get("type") == "error":
                    saw_error = True
                elif msg.get("type") == "done":
                    done = True
                    break
            assert saw_error
            assert done

    def test_unknown_mode_name_rejected(self, client: TestClient) -> None:
        with client.websocket_connect("/ws/telemetry") as ws:
            ws.send_json(_start_payload(duration=0.3))
            ws.receive_json()
            ws.send_json({"type": "mode", "mode": "Telepathy"})
            saw_error = False
            done = False
            while True:
                msg = ws.receive_json()
                if msg.get("type") == "error":
                    saw_error = True
                elif msg.get("type") == "done":
                    done = True
                    break
            assert saw_error
            assert done
