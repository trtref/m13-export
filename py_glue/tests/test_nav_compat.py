"""Rule #18 (estimator ↔ flight regime) — navigation compatibility recommendation.

Covers the new backend single source of truth ``_nav_compat.py`` + the run-path
collector ``_warnings.collect_navigation_compatibility_warnings`` wired into
``/api/runs``:

  * ``_nav_compat`` unit tests — every regime, every status, the neutral
    fall-throughs (None / unknown family, non-Kalman backend).
  * Family-coverage gate (Rule #18 F14 "physics-blind picker") — every canonical
    family MUST carry a regime so no family falls open un-classified.
  * Collector unit tests — fires only on a ``not_recommended`` pick, with the
    expected rule id / severity / structured payload.
  * Wire-level (FastAPI TestClient) — the warning surfaces in
    ``RunResponse.warnings[]`` (sandbox, run proceeds) and escalates to HTTP 422
    under ``strict_physics_check`` (the "allow override unless strict" policy).
  * Determinism (Rule #20) — same input twice → identical output.

@req SR-NAV-COMPAT-001 Rule #13 Rule #18 Rule #20 Rule #34
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest
from fastapi.testclient import TestClient

from m13_py.server._nav_compat import (
    KALMAN_NAV_BACKENDS,
    NAV_REGIME_BY_FAMILY,
    recommend_navigation_backend,
)
from m13_py.server._warnings import collect_navigation_compatibility_warnings
from m13_py.server.app import create_app
from m13_py.server.vehicle_taxonomy_generated import CANONICAL_FAMILIES


# ── _nav_compat unit tests ────────────────────────────────────────────

class TestRegimeRecommendations:
    """Recommended / acceptable / not_recommended per regime."""

    def test_ekf15_recommended_endoatmospheric(self) -> None:
        r = recommend_navigation_backend("cruise_missile", "ekf15")
        assert r.status == "recommended"
        assert r.regime == "endoatmospheric"

    def test_ekf22_recommended_agile(self) -> None:
        r = recommend_navigation_backend("air_to_air_short_range", "ekf22")
        assert r.status == "recommended"
        assert r.regime == "endoatmospheric_agile"

    def test_ukf15_recommended_reentry(self) -> None:
        r = recommend_navigation_backend("hypersonic_glide_vehicle", "ukf15")
        assert r.status == "recommended"
        assert r.regime == "exoatmospheric_reentry"

    def test_ckf15_recommended_reentry(self) -> None:
        r = recommend_navigation_backend("tactical_ballistic_missile", "ckf15")
        assert r.status == "recommended"

    def test_ekf15_not_recommended_reentry(self) -> None:
        # The one defensible "bad" case: a linearized filter on strongly
        # nonlinear reentry/hypersonic dynamics (Crassidis & Markley 2003).
        r = recommend_navigation_backend("hypersonic_glide_vehicle", "ekf15")
        assert r.status == "not_recommended"
        assert "sigma-point" in r.reason.lower()

    def test_ekf15_acceptable_agile(self) -> None:
        r = recommend_navigation_backend("anti_ship_missile", "ekf15")
        assert r.status == "acceptable"

    def test_ukf15_acceptable_endoatmospheric(self) -> None:
        r = recommend_navigation_backend("cruise_missile", "ukf15")
        assert r.status == "acceptable"


class TestNeutralFallThroughs:
    """None / unknown family / non-Kalman backend → acceptable (no fabrication)."""

    def test_none_family_is_acceptable(self) -> None:
        assert recommend_navigation_backend(None, "ekf15").status == "acceptable"

    def test_unknown_family_is_acceptable(self) -> None:
        r = recommend_navigation_backend("flying_carpet", "ekf15")
        assert r.status == "acceptable"
        assert r.regime is None

    def test_non_kalman_backend_is_acceptable(self) -> None:
        # truth / noisy / chain / mht / factor-graph carry no regime opinion,
        # even on a reentry family that would mark ekf15 not_recommended.
        for bk in ("truth", "noisy", "chain", "mht", "factor-graph"):
            r = recommend_navigation_backend("hypersonic_glide_vehicle", bk)
            assert r.status == "acceptable", bk

    def test_none_backend_is_acceptable(self) -> None:
        assert recommend_navigation_backend("cruise_missile", None).status == "acceptable"


class TestFamilyCoverageGate:
    """Rule #18 F14: every canonical family MUST be classified (no fall-open)."""

    def test_every_canonical_family_has_a_regime(self) -> None:
        missing = [f for f in CANONICAL_FAMILIES if f not in NAV_REGIME_BY_FAMILY]
        assert missing == [], f"families with no nav regime: {missing}"

    def test_no_extra_families_in_map(self) -> None:
        extra = [f for f in NAV_REGIME_BY_FAMILY if f not in CANONICAL_FAMILIES]
        assert extra == [], f"nav regime map has non-canonical families: {extra}"

    def test_every_kalman_backend_recommended_somewhere(self) -> None:
        # Sanity: each Kalman filter is the regime-optimal pick for ≥ 1 family,
        # so the picker never hides a backend as "never recommended".
        recommended_anywhere = {
            bk
            for f in CANONICAL_FAMILIES
            for bk in KALMAN_NAV_BACKENDS
            if recommend_navigation_backend(f, bk).status == "recommended"
        }
        assert recommended_anywhere == set(KALMAN_NAV_BACKENDS)


# ── Collector unit tests ──────────────────────────────────────────────

class TestCollector:
    def test_recommended_pick_silent(self) -> None:
        out = collect_navigation_compatibility_warnings(
            family="hypersonic_glide_vehicle", navigation_backend="ukf15")
        assert out == []

    def test_acceptable_pick_silent(self) -> None:
        out = collect_navigation_compatibility_warnings(
            family="cruise_missile", navigation_backend="ukf15")
        assert out == []

    def test_non_kalman_silent(self) -> None:
        out = collect_navigation_compatibility_warnings(
            family="hypersonic_glide_vehicle", navigation_backend="truth")
        assert out == []

    def test_none_family_silent(self) -> None:
        out = collect_navigation_compatibility_warnings(
            family=None, navigation_backend="ekf15")
        assert out == []

    def test_not_recommended_emits_one_error(self) -> None:
        out = collect_navigation_compatibility_warnings(
            family="hypersonic_glide_vehicle", navigation_backend="ekf15")
        assert len(out) == 1
        w = out[0]
        assert w.rule == "rule-18-nav"
        assert w.severity == "error"
        assert w.details["reason"] == "navigation_regime_incompatible"
        assert w.details["regime"] == "exoatmospheric_reentry"
        assert w.details["navigation_backend"] == "ekf15"
        assert set(w.details["recommended_backends"]) == {"ukf15", "ckf15"}

    def test_determinism(self) -> None:
        a = collect_navigation_compatibility_warnings(
            family="tactical_ballistic_missile", navigation_backend="ekf15")
        b = collect_navigation_compatibility_warnings(
            family="tactical_ballistic_missile", navigation_backend="ekf15")
        assert a[0].rule == b[0].rule
        assert a[0].message == b[0].message
        assert a[0].details == b[0].details


# ── Wire-level (FastAPI TestClient round-trip) ────────────────────────

@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(**overrides: object) -> dict:
    base = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


class TestWireLevel:
    def test_recommended_combo_no_nav_warning(self, client: TestClient) -> None:
        resp = client.post("/api/runs", json=_payload(
            vehicle_family="cruise_missile", navigation_backend="ekf15"))
        assert resp.status_code == 200, resp.text
        navw = [w for w in resp.json()["warnings"] if w["rule"] == "rule-18-nav"]
        assert navw == []

    def test_not_recommended_combo_emits_warning_but_runs(
        self, client: TestClient
    ) -> None:
        resp = client.post("/api/runs", json=_payload(
            vehicle_family="hypersonic_glide_vehicle", navigation_backend="ekf15"))
        assert resp.status_code == 200, resp.text
        navw = [w for w in resp.json()["warnings"] if w["rule"] == "rule-18-nav"]
        assert len(navw) == 1
        assert navw[0]["severity"] == "error"
        assert navw[0]["details"]["regime"] == "exoatmospheric_reentry"
        # Sandbox: the run still produced a trajectory.
        assert resp.json()["steps"] > 0

    def test_strict_mode_blocks_not_recommended(self, client: TestClient) -> None:
        resp = client.post("/api/runs", json=_payload(
            vehicle_family="hypersonic_glide_vehicle",
            navigation_backend="ekf15",
            strict_physics_check=True))
        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        rules = [w["rule"] for w in detail["warnings"]]
        assert "rule-18-nav" in rules

    def test_strict_mode_allows_recommended(self, client: TestClient) -> None:
        resp = client.post("/api/runs", json=_payload(
            vehicle_family="hypersonic_glide_vehicle",
            navigation_backend="ukf15",
            strict_physics_check=True))
        assert resp.status_code == 200, resp.text
