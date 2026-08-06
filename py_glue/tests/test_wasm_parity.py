#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""WASM <-> pybind11 bit-parity tests for the design-time layer.  # @req SR-UX-040, SR-PER-005

Both sides share the SAME C++ source (compiled by emscripten and gcc),
so for purely arithmetic functions we expect bit-exact equality.
Functions using std::sqrt may differ by <= 4 ULP between glibc-libm and
emscripten-libm -- this matches the SR-UX-038 tolerance.
"""
from __future__ import annotations

import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WASM_DIR = ROOT / "core_cpp" / "build-wasm"
# J-AUDIT-GREEN (2026-07-04): the driver is CHECKED IN at core_cpp/src/wasm/
# (it was previously expected in the git-ignored build dir and therefore
# never existed — the whole module skipped everywhere, silently voiding the
# WASM leg of the 4-axis parity claim). Only the WASM artefact itself still
# gates the run.
DRIVER = ROOT / "core_cpp" / "src" / "wasm" / "parity_driver.mjs"

sys.path.insert(0, str(ROOT / "py_glue" / "m13_py"))


def _find_node():
    candidates = [
        Path.home() / "emsdk" / "node" / "22.16.0_64bit" / "bin" / "node",
        Path("/usr/bin/node"),
        Path("/usr/local/bin/node"),
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return shutil.which("node")


NODE = _find_node()

if not (WASM_DIR / "jihad_core.wasm").exists():
    pytest.skip("WASM not built", allow_module_level=True)
if NODE is None:
    pytest.skip("node not found", allow_module_level=True)
if not DRIVER.exists():
    # Checked-in source (core_cpp/src/wasm/parity_driver.mjs) — absence is a
    # repo-integrity failure, but keep the skip so a sparse checkout degrades
    # visibly in the report rather than erroring at collection.
    pytest.skip(f"WASM parity driver missing at {DRIVER}", allow_module_level=True)

try:
    import jihad_py as jp
    _ = jp.design
except (ImportError, AttributeError) as e:
    pytest.skip(f"jihad_py.design not available ({e})", allow_module_level=True)

d = jp.design


def bits_of(x):
    return struct.unpack("<Q", struct.pack("<d", float(x)))[0]


def ulp_distance(a, b):
    return abs(bits_of(a) - bits_of(b))


def assert_close_ulp(actual, expected, max_ulp=4, label=""):
    import math
    if math.isnan(actual) and math.isnan(expected):
        return
    if math.isinf(actual) or math.isinf(expected):
        assert actual == expected, f"{label}: inf mismatch a={actual} e={expected}"
        return
    ulp = ulp_distance(actual, expected)
    assert ulp <= max_ulp, (
        f"{label}: ULP={ulp} > {max_ulp}\n  py = {expected!r}\n  js = {actual!r}"
    )


def _fin_to_json(f):
    return {
        "count": f.count,
        "root_chord_m": f.root_chord_m,
        "tip_chord_m": f.tip_chord_m,
        "semi_span_m": f.semi_span_m,
        "sweep_length_m": f.sweep_length_m,
        "position_from_nose_m": f.position_from_nose_m,
    }


def spec_to_json(spec):
    return {
        "nose": {
            "shape": spec.nose.shape.name,
            "length_m": spec.nose.length_m,
            "base_diameter_m": spec.nose.base_diameter_m,
        },
        "body": {
            "length_m": spec.body.length_m,
            "diameter_m": spec.body.diameter_m,
        },
        "fins_tail": _fin_to_json(spec.fins_tail),
        "has_canard": spec.has_canard,
        "fins_canard": _fin_to_json(spec.fins_canard),
        "mass_dry_kg": spec.mass_dry_kg,
        "mass_propellant_kg": spec.mass_propellant_kg,
        "xcg_dry_m": spec.xcg_dry_m,
        "xcg_full_m": spec.xcg_full_m,
        "thrust_max_N": spec.thrust_max_N,
        "burn_time_s": spec.burn_time_s,
    }


def run_wasm(cases):
    """Spawn Node + parity_driver.mjs, return list of {id, value} dicts."""
    payload = json.dumps(cases)
    result = subprocess.run(
        [NODE, str(DRIVER)],
        input=payload, capture_output=True, text=True, timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"WASM driver failed:\n{result.stderr}")
    return json.loads(result.stdout)


def make_baseline_spec():
    s = d.DesignSpec()
    s.nose.shape = d.NoseShape.Ogive
    s.nose.length_m = 0.30
    s.nose.base_diameter_m = 0.155
    s.body.length_m = 1.70
    s.body.diameter_m = 0.155
    s.fins_tail.count = 4
    s.fins_tail.root_chord_m = 0.20
    s.fins_tail.tip_chord_m = 0.10
    s.fins_tail.semi_span_m = 0.12
    s.fins_tail.sweep_length_m = 0.05
    s.fins_tail.position_from_nose_m = 1.78
    s.has_canard = False
    s.mass_dry_kg = 80.0
    s.mass_propellant_kg = 50.0
    s.xcg_dry_m = 1.10
    s.xcg_full_m = 1.30
    s.thrust_max_N = 1900.0
    s.burn_time_s = 6.0
    return s


def make_spec_battery():
    """Set of geometrically-distinct specs covering the design envelope."""
    specs = []

    # Baseline
    specs.append(("baseline", make_baseline_spec()))

    # Tiny rocket (model rocket scale)
    s = make_baseline_spec()
    s.body.diameter_m = 0.029  # 29 mm
    s.body.length_m = 0.50
    s.nose.length_m = 0.08
    s.nose.base_diameter_m = 0.029
    s.fins_tail.root_chord_m = 0.05
    s.fins_tail.tip_chord_m = 0.02
    s.fins_tail.semi_span_m = 0.025
    s.fins_tail.sweep_length_m = 0.015
    s.fins_tail.position_from_nose_m = 0.50
    s.mass_dry_kg = 0.05
    s.mass_propellant_kg = 0.02
    s.xcg_dry_m = 0.30
    s.xcg_full_m = 0.32
    s.thrust_max_N = 5.0
    s.burn_time_s = 1.5
    specs.append(("model_29mm", s))

    # Big tactical (300 mm)
    s = make_baseline_spec()
    s.body.diameter_m = 0.300
    s.body.length_m = 4.50
    s.nose.length_m = 0.90
    s.nose.base_diameter_m = 0.300
    s.fins_tail.root_chord_m = 0.50
    s.fins_tail.tip_chord_m = 0.20
    s.fins_tail.semi_span_m = 0.30
    s.fins_tail.sweep_length_m = 0.15
    s.fins_tail.position_from_nose_m = 4.80
    s.mass_dry_kg = 800.0
    s.mass_propellant_kg = 600.0
    s.xcg_dry_m = 3.20
    s.xcg_full_m = 3.80
    s.thrust_max_N = 50000.0
    s.burn_time_s = 12.0
    specs.append(("tactical_300mm", s))

    # Conical nose
    s = make_baseline_spec()
    s.nose.shape = d.NoseShape.Conical
    specs.append(("conical_nose", s))

    # Parabolic nose
    s = make_baseline_spec()
    s.nose.shape = d.NoseShape.Parabolic
    specs.append(("parabolic_nose", s))

    # VonKarman nose
    s = make_baseline_spec()
    s.nose.shape = d.NoseShape.VonKarman
    specs.append(("vonkarman_nose", s))

    # 3-fin variant
    s = make_baseline_spec()
    s.fins_tail.count = 3
    specs.append(("three_fins", s))

    # Canard configuration
    s = make_baseline_spec()
    s.has_canard = True
    s.fins_canard = d.FinSetGeom()
    s.fins_canard.count = 4
    s.fins_canard.root_chord_m = 0.10
    s.fins_canard.tip_chord_m = 0.05
    s.fins_canard.semi_span_m = 0.06
    s.fins_canard.sweep_length_m = 0.025
    s.fins_canard.position_from_nose_m = 0.40
    specs.append(("with_canard", s))

    # Highly swept fins
    s = make_baseline_spec()
    s.fins_tail.sweep_length_m = 0.18
    s.fins_tail.tip_chord_m = 0.02
    specs.append(("swept_fins", s))

    # Square-tip fins (no taper)
    s = make_baseline_spec()
    s.fins_tail.tip_chord_m = s.fins_tail.root_chord_m  # rectangular fin
    s.fins_tail.sweep_length_m = 0.0
    specs.append(("rect_fins", s))

    return specs


# -----------------------------------------------------------------------
# The actual parity tests
# -----------------------------------------------------------------------

def test_static_margin_full_tank_parity():
    specs = make_spec_battery()
    cases = [
        {"id": name, "spec": spec_to_json(s),
         "op": "compute_static_margin_calibers_full_tank"}
        for name, s in specs
    ]
    js_results = {r["id"]: r["value"] for r in run_wasm(cases)}

    for name, s in specs:
        py_val = d.compute_static_margin_calibers_full_tank(s)
        js_val = js_results[name]
        assert_close_ulp(js_val, py_val, max_ulp=4, label=f"sm_full[{name}]")


def test_static_margin_dry_parity():
    specs = make_spec_battery()
    cases = [
        {"id": name, "spec": spec_to_json(s),
         "op": "compute_static_margin_calibers_dry"}
        for name, s in specs
    ]
    js_results = {r["id"]: r["value"] for r in run_wasm(cases)}

    for name, s in specs:
        py_val = d.compute_static_margin_calibers_dry(s)
        js_val = js_results[name]
        assert_close_ulp(js_val, py_val, max_ulp=4, label=f"sm_dry[{name}]")


def test_tw_ratio_liftoff_parity():
    """T/W is pure division -- expect BIT-EXACT (ULP=0)."""
    specs = make_spec_battery()
    cases = [
        {"id": name, "spec": spec_to_json(s),
         "op": "compute_tw_ratio_liftoff"}
        for name, s in specs
    ]
    js_results = {r["id"]: r["value"] for r in run_wasm(cases)}

    for name, s in specs:
        py_val = d.compute_tw_ratio_liftoff(s)
        js_val = js_results[name]
        assert_close_ulp(js_val, py_val, max_ulp=0, label=f"tw_liftoff[{name}]")


def test_tw_ratio_burnout_parity():
    specs = make_spec_battery()
    cases = [
        {"id": name, "spec": spec_to_json(s),
         "op": "compute_tw_ratio_burnout"}
        for name, s in specs
    ]
    js_results = {r["id"]: r["value"] for r in run_wasm(cases)}

    for name, s in specs:
        py_val = d.compute_tw_ratio_burnout(s)
        js_val = js_results[name]
        assert_close_ulp(js_val, py_val, max_ulp=0, label=f"tw_burnout[{name}]")


def test_tw_ratio_midburn_parity():
    """Sweep across propellant fractions [0, 0.25, 0.5, 0.75, 1.0]."""
    spec = make_baseline_spec()
    fractions = [0.0, 0.25, 0.5, 0.75, 1.0]
    cases = [
        {"id": f"f={f}", "spec": spec_to_json(spec),
         "op": "compute_tw_ratio", "args": [f]}
        for f in fractions
    ]
    js_results = {r["id"]: r["value"] for r in run_wasm(cases)}

    for f in fractions:
        py_val = d.compute_tw_ratio(spec, f)
        js_val = js_results[f"f={f}"]
        assert_close_ulp(js_val, py_val, max_ulp=0, label=f"tw[f={f}]")


def test_static_margin_struct_parity():
    """All fields of StaticMarginResult struct match between Python and JS."""
    specs = make_spec_battery()
    cases = [
        {"id": name, "spec": spec_to_json(s),
         "op": "compute_static_margin", "args": [1.0]}
        for name, s in specs
    ]
    js_results = {r["id"]: r["value"] for r in run_wasm(cases)}

    for name, s in specs:
        py = d.compute_static_margin(s, 1.0)
        js = js_results[name]
        assert_close_ulp(js["CN_alpha_total_per_rad"], py.CN_alpha_total_per_rad,
                         max_ulp=4, label=f"CN_a[{name}]")
        assert_close_ulp(js["x_cp_m_from_nose"], py.x_cp_m_from_nose,
                         max_ulp=4, label=f"x_cp[{name}]")
        assert_close_ulp(js["x_cg_m_from_nose"], py.x_cg_m_from_nose,
                         max_ulp=0, label=f"x_cg[{name}]")
        assert_close_ulp(js["static_margin_calibers"], py.static_margin_calibers,
                         max_ulp=4, label=f"sm[{name}]")
        assert_close_ulp(js["d_ref_m"], py.d_ref_m,
                         max_ulp=0, label=f"d_ref[{name}]")


# -----------------------------------------------------------------------
# F-6 closure (J-F6.STATIC-MARGIN-BARROWMAN-PARITY, 2026-06-05) — catalog
# rocket baseline axis.
# -----------------------------------------------------------------------
#
# The pre-F-6 battery (`make_spec_battery`) sweeps 10 SYNTHETIC specs but
# does NOT include any catalog rocket. The audit-reported 10 mm CP drift
# between the catalog tool (0.8694 m) and the live wizard UI (0.879 m)
# would not surface here because the audit's instance — Qabthah1 — was
# never in the battery. The test below adds Qabthah1 as a NAMED case:
#
#   • Loads the same `qabthah1.spec.json` fixture that the C++ host axis
#     (`test_baseline_qabthah1_static_margin.cpp`) + the pybind axis
#     (`test_static_margin_baseline_qabthah1.py`) consume.
#   • Builds the DesignSpec via the same field-by-field loader (so a
#     drift surfaces as a precise KeyError, not a silent fallback).
#   • Runs WASM via the existing `run_wasm()` helper and asserts WASM ↔
#     pybind ULP ≤ 4 on every field of StaticMarginResult.
#   • Anchors the WASM x_cp against the audit's reported number (0.8694)
#     within a 0.5 mm window — the third leg of the F-6 4-axis parity:
#     baseline ↔ pybind ↔ WASM. The C++ host axis closes the loop.
#
# Chain of evidence:
#   baseline.expected (frozen)   ──(pybind test, ULP=0)──┐
#                                                        ├── WASM also matches
#   pybind result    ──(this test, WASM↔py ULP≤4)────────┘    via transitivity.
#
# @req F-6 (J-F6.STATIC-MARGIN-BARROWMAN-PARITY)
# @req Rule #19 (Industry-Benchmark Anchoring)


def _qabthah1_baseline_paths():
    base = ROOT / "core_cpp" / "tests" / "baselines" / "static_margin_barrowman"
    return base / "qabthah1.spec.json", base / "qabthah1.expected.json"


def _build_qabthah1_spec_from_baseline():
    """Build the m13_py.design.DesignSpec from the frozen baseline JSON.

    Mirrors `tools/regen_static_margin_qabthah1_baseline.py::
    _spec_to_jsonable` (field set + names). Diverges from
    `make_baseline_spec()` deliberately — this is a CATALOG rocket
    (Qabthah1), not the synthetic battery exemplar.
    """
    spec_path, _ = _qabthah1_baseline_paths()
    payload = json.loads(spec_path.read_text(encoding="utf-8"))
    block = payload["design_spec"]
    s = d.DesignSpec()
    s.nose.shape = getattr(d.NoseShape, block["nose"]["shape"])
    s.nose.length_m = block["nose"]["length_m"]
    s.nose.base_diameter_m = block["nose"]["base_diameter_m"]
    s.body.length_m = block["body"]["length_m"]
    s.body.diameter_m = block["body"]["diameter_m"]
    s.fins_tail.count = block["fins_tail"]["count"]
    s.fins_tail.root_chord_m = block["fins_tail"]["root_chord_m"]
    s.fins_tail.tip_chord_m = block["fins_tail"]["tip_chord_m"]
    s.fins_tail.semi_span_m = block["fins_tail"]["semi_span_m"]
    s.fins_tail.sweep_length_m = block["fins_tail"]["sweep_length_m"]
    s.fins_tail.position_from_nose_m = block["fins_tail"]["position_from_nose_m"]
    s.has_canard = block["has_canard"]
    canard = block["fins_canard"]
    s.fins_canard.count = canard["count"]
    s.fins_canard.root_chord_m = canard["root_chord_m"]
    s.fins_canard.tip_chord_m = canard["tip_chord_m"]
    s.fins_canard.semi_span_m = canard["semi_span_m"]
    s.fins_canard.sweep_length_m = canard["sweep_length_m"]
    s.fins_canard.position_from_nose_m = canard["position_from_nose_m"]
    if hasattr(s, "has_wing"):
        s.has_wing = block["has_wing"]
    s.mass_dry_kg = block["mass_dry_kg"]
    s.mass_propellant_kg = block["mass_propellant_kg"]
    s.xcg_dry_m = block["xcg_dry_m"]
    s.xcg_full_m = block["xcg_full_m"]
    s.thrust_max_N = block["thrust_max_N"]
    s.burn_time_s = block["burn_time_s"]
    return s


def test_qabthah1_baseline_struct_parity_wasm_vs_pybind():
    """The Qabthah1 catalog baseline matches WASM vs pybind, field by field."""
    spec_path, exp_path = _qabthah1_baseline_paths()
    if not spec_path.is_file() or not exp_path.is_file():
        pytest.skip(f"F-6 baseline fixtures missing at {spec_path.parent}")

    spec = _build_qabthah1_spec_from_baseline()
    expected = json.loads(exp_path.read_text(encoding="utf-8"))

    # Run WASM on every (frac, mach) sample the baseline anchors —
    # passing both args explicitly so we exercise the WASM signature
    # the wizard relies on. The pybind side mirrors with the same args.
    cases = [
        {
            "id": f"qabthah1[{i}]",
            "spec": spec_to_json(spec),
            "op": "compute_static_margin",
            "args": [
                sample["propellant_fraction_remaining"],
                sample["mach"],
            ],
        }
        for i, sample in enumerate(expected["samples"])
    ]
    js_results = {r["id"]: r["value"] for r in run_wasm(cases)}

    for i, sample in enumerate(expected["samples"]):
        frac = sample["propellant_fraction_remaining"]
        mach = sample["mach"]
        ex = sample["expected"]
        try:
            py = d.compute_static_margin(spec, frac, mach)
        except TypeError:
            py = d.compute_static_margin(spec, frac)
        js = js_results[f"qabthah1[{i}]"]
        label = f"qabthah1[{i}] frac={frac} mach={mach}"

        # WASM ↔ pybind parity (libm-equivalent ULP budget).
        assert_close_ulp(js["CN_alpha_total_per_rad"], py.CN_alpha_total_per_rad,
                         max_ulp=4, label=f"{label} CN_a (wasm vs py)")
        assert_close_ulp(js["x_cp_m_from_nose"], py.x_cp_m_from_nose,
                         max_ulp=4, label=f"{label} x_cp (wasm vs py)")
        assert_close_ulp(js["x_cg_m_from_nose"], py.x_cg_m_from_nose,
                         max_ulp=0, label=f"{label} x_cg (wasm vs py)")
        assert_close_ulp(js["static_margin_calibers"], py.static_margin_calibers,
                         max_ulp=4, label=f"{label} SM (wasm vs py)")
        assert_close_ulp(js["d_ref_m"], py.d_ref_m,
                         max_ulp=0, label=f"{label} d_ref (wasm vs py)")

        # WASM ↔ frozen baseline parity (the F-6 anchor — locks the
        # expected number into CI). Same ULP budget as the WASM vs
        # pybind check because the baseline IS the pybind result frozen
        # on 2026-06-05.
        assert_close_ulp(js["x_cp_m_from_nose"], ex["x_cp_m_from_nose"],
                         max_ulp=4, label=f"{label} x_cp (wasm vs baseline)")
        assert_close_ulp(js["static_margin_calibers"], ex["static_margin_calibers"],
                         max_ulp=4, label=f"{label} SM (wasm vs baseline)")


def test_qabthah1_wasm_x_cp_matches_audit_reported_value():
    """The WASM x_cp for Qabthah1 must match the F-6 audit reference
    (0.8694 m) within 0.5 mm. Explicit anchor — a future emscripten
    libm upgrade that drifts the CP would surface here with a
    one-line failure naming the audit number."""
    spec = _build_qabthah1_spec_from_baseline()
    cases = [
        {"id": "qabthah1_audit", "spec": spec_to_json(spec),
         "op": "compute_static_margin", "args": [1.0, 0.3]}
    ]
    js = run_wasm(cases)[0]["value"]
    assert abs(js["x_cp_m_from_nose"] - 0.8694) < 5e-4, (
        f"WASM Qabthah1 x_cp drifted from the F-6 audit reference (0.8694 m). "
        f"WASM value = {js['x_cp_m_from_nose']!r}"
    )


# -----------------------------------------------------------------------
# Ballistic estimator parity (Wave 1, N6)
# -----------------------------------------------------------------------

def test_ballistic_estimator_parity():
    """All BallisticResult fields match between Python and WASM (ULP <= 4)."""
    specs = make_spec_battery()
    opt_json = {"dt_s": 0.05, "max_t_s": 120.0, "launch_angle_deg": 90.0, "cd_override": 0.0}
    cases = [
        {"id": name, "spec": spec_to_json(s),
         "op": "estimate_ballistic_3dof", "args": [opt_json]}
        for name, s in specs
    ]
    js_results = {r["id"]: r["value"] for r in run_wasm(cases)}

    opt = d.BallisticOptions()  # defaults

    for name, s in specs:
        py = d.estimate_ballistic_3dof(s, opt)
        js = js_results[name]
        assert_close_ulp(js["apogee_m"], py.apogee_m, max_ulp=4,
                         label=f"apogee[{name}]")
        assert_close_ulp(js["max_q_pa"], py.max_q_pa, max_ulp=4,
                         label=f"max_q[{name}]")
        assert_close_ulp(js["max_g"], py.max_g, max_ulp=4,
                         label=f"max_g[{name}]")
        assert_close_ulp(js["max_mach"], py.max_mach, max_ulp=4,
                         label=f"max_mach[{name}]")
        assert_close_ulp(js["flight_time_s"], py.flight_time_s, max_ulp=4,
                         label=f"t_flight[{name}]")
        assert_close_ulp(js["burnout_alt_m"], py.burnout_alt_m, max_ulp=4,
                         label=f"burnout_alt[{name}]")
        assert_close_ulp(js["burnout_speed_mps"], py.burnout_speed_mps, max_ulp=4,
                         label=f"burnout_v[{name}]")


def test_ballistic_angled_launch_parity():
    """Ballistic parity at 60° launch angle."""
    spec = make_baseline_spec()
    spec.thrust_max_N = 8000.0  # high T/W for meaningful trajectory
    opt_json = {"dt_s": 0.05, "max_t_s": 120.0, "launch_angle_deg": 60.0, "cd_override": 0.0}
    cases = [
        {"id": "angled", "spec": spec_to_json(spec),
         "op": "estimate_ballistic_3dof", "args": [opt_json]}
    ]
    js_results = run_wasm(cases)
    js = js_results[0]["value"]

    opt = d.BallisticOptions()
    opt.launch_angle_deg = 60.0
    py = d.estimate_ballistic_3dof(spec, opt)

    assert_close_ulp(js["apogee_m"], py.apogee_m, max_ulp=4, label="angled_apogee")
    assert_close_ulp(js["max_q_pa"], py.max_q_pa, max_ulp=4, label="angled_max_q")
    assert_close_ulp(js["max_g"], py.max_g, max_ulp=4, label="angled_max_g")


def test_atmo_helpers_parity():
    """atmo_density and speed_of_sound match across altitudes."""
    altitudes = [0.0, 1000.0, 5000.0, 10000.0, 15000.0, 20000.0]
    cases = []
    for h in altitudes:
        cases.append({"id": f"rho_{h}", "spec": None, "op": "atmo_density", "args": [h]})
        cases.append({"id": f"sos_{h}", "spec": None, "op": "speed_of_sound", "args": [h]})
    js_results = {r["id"]: r["value"] for r in run_wasm(cases)}

    for h in altitudes:
        py_rho = d.atmo_density(h)
        js_rho = js_results[f"rho_{h}"]
        assert_close_ulp(js_rho, py_rho, max_ulp=4, label=f"rho[{h}]")

        py_sos = d.speed_of_sound(h)
        js_sos = js_results[f"sos_{h}"]
        assert_close_ulp(js_sos, py_sos, max_ulp=4, label=f"sos[{h}]")


# -----------------------------------------------------------------------
# Valid range parity (Wave 3, N4)
# -----------------------------------------------------------------------

def test_valid_range_parity():
    """valid_range_for_field matches between Python and WASM."""
    spec = make_baseline_spec()
    fields = [
        "body.length_m", "body.diameter_m", "nose.length_m",
        "fins_tail.root_chord_m", "fins_tail.semi_span_m",
        "mass_propellant_kg", "thrust_max_N", "burn_time_s",
    ]
    cases = [
        {"id": f, "spec": spec_to_json(spec), "op": "valid_range_for_field", "args": [f]}
        for f in fields
    ]
    js_results = {r["id"]: r["value"] for r in run_wasm(cases)}

    for f in fields:
        py = d.valid_range_for_field(f, spec)
        js = js_results[f]
        assert_close_ulp(js["min"], py.min, max_ulp=4, label=f"range_min[{f}]")
        assert_close_ulp(js["max"], py.max, max_ulp=4, label=f"range_max[{f}]")
        assert_close_ulp(js["step"], py.step, max_ulp=4, label=f"range_step[{f}]")


# -----------------------------------------------------------------------
# Cross-stage coupling parity (Wave 4, N7)
# -----------------------------------------------------------------------

def test_coupling_parity():
    """check_couplings matches between Python and WASM."""
    spec = make_baseline_spec()
    # Scenario: terminal guidance ON but no target → should fire R05
    mission = {"launch_angle_deg": 90.0, "has_target": False,
               "target_moving": False, "target_range_m": 0.0}
    gnc = {"has_guidance_terminal": True, "uses_canards": False,
           "control_bandwidth_hz": 3.0, "pn_gain": 3.0}

    cases = [
        {"id": "coupling_test", "spec": spec_to_json(spec),
         "op": "check_couplings", "args": [mission, gnc]}
    ]
    js_results = {r["id"]: r["value"] for r in run_wasm(cases)}
    js_violations = js_results["coupling_test"]

    # Python side
    py_mission = d.MissionSummary()
    py_mission.launch_angle_deg = 90.0
    py_mission.has_target = False
    py_mission.target_moving = False
    py_mission.target_range_m = 0.0
    py_gnc = d.GncSummary()
    py_gnc.has_guidance_terminal = True
    py_gnc.uses_canards = False
    py_gnc.control_bandwidth_hz = 3.0
    py_gnc.pn_gain = 3.0
    py_violations = d.check_couplings(spec, py_mission, py_gnc)

    # Same number of violations
    assert len(js_violations) == len(py_violations), \
        f"Violation count mismatch: JS={len(js_violations)} PY={len(py_violations)}"

    # Same rule_ids in same order
    js_ids = [v["rule_id"] for v in js_violations]
    py_ids = [v.rule_id for v in py_violations]
    assert js_ids == py_ids, f"Rule IDs mismatch: JS={js_ids} PY={py_ids}"

    # Check numeric fields
    for jv, pv in zip(js_violations, py_violations):
        assert_close_ulp(jv["actual"], pv.actual, max_ulp=4,
                         label=f"actual[{jv['rule_id']}]")
        assert_close_ulp(jv["required"], pv.required, max_ulp=4,
                         label=f"required[{jv['rule_id']}]")
