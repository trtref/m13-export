#!/usr/bin/env python3
"""J-R3.10.4 — AIAA G-077 V&V Evidence Catalog populator.

Harvests existing JIHAD artifacts and emits a single canonical YAML at
``docs/system/standards/aiaa_g077_vv_evidence.yaml`` that answers the
four questions in an internal taxonomy adapted from AIAA G-077-1998,
"Guide for the Verification and Validation of Computational Fluid
Dynamics Simulations". G-077 is CFD-scoped; this catalog's broader GNC
use is an adaptation and is not, by itself, a claim of standard compliance:

    1. Code Verification — does the math implementation pass tests?
    2. Solution Verification — does the numerical method converge?
    3. Validation — does the simulation match reality?
    4. Uncertainty Quantification — what is the expected error envelope?

The populator does NOT re-run ``/api/runs`` — it harvests:

  - ``data/golden/fleet_v2/manifest.json``  → SHA-pinned achieved
        trajectories per rocket (Solution-Verification anchor: the run
        is bit-exact reproducible, the SHA proves it).
  - ``web/public/data/rocket_models/<rocket>/rocket_properties.yaml``
        ``validation:`` block → reference CEP from open literature
        (Validation anchor: external truth). This is the SSOT after
        the 2026-05-19 rocket-data SSOT migration (Session 4);
        previously sourced from ``data/fleet/<rocket>.yaml``.
  - ``core_cpp/tests/`` + ``py_glue/tests/`` + ``web/src/**/__tests__/``
        + ``web/e2e/`` → unit + property + e2e test inventory
        (Code-Verification anchor).
  - ``py_glue/tests/test_fleet_cep_parity.py`` synthetic dispersion
        bounds → UQ anchor (loose envelope today; tightens to ±15 %
        when R3.13c lands real-aero + Monte Carlo).

The output YAML is the artifact a DAL-B reviewer reads to sign off
the simulator-as-evidence claim. ``test_vv_evidence_freshness.py``
keeps it from drifting against the source-of-truth files.

@req SR-VV-AIAA-001
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import yaml  # type: ignore[import]

from evidence_provenance import build_input_manifest, git_context, strip_volatile_metadata

ROOT = Path(__file__).resolve().parents[1]
SSOT_ROCKETS_DIR = ROOT / "web" / "public" / "data" / "rocket_models"
GOLDEN_MANIFEST = ROOT / "data" / "golden" / "fleet_v2" / "manifest.json"
EVIDENCE_OUT = ROOT / "docs" / "system" / "standards" / "aiaa_g077_vv_evidence.yaml"
VV_PLAN = ROOT / "docs" / "system" / "VV_PLAN.md"
VV_INVENTORY_BEGIN = "<!-- BEGIN AUTO-GENERATED TEST INVENTORY -->"
VV_INVENTORY_END = "<!-- END AUTO-GENERATED TEST INVENTORY -->"
GENERATOR_PATH = Path(__file__).resolve()
PROVENANCE_INPUTS = (
    GOLDEN_MANIFEST,
    SSOT_ROCKETS_DIR,
    ROOT / "core_cpp" / "tests",
    ROOT / "py_glue" / "tests",
    ROOT / "web" / "src",
    ROOT / "web" / "e2e",
    GENERATOR_PATH,
)

# ---------------------------------------------------------------------------
# Test inventory harvesters
# ---------------------------------------------------------------------------


def _count_files(root: Path, pattern: str, *, exclude_substr: str = "") -> int:
    """Recursive glob count, excluding hidden + build dirs by default."""
    if not root.exists():
        return 0
    files: List[Path] = []
    for path in root.rglob(pattern):
        parts = path.parts
        if any(p in {"build", "node_modules", "__pycache__", ".git"} for p in parts):
            continue
        if exclude_substr and exclude_substr in str(path):
            continue
        if path.is_file():
            files.append(path)
    return len(files)


def _count_gtest_cases(root: Path) -> int:
    """Coarse count of ``TEST(`` and ``TEST_F(`` invocations across .cpp.

    The exact suite/test names are not needed for evidence — the count
    is. We avoid invoking ctest to keep the populator fast and offline.
    """
    if not root.exists():
        return 0
    pattern = re.compile(r"^\s*TEST(?:_F|_P)?\s*\(", re.MULTILINE)
    total = 0
    for path in root.rglob("test_*.cpp"):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        total += len(pattern.findall(text))
    return total


def _count_pytest_cases(root: Path) -> int:
    """Coarse count of ``def test_…`` definitions across py test files."""
    if not root.exists():
        return 0
    pattern = re.compile(r"^\s*def\s+test_\w+", re.MULTILINE)
    total = 0
    for path in root.rglob("test_*.py"):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        total += len(pattern.findall(text))
    return total


def _count_vitest_cases(root: Path) -> int:
    """Count ``it(`` + ``test(`` invocations across vitest spec files."""
    if not root.exists():
        return 0
    pattern = re.compile(r"^\s*(?:it|test)\s*\(", re.MULTILINE)
    total = 0
    for spec in list(root.rglob("*.spec.ts")) + list(root.rglob("*.test.ts")):
        try:
            text = spec.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        total += len(pattern.findall(text))
    return total


def _render_vv_inventory(inventory: Dict[str, int]) -> str:
    """Render the exact inventory block embedded in VV_PLAN.md."""
    rows = (
        ("C++ GoogleTest", inventory["cpp_test_files"], inventory["cpp_test_cases"]),
        ("Python pytest", inventory["py_test_files"], inventory["py_test_cases"]),
        ("Web Vitest", inventory["vitest_spec_files"], inventory["vitest_test_cases"]),
        ("Playwright E2E", inventory["playwright_e2e_files"], "collected at runtime"),
    )
    lines = [
        VV_INVENTORY_BEGIN,
        "| Harness | Files | Statically discovered test cases |",
        "|---|---:|---:|",
    ]
    lines.extend(f"| {name} | {files} | {cases} |" for name, files, cases in rows)
    lines.extend(
        [
            "",
            "Source: `tools/build_vv_evidence.py`; freshness is blocking in CI.",
            VV_INVENTORY_END,
        ]
    )
    return "\n".join(lines)


def _replace_vv_inventory(document: str, block: str) -> str:
    """Replace the generated VV inventory block without touching prose."""
    start = document.find(VV_INVENTORY_BEGIN)
    end = document.find(VV_INVENTORY_END)
    if start < 0 or end < start:
        raise ValueError("VV_PLAN.md is missing generated inventory markers")
    end += len(VV_INVENTORY_END)
    return document[:start] + block + document[end:]


# ---------------------------------------------------------------------------
# Manifest + fleet harvesters
# ---------------------------------------------------------------------------


def _load_manifest() -> Dict[str, Any]:
    if not GOLDEN_MANIFEST.exists():
        raise FileNotFoundError(f"Missing {GOLDEN_MANIFEST.relative_to(ROOT)}")
    with GOLDEN_MANIFEST.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _load_fleet_yaml(rocket_id: str) -> Dict[str, Any]:
    """Load a rocket spec from the SSOT (web/public/data/rocket_models/).

    Post-Session-4 (2026-05-19): the canonical location is
    ``web/public/data/rocket_models/<id>/rocket_properties.yaml``
    (UniversalSpec v2 with ``validation:`` block intact). The legacy
    ``data/fleet/<id>.yaml`` tree was deleted in Session 4 of the
    rocket-data SSOT migration.
    """
    path = SSOT_ROCKETS_DIR / rocket_id / "rocket_properties.yaml"
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _percent(numerator: float, denominator: float) -> float:
    """Drift percentage; safe when ``denominator`` is zero or non-finite."""
    if denominator == 0 or denominator != denominator:  # NaN-safe
        return float("inf")
    return abs(numerator - denominator) / abs(denominator) * 100.0


# ---------------------------------------------------------------------------
# Per-rocket evidence record
# ---------------------------------------------------------------------------


def _build_record(scenario: Dict[str, Any], inventory: Dict[str, int]) -> Dict[str, Any]:
    """One AIAA-G-077 evidence record for one rocket scenario."""
    rocket_id: str = scenario["rocket_id"]
    fleet = _load_fleet_yaml(rocket_id)
    val = fleet.get("validation", {}) or {}
    capabilities = fleet.get("capabilities", {}) or {}

    reference_cep_m = float(val.get("reference_cep_m", scenario["reference_cep_m"]))
    reference_range_km = float(
        val.get("reference_cep_range_km", scenario["reference_range_km"])
    )

    # Solution-verification: the manifest SHA and row count are the
    # convergence anchor. Re-running the same scenario MUST produce a
    # bit-exact CSV with the same SHA — that is the deterministic
    # convergence proof. Tightening to multi-dt Richardson order is
    # tracked under R3.13c (deferred — needs Monte Carlo + real aero).
    solution_verification = {
        "deterministic_sha256": scenario["sha256"],
        "row_count": scenario["row_count"],
        "dt_s": scenario["dt"],
        "history_min_dt_s": scenario["history_min_dt"],
        "duration_s": scenario["duration_s"],
        "final_t_s": scenario["final_t_s"],
        "convergence_method": "deterministic_replay",
        "richardson_order": None,  # ⏳ R3.13c
        "richardson_order_status": "deferred_to_R3.13c",
    }

    # Validation: literature CEP vs achieved range/apogee from the
    # canonical golden run. The "passes" flag is informational today
    # because strict ±15 % CEP requires real aero coefficients (export-
    # controlled per provenance.aero_data_provided in every fleet YAML).
    achieved_apogee_km = scenario["achieved_apogee_m"] / 1000.0
    achieved_range_km = scenario["achieved_range_m"] / 1000.0
    apogee_drift_pct = _percent(
        achieved_apogee_km, scenario.get("reference_apogee_km", 0.0)
    )
    range_drift_pct = _percent(achieved_range_km, scenario["reference_range_km"])
    validation = {
        "reference_cep_m": reference_cep_m,
        "reference_range_km": reference_range_km,
        "reference_source": val.get("reference_source", scenario["reference_source"]),
        "reference_confidence": val.get("reference_confidence", "synthesized"),
        "achieved_apogee_km": round(achieved_apogee_km, 3),
        "achieved_range_km": round(achieved_range_km, 3),
        "reference_apogee_km": float(scenario.get("reference_apogee_km", 0.0)),
        "reference_range_km_manifest": float(scenario["reference_range_km"]),
        "apogee_drift_pct": round(apogee_drift_pct, 2),
        "range_drift_pct": round(range_drift_pct, 2),
        "strict_15pct_envelope_pass": (
            apogee_drift_pct <= 15.0 and range_drift_pct <= 15.0
        ),
        "strict_15pct_status": "deferred_to_R3.13c",
        "strict_15pct_blockers": [
            "export_controlled_aero_coefficients",
            "monte_carlo_target_injection (R4.0)",
        ],
    }

    # Code verification: the inventory totals are repeated under each
    # rocket record (rather than only under the global block) so a
    # reviewer reading any one record sees the full evidence at once.
    code_verification = {
        "cpp_unit_test_files": inventory["cpp_test_files"],
        "cpp_unit_test_cases": inventory["cpp_test_cases"],
        "py_test_files": inventory["py_test_files"],
        "py_test_cases": inventory["py_test_cases"],
        "vitest_spec_files": inventory["vitest_spec_files"],
        "vitest_test_cases": inventory["vitest_test_cases"],
        "playwright_e2e_files": inventory["playwright_e2e_files"],
        "applies_to_this_rocket": [
            "core_cpp/tests/test_simulator.cpp",
            "core_cpp/tests/test_aerodynamics.cpp",
            "core_cpp/tests/test_atmosphere.cpp",
            "py_glue/tests/test_fleet_validate.py",
            "py_glue/tests/test_fleet_cep_parity.py",
            "py_glue/tests/test_fleet_v2_golden_parity.py",
        ],
        "coverage_pct": None,  # ⏳ requires gcov/llvm-cov run; hooked into J-R3.10.6
        "coverage_status": "deferred_to_J-R3.10.6_dashboard",
    }

    # Uncertainty Quantification: the loose synthetic dispersion bound
    # already enforced by test_fleet_cep_parity.py is the today-anchor.
    # Tighten to Monte-Carlo-driven ±15 % under R4.0.
    uq = {
        "synthetic_dispersion_test": "py_glue/tests/test_fleet_cep_parity.py",
        "synthetic_seeds": 10,
        "synthetic_method": "open_loop_ballistic_seed_perturbation",
        "monte_carlo_n": None,  # ⏳ R4.0
        "cep_50_m": None,
        "cep_95_m": None,
        "monte_carlo_status": "deferred_to_R4.0",
    }

    return {
        "id": f"VV-{rocket_id}",
        "rocket_id": rocket_id,
        "scenario_id": scenario["scenario_id"],
        "display_name": scenario["display_name"],
        "family": scenario["family"],
        "capabilities": {
            "guidance": capabilities.get("guidance", []),
            "control": capabilities.get("control", []),
            "navigation": capabilities.get("navigation", []),
            "allocation": capabilities.get("allocation", []),
        },
        "code_verification": code_verification,
        "solution_verification": solution_verification,
        "validation": validation,
        "uncertainty_quantification": uq,
    }


# ---------------------------------------------------------------------------
# Top-level builder
# ---------------------------------------------------------------------------


def _environment_models() -> List[Dict[str, Any]]:
    """J-ENV-MSIS Phase 5G — the atmosphere-empirical-model evidence entry.

    Derived live from the sealed atmosphere-profile manifest
    (``web/public/data/atmosphere_profiles/index.json`` — Rule #37: no
    hand-written stand-in for facts the SSOT already carries). Each profile
    row surfaces its Rule #95 ``physical_validation_level``
    (``climatology_msis`` for NRLMSISE-00 columns, ``standard_isa`` for the
    extended US-Standard reference) so the compliance dashboard can badge
    every artifact that consumed MSIS.
    """
    idx_path = ROOT / "web" / "public" / "data" / "atmosphere_profiles" / "index.json"
    profiles: List[Dict[str, Any]] = []
    if idx_path.exists():
        try:
            profiles = json.loads(idx_path.read_text(encoding="utf-8")).get(
                "profiles", [],
            )
        except (OSError, json.JSONDecodeError):
            profiles = []  # honest absence — the entry reports 0 profiles
    return [
        {
            "id": "atmosphere-empirical-model",
            "group": "Environment Models",
            "title": (
                "Empirical atmosphere — NRLMSISE-00 climatology columns + "
                "extended US Standard 1976 reference"
            ),
            "references": [
                "Picone, J. M., et al. (2002). NRLMSISE-00 empirical model "
                "of the atmosphere. JGR Space Physics 107(A12).",
                "Emmert, J. T., et al. (2021). NRLMSIS 2.0/2.1. Earth and "
                "Space Science 8(3).",
                "US Standard Atmosphere 1976 (NOAA-S/T-76-1562).",
            ],
            "sr_ids": ["SR-ENV-ATM-MSIS-001", "SR-ENV-ATM-MSIS-002"],
            "ci_gate": "tools/regenerate_atmosphere_index.py --check",
            "profile_count": len(profiles),
            "profiles": [
                {
                    "id": str(p.get("id", "")),
                    "model": str(p.get("model", "")),
                    "physical_validation_level": str(
                        p.get("physical_validation_level", ""),
                    ),
                    "sha256": str(p.get("sha256", "")),
                }
                for p in profiles
            ],
        }
    ]


def build_evidence_yaml() -> Dict[str, Any]:
    manifest = _load_manifest()

    inventory = {
        "cpp_test_files": _count_files(ROOT / "core_cpp" / "tests", "test_*.cpp"),
        "cpp_test_cases": _count_gtest_cases(ROOT / "core_cpp" / "tests"),
        "py_test_files": _count_files(ROOT / "py_glue" / "tests", "test_*.py"),
        "py_test_cases": _count_pytest_cases(ROOT / "py_glue" / "tests"),
        "vitest_spec_files": _count_files(ROOT / "web" / "src", "*.spec.ts"),
        "vitest_test_cases": _count_vitest_cases(ROOT / "web" / "src"),
        "playwright_e2e_files": _count_files(ROOT / "web" / "e2e", "*.spec.ts"),
    }

    records = [_build_record(s, inventory) for s in manifest.get("scenarios", [])]

    git = git_context(ROOT, PROVENANCE_INPUTS)
    return {
        "schema": "jihad.standards.aiaa_g077",
        "schema_version": "1.0.0",
        "standard": "AIAA G-077-1998",
        "standard_title": (
            "Guide for the Verification and Validation of Computational "
            "Fluid Dynamics Simulations"
        ),
        "evidence_purpose": (
            "Internal DAL-B verification evidence for the JIHAD GNC "
            "simulator, using a four-part taxonomy adapted from the "
            "CFD-scoped AIAA G-077 guide. This broader application is "
            "methodological guidance, not direct proof of G-077 compliance. "
            "Each record covers one rocket × scenario pair from "
            "web/public/data/rocket_models/."
        ),
        "generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "git_sha": git["git_sha"],
        "dirty_inputs": git["dirty_inputs"],
        "provenance": {"inputs": build_input_manifest(ROOT, PROVENANCE_INPUTS)},
        "fleet_count": len(records),
        "global_inventory": inventory,
        "rule_1_audit_status": "",
        "deferred_strict_parity": {
            "session": "R3.13c",
            "blockers": [
                "export_controlled_aero_coefficients",
                "monte_carlo_target_injection (R4.0)",
            ],
        },
        "deferred_coverage_pct": {
            "session": "J-R3.10.6",
            "rationale": "gcov/llvm-cov + Compliance Dashboard UI",
        },
        # J-ENV-MSIS Phase 5G — environment-model evidence (Rule #95 badges).
        "environment_models": _environment_models(),
        "evidence_records": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--out",
        type=Path,
        default=EVIDENCE_OUT,
        help="Output YAML path (default: %(default)s)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "Compare against the on-disk YAML and exit non-zero if the "
            "harvested evidence drifts; do not write."
        ),
    )
    args = parser.parse_args()

    payload = build_evidence_yaml()
    serialized = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)

    if args.check:
        drift = False
        if not args.out.exists():
            print(f"[VV] missing {args.out}", file=sys.stderr)
            return 1
        existing = args.out.read_text(encoding="utf-8")
        # Strip the volatile fields before comparison: the timestamp
        # and git SHA legitimately change every run; everything else
        # must match.
        if strip_volatile_metadata(serialized) != strip_volatile_metadata(existing):
            print("[VV] evidence drift detected — re-run build_vv_evidence.py", file=sys.stderr)
            drift = True
        expected_inventory = _render_vv_inventory(payload["global_inventory"])
        if not VV_PLAN.exists():
            print(f"[VV] missing {VV_PLAN}", file=sys.stderr)
            drift = True
        else:
            vv_text = VV_PLAN.read_text(encoding="utf-8")
            try:
                refreshed = _replace_vv_inventory(vv_text, expected_inventory)
            except ValueError as exc:
                print(f"[VV] {exc}", file=sys.stderr)
                drift = True
            else:
                if refreshed != vv_text:
                    print(
                        "[VV] VV_PLAN.md inventory drift detected — re-run "
                        "build_vv_evidence.py",
                        file=sys.stderr,
                    )
                    drift = True
        if drift:
            return 1
        print("[VV] evidence is fresh against source-of-truth files")
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(serialized, encoding="utf-8")
    vv_text = VV_PLAN.read_text(encoding="utf-8")
    VV_PLAN.write_text(
        _replace_vv_inventory(
            vv_text,
            _render_vv_inventory(payload["global_inventory"]),
        ),
        encoding="utf-8",
    )
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:12]
    print(f"[VV] wrote {args.out.relative_to(ROOT)}  sha256={digest}  records={payload['fleet_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
