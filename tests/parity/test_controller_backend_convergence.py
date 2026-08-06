"""J-CPG Phase 3 — Controller-backend convergence parity gate (Gate 3).

Cross-layer parity contract: the plug-able autopilot/controller backends
must AGREE with each other on a benign reference flight, and the
documented set must robustly fly the hard intercept handoff. This is the
gap `test_r33_controller_fleet_matrix.py` leaves open — that matrix only
asserts each backend flies *some* non-degenerate trajectory; it never
asserts the backends converge to the SAME outcome, so a numerically-buggy
backend (e.g. a gain that divides by a near-zero stability margin) would
diverge from the fleet and still pass every existing test.

Two references, both on the Qabthah1 flagship via the live `/api/runs`
path (Rule #14 wire-level — no mocks for the GNC chain seam):

  1. BENIGN (`ballistic`, 80 deg pitch) — every one of the 7 plug-able
     controllers must fly RELIABLY (no J-DIVERGE guard trip) to ground
     and converge in apogee within +/- the YAML median band. A diverging
     or grossly mis-energised backend fails here.

  2. INTERCEPT (`optimal-pn` vs a 10 km target, 75 deg pitch) — the
     documented-robust set {three-loop, dynamic-inversion} must complete
     the boost->PN handoff; the design-from-aero optimal family + PID +
     SMC are STRICT-xfail (the live, gated record of the
     [[gnc-optimal-controllers-default-gain-divergence]] phenomenon). A
     future fix flips xfail->xpass and FAILS the strict gate, forcing the
     YAML + this test to be updated.

Empirical envelopes live in `docs/system/CONTROLLER_CONVERGENCE_TOLERANCES.yaml`
(measured 2026-06-21, deterministic per Rule #20).

@req SR-CTL-CONVERGENCE-PARITY-001
@req Rule #16 Rule #36 Rule #38 Rule #59
"""
from __future__ import annotations

import base64
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, Tuple

import pytest
import yaml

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

_TOL_PATH = ROOT / "docs" / "system" / "CONTROLLER_CONVERGENCE_TOLERANCES.yaml"
TOL: Dict[str, Any] = yaml.safe_load(_TOL_PATH.read_text(encoding="utf-8"))

BENIGN = TOL["benign_reference"]
INTERCEPT = TOL["intercept_reference"]
BENIGN_CONTROLLERS = list(BENIGN["controllers"])
ROBUST = list(INTERCEPT["robust"])
XFAIL = dict(INTERCEPT["xfail"])


# ---------------------------------------------------------------------------
# Run cache — every (scenario, controller) combination is flown EXACTLY
# once at module scope; the per-assertion tests read the cached summary.
# ---------------------------------------------------------------------------

class _Summary:
    __slots__ = ("reliable", "reason", "apogee_m", "final_alt_m", "status")

    def __init__(self, body: Dict[str, Any], status: int):
        self.status = status
        self.reliable = bool(body.get("reliable")) if status == 200 else False
        self.reason = body.get("unreliable_reason") if status == 200 else "http"
        hist = body.get("history") or [] if status == 200 else []
        alts = [s["altitude"] for s in hist] if hist else [float("nan")]
        self.apogee_m = max(alts)
        self.final_alt_m = hist[-1]["altitude"] if hist else float("nan")

    @property
    def reached_ground(self) -> bool:
        return math.isfinite(self.final_alt_m) and \
            self.final_alt_m < BENIGN["ground_altitude_max_m"]

    @property
    def completed(self) -> bool:
        """Reliable AND flew a real arc to ground (not a high-altitude
        divergence abort, not a partial early stop)."""
        return self.reliable and self.reached_ground


def _request(scenario: Dict[str, Any], controller: str) -> Dict[str, Any]:
    req = dict(scenario["request"])
    req["control_backend"] = controller
    return req


@pytest.fixture(scope="module")
def runs() -> Dict[Tuple[str, str], _Summary]:
    auth._USERS["engineer"] = auth._hash("engineer")  # noqa: SLF001
    auth._ROLES["engineer"] = ["engineer", "approver", "viewer"]
    client = TestClient(create_app())
    r = client.post("/api/auth/login",
                    json={"username": "engineer", "password": "engineer"})
    body = r.json()
    if "token" not in body:
        pytest.fail(f"login failed: {r.status_code} {body!r}")
    headers = {"Authorization": f"Bearer {body['token']}"}

    cache: Dict[Tuple[str, str], _Summary] = {}
    for scen_name, scen in (("benign", BENIGN), ("intercept", INTERCEPT)):
        controllers = BENIGN_CONTROLLERS  # same 7 for both scenarios
        for c in controllers:
            resp = client.post("/api/runs", json=_request(scen, c),
                               headers=headers)
            payload = resp.json() if resp.status_code == 200 else {}
            cache[(scen_name, c)] = _Summary(payload, resp.status_code)
    return cache


# ---------------------------------------------------------------------------
# Gate 3a — benign-reference convergence (the core non-vacuous contract)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("controller", BENIGN_CONTROLLERS)
def test_benign_controller_flies_reliably(
    runs: Dict[Tuple[str, str], _Summary], controller: str,
) -> None:
    """Every plug-able controller flies the benign reference RELIABLY to
    ground — no J-DIVERGE guard trip. A buggy gain that diverges here
    flips `reliable` to False and fails immediately."""
    s = runs[("benign", controller)]
    assert s.status == 200, f"{controller}: /api/runs HTTP {s.status}"
    assert s.reliable, (
        f"{controller}: benign reference aborted unreliable "
        f"(reason={s.reason!r}) — controller diverged on a gentle "
        f"ballistic climb, which no healthy backend should."
    )
    assert s.reached_ground, (
        f"{controller}: benign reference did not reach ground "
        f"(final_alt={s.final_alt_m:.1f} m) — flew a partial/degenerate arc."
    )


def test_benign_fleet_converges_in_apogee(
    runs: Dict[Tuple[str, str], _Summary],
) -> None:
    """All reliable benign apogees fall within the YAML median band.
    This is the cross-backend AGREEMENT check the fleet matrix lacks."""
    apogees = {
        c: runs[("benign", c)].apogee_m
        for c in BENIGN_CONTROLLERS
        if runs[("benign", c)].completed
    }
    assert len(apogees) == len(BENIGN_CONTROLLERS), (
        "every benign controller must complete to be in the convergence "
        f"set; got {sorted(apogees)} of {sorted(BENIGN_CONTROLLERS)}"
    )
    vals = sorted(apogees.values())
    median = vals[len(vals) // 2]
    tol = BENIGN["apogee_median_tolerance_pct"] / 100.0
    for c, a in apogees.items():
        dev = abs(a - median) / median
        assert dev <= tol, (
            f"{c}: apogee {a:.1f} m deviates {dev * 100:.1f}% from fleet "
            f"median {median:.1f} m (> {tol * 100:.0f}% band) — backend "
            f"is mis-energised relative to the fleet."
        )


# ---------------------------------------------------------------------------
# Gate 3b — intercept-reference robustness + documented-divergence xfail
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("controller", ROBUST)
def test_intercept_robust_controller_completes(
    runs: Dict[Tuple[str, str], _Summary], controller: str,
) -> None:
    """The documented-robust controllers must complete the hard boost->PN
    intercept reliably (reach ground, no divergence guard trip)."""
    s = runs[("intercept", controller)]
    assert s.completed, (
        f"{controller}: must robustly intercept Qabthah1 but did not "
        f"(reliable={s.reliable}, reason={s.reason!r}, "
        f"final_alt={s.final_alt_m:.1f} m). If this regressed, a "
        f"previously-robust controller backend broke."
    )


@pytest.mark.parametrize(
    "controller",
    [
        pytest.param(
            c,
            marks=pytest.mark.xfail(
                strict=True,
                reason=f"{c}: {meta['mode']} — {meta['note']} "
                       f"([[gnc-optimal-controllers-default-gain-divergence]])",
            ),
        )
        for c, meta in XFAIL.items()
    ],
)
def test_intercept_documented_divergent_controller(
    runs: Dict[Tuple[str, str], _Summary], controller: str,
) -> None:
    """Documented non-intercept on Qabthah1's boost->PN handoff. STRICT
    xfail: the assertion below states the DESIRED outcome (the backend
    completes the intercept). It currently fails → xfail. When the
    backend is fixed it xpasses → strict failure → update the YAML +
    move the controller into `robust`. This is the "until the backend
    matures" ratchet the plan asks for."""
    s = runs[("intercept", controller)]
    assert s.completed, (
        f"{controller}: still does not complete the intercept "
        f"(reliable={s.reliable}, reason={s.reason!r}, "
        f"final_alt={s.final_alt_m:.1f} m)."
    )


# ---------------------------------------------------------------------------
# Gate 3c — non-vacuity + coverage meta-checks (Rule #59)
# ---------------------------------------------------------------------------

class TestGateIntegrity:
    def test_covers_every_pluggable_controller(self) -> None:
        """The benign set must cover every plug-able backend in the
        factory (minus the documented exclusions), so a new controller
        widens the gate deliberately, not silently."""
        from m13_py.server import gnc_factories
        src = Path(gnc_factories.__file__).read_text(encoding="utf-8")
        for c in BENIGN_CONTROLLERS:
            assert f'"{c}"' in src, (
                f"{c!r} not found in build_autopilot_backend table — drift"
            )
        # Every benign controller is either robust or xfail on intercept,
        # and the two sets are disjoint + exhaustive.
        assert set(ROBUST).isdisjoint(XFAIL)
        assert set(ROBUST) | set(XFAIL) == set(BENIGN_CONTROLLERS)

    def test_apogee_band_is_non_vacuous(
        self, runs: Dict[Tuple[str, str], _Summary],
    ) -> None:
        """The band must be tight enough to REJECT a genuinely-divergent
        apogee. The intercept-divergent runs abort at ~676 m apogee vs
        the benign fleet median ~2444 m — prove the benign band would
        reject that, so the convergence check is not a no-op."""
        benign_completed = [
            runs[("benign", c)].apogee_m for c in BENIGN_CONTROLLERS
            if runs[("benign", c)].completed
        ]
        assert benign_completed, "no benign completers — fixture broken"
        median = sorted(benign_completed)[len(benign_completed) // 2]
        tol = BENIGN["apogee_median_tolerance_pct"] / 100.0
        # A diverged-abort apogee (~676 m) must be OUTSIDE the band.
        diverged_apogee = 676.0
        dev = abs(diverged_apogee - median) / median
        assert dev > tol, (
            f"band {tol * 100:.0f}% is vacuous — it would accept a "
            f"divergence-abort apogee {diverged_apogee} m vs median "
            f"{median:.1f} m (dev {dev * 100:.1f}%)."
        )
