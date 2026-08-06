#!/usr/bin/env python3
"""Certification Evidence Summary Tool.

Aggregates SRs, test coverage, source classification, algorithm reach,
mock debt, and compliance data into a structured report.

Modes:
  --report   Human-readable Markdown summary to stdout
  --json     Machine-readable JSON to stdout
  --check    Exit 0 if no mandatory gaps, exit 1 otherwise

@req SR-CERT-SUMMARY-001
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt

REPO_ROOT = Path(__file__).resolve().parent.parent

VALID_CATEGORIES = frozenset(["flight_essential", "flight_optional", "design_only"])
CATEGORY_RE = re.compile(
    r"^\s*//\s*CATEGORY:\s*(flight_essential|flight_optional|design_only)\s*$",
    re.IGNORECASE,
)
MAX_HEADER_LINES = 30

COMPLIANCE_STANDARDS = [
    "AIAA G-077",
    "DO-178C",
    "MIL-STD-882E",
    "Traceability",
]


def _load_yaml(path: Path) -> Any:
    import yaml

    if not path.is_file():
        return None
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def collect_sr_summary(repo: Path) -> dict[str, Any]:
    data = _load_yaml(repo / "docs" / "system" / "SRS.yaml")
    if data is None or "requirements" not in data:
        return {
            "found": False,
            "total": 0,
            "by_dal": {},
            "by_verification": {},
            "gaps": [],
        }

    reqs = data["requirements"]
    total = len(reqs)
    by_dal: dict[str, int] = {}
    by_verification: dict[str, int] = {}
    verified_by_dal: dict[str, int] = {}
    gaps: list[dict[str, str]] = []

    for sr in reqs:
        dal = str(sr.get("dal", "?"))
        by_dal[dal] = by_dal.get(dal, 0) + 1

        v_method = sr.get("verification", "none")
        by_verification[v_method] = by_verification.get(v_method, 0) + 1

        has_test = bool(sr.get("test_file"))
        if has_test:
            verified_by_dal[dal] = verified_by_dal.get(dal, 0) + 1

        if not sr.get("verification"):
            gaps.append({
                "id": sr.get("id", "?"),
                "reason": "missing verification method",
                "dal": dal,
            })
        elif dal in ("A", "B") and not has_test:
            gaps.append({
                "id": sr.get("id", "?"),
                "reason": f"DAL {dal} without test_file reference",
                "dal": dal,
            })

    return {
        "found": True,
        "total": total,
        "by_dal": dict(sorted(by_dal.items())),
        "by_verification": dict(sorted(by_verification.items())),
        "verified_by_dal": dict(sorted(verified_by_dal.items())),
        "gaps": gaps,
    }


def _count_files(pattern: str, base: Path) -> int:
    return len(list(base.glob(pattern)))


def collect_test_summary(repo: Path) -> dict[str, Any]:
    cpp = _count_files("tests/test_*.cpp", repo / "core_cpp")
    python = _count_files("tests/test_*.py", repo / "py_glue")
    vitest = _count_files("src/**/*.spec.ts", repo / "web")
    playwright = _count_files("e2e/*.spec.ts", repo / "web")
    prop = _count_files("tests/property/test_*.py", repo / "py_glue")

    return {
        "cpp_gtest": cpp,
        "python_pytest": python,
        "vitest": vitest,
        "playwright": playwright,
        "property": prop,
        "total_files": cpp + python + vitest + playwright,
    }


def collect_source_classification(repo: Path) -> dict[str, Any]:
    src_dir = repo / "core_cpp" / "src"
    if not src_dir.is_dir():
        return {"found": False, "total": 0, "by_category": {}, "missing": 0, "gaps": []}

    by_cat: dict[str, int] = {}
    missing: list[str] = []
    total = 0

    for cpp in sorted(src_dir.rglob("*.cpp")):
        total += 1
        found = False
        try:
            lines = cpp.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            missing.append(str(cpp.relative_to(repo)))
            continue

        for line in lines[:MAX_HEADER_LINES]:
            m = CATEGORY_RE.match(line)
            if m:
                cat = m.group(1).lower()
                by_cat[cat] = by_cat.get(cat, 0) + 1
                found = True
                break
        if not found:
            missing.append(str(cpp.relative_to(repo)))

    return {
        "found": True,
        "total": total,
        "by_category": dict(sorted(by_cat.items())),
        "missing": len(missing),
        "gaps": missing,
    }


def collect_algorithm_reach(repo: Path) -> dict[str, Any]:
    data = _load_yaml(repo / "docs" / "system" / "ALGORITHM_REACH.yaml")
    if data is None:
        return {"found": False, "wired": 0, "orphan": 0, "exception": 0, "total": 0, "orphan_ids": []}

    summary = data.get("summary", {})
    orphan_ids = [
        e["id"]
        for e in data.get("entries", [])
        if e.get("status") == "orphan"
    ]
    return {
        "found": True,
        "wired": summary.get("wired", 0),
        "orphan": summary.get("orphan", 0),
        "exception": summary.get("exception", 0),
        "total": data.get("total", 0),
        "orphan_ids": orphan_ids,
    }


def collect_mock_debt(repo: Path) -> dict[str, Any]:
    path = repo / "docs" / "system" / "MOCK_DEBT.yaml"
    if not path.is_file():
        return {"found": False, "total": 0, "open": 0, "without_remove_by_session": [], "dal_a_mocks": []}
    data = load_mock_debt(path, include_archive=True)

    entries = data.get("active_entries", [])
    all_entries = entries + data.get("archive_entries", [])
    without_session: list[str] = []
    dal_a: list[str] = []
    for e in entries:
        eid = e.get("id", "?")
        if not e.get("remove_by_session"):
            without_session.append(eid)
        if str(e.get("dal", "")).upper() == "A":
            dal_a.append(eid)

    return {
        "found": True,
        "total": len(all_entries),
        "open": len(entries),
        "without_remove_by_session": without_session,
        "dal_a_mocks": dal_a,
    }


def collect_compliance(repo: Path) -> dict[str, Any]:
    server_dir = repo / "py_glue" / "m13_py" / "server"
    compliance_file = server_dir / "compliance.py"
    found_standards: list[str] = []

    if compliance_file.is_file():
        content = compliance_file.read_text(encoding="utf-8", errors="replace")
        for std in COMPLIANCE_STANDARDS:
            pattern = std.lower().replace("-", "").replace(" ", "")
            normalised = content.lower().replace("-", "").replace(" ", "")
            if pattern in normalised:
                found_standards.append(std)

    return {
        "endpoint_exists": compliance_file.is_file(),
        "standards_covered": found_standards,
        "standards_expected": COMPLIANCE_STANDARDS,
    }


def compute_readiness(
    sr: dict[str, Any],
    reach: dict[str, Any],
    mock: dict[str, Any],
    source: dict[str, Any],
) -> str:
    dal_ab_gaps = [g for g in sr.get("gaps", []) if g.get("dal") in ("A", "B")]
    orphans_without_plan = reach.get("orphan", 0) > 0
    mocks_no_session = len(mock.get("without_remove_by_session", []))
    dal_a_mocks = len(mock.get("dal_a_mocks", []))

    if dal_ab_gaps or (dal_a_mocks > 0 and mocks_no_session > 0):
        return "RED"

    minor_gaps = len(sr.get("gaps", [])) - len(dal_ab_gaps)
    if minor_gaps > 0 or orphans_without_plan or source.get("missing", 0) > 0:
        return "YELLOW"

    return "GREEN"


def build_summary(repo: Path) -> dict[str, Any]:
    sr = collect_sr_summary(repo)
    tests = collect_test_summary(repo)
    source = collect_source_classification(repo)
    reach = collect_algorithm_reach(repo)
    mock = collect_mock_debt(repo)
    compliance = collect_compliance(repo)
    readiness = compute_readiness(sr, reach, mock, source)

    all_gaps: list[str] = []
    for g in sr.get("gaps", []):
        all_gaps.append(f"{g['id']} (DAL {g['dal']}): {g['reason']}")
    for oid in reach.get("orphan_ids", []):
        all_gaps.append(f"Algorithm orphan: {oid}")
    for mid in mock.get("without_remove_by_session", []):
        all_gaps.append(f"Mock without remove_by_session: {mid}")

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "readiness": readiness,
        "sr_summary": sr,
        "test_summary": tests,
        "source_summary": source,
        "algorithm_reach": reach,
        "mock_debt": mock,
        "compliance": compliance,
        "gaps": all_gaps,
    }


READINESS_EMOJI = {"GREEN": "\U0001f7e2", "YELLOW": "\U0001f7e1", "RED": "\U0001f534"}


def _dal_table(sr: dict[str, Any]) -> str:
    lines = [
        "| DAL | Count | With test_file | Gap |",
        "|-----|-------|----------------|-----|",
    ]
    verified = sr.get("verified_by_dal", {})
    for dal in ("A", "B", "C", "D"):
        count = sr["by_dal"].get(dal, 0)
        v = verified.get(dal, 0)
        gap = count - v
        lines.append(f"| {dal}   | {count:<5} | {v:<14} | {gap:<3} |")
    other = {k: v for k, v in sr["by_dal"].items() if k not in ("A", "B", "C", "D")}
    for dal, count in sorted(other.items()):
        v = verified.get(dal, 0)
        lines.append(f"| {dal:<3} | {count:<5} | {v:<14} | {count - v:<3} |")
    return "\n".join(lines)


def format_report(summary: dict[str, Any]) -> str:
    r = summary["readiness"]
    emoji = READINESS_EMOJI.get(r, "")
    parts = [
        f"# JIHAD Certification Evidence Summary",
        f"Generated: {summary['generated_at']}",
        "",
        f"## Overall Readiness: {emoji} {r}",
        "",
    ]

    sr = summary["sr_summary"]
    parts.append("## 1. System Requirements (SRS.yaml)")
    if sr.get("found"):
        parts.append(f"Total SRs: **{sr['total']}**\n")
        parts.append(_dal_table(sr))
        parts.append(f"\nVerification methods: {sr['by_verification']}")
    else:
        parts.append("SRS.yaml not found.")
    parts.append("")

    ts = summary["test_summary"]
    parts.extend([
        "## 2. Test Coverage",
        "| Category        | Files |",
        "|-----------------|-------|",
        f"| C++ (GTest)     | {ts['cpp_gtest']:<5} |",
        f"| Python (pytest) | {ts['python_pytest']:<5} |",
        f"| Vitest          | {ts['vitest']:<5} |",
        f"| Playwright      | {ts['playwright']:<5} |",
        f"| Property tests  | {ts['property']:<5} |",
        f"| **Total files** | **{ts['total_files']}** |",
        "",
    ])

    src = summary["source_summary"]
    parts.append("## 3. Source Classification")
    if src.get("found"):
        parts.append(f"Total .cpp files: **{src['total']}**\n")
        for cat, cnt in src["by_category"].items():
            parts.append(f"- `{cat}`: {cnt}")
        parts.append(f"- Missing CATEGORY header: **{src['missing']}**")
    else:
        parts.append("core_cpp/src/ not found.")
    parts.append("")

    ar = summary["algorithm_reach"]
    parts.append("## 4. Algorithm Reach")
    if ar.get("found"):
        parts.append(f"Total: {ar['total']} | Wired: {ar['wired']} "
                      f"| Orphan: {ar['orphan']} | Exception: {ar['exception']}")
        if ar["orphan_ids"]:
            parts.append("\nOrphans:")
            for oid in ar["orphan_ids"]:
                parts.append(f"  - {oid}")
    else:
        parts.append("ALGORITHM_REACH.yaml not found.")
    parts.append("")

    md = summary["mock_debt"]
    parts.append("## 5. Mock Debt")
    if md.get("found"):
        parts.append(f"Open mocks: **{md['open']}**")
        if md["without_remove_by_session"]:
            parts.append(f"Without remove_by_session: {md['without_remove_by_session']}")
        parts.append(f"DAL-A mocks: {len(md['dal_a_mocks'])}")
    else:
        parts.append("MOCK_DEBT.yaml not found.")
    parts.append("")

    comp = summary["compliance"]
    parts.append("## 6. Compliance Dashboard")
    parts.append(f"Endpoint exists: {'yes' if comp['endpoint_exists'] else 'no'}")
    parts.append(f"Standards covered: {comp['standards_covered']}")
    parts.append("")

    gaps = summary["gaps"]
    parts.append("## 7. Gaps & Actions Required")
    if gaps:
        for g in gaps:
            parts.append(f"- [ ] {g}")
    else:
        parts.append("No gaps found.")
    parts.append("")

    return "\n".join(parts)


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Certification Evidence Summary Tool (SR-CERT-SUMMARY-001)",
    )
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--report", action="store_true", help="Markdown summary to stdout")
    mode.add_argument("--json", action="store_true", help="JSON summary to stdout")
    mode.add_argument("--check", action="store_true", help="Exit 0 if no mandatory gaps")
    p.add_argument("--repo-root", type=str, default=None,
                   help="Override repo root (default: auto-detect)")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    repo = Path(args.repo_root) if args.repo_root else REPO_ROOT

    summary = build_summary(repo)

    if args.report:
        sys.stdout.write(format_report(summary) + "\n")
        return 0

    if args.json:
        out = dict(summary)
        if "source_summary" in out:
            src = dict(out["source_summary"])
            src.pop("gaps", None)
            out["source_summary"] = src
        sys.stdout.write(json.dumps(out, indent=2, sort_keys=False) + "\n")
        return 0

    if args.check:
        dal_ab_gaps = [
            g for g in summary["sr_summary"].get("gaps", [])
            if g.get("dal") in ("A", "B")
        ]
        orphan_count = summary["algorithm_reach"].get("orphan", 0)
        mocks_no_session = summary["mock_debt"].get("without_remove_by_session", [])

        issues: list[str] = []
        if dal_ab_gaps:
            issues.append(f"{len(dal_ab_gaps)} DAL-A/B SR(s) with gaps")
        if orphan_count > 0:
            issues.append(f"{orphan_count} orphan algorithm(s)")
        if mocks_no_session:
            issues.append(f"{len(mocks_no_session)} mock(s) without remove_by_session")

        if issues:
            sys.stderr.write("CERT CHECK FAILED:\n")
            for issue in issues:
                sys.stderr.write(f"  - {issue}\n")
            return 1

        sys.stdout.write(
            f"\u2705 Certification check passed. "
            f"Readiness: {summary['readiness']}\n"
        )
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
