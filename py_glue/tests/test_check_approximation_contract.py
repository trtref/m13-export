"""Unit tests for ``tools/check_approximation_contract.py`` — Rule #34 gate.

Contract:
  * The live APPROXIMATION_REGISTRY.yaml parses + passes (schema + the
    decision_ok_after_parity ⇒ parity_test contract).
  * A `decision_ok_after_parity` entry with a null `parity_test` is flagged.
  * A missing required field is flagged.
  * A duplicate id is flagged.
  * `contract_waiver` suppresses the parity + source-existence checks.

@req SR-RULE34-GATE-001
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOL_PATH = _REPO_ROOT / "tools" / "check_approximation_contract.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("_check_approx_contract", _TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_check_approx_contract", mod)
    spec.loader.exec_module(mod)
    return mod


_tool = _load_tool()

_VALID = """\
  - id: e1
    approx_source: foo.cpp::f
    truth_source: the 6-DOF run
    declared_error_budget_pct: 5
    applicable_regimes: [subsonic]
    consumers: [web/src/X.vue]
    decision_class: advisory_only
    parity_test: null
    convergence_test: null
"""


def _scan(tmp_path: Path, entries: str):
    d = tmp_path / "docs" / "system"
    d.mkdir(parents=True, exist_ok=True)
    (d / "APPROXIMATION_REGISTRY.yaml").write_text(
        "approximations:\n" + entries, encoding="utf-8")
    (tmp_path / "foo.cpp").write_text("// x\n", encoding="utf-8")
    return _tool.scan(tmp_path)


def test_live_registry_valid():
    errs, n = _tool.scan(_REPO_ROOT)
    assert errs == [], errs
    assert n >= 20


def test_valid_entry_passes(tmp_path):
    errs, n = _scan(tmp_path, _VALID)
    assert errs == []
    assert n == 1


def test_decision_ok_requires_parity(tmp_path):
    entry = _VALID.replace("decision_class: advisory_only",
                           "decision_class: decision_ok_after_parity")
    errs, _ = _scan(tmp_path, entry)
    assert any("REQUIRES a non-null parity_test" in e for e in errs)


def test_decision_ok_with_parity_passes(tmp_path):
    entry = (_VALID
             .replace("decision_class: advisory_only",
                      "decision_class: decision_ok_after_parity")
             .replace("parity_test: null", "parity_test: foo.cpp::TestX"))
    errs, _ = _scan(tmp_path, entry)
    assert errs == []


def test_missing_field_flagged(tmp_path):
    entry = _VALID.replace("    truth_source: the 6-DOF run\n", "")
    errs, _ = _scan(tmp_path, entry)
    assert any("missing required field" in e and "truth_source" in e for e in errs)


def test_duplicate_id_flagged(tmp_path):
    errs, _ = _scan(tmp_path, _VALID + _VALID)
    assert any("duplicate id" in e for e in errs)


def test_missing_source_file_flagged(tmp_path):
    entry = _VALID.replace("approx_source: foo.cpp::f",
                           "approx_source: does_not_exist.cpp::f")
    errs, _ = _scan(tmp_path, entry)
    assert any("approx_source file not found" in e for e in errs)


def test_contract_waiver_suppresses(tmp_path):
    entry = (_VALID
             .replace("decision_class: advisory_only",
                      "decision_class: decision_ok_after_parity")
             .replace("    convergence_test: null\n",
                      "    convergence_test: null\n    contract_waiver: deliberate\n"))
    errs, _ = _scan(tmp_path, entry)
    assert errs == []


def test_bad_decision_class_flagged(tmp_path):
    entry = _VALID.replace("decision_class: advisory_only",
                           "decision_class: totally_made_up")
    errs, _ = _scan(tmp_path, entry)
    assert any("decision_class must be one of" in e for e in errs)
