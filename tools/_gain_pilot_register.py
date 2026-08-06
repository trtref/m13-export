#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-GS.5.1/5.2 pilot+batch migration helper — post-process JSON sidecars + register YAML.

One-shot data fixer. The ``build_gain_schedule.py`` CLI writes
``gain_table.json`` with workspace-relative ``derived_from`` paths and no
``sha256`` field, but the CI gates ``check_gain_table_parity.py`` /
``check_gain_table_derived.py`` require rocket-relative paths + ``sha256``.

Per the J-GS.5.1 brief: "Do NOT modify the CLI tool — strictly produce data."
This helper produces the corrected data (post-processes the JSON sidecar +
appends the ``control_gain_table`` block to the YAML manifest using the
canonical ``write_yaml_and_sync`` helper from AGENTS.md §6.2).

J-GS.5.2 extension (2026-06-02): added optional ``--rocket`` + ``--controller``
CLI args so the helper can register a single newly-built schedule without
hardcoding the rocket id. When the flags are absent the original D3 pilot
loop (3 rockets) runs verbatim — backwards compatible.

Usage::
    # D3 pilot (3 rockets — original behaviour):
    python3 tools/_gain_pilot_register.py

    # J-GS.5.2 single-rocket registration (data-only — does not invoke
    # build_gain_schedule.py; assumes gain_table.json already exists in the
    # rocket folder):
    python3 tools/_gain_pilot_register.py \\
        --rocket javelin_lite --controller three-loop
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))
from _rocket_yaml_sync import write_yaml_and_sync  # noqa: E402

# (rocket_id, controller_kind) — the 3 pilot rockets from J-GS.5.1.
PILOT_ROCKETS = [
    ("aim9_lite", "lqr"),
    ("tomahawk_lite", "three-loop"),
    ("meteor_lite", "lqr"),
]


def _make_path_rocket_relative(path: str, rocket_id: str) -> str:
    """Convert a workspace-relative path → rocket-relative.

    E.g. ``web/public/data/rocket_models/aim9_lite/aero_coeffs.csv``
         → ``aero_coeffs.csv``
    Multi-stage:
         ``web/public/data/rocket_models/meteor_lite/stages/booster/aero_coeffs.csv``
         → ``stages/booster/aero_coeffs.csv``

    Idempotent: if already rocket-relative, returns as-is.
    """
    workspace_prefix = f"web/public/data/rocket_models/{rocket_id}/"
    if path.startswith(workspace_prefix):
        return path[len(workspace_prefix):]
    return path


def fix_sidecar(rocket_id: str, controller_kind: str) -> dict[str, Any]:
    """Post-process ``gain_table.json`` for one rocket — returns the dict.

    Mutations:
      1. ``derived_from`` paths → rocket-relative
      2. ``sha256`` added when ``gain_table.bin`` exists (LQR only)
    """
    rocket_dir = REPO_ROOT / "web" / "public" / "data" / "rocket_models" / rocket_id
    sidecar_path = rocket_dir / "gain_table.json"
    binary_path = rocket_dir / "gain_table.bin"

    doc = json.loads(sidecar_path.read_text(encoding="utf-8"))

    # Fix derived_from to rocket-relative paths.
    if isinstance(doc.get("derived_from"), list):
        doc["derived_from"] = [
            _make_path_rocket_relative(p, rocket_id)
            for p in doc["derived_from"]
            if isinstance(p, str)
        ]

    # Add sha256 when binary exists.
    if binary_path.is_file():
        doc["sha256"] = hashlib.sha256(binary_path.read_bytes()).hexdigest()

    # Write back with consistent formatting (mirrors build_gain_schedule.py output).
    sidecar_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"  ✓ patched {sidecar_path.relative_to(REPO_ROOT)}")
    return doc


def _format_float_list(values: list[float]) -> str:
    """YAML inline list — `[0.5, 1.0, 1.5, 2.0, 3.0]`."""
    return "[" + ", ".join(repr(float(v)) for v in values) + "]"


def _build_yaml_block(
    rocket_id: str,
    controller_kind: str,
    sidecar: dict[str, Any],
    runtime_policy: dict[str, str] | None = None,
) -> str:
    """Build the YAML text for the ``control_gain_table:`` sub-block.

    Field order mirrors GainTableRef in rockets.py:323+ for reviewer clarity.
    snake_case throughout (Rule #14). Rule #18 derive-cache-verify markers
    (`derived: true` + `derived_at` + `derived_by` + `derived_from`) come
    from the JSON sidecar verbatim — no fabrication (Rule #36/#38).

    ``runtime_policy`` carries operator-owned run-policy keys
    (``runtime_default`` / ``runtime_default_reason``) extracted from the
    PRE-EXISTING block. The builder does not own run policy — dropping it
    silently flips the locked reference from its acceptance-verified static
    gains to auto-schedule (J-GAINS-PHYS founding incident, 2026-07-03).
    """
    sha256_line = (
        f"    sha256: {sidecar['sha256']}\n" if "sha256" in sidecar else ""
    )

    # design_params — only emit fields actually set (Rule #38 honest omission).
    dp = sidecar.get("design_params") or {}
    dp_lines = []
    # LQR + H-infinity quadratic weights.
    for key in ("q_attitude", "q_rate", "r_scale", "dt"):
        if key in dp and dp[key] is not None:
            dp_lines.append(f"      {key}: {dp[key]}")
    # three-loop loop-shaping knobs.
    for key in ("zeta_inner", "loop_gain", "split_ratio"):
        if key in dp and dp[key] is not None:
            dp_lines.append(f"      {key}: {dp[key]}")
    # pid-cascade design knobs + J-GAINS-PHYS physical caps (Rule #36
    # provenance — the caps the designed gains obeyed).
    for key in (
        "zeta_rate", "rate_bw_factor", "rate_bw_min", "rate_bw_max",
        "loop_separation", "integral_separation",
        "tau_servo_s", "moment_max_pitch_nm", "moment_max_roll_nm",
        "omega_cmd_max_radps", "moment_budget_frac",
    ):
        if key in dp and dp[key] is not None:
            dp_lines.append(f"      {key}: {dp[key]}")
    # Shared.
    if "delta_max_deg" in dp and dp["delta_max_deg"] is not None:
        dp_lines.append(f"      delta_max_deg: {dp['delta_max_deg']}")
    if "include_aero_stiffness" in dp and dp["include_aero_stiffness"] is not None:
        dp_lines.append(
            f"      include_aero_stiffness: "
            f"{'true' if dp['include_aero_stiffness'] else 'false'}"
        )
    dp_block = (
        "    design_params:\n" + "\n".join(dp_lines) + "\n"
        if dp_lines else ""
    )

    derived_from_lines = "\n".join(
        f"      - {p}" for p in sidecar.get("derived_from", [])
    )

    json_sidecar_field = ""
    if (REPO_ROOT / "web" / "public" / "data" / "rocket_models" / rocket_id
        / "gain_table.json").is_file():
        json_sidecar_field = "    json_sidecar_path: gain_table.json\n"

    has_binary = (
        REPO_ROOT / "web" / "public" / "data" / "rocket_models" / rocket_id
        / "gain_table.bin"
    ).is_file()
    path_value = "gain_table.bin" if has_binary else "gain_table.json"

    policy_lines = ""
    if runtime_policy:
        if runtime_policy.get("runtime_default"):
            policy_lines += (
                f"    runtime_default: {runtime_policy['runtime_default']}\n"
            )
        if runtime_policy.get("runtime_default_reason"):
            policy_lines += (
                "    runtime_default_reason: "
                f"{runtime_policy['runtime_default_reason']}\n"
            )

    return (
        "  # === J-GS.5.1 pilot gain schedule (auto-generated by tools/build_gain_schedule.py — DO NOT EDIT) ===\n"
        "  control_gain_table:\n"
        f"    schema_version: {sidecar.get('schema_version', 1)}\n"
        f"    controller_kind: {controller_kind}\n"
        f"    path: {path_value}\n"
        f"{json_sidecar_field}"
        f"    mach_axis: {_format_float_list(sidecar['mach_axis'])}\n"
        f"    altitude_axis_m: {_format_float_list(sidecar['altitude_axis_m'])}\n"
        f"    mach_count: {sidecar['mach_count']}\n"
        f"    altitude_count: {sidecar['altitude_count']}\n"
        f"    anchor_count: {sidecar['anchor_count']}\n"
        f"    success_count: {sidecar['success_count']}\n"
        f"    failure_count: {sidecar['failure_count']}\n"
        f"{policy_lines}"
        f"{dp_block}"
        f"{sha256_line}"
        "    derived: true\n"
        f"    derived_at: '{sidecar['derived_at']}'\n"
        f"    derived_by: {sidecar['derived_by']}\n"
        f"    derived_from:\n{derived_from_lines}\n"
    )


def register_yaml(rocket_id: str, controller_kind: str, sidecar: dict[str, Any]) -> None:
    """Append the ``control_gain_table:`` block to ``rocket_properties.yaml``.

    Uses AGENTS.md §6.2 ``write_yaml_and_sync`` so the JSON sidecar
    (``rocket_properties.json``) auto-regenerates and the SSOT contract
    holds. The block is inserted INSIDE the existing ``recommended_gnc:``
    mapping (or appended at end if absent) — the loader at
    ``rockets.py:1705`` reads it via ``raw.get("control_gain_table")``.
    """
    rocket_dir = REPO_ROOT / "web" / "public" / "data" / "rocket_models" / rocket_id
    yaml_path = rocket_dir / "rocket_properties.yaml"
    original = yaml_path.read_text(encoding="utf-8")

    # Preserve operator-owned run-policy keys from the pre-existing block
    # (the builder regenerates the TABLE, not the run policy — J-GAINS-PHYS).
    runtime_policy: dict[str, str] = {}
    try:
        existing = yaml.safe_load(original) or {}
        existing_ref = (existing.get("recommended_gnc") or {}).get(
            "control_gain_table"
        ) or {}
        for key in ("runtime_default", "runtime_default_reason"):
            val = existing_ref.get(key)
            if isinstance(val, str) and val.strip():
                runtime_policy[key] = val.strip()
    except yaml.YAMLError:
        pass

    block = _build_yaml_block(rocket_id, controller_kind, sidecar, runtime_policy)

    # Idempotency: strip any pre-existing control_gain_table block first.
    if "  control_gain_table:" in original:
        lines = original.splitlines(keepends=True)
        out: list[str] = []
        skip = False
        for ln in lines:
            stripped = ln.lstrip()
            if ln.startswith("  control_gain_table:") or ln.startswith(
                "  # === J-GS.5.1 pilot gain schedule"
            ):
                skip = True
                continue
            if skip:
                # Continue skipping while we're inside the block (indent ≥ 4).
                if ln.strip() == "" or (ln.startswith("    ") or ln.startswith("      ")):
                    continue
                # Hit a new top-level or sibling — stop skipping.
                skip = False
            out.append(ln)
        original = "".join(out)

    # Append the new block.
    if "recommended_gnc:" not in original:
        # Pre-J-GS rocket without recommended_gnc — add minimal block at end.
        new_text = (
            original.rstrip() + "\n\n"
            "# === GNC design campaign recommended stack (minimal stub — added by J-GS.5.1 pilot) ===\n"
            "recommended_gnc:\n"
            "  derived: false\n"
            f"{block}"
        )
    else:
        # Insert the block at the end of the existing recommended_gnc: mapping.
        # Strategy: find the recommended_gnc: line, find the next top-level
        # (no indent) line OR end-of-file, insert block just before that.
        lines = original.splitlines(keepends=True)
        out_lines: list[str] = []
        i = 0
        n = len(lines)
        while i < n:
            ln = lines[i]
            out_lines.append(ln)
            if ln.startswith("recommended_gnc:"):
                # Walk forward until we leave the recommended_gnc: block.
                i += 1
                while i < n:
                    next_ln = lines[i]
                    # Block ends when we hit a non-indented non-empty line
                    # (next top-level key) or end of file.
                    stripped = next_ln.lstrip()
                    if (
                        next_ln
                        and not next_ln.startswith(" ")
                        and not next_ln.startswith("\t")
                        and stripped
                        and not stripped.startswith("#")
                    ):
                        break
                    # Also break at a non-indented comment that signals next block start
                    if next_ln.startswith("# === ") and "GNC" not in next_ln:
                        break
                    out_lines.append(next_ln)
                    i += 1
                # Insert our block, then continue with the line that triggered the break.
                out_lines.append(block)
                continue
            i += 1
        new_text = "".join(out_lines)

    if new_text == original:
        print(f"  · {yaml_path.relative_to(REPO_ROOT)} unchanged")
        return

    write_yaml_and_sync(yaml_path, new_text)
    print(f"  ✓ wrote {yaml_path.relative_to(REPO_ROOT)} (+ JSON sidecar synced)")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Post-process gain_table.json + register YAML for one rocket "
            "(J-GS.5.2) OR replay the D3 pilot loop (3 rockets) when "
            "--rocket is omitted."
        )
    )
    parser.add_argument(
        "--rocket",
        help=(
            "Rocket id under web/public/data/rocket_models/ — when set, "
            "registers ONLY this rocket and skips the D3 pilot loop."
        ),
    )
    parser.add_argument(
        "--controller",
        choices=("lqr", "three-loop", "three-loop-q-normalised",
                 "h-infinity", "pid-cascade"),
        help=(
            "Controller kind (required when --rocket is set). "
            "`three-loop-q-normalised` is the q-INVARIANT variant of three-loop "
            "added by J-GS.QNORM.E (per-rocket migration of cruise/SAM/SRBM/HGV "
            "schedules from classical to q-normalised; "
            "GAIN_SCHEDULING_PLAN.md §13)."
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    if args.rocket is not None:
        if args.controller is None:
            print("error: --controller is required when --rocket is set",
                  file=sys.stderr)
            return 2
        print(f"=== J-GS.5.2 single-rocket registration: {args.rocket} ===")
        print(f"\n[{args.rocket}] controller={args.controller}")
        sidecar_path = (REPO_ROOT / "web" / "public" / "data"
                        / "rocket_models" / args.rocket / "gain_table.json")
        if not sidecar_path.is_file():
            print(f"error: gain_table.json not found at "
                  f"{sidecar_path.relative_to(REPO_ROOT)} — "
                  f"run tools/build_gain_schedule.py first",
                  file=sys.stderr)
            return 3
        sidecar = fix_sidecar(args.rocket, args.controller)
        register_yaml(args.rocket, args.controller, sidecar)
        print("\n=== done ===")
        return 0

    print("=== J-GS.5.1 pilot registration ===")
    for rocket_id, controller_kind in PILOT_ROCKETS:
        print(f"\n[{rocket_id}] controller={controller_kind}")
        sidecar = fix_sidecar(rocket_id, controller_kind)
        register_yaml(rocket_id, controller_kind, sidecar)
    print("\n=== done ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
