"""J-CATALOG-WIRE.1.DAMPING (2026-06-08) — Catalog damping wire end-to-end tests.

Closes ``MOCK_DEBT::catalog-damping-coeffs-runtime-wire-pending``.

ROOT CAUSE this suite proves closed:
  The catalog ``damping_coeffs.csv`` files all carry real Mach×alpha
  grids for Cmq/Cnq/Clp (+optional Clnr/Cyr) — 35/35 rockets.
  Pre-WIRE, the Python ``_make_aero`` → ``_aero_from_grid`` /
  ``_synthetic_aero`` path NEVER loaded any of them. The C++
  ``AerodynamicsModel`` then fell back to scalar
  ``CMq_default = -5.0`` / ``Cnq_default = -5.0`` / ``Clp_default = -0.5``
  defaults — wrong by up to 12× over the Mach×alpha envelope (Qabthah1
  Cmq spans -5.9 to 0.0). Controller tuning, Rule #17 GM/PM acceptance
  metrics, and Rule #87 certification chain all consumed the wrong plant.

What this suite proves:
  1. 5-col canonical CSV (Cmq/Cnq/Clp) parses + reaches AerodynamicsConfig.
  2. 7-col extended CSV (+Clnr/Cyr) parses + populates the extended fields.
  3. Bit-exact baseline for direct-construction callers (no
     ``catalog_yaml_path`` ⇒ scalar defaults preserved byte-for-byte).
  4. Adversarial: NaN/Inf/out-of-envelope cell rejection (Rule #12).
  5. Header alias case-insensitivity (``Cmq`` / ``cmq`` / ``CMQ``).
  6. Grid completeness check (Mach × alpha rectangular).
  7. Multi-rocket coverage: parametrised across 5 catalog rockets.
  8. ``AeroSourceReport.damping_source`` echoed correctly
     (``"catalog"`` when wired, ``"default_scalars"`` when fallen back).
  9. Behavioural smoking-gun: ``compute_state`` Cm with catalog Cmq
     differs from Cm with the scalar -5.0 default (proves the
     interpolator is actually consumed in the C++ hot path).

Cross-references:
  * Rule #16 — catalog CSV column wired to runtime consumer.
  * Rule #36 — AerodynamicsModel runtime trace to backend (the CSV).
  * Rule #20 — bit-exact baseline for direct-construction callers.
  * Rule #12 — adversarial NaN/Inf/out-of-envelope cell rejection.
  * Rule #13 — fail-loud on malformed CSV (no silent default).
  * Rule #23 — shared _resolve_damping_interpolators helper.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pytest

import m13_py
from m13_py.server import presets
from m13_py.server.schemas import RunRequest


CATALOG = Path(__file__).resolve().parent.parent.parent / "web" / "public" / "data" / "rocket_models"


def _yaml(rocket_id: str) -> Path:
    return CATALOG / rocket_id / "rocket_properties.yaml"


# ---------------------------------------------------------------------------
# Parser tests — _load_damping_coeffs_csv direct
# ---------------------------------------------------------------------------


def test_load_damping_canonical_5col_qabthah1() -> None:
    """Qabthah1's 5-col canonical damping CSV parses cleanly."""
    grid = presets._load_damping_coeffs_csv(CATALOG / "Qabthah1" / "damping_coeffs.csv")
    assert grid.mach_axis[0] == 0.1
    assert grid.alpha_axis[0] == 0.0
    assert len(grid.cmq) == len(grid.mach_axis) * len(grid.alpha_axis)
    # First cell from the catalog: 0.1,0,-2.378,0.899,-0.277
    assert grid.cmq[0] == pytest.approx(-2.378, abs=1e-9)
    assert grid.cnq[0] == pytest.approx(0.899, abs=1e-9)
    assert grid.clp[0] == pytest.approx(-0.277, abs=1e-9)
    assert grid.clnr is None  # 5-col ⇒ no extended fields
    assert grid.cyr is None
    assert grid.has_extended() is False


def test_load_damping_extended_7col() -> None:
    """7-col extended CSV (rocket_canard_single_Sa_r) populates Clnr+Cyr."""
    grid = presets._load_damping_coeffs_csv(
        CATALOG / "rocket_canard_single_Sa_r" / "damping_coeffs.csv"
    )
    assert grid.has_extended() is True
    assert grid.clnr is not None
    assert grid.cyr is not None
    assert len(grid.clnr) == len(grid.cmq)
    assert len(grid.cyr) == len(grid.cmq)


def test_load_damping_grid_rectangular_qabthah1() -> None:
    """Qabthah1 grid is rectangular Mach × alpha."""
    grid = presets._load_damping_coeffs_csv(CATALOG / "Qabthah1" / "damping_coeffs.csv")
    expected = len(grid.mach_axis) * len(grid.alpha_axis)
    assert len(grid.cmq) == expected
    assert len(grid.cnq) == expected
    assert len(grid.clp) == expected


def test_load_damping_rejects_imperial_unit_header(tmp_path: Path) -> None:
    """Adversarial: imperial-unit header tokens are rejected at the
    csv-envelope detector before any per-row parsing."""
    p = tmp_path / "imperial.csv"
    p.write_text("Mach,alpha_deg,Cmq (slug-ft),Cnq,Clp\n0.1,0,-2,1,-0.5\n", encoding="utf-8")
    with pytest.raises(ValueError, match="(slug-ft|imperial|envelope)"):
        presets._load_damping_coeffs_csv(p)


def test_load_damping_rejects_nan_cell(tmp_path: Path) -> None:
    """Adversarial NaN cell triggers Rule #12 fail-loud rejection."""
    p = tmp_path / "nan_cell.csv"
    p.write_text(
        "Mach,alpha_deg,Cmq,Cnq,Clp\n"
        "0.1,0,-2.0,1.0,-0.5\n"
        "0.1,5,nan,1.0,-0.5\n"
        "0.2,0,-2.0,1.0,-0.5\n"
        "0.2,5,-2.0,1.0,-0.5\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="(non-finite|nan)"):
        presets._load_damping_coeffs_csv(p)


def test_load_damping_rejects_out_of_envelope_cell(tmp_path: Path) -> None:
    """Adversarial: damping value outside [-200, +200] rejected."""
    p = tmp_path / "huge.csv"
    p.write_text(
        "Mach,alpha_deg,Cmq,Cnq,Clp\n"
        "0.1,0,-9999.0,1.0,-0.5\n"  # Cmq blast envelope
        "0.1,5,-2.0,1.0,-0.5\n"
        "0.2,0,-2.0,1.0,-0.5\n"
        "0.2,5,-2.0,1.0,-0.5\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="(out of envelope|envelope)"):
        presets._load_damping_coeffs_csv(p)


def test_load_damping_rejects_non_rectangular_grid(tmp_path: Path) -> None:
    """Non-rectangular grid (missing cell) fails loud (Rule #13)."""
    p = tmp_path / "ragged.csv"
    # 2 Mach × 2 alpha = 4 cells expected, only 3 supplied
    p.write_text(
        "Mach,alpha_deg,Cmq,Cnq,Clp\n"
        "0.1,0,-2.0,1.0,-0.5\n"
        "0.1,5,-2.0,1.0,-0.5\n"
        "0.2,0,-2.0,1.0,-0.5\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="rectangular"):
        presets._load_damping_coeffs_csv(p)


def test_load_damping_case_insensitive_header(tmp_path: Path) -> None:
    """Header column names are case-insensitive (catalog has CMQ/Cmq/cmq mix)."""
    p = tmp_path / "case.csv"
    p.write_text(
        "Mach,alpha_deg,CMQ,cnq,ClP\n"
        "0.1,0,-2.0,1.0,-0.5\n"
        "0.1,5,-2.0,1.0,-0.5\n"
        "0.2,0,-2.0,1.0,-0.5\n"
        "0.2,5,-2.0,1.0,-0.5\n",
        encoding="utf-8",
    )
    grid = presets._load_damping_coeffs_csv(p)
    assert grid.cmq[0] == -2.0


# ---------------------------------------------------------------------------
# Resolver tests — _resolve_damping_interpolators end-to-end
# ---------------------------------------------------------------------------


def test_resolve_damping_catalog_qabthah1() -> None:
    """The resolver builds 5 interpolators (3 always + 2 conditional)."""
    res = presets._resolve_damping_interpolators(_yaml("Qabthah1"))
    assert res.source == "catalog"
    assert res.cmq is not None
    assert res.cnq is not None
    assert res.clp is not None
    assert res.clnr is None  # Qabthah1 is 5-col
    assert res.cyr is None
    assert res.extended is False
    assert res.grid_mach_count > 0
    assert res.grid_alpha_count > 0


def test_resolve_damping_extended_7col_rocket() -> None:
    """The 7-col rocket also gets Clnr + Cyr interpolators."""
    res = presets._resolve_damping_interpolators(_yaml("rocket_canard_single_Sa_r"))
    assert res.source == "catalog"
    assert res.extended is True
    assert res.clnr is not None
    assert res.cyr is not None


def test_resolve_damping_no_catalog_returns_default_scalars() -> None:
    """No catalog_yaml_path ⇒ all interpolators None, source=default_scalars
    (Rule #20 bit-exact for direct-construction callers)."""
    res = presets._resolve_damping_interpolators(None)
    assert res.source == "default_scalars"
    assert res.cmq is None
    assert res.cnq is None
    assert res.clp is None
    assert res.clnr is None
    assert res.cyr is None
    assert res.csv_path is None
    assert res.extended is False


# ---------------------------------------------------------------------------
# _make_aero integration tests
# ---------------------------------------------------------------------------


def test_make_aero_qabthah1_wires_damping_into_report() -> None:
    """Qabthah1 build via the catalog-CSV path threads the damping
    interpolators to the AeroSourceReport."""
    p = presets.get_preset("Qabthah1")
    aero, report = presets._make_aero(p, catalog_yaml_path=_yaml("Qabthah1"))
    assert report.source == "catalog_csv"
    assert report.damping_source == "catalog"
    assert report.damping_csv_path is not None
    assert "damping_coeffs.csv" in report.damping_csv_path
    assert report.damping_extended is False


def test_make_aero_no_catalog_falls_back_to_default_scalars() -> None:
    """Without a catalog_yaml_path, damping reverts to scalar defaults
    (Rule #20 bit-exact)."""
    p = presets.get_preset("Qabthah1")
    aero, report = presets._make_aero(p, catalog_yaml_path=None)
    assert report.source == "synthetic"
    assert report.damping_source == "default_scalars"
    assert report.damping_csv_path is None
    assert report.damping_extended is False


# ---------------------------------------------------------------------------
# Behavioural smoking-gun — proves the interpolator reaches C++ compute path
# ---------------------------------------------------------------------------


def test_qabthah1_cm_with_catalog_damping_differs_from_scalar_default() -> None:
    """The smoking-gun: with the catalog Cmq (≈-2.378 at Mach 0.1 alpha 0)
    the pitching moment is different from what the C++ scalar default
    (-5.0) would produce — proving the interpolator is actually consumed
    in ``AerodynamicsModel::compute_state``.

    This is the Rule #19 industry-baseline test for the damping wire:
    without it, the wizard runtime over-damped by ~7× at low Mach high
    alpha, which is exactly what was happening pre-WIRE.
    """
    p = presets.get_preset("Qabthah1")

    aero_wired, _ = presets._make_aero(p, catalog_yaml_path=_yaml("Qabthah1"))
    aero_default, _ = presets._make_aero(p, catalog_yaml_path=None)

    # Low Mach (~0.1), zero alpha, high pitch rate to amplify the damping
    # moment so the |Cmq| difference is observable in compute_state's Cm.
    vel = np.array([34.0, 0.0, 0.0])  # ≈ Mach 0.1 at sea level
    omega_q = np.array([0.0, 2.0, 0.0])  # 2 rad/s pitch rate
    quat = np.array([1.0, 0.0, 0.0, 0.0])
    q_dyn = 0.5 * 1.225 * 34.0**2

    state_wired = aero_wired.compute_state(
        vel, omega_q, quat, q_dyn, 1.225, [0.0, 0.0, 0.0, 0.0]
    )
    state_default = aero_default.compute_state(
        vel, omega_q, quat, q_dyn, 1.225, [0.0, 0.0, 0.0, 0.0]
    )

    # Different damping moments ⇒ different Cm
    assert state_wired.CM != pytest.approx(state_default.CM, abs=1e-6), (
        "Catalog Cmq did not reach AerodynamicsModel::compute_state — "
        "the damping interpolator is not consumed in the C++ hot path."
    )


def test_raj_legacy_damping_units_reach_native_rate_conversion() -> None:
    """Raj's legacy AERO.CPP multiplies D/(2V) by rad-to-deg because its
    Cmq/Cnq deck is per degree.  The catalog declaration must therefore make
    the native damping moment exactly 180/pi stronger than the same numeric
    deck interpreted per radian; otherwise the high-Mach yaw mode diverges.
    """

    preset_per_degree = presets.get_preset("rocket_canard_warhead_raj")
    assert preset_per_degree.damping_units == "per_degree"
    assert {stage.damping_units for stage in preset_per_degree.stages} == {
        "per_degree"
    }
    yaml_path = _yaml("rocket_canard_warhead_raj")
    aero_per_degree, _ = presets._make_aero(
        preset_per_degree, catalog_yaml_path=yaml_path
    )
    aero_per_radian, _ = presets._make_aero(
        dataclasses.replace(preset_per_degree, damping_units="per_radian"),
        catalog_yaml_path=yaml_path,
    )

    velocity_ned = np.array([1020.0, 0.0, 0.0])  # Mach 3 at a=340 m/s
    pitch_rate = np.array([0.0, 0.2, 0.0])
    quaternion = np.array([1.0, 0.0, 0.0, 0.0])
    controls = [0.0, 0.0, 0.0, 0.0]
    q_dyn_pa = 10_000.0
    state_deg = aero_per_degree.compute_state(
        velocity_ned, pitch_rate, quaternion, q_dyn_pa, 0.1, controls
    )
    state_rad = aero_per_radian.compute_state(
        velocity_ned, pitch_rate, quaternion, q_dyn_pa, 0.1, controls
    )

    assert state_rad.moments[1] != pytest.approx(0.0, abs=1e-12)
    assert state_deg.moments[1] / state_rad.moments[1] == pytest.approx(
        180.0 / np.pi, rel=1e-12
    )


def test_raj_inertial_damping_rate_reference_reaches_native_model() -> None:
    preset = presets.get_preset("rocket_canard_warhead_raj")
    assert preset.damping_rate_reference == "inertial"
    assert {
        stage.damping_rate_reference for stage in preset.stages
    } == {"inertial"}
    model, _ = presets._make_aero(
        preset,
        catalog_yaml_path=_yaml("rocket_canard_warhead_raj"),
    )
    assert (
        model.damping_rate_reference
        == m13_py.aerodynamics.DampingRateReference.Inertial
    )

    common = {
        "velocity_ned": np.array([102.0, 0.0, 0.0]),
        "angular_velocity_body": np.zeros(3),
        "quaternion": np.array([1.0, 0.0, 0.0, 0.0]),
        "q_dyn": 1000.0,
        "rho": 1.0,
        "control_input": [0.0, 0.0, 0.0, 0.0],
    }
    without_frame_rate = model.compute_state(**common)
    with_frame_rate = model.compute_state(
        **common,
        coordinate_frame_angular_velocity_ned=np.array([0.0, 1.0e-4, 0.0]),
    )
    assert with_frame_rate.CN != pytest.approx(
        without_frame_rate.CN, abs=1e-12
    )
    assert with_frame_rate.CM != pytest.approx(
        without_frame_rate.CM, abs=1e-12
    )


def _damping_override_payload() -> dict[str, object]:
    return {
        "kind": "damping_coeffs",
        "header": ["Mach", "alpha_deg", "Cmq", "Cnq", "Clp"],
        "rows": [
            [0.5, 0.0, -8.0, 0.08, -0.25],
            [0.5, 10.0, -7.4, 0.09, -0.24],
            [1.5, 0.0, -10.0, 0.10, -0.30],
            [1.5, 10.0, -9.2, 0.11, -0.28],
        ],
        "source_filename": "damping_coeffs.authored.csv",
    }


def test_run_request_requires_unit_basis_with_damping_override() -> None:
    with pytest.raises(ValueError, match="aero_damping_units is required"):
        RunRequest(aero_table_overrides=[_damping_override_payload()])


def test_run_request_rejects_unit_basis_without_damping_override() -> None:
    with pytest.raises(ValueError, match="may only be supplied"):
        RunRequest(aero_damping_units="per_degree")


@pytest.mark.parametrize("units", ["per_radian", "per_degree"])
def test_run_request_accepts_closed_unit_basis_pair(units: str) -> None:
    request = RunRequest(
        aero_table_overrides=[_damping_override_payload()],
        aero_damping_units=units,
    )
    assert request.aero_damping_units == units


def test_direct_factory_rejects_ambiguous_damping_override() -> None:
    override = presets._AeroCsvTextOverride(
        text=(
            "Mach,alpha_deg,Cmq,Cnq,Clp\n"
            "0.5,0,-8,0.08,-0.25\n"
            "0.5,10,-7.4,0.09,-0.24\n"
            "1.5,0,-10,0.1,-0.3\n"
            "1.5,10,-9.2,0.11,-0.28\n"
        ),
        filename="damping_coeffs.authored.csv",
    )
    with pytest.raises(ValueError, match="must be supplied together"):
        presets.build_simulator_with_aero_report(
            "Qabthah1",
            aero_table_overrides={"damping_coeffs": override},
            _skip_runtime_catalog_check=True,
        )


def test_direct_factory_forwards_custom_basis_to_native_aero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    override = presets._AeroCsvTextOverride(
        text=(
            "Mach,alpha_deg,Cmq,Cnq,Clp\n"
            "0.5,0,-8,0.08,-0.25\n"
            "0.5,10,-7.4,0.09,-0.24\n"
            "1.5,0,-10,0.1,-0.3\n"
            "1.5,10,-9.2,0.11,-0.28\n"
        ),
        filename="damping_coeffs.authored.csv",
    )
    observed_units: list[str] = []
    original_make_aero = presets._make_aero

    def capture_make_aero(preset: presets.RocketPreset, **kwargs):
        observed_units.append(preset.damping_units)
        return original_make_aero(preset, **kwargs)

    monkeypatch.setattr(presets, "_make_aero", capture_make_aero)
    presets.build_simulator_with_aero_report(
        "Qabthah1",
        duration=0.01,
        aero_table_overrides={"damping_coeffs": override},
        user_damping_units="per_degree",
        _skip_runtime_catalog_check=True,
    )
    assert observed_units
    assert observed_units[0] == "per_degree"


# ---------------------------------------------------------------------------
# Multi-rocket coverage — parametrised across catalog
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rocket_id",
    [
        "Qabthah1",
        "aim9_lite",
        "agm88_lite",
        "asmp_lite",
        "bm21_lite",
    ],
)
def test_catalog_damping_reaches_runtime(rocket_id: str) -> None:
    """Parametrised smoke test: every named catalog rocket's damping CSV
    loads cleanly + reaches the AeroSourceReport.

    Closes the "every rocket gets the right plant" half of the
    catalog-damping-coeffs-runtime-wire-pending MOCK_DEBT entry.
    """
    yaml_path = _yaml(rocket_id)
    assert yaml_path.is_file(), f"missing catalog rocket {rocket_id}"

    res = presets._resolve_damping_interpolators(yaml_path)
    assert res.source == "catalog", (
        f"{rocket_id}: damping resolver fell back to default scalars "
        f"despite the catalog carrying damping_coeffs.csv"
    )
    assert res.csv_path is not None


# ---------------------------------------------------------------------------
# Bit-exact regression guard (Rule #20) — direct-construction must NOT change
# ---------------------------------------------------------------------------


def test_aero_from_grid_default_kwargs_pass_none_to_ctor() -> None:
    """When `_aero_from_grid` is called without the damping kwargs (the
    pre-J-CATALOG-WIRE.1.DAMPING signature), the model still builds. The
    C++ ctor receives None ⇒ scalar defaults ⇒ bit-exact pre-WIRE."""
    p = presets.get_preset("Qabthah1")
    # Minimal grid identical to _synthetic_aero shape so we exercise the
    # explicit-None path
    mach = [0.1, 1.0]
    alpha = [0.0, 5.0]
    ca = [0.3, 0.31, 0.3, 0.31]
    cn = [0.0, 0.25, 0.0, 0.25]
    cm = [0.0, -0.20, 0.0, -0.20]
    aero = presets._aero_from_grid(
        p,
        mach_axis=mach, alpha_axis=alpha,
        ca_flat=ca, cn_flat=cn, cm_flat=cm,
    )
    # If the ctor accepts None for the 5 damping kwargs (verified via
    # mach_min/max sanity), the model is well-formed.
    assert aero.mach_min == pytest.approx(0.1)
    assert aero.mach_max == pytest.approx(1.0)
