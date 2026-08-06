"""J-CAT-CONSUMPTION-GATE (2026-06-21) — Aero override CONSUMPTION gate.

Closes MOCK_DEBT entry ``catalog-csv-override-sim-consumption-gate-deferred``
(the deferred half flagged by J-CAT-BROWSE + J-CAT-EDIT).

This file is the §54 anti-foot-gun: it pins that an ``aero_override``
sent through ``POST /api/runs`` ACTUALLY reaches the C++ aerodynamics
model and changes the trajectory — not just the audit echo
(``report['source'] == 'override'``). Without this gate a future
refactor could re-route the override to a logger but stop feeding it
to ``BoundedGridInterpolator``, and the wizard would silently regress
to "stored but ignored" while the AeroReport keeps lying that the
override was used. The existing ``test_aero_override_e2e.py`` proves
that *catalog-vs-heavy-override* and *CA multiplier* alter the
trajectory; this file proves the **CN values inside an aero_override
are themselves consumed**, which is the missing link for the catalog
cell-editor (J-CAT-EDIT) where CN is the column the operator most
commonly modifies.

Three pillars:

1. **Determinism baseline** — two byte-identical RunRequests produce
   byte-identical apogee / peak-Q / impact-time. Establishes the solver
   noise floor at ~0 (Rule #20 bit-exact reproducibility). The
   ``5σ of solver noise`` threshold the J-CAT plan series describes
   becomes "any difference at all" once σ → 0.

2. **CN-only consumption** — two runs with IDENTICAL ca/cm/axes/filename
   but ``cn`` scaled by 2× must produce measurably different
   apogee / peak-Q / impact-time. This isolates the CN channel and
   proves the catalog cell-editor's most-edited column reaches physics.

3. **Override-vs-catalog reach** — a run with ``aero_override`` differs
   from the same scenario WITHOUT ``aero_override`` (catalog Qabthah1
   CFD). Proves the override wire reaches the simulator at all, not
   just for CN — for the whole grid handoff.

@req SR-AER-OVR-CONSUMPTION-001 Rule #20 Rule #36 Rule #51
"""
from __future__ import annotations

import math
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


def _build_client() -> TestClient:
    return TestClient(create_app())


def _scenario(duration: float = 8.0) -> Dict[str, Any]:
    """A single canonical scenario every test in this file reuses.

    Two non-default choices keep this honest:

    * ``launch_pitch_deg=45`` so the body sees real angle-of-attack as
      gravity bends the velocity vector below the body axis. A purely
      vertical launch (the schema default of 90°) keeps α ≈ 0 throughout
      flight — CN values then multiply by zero in the lateral force
      equation and the override's CN column is invisible to the KPIs.
      The catalog cell-editor exists specifically so the operator can
      tweak CN; the gate must use a scenario where CN matters.

    * ``duration=8`` so a 45° ballistic Qabthah1 has time to apex and
      descend before the integration window closes — apogee + impact-time
      both pin to physics-resolved events rather than the duration cap.
    """
    return {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": duration,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
        "launch_pitch_deg": 45.0,
    }


def _override_with_cn_scale(cn_scale: float = 1.0) -> Dict[str, Any]:
    """Build an aero_override grid with CN scaled by ``cn_scale``.

    CA + CM stay fixed across calls so when two grids differ ONLY in
    ``cn_scale``, the trajectory delta is attributable to CN consumption
    alone. Axes are tighter than the rectangular helper in
    ``test_aero_override_e2e`` (mach top at 3.0, alpha top at 10°) so
    the bilinear interpolator returns meaningful values for the
    low-speed, low-alpha regime that dominates a 6-second ballistic
    flight from launch.

    Source filename is held constant so the AeroReport identity is
    bit-exact between the two compared runs (only the numbers differ).
    """
    base_cn = [
        [0.0, 0.40, 1.00, 2.00],
        [0.0, 0.50, 1.20, 2.40],
        [0.0, 0.45, 1.10, 2.20],
        [0.0, 0.35, 0.90, 1.80],
    ]
    return {
        "mach_axis": [0.1, 0.5, 1.5, 3.0],
        "alpha_axis_deg": [0.0, 2.0, 5.0, 10.0],
        "ca": [
            [0.30, 0.32, 0.35, 0.40],
            [0.32, 0.34, 0.38, 0.45],
            [0.40, 0.42, 0.46, 0.55],
            [0.35, 0.37, 0.41, 0.50],
        ],
        "cn": [[v * cn_scale for v in row] for row in base_cn],
        "cm": [
            [0.0, -0.30, -0.75, -1.50],
            [0.0, -0.35, -0.85, -1.70],
            [0.0, -0.30, -0.75, -1.50],
            [0.0, -0.25, -0.65, -1.30],
        ],
        "source_filename": "consumption_gate.csv",
    }


def _kpis(response_json: Dict[str, Any]) -> Dict[str, float]:
    """Pull the three operator-facing KPIs the consumption gate watches.

    Uses ``Simulator::peak_q_pa_`` + ``Simulator::peak_g_load_`` (the
    full-rate truth source from Rule #51 D1-B/D1-C) instead of
    re-deriving from the subsampled ``history``, and ``impact_event.t_s``
    (D1-D) for the end-of-run time, so the metrics are the same the
    wizard renders to the operator — not a separate computation path.
    """
    return {
        "apogee_m": float(response_json["max_altitude"]),
        "peak_q_pa": float(response_json["peak_q_pa"]),
        "impact_time_s": float(response_json["impact_event"]["t_s"]),
    }


# ───────────────────────────────────────────────────────────────────────
# Pillar 1: solver determinism — noise floor = 0
# ───────────────────────────────────────────────────────────────────────
class TestSolverNoiseFloor:
    """Two byte-identical RunRequests produce byte-identical KPIs.

    This is not just a sanity check — it's the foundation of the
    consumption-gate assertions below. If the solver were stochastic
    we would need a real σ; because it is deterministic (Rule #20), any
    non-zero delta on the comparison tests is real signal.
    """

    def test_identical_request_yields_identical_kpis(self):
        client = _build_client()
        req = _scenario()
        r1 = client.post("/api/runs", json=req)
        r2 = client.post("/api/runs", json=req)
        assert r1.status_code == 200 and r2.status_code == 200
        k1 = _kpis(r1.json())
        k2 = _kpis(r2.json())
        # Bit-exact — same inputs, same outputs (Rule #20).
        assert k1["apogee_m"] == k2["apogee_m"]
        assert k1["peak_q_pa"] == k2["peak_q_pa"]
        assert k1["impact_time_s"] == k2["impact_time_s"]

    def test_identical_request_with_override_yields_identical_kpis(self):
        """The override path itself must be deterministic too — pure
        Python construction + JSON round-trip + Pydantic + C++
        consumption are all bit-exact."""
        client = _build_client()
        req = {**_scenario(), "aero_override": _override_with_cn_scale(1.0)}
        r1 = client.post("/api/runs", json=req)
        r2 = client.post("/api/runs", json=req)
        assert r1.status_code == 200 and r2.status_code == 200
        k1 = _kpis(r1.json())
        k2 = _kpis(r2.json())
        assert k1 == k2


# ───────────────────────────────────────────────────────────────────────
# Pillar 2: CN doubling alters KPIs — proves CN values inside the
# override actually reach the C++ AerodynamicsModel
# ───────────────────────────────────────────────────────────────────────
class TestCnDoublingConsumed:
    """Run A = override with baseline CN. Run B = override with CN×2.

    CA + CM + mach_axis + alpha_axis are byte-identical between A and B.
    The only physical difference is the normal-force coefficient table.
    If the C++ aero model consumes ``cn`` from the override, the
    trajectory KPIs MUST differ. If a future regression silently drops
    CN from the override path (only CA reaches physics), these
    assertions fail and surface the §54 regression immediately.
    """

    def test_cn_doubled_changes_at_least_one_kpi_meaningfully(self):
        client = _build_client()
        req_base = {**_scenario(), "aero_override": _override_with_cn_scale(1.0)}
        req_2x = {**_scenario(), "aero_override": _override_with_cn_scale(2.0)}

        r_base = client.post("/api/runs", json=req_base)
        r_2x = client.post("/api/runs", json=req_2x)
        assert r_base.status_code == 200, r_base.text
        assert r_2x.status_code == 200, r_2x.text

        k_base = _kpis(r_base.json())
        k_2x = _kpis(r_2x.json())

        deltas = {key: abs(k_2x[key] - k_base[key]) for key in k_base}
        # At minimum ONE KPI must shift meaningfully. We use a 1-part-in-1000
        # threshold relative to the baseline magnitude — vastly larger than
        # the solver-noise floor (~0 per TestSolverNoiseFloor), small enough
        # that a real CN×2 effect on a 6 s ballistic clears it easily.
        any_shifted = False
        for key in k_base:
            magnitude = max(abs(k_base[key]), 1.0)
            if deltas[key] > 1e-3 * magnitude:
                any_shifted = True
                break
        assert any_shifted, (
            "CN×2 override produced no measurable KPI shift — the C++ "
            "aero path may have stopped consuming `cn` from aero_override. "
            f"Baseline KPIs: {k_base}; CN×2 KPIs: {k_2x}; deltas: {deltas}."
        )

    def test_audit_echo_alone_is_not_sufficient_proof(self):
        """Both the baseline-CN and CN×2 runs report ``source='override'``
        in the AeroReport — proving the echo is identical even though
        physics diverges. This is exactly why the KPI test above exists:
        the echo cannot be the consumption gate, because the echo
        is upstream of the C++ aero model and would survive a silent
        physics regression."""
        client = _build_client()
        for scale in (1.0, 2.0):
            req = {**_scenario(), "aero_override": _override_with_cn_scale(scale)}
            r = client.post("/api/runs", json=req)
            assert r.status_code == 200
            report = r.json()["aero"]
            assert report["source"] == "override"
            assert report["override_filename"] == "consumption_gate.csv"


# ───────────────────────────────────────────────────────────────────────
# Pillar 3: override-vs-no-override reach — proves the wire is alive
# ───────────────────────────────────────────────────────────────────────
class TestOverrideReachVsCatalog:
    """Run A = no aero_override (Qabthah1 catalog 10×11 CFD CSV).
    Run B = same scenario WITH aero_override (a synthesised 4×4 grid).

    Because the two grids differ in CA + CN + CM + resolution + axes,
    the trajectory KPIs MUST differ. If they don't, the override field
    reached the audit log but never reached
    ``presets.build_simulator_with_aero_override``.
    """

    def test_kpis_differ_between_catalog_and_override_paths(self):
        client = _build_client()
        req_no_override = _scenario()
        req_with_override = {
            **_scenario(),
            "aero_override": _override_with_cn_scale(1.0),
        }
        r_cat = client.post("/api/runs", json=req_no_override)
        r_ovr = client.post("/api/runs", json=req_with_override)
        assert r_cat.status_code == 200 and r_ovr.status_code == 200

        k_cat = _kpis(r_cat.json())
        k_ovr = _kpis(r_ovr.json())

        # The catalog Qabthah1 CFD aero and our synthesised grid are
        # different shapes — at least one KPI must move beyond the
        # noise floor.
        deltas = {key: abs(k_ovr[key] - k_cat[key]) for key in k_cat}
        any_shifted = any(
            deltas[key] > 1e-3 * max(abs(k_cat[key]), 1.0) for key in k_cat
        )
        assert any_shifted, (
            "Override grid produced identical KPIs to catalog — the "
            "aero_override field may be ignored by the runtime entirely. "
            f"Catalog: {k_cat}; Override: {k_ovr}; deltas: {deltas}."
        )

        # Source echo confirms the run-level wire reached the audit log.
        assert r_cat.json()["aero"]["source"] == "catalog_csv"
        assert r_ovr.json()["aero"]["source"] == "override"

    def test_all_kpis_finite_in_both_paths(self):
        """No NaN / inf leakage from either path — the consumption gate
        becomes useless if a regression returns NaN apogee for both
        runs (NaN != NaN would fool the delta check above into 'passing'
        even though the simulator is broken). Pin finiteness explicitly."""
        client = _build_client()
        for req in (_scenario(), {**_scenario(), "aero_override": _override_with_cn_scale(1.0)}):
            r = client.post("/api/runs", json=req)
            assert r.status_code == 200
            kpis = _kpis(r.json())
            for key, value in kpis.items():
                assert math.isfinite(value), (
                    f"KPI {key}={value} is non-finite — solver broken, "
                    f"consumption-gate deltas would be meaningless."
                )
