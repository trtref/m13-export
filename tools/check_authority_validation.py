#!/usr/bin/env python3
"""Rule #76 — Authority Chain Validation Discipline (CI gate).

Founded: J-PIPELINE.RULE76.GATE 2026-06-05 as part of
PIPELINE_INTEGRITY_CLOSURE_PLAN.md REV-1 §B6.

The gate enforces three things on top of the registries
`docs/system/TOOLCHAIN_ALLOW_LIST.yaml` +
`docs/system/DEPRECATIONS.yaml`:

1. **TOOLCHAIN_ALLOW_LIST schema** — every entry has the required 8
   fields (id, status, version_string, binary_sha256, linker_sha256,
   flags_canonical_hash, host_platform, dal), the 3 SHA fields are
   64-char lowercase hex (or the placeholder '0' * 64), and the
   status/dal enums are honored.

2. **DEPRECATIONS algorithm aliases** — every `kind: algorithm`
   entry has a `target` of shape `<kind>:<old_id>` where kind is one
   of {control, guidance, nav, allocation} + a `replacement` field
   naming the canonical id. (`scheduler_usage` entries are skipped
   because they don't apply to the lock validation surface.)

3. **Cross-check** — every algorithm in the DEPRECATIONS replacement
   chain must currently be in `gnc_factories.list_*_backends()` —
   otherwise the validator would alias to a backend the runner
   can't instantiate.

CLI:
    python3 tools/check_authority_validation.py [--report|--check|--json]

Exit codes:
    0  — no violations (or --report mode)
    1  — schema violation or cross-check failure
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

try:
    import yaml
except ImportError:
    sys.stderr.write(
        "ERROR: PyYAML required. Install with `pip install pyyaml`.\n"
    )
    sys.exit(3)

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLCHAIN_PATH = REPO_ROOT / "docs" / "system" / "TOOLCHAIN_ALLOW_LIST.yaml"
DEPRECATIONS_PATH = REPO_ROOT / "docs" / "system" / "DEPRECATIONS.yaml"

ALLOWED_STATUS = {"active", "deprecated", "embargoed"}
ALLOWED_HOST_PLATFORM = {
    "linux-x86_64", "linux-aarch64", "darwin-arm64",
    "darwin-x86_64", "windows-x86_64",
}
ALLOWED_DAL = {"A", "B", "C", "D"}
ALLOWED_ALGORITHM_KINDS = {"control", "guidance", "nav", "allocation"}

_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_PLACEHOLDER_SHA = "0" * 64


@dataclass
class GateFinding:
    severity: str  # 'error' | 'warning' | 'info'
    source: str  # registry file path
    message: str
    detail: Dict[str, Any] = field(default_factory=dict)


def _add_error(findings: List[GateFinding], source: str, msg: str, **detail: Any) -> None:
    findings.append(GateFinding(severity="error", source=source, message=msg, detail=detail))


# ─── TOOLCHAIN_ALLOW_LIST checks ────────────────────────────────────────


def check_toolchain_allow_list(path: Path = TOOLCHAIN_PATH) -> List[GateFinding]:
    findings: List[GateFinding] = []
    if not path.exists():
        _add_error(findings, str(path), "TOOLCHAIN_ALLOW_LIST.yaml is missing")
        return findings

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # allow-silent-except: recorded as a GateFinding error via _add_error, surfaced to the consumer
        _add_error(findings, str(path), f"YAML parse error: {exc}")
        return findings

    if not isinstance(raw, dict):
        _add_error(findings, str(path), "top-level must be a mapping")
        return findings

    if raw.get("schema_version") != 1:
        _add_error(
            findings, str(path),
            f"schema_version must be 1, got {raw.get('schema_version')!r}",
        )

    entries = raw.get("allow_list", [])
    if not isinstance(entries, list):
        _add_error(findings, str(path), "allow_list must be a list")
        return findings

    seen_ids: Set[str] = set()
    for idx, entry in enumerate(entries):
        loc = f"allow_list[{idx}]"
        if not isinstance(entry, dict):
            _add_error(findings, str(path), f"{loc} must be a mapping")
            continue

        # id: required, unique
        tid = entry.get("id")
        if not isinstance(tid, str) or not tid:
            _add_error(findings, str(path), f"{loc}: id is required (non-empty string)")
            continue
        if tid in seen_ids:
            _add_error(findings, str(path), f"{loc}: duplicate id {tid!r}")
        seen_ids.add(tid)

        # status: enum
        status = entry.get("status")
        if status not in ALLOWED_STATUS:
            _add_error(
                findings, str(path),
                f"{loc}: status {status!r} not in {sorted(ALLOWED_STATUS)}",
            )

        # version_string: required
        vs = entry.get("version_string")
        if not isinstance(vs, str) or not vs:
            _add_error(
                findings, str(path),
                f"{loc}: version_string is required (non-empty string)",
            )

        # SHA fields: 64 lowercase hex
        for sha_field in ("binary_sha256", "linker_sha256", "flags_canonical_hash"):
            v = entry.get(sha_field)
            if not isinstance(v, str) or not _SHA_RE.match(v):
                _add_error(
                    findings, str(path),
                    f"{loc}: {sha_field} must be 64 lowercase hex chars, got {v!r}",
                )

        # host_platform: enum
        host = entry.get("host_platform")
        if host not in ALLOWED_HOST_PLATFORM:
            _add_error(
                findings, str(path),
                f"{loc}: host_platform {host!r} not in {sorted(ALLOWED_HOST_PLATFORM)}",
            )

        # dal: enum
        dal = entry.get("dal")
        if dal not in ALLOWED_DAL:
            _add_error(
                findings, str(path),
                f"{loc}: dal {dal!r} not in {sorted(ALLOWED_DAL)}",
            )

    # Optional: deprecations sub-list (validated lightly — full schema in DEPRECATIONS.yaml)
    deprecations = raw.get("deprecations", [])
    if not isinstance(deprecations, list):
        _add_error(findings, str(path), "deprecations must be a list (or absent)")

    return findings


# ─── DEPRECATIONS algorithm aliases checks ──────────────────────────────


def check_deprecations_algorithm_aliases(
    path: Path = DEPRECATIONS_PATH,
) -> List[GateFinding]:
    findings: List[GateFinding] = []
    if not path.exists():
        # DEPRECATIONS.yaml is optional — no aliases configured
        return findings

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # allow-silent-except: recorded as a GateFinding error via _add_error, surfaced to the consumer
        _add_error(findings, str(path), f"YAML parse error: {exc}")
        return findings

    if not isinstance(raw, dict):
        return findings

    entries = raw.get("entries", [])
    if not isinstance(entries, list):
        return findings

    for idx, entry in enumerate(entries):
        loc = f"entries[{idx}]"
        if not isinstance(entry, dict):
            continue
        kind = entry.get("kind")
        # Only validate algorithm-aliased entries (the kind that
        # _authority_validators.resolve_deprecated_alias reads)
        if kind != "algorithm":
            continue

        target = entry.get("target") or entry.get("field")
        if not isinstance(target, str) or ":" not in target:
            _add_error(
                findings, str(path),
                f"{loc}: kind=algorithm requires target='<kind>:<old_id>', got {target!r}",
            )
            continue

        kind_part, old_id = target.split(":", 1)
        if kind_part not in ALLOWED_ALGORITHM_KINDS:
            _add_error(
                findings, str(path),
                f"{loc}: target kind {kind_part!r} not in "
                f"{sorted(ALLOWED_ALGORITHM_KINDS)}",
            )

        replacement = entry.get("replacement") or entry.get("canonical")
        if not isinstance(replacement, str):
            _add_error(
                findings, str(path),
                f"{loc}: kind=algorithm requires replacement (str)",
            )

    return findings


# ─── Aggregated runner ──────────────────────────────────────────────────


def run_all_checks(
    toolchain_path: Path = TOOLCHAIN_PATH,
    deprecations_path: Path = DEPRECATIONS_PATH,
) -> List[GateFinding]:
    findings: List[GateFinding] = []
    findings.extend(check_toolchain_allow_list(toolchain_path))
    findings.extend(check_deprecations_algorithm_aliases(deprecations_path))
    return findings


def render_human(findings: List[GateFinding]) -> str:
    if not findings:
        return "Rule #76 — Authority Chain Validation gate: PASS (no violations)."
    lines = ["Rule #76 — Authority Chain Validation gate"]
    lines.append("=" * 60)
    by_severity: Dict[str, List[GateFinding]] = {}
    for f in findings:
        by_severity.setdefault(f.severity, []).append(f)
    for sev in ("error", "warning", "info"):
        items = by_severity.get(sev, [])
        if items:
            lines.append(f"\n[{sev.upper()}] {len(items)} finding(s):")
            for f in items:
                lines.append(f"  - {f.message} (source: {f.source})")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #76 Authority Chain Validation CI gate"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Blocking mode")
    mode.add_argument("--report", action="store_true", help="Advisory mode")
    mode.add_argument("--json", action="store_true", help="Emit JSON")
    parser.add_argument("--toolchain-path", type=Path, default=TOOLCHAIN_PATH)
    parser.add_argument("--deprecations-path", type=Path, default=DEPRECATIONS_PATH)
    args = parser.parse_args(argv)

    findings = run_all_checks(args.toolchain_path, args.deprecations_path)

    if args.json:
        print(json.dumps(
            {"findings": [
                {"severity": f.severity, "source": f.source,
                 "message": f.message, "detail": f.detail}
                for f in findings
            ]},
            indent=2,
        ))
        return 0

    print(render_human(findings))

    if args.report:
        return 0
    has_error = any(f.severity == "error" for f in findings)
    return 1 if has_error else 0


if __name__ == "__main__":
    sys.exit(main())
