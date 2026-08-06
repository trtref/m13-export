"""J-ATM-UNIFY Phase 6 — run-level controller influence (Rule #99/#108).

The acceptance-gate claim this file pins: with the runner's air-data fill ON
by default (Phase 6 flip of ``ClosedLoopRunner::fill_air_data_``), changing
``atmosphere_profile_id`` ALONE on an otherwise identical guided run reaches
the CONTROLLER-SIDE dynamic pressure — not just the physics plant. This is
the per-consumer influence check Rule #108 demands (the founding gap: the
profile reached the plant while the controller scheduled against a hardcoded
``1.225·exp(−h/8500)``, blind to the operator's choice).

Three wire-level facts, each read from the new Phase 3.4 telemetry fields
(``gnc_trace[*].nav.air_data_source`` + ``.q_dynamic_pa_used``):

  1. source stamp — every airborne sample tags its q̄ origin as
     ``ProfileDensityGroundSpeed`` (ordinal 2): the choke point consumed the
     sealed profile table, NOT the legacy ISA/exp fallback (Rule #90 —
     origin-stamp ↔ value coherence, machine-checked over the whole run);
  2. input-derived anchor — the FIRST sample's q̄ equals ½·ρ_csv(h₀)·v₀²
     computed from the committed profile CSV itself (Rule #37: the oracle is
     derived from the sealed input, not a hardcoded constant);
  3. influence — the SAME guided run flown through two different sealed
     profiles produces measurably different controller q̄ AND different fin
     commands (the allocator divides moment demand by q̄·S·d, so the gain
     change must materialize in the actuator chain — Rule #99).

@req SR-ATM-SSOT-001
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402

_PROFILES_DIR = REPO_ROOT / "web" / "public" / "data" / "atmosphere_profiles"
_PROFILE_A = "isa_standard"
_PROFILE_B = "midlat_summer_solarmax"

# gnc::AirDataSource ordinals (mirrored by test_gnc_air_data_bindings.py).
_SOURCE_PROFILE_DENSITY_GROUND_SPEED = 2

_LAUNCH_SPEED_M_S = 30.0


def _guided_run_payload(profile_id: str) -> dict:
    """A short guided run with a REAL q̄ consumer in the loop.

    ``allocation_backend="fins"`` is the load-bearing choice: the fin
    allocator converts the autopilot moment demand to deflections by
    dividing by q̄·S·d from the shared choke point
    (``derive_scheduler_air_data``), so even a static-gain PID run consumes
    the atmosphere on the controller side every tick (the plan's
    "blast radius" note: EVERY guided run shifts, including static PID).
    75° launch gives a real attitude error; 30 m/s gives fin authority.
    """
    return {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 3.0,
        "history_min_dt": 0.05,
        "launch_pitch_deg": 75.0,
        "launch_heading_deg": 0.0,
        "initial_speed_m_s": _LAUNCH_SPEED_M_S,
        "stop_on_ground_impact": False,
        "navigation_backend": "truth",
        "guidance_backend": "ballistic",
        "control_backend": "pid-cascade",
        "allocation_backend": "fins",
        "atmosphere_profile_id": profile_id,
    }


def _profile_density_at(profile_id: str, altitude_m: float) -> float:
    """Linear-interp ρ(h) straight from the committed CSV (Rule #37 oracle)."""
    csv_path = _PROFILES_DIR / profile_id / "atmosphere_table.csv"
    lines = csv_path.read_text(encoding="utf-8").splitlines()
    header = [c.strip() for c in lines[0].split(",")]
    i_alt = header.index("altitude_m")
    i_rho = header.index("density_kg_m3")
    pts = sorted(
        (float(cells[i_alt]), float(cells[i_rho]))
        for cells in (ln.split(",") for ln in lines[1:] if ln.strip())
    )
    if altitude_m <= pts[0][0]:
        return pts[0][1]
    for (h0, r0), (h1, r1) in zip(pts, pts[1:]):
        if h0 <= altitude_m <= h1:
            w = (altitude_m - h0) / (h1 - h0)
            return r0 + w * (r1 - r0)
    return pts[-1][1]


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(scope="module")
def runs(client: TestClient) -> dict:
    """Fly the identical guided run through both sealed profiles once."""
    out = {}
    for key, pid in (("a", _PROFILE_A), ("b", _PROFILE_B)):
        r = client.post("/api/runs", json=_guided_run_payload(pid))
        assert r.status_code == 200, r.text
        out[key] = r.json()
    return out


def _trace(run: dict) -> list:
    trace = run.get("gnc_trace")
    assert isinstance(trace, list) and trace, (
        "guided run returned no gnc_trace — the Phase 3.4 telemetry fields "
        "cannot be verified without it"
    )
    return trace


def test_source_stamp_is_profile_density_ground_speed(runs: dict) -> None:
    """Every sample tags its q̄ origin as the sealed-profile block.

    With ``fill_air_data_`` ON by default the runner stamps
    ``Simulator::air_data_flight_estimate()`` (density from the profile
    table, speed from ground velocity) into ``NavState.air_data`` every
    tick, and the choke point consumes it. An ``IsaFallback`` (1) or
    ``Unset`` (0) stamp on ANY airborne sample would mean the controller
    silently scheduled against the legacy exp() fit — the exact F108
    failure this plan exists to close.
    """
    for key in ("a", "b"):
        for s in _trace(runs[key]):
            nav = s["nav"]
            assert nav["air_data_source"] == _SOURCE_PROFILE_DENSITY_GROUND_SPEED, (
                f"run {key} tick {s['tick']}: air_data_source="
                f"{nav['air_data_source']} — controller q̄ did not come from "
                "the sealed profile table"
            )
            q = float(nav["q_dynamic_pa_used"])
            assert math.isfinite(q) and q >= 0.0


def test_first_sample_qbar_matches_profile_csv(runs: dict) -> None:
    """Tick-0 q̄ equals ½·ρ_csv(h₀)·v₀² from the committed CSV (Rule #37).

    The oracle is input-derived: density interpolated from the profile's own
    sealed table at the first sample's altitude, speed from the request.
    Loose 3 % tolerance absorbs the sub-tick velocity/altitude evolution
    between initialization and the first trace record.
    """
    for key, pid in (("a", _PROFILE_A), ("b", _PROFILE_B)):
        first = _trace(runs[key])[0]
        nav = first["nav"]
        v = math.sqrt(sum(float(c) ** 2 for c in nav["vel_ned"]))
        rho = _profile_density_at(pid, max(float(nav["alt"]), 0.0))
        q_expected = 0.5 * rho * v * v
        q_actual = float(nav["q_dynamic_pa_used"])
        assert q_actual == pytest.approx(q_expected, rel=0.03), (
            f"run {key} ({pid}): tick-0 q̄={q_actual:.2f} Pa but the sealed "
            f"CSV predicts ½·{rho:.6f}·{v:.2f}² = {q_expected:.2f} Pa — the "
            "controller-side q̄ is not coming from the profile table"
        )


def test_profile_choice_changes_controller_qbar_and_fins(runs: dict) -> None:
    """Changing atmosphere_profile_id ALONE moves controller q̄ + fin cmds.

    The committed tables differ by ≈4.9 % in ρ at sea level, so the
    controller-side q̄ at matched sample indices must separate by well over
    1 % — and the fin allocator (deflection = demand / (q̄·S·d)) must turn
    that into different actuator commands. Both failing to move would mean
    the operator's profile choice is UI theatre at the controller (Rule #99).
    """
    ta, tb = _trace(runs["a"]), _trace(runs["b"])
    n = min(len(ta), len(tb))
    assert n > 10, f"traces too short to compare ({len(ta)}, {len(tb)})"

    max_q_rel_delta = 0.0
    max_fin_delta_rad = 0.0
    for sa, sb in zip(ta[:n], tb[:n]):
        qa = float(sa["nav"]["q_dynamic_pa_used"])
        qb = float(sb["nav"]["q_dynamic_pa_used"])
        if max(qa, qb) > 1.0:  # skip near-zero-q startup samples
            max_q_rel_delta = max(
                max_q_rel_delta, abs(qa - qb) / max(qa, qb)
            )
        fa = [float(x) for x in sa["actuator"]["fin_cmd"]]
        fb = [float(x) for x in sb["actuator"]["fin_cmd"]]
        for xa, xb in zip(fa, fb):
            max_fin_delta_rad = max(max_fin_delta_rad, abs(xa - xb))

    assert max_q_rel_delta > 0.01, (
        f"controller q̄ moved only {max_q_rel_delta * 100:.3f} % between "
        f"{_PROFILE_A} and {_PROFILE_B} — profile choice is not reaching "
        "the scheduler/allocator choke point (Rule #99 influence failure)"
    )
    assert max_fin_delta_rad > 1e-6, (
        "fin commands are bit-identical across profiles — the q̄ change "
        "never materialized in the actuator chain"
    )
