#!/usr/bin/env python3
"""Reject stale structural-coverage evidence after covered source changes."""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "docs/system/standards/mcdc_source_bindings.yaml"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _load_manifest(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("manifest root must be a mapping")
    return payload


def audit(root: Path, manifest_path: Path) -> list[str]:
    """Return deterministic findings; an empty list is a passing audit."""
    findings: list[str] = []
    if not manifest_path.is_file():
        return [f"manifest missing: {manifest_path}"]
    try:
        payload = _load_manifest(manifest_path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return [f"manifest unreadable: {type(exc).__name__}: {exc}"]
    if payload.get("schema_version") != 1:
        findings.append("schema_version must equal 1")
    bindings = payload.get("bindings")
    if not isinstance(bindings, list) or not bindings:
        return findings + ["bindings must be a non-empty list"]

    seen_ids: set[str] = set()
    for index, binding in enumerate(bindings):
        label = f"binding[{index}]"
        if not isinstance(binding, dict):
            findings.append(f"{label}: must be a mapping")
            continue
        binding_id = binding.get("id")
        if not isinstance(binding_id, str) or not binding_id:
            findings.append(f"{label}: id is required")
            binding_id = label
        elif binding_id in seen_ids:
            findings.append(f"{binding_id}: duplicate id")
        else:
            seen_ids.add(binding_id)

        source_rel = binding.get("source")
        if not isinstance(source_rel, str) or not source_rel:
            findings.append(f"{binding_id}: source is required")
            continue
        source = root / source_rel
        if not source.is_file():
            findings.append(f"{binding_id}: source missing: {source_rel}")
            continue
        expected = binding.get("source_sha256")
        if not isinstance(expected, str) or not SHA256_RE.fullmatch(expected):
            findings.append(f"{binding_id}: source_sha256 must be 64 lowercase hex")
        else:
            actual = hashlib.sha256(source.read_bytes()).hexdigest()
            if actual != expected:
                findings.append(
                    f"{binding_id}: source hash drift for {source_rel}: "
                    f"expected={expected} actual={actual}"
                )

        for field in ("evidence", "tests"):
            paths = binding.get(field)
            if not isinstance(paths, list) or not paths:
                findings.append(f"{binding_id}: {field} must be a non-empty list")
                continue
            for rel in paths:
                if not isinstance(rel, str) or not (root / rel).is_file():
                    findings.append(f"{binding_id}: {field} path missing: {rel}")
        if binding.get("review_required_after_change") is not True:
            findings.append(f"{binding_id}: review_required_after_change must be true")
    return sorted(findings)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="blocking mode")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    findings = audit(args.repo_root.resolve(), args.manifest.resolve())
    if findings:
        print(f"MC/DC source binding: {len(findings)} issue(s)", file=sys.stderr)
        for finding in findings:
            print(f"  - {finding}", file=sys.stderr)
        return 1
    print("MC/DC source binding: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
