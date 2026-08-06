"""Unit tests for `tools/check_start_blank_coverage.py` (Rule #59).

Rule #59 (test-the-tester) requires every CI gate to ship with ≥ 5
unit tests covering: negative + positive + allow-list + edge + smoke.
This gate (Rule #94 BLANK coverage) ships with 7:

  1. negative — helper missing in useVehicleStore.ts ⇒ blocker
  2. negative — entry-point file does not call startBlankDraft ⇒ blocker
  3. negative — wizard page missing empty-state testid ⇒ blocker
  4. negative — wizard page missing init handler function ⇒ blocker
  5. positive — full happy path matches the founding cohort ⇒ PASS
  6. edge — registry malformed YAML ⇒ blocker
  7. smoke — gate runs on the live repo without crashing
"""
from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import pytest

# Make `tools/` importable for the gate module under test.
TOOLS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS_DIR))

import check_start_blank_coverage as gate  # type: ignore  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers — synthesise a tiny "JIHAD-shaped" repo skeleton in a tmp dir
# ---------------------------------------------------------------------------
def _make_store(root: Path, *, with_helper: bool = True, with_export: bool = True) -> Path:
    """Synthesise a minimal `web/src/stores/useVehicleStore.ts`.

    Toggles let each negative test exercise a specific missing branch.
    """
    p = root / "web" / "src" / "stores" / "useVehicleStore.ts"
    p.parent.mkdir(parents=True, exist_ok=True)
    helper_def = ""
    return_export = ""
    if with_helper:
        helper_def = "function startBlankDraft(): void { /* delegates to reset() */ }\n"
    if with_export:
        return_export = "return { startBlankDraft }\n"
    p.write_text(
        f"// Synthetic store for gate tests\n{helper_def}{return_export}",
        encoding="utf-8",
    )
    return p


def _make_entry_points(root: Path, *, all_wire_helper: bool = True) -> list[Path]:
    """Synthesise the 2 live entry-point files under `web/src`.

    J-R7.RULE94.BLANK Phase H (2026-06-08) — RocketLibraryView is the
    Phase H added the library "+ Add new rocket" CTA to the cohort.
    """
    paths = [
        root / "web" / "src" / "views" / "HomeView.vue",
        root / "web" / "src" / "views" / "RocketLibraryView.vue",
    ]
    for i, p in enumerate(paths):
        p.parent.mkdir(parents=True, exist_ok=True)
        if all_wire_helper or i != 0:
            # Wire the helper. Calling it from any handler suffices.
            content = (
                "<script setup lang=\"ts\">\n"
                "import { useVehicleStore } from '@/stores/useVehicleStore'\n"
                "const vehicle = useVehicleStore()\n"
                "function handle() { vehicle.startBlankDraft() }\n"
                "</script>\n"
            )
            p.write_text(content, encoding="utf-8")
        else:
            # First entry point intentionally skips the helper —
            # negative-test fodder.
            p.write_text(
                "<script setup lang=\"ts\">\n"
                "// Pre-fix: navigates without resetting the store.\n"
                "function handle() { /* router.push only */ }\n"
                "</script>\n",
                encoding="utf-8",
            )
    return paths


def _make_wizard_pages(root: Path, *, omit_init_button_for: str | None = None,
                       omit_init_fn_for: str | None = None) -> dict[str, Path]:
    """Synthesise the 5 wizard pages with the empty-state pattern.

    Toggles let each negative test remove ONE element from ONE page to
    prove the gate catches it specifically (not just blanket failure).
    """
    sections = {
        "frame": "stage1/Page12Frame.vue",
        "stages": "stage1/Page13Stages.vue",
        "mass": "stage1/Page16Mass.vue",
        "aero": "stage1/Page17Aerodynamics.vue",
        "thermal": "stage1/Page18Thermal.vue",
    }
    init_fns = gate.INIT_FN_NAMES
    init_testids = gate.INIT_BUTTON_TESTIDS
    out: dict[str, Path] = {}
    for section, rel in sections.items():
        p = root / "web" / "src" / "views" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        fn = init_fns[section]
        testid = init_testids[section]
        # Conditionally omit pieces.
        button = ""
        if section != omit_init_button_for:
            button = f'<button data-testid="{testid}" @click="{fn}">Add</button>'
        fn_def = ""
        if section != omit_init_fn_for:
            fn_def = f"function {fn}(): void {{ /* explicit init */ }}\n"
        p.write_text(
            f"<script setup lang=\"ts\">\n{fn_def}</script>\n"
            f'<template>\n<div data-testid="{section}-empty-state">{button}</div>\n</template>\n',
            encoding="utf-8",
        )
        out[section] = p
    return out


def _make_registry(root: Path, *, malformed: bool = False) -> Path:
    """Synthesise a minimal OPERATOR_DECISION_SUPPORT.yaml registry.

    `malformed=True` writes invalid YAML to exercise the parse-error branch.
    """
    p = root / "docs" / "system" / "OPERATOR_DECISION_SUPPORT.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    if malformed:
        # Unbalanced bracket — yaml.safe_load raises ParserError.
        p.write_text("entries: [\n  - id: foo\n", encoding="utf-8")
    else:
        p.write_text(
            textwrap.dedent(
                """\
                schema_version: 1
                entries:
                  - id: e1
                    surface: web/src/foo.vue
                    purpose: test
                    dal: D
                    stage: '1'
                    condition_1_starting_point: true
                    condition_2_feedback: true
                    condition_3_guidance: true
                    condition_4_cognitive_load: true
                    condition_5_mental_model: true
                    status: closed
                """
            ),
            encoding="utf-8",
        )
    return p


def _redirect_gate_paths(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Re-point all gate module-level constants at the synthetic root."""
    monkeypatch.setattr(gate, "REPO_ROOT", root)
    monkeypatch.setattr(gate, "WEB_SRC", root / "web" / "src")
    monkeypatch.setattr(
        gate,
        "REGISTRY_PATH",
        root / "docs" / "system" / "OPERATOR_DECISION_SUPPORT.yaml",
    )
    monkeypatch.setattr(
        gate,
        "STORE_PATH",
        root / "web" / "src" / "stores" / "useVehicleStore.ts",
    )
    monkeypatch.setattr(
        gate,
        "ENTRY_POINT_FILES",
        [
            root / "web" / "src" / "views" / "HomeView.vue",
            root / "web" / "src" / "views" / "RocketLibraryView.vue",
        ],
    )
    monkeypatch.setattr(
        gate,
        "WIZARD_EMPTY_STATE_PAGES",
        {
            "frame": root / "web" / "src" / "views" / "stage1" / "Page12Frame.vue",
            "stages": root / "web" / "src" / "views" / "stage1" / "Page13Stages.vue",
            "mass": root / "web" / "src" / "views" / "stage1" / "Page16Mass.vue",
            "aero": root / "web" / "src" / "views" / "stage1" / "Page17Aerodynamics.vue",
            "thermal": root / "web" / "src" / "views" / "stage1" / "Page18Thermal.vue",
        },
    )


# ---------------------------------------------------------------------------
# 1. negative — helper missing
# ---------------------------------------------------------------------------
def test_negative_helper_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _redirect_gate_paths(monkeypatch, tmp_path)
    # Build everything EXCEPT the helper.
    _make_store(tmp_path, with_helper=False, with_export=False)
    _make_entry_points(tmp_path)
    _make_wizard_pages(tmp_path)
    _make_registry(tmp_path)

    findings = gate.run_all_checks()
    kinds = {f.kind for f in findings if f.severity == "blocker"}
    assert "helper-not-defined" in kinds


# ---------------------------------------------------------------------------
# 2. negative — entry point does not call helper
# ---------------------------------------------------------------------------
def test_negative_entry_point_skips_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _redirect_gate_paths(monkeypatch, tmp_path)
    _make_store(tmp_path)
    _make_entry_points(tmp_path, all_wire_helper=False)  # first entry skips the helper
    _make_wizard_pages(tmp_path)
    _make_registry(tmp_path)

    findings = gate.run_all_checks()
    skips = [f for f in findings if f.kind == "entry-point-skips-helper"]
    assert len(skips) == 1
    assert "HomeView.vue" in skips[0].where


# ---------------------------------------------------------------------------
# 3. negative — wizard page missing init button testid
# ---------------------------------------------------------------------------
def test_negative_wizard_missing_init_button(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _redirect_gate_paths(monkeypatch, tmp_path)
    _make_store(tmp_path)
    _make_entry_points(tmp_path)
    _make_wizard_pages(tmp_path, omit_init_button_for="aero")
    _make_registry(tmp_path)

    findings = gate.run_all_checks()
    missing = [
        f for f in findings
        if f.kind == "init-button-testid-missing" and "Page17" in f.where
    ]
    assert len(missing) == 1
    assert "aero-init-button" in missing[0].message


# ---------------------------------------------------------------------------
# 4. negative — wizard page missing init handler function
# ---------------------------------------------------------------------------
def test_negative_wizard_missing_init_handler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _redirect_gate_paths(monkeypatch, tmp_path)
    _make_store(tmp_path)
    _make_entry_points(tmp_path)
    _make_wizard_pages(tmp_path, omit_init_fn_for="frame")
    _make_registry(tmp_path)

    findings = gate.run_all_checks()
    missing = [
        f for f in findings
        if f.kind == "init-handler-missing" and "Page12" in f.where
    ]
    assert len(missing) == 1
    assert "initializeFrame" in missing[0].message


# ---------------------------------------------------------------------------
# 5. positive — full happy path
# ---------------------------------------------------------------------------
def test_positive_happy_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _redirect_gate_paths(monkeypatch, tmp_path)
    _make_store(tmp_path)
    _make_entry_points(tmp_path)
    _make_wizard_pages(tmp_path)
    _make_registry(tmp_path)

    findings = gate.run_all_checks()
    blockers = [f for f in findings if f.severity == "blocker"]
    assert blockers == [], f"Unexpected blockers: {[f.fmt() for f in blockers]}"


# ---------------------------------------------------------------------------
# 6. edge — malformed registry YAML
# ---------------------------------------------------------------------------
def test_edge_registry_malformed_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _redirect_gate_paths(monkeypatch, tmp_path)
    _make_store(tmp_path)
    _make_entry_points(tmp_path)
    _make_wizard_pages(tmp_path)
    _make_registry(tmp_path, malformed=True)

    findings = gate.run_all_checks()
    assert any(f.kind == "registry-malformed" for f in findings)


# ---------------------------------------------------------------------------
# 7. smoke — gate runs on the live repo without crashing
# ---------------------------------------------------------------------------
def test_smoke_live_repo_runs_without_crash() -> None:
    """The live-repo invariant: the founding cohort is closed, no blockers."""
    findings = gate.run_all_checks()
    blockers = [f for f in findings if f.severity == "blocker"]
    formatted = "\n".join(f.fmt() for f in blockers)
    assert blockers == [], (
        "Rule #94 BLANK gate reports unexpected blockers on the live repo:\n"
        + formatted
    )


# ---------------------------------------------------------------------------
# 8. JSON mode shape (bonus — proves the CLI surface is stable)
# ---------------------------------------------------------------------------
def test_json_mode_emits_expected_shape(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _redirect_gate_paths(monkeypatch, tmp_path)
    _make_store(tmp_path)
    _make_entry_points(tmp_path)
    _make_wizard_pages(tmp_path)
    _make_registry(tmp_path)
    rc = gate.main(["--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rule"].startswith("Rule #94 BLANK")
    assert "findings" in payload
    assert payload["blockers"] == 0
