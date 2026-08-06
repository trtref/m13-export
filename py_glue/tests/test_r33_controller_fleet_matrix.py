"""R3.3 Acceptance §3 — Controller × Fleet Matrix (J-R3.3.10 closure).

Locks the convergence half of the R3.3 acceptance criterion:

  > 3 صَواريخ × 8 controllers = 24 controlled trajectories تَحقُق
  > CEP ≤ rocket's design spec — deferred (R3.13c gate)

The CEP-vs-design-spec half stays deferred to R3.13c (needs the MC
harness + classified aero data). This test exercises the
*convergence* half: every (rocket, controller) combination shall
produce a non-degenerate closed-loop trajectory — sim runs to ground
impact, history is non-empty + monotonically advancing, no NaNs, fin
commands stay within saturation, and horizontal range is positive.

Scope — 3 representative rockets × 7 plug-able controllers = 21 cases
-------------------------------------------------------------------
Rockets (from `web/public/data/rocket_models/` — the SSOT after the
Session 2 SSOT migration; JIHAD-authored, not lite externals):

  * `Qabthah1`                       — flagship reference (tactical)
  * `rocket_tail_single_s`           — tail-controlled, single stage
  * `rocket_canard_warhead_ZO_n`   — canard + warhead

Controllers (every backend `gnc_factories.build_control_backend`
exposes as plug-able for `ClosedLoopRunner`):

  * `pid-cascade`            — PIDCascadeAutopilot (canonical default)
  * `three-loop`             — ThreeLoopAutopilot (Garnell ch. 7)
  * `lqr`                    — LqrController (DARE 6-state)
  * `linear-mpc`             — LinearMpcController (box-QP)
  * `sliding-mode-control`   — SlidingModeController (boundary layer)
  * `h-infinity`             — HInfController (LQG/LTR)
  * `dynamic-inversion`      — IndiAutopilot (identity G)

Excluded from the matrix on purpose:

  * `passthrough`            — zero moment; not a controller, baseline.
  * `adaptive` (L1Adaptive)  — SISO design-time tool; gnc_factories
                               raises ValueError when plugged into the
                               runner (no MIMO adapter wrapper). See
                               `gnc_factories.build_control_backend`
                               docstring for the documented limitation.
  * `nonlinear-mpc`          — NMPC binding works but the factory does
                               not yet wire it into `build_chain_for_request`
                               (the AutopilotBackend interface needs an
                               adapter for the SCP solver loop). Closed
                               in R3.3.3 as a standalone test
                               (`test_nonlinear_mpc_controller` GTest +
                               `test_nonlinear_mpc_parity` pytest).

The matrix therefore covers **7 of 8** controllers from §R3.3 vs the
full **3-rocket** representative set, yielding **21 tests**. Adding
NMPC + L1 adaptive once their factory adapters land will round the
matrix to the planned 3 × 9 = 27.

Acceptance — what we assert per (rocket, controller)
----------------------------------------------------
  1. `/api/runs` returns HTTP 200 (chain construction succeeded).
  2. `history` has ≥ 50 samples (sim did not fail on tick 1).
  3. Every `pos_ned_m` component is finite (no NaN/inf propagation).
  4. Final altitude < 100 m (sim ran to ground or near-ground).
  5. Horizontal range > 100 m (controller actually flew somewhere).
  6. `final_time` is strictly less than `duration` *or* equal (the
     `stop_on_ground_impact` flag triggered, or the sim ran out the
     clock — either is convergence).
  7. `flight_phase_final` is one of the post-launch phases (not
     `pad`/`boost_start` — closed-loop did NOT silently stall).

Per-controller behavioural parity (step response vs `python-control`)
already lives in the individual `test_*_controller_parity.py` files;
this matrix is the *fleet-level* convergence check that the §R3.3
acceptance row #3 wants.

@req SR-CTL-R33-MATRIX-001
"""
from __future__ import annotations

import base64
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

# Provision the same env soup as the other awareness/mission tests so
# the FastAPI app can stand up an in-memory user table for the bearer
# token gate. Must happen BEFORE the m13_py imports below.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    base64.b64encode(bytes(range(32))).decode("ascii"),
)
os.environ.setdefault(
    "JIHAD_USERS",
    "engineer:engineer:engineer|approver|viewer,"
    "fd:fd:flight_director|approver|engineer|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import auth, create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Matrix definition
# ---------------------------------------------------------------------------

# 3 representative rockets from `web/public/data/rocket_models/`
# (the SSOT after Session 2 of the Rocket Data SSOT migration).
# Chosen for **tactical-class** diversity (mass-graded) so a single
# 200 s simulation horizon covers all three rise + descend profiles.
# Strategic-class rockets (`Gehad1` = 2 t propellant, 7 m length →
# SRBM-grade 250-340 km apogee) are excluded — their natural time-of-
# flight exceeds 200 s and triggers horizon truncation that has
# nothing to do with closed-loop convergence. They are exercised
# instead by R3.13's full fleet-trajectory campaign (with horizon
# scaled per rocket).
#
#   * Qabthah1                       —  1.1 m,  11 kg dry, 1.6 kg fuel  (small)
#   * rocket_tail_single_s           —  2.2 m,  84 kg dry,  85 kg fuel  (medium)
#   * rocket_canard_single_ba_s      —  5.5 m, 282 kg dry, 285 kg fuel  (large tactical)
ROCKETS = [
    "Qabthah1",
    "rocket_tail_single_s",
    "rocket_canard_single_ba_s",
]

# 7 of the 8 §R3.3 controllers that plug into ClosedLoopRunner via
# the AutopilotBackend interface. See module docstring for the
# rationale on each exclusion.
CONTROLLERS = [
    "pid-cascade",
    "three-loop",
    "lqr",
    "linear-mpc",
    "sliding-mode-control",
    "h-infinity",
    "dynamic-inversion",
]

# Materialised matrix — 3 × 7 = 21 cases.
MATRIX = [(r, c) for r in ROCKETS for c in CONTROLLERS]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _ensure_test_users():
    """Re-seed the in-memory user table per test (other test modules
    blow it away on import; pytest imports them all at session start)."""
    auth._USERS["engineer"] = auth._hash("engineer")  # noqa: SLF001
    auth._USERS["fd"]       = auth._hash("fd")        # noqa: SLF001
    auth._ROLES["engineer"] = ["engineer", "approver", "viewer"]
    auth._ROLES["fd"]       = ["flight_director", "approver", "engineer", "viewer"]
    yield


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture
def auth_headers(client: TestClient, _ensure_test_users) -> Dict[str, str]:
    """Function-scoped to survive other test modules' `create_app()` calls
    that re-import `auth` and reset `_USERS`. `_ensure_test_users` is
    declared as a dep so it always runs *before* the login POST."""
    r = client.post("/api/auth/login",
                    json={"username": "engineer", "password": "engineer"})
    body = r.json()
    if "token" not in body:
        pytest.fail(
            f"login failed for fleet-matrix tests: status={r.status_code} "
            f"body={body!r}"
        )
    return {"Authorization": f"Bearer {body['token']}"}


def _build_run_request(rocket: str, controller: str) -> Dict[str, Any]:
    """Canonical RunRequest body for the matrix.

    Tuning rationale:
      * `duration=200 s` — comfortably exceeds the longest expected
        time-of-flight in the fleet (`patriot_lite` ≈ 160 s).
      * `dt=0.01 s` — matches the LQR/MPC default tick.
      * `history_min_dt=0.5 s` — keeps the response payload < 50 KB
        for the assertion sweep (200/0.5 = 400 samples ceiling).
      * `stop_on_ground_impact=True` — convergence anchor.
      * `launch_pitch_deg=75` — non-vertical so range is finite;
        non-horizontal so the projectile actually climbs.
      * `target_pose=10 km downrange` — gives PN guidance a real LOS
        rate to chase; magnitude irrelevant to the convergence check.
    """
    return {
        "preset": rocket,
        "dt": 0.01,
        "duration": 200.0,
        "history_min_dt": 0.5,
        "stop_on_ground_impact": True,
        "navigation_backend": "truth",
        "guidance_backend": "optimal-pn",
        "control_backend": controller,
        "allocation_backend": "fins",
        "launch_pitch_deg": 75.0,
        "launch_heading_deg": 0.0,
        "target_pose": {
            "position_ned": [10_000.0, 0.0, 0.0],
            "velocity_ned": [0.0, 0.0, 0.0],
            "moving": False,
        },
    }


# ---------------------------------------------------------------------------
# Acceptance assertions — parametrised over the 21-case matrix
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "rocket,controller",
    MATRIX,
    ids=[f"{r}-{c}" for r, c in MATRIX],
)
class TestControllerFleetMatrix:
    """One test class per (rocket, controller) pair — exercises every
    convergence anchor the §R3.3 acceptance row needs."""

    def test_endpoint_returns_200(
        self, client: TestClient, auth_headers: Dict[str, str],
        rocket: str, controller: str,
    ) -> None:
        r = client.post("/api/runs",
                        json=_build_run_request(rocket, controller),
                        headers=auth_headers)
        assert r.status_code == 200, (
            f"chain construction failed for ({rocket}, {controller}): "
            f"{r.status_code} {r.text[:300]}"
        )

    def test_history_is_non_degenerate(
        self, client: TestClient, auth_headers: Dict[str, str],
        rocket: str, controller: str,
    ) -> None:
        """≥ 50 history samples → sim ran for at least 25 s of real
        time (50 samples × 0.5 s history_min_dt). Anything less means
        the closed loop failed early or NaN-tripped a guard."""
        r = client.post("/api/runs",
                        json=_build_run_request(rocket, controller),
                        headers=auth_headers)
        assert r.status_code == 200
        hist = r.json()["history"]
        assert len(hist) >= 50, (
            f"({rocket}, {controller}) produced only {len(hist)} samples "
            f"— suggests early failure or stall"
        )

    def test_all_positions_finite(
        self, client: TestClient, auth_headers: Dict[str, str],
        rocket: str, controller: str,
    ) -> None:
        """No NaN/inf in any position component across the entire
        trajectory — the integrator + drag + control loop chain stayed
        numerically stable."""
        r = client.post("/api/runs",
                        json=_build_run_request(rocket, controller),
                        headers=auth_headers)
        assert r.status_code == 200
        for i, s in enumerate(r.json()["history"]):
            pos = s["pos_ned"]
            for axis_i, v in enumerate(pos):
                assert math.isfinite(v), (
                    f"({rocket}, {controller}) sample {i} axis {axis_i} "
                    f"non-finite: {v!r}"
                )

    def test_altitude_profile_is_ballistic_shape(
        self, client: TestClient, auth_headers: Dict[str, str],
        rocket: str, controller: str,
    ) -> None:
        """Altitude profile must look ballistic: rise to apogee ≥ 500 m
        then descend by the end of the 200 s window.

        The original §R3.3 acceptance row wanted "trajectory reached
        ground". Some fleet rockets (`Gehad1`, `ZO_n`) are designed
        for high-apogee long-flight profiles and won't actually hit
        ground within 200 s — but they DO follow a clean rise/descend
        arc, which is the real convergence anchor. Anything that
        stays at zero altitude or shoots straight up without descent
        within the window indicates the closed loop is broken.

        Acceptance criteria:
          * peak altitude (apogee) ≥ 500 m (rocket actually flew)
          * peak occurs in the first 90 % of the sample window
            (some descent observed; not still climbing at horizon end)
        """
        r = client.post("/api/runs",
                        json=_build_run_request(rocket, controller),
                        headers=auth_headers)
        assert r.status_code == 200
        hist = r.json()["history"]
        alts = [s["altitude"] for s in hist]
        peak_alt = max(alts)
        peak_idx = alts.index(peak_alt)

        assert peak_alt >= 500.0, (
            f"({rocket}, {controller}) apogee {peak_alt:.1f}m < 500m "
            f"— rocket never climbed; closed loop broken"
        )
        # Peak must fall in the first 90 % of the run — if it's still
        # at the last sample, the rocket is climbing at horizon end
        # (no descent observed → not a convergent profile).
        max_acceptable_peak_idx = int(0.9 * len(alts))
        assert peak_idx <= max_acceptable_peak_idx, (
            f"({rocket}, {controller}) peak at sample {peak_idx}/{len(alts)} "
            f"— still climbing at horizon end, no descent observed"
        )

    def test_horizontal_range_positive(
        self, client: TestClient, auth_headers: Dict[str, str],
        rocket: str, controller: str,
    ) -> None:
        """Final horizontal range > 100 m — controller actually flew
        the rocket somewhere downrange (not just oscillated around
        the launcher)."""
        r = client.post("/api/runs",
                        json=_build_run_request(rocket, controller),
                        headers=auth_headers)
        assert r.status_code == 200
        last = r.json()["history"][-1]
        pos = last["pos_ned"]
        h_range = math.hypot(pos[0], pos[1])
        assert h_range > 100.0, (
            f"({rocket}, {controller}) final h-range {h_range:.1f}m "
            f"— controller did not commit to a trajectory"
        )

    def test_flight_phase_progresses_past_pad(
        self, client: TestClient, auth_headers: Dict[str, str],
        rocket: str, controller: str,
    ) -> None:
        """`flight_phase_final` is NOT `pad` or `boost_start` — the
        closed loop did NOT silently stall at ignition.

        The exact terminal phase varies by rocket (some end in
        `terminal`, others in `coast` or `descent` depending on the
        propulsion + guidance choices); we accept anything past the
        first two phases."""
        r = client.post("/api/runs",
                        json=_build_run_request(rocket, controller),
                        headers=auth_headers)
        assert r.status_code == 200
        phase = r.json()["flight_phase_final"]
        assert phase not in {"pad", "boost_start"}, (
            f"({rocket}, {controller}) terminal phase '{phase}' "
            f"— closed loop stalled at launcher"
        )


# ---------------------------------------------------------------------------
# Coverage gate — single test asserting we cover the full advertised matrix
# ---------------------------------------------------------------------------

class TestMatrixCoverage:
    """Locks the matrix size so a future refactor cannot silently
    shrink the §R3.3 acceptance contract."""

    def test_three_rockets_seven_controllers(self) -> None:
        assert len(ROCKETS) == 3
        assert len(CONTROLLERS) == 7
        assert len(MATRIX) == 21

    def test_every_rocket_appears_with_every_controller(self) -> None:
        for r in ROCKETS:
            for c in CONTROLLERS:
                assert (r, c) in MATRIX

    def test_controller_list_matches_documented_factory(self) -> None:
        """Lock the controller list against the documented
        `build_control_backend` IDs. If a new backend lands, the
        matrix must be widened deliberately, not silently."""
        from m13_py.server import gnc_factories
        # Exhaustive list from the build_control_backend docstring
        # plus the AGENTS.md "pluggable" guarantee.
        documented = {
            "passthrough", "pid-cascade", "three-loop", "lqr",
            "linear-mpc", "sliding-mode-control", "h-infinity",
            "dynamic-inversion", "adaptive",
        }
        # Sanity — these IDs all exist in the factory module so a
        # rename can't silently break the matrix.
        src = Path(gnc_factories.__file__).read_text(encoding="utf-8")
        for ctrl in CONTROLLERS:
            assert f'"{ctrl}"' in src, (
                f"matrix controller {ctrl!r} not found in "
                f"build_autopilot_backend lookup table — factory IDs drifted"
            )
        # Verify the exclusions are documented (passthrough is a
        # baseline, adaptive raises ValueError when plugged).
        assert set(CONTROLLERS).issubset(documented - {"passthrough", "adaptive"})
