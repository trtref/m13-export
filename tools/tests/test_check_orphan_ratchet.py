"""Rule #59 unit tests for ``tools/check_orphan_ratchet.py`` (J-SRH Phase 4).

The ratchet gate encodes the monotonic-decrease invariant for
``status: ui_orphan`` identities in ``docs/system/UI_RUNTIME_REACH.yaml``.
Every PR either preserves the exact set or removes resolved identities with
an append-only tightening; additions and substitutions are blockers.

This test file pins five contracts (Rule #59 — minimum 5 cases):

  1. POSITIVE — the live tree honors the baseline (gate exits 0).
  2. NEGATIVE-regression — a synthetic registry with a new identity
     fails ``--check`` and exits non-zero (proves the gate is NOT
     vacuous; this is the negative-case proof the J-SRH plan demands).
  3. PARSER — ``collect_ui_orphans`` ignores non-orphan statuses (only
     the entry-local status counts) AND handles trailing inline
     comments on ``status:`` lines without false-positives.
  4. BASELINE-MISSING — when the baseline file is absent the gate
     raises ``SystemExit`` (loud failure beats silent default to 0).
  5. SMOKE/wiring — the CLI and GitHub workflow contract remain live.

The synthetic fixtures stay in ``tmp_path`` so they cannot mutate the
real registry.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools" / "check_orphan_ratchet.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "check_orphan_ratchet", TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _write_exact_baseline(mod, path: Path, identities: list[str]) -> dict:
    previous = {
        "schema_version": 1,
        "ui_orphan_baseline": len(identities),
        "history": [],
    }
    document = mod.exact.build_v2_document(
        previous_v1=previous,
        previous_ceiling=len(identities),
        ratchet_id=mod.RATCHET_ID,
        source=mod.SOURCE,
        identities=identities,
        recorded_at="2026-07-31",
        recorded_in_session="J-TEST-EXACT-ORPHAN",
        rationale="Synthetic reviewed exact identity baseline for unit testing.",
    )
    path.write_text(
        yaml.safe_dump(document, sort_keys=False),
        encoding="utf-8",
    )
    return document


# ---------------------------------------------------------------------------
# 1. POSITIVE — live tree passes
# ---------------------------------------------------------------------------


def test_live_tree_within_baseline_passes_strict_mode() -> None:
    """The committed UI_RUNTIME_REACH.yaml + UI_ORPHAN_BASELINE.yaml
    must produce a passing ``--check``. If this regresses, the PR
    introduced a new ui_orphan without bumping the baseline."""
    proc = subprocess.run(
        [sys.executable, str(TOOL_PATH), "--check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, (
        f"strict mode failed unexpectedly:\n"
        f"stdout:\n{proc.stdout}\n"
        f"stderr:\n{proc.stderr}"
    )
    assert "ui_orphan" in proc.stderr


# ---------------------------------------------------------------------------
# 2. NEGATIVE-regression — synthetic overrun fails the gate
# ---------------------------------------------------------------------------


def test_synthetic_overrun_fails_strict_mode(tmp_path: Path) -> None:
    """Deliberately raise the live count above the baseline and confirm
    the gate flags it. Proves the ratchet is not a no-op."""
    mod = _load_gate()
    reach = tmp_path / "UI_RUNTIME_REACH.yaml"
    reach.write_text(
        textwrap.dedent(
            """\
            entries:
              - id: alpha
                status: ui_orphan
              - id: beta
                status: ui_orphan
              - id: gamma
                status: wired
            """
        ),
        encoding="utf-8",
    )
    baseline = tmp_path / "UI_ORPHAN_BASELINE.yaml"
    _write_exact_baseline(mod, baseline, ["alpha"])

    verdict = mod.compute_verdict(
        reach_path=reach, baseline_path=baseline
    )
    assert verdict.live_count == 2
    assert verdict.baseline == 1
    assert verdict.regressed is True
    assert verdict.slack == -1
    assert verdict.exact_verdict.added == ("beta",)


def test_same_count_identity_substitution_is_blocked(tmp_path: Path) -> None:
    mod = _load_gate()
    reach = tmp_path / "UI_RUNTIME_REACH.yaml"
    reach.write_text(
        "entries:\n"
        "  - id: alpha\n"
        "    status: ui_orphan\n"
        "  - id: replacement\n"
        "    status: ui_orphan\n",
        encoding="utf-8",
    )
    baseline = tmp_path / "UI_ORPHAN_BASELINE.yaml"
    _write_exact_baseline(mod, baseline, ["alpha", "legacy"])
    verdict = mod.compute_verdict(reach_path=reach, baseline_path=baseline)
    assert verdict.regressed is True
    assert verdict.exact_verdict.added == ("replacement",)
    assert verdict.exact_verdict.removed == ("legacy",)


def test_resolved_orphan_requires_baseline_tightening(tmp_path: Path) -> None:
    mod = _load_gate()
    reach = tmp_path / "UI_RUNTIME_REACH.yaml"
    reach.write_text(
        "entries:\n  - id: alpha\n    status: ui_orphan\n",
        encoding="utf-8",
    )
    baseline = tmp_path / "UI_ORPHAN_BASELINE.yaml"
    _write_exact_baseline(mod, baseline, ["alpha", "beta"])
    verdict = mod.compute_verdict(reach_path=reach, baseline_path=baseline)
    assert verdict.exact_verdict.state == "tightening_required"
    assert verdict.exact_verdict.removed == ("beta",)


def test_baseline_history_rewrite_is_rejected(tmp_path: Path) -> None:
    mod = _load_gate()
    path = tmp_path / "baseline.yaml"
    previous = _write_exact_baseline(mod, path, ["alpha", "beta"])
    current = yaml.safe_load(yaml.safe_dump(previous))
    current["history"][0]["rationale"] = (
        "Rewritten historical rationale must be rejected by append-only comparison."
    )
    issues = mod.exact.compare_history(
        previous,
        current,
        ratchet_id=mod.RATCHET_ID,
        source=mod.SOURCE,
    )
    assert any("not append-only" in issue for issue in issues)


# ---------------------------------------------------------------------------
# 3. PARSER — only entry-local `status:` counts; inline comments OK
# ---------------------------------------------------------------------------


def test_collect_ui_orphans_only_counts_entry_status(tmp_path: Path) -> None:
    """A registry where the FIRST status after an `- id:` is `wired`
    must not be classified as ui_orphan even if a later `status:
    ui_orphan` appears in a `notes:` block."""
    mod = _load_gate()
    reach = tmp_path / "UI_RUNTIME_REACH.yaml"
    reach.write_text(
        textwrap.dedent(
            """\
            entries:
              - id: wired-first
                status: wired
                notes: |
                  this entry once had status: ui_orphan but was promoted.
              - id: real-orphan
                status: ui_orphan  # awaiting J-XXX closure
            """
        ),
        encoding="utf-8",
    )
    orphans = mod.collect_ui_orphans(reach)
    assert [o.entry_id for o in orphans] == ["real-orphan"]


# ---------------------------------------------------------------------------
# 4. BASELINE-MISSING — fail loud, do not silently default
# ---------------------------------------------------------------------------


def test_missing_baseline_file_fails_loud(tmp_path: Path) -> None:
    """If UI_ORPHAN_BASELINE.yaml is absent the gate must SystemExit —
    silently defaulting to 0 would let the ratchet pass vacuously
    whenever the file is forgotten."""
    mod = _load_gate()
    missing = tmp_path / "definitely_missing.yaml"
    with pytest.raises(SystemExit):
        mod.load_baseline(missing)


def test_missing_baseline_field_fails_loud(tmp_path: Path) -> None:
    """A baseline file present but missing the key field is a config
    error, not a "zero ceiling" signal."""
    mod = _load_gate()
    bad = tmp_path / "UI_ORPHAN_BASELINE.yaml"
    bad.write_text("schema_version: 1\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        mod.load_baseline(bad)


# ---------------------------------------------------------------------------
# 5. SMOKE — full CLI run on live tree, no traceback
# ---------------------------------------------------------------------------


def test_cli_smoke_no_args() -> None:
    proc = subprocess.run(
        [sys.executable, str(TOOL_PATH)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert "ui_orphan ratchet" in proc.stdout
    assert "live `ui_orphan` count" in proc.stdout


def test_cli_smoke_json() -> None:
    import json as _json

    proc = subprocess.run(
        [sys.executable, str(TOOL_PATH), "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    payload = _json.loads(proc.stdout)
    assert {"live_count", "baseline", "regressed", "orphans"} <= set(
        payload
    )
    assert isinstance(payload["live_count"], int)
    assert isinstance(payload["orphans"], list)


def test_live_github_workflow_wires_orphan_gate_and_tests() -> None:
    """Regression for the founding defect: local-only gate is not enforcement."""
    workflow = (
        REPO_ROOT / ".github" / "workflows" / "test.yml"
    ).read_text(encoding="utf-8")
    assert "tools/check_orphan_ratchet.py --check" in workflow
    assert '--base-ref "$RULE_ENFORCEMENT_BASE_REF"' in workflow
    assert "tools/tests/test_check_orphan_ratchet.py" in workflow
