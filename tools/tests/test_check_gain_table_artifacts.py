"""Unit tests for :file:`tools/check_gain_table_artifacts.py` (Rule #59).

The gate enforces Rule #67 (Artifact Provenance) + Rule #46 (Scheduled
Gains Discipline) by verifying that every ``control_gain_table`` block
in a rocket YAML that claims ``success_count > 0`` has the matching
``gain_table.json`` (plus ``gain_table.bin`` where the controller_kind
demands it) actually present on disk.

These tests prove the gate catches what it claims to catch:

  * Live-repo smoke — the real catalog passes after the Qabthah1 fix.
  * Negative — synthetic rocket with metadata lie is flagged.
  * Negative — LQR full-success without a ``.bin`` is flagged.
  * Positive — synthetic rocket with all artifacts present passes.
  * Edge — ``success_count == 0`` does not require any artifact.
  * Edge — partial-success LQR requires JSON only (binary skipped per
    the build tool's own contract).
  * Custom path — the ``path`` field is honoured verbatim.
  * Mode contract — ``--report`` exits 0 even when violations exist;
    ``--json`` emits parseable output.

@req Rule #59 (Test-the-Tester) + Rule #67 (Artifact Provenance) +
     Rule #46 (Scheduled Gains Discipline).
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "check_gain_table_artifacts.py"


def _run_gate(*args: str) -> subprocess.CompletedProcess:
    """Invoke the gate as a subprocess + capture stdout / stderr / code."""
    return subprocess.run(
        [sys.executable, str(GATE), *args],
        capture_output=True,
        text=True,
    )


def _seed_rocket(
    base: Path,
    rocket_id: str,
    *,
    controller_kind: str = "three-loop",
    success_count: int = 20,
    failure_count: int = 0,
    path: str = "gain_table.json",
    json_present: bool = True,
    bin_present: bool = False,
    block_under: str = "recommended_gnc",
) -> Path:
    """Create a synthetic rocket folder under ``base`` and return its dir.

    Mirrors the real catalog layout: a ``rocket_properties.yaml`` with
    the requested ``control_gain_table`` block, plus optional
    ``gain_table.{json,bin}`` files. The block lives under either
    ``recommended_gnc`` (default) or ``mission_envelope`` so both
    locations the live catalog uses are exercisable.
    """
    rocket_dir = base / rocket_id
    rocket_dir.mkdir(parents=True, exist_ok=True)

    gain_block = textwrap.dedent(
        f"""\
          control_gain_table:
            schema_version: 1
            controller_kind: {controller_kind}
            path: {path}
            json_sidecar_path: {path}
            mach_axis: [0.5, 1.0]
            altitude_axis_m: [0.0, 5000.0]
            mach_count: 2
            altitude_count: 2
            anchor_count: 4
            success_count: {success_count}
            failure_count: {failure_count}
            derived: true
        """
    )

    yaml_text = textwrap.dedent(
        f"""\
        schema_version:
          major: 2
          minor: 0
        meta:
          id: {rocket_id}
          display_name: {rocket_id}
          family: anti_tank_atgm
        geometry:
          length_m: 1.0
          diameter_m: 0.1
          fin_location_kind: tail
        mass:
          mass_dry_kg: 10.0
          mass_propellant_kg: 1.0
          cg_dry_body_m: [0.5, 0.0, 0.0]
          cg_propellant_body_m: [0.55, 0.0, 0.0]
        {block_under}:
          derived: true
        """
    )
    # Indent the gain_block by two spaces so it nests under the chosen parent.
    indented = "\n".join(
        "  " + line if line.strip() else line
        for line in gain_block.splitlines()
    )
    yaml_text += indented + "\n"

    (rocket_dir / "rocket_properties.yaml").write_text(
        yaml_text, encoding="utf-8"
    )

    if json_present:
        (rocket_dir / path).write_text(
            json.dumps({"stub": True}, indent=2), encoding="utf-8"
        )
    if bin_present:
        bin_name = Path(path).with_suffix(".bin").name
        (rocket_dir / bin_name).write_bytes(b"JGTB" + b"\x00" * 4)

    return rocket_dir


# ---------------------------------------------------------------------------
# Live-repo smoke (Rule #59 essential #5)
# ---------------------------------------------------------------------------
def test_live_repo_passes():
    """The real catalog must satisfy the gate after the Qabthah1 fix.

    This is the regression guard: someone deleting Qabthah1's
    ``gain_table.json`` (or any other ``success_count > 0`` block's
    matching artifact) would fail this test, exactly the silent gap
    the gate exists to prevent.
    """
    result = _run_gate("--check")
    assert result.returncode == 0, (
        f"live repo failed Rule #67 + #46 gate:\n"
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )
    assert "OK" in result.stdout
    assert "gain-table claim" in result.stdout


# ---------------------------------------------------------------------------
# Negative — the founding instance (Qabthah1-style lie)
# ---------------------------------------------------------------------------
def test_metadata_lie_is_caught(tmp_path: Path):
    """Synthetic rocket claims success but the JSON file is absent."""
    _seed_rocket(
        tmp_path,
        "qabthah_lie",
        controller_kind="three-loop",
        success_count=20,
        failure_count=0,
        json_present=False,
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 1, (
        f"gate failed to flag the metadata lie:\n"
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )
    assert "qabthah_lie" in result.stderr
    assert "gain_table.json" in result.stderr
    assert "Rule #67" in result.stderr
    assert "Rule #46" in result.stderr


# ---------------------------------------------------------------------------
# Negative — LQR full-success without the .bin blob
# ---------------------------------------------------------------------------
def test_lqr_full_success_requires_binary(tmp_path: Path):
    """``controller_kind: lqr`` + ``failure_count: 0`` ⇒ ``.bin`` mandatory.

    Mirrors ``tools/build_gain_schedule.py::main``, which writes
    ``gain_table.bin`` only when both conditions hold. A rocket whose
    metadata claims that combo without the binary on disk is lying.
    """
    _seed_rocket(
        tmp_path,
        "lqr_no_bin",
        controller_kind="lqr",
        success_count=4,
        failure_count=0,
        json_present=True,
        bin_present=False,
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 1
    assert "lqr_no_bin" in result.stderr
    assert "gain_table.bin" in result.stderr


# ---------------------------------------------------------------------------
# Positive — all artifacts present, no violation
# ---------------------------------------------------------------------------
def test_complete_lqr_rocket_passes(tmp_path: Path):
    """LQR rocket with both JSON + BIN files passes cleanly."""
    _seed_rocket(
        tmp_path,
        "lqr_ok",
        controller_kind="lqr",
        success_count=4,
        failure_count=0,
        json_present=True,
        bin_present=True,
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 0, (
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )
    assert "1 gain-table claim" in result.stdout


# ---------------------------------------------------------------------------
# Edge — success_count == 0 (failed design attempt, no artifact required)
# ---------------------------------------------------------------------------
def test_zero_success_does_not_require_artifact(tmp_path: Path):
    """A block recording a failed design attempt has nothing to lie about.

    The build tool exits 3 in that case + writes no JSON. The gate
    must therefore accept the absence as legitimate (per the contract
    docstring on the tool itself).
    """
    _seed_rocket(
        tmp_path,
        "all_failed",
        controller_kind="three-loop",
        success_count=0,
        failure_count=4,
        json_present=False,
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 0
    # The gate should report zero claims (the failed block is ignored).
    assert "0 gain-table claim" in result.stdout


# ---------------------------------------------------------------------------
# Edge — partial success on LQR requires JSON only (not .bin)
# ---------------------------------------------------------------------------
def test_partial_lqr_requires_json_only(tmp_path: Path):
    """``failure_count > 0`` + LQR ⇒ JSON required, binary skipped.

    The build tool only packs the LQR binary on full success. A
    partial-success LQR rocket with the JSON but no binary is honest;
    the gate must not over-fire.
    """
    _seed_rocket(
        tmp_path,
        "lqr_partial",
        controller_kind="lqr",
        success_count=3,
        failure_count=1,
        json_present=True,
        bin_present=False,
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 0, (
        f"gate spuriously demanded a .bin for partial-LQR success:\n"
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )


# ---------------------------------------------------------------------------
# Edge — custom path field
# ---------------------------------------------------------------------------
def test_custom_path_is_honoured(tmp_path: Path):
    """A block with ``path: gain_v2.json`` must be checked at that name.

    Defensive — if the schema later renames the artifact, the gate
    should follow the YAML's own declaration rather than hard-code
    ``gain_table.json``.
    """
    _seed_rocket(
        tmp_path,
        "custom_path",
        controller_kind="three-loop",
        success_count=4,
        failure_count=0,
        path="gain_v2.json",
        json_present=True,
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 0

    # Now delete the custom-named file and re-run — the gate must flag it.
    (tmp_path / "custom_path" / "gain_v2.json").unlink()
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 1
    assert "gain_v2.json" in result.stderr


# ---------------------------------------------------------------------------
# Mode contract — --report exits 0, --json emits machine output
# ---------------------------------------------------------------------------
def test_report_mode_never_blocks(tmp_path: Path):
    """``--report`` prints the violation but exits 0 (advisory)."""
    _seed_rocket(
        tmp_path,
        "qabthah_lie_2",
        success_count=20,
        json_present=False,
    )
    result = _run_gate("--report", "--rockets-dir", str(tmp_path))
    assert result.returncode == 0, (
        f"--report unexpectedly returned non-zero:\n{result.stderr}"
    )
    # The violation must still be visible (now on stdout in report mode).
    assert "qabthah_lie_2" in result.stdout


def test_json_mode_is_machine_readable(tmp_path: Path):
    """``--json`` emits a parseable structure listing every violation."""
    _seed_rocket(
        tmp_path,
        "lying",
        controller_kind="three-loop",
        success_count=20,
        json_present=False,
    )
    _seed_rocket(
        tmp_path,
        "honest",
        controller_kind="three-loop",
        success_count=4,
        json_present=True,
    )

    result = _run_gate("--json", "--rockets-dir", str(tmp_path))
    # --json with violations returns 1 unless --report is also specified.
    assert result.returncode in (0, 1)
    payload = json.loads(result.stdout)
    assert payload["claims_total"] == 2
    assert payload["violations_total"] == 1
    assert payload["violations"][0]["rocket_id"] == "lying"
    assert "gain_table.json" in payload["violations"][0]["missing"]


# ---------------------------------------------------------------------------
# Edge — block nested under mission_envelope (the Qabthah1 secondary path)
# ---------------------------------------------------------------------------
def test_mission_envelope_block_is_also_checked(tmp_path: Path):
    """Qabthah1's YAML keeps a duplicate block nested under
    ``mission_envelope``. The gate must recurse, not just look at
    ``recommended_gnc``.
    """
    _seed_rocket(
        tmp_path,
        "envelope_only",
        controller_kind="three-loop",
        success_count=20,
        json_present=False,
        block_under="mission_envelope",
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 1
    assert "envelope_only" in result.stderr
    assert "mission_envelope.control_gain_table" in result.stderr


# ---------------------------------------------------------------------------
# Edge — empty catalog directory
# ---------------------------------------------------------------------------
def test_empty_catalog_passes(tmp_path: Path):
    """An empty rockets directory means zero claims and zero violations."""
    # No rocket folders at all under tmp_path.
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 0
    assert "0 gain-table claim" in result.stdout


# ---------------------------------------------------------------------------
# Edge — missing catalog directory
# ---------------------------------------------------------------------------
def test_missing_catalog_dir_fails_loud(tmp_path: Path):
    """A non-existent rockets directory must exit 2 (distinct from drift)."""
    result = _run_gate("--check", "--rockets-dir", str(tmp_path / "does_not_exist"))
    assert result.returncode == 2
    assert "not found" in result.stderr.lower()
