"""J-ATM-UNIFY.4.5 — gain-table design atmosphere vs the run's flight atmosphere.

``collect_atmosphere_profile_mismatch_warnings`` compares the ``gain_table.json``
``atmosphere_profile_id`` stamp (J-ATM-UNIFY.4.4) with the run's
``atmosphere_profile_id``:

  * profile-id mismatch ⇒ ``error`` — ships in ``warnings[]`` (sandbox),
    escalates to HTTP 422 under ``strict_physics_check`` (Rule #108);
  * same id but the sealed profile's SHA-256 moved since the design ⇒ ``warn``
    (Rule #78 stale design; never 422);
  * a pre-4.4 unstamped table (``isa_legacy_exp`` sentinel) ⇒ NO warning (the
    Phase 6 catalog re-freeze stamps the catalog — not a per-run signal).

J-ATM-INFLUENCE (2026-08-01, Rule #99) — EVERY branch above is preconditioned on
the table actually reaching the controller. A sidecar that is not installed has
zero causal influence on the run, so it can neither mistune it nor block it; the
TestInfluenceGate class pins each way a table stays inert.

Unit + wire-level (FastAPI TestClient — Rule #29 essential).

@req SR-DSN-SANDBOX-WARN-004 Rule #108 Rule #78 Rule #99
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import pytest
from fastapi.testclient import TestClient

import m13_py  # noqa: F401 - ABI-fingerprint import guard
from m13_py.server import atmosphere_lookup as al
from m13_py.server import gain_schedule_loader
from m13_py.server._warnings import collect_atmosphere_profile_mismatch_warnings
from m13_py.server.app import create_app

_MISMATCH = "rule-108-atmosphere-profile-mismatch"
_STALE = "rule-108-atmosphere-profile-stale"

# The controller family every fake sidecar below is designed for. The run must
# select the SAME family (and a SCHEDULE runtime mode) or the table never
# reaches the controller — see `_warnings._gain_schedule_is_installed`.
_CTRL = "three-loop"

# Real committed seals (the collector compares against these live).
_ISA_SHA = al.profile_sha256("isa_standard")
_MIDLAT_SHA = al.profile_sha256("midlat_avg_solaravg")


def _patch_table(monkeypatch, table: Optional[dict]) -> None:
    """Force ``read_gain_table_json`` to return ``table`` for any rocket (unit)."""
    monkeypatch.setattr(
        gain_schedule_loader, "read_gain_table_json", lambda _preset: table
    )


def _collect(**overrides: Any) -> list:
    """Call the collector with an INSTALLED schedule unless a test says otherwise.

    `control_backend=_CTRL` + `gain_schedule_enabled=True` is the combination
    under which the runtime actually installs the sidecar, so it is the only
    combination in which the design-atmosphere claim is about a live input
    (Rule #99). Tests that probe the influence gate override these explicitly.
    """
    kwargs: Dict[str, Any] = {
        "rocket_id": "Qabthah1",
        "control_backend": _CTRL,
        "gain_schedule_enabled": True,
    }
    kwargs.update(overrides)
    return collect_atmosphere_profile_mismatch_warnings(**kwargs)


def _stamp_real(monkeypatch, profile_id: str, sha: str) -> None:
    """Wire helper — inject the stamp into the REAL sidecar so the scheduler
    still gets valid anchors while the collector sees the (mismatching) stamp."""
    real = gain_schedule_loader.read_gain_table_json

    def _fake(preset: str):
        data = real(preset)
        if not isinstance(data, dict):
            return data
        stamped = dict(data)
        stamped["atmosphere_profile_id"] = profile_id
        stamped["atmosphere_profile_sha256"] = sha
        return stamped

    monkeypatch.setattr(gain_schedule_loader, "read_gain_table_json", _fake)


# ---------------------------------------------------------------------------
# Unit — the pure collector.
# ---------------------------------------------------------------------------
class TestCollector:
    def test_no_rocket_id(self) -> None:
        assert _collect(rocket_id=None, flight_profile_id="isa_standard") == []

    def test_no_gain_table(self, monkeypatch) -> None:
        _patch_table(monkeypatch, None)
        assert _collect(flight_profile_id="midlat_avg_solaravg") == []

    def test_unstamped_legacy_table_is_silent(self, monkeypatch) -> None:
        # Pre-4.4: no atmosphere_profile_id ⇒ isa_legacy_exp ⇒ no per-run warning.
        _patch_table(monkeypatch, {"controller_kind": _CTRL, "anchors": []})
        assert _collect(flight_profile_id="midlat_avg_solaravg") == []

    def test_match_none_flight_normalises_to_isa_standard(self, monkeypatch) -> None:
        _patch_table(monkeypatch, {
            "controller_kind": _CTRL,
            "atmosphere_profile_id": "isa_standard",
            "atmosphere_profile_sha256": _ISA_SHA})
        assert _collect(flight_profile_id=None) == []

    def test_match_explicit_isa_standard(self, monkeypatch) -> None:
        _patch_table(monkeypatch, {
            "controller_kind": _CTRL,
            "atmosphere_profile_id": "isa_standard",
            "atmosphere_profile_sha256": _ISA_SHA})
        assert _collect(flight_profile_id="isa_standard") == []

    def test_mismatch_explicit_flight_is_error(self, monkeypatch) -> None:
        _patch_table(monkeypatch, {
            "controller_kind": _CTRL,
            "atmosphere_profile_id": "isa_standard",
            "atmosphere_profile_sha256": _ISA_SHA})
        out = _collect(flight_profile_id="midlat_avg_solaravg")
        assert len(out) == 1
        w = out[0]
        assert w.rule == _MISMATCH and w.severity == "error"
        assert w.details["design_profile_id"] == "isa_standard"
        assert w.details["flight_profile_id"] == "midlat_avg_solaravg"
        assert w.details["flight_profile_explicit"] is True

    def test_mismatch_none_flight_vs_nonstandard_design(self, monkeypatch) -> None:
        # Design midlat, flight None→isa_standard ⇒ mismatch.
        _patch_table(monkeypatch, {
            "controller_kind": _CTRL,
            "atmosphere_profile_id": "midlat_avg_solaravg",
            "atmosphere_profile_sha256": _MIDLAT_SHA})
        out = _collect(flight_profile_id=None)
        assert len(out) == 1 and out[0].rule == _MISMATCH
        assert out[0].details["flight_profile_id"] == "isa_standard"
        assert out[0].details["flight_profile_explicit"] is False

    def test_stale_sha_is_warn(self, monkeypatch) -> None:
        # Same id, but the stamped sha is stale vs the current sealed sha.
        _patch_table(monkeypatch, {
            "controller_kind": _CTRL,
            "atmosphere_profile_id": "isa_standard",
            "atmosphere_profile_sha256": "0" * 64})
        out = _collect(flight_profile_id="isa_standard")
        assert len(out) == 1
        w = out[0]
        assert w.rule == _STALE and w.severity == "warn"
        assert w.details["current_sha256"] == _ISA_SHA
        assert w.details["design_sha256"] == "0" * 64

    def test_stale_sha_not_checked_for_none_flight(self, monkeypatch) -> None:
        # None→isa_standard normalisation must NOT claim a stale seal it never pinned.
        _patch_table(monkeypatch, {
            "controller_kind": _CTRL,
            "atmosphere_profile_id": "isa_standard",
            "atmosphere_profile_sha256": "0" * 64})
        assert _collect(flight_profile_id=None) == []

    def test_matching_sha_no_stale(self, monkeypatch) -> None:
        _patch_table(monkeypatch, {
            "controller_kind": _CTRL,
            "atmosphere_profile_id": "isa_standard",
            "atmosphere_profile_sha256": _ISA_SHA})
        assert _collect(flight_profile_id="isa_standard") == []


# ---------------------------------------------------------------------------
# J-ATM-INFLUENCE (2026-08-01, Rule #99) — the design-atmosphere claim is only
# true when the schedule REACHES the controller. Every branch below leaves the
# sidecar inert, so a mismatching stamp must produce NO warning and above all no
# strict 422: an input with zero causal influence cannot mistune a run.
#
# Regression origin: Qabthah1 pins `raj_v4_bl5t1_legacy` in its reference
# scenario while its `gain_table.json` is stamped `isa_standard` and declares no
# `runtime_default`. The table therefore never installs (STATIC), yet the
# pre-fix collector 422'd every wizard run on file presence alone — while the
# Rule #46 sibling collector reported the very same table as `not-applied`.
# ---------------------------------------------------------------------------
class TestInfluenceGate:
    MISMATCHED = {
        "controller_kind": _CTRL,
        "atmosphere_profile_id": "isa_standard",
        "atmosphere_profile_sha256": _ISA_SHA,
    }

    def test_explicit_static_mode_is_silent(self, monkeypatch) -> None:
        _patch_table(monkeypatch, dict(self.MISMATCHED))
        assert _collect(
            flight_profile_id="midlat_avg_solaravg",
            gain_schedule_enabled=False) == []

    def test_default_mode_without_catalog_optin_is_silent(self, monkeypatch) -> None:
        # The real Qabthah1 shape: no `runtime_default` ⇒ the retired-Auto
        # default is STATIC ⇒ the table never installs.
        _patch_table(monkeypatch, dict(self.MISMATCHED))
        assert _collect(
            flight_profile_id="midlat_avg_solaravg",
            gain_schedule_enabled=None) == []

    def test_default_mode_with_catalog_static_is_silent(self, monkeypatch) -> None:
        _patch_table(monkeypatch, dict(self.MISMATCHED, runtime_default="static"))
        assert _collect(
            flight_profile_id="midlat_avg_solaravg",
            gain_schedule_enabled=None) == []

    def test_default_mode_with_catalog_schedule_optin_fires(self, monkeypatch) -> None:
        # The one `None` shape that DOES install ⇒ the claim is live again.
        _patch_table(monkeypatch, dict(self.MISMATCHED, runtime_default="schedule"))
        out = _collect(
            flight_profile_id="midlat_avg_solaravg",
            gain_schedule_enabled=None)
        assert len(out) == 1 and out[0].rule == _MISMATCH
        assert out[0].severity == "error"

    def test_other_controller_family_is_silent(self, monkeypatch) -> None:
        # A table designed for `three-loop` is never installed onto an LQR run.
        _patch_table(monkeypatch, dict(self.MISMATCHED))
        assert _collect(
            flight_profile_id="midlat_avg_solaravg",
            control_backend="lqr") == []

    def test_unresolved_control_backend_is_silent(self, monkeypatch) -> None:
        # Declared boundary: with no family to compare against, the collector
        # withholds the advisory rather than guessing (safe direction).
        _patch_table(monkeypatch, dict(self.MISMATCHED))
        assert _collect(
            flight_profile_id="midlat_avg_solaravg",
            control_backend=None,
            gain_schedule_enabled=None) == []

    def test_stale_sha_is_also_gated(self, monkeypatch) -> None:
        # The Rule #78 staleness branch makes the same scheduled-gain claim, so
        # it must obey the same precondition.
        _patch_table(monkeypatch, dict(
            self.MISMATCHED, atmosphere_profile_sha256="0" * 64))
        assert _collect(
            flight_profile_id="isa_standard",
            gain_schedule_enabled=False) == []


# ---------------------------------------------------------------------------
# Wire-level — through /api/runs (proves the app.py wiring + strict escalation).
# ---------------------------------------------------------------------------
@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,
        "stop_on_ground_impact": True,
        # J-ATM-INFLUENCE — the committed Qabthah1 sidecar is a `pid-cascade`
        # table with no `runtime_default`, so it only reaches the controller
        # when the run selects that family AND asks for SCHEDULE mode. Without
        # both, the design-atmosphere claim is about an input the run never
        # consumes (Rule #99) and the collector stays silent.
        "control_backend": "pid-cascade",
        "gain_schedule_enabled": True,
    }
    base.update(overrides)
    return base


def _mismatch(body: Dict[str, Any]) -> list:
    return [w for w in body.get("warnings", []) if w.get("rule") == _MISMATCH]


def test_wire_mismatch_ships_in_sandbox(client: TestClient, monkeypatch) -> None:
    _stamp_real(monkeypatch, "isa_standard", _ISA_SHA)
    r = client.post(
        "/api/runs", json=_payload(atmosphere_profile_id="midlat_avg_solaravg"))
    assert r.status_code == 200, r.text  # sandbox proceeds
    w = _mismatch(r.json())
    assert len(w) == 1 and w[0]["severity"] == "error"


def test_wire_mismatch_strict_422(client: TestClient, monkeypatch) -> None:
    _stamp_real(monkeypatch, "isa_standard", _ISA_SHA)
    r = client.post("/api/runs", json=_payload(
        atmosphere_profile_id="midlat_avg_solaravg", strict_physics_check=True))
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["reason"] == "strict_physics_check_failed"
    rules = [w["rule"] for w in r.json()["detail"]["warnings"]]
    assert _MISMATCH in rules


def test_wire_match_no_mismatch_warning(client: TestClient, monkeypatch) -> None:
    _stamp_real(monkeypatch, "isa_standard", _ISA_SHA)
    r = client.post(
        "/api/runs", json=_payload(atmosphere_profile_id="isa_standard"))
    assert r.status_code == 200, r.text
    assert _mismatch(r.json()) == []


def test_wire_static_mode_mismatch_passes_strict(
    client: TestClient, monkeypatch
) -> None:
    """J-ATM-INFLUENCE (Rule #99) — the regression the operator hit.

    A mismatching stamp on a table the run flies in STATIC mode must NOT block
    the certification run: the schedule never reaches the controller, so no
    gain is mistuned. Pre-fix this returned 422 on file presence alone.
    """
    _stamp_real(monkeypatch, "isa_standard", _ISA_SHA)
    r = client.post("/api/runs", json=_payload(
        atmosphere_profile_id="midlat_avg_solaravg",
        gain_schedule_enabled=False,
        strict_physics_check=True))
    assert r.status_code == 200, r.text
    assert _mismatch(r.json()) == []
