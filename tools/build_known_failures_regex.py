#!/usr/bin/env python3
"""J-R7.7.6 — Build ctest --exclude-regex from KNOWN_TEST_FAILURES.yaml.

The 2026-05-19 CI audit established that `ctest --test-dir core_cpp/build`
had never run on GitHub Actions. Local baseline surfaced 14 real-bug
failures across 4 groups (see `docs/system/KNOWN_TEST_FAILURES.yaml`).

This tool emits a `ctest -E` compatible regex that skips exactly the
listed entries so CI can run the remaining 2420 tests immediately while
the 14 are triaged in J-R7.7.6.1..6.4. When a group is fixed the
entries are deleted and the regex shrinks — no shell pipeline edits
needed.

Modes:
  --emit-regex   (default) print the regex to stdout, suitable for
                 `ctest --test-dir core_cpp/build -E "$(python3 ...)"`.
  --check        exit 1 if any test listed here is missing from the
                 build directory (drift guard — entry refers to a
                 nonexistent test).
  --report       JSON dump of the parsed entries + computed regex.

Exit codes:
  0 — success
  1 — drift detected (--check mode)
  2 — schema / parse error

@req SR-CI-CORE-CPP-001
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover
    print("error: pyyaml not installed", file=sys.stderr)
    sys.exit(2)

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "docs" / "system" / "KNOWN_TEST_FAILURES.yaml"


def load_entries() -> list[dict[str, Any]]:
    if not REGISTRY.exists():
        return []
    raw = yaml.safe_load(REGISTRY.read_text(encoding="utf-8")) or {}
    entries = raw.get("entries") or []
    if not isinstance(entries, list):
        print(f"error: 'entries' is not a list in {REGISTRY}", file=sys.stderr)
        sys.exit(2)
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            print(f"error: entry {i} is not a mapping", file=sys.stderr)
            sys.exit(2)
        for required in ("id", "test_name", "group", "root_cause"):
            if required not in entry:
                print(
                    f"error: entry {i} ({entry.get('id', '?')}) "
                    f"missing required field '{required}'",
                    file=sys.stderr,
                )
                sys.exit(2)
    return entries


def build_regex(entries: list[dict[str, Any]]) -> str:
    """Build an alternation regex matching every test_name exactly.

    ctest uses POSIX extended regex (BRE-ish with `-E`). We anchor
    each entry with `^name$` and join with `|`. Empty list → empty
    regex which ctest treats as "exclude nothing".
    """
    if not entries:
        return ""
    parts = [re.escape(entry["test_name"]) for entry in entries]
    # ctest -E uses the regex against the test name; anchor with ^...$
    return "^(" + "|".join(parts) + ")$"


def list_built_tests(build_dir: Path) -> set[str]:
    """Ask ctest for the live set of test names in the build dir."""
    if not build_dir.exists():
        return set()
    try:
        out = subprocess.check_output(
            ["ctest", "--test-dir", str(build_dir), "-N"],
            stderr=subprocess.STDOUT,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        print(f"error: ctest -N failed: {exc.output}", file=sys.stderr)
        sys.exit(2)
    names: set[str] = set()
    for line in out.splitlines():
        # ctest -N format: "  Test  #123: TestSuite.TestName"
        m = re.match(r"\s+Test\s+#\d+:\s+(\S+)", line)
        if m:
            names.add(m.group(1))
    return names


def check_drift(entries: list[dict[str, Any]]) -> int:
    build_dir = ROOT / "core_cpp" / "build"
    live_tests = list_built_tests(build_dir)
    if not live_tests:
        # No build dir yet — drift check is a no-op.
        print(
            "note: core_cpp/build not configured; "
            "run `cmake -S core_cpp -B core_cpp/build -GNinja "
            "-DJIHAD_BUILD_TESTS=ON` first.",
            file=sys.stderr,
        )
        return 0
    missing = [e for e in entries if e["test_name"] not in live_tests]
    if not missing:
        print(f"OK: all {len(entries)} known-failure entries map to live tests.")
        return 0
    print(
        f"FAIL: {len(missing)} entry(ies) in {REGISTRY.name} reference "
        "tests that are not in the build:",
        file=sys.stderr,
    )
    for entry in missing:
        print(
            f"  - {entry['id']}: {entry['test_name']} "
            f"({entry.get('source_file', '?')})",
            file=sys.stderr,
        )
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--emit-regex", action="store_true", default=True, help="print the ctest -E regex")
    group.add_argument("--check", action="store_true", help="drift check against core_cpp/build")
    group.add_argument("--report", action="store_true", help="JSON dump")
    args = parser.parse_args(argv)

    entries = load_entries()

    if args.check:
        return check_drift(entries)

    if args.report:
        payload = {
            "schema_version": 1,
            "count": len(entries),
            "regex": build_regex(entries),
            "by_group": {},
            "entries": entries,
        }
        for entry in entries:
            payload["by_group"].setdefault(entry["group"], 0)
            payload["by_group"][entry["group"]] += 1
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0

    # default: emit the regex on stdout (single line, no trailing newline)
    sys.stdout.write(build_regex(entries))
    return 0


if __name__ == "__main__":
    sys.exit(main())
