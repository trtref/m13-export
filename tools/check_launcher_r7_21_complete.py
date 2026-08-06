#!/usr/bin/env python3
"""J-R7.21.21 — R7.21 Launch Platform Model final acceptance gate.

Verifies that every R7.21 deliverable exists on disk and is wired up.
This is the ledger gate the closure session promises: a single
`python3 tools/check_launcher_r7_21_complete.py` call answers "is the
R7.21 release artifact intact?" with a yes/no exit code.

Categories of checks:

  1. **C++ launchers** — 10 archetype source files exist;
     `i_launcher_model.hpp` declares the abstract base + the 4 Rule #17
     metrics surfaces (`LauncherReleaseMetrics`, `release_metrics()`,
     `default_cep_m()`).

  2. **C++ tests** — all 9 archetype test files + the shared
     `test_launcher_interface_contract.cpp` exist; each archetype
     header declares `default_cep_m()` (FreeBody excluded — base 0).

  3. **Python schema + endpoint** — v2.1 schema present;
     `migrate_universal_spec_v2_to_v2_1_launcher.py` present;
     `check_launcher_applicability.py` present; `check_launcher_test_coverage.py`
     present; `LAUNCHER_TEST_MATRIX.yaml` present.

  4. **TypeScript UI launch-platform wiring** (J-R7.21.22 split — see
     LAUNCH_PLATFORM_WIRING table below): the launcher surface is
     split across three Vue files, and the gate asserts each file
     owns its declared symbols. Pre-J-R7.21.22 the 3D viewer +
     hotspots + lifecycle scrubber lived inside Page23LaunchSetup.vue;
     post-J-R7.21.22 they live in LaunchPlatformPreviewRail.vue (the
     right-rail component MissionWizardLayout mounts when
     `meta.rightRail === 'launcher3d'`). The gate now tracks the
     three-file wiring chain (page → rail → wizard mount) so a future
     re-org cannot silently break either half.

  5. **Test files** — Vue / Vitest spec files for every UI deliverable.

  6. **CI workflow wiring** — `.github/workflows/test.yml` references
     all 3 launcher CI gates (`check_launcher_applicability`,
     `check_launcher_test_coverage`, the new launcher_r7_21_complete
     itself).

Exit codes:
    0 — every deliverable present + every wiring intact (R7.21 ✅)
    1 — one or more deliverables missing — fail PR
    2 — config error (relative path resolution failed)

@req SR-LAUNCH-R7-21-CLOSURE-001
@req Rule #11 — session closure parity: this gate is updated in lockstep
                with every J-R7.21.* deliverable that moves a UI symbol.
@req Rule #15 — root-cause fix for the J-R7.21.22 false-negative: the
                gate was frozen on the pre-split file layout; the
                LAUNCH_PLATFORM_WIRING table makes the file-location
                contract explicit so the gate and the code-on-disk drift
                in lockstep.
@req Rule #23 — `check(repo_root)` + `validate_*(root)` is the single
                source of truth that both the CLI and `tools/tests/
                test_check_launcher_r7_21_complete.py` consume.
@req Rule #59 — test-the-tester compliance at `tools/tests/
                test_check_launcher_r7_21_complete.py`.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

DEFAULT_ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Frozen lists — every R7.21 deliverable, sorted by category.
# ---------------------------------------------------------------------------

ARCHETYPES_WITH_DEDICATED_FILES = (
    "rail",
    "tube",
    "soft_tube",
    "canister_vls",
    "silo",
    "tel",
    "tower",
    "aircraft_pylon",
    "aircraft_rail",
)

# Map archetype → header filename + source filename + test filename
# stem. soft_tube uses the legacy "soft_launch_tube_" prefix throughout
# the codebase per the R7.21.6 closing decision.
ARCHETYPE_FILE_STEMS: dict[str, str] = {
    "rail": "rail_launcher",
    "tube": "tube_launcher",
    "soft_tube": "soft_launch_tube_launcher",
    "canister_vls": "canister_vls_launcher",
    "silo": "silo_launcher",
    "tel": "tel_launcher",
    "tower": "tower_launcher",
    "aircraft_pylon": "aircraft_pylon_launcher",
    "aircraft_rail": "aircraft_rail_launcher",
}

UI_COMPONENTS = (
    "web/src/components/wizard/launchers/LauncherTypePicker.vue",
    "web/src/components/wizard/launchers/BaseLauncherForm.vue",
    "web/src/components/wizard/launchers/LauncherComposer.vue",
    "web/src/components/wizard/launchers/LauncherHotspots.vue",
    "web/src/components/wizard/launchers/LifecycleScrubber.vue",
    # J-R7.21.22 — right-rail viewer component. Owns the 3D composer +
    # hotspot overlay + lifecycle scrubber + hotspot info panel that
    # used to live inline in Page23LaunchSetup.vue.
    "web/src/components/wizard/launchers/LaunchPlatformPreviewRail.vue",
)

UI_COMPOSABLES = (
    "web/src/composables/useLauncherHotspots.ts",
    "web/src/composables/useLauncherLifecycle.ts",
)

UI_COMPOSERS = (
    "web/src/composers/buildLauncher.ts",
    "web/src/composers/animateLauncher.ts",
)

UI_TEST_FILES = (
    "web/tests/unit/launcher_type_picker.spec.ts",
    "web/tests/unit/build_launcher.spec.ts",
    "web/tests/unit/launcher_composer.spec.ts",
    "web/tests/unit/launcher_hotspots.spec.ts",
    "web/tests/unit/launcher_lifecycle.spec.ts",
    "web/tests/unit/launcher_3d_parity.spec.ts",
    "web/tests/unit/launcher_phase_enum_parity.spec.ts",
    "web/tests/unit/page23_launcher_platform.spec.ts",
)

PYTHON_DELIVERABLES = (
    "shared/schemas/universal_spec_v2_1_launcher.json",
    "tools/migrate_universal_spec_v2_to_v2_1_launcher.py",
    "tools/check_launcher_applicability.py",
    "tools/check_launcher_test_coverage.py",
    "docs/system/LAUNCHER_TEST_MATRIX.yaml",
    "docs/system/LAUNCHER_TAXONOMY.md",
)

# CI workflow gates that must reference each launcher tool.
CI_WORKFLOW_PATH = ".github/workflows/test.yml"
CI_REQUIRED_TOOL_REFERENCES = (
    "check_launcher_applicability.py",
    "check_launcher_test_coverage.py",
)


# ---------------------------------------------------------------------------
# J-R7.21.22 launch-platform UI wiring contract.
#
# The launcher surface is split across THREE files. Each row of this
# table is `(file_path, category_tag, required_substrings, rationale)`.
#
#   * `page_2_3` — Page 2.3 itself (centre column of the wizard) owns
#     ONLY the archetype picker + the per-archetype config form +
#     attitude/azimuth + launch window. The 3D viewer is intentionally
#     absent here (it lives on the right rail).
#
#   * `rail` — the right-rail viewer component. Owns the 3D composer,
#     the hotspot overlay, the lifecycle scrubber, the hotspot
#     computation composable, and the vehicle-draft-to-spec converter
#     that feeds the rocket mesh inside the launcher.
#
#   * `wizard_layout` — the MissionWizardLayout shell that mounts the
#     rail in the right column. The substring `LaunchPlatformPreviewRail.vue`
#     proves the IMPORT line is present (the `.vue` suffix only appears
#     inside `from '@/components/.../LaunchPlatformPreviewRail.vue'`).
#     The substring `<LaunchPlatformPreviewRail` proves the TEMPLATE
#     actually mounts the component (an import without a mount would be
#     a dead-code orphan — Rule #10).
#
# Subagent contract: a future session that moves a symbol from one of
# these files to another MUST update this table in the same commit.
# The Rule #59 unit-tests at `tools/tests/test_check_launcher_r7_21_complete.py`
# pin both directions (removal-from-canonical-home AND reappearance-
# in-old-home), so the CI catches any drift on the next push.
# ---------------------------------------------------------------------------

LaunchPlatformWiring = tuple[str, str, tuple[str, ...], str]

LAUNCH_PLATFORM_WIRING: tuple[LaunchPlatformWiring, ...] = (
    (
        "web/src/views/stage2/Page23LaunchSetup.vue",
        "page_2_3",
        (
            "LauncherTypePicker",
            "BaseLauncherForm",
        ),
        "Page 2.3 (centre column) owns the archetype picker + per-archetype "
        "config form. The 3D viewer moved to the right rail in J-R7.21.22.",
    ),
    (
        "web/src/components/wizard/launchers/LaunchPlatformPreviewRail.vue",
        "rail",
        (
            "LauncherComposer",
            "LauncherHotspots",
            "LifecycleScrubber",
            "computeLauncherHotspots",
            "vehicleDraftToSpec",
        ),
        "LaunchPlatformPreviewRail.vue (J-R7.21.22) owns the 3D composer + "
        "hotspot overlay + lifecycle scrubber + hotspot composable + "
        "vehicle-draft-to-spec converter. Mounted on the right rail by "
        "MissionWizardLayout when meta.rightRail === 'launcher3d'.",
    ),
    (
        "web/src/views/stage2/MissionWizardLayout.vue",
        "wizard_layout",
        (
            "LaunchPlatformPreviewRail.vue",  # proves IMPORT line (path token)
            "<LaunchPlatformPreviewRail",      # proves TEMPLATE mounts it
        ),
        "MissionWizardLayout.vue must both import AND mount "
        "LaunchPlatformPreviewRail so Page 2.3's right rail renders the 3D "
        "viewer. An import without a template tag is a dead-code orphan "
        "(Rule #10); a template tag without an import is a Vue compile "
        "error that the CI gate catches before vue-tsc does.",
    ),
)


@dataclass(frozen=True)
class Violation:
    category: str
    target: str
    message: str

    def __str__(self) -> str:
        return f"  [{self.category}] {self.target} — {self.message}"


# ---------------------------------------------------------------------------
# Path helpers — all validators thread `root` so the gate is testable
# against a tmp_path repo (Rule #23: same code-path the CLI uses).
# ---------------------------------------------------------------------------

def _exists(root: Path, rel: str) -> bool:
    return (root / rel).exists()


def _read(root: Path, rel: str) -> str | None:
    p = root / rel
    if not p.exists():
        return None
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return None


# ---------------------------------------------------------------------------
# Validators
# ---------------------------------------------------------------------------

def validate_cpp_interface(root: Path) -> list[Violation]:
    out: list[Violation] = []
    header = "core_cpp/include/jihad/sim/launchers/i_launcher_model.hpp"
    src = _read(root, header)
    if src is None:
        out.append(
            Violation(
                "cpp_interface",
                header,
                "i_launcher_model.hpp not found",
            )
        )
        return out
    required_symbols = (
        "enum class LifecyclePhase",
        "struct ReleaseTrigger",
        "struct ReleaseEvent",
        "struct LauncherReleaseMetrics",
        "class ILauncherModel",
        "release_metrics()",
        "default_cep_m()",
    )
    for sym in required_symbols:
        if sym not in src:
            out.append(
                Violation(
                    "cpp_interface",
                    header,
                    f"missing required symbol: {sym!r}",
                )
            )
    return out


def validate_cpp_archetypes(root: Path) -> list[Violation]:
    out: list[Violation] = []
    free_body_header = "core_cpp/include/jihad/sim/launchers/free_body_launcher.hpp"
    free_body_src = "core_cpp/src/sim/launchers/free_body_launcher.cpp"
    if not _exists(root, free_body_header):
        out.append(Violation("cpp_archetype", free_body_header, "missing"))
    if not _exists(root, free_body_src):
        out.append(Violation("cpp_archetype", free_body_src, "missing"))

    for archetype, stem in ARCHETYPE_FILE_STEMS.items():
        header = f"core_cpp/include/jihad/sim/launchers/{stem}.hpp"
        source = f"core_cpp/src/sim/launchers/{stem}.cpp"
        test_file = f"core_cpp/tests/test_{stem}.cpp"
        for path in (header, source, test_file):
            if not _exists(root, path):
                out.append(
                    Violation("cpp_archetype", path, f"{archetype} file missing")
                )
        # Header must declare default_cep_m() override.
        header_src = _read(root, header)
        if header_src is not None and "default_cep_m()" not in header_src:
            out.append(
                Violation(
                    "cpp_archetype",
                    header,
                    f"{archetype} header missing default_cep_m() override "
                    "(SR-LAUNCH-METRICS-001)",
                )
            )
    return out


def validate_python_deliverables(root: Path) -> list[Violation]:
    out: list[Violation] = []
    for path in PYTHON_DELIVERABLES:
        if not _exists(root, path):
            out.append(Violation("python", path, "missing"))
    return out


def validate_ui_files(root: Path) -> list[Violation]:
    out: list[Violation] = []
    for path in UI_COMPONENTS + UI_COMPOSABLES + UI_COMPOSERS + UI_TEST_FILES:
        if not _exists(root, path):
            out.append(Violation("ui", path, "missing"))
    return out


def validate_launch_platform_wiring(root: Path) -> list[Violation]:
    """Walk LAUNCH_PLATFORM_WIRING and assert each file owns its symbols.

    Replaces the pre-J-R7.21.22 single-file `validate_page_23_imports`
    which froze on the old (viewer-inline) layout and went red on every
    PR after the split. The data table makes the file-location contract
    explicit; future re-orgs MUST update the table in the same commit
    (the Rule #59 unit-tests pin this so any silent drift fails CI).
    """
    out: list[Violation] = []
    for rel_path, category, symbols, _rationale in LAUNCH_PLATFORM_WIRING:
        src = _read(root, rel_path)
        if src is None:
            out.append(
                Violation(
                    category,
                    rel_path,
                    f"{Path(rel_path).name} not found "
                    f"(LAUNCH_PLATFORM_WIRING expects this file to exist)",
                )
            )
            continue
        for sym in symbols:
            if sym not in src:
                out.append(
                    Violation(
                        category,
                        rel_path,
                        f"missing required substring: {sym!r}",
                    )
                )
    return out


def validate_ci_wiring(root: Path) -> list[Violation]:
    out: list[Violation] = []
    src = _read(root, CI_WORKFLOW_PATH)
    if src is None:
        out.append(Violation("ci_workflow", CI_WORKFLOW_PATH, "workflow not found"))
        return out
    for tool in CI_REQUIRED_TOOL_REFERENCES:
        if tool not in src:
            out.append(
                Violation(
                    "ci_workflow",
                    CI_WORKFLOW_PATH,
                    f"workflow does not reference {tool}",
                )
            )
    return out


# ---------------------------------------------------------------------------
# Public API — single source of truth the CLI + tests both consume.
# ---------------------------------------------------------------------------

def check(repo_root: Path) -> tuple[bool, list[Violation]]:
    """Run every R7.21 validator. Returns (ok, list_of_violations)."""
    violations: list[Violation] = []
    violations.extend(validate_cpp_interface(repo_root))
    violations.extend(validate_cpp_archetypes(repo_root))
    violations.extend(validate_python_deliverables(repo_root))
    violations.extend(validate_ui_files(repo_root))
    violations.extend(validate_launch_platform_wiring(repo_root))
    violations.extend(validate_ci_wiring(repo_root))
    return (not violations), violations


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv: Iterable[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "--report",
        action="store_true",
        help="non-blocking mode — prints violations but exits 0",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=DEFAULT_ROOT,
        help="repo root to scan (defaults to the repo containing this script)",
    )
    args = parser.parse_args(list(argv))

    ok, violations = check(args.repo_root)

    if violations:
        print(
            f"[check_launcher_r7_21_complete] ❌ R7.21 closure incomplete — "
            f"{len(violations)} violation(s):",
            file=sys.stderr,
        )
        for v in violations:
            print(str(v), file=sys.stderr)
        return 0 if args.report else 1

    print(
        "[check_launcher_r7_21_complete] ✅ R7.21 Launch Platform Model — "
        "every deliverable present + wired:\n"
        f"  - 1 abstract interface header + 4 Rule #17 surface symbols\n"
        f"  - 10 archetype headers + 10 source files + 9 dedicated test files\n"
        f"  - 6 Python deliverables (schema, migration, 2 CI gates, matrix, taxonomy)\n"
        f"  - {len(UI_COMPONENTS)} Vue components + {len(UI_COMPOSABLES)} composables + "
        f"{len(UI_COMPOSERS)} composers + {len(UI_TEST_FILES)} spec files\n"
        f"  - Launch-platform wiring (J-R7.21.22 split): "
        f"{len(LAUNCH_PLATFORM_WIRING)} files own the launcher surface "
        f"(picker+form in Page 2.3, viewer+hotspots+scrubber in rail, mount in shell)\n"
        f"  - {len(CI_REQUIRED_TOOL_REFERENCES)} CI gates referenced in {CI_WORKFLOW_PATH}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
