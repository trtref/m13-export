"""J-R7.63 — Rule #18 launcher-applicability (derive-from-family) coverage.

Closes ``MOCK_DEBT::launcher-applicable-types-per-vehicle-missing``: the 38
rockets carried 0 ``applicable_launcher_types`` declarations, so the Stage 2.3
picker + validate guard were silently permissive. The fix derives each
rocket's compatibility from ``meta.family`` via the taxonomy SSOT
(``FAMILY_LAUNCHERS``); a rocket overrides only when it differs.

Covers the backend consumers that read the SAME SSOT (so the validate 422 and
the run-path sandbox warning agree). The Stage 2.3 picker intentionally uses
the previous launch-mode choice for hard enablement and keeps this catalog
rule as a visible recommendation only:

  1. ``rockets._build_applicable_launcher_types`` (catalog API → picker)
  2. ``universal_spec._validate_launcher_compatibility`` (validate endpoint)
  3. ``_warnings.collect_launcher_compatibility_warnings`` (run path, Rule #34)

plus the SSOT invariants, the CI gate, and wire-level /api/runs (sandbox vs
strict, Rule #29 essential #4).

@req SR-LAUNCH-TAX-001 SR-LAUNCH-UI-001 Rule #18 Rule #34
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import collect_launcher_compatibility_warnings
from m13_py.server.app import create_app
from m13_py.server.rockets import _build_applicable_launcher_types
from m13_py.server.universal_spec import _validate_launcher_compatibility
from m13_py.server.vehicle_taxonomy_generated import (
    CANONICAL_FAMILIES,
    FAMILY_LAUNCHERS,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
_CANONICAL = {
    "free_body", "rail", "tube", "soft_tube", "canister_vls",
    "silo", "tel", "tower", "aircraft_pylon", "aircraft_rail",
}
_RULE = "rule-18-launcher"


# ---------------------------------------------------------------------------
# 1. FAMILY_LAUNCHERS SSOT invariants (mirror the codegen + gate validation)
# ---------------------------------------------------------------------------
class TestSsot:
    def test_every_family_has_a_nonempty_set(self) -> None:
        for fam in CANONICAL_FAMILIES:
            assert FAMILY_LAUNCHERS.get(fam), f"{fam} has no applicable_launchers"

    def test_every_set_is_canonical_and_includes_free_body(self) -> None:
        for fam, launchers in FAMILY_LAUNCHERS.items():
            assert set(launchers) <= _CANONICAL, f"{fam}: non-canonical {launchers}"
            assert "free_body" in launchers, f"{fam}: missing free_body (Rule #34)"

    def test_orbital_only_archetypes_are_ballistic_glide_only(self) -> None:
        # silo/tower never apply to a tactical air/ground-launched family.
        for fam, launchers in FAMILY_LAUNCHERS.items():
            if "silo" in launchers:
                assert fam in {
                    "tactical_ballistic_missile", "hypersonic_glide_vehicle",
                }, f"{fam} should not allow silo"


# ---------------------------------------------------------------------------
# 2. rockets._build_applicable_launcher_types — derive-from-family
# ---------------------------------------------------------------------------
class TestDeriveFromFamily:
    def test_explicit_override_wins(self) -> None:
        # A per-vehicle override beats the family default.
        out = _build_applicable_launcher_types(["silo"], family="manpads")
        assert out == ["silo"]

    def test_family_fallback_when_no_explicit(self) -> None:
        out = _build_applicable_launcher_types(None, family="manpads")
        assert out == list(FAMILY_LAUNCHERS["manpads"])
        assert "tube" in out and "soft_tube" in out

    def test_empty_explicit_falls_back_to_family(self) -> None:
        out = _build_applicable_launcher_types([], family="anti_tank_atgm")
        assert out == list(FAMILY_LAUNCHERS["anti_tank_atgm"])

    def test_unknown_family_is_permissive_empty(self) -> None:
        assert _build_applicable_launcher_types(None, family="not_a_family") == []
        assert _build_applicable_launcher_types(None, family=None) == []

    def test_noncanonical_override_entries_dropped(self) -> None:
        out = _build_applicable_launcher_types(["tube", "bogus"], family="manpads")
        assert out == ["tube"]


# ---------------------------------------------------------------------------
# 3. universal_spec._validate_launcher_compatibility — derive in the guard
# ---------------------------------------------------------------------------
class TestValidateGuard:
    def _spec(self, family: str | None, chosen: str | None, **meta_extra: Any) -> dict:
        meta: Dict[str, Any] = {}
        if family is not None:
            meta["family"] = family
        meta.update(meta_extra)
        return {"meta": meta, "launch": {"launcher_type": chosen}}

    def test_incompatible_family_derived_is_rejected(self) -> None:
        err = _validate_launcher_compatibility(self._spec("manpads", "tower"))
        assert err is not None
        assert err.error_class == "LauncherCompatibilityError"
        assert err.path == "launch.launcher_type"

    def test_compatible_family_derived_passes(self) -> None:
        assert _validate_launcher_compatibility(self._spec("manpads", "tube")) is None

    def test_free_body_always_allowed(self) -> None:
        assert _validate_launcher_compatibility(
            self._spec("manpads", "free_body")
        ) is None

    def test_unknown_family_is_permissive(self) -> None:
        assert _validate_launcher_compatibility(self._spec("nope", "tower")) is None
        assert _validate_launcher_compatibility(self._spec(None, "tower")) is None

    def test_no_launcher_type_is_permissive(self) -> None:
        assert _validate_launcher_compatibility(self._spec("manpads", None)) is None

    def test_explicit_override_allows_otherwise_incompatible(self) -> None:
        spec = self._spec("manpads", "tower", applicable_launcher_types=["tower"])
        assert _validate_launcher_compatibility(spec) is None


# ---------------------------------------------------------------------------
# 4. _warnings.collect_launcher_compatibility_warnings — run-path (Rule #34)
# ---------------------------------------------------------------------------
class TestWarningCollector:
    def test_incompatible_is_error_severity(self) -> None:
        out = collect_launcher_compatibility_warnings(
            family="manpads", launcher_type="tower"
        )
        assert len(out) == 1
        w = out[0]
        assert w.rule == _RULE
        assert w.severity == "error"  # → 422 under strict
        assert w.details["family"] == "manpads"
        assert w.details["launcher_type"] == "tower"
        assert "tube" in w.details["applicable_launchers"]

    def test_compatible_is_silent(self) -> None:
        assert collect_launcher_compatibility_warnings(
            family="manpads", launcher_type="tube"
        ) == []

    def test_free_body_is_always_silent(self) -> None:
        assert collect_launcher_compatibility_warnings(
            family="manpads", launcher_type="free_body"
        ) == []

    def test_none_launcher_and_unknown_family_silent(self) -> None:
        assert collect_launcher_compatibility_warnings(
            family="manpads", launcher_type=None
        ) == []
        assert collect_launcher_compatibility_warnings(
            family=None, launcher_type="tower"
        ) == []
        assert collect_launcher_compatibility_warnings(
            family="not_a_family", launcher_type="tower"
        ) == []


# ---------------------------------------------------------------------------
# 5. CI gate runs clean on the live catalog
# ---------------------------------------------------------------------------
def test_ci_gate_passes_on_live_catalog() -> None:
    gate = REPO_ROOT / "tools" / "check_launcher_applicability.py"
    proc = subprocess.run(
        [sys.executable, str(gate), "--quiet"],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr


# ---------------------------------------------------------------------------
# 6. Wire-level — /api/runs (sandbox vs strict, Rule #29 essential #4)
# ---------------------------------------------------------------------------
@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(launcher_type: str, **overrides: Any) -> Dict[str, Any]:
    # aim9_lite is air_to_air_short_range → applicable {free_body, aircraft_rail,
    # aircraft_pylon}. Ground `rail` is INCOMPATIBLE (AIM-9 is air-launched),
    # yet `rail` runs cleanly on aim9 (it is the rail-launcher test preset), so
    # the sandbox run still reaches 200 with the advisory attached.
    base: Dict[str, Any] = {
        "preset": "aim9_lite",
        "dt": 0.01,
        "duration": 2.0,
        "stop_on_ground_impact": False,
        "launch_pitch_deg": 80.0,
        "launch_heading_deg": 90.0,
        "vehicle_family": "air_to_air_short_range",
        "launch_mode": {"mode": "ground", "launcher_type": launcher_type},
    }
    base.update(overrides)
    return base


def _launcher_warnings(body: Dict[str, Any]) -> list:
    return [w for w in body.get("warnings", []) if w.get("rule") == _RULE]


def test_incompatible_launcher_ships_error_in_sandbox(client: TestClient) -> None:
    r = client.post("/api/runs", json=_payload("rail"))
    assert r.status_code == 200, r.text  # sandbox proceeds
    w = _launcher_warnings(r.json())
    assert len(w) == 1 and w[0]["severity"] == "error"
    assert w[0]["details"]["launcher_type"] == "rail"


def test_qabthah1_aircraft_pylon_is_sandbox_experiment_not_blocked(
    client: TestClient,
) -> None:
    payload = _payload(
        "aircraft_pylon",
        preset="Qabthah1",
        vehicle_family="anti_tank_atgm",
        duration=0.5,
        launch_mode={
            "mode": "air",
            "launcher_type": "aircraft_pylon",
            "carrier_altitude_m": 6000,
            "carrier_speed_mps": 250,
            "carrier_heading_deg": 0,
            "carrier_pitch_deg": 0,
            "carrier_bank_deg": 0,
            "release_pitch_offset_deg": 0,
            "release_heading_offset_deg": 0,
            "release_separation_mps": 0,
            "drop_delay_s": 0,
        },
    )
    r = client.post("/api/runs", json=payload)
    assert r.status_code == 200, r.text
    w = _launcher_warnings(r.json())
    assert len(w) == 1 and w[0]["severity"] == "error"
    assert w[0]["details"]["family"] == "anti_tank_atgm"
    assert w[0]["details"]["launcher_type"] == "aircraft_pylon"


def test_incompatible_launcher_strict_mode_422(client: TestClient) -> None:
    r = client.post("/api/runs", json=_payload("rail", strict_physics_check=True))
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["reason"] == "strict_physics_check_failed"


def test_compatible_launcher_no_warning(client: TestClient) -> None:
    r = client.post("/api/runs", json=_payload("aircraft_rail"))
    assert r.status_code == 200, r.text
    assert _launcher_warnings(r.json()) == []


def test_free_body_no_warning(client: TestClient) -> None:
    r = client.post("/api/runs", json=_payload("free_body"))
    assert r.status_code == 200, r.text
    assert _launcher_warnings(r.json()) == []
