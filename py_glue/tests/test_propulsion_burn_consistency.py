"""Propellant-consistency burn clip — Python ↔ TS parity (J-GAP25, Rule #14).

Locks the shared clip in ``_propulsion_consistency.realized_solid_burn_time_s``
against the TypeScript mirror in ``web/src/lib/realizedSolidBurnTime.ts``.

Loaded via ``importlib`` so the pure-math tests do not require a matching
``jihad_py`` native ABI (Rule #29 essential tests).

@req SR-UX-PROPULSION-CLIP-001
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PC_PATH = _REPO_ROOT / "py_glue" / "m13_py" / "server" / "_propulsion_consistency.py"
_TS_CLIP_PATH = _REPO_ROOT / "web" / "src" / "lib" / "realizedSolidBurnTime.ts"


def _load_propulsion_consistency():
    spec = importlib.util.spec_from_file_location(
        "propulsion_consistency_test_shim", _PC_PATH
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


pc = _load_propulsion_consistency()
G0_MS2 = pc.G0_MS2
_OVERSHOOT_TOLERANCE = pc._OVERSHOOT_TOLERANCE
realized_solid_burn_time_s = pc.realized_solid_burn_time_s


def _ts_realized_vectors() -> list[tuple[float, float, float, float, float]]:
    """Reference vectors exercised by ``realizedSolidBurnTime.spec.ts``."""
    return [
        (4500.0, 240.0, 5.5, 10.7, 5.5),
        (5000.0, 248.0, 39.0, 1.63, 1.63 / (5000.0 / (248.0 * G0_MS2))),
        (10_000.0, 250.0, 30.0, 118.3, 118.3 / (10_000.0 / (250.0 * G0_MS2))),
        (20_000.0, 250.0, 30.0, 200.0, 200.0 / (20_000.0 / (250.0 * G0_MS2))),
    ]


@pytest.mark.parametrize(
    "thrust, isp, requested, prop, expected",
    _ts_realized_vectors(),
)
def test_realized_solid_burn_matches_ts_reference_vectors(
    thrust: float,
    isp: float,
    requested: float,
    prop: float,
    expected: float,
) -> None:
    got = realized_solid_burn_time_s(thrust, isp, requested, prop)
    assert got == pytest.approx(expected, rel=0, abs=1e-9)


def test_no_clip_when_overshoot_within_tolerance_band() -> None:
    thrust = 10_000.0
    isp = 250.0
    requested = 30.0
    mdot = thrust / (isp * G0_MS2)
    consumed = mdot * requested
    prop = consumed / _OVERSHOOT_TOLERANCE
    assert realized_solid_burn_time_s(thrust, isp, requested, prop) == pytest.approx(
        requested, rel=0, abs=1e-12
    )


def test_gap25_regression_preview_burn_below_requested() -> None:
    """Composer physics-limited burn must be < operator-requested 30 s."""
    clipped = realized_solid_burn_time_s(10_000.0, 250.0, 30.0, 118.3)
    assert clipped == pytest.approx(29.0, abs=0.15)
    assert clipped < 30.0


def test_ts_helper_file_exports_tolerance_constant() -> None:
    """Guard the 1.01 tolerance constant in the TS mirror (Rule #59)."""
    text = _TS_CLIP_PATH.read_text(encoding="utf-8")
    assert "PROPULSION_BURN_OVERSHOOT_TOLERANCE = 1.01" in text
    assert "9.80665" in text
