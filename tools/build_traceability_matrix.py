#!/usr/bin/env python3
"""Tier 1.9 — Test Traceability Matrix builder.

The project's DO-178C evidence strategy requires every software
requirement (SR) to have a documented forward + reverse traceability
link.  This tool inventories that project contract; its ``@req``
annotations are not, by themselves, a certification finding:

    SR-id  ←→  test_file(s)  ←→  component_file(s)

This tool harvests three sources of truth and emits a single
canonical YAML the cert reviewer (and the Vue dashboard) consume:

  1. ``docs/system/SRS.yaml`` — the authoritative SR list. Every
     entry already declares ``test_file`` + ``component`` text — but
     these are aspirational fields, NOT verified.

  2. Source-tree scan for ``@req SR-XXX`` annotations across
     ``core_cpp/`` + ``embedded/`` + ``py_glue/`` + ``shared/``.
     This is the **reverse traceability** ground truth: which actual
     code files claim to implement which SR.

  3. Test-tree scan for ``@req SR-XXX`` annotations in the same
     subtrees. Tests are how DO-178C §6.4.4 closes the verification
     loop — without a test claiming the SR, the SR is unverified.

The output is ``docs/system/traceability_matrix.yaml`` containing,
per SR:

  - ``id`` — SR-XXX
  - ``dal`` — A/B/C/D
  - ``test_file_declared``  → from SRS.yaml
  - ``test_file_actual``    → ``@req`` annotations in tests
  - ``component_declared``  → from SRS.yaml
  - ``component_actual``    → ``@req`` annotations in source
  - ``status``              → one of:
        ``traced``         — actual tests + actual components found
        ``test_missing``   — no test annotation references this SR
        ``component_missing``
        ``orphan``         — no test AND no component
  - ``verification`` — DO-178C verification level (test/review/analysis)
  - ``severity_score``  — int (DAL-A unverified = 100, DAL-D = 10)

The tool emits a non-zero exit code when any DAL ≥ B SR is in
``orphan`` or ``test_missing`` state — this lets CI fail loudly
when the traceability invariant breaks.

Usage:
    python3 tools/build_traceability_matrix.py
        [--write]   write the YAML; default is dry-run + summary
        [--check]   compare generated YAML with the committed artifact
        [--strict]  exit non-zero on any DAL >= B gap
        [--format yaml|json|markdown]

@req SR-TRACEABILITY-001
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[1]
SRS_FILE = ROOT / "docs" / "system" / "SRS.yaml"
OUT_FILE = ROOT / "docs" / "system" / "traceability_matrix.yaml"
BASELINE_FILE = ROOT / "docs" / "system" / "TRACEABILITY_GAP_BASELINE.yaml"

# Source roots — what counts as "production code" vs "test code"
SRC_ROOTS = [
    ROOT / "core_cpp" / "include",
    ROOT / "core_cpp" / "src",
    ROOT / "embedded",
    ROOT / "py_glue" / "m13_py",
    ROOT / "shared",
    ROOT / "tools",
    ROOT / "apps",
    ROOT / "web" / "src",
    ROOT / "docs" / "system",
]

TEST_ROOTS = [
    ROOT / "core_cpp" / "tests",
    ROOT / "embedded" / "tests",
    ROOT / "embedded",
    ROOT / "py_glue" / "tests",
    ROOT / "tools" / "tests",
    ROOT / "web" / "src",
    ROOT / "web" / "tests",
    ROOT / "web" / "e2e",
]

# Source extensions to scan
SRC_EXTENSIONS = {
    ".c", ".cc", ".cpp", ".h", ".hpp", ".json", ".md", ".mjs", ".py",
    ".ts", ".tsx", ".vue", ".yaml", ".yml",
}

# Examples use ``REQ`` instead of the live marker so this scanner does not
# trace its own documentation examples:
#   // REQ SR-EXAMPLE-001
#   #  REQ SR-EXAMPLE-002
RE_REQ_CLAUSE = re.compile(r"@req\b([^\r\n]*)")
RE_SR_ID = re.compile(r"\bSR-[A-Z0-9_-]+\b")
PLACEHOLDER_ID_PARTS = {"FOO", "XXX"}

TEST_DIR_NAMES = {"test", "tests", "__tests__", "e2e"}
TEST_NAME_RE = re.compile(
    r"(?:^test_|_test\.|\.test\.|\.spec\.|_spec\.)",
    re.IGNORECASE,
)


class SrsValidationError(ValueError):
    """The authoritative SRS cannot be represented without data loss."""


class TraceabilityBaselineError(ValueError):
    """The live gap inventory differs from the exact ratchet baseline."""


def _display_path(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class SrEntry:
    sr_id: str
    dal: str = "C"                       # default if missing
    category: str = ""
    phase: str = ""
    verification: str = ""
    test_file_declared: list[str] = field(default_factory=list)
    component_declared: list[str] = field(default_factory=list)
    test_file_actual: list[str] = field(default_factory=list)
    component_actual: list[str] = field(default_factory=list)

    @property
    def has_actual_test(self) -> bool:
        return len(self.test_file_actual) > 0

    @property
    def has_actual_component(self) -> bool:
        return len(self.component_actual) > 0

    @property
    def status(self) -> str:
        if not self.has_actual_test and not self.has_actual_component:
            return "orphan"
        if not self.has_actual_test:
            return "test_missing"
        if not self.has_actual_component:
            return "component_missing"
        return "traced"

    @property
    def severity_score(self) -> int:
        """Higher = worse. 100 = unverified DAL-A; 0 = traced anything."""
        if self.status == "traced":
            return 0
        weights = {"A": 100, "B": 60, "C": 25, "D": 10}
        gap_factor = {
            "orphan":            1.0,
            "test_missing":      0.7,   # implementation exists; just need test
            "component_missing": 0.4,   # test exists; not yet wired to SUT
        }.get(self.status, 0.0)
        return int(weights.get(self.dal, 25) * gap_factor)


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def load_srs(path: Path) -> dict[str, SrEntry]:
    """Parse SRS.yaml into id-keyed SrEntry dict.

    Falls back to a minimal regex-based parser if PyYAML is unavailable
    (rare, but build_do178c_mapping.py also takes this fallback).
    """
    if yaml is None:
        return _load_srs_regex(path)

    with path.open("r", encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    entries: dict[str, SrEntry] = {}
    duplicate_ids: list[str] = []

    # SRS.yaml top-level shape: top-level keys carry SR lists in lists.
    # We harvest every dict that has both 'id' and 'dal' (or just 'id'
    # if dal missing — defaults to C).
    def walk(node: Any) -> Iterable[dict[str, Any]]:
        if isinstance(node, dict):
            if "id" in node and isinstance(node["id"], str) and node["id"].startswith("SR-"):
                yield node
            for v in node.values():
                yield from walk(v)
        elif isinstance(node, list):
            for v in node:
                yield from walk(v)

    for raw in walk(doc):
        sr_id = raw["id"]
        if sr_id in entries:
            duplicate_ids.append(sr_id)
            continue
        dal = (raw.get("dal") or "C").upper()
        entries[sr_id] = SrEntry(
            sr_id            = sr_id,
            dal              = dal,
            category         = raw.get("category", ""),
            phase            = raw.get("phase", ""),
            verification     = raw.get("verification", ""),
            test_file_declared = _split_paths(raw.get("test_file", "")),
            component_declared = _split_paths(raw.get("component", "")),
        )
    if duplicate_ids:
        duplicates = ", ".join(sorted(set(duplicate_ids)))
        raise SrsValidationError(
            f"duplicate requirement id(s) in {_display_path(path)}: {duplicates}"
        )
    return entries


def _split_paths(text: str | None) -> list[str]:
    if not text:
        return []
    return [
        p.strip()
        for p in re.split(r"[+,;\s]+", text)
        if p.strip()
    ]


def _load_srs_regex(path: Path) -> dict[str, SrEntry]:
    """Minimal fallback parser when PyYAML is missing."""
    out: dict[str, SrEntry] = {}
    text = path.read_text(encoding="utf-8")
    for m in re.finditer(r"^\s*-\s*id:\s*(SR-[A-Z0-9_-]+)", text, re.MULTILINE):
        sr_id = m.group(1)
        if sr_id in out:
            raise SrsValidationError(
                f"duplicate requirement id in {_display_path(path)}: {sr_id}"
            )
        out[sr_id] = SrEntry(sr_id=sr_id, dal="C")
    return out


def _is_test_path(path: Path) -> bool:
    """Classify tests by path/name, independently of the traversal root."""
    rel = path.relative_to(ROOT)
    if any(part.lower() in TEST_DIR_NAMES for part in rel.parts[:-1]):
        return True
    return TEST_NAME_RE.search(rel.name) is not None


def _req_ids_in_text(text: str) -> set[str]:
    """Return every SR id in each @req clause, not only the first id."""
    found: set[str] = set()
    for clause in RE_REQ_CLAUSE.findall(text):
        found.update(
            sr_id for sr_id in RE_SR_ID.findall(clause)
            if not (set(sr_id.split("-")) & PLACEHOLDER_ID_PARTS)
        )
    return found


def scan_for_reqs(roots: list[Path], *, tests: bool) -> dict[str, set[str]]:
    """Returns sr_id → set of relative file paths that contain `@req sr_id`."""
    hits: dict[str, set[str]] = defaultdict(set)
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            # skip build artifacts
            dirnames[:] = [
                d for d in dirnames
                if d not in {
                    "build", "node_modules", "__pycache__", ".git",
                    "RULES", "SESSION_ARCHIVE",
                }
            ]
            for name in filenames:
                ext = Path(name).suffix.lower()
                if ext not in SRC_EXTENSIONS:
                    continue
                fpath = Path(dirpath) / name
                if fpath == SRS_FILE:
                    continue
                if _is_test_path(fpath) != tests:
                    continue
                try:
                    text = fpath.read_text(encoding="utf-8", errors="ignore")
                except (OSError, UnicodeDecodeError):
                    continue
                for sr_id in _req_ids_in_text(text):
                    rel = fpath.relative_to(ROOT).as_posix()
                    hits[sr_id].add(rel)
    return hits


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def build_matrix() -> tuple[dict[str, SrEntry], dict[str, Any]]:
    if not SRS_FILE.is_file():
        raise SystemExit(f"FATAL: SRS file not found: {SRS_FILE}")

    entries = load_srs(SRS_FILE)
    src_hits  = scan_for_reqs(SRC_ROOTS, tests=False)
    test_hits = scan_for_reqs(TEST_ROOTS, tests=True)

    # Cross-reference: pick up @req mentions found ONLY in source/test
    # subtrees but not present in SRS.yaml — these are orphan files
    # claiming a non-existent SR (regression: typo in @req tag).
    all_referenced: set[str] = set(src_hits) | set(test_hits)
    declared = set(entries)
    orphan_refs: list[dict[str, Any]] = []
    for unknown in sorted(all_referenced - declared):
        orphan_refs.append({
            "sr_id":   unknown,
            "in_src":  sorted(src_hits.get(unknown, set())),
            "in_test": sorted(test_hits.get(unknown, set())),
        })

    # Attach scan results back to entries.
    for sr_id, entry in entries.items():
        entry.test_file_actual  = sorted(test_hits.get(sr_id, set()))
        entry.component_actual  = sorted(src_hits.get(sr_id, set()))

    # Aggregate stats.
    by_status: dict[str, list[str]] = defaultdict(list)
    by_dal_status: dict[tuple[str, str], int] = defaultdict(int)
    for entry in entries.values():
        by_status[entry.status].append(entry.sr_id)
        by_dal_status[(entry.dal, entry.status)] += 1

    summary = {
        "schema_version": "jihad.traceability-matrix.v1",
        "total_srs":      len(entries),
        "by_status":      {k: len(v) for k, v in by_status.items()},
        "by_dal_status":  {f"{d}/{s}": c for (d, s), c in sorted(by_dal_status.items())},
        "orphan_refs":    orphan_refs,
    }
    return entries, summary


def emit_yaml(entries: dict[str, SrEntry], summary: dict[str, Any]) -> str:
    rows = [
        {
            "id":                  e.sr_id,
            "dal":                 e.dal,
            "category":            e.category,
            "phase":               e.phase,
            "verification":        e.verification,
            "status":              e.status,
            "severity_score":      e.severity_score,
            "test_file_declared":  e.test_file_declared,
            "test_file_actual":    e.test_file_actual,
            "component_declared":  e.component_declared,
            "component_actual":    e.component_actual,
        }
        for e in sorted(entries.values(), key=lambda x: x.sr_id)
    ]
    doc = {
        "schema_version": "jihad.traceability-matrix.v1",
        "summary":        summary,
        "rows":           rows,
    }
    if yaml is not None:
        return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=200)
    return json.dumps(doc, indent=2, ensure_ascii=False)


def emit_json(entries: dict[str, SrEntry], summary: dict[str, Any]) -> str:
    rows = [
        {
            "id":                  e.sr_id,
            "dal":                 e.dal,
            "category":            e.category,
            "phase":               e.phase,
            "verification":        e.verification,
            "status":              e.status,
            "severity_score":      e.severity_score,
            "test_file_declared":  e.test_file_declared,
            "test_file_actual":    e.test_file_actual,
            "component_declared":  e.component_declared,
            "component_actual":    e.component_actual,
        }
        for e in sorted(entries.values(), key=lambda x: x.sr_id)
    ]
    return json.dumps({
        "schema_version": "jihad.traceability-matrix.v1",
        "summary":        summary,
        "rows":           rows,
    }, indent=2, ensure_ascii=False)


def emit_markdown(entries: dict[str, SrEntry], summary: dict[str, Any]) -> str:
    lines = ["# JIHAD Test Traceability Matrix (Tier 1.9)\n",
             f"Total SRs: **{summary['total_srs']}**\n"]
    lines.append("## Summary\n")
    lines.append("| status | count |")
    lines.append("|---|---|")
    for k, v in sorted(summary["by_status"].items()):
        lines.append(f"| {k} | {v} |")
    lines.append("\n## Per-DAL gap breakdown\n")
    lines.append("| DAL | status | count |")
    lines.append("|---|---|---|")
    for k, v in sorted(summary["by_dal_status"].items()):
        lines.append(f"| {k} | {v} |")
    if summary["orphan_refs"]:
        lines.append("\n## ⚠️ Orphan @req references (typo'd SR ids)\n")
        for o in summary["orphan_refs"]:
            lines.append(f"- `{o['sr_id']}` — src: {o['in_src']}, test: {o['in_test']}")
    lines.append("\n## Per-SR rows\n")
    lines.append("| SR | DAL | status | severity | tests | components |")
    lines.append("|---|---|---|---|---|---|")
    for e in sorted(entries.values(), key=lambda x: -x.severity_score):
        if e.severity_score == 0 and e.status == "traced":
            continue   # collapse noise; show only gaps + the worst
        lines.append(
            f"| {e.sr_id} | {e.dal} | {e.status} | {e.severity_score} | "
            f"{len(e.test_file_actual)} | {len(e.component_actual)} |"
        )
    return "\n".join(lines) + "\n"


def _missing_dimensions(entry: SrEntry) -> list[str]:
    missing: list[str] = []
    if not entry.has_actual_component:
        missing.append("component")
    if not entry.has_actual_test:
        missing.append("test")
    return missing


def live_baseline_payload(
    entries: dict[str, SrEntry], summary: dict[str, Any]
) -> dict[str, Any]:
    """Build the exact debt identity checked by the no-growth ratchet."""
    gaps = {
        sr_id: _missing_dimensions(entry)
        for sr_id, entry in sorted(entries.items())
        if entry.dal in {"A", "B"} and entry.status != "traced"
    }
    orphan_refs = sorted(row["sr_id"] for row in summary["orphan_refs"])
    return {
        "schema_version": "jihad.traceability-gap-baseline.v1",
        "policy": "exact_identity_no_growth",
        "gaps": gaps,
        "orphan_refs": orphan_refs,
    }


def check_gap_baseline(
    entries: dict[str, SrEntry],
    summary: dict[str, Any],
    baseline_path: Path = BASELINE_FILE,
) -> None:
    if yaml is None:
        raise TraceabilityBaselineError("PyYAML is required for baseline checking")
    if not baseline_path.is_file():
        raise TraceabilityBaselineError(f"missing baseline: {_display_path(baseline_path)}")
    baseline = yaml.safe_load(baseline_path.read_text(encoding="utf-8")) or {}
    if baseline.get("schema_version") != "jihad.traceability-gap-baseline.v1":
        raise TraceabilityBaselineError("unsupported or missing baseline schema_version")
    expected = live_baseline_payload(entries, summary)
    expected_gaps = expected["gaps"]
    stored_gaps = baseline.get("gaps")
    stored_orphans = baseline.get("orphan_refs")
    if not isinstance(stored_gaps, dict) or not isinstance(stored_orphans, list):
        raise TraceabilityBaselineError("baseline gaps/orphan_refs have invalid types")

    messages: list[str] = []
    if stored_gaps != expected_gaps:
        stored_ids = set(stored_gaps)
        live_ids = set(expected_gaps)
        if live_ids - stored_ids:
            messages.append("new gaps=" + ",".join(sorted(live_ids - stored_ids)))
        if stored_ids - live_ids:
            messages.append(
                "closed gaps still in baseline=" + ",".join(sorted(stored_ids - live_ids))
            )
        changed = sorted(
            sr_id for sr_id in stored_ids & live_ids
            if stored_gaps[sr_id] != expected_gaps[sr_id]
        )
        if changed:
            messages.append("changed gap dimensions=" + ",".join(changed))

    live_orphans = expected["orphan_refs"]
    if stored_orphans != live_orphans:
        stored_set = set(stored_orphans)
        live_set = set(live_orphans)
        if live_set - stored_set:
            messages.append("new orphan refs=" + ",".join(sorted(live_set - stored_set)))
        if stored_set - live_set:
            messages.append(
                "resolved orphan refs still in baseline="
                + ",".join(sorted(stored_set - live_set))
            )
        if len(stored_orphans) != len(stored_set):
            messages.append("duplicate orphan refs in baseline")

    if messages:
        raise TraceabilityBaselineError("; ".join(messages))


def main() -> int:
    ap = argparse.ArgumentParser()
    output_mode = ap.add_mutually_exclusive_group()
    output_mode.add_argument("--write", action="store_true",
                             help="write traceability_matrix.yaml; default is dry-run")
    output_mode.add_argument("--check", action="store_true",
                             help="fail if traceability_matrix.yaml differs from generated YAML")
    output_mode.add_argument(
        "--write-baseline",
        action="store_true",
        help="replace the exact traceability debt baseline after explicit review",
    )
    ap.add_argument("--strict", action="store_true",
                    help="exit 1 if any DAL >= B SR has status != traced")
    ap.add_argument("--ratchet", action="store_true",
                    help="enforce exact DAL A/B gap + orphan-ref baseline")
    ap.add_argument("--format", choices=["yaml", "json", "markdown"],
                    default="yaml")
    args = ap.parse_args()

    try:
        entries, summary = build_matrix()
    except SrsValidationError as exc:
        sys.stderr.write(f"[traceability] FATAL: {exc}\n")
        return 2

    if args.format == "yaml":
        body = emit_yaml(entries, summary)
    elif args.format == "json":
        body = emit_json(entries, summary)
    else:
        body = emit_markdown(entries, summary)

    if (args.write or args.check or args.write_baseline) and args.format != "yaml":
        ap.error("--write/--check/--write-baseline require --format yaml")

    if args.write:
        OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
        OUT_FILE.write_text(body, encoding="utf-8")
        sys.stderr.write(f"wrote {OUT_FILE.relative_to(ROOT)}\n")
    elif args.check:
        if not OUT_FILE.is_file():
            sys.stderr.write(f"[traceability] CHECK FAIL: missing {OUT_FILE.relative_to(ROOT)}\n")
            return 1
        if OUT_FILE.read_text(encoding="utf-8") != body:
            sys.stderr.write(
                "[traceability] CHECK FAIL: generated matrix differs from "
                f"{OUT_FILE.relative_to(ROOT)}; run with --write\n"
            )
            return 1
        sys.stderr.write("[traceability] matrix is fresh\n")
    elif args.write_baseline:
        if yaml is None:
            sys.stderr.write("[traceability] FATAL: PyYAML is required\n")
            return 2
        baseline_body = yaml.safe_dump(
            live_baseline_payload(entries, summary),
            sort_keys=False,
            allow_unicode=True,
            width=200,
        )
        BASELINE_FILE.write_text(baseline_body, encoding="utf-8")
        sys.stderr.write(f"wrote {BASELINE_FILE.relative_to(ROOT)}\n")
    else:
        sys.stdout.write(body)

    # Summary to stderr.
    sys.stderr.write(
        f"\n[traceability] total={summary['total_srs']} "
        f"traced={summary['by_status'].get('traced', 0)} "
        f"orphan={summary['by_status'].get('orphan', 0)} "
        f"test_missing={summary['by_status'].get('test_missing', 0)} "
        f"component_missing={summary['by_status'].get('component_missing', 0)} "
        f"orphan_refs={len(summary['orphan_refs'])}\n"
    )

    if args.ratchet:
        try:
            check_gap_baseline(entries, summary)
        except TraceabilityBaselineError as exc:
            sys.stderr.write(f"[traceability] RATCHET FAIL: {exc}\n")
            return 1
        sys.stderr.write("[traceability] gap ratchet is unchanged\n")

    if args.strict:
        bad = [
            e for e in entries.values()
            if e.dal in ("A", "B") and e.status != "traced"
        ]
        if bad:
            sys.stderr.write(
                f"[traceability] STRICT FAIL: {len(bad)} DAL>=B SR(s) not traced:\n"
            )
            for e in sorted(bad, key=lambda x: -x.severity_score)[:20]:
                sys.stderr.write(f"  {e.sr_id} ({e.dal}) — {e.status}\n")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
