#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regenerate the Qabthah1 static-margin Barrowman baseline (F-6).

Reads `web/public/data/rocket_models/Qabthah1/rocket_properties.yaml`,
builds a `DesignSpec` via `tools/compute_rocket_stability.py::
_build_design_spec`, calls `m13_py.design.compute_static_margin` across
the 4 production samples (full_tank, burnout, mid_burn × Mach 0.3/0.0),
and rewrites:

    core_cpp/tests/baselines/static_margin_barrowman/qabthah1.spec.json
    core_cpp/tests/baselines/static_margin_barrowman/qabthah1.expected.json

The 4 axes (C++ host, pybind, WASM, UI composer) consume these two files
verbatim — see qabthah1.meta.yaml for the full contract.

Usage:
    PYTHONPATH=py_glue python3 tools/regen_static_margin_qabthah1_baseline.py --write
    PYTHONPATH=py_glue python3 tools/regen_static_margin_qabthah1_baseline.py --check

`--check` exits 1 if the current files would change (CI gate that
forces a regenerate after a catalog edit).

@req F-6 (J-F6.STATIC-MARGIN-BARROWMAN-PARITY)
@req Rule #19 (Industry-Benchmark Anchoring)
@req Rule #23 (single regenerate path for the 4 axes)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
BASELINE_DIR = ROOT / "core_cpp" / "tests" / "baselines" / "static_margin_barrowman"
SPEC_PATH = BASELINE_DIR / "qabthah1.spec.json"
EXPECTED_PATH = BASELINE_DIR / "qabthah1.expected.json"
ROCKET_YAML = ROOT / "web" / "public" / "data" / "rocket_models" / "Qabthah1" / "rocket_properties.yaml"

# The 4 production sample points the baseline freezes. Two propellant
# fractions (full_tank + burnout) AND a mid-burn check, sampled at both
# the Rule #72 default Mach (0.3) and Mach=0.0 so a regression of the
# Rule #72 separation contract surfaces as a per-sample diff.
SAMPLES: list[tuple[float, float]] = [
    (1.0, 0.3),
    (1.0, 0.0),
    (0.0, 0.3),
    (0.5, 0.3),
]

# Per-field ULP tolerance contract — kept here so the 4 test axes
# don't re-invent the budget. Mirrors qabthah1.expected.json::tolerance_ulp.
TOLERANCE_ULP: dict[str, int] = {
    "cn_alpha_total_per_rad": 4,
    "x_cp_m_from_nose": 4,
    "x_cg_m_from_nose": 0,
    "static_margin_calibers": 4,
    "d_ref_m": 0,
}


def _spec_to_jsonable(spec: Any) -> dict[str, Any]:
    """Serialise a m13_py.design.DesignSpec to a flat JSON-safe dict.

    Field names mirror the C++ struct so each backend can rebuild the
    spec directly without a translation table.
    """
    return {
        "body": {
            "length_m": float(spec.body.length_m),
            "diameter_m": float(spec.body.diameter_m),
        },
        "nose": {
            "shape": spec.nose.shape.name,
            "length_m": float(spec.nose.length_m),
            "base_diameter_m": float(spec.nose.base_diameter_m),
        },
        "fins_tail": {
            "count": int(spec.fins_tail.count),
            "root_chord_m": float(spec.fins_tail.root_chord_m),
            "tip_chord_m": float(spec.fins_tail.tip_chord_m),
            "semi_span_m": float(spec.fins_tail.semi_span_m),
            "sweep_length_m": float(spec.fins_tail.sweep_length_m),
            "position_from_nose_m": float(spec.fins_tail.position_from_nose_m),
        },
        "has_canard": bool(spec.has_canard),
        "fins_canard": {
            "count": int(spec.fins_canard.count),
            "root_chord_m": float(spec.fins_canard.root_chord_m),
            "tip_chord_m": float(spec.fins_canard.tip_chord_m),
            "semi_span_m": float(spec.fins_canard.semi_span_m),
            "sweep_length_m": float(spec.fins_canard.sweep_length_m),
            "position_from_nose_m": float(spec.fins_canard.position_from_nose_m),
        },
        "has_wing": bool(getattr(spec, "has_wing", False)),
        "mass_dry_kg": float(spec.mass_dry_kg),
        "mass_propellant_kg": float(spec.mass_propellant_kg),
        "xcg_dry_m": float(spec.xcg_dry_m),
        "xcg_full_m": float(spec.xcg_full_m),
        "thrust_max_N": float(spec.thrust_max_N),
        "burn_time_s": float(spec.burn_time_s),
    }


def _result_to_jsonable(r: Any) -> dict[str, float]:
    return {
        "cn_alpha_total_per_rad": float(r.CN_alpha_total_per_rad),
        "x_cp_m_from_nose": float(r.x_cp_m_from_nose),
        "x_cg_m_from_nose": float(r.x_cg_m_from_nose),
        "static_margin_calibers": float(r.static_margin_calibers),
        "d_ref_m": float(r.d_ref_m),
    }


def regenerate() -> tuple[dict[str, Any], dict[str, Any]]:
    """Build the spec + expected payloads from the live Qabthah1 catalog YAML."""
    # Lazy imports — keep the script importable in pure-doc CI even when
    # the pybind wheel is missing (the regenerator obviously can't RUN
    # without it, but the import-time signature stays clean for the
    # `--check` smoke that should still parse without the wheel).
    sys.path.insert(0, str(ROOT / "tools"))
    sys.path.insert(0, str(ROOT / "py_glue"))
    try:
        import m13_py as mp
    except ImportError as exc:
        raise RuntimeError(
            "regen_static_margin_qabthah1_baseline.py requires the m13_py "
            "pybind module — install via `cd core_cpp && cmake --build "
            ". --target m13_py_native` or run inside the project venv."
        ) from exc
    if mp.design is None:
        raise RuntimeError("m13_py.design is None — pybind C++ build is missing.")

    from compute_rocket_stability import _build_design_spec  # noqa: E402

    rocket_yaml = yaml.safe_load(ROCKET_YAML.read_text(encoding="utf-8"))
    spec, fin_loc = _build_design_spec(rocket_yaml, "Qabthah1")

    spec_payload: dict[str, Any] = {
        "_comment": [
            "Frozen DesignSpec for Qabthah1 — the F-6 founding baseline.",
            "",
            "Auto-generated by tools/regen_static_margin_qabthah1_baseline.py.",
            "DO NOT EDIT BY HAND. Regenerate via",
            "  PYTHONPATH=py_glue python3 tools/regen_static_margin_qabthah1_baseline.py --write",
            "after a Qabthah1 catalog change or an _build_design_spec change.",
            "",
            "This file is the SHARED INPUT for the 4-axis Barrowman parity test:",
            "  • C++ host    : core_cpp/tests/baselines/static_margin_barrowman/",
            "                  test_baseline_qabthah1_static_margin.cpp",
            "  • Python pybind: py_glue/tests/test_static_margin_baseline_qabthah1.py",
            "  • WASM (node)  : web/src/lib/wasm/__tests__/staticMarginBaseline.spec.ts",
            "  • UI composer : web/src/composers/__tests__/draftToDesignSpec.baseline.spec.ts",
            "",
            f"Fin location heuristic resolved: {fin_loc}",
        ],
        "rocket_id": "Qabthah1",
        "catalog_source": "web/public/data/rocket_models/Qabthah1/rocket_properties.yaml",
        "design_spec": _spec_to_jsonable(spec),
    }

    samples: list[dict[str, Any]] = []
    for frac, mach in SAMPLES:
        try:
            r = mp.design.compute_static_margin(spec, frac, mach)
        except TypeError:
            # Older pybind without the Mach kwarg — degrade to default.
            r = mp.design.compute_static_margin(spec, frac)
        samples.append(
            {
                "propellant_fraction_remaining": frac,
                "mach": mach,
                "expected": _result_to_jsonable(r),
            }
        )

    expected_payload: dict[str, Any] = {
        "_comment": [
            "Frozen StaticMarginResult for Qabthah1 — F-6 baseline.",
            "Auto-generated; see qabthah1.spec.json header for the regen path.",
            "Per-axis test asserts the matching sample's `expected` block",
            "with the ULP budget in `tolerance_ulp`.",
            "",
            "Qabthah1 is fin-only (has_wing=false): per Barrowman slender-",
            "body theory the CP + SM are INVARIANT in Mach. Including the",
            "Mach axis in the baseline guards against a regression of the",
            "Rule #72 separation contract — if the Mach default leaks into",
            "the nose/fin branches, the row at Mach=0.0 diverges from the",
            "row at Mach=0.3 and the test surfaces the drift.",
        ],
        "rocket_id": "Qabthah1",
        "tolerance_ulp": TOLERANCE_ULP,
        "samples": samples,
    }

    return spec_payload, expected_payload


def _canonical_json(payload: dict[str, Any]) -> str:
    """Serialise with stable ordering so `--check` is byte-comparable."""
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write the regenerated baseline (default unless --check).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 if the live YAML would produce a different baseline.",
    )
    args = parser.parse_args(argv)

    spec_payload, expected_payload = regenerate()
    spec_text = _canonical_json(spec_payload)
    expected_text = _canonical_json(expected_payload)

    if args.check:
        cur_spec = SPEC_PATH.read_text(encoding="utf-8") if SPEC_PATH.exists() else ""
        cur_exp = EXPECTED_PATH.read_text(encoding="utf-8") if EXPECTED_PATH.exists() else ""
        if cur_spec == spec_text and cur_exp == expected_text:
            print("OK: static_margin_barrowman/qabthah1 baseline is fresh.")
            return 0
        print(
            "DRIFT: Qabthah1 static-margin baseline is out of date.\n"
            f"  spec:     {'unchanged' if cur_spec == spec_text else 'CHANGED'}\n"
            f"  expected: {'unchanged' if cur_exp == expected_text else 'CHANGED'}\n"
            "Regenerate with:\n"
            "  PYTHONPATH=py_glue python3 tools/regen_static_margin_qabthah1_baseline.py --write"
        )
        return 1

    SPEC_PATH.write_text(spec_text, encoding="utf-8")
    EXPECTED_PATH.write_text(expected_text, encoding="utf-8")
    print(f"OK: wrote {SPEC_PATH.relative_to(ROOT)}")
    print(f"OK: wrote {EXPECTED_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
