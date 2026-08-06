"""Test trim L/D derivation via pybind binding (J-F-G.1 founding).

Bit-exact parity with the C++ implementation (shared library —
pybind11 + C++ are the SAME compiled .so, so any drift here would
indicate a pybind binding bug, not an algorithm bug). The 4-axis
parity test (Rule #43) is in:

  Axis 1 (C++ host):   core_cpp/tests/test_design_trim_ld.cpp
  Axis 2 (pybind):     this file
  Axis 3 (WASM):       py_glue/tests/test_wasm_parity.py (TrimLd block)
  Axis 4 (UI):         web/src/composers/__tests__/familyDesignProfile.spec.ts

Founding instance: F-G closure 2026-06-05 — the wizard's Range badge
was piping a dynamics-derived V_burnout (real) into a family-constant
L/D = 0.8 (hardcoded). The L/D did not respond to fin/wing/body
geometry edits — partial Rule #37 violation. This derivation closes
the loop.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py # noqa: E402

design = m13_py.design


def _qabthah1_class_spec():
 """Mirror of the C++ test's `qabthah1_class_spec()` builder."""
 spec = design.DesignSpec()
 spec.mass_dry_kg = 11.11
 spec.mass_propellant_kg = 1.63
 spec.payload_mass_kg = 0.0
 spec.thrust_max_N = 820.0
 spec.burn_time_s = 4.77
 spec.body.length_m = 0.8205
 spec.body.diameter_m = 0.13
 spec.nose.shape = design.Ogive
 spec.nose.length_m = 0.27
 spec.fins_tail.count = 4
 spec.fins_tail.root_chord_m = 0.10
 spec.fins_tail.tip_chord_m = 0.06
 spec.fins_tail.semi_span_m = 0.07
 spec.fins_tail.sweep_length_m = 0.02
 spec.fins_tail.position_from_nose_m = 0.95
 spec.has_wing = False
 spec.has_canard = False
 return spec


def _cruise_winged_spec():
 spec = _qabthah1_class_spec()
 spec.mass_dry_kg = 900.0
 spec.mass_propellant_kg = 100.0
 spec.body.length_m = 5.0
 spec.body.diameter_m = 0.52
 spec.nose.length_m = 0.6
 spec.thrust_max_N = 25_000.0
 spec.burn_time_s = 60.0
 spec.has_wing = True
 spec.wing.count = 2
 spec.wing.root_chord_m = 0.45
 spec.wing.tip_chord_m = 0.25
 spec.wing.span_m = 2.6
 spec.wing.sweep_deg = 25.0
 spec.wing.position_from_nose_m = 2.5
 return spec


# --------------------------------------------------------------------- adv ---


def test_pybind_zero_diameter_returns_zero():
 spec = _qabthah1_class_spec()
 spec.body.diameter_m = 0.0
 assert design.derive_trim_ld(spec, 0.7, 0.0) == 0.0


def test_pybind_zero_mach_returns_zero():
 spec = _qabthah1_class_spec()
 assert design.derive_trim_ld(spec, 0.0, 0.0) == 0.0


def test_pybind_nan_mach_returns_zero():
 spec = _qabthah1_class_spec()
 assert design.derive_trim_ld(spec, math.nan, 0.0) == 0.0


# ----------------------------------------------------------------- baseline --


def test_pybind_qabthah1_class_in_atgm_range():
 """Fleeman class median 0.8 — helper produces 0.4-1.0 envelope."""
 spec = _qabthah1_class_spec()
 ld = design.derive_trim_ld(spec, 0.7, 0.0)
 assert 0.4 <= ld <= 1.0, f"L/D = {ld:.3f} outside [0.4, 1.0] ATGM range"


def test_pybind_cruise_winged_class_in_sea_level_range():
 spec = _cruise_winged_spec()
 ld = design.derive_trim_ld(spec, 0.7, 0.0)
 assert 2.0 <= ld <= 12.0, f"L/D = {ld:.3f} outside [2.0, 12.0]"


# -------------------------------------------------------------- coupling ----


def test_pybind_adding_wings_increases_ld():
 fin_only = _qabthah1_class_spec()
 with_wings = _qabthah1_class_spec()
 with_wings.has_wing = True
 with_wings.wing.count = 2
 with_wings.wing.root_chord_m = 0.20
 with_wings.wing.tip_chord_m = 0.10
 with_wings.wing.span_m = 0.50
 with_wings.wing.sweep_deg = 15.0
 with_wings.wing.position_from_nose_m = 0.40

 ld_fin = design.derive_trim_ld(fin_only, 0.7, 0.0)
 ld_winged = design.derive_trim_ld(with_wings, 0.7, 0.0)
 assert ld_winged > ld_fin, (
 f"Adding wings MUST increase L/D (founding regression: pre-J-F-G "
 f"family constant ignored geometry). fin={ld_fin:.3f}, wing={ld_winged:.3f}"
 )


def test_pybind_wider_fin_span_increases_ld():
 small = _qabthah1_class_spec()
 big = _qabthah1_class_spec()
 big.fins_tail.semi_span_m = 0.14 # 2× span, same chord ⇒ higher AR

 ld_small = design.derive_trim_ld(small, 0.7, 0.0)
 ld_big = design.derive_trim_ld(big, 0.7, 0.0)
 assert ld_big > ld_small, (
 f"Wider fin span MUST raise L/D via induced-drag k ∝ 1/AR. "
 f"small={ld_small:.4f}, big={ld_big:.4f}"
 )


def test_pybind_longer_body_increases_ld():
 stubby = _qabthah1_class_spec()
 slender = _qabthah1_class_spec()
 slender.body.length_m = 2.5

 ld_stubby = design.derive_trim_ld(stubby, 0.7, 0.0)
 ld_slender = design.derive_trim_ld(slender, 0.7, 0.0)
 assert ld_slender > ld_stubby, (
 f"Higher fineness MUST lower Cd_zero ⇒ raise L/D. "
 f"stubby={ld_stubby:.3f}, slender={ld_slender:.3f}"
 )


# --------------------------------------------------------------- determ ----


def test_pybind_deterministic():
 spec = _qabthah1_class_spec()
 ld1 = design.derive_trim_ld(spec, 0.7, 0.0)
 ld2 = design.derive_trim_ld(spec, 0.7, 0.0)
 ld3 = design.derive_trim_ld(spec, 0.7, 0.0)
 assert ld1 == ld2 == ld3
