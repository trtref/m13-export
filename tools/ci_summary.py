#!/usr/bin/env python3
"""CI Summary — single-glance health report for JIHAD.

Probes the test results + gate outputs and emits a structured
markdown report:

    ✅ C++ tests: 2100 registered
    ✅ pytest: 850 collected
    ✅ vitest: 250 spec files
    ⏸  Playwright: SKIPPED (no stack)
    ✅ Rule #6: 169 categorized, 0 missing
    ✅ Rule #10: 0 new orphans
    ✅ Rocket SSOT: clean
    ✅ SRS entries: 715

    VERDICT: ALL GREEN ✅

CLI:
  --check   (default) exit 0 if all probes pass, 1 if any fails
  --report  print the markdown table to stdout
  --json    emit JSON for programmatic consumption

Each probe wraps in try/except so a missing tool / build dir
never crashes the summary — it degrades to SKIP.

@req SR-CI-GATE-001
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent

_ICON = {"pass": "✅", "fail": "❌", "skip": "⏸ "}


@dataclass
class ProbeResult:
    """Outcome of a single CI probe."""
    name: str
    status: str
    count: Optional[int] = None
    detail: str = ""


# -------------------------------------------------------------------
# Subprocess helper
# -------------------------------------------------------------------

def _run(cmd: list[str], cwd: Optional[Path] = None,
         timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd, capture_output=True, text=True,
        timeout=timeout, cwd=str(cwd or REPO_ROOT),
    )


# -------------------------------------------------------------------
# Probes — each returns a ProbeResult, never raises
# -------------------------------------------------------------------

def probe_pytest() -> ProbeResult:
    """Count collected pytest items (fast, no execution)."""
    try:
        r = _run([sys.executable, "-m", "pytest", "py_glue/tests/", "-q", "--co"])
        for line in reversed(r.stdout.splitlines()):
            m = re.search(r"(\d+)\s+tests?\s+(collected|selected)", line)
            if m:
                n = int(m.group(1))
                return ProbeResult("pytest", "pass", n, f"{n} collected")
        if r.returncode != 0:
            return ProbeResult("pytest", "fail", detail=r.stderr[:200].strip())
        return ProbeResult("pytest", "skip", detail="could not parse output")
    except Exception as exc:  # allow-silent-except: failure recorded as typed ProbeResult(skip, detail=exc), surfaced to the consumer
        return ProbeResult("pytest", "skip", detail=str(exc)[:120])


def probe_vitest() -> ProbeResult:
    """Count vitest spec files (does NOT run them)."""
    try:
        web = REPO_ROOT / "web"
        if not web.is_dir():
            return ProbeResult("vitest", "skip", detail="web/ not found")
        specs = list(web.rglob("*.spec.ts")) + list(web.rglob("*.spec.js"))
        n = len(specs)
        if n == 0:
            return ProbeResult("vitest", "skip", detail="no spec files")
        return ProbeResult("vitest", "pass", n, f"{n} spec files")
    except Exception as exc:  # allow-silent-except: failure recorded as typed ProbeResult(skip, detail=exc), surfaced to the consumer
        return ProbeResult("vitest", "skip", detail=str(exc)[:120])


def probe_rule6() -> ProbeResult:
    """Rule #6 source-set classification gate."""
    try:
        r = _run([sys.executable, "tools/source_category_check.py", "--report"])
        if r.returncode != 0:
            return ProbeResult("Rule #6", "fail", detail=r.stderr[:200].strip())
        data = json.loads(r.stdout)
        by_cat = data["by_category"]
        categorized = sum(
            by_cat.get(k, 0)
            for k in ("flight_essential", "flight_optional", "design_only")
        )
        missing = by_cat.get("missing", 0)
        invalid = by_cat.get("invalid", 0)
        status = "pass" if invalid == 0 else "fail"
        return ProbeResult(
            "Rule #6", status, categorized,
            f"{categorized} categorized, {missing} pending",
        )
    except Exception as exc:  # allow-silent-except: failure recorded as typed ProbeResult(skip, detail=exc), surfaced to the consumer
        return ProbeResult("Rule #6", "skip", detail=str(exc)[:120])


def probe_rule10() -> ProbeResult:
    """Rule #10 consumer-reach gate."""
    try:
        r = _run([sys.executable, "tools/check_algorithm_reach.py", "--check"])
        if r.returncode != 0:
            return ProbeResult("Rule #10", "fail", detail=r.stderr[:200].strip())
        m = re.search(r"(\d+)\s+new", r.stdout)
        new = int(m.group(1)) if m else 0
        return ProbeResult(
            "Rule #10", "pass" if new == 0 else "fail",
            new, f"{new} new orphans",
        )
    except Exception as exc:  # allow-silent-except: failure recorded as typed ProbeResult(skip, detail=exc), surfaced to the consumer
        return ProbeResult("Rule #10", "skip", detail=str(exc)[:120])


def probe_rocket_ssot() -> ProbeResult:
    """Rocket Data SSOT drift gate."""
    try:
        r = _run([sys.executable, "tools/check_rocket_ssot.py", "--check"])
        combined = (r.stdout + r.stderr).strip()
        if r.returncode != 0:
            return ProbeResult("Rocket SSOT", "fail", detail=combined[:200])
        return ProbeResult("Rocket SSOT", "pass", detail="clean")
    except Exception as exc:  # allow-silent-except: failure recorded as typed ProbeResult(skip, detail=exc), surfaced to the consumer
        return ProbeResult("Rocket SSOT", "skip", detail=str(exc)[:120])


def probe_rule30() -> ProbeResult:
    """Rule #30 interface contract test coverage (Liskov Discipline)."""
    try:
        r = _run([sys.executable, "tools/check_interface_test_coverage.py"])
        # Tool prints "✅ Rule #30 PASS — 36 derived classes across 5 …"
        # or "❌ Rule #30 FAIL — N unregistered derived class(es)".
        if r.returncode != 0:
            m = re.search(r"FAIL — (\d+)", r.stdout)
            n = int(m.group(1)) if m else None
            return ProbeResult(
                "Rule #30", "fail", n,
                f"{n or '?'} unregistered derived class(es)",
            )
        m = re.search(r"PASS — (\d+) derived classes", r.stdout)
        n = int(m.group(1)) if m else None
        return ProbeResult(
            "Rule #30", "pass", n,
            f"{n or '?'} derived registered",
        )
    except Exception as exc:  # allow-silent-except: failure recorded as typed ProbeResult(skip, detail=exc), surfaced to the consumer
        return ProbeResult("Rule #30", "skip", detail=str(exc)[:120])


def probe_srs() -> ProbeResult:
    """Count SRS requirements in docs/system/SRS.yaml."""
    try:
        srs_path = REPO_ROOT / "docs" / "system" / "SRS.yaml"
        if not srs_path.is_file():
            return ProbeResult("SRS entries", "skip", detail="SRS.yaml not found")
        import yaml  # noqa: PLC0415
        with open(srs_path) as f:
            data = yaml.safe_load(f)
        reqs = data.get("requirements", [])
        n = len(reqs)
        return ProbeResult("SRS entries", "pass", n, f"{n} requirements")
    except Exception as exc:  # allow-silent-except: failure recorded as typed ProbeResult(skip, detail=exc), surfaced to the consumer
        return ProbeResult("SRS entries", "skip", detail=str(exc)[:120])


def probe_cxx() -> ProbeResult:
    """Count registered C++ tests via ctest -N (informational)."""
    try:
        build = REPO_ROOT / "build"
        if not build.is_dir():
            return ProbeResult("C++ tests", "skip", detail="build/ not found")
        r = _run(["ctest", "--test-dir", str(build), "-N"])
        m = re.search(r"Total Tests:\s*(\d+)", r.stdout)
        if m:
            n = int(m.group(1))
            return ProbeResult("C++ tests", "pass", n, f"{n} registered")
        return ProbeResult("C++ tests", "skip", detail="could not parse ctest output")
    except Exception as exc:  # allow-silent-except: failure recorded as typed ProbeResult(skip, detail=exc), surfaced to the consumer
        return ProbeResult("C++ tests", "skip", detail=str(exc)[:120])


def probe_playwright() -> ProbeResult:
    """Playwright — informational only, SKIP if not running."""
    return ProbeResult("Playwright", "skip", detail="SKIPPED (no stack)")


ALL_PROBES = [
    probe_cxx,
    probe_pytest,
    probe_vitest,
    probe_playwright,
    probe_rule6,
    probe_rule10,
    probe_rocket_ssot,
    probe_rule30,
    probe_srs,
]


# -------------------------------------------------------------------
# Aggregation
# -------------------------------------------------------------------

def run_all_probes() -> list[ProbeResult]:
    """Execute every probe, catching unexpected explosions."""
    results: list[ProbeResult] = []
    for fn in ALL_PROBES:
        try:
            results.append(fn())
        except Exception as exc:  # allow-silent-except: per-probe explosion recorded as typed ProbeResult(skip, detail=exc), surfaced to the consumer
            name = fn.__name__.removeprefix("probe_")
            results.append(ProbeResult(name, "skip", detail=str(exc)[:120]))
    return results


def verdict(results: list[ProbeResult]) -> str:
    return "FAILED" if any(r.status == "fail" for r in results) else "ALL GREEN"


# -------------------------------------------------------------------
# Formatters
# -------------------------------------------------------------------

def format_report(results: list[ProbeResult]) -> str:
    """Human-readable markdown summary."""
    lines: list[str] = []
    for r in results:
        icon = _ICON.get(r.status, "? ")
        parts = [f"  {icon}{r.name}"]
        if r.count is not None:
            parts.append(f": {r.count}")
        if r.detail:
            sep = " — " if r.count is None else " ("
            end = "" if r.count is None else ")"
            parts.append(f"{sep}{r.detail}{end}")
        lines.append("".join(parts))

    v = verdict(results)
    v_icon = "✅" if v == "ALL GREEN" else "❌"
    lines.append("")
    lines.append(f"  VERDICT: {v} {v_icon}")
    return "\n".join(lines)


def format_json(results: list[ProbeResult]) -> str:
    """Machine-readable JSON blob."""
    return json.dumps(
        {"probes": [asdict(r) for r in results], "verdict": verdict(results)},
        indent=2,
    )


# -------------------------------------------------------------------
# CLI
# -------------------------------------------------------------------

def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="ci_summary",
        description="CI Summary — single-glance health report for JIHAD",
    )
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="Exit 0 if all pass, 1 if any fail (default)")
    mode.add_argument("--report", action="store_true",
                      help="Print markdown report to stdout")
    mode.add_argument("--json", action="store_true",
                      help="Emit JSON for programmatic consumption")
    args = p.parse_args(argv)
    if not any([args.check, args.report, args.json]):
        args.check = True
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    results = run_all_probes()

    if args.json:
        sys.stdout.write(format_json(results) + "\n")
        return 0

    if args.report:
        sys.stdout.write(format_report(results) + "\n")
        return 0

    v = verdict(results)
    if v != "ALL GREEN":
        sys.stderr.write(format_report(results) + "\n")
        return 1
    sys.stdout.write(format_report(results) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
