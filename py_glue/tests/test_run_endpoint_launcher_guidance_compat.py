"""Rule #18 (launcher ↔ guidance) + Rule #41 at the run endpoint — J-LGB
(Launcher→GNC Bridge).

A free vertical-launch boost guidance law (``pitch-program`` / ``gravity-turn``)
is physically misapplied when the launcher releases the airframe non-vertically
(aircraft pylon/rail, soft-eject tube): the launcher already sets the initial
attitude (Rule #41 quantity handoff), so a free pitch program fights the release
condition instead of flying it. The mismatch WARNS in sandbox (default) and 422s
under strict_physics_check — the launcher analogue of the guidance↔actuator check
(test_run_endpoint_guidance_actuator_compat.py).

SSOT mirror: the frontend ``useAlgorithmRegistry.launcherIncompatibilityReason``
uses the SAME archetype + law sets (Rule #14).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    collect_launcher_guidance_warnings as _collect,
)

try:
    from m13_py.server.app import create_app
    _HAVE_APP = True
except Exception:  # pragma: no cover
    _HAVE_APP = False


def _seg(law_id: str, guard: str = "manual", guard_value=None) -> dict:
    return {"law_id": law_id, "guard": guard, "guard_value": guard_value}


# ── Unit: the collector logic ───────────────────────────────────────────────
def test_warns_pitch_program_on_aircraft_pylon():
    w = _collect(launcher_type="aircraft_pylon",
                 guidance_program=[_seg("pitch-program")])
    assert len(w) == 1
    assert w[0].rule == "rule-18-launcher-guidance"
    assert w[0].severity == "error"
    assert w[0].details["guidance"] == "pitch-program"
    assert w[0].details["launcher_type"] == "aircraft_pylon"


def test_warns_for_all_non_vertical_archetypes():
    for arch in ("aircraft_pylon", "aircraft_rail", "soft_tube"):
        w = _collect(launcher_type=arch, guidance_backend="pitch-program")
        assert len(w) == 1, f"{arch} should warn"
        assert w[0].details["launcher_type"] == arch


def test_silent_for_vertical_release_archetypes():
    # rail / tube / silo / tel / tower / canister_vls / free_body all release
    # vertically (or near-vertically) → a free pitch program is appropriate.
    for arch in ("rail", "tube", "silo", "tel", "tower", "canister_vls"):
        assert _collect(launcher_type=arch,
                        guidance_backend="pitch-program") == [], \
            f"{arch} should NOT warn (vertical release)"


def test_silent_for_free_body_and_none():
    assert _collect(launcher_type="free_body",
                    guidance_backend="pitch-program") == []
    assert _collect(launcher_type=None,
                    guidance_backend="pitch-program") == []


def test_silent_for_non_vertical_launch_guidance():
    # PN / waypoint / cruise do NOT assume a free vertical climb → no warning
    # even on an aircraft pylon.
    assert _collect(launcher_type="aircraft_pylon",
                    guidance_backend="pn") == []
    assert _collect(launcher_type="aircraft_pylon",
                    guidance_program=[_seg("waypoint-3d"), _seg("pn")]) == []


def test_deduped_across_segments():
    w = _collect(
        launcher_type="aircraft_rail",
        guidance_program=[_seg("pitch-program", "burnout"),
                          _seg("pitch-program")])
    assert len(w) == 1  # one warning per law, not per segment


def test_single_backend_path_also_checked():
    w = _collect(launcher_type="soft_tube", guidance_program=None,
                 guidance_backend="gravity-turn")
    assert len(w) == 1
    assert w[0].details["guidance"] == "gravity-turn"


def test_skips_when_no_guidance():
    assert _collect(launcher_type="aircraft_pylon", guidance_program=None) == []
    assert _collect(launcher_type="aircraft_pylon", guidance_program=[]) == []


# ── Wire-level: the run endpoint (FastAPI TestClient, not a mock) ───────────
@pytest.fixture(scope="module")
def client() -> TestClient:
    if not _HAVE_APP:
        pytest.skip("FastAPI app unavailable")
    return TestClient(create_app())


def _lg_warnings(body: dict) -> list:
    return [w for w in (body.get("warnings") or [])
            if w.get("rule") == "rule-18-launcher-guidance"]


def test_pitch_program_aircraft_pylon_warns_in_sandbox(client: TestClient):
    r = client.post("/api/runs", json={
        "preset": "Qabthah1", "dt": 0.01,
        "guidance_program": [_seg("pitch-program")],
        "launch_mode": {"launcher_type": "aircraft_pylon"}})
    assert r.status_code == 200, r.text
    assert _lg_warnings(r.json()), \
        "expected a rule-18-launcher-guidance warning for pitch-program on pylon"


def test_pitch_program_rail_no_warning(client: TestClient):
    r = client.post("/api/runs", json={
        "preset": "Qabthah1", "dt": 0.01,
        "guidance_program": [_seg("pitch-program")],
        "launch_mode": {"launcher_type": "rail"}})
    assert r.status_code == 200, r.text
    assert _lg_warnings(r.json()) == []


def test_pitch_program_aircraft_pylon_422_under_strict(client: TestClient):
    r = client.post("/api/runs", json={
        "preset": "Qabthah1", "dt": 0.01,
        "guidance_program": [_seg("pitch-program")],
        "launch_mode": {"launcher_type": "aircraft_pylon"},
        "strict_physics_check": True})
    assert r.status_code == 422, r.text
