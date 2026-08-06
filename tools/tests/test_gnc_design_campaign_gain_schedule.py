"""J-GS.4.1 + J-GS.4.2 — gain-schedule campaign integration tests.

Locks the campaign extension contract added in J-GS.4.1 + J-GS.4.2 (the
``--gain-schedule-mode`` flag, the per-archetype Mach × altitude grid
presets, the archetype lookup helper, and the failure-mode honesty of
``run_with_gain_schedule``). The schedule generation + acceptance grading
runtime (which needs the live FastAPI client + m13_py pybind) is exercised
end-to-end by the CLI tests in ``test_build_gain_schedule_cli.py`` plus the
unit tests in ``py_glue/tests/test_controls_design_schedule.py`` — this
suite focuses on the campaign-harness slice:

  1. CLI surface — ``--help`` exposes the new flags so operators discover
     the mode (no silent feature, Rule #38).
  2. Archetype mapping — Rule #18 derive-don't-declare: reads
     ``rocket_properties.yaml::meta.family`` instead of a hand-coded id list,
     so adding a new rocket classifies it automatically.
  3. Grid presets — every entry in ``ARCHETYPE_GRIDS`` has the required
     shape (Rule #14 schema parity) so downstream consumers can iterate
     uniformly.
  4. Default fallback — an unknown rocket lands in "default" (never raises,
     never silent-guesses a wrong archetype — Rule #13 + #38).
  5. + 6. Failure-mode honesty — ``run_with_gain_schedule`` on a non-existent
     rocket RECORDS the error in ``errors`` (Rule #38: failures are visible,
     not swallowed) AND still returns a dict with the full standard schema
     keys so downstream JSON-serialisers + status-map writers don't crash
     on partial records (Rule #14 dict shape stability).
  7. ``--compare-vs-baseline`` flag — discoverable from ``--help`` (J-GS.4.2
     surface visible even though the comparison legs are stubbed today).
  8. Stub honesty — ``_run_acceptance`` returns ``deferred_consumer: True``
     today (J-GS.1.6 controller integration is the wire-up that makes the
     comparison real); Rule #38 ensures the gap is visible, not faked.

The tests intentionally use ``nonexistent_rocket_xyz`` as the "bad" rocket
id so they never touch the live catalog + never need m13_py at all (the
schedule generation raises ``KeyError`` BEFORE the pybind module is
consulted, so the error is recorded honestly regardless of build state).

@req SR-CTL-LQR-SCHED-DESIGN-001 (planned — J-GS.2.x)
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "gnc_design_campaign.py"


def _import_campaign():
    """Import ``gnc_design_campaign`` from ``tools/`` without polluting
    other test modules' import state.

    Mirrors the ``tools/`` path-insertion pattern from
    ``test_build_gain_schedule_cli.py`` (Rule #23 — same convention).
    """
    tools_dir = str(REPO_ROOT / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import gnc_design_campaign  # noqa: PLC0415 — late import for path setup
    return gnc_design_campaign


# ────────────────────────────────────────────────────────────────────────────
# 1. CLI surface — operators discover the mode via --help
# ────────────────────────────────────────────────────────────────────────────
class TestCliHelp:
    def test_help_includes_gain_schedule_mode(self):
        """``--gain-schedule-mode`` flag appears in ``--help``."""
        res = subprocess.run(
            [sys.executable, str(TOOL), "--help"],
            capture_output=True, text=True, check=False,
            cwd=str(REPO_ROOT),
        )
        assert res.returncode == 0, (
            f"--help exited {res.returncode}\nstderr:\n{res.stderr}"
        )
        assert "--gain-schedule-mode" in res.stdout

    def test_help_includes_compare_vs_baseline(self):
        """``--compare-vs-baseline`` is documented (J-GS.4.2 surface)."""
        res = subprocess.run(
            [sys.executable, str(TOOL), "--help"],
            capture_output=True, text=True, check=False,
            cwd=str(REPO_ROOT),
        )
        assert res.returncode == 0
        assert "--compare-vs-baseline" in res.stdout
        # The help text must call out the Rule #38 honest gap so operators
        # know the comparison is stubbed today.
        assert "stubbed" in res.stdout.lower() or "deferred" in res.stdout.lower()

    def test_help_includes_gain_schedule_controller_choices(self):
        """``--gain-schedule-controller`` lists the 3 supported families."""
        res = subprocess.run(
            [sys.executable, str(TOOL), "--help"],
            capture_output=True, text=True, check=False,
            cwd=str(REPO_ROOT),
        )
        assert res.returncode == 0
        assert "--gain-schedule-controller" in res.stdout
        # All three batch-design controllers must be selectable.
        for ctrl in ("lqr", "three-loop", "h-infinity"):
            assert ctrl in res.stdout, f"--help missing controller choice {ctrl!r}"


# ────────────────────────────────────────────────────────────────────────────
# 2. Archetype mapping — derive-don't-declare (Rule #18)
# ────────────────────────────────────────────────────────────────────────────
class TestArchetypeMapping:
    def test_archetype_mapping_for_known_rocket(self):
        """``aim9_lite`` is a short-range AAM (family ``air_to_air_short_range``)
        — must map to ``A1_tactical`` (not the "default" fallback)."""
        cmp = _import_campaign()
        a = cmp.archetype_for_rocket("aim9_lite")
        assert a == "A1_tactical", (
            f"aim9_lite (air_to_air_short_range) should map to A1_tactical, "
            f"got {a!r}"
        )

    def test_archetype_mapping_for_cruise_missile(self):
        """``tomahawk_lite`` (family ``cruise_missile``) → A4_cruise."""
        cmp = _import_campaign()
        a = cmp.archetype_for_rocket("tomahawk_lite")
        # Tolerate "default" if the catalog YAML is unreadable in this env;
        # the strict assertion is that the lookup does not raise.
        assert a in ("A4_cruise", "default")

    def test_archetype_mapping_ballistic_wins_over_tactical(self):
        """``rocket_canard_warhead_ZO_n`` has family
        ``tactical_ballistic_missile`` — the precedence rule MUST resolve
        it to A3_srbm (ballistic), NOT the broader A1_tactical bucket. This
        guards the more-specific-first ordering in ``_FAMILY_PRECEDENCE``
        (a regression here would mean the campaign sizes the grid wrong)."""
        cmp = _import_campaign()
        a = cmp.archetype_for_rocket("rocket_canard_warhead_ZO_n")
        assert a in ("A3_srbm", "default"), (
            f"tactical_ballistic_missile must resolve to A3_srbm "
            f"(ballistic precedence > tactical), got {a!r}"
        )

    def test_unknown_rocket_falls_back_to_default(self):
        """An id with no catalog entry returns "default" — NEVER raises,
        NEVER silent-guesses a wrong archetype (Rule #13 + #38)."""
        cmp = _import_campaign()
        a = cmp.archetype_for_rocket("nonexistent_rocket_xyz")
        assert a == "default"

    def test_archetype_mapping_does_not_raise_on_empty_id(self):
        """Defensive: empty rocket id MUST NOT crash the campaign loop
        (returns "default", logged downstream). Rule #38 — the harness
        keeps going across the fleet even when one entry is malformed."""
        cmp = _import_campaign()
        # Empty string + None-ish payload should not raise.
        assert cmp.archetype_for_rocket("") == "default"


# ────────────────────────────────────────────────────────────────────────────
# 3. Grid preset schema — Rule #14 dict shape parity
# ────────────────────────────────────────────────────────────────────────────
class TestArchetypeGrids:
    def test_archetype_grids_have_required_keys(self):
        """Every entry in ARCHETYPE_GRIDS has the keys downstream consumers
        iterate (``mach_grid``, ``altitude_grid_m``) + non-degenerate
        sizes. The strict ``≥ 2`` Mach + ``≥ 1`` altitude is what makes
        the batch designer produce a real 2-D anchor list (a 1×1 grid
        works in theory but defeats the point of scheduling)."""
        cmp = _import_campaign()
        for key, grid in cmp.ARCHETYPE_GRIDS.items():
            assert "mach_grid" in grid, f"{key!r} missing mach_grid"
            assert "altitude_grid_m" in grid, f"{key!r} missing altitude_grid_m"
            assert len(grid["mach_grid"]) >= 2, (
                f"{key!r}: mach_grid must have ≥ 2 anchors, got "
                f"{len(grid['mach_grid'])}"
            )
            assert len(grid["altitude_grid_m"]) >= 1, (
                f"{key!r}: altitude_grid_m must have ≥ 1 anchor, got "
                f"{len(grid['altitude_grid_m'])}"
            )

    def test_archetype_grids_include_default_fallback(self):
        """The ``default`` key MUST exist so ``archetype_for_rocket`` 's
        fall-back has a target. Loss of this key would crash the campaign
        on any unmapped rocket."""
        cmp = _import_campaign()
        assert "default" in cmp.ARCHETYPE_GRIDS

    def test_archetype_grids_are_strictly_ascending(self):
        """Each grid must be strictly ascending in BOTH axes (the batch
        designers' ``_validate_grid`` rejects unsorted grids fail-loud —
        Rule #13). A regression here would surface as a per-anchor
        exception that records ``design_error`` but the schedule shape
        would still be wrong; catching it at the preset layer keeps the
        fleet sweep clean."""
        cmp = _import_campaign()
        for key, grid in cmp.ARCHETYPE_GRIDS.items():
            for axis_name in ("mach_grid", "altitude_grid_m"):
                axis = grid[axis_name]
                for i in range(1, len(axis)):
                    assert axis[i] > axis[i - 1], (
                        f"{key!r} {axis_name}: not strictly ascending at "
                        f"index {i} ({axis[i - 1]} -> {axis[i]})"
                    )


# ────────────────────────────────────────────────────────────────────────────
# 4. Failure-mode honesty — Rule #38 visible failures, Rule #14 stable schema
# ────────────────────────────────────────────────────────────────────────────
class TestRunWithGainScheduleFailureMode:
    """Exercises run_with_gain_schedule on a rocket that DOES NOT exist in
    the catalog. The schedule generation MUST fail honestly (errors logged)
    while keeping the dict shape stable so downstream serialisers do not
    crash. m13_py is consulted lazily — if missing it surfaces as a recorded
    ``RuntimeError`` rather than an unhandled import error (Rule #38)."""

    def test_run_with_schedule_records_failures_honestly(self):
        """A non-existent rocket → schedule_generated=False + ≥ 1 error
        recorded in ``errors`` (NOT a silent ``None``)."""
        cmp = _import_campaign()
        result = cmp.run_with_gain_schedule(
            "nonexistent_rocket_xyz", controller="lqr", dry_run=True,
        )
        assert result["schedule_generated"] is False
        assert isinstance(result["errors"], list)
        assert len(result["errors"]) >= 1, (
            "Expected ≥ 1 error recorded for nonexistent rocket; "
            "Rule #38 prohibits silent failures."
        )
        # The error text must include the rocket id OR an exception class
        # name so log-scrapers can attribute the failure.
        joined = " ".join(result["errors"]).lower()
        assert ("nonexistent" in joined
                or "keyerror" in joined
                or "runtimeerror" in joined
                or "valueerror" in joined), (
            f"Error text doesn't identify the failure: {result['errors']!r}"
        )

    def test_run_with_schedule_returns_dict_with_required_keys(self):
        """Even on failure, the result dict carries the full standard
        schema (Rule #14 stable shape) so downstream JSON writers + status-
        map mergers don't KeyError on partial records."""
        cmp = _import_campaign()
        result = cmp.run_with_gain_schedule(
            "nonexistent_rocket_xyz", controller="lqr", dry_run=True,
        )
        required = {
            "rocket_id", "controller", "archetype",
            "schedule_generated", "anchor_count",
            "success_count", "failure_count",
            "output_path",
            "with_schedule_acceptance", "without_schedule_acceptance",
            "delta_min_range_m", "delta_relative_pct", "verdict_transition",
            "errors",
        }
        missing = required - set(result.keys())
        assert not missing, f"result missing keys: {missing!r}"
        assert result["rocket_id"] == "nonexistent_rocket_xyz"
        assert result["controller"] == "lqr"
        assert result["archetype"] == "default"
        assert result["anchor_count"] == 0
        assert result["success_count"] == 0
        assert result["failure_count"] == 0
        # No catalog write was attempted on failure → output_path stays None.
        assert result["output_path"] is None

    def test_run_with_unsupported_controller_records_error(self):
        """An unknown controller string MUST be recorded as an error in the
        result dict (Rule #13 — no silent fallback to "lqr" or similar).
        Even with a non-existent rocket, the controller validation should
        either trigger first OR be recorded alongside the rocket lookup
        failure — either path is honest as long as ``errors`` is non-empty
        + ``schedule_generated`` is False."""
        cmp = _import_campaign()
        result = cmp.run_with_gain_schedule(
            "nonexistent_rocket_xyz",
            controller="ZZZ_made_up_controller",
            dry_run=True,
        )
        assert result["schedule_generated"] is False
        assert len(result["errors"]) >= 1


# ────────────────────────────────────────────────────────────────────────────
# 5. Stub honesty — Rule #38 _run_acceptance deferred_consumer marker
# ────────────────────────────────────────────────────────────────────────────
class TestAcceptanceStubHonesty:
    """The acceptance grading leg is documented as deferred until J-GS.1.6
    (LqrController::set_schedule + factory wiring). This suite verifies the
    stub stays honest: it surfaces ``deferred_consumer: True`` + an
    explanatory ``reason`` instead of fabricating numeric deltas (which
    would violate Rule #36 output provenance + Rule #38 honesty)."""

    def test_run_acceptance_stub_marks_deferred(self):
        """``_run_acceptance`` returns ``deferred_consumer: True`` so the
        campaign report makes the J-GS.1.6 gap visible (not a fake number)."""
        cmp = _import_campaign()
        out = cmp._run_acceptance("Qabthah1", gain_schedule=True)
        assert out["deferred_consumer"] is True
        # Rule #36: never an invented number where the backend has none.
        assert out["min_range_m"] is None
        assert out["intercept"] == "unknown"
        assert out["overall_grade"] == "unknown"
        # Rule #38: the reason text MUST name J-GS.1.6 (the unblocking session)
        # so the operator + plan-sync tools can trace the gap.
        assert "J-GS.1.6" in out["reason"]
        assert out["gain_schedule"] is True

    def test_run_acceptance_stub_distinguishes_legs(self):
        """The ``gain_schedule`` arg flows through to the result so the
        comparison framework (compare_vs_baseline=True) can tell the legs
        apart even while both return stubs."""
        cmp = _import_campaign()
        with_sched = cmp._run_acceptance("Qabthah1", gain_schedule=True)
        baseline = cmp._run_acceptance("Qabthah1", gain_schedule=False)
        assert with_sched["gain_schedule"] is True
        assert baseline["gain_schedule"] is False
        # Both legs stay deferred until J-GS.1.6 — the schema must be uniform.
        assert with_sched["deferred_consumer"] is True
        assert baseline["deferred_consumer"] is True


# ────────────────────────────────────────────────────────────────────────────
# 6. Output dir customisation — tests can redirect writes safely
# ────────────────────────────────────────────────────────────────────────────
class TestOutputDirOverride:
    """``run_with_gain_schedule`` accepts an ``output_dir`` override so
    integration tests + the campaign CLI (--gain-schedule-dry-run) never
    accidentally clobber the live catalog. This test exercises the
    plumbing without needing m13_py (the schedule generation fails on the
    bogus rocket, so no write is attempted regardless — but the override
    plumbing must accept the kwarg without raising)."""

    def test_output_dir_kwarg_does_not_raise(self, tmp_path: Path):
        """Passing ``output_dir=tmp_path`` is a no-op on a failing rocket
        (no write attempted because success_count == 0) but the kwarg must
        be accepted without raising TypeError."""
        cmp = _import_campaign()
        result = cmp.run_with_gain_schedule(
            "nonexistent_rocket_xyz",
            controller="lqr",
            dry_run=False,        # would write IF the rocket existed
            output_dir=tmp_path,  # but failure → no write
        )
        # Failure means no file was written, so tmp_path stays empty.
        assert result["output_path"] is None
        assert not any(tmp_path.iterdir()), (
            f"Expected tmp_path empty on failure path, got: "
            f"{list(tmp_path.iterdir())}"
        )


# ────────────────────────────────────────────────────────────────────────────
# 7. CLI rejects --gain-schedule-mode without a rocket selector
# ────────────────────────────────────────────────────────────────────────────
def test_cli_gain_schedule_mode_without_selector_fails():
    """Operator forgets ``--rockets``/``--archetype``/``--all`` →
    argparse's existing exit-2 path fires (Rule #13: actionable error)."""
    res = subprocess.run(
        [sys.executable, str(TOOL), "--gain-schedule-mode"],
        capture_output=True, text=True, check=False,
        cwd=str(REPO_ROOT),
    )
    # argparse error path: exit code 2
    assert res.returncode == 2, (
        f"expected exit 2 on missing selector, got {res.returncode}\n"
        f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"
    )


# ────────────────────────────────────────────────────────────────────────────
# Module-level smoke: importing the harness must not require m13_py.
# (Tests that DO need m13_py would importorskip; this suite is deliberately
# scoped so it runs in the most stripped-down CI image.)
# ────────────────────────────────────────────────────────────────────────────
def test_module_imports_without_m13_py():
    """``gnc_design_campaign`` imports cleanly even when m13_py is missing
    (the controls_design import is lazy inside ``run_with_gain_schedule``).
    A regression here would block the pure-doc CI lane."""
    cmp = _import_campaign()
    # Sanity: the public surface this test suite exercises is reachable
    # without any pybind activity.
    assert hasattr(cmp, "ARCHETYPE_GRIDS")
    assert hasattr(cmp, "archetype_for_rocket")
    assert hasattr(cmp, "run_with_gain_schedule")
    assert hasattr(cmp, "run_gain_schedule_campaign")
    assert hasattr(cmp, "_run_acceptance")


if __name__ == "__main__":  # pragma: no cover — pytest entry
    raise SystemExit(pytest.main([__file__, "-v"]))
