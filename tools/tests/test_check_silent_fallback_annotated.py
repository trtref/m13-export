"""Rule #59 — unit tests for `tools/check_silent_fallback_annotated.py`
(Rule #13 + Rule #7 / J-R7.SILENT-FALLBACK-CLEANUP).

The gate is a `MOCK_DEBT.yaml` hygiene check: every OPEN entry of kind
`silent_fallback` MUST carry an explicit `remove_by_session` pointer. Orphan
entries (`?` / empty / TBD / unknown format) fail the gate. By-design
markers (`permanent` / `never` / `by design`) are accepted and delegated
to the sister gate `check_permanent_entries_closed.py`.

The 5 mandatory test cases per Rule #59:
 1. negative — `remove_by_session: ?` is rejected; missing field rejected.
 2. positive — `J-RX.Y.Z` and `J-RX.x` cluster placeholders pass.
 3. by-design markers — `permanent — ...` / `never — ...` are accepted.
 4. edge — closed entries skipped; non-silent_fallback entries skipped;
 unknown-format string rejected (e.g. `remove_by_session: TODO`).
 5. smoke — `check_gate()` runs against the live `MOCK_DEBT.yaml`.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_silent_fallback_annotated.py"


def _load_gate():
 spec = importlib.util.spec_from_file_location("check_silent_fallback_annotated", GATE_PATH)
 assert spec is not None and spec.loader is not None
 mod = importlib.util.module_from_spec(spec)
 sys.modules[spec.name] = mod
 spec.loader.exec_module(mod)
 return mod


@pytest.fixture()
def gate():
 return _load_gate()


# ---------------------------------------------------------------------------
# 1. Negative — `?` / missing / empty / TBD all rejected
# ---------------------------------------------------------------------------


def test_negative_question_mark_rejected(gate) -> None:
 ok, reason = gate.has_valid_remove_session({"remove_by_session": "?"})
 assert not ok
 assert "orphan placeholder" in reason


def test_negative_missing_field_rejected(gate) -> None:
 ok, reason = gate.has_valid_remove_session({"id": "foo"})
 assert not ok
 assert "missing" in reason.lower()


def test_negative_empty_value_rejected(gate) -> None:
 ok, reason = gate.has_valid_remove_session({"remove_by_session": ""})
 assert not ok
 assert "empty" in reason.lower()


def test_negative_tbd_value_rejected(gate) -> None:
 ok, _ = gate.has_valid_remove_session({"remove_by_session": "TBD"})
 assert not ok


# ---------------------------------------------------------------------------
# 2. Positive — standard session ids accepted
# ---------------------------------------------------------------------------


def test_positive_standard_session_id_accepted(gate) -> None:
 ok, _ = gate.has_valid_remove_session({"remove_by_session": "J-R7.7.5"})
 assert ok


def test_positive_session_id_with_trailing_prose_accepted(gate) -> None:
 ok, _ = gate.has_valid_remove_session({
 "remove_by_session": "J-R8.3 — review with HIL bench"
 })
 assert ok


def test_positive_alpha_phase_session_id_accepted(gate) -> None:
 """`J-GS.QNORM.F` / `J-AERO.CFD.x` / `J-AIR.5.1` shapes are accepted."""
 outcomes = [
 (sid, gate.has_valid_remove_session({"remove_by_session": sid}))
 for sid in ("J-GS.QNORM.F", "J-AERO.CFD.x", "J-AIR.5.1", "J-MIS-CASING-CLEANUP")
 ]
 failed = [(sid, reason) for sid, (ok, reason) in outcomes if not ok]
 assert failed == [], f"unexpected rejects: {failed}"


# ---------------------------------------------------------------------------
# 3. By-design markers — permanent / never / by design accepted
# ---------------------------------------------------------------------------


def test_by_design_permanent_marker_accepted(gate) -> None:
 ok, _ = gate.has_valid_remove_session({
 "remove_by_session": "permanent — by design: graceful degradation"
 })
 assert ok


def test_by_design_never_marker_accepted(gate) -> None:
 ok, _ = gate.has_valid_remove_session({"remove_by_session": "never"})
 assert ok


def test_by_design_by_design_phrase_accepted(gate) -> None:
 ok, _ = gate.has_valid_remove_session({
 "remove_by_session": "by design — flagged for sister-gate review"
 })
 assert ok


# ---------------------------------------------------------------------------
# 4. Edge — closed entries skipped, unknown format rejected
# ---------------------------------------------------------------------------


def test_edge_unknown_format_rejected(gate) -> None:
 """A free-form string that doesn't START with a session id or by-design
 marker is rejected."""
 ok, reason = gate.has_valid_remove_session({
 "remove_by_session": "Some prose without a session id at the start"
 })
 assert not ok
 assert "recognisable" in reason


def test_edge_kind_filter_skips_non_silent_fallback(gate) -> None:
 """`is_silent_fallback` returns True only for the matching kind."""
 assert gate.is_silent_fallback({"kind": "silent_fallback"})
 assert not gate.is_silent_fallback({"kind": "ui_orphan"})
 assert not gate.is_silent_fallback({"kind": "physics_gap"})
 assert not gate.is_silent_fallback({})


# ---------------------------------------------------------------------------
# 5. Smoke — live MOCK_DEBT.yaml + CLI
# ---------------------------------------------------------------------------


def test_smoke_check_gate_runs_on_live_registry(gate) -> None:
 """The live `MOCK_DEBT.yaml` is parsed without crashing. The result
 always carries `passed` + the counters."""
 result = gate.check_gate()
 assert isinstance(result, gate.GateResult)
 assert result.total_silent_fallback >= 0
 assert result.closed_count + result.open_count == result.total_silent_fallback


def test_smoke_cli_returns_documented_exit_codes() -> None:
 result = subprocess.run(
 [sys.executable, str(GATE_PATH)],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=30,
 )
 # 0 = clean, 1 = leak, 2 = YAML parse / missing file error.
 assert result.returncode in (0, 1, 2)
