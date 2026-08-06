"""Rule #53 — Cross-Protocol Response Parity (WS done event tests).

Founded **2026-06-04** by J-R7.RULE53.1 (D4-A + D4-B founding closure).

Pre-fix the WS `/ws/telemetry` `done` event carried 3 fields
(`final_time` + `flight_phase` + `max_altitude`) while the REST
`/api/runs` `RunResponse` returned 50+ fields including 11 sidecar
reports (ablation/spin/wind/g_load/envelope/aero/propulsion/seeker/
rcs/launcher/acceptance) and the 3 Rule #51 truth peaks
(peak_q_pa / peak_lateral_g / impact_event). A Cinema Live mode
operator watching a 6-DOF run with a max-Q violation saw a green
"successful" vehicle frame because the envelope verdict never crossed
the wire — the visual lied.

The closure: WS `done` event now carries the full `RunResponse`
under `data`, in addition to the legacy 3 top-level fields for
backward compatibility.

Locks:
  1. Legacy 3 fields (`final_time` + `flight_phase` + `max_altitude`)
     still present at top level → pre-J-R7.RULE53 clients work.
  2. New `data` field carries the full `RunResponse` shape so a TS
     consumer can pipe through `mapRunResponse` 1:1.
  3. Truth peaks (peak_q_pa / peak_lateral_g / impact_event) are
     populated identically to the REST endpoint.
  4. Open-loop sidecars (wind / g_load / envelope) populate when the
     run earns them.

@req SR-DSN-WS-DONE-PARITY-001 Rule #53 Rule #14 Rule #51 Rule #20
"""
from __future__ import annotations

import json
import math

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import app, _json_nan_safe

client = TestClient(app)


def _baseline_start() -> dict:
    """Minimal RunRequest payload that runs to completion fast."""
    return {
        "type": "start",
        "preset": "Qabthah1",
        "integration_frame": "flat_ned",
        "duration": 5.0,
        "dt": 0.01,
    }


def _closed_loop_start() -> dict:
    """Fast GNC run proving WS does not drop ClosedLoopRunner.trace."""
    payload = _baseline_start()
    payload.update({
        "duration": 0.4,
        "history_min_dt": 0.02,
        "navigation_backend": "ekf15",
        "guidance_backend": "ballistic",
        "control_backend": "pid-cascade",
        "allocation_backend": "fins",
    })
    return payload


def _per_stage_thermal_start() -> dict:
    """Two-stage TPS request with root toggle off and distinct provenance."""
    return {
        "type": "start",
        "preset": "single_stage_tactical",
        "duration": 8.0,
        "dt": 0.01,
        "initial_speed_m_s": 2500.0,
        "stop_on_ground_impact": False,
        "enable_ablation": False,
        "stages_override": [
            {
                "name": "Booster",
                "mass_dry_kg": 80.0,
                "mass_propellant_kg": 220.0,
                "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
                "thermal": {
                    "enable_ablation": True,
                    "ablation_material": "cork",
                    "tps_thickness_mm": 10.0,
                    "nose_radius_m": 0.10,
                },
            },
            {
                "name": "Warhead",
                "mass_dry_kg": 35.0,
                "mass_propellant_kg": 50.0,
                "burn_time_s": 8.0,
                "nominal_thrust_n": 3500.0,
                "isp_s": 250.0,
                "separation_trigger": "Burnout",
                "thermal": {
                    "enable_ablation": True,
                    "ablation_material": "carbon-carbon",
                    "tps_thickness_mm": 5.0,
                    "nose_radius_m": 0.02,
                },
            },
        ],
    }


def _drive_ws_to_done(start_payload: dict) -> dict:
    """Open the WS, send `start`, drain `snapshot` frames, return `done`.

    Synchronous helper around `TestClient.websocket_connect` — the
    FastAPI TestClient gives us a synchronous duck-typed WebSocket;
    we receive until we see the terminal `done` frame.
    """
    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(start_payload)
        while True:
            msg = ws.receive_json()
            if msg.get("type") == "done":
                return msg
            if msg.get("type") == "error":
                pytest.fail(f"WS errored before done: {msg!r}")


def _create_signed_ws_vehicle() -> tuple[str, str]:
    login = client.post(
        "/api/auth/login",
        json={"username": "operator", "password": "operator"},
    )
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['token']}"}
    created = client.post(
        "/api/vehicles",
        json={
            "name": "WS signed authority",
            "family": "single_stage_tactical",
            "source": "new",
            "missionClass": "single-stage",
            "frame": {
                "lengthM": 4.0,
                "diameterM": 0.4,
                "finenessRatio": 10.0,
                "wallThicknessMm": 5.0,
            },
            "stages": [
                {
                    "index": 1,
                    "name": "Booster",
                    "finConfig": "X",
                    "finCount": 4,
                    "propulsion": {
                        "name": "M",
                        "kind": "solid",
                        "dry_mass_kg": 80.0,
                        "propellant_mass_kg": 220.0,
                        "solid": {
                            "nominal_thrust_N": 35000.0,
                            "isp_s": 240.0,
                            "burn_time_s": 12.0,
                        },
                    },
                },
            ],
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    vehicle_id = created.json()["id"]
    signed = client.post(
        f"/api/vehicles/{vehicle_id}/sign",
        json={
            "expectedVersion": created.json()["version"],
            "acknowledgePartial": True,
        },
        headers=headers,
    )
    assert signed.status_code == 200, signed.text
    return vehicle_id, signed.json()["signedHash"]


def test_open_loop_ws_rejects_unknown_vehicle_identity() -> None:
    """The live socket cannot bypass the signed-vehicle authority boundary."""

    payload = _baseline_start()
    payload["vehicle_id"] = "00000000-0000-0000-0000-000000000000"
    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(payload)
        message = ws.receive_json()
    assert message["type"] == "error"
    assert isinstance(message["detail"], dict)
    assert "not found" in message["detail"]["message"]


def test_open_loop_ws_executes_verified_signed_vehicle() -> None:
    """Open-loop WS uses the same immutable signed authority as REST."""
    vehicle_id, signed_hash = _create_signed_ws_vehicle()
    payload = _baseline_start()
    payload.update(
        {
            "preset": "single_stage_tactical",
            "vehicle_id": vehicle_id,
        }
    )
    done = _drive_ws_to_done(payload)
    snapshot = done["data"]["run_snapshot"]
    assert snapshot["vehicle_id"] == vehicle_id
    assert snapshot["vehicle_execution_mode"] == "signed"
    assert snapshot["signed_vehicle_hash"] == signed_hash
    assert snapshot["catalog_snapshot_sha256"]


# --------------------------------------------------------------------------
# 1. Legacy fields stay populated (backward compatibility).
# --------------------------------------------------------------------------
class TestLegacyFields:
    """Pre-J-R7.RULE53 consumers read `msg.final_time` / `msg.max_altitude`
    directly off the top-level `done` event. The closure MUST keep the
    legacy 3 fields present so those callers continue to work bit-exactly.
    """

    def test_done_carries_legacy_top_level_fields(self) -> None:
        msg = _drive_ws_to_done(_baseline_start())
        assert msg["type"] == "done"
        assert "final_time" in msg
        assert "max_altitude" in msg
        assert "flight_phase" in msg
        assert isinstance(msg["final_time"], (int, float))
        assert isinstance(msg["max_altitude"], (int, float))
        assert isinstance(msg["flight_phase"], int)


# --------------------------------------------------------------------------
# 2. New `data` field carries the full RunResponse shape.
# --------------------------------------------------------------------------
class TestDoneDataFullSidecar:
    """D4-A + D4-B closure — the `done` event now ships the full
    `RunResponse` under `data`, identical to what the REST endpoint
    would return on the same `start` payload.
    """

    def test_done_data_field_is_present(self) -> None:
        msg = _drive_ws_to_done(_baseline_start())
        assert "data" in msg, (
            "WS done event missing `data` field — J-R7.RULE53.1 regression. "
            f"Got top-level keys: {sorted(msg.keys())}"
        )
        snapshot = msg["data"].get("run_snapshot")
        assert isinstance(snapshot, dict), msg
        assert snapshot["vehicle_execution_mode"] == "sandbox"
        assert len(snapshot["request_hash"]) == 64

    def test_done_data_carries_truth_peaks(self) -> None:
        """J-R7.RULE51.{1,2,3} cross-reference: the same 3 truth peaks
        that landed on the REST `RunResponse` MUST also land here."""
        msg = _drive_ws_to_done(_baseline_start())
        data = msg["data"]
        assert "peak_q_pa" in data
        assert "peak_lateral_g" in data
        assert "impact_event" in data
        assert isinstance(data["peak_q_pa"], (int, float))
        assert isinstance(data["peak_lateral_g"], (int, float))
        assert isinstance(data["impact_event"], dict)
        assert data["impact_event"]["kind"] in {
            "ground_impact", "target_intercept", "failed", "horizon",
        }

    def test_done_data_top_level_legacy_match(self) -> None:
        """Top-level legacy fields MUST agree with `data.*` mirrors —
        a divergence would mean the WS aggregation diverged from the
        REST aggregation (Rule #14 + Rule #53)."""
        msg = _drive_ws_to_done(_baseline_start())
        data = msg["data"]
        assert msg["final_time"] == pytest.approx(data["final_time"], rel=1e-9)
        assert msg["max_altitude"] == pytest.approx(
            data["max_altitude"], rel=1e-9,
        )
        assert msg["flight_phase"] == data["flight_phase_final"]


class TestClosedLoopDoneData:
    """GNC start payloads must use the REST closed-loop pipeline, not the
    legacy open-loop WS stepper that drops `gnc_trace`.
    """

    def test_done_data_carries_gnc_trace_for_closed_loop_start(self) -> None:
        msg = _drive_ws_to_done(_closed_loop_start())
        data = msg["data"]
        trace = data.get("gnc_trace")
        assert isinstance(trace, list)
        assert len(trace) > 0
        first = trace[0]
        assert first["nav"]["has_covariance"] is True
        assert first["control"]["has_pid_integrators"] is True
        assert len(first["control"]["omega_integrator"]) == 3


# --------------------------------------------------------------------------
# 3. Open-loop sidecars populate when the run earns them.
# --------------------------------------------------------------------------
class TestOpenLoopSidecars:
    """The Live (WS) path runs the open-loop simulator only — closed-loop
    sidecars (acceptance / miss / seeker / rcs / launcher / propulsion /
    ablation / spin) stay null unless the request configures them, per
    Rule #36 (never fabricate). The 4 always-on sidecars (wind, g_load,
    envelope, peaks) populate from the same Simulator accumulators the
    REST endpoint reads.
    """

    def test_envelope_sidecar_populates_on_default_run(self) -> None:
        msg = _drive_ws_to_done(_baseline_start())
        data = msg["data"]
        # Envelope ships as a non-null sidecar even when no envelope
        # limit is configured (it carries the always-on peak metrics
        # so the wizard can render a sanity-check readout).
        assert data.get("envelope") is not None

    def test_g_load_sidecar_populates_on_default_run(self) -> None:
        msg = _drive_ws_to_done(_baseline_start())
        data = msg["data"]
        # g_load also ships unconditionally — the simulator tracks
        # peak |a_body|/g_earth on every tick regardless of the
        # `g_load_max` setting.
        assert data.get("g_load") is not None

    def test_per_stage_ablation_provenance_matches_rest(self) -> None:
        """REST and WS must report the same active stage authority."""
        ws_payload = _per_stage_thermal_start()
        rest_payload = {k: v for k, v in ws_payload.items() if k != "type"}
        rest = client.post("/api/runs", json=rest_payload)
        assert rest.status_code == 200, rest.text

        ws_report = _drive_ws_to_done(ws_payload)["data"]["ablation"]
        rest_report = rest.json()["ablation"]
        assert ws_report == rest_report
        assert ws_report["stage_index"] == 1
        assert ws_report["material"] == "carbon-carbon"
        assert ws_report["tps_thickness_mm"] == pytest.approx(5.0)
        assert ws_report["nose_radius_m"] == pytest.approx(0.02)


# --------------------------------------------------------------------------
# 4. GEODETIC_TARGET_ECEF §6 (item 10) — dual-frame history crosses the WS
#    `done` event identically to REST (Rule #53 parity for geodetic_lla).
# --------------------------------------------------------------------------
def _origin_start() -> dict:
    """Baseline start with a COMPLETE launch origin so geodetic_lla populates
    (Riyadh-ish pad)."""
    payload = _baseline_start()
    payload.update({"launch_latitude_deg": 24.7, "launch_longitude_deg": 46.7})
    return payload


class TestDoneDataGeodeticHistory:
    """The dual-frame geodetic companion (SnapshotOut.geodetic_lla) must cross
    the WS `done` event exactly as it does the REST `/api/runs` body — else a
    Cinema/Live globe loses long-range geodetic truth while the REST client
    keeps it (the Rule #53 silent-divergence failure mode). A refactor dropping
    the WS-done `_attach_geodetic_history` call would turn these red.
    """

    def test_ws_done_history_is_origin_anchored(self) -> None:
        """With a complete origin, the WS-done history carries geodetic_lla
        3-lists and the FIRST sample sits on the pad — proving the geodetic is
        attached AND origin-anchored over the WS transport (not hardcoded)."""
        hist = _drive_ws_to_done(_origin_start())["data"]["history"]
        assert len(hist) > 0
        last = hist[-1]["geodetic_lla"]
        assert isinstance(last, list) and len(last) == 3, last
        first = hist[0]["geodetic_lla"]
        assert first[0] == pytest.approx(24.7, abs=1e-3), first
        assert first[1] == pytest.approx(46.7, abs=1e-3), first

    def test_ws_done_geodetic_omitted_without_complete_origin(self) -> None:
        """Negative control: a WS run with NO longitude leaves geodetic_lla None
        on every sample — the attach is conditional (Rule #36), not blanket."""
        hist = _drive_ws_to_done(_baseline_start())["data"]["history"]
        assert len(hist) > 0
        assert all(s["geodetic_lla"] is None for s in hist)

    def test_ws_done_geodetic_matches_rest_roundtrip(self) -> None:
        """Cross-protocol parity (Rule #14 + Rule #53): the SAME complete-origin
        payload over WS and REST yields byte-identical geodetic history."""
        ws_hist = _drive_ws_to_done(_origin_start())["data"]["history"]
        rest_body = {k: v for k, v in _origin_start().items() if k != "type"}
        rest = client.post("/api/runs", json=rest_body)
        assert rest.status_code == 200, rest.text
        rest_hist = rest.json()["history"]
        assert len(ws_hist) == len(rest_hist)
        assert [s["geodetic_lla"] for s in ws_hist] == [
            s["geodetic_lla"] for s in rest_hist
        ]


# --------------------------------------------------------------------------
# 5. Rule #53 — WS payloads must be VALID JSON on divergent runs.
#
# Starlette's `WebSocket.send_json` serialises with `json.dumps(allow_nan=
# True)`, so a non-finite float (NaN / ±Inf — the documented reality of a
# divergent / fault-injected run, where pos_ned, the peaks, or final_time go
# non-finite) crosses the wire as the BARE TOKEN `NaN` / `Infinity`. That is
# invalid JSON: a browser `JSON.parse` THROWS, killing the Cinema/Live client,
# while the REST `/api/runs` body (FastAPI's jsonable_encoder, NaN→null)
# degrades gracefully. That asymmetry breaks the Rule #53 REST↔WS parity
# invariant. `_json_nan_safe` coerces NaN→None (== JSON null) before every WS
# telemetry send, mirroring REST exactly.
# --------------------------------------------------------------------------
class TestWsNanSafeSerialization:
    """Locks the `_json_nan_safe` coercion the four WS telemetry sends route
    through (Mode-A + Mode-B per-tick `snapshot` and `done`). Deterministic at
    the json.dumps layer Starlette itself uses — immune to controller
    gain-tuning that might (un)diverge any particular backend.
    """

    def test_coerces_nonfinite_scalars_to_none(self) -> None:
        assert _json_nan_safe(float("nan")) is None
        assert _json_nan_safe(float("inf")) is None
        assert _json_nan_safe(float("-inf")) is None

    def test_preserves_finite_values_unchanged(self) -> None:
        # Finite floats, ints, bools, strings, None pass through untouched.
        assert _json_nan_safe(1.5) == 1.5
        assert _json_nan_safe(0.0) == 0.0
        assert _json_nan_safe(-273) == -273
        # bool is an int subclass, NOT a float — must survive as True/False,
        # not be mistaken for a non-finite float and nulled.
        assert _json_nan_safe(True) is True
        assert _json_nan_safe(False) is False
        assert _json_nan_safe("ground_impact") == "ground_impact"
        assert _json_nan_safe(None) is None

    def test_recurses_into_nested_history_shape(self) -> None:
        # Mirrors the real done payload: a NaN buried in history[*].pos_ned and
        # a NaN top-level scalar must both be cleaned, structure preserved.
        payload = {
            "type": "done",
            "final_time": float("nan"),
            "flight_phase": 7,
            "data": {
                "history": [
                    {"pos_ned": [1.0, 2.0, 3.0], "geodetic_lla": None},
                    {"pos_ned": [float("nan"), float("inf"), 3.0],
                     "geodetic_lla": None},
                ],
                "impact_event": {"kind": "ground_impact"},
            },
        }
        clean = _json_nan_safe(payload)
        assert clean["final_time"] is None
        assert clean["flight_phase"] == 7
        assert clean["data"]["history"][0]["pos_ned"] == [1.0, 2.0, 3.0]
        assert clean["data"]["history"][1]["pos_ned"] == [None, None, 3.0]
        assert clean["data"]["impact_event"]["kind"] == "ground_impact"

    def test_sanitized_payload_is_strict_valid_json(self) -> None:
        """The CORE regression lock: a divergent-shaped payload that the OLD
        code would have sent as bare-`NaN` invalid JSON is, after the
        sanitiser, STRICT-valid JSON (json.dumps(allow_nan=False) succeeds and
        the round-trip yields null where the NaN was)."""
        payload = {
            "type": "done",
            "final_time": float("nan"),
            "max_altitude": float("inf"),
            "data": {"history": [{"pos_ned": [float("nan"), 0.0, 0.0]}]},
        }

        # Proof the bug is real: Starlette's default serialisation emits the
        # bare `NaN` token (invalid JSON) for the un-sanitised payload.
        assert "NaN" in json.dumps(payload)  # == what ws.send_json would send
        with pytest.raises(ValueError):
            json.dumps(payload, allow_nan=False)  # strict parsers reject it

        # Proof the fix works: the sanitised payload is STRICT-valid JSON, with
        # null (not NaN) where the non-finite values were.
        clean = _json_nan_safe(payload)
        dumped = json.dumps(clean, allow_nan=False)  # raises if any NaN remains
        assert "NaN" not in dumped and "Infinity" not in dumped
        reparsed = json.loads(dumped)
        assert reparsed["final_time"] is None
        assert reparsed["max_altitude"] is None
        assert reparsed["data"]["history"][0]["pos_ned"] == [None, 0.0, 0.0]


# --------------------------------------------------------------------------
# 6. GEODETIC_TARGET_ECEF §6 (item 10, slice 2) — the LIVE per-tick `snapshot`
#    frame carries the geodetic companion too (not just the terminal `done`
#    history). A Mode-B (open-loop live-stepping) start with NO GNC backends
#    streams `sim.snapshot` per tick; that frame must carry geodetic_lla from
#    the same origin so a live globe never lags the final history (Rule #53).
# --------------------------------------------------------------------------
def _drive_ws_collect_snapshots(start_payload: dict) -> list[dict]:
    """Open the WS, send `start`, collect every `snapshot` frame's `data`
    (the live per-tick stream) up to the terminal `done`."""
    snaps: list[dict] = []
    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(start_payload)
        while True:
            msg = ws.receive_json()
            if msg.get("type") == "snapshot":
                snaps.append(msg["data"])
            elif msg.get("type") == "done":
                return snaps
            elif msg.get("type") == "error":
                pytest.fail(f"WS errored before done: {msg!r}")


class TestLiveSnapshotGeodetic:
    """`_origin_start()` has no GNC backends + mission_type None ⇒ the WS takes
    the Mode-B live-stepping path (`SnapshotOut.from_snap(sim.snapshot)` per
    tick), NOT the run_sim replay. Pre-slice-2 those live frames carried
    geodetic_lla=None while the done history carried it — a live↔final
    divergence a globe consumer would see as the trajectory "snapping" onto the
    map only at the end.
    """

    def test_live_snapshot_frames_carry_geodetic_when_origin_complete(self) -> None:
        snaps = _drive_ws_collect_snapshots(_origin_start())
        assert len(snaps) > 0
        # Every live frame carries a geodetic 3-list...
        assert all(
            isinstance(s["geodetic_lla"], list) and len(s["geodetic_lla"]) == 3
            for s in snaps
        ), [s["geodetic_lla"] for s in snaps[:3]]
        # ...and the first live frame sits on the pad (origin-anchored, not
        # hardcoded) — proving the live attach uses the run origin.
        first = snaps[0]["geodetic_lla"]
        assert first[0] == pytest.approx(24.7, abs=1e-2), first
        assert first[1] == pytest.approx(46.7, abs=1e-2), first
        assert all(math.isfinite(x) for x in first), first

    def test_live_snapshot_geodetic_omitted_without_origin(self) -> None:
        """Negative control (Rule #36): a live run with NO origin leaves every
        per-tick frame's geodetic_lla None — the attach is conditional, never
        fabricated from a default origin."""
        snaps = _drive_ws_collect_snapshots(_baseline_start())
        assert len(snaps) > 0
        assert all(s["geodetic_lla"] is None for s in snaps)
