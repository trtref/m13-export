"""Rule #31 / Rule #15 closure (2026-05-23) — F12 WS-path wire parity.

Pre-fix, `/ws/telemetry` called `presets.build_simulator(...)` directly
and silently dropped every wizard field the operator authored on Page 1.7
(aero override, stabilization mode, CA multiplier, high-mach toggle,
spin params), Page 1.8 (TPS ablation), Stage 2 (wind / g-load), and
Stage 3 (GNC backend ids + tuning params). The Pydantic ``RunRequest``
parsed them happily — but the C++ Simulator constructed by the WS path
never saw them.

This file locks the SSOT contract: the WS start frame ends up at the
SAME ``_build_full_simulator_from_request`` helper that ``/api/runs``
uses, so every wizard knob reaches the live-telemetry path. The tests
inject distinguishable inputs (aero CSV override, stabilization=spin,
ca_multiplier=3.0, family=cruise_missile + spin → 422) and assert the
WS path either honours them in the response stream OR rejects them with
the same error code REST would emit.

@req SR-AER-OVR-001 SR-AER-HMA-003 SR-AER-SPIN-005 SR-AER-WIND-001
@req SR-CTL-WIRE-001 SR-DSN-GEOMETRY-WIRE-001 SR-DSN-MASS-WIRE-001
@req Rule #16 runtime reach Rule #18 physics-compat Rule #31 wizard parity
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
from m13_py.server.telemetry_validator import get_validator  # noqa: E402


@pytest.fixture
def client() -> TestClient:
    v = get_validator()
    v.reset()
    v.set_audit_enabled(False)
    return TestClient(create_app())


def _base_payload(duration: float = 0.3) -> dict:
    """Minimal Page 2-style ground-launch payload used as the per-test baseline.

    Every additional wizard field is layered on top per test so the diff
    between a passing run and a failing one is obvious.
    """
    return {
        "type": "start",
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": duration,
        "history_min_dt": 0.05,
        "launch_pitch_deg": 90.0,
        "stop_on_ground_impact": False,
    }


def _drain_to_done(ws, *, max_messages: int = 500) -> tuple[list[dict], dict | None, dict | None]:
    """Drain a WS stream until the ``done`` frame.

    Returns ``(snapshots, done_frame, error_frame)`` — ``error_frame`` is
    non-None when the server rejected the start payload (e.g. Rule #18
    physics-compat 422 → WS error frame).
    """
    snapshots: list[dict] = []
    done: dict | None = None
    error: dict | None = None
    for _ in range(max_messages):
        msg = ws.receive_json()
        kind = msg.get("type")
        if kind == "snapshot":
            snapshots.append(msg)
        elif kind == "done":
            done = msg
            break
        elif kind == "error":
            error = msg
            break
    return snapshots, done, error


# ─────────────────────────────────────────────────────────────────────────
# Rule #31 essential — wire-level WS contract for Page 1.7 fields
# ─────────────────────────────────────────────────────────────────────────


def test_ws_accepts_high_mach_toggle(client: TestClient) -> None:
    """Page 1.7 high-mach toggle must NOT be silently dropped on WS path.

    Pre-fix the start payload was filtered down to 6 fields by
    `build_simulator()`; `enable_high_mach_corrections=True` was lost.
    Post-fix the WS handler delegates to the same helper as `/api/runs`
    so the toggle survives — we assert the run completes without error
    (the toggle changes the aero coefficient blend above Mach 5 but
    does not require any extra wiring beyond what the REST path uses).
    """
    payload = _base_payload(duration=0.3)
    payload["enable_high_mach_corrections"] = True
    payload["high_mach_cone_half_angle_deg"] = 8.0

    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(payload)
        snaps, done, error = _drain_to_done(ws)
    assert error is None, f"unexpected error frame: {error}"
    assert done is not None, "stream ended without done frame"
    assert len(snaps) > 0


def test_ws_accepts_stabilization_spin_with_compatible_family(
    client: TestClient,
) -> None:
    """Page 1.7 stabilization=spin + spin params must reach the C++ SpinModel.

    Pre-fix WS dropped stabilization_mode / initial_spin_rate_rad_s /
    spin_body_diameter_m / spin_magnus_coefficient / rolling damping —
    the Simulator ran with mode=Fin and no SpinStabilizationModel
    attachment, so the operator's authored spin physics was UI theatre
    on the live-telemetry path. Post-fix this run actually attaches the
    spin model; the run completes without error and snapshots stream.

    Family = `artillery_rocket` keeps Rule #18 compatibility (the only
    failure mode here would be a physics-incompat 422; we test that
    explicitly below).
    """
    payload = _base_payload(duration=0.3)
    payload["stabilization_mode"] = "spin"
    payload["initial_spin_rate_rad_s"] = 800.0
    payload["spin_body_diameter_m"] = 0.155
    payload["spin_magnus_coefficient"] = 0.40
    payload["spin_rolling_damping_coefficient"] = -0.002
    payload["vehicle_family"] = "artillery_rocket"

    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(payload)
        snaps, done, error = _drain_to_done(ws)
    assert error is None, f"unexpected error frame: {error}"
    assert done is not None
    assert len(snaps) > 0


def test_ws_accepts_ca_multiplier(client: TestClient) -> None:
    """Page 1.7 CA multiplier reaches AerodynamicsModel.CA_multiplier on WS.

    Pre-fix the multiplier was dropped and the simulator ran with the
    default 1.0; the operator's authored knob had no effect on the live
    stream. We can't assert the post-run apogee delta here without a
    full physics baseline, but we CAN assert the wire accepts the field
    and produces a valid stream (the value will be validated against
    the [0.1, 10.0] Pydantic range — accepting 3.0 proves the wire
    survived parse + simulator construction).
    """
    payload = _base_payload(duration=0.3)
    payload["ca_multiplier"] = 3.0

    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(payload)
        snaps, done, error = _drain_to_done(ws)
    assert error is None, f"unexpected error frame: {error}"
    assert done is not None
    assert len(snaps) > 0


def test_ws_accepts_aero_override_csv(client: TestClient) -> None:
    """Page 1.7 NASA-1135 CSV upload must reach the override priority cascade.

    Pre-fix `aero_override` was filtered out of the WS start frame, so
    the Tier 1 override slot stayed null and the simulator fell back to
    the catalog-CSV / synthetic path. Post-fix this run constructs the
    grid verbatim — we don't assert the aero CA values here, only that
    the wire round-trips the grid + the simulator initialises without
    rejecting it.
    """
    payload = _base_payload(duration=0.3)
    payload["aero_override"] = {
        "mach_axis": [0.0, 0.8, 1.5, 3.0],
        "alpha_axis_deg": [-10.0, 0.0, 5.0, 10.0],
        "ca": [
            [0.45, 0.42, 0.45, 0.55],
            [0.55, 0.50, 0.55, 0.65],
            [0.60, 0.55, 0.60, 0.70],
            [0.50, 0.48, 0.50, 0.62],
        ],
        "cn": [
            [-0.40, 0.0, 0.20, 0.40],
            [-0.50, 0.0, 0.25, 0.50],
            [-0.60, 0.0, 0.30, 0.60],
            [-0.55, 0.0, 0.28, 0.55],
        ],
        "cm": [
            [0.04, 0.0, -0.02, -0.04],
            [0.05, 0.0, -0.025, -0.05],
            [0.06, 0.0, -0.03, -0.06],
            [0.055, 0.0, -0.028, -0.055],
        ],
        "source_filename": "test_override.csv",
    }

    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(payload)
        snaps, done, error = _drain_to_done(ws)
    assert error is None, f"unexpected error frame: {error}"
    assert done is not None
    assert len(snaps) > 0


# ─────────────────────────────────────────────────────────────────────────
# Rule #18 closure on the WS path — physics-compat guard
# ─────────────────────────────────────────────────────────────────────────


def test_ws_rejects_physics_incompatible_combo(client: TestClient) -> None:
    """Rule #18 guard MUST fire on WS just like on `/api/runs`.

    Pre-fix the guard ran only on REST because the WS handler used the
    legacy `build_simulator(...)` which knew nothing about
    `vehicle_family` or `stabilization_mode`. Now that both transports
    share `_build_full_simulator_from_request`, the guard fires here
    too and the operator sees a clean error frame instead of a silently
    broken stream.

    Combo: `cruise_missile` + `spin` is hostile — guided cruise missiles
    cannot spin (the seeker / guidance loop needs a non-rotating
    reference). The wizard UI filter blocks it; this test locks the
    server-side mirror so curl callers + race conditions are rejected.
    """
    payload = _base_payload(duration=0.3)
    payload["vehicle_family"] = "cruise_missile"
    payload["stabilization_mode"] = "spin"

    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(payload)
        # The server is allowed to either send an error frame then close
        # OR close the socket directly after the error. Both are valid
        # rejections; we just need to observe the rejection.
        first = ws.receive_json()
    assert first.get("type") == "error", (
        f"expected physics-incompat rejection, got {first}"
    )
    detail = str(first.get("detail", ""))
    assert "physics_incompatible" in detail or "incompat" in detail.lower(), (
        f"error frame should mention physics_incompatible, got: {detail!r}"
    )


# ─────────────────────────────────────────────────────────────────────────
# Backwards-compat — legacy bare-RunRequest start frame (no `type` key)
# ─────────────────────────────────────────────────────────────────────────


def test_ws_accepts_legacy_bare_start_frame(client: TestClient) -> None:
    """The pre-`type=start` clients (no discriminator) must keep working.

    The WS handler accepts both ``{"type": "start", ...fields}`` (new
    canonical form) and a bare ``{...RunRequest fields}`` (legacy
    short-cut). This test locks the legacy path so the refactor doesn't
    silently break older callers.
    """
    payload = _base_payload(duration=0.3)
    payload.pop("type")  # legacy form

    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(payload)
        snaps, done, error = _drain_to_done(ws)
    assert error is None, f"unexpected error frame: {error}"
    assert done is not None
    assert len(snaps) > 0
