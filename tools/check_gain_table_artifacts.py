#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_gain_table_artifacts.py — Rule #67 + Rule #46 CI gate.

Verifies that every rocket whose ``rocket_properties.yaml`` declares a
``control_gain_table`` block with ``success_count > 0`` has the matching
``gain_table.json`` (and ``gain_table.bin`` where the controller_kind
requires it) on disk inside the rocket's catalog folder.

Founding instance
-----------------

Discovered 2026-06-05 during a deep audit of Qabthah1 (anti-tank ATGM)
KPIs. The rocket's ``recommended_gnc.control_gain_table`` block claimed
``success_count: 20`` + ``failure_count: 0`` + ``derived_at: 2026-06-02``,
but ``web/public/data/rocket_models/Qabthah1/gain_table.json`` was
missing on disk. The wizard's Stage 3 controller review consequently
advertised "20 successful anchors" while any runtime fetch would
silently 404 and the controller scheduler would fall back to scalar
baselines — a Rule #67 (Artifact Provenance) lie that no existing gate
was watching for. The catalog integrity gate (Rule #68) only knows
what was registered in ``catalog_manifest.json`` and so missed the
absent artifact entirely.

Contract
--------

For each ``web/public/data/rocket_models/<rocket>/rocket_properties.yaml``:

  1. Walk the YAML for ``control_gain_table`` blocks. They can sit
     inside ``recommended_gnc``, ``mission_envelope``, or at top
     level (the catalog has examples of the first two).
  2. For every block where ``success_count > 0`` (i.e. the metadata
     claims the build produced at least one valid anchor):
       * The ``path`` field (default ``gain_table.json``) MUST exist
         inside the rocket folder.
       * The ``json_sidecar_path`` field (default ``gain_table.json``)
         MUST also exist (today they always match, kept distinct in
         case the binary blob and the JSON diverge later).
       * If ``controller_kind in {"lqr", "three-loop-q-normalised"}``
         AND ``failure_count == 0`` → the matching ``gain_table.bin``
         MUST also exist (per ``tools/build_gain_schedule.py`` which
         packs the binary only on full-success LQR / q-normalised runs).
  3. A block with ``success_count == 0`` documents a failed design
     attempt (``failure_count > 0``) — the file may legitimately be
     absent. The gate accepts that without complaint.

Exit codes
----------

  0  every claim is backed by an on-disk artifact
  1  ≥ 1 lying claim (CI mode, ``--check``)

Run
---

    python3 tools/check_gain_table_artifacts.py --check     # CI (blocking)
    python3 tools/check_gain_table_artifacts.py --report    # advisory
    python3 tools/check_gain_table_artifacts.py --json      # machine output

Resolve
-------

Either:

  (a) Regenerate the missing artifact —
      ``PYTHONPATH=py_glue python3 tools/build_gain_schedule.py \\
          --rocket <id> --controller <kind> \\
          --mach-grid <axis> --alt-grid <axis>``
      (Then re-run ``python3 tools/build_catalog_manifest.py --write``
      so Rule #68 picks the new file up.)

  (b) Remove the lying ``control_gain_table`` block from the YAML and
      log the gap in ``docs/system/MOCK_DEBT.yaml`` with a
      ``remove_by_session`` date.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

try:
    import yaml
except ImportError as exc:  # pragma: no cover
    print(
        "[check_gain_table_artifacts] PyYAML required. "
        "Install with: pip install pyyaml",
        file=sys.stderr,
    )
    raise SystemExit(2) from exc


REPO_ROOT = Path(__file__).resolve().parents[1]
ROCKETS_DIR = REPO_ROOT / "web" / "public" / "data" / "rocket_models"

# Controllers whose binary blob is written by build_gain_schedule.py.
# Mirrors the dispatch in tools/build_gain_schedule.py::main (search for
# "JGTB" / "JTLQ"). h-infinity + classical three-loop write JSON only —
# their on-disk binary loaders are still scheduled (J-GS.1.2 / .1.3).
_BINARY_EMITTING_KINDS = {"lqr", "three-loop-q-normalised"}


@dataclass(frozen=True)
class GainTableClaim:
    """A single ``control_gain_table`` block found in a rocket YAML."""

    rocket_id: str
    yaml_path: Path
    block_path: str  # e.g. "recommended_gnc.control_gain_table"
    controller_kind: str
    success_count: int
    failure_count: int
    json_path: Path  # absolute, derived from rocket dir + path field
    json_sidecar_path: Path
    expects_binary: bool


@dataclass(frozen=True)
class GainTableViolation:
    """A single artifact gap (claim says it exists, disk says no)."""

    claim: GainTableClaim
    missing: tuple[str, ...]  # which files are absent (relative names)


def _walk_blocks(
    obj: Any, prefix: str = ""
) -> Iterator[tuple[str, dict]]:
    """Yield every ``control_gain_table`` dict found in the YAML tree,
    paired with its dotted path (for error messages).

    The catalog stores the block in two places today
    (``recommended_gnc.control_gain_table`` and
    ``mission_envelope.control_gain_table``), but the walker is
    structural so a future top-level or deeper nesting still gets
    caught.
    """
    if isinstance(obj, dict):
        for key, val in obj.items():
            path = f"{prefix}.{key}" if prefix else key
            if key == "control_gain_table" and isinstance(val, dict):
                yield path, val
            elif isinstance(val, (dict, list)):
                yield from _walk_blocks(val, path)
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            yield from _walk_blocks(item, f"{prefix}[{i}]")


def _parse_claim(
    rocket_id: str,
    yaml_path: Path,
    block_path: str,
    block: dict,
) -> GainTableClaim | None:
    """Build a GainTableClaim from one ``control_gain_table`` dict.

    Returns ``None`` when the block does not claim any successful
    anchor — there is no provenance lie to chase down.
    """
    success = int(block.get("success_count", 0) or 0)
    if success <= 0:
        return None

    failure = int(block.get("failure_count", 0) or 0)
    controller_kind = str(block.get("controller_kind", "")).strip()
    rocket_dir = yaml_path.parent

    raw_json = str(block.get("path", "gain_table.json")).strip() or "gain_table.json"
    raw_sidecar = str(
        block.get("json_sidecar_path", raw_json)
    ).strip() or raw_json

    expects_binary = (
        controller_kind in _BINARY_EMITTING_KINDS and failure == 0
    )

    return GainTableClaim(
        rocket_id=rocket_id,
        yaml_path=yaml_path,
        block_path=block_path,
        controller_kind=controller_kind,
        success_count=success,
        failure_count=failure,
        json_path=(rocket_dir / raw_json).resolve(),
        json_sidecar_path=(rocket_dir / raw_sidecar).resolve(),
        expects_binary=expects_binary,
    )


def discover_claims(rockets_dir: Path = ROCKETS_DIR) -> list[GainTableClaim]:
    """Walk every catalog rocket and collect every gain-table claim."""
    if not rockets_dir.is_dir():
        raise FileNotFoundError(
            f"catalog root not found at {rockets_dir} — repo layout drift?"
        )

    out: list[GainTableClaim] = []
    for yml in sorted(rockets_dir.glob("*/rocket_properties.yaml")):
        rocket_id = yml.parent.name
        try:
            doc = yaml.safe_load(yml.read_text(encoding="utf-8"))
        except (yaml.YAMLError, OSError) as exc:  # pragma: no cover
            # Rule #13 fail-loud: a malformed catalog YAML is itself a
            # CI failure (the catalog integrity gate would also flag it,
            # but we want the gain-table gate to surface clearly which
            # YAML is broken).
            raise RuntimeError(
                f"failed to parse {yml}: {exc}"
            ) from exc

        if not isinstance(doc, dict):
            continue

        for block_path, block in _walk_blocks(doc):
            claim = _parse_claim(rocket_id, yml, block_path, block)
            if claim is not None:
                out.append(claim)

    return out


def find_violations(
    claims: list[GainTableClaim],
) -> list[GainTableViolation]:
    """Filter claims down to the ones whose artifacts are absent."""
    violations: list[GainTableViolation] = []
    for claim in claims:
        missing: list[str] = []
        if not claim.json_path.is_file():
            missing.append(claim.json_path.name)
        # Only check the sidecar separately when its path differs from
        # the main JSON path (today they always match, so this stays a
        # no-op until the schema splits them).
        if (
            claim.json_sidecar_path != claim.json_path
            and not claim.json_sidecar_path.is_file()
        ):
            missing.append(claim.json_sidecar_path.name)
        if claim.expects_binary:
            bin_path = claim.json_path.with_suffix(".bin")
            if not bin_path.is_file():
                missing.append(bin_path.name)
        if missing:
            violations.append(
                GainTableViolation(claim=claim, missing=tuple(missing))
            )
    return violations


def _rel_to_repo(p: Path) -> str:
    """Render a path relative to the repo root when possible.

    The gate runs against the live catalog (always under REPO_ROOT)
    but the unit tests point ``--rockets-dir`` at ``tmp_path`` which
    sits outside the repo. Falling back to the absolute path keeps the
    error message useful in both contexts.
    """
    try:
        return str(p.relative_to(REPO_ROOT))
    except ValueError:
        return str(p)


def _format_violation(v: GainTableViolation) -> str:
    return (
        f"  [{v.claim.rocket_id}] {_rel_to_repo(v.claim.yaml_path)}\n"
        f"    block: {v.claim.block_path}\n"
        f"    claims: controller_kind={v.claim.controller_kind!r} "
        f"success={v.claim.success_count} failure={v.claim.failure_count}\n"
        f"    missing on disk: {', '.join(v.missing)}"
    )


def _format_json(
    claims: list[GainTableClaim],
    violations: list[GainTableViolation],
) -> str:
    return json.dumps(
        {
            "claims_total": len(claims),
            "violations_total": len(violations),
            "violations": [
                {
                    "rocket_id": v.claim.rocket_id,
                    "yaml": _rel_to_repo(v.claim.yaml_path),
                    "block": v.claim.block_path,
                    "controller_kind": v.claim.controller_kind,
                    "success_count": v.claim.success_count,
                    "failure_count": v.claim.failure_count,
                    "missing": list(v.missing),
                }
                for v in violations
            ],
        },
        indent=2,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument(
        "--check",
        action="store_true",
        help="CI mode: exit 1 on any lying claim",
    )
    g.add_argument(
        "--report",
        action="store_true",
        help="print violations without failing (exit 0 always)",
    )
    g.add_argument(
        "--json",
        action="store_true",
        help="machine-readable JSON output (advisory exit code)",
    )
    parser.add_argument(
        "--rockets-dir",
        type=Path,
        default=ROCKETS_DIR,
        help="override the catalog root (test isolation)",
    )
    args = parser.parse_args(argv)

    try:
        claims = discover_claims(args.rockets_dir)
    except FileNotFoundError as exc:
        print(f"[check_gain_table_artifacts] FAIL: {exc}", file=sys.stderr)
        return 2

    violations = find_violations(claims)

    if args.json:
        print(_format_json(claims, violations))
        return 1 if violations and not args.report else 0

    if not violations:
        print(
            f"[check_gain_table_artifacts] OK — "
            f"{len(claims)} gain-table claim(s) all backed by on-disk "
            f"artifacts."
        )
        return 0

    out = sys.stderr if args.check else sys.stdout
    print(
        f"[check_gain_table_artifacts] {len(violations)} lying claim(s) "
        f"out of {len(claims)} total:",
        file=out,
    )
    for v in violations:
        print(_format_violation(v), file=out)

    if args.report:
        return 0

    print(
        "\n  Rule #67 (Artifact Provenance) + Rule #46 (Scheduled Gains) "
        "block: a `control_gain_table` block claims success but the "
        "artifact is missing on disk.\n"
        "  Resolve with:\n"
        "    (a) PYTHONPATH=py_glue python3 tools/build_gain_schedule.py "
        "--rocket <id> --controller <kind> --mach-grid ... --alt-grid ...\n"
        "        then `python3 tools/build_catalog_manifest.py --write` "
        "(Rule #68 manifest refresh).\n"
        "    (b) Or remove the lying block from the YAML + "
        "log in MOCK_DEBT.yaml with a remove_by_session.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
