"""Rule #59 — unit tests for ``tools/check_launcher_r7_21_complete.py``.

Covers the R7.21 Launch Platform Model acceptance gate AFTER the
J-R7.21.22 split (3D viewer + hotspots + lifecycle scrubber moved from
``Page23LaunchSetup.vue`` to ``LaunchPlatformPreviewRail.vue``, which
``MissionWizardLayout.vue`` mounts on the right rail).

The pre-fix gate was frozen on the old single-file layout and went red
on every PR after the split — a Rule #38 (consistency ≠ completeness)
+ Rule #11 (session closure) + Rule #59 (untested gate) compound
failure. These tests pin the new 3-file wiring contract so the same
class of drift cannot recur: removing a symbol from the canonical home
fails the gate immediately, AND putting symbols back in the old home
without rewiring the rail ALSO fails the gate (regression-of-regression
assertion).

Test inventory:

  1. Positive — canonical 3-file wiring passes `validate_launch_platform_wiring`.
  2. Negative — removing `LauncherComposer` from the rail file fails
     under the `rail` category.
  3. Negative — removing `LauncherTypePicker` from Page 2.3 fails
     under the `page_2_3` category.
  4. Negative — removing the rail template tag from
     `MissionWizardLayout.vue` fails under the `wizard_layout` category.
  5. Negative — removing the rail's import line from
     `MissionWizardLayout.vue` fails under `wizard_layout` (the
     `.vue` substring proves the import path is present).
  6. Negative — rail file deleted entirely → single `rail` violation
     with the explicit "file not found" message.
  7. Negative (regression-of-regression) — pre-J-R7.21.22 layout
     (5 viewer symbols inline in Page 2.3, empty rail) → gate FAILS
     because the rail is now the canonical home. Pins the gate
     against accidental re-merge.
  8. Positive — `validate_launch_platform_wiring` against the real
     repo returns zero violations (live smoke).
  9. CLI — `--repo-root <broken_tmp>` exits 1; `--report` over the
     same broken repo exits 0 (Rule #59 §smoke + exit-code contract).

@req SR-RULE59-001 Test-the-tester compliance (>= 5 cases per gate).
@req SR-LAUNCH-R7-21-CLOSURE-001 R7.21 acceptance gate contract.
@req Rule #11 — session closure parity.
@req Rule #15 — root-cause regression guard (prevents the
                pre-J-R7.21.22 drift from recurring).
@req Rule #59 — gate-tests live at
                tools/tests/test_check_launcher_r7_21_complete.py.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_launcher_r7_21_complete.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_launcher_r7_21_complete", GATE_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


# ---------------------------------------------------------------------------
# Repo scaffolds — minimal Vue files containing the EXACT substrings the
# gate's LAUNCH_PLATFORM_WIRING table expects. Mirrors the post-J-R7.21.22
# canonical layout: picker+form in Page 2.3, viewer+hotspots+scrubber in
# the rail, import+mount in the wizard shell.
# ---------------------------------------------------------------------------

_PAGE_2_3_CANONICAL = dedent(
    """\
    <script setup lang="ts">
    import LauncherTypePicker from '@/components/wizard/launchers/LauncherTypePicker.vue'
    import BaseLauncherForm from '@/components/wizard/launchers/BaseLauncherForm.vue'
    </script>
    <template>
      <LauncherTypePicker />
      <BaseLauncherForm />
    </template>
    """
)

_RAIL_CANONICAL = dedent(
    """\
    <script setup lang="ts">
    import LauncherComposer from '@/components/wizard/launchers/LauncherComposer.vue'
    import LauncherHotspots from '@/components/wizard/launchers/LauncherHotspots.vue'
    import LifecycleScrubber from '@/components/wizard/launchers/LifecycleScrubber.vue'
    import { computeLauncherHotspots } from '@/composables/useLauncherHotspots'
    import { vehicleDraftToSpec } from '@/composers/draftToSpec'
    </script>
    <template>
      <LauncherComposer />
      <LauncherHotspots />
      <LifecycleScrubber />
    </template>
    """
)

_LAYOUT_CANONICAL = dedent(
    """\
    <script setup lang="ts">
    import LaunchPlatformPreviewRail from '@/components/wizard/launchers/LaunchPlatformPreviewRail.vue'
    </script>
    <template>
      <aside>
        <LaunchPlatformPreviewRail />
      </aside>
    </template>
    """
)


def _make_repo_with_canonical_wiring(tmp_path: Path) -> Path:
    """Scaffold the 3 files the launch-platform wiring expects."""
    page_path = tmp_path / "web/src/views/stage2/Page23LaunchSetup.vue"
    rail_path = (
        tmp_path
        / "web/src/components/wizard/launchers/LaunchPlatformPreviewRail.vue"
    )
    layout_path = tmp_path / "web/src/views/stage2/MissionWizardLayout.vue"
    for p in (page_path, rail_path, layout_path):
        p.parent.mkdir(parents=True, exist_ok=True)
    page_path.write_text(_PAGE_2_3_CANONICAL, encoding="utf-8")
    rail_path.write_text(_RAIL_CANONICAL, encoding="utf-8")
    layout_path.write_text(_LAYOUT_CANONICAL, encoding="utf-8")
    return tmp_path


# ─── Test 1: canonical wiring passes ─────────────────────────────────────


def test_canonical_wiring_passes(gate, tmp_path: Path):
    repo = _make_repo_with_canonical_wiring(tmp_path)
    violations = gate.validate_launch_platform_wiring(repo)
    assert violations == [], (
        f"expected zero launch-platform violations; got: "
        f"{[str(v) for v in violations]}"
    )


# ─── Test 2: rail missing LauncherComposer → fail ─────────────────────────


def test_rail_missing_launcher_composer_fails(gate, tmp_path: Path):
    repo = _make_repo_with_canonical_wiring(tmp_path)
    rail = repo / "web/src/components/wizard/launchers/LaunchPlatformPreviewRail.vue"
    # Write a fresh rail file where `LauncherComposer` is entirely
    # absent (no import line, no path, no template tag, no comment).
    # A .replace() shortcut would leave the substring inside the
    # commented-out import path (`LauncherComposer.vue`) and the gate's
    # substring check would still satisfy — which is the right gate
    # behaviour, the wrong test technique.
    rail.write_text(
        dedent(
            """\
            <script setup lang="ts">
            import LauncherHotspots from '@/components/wizard/launchers/LauncherHotspots.vue'
            import LifecycleScrubber from '@/components/wizard/launchers/LifecycleScrubber.vue'
            import { computeLauncherHotspots } from '@/composables/useLauncherHotspots'
            import { vehicleDraftToSpec } from '@/composers/draftToSpec'
            </script>
            <template>
              <LauncherHotspots />
              <LifecycleScrubber />
            </template>
            """
        ),
        encoding="utf-8",
    )

    violations = gate.validate_launch_platform_wiring(repo)

    rail_violations = [v for v in violations if v.category == "rail"]
    assert rail_violations, (
        f"expected at least one [rail] violation after removing "
        f"LauncherComposer; got: {[str(v) for v in violations]}"
    )
    assert any("LauncherComposer" in v.message for v in rail_violations), (
        f"expected violation message to name 'LauncherComposer'; got: "
        f"{[str(v) for v in rail_violations]}"
    )


# ─── Test 3: Page 2.3 missing LauncherTypePicker → fail ──────────────────


def test_page_missing_launcher_type_picker_fails(gate, tmp_path: Path):
    repo = _make_repo_with_canonical_wiring(tmp_path)
    page = repo / "web/src/views/stage2/Page23LaunchSetup.vue"
    # Fresh page with only BaseLauncherForm — same rationale as the
    # rail test above (substring matching requires the symbol's
    # complete absence, including the import path).
    page.write_text(
        dedent(
            """\
            <script setup lang="ts">
            import BaseLauncherForm from '@/components/wizard/launchers/BaseLauncherForm.vue'
            </script>
            <template>
              <BaseLauncherForm />
            </template>
            """
        ),
        encoding="utf-8",
    )

    violations = gate.validate_launch_platform_wiring(repo)

    page_violations = [v for v in violations if v.category == "page_2_3"]
    assert page_violations
    assert any(
        "LauncherTypePicker" in v.message for v in page_violations
    ), f"got: {[str(v) for v in page_violations]}"


# ─── Test 4: MissionWizardLayout missing the rail TEMPLATE TAG → fail ────


def test_layout_missing_rail_template_mount_fails(gate, tmp_path: Path):
    repo = _make_repo_with_canonical_wiring(tmp_path)
    layout = repo / "web/src/views/stage2/MissionWizardLayout.vue"
    # Remove ONLY the template tag (keep the import) so the gate
    # catches the dead-code orphan scenario: imported but never used.
    layout.write_text(
        layout.read_text(encoding="utf-8").replace(
            "<LaunchPlatformPreviewRail />", "<!-- mount removed -->"
        ),
        encoding="utf-8",
    )

    violations = gate.validate_launch_platform_wiring(repo)

    layout_violations = [v for v in violations if v.category == "wizard_layout"]
    assert layout_violations, (
        f"expected at least one [wizard_layout] violation after removing "
        f"the rail template tag; got: {[str(v) for v in violations]}"
    )
    assert any(
        "<LaunchPlatformPreviewRail" in v.message for v in layout_violations
    ), f"got: {[str(v) for v in layout_violations]}"


# ─── Test 5: MissionWizardLayout missing the IMPORT line → fail ──────────


def test_layout_missing_rail_import_fails(gate, tmp_path: Path):
    repo = _make_repo_with_canonical_wiring(tmp_path)
    layout = repo / "web/src/views/stage2/MissionWizardLayout.vue"
    # Strip the import line (keep the template tag) — the `.vue`
    # substring then disappears because it only appears in the import
    # path. This catches the inverse orphan: template-tag-without-import
    # (Vue compile error that vue-tsc catches, but only AFTER the gate
    # would have caught it).
    layout.write_text(
        layout.read_text(encoding="utf-8").replace(
            "import LaunchPlatformPreviewRail "
            "from '@/components/wizard/launchers/LaunchPlatformPreviewRail.vue'",
            "// import removed",
        ),
        encoding="utf-8",
    )

    violations = gate.validate_launch_platform_wiring(repo)

    layout_violations = [v for v in violations if v.category == "wizard_layout"]
    assert layout_violations
    assert any(
        "LaunchPlatformPreviewRail.vue" in v.message for v in layout_violations
    ), f"got: {[str(v) for v in layout_violations]}"


# ─── Test 6: rail file deleted entirely → single [rail] violation ────────


def test_rail_file_absent_yields_single_file_violation(gate, tmp_path: Path):
    repo = _make_repo_with_canonical_wiring(tmp_path)
    rail = repo / "web/src/components/wizard/launchers/LaunchPlatformPreviewRail.vue"
    rail.unlink()

    violations = gate.validate_launch_platform_wiring(repo)

    rail_violations = [v for v in violations if v.category == "rail"]
    assert len(rail_violations) == 1, (
        f"expected exactly one [rail] violation for a missing file, got: "
        f"{[str(v) for v in rail_violations]}"
    )
    msg = rail_violations[0].message
    assert "not found" in msg, msg
    assert "LaunchPlatformPreviewRail.vue" in msg, msg


# ─── Test 7: regression-of-regression — pre-J-R7.21.22 layout fails ─────


def test_pre_j_r7_21_22_layout_still_fails(gate, tmp_path: Path):
    """If a future re-org moves the 5 viewer symbols back inline into
    Page 2.3 and leaves the rail empty (the pre-J-R7.21.22 state), the
    gate MUST still fail — because the rail is now the canonical home.

    This is the converse direction of the original CI failure that
    founded this rewrite: the gate then said `[page_2_3] missing
    LauncherComposer` while the wiring was actually correct (the
    symbol had moved to the rail). The converse must also be caught:
    putting the symbol back in Page 2.3 should NOT silently pass.
    """
    repo = _make_repo_with_canonical_wiring(tmp_path)

    # Put the 5 viewer symbols back inline in Page 2.3 (the pre-split
    # state).
    pre_split_page = dedent(
        """\
        <script setup lang="ts">
        import LauncherTypePicker from '@/components/wizard/launchers/LauncherTypePicker.vue'
        import BaseLauncherForm from '@/components/wizard/launchers/BaseLauncherForm.vue'
        import LauncherComposer from '@/components/wizard/launchers/LauncherComposer.vue'
        import LauncherHotspots from '@/components/wizard/launchers/LauncherHotspots.vue'
        import LifecycleScrubber from '@/components/wizard/launchers/LifecycleScrubber.vue'
        import { computeLauncherHotspots } from '@/composables/useLauncherHotspots'
        import { vehicleDraftToSpec } from '@/composers/draftToSpec'
        </script>
        <template>
          <LauncherTypePicker />
          <BaseLauncherForm />
          <LauncherComposer />
          <LauncherHotspots />
          <LifecycleScrubber />
        </template>
        """
    )

    # Empty the rail file (just an empty <script> + <template>).
    empty_rail = dedent(
        """\
        <script setup lang="ts"></script>
        <template></template>
        """
    )

    (repo / "web/src/views/stage2/Page23LaunchSetup.vue").write_text(
        pre_split_page, encoding="utf-8"
    )
    (
        repo
        / "web/src/components/wizard/launchers/LaunchPlatformPreviewRail.vue"
    ).write_text(empty_rail, encoding="utf-8")

    violations = gate.validate_launch_platform_wiring(repo)

    rail_violations = [v for v in violations if v.category == "rail"]
    # Every one of the 5 rail symbols should be reported missing.
    rail_missing = {
        sym
        for sym in (
            "LauncherComposer",
            "LauncherHotspots",
            "LifecycleScrubber",
            "computeLauncherHotspots",
            "vehicleDraftToSpec",
        )
        if any(sym in v.message for v in rail_violations)
    }
    assert rail_missing == {
        "LauncherComposer",
        "LauncherHotspots",
        "LifecycleScrubber",
        "computeLauncherHotspots",
        "vehicleDraftToSpec",
    }, (
        f"expected all 5 rail symbols flagged as missing; got: {rail_missing} "
        f"from violations: {[str(v) for v in rail_violations]}"
    )


# ─── Test 8: live-repo smoke — real repo wiring passes ───────────────────


def test_live_repo_wiring_passes(gate):
    """The real repo must pass `validate_launch_platform_wiring` after
    the J-R7.21.22 split + this gate rewrite. If this fails, the
    operator-visible launcher surface is genuinely broken — investigate
    the file the violation names BEFORE editing the gate or the table.
    """
    violations = gate.validate_launch_platform_wiring(REPO_ROOT)
    assert violations == [], (
        f"live repo failed launch-platform wiring check — investigate the "
        f"named file, do NOT relax the gate:\n"
        + "\n".join(str(v) for v in violations)
    )


# ─── Test 9: CLI exit-code contract — default blocks, --report does not ──


def test_cli_exit_code_contract(tmp_path: Path):
    """`--repo-root <broken>` must exit 1 by default and 0 under --report."""
    # Scaffold a broken repo: keep canonical wiring then strip one symbol.
    _make_repo_with_canonical_wiring(tmp_path)
    rail = (
        tmp_path
        / "web/src/components/wizard/launchers/LaunchPlatformPreviewRail.vue"
    )
    rail.write_text(
        rail.read_text(encoding="utf-8").replace(
            "import LauncherComposer", "// removed"
        ),
        encoding="utf-8",
    )

    # Default — blocking. Use --repo-root so the gate doesn't read the
    # outer repo state (which would muddy the assertion).
    result_blocking = subprocess.run(
        [
            sys.executable,
            str(GATE_PATH),
            "--repo-root",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result_blocking.returncode == 1, (
        f"expected exit 1 on broken repo (default blocking); got "
        f"{result_blocking.returncode}. stderr:\n{result_blocking.stderr}"
    )
    assert "LauncherComposer" in result_blocking.stderr

    # --report — advisory, must exit 0 on the same broken repo.
    result_report = subprocess.run(
        [
            sys.executable,
            str(GATE_PATH),
            "--repo-root",
            str(tmp_path),
            "--report",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result_report.returncode == 0, (
        f"expected exit 0 under --report; got {result_report.returncode}. "
        f"stderr:\n{result_report.stderr}"
    )
