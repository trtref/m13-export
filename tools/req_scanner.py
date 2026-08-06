#!/usr/bin/env python3
"""
JIHAD — Requirement Scanner (B0.5)

Scans the codebase for `// @req SR-XXX` (C++) and `# @req SR-XXX` (Python/YAML)
tags.  Outputs a JSON manifest mapping each SR to its code locations and test
locations.

Usage:
    python3 tools/req_scanner.py                       # scan, print summary
    python3 tools/req_scanner.py --json scan.json      # write JSON manifest
    python3 tools/req_scanner.py --check SRS.yaml      # exit 1 if orphan SRs
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

# Directories to scan (relative to repo root).
SCAN_DIRS = [
    "core_cpp/include",
    "core_cpp/src",
    "core_cpp/tests",
    "embedded/hal",
    "embedded/mock",
    "embedded/protocols",
    "embedded/linux",
    "embedded/stm32",
    "embedded/px4",
    "embedded/bus",
    "embedded/adapter",
    "embedded/tests",
    "embedded/runtime",  # J-R2.6.x runtime headers + sources + tests
    "embedded/boards",   # board_init.cpp annotations
    "shared/protocol",   # bridge_v1 Python mirror + .fbs schema
    "apps",
    "py_glue/bindings",
    "py_glue/m13_py",
    "py_glue/tests",
    "tools",
    "web/src",
    "web/e2e",
    "docs/system",   # Markdown + CSV doc-typed SRs (SR-DOC-*, SR-MFG-002/006)
]

# File extensions to scan.
EXTENSIONS = {
    ".hpp", ".cpp", ".h", ".c",       # C++
    ".py",                              # Python
    ".ts", ".vue", ".js",              # Web
    ".yaml", ".yml",                   # Config
    ".md",                              # Doc-typed SRs (HTML-comment @req tags)
    ".csv",                             # CSV-typed SRs (e.g. BOM tracks SR-MFG-002)
}

# Pattern: `// @req SR-XXX` or `# @req SR-XXX` or `<!-- @req SR-XXX -->`
# Supports both flat IDs (SR-PER-001, SR-SCHEMA-001) and compound IDs of
# arbitrary depth (SR-CTL-LQR-001, SR-DSN-WL-001, SR-DOC-CERT-PKG-DALB-001).
# Prefix length 2..12 covers SCHEMA (6), DSN-STAB-style compound parts,
# and standard-name segments that embed version digits like MILSTD882E
# (10), STANAG4404 (10). The (?:-SEG){0,4} bound allows up to 4 middle
# segments before the final numeric suffix — covers existing 1-2-segment
# IDs and the 3+ -segment Wave C doc-typed SRs and the compliance-
# standards SRs (SR-CMP-MILSTD882E-001, SR-CMP-STANAG4404-001, etc.).
_SR_ATOM = r"SR-[A-Z]{2,12}(?:-[A-Z0-9]{2,12}){0,4}-\d{3}"
REQ_PATTERN = re.compile(rf"@req\s+({_SR_ATOM}(?:\s*,\s*{_SR_ATOM})*)")


def find_repo_root() -> Path:
    """Walk up from this script to find the repo root (contains PROGRESS.md)."""
    p = Path(__file__).resolve().parent
    while p != p.parent:
        if (p / "PROGRESS.md").exists():
            return p
        p = p.parent
    # Fallback
    return Path(__file__).resolve().parent.parent


def scan_file(filepath: Path) -> list[dict[str, Any]]:
    """Return list of {sr, file, line} dicts found in one file."""
    results: list[dict[str, Any]] = []
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return results
    for lineno, line in enumerate(text.splitlines(), 1):
        # finditer so multiple @req tags on the same line are all picked up.
        for m in REQ_PATTERN.finditer(line):
            srs = [s.strip() for s in m.group(1).split(",")]
            for sr in srs:
                results.append({"sr": sr, "file": str(filepath), "line": lineno})
    return results


def scan_tree(root: Path) -> list[dict[str, Any]]:
    """Scan all relevant files under SCAN_DIRS."""
    all_hits: list[dict[str, Any]] = []
    for rel_dir in SCAN_DIRS:
        d = root / rel_dir
        if not d.is_dir():
            continue
        for dirpath, _dirnames, filenames in os.walk(d):
            for fn in filenames:
                fp = Path(dirpath) / fn
                if fp.suffix in EXTENSIONS:
                    all_hits.extend(scan_file(fp))
    return all_hits


def _is_test_path(rel_path: str) -> bool:
    """Classify a repo-relative path as test-vs-code.

    Only true matches:
      - Path component `tests/` or `test/` (e.g., `core_cpp/tests/foo.cpp`).
      - Path component `e2e/` (Playwright suite).
      - Filename `test_<name>.{py,cpp}` or `<name>_test.{py,cpp}`.
      - Filename `<name>.spec.{ts,tsx,js,jsx}` (Playwright/Jest pattern).

    Counter-examples (production files that previously got mis-classified
    when the heuristic was a substring match for "spec"):
      - `core_cpp/include/jihad/schema/universal_spec.hpp`  (POD types)
      - `core_cpp/include/jihad/design/design_spec.hpp`     (data types)
      - `web/src/composers/draftToSpec.ts`                  (UI helper)
    """
    p = rel_path.replace("\\", "/").lower()
    parts = p.split("/")
    if "tests" in parts or "test" in parts or "e2e" in parts:
        return True
    fname = parts[-1] if parts else ""
    if fname.startswith("test_"):
        return True
    stem = fname.rsplit(".", 1)[0]
    if stem.endswith("_test"):
        return True
    # Playwright / Jest convention: `<name>.spec.<ext>`.
    if any(fname.endswith(suffix) for suffix in (".spec.ts", ".spec.tsx",
                                                  ".spec.js", ".spec.jsx")):
        return True
    return False


def build_manifest(hits: list[dict[str, Any]]) -> dict[str, dict[str, list]]:
    """Group hits by SR, splitting into 'code' vs 'test' locations."""
    manifest: dict[str, dict[str, list]] = {}
    for h in hits:
        sr = h["sr"]
        if sr not in manifest:
            manifest[sr] = {"code": [], "test": []}
        loc = {"file": h["file"], "line": h["line"]}
        if _is_test_path(h["file"]):
            manifest[sr]["test"].append(loc)
        else:
            manifest[sr]["code"].append(loc)
    return manifest


def load_srs_ids(srs_path: Path) -> set[str]:
    """Extract SR IDs from SRS.yaml (simple regex, no yaml dep required).

    Pattern matches the same shapes as `REQ_PATTERN`: flat IDs (SR-PER-001)
    plus 4-segment compound IDs (SR-CTL-LQR-001, SR-DSN-WL-001).
    """
    text = srs_path.read_text(encoding="utf-8")
    return set(re.findall(_SR_ATOM, text))


def main() -> int:
    parser = argparse.ArgumentParser(description="JIHAD Requirement Scanner")
    parser.add_argument("--json", metavar="FILE", help="Write JSON manifest to FILE")
    parser.add_argument("--check", metavar="SRS_YAML", help="Check against SRS.yaml; exit 1 on orphans")
    args = parser.parse_args()

    root = find_repo_root()
    hits = scan_tree(root)
    manifest = build_manifest(hits)

    # Summary
    total_srs = len(manifest)
    total_hits = len(hits)
    code_only = sum(1 for v in manifest.values() if v["code"] and not v["test"])
    test_only = sum(1 for v in manifest.values() if v["test"] and not v["code"])
    both = sum(1 for v in manifest.values() if v["code"] and v["test"])

    print(f"[req_scanner] Scanned {total_hits} @req tags across {total_srs} unique SRs.")
    print(f"  code+test: {both}  |  code-only: {code_only}  |  test-only: {test_only}")

    # Write JSON
    if args.json:
        out_path = Path(args.json)
        out_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"  Manifest written to {out_path}")

    # Check mode
    if args.check:
        srs_path = Path(args.check)
        if not srs_path.is_absolute():
            srs_path = root / srs_path
        srs_ids = load_srs_ids(srs_path)
        orphan_no_code = sorted(sr for sr in srs_ids if sr not in manifest or not manifest[sr]["code"])
        orphan_no_test = sorted(sr for sr in srs_ids if sr not in manifest or not manifest[sr]["test"])

        if orphan_no_code:
            print(f"\n  ⚠ SRs with NO code tag ({len(orphan_no_code)}):")
            for sr in orphan_no_code:
                print(f"    {sr}")

        if orphan_no_test:
            print(f"\n  ⚠ SRs with NO test tag ({len(orphan_no_test)}):")
            for sr in orphan_no_test:
                print(f"    {sr}")

        if orphan_no_code or orphan_no_test:
            print(f"\n  FAIL: {len(orphan_no_code)} SRs lack code, {len(orphan_no_test)} SRs lack tests.")
            return 1
        else:
            print("\n  PASS: All SRs have both code and test tags.")
            return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
