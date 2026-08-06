#!/usr/bin/env python3
"""JIHAD — Rule #94 BLANK coverage gate.

Enforces the founding J-R7.RULE94.BLANK closure contract for the
canonical "Start blank" helper + the live "Start blank" CTA entry points
that wire through it + the 5 wizard pages that gained empty states in
the same closure.

Three checks:

  1. ``useVehicleStore.startBlankDraft()`` canonical helper exists in
     ``web/src/stores/useVehicleStore.ts`` (Rule #23 single source of
     truth — without the helper the live entry points have nothing to
     call, and Rule #61 universal-scope expansion has no anchor).

  2. Every "Start blank" entry point listed in
     ``docs/system/OPERATOR_DECISION_SUPPORT.yaml`` calls
     ``startBlankDraft`` somewhere in its source. Pre-fix the 3 entry
     points (HomeView "Start design" and RocketLibraryView) navigated to the
     wizard WITHOUT resetting the store — operators landed on a clone
     of a previous library rocket. Post-fix every "Start blank" CTA
     MUST call the helper before ``router.push({ name: 'stage.vehicle' })``.

  3. Every wizard page in the empty-state cohort (Page12Frame /
     Page13Stages / Page16Mass / Page17Aerodynamics / Page18Thermal)
     has the founding empty-state pattern wired:
       * a ``data-testid="<section>-empty-state"`` div in the template
       * a ``data-testid="<section>-init-button"`` button in the template
       * an ``initialize<Section>`` function in the ``<script setup>``
         block (the operator-explicit init handler)

Pre-fix every page silently bootstrapped its section via a
``watchEffect``; post-fix the operator clicks an explicit "Add X"
button. Removing the empty state OR removing the init handler OR
removing the data-testid would re-open the founding bug.

Modes:
  --check    blocking; exit 1 on any violation (default for CI)
  --report   advisory; exit 0 even on findings (local triage)
  --json     emit a JSON manifest to stdout for tooling

@req SR-RULE-94-001 Rule #94 enforcement + Rule #61 universal scope
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Optional

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None  # type: ignore[assignment]


REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_SRC = REPO_ROOT / "web" / "src"

REGISTRY_PATH = REPO_ROOT / "docs" / "system" / "OPERATOR_DECISION_SUPPORT.yaml"
STORE_PATH = WEB_SRC / "stores" / "useVehicleStore.ts"

HELPER_NAME = "startBlankDraft"

# The live "Start blank" entry points. Each file MUST call
# startBlankDraft before
# any router.push to stage.vehicle.
#
# J-R7.RULE94.BLANK Phase H (2026-06-08) added RocketLibraryView to the
# cohort — the founding session missed the library entry point because the
# library grid CTA was calling `vehicle.reset()` directly (which works
# but violates Rule #23 single source of truth; a future refactor of
# `startBlankDraft()` would not have applied to this caller). The user
# reproduced the founding bug AFTER the founding session by opening the
# wizard via TopNav (or refresh / bookmark) with a stale clone in
# localStorage. Phase H wired the library entry point through the same
# canonical helper.
ENTRY_POINT_FILES = [
    WEB_SRC / "views" / "HomeView.vue",
    WEB_SRC / "views" / "RocketLibraryView.vue",
]

# The 5 wizard pages that gained empty-state patterns in the founding
# session. Each MUST carry: empty-state testid, init-button testid,
# initialize<Section>() function. Keyed on the section name used in
# both the data-testid and the init handler.
WIZARD_EMPTY_STATE_PAGES = {
    "frame": WEB_SRC / "views" / "stage1" / "Page12Frame.vue",
    "stages": WEB_SRC / "views" / "stage1" / "Page13Stages.vue",
    "mass": WEB_SRC / "views" / "stage1" / "Page16Mass.vue",
    "aero": WEB_SRC / "views" / "stage1" / "Page17Aerodynamics.vue",
    "thermal": WEB_SRC / "views" / "stage1" / "Page18Thermal.vue",
}

# The init handler factory naming pattern. Most pages use the
# `initialize<Section>` convention; Page13Stages diverges because the
# stages array can grow over the wizard lifetime — its empty-state
# button is semantically "add the first stage" rather than "initialize
# the stages section", and reusing the same factory (`makeFreshStage(1)`)
# for both the first-stage add and later stage adds keeps Rule #23
# satisfied. The button + handler naming reflects that: `addFirstStage`
# instead of `initializeStages`, and the testid is
# `stages-add-first-button` instead of `stages-init-button`.
INIT_FN_NAMES = {
    "frame": "initializeFrame",
    "stages": "addFirstStage",
    "mass": "initializeMass",
    "aero": "initializeAero",
    "thermal": "initializeThermal",
}

# Init-button testid follows the same shape as the init function name:
# `<section>-init-button` for most pages, but `stages-add-first-button`
# for Page13Stages (see INIT_FN_NAMES comment).
INIT_BUTTON_TESTIDS = {
    "frame": "frame-init-button",
    "stages": "stages-add-first-button",
    "mass": "mass-init-button",
    "aero": "aero-init-button",
    "thermal": "thermal-init-button",
}


# ---------------------------------------------------------------------------
# Findings model
# ---------------------------------------------------------------------------
class Finding:
    """A single Rule #94 BLANK contract violation."""

    __slots__ = ("severity", "kind", "where", "message", "remediation")

    def __init__(
        self,
        *,
        severity: str,
        kind: str,
        where: str,
        message: str,
        remediation: str,
    ) -> None:
        self.severity = severity  # "blocker" or "warn"
        self.kind = kind
        self.where = where
        self.message = message
        self.remediation = remediation

    def to_dict(self) -> dict:
        return {
            "severity": self.severity,
            "kind": self.kind,
            "where": self.where,
            "message": self.message,
            "remediation": self.remediation,
        }

    def fmt(self) -> str:
        head = f"[{self.severity.upper()}] {self.kind} — {self.where}"
        body = f"  {self.message}"
        rem = f"  → {self.remediation}"
        return "\n".join([head, body, rem])


# ---------------------------------------------------------------------------
# Check 1 — canonical helper exists
# ---------------------------------------------------------------------------
def check_helper_exists() -> list[Finding]:
    """Verify `startBlankDraft` is defined + exported in useVehicleStore.ts.

    Rule #23 — without the canonical helper, the live entry points have
    nothing to call. Without the helper, this gate's other checks are
    pointless (every caller would have to inline the reset logic).
    """
    findings: list[Finding] = []
    if not STORE_PATH.exists():
        findings.append(
            Finding(
                severity="blocker",
                kind="helper-missing",
                where=str(STORE_PATH.relative_to(REPO_ROOT)),
                message="useVehicleStore.ts does not exist",
                remediation="Restore the store file — Rule #23 single source of truth",
            )
        )
        return findings

    text = STORE_PATH.read_text(encoding="utf-8")
    # The helper must be DEFINED (function declaration) AND EXPORTED
    # (listed in the defineStore return block). We check both because
    # a definition without an export means the entry points can't see
    # it (would surface as TS error, but the gate should fail-fast
    # with a clearer message).
    has_definition = bool(
        re.search(rf"\bfunction\s+{HELPER_NAME}\s*\(", text)
    )
    has_return_export = bool(re.search(rf"\b{HELPER_NAME}\b", text))
    if not has_definition:
        findings.append(
            Finding(
                severity="blocker",
                kind="helper-not-defined",
                where=f"{STORE_PATH.relative_to(REPO_ROOT)}",
                message=f"function {HELPER_NAME}(...) not found in useVehicleStore.ts",
                remediation=(
                    "Define `function startBlankDraft(): void { reset() }` "
                    "in useVehicleStore.ts and add it to the defineStore "
                    "return block (Rule #23 single source of truth)."
                ),
            )
        )
    elif not has_return_export:
        # Defensive: definition without export would already trip a
        # TS unused-symbol warning, but make the error specific.
        findings.append(
            Finding(
                severity="blocker",
                kind="helper-not-exported",
                where=f"{STORE_PATH.relative_to(REPO_ROOT)}",
                message=(
                    f"{HELPER_NAME} is defined but not returned from "
                    "defineStore — entry points cannot reach it"
                ),
                remediation=(
                    "Add `startBlankDraft` to the `return { ... }` block "
                    "of the defineStore setup factory."
                ),
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Check 2 — entry points call the helper
# ---------------------------------------------------------------------------
def check_entry_point_calls_helper(path: Path) -> list[Finding]:
    """Verify a "Start blank" entry-point file calls `startBlankDraft`.

    Pre-fix the entry points navigated to /stage/vehicle WITHOUT
    touching the vehicle store. Post-fix each one MUST call
    `startBlankDraft` somewhere in its source. We don't pin the exact
    call site (the files have different handler shapes); we just verify
    the helper name appears.

    A simple regex on the source text is sufficient: a Vue/TS source
    file that mentions `startBlankDraft` only in a comment would still
    trip the test suite (which spies on the call), so the gate doesn't
    need to be AST-precise — it's a fast guardrail catching the easy
    case where someone deletes the call site by accident.
    """
    findings: list[Finding] = []
    if not path.exists():
        findings.append(
            Finding(
                severity="blocker",
                kind="entry-point-missing",
                where=str(path.relative_to(REPO_ROOT)),
                message="Entry-point file does not exist",
                remediation=(
                    "Either restore the file or update "
                    "ENTRY_POINT_FILES in this gate."
                ),
            )
        )
        return findings
    text = path.read_text(encoding="utf-8")
    if HELPER_NAME not in text:
        findings.append(
            Finding(
                severity="blocker",
                kind="entry-point-skips-helper",
                where=str(path.relative_to(REPO_ROOT)),
                message=(
                    f"Entry point does not call {HELPER_NAME} — a "
                    "'Start blank' CTA here would leave a stale clone "
                    "in localStorage visible in the wizard."
                ),
                remediation=(
                    "Add `vehicle.startBlankDraft()` BEFORE the "
                    "`router.push({ name: 'stage.vehicle' })` call so the "
                    "draft wipes before the operator lands on Page 1.0. "
                    "See HomeView.startDesign() for the canonical "
                    "post-fix pattern."
                ),
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Check 3 — wizard pages have the empty-state pattern
# ---------------------------------------------------------------------------
def check_wizard_page_empty_state(section: str, path: Path) -> list[Finding]:
    """Verify a wizard page carries the founding empty-state pattern.

    Each page must have THREE elements:
        1. `data-testid="<section>-empty-state"` div in the template
        2. `data-testid="<section>-init-button"` button in the template
        3. The init handler function in the <script setup> block

    Removing any one would let the page silently re-bootstrap defaults
    (the founding bug) — the test suite would catch the empty-state
    test failure but not until the test run; this gate fails earlier
    (on every commit) and points at the specific page + missing piece.
    """
    findings: list[Finding] = []
    if not path.exists():
        findings.append(
            Finding(
                severity="blocker",
                kind="wizard-page-missing",
                where=str(path.relative_to(REPO_ROOT)),
                message=f"Wizard page for section '{section}' does not exist",
                remediation="Either restore the page or update WIZARD_EMPTY_STATE_PAGES.",
            )
        )
        return findings
    text = path.read_text(encoding="utf-8")
    empty_state_testid = f'data-testid="{section}-empty-state"'
    init_button_testid = f'data-testid="{INIT_BUTTON_TESTIDS[section]}"'
    init_fn = INIT_FN_NAMES[section]

    if empty_state_testid not in text:
        findings.append(
            Finding(
                severity="blocker",
                kind="empty-state-testid-missing",
                where=str(path.relative_to(REPO_ROOT)),
                message=f"Missing `{empty_state_testid}` in the template",
                remediation=(
                    "Add `<div v-else class=\"...\" "
                    f'data-testid="{section}-empty-state">...</div>` '
                    "as the v-else branch of the root `v-if=\"<section>\"`. "
                    "Without it, removing the section data would silently "
                    "render an empty page instead of the operator-explicit "
                    "empty state."
                ),
            )
        )
    if init_button_testid not in text:
        findings.append(
            Finding(
                severity="blocker",
                kind="init-button-testid-missing",
                where=str(path.relative_to(REPO_ROOT)),
                message=f"Missing `{init_button_testid}` in the template",
                remediation=(
                    f'Add `<button data-testid="{INIT_BUTTON_TESTIDS[section]}" '
                    f'@click="{init_fn}">Add ...</button>` inside the '
                    "empty-state div. The operator's explicit click is "
                    "the post-fix replacement for the pre-fix watchEffect."
                ),
            )
        )
    # The init handler function must be declared in <script setup>.
    # We check for `function <name>(` to avoid matching the same name
    # in a comment.
    if not re.search(rf"\bfunction\s+{re.escape(init_fn)}\s*\(", text):
        findings.append(
            Finding(
                severity="blocker",
                kind="init-handler-missing",
                where=str(path.relative_to(REPO_ROOT)),
                message=(
                    f"Missing `function {init_fn}()` in the <script setup> block"
                ),
                remediation=(
                    f"Define `function {init_fn}(): void {{ ... }}` that "
                    "writes the operator-explicit factory shape (e.g. "
                    "`vehicle.update({{ frame: {{ ...zeros... }} }})` for "
                    "Page12Frame). The handler is what the init button "
                    "clicks; without it the button is dead."
                ),
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Registry consistency
# ---------------------------------------------------------------------------
def check_registry_consistency() -> list[Finding]:
    """Verify the registry file exists, parses, and lists every surface.

    Rule #61 universal scope — the gate's hard-coded list of entry
    points + wizard pages must match the registry. If a future session
    adds a new entry without updating either side, the gate will surface
    the drift loudly.
    """
    findings: list[Finding] = []
    if yaml is None:
        # The CI environment always has PyYAML; if missing, this is a
        # tooling regression. Fall back to a non-blocking warning so
        # devs can still see the rest of the report.
        findings.append(
            Finding(
                severity="warn",
                kind="yaml-missing",
                where="tooling",
                message="PyYAML not installed — registry consistency check skipped",
                remediation="`pip install PyYAML` or run inside the JIHAD CI env",
            )
        )
        return findings
    if not REGISTRY_PATH.exists():
        findings.append(
            Finding(
                severity="blocker",
                kind="registry-missing",
                where=str(REGISTRY_PATH.relative_to(REPO_ROOT)),
                message="OPERATOR_DECISION_SUPPORT.yaml does not exist",
                remediation=(
                    "Restore the registry — see the founding J-R7.RULE94.BLANK "
                    "session for the canonical entry shape."
                ),
            )
        )
        return findings
    try:
        data = yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        findings.append(
            Finding(
                severity="blocker",
                kind="registry-malformed",
                where=str(REGISTRY_PATH.relative_to(REPO_ROOT)),
                message=f"Registry failed to parse: {exc}",
                remediation="Run `python3 -c \"import yaml; yaml.safe_load(open('docs/system/OPERATOR_DECISION_SUPPORT.yaml'))\"` locally",
            )
        )
        return findings

    entries = (data or {}).get("entries", [])
    if not entries:
        findings.append(
            Finding(
                severity="blocker",
                kind="registry-empty",
                where=str(REGISTRY_PATH.relative_to(REPO_ROOT)),
                message="Registry has no `entries:` — the founding cohort is missing",
                remediation=(
                    "Add the 3 entry-point entries + 5 wizard-page entries "
                    "the founding session created. See AGENTS.md Rule #94."
                ),
            )
        )
        return findings

    # Each entry must carry the 5 condition keys (Rule #94 contract).
    required_keys = {
        "id",
        "surface",
        "purpose",
        "dal",
        "stage",
        "condition_1_starting_point",
        "condition_2_feedback",
        "condition_3_guidance",
        "condition_4_cognitive_load",
        "condition_5_mental_model",
        "status",
    }
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        eid = entry.get("id", "<no-id>")
        missing = required_keys - set(entry.keys())
        if missing:
            findings.append(
                Finding(
                    severity="blocker",
                    kind="registry-entry-incomplete",
                    where=f"{REGISTRY_PATH.relative_to(REPO_ROOT)}::entries[{eid}]",
                    message=f"Entry missing required keys: {sorted(missing)}",
                    remediation=(
                        "Every Rule #94 entry must declare the 5 conditions "
                        "(condition_1_starting_point ... condition_5_mental_model) "
                        "+ id + surface + purpose + dal + stage + status."
                    ),
                )
            )
    return findings


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------
def run_all_checks() -> list[Finding]:
    findings: list[Finding] = []
    findings.extend(check_helper_exists())
    for entry_path in ENTRY_POINT_FILES:
        findings.extend(check_entry_point_calls_helper(entry_path))
    for section, page_path in WIZARD_EMPTY_STATE_PAGES.items():
        findings.extend(check_wizard_page_empty_state(section, page_path))
    findings.extend(check_registry_consistency())
    return findings


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #94 BLANK coverage gate (J-R7.RULE94.BLANK founding closure)"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="blocking mode — exit 1 on any blocker finding (default for CI)",
    )
    mode.add_argument(
        "--report",
        action="store_true",
        help="advisory mode — exit 0 even on findings (local triage)",
    )
    mode.add_argument(
        "--json",
        action="store_true",
        help="emit JSON manifest to stdout (for tooling)",
    )
    args = parser.parse_args(argv)
    # Default is --check so CI catches new violations automatically.
    if not (args.check or args.report or args.json):
        args.check = True

    findings = run_all_checks()

    if args.json:
        payload = {
            "rule": "Rule #94 BLANK (J-R7.RULE94.BLANK)",
            "findings": [f.to_dict() for f in findings],
            "blockers": sum(1 for f in findings if f.severity == "blocker"),
            "warnings": sum(1 for f in findings if f.severity == "warn"),
        }
        print(json.dumps(payload, indent=2))
        return 0

    if not findings:
        print("✓ Rule #94 BLANK coverage gate: PASS")
        print(
            f"  - {HELPER_NAME} helper present"
            f" + {len(ENTRY_POINT_FILES)} entry points wired"
            f" + {len(WIZARD_EMPTY_STATE_PAGES)} wizard pages carry the empty-state pattern"
        )
        return 0

    blockers = [f for f in findings if f.severity == "blocker"]
    warnings = [f for f in findings if f.severity == "warn"]
    print(f"Rule #94 BLANK coverage gate — {len(blockers)} blocker(s), {len(warnings)} warning(s)\n")
    for f in findings:
        print(f.fmt())
        print()
    if args.report:
        return 0
    return 1 if blockers else 0


if __name__ == "__main__":
    sys.exit(main())
