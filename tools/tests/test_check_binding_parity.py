"""Rule #59 unit tests for ``tools/check_binding_parity.py`` (J-WEP Phase 4).

The parity tool encodes the structural invariant from
[[seven-systemic-gap-patterns]] pattern P7: every method present on the
pybind ``Simulator`` surface must either be present on the embind
``SimulatorJs`` surface OR appear in ``docs/system/BINDING_PARITY_IGNORE.yaml``
with a written rationale.

This test pins:

  1. **camel↔snake normalization** — the diff compares like for like
     (pybind ``set_thrust_misalignment`` ↔ embind ``setThrustMisalignment``).
  2. **Ignore-list parser** — the flat-YAML reader requires the four
     fields and surfaces them as ``IgnoreEntry`` records.
  3. **Strict mode (negative case)** — deliberately remove a mirrored
     method and confirm ``--check`` exits non-zero. This proves the
     gate is NOT vacuous (the lesson the J-WEP plan flags as essential
     for a drift gate — "zen-review: verify the gate is not vacuous").
  4. **Strict mode (positive case)** — the live tree passes ``--check``
     after Phases 2 + 3.
  5. **Smoke** — the tool runs end-to-end against the live tree without
     a Python traceback.
"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools" / "check_binding_parity.py"

sys.path.insert(0, str(REPO_ROOT / "tools"))
# `check_binding_parity` re-imports stdlib only; safe to import here for
# direct unit-testing of the helpers.
import check_binding_parity as cbp  # noqa: E402


# ---------------------------------------------------------------------------
# 1. Normalization
# ---------------------------------------------------------------------------


def test_camel_to_snake_handles_pybind_embind_pairs() -> None:
    """Embind camelCase must round-trip to pybind snake_case so the diff
    treats them as the same method."""
    assert cbp.camel_to_snake("setThrustMisalignment") == "set_thrust_misalignment"
    assert cbp.camel_to_snake("attachLauncher") == "attach_launcher"
    assert cbp.camel_to_snake("launcherReleaseMetrics") == "launcher_release_metrics"
    assert cbp.camel_to_snake("hasLauncher") == "has_launcher"
    # Idempotent on snake_case input (the pybind names are already snake).
    assert cbp.camel_to_snake("set_throttle") == "set_throttle"


# ---------------------------------------------------------------------------
# 2. Ignore-list parser
# ---------------------------------------------------------------------------


def test_ignore_list_parser_requires_all_four_fields(tmp_path: Path) -> None:
    yaml = textwrap.dedent(
        """\
        entries:
          - method_name: foo
            rationale: server-only inspection accessor
            owner: J-WEP
            added_in: 2026-06-20
        """
    )
    p = tmp_path / "ignore.yaml"
    p.write_text(yaml, encoding="utf-8")
    out = cbp.load_ignore_list(p)
    assert "foo" in out
    assert out["foo"].rationale.startswith("server-only")
    assert out["foo"].owner == "J-WEP"
    assert out["foo"].added_in == "2026-06-20"


def test_ignore_list_parser_rejects_missing_field(tmp_path: Path) -> None:
    yaml = textwrap.dedent(
        """\
        entries:
          - method_name: foo
            rationale: missing the owner + added_in fields
        """
    )
    p = tmp_path / "ignore.yaml"
    p.write_text(yaml, encoding="utf-8")
    with pytest.raises(SystemExit):
        cbp.load_ignore_list(p)


# ---------------------------------------------------------------------------
# 3 + 4. Strict mode — negative and positive cases against the live tree
# ---------------------------------------------------------------------------


def test_strict_mode_passes_on_live_tree() -> None:
    """After J-WEP Phases 2 + 3, the live tree must pass strict mode —
    every unmirrored pybind method has an ignore-list entry."""
    result = subprocess.run(
        [sys.executable, str(TOOL_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert result.returncode == 0, (
        f"--check exited {result.returncode}; stderr:\n{result.stderr}"
    )
    assert "OK:" in result.stderr


def test_strict_mode_fails_when_a_mirrored_method_is_removed() -> None:
    """Negative case — pretend the live diff drops `attachLauncher` from
    the embind surface and confirm the gate flags it. This is the
    anti-vacuous check the plan explicitly calls out (the gate must
    actually catch a real regression, not just look passable)."""
    pybind = cbp.extract_pybind_simulator_methods()
    # The 4 J-WEP Phase 2 mirrored launcher methods MUST be present in
    # the live pybind surface (they were the trigger for the whole plan).
    for m in ("attach_launcher", "has_launcher", "launcher_released",
              "launcher_release_metrics"):
        assert m in pybind, f"pybind surface missing {m}"

    # Drop `attach_launcher` from the simulated embind set and recompute
    # the diff. Without an ignore-list entry, the tool must flag it.
    embind = cbp.extract_embind_simulator_methods() - {"attachLauncher"}
    ignore = cbp.load_ignore_list()
    assert "attach_launcher" not in ignore, (
        "attach_launcher should NOT be in the ignore list — it is the "
        "P7 closure trigger; if you intentionally moved it, the negative "
        "case here needs updating."
    )
    diff = cbp.compute_diff(pybind, embind, ignore)
    assert "attach_launcher" in diff.pybind_only, (
        "the parity gate failed to flag a removed mirror — the gate is "
        "VACUOUS. Investigate before trusting it as a CI gate."
    )


# ---------------------------------------------------------------------------
# 5. Smoke
# ---------------------------------------------------------------------------


def test_tool_runs_audit_without_traceback() -> None:
    """Audit mode (no --check) runs end-to-end and emits a Markdown
    report to stdout with no Python traceback."""
    result = subprocess.run(
        [sys.executable, str(TOOL_PATH)],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert result.returncode == 0, result.stderr
    assert "Binding parity report" in result.stdout
    assert "Traceback" not in result.stderr
