"""Rule #18 (guidance ↔ flight phase) at the run endpoint — J-APE
(Per-Phase Law Applicability Enforcement).

A guidance program segment whose law is not applicable to the phase the segment
is KNOWN to start in (e.g. ``optimal-pn`` — Bryson 1969 terminal-only — in the
boost-phase first segment) WARNS in sandbox (default, severity=error) and 422s
under strict_physics_check, UNLESS the operator ticked ``force_phase_override``
on that segment (the experimental-mission escape hatch → severity=warn, run
proceeds even under strict).

This test covers the 2026-06-23 phase-resolution FIX (Rule #36): the entry
phase is resolved from the PRECEDING segment's ``flight_phase_reached`` guard
(or ``boost`` for the first segment), NOT from a segment's own guard_value —
the pre-fix logic mis-flagged every numeric-guard segment.

SSOT: ``gnc_factories.LAW_APPLICABLE_PHASES`` (Rule #23 — single registry).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    collect_misapplied_guidance_warnings as _collect,
)
from m13_py.server.enums.flight_phase_generated import FlightPhase

try:
    from m13_py.server.app import create_app
    _HAVE_APP = True
except Exception:  # pragma: no cover
    _HAVE_APP = False


_RULE = "rule-jape-misapplied-guidance"


def _seg(law_id: str, guard: str = "manual", guard_value=None,
         override: bool = False) -> dict:
    return {"law_id": law_id, "guard": guard, "guard_value": guard_value,
            "force_phase_override": override}


# ── Unit: the collector logic ───────────────────────────────────────────────
def test_warns_terminal_law_in_boost_first_segment():
    # First segment ⇒ boost. optimal-pn is terminal-only → misapplied.
    w = _collect(guidance_program=[_seg("optimal-pn")])
    assert len(w) == 1
    assert w[0].rule == _RULE
    assert w[0].severity == "error"
    assert w[0].details["law_id"] == "optimal-pn"
    assert w[0].details["resolved_phase"] == "boost"
    assert w[0].details["force_override"] is False


def test_silent_for_applicable_boost_law():
    # pitch-program is boost-applicable → no warning as the first segment.
    assert _collect(guidance_program=[_seg("pitch-program")]) == []
    # passthrough is valid in every phase.
    assert _collect(guidance_program=[_seg("passthrough")]) == []


def test_phase_reached_guard_resolves_next_segment_entry():
    # seg0 = pitch-program (boost, OK) exits when Terminal reached → seg1 starts
    # in terminal. pn is terminal-applicable → no warning.
    prog = [
        _seg("pitch-program", "flight_phase_reached",
             float(int(FlightPhase.Terminal))),
        _seg("pn"),
    ]
    assert _collect(guidance_program=prog) == []


def test_phase_reached_guard_flags_misapplied_next_segment():
    # seg0 exits at Burnout (→ coast category → registry 'midcourse') → seg1
    # starts in midcourse. optimal-pn is terminal-only → misapplied.
    prog = [
        _seg("passthrough", "flight_phase_reached",
             float(int(FlightPhase.Burnout))),
        _seg("optimal-pn"),
    ]
    w = _collect(guidance_program=prog)
    assert len(w) == 1
    assert w[0].details["segment_index"] == 1
    assert w[0].details["resolved_phase"] == "midcourse"


def test_runtime_dependent_guard_is_not_asserted():
    # seg0 exits on a TIME guard → seg1 entry phase is runtime-dependent →
    # NOT asserted (Rule #36 — no false positive even for a terminal law).
    prog = [
        _seg("pitch-program", "time_since_ignition", 10.0),
        _seg("optimal-pn"),
    ]
    assert _collect(guidance_program=prog) == []


def test_numeric_phase_guard_value_not_misread_as_phase_name():
    # Regression for the 2026-06-23 fix: a segment whose OWN guard is
    # flight_phase_reached with a numeric id (11.0) must NOT be flagged just
    # because "11.0" isn't a phase name. optimal-pn as the FIRST segment runs in
    # boost → flagged for boost (correct), but the numeric guard_value must not
    # produce a bogus resolved_phase="11.0".
    w = _collect(guidance_program=[
        _seg("optimal-pn", "flight_phase_reached",
             float(int(FlightPhase.Terminal)))])
    assert len(w) == 1
    assert w[0].details["resolved_phase"] == "boost"  # NOT "11.0"


def test_override_downgrades_to_acknowledged_advisory():
    w = _collect(guidance_program=[_seg("optimal-pn", override=True)])
    assert len(w) == 1
    assert w[0].rule == _RULE
    assert w[0].severity == "warn"
    assert w[0].details["force_override"] is True


def test_unknown_law_passes_through():
    assert _collect(guidance_program=[_seg("not-a-real-law")]) == []


def test_skips_when_no_program():
    assert _collect(guidance_program=None) == []
    assert _collect(guidance_program=[]) == []


# ── Factory guard: J-APE Phase 4 defense-in-depth (direct factory bypass) ───
# These call ``build_guidance_program`` DIRECTLY — bypassing the server's
# ``collect_misapplied_guidance_warnings`` → ``maybe_raise_on_strict`` HTTP
# gate — to prove the factory itself refuses a misapplied program when
# ``enforce_phase_applicability=True``. It reuses the SAME collector (Rule #23,
# single SSOT) so the two paths can never diverge; this is the last line of
# defense if the HTTP gate is ever bypassed (Rule #13).
def test_factory_guard_raises_on_misapplied_when_enforced():
    from m13_py.server.gnc_factories import build_guidance_program
    with pytest.raises(ValueError, match="phase applicability"):
        build_guidance_program(
            [_seg("optimal-pn", "manual")],
            enforce_phase_applicability=True)


def test_factory_guard_allows_override_when_enforced():
    from m13_py.server.gnc_factories import build_guidance_program
    g = build_guidance_program(
        [_seg("optimal-pn", "manual", override=True)],
        enforce_phase_applicability=True)
    assert type(g).__name__ == "GuidanceProgramGuidance"


def test_factory_guard_silent_for_applicable_law_when_enforced():
    from m13_py.server.gnc_factories import build_guidance_program
    g = build_guidance_program(
        [_seg("pitch-program", "manual")],
        enforce_phase_applicability=True)
    assert type(g).__name__ == "GuidanceProgramGuidance"


def test_factory_guard_off_by_default_builds_misapplied():
    # Default (enforce=False) preserves legacy behaviour: the factory builds the
    # program; the server's warnings→422 path is the gate, not the factory.
    from m13_py.server.gnc_factories import build_guidance_program
    g = build_guidance_program([_seg("optimal-pn", "manual")])
    assert type(g).__name__ == "GuidanceProgramGuidance"


# ── Wire-level: the run endpoint (FastAPI TestClient, not a mock) ───────────
@pytest.fixture(scope="module")
def client() -> TestClient:
    if not _HAVE_APP:
        pytest.skip("FastAPI app unavailable")
    return TestClient(create_app())


def _mg_warnings(body: dict) -> list:
    return [w for w in (body.get("warnings") or []) if w.get("rule") == _RULE]


def test_optimal_pn_in_boost_warns_in_sandbox(client: TestClient):
    r = client.post("/api/runs", json={
        "preset": "Qabthah1", "dt": 0.01,
        "guidance_program": [{"law_id": "optimal-pn", "guard": "manual"}]})
    assert r.status_code == 200, r.text
    ws = _mg_warnings(r.json())
    assert ws, "expected a rule-jape-misapplied-guidance warning for optimal-pn in boost"
    assert ws[0]["severity"] == "error"


def test_pitch_program_in_boost_no_warning(client: TestClient):
    r = client.post("/api/runs", json={
        "preset": "Qabthah1", "dt": 0.01,
        "guidance_program": [{"law_id": "pitch-program", "guard": "manual"}]})
    assert r.status_code == 200, r.text
    assert _mg_warnings(r.json()) == []


def test_optimal_pn_in_boost_422_under_strict(client: TestClient):
    r = client.post("/api/runs", json={
        "preset": "Qabthah1", "dt": 0.01,
        "guidance_program": [{"law_id": "optimal-pn", "guard": "manual"}],
        "strict_physics_check": True})
    assert r.status_code == 422, r.text


def test_override_accepts_under_strict(client: TestClient):
    r = client.post("/api/runs", json={
        "preset": "Qabthah1", "dt": 0.01,
        "guidance_program": [{
            "law_id": "optimal-pn", "guard": "manual",
            "forcePhaseOverride": True}],
        "strict_physics_check": True})
    assert r.status_code == 200, r.text
    # The acknowledged-override advisory ships (warn severity, run proceeds).
    ws = _mg_warnings(r.json())
    assert ws and ws[0]["severity"] == "warn"
