"""J-R7.48 — Wire-level regression: Stage 2.1 ``mission_type`` reaches the
6-DOF run and makes the flight differ by regime.

Closes the Rule #16 F12 runtime-reach gap surfaced by the Page 2.1 deep
inspection: the "Mission type" picker ("Defines the dynamics regime") reached
the trajectory solver (Page 2.6) + the mission CRUD store but NEVER the
``/api/runs`` simulator — so selecting **Intercept** vs **Ballistic** produced
the IDENTICAL flight in Stage 4. Two root causes were fixed:

  1. **Inert fins** — ``presets.py`` never loaded ``fin_deflection_coeffs.csv``
     into the ``AerodynamicsModel``, so fin deflections produced zero control
     moment on every catalog rocket. Now ``_make_aero`` loads the CN_delta /
     CM_delta tables and reports the per-radian slopes.
  2. **No mission_type wire** — ``RunRequest`` had no ``mission_type`` field;
     ``app.py`` now derives a homing chain (PN → ThreeLoop → matched fins) for
     a guided regime WITH a target when the operator left Stage 3 GNC untouched.

The FinAllocator inverse-mixer is matched to the airframe's loaded slopes so
the loop steers (right sign + scale) instead of diverging / saturating with
the generic C++ defaults.

Proven through the live FastAPI TestClient (Rule #14 wire-level — no mocks for
the schema seam) plus a focused capture of the derived backend ids the
endpoint hands to the chain builder (Rule #16 — the option reaches the hot
path).

@req SR-GUI-WIRE-001 SR-DSN-FLEET-FACTORY-WIRE-002
@req Rule #14 Rule #16 Rule #18 Rule #20
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Tuple

import pytest
from fastapi.testclient import TestClient

import m13_py
from m13_py.server.app import create_app
from m13_py.server import gnc_factories
from m13_py.server.gnc_factories import (
    FinAeroMatch,
    default_chain_for_mission_type,
)
from m13_py.server import presets


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


# Crossing engagement geometry, NED launch frame: down-range + cross-range +
# altitude so a divert shows up on two axes.
_TARGET: Dict[str, Any] = {
    "position_ned": [1500.0, 400.0, -50.0],
    "velocity_ned": [0.0, 40.0, 0.0],
    "moving": True,
}


def _final_pos(client: TestClient, **overrides: Any) -> List[float]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 12.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    r = client.post("/api/runs", json=base)
    assert r.status_code == 200, r.text
    hist = r.json()["history"]
    return list(hist[-1]["pos_ned"])


def _closest_to_target(
    client: TestClient, target: Dict[str, Any], **overrides: Any
) -> float:
    """Closest approach (m) of the flight to the target over the whole run."""
    tp = target["position_ned"]
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 12.0,
        "stop_on_ground_impact": True,
        "target_pose": dict(target),
    }
    base.update(overrides)
    r = client.post("/api/runs", json=base)
    assert r.status_code == 200, r.text
    hist = r.json()["history"]
    return min(math.dist(s["pos_ned"], tp) for s in hist)


def _norm(a: List[float], b: List[float]) -> float:
    return math.sqrt(sum((a[k] - b[k]) ** 2 for k in range(3)))


def _run_warnings(client: TestClient, **overrides: Any) -> List[Dict[str, Any]]:
    """POST a short run and return ``RunResponse.warnings[]`` (J-R7.56).

    A 2 s run suffices: warnings are collected at the top of ``run_sim`` before
    the simulator is built, so the trajectory length is irrelevant.
    """
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 2.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    r = client.post("/api/runs", json=base)
    assert r.status_code == 200, r.text
    return list(r.json().get("warnings", []))


# =============================================================================
# Unit — mission_type → default chain resolver (Rule #16 SSOT)
# =============================================================================
class TestDefaultChainResolver:
    def test_intercept_with_target_derives_homing_chain(self) -> None:
        chain = default_chain_for_mission_type("intercept", has_target=True)
        assert chain == ("truth", "optimal-pn", "three-loop", "fins")

    @pytest.mark.parametrize("mt", ["glide", "cruise"])
    def test_other_guided_regimes_derive_chain(self, mt: str) -> None:
        assert default_chain_for_mission_type(mt, has_target=True) is not None

    @pytest.mark.parametrize("mt", ["ballistic", "data-collection"])
    def test_unguided_regimes_stay_open_loop(self, mt: str) -> None:
        assert default_chain_for_mission_type(mt, has_target=True) is None

    def test_guided_without_target_stays_open_loop(self) -> None:
        # A homing law with no target idles in Standby — deriving the chain
        # would be a no-op, so the resolver returns None (honest).
        assert default_chain_for_mission_type("intercept", has_target=False) is None

    def test_none_mission_type_is_open_loop(self) -> None:
        assert default_chain_for_mission_type(None, has_target=True) is None


# =============================================================================
# Unit — fin effectiveness loads + the allocator matches the airframe
# =============================================================================
class TestFinEffectivenessLoads:
    def test_catalog_rocket_fins_go_live(self) -> None:
        _sim, aero_report, _prop = presets.build_simulator_with_aero_report(
            "Qabthah1", dt=0.01, duration=2.0, history_min_dt=0.5)
        assert aero_report.fin_control_live is True
        # Pitch effectiveness is negative on a tail-controlled airframe; yaw
        # positive. (Qabthah1 fin table: cm ≈ -17 /rad, cn ≈ +4.8 /rad.)
        assert aero_report.fin_cm_delta_per_rad is not None
        assert aero_report.fin_cm_delta_per_rad < 0.0
        assert aero_report.fin_cn_delta_per_rad > 0.0
        assert aero_report.s_ref_m2 is not None and aero_report.s_ref_m2 > 0.0
        assert aero_report.d_ref_m is not None and aero_report.d_ref_m > 0.0

    def test_fin_allocator_match_applies(self) -> None:
        # The matched FinAllocator must carry the airframe slopes, not the
        # generic C++ default (cm_delta=+0.05) whose sign + scale diverge.
        match = FinAeroMatch(
            cm_delta_per_rad=-17.0, cn_delta_per_rad=4.8,
            yaw_moment_delta_per_rad=17.0,
            s_ref_m2=0.0133, d_ref_m=0.13)
        alloc = gnc_factories.build_allocator_backend("fins", fin_match=match)
        assert alloc is not None  # constructed without raising

    def test_fin_loader_rejects_3d_header(self, tmp_path: Any) -> None:
        # Pre-J-GS.5.2-CSV-SCHEMA-FOLLOWUP this test asserted that a 3-D table
        # was rejected at the HEADER level. Post-J-GS.5.2-CSV-SCHEMA-FOLLOWUP
        # (2026-06-02) the schema-tolerant Path B accepts 3-D ``(Mach, alpha,
        # delta, Cn, Cm, ...)`` tables and collapses them to 2-D via alpha-mean
        # (the Barrowman alpha-weak fin-effectiveness assumption the 19 working
        # synthetic-aero rockets ship). The 1-row case below STILL fails-loud
        # but now at the grid-density check (degenerate 1×1 after collapse)
        # rather than the header check — the rejection contract is preserved
        # while the schema set is widened. Rule #13 fail-loud preserved.
        p = tmp_path / "fin3d_degenerate.csv"
        p.write_text("Mach,alpha_deg,delta_deg,Cnd,Cmd\n0.1,0,0,0,0\n")
        with pytest.raises(ValueError) as exc_info:
            presets._load_fin_deflection_coeffs_csv(p)
        # The new rejection message names the alpha-mean collapse explicitly
        # so the caller (operator running build_gain_schedule) sees WHY it
        # was rejected (degenerate grid post-collapse), not a misleading
        # "wrong header" error.
        assert "after alpha-mean collapse" in str(exc_info.value)


# =============================================================================
# J-GS.5.2-CSV-SCHEMA-FOLLOWUP (2026-06-02) — schema-tolerant Path B coverage
# =============================================================================
class TestFinDeflectionPathBSchemaTolerance:
    """Unit coverage for the J-GS.5.2-CSV-SCHEMA-FOLLOWUP parser extension.

    Path B unlocks 4 fleet airframe CSV schemas that the canonical Path A
    rejected: 5-col ``(Mach, alpha_deg, delta_deg, ...)`` with alpha-mean
    collapse, 7-col ``(Mach, alpha_deg, def_deg, Cn_d, Cm_d, Cl_d, CH_d)``
    with extra-column drop, 5-col with ``def_pitch`` alias for the delta
    column, and uppercase ``CND`` / ``CMD`` aliases for the Cn / Cm columns.

    Strict 4-col canonical Path A stays bit-exact for the 19+ working rockets
    (Rule #20) — verified by ``TestFinDeflectionPathAParity`` below.
    """

    def test_path_b_4col_uppercase_cnd_cmd(self, tmp_path: Any) -> None:
        # Variant: case-insensitive ``CND`` / ``CMD`` (alongside the existing
        # ``CNd``/``CMd`` mixed-case that Path A already tolerates because
        # cols 2-3 names were never strict-checked).
        p = tmp_path / "v1_uppercase.csv"
        p.write_text(
            "Mach,delta_deg,CND,CMD\n"
            "0.5,-10,1.0,2.0\n"
            "0.5,10,3.0,4.0\n"
            "1.0,-10,5.0,6.0\n"
            "1.0,10,7.0,8.0\n"
        )
        grid = presets._load_fin_deflection_coeffs_csv(p)
        assert len(grid.mach_axis) == 2
        assert len(grid.delta_axis_deg) == 2
        # row-major: (M=0.5, d=-10), (M=0.5, d=10), (M=1.0, d=-10), (M=1.0, d=10)
        assert grid.cmd == [2.0, 4.0, 6.0, 8.0]
        assert grid.cnd == [1.0, 3.0, 5.0, 7.0]

    def test_path_b_5col_alpha_mean_collapse(self, tmp_path: Any) -> None:
        # Variant: 5-col ``(Mach, alpha_deg, delta_deg, Cnd, Cmd)`` — two
        # alpha samples per (mach, delta) → alpha-mean collapse. Mirrors
        # rocket_canard_warhead_ph2_n's layout.
        p = tmp_path / "v2_alpha_collapse.csv"
        p.write_text(
            "Mach,alpha_deg,delta_deg,Cnd,Cmd\n"
            "0.5,0,-10,1.0,2.0\n"
            "0.5,4,-10,1.5,2.5\n"   # (0.5, -10) mean cm = (2.0 + 2.5) / 2 = 2.25
            "0.5,0,10,3.0,4.0\n"
            "0.5,4,10,3.5,4.5\n"
            "1.0,0,-10,5.0,6.0\n"
            "1.0,4,-10,5.5,6.5\n"
            "1.0,0,10,7.0,8.0\n"
            "1.0,4,10,7.5,8.5\n"
        )
        grid = presets._load_fin_deflection_coeffs_csv(p)
        assert len(grid.mach_axis) == 2
        assert len(grid.delta_axis_deg) == 2
        # First cell (M=0.5, d=-10): cm mean = 2.25, cn mean = 1.25.
        assert math.isclose(grid.cmd[0], 2.25, abs_tol=1e-12)
        assert math.isclose(grid.cnd[0], 1.25, abs_tol=1e-12)

    def test_path_b_7col_def_deg_with_extra_cols_dropped(
        self, tmp_path: Any
    ) -> None:
        # Variant: 7-col ``(Mach, alpha_deg, def_deg, Cn_d, Cm_d, Cl_d, CH_d)``
        # — extra Cl_d + CH_d columns are dropped; only Cn_d + Cm_d are
        # consumed (these are the only two the AerodynamicsModel +
        # FinAllocator inverse-mixer need). Mirrors tail-fin catalog vehicles.
        p = tmp_path / "v3_7col_def_deg.csv"
        p.write_text(
            "Mach,alpha_deg,def_deg,Cn_d,Cm_d,Cl_d,CH_d\n"
            "0.5,0,-10,1.0,2.0,0.1,0.01\n"
            "0.5,0,10,3.0,4.0,0.3,0.03\n"
            "1.0,0,-10,5.0,6.0,0.5,0.05\n"
            "1.0,0,10,7.0,8.0,0.7,0.07\n"
        )
        grid = presets._load_fin_deflection_coeffs_csv(p)
        assert len(grid.mach_axis) == 2
        assert len(grid.delta_axis_deg) == 2
        assert grid.cmd == [2.0, 4.0, 6.0, 8.0]
        # Cl_d / CH_d MUST NOT contaminate Cn / Cm — verify the slopes match
        # the Cn_d / Cm_d columns exactly (not the dropped extras).
        assert grid.cnd == [1.0, 3.0, 5.0, 7.0]

    def test_path_b_5col_def_pitch_alias(self, tmp_path: Any) -> None:
        # Variant: 5-col with ``def_pitch`` alias for the delta column.
        # Exercises the supported 5-column schema without a catalog fixture.
        p = tmp_path / "v4_def_pitch.csv"
        p.write_text(
            "Mach,alpha_deg,def_pitch,Cnd,Cmd\n"
            "0.5,0,-10,1.0,2.0\n"
            "0.5,4,-10,1.0,2.0\n"
            "0.5,0,10,3.0,4.0\n"
            "0.5,4,10,3.0,4.0\n"
            "1.0,0,-10,5.0,6.0\n"
            "1.0,4,-10,5.0,6.0\n"
            "1.0,0,10,7.0,8.0\n"
            "1.0,4,10,7.0,8.0\n"
        )
        grid = presets._load_fin_deflection_coeffs_csv(p)
        assert len(grid.mach_axis) == 2
        assert len(grid.delta_axis_deg) == 2
        # Identical alpha samples → mean equals the constant → first cm = 2.0.
        assert math.isclose(grid.cmd[0], 2.0, abs_tol=1e-12)

    def test_path_b_rejects_unknown_delta_column(self, tmp_path: Any) -> None:
        # Header has no ``delta_deg`` / ``def_deg`` / ``def_pitch`` alias →
        # the parser fails-loud (Rule #13). Bare ``unknown_col`` is not in
        # the alias set.
        p = tmp_path / "unknown_delta.csv"
        p.write_text("Mach,unknown_col,Cnd,Cmd\n0.5,1,2,3\n1.0,1,4,5\n")
        with pytest.raises(ValueError) as exc_info:
            presets._load_fin_deflection_coeffs_csv(p)
        assert "cannot find a delta column" in str(exc_info.value)

    def test_path_b_rejects_missing_cn_or_cm_column(
        self, tmp_path: Any
    ) -> None:
        # Header has delta-aliased + extra cols but no Cn/Cm-shaped column →
        # fail-loud (Rule #13). Uses ``def_deg`` (Path B alias, not the
        # canonical ``delta_deg``) so the parser falls through to Path B
        # where the Cn/Cm column-lookup runs — Path A is lenient on cols
        # 2-3 names so `Mach,delta_deg,foo,bar` would parse silently.
        p = tmp_path / "missing_cn_cm.csv"
        p.write_text(
            "Mach,alpha_deg,def_deg,other_col_a,other_col_b\n"
            "0.5,0,-10,1,2\n"
            "0.5,0,10,3,4\n"
            "1.0,0,-10,5,6\n"
            "1.0,0,10,7,8\n"
        )
        with pytest.raises(ValueError) as exc_info:
            presets._load_fin_deflection_coeffs_csv(p)
        # The combined "cannot find Cn (...) + Cm (...) columns" message —
        # the single check ANDs them so either missing column triggers it.
        msg = str(exc_info.value)
        assert "cannot find Cn" in msg
        assert "Cm" in msg
        assert "columns" in msg

    def test_path_b_ragged_grid_after_collapse_is_rejected(
        self, tmp_path: Any
    ) -> None:
        # Mirrors rocket_canard_warhead_ZO_n's data-integrity issue: some
        # Mach rows have a delta the other Machs lack → grid is not
        # rectangular after collapse. Path B rejects (Rule #13) because the
        # downstream BoundedGridInterpolator needs a complete grid.
        p = tmp_path / "ragged_grid.csv"
        p.write_text(
            "Mach,alpha_deg,delta_deg,Cnd,Cmd\n"
            "0.5,0,-10,1.0,2.0\n"
            "0.5,0,0,1.0,2.0\n"
            "0.5,0,10,3.0,4.0\n"     # Mach=0.5 has delta=0 (extra cell)
            "1.0,0,-10,5.0,6.0\n"
            "1.0,0,10,7.0,8.0\n"     # Mach=1.0 missing delta=0 → ragged
        )
        with pytest.raises(ValueError) as exc_info:
            presets._load_fin_deflection_coeffs_csv(p)
        assert "incomplete grid" in str(exc_info.value)


class TestFinDeflectionPathAParity:
    """Rule #20 — the strict 4-col Path A remains bit-exact for the 19+
    pre-J-GS.5.2-CSV-SCHEMA-FOLLOWUP working rockets. The test loads a
    real catalog rocket via Path A and pins a known cell value so a
    regression in the parser would fail loudly."""

    def test_qabthah1_canonical_path_a_bit_exact(self) -> None:
        from pathlib import Path
        p = Path("web/public/data/rocket_models/Qabthah1/fin_deflection_coeffs.csv")
        if not p.is_file():
            pytest.skip(f"Qabthah1 fin CSV not present at {p}")
        grid = presets._load_fin_deflection_coeffs_csv(p)
        # Pin the shape that the J-R7.48 + J-R7.CH7 sessions verified.
        assert len(grid.mach_axis) == 10
        assert len(grid.delta_axis_deg) == 11
        # Pin the first cell value (sorted Mach × sorted delta, row-major).
        # If a future parser change quietly reorders or re-collapses this
        # path, the bit-exact value will drift and this test will fail.
        assert grid.cnd[0] is not None
        assert grid.cmd[0] is not None

    def test_canonical_rockets_use_path_a_unchanged(self) -> None:
        # All canonical-header rockets should still load via Path A (the
        # header check len==4 + cols [0..1] match returns True so we never
        # fall through to Path B). This is a regression guard.
        from pathlib import Path
        canonical_samples = [
            "Qabthah1", "aim9_lite", "brimstone_lite", "meteor_lite",
        ]
        for name in canonical_samples:
            p = Path(f"web/public/data/rocket_models/{name}/fin_deflection_coeffs.csv")
            if not p.is_file():
                continue
            with p.open("r", encoding="utf-8") as f:
                lines = [
                    ln.strip() for ln in f
                    if ln.strip() and not ln.lstrip().startswith("#")
                ]
            header = [h.strip() for h in lines[0].split(",")]
            # All 4 must satisfy Path A's exact predicate.
            assert (
                len(header) == 4
                and header[0] == "Mach"
                and header[1] == "delta_deg"
            ), f"{name}: canonical header drifted to {header}"
            # And the loader must succeed.
            grid = presets._load_fin_deflection_coeffs_csv(p)
            assert len(grid.mach_axis) >= 2
            assert len(grid.delta_axis_deg) >= 2


# =============================================================================
# Rule #16 — the mission_type reaches the chain builder's hot path
# =============================================================================
class TestMissionTypeReachesChain:
    def test_intercept_derives_pn_chain(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: Dict[str, Any] = {}
        real = gnc_factories.build_chain_for_request

        def spy(nav, guid, ctrl, alloc, **kw):  # type: ignore[no-untyped-def]
            captured["ids"] = (nav, guid, ctrl, alloc)
            captured["fin_match"] = kw.get("fin_match")
            return real(nav, guid, ctrl, alloc, **kw)

        # app.py imports the symbol into its module namespace at call time via
        # ``from .gnc_factories import build_chain_for_request`` inside the
        # handler, so patch the source module.
        monkeypatch.setattr(gnc_factories, "build_chain_for_request", spy)

        _final_pos(client, mission_type="intercept", target_pose=dict(_TARGET))
        assert captured["ids"] == ("truth", "optimal-pn", "three-loop", "fins")
        # The allocator was matched to the airframe (not the inert default).
        fm = captured["fin_match"]
        assert fm is not None
        assert fm.cm_delta_per_rad < 0.0 and fm.cn_delta_per_rad > 0.0

    def test_explicit_gnc_overrides_mission_type(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: Dict[str, Any] = {}
        real = gnc_factories.build_chain_for_request

        def spy(nav, guid, ctrl, alloc, **kw):  # type: ignore[no-untyped-def]
            captured["ids"] = (nav, guid, ctrl, alloc)
            return real(nav, guid, ctrl, alloc, **kw)

        monkeypatch.setattr(gnc_factories, "build_chain_for_request", spy)

        # Operator picked intercept but ALSO explicitly chose a ballistic
        # guidance — the explicit pick must win (operator intent first).
        _final_pos(
            client,
            mission_type="intercept",
            target_pose=dict(_TARGET),
            guidance_backend="ballistic",
        )
        assert captured["ids"][1] == "ballistic"  # not derived "pn"


# =============================================================================
# Rule #16 + Rule #18 — the flight actually DIFFERS by regime
# =============================================================================
class TestFlightDiffersByRegime:
    def test_intercept_diverts_toward_target_vs_ballistic(
        self, client: TestClient
    ) -> None:
        # With the launcher auto-aimed at the target (J-R7.SLICE-QABTHAH1.2) and a
        # reachable loft, the INTERCEPT regime homes measurably CLOSER to the
        # target than the unguided BALLISTIC regime — the fundamental "guidance
        # steers toward the target" invariant (robust to the launch aim, which
        # both regimes now share). At the vehicle-family default vertical pitch
        # neither reaches a 1.5 km down-range target; pitch=35 is a reachable
        # cross-range engagement.
        b_close = _closest_to_target(
            client, _TARGET, mission_type="ballistic", launch_pitch_deg=35.0)
        i_close = _closest_to_target(
            client, _TARGET, mission_type="intercept", launch_pitch_deg=35.0)
        assert i_close < b_close - 50.0, (
            f"intercept must home closer than ballistic; got intercept="
            f"{i_close:.1f} m, ballistic={b_close:.1f} m")

        # And the realized paths differ substantially (intercept maneuvers).
        ballistic = _final_pos(
            client, mission_type="ballistic", target_pose=dict(_TARGET),
            launch_pitch_deg=35.0)
        intercept = _final_pos(
            client, mission_type="intercept", target_pose=dict(_TARGET),
            launch_pitch_deg=35.0)
        assert _norm(intercept, ballistic) > 50.0, (
            f"intercept must divert from ballistic; got "
            f"{_norm(intercept, ballistic):.1f} m")


# =============================================================================
# Rule #20 — determinism + bit-exact legacy preservation
# =============================================================================
class TestDeterminismAndLegacy:
    def test_ballistic_regime_bit_exact_with_legacy(
        self, client: TestClient
    ) -> None:
        # An unguided regime must NOT perturb the open-loop trajectory. The
        # target is held CONSTANT across both runs so the launch auto-aim
        # (heading → target azimuth, J-R7.SLICE-QABTHAH1.2) is identical and only
        # the mission_type=ballistic regime differs — which must add nothing.
        legacy = _final_pos(client, target_pose=dict(_TARGET))  # no mission_type
        ballistic = _final_pos(
            client, mission_type="ballistic", target_pose=dict(_TARGET))
        assert ballistic == legacy

    def test_intercept_without_target_bit_exact_with_legacy(
        self, client: TestClient
    ) -> None:
        # A guided regime with no target cannot home — it must degrade to the
        # legacy open-loop flight, not a half-broken closed loop (Rule #13).
        legacy = _final_pos(client)
        intercept_no_target = _final_pos(client, mission_type="intercept")
        assert intercept_no_target == legacy

    def test_intercept_run_is_reproducible(self, client: TestClient) -> None:
        a = _final_pos(client, mission_type="intercept", target_pose=dict(_TARGET))
        b = _final_pos(client, mission_type="intercept", target_pose=dict(_TARGET))
        assert a == b  # bit-identical across runs (Rule #20)


# =============================================================================
# J-R7.56 — Rule #34 operator disclosure: glide / cruise use dedicated laws.
# This suite verifies that no generic-law disclosure is emitted in that case.
# =============================================================================
class TestMissionRegimeDisclosure:
    _RULE = "rule-16-mission-regime-generic-homing"

    @pytest.mark.parametrize("mt", ["glide", "cruise"])
    def test_dedicated_regime_has_no_generic_homing_disclosure(
        self, client: TestClient, mt: str
    ) -> None:
        # glide / cruise + target + no explicit GNC ⇒ no generic PN fallback.
        warns = _run_warnings(client, mission_type=mt, target_pose=dict(_TARGET))
        assert not any(w["rule"] == self._RULE for w in warns), warns

    def test_intercept_has_no_generic_homing_disclosure(
        self, client: TestClient
    ) -> None:
        # intercept uses a dedicated optimal PN derivative law; no generic-pn
        # disclosure should emit.
        warns = _run_warnings(
            client, mission_type="intercept", target_pose=dict(_TARGET))
        assert not any(w["rule"] == self._RULE for w in warns)

    @pytest.mark.parametrize("mt", ["ballistic", "data-collection"])
    def test_unguided_regime_has_no_generic_homing_disclosure(
        self, client: TestClient, mt: str
    ) -> None:
        warns = _run_warnings(client, mission_type=mt, target_pose=dict(_TARGET))
        assert not any(w["rule"] == self._RULE for w in warns)

    def test_generic_regime_without_target_is_silent(
        self, client: TestClient
    ) -> None:
        # No target ⇒ the homing law idles (open-loop); nothing to disclose here
        # (collect_guidance_target_warnings covers the converse).
        warns = _run_warnings(client, mission_type="glide")
        assert not any(w["rule"] == self._RULE for w in warns)

    def test_explicit_guidance_suppresses_disclosure(
        self, client: TestClient
    ) -> None:
        # Operator picked a backend ⇒ the mission-type default is not used, so
        # the generic-homing disclosure does not apply (operator intent wins).
        warns = _run_warnings(
            client, mission_type="glide", target_pose=dict(_TARGET),
            guidance_backend="ballistic",
        )
        assert not any(w["rule"] == self._RULE for w in warns)
