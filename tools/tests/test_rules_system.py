#!/usr/bin/env python3
"""Smoke tests for the rules extraction + context map system.

Verifies:
  1. All 100 rules extracted (or close to it; #69 + #97 may be missing for known reasons)
  2. Every rule file is non-empty + starts with the canonical header
  3. rules_for_paths.py returns rule files that actually exist
  4. The always-load rules (#11, #13, #15, #20) appear for every input
  5. Index generator produces output for every rule file

Run: python3 tools/tests/test_rules_system.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
RULES_DIR = ROOT / "docs" / "system" / "RULES"
TOOLS = ROOT / "tools"

PASS = "\033[32mPASS\033[0m"
FAIL = "\033[31mFAIL\033[0m"
INFO = "\033[36mINFO\033[0m"

failures: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    mark = PASS if ok else FAIL
    line = f"  [{mark}] {label}"
    if detail:
        line += f" — {detail}"
    print(line)
    if not ok:
        failures.append(label)


def run(script: str, *args: str) -> tuple[int, str]:
    r = subprocess.run(
        ["python3", str(TOOLS / script), *args],
        capture_output=True, text=True,
    )
    return r.returncode, r.stdout + r.stderr


print(f"\n{INFO} Rules system smoke tests\n")


# ─── 1. Rule files exist + non-empty ─────────────────────────────────────────
rule_files = sorted(RULES_DIR.glob("rule_*.md"))
check(
    "rule files count",
    len(rule_files) >= 98,
    f"found {len(rule_files)} files (expected ~98-100)",
)

empty_files = [f.name for f in rule_files if f.stat().st_size < 200]
check("no empty rule files", not empty_files,
      f"empty: {empty_files}" if empty_files else "")


# ─── 2. Canonical header on every rule file ──────────────────────────────────
bad_headers = []
for f in rule_files:
    first_lines = f.read_text(encoding="utf-8").splitlines()[:5]
    if not any(
        "Canonical detailed rule for selective loading" in line
        for line in first_lines
    ):
        bad_headers.append(f.name)
check("every rule file has canonical header",
      not bad_headers,
      f"missing header: {bad_headers[:3]}" if bad_headers else "")


# ─── 3. rules_for_paths.py works + returns existing files ───────────────────
code, out = run("rules_for_paths.py", "py_glue/m13_py/server/burn.py")
returned_files = [
    line.strip() for line in out.splitlines() if line.strip().startswith("docs/")
]
missing = [f for f in returned_files if not (ROOT / f).exists()]
check("rules_for_paths returns existing files", code == 0 and not missing,
      f"missing: {missing[:3]}" if missing else f"returned {len(returned_files)} files")


# ─── 4. Always-load rules appear everywhere ──────────────────────────────────
always_rules = {11, 13, 15, 20}
test_paths = [
    "py_glue/m13_py/server/burn.py",
    "web/src/views/stage4/Page44Cinema.vue",
    "core_cpp/src/nav/ekf15.cpp",
    "embedded/drivers/imu/bmi088/bmi088_driver.cpp",
    "tools/check_catalog_integrity.py",
    "docs/system/MOCK_DEBT.yaml",
]
for tp in test_paths:
    _, out = run("rules_for_paths.py", tp)
    # extract rule numbers from returned file paths
    nums = set()
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("docs/"):
            continue
        # rule_NN_slug.md → NN
        import re
        m = re.search(r"rule_(\d+)_", line)
        if m:
            nums.add(int(m.group(1)))
    missing_always = always_rules - nums
    check(f"always-load rules for {tp}",
          not missing_always,
          f"missing: {missing_always}" if missing_always else f"{len(nums)} rules")


# ─── 5. Index generator produces output for every rule ──────────────────────
code, out = run("build_rules_index.py")
rule_lines = [line for line in out.splitlines() if line.startswith("- **Rule #")]
check("index covers every rule file",
      len(rule_lines) == len(rule_files),
      f"index {len(rule_lines)} vs files {len(rule_files)}")


# ─── 6. AGENTS.md references the new structure ──────────────────────────────
agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
check("AGENTS.md mentions docs/system/RULES/",
      "docs/system/RULES/" in agents)
check("AGENTS.md mentions rules_for_paths.py",
      "rules_for_paths.py" in agents)
check("AGENTS.md mentions _CONTEXT_MAP.yaml",
      "_CONTEXT_MAP.yaml" in agents)
check("AGENTS.md has the AUTO-GENERATED marker",
      "BEGIN AUTO-GENERATED RULES INDEX" in agents)


# ─── 7. Backup intact ───────────────────────────────────────────────────────
bak = ROOT / "AGENTS.md.bak"
check("AGENTS.md.bak backup exists",
      bak.exists() and bak.stat().st_size > 1_000_000,
      f"{bak.stat().st_size} bytes")


# ─── Summary ────────────────────────────────────────────────────────────────
print(f"\n{INFO} Summary")
if failures:
    print(f"  [{FAIL}] {len(failures)} failure(s):")
    for f in failures:
        print(f"      • {f}")
else:
    print(f"  [{PASS}] all checks green")


def test_rules_system_smoke() -> None:
    """Pytest entrypoint: fail when any smoke check failed.

    Importing this module runs the same checks as the CLI; this test simply
    asserts that ``failures`` stayed empty.
    """

    assert not failures, f"rules system smoke failures: {failures!r}"


if __name__ == "__main__":
    # Preserve CLI behavior (non-zero exit on failure, zero on success).
    if failures:
        sys.exit(1)
    sys.exit(0)
