#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/regenerate_rocket_json.py — JIHAD rocket YAML → JSON sidecar generator.

Session 2 SSOT migration — supersedes ``tools/yaml_to_json.py``.

The C++ build already depends on ``nlohmann_json`` (R3.2 algorithm registry)
but has no ``yaml-cpp`` dependency. Adding yaml-cpp to support a rocket
loader would inflate the bundle + the toolchain for a 24-rocket data
catalog that changes rarely. Instead we keep YAML as the single source of
truth (engineers edit YAML; the file carries comments + bilingual notes)
and emit a deterministic JSON sidecar that the C++ loader (J-R3.13.2)
reads directly.

The Session 2 rename moved the source-of-truth from ``data/rockets/`` to
``web/public/data/rocket_models/`` (see
``docs/system/ROCKET_DATA_SSOT_PLAN.md`` §5.2). Multi-stage rockets that
own a ``stages/<stage_id>/`` umbrella generate one sidecar per stage *and*
one aggregated sidecar at the rocket root — every YAML file under the
``web/public/data/rocket_models/`` tree gets a matching JSON twin.

Idempotent: re-running with no source change produces a byte-identical
JSON file. ``--check`` mode exits non-zero on drift (CI gate).

Usage:

    # Populate every rocket dir under web/public/data/rocket_models/
    python3 tools/regenerate_rocket_json.py

    # Single rocket
    python3 tools/regenerate_rocket_json.py web/public/data/rocket_models/aim9_lite

    # Drift gate (CI)
    python3 tools/regenerate_rocket_json.py --check

@req SR-DSN-FLEET-LOADER-001 — YAML→JSON sidecar deterministic + idempotent
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Iterable

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROCKETS_DIR = ROOT / "web" / "public" / "data" / "rocket_models"
PROPERTIES_FILENAME = "rocket_properties.yaml"
SIDECAR_FILENAME = "rocket_properties.json"


def _canonicalise(value):
    """Recursively normalise a Python value so JSON output is deterministic.

    * dicts are emitted with keys sorted alphabetically
    * lists keep their natural order
    * floats / ints / strings / bools / None pass through unchanged

    The C++ loader will not care about key order, but ``--check`` mode
    needs byte-stable diffs across reruns; ``sort_keys=True`` on the
    json dumper plus this canonicaliser remove every nondeterminism
    introduced by YAML's preserve-insertion-order behaviour.
    """
    if isinstance(value, dict):
        return {k: _canonicalise(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_canonicalise(v) for v in value]
    return value


def _serialise(data: dict) -> str:
    """Convert a canonicalised dict to deterministic JSON text + trailing newline."""
    return json.dumps(
        _canonicalise(data),
        indent=2,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    ) + "\n"


def convert_rocket(rocket_dir: Path) -> tuple[str, str | None]:
    """Convert one rocket directory's YAML into a JSON sidecar.

    Returns ``(new_text, old_text_or_None)``. The caller decides whether to
    write the new text (drift detected) or skip (already fresh).

    Raises ``FileNotFoundError`` if the YAML is missing or ``yaml.YAMLError``
    on parser failure (fail-fast — never produce an empty sidecar).
    """
    yaml_path = rocket_dir / PROPERTIES_FILENAME
    if not yaml_path.exists():
        raise FileNotFoundError(
            f"{rocket_dir.name}: missing {PROPERTIES_FILENAME}"
        )

    text = yaml_path.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise ValueError(
            f"{yaml_path}: expected a YAML mapping at top level, "
            f"got {type(data).__name__}"
        )

    new_text = _serialise(data)

    json_path = rocket_dir / SIDECAR_FILENAME
    old_text = json_path.read_text(encoding="utf-8") if json_path.exists() else None
    return new_text, old_text


def discover_rockets(base_dir: Path) -> Iterable[Path]:
    """Yield every directory under ``base_dir`` that owns a ``rocket_properties.yaml``.

    Recursive so multi-stage rockets (``<rocket>/stages/<booster|warhead>/``)
    are discovered too. Results are deterministic (sorted by relative path).
    Underscore-prefixed folders (``_schema/`` and friends) are skipped so
    the JSON schema sidecars never accidentally get YAML-derived twins.
    """
    if not base_dir.is_dir():
        raise FileNotFoundError(f"Rockets root not found: {base_dir}")

    hits: list[Path] = []
    for yaml_file in base_dir.rglob(PROPERTIES_FILENAME):
        if not yaml_file.is_file():
            continue
        # Skip anything that lives under an underscore-prefixed asset
        # folder — those are not rocket directories even when they
        # carry YAMLs of their own (none do today, but defensive).
        rel = yaml_file.relative_to(base_dir)
        if any(part.startswith("_") for part in rel.parts):
            continue
        hits.append(yaml_file.parent)
    hits.sort()
    yield from hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Generate rocket_properties.json sidecars (deterministic). "
            "Default source tree: web/public/data/rocket_models/ "
            "(the SSOT after the Session 2 Rocket Data SSOT migration)."
        )
    )
    parser.add_argument(
        "targets",
        nargs="*",
        type=Path,
        help=(
            "Optional list of rocket directories. Defaults to every rocket + "
            "stage under web/public/data/rocket_models/."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 if any sidecar is missing or out-of-date (no writes).",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help=(
            "Default behaviour — write sidecars when drift is detected. "
            "Accepted explicitly so wrapper scripts can document intent "
            "without changing semantics."
        ),
    )
    parser.add_argument(
        "--base",
        type=Path,
        default=None,
        help=(
            "Override the base directory for rocket discovery. "
            "Defaults to web/public/data/rocket_models/. "
            "Useful for tests that run against a temporary tree."
        ),
    )
    args = parser.parse_args(argv)

    # ``--check`` wins over ``--write`` so a misconfigured CI invocation
    # that passes both flags still exits non-zero on drift.

    if args.targets:
        rockets = [Path(p).resolve() for p in args.targets]
        for r in rockets:
            if not (r / PROPERTIES_FILENAME).exists():
                print(
                    f"error: {r}/{PROPERTIES_FILENAME} not found",
                    file=sys.stderr,
                )
                return 2
    else:
        base = args.base.resolve() if args.base is not None else DEFAULT_ROCKETS_DIR
        rockets = list(discover_rockets(base))
        if not rockets:
            print(f"error: no rockets under {base}", file=sys.stderr)
            return 2

    drifted: list[Path] = []
    fresh = 0
    written = 0

    for rocket_dir in rockets:
        new_text, old_text = convert_rocket(rocket_dir)
        if old_text == new_text:
            fresh += 1
            continue

        drifted.append(rocket_dir)
        if args.check:
            continue

        (rocket_dir / SIDECAR_FILENAME).write_text(new_text, encoding="utf-8")
        written += 1

    if args.check:
        if drifted:
            # Print drift report to stdout so CI logs + test assertions
            # can find it without parsing stderr.
            print(f"DRIFT detected in {len(drifted)} rocket(s):")
            for r in drifted:
                sidecar = r / SIDECAR_FILENAME
                # Prefer base-relative for test scenarios that copy the
                # catalogue into a tmp dir; fall back to repo-relative.
                if args.base is not None:
                    base_resolved = args.base.resolve()
                    if sidecar.is_relative_to(base_resolved):
                        rel = sidecar.relative_to(base_resolved)
                    else:
                        rel = sidecar
                elif sidecar.is_relative_to(ROOT):
                    rel = sidecar.relative_to(ROOT)
                else:
                    rel = sidecar
                print(f"  - {rel}")
            print(
                "\nRun `python3 tools/regenerate_rocket_json.py` to refresh, "
                "then commit the updated .json files."
            )
            return 1
        print(f"OK: {fresh} sidecar(s) fresh, 0 drift — all rockets in sync.")
        return 0

    summary_parts = []
    if written:
        summary_parts.append(f"wrote {written}")
    if fresh:
        summary_parts.append(f"{fresh} already fresh")
    summary = ", ".join(summary_parts) if summary_parts else "no rockets processed"
    print(f"OK: {summary} ({len(rockets)} total).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
