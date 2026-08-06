"""Unit tests for `tools/check_sim_path_convergence.py` (Rule #100).

Covers Rule #59 case classes:

  1. Schema completeness — missing required path field => issue
  2. Invalid dal_role => issue
  3. entry_point_file must exist on disk => issue
  4. Empty consumption surface => issue (trivially divergent)
  5. Allow-list — missing rationale / overlap / empty paths => issue
  6. Divergence detection — A consumes, B omits, no allow-list => issue
  7. Allow-list precedence — divergence covered by entry => no issue
  8. Wildcard ALL_CSV_CONTENTS — matches any field for declared paths
  9. CLI — --report exits 0, --json emits valid JSON
 10. Live-repo smoke — the gate runs on the real registry cleanly
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_sim_path_convergence as gate  # type: ignore  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_sim_path_convergence.py"


# ---------------------------------------------------------------------------
# Helpers — inline registries
# ---------------------------------------------------------------------------


def _make_path(
    pid="path_a",
    surface=None,
    entry_point_file="tools/check_sim_path_convergence.py",  # exists, always
    dal_role="production",
):
    return {
        "id": pid,
        "entry_point_file": entry_point_file,
        "entry_point_function": "main",
        "dal_role": dal_role,
        "catalog_consumption_surface": list(surface or []),
    }


def _registry(paths):
    return {"schema_version": 1, "paths": paths}


def _allow_list(entries):
    return {"schema_version": 1, "entries": entries}


@pytest.fixture
def fake_registries(tmp_path, monkeypatch):
    def _install(registry_obj, allow_list_obj):
        import yaml

        reg = tmp_path / "SIM_PATH_REGISTRY.yaml"
        allow = tmp_path / "SIM_PATH_DIVERGENCE_ALLOW_LIST.yaml"
        reg.write_text(yaml.safe_dump(registry_obj), encoding="utf-8")
        allow.write_text(
            yaml.safe_dump(allow_list_obj or {"entries": []}),
            encoding="utf-8",
        )
        monkeypatch.setattr(gate, "REGISTRY_PATH", reg)
        monkeypatch.setattr(gate, "ALLOW_LIST_PATH", allow)
        return reg, allow

    return _install


# ---------------------------------------------------------------------------
# 1. Schema completeness
# ---------------------------------------------------------------------------


def test_missing_path_field_raises_issue(fake_registries):
    incomplete = {"id": "p", "entry_point_function": "main"}  # missing many
    fake_registries(_registry([incomplete]), _allow_list([]))
    summary = gate.run_checks()
    assert any("missing required fields" in i for i in summary["issues"])


# ---------------------------------------------------------------------------
# 2. Invalid dal_role
# ---------------------------------------------------------------------------


def test_invalid_dal_role_raises_issue(fake_registries):
    bad = _make_path(dal_role="totally_made_up")
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("invalid dal_role" in i for i in summary["issues"])


# ---------------------------------------------------------------------------
# 3. entry_point_file existence
# ---------------------------------------------------------------------------


def test_missing_entry_point_file_raises_issue(fake_registries):
    bad = _make_path(entry_point_file="this/file/does/not/exist.cpp")
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any("entry_point_file does not exist" in i for i in summary["issues"])


# ---------------------------------------------------------------------------
# 4. Empty consumption surface
# ---------------------------------------------------------------------------


def test_empty_surface_raises_issue(fake_registries):
    bad = _make_path(surface=[])
    fake_registries(_registry([bad]), _allow_list([]))
    summary = gate.run_checks()
    assert any(
        "catalog_consumption_surface is empty" in i for i in summary["issues"]
    )


# ---------------------------------------------------------------------------
# 5. Allow-list validation
# ---------------------------------------------------------------------------


def test_allow_list_path_overlap_raises_issue(fake_registries):
    bad_entry = {
        "id": "overlap-test",
        "divergent_field": "some-field",
        "path_consumes": ["a"],
        "path_omits": ["a"],  # overlap with consumes!
        "divergence_rationale": "x" * 40,
    }
    fake_registries(_registry([]), _allow_list([bad_entry]))
    summary = gate.run_checks()
    assert any("path overlap" in i for i in summary["issues"])


def test_allow_list_temporary_without_remove_session_raises(fake_registries):
    bad_entry = {
        "id": "no-removal",
        "divergent_field": "x",
        "path_consumes": ["a"],
        "path_omits": ["b"],
        "divergence_rationale": "x" * 40,
        "permanent": False,
    }
    fake_registries(_registry([]), _allow_list([bad_entry]))
    summary = gate.run_checks()
    assert any("remove_by_session" in i for i in summary["issues"])


# ---------------------------------------------------------------------------
# 6 + 7. Divergence detection + allow-list precedence
# ---------------------------------------------------------------------------


def test_unallowed_divergence_raises_issue(fake_registries):
    a = _make_path(pid="path_a", surface=["field_x", "field_y"])
    b = _make_path(pid="path_b", surface=["field_x"])  # missing field_y
    fake_registries(_registry([a, b]), _allow_list([]))
    summary = gate.run_checks()
    assert summary["divergences_total"] == 1
    assert summary["divergences_blocked"] == 1
    assert any("'path_a' consumes 'field_y'" in i for i in summary["issues"])


def test_allow_listed_divergence_passes(fake_registries):
    a = _make_path(pid="path_a", surface=["field_x", "field_y"])
    b = _make_path(pid="path_b", surface=["field_x"])
    allow_entry = {
        "id": "field-y-only-in-a",
        "divergent_field": "field_y",
        "path_consumes": ["path_a"],
        "path_omits": ["path_b"],
        "divergence_rationale": "intentional divergence for testing purposes ok",
        "permanent": True,
    }
    fake_registries(_registry([a, b]), _allow_list([allow_entry]))
    summary = gate.run_checks()
    assert summary["divergences_total"] == 1
    assert summary["divergences_blocked"] == 0
    assert summary["divergences_allowed"] == 1
    assert summary["issues"] == []


# ---------------------------------------------------------------------------
# 8. Wildcard ALL_CSV_CONTENTS
# ---------------------------------------------------------------------------


def test_wildcard_covers_all_fields_for_declared_paths(fake_registries):
    """ALL_CSV_CONTENTS in the allow-list covers every field between
    the declared consumes/omits paths."""
    a = _make_path(pid="path_a", surface=["a1", "a2", "a3"])
    b = _make_path(pid="path_b", surface=[])  # omits everything
    wildcard = {
        "id": "wildcard-test",
        "divergent_field": "ALL_CSV_CONTENTS",
        "path_consumes": ["path_a"],
        "path_omits": ["path_b"],
        "divergence_rationale": "deferred to a future phase per design decision ok",
        "permanent": False,
        "remove_by_session": "J-FUTURE",
    }
    # path_b must have non-empty surface; give it one unrelated field
    b = _make_path(pid="path_b", surface=["dummy"])
    # add wildcard entry for the reverse direction too
    reverse = {
        "id": "wildcard-reverse",
        "divergent_field": "ALL_CSV_CONTENTS",
        "path_consumes": ["path_b"],
        "path_omits": ["path_a"],
        "divergence_rationale": "reverse direction wildcard for the test fixture",
        "permanent": False,
        "remove_by_session": "J-FUTURE",
    }
    fake_registries(_registry([a, b]), _allow_list([wildcard, reverse]))
    summary = gate.run_checks()
    assert summary["divergences_blocked"] == 0, summary["blocked_divergences"]


# ---------------------------------------------------------------------------
# 8b. Dead allow-list entry detector (J-FIX-AUDIT-2026-06-29, Rule #15 + #38)
# ---------------------------------------------------------------------------


def test_dead_allow_entry_flagged_when_field_not_in_any_surface(fake_registries):
    """An allow-list entry whose divergent_field appears in NO path's
    consumption surface matches zero computed divergences => DEAD ENTRY =>
    'green on fiction'. This is the founding instance: the cd_delta entry
    suppressed a divergence the registry never modeled."""
    a = _make_path(pid="path_a", surface=["field_x"])
    b = _make_path(pid="path_b", surface=["field_x"])  # identical => 0 diffs
    ghost_entry = {
        "id": "ghost-field-divergence",
        "divergent_field": "field_never_consumed",  # not in any surface
        "path_consumes": ["path_a"],
        "path_omits": ["path_b"],
        "divergence_rationale": "covers a divergence the registry does not model",
        "permanent": True,
    }
    fake_registries(_registry([a, b]), _allow_list([ghost_entry]))
    summary = gate.run_checks()
    assert summary["dead_allow_entries"] == 1
    assert any("DEAD ENTRY" in i for i in summary["issues"])


def test_no_dead_entry_when_field_modeled_in_surface(fake_registries):
    """Once the consuming path actually lists the field in its surface, the
    symmetric-diff produces the triple, the entry matches it => not dead.
    Mirrors the fix: cd_delta added to cpp_fleet_runner's surface."""
    a = _make_path(pid="path_a", surface=["field_x", "field_y"])
    b = _make_path(pid="path_b", surface=["field_x"])  # omits field_y
    entry = {
        "id": "field-y-real-divergence",
        "divergent_field": "field_y",
        "path_consumes": ["path_a"],
        "path_omits": ["path_b"],
        "divergence_rationale": "field_y consumed by a, dropped by b — modeled ok",
        "permanent": True,
    }
    fake_registries(_registry([a, b]), _allow_list([entry]))
    summary = gate.run_checks()
    assert summary["dead_allow_entries"] == 0
    assert summary["divergences_allowed"] == 1
    assert summary["issues"] == []


def test_wildcard_entry_never_flagged_dead_when_it_covers_real_diffs(
    fake_registries,
):
    """The ALL_CSV_CONTENTS wildcard matches every field for the declared
    paths; as long as at least one real divergence exists between those
    paths it is not dead."""
    a = _make_path(pid="path_a", surface=["a1", "a2"])
    b = _make_path(pid="path_b", surface=["dummy"])
    wildcard = {
        "id": "wildcard-live",
        "divergent_field": "ALL_CSV_CONTENTS",
        "path_consumes": ["path_a"],
        "path_omits": ["path_b"],
        "divergence_rationale": "deferred bridge per design decision ok ok ok",
        "permanent": False,
        "remove_by_session": "J-FUTURE",
    }
    reverse = {
        "id": "wildcard-reverse-live",
        "divergent_field": "ALL_CSV_CONTENTS",
        "path_consumes": ["path_b"],
        "path_omits": ["path_a"],
        "divergence_rationale": "reverse direction wildcard for the fixture",
        "permanent": False,
        "remove_by_session": "J-FUTURE",
    }
    fake_registries(_registry([a, b]), _allow_list([wildcard, reverse]))
    summary = gate.run_checks()
    assert summary["dead_allow_entries"] == 0


# ---------------------------------------------------------------------------
# 9. CLI behavior
# ---------------------------------------------------------------------------


def test_cli_report_mode_always_exits_zero():
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--report"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0


def test_cli_json_mode_emits_valid_json():
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0
    parsed = json.loads(r.stdout)
    assert parsed["rule"].startswith("Rule #100")
    assert "path_count" in parsed
    assert "divergences_total" in parsed
    assert "divergences_allowed" in parsed


# ---------------------------------------------------------------------------
# 10. Live-repo smoke
# ---------------------------------------------------------------------------


def test_live_repo_gate_runs_clean():
    """Smoke: the live registry today has 4 paths + 13 allow-list entries
    (the 14th cd_delta field was added to cpp_fleet_runner's surface in
    J-FIX-AUDIT-2026-06-29 so its entry is no longer dead weight). All
    divergences must be allow-listed AND no entry may be dead."""
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check"],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, (
        f"Live gate failed: stdout={r.stdout!r} stderr={r.stderr!r}"
    )
    assert "Rule #100" in r.stdout
    assert "0 blocked" in r.stdout

    # No dead allow-list entries on the live registry (Rule #38 honesty).
    rj = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json"],
        capture_output=True,
        text=True,
    )
    parsed = json.loads(rj.stdout)
    assert parsed.get("dead_allow_entries", 0) == 0, (
        f"Live registry has dead allow-list entries: "
        f"{[i for i in parsed['issues'] if 'DEAD ENTRY' in i]}"
    )
