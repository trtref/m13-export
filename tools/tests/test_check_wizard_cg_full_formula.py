"""Unit tests for :file:`tools/check_wizard_cg_full_formula.py` (Rule #59).

The gate enforces Rule #18 (physics-architecture parity) + Rule #74
(cross-field semantic consistency) by ensuring the two wizard clone
composers (`specToDraft.ts`, `familyDefaults.ts`) keep computing
`MassPropertiesSpec.wet.cg_x_m` via the mass-weighted shared helper
`@/composers/_massWeightedCg::massWeightedCgFullVehicle`, NOT by
piping `cg_propellant_body_m[0]` straight into the wet block.

These tests prove the gate catches what it claims to catch:

  * Live-repo smoke — the real wizard composers pass post-F-2 fix.
  * Negative — synthetic composer with the F-2 anti-pattern is flagged.
  * Negative — composer without the helper import is flagged.
  * Negative — composer that imports but never calls is flagged.
  * Negative — call site missing one of the four required arguments
    is flagged.
  * Negative — helper module without the mass-weighted formula is
    flagged (defence in depth — covers refactors of the helper itself).
  * Negative — helper module entirely absent is flagged.
  * Positive — synthetic composer with the correct pattern passes.
  * Mode contract — `--report` exits 0, `--json` emits parseable
    output.

@req Rule #59 (Test-the-Tester) + Rule #18 + Rule #23 + Rule #74.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "check_wizard_cg_full_formula.py"


def _run_gate(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GATE), *args],
        capture_output=True,
        text=True,
    )


def _seed_composers(
    base: Path,
    *,
    specToDraft_src: str,
    familyDefaults_src: str,
    helper_src: str | None,
) -> tuple[Path, Path, Path]:
    """Create a synthetic web/src/composers/ tree under base + helper file.

    Returns ``(specToDraft.ts, familyDefaults.ts, _massWeightedCg.ts)`` so
    callers can inspect / mutate / delete them.
    """
    composers = base / "web" / "src" / "composers"
    composers.mkdir(parents=True, exist_ok=True)
    p_spec = composers / "specToDraft.ts"
    p_fam = composers / "familyDefaults.ts"
    p_help = composers / "_massWeightedCg.ts"
    p_spec.write_text(specToDraft_src, encoding="utf-8")
    p_fam.write_text(familyDefaults_src, encoding="utf-8")
    if helper_src is not None:
        p_help.write_text(helper_src, encoding="utf-8")
    return p_spec, p_fam, p_help


# Canonical good composer skeleton — what the post-F-2 source looks like.
GOOD_COMPOSER = textwrap.dedent(
    """\
    import { massWeightedCgFullVehicle } from '@/composers/_massWeightedCg'

    export function buildSomething() {
      const dryMass = 11
      const propellantMass = 2
      const cgDry = 0.5
      const cgPropellant = 0.6
      const cgFullVehicle = massWeightedCgFullVehicle(
        dryMass,
        propellantMass,
        cgDry,
        cgPropellant,
      )
      return {
        wet: { cg_x_m: cgFullVehicle },
      }
    }
    """
)

GOOD_HELPER = textwrap.dedent(
    """\
    export function massWeightedCgFullVehicle(
      massDry: number,
      massPropellant: number,
      cgDry: number,
      cgPropellant: number,
    ): number {
      const total = massDry + massPropellant
      if (total <= 0) return cgDry
      return (massDry * cgDry + massPropellant * cgPropellant) / total
    }
    """
)


def _gate_against(tmp_path: Path) -> subprocess.CompletedProcess:
    """Re-invoke the gate with REPO_ROOT pinned at tmp_path via env.

    The gate hard-codes its scope via `Path(__file__).resolve().parents[1]`,
    so we copy the gate into the synthetic repo's tools/ folder and run
    it from there. That makes the gate read its scope-relative composer
    paths from the synthetic tree without monkey-patching internals.
    """
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir(exist_ok=True)
    gate_copy = tools_dir / GATE.name
    gate_copy.write_text(GATE.read_text(encoding="utf-8"), encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(gate_copy), "--check"],
        capture_output=True,
        text=True,
    )


# ---------------------------------------------------------------------------
# Live-repo smoke
# ---------------------------------------------------------------------------
def test_live_repo_passes_post_f2_fix():
    """The real wizard composers must satisfy the contract.

    Regression guard: reverting `specToDraft.ts` or `familyDefaults.ts`
    to the F-2 anti-pattern (`cg_x_m: cgPropellant,`) would fail this
    test immediately.
    """
    result = _run_gate("--check")
    assert result.returncode == 0, (
        f"live repo failed Rule #18 + #74 gate:\n"
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )
    assert "OK" in result.stdout
    assert "mass-weighted vehicle CG" in result.stdout


# ---------------------------------------------------------------------------
# Negative — the F-2 anti-pattern verbatim
# ---------------------------------------------------------------------------
def test_anti_pattern_revert_is_flagged(tmp_path: Path):
    """`cg_x_m: cgPropellant,` reappearing in either composer fails the gate."""
    bad = GOOD_COMPOSER.replace("cg_x_m: cgFullVehicle", "cg_x_m: cgPropellant")
    _seed_composers(
        tmp_path,
        specToDraft_src=bad,
        familyDefaults_src=GOOD_COMPOSER,
        helper_src=GOOD_HELPER,
    )
    result = _gate_against(tmp_path)
    assert result.returncode == 1, (
        f"gate failed to flag the F-2 revert:\n"
        f"--- stderr ---\n{result.stderr}"
    )
    assert "anti_pattern_present" in result.stderr
    assert "cg_x_m: cgPropellant" in result.stderr


# ---------------------------------------------------------------------------
# Negative — composer missing the helper import
# ---------------------------------------------------------------------------
def test_missing_helper_import_is_flagged(tmp_path: Path):
    """A composer that hand-rolls the math instead of importing fails."""
    bad = textwrap.dedent(
        """\
        // No import — hand-rolled below.
        export function build() {
          const dryMass = 1, propellantMass = 1, cgDry = 0.5, cgPropellant = 0.6
          const cg = (dryMass * cgDry + propellantMass * cgPropellant) / (dryMass + propellantMass)
          return { wet: { cg_x_m: cg } }
        }
        """
    )
    _seed_composers(
        tmp_path,
        specToDraft_src=bad,
        familyDefaults_src=GOOD_COMPOSER,
        helper_src=GOOD_HELPER,
    )
    result = _gate_against(tmp_path)
    assert result.returncode == 1
    assert "missing_import" in result.stderr


# ---------------------------------------------------------------------------
# Negative — import without invocation
# ---------------------------------------------------------------------------
def test_imported_but_never_called_is_flagged(tmp_path: Path):
    """Importing the helper but bypassing it (a refactor pitfall) fails."""
    bad = textwrap.dedent(
        """\
        import { massWeightedCgFullVehicle } from '@/composers/_massWeightedCg'

        export function build() {
          // never call the helper — silent regression
          const cgPropellant = 0.6
          return { wet: { cg_x_m: cgPropellant } }
        }
        """
    )
    _seed_composers(
        tmp_path,
        specToDraft_src=bad,
        familyDefaults_src=GOOD_COMPOSER,
        helper_src=GOOD_HELPER,
    )
    result = _gate_against(tmp_path)
    assert result.returncode == 1
    assert "no_invocation" in result.stderr or "anti_pattern_present" in result.stderr


# ---------------------------------------------------------------------------
# Negative — invocation missing one of the four required identifiers
# ---------------------------------------------------------------------------
def test_invocation_missing_identifier_is_flagged(tmp_path: Path):
    """A call that omits `cgPropellant` is structurally wrong."""
    bad = textwrap.dedent(
        """\
        import { massWeightedCgFullVehicle } from '@/composers/_massWeightedCg'

        export function build() {
          const dryMass = 1, propellantMass = 1, cgDry = 0.5
          // cgPropellant variable missing — call therefore can't reference it
          const cg = massWeightedCgFullVehicle(dryMass, propellantMass, cgDry, 0.0)
          return { wet: { cg_x_m: cg } }
        }
        """
    )
    _seed_composers(
        tmp_path,
        specToDraft_src=bad,
        familyDefaults_src=GOOD_COMPOSER,
        helper_src=GOOD_HELPER,
    )
    result = _gate_against(tmp_path)
    assert result.returncode == 1
    assert "incomplete_invocation" in result.stderr


# ---------------------------------------------------------------------------
# Negative — helper module lost the formula
# ---------------------------------------------------------------------------
def test_helper_module_missing_formula_is_flagged(tmp_path: Path):
    """If the helper itself stops computing the mass-weighted formula, fail."""
    broken_helper = textwrap.dedent(
        """\
        export function massWeightedCgFullVehicle(
          massDry: number,
          massPropellant: number,
          cgDry: number,
          cgPropellant: number,
        ): number {
          // Silent regression: just return the propellant centroid.
          return cgPropellant
        }
        """
    )
    _seed_composers(
        tmp_path,
        specToDraft_src=GOOD_COMPOSER,
        familyDefaults_src=GOOD_COMPOSER,
        helper_src=broken_helper,
    )
    result = _gate_against(tmp_path)
    assert result.returncode == 1
    assert "formula_drift" in result.stderr


# ---------------------------------------------------------------------------
# Negative — helper module entirely absent
# ---------------------------------------------------------------------------
def test_helper_module_absent_is_flagged(tmp_path: Path):
    """Deleting the helper module breaks every consumer."""
    _seed_composers(
        tmp_path,
        specToDraft_src=GOOD_COMPOSER,
        familyDefaults_src=GOOD_COMPOSER,
        helper_src=None,
    )
    result = _gate_against(tmp_path)
    assert result.returncode == 1
    assert "missing_helper" in result.stderr


# ---------------------------------------------------------------------------
# Positive — synthetic good composer passes
# ---------------------------------------------------------------------------
def test_good_synthetic_composer_passes(tmp_path: Path):
    """A synthetic post-F-2-style composer + helper passes cleanly."""
    _seed_composers(
        tmp_path,
        specToDraft_src=GOOD_COMPOSER,
        familyDefaults_src=GOOD_COMPOSER,
        helper_src=GOOD_HELPER,
    )
    result = _gate_against(tmp_path)
    assert result.returncode == 0, (
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )
    assert "OK" in result.stdout


# ---------------------------------------------------------------------------
# Mode contract — --report exits 0, --json emits machine output
# ---------------------------------------------------------------------------
def test_report_mode_never_blocks(tmp_path: Path):
    """`--report` prints the violation but exits 0 (advisory)."""
    bad = GOOD_COMPOSER.replace("cg_x_m: cgFullVehicle", "cg_x_m: cgPropellant")
    _seed_composers(
        tmp_path,
        specToDraft_src=bad,
        familyDefaults_src=GOOD_COMPOSER,
        helper_src=GOOD_HELPER,
    )
    # Build the synthetic tree + run the gate in --report mode.
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir(exist_ok=True)
    gate_copy = tools_dir / GATE.name
    gate_copy.write_text(GATE.read_text(encoding="utf-8"), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(gate_copy), "--report"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "anti_pattern_present" in result.stdout


def test_json_mode_is_machine_readable(tmp_path: Path):
    """`--json` emits a parseable structure listing every violation."""
    bad = GOOD_COMPOSER.replace("cg_x_m: cgFullVehicle", "cg_x_m: cgPropellant")
    _seed_composers(
        tmp_path,
        specToDraft_src=bad,
        familyDefaults_src=GOOD_COMPOSER,
        helper_src=GOOD_HELPER,
    )
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir(exist_ok=True)
    gate_copy = tools_dir / GATE.name
    gate_copy.write_text(GATE.read_text(encoding="utf-8"), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(gate_copy), "--json"],
        capture_output=True,
        text=True,
    )
    payload = json.loads(result.stdout)
    assert payload["violations_total"] >= 1
    rules = [v["rule"] for v in payload["violations"]]
    assert "anti_pattern_present" in rules
