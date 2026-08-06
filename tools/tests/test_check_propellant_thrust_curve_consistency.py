"""Unit tests for tools/check_propellant_thrust_curve_consistency.py (Rule #59).

The gate enforces Rule #74 invariant #5 (declared propellant mass agrees
with ∫mdot dt from thrust_curve.csv within ±tol_pct). These tests prove
the gate catches what it claims to catch:

  * Live-repo smoke — the real catalog passes (with the J-F3 MOCK_DEBT
    allow-list entries treated as `[TRACKED]`, not blocking).
  * Pure-predicate sanity — the Rule #74 `propellant_mass_consistent_with_burned`
    function honours the tolerance contract.
  * Negative — synthetic rocket with mass=10 and CSV integrating to 20
    is flagged as a blocking violation.
  * Negative — multi-stage rocket where stage[1] shares stage[0]'s CSV
    (the actual catalog bug ph2_n/ph2_n exhibit) is flagged stage-by-
    stage.
  * Positive — synthetic rocket within tolerance passes.
  * Edge — CSV without mdot column is skipped with a documented reason
    (no false-positive on the 42 mdot-less catalog rockets).
  * Edge — propellant kind without a thrust curve (warhead, coast) is
    skipped quietly.
  * Edge — non-positive declared mass is skipped (Rule #74 invariant #4
    handles powered⇔mass>0 separately).
  * Allow-list — a MOCK_DEBT entry with the matching id pattern
    downgrades a failing rocket to `[TRACKED]` (gate exits 0 unless
    `--no-allow-list`).
  * Mode contract — `--check` blocks, `--report` always exits 0,
    `--json` emits machine-readable output.

@req Rule #59 (Test-the-Tester) + Rule #74 (Cross-Field Invariant)
     + Rule #18 (Physics-Architecture parity).
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "tools" / "check_propellant_thrust_curve_consistency.py"

# Re-import the predicate directly so the pure-function sanity tests
# don't need the subprocess overhead.
sys.path.insert(0, str(ROOT / "py_glue"))
from m13_py.server._invariants import (  # noqa: E402
    propellant_mass_consistent_with_burned,
)


def _run_gate(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GATE), *args],
        capture_output=True,
        text=True,
    )


def _seed_rocket(
    base: Path,
    rocket_id: str,
    *,
    declared_mp_kg: float | None = 1.0,
    csv_rows: list[tuple[float, float, float | None]] | None = None,
    second_stage_declared_mp: float | None = None,
    second_stage_shares_csv: bool = False,
    propellant_kind: str = "solid",
) -> Path:
    """Create a synthetic catalog rocket under ``base`` and return its dir.

    ``csv_rows`` is a list of (time_s, thrust_N, mdot_kg_s|None) tuples.
    When ``mdot`` is ``None`` for any row, the CSV is written without a
    ``mdot`` column (simulates the catalog's 42 mdot-less rockets).
    """
    rocket_dir = base / rocket_id
    rocket_dir.mkdir(parents=True, exist_ok=True)
    csv_name = "thrust_curve.csv"

    # ── Write thrust_curve.csv ─────────────────────────────────────
    has_mdot = csv_rows is not None and all(r[2] is not None for r in csv_rows)
    csv_path = rocket_dir / csv_name
    if csv_rows is None:
        # No CSV at all — exercise the "no thrust_curve_csv on disk"
        # skip branch.
        pass
    else:
        if has_mdot:
            header = "Time [s],Thrust [N],mdot [kg/s]\n"
            body = "\n".join(f"{t},{th},{md}" for t, th, md in csv_rows)
        else:
            header = "Time [s],Thrust [N]\n"
            body = "\n".join(f"{t},{th}" for t, th, _ in csv_rows)
        csv_path.write_text(header + body + "\n", encoding="utf-8")

    # ── Write rocket_properties.yaml ──────────────────────────────
    stages_yaml = [
        textwrap.dedent(
            f"""\
            - stage_id: main
              propellant: {propellant_kind}
              mass:
                mass_dry_kg: 10.0
                mass_propellant_kg: {declared_mp_kg if declared_mp_kg is not None else 0}
              {propellant_kind}:
                thrust_curve_csv: {csv_name if csv_rows is not None else ''}
              role: boost
              separation_mode: cold
            """
        ).rstrip()
    ]
    if second_stage_declared_mp is not None:
        # Multi-stage rocket that intentionally shares the same CSV —
        # the exact pattern ph2_n + ph2_n exhibit.
        stages_yaml.append(
            textwrap.dedent(
                f"""\
                - stage_id: sustain
                  propellant: {propellant_kind}
                  mass:
                    mass_dry_kg: 5.0
                    mass_propellant_kg: {second_stage_declared_mp}
                  {propellant_kind}:
                    thrust_curve_csv: {csv_name if second_stage_shares_csv else ''}
                  role: sustain
                  separation_mode: cold
                """
            ).rstrip()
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
          mass_propellant_kg: {declared_mp_kg if declared_mp_kg is not None else 0}
          cg_dry_body_m: [0.5, 0, 0]
          cg_propellant_body_m: [0.55, 0, 0]
        stages:
        """
    )
    for s in stages_yaml:
        yaml_text += s + "\n"
    (rocket_dir / "rocket_properties.yaml").write_text(yaml_text, encoding="utf-8")
    return rocket_dir


def _trapz_rows(declared: float, *, sample: float, total: float) -> list[tuple[float, float, float]]:
    """Build N CSV rows whose ∫mdot dt ≈ ``total``.

    Constant mdot ⇒ trapezoidal integral over [0, sample] = mdot · sample.
    """
    mdot = total / sample
    # 5 evenly-spaced points; constant mdot keeps trapz exact.
    return [(t, 1000.0, mdot) for t in [0.0, sample * 0.25, sample * 0.5, sample * 0.75, sample]]


# ---------------------------------------------------------------------------
# Live-repo smoke (Rule #59 essential #5)
# ---------------------------------------------------------------------------
def test_live_repo_passes_with_tracked_allow_list():
    """The real catalog must satisfy the gate via the J-F3 MOCK_DEBT entries.

    Regression guard: if someone adds a new rocket with declared/CSV
    drift > 3 % and forgets the allow-list entry, this test fails.
    Equally, if the ph2_n + ph2_n allow-list entries are removed
    without the catalog being fixed, this test fails.
    """
    result = _run_gate("--check")
    assert result.returncode == 0, (
        f"live repo failed Rule #74 invariant #5 gate:\n"
        f"--- stdout ---\n{result.stdout}\n"
        f"--- stderr ---\n{result.stderr}"
    )
    # The summary line carries the tally we expect today.
    assert "checked" in result.stdout
    assert "tracked" in result.stdout
    # Qabthah1 is the F-3 founding instance and must pass at 3 %.
    assert "Qabthah1" in result.stdout


# ---------------------------------------------------------------------------
# Pure-predicate sanity (Rule #74 contract)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("declared", "burned", "tol", "expected"),
    [
        (1.63, 1.586, 3.0, True),    # Qabthah1 actual numbers
        (1.63, 1.586, 2.0, False),   # tighter tolerance fails Qabthah1
        (100.0, 99.0, 1.0, True),    # exactly at edge → passes (predicate uses <=)
        (100.0, 99.0, 0.9, False),   # just under edge → fails
        (100.0, 99.5, 1.0, True),    # 0.5 % drift → passes 1 %
        (None, 1.0, 3.0, True),      # None on either side → skip
        (1.0, None, 3.0, True),
        (0.0, 0.0, 3.0, True),       # both zero → predicate skips (Rule #74 #4 handles)
        (-0.5, 1.0, 3.0, True),      # negative declared → skip (Rule #74 #4 owns)
    ],
)
def test_predicate_tolerance_contract(declared, burned, tol, expected):
    """Exhaust the predicate's documented contract."""
    assert propellant_mass_consistent_with_burned(declared, burned, tol_pct=tol) is expected


# ---------------------------------------------------------------------------
# Negative — single-stage with drift > tolerance
# ---------------------------------------------------------------------------
def test_single_stage_drift_above_tolerance_is_flagged(tmp_path: Path):
    """declared=10 kg, CSV integrates to 20 kg → 100 % drift → blocking."""
    _seed_rocket(
        tmp_path,
        "drift_rocket",
        declared_mp_kg=10.0,
        csv_rows=_trapz_rows(10.0, sample=5.0, total=20.0),
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path), "--no-allow-list")
    assert result.returncode == 1
    assert "drift_rocket" in result.stderr
    assert "FAIL" in result.stderr
    assert "Rule #74" in result.stderr


# ---------------------------------------------------------------------------
# Negative — multi-stage shared-CSV bug (ph2_n / ph2_n pattern)
# ---------------------------------------------------------------------------
def test_multistage_shared_csv_flagged_stage_by_stage(tmp_path: Path):
    """Stage[1] reuses stage[0]'s CSV → its declared mass cannot match.

    The ph2_n / ph2_n founding pattern: a multi-stage rocket where
    stage[1] points at stage[0]'s `thrust_curve.csv`. The gate runs
    one check per stage, so stage[0] passes (matched correctly) while
    stage[1] fails (declared mass disagrees with the shared integral).
    """
    _seed_rocket(
        tmp_path,
        "shared_csv_rocket",
        declared_mp_kg=10.0,
        csv_rows=_trapz_rows(10.0, sample=5.0, total=10.0),  # stage[0] OK
        second_stage_declared_mp=1.0,                          # stage[1] declares 1 kg
        second_stage_shares_csv=True,                          # but shares the 10-kg CSV
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path), "--no-allow-list")
    assert result.returncode == 1
    out = result.stdout + result.stderr
    # Both stages appear; stage[0] OK, stage[1] FAIL.
    assert "shared_csv_rocket/stages[0]" in out
    assert "shared_csv_rocket/stages[1]" in out
    assert "FAIL" in result.stderr


# ---------------------------------------------------------------------------
# Positive — single-stage within tolerance
# ---------------------------------------------------------------------------
def test_within_tolerance_passes(tmp_path: Path):
    """declared=10 kg, CSV integrates to 10.2 kg → 2 % drift → passes 3 %."""
    _seed_rocket(
        tmp_path,
        "honest_rocket",
        declared_mp_kg=10.0,
        csv_rows=_trapz_rows(10.0, sample=5.0, total=10.2),
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 0
    assert "honest_rocket" in result.stdout
    assert "FAIL" not in result.stdout


# ---------------------------------------------------------------------------
# Edge — CSV without mdot column is SKIPPED (not failed)
# ---------------------------------------------------------------------------
def test_csv_without_mdot_is_skipped(tmp_path: Path):
    """The 42 mdot-less catalog rockets must not false-positive."""
    _seed_rocket(
        tmp_path,
        "no_mdot_rocket",
        declared_mp_kg=10.0,
        csv_rows=[(0.0, 1000.0, None), (1.0, 1000.0, None), (2.0, 0.0, None)],
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 0
    assert "no usable mdot column" in result.stdout
    assert "FAIL" not in result.stdout


# ---------------------------------------------------------------------------
# Edge — propellant kind without thrust curve (warhead / coast / ramjet)
# ---------------------------------------------------------------------------
def test_non_thrust_curve_kind_is_skipped(tmp_path: Path):
    """Stages declared `coast` (no thrust by definition) are skipped quietly."""
    _seed_rocket(
        tmp_path,
        "coast_rocket",
        declared_mp_kg=0.0,
        csv_rows=None,
        propellant_kind="coast",
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 0
    assert "carries no thrust curve" in result.stdout
    assert "FAIL" not in result.stdout


# ---------------------------------------------------------------------------
# Edge — non-positive declared mass is skipped (Rule #74 #4 owns it)
# ---------------------------------------------------------------------------
def test_zero_declared_mass_is_skipped(tmp_path: Path):
    """A stage with declared_mp=0 is Rule #74 #4 territory, not #5."""
    _seed_rocket(
        tmp_path,
        "zero_mass_rocket",
        declared_mp_kg=0.0,
        csv_rows=_trapz_rows(0.0, sample=1.0, total=0.0),
    )
    result = _run_gate("--check", "--rockets-dir", str(tmp_path))
    assert result.returncode == 0
    assert "missing or non-positive" in result.stdout


# ---------------------------------------------------------------------------
# Allow-list — MOCK_DEBT entry downgrades blocking → tracked
# ---------------------------------------------------------------------------
def test_mock_debt_allow_list_downgrades_to_tracked():
    """The remaining ph2_n entry must appear as `[TRACKED]` in CI mode."""
    result = _run_gate("--check")
    assert result.returncode == 0
    assert "rocket_canard_warhead_ph2_n" in result.stdout
    assert "TRACKED" in result.stdout


def test_no_allow_list_flag_restores_strict_mode():
    """`--no-allow-list` ignores MOCK_DEBT — the ph2_n drift fails CI.

    This guard lets a future operator audit the catalog without
    pre-committing to the allow-list (e.g., after a catalog-fix
    session that should clear the MOCK_DEBT entries; rerunning with
    `--no-allow-list` confirms the catalog is genuinely clean).
    """
    result = _run_gate("--check", "--no-allow-list")
    assert result.returncode == 1  # ph2_n now blocks
    assert "FAIL" in result.stderr


# ---------------------------------------------------------------------------
# Mode contract — --report exits 0, --json is parseable
# ---------------------------------------------------------------------------
def test_report_mode_never_blocks(tmp_path: Path):
    """`--report` prints violations but always exits 0."""
    _seed_rocket(
        tmp_path,
        "bad_rocket",
        declared_mp_kg=10.0,
        csv_rows=_trapz_rows(10.0, sample=5.0, total=20.0),
    )
    result = _run_gate("--report", "--rockets-dir", str(tmp_path), "--no-allow-list")
    assert result.returncode == 0
    assert "bad_rocket" in result.stdout
    assert "FAIL" in result.stdout


def test_json_mode_is_machine_readable(tmp_path: Path):
    """`--json` emits the per-check breakdown for tooling."""
    _seed_rocket(
        tmp_path,
        "json_rocket",
        declared_mp_kg=10.0,
        csv_rows=_trapz_rows(10.0, sample=5.0, total=10.1),  # 1 % drift → passes 3 %
    )
    result = _run_gate("--json", "--rockets-dir", str(tmp_path))
    payload = json.loads(result.stdout)
    assert payload["tolerance_pct"] == 3.0
    assert payload["checks_total"] >= 1
    found = [c for c in payload["checks"] if c["rocket_id"] == "json_rocket"]
    assert len(found) == 1
    assert found[0]["passed"] is True
    assert found[0]["drift_pct"] is not None
    assert abs(found[0]["drift_pct"] - 1.0) < 0.1


# ---------------------------------------------------------------------------
# Edge — custom tolerance (--tolerance-pct)
# ---------------------------------------------------------------------------
def test_tighter_tolerance_flags_borderline_cases(tmp_path: Path):
    """At `--tolerance-pct 1`, the 2 % drift case now fails."""
    _seed_rocket(
        tmp_path,
        "borderline_rocket",
        declared_mp_kg=10.0,
        csv_rows=_trapz_rows(10.0, sample=5.0, total=10.2),  # 2 % drift
    )
    # At 3 % (default) it passes.
    r3 = _run_gate("--check", "--rockets-dir", str(tmp_path), "--tolerance-pct", "3.0")
    assert r3.returncode == 0
    # At 1 % it fails.
    r1 = _run_gate("--check", "--rockets-dir", str(tmp_path), "--tolerance-pct", "1.0", "--no-allow-list")
    assert r1.returncode == 1
    assert "borderline_rocket" in r1.stderr
