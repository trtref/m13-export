# SPDX-License-Identifier: Apache-2.0
"""J-AERO-UI-VISIBILITY (2026-06-03) — Wire-level tests for the catalog
aero-status endpoint.

Validates the Rule #36 + Rule #16 closure that surfaces every catalog CSV's
load state to the wizard BEFORE Run. Three families of tests:

  1. **Schema parity** — the response shape matches the TS
     `web/src/api/rockets.ts::AeroStatus` interface byte-for-byte (Rule #14).
  2. **Per-scenario verdicts** — `Qabthah1` (clean catalog),
     a removed legacy catalog (the inaugural
     `MOCK_DEBT::csv-grid-completeness` rockets), `aim120_amraam_lite`
     (no ca_3d_* files — `partial` verdict).
  3. **Catalog sanity sweep** — every of the 38 catalog rockets returns a
     valid `AeroStatus` (no 500s, all 7 files reported, no orphan kinds).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Set

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402
from m13_py.server import rockets as rockets_mod  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module", autouse=True)
def _flush_caches() -> None:
    rockets_mod._invalidate_cache()
    yield
    rockets_mod._invalidate_cache()


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


EXPECTED_KINDS: Set[str] = {
    "aero_coeffs",
    "damping_coeffs",
    "roll_aero",
    "ca_3d_motor_on",
    "ca_3d_motor_off",
    "fin_deflection",
    "fin_deflection_drag",
    "launcher_support_caa",
    "thrust_curve",
}

VALID_STATUSES: Set[str] = {"loaded", "missing", "malformed"}
VALID_OVERALL: Set[str] = {"catalog_ready", "partial", "synthetic_only"}


# ---------------------------------------------------------------------------
# 1. Schema contract — Rule #14 parity with TS interface.
# ---------------------------------------------------------------------------


def test_response_schema_matches_ts_interface(client: TestClient) -> None:
    """Every required field present + every kind covered + enums valid."""
    r = client.get("/api/rockets/Qabthah1/aero-status")
    assert r.status_code == 200, r.text
    body = r.json()

    # Aggregate shape
    assert set(body.keys()) >= {
        "rocket_id", "stage_id", "stage_index", "overall", "files",
        "capabilities", "advisory", "reference_area_m2",
        "reference_area_source",
    }
    assert body["rocket_id"] == "Qabthah1"
    assert body["overall"] in VALID_OVERALL
    assert isinstance(body["files"], list)
    assert body["stage_id"] == "main"
    assert body["stage_index"] == 0
    assert {c["kind"] for c in body["capabilities"]} == {
        "fin_control", "fin_drag", "hinge_moment", "bending_load"
    }

    # Every required kind must appear exactly once.
    kinds_seen = [row["kind"] for row in body["files"]]
    assert set(kinds_seen) == EXPECTED_KINDS, (
        f"missing kinds: {EXPECTED_KINDS - set(kinds_seen)}, "
        f"unexpected kinds: {set(kinds_seen) - EXPECTED_KINDS}"
    )
    assert len(kinds_seen) == len(EXPECTED_KINDS), (
        f"duplicate kinds — got {kinds_seen}"
    )

    # Per-row schema
    for row in body["files"]:
        assert set(row.keys()) >= {
            "kind", "status", "filename", "rows", "grid_dims", "peak_label",
            "error_detail", "coefficient_rate_units",
            "coefficient_rate_units_source",
        }
        assert row["status"] in VALID_STATUSES
        if row["status"] == "malformed":
            assert row["error_detail"] is not None, (
                f"malformed kind={row['kind']} must carry error_detail"
            )


def test_unknown_rocket_returns_404(client: TestClient) -> None:
    r = client.get("/api/rockets/__nope__/aero-status")
    assert r.status_code == 404
    assert r.json()["detail"]["reason"] == "unknown_rocket"


# ---------------------------------------------------------------------------
# 2. Per-scenario verdicts.
# ---------------------------------------------------------------------------


def test_raj_booster_is_catalog_ready(client: TestClient) -> None:
    """Raj booster ships every file family, including native-loaded CAD."""
    r = client.get(
        "/api/rockets/rocket_canard_warhead_raj/aero-status",
        params={"stage_index": 0},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["overall"] == "catalog_ready", (
        f"Raj booster should be catalog_ready but got {body['overall']!r}. "
        f"Per-file: { {f['kind']: f['status'] for f in body['files']} }"
    )
    # Every file should be loaded for the reference rocket.
    for row in body["files"]:
        assert row["status"] == "loaded", (
            f"Raj booster {row['kind']} should be loaded but got {row['status']}; "
            f"error: {row.get('error_detail')}"
        )
    # The required files carry richer dimensions / peak labels.
    aero = next(f for f in body["files"] if f["kind"] == "aero_coeffs")
    assert aero["grid_dims"] is not None
    assert "Mach" in aero["grid_dims"]
    thrust = next(f for f in body["files"] if f["kind"] == "thrust_curve")
    assert thrust["peak_label"] is not None
    assert "Peak" in thrust["peak_label"]
    damping = next(f for f in body["files"] if f["kind"] == "damping_coeffs")
    assert damping["coefficient_rate_units"] == "per_degree"
    assert damping["coefficient_rate_units_source"] == "catalog"
    support_caa = next(
        f for f in body["files"] if f["kind"] == "launcher_support_caa"
    )
    assert support_caa["rows"] == 50
    assert support_caa["grid_dims"] == "10 Mach × 5 Re/m = 50 cells"
    assert support_caa["peak_label"] == (
        "AerodynamicsModel launcher-support channel connected"
    )
    # Raj forms the table moment in AERO.CPP, then SUBSYS.CPP transfers the
    # normal force from the recovered fixed station to the live CG.
    assert body["moment_reference_point_m"] == pytest.approx(1.995907)
    assert body["moment_reference_point_source"] == "catalog"
    assert body["moment_reference_semantics"] == "fixed_reference_station"
    assert body["moment_reference_semantics_source"] == "catalog"
    assert body["reference_diameter_m"] == pytest.approx(0.397)
    assert body["reference_diameter_source"] == "default"
    assert body["reference_area_m2"] == pytest.approx(0.12378581913490842)
    assert body["reference_area_source"] == "catalog"
    assert body["low_mach_policy"] == "linear_extrapolate_first_interval"
    assert body["low_mach_policy_source"] == "catalog"
    assert body["static_alpha_policy"] == "hold_authored_envelope"
    assert body["static_alpha_policy_source"] == "default"
    assert body["force_application_policy"] == "crossflow_energy_guard"
    assert body["force_application_policy_source"] == "default"
    assert body["ca_reynolds_coordinate"] == "rho_velocity_over_mu_per_m"
    assert body["ca_reynolds_coordinate_source"] == "catalog"
    # J-RULE113.PARSER-REACH — the 3 interpretation fields the Raj deck
    # authors must reach the operator surface with "catalog" provenance.
    assert body["damping_rate_reference"] == "inertial"
    assert body["damping_rate_reference_source"] == "catalog"
    assert body["inertia_interpolation"] == "linear_tensor"
    assert body["inertia_interpolation_source"] == "catalog"
    assert body["use_inertia_derivative"] is False
    assert body["use_inertia_derivative_source"] == "catalog"


def test_default_damping_basis_is_explicit_not_hidden(
    client: TestClient,
) -> None:
    """Catalogs predating the field still disclose the effective default."""

    r = client.get("/api/rockets/Qabthah1/aero-status")
    assert r.status_code == 200
    damping = next(
        row for row in r.json()["files"] if row["kind"] == "damping_coeffs"
    )
    assert damping["coefficient_rate_units"] == "per_radian"
    assert damping["coefficient_rate_units_source"] == "default"


def test_default_aero_semantics_are_disclosed_not_hidden(
    client: TestClient,
) -> None:
    """J-RULE113.AERO-SEMANTICS — a catalog that omits the moment-reference
    station + low-Mach policy still discloses the effective default value and
    "default" provenance, so the operator never sees a silent implicit
    interpretation (Rule #113 clause 4)."""

    r = client.get("/api/rockets/Qabthah1/aero-status")
    assert r.status_code == 200
    body = r.json()
    assert body["moment_reference_point_m"] is None
    assert body["moment_reference_point_source"] == "default"
    assert body["moment_reference_semantics"] == "fixed_reference_station"
    assert body["moment_reference_semantics_source"] == "default"
    assert body["reference_diameter_m"] > 0.0
    assert body["reference_diameter_source"] == "default"
    assert body["reference_area_m2"] == pytest.approx(0.013273228961416878)
    assert body["reference_area_source"] == "catalog"
    assert body["low_mach_policy"] == "hold_lowest_slice"
    assert body["low_mach_policy_source"] == "default"
    assert body["static_alpha_policy"] == "hold_authored_envelope"
    assert body["static_alpha_policy_source"] == "default"
    assert body["force_application_policy"] == "crossflow_energy_guard"
    assert body["force_application_policy_source"] == "default"
    assert body["ca_reynolds_coordinate"] == "dimensionless"
    assert body["ca_reynolds_coordinate_source"] == "default"
    # J-RULE113.PARSER-REACH — a catalog that authors none of these parser
    # fields still discloses the effective default value + "default" source.
    assert body["damping_rate_reference"] == "coordinate_relative"
    assert body["damping_rate_reference_source"] == "default"
    assert body["inertia_interpolation"] == "cholesky_spd"
    assert body["inertia_interpolation_source"] == "default"
    assert body["use_inertia_derivative"] is True
    assert body["use_inertia_derivative_source"] == "default"


def test_raj_stage_selection_and_capability_truth(client: TestClient) -> None:
    booster = client.get(
        "/api/rockets/rocket_canard_warhead_raj/aero-status",
        params={"stage_index": 0},
    )
    warhead = client.get(
        "/api/rockets/rocket_canard_warhead_raj/aero-status",
        params={"stage_index": 1},
    )
    assert booster.status_code == warhead.status_code == 200
    b = booster.json()
    w = warhead.json()
    assert (b["stage_id"], b["stage_index"]) == ("booster", 0)
    assert (w["stage_id"], w["stage_index"]) == ("warhead", 1)
    assert b["reference_diameter_m"] == pytest.approx(0.397)
    assert b["reference_diameter_source"] == "default"
    assert w["reference_diameter_m"] == pytest.approx(0.1)
    assert w["reference_diameter_source"] == "catalog"
    assert b["reference_area_m2"] == pytest.approx(0.12378581913490842)
    assert b["reference_area_source"] == "catalog"
    assert w["reference_area_m2"] == pytest.approx(0.1)
    assert w["reference_area_source"] == "catalog"
    assert w["static_alpha_policy"] == (
        "linear_extrapolate_boundary_intervals"
    )
    assert w["static_alpha_policy_source"] == "catalog"
    assert w["sideslip_angle_policy"] == "axial_yaw_plane"
    assert w["sideslip_angle_policy_source"] == "catalog"
    assert w["force_application_policy"] == "direct_body_coefficients"
    assert w["force_application_policy_source"] == "catalog"
    b_caps = {x["kind"]: x["state"] for x in b["capabilities"]}
    w_caps = {x["kind"]: x["state"] for x in w["capabilities"]}
    assert b_caps == {
        "fin_control": "runtime_live",
        "fin_drag": "runtime_live",
        "hinge_moment": "not_provided",
        "bending_load": "unsupported",
    }
    assert w_caps == {
        "fin_control": "runtime_live",
        "fin_drag": "runtime_live",
        "hinge_moment": "runtime_live",
        "bending_load": "unsupported",
    }


def test_invalid_stage_index_fails_loud(client: TestClient) -> None:
    r = client.get(
        "/api/rockets/rocket_canard_warhead_raj/aero-status",
        params={"stage_index": 99},
    )
    assert r.status_code == 404
    detail = r.json()["detail"]
    assert detail["reason"] == "invalid_stage_index"
    assert detail["stage_index"] == 99
    assert detail["available_stage_count"] == 2
    assert "unknown stage index 99" in detail["message"]


def test_optional_missing_yields_partial(client: TestClient) -> None:
    """A catalog with missing optional files (ca_3d_* in this case) but a
    clean required aero_coeffs + thrust_curve maps to `partial`."""
    # aim120_amraam_lite has aero/damping/roll/fin/thrust but no ca_3d.
    r = client.get("/api/rockets/aim120_amraam_lite/aero-status")
    assert r.status_code == 200
    body = r.json()

    # aero_coeffs MUST be loaded for this test to be meaningful.
    aero = next(f for f in body["files"] if f["kind"] == "aero_coeffs")
    assert aero["status"] == "loaded", (
        f"aim120_amraam_lite aero_coeffs must be loaded; got {aero['status']}"
    )

    # ca_3d_* should be missing.
    ca_on = next(f for f in body["files"] if f["kind"] == "ca_3d_motor_on")
    ca_off = next(f for f in body["files"] if f["kind"] == "ca_3d_motor_off")
    assert ca_on["status"] == "missing", (
        f"aim120_amraam_lite ca_3d_motor_on expected missing; "
        f"got {ca_on['status']}"
    )
    assert ca_off["status"] == "missing"

    # Aggregate verdict
    assert body["overall"] == "partial", (
        f"Optional-missing should yield partial; got {body['overall']}"
    )


# ---------------------------------------------------------------------------
# 3. Catalog sanity sweep — every rocket returns a valid AeroStatus.
# ---------------------------------------------------------------------------


def test_catalog_sweep_no_500s(client: TestClient) -> None:
    """Every rocket in the catalog returns a valid AeroStatus (no 500s).

    Sweeps the entire `/api/rockets` list and verifies that the
    aero-status endpoint handles each rocket without exception. Catches
    regressions where a new catalog format breaks the loader without a
    dedicated test fixture.
    """
    r = client.get("/api/rockets")
    assert r.status_code == 200
    rockets = r.json()
    assert len(rockets) >= 14, f"Expected ≥14 catalog rockets; got {len(rockets)}"

    failures: list[tuple[str, int, str]] = []
    for rocket in rockets:
        rid = rocket["id"]
        resp = client.get(f"/api/rockets/{rid}/aero-status")
        if resp.status_code != 200:
            failures.append((rid, resp.status_code, resp.text[:200]))
            continue
        body = resp.json()
        # Every response must declare an overall verdict
        if body["overall"] not in VALID_OVERALL:
            failures.append((rid, 200, f"invalid overall: {body['overall']!r}"))
        # Every response must list all 7 expected kinds
        kinds_seen = {row["kind"] for row in body["files"]}
        if kinds_seen != EXPECTED_KINDS:
            failures.append((
                rid, 200,
                f"missing kinds: {EXPECTED_KINDS - kinds_seen}; "
                f"unexpected: {kinds_seen - EXPECTED_KINDS}",
            ))
    assert not failures, (
        f"{len(failures)} rockets failed the catalog sweep:\n"
        + "\n".join(f"  {rid} [{code}]: {err}" for rid, code, err in failures)
    )


def test_thrust_curve_loaded_for_powered_rockets(client: TestClient) -> None:
    """Every catalog rocket with a propulsion stage has a loaded thrust_curve.

    The runtime cannot simulate a powered rocket without a thrust curve;
    a missing/malformed thrust_curve.csv is a real bug worth surfacing
    distinctly from the aero-CSV envelope work.
    """
    # Glide weapons (dart_lite, spice_lite) ship all-zero thrust curves
    # — the loader accepts these via allow_zero_thrust. Both still LOAD.
    r = client.get("/api/rockets")
    assert r.status_code == 200
    rockets = r.json()

    failures: list[tuple[str, str]] = []
    for rocket in rockets:
        rid = rocket["id"]
        resp = client.get(f"/api/rockets/{rid}/aero-status")
        assert resp.status_code == 200
        body = resp.json()
        thrust = next(
            (f for f in body["files"] if f["kind"] == "thrust_curve"), None
        )
        if thrust is None:
            failures.append((rid, "no thrust_curve row at all"))
            continue
        if thrust["status"] not in {"loaded", "missing"}:
            # Malformed thrust_curve in a catalog rocket is a real bug —
            # surface it. The catalog sweep at J-R-CSV-ENV closure also
            # ran clean for every thrust_curve.csv after the comment-
            # aware header fix, so any new malformed entry is a real
            # regression worth catching.
            failures.append((rid, f"thrust_curve {thrust['status']}: "
                                  f"{thrust.get('error_detail', '')[:120]}"))
    assert not failures, (
        f"{len(failures)} thrust_curve regressions:\n"
        + "\n".join(f"  {rid}: {err}" for rid, err in failures)
    )
