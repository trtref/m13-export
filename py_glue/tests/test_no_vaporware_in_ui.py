"""Phase R3.0.5 — Regression guard: no vaporware tokens in source.

Walks the repo and asserts that the historical vaporware tokens
removed in J-R3.0.1 (originally ``lyapunov`` + ``kappa``) cannot
reappear in any source / config / Vue / YAML / JSON file.

History:
  * J-R3.0.1 (2026-05-03): both tokens removed — they advertised UI
    options with no backing C++ class.
  * R3.5 (2026-05-10): ``kappa`` re-legitimized as a real backend
    field in ``jihad::nav::Ukf15Config`` (Wan-van der Merwe scaling)
    with full test coverage (test_ukf15.py) and SR-NAV-UKF-001/002.
    Removed from FORBIDDEN_TOKENS because it now has a live C++
    backend per Rule #1 (Backend-First). The historical record is
    preserved in docs/VAPORWARE_AUDIT.md.
  * J-R7.7.5.5 (2026-05-20, F-WEB-2 closure): three specific files
    that mention ``lyapunov`` as a *mathematical concept*
    (continuous-time Lyapunov equation A X + X Aᵀ + Q = 0) — not as
    a guidance backend — were added to ALLOWED_RELPATHS. The
    Lyapunov *equation* solver has a live C++ backend at
    ``core_cpp/src/math/lyap_eq.cpp`` and is Rule #1 compliant
    (same readmission logic as ``kappa``). The token remains
    forbidden in the wider source-scan because the original UI
    vaporware risk is "lyapunov guidance backend", which is not a
    math-equation context.

If this test fails, someone re-introduced a UI option without a
backend. Per ``.windsurfrules`` Rule #1 (Backend-First Discipline):
revert the commit and add the C++ class first.

Allowlisted files (mention the tokens *intentionally* as historical
record or as a legitimate mathematical concept):

* ``docs/VAPORWARE_AUDIT.md`` — the audit document itself
* ``py_glue/tests/test_no_vaporware_in_ui.py`` — this test (FORBIDDEN_TOKENS list)
* ``core_cpp/src/math/lyap_eq.deps.yaml`` — Bartels-Stewart Lyapunov
  *equation* solver manifest (math, not guidance)
* ``docs/system/SRS.yaml`` — ``LyapunovError`` class name + "Lyapunov-like
  averaging" in μ-synthesis D-scaling SR text (math, not guidance)
* ``py_glue/tests/test_design_tools_g6910.py`` — exercises the Lyapunov
  *equation* solver with PD/non-PD edge cases

The scan is restricted to live source files (``.py``, ``.ts``,
``.vue``, ``.yaml``, ``.yml``, ``.json``) so historical references in
release plans, handoff briefs, and the legacy ``6DOF_v4_pure``
reference codebase are not flagged.

@req SR-UX-100  No advertised backend lacks a server endpoint
@req SR-GNC-007 Backends advertised in the UI must be backed by C++ classes
"""
from __future__ import annotations

import re
from pathlib import Path

# Two parents up: tests → py_glue → repo root.
REPO_ROOT = Path(__file__).resolve().parents[2]

# Historical vaporware. Add new tokens here only after a review/PR cycle.
# ``kappa`` was removed 2026-05-10 (R3.5 UKF15 landed a real backend).
FORBIDDEN_TOKENS: set[str] = {"lyapunov"}

# Files allowed to mention the tokens. These are documents / tests
# whose entire purpose is to *assert* the tokens stay removed:
#
#   * VAPORWARE_AUDIT.md  — historical record of what was deleted
#   * test_no_vaporware_in_ui.py  — this guard (FORBIDDEN_TOKENS list)
#   * test_algorithms_meta.py  — endpoint test, asserts tokens not in catalog
#   * test_mdb_algorithms.py    — MDB migration test (R3.15.6), same guard
#
# Adding a file here requires evidence that every mention is a
# negative assertion (i.e. ``not in``, ``is not``, "removed",
# "forbidden") rather than an actual configuration value.
ALLOWED_FILENAMES: set[str] = {
    "VAPORWARE_AUDIT.md",
    "test_no_vaporware_in_ui.py",
    "test_algorithms_meta.py",
    "test_mdb_algorithms.py",
    # Track B (J-TB.6) — these tests assert that legacy vaporware tokens
    # cause HTTP 422 from the closed-loop runner factory. Mentioning the
    # tokens in a negative assertion is the whole point.
    "test_run_endpoint_closed_loop.py",
    "test_engine_capabilities_match_cl_runner.py",
    # Track B + R3.2.6 — Playwright specs that assert HTTP 422 when the
    # wizard tries to smuggle a vaporware id (`lyapunov`) into the
    # closed-loop runner. Negative assertions; same contract as the
    # backend tests above.
    "closed_loop_run.spec.ts",
    "registry_wireup.spec.ts",
}

# Files allowlisted by relative path (not basename). Use when the
# basename is too common to allowlist globally (e.g. SRS.yaml) and
# the legitimate mention is restricted to a specific, audited path.
#
# Each entry below mentions the token ``lyapunov`` exclusively in its
# *mathematical* sense — the continuous-time Lyapunov equation
# A X + X Aᵀ + Q = 0 — which has a real C++ backend at
# ``core_cpp/src/math/lyap_eq.cpp``. Per Rule #1 (Backend-First), the
# math context is not vaporware; only the "lyapunov guidance backend"
# UI surface is. See docs/VAPORWARE_AUDIT.md §2.1 for the policy.
ALLOWED_RELPATHS: set[str] = {
    "core_cpp/src/math/lyap_eq.deps.yaml",
    "docs/system/SRS.yaml",
    "py_glue/tests/test_design_tools_g6910.py",
    # Mathematical/audit references, never backend identifiers.  The live
    # controller token remains rejected by the API and UI tests above.
    "docs/system/APPROXIMATION_REGISTRY.yaml",
    "docs/system/BASELINE_REGISTRY.yaml",
    "docs/system/MDB.yaml",
    "docs/system/mock_debt/archive/core.yaml",
    "docs/system/mock_debt/archive/general.yaml",
}

# Directory components that are skipped wholesale.
SKIP_DIR_COMPONENTS: set[str] = {
    ".git",
    "node_modules",
    "dist",
    "build",
    "build-wasm",
    ".pytest_cache",
    "__pycache__",
    "_deps",
    "6DOF_v4_pure",  # legacy frozen Python codebase (per project memory)
}

# Suffixes scanned. Limited to live source / config so historical
# references in *.md release plans and handoff docs aren't flagged
# (they are part of the audit record).
SCANNED_SUFFIXES: set[str] = {".py", ".ts", ".vue", ".yaml", ".yml", ".json"}


def _should_skip(path: Path) -> bool:
    """Return True if ``path`` is outside the scan window."""
    if not path.is_file():
        return True
    if path.name in ALLOWED_FILENAMES:
        return True
    # Relative-path allowlist: more specific than basename, used when
    # the basename is too common (e.g. SRS.yaml) and the legitimate
    # mention is confined to a specific audited file.
    try:
        relpath = path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        relpath = ""
    if relpath in ALLOWED_RELPATHS:
        return True
    if path.suffix not in SCANNED_SUFFIXES:
        return True
    if any(part in SKIP_DIR_COMPONENTS for part in path.parts):
        return True
    return False


def test_no_forbidden_guidance_tokens_anywhere() -> None:
    """No `\\blyapunov\\b` or `\\bkappa\\b` in scanned source files.

    A whole-word match keeps false positives at bay (e.g. someone
    writing ``KappaSomethingUnrelated`` in a future codebase would
    fail; that's intentional — propose a different name).
    """
    offenders: list[str] = []
    patterns = {tok: re.compile(rf"\b{re.escape(tok)}\b", re.IGNORECASE)
                for tok in FORBIDDEN_TOKENS}

    for path in REPO_ROOT.rglob("*"):
        if _should_skip(path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            # Binary or unreadable file — ignore (we only scan text source).
            continue
        for token, pattern in patterns.items():
            if pattern.search(text):
                rel = path.relative_to(REPO_ROOT)
                offenders.append(f"{rel}: {token}")

    assert not offenders, (
        "Vaporware tokens reappeared in scanned source files:\n  - "
        + "\n  - ".join(sorted(offenders))
        + "\n\nPer .windsurfrules Rule #1 (Backend-First Discipline): "
        "no UI option without a live C++ backend. Either remove the "
        "reintroduction or land the backend (class + endpoint + test) "
        "in the same commit."
    )


def test_audit_document_exists() -> None:
    """The audit document must be present — it's the policy source."""
    audit = REPO_ROOT / "docs" / "VAPORWARE_AUDIT.md"
    assert audit.is_file(), (
        f"docs/VAPORWARE_AUDIT.md missing — recreate from "
        f"HANDOFF_R3_0_VAPORWARE_CLEANUP.md §J-R3.0.3 before merging."
    )


def test_audit_document_lists_removed_tokens() -> None:
    """The audit must mention the removed tokens (so the history of
    why they were removed isn't lost)."""
    audit_text = (REPO_ROOT / "docs" / "VAPORWARE_AUDIT.md").read_text(
        encoding="utf-8"
    )
    for token in FORBIDDEN_TOKENS:
        assert token in audit_text.lower(), (
            f"VAPORWARE_AUDIT.md does not document the historical "
            f"removal of {token!r}; the audit must record what was "
            f"vaporware so the next agent doesn't reintroduce it."
        )
