#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_recommended_gnc_parity.py — recommended_gnc catalog gate (J-GNC.2.5).

The J-GNC campaign (historical context: ``PENDING_PLAN.md::J-GNC`` umbrella
row + ``docs/system/GNC_STATUS_MAP.md`` per-rocket status) stores the *proven*
GNC stack for each rocket as a ``recommended_gnc:`` block inside its canonical
``web/public/data/rocket_models/<id>/rocket_properties.yaml`` (mirrored into the
``.json`` sidecar — same derive-cache pattern as the Rule #18 ``stability:``
block, AGENTS.md §6.2).

This gate validates every rocket that HAS such a block (skip-when-absent — a
rocket with no block is a PASS, the block lands incrementally in J-GNC.2.4):

  (a) navigation / control / allocation are valid backend ids per the canonical
      GNC enums (``py_glue/m13_py/server/enums/gnc_generated.py``);
  (b) each non-null guidance.{boost,coast,terminal} is a valid guidance law id;
  (c) status and acceptance.intercept are in {pass, partial, fail};
  (d) engagement.target_ned is a length-3 vector and success_radius_m > 0;
  (e) the YAML block equals the .json sidecar block (Rule #14 cross-format
      parity — the JSON is generated, never hand-edited).

The valid id sets are read from the generated enum module at runtime (Rule #14 /
#24 — single source of truth, no hand-maintained copy), augmented with the three
design-time sentinels the unguided archetypes use (see ``_DESIGN_TIME_*`` below).

Exit status (Rule #13 fail-loud):
  * default / ``--check`` : exit 1 on any violation (CI / blocking mode).
  * ``--report``         : print every violation but always exit 0 (advisory).

Usage::

    python3 tools/check_recommended_gnc_parity.py            # blocking
    python3 tools/check_recommended_gnc_parity.py --check    # blocking (explicit)
    python3 tools/check_recommended_gnc_parity.py --report   # advisory
    python3 tools/check_recommended_gnc_parity.py --base /tmp/sandbox   # tests

@req SR-DSN-GNC-CAMPAIGN-001 — recommended_gnc catalog ↔ enum ↔ JSON parity
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys
from pathlib import Path
from typing import Any, Iterator

import yaml

_PREFIX = "[check_recommended_gnc_parity.py]"

# status / intercept enum — the campaign's honest 3-state grade (Rule #38).
STATUS_ENUM: frozenset[str] = frozenset({"pass", "partial", "fail"})

# Design-time sentinels used by the unguided archetypes in GNC_ARCHETYPES.yaml
# (A7 ballistic artillery, A9 SRBM). These are NOT runtime backend ids in
# gnc_generated.py — they mark "no active GNC" lanes — so the enum sets are
# augmented with them rather than hand-copying the whole vocabulary:
#   * guidance "ballistic"            — A9 coast: ballistic flight, no runtime law
#   * control  "passthrough"          — A7: open-loop, no inner-loop controller
#   * allocation "ballistic-passthrough" — A7: no active effector mixing
_DESIGN_TIME_GUIDANCE: frozenset[str] = frozenset({"ballistic"})
_DESIGN_TIME_CONTROL: frozenset[str] = frozenset({"passthrough"})
_DESIGN_TIME_ALLOCATION: frozenset[str] = frozenset({"ballistic-passthrough"})

# Valid guidance-program transition guards (J-GNC session 6). Mirrors
# schemas._GUIDANCE_GUARD_LITERAL + the TS GuidanceGuard union + core_cpp
# guidance.hpp::GuidanceGuard (Rule #24 closed enum). Range-to-go is a shared
# guidance/seeker primitive and is accepted by the run wire and C++ program.
# Hardcoded here (not imported) so the gate stays runnable as a bare
# `python3 tools/...` with no PYTHONPATH and no heavy schemas import.
_GUIDANCE_GUARDS: frozenset[str] = frozenset({
    "immediate", "time_since_start", "time_since_ignition",
    "altitude_above", "altitude_below", "velocity_above", "velocity_below",
    "burnout", "flight_phase_reached", "range_to_go_below", "manual",
})


# ---------------------------------------------------------------------------
# Repo / enum / rocket discovery
# ---------------------------------------------------------------------------
def repo_root() -> Path:
    """Repository root — the parent of the ``tools/`` directory."""
    return Path(__file__).resolve().parents[1]


def load_valid_ids(root: Path | None = None) -> dict[str, frozenset[str]]:
    """Load the canonical GNC backend id sets from the generated enum module.

    The module is imported by *file path* (not ``import m13_py.server.enums``)
    so the FastAPI app + pybind extension that ``m13_py/server/__init__.py``
    pulls in are never triggered — the gate stays runnable as a bare
    ``python3 tools/...`` with no PYTHONPATH and no compiled build.
    """
    base = root or repo_root()
    enum_path = base / "py_glue" / "m13_py" / "server" / "enums" / "gnc_generated.py"
    if not enum_path.is_file():
        raise FileNotFoundError(f"GNC enum module not found: {enum_path}")
    spec = importlib.util.spec_from_file_location("_gnc_enums_for_gate", enum_path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise ImportError(f"cannot build import spec for {enum_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return {
        "navigation": frozenset(mod.NAVIGATION_BACKENDS),
        "guidance": frozenset(mod.GUIDANCE_BACKENDS) | _DESIGN_TIME_GUIDANCE,
        "control": frozenset(mod.CONTROL_BACKENDS) | _DESIGN_TIME_CONTROL,
        "allocation": frozenset(mod.ALLOCATION_BACKENDS) | _DESIGN_TIME_ALLOCATION,
    }


def rocket_models_dir(base: Path) -> Path:
    return base / "web" / "public" / "data" / "rocket_models"


def iter_rocket_yamls(base: Path) -> Iterator[tuple[str, Path]]:
    """Yield ``(rocket_id, rocket_properties.yaml path)`` for every rocket.

    Sorted for deterministic output (Rule #20). Yields nothing if the SSOT
    tree is absent (e.g. a ``--base`` sandbox with no rockets).
    """
    root = rocket_models_dir(base)
    if not root.is_dir():
        return
    for yaml_path in sorted(root.glob("*/rocket_properties.yaml")):
        yield yaml_path.parent.name, yaml_path


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


def _is_number(value: Any) -> bool:
    """True for a real int/float (bool excluded — ``True`` is not a quantity)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_guidance_tuning(rocket_id: str, block: dict[str, Any]) -> list[str]:
    tuning = block.get("guidance_tuning")
    if tuning is None:
        return []
    if not isinstance(tuning, dict):
        return [
            f"{rocket_id}: guidance_tuning must be a mapping, got "
            f"{type(tuning).__name__}"
        ]

    errors: list[str] = []
    bounds = (
        ("pn_gain", 2.0, 10.0, True),
        ("accel_cmd_max", 0.0, 500.0, True),
        ("los_rate_filter_cutoff_hz", 0.0, 500.0, False),
        ("optimal_pn_n_prime", 2.0, 10.0, False),
    )
    for field, minimum, maximum, minimum_strict in bounds:
        value = tuning.get(field)
        if value is None:
            continue
        if not _is_number(value) or not math.isfinite(float(value)):
            errors.append(
                f"{rocket_id}: guidance_tuning.{field} must be a finite number, "
                f"got {value!r}"
            )
            continue
        lower_ok = value > minimum if minimum_strict else value >= minimum
        if not lower_ok or value > maximum:
            op = ">" if minimum_strict else ">="
            errors.append(
                f"{rocket_id}: guidance_tuning.{field}={value!r} outside "
                f"allowed range ({op} {minimum} and <= {maximum})"
            )
    return errors


def _validate_actuator_model(rocket_id: str, block: dict[str, Any]) -> list[str]:
    model = block.get("actuator_model")
    if model is None:
        return []
    if not isinstance(model, dict):
        return [
            f"{rocket_id}: actuator_model must be a mapping, got "
            f"{type(model).__name__}"
        ]

    errors: list[str] = []
    for field in ("has_tvc", "has_rcs"):
        value = model.get(field)
        if value is not None and not isinstance(value, bool):
            errors.append(
                f"{rocket_id}: actuator_model.{field} must be a boolean, got {value!r}"
            )

    rcs_config = model.get("rcs_config")
    if rcs_config is not None and not isinstance(rcs_config, dict):
        errors.append(
            f"{rocket_id}: actuator_model.rcs_config must be a mapping or null, "
            f"got {type(rcs_config).__name__}"
        )

    fin = model.get("fin_servo_model")
    if fin is None:
        return errors
    if not isinstance(fin, dict):
        return [
            *errors,
            f"{rocket_id}: actuator_model.fin_servo_model must be a mapping, "
            f"got {type(fin).__name__}",
        ]

    bounds = (
        ("tau_servo_s", 0.0, 1.0, True, True),
        ("delta_max_deg", 0.0, 90.0, True, True),
        ("delta_min_deg", -90.0, 0.0, False, False),
        ("rate_max_dps", 0.0, 2000.0, True, True),
    )
    for field, minimum, maximum, minimum_strict, maximum_inclusive in bounds:
        value = fin.get(field)
        if value is None:
            continue
        if not _is_number(value) or not math.isfinite(float(value)):
            errors.append(
                f"{rocket_id}: actuator_model.fin_servo_model.{field} must be "
                f"a finite number, got {value!r}"
            )
            continue
        lower_ok = value > minimum if minimum_strict else value >= minimum
        upper_ok = value <= maximum if maximum_inclusive else value < maximum
        if not lower_ok or not upper_ok:
            lop = ">" if minimum_strict else ">="
            uop = "<=" if maximum_inclusive else "<"
            errors.append(
                f"{rocket_id}: actuator_model.fin_servo_model.{field}={value!r} "
                f"outside allowed range ({lop} {minimum} and {uop} {maximum})"
            )
    return errors


# ---------------------------------------------------------------------------
# (a)-(d) schema + enum validation of one block
# ---------------------------------------------------------------------------
def validate_block(rocket_id: str, block: Any, valid: dict[str, frozenset[str]]) -> list[str]:
    """Validate one ``recommended_gnc`` block against (a)-(d).

    Returns a list of human-readable violation strings (empty == OK).
    """
    errors: list[str] = []
    if not isinstance(block, dict):
        return [f"{rocket_id}: recommended_gnc must be a mapping, got {type(block).__name__}"]

    # (a) navigation / control / allocation backend ids
    for field in ("navigation", "control", "allocation"):
        value = block.get(field)
        if value not in valid[field]:
            errors.append(
                f"{rocket_id}: {field}={value!r} is not a valid {field} backend id "
                f"(allowed: {sorted(valid[field])})"
            )

    # (b) guidance program (J-GNC session 6) — the canonical sequencing path is
    #     an ordered list of {law_id, guard, guard_value} segments (mirrors the
    #     run-wire guidance_program). Each law_id must be a valid guidance law id
    #     and each guard a valid GuidanceGuard. An empty/absent program is a
    #     valid unguided ballistic ascent. A legacy boost/coast/terminal map
    #     (a pre-program catalog not yet regenerated) is still accepted so the
    #     gate stays green during the incremental migration (Rule #38).
    guidance = block.get("guidance")
    if not isinstance(guidance, dict):
        errors.append(f"{rocket_id}: guidance block missing or not a mapping")
    elif isinstance(guidance.get("program"), list):
        for idx, seg in enumerate(guidance["program"]):
            if not isinstance(seg, dict):
                errors.append(
                    f"{rocket_id}: guidance.program[{idx}] must be a mapping, got {seg!r}"
                )
                continue
            law = seg.get("law_id")
            if law not in valid["guidance"]:
                errors.append(
                    f"{rocket_id}: guidance.program[{idx}].law_id={law!r} is not a valid "
                    f"guidance law id (allowed: {sorted(valid['guidance'])})"
                )
            guard = seg.get("guard")
            if guard not in _GUIDANCE_GUARDS:
                errors.append(
                    f"{rocket_id}: guidance.program[{idx}].guard={guard!r} is not a valid "
                    f"transition guard (allowed: {sorted(_GUIDANCE_GUARDS)})"
                )
    else:
        # Legacy per-phase fallback (null phase = no active law — allowed).
        for phase in ("boost", "coast", "terminal"):
            law = guidance.get(phase)
            if law is None:
                continue
            if law not in valid["guidance"]:
                errors.append(
                    f"{rocket_id}: guidance.{phase}={law!r} is not a valid guidance law id "
                    f"(allowed: {sorted(valid['guidance'])})"
                )

    # (c) status + acceptance.intercept enums
    status = block.get("status")
    if status not in STATUS_ENUM:
        errors.append(f"{rocket_id}: status={status!r} not in {sorted(STATUS_ENUM)}")
    acceptance = block.get("acceptance")
    if not isinstance(acceptance, dict):
        errors.append(f"{rocket_id}: acceptance block missing or not a mapping")
    else:
        intercept = acceptance.get("intercept")
        if intercept not in STATUS_ENUM:
            errors.append(
                f"{rocket_id}: acceptance.intercept={intercept!r} not in {sorted(STATUS_ENUM)}"
            )

    # (d) engagement geometry
    engagement = block.get("engagement")
    if not isinstance(engagement, dict):
        errors.append(f"{rocket_id}: engagement block missing or not a mapping")
    else:
        target = engagement.get("target_ned")
        if not (isinstance(target, list) and len(target) == 3):
            errors.append(
                f"{rocket_id}: engagement.target_ned must be a length-3 list, got {target!r}"
            )
        radius = engagement.get("success_radius_m")
        if not (_is_number(radius) and radius > 0):
            errors.append(
                f"{rocket_id}: engagement.success_radius_m must be a positive number, got {radius!r}"
            )

    errors.extend(_validate_guidance_tuning(rocket_id, block))
    errors.extend(_validate_actuator_model(rocket_id, block))
    return errors


# ---------------------------------------------------------------------------
# (e) YAML <-> JSON parity
# ---------------------------------------------------------------------------
def first_diff(yaml_value: Any, json_value: Any, path: str = "recommended_gnc") -> str | None:
    """Return a human path to the first YAML/JSON difference, else ``None``.

    ``int``/``float`` compare equal natively (``1500 == 1500.0``), so a writer
    that emits an int where the sidecar holds a float is not flagged.
    """
    if isinstance(yaml_value, dict) and isinstance(json_value, dict):
        for key in sorted(set(yaml_value) | set(json_value)):
            if key not in yaml_value:
                return f"{path}.{key}: present in JSON sidecar, missing in YAML"
            if key not in json_value:
                return f"{path}.{key}: present in YAML, missing in JSON sidecar"
            diff = first_diff(yaml_value[key], json_value[key], f"{path}.{key}")
            if diff:
                return diff
        return None
    if isinstance(yaml_value, list) and isinstance(json_value, list):
        if len(yaml_value) != len(json_value):
            return (
                f"{path}: length {len(yaml_value)} (YAML) != {len(json_value)} (JSON sidecar)"
            )
        for idx, (a, b) in enumerate(zip(yaml_value, json_value)):
            diff = first_diff(a, b, f"{path}[{idx}]")
            if diff:
                return diff
        return None
    if yaml_value != json_value:
        return f"{path}: {yaml_value!r} (YAML) != {json_value!r} (JSON sidecar)"
    return None


def check_parity(rocket_id: str, yaml_block: Any, yaml_path: Path) -> list[str]:
    """(e) — compare the YAML block against the ``.json`` sidecar block."""
    json_path = yaml_path.with_suffix(".json")
    if not json_path.is_file():
        return [f"{rocket_id}: rocket_properties.json sidecar not found at {json_path}"]
    try:
        json_spec = json.loads(json_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return [f"{rocket_id}: could not read JSON sidecar: {type(exc).__name__}: {exc}"]
    json_block = json_spec.get("recommended_gnc") if isinstance(json_spec, dict) else None
    if json_block is None:
        return [
            f"{rocket_id}: recommended_gnc present in YAML but absent in the JSON sidecar "
            f"(run tools/regenerate_rocket_json.py --write)"
        ]
    diff = first_diff(yaml_block, json_block)
    if diff:
        return [
            f"{rocket_id}: YAML \u2194 JSON parity mismatch — {diff} "
            f"(the JSON is generated; re-run tools/regenerate_rocket_json.py)"
        ]
    return []


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------
def run(base: Path, valid: dict[str, frozenset[str]]) -> tuple[int, list[str]]:
    """Scan every rocket under ``base``. Returns ``(blocks_checked, violations)``."""
    violations: list[str] = []
    checked = 0
    for rocket_id, yaml_path in iter_rocket_yamls(base):
        try:
            spec = _load_yaml(yaml_path)
        except yaml.YAMLError as exc:
            violations.append(f"{rocket_id}: could not parse YAML: {type(exc).__name__}: {exc}")
            continue
        block = spec.get("recommended_gnc")
        if block is None:
            continue  # skip-when-absent (the block lands incrementally)
        checked += 1
        violations.extend(validate_block(rocket_id, block, valid))
        violations.extend(check_parity(rocket_id, block, yaml_path))
    return checked, violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_recommended_gnc_parity.py",
        description=(
            "Validate every recommended_gnc block in the rocket SSOT against the "
            "GNC enums + the JSON sidecar (J-GNC.2.5). Skip-when-absent."
        ),
    )
    parser.add_argument(
        "--check", action="store_true",
        help="CI mode (default): exit 1 on any violation.",
    )
    parser.add_argument(
        "--report", action="store_true",
        help="Advisory mode: print violations but always exit 0.",
    )
    parser.add_argument(
        "--base", type=Path, default=None,
        help="Override the scan root (defaults to the repo root). Used by tests.",
    )
    args = parser.parse_args(argv)

    base = args.base.resolve() if args.base is not None else repo_root()
    # Enums always come from the real repo (tests override only the data root).
    valid = load_valid_ids(repo_root())

    checked, violations = run(base, valid)

    print(f"{_PREFIX} === recommended_gnc parity gate ===")
    print(f"{_PREFIX} scan root: {rocket_models_dir(base)}")
    print(f"{_PREFIX} recommended_gnc blocks checked: {checked}")

    if violations:
        print(f"{_PREFIX} \u274c {len(violations)} violation(s):")
        for line in violations:
            print(f"{_PREFIX}   - {line}")
        return 0 if args.report else 1

    if checked == 0:
        print(f"{_PREFIX} \u2705 no recommended_gnc blocks yet (skip-when-absent) — PASS")
    else:
        print(f"{_PREFIX} \u2705 all {checked} recommended_gnc block(s) valid + JSON-parity OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
