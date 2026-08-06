"""J-AERO-TABLE-AUTHORING — authored secondary aero table wire tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from m13_py.server import presets
from m13_py.server.schemas import AeroTableOverrideSpec, RunRequest


def _damping_override() -> AeroTableOverrideSpec:
    return AeroTableOverrideSpec(
        kind="damping_coeffs",
        header=["Mach", "alpha_deg", "Cmq", "Cnq", "Clp"],
        rows=[
            [0.5, 0.0, -8.0, 0.08, -0.25],
            [0.5, 10.0, -7.4, 0.09, -0.24],
            [1.5, 0.0, -10.0, 0.10, -0.30],
            [1.5, 10.0, -9.2, 0.11, -0.28],
        ],
        source_filename="damping_coeffs.authored.csv",
    )


def test_run_request_accepts_authored_aero_table_override() -> None:
    req = RunRequest(aero_table_overrides=[_damping_override()])

    assert req.aero_table_overrides is not None
    assert req.aero_table_overrides[0].to_csv_text().startswith(
        "Mach,alpha_deg,Cmq,Cnq,Clp\n"
    )


def test_run_request_rejects_duplicate_aero_table_kinds() -> None:
    with pytest.raises(ValidationError, match="duplicate kind"):
        RunRequest(
            aero_table_overrides=[
                _damping_override(),
                _damping_override(),
            ]
        )


def test_make_aero_consumes_damping_table_override() -> None:
    preset = presets.get_preset("Qabthah1")
    override = _damping_override()

    _model, report = presets._make_aero(
        preset,
        catalog_yaml_path=None,
        aero_table_overrides={
            "damping_coeffs": presets._AeroCsvTextOverride(
                text=override.to_csv_text(),
                filename=override.source_filename or "damping_coeffs.csv",
            )
        },
    )

    assert report.source == "synthetic"
    assert report.damping_source == "override"
    assert report.damping_csv_path == "damping_coeffs.authored.csv"
    assert report.damping_extended is False
