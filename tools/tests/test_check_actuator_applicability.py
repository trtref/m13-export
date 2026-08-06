"""Rule #59 — unit tests for `tools/check_actuator_applicability.py`
(Rule #18 actuator dimension / J-R7.36.9).

The gate enforces the actuator-dimension half of Rule #18 (Physics-
Architecture Coupling): every `MDB.yaml` guidance entry that declares a
RESTRICTED `applicable_actuators` (a proper, non-empty subset of the
known allocator set {fins, tvc, rcs, blended, ballistic-passthrough})
must have a matching entry in
`py_glue/m13_py/server/_warnings._GUIDANCE_REQUIRED_ACTUATOR` with the
same set, and vice-versa. The F14 founding instance was a Bang-Bang RCS
guidance law shipping for a fin-only airframe with no run-time warning.

The 5 mandatory test cases per Rule #59:
 1. negative — restricted MDB declaration with NO matching runtime
    entry (orphan declaration) IS flagged; runtime entry with NO
    matching MDB declaration (orphan runtime) IS flagged; declaration
    that disagrees with the runtime set is flagged; an unknown
    actuator name in the declaration is flagged.
 2. positive — agreement between MDB declaration and runtime map is
    NOT flagged; the universal `KNOWN_ACTUATORS` set on an entry is
    treated as actuator-agnostic (no runtime mirror required); omitted
    `applicable_actuators` is the common (agnostic) case and passes.
 3. waiver / pure-doc — when the runtime map is unavailable (no
    pybind / no FastAPI deps), the gate degrades to a declaration-only
    audit and exits 0 with the documented diagnostic.
 4. edge case — missing `MDB.yaml` (the gate returns a clean error
    string rather than crashing); non-guidance kinds are silently
    skipped (controllers/estimators with `applicable_actuators` are
    not in scope).
 5. smoke — the gate's CLI runs against the live tree without
    crashing (currently MUST exit 0 — the post-J-R7.36.9 contract).
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_actuator_applicability.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_actuator_applicability", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _write_mdb(tmp_path: Path, entries: dict) -> Path:
    """Author a minimal `docs/system/MDB.yaml` containing only the
    supplied algorithm entries (the rest of MDB — parameters,
    commands — is irrelevant to this gate)."""
    import yaml
    mdb_dir = tmp_path / "docs" / "system"
    mdb_dir.mkdir(parents=True, exist_ok=True)
    (mdb_dir / "MDB.yaml").write_text(
        yaml.safe_dump({"algorithms": entries}, sort_keys=False),
        encoding="utf-8",
    )
    return tmp_path


# ---------------------------------------------------------------------------
# 1. Negative — declaration ↔ runtime disagreements
# ---------------------------------------------------------------------------


def test_negative_orphan_mdb_restriction_detected(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """An MDB entry with `applicable_actuators: [rcs]` and NO matching
    runtime map entry must be flagged (the F14 founding pattern — a
    catalog restriction with no run-time enforcement)."""
    _write_mdb(tmp_path, {
        "rogue-guidance": {
            "kind": "guidance",
            "label": "rogue",
            "applicable_actuators": ["rcs"],
        },
    })
    # Runtime map: empty → "rogue-guidance" is orphaned.
    monkeypatch.setattr(gate, "_runtime_map", lambda: {})
    errs = gate.scan(tmp_path)
    assert any(
        "rogue-guidance" in e and "NO runtime warning entry" in e for e in errs
    ), errs


def test_negative_orphan_runtime_entry_detected(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """A runtime `_GUIDANCE_REQUIRED_ACTUATOR` entry without a matching
    MDB declaration is also flagged (the catalog must reflect the
    restriction so the wizard greys it out correctly)."""
    _write_mdb(tmp_path, {
        # Universal set ⇒ treated as agnostic ⇒ NOT in `declared` ⇒ orphan
        # from runtime's perspective.
        "phantom-guidance": {
            "kind": "guidance",
            "label": "phantom",
        },
    })
    monkeypatch.setattr(gate, "_runtime_map", lambda: {"phantom-guidance": {"rcs"}})
    errs = gate.scan(tmp_path)
    assert any(
        "phantom-guidance" in e and "runtime _GUIDANCE_REQUIRED_ACTUATOR" in e
        for e in errs
    ), errs


def test_negative_declaration_runtime_disagreement(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """MDB says `[rcs]` but the runtime map says `[fins]` → drift."""
    _write_mdb(tmp_path, {
        "split-brain": {
            "kind": "guidance",
            "label": "split",
            "applicable_actuators": ["rcs"],
        },
    })
    monkeypatch.setattr(gate, "_runtime_map", lambda: {"split-brain": {"fins"}})
    errs = gate.scan(tmp_path)
    assert any(
        "split-brain" in e and "disagrees with the" in e for e in errs
    ), errs


def test_negative_unknown_actuator_in_declaration(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """An actuator name outside `KNOWN_ACTUATORS` is flagged regardless
    of the runtime map (the canonical taxonomy is closed)."""
    _write_mdb(tmp_path, {
        "typo-guidance": {
            "kind": "guidance",
            "label": "typo",
            "applicable_actuators": ["plasma_thruster"],
        },
    })
    monkeypatch.setattr(gate, "_runtime_map", lambda: {})
    errs = gate.scan(tmp_path)
    assert any(
        "typo-guidance" in e and "unknown actuator" in e and "plasma_thruster" in e
        for e in errs
    ), errs


# ---------------------------------------------------------------------------
# 2. Positive — agreement / universal set / omission
# ---------------------------------------------------------------------------


def test_positive_matching_declaration_passes(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """MDB declares `[rcs, blended]` and the runtime map has the SAME
    set — no errors. This is the Bang-Bang invariant the gate locks."""
    _write_mdb(tmp_path, {
        "bang-bang": {
            "kind": "guidance",
            "label": "Bang-Bang",
            "applicable_actuators": ["rcs", "blended"],
        },
    })
    monkeypatch.setattr(
        gate, "_runtime_map", lambda: {"bang-bang": {"rcs", "blended"}},
    )
    assert gate.scan(tmp_path) == []


def test_positive_universal_set_is_agnostic(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """A declaration that lists EVERY known actuator is functionally
    the agnostic case — the gate treats it as omitted (no runtime
    mirror needed)."""
    universal = sorted(gate.KNOWN_ACTUATORS)
    _write_mdb(tmp_path, {
        "anything": {
            "kind": "guidance",
            "label": "anything-goes",
            "applicable_actuators": universal,
        },
    })
    # Empty runtime map — agnostic entries don't need a runtime mirror.
    monkeypatch.setattr(gate, "_runtime_map", lambda: {})
    assert gate.scan(tmp_path) == []


def test_positive_omitted_actuators_is_agnostic(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """Most guidance laws (PN/APN/pitch-program/pursuit) OMIT the field
    — they output a continuous command any allocator realizes. The
    gate treats omission as actuator-agnostic and skips the entry."""
    _write_mdb(tmp_path, {
        "pn": {"kind": "guidance", "label": "PN"},
        "apn": {"kind": "guidance", "label": "APN"},
    })
    monkeypatch.setattr(gate, "_runtime_map", lambda: {})
    assert gate.scan(tmp_path) == []


# ---------------------------------------------------------------------------
# 3. Waiver / pure-doc CI — runtime map unavailable
# ---------------------------------------------------------------------------


def test_waiver_runtime_unavailable_degrades_to_schema_only(
    tmp_path: Path, gate, monkeypatch, capsys
) -> None:
    """When `_runtime_map()` returns None (no pybind / FastAPI in the
    CI environment), the gate runs a declaration-only audit and exits
    clean. This is the documented "pure-doc CI" fallback."""
    _write_mdb(tmp_path, {
        "bang-bang": {
            "kind": "guidance",
            "label": "Bang-Bang",
            "applicable_actuators": ["rcs", "blended"],
        },
    })
    monkeypatch.setattr(gate, "_runtime_map", lambda: None)
    errs = gate.scan(tmp_path)
    # No runtime drift errors should fire — only declaration-side
    # validation runs (and the declaration is well-formed here).
    assert errs == []
    captured = capsys.readouterr()
    assert "schema-only" in captured.out.lower()


# ---------------------------------------------------------------------------
# 4. Edge — missing MDB, non-guidance kinds, non-list type
# ---------------------------------------------------------------------------


def test_edge_missing_mdb_returns_error_string(
    tmp_path: Path, gate
) -> None:
    """A missing `docs/system/MDB.yaml` yields a single error string,
    not a crash — the gate is callable from any cwd."""
    errs = gate.scan(tmp_path)
    assert len(errs) == 1
    assert "missing catalog" in errs[0].lower()


def test_edge_non_guidance_kinds_silently_skipped(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """Controllers + estimators are out of scope — even if they declare
    `applicable_actuators` (which is meaningless for them) the gate
    must not flag them."""
    _write_mdb(tmp_path, {
        "lqr": {
            "kind": "controller",  # NOT guidance
            "label": "LQR",
            "applicable_actuators": ["fins"],
        },
        "ekf15": {
            "kind": "estimator",  # NOT guidance
            "label": "EKF15",
            # estimators don't ship `applicable_actuators` anyway.
        },
    })
    monkeypatch.setattr(gate, "_runtime_map", lambda: {})
    assert gate.scan(tmp_path) == []


def test_edge_non_list_actuators_is_flagged(
    tmp_path: Path, gate, monkeypatch
) -> None:
    """`applicable_actuators: "rcs"` (string instead of list) is a
    schema error — the gate catches it without crashing."""
    _write_mdb(tmp_path, {
        "bad-schema": {
            "kind": "guidance",
            "label": "bad",
            "applicable_actuators": "rcs",  # string, not list
        },
    })
    monkeypatch.setattr(gate, "_runtime_map", lambda: {})
    errs = gate.scan(tmp_path)
    assert any(
        "bad-schema" in e and "non-empty list" in e for e in errs
    ), errs


# ---------------------------------------------------------------------------
# 5. Smoke — the CLI runs against the live tree
# ---------------------------------------------------------------------------


def test_smoke_live_repo_run_succeeds() -> None:
    """The blocking CLI on the production tree must exit 0 — every
    Bang-Bang-class restriction in MDB.yaml has a matching runtime
    entry in `_warnings._GUIDANCE_REQUIRED_ACTUATOR` (the J-R7.36.9
    closure contract)."""
    result = subprocess.run(
        [sys.executable, str(GATE_PATH)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=30,
    )
    assert result.returncode == 0, (
        f"check_actuator_applicability regressed:\n"
        f"--- STDOUT ---\n{result.stdout}\n"
        f"--- STDERR ---\n{result.stderr}"
    )
    assert "OK" in result.stdout
