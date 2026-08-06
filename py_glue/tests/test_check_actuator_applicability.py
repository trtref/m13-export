"""Unit tests for ``tools/check_actuator_applicability.py`` — Rule #18 gate
(actuator dimension). Locks: live MDB passes; unknown actuator names + malformed
declarations are flagged; the bang-bang declaration agrees with the runtime map.

@req SR-RULE18-ACTUATOR-GATE-001
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL = _REPO_ROOT / "tools" / "check_actuator_applicability.py"


def _load():
    spec = importlib.util.spec_from_file_location("_check_actuator", _TOOL)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_check_actuator", mod)
    spec.loader.exec_module(mod)
    return mod


_t = _load()


def _scan(tmp_path: Path, mdb_body: str) -> list[str]:
    d = tmp_path / "docs" / "system"
    d.mkdir(parents=True, exist_ok=True)
    (d / "MDB.yaml").write_text(mdb_body, encoding="utf-8")
    return _t.scan(tmp_path)


def test_live_mdb_passes():
    assert _t.scan(_REPO_ROOT) == []


def test_unknown_actuator_flagged(tmp_path):
    errs = _scan(tmp_path,
                 "algorithms:\n  weird:\n    kind: guidance\n"
                 "    applicable_actuators: [laser]\n")
    assert any("unknown actuator" in e for e in errs)


def test_non_list_flagged(tmp_path):
    errs = _scan(tmp_path,
                 "algorithms:\n  weird:\n    kind: guidance\n"
                 "    applicable_actuators: rcs\n")
    assert any("non-empty list" in e for e in errs)


def test_agnostic_omission_ok(tmp_path):
    # No applicable_actuators ⇒ actuator-agnostic ⇒ the entry itself is clean.
    # (The gate imports the REAL runtime map, which may flag its own entries as
    # undeclared in this synthetic catalog — expected; we assert only that the
    # agnostic `pn` entry raises no error of its own.)
    errs = _scan(tmp_path,
                 "algorithms:\n  pn:\n    kind: guidance\n    label: PN\n")
    assert not any("[pn]" in e for e in errs)


def test_known_actuator_set_validates():
    assert "rcs" in _t.KNOWN_ACTUATORS and "fins" in _t.KNOWN_ACTUATORS
