# SPDX-License-Identifier: Apache-2.0
"""F-6 Barrowman cross-axis parity anchor — Python pybind axis.

One of FOUR axes that all consume the same frozen baseline fixture
(`core_cpp/tests/baselines/static_margin_barrowman/qabthah1.spec.json`
+ `qabthah1.expected.json`):

  1. C++ host       — core_cpp/tests/baselines/static_margin_barrowman/
                      test_baseline_qabthah1_static_margin.cpp
  2. Python pybind  — THIS file
  3. WASM via node  — web/src/lib/wasm/__tests__/staticMarginBaseline.spec.ts
  4. UI composer    — web/src/composers/__tests__/draftToDesignSpec.baseline.spec.ts

All four axes:
  • Load the SAME `design_spec` block from qabthah1.spec.json.
  • Call `compute_static_margin(spec, frac, mach)` across the four sample
    points in qabthah1.expected.json::samples.
  • Assert per-field agreement within the per-field ULP budget in
    `tolerance_ulp`.

Today's expectation: the Python pybind axis matches the C++ host axis
bit-for-bit (they share the same compiled `jihad_core` library), so
every field passes with ULP=0. Freezing the expectation guards against
a future refactor of the pybind binding that silently drops a field
or returns the wrong propellant fraction.

@req F-6 (J-F6.STATIC-MARGIN-BARROWMAN-PARITY)
@req Rule #19 (Industry-Benchmark Anchoring)
@req Rule #43 (Cross-language parity universal)
@req Rule #59 (Test-the-tester) — 6 mandatory cases (4 sample rows +
              Mach-invariance regression + spec-loader robustness)
"""
from __future__ import annotations

import json
import math
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASELINE_DIR = ROOT / "core_cpp" / "tests" / "baselines" / "static_margin_barrowman"
SPEC_PATH = BASELINE_DIR / "qabthah1.spec.json"
EXPECTED_PATH = BASELINE_DIR / "qabthah1.expected.json"

# Make m13_py importable without requiring the user to set PYTHONPATH.
sys.path.insert(0, str(ROOT / "py_glue"))

try:
    import m13_py as mp  # noqa: E402
    if mp.design is None:
        raise ImportError("m13_py.design is None — pybind C++ build is missing")
except ImportError as exc:  # pragma: no cover — optional in pure-doc CI
    pytest.skip(
        f"jihad_py.design not available ({exc}). Build with "
        "`cd core_cpp && cmake -DJIHAD_BUILD_PYBIND=ON .. && cmake --build .`",
        allow_module_level=True,
    )


# ─────────────────────────── ULP utilities ───────────────────────────


def _bits(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", float(x)))[0]


def ulp_distance(a: float, b: float) -> int:
    """IEEE-754 ULP distance — matches the C++ + JS parity helpers.

    NaN-tolerant: NaN vs NaN returns 0. Inf must match exactly.
    """
    if math.isnan(a) and math.isnan(b):
        return 0
    if math.isinf(a) or math.isinf(b):
        if a != b:
            raise AssertionError(f"inf mismatch: a={a!r} b={b!r}")
        return 0
    if a == b:
        return 0
    return abs(_bits(a) - _bits(b))


def assert_close_ulp(actual: float, expected: float, budget: int, label: str) -> None:
    ulp = ulp_distance(actual, expected)
    assert ulp <= budget, (
        f"{label}: ULP={ulp} > {budget}\n"
        f"  actual   = {actual!r}\n"
        f"  expected = {expected!r}\n"
        f"  delta    = {actual - expected}"
    )


# ─────────────────────────── Spec loader ───────────────────────────


_NOSE_SHAPE_MAP = {
    "Ogive": "Ogive",
    "Conical": "Conical",
    "Parabolic": "Parabolic",
    "VonKarman": "VonKarman",
}


def _build_spec(spec_block: dict) -> object:
    """Translate the JSON `design_spec` block into an m13_py.design.DesignSpec.

    Field-by-field rather than dict-unpacking so a future schema change
    surfaces with a precise KeyError naming the missing field.
    """
    d = mp.design
    spec = d.DesignSpec()

    body = spec_block["body"]
    spec.body.length_m = body["length_m"]
    spec.body.diameter_m = body["diameter_m"]

    nose = spec_block["nose"]
    shape_name = _NOSE_SHAPE_MAP[nose["shape"]]
    spec.nose.shape = getattr(d.NoseShape, shape_name)
    spec.nose.length_m = nose["length_m"]
    spec.nose.base_diameter_m = nose["base_diameter_m"]

    tail = spec_block["fins_tail"]
    spec.fins_tail.count = tail["count"]
    spec.fins_tail.root_chord_m = tail["root_chord_m"]
    spec.fins_tail.tip_chord_m = tail["tip_chord_m"]
    spec.fins_tail.semi_span_m = tail["semi_span_m"]
    spec.fins_tail.sweep_length_m = tail["sweep_length_m"]
    spec.fins_tail.position_from_nose_m = tail["position_from_nose_m"]

    spec.has_canard = spec_block["has_canard"]
    canard = spec_block["fins_canard"]
    spec.fins_canard.count = canard["count"]
    spec.fins_canard.root_chord_m = canard["root_chord_m"]
    spec.fins_canard.tip_chord_m = canard["tip_chord_m"]
    spec.fins_canard.semi_span_m = canard["semi_span_m"]
    spec.fins_canard.sweep_length_m = canard["sweep_length_m"]
    spec.fins_canard.position_from_nose_m = canard["position_from_nose_m"]

    # has_wing / wing only exist on builds with the wing model; the
    # Qabthah1 baseline sets has_wing=false so we can write
    # unconditionally as long as the attribute exists.
    if hasattr(spec, "has_wing"):
        spec.has_wing = spec_block["has_wing"]

    spec.mass_dry_kg = spec_block["mass_dry_kg"]
    spec.mass_propellant_kg = spec_block["mass_propellant_kg"]
    spec.xcg_dry_m = spec_block["xcg_dry_m"]
    spec.xcg_full_m = spec_block["xcg_full_m"]
    spec.thrust_max_N = spec_block["thrust_max_N"]
    spec.burn_time_s = spec_block["burn_time_s"]
    return spec


@pytest.fixture(scope="module")
def baseline() -> tuple[object, dict]:
    """Module-scoped fixture: load + build the spec exactly once."""
    spec_doc = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    exp_doc = json.loads(EXPECTED_PATH.read_text(encoding="utf-8"))
    spec = _build_spec(spec_doc["design_spec"])
    return spec, exp_doc


# ───────────────────────── Cases (Rule #59) ─────────────────────────


def _try_call(spec, frac: float, mach: float):
    """Call compute_static_margin with the (frac, mach) pair.

    Falls back to the 2-arg signature on a pybind build that predates
    the Rule #72 Mach parameter — emits a pytest skip rather than a
    false-positive PASS.
    """
    try:
        return mp.design.compute_static_margin(spec, frac, mach)
    except TypeError as exc:
        pytest.skip(
            f"pybind compute_static_margin lacks the Mach kwarg: {exc}. "
            "Rebuild the C++ + pybind module after pulling J-R7.RULE72.1."
        )


def test_all_samples_match_frozen_expectation(baseline) -> None:
    """The 4 frozen samples (full × Mach 0.3/0.0 + burnout + mid-burn)."""
    spec, exp_doc = baseline
    tol = exp_doc["tolerance_ulp"]
    for i, sample in enumerate(exp_doc["samples"]):
        frac = sample["propellant_fraction_remaining"]
        mach = sample["mach"]
        ex = sample["expected"]
        r = _try_call(spec, frac, mach)
        prefix = f"Qabthah1 sample[{i}] frac={frac} mach={mach}"
        assert_close_ulp(r.CN_alpha_total_per_rad, ex["cn_alpha_total_per_rad"],
                         tol["cn_alpha_total_per_rad"], f"{prefix} CN_alpha_total_per_rad")
        assert_close_ulp(r.x_cp_m_from_nose, ex["x_cp_m_from_nose"],
                         tol["x_cp_m_from_nose"], f"{prefix} x_cp_m_from_nose")
        assert_close_ulp(r.x_cg_m_from_nose, ex["x_cg_m_from_nose"],
                         tol["x_cg_m_from_nose"], f"{prefix} x_cg_m_from_nose")
        assert_close_ulp(r.static_margin_calibers, ex["static_margin_calibers"],
                         tol["static_margin_calibers"], f"{prefix} static_margin_calibers")
        assert_close_ulp(r.d_ref_m, ex["d_ref_m"],
                         tol["d_ref_m"], f"{prefix} d_ref_m")


def test_pybind_matches_cpp_host_bit_exact_on_x_cp(baseline) -> None:
    """The pybind output for x_cp_m_from_nose must be ULP=0 vs the frozen
    expectation — they share the same compiled C++ source, so any
    nonzero ULP means the pybind binding lost precision (e.g. cast
    through float)."""
    spec, exp_doc = baseline
    first = exp_doc["samples"][0]
    r = _try_call(spec, first["propellant_fraction_remaining"], first["mach"])
    actual = r.x_cp_m_from_nose
    expected = first["expected"]["x_cp_m_from_nose"]
    assert ulp_distance(actual, expected) == 0, (
        f"pybind x_cp_m_from_nose drifted from the frozen expectation. "
        f"actual={actual!r} expected={expected!r} ulp={ulp_distance(actual, expected)}"
    )


def test_mach_invariant_for_fin_only_airframe(baseline) -> None:
    """Rule #72 separation contract: Qabthah1 has_wing=false → CP and
    SM are INVARIANT in Mach. ULP=0 bit-exact across Mach 0.0, 0.3,
    0.7, 2.0. A regression here means the Mach default leaked into the
    nose/fin branches."""
    spec, _ = baseline
    rows = [_try_call(spec, 1.0, mach) for mach in (0.0, 0.3, 0.7, 2.0)]
    ref = rows[0]
    for i, r in enumerate(rows[1:], start=1):
        assert ulp_distance(r.x_cp_m_from_nose, ref.x_cp_m_from_nose) == 0, (
            f"x_cp drifted at Mach index {i} ({r.x_cp_m_from_nose!r}) vs "
            f"Mach=0.0 ({ref.x_cp_m_from_nose!r})"
        )
        assert ulp_distance(r.static_margin_calibers, ref.static_margin_calibers) == 0, (
            f"SM drifted at Mach index {i} ({r.static_margin_calibers!r}) vs "
            f"Mach=0.0 ({ref.static_margin_calibers!r})"
        )


def test_spec_loader_round_trip_against_regenerator() -> None:
    """The pybind spec loader here MUST match
    `tools/regen_static_margin_qabthah1_baseline.py::_spec_to_jsonable`
    so the regenerator's output is consumable by THIS test without a
    hidden translation. Mirror check on the field set."""
    spec_doc = json.loads(SPEC_PATH.read_text(encoding="utf-8"))["design_spec"]
    expected_keys = {
        "body", "nose", "fins_tail", "has_canard", "fins_canard",
        "has_wing", "mass_dry_kg", "mass_propellant_kg",
        "xcg_dry_m", "xcg_full_m", "thrust_max_N", "burn_time_s",
    }
    assert set(spec_doc.keys()) == expected_keys, (
        "qabthah1.spec.json::design_spec field set drifted. "
        f"actual={sorted(spec_doc.keys())} expected={sorted(expected_keys)}"
    )
    # Building the spec twice gives identical results — proves the
    # loader is pure.
    s1 = _build_spec(spec_doc)
    s2 = _build_spec(spec_doc)
    assert s1.body.length_m == s2.body.length_m
    assert s1.fins_tail.root_chord_m == s2.fins_tail.root_chord_m
    assert s1.xcg_full_m == s2.xcg_full_m


def test_baseline_files_exist_and_parse() -> None:
    """Smoke guard — the test suite crashes loudly when a future commit
    accidentally deletes the fixture."""
    assert SPEC_PATH.is_file(), f"Missing baseline file: {SPEC_PATH}"
    assert EXPECTED_PATH.is_file(), f"Missing baseline file: {EXPECTED_PATH}"
    json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    exp = json.loads(EXPECTED_PATH.read_text(encoding="utf-8"))
    assert "samples" in exp, "expected JSON missing `samples` array"
    assert len(exp["samples"]) >= 4, "expected at least 4 sample rows"


def test_qabthah1_x_cp_matches_audit_reported_value() -> None:
    """Explicit regression guard for the F-6 founding audit number.

    The 2026-06-05 audit reported `compute_static_margin(spec, 1.0)
    .x_cp_m_from_nose = 0.8694 m` for Qabthah1. The frozen baseline
    matches this to 4 decimal places (0.8693898... rounded), so this
    test pins the audit's CP claim to the regression net — any future
    change to Barrowman or `_build_design_spec` that drifts the CP
    away from 0.8694 m fails here with a numeric diff naming the
    audit reference.
    """
    spec_doc = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    spec = _build_spec(spec_doc["design_spec"])
    try:
        r = mp.design.compute_static_margin(spec, 1.0, 0.3)
    except TypeError:
        r = mp.design.compute_static_margin(spec, 1.0)
    # The audit reported 0.8694; the actual baseline is 0.8693898...
    # so a 0.5 mm window catches any rounding-class drift.
    assert abs(r.x_cp_m_from_nose - 0.8694) < 5e-4, (
        f"Qabthah1 x_cp drifted from the F-6 audit reference (0.8694 m). "
        f"actual={r.x_cp_m_from_nose!r}"
    )
