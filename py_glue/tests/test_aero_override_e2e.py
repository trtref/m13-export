"""End-to-end tests for the J-AER-OVR feature.

Page 1.7 of the wizard exposed two aero knobs that were UI-only vaporware
prior to this work:

1. **Custom CSV upload** — stashed only the filename; the simulator kept
   using ``_synthetic_aero(preset)``.
2. **Advanced "CA multiplier"** — defaulted to 1.0 and never reached the
   server (no field on RunRequest).

This test file locks the closed-loop contract that both knobs now flow
through ``/api/runs`` → ``build_simulator_with_aero_report`` → the C++
``AerodynamicsModel`` and the resulting trajectory measurably changes.

@req SR-AER-OVR-001 SR-AER-OVR-002 SR-AER-CAM-001
"""
from __future__ import annotations

import math
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _build_client() -> TestClient:
    return TestClient(create_app())


def _baseline_request(preset: str = "Qabthah1") -> Dict[str, Any]:
    """Short ballistic request; gives a deterministic trajectory."""
    return {
        "preset": preset,
        "dt": 0.01,
        "duration": 1.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
    }


def _rectangular_override(*, scale_ca: float = 1.0) -> Dict[str, Any]:
    """A tiny but valid 4×4 aero grid for use in override tests.

    The CA values are intentionally HIGH (scaled by ``scale_ca``) so the
    override unambiguously changes the trajectory vs the legacy synthetic
    path.
    """
    return {
        "mach_axis": [0.1, 1.0, 3.0, 5.0],
        "alpha_axis_deg": [0.0, 5.0, 10.0, 20.0],
        "ca": [
            [0.40 * scale_ca, 0.42 * scale_ca, 0.45 * scale_ca, 0.50 * scale_ca],
            [0.60 * scale_ca, 0.62 * scale_ca, 0.65 * scale_ca, 0.70 * scale_ca],
            [0.50 * scale_ca, 0.52 * scale_ca, 0.55 * scale_ca, 0.60 * scale_ca],
            [0.45 * scale_ca, 0.47 * scale_ca, 0.50 * scale_ca, 0.55 * scale_ca],
        ],
        "cn": [
            [0.0, 0.30, 0.60, 1.20],
            [0.0, 0.35, 0.70, 1.40],
            [0.0, 0.30, 0.60, 1.20],
            [0.0, 0.25, 0.50, 1.00],
        ],
        "cm": [
            [0.0, -0.20, -0.40, -0.80],
            [0.0, -0.25, -0.50, -1.00],
            [0.0, -0.20, -0.40, -0.80],
            [0.0, -0.15, -0.30, -0.60],
        ],
        "source_filename": "test_user_grid.csv",
    }


# ---------------------------------------------------------------------------
# 1. Backward compatibility — legacy requests still get bit-exact-ish runs
# ---------------------------------------------------------------------------
class TestLegacyPathPreserved:
    """A request that omits both new fields must produce an ``aero``
    report with ``source='catalog_csv'`` (the rocket's on-disk CSV) and
    ``user_ca_multiplier == 1.0`` — i.e. exactly the pre-J-AER-OVR
    behaviour."""

    def test_legacy_request_consumes_catalog_csv(self):
        client = _build_client()
        r = client.post("/api/runs", json=_baseline_request("Qabthah1"))
        assert r.status_code == 200, r.text
        body = r.json()

        assert "aero" in body and body["aero"] is not None
        report = body["aero"]
        assert report["source"] == "catalog_csv"
        assert report["user_ca_multiplier"] == pytest.approx(1.0)
        assert report["override_filename"] is None
        # The catalog serves CSVs from the SSOT
        # ``web/public/data/rocket_models/`` (Session 4 deleted the
        # legacy data/rockets/ tree on 2026-05-19).
        assert report["csv_path"].endswith(
            "web/public/data/rocket_models/Qabthah1/aero_coeffs.csv"
        )
        # Real CFD CSV: 10 Mach × 11 alpha = 110 grid points.
        assert report["grid_mach_count"] == 10
        assert report["grid_alpha_count"] == 11

    def test_legacy_request_fleet_rocket_uses_synthesised_csv(self):
        """Fleet rockets get a physics-based synthesised CSV via the
        ``tools/migrate_fleet_to_rockets`` tool. The server must consume
        that file the same way it consumes legacy CFD CSVs — i.e. via
        the ``catalog_csv`` path, not the analytical ``synthetic``
        fall-back."""
        client = _build_client()
        r = client.post("/api/runs", json=_baseline_request("aim9_lite"))
        assert r.status_code == 200, r.text
        body = r.json()

        report = body["aero"]
        assert report["source"] == "catalog_csv"
        assert "aim9_lite" in (report["csv_path"] or "")


# ---------------------------------------------------------------------------
# 2. CA multiplier — physics check
# ---------------------------------------------------------------------------
class TestCaMultiplier:
    """Raising the CA multiplier must REDUCE the rocket's reachable
    altitude (more drag ⇒ shorter trajectory). The test compares two
    runs at ``ca_multiplier=1.0`` and ``ca_multiplier=2.5`` and asserts
    the higher-drag run has measurably lower peak altitude."""

    def test_higher_ca_multiplier_reduces_peak_altitude(self):
        client = _build_client()
        baseline = _baseline_request("Qabthah1")
        baseline["duration"] = 5.0  # long enough to see drag effect

        # Same rocket, same launch — only CA multiplier differs.
        r1 = client.post("/api/runs", json={**baseline, "ca_multiplier": 1.0})
        r2 = client.post("/api/runs", json={**baseline, "ca_multiplier": 2.5})
        assert r1.status_code == 200 and r2.status_code == 200

        alt_low_drag = r1.json()["max_altitude"]
        alt_high_drag = r2.json()["max_altitude"]
        assert alt_high_drag < alt_low_drag, (
            f"ca_multiplier=2.5 should reduce peak altitude vs 1.0; "
            f"got high_drag={alt_high_drag:.3f} m, low_drag={alt_low_drag:.3f} m"
        )

        # AeroReport echoes the multiplier verbatim.
        assert r1.json()["aero"]["user_ca_multiplier"] == pytest.approx(1.0)
        assert r2.json()["aero"]["user_ca_multiplier"] == pytest.approx(2.5)

    @pytest.mark.parametrize("bad_value", [0.0, 0.05, 10.5, -1.0])
    def test_out_of_range_ca_multiplier_returns_422(self, bad_value):
        """Bounds: 0.1 ≤ ca_multiplier ≤ 10.0. Outside the bounds the
        Pydantic validator must reject the request before the simulator
        is ever constructed."""
        client = _build_client()
        r = client.post("/api/runs", json={
            **_baseline_request("Qabthah1"),
            "ca_multiplier": bad_value,
        })
        assert r.status_code == 422, (
            f"ca_multiplier={bad_value} should 422; got {r.status_code} "
            f"with body={r.text}"
        )


# ---------------------------------------------------------------------------
# 3. Aero override grid — physics + audit echo
# ---------------------------------------------------------------------------
class TestAeroOverride:
    """When the wizard uploads a CSV the server must consume that grid
    verbatim (Tier 1 priority) instead of the catalog CSV (Tier 2). The
    AeroReport must reflect the override + the original filename."""

    def test_override_takes_priority_over_catalog_csv(self):
        client = _build_client()
        req = _baseline_request("Qabthah1")
        req["aero_override"] = _rectangular_override()
        r = client.post("/api/runs", json=req)
        assert r.status_code == 200, r.text

        report = r.json()["aero"]
        assert report["source"] == "override"
        assert report["override_filename"] == "test_user_grid.csv"
        assert report["csv_path"] is None  # not a catalog path
        # The 4×4 override grid, not the Qabthah1 10×11 CFD grid.
        assert report["grid_mach_count"] == 4
        assert report["grid_alpha_count"] == 4

    def test_override_changes_trajectory_vs_catalog(self):
        """Override with much higher CA values must reduce the peak
        altitude relative to the catalog CSV (Qabthah1's CFD aero is
        well-tuned; a 5× drag override is a dramatic change)."""
        client = _build_client()
        baseline = _baseline_request("Qabthah1")
        baseline["duration"] = 5.0

        r_catalog = client.post("/api/runs", json=baseline)
        r_override = client.post("/api/runs", json={
            **baseline,
            "aero_override": _rectangular_override(scale_ca=5.0),
        })
        assert r_catalog.status_code == 200 and r_override.status_code == 200

        # Heavy-drag override ⇒ much lower peak altitude.
        catalog_peak = r_catalog.json()["max_altitude"]
        override_peak = r_override.json()["max_altitude"]
        assert override_peak < catalog_peak, (
            f"5× drag override should reduce peak altitude; "
            f"got override={override_peak:.3f} m vs catalog={catalog_peak:.3f} m"
        )

    def test_override_grid_must_be_rectangular(self):
        """Pydantic must reject a malformed grid (non-rectangular)
        before the C++ ``BoundedGridInterpolator`` ever sees it. This
        gives a friendly 422 instead of a SIGABRT."""
        client = _build_client()
        bad_override = _rectangular_override()
        bad_override["ca"][1] = bad_override["ca"][1][:-1]  # short row
        r = client.post("/api/runs", json={
            **_baseline_request("aim9_lite"),
            "aero_override": bad_override,
        })
        assert r.status_code == 422, (
            f"Non-rectangular ca grid should 422; got {r.status_code}"
        )

    def test_override_with_nan_in_grid_is_rejected(self):
        """NaN values must never reach the C++ ``BoundedGridInterpolator``
        (where they would contaminate every subsequent state).

        Direct construction of ``AeroOverrideSpec`` with NaN is the
        cleanest way to lock the Pydantic validator's contract — the
        HTTP path is exercised by every other test in this class.
        """
        from m13_py.server.schemas import AeroOverrideSpec
        from pydantic import ValidationError

        bad_grid = _rectangular_override()
        bad_grid["ca"][0][0] = float("nan")
        with pytest.raises(ValidationError, match=r"(?i)nan|finite"):
            AeroOverrideSpec(**bad_grid)

        # Same defence against +inf.
        bad_grid_inf = _rectangular_override()
        bad_grid_inf["ca"][0][0] = float("inf")
        with pytest.raises(ValidationError, match=r"(?i)inf|finite"):
            AeroOverrideSpec(**bad_grid_inf)

    def test_override_axes_must_be_monotonic(self):
        """Strictly-ascending axes are required by the C++
        ``BoundedGridInterpolator``. A reversed axis must surface as 422."""
        client = _build_client()
        bad_override = _rectangular_override()
        bad_override["mach_axis"] = [5.0, 3.0, 1.0, 0.1]  # descending
        r = client.post("/api/runs", json={
            **_baseline_request("aim9_lite"),
            "aero_override": bad_override,
        })
        assert r.status_code == 422


# ---------------------------------------------------------------------------
# 4. Compounding — override + ca_multiplier interact correctly
# ---------------------------------------------------------------------------
class TestCompounding:
    """The CA multiplier is applied on top of whichever aero path wins
    (override / catalog / synthetic). When both an override AND a
    multiplier are supplied, both must take effect — the trajectory at
    (override, mult=2) should be MORE drag-dominated than at
    (override, mult=1).
    """

    def test_override_plus_multiplier_compounds(self):
        client = _build_client()
        req = _baseline_request("Qabthah1")
        req["duration"] = 5.0
        req["aero_override"] = _rectangular_override(scale_ca=1.5)

        r_1 = client.post("/api/runs", json={**req, "ca_multiplier": 1.0})
        r_3 = client.post("/api/runs", json={**req, "ca_multiplier": 3.0})
        assert r_1.status_code == 200 and r_3.status_code == 200

        peak_1 = r_1.json()["max_altitude"]
        peak_3 = r_3.json()["max_altitude"]
        assert peak_3 < peak_1, (
            f"override + mult=3 should be more drag than override + mult=1; "
            f"got peak_3={peak_3:.3f} m vs peak_1={peak_1:.3f} m"
        )
        # Both runs must echo source=override (the multiplier doesn't
        # change which Tier wins).
        assert r_1.json()["aero"]["source"] == "override"
        assert r_3.json()["aero"]["source"] == "override"
        assert r_1.json()["aero"]["user_ca_multiplier"] == pytest.approx(1.0)
        assert r_3.json()["aero"]["user_ca_multiplier"] == pytest.approx(3.0)
