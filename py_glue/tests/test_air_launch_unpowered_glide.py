#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-AIR.1.1 (G2) — unpowered-glide preset acceptance + launch gate.

Wire-level (FastAPI TestClient, NO mock — Rule #5/#14) proof that the
unpowered Spice glide weapon is:

  1. ADMITTED to the preset registry (no longer silently dropped by the
     `except (ValueError): skip` that masked their zero-thrust curve — Rule #13);
  2. FLAGGED `is_unpowered_glide` from intrinsic physics (Rule #37 derive);
  3. RUNNABLE via the air-launch IC path (they glide from the release altitude);
  4. GATED to air-launch (a glider cannot ground-launch — Rule #18): the gate
     warns in sandbox (run proceeds) and escalates to 422 under strict.

Powered rockets stay powered (the gate never masks a corrupt powered thrust
curve — Rule #36): they are NOT flagged unpowered and ground-launch cleanly.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server import rockets
from m13_py.server.presets import _vehicle_declares_unpowered, get_preset, list_presets

ROCKETS_DIR = (
    Path(__file__).resolve().parents[2] / "web" / "public" / "data" / "rocket_models"
)

UNPOWERED = ("spice_lite",)
POWERED = ("lrasm_lite", "x43_lite")


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


# --------------------------------------------------------------------------- #
# 1. Registry admission + intrinsic flag (Rule #13 silent-drop closure)
# --------------------------------------------------------------------------- #
@pytest.mark.essential
@pytest.mark.parametrize("rid", UNPOWERED)
def test_unpowered_glider_admitted_and_flagged(rid: str) -> None:
    names = {p["name"] for p in list_presets()}
    assert rid in names, f"{rid} silently dropped from preset registry (G2/F-Rule#13)"
    preset = get_preset(rid)
    assert preset.is_unpowered_glide is True
    # Mass conserved, propellant zeroed (folded into dry) so the C++
    # MassPropertiesModel invariant holds for a glider (Rule #15 root-cause).
    assert preset.mass_propellant == 0.0
    assert preset.mass_dry > 0.0
    assert all(s.mass_propellant == 0.0 for s in preset.stages)


@pytest.mark.parametrize("rid", POWERED)
def test_powered_rocket_not_flagged_unpowered(rid: str) -> None:
    preset = get_preset(rid)
    assert preset.is_unpowered_glide is False
    assert max(preset.thrust_profile_n) > 0.0  # genuine positive thrust


@pytest.mark.essential
def test_dart_launch_stack_is_powered_and_terminal_stage_is_coast() -> None:
    """DART is a powered launch stack whose final payload is an unpowered HGV."""
    entry = rockets._discover_catalog()["dart_lite"]
    preset = get_preset("dart_lite")
    assert [stage.stage_id for stage in entry.stages] == [
        "stage1", "stage2", "stage3", "glider",
    ]
    assert preset.is_unpowered_glide is False
    assert preset.mass_propellant > 0.0
    assert max(preset.thrust_profile_n) > 0.0
    assert len(preset.stages) == 4
    assert all(stage.has_motor for stage in preset.stages[:3])
    assert preset.stages[-1].role == "coast"
    assert preset.stages[-1].has_motor is False
    assert preset.stages[-1].mass_propellant == 0.0


# --------------------------------------------------------------------------- #
# 2. Derivation unit test — Isp floor distinguishes glider from corrupt powered
# --------------------------------------------------------------------------- #
def test_unpowered_derivation_from_intrinsic_physics() -> None:
    # The full DART launch stack has positive propellant and is powered.
    dart = ROCKETS_DIR / "dart_lite" / "rocket_properties.yaml"
    assert _vehicle_declares_unpowered(dart, 76972.0) is False
    # Its separated terminal vehicle is explicitly a coast stage.
    dart_glider = dart.parent / "stages" / "glider" / "rocket_properties.yaml"
    assert rockets._stage_declares_unpowered_coast(dart_glider) is True
    # spice: token 10 kg propellant but Isp = 1.0 s (sub-propulsive workaround)
    # ⇒ unpowered (the Isp floor, not the propellant mass, catches it).
    spice = ROCKETS_DIR / "spice_lite" / "rocket_properties.yaml"
    assert _vehicle_declares_unpowered(spice, 10.0) is True
    # lrasm: Isp = 600 s ⇒ powered (the gate never admits a real engine's curve).
    lrasm = ROCKETS_DIR / "lrasm_lite" / "rocket_properties.yaml"
    assert _vehicle_declares_unpowered(lrasm, 300.0) is False


def test_spice_stage_parser_and_preset_registry_share_unpowered_truth() -> None:
    """Regression: the root preset accepted Spice while its stage parser did not.

    That disagreement made ``_registry`` discard Spice silently even though the
    catalog endpoint exposed it. Both consumers must now classify the same YAML
    through the shared Isp rule and preserve an honest zero-thrust stage.
    """
    entry = rockets._discover_catalog()["spice_lite"]
    points, burn_s, peak_n, impulse_n_s = rockets._load_stage_thrust_curve(
        entry.booster
    )
    assert points
    assert burn_s == 0.0
    assert peak_n == 0.0
    assert impulse_n_s == 0.0
    assert get_preset("spice_lite").is_unpowered_glide is True


# --------------------------------------------------------------------------- #
# 3. Air-launch flight — the glider actually flies from release (Rule #5)
# --------------------------------------------------------------------------- #
@pytest.mark.essential
@pytest.mark.parametrize("rid", UNPOWERED)
def test_unpowered_glider_flies_air_launch(client: TestClient, rid: str) -> None:
    release_alt = 12000.0
    r = client.post("/api/runs", json={
        "preset": rid, "dt": 0.02, "duration": 40.0,
        "launch_mode": {"mode": "air", "carrier_altitude_m": release_alt,
                        "carrier_speed_mps": 250.0, "carrier_pitch_deg": 0.0},
        "stop_on_ground_impact": True, "history_min_dt": 0.5,
    })
    assert r.status_code == 200, r.text
    data = r.json()
    assert (data.get("steps") or 0) > 50, "glider did not sustain a 6-DOF flight"
    hist = data.get("history") or []
    assert hist, "no history emitted"
    final = hist[-1]["pos_ned"]
    downrange = math.hypot(final[0], final[1])
    # It glides forward (covers real downrange), not a vertical drop.
    assert downrange > 1000.0, f"{rid} did not glide forward ({downrange:.0f} m)"
    # Started at the release altitude (air-launch IC, not the pad).
    assert (data.get("max_altitude") or 0.0) >= release_alt - 50.0


# --------------------------------------------------------------------------- #
# 4. Rule #18 launch gate — glider cannot ground-launch
# --------------------------------------------------------------------------- #
@pytest.mark.essential
def test_unpowered_glider_ground_launch_warns_sandbox(client: TestClient) -> None:
    r = client.post("/api/runs", json={"preset": "spice_lite", "dt": 0.05, "duration": 5.0})
    assert r.status_code == 200, r.text  # sandbox: run proceeds
    rules = {w["rule"] for w in (r.json().get("warnings") or [])}
    assert "rule-18-unpowered-glide-launch" in rules


@pytest.mark.essential
def test_unpowered_glider_ground_launch_strict_422(client: TestClient) -> None:
    r = client.post("/api/runs", json={
        "preset": "spice_lite", "dt": 0.05, "duration": 5.0,
        "strict_physics_check": True})
    assert r.status_code == 422
    body = r.json()
    rules = {w["rule"] for w in body["detail"]["warnings"]}
    assert "rule-18-unpowered-glide-launch" in rules


def test_unpowered_glider_air_launch_no_gate(client: TestClient) -> None:
    r = client.post("/api/runs", json={
        "preset": "spice_lite", "dt": 0.05, "duration": 5.0,
        "launch_mode": {"mode": "air", "carrier_altitude_m": 10000.0,
                        "carrier_speed_mps": 250.0}})
    assert r.status_code == 200, r.text
    rules = {w["rule"] for w in (r.json().get("warnings") or [])}
    assert "rule-18-unpowered-glide-launch" not in rules


def test_powered_rocket_ground_launch_no_gate(client: TestClient) -> None:
    r = client.post("/api/runs", json={"preset": "lrasm_lite", "dt": 0.05, "duration": 5.0})
    assert r.status_code == 200, r.text
    rules = {w["rule"] for w in (r.json().get("warnings") or [])}
    assert "rule-18-unpowered-glide-launch" not in rules
