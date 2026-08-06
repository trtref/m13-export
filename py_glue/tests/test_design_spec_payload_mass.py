# SPDX-License-Identifier: Apache-2.0
"""Payload mass regression — payload_mass_kg is METADATA ONLY.

Mirror of the C++ regression in
``core_cpp/tests/test_design_tw_ratio.cpp`` and the TS-side regression in
``web/src/composers/__tests__/draftToDesignSpec.spec.ts``.

mass_dry_kg already includes the warhead (catalog convention).
payload_mass_kg is metadata-only and is NOT summed into total mass.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

# Locate the binding (built into py_glue/m13_py).
_M13_PY_DIR = Path(__file__).resolve().parents[1] / "m13_py"
if str(_M13_PY_DIR) not in sys.path:
    sys.path.insert(0, str(_M13_PY_DIR))

try:
    jihad_py = importlib.import_module("jihad_py")
except ImportError as exc:  # pragma: no cover — defensive
    pytest.skip(f"jihad_py binding not built: {exc}", allow_module_level=True)


G0 = 9.80665


def _make_baseline_spec():
    s = jihad_py.design.DesignSpec()
    s.mass_dry_kg = 80.0
    s.mass_propellant_kg = 50.0
    s.thrust_max_N = 1900.0
    s.burn_time_s = 6.0
    # payload_mass_kg default = 0 — pre-J-R7.10.6 bit-exact contract.
    return s


# ---------------------------------------------------------------------------
# 1. Field is exposed by the pybind binding and defaults to 0 (Rule #20).
# ---------------------------------------------------------------------------
def test_payload_mass_kg_field_exposed_and_defaults_zero():
    spec = jihad_py.design.DesignSpec()
    assert hasattr(spec, "payload_mass_kg")
    assert spec.payload_mass_kg == 0.0


def test_payload_mass_kg_field_is_readwrite():
    spec = jihad_py.design.DesignSpec()
    spec.payload_mass_kg = 158.0
    assert spec.payload_mass_kg == 158.0
    spec.payload_mass_kg = 0.0
    assert spec.payload_mass_kg == 0.0


# ---------------------------------------------------------------------------
# 2. T/W estimators do NOT include payload (metadata only, not summed).
# ---------------------------------------------------------------------------
def test_tw_ratio_liftoff_unaffected_by_payload():
    spec = _make_baseline_spec()
    tw_no_payload = jihad_py.design.compute_tw_ratio_liftoff(spec)

    spec.payload_mass_kg = 40.0  # metadata only — should NOT change T/W
    tw_with_payload = jihad_py.design.compute_tw_ratio_liftoff(spec)

    # payload_mass_kg is metadata only; it must NOT affect T/W.
    assert tw_with_payload == pytest.approx(tw_no_payload, abs=1e-12)
    # Exact value: T / ((m_dry + m_prop) · g₀) — payload NOT added.
    expected = spec.thrust_max_N / ((spec.mass_dry_kg
                                     + spec.mass_propellant_kg) * G0)
    assert tw_with_payload == pytest.approx(expected, abs=1e-9)


def test_tw_ratio_burnout_unaffected_by_payload():
    spec = _make_baseline_spec()
    tw_burnout_no_payload = jihad_py.design.compute_tw_ratio_burnout(spec)

    spec.payload_mass_kg = 40.0
    tw_burnout_with_payload = jihad_py.design.compute_tw_ratio_burnout(spec)

    # payload_mass_kg is metadata only; it must NOT affect burnout T/W.
    assert tw_burnout_with_payload == pytest.approx(tw_burnout_no_payload, abs=1e-12)
    expected = spec.thrust_max_N / (spec.mass_dry_kg * G0)
    assert tw_burnout_with_payload == pytest.approx(expected, abs=1e-9)


# ---------------------------------------------------------------------------
# 3. Payload=0 is bit-exact identical to pre-J-R7.10.6 behaviour (Rule #20).
# ---------------------------------------------------------------------------
def test_payload_zero_is_bit_exact_legacy():
    spec = _make_baseline_spec()
    spec.payload_mass_kg = 0.0
    # Pre-J-R7.10.6 formula: T / ((m_dry + m_prop) · g₀)
    legacy_expected = spec.thrust_max_N / (
        (spec.mass_dry_kg + spec.mass_propellant_kg) * G0
    )
    assert jihad_py.design.compute_tw_ratio_liftoff(spec) == pytest.approx(
        legacy_expected, abs=1e-12
    )
    # Burnout legacy: T / (m_dry · g₀)
    legacy_burnout = spec.thrust_max_N / (spec.mass_dry_kg * G0)
    assert jihad_py.design.compute_tw_ratio_burnout(spec) == pytest.approx(
        legacy_burnout, abs=1e-12
    )


# ---------------------------------------------------------------------------
# 4. Qabthah1 real-world F12 closure: ATGM with warhead in mass_dry → T/W ≈ 2.93.
# ---------------------------------------------------------------------------
def test_qabthah1_mass_dry_includes_warhead():
    """The F12 anchor scenario.

    mass_dry = 170 kg (12 kg structure + 158 kg warhead, warhead INCLUDED).
    Propellant = 4 kg. T/W = 5000/(174·g₀) ≈ 2.93 — physics-honest.
    payload_mass_kg = 0 (metadata only, warhead already in dry mass).
    """
    spec = jihad_py.design.DesignSpec()
    spec.mass_dry_kg = 170.0  # structure + warhead
    spec.mass_propellant_kg = 4.0
    spec.payload_mass_kg = 0.0  # metadata only
    spec.thrust_max_N = 5000.0
    spec.burn_time_s = 6.0

    tw_liftoff = jihad_py.design.compute_tw_ratio_liftoff(spec)
    assert tw_liftoff == pytest.approx(2.93, abs=0.05)
    assert tw_liftoff < 5.0
    assert tw_liftoff > 1.0
