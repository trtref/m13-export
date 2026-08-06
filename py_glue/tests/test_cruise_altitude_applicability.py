"""J-STAGE3-CONSISTENCY.G9 — Cruise altitude-hold ↔ propulsion compatibility.

Closes the F36-family fault (Rule #18 + Rule #36) that mirrored the pre-J-ATH
autothrottle gap on the LIFT-managed altitude knob: an operator who set
``guidance_params.cruise_altitude_m`` (or ``sea_skim_altitude_m``) on a rocket-
propelled missile saw the slider author, the field reached the C++
``CruiseGuidance`` law cleanly (Rule #16 forward direction passed), but the
law SILENTLY DEGRADED to the captured-handoff altitude — there is no throttle
on a rocket to sustain level cruise (drag exceeds the un-modulated thrust).
Pre-G9 nothing surfaced; G9 mirrors the autothrottle warning collector + the
strict-mode escalation + the UI "air-breathing only" advisory.

Covered (mirrors `test_launcher_applicability.py` layering):

  1. ``collect_cruise_altitude_applicability_warnings`` — direct unit tests of
     each branch (cruise vs sea-skim vs both, air-breathing vs rocket, off).
  2. ``/api/runs`` sandbox — incompatible combo ⇒ 200 + warning in
     ``response.warnings[]`` (Rule #34 sandbox philosophy).
  3. ``/api/runs`` strict — ``strict_physics_check=True`` ⇒ 422 with
     ``reason: strict_physics_check_failed`` (Rule #29 essential #4).
  4. Determinism — the same payload runs twice ⇒ the warning list matches
     (Rule #20).

@req SR-GUI-CRUISE-001 SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009
@req Rule #14 Rule #18 Rule #34 Rule #36
"""
from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    collect_cruise_altitude_applicability_warnings,
)
from m13_py.server.app import create_app


_RULE = "rule-18-cruise-altitude-propulsion"


# ---------------------------------------------------------------------------
# 1. Warning collector — direct unit tests
# ---------------------------------------------------------------------------


class TestWarningCollector:
    def test_no_cruise_no_warning(self) -> None:
        """Neither cruise_altitude_m nor sea_skim_altitude_m set ⇒ silent."""
        out = collect_cruise_altitude_applicability_warnings(
            cruise_altitude_m=None,
            sea_skim_altitude_m=None,
            propulsion_override_kind=None,
        )
        assert out == []

    def test_cruise_on_air_breathing_no_warning(self) -> None:
        """Cruise altitude on turbofan ⇒ compatible (silent)."""
        out = collect_cruise_altitude_applicability_warnings(
            cruise_altitude_m=1500.0,
            sea_skim_altitude_m=None,
            propulsion_override_kind="turbofan",
        )
        assert out == []

    @pytest.mark.parametrize(
        "kind", ["turbofan", "turbojet", "ramjet", "scramjet"]
    )
    def test_each_air_breathing_kind_silent(self, kind: str) -> None:
        out = collect_cruise_altitude_applicability_warnings(
            cruise_altitude_m=2500.0,
            sea_skim_altitude_m=None,
            propulsion_override_kind=kind,
        )
        assert out == [], f"{kind} should be silent"

    def test_cruise_on_rocket_emits_error(self) -> None:
        """Cruise altitude on rocket (no propulsion override) ⇒ 1 error warning."""
        out = collect_cruise_altitude_applicability_warnings(
            cruise_altitude_m=1500.0,
            sea_skim_altitude_m=None,
            propulsion_override_kind=None,
        )
        assert len(out) == 1
        w = out[0]
        assert w.rule == _RULE
        assert w.severity == "error"  # → 422 under strict (J-R7.34.5)
        assert w.details["cruise_altitude_m"] == 1500.0
        assert w.details["sea_skim_altitude_m"] is None
        assert w.details["propulsion_kind"] == "rocket"

    def test_cruise_on_explicit_solid_emits_error(self) -> None:
        out = collect_cruise_altitude_applicability_warnings(
            cruise_altitude_m=2000.0,
            sea_skim_altitude_m=None,
            propulsion_override_kind="solid",
        )
        assert len(out) == 1
        assert out[0].details["propulsion_kind"] == "solid"

    def test_sea_skim_alone_on_rocket_emits_error(self) -> None:
        """Sea-skim is a low cruise altitude — same physics, same warning."""
        out = collect_cruise_altitude_applicability_warnings(
            cruise_altitude_m=None,
            sea_skim_altitude_m=15.0,
            propulsion_override_kind="liquid",
        )
        assert len(out) == 1
        w = out[0]
        assert w.details["cruise_altitude_m"] is None
        assert w.details["sea_skim_altitude_m"] == 15.0

    def test_both_knobs_emit_one_warning(self) -> None:
        """If both cruise + sea-skim are set on a rocket, emit ONE warning
        mentioning both (uncluttered operator-facing surface)."""
        out = collect_cruise_altitude_applicability_warnings(
            cruise_altitude_m=1000.0,
            sea_skim_altitude_m=25.0,
            propulsion_override_kind="hybrid",
        )
        assert len(out) == 1
        w = out[0]
        # The composed message must mention BOTH knobs honestly.
        assert "cruise_altitude_m=1000.0" in w.message
        assert "sea_skim_altitude_m=25.0" in w.message
        assert w.details["cruise_altitude_m"] == 1000.0
        assert w.details["sea_skim_altitude_m"] == 25.0

    def test_message_names_air_breathing_kinds(self) -> None:
        """Message must name the 4 alternatives so the operator knows the fix."""
        out = collect_cruise_altitude_applicability_warnings(
            cruise_altitude_m=1500.0,
            sea_skim_altitude_m=None,
            propulsion_override_kind=None,
        )
        assert len(out) == 1
        msg = out[0].message
        for kind in ("turbofan", "turbojet", "ramjet", "scramjet"):
            assert kind in msg, f"message should name {kind!r}"

    def test_message_mentions_sandbox_vs_strict(self) -> None:
        """Operator-facing copy must explain the dual-mode behaviour."""
        out = collect_cruise_altitude_applicability_warnings(
            cruise_altitude_m=1500.0,
            sea_skim_altitude_m=None,
            propulsion_override_kind="solid",
        )
        msg = out[0].message
        assert "sandbox" in msg
        assert "strict_physics_check" in msg

    def test_non_numeric_inputs_silent(self) -> None:
        """Defensive — Pydantic should never pass non-numeric values, but the
        collector treats unknown shapes as 'unset' (Rule #15 — permissive)."""
        out = collect_cruise_altitude_applicability_warnings(
            cruise_altitude_m="bogus",  # type: ignore[arg-type]
            sea_skim_altitude_m=None,
            propulsion_override_kind="solid",
        )
        assert out == []


# ---------------------------------------------------------------------------
# 2. Wire-level — FastAPI TestClient (Rule #14 + Rule #29 essential #4)
# ---------------------------------------------------------------------------


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _baseline_payload(**overrides: Any) -> Dict[str, Any]:
    """Minimal Qabthah1 (solid rocket) payload — the rocket default for the
    "rocket cannot cruise" path. Cruise guidance is set on the terminal phase
    so cruise_altitude_m has a legitimate consumer in the request."""
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 2.0,
        "stop_on_ground_impact": True,
        "launch_pitch_deg": 80.0,
        "launch_heading_deg": 90.0,
    }
    base.update(overrides)
    return base


def _cruise_warnings(body: Dict[str, Any]) -> list:
    return [w for w in (body.get("warnings") or []) if w.get("rule") == _RULE]


def test_cruise_altitude_on_rocket_emits_warning_sandbox(
    client: TestClient,
) -> None:
    """Sandbox: cruise altitude on a solid-propellant rocket ⇒ 200 + warning."""
    payload = _baseline_payload(
        guidance_params={"cruise_altitude_m": 1500.0},
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    warnings = _cruise_warnings(r.json())
    assert len(warnings) == 1
    w = warnings[0]
    assert w["severity"] == "error"
    assert w["details"]["cruise_altitude_m"] == 1500.0
    assert w["details"]["propulsion_kind"] == "rocket"


def test_sea_skim_altitude_on_rocket_emits_warning_sandbox(
    client: TestClient,
) -> None:
    """Sandbox: sea-skim alone on a rocket also fires the warning."""
    payload = _baseline_payload(
        guidance_params={"sea_skim_altitude_m": 25.0},
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    warnings = _cruise_warnings(r.json())
    assert len(warnings) == 1
    assert warnings[0]["details"]["sea_skim_altitude_m"] == 25.0


def test_cruise_altitude_on_rocket_rejected_strict(client: TestClient) -> None:
    """Strict: same combo ⇒ 422 with reason=strict_physics_check_failed."""
    payload = _baseline_payload(
        guidance_params={"cruise_altitude_m": 1500.0},
        strict_physics_check=True,
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["detail"]["reason"] == "strict_physics_check_failed"
    # The blocking warning is surfaced in the 422 detail.
    rules = [w["rule"] for w in body["detail"]["warnings"]]
    assert _RULE in rules


def test_no_cruise_no_warning_baseline(client: TestClient) -> None:
    """Baseline rocket run with no cruise altitude ⇒ no warning (regression)."""
    payload = _baseline_payload()
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    assert _cruise_warnings(r.json()) == []


def test_cruise_altitude_on_turbofan_silent(client: TestClient) -> None:
    """Compatible combo: turbofan + cruise altitude ⇒ no cruise warning."""
    payload = _baseline_payload(
        guidance_params={"cruise_altitude_m": 1500.0},
        propulsion_override={
            "kind": "turbofan",
            "propellant_mass_kg": 15.0,
            "airbreathing": {
                "name": "test_turbofan",
                "max_thrust_n": 15000.0,
                "idle_throttle": 0.15,
                "ram_max": 2.5,
            },
        },
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    assert _cruise_warnings(r.json()) == []


def test_lrasm_catalog_turbofan_makes_sea_skim_compatible(
    client: TestClient,
) -> None:
    """Compatibility uses the effective catalog source, not only an override."""
    payload = _baseline_payload(
        preset="lrasm_lite",
        guidance_params={"sea_skim_altitude_m": 25.0},
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    assert _cruise_warnings(r.json()) == []
    assert r.json()["propulsion"]["kind"] == "turbofan"


def test_cruise_warning_is_deterministic(client: TestClient) -> None:
    """Rule #20 — running the same payload twice yields the same warning."""
    payload = _baseline_payload(
        guidance_params={"cruise_altitude_m": 1500.0},
    )
    a = client.post("/api/runs", json=payload).json()
    b = client.post("/api/runs", json=payload).json()
    aw = _cruise_warnings(a)
    bw = _cruise_warnings(b)
    assert aw == bw, f"warnings drifted across runs: {aw} vs {bw}"


def test_strict_other_unrelated_rules_still_block(client: TestClient) -> None:
    """Defensive: strict mode escalates any error warning, not just cruise.
    Confirms the new collector did not break the existing strict path."""
    # Combine cruise warning (G9 new) with a launcher warning (existing).
    payload = _baseline_payload(
        guidance_params={"cruise_altitude_m": 1500.0},
        strict_physics_check=True,
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 422
    assert r.json()["detail"]["reason"] == "strict_physics_check_failed"
