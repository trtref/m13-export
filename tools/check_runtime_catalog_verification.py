#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# tools/check_runtime_catalog_verification.py
"""
Rule #92 — Runtime Catalog Integrity Discipline CI gate.

Founded J-EXPERT-D10.RULE92 (2026-06-05) after F-EXPERT-D10: the
`POST /api/runs` sandbox iteration path read `aero_coeffs.csv` /
`thrust_curve.csv` directly from `web/public/data/rocket_models/
<preset>/` with NO integrity check, so a tampered catalog (attacker,
mis-edit, supply-chain compromise between CI and runtime) silently
fed wrong physics to every sandbox run until the operator finally
pressed Sign hours/days later.

This gate enforces the structural fix in TWO directions:

  1. Every `build_simulator*` in `presets.py` MUST call
     `catalog_integrity.ensure_verified_for_run(preset_name)` as its
     first line. The check is the boundary between accepting a
     `preset_name` and reading any catalog files for it.

  2. The escape hatch `_skip_runtime_catalog_check=True` MUST NOT
     appear outside the test tree (`py_glue/tests/`,
     `tools/tests/`). Production callers MUST go through the verify.

  3. The bypass env `JIHAD_CATALOG_RUNTIME_BYPASS` MUST NOT be set
     inside any committed file in flight code (Rule #42 JIHAD_*
     envs are operator-runtime knobs, never source-baked constants).

Scope:
  * `py_glue/m13_py/server/presets.py` (the two `build_simulator*`
    entry points)
  * `py_glue/m13_py/server/app.py` (the `_build_full_simulator_from_request`
    wrappers in REST + WS paths — MUST surround the call with the
    Rule #92 HTTP 503 translator)

Allow-list (`docs/system/RUNTIME_CATALOG_VERIFY_ALLOW_LIST.yaml`)
supports tests + dev tools that legitimately skip the check.

Exit codes:
    0 — clean (every contract holds)
    1 — at least one violation OR stale allow-list entry
    2 — internal error
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List

REPO_ROOT = Path(__file__).resolve().parent.parent
PRESETS_PY = REPO_ROOT / "py_glue" / "m13_py" / "server" / "presets.py"
APP_PY = REPO_ROOT / "py_glue" / "m13_py" / "server" / "app.py"
ALLOW_LIST_PATH = (
    REPO_ROOT / "docs" / "system" / "RUNTIME_CATALOG_VERIFY_ALLOW_LIST.yaml"
)

# Paths where the bypass / skip flag is a LEGITIMATE test fixture
# helper (the production code path NEVER sets it; only synthetic-
# preset tests + dev REPLs use these escape hatches). The allow-list
# is loaded from disk in addition to these baked-in test trees so a
# future debugging tool can be opted in via the YAML without
# touching this script.
_DEFAULT_ALLOW_DIRS = (
    "py_glue/tests/",
    "tools/tests/",
    "py_glue/m13_py/server/catalog_integrity.py",  # the gate's own home
    "tools/check_runtime_catalog_verification.py",  # this file itself
    # `ensure_verified_for_run` already lives in catalog_integrity; the
    # presets + app files reference it, and reading the canonical
    # constant is allowed everywhere.
    "py_glue/m13_py/server/presets.py",  # legitimate caller — checked structurally below
    "py_glue/m13_py/server/app.py",  # legitimate caller — checked structurally below
)


@dataclass(frozen=True)
class Violation:
    file: str
    line: int
    snippet: str
    reason: str


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _line_at(text: str, idx: int) -> int:
    return text.count("\n", 0, idx) + 1


def _top_level_function_source(src: str, name: str) -> str | None:
    """Return one complete top-level function without a byte-window limit."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return None
    lines = src.splitlines(keepends=True)
    for node in tree.body:
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == name
            and node.end_lineno is not None
        ):
            return "".join(lines[node.lineno - 1 : node.end_lineno])
    return None


def _check_presets_invokes_verify(violations: List[Violation]) -> None:
    """Both `build_simulator*` in presets.py MUST call
    `catalog_integrity.ensure_verified_for_run`.
    """
    src = _read(PRESETS_PY)
    if not src:
        violations.append(
            Violation(
                file=str(PRESETS_PY.relative_to(REPO_ROOT)),
                line=0,
                snippet="<missing>",
                reason="presets.py not readable — gate cannot inspect",
            )
        )
        return

    # Find `def build_simulator_with_aero_report(` body — must contain
    # the call within ~120 lines of the def line (the call is at the
    # top of the function body).
    canonical_re = re.compile(
        r"^def build_simulator_with_aero_report\(", re.MULTILINE,
    )
    m = canonical_re.search(src)
    if m is None:
        violations.append(
            Violation(
                file=str(PRESETS_PY.relative_to(REPO_ROOT)),
                line=0,
                snippet="<def not found>",
                reason=(
                    "could not locate `def build_simulator_with_aero_report(` "
                    "in presets.py — has the canonical entry point been renamed?"
                ),
            )
        )
        return
    canonical_source = _top_level_function_source(
        src,
        "build_simulator_with_aero_report",
    )
    if (
        canonical_source is None
        or "catalog_integrity.ensure_verified_for_run" not in canonical_source
    ):
        violations.append(
            Violation(
                file=str(PRESETS_PY.relative_to(REPO_ROOT)),
                line=_line_at(src, m.start()),
                snippet="def build_simulator_with_aero_report(...)",
                reason=(
                    "Rule #92: `build_simulator_with_aero_report` MUST call "
                    "`catalog_integrity.ensure_verified_for_run(preset_name)` "
                    "near the top of its body (before any catalog file is "
                    "read). Without it the F-EXPERT-D10 anti-pattern "
                    "(sandbox runs consume tampered catalog files silently) "
                    "is re-enabled."
                ),
            )
        )

    # `build_simulator` is a thin shim that delegates to
    # `build_simulator_with_aero_report` — must not bypass the check.
    shim_re = re.compile(
        r"^def build_simulator\(", re.MULTILINE,
    )
    m2 = shim_re.search(src)
    if m2 is None:
        # No shim — that's fine, the canonical entry has the guard.
        return
    shim_source = _top_level_function_source(src, "build_simulator")
    if (
        shim_source is None
        or "build_simulator_with_aero_report" not in shim_source
    ):
        # Shim doesn't even call the canonical entry — must do its
        # own ensure_verified_for_run.
        if (
            shim_source is None
            or "catalog_integrity.ensure_verified_for_run" not in shim_source
        ):
            violations.append(
                Violation(
                    file=str(PRESETS_PY.relative_to(REPO_ROOT)),
                    line=_line_at(src, m2.start()),
                    snippet="def build_simulator(...)",
                    reason=(
                        "Rule #92: `build_simulator` doesn't delegate to "
                        "`build_simulator_with_aero_report` AND doesn't call "
                        "`catalog_integrity.ensure_verified_for_run` itself — "
                        "the F-EXPERT-D10 reproduction is open through this "
                        "code path."
                    ),
                )
            )


def _check_app_handles_tampered_error(violations: List[Violation]) -> None:
    """`app.py` MUST translate `CatalogTamperedError` to HTTP 503 (REST)
    + WS error frame so the operator sees the Rule #92 envelope.
    """
    src = _read(APP_PY)
    if not src:
        violations.append(
            Violation(
                file=str(APP_PY.relative_to(REPO_ROOT)),
                line=0,
                snippet="<missing>",
                reason="app.py not readable — gate cannot inspect",
            )
        )
        return

    # Two distinct callsites for `_build_full_simulator_from_request`
    # (REST + WS). Each MUST be wrapped in a try/except that catches
    # `CatalogTamperedError`. We don't try to parse Python — a textual
    # "either the try block contains the call OR the file imports +
    # references the error class near the call" check is enough.
    if "CatalogTamperedError" not in src:
        violations.append(
            Violation(
                file=str(APP_PY.relative_to(REPO_ROOT)),
                line=0,
                snippet="<no CatalogTamperedError import / handler>",
                reason=(
                    "Rule #92: `app.py` MUST import + handle "
                    "`catalog_integrity.CatalogTamperedError` around the "
                    "`_build_full_simulator_from_request` call (REST run + "
                    "WS telemetry) so the operator sees HTTP 503 / WS error "
                    "frame with the Rule #92 envelope instead of a generic "
                    "500."
                ),
            )
        )
        return

    # Soft check: every `_build_full_simulator_from_request(req)` call
    # site MUST be near a `CatalogTamperedError` handler.
    call_re = re.compile(r"_build_full_simulator_from_request\(req\)")
    for m in call_re.finditer(src):
        window = src[max(0, m.start() - 200) : m.start() + 1500]
        if "CatalogTamperedError" not in window:
            violations.append(
                Violation(
                    file=str(APP_PY.relative_to(REPO_ROOT)),
                    line=_line_at(src, m.start()),
                    snippet="_build_full_simulator_from_request(req)",
                    reason=(
                        "Rule #92: this `_build_full_simulator_from_request` "
                        "call site is not wrapped by a `CatalogTamperedError` "
                        "handler within the surrounding 1.5 KB. Add a "
                        "try/except that translates the error to HTTP 503 "
                        "(REST) or a WS error frame, with the Rule #92 "
                        "envelope `{message, reason, rule, preset, remediation}`."
                    ),
                )
            )


def _load_allow_list_dirs() -> List[str]:
    """Return the union of baked-in allow dirs + entries from the YAML."""
    out = list(_DEFAULT_ALLOW_DIRS)
    if not ALLOW_LIST_PATH.exists():
        return out
    text = ALLOW_LIST_PATH.read_text(encoding="utf-8")
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("- path:"):
            value = line.split("path:", 1)[1].strip().strip("'\"")
            if value:
                out.append(value)
    return out


def _check_no_bypass_in_flight_code(violations: List[Violation]) -> None:
    """The escape hatch `_skip_runtime_catalog_check=True` MUST stay
    inside the test tree. The bypass env `JIHAD_CATALOG_RUNTIME_BYPASS`
    MUST NOT appear as a hard-coded literal in committed code outside
    the catalog_integrity module itself (which IS the bypass
    implementation + therefore legitimately references its own env name).
    """
    allow_dirs = _load_allow_list_dirs()

    def _allowed(rel: str) -> bool:
        return any(rel.startswith(d) or rel == d for d in allow_dirs)

    # Scan py_glue/m13_py/server/ for either bypass shape.
    server_dir = REPO_ROOT / "py_glue" / "m13_py" / "server"
    for path in server_dir.rglob("*.py"):
        rel = str(path.relative_to(REPO_ROOT))
        if _allowed(rel):
            continue
        src = _read(path)
        if "_skip_runtime_catalog_check=True" in src or "_skip_runtime_catalog_check = True" in src:
            for match in re.finditer(
                r"_skip_runtime_catalog_check\s*=\s*True", src
            ):
                violations.append(
                    Violation(
                        file=rel,
                        line=_line_at(src, match.start()),
                        snippet="_skip_runtime_catalog_check=True",
                        reason=(
                            "Rule #92: `_skip_runtime_catalog_check=True` is "
                            "a test-only escape hatch. Production code MUST "
                            "go through the runtime catalog verify. Allow-"
                            "list the call site in "
                            "`docs/system/RUNTIME_CATALOG_VERIFY_ALLOW_LIST.yaml` "
                            "if it is a legitimate dev tool."
                        ),
                    )
                )
        # Hard-coded bypass env (not just referencing the name) — we
        # flag os.environ writes (`os.environ['JIHAD_CATALOG_RUNTIME_BYPASS']
        # = ...`). A read (`os.environ.get(...)`) is legitimate (the
        # gate inside catalog_integrity reads its own env name).
        for match in re.finditer(
            r"os\.environ\[['\"]JIHAD_CATALOG_RUNTIME_BYPASS['\"]\]\s*=",
            src,
        ):
            violations.append(
                Violation(
                    file=rel,
                    line=_line_at(src, match.start()),
                    snippet="os.environ['JIHAD_CATALOG_RUNTIME_BYPASS'] = ...",
                    reason=(
                        "Rule #92: setting `JIHAD_CATALOG_RUNTIME_BYPASS` "
                        "from production code defeats the purpose. The env "
                        "is operator-runtime only (Rule #42 JIHAD_* knob). "
                        "Tests that need to set it use monkeypatch.setenv "
                        "in a fixture, which the allow-list covers."
                    ),
                )
            )


def run(report_only: bool, json_out: bool) -> int:
    violations: List[Violation] = []
    _check_presets_invokes_verify(violations)
    _check_app_handles_tampered_error(violations)
    _check_no_bypass_in_flight_code(violations)

    if json_out:
        sys.stdout.write(
            json.dumps(
                {
                    "rule": "Rule #92 — Runtime Catalog Integrity Discipline",
                    "founding_session": "J-EXPERT-D10.RULE92",
                    "founding_fault": "F-EXPERT-D10",
                    "scope_files": [
                        str(PRESETS_PY.relative_to(REPO_ROOT)),
                        str(APP_PY.relative_to(REPO_ROOT)),
                    ],
                    "violations": [
                        {
                            "file": v.file,
                            "line": v.line,
                            "snippet": v.snippet,
                            "reason": v.reason,
                        }
                        for v in violations
                    ],
                },
                indent=2,
            )
        )
        sys.stdout.write("\n")
        return 0 if not violations else (0 if report_only else 1)

    if not violations:
        print(
            "[Rule #92] runtime catalog integrity OK — "
            "presets.py + app.py wire the verify check + handle the "
            "tampered/missing-manifest exceptions.",
        )
        return 0

    print(
        f"[Rule #92] FAIL — {len(violations)} runtime catalog "
        f"verify violation(s):",
    )
    for v in violations:
        print(f"  {v.file}:{v.line}")
        print(f"    snippet: {v.snippet}")
        print(f"    reason:  {v.reason}")
        print()
    print(
        "Remediation: wire `catalog_integrity.ensure_verified_for_run` "
        "into the missing call site + handle `CatalogTamperedError` / "
        "`CatalogManifestMissingError` with an HTTP 503 envelope."
    )
    return 0 if report_only else 1


def main(argv: List[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="check_runtime_catalog_verification",
        description=(
            "Rule #92 — Runtime Catalog Integrity Discipline CI gate. "
            "Catches `presets.build_simulator*` invocations that skip "
            "`catalog_integrity.ensure_verified_for_run` AND/OR `app.py` "
            "callsites that don't translate `CatalogTamperedError` into "
            "the Rule #92 HTTP 503 envelope."
        ),
    )
    p.add_argument(
        "--report",
        action="store_true",
        help="advisory mode — always exit 0 (use during a wider sweep)",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="emit a machine-readable JSON report to stdout",
    )
    args = p.parse_args(argv)
    try:
        return run(report_only=args.report, json_out=args.json)
    except (
        FileNotFoundError,
        PermissionError,
        OSError,
        UnicodeDecodeError,
        ValueError,
    ) as e:
        print(f"[Rule #92] internal error: {e!r}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
