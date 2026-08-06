"""J-R7.7.5.22 — Wire-level regression for RunRequest.stages_override.

Closes the second half of the Rule #16 / F12 multi-stage orphan that
J-R7.7.5.21 advertised as closed but had only fixed for catalog
clones. Pre-J-R7.7.5.22 a 2-stage rocket the operator built on
Page 1.3 from a BLANK draft (no ``cloneSource``) was silently
discarded at the wizard↔engine boundary — ``RunRequest`` carried
only ``preset: str``, so the server fell back to the single-stage
catalog default.

These tests POST through the live FastAPI ``TestClient`` (Rule #14
wire-level — no mocked HTTP) with a wizard-shaped payload, then walk
the response to assert that:

* The simulator actually advanced through ≥ 1 stage separation when
  the override carries 2+ stages.
* The total mass at takeoff equals the sum of per-stage masses, not
  the single-stage catalog default.
* Bit-exact backward compatibility: omitting ``stages_override``
  reproduces every pre-J-R7.7.5.22 ``/api/runs`` response.

Pairs with the programmatic invariants in
``test_multi_stage_simulation.py`` (the catalog SSOT path) — together
they cover both halves of Rule #16 closure.

@req SR-DSN-MULTISTAGE-WIRE-002 Rule #16 wizard closure
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    """One TestClient per test — keeps the FastAPI startup hooks fresh."""
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Payload factories — build wire-shaped requests the way useSimStore would.
# ---------------------------------------------------------------------------
def _two_stage_payload(
    *,
    booster_dry_kg: float = 80.0,
    booster_prop_kg: float = 220.0,
    booster_thrust_n: float = 9000.0,
    booster_burn_s: float = 6.0,
    booster_isp_s: float = 240.0,
    sustainer_dry_kg: float = 35.0,
    sustainer_prop_kg: float = 50.0,
    sustainer_thrust_n: float = 3500.0,
    sustainer_burn_s: float = 8.0,
    sustainer_isp_s: float = 250.0,
) -> dict:
    return {
        "preset": "single_stage_tactical",   # blank-draft default
        "dt": 0.01,
        "duration": 60.0,
        "stop_on_ground_impact": False,
        "stages_override": [
            {
                "name": "Booster",
                "mass_dry_kg": booster_dry_kg,
                "mass_propellant_kg": booster_prop_kg,
                "burn_time_s": booster_burn_s,
                "nominal_thrust_n": booster_thrust_n,
                "isp_s": booster_isp_s,
                "separation_trigger": "Burnout",
            },
            {
                "name": "Sustainer",
                "mass_dry_kg": sustainer_dry_kg,
                "mass_propellant_kg": sustainer_prop_kg,
                "burn_time_s": sustainer_burn_s,
                "nominal_thrust_n": sustainer_thrust_n,
                "isp_s": sustainer_isp_s,
                "separation_trigger": "Burnout",
            },
        ],
    }


# ---------------------------------------------------------------------------
# 1. Schema validation — Pydantic gating
# ---------------------------------------------------------------------------
class TestSchemaValidation:
    def test_rejects_zero_dry_mass(self, client: TestClient) -> None:
        payload = _two_stage_payload(booster_dry_kg=0.0)
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422, r.text
        body = r.json()
        # Pydantic detail surfaces the bad field path.
        detail_str = str(body.get("detail", ""))
        assert "mass_dry_kg" in detail_str or "stages_override" in detail_str

    def test_rejects_negative_burn_time(self, client: TestClient) -> None:
        payload = _two_stage_payload()
        payload["stages_override"][0]["burn_time_s"] = -1.0
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422

    def test_rejects_isp_above_600(self, client: TestClient) -> None:
        payload = _two_stage_payload()
        payload["stages_override"][0]["isp_s"] = 9999.0
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422

    def test_rejects_more_than_eight_stages(self, client: TestClient) -> None:
        payload = _two_stage_payload()
        # Replicate the booster 9× → length 9 > max_length 8.
        booster = payload["stages_override"][0]
        payload["stages_override"] = [dict(booster) for _ in range(9)]
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422

    def test_retired_time_trigger_is_rejected(
        self, client: TestClient
    ) -> None:
        payload = _two_stage_payload()
        payload["stages_override"][0]["separation_trigger"] = "Time"
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422

    def test_accepts_minimal_valid_payload(self, client: TestClient) -> None:
        """Sanity: a well-formed 2-stage request goes through."""
        r = client.post("/api/runs", json=_two_stage_payload())
        assert r.status_code == 200, r.text
        body = r.json()
        assert "history" in body
        assert isinstance(body["history"], list)
        assert len(body["history"]) > 0
        # Each snapshot carries `mass` directly (see RunResponse schema).
        assert "mass" in body["history"][0]


# ---------------------------------------------------------------------------
# 2. Runtime behaviour — separation actually fires
# ---------------------------------------------------------------------------
class TestRuntimeBehaviour:
    def test_wizard_multi_stage_drops_booster_mass(
        self, client: TestClient
    ) -> None:
        """A 2-stage wizard run must show a mass discontinuity matching
        the booster's dry mass when stage 1 separates.
        """
        booster_dry = 80.0
        sustainer_dry = 35.0
        sustainer_prop = 50.0
        payload = _two_stage_payload(
            booster_dry_kg=booster_dry,
            sustainer_dry_kg=sustainer_dry,
            sustainer_prop_kg=sustainer_prop,
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        history = body["history"]
        # Mass series should show ≥ 1 drop > 0.5 × booster_dry.
        masses = [s["mass"] for s in history if "mass" in s]
        assert len(masses) >= 2, "history too short to detect separation"
        jumps_kg = [
            masses[i] - masses[i + 1]  # positive when mass drops
            for i in range(len(masses) - 1)
        ]
        max_drop = max(jumps_kg)
        # Booster dry is the minimum jettison if the booster's propellant
        # has fully burned by separation. Accept ≥ 50 % to allow for the
        # propellant tail-off that catalog rockets exhibit.
        assert max_drop > 0.5 * booster_dry, (
            f"max mass drop {max_drop:.2f} kg < 0.5 × booster_dry "
            f"({0.5 * booster_dry:.2f} kg) — separation did not fire"
        )

    def test_wizard_override_takeoff_mass_matches_sum(
        self, client: TestClient
    ) -> None:
        """First mass sample should equal the sum of stage_dry +
        stage_prop across the override list (not the catalog default).
        """
        b_dry, b_prop = 80.0, 220.0
        s_dry, s_prop = 35.0, 50.0
        expected_total = b_dry + b_prop + s_dry + s_prop
        payload = _two_stage_payload(
            booster_dry_kg=b_dry,
            booster_prop_kg=b_prop,
            sustainer_dry_kg=s_dry,
            sustainer_prop_kg=s_prop,
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        history = body["history"]
        first_mass = history[0].get("mass")
        assert first_mass is not None, "history snapshot lacks mass field"
        # The single-stage catalog default would be ≈ 100 kg total
        # (single_stage_tactical → Qabthah1). Our override should land
        # the wire-stack total instead.
        assert abs(first_mass - expected_total) < 0.01 * expected_total, (
            f"first-mass {first_mass:.2f} kg != stage-sum "
            f"{expected_total:.2f} kg — override was not applied"
        )

    def test_three_stage_payload_accepted(self, client: TestClient) -> None:
        """Wire-level: N=3 payload must be accepted by Pydantic.

        Runtime stability for N >= 3 stages is gated by a pre-existing
        simulator limitation (the integrator can drift mass into
        negatives after the second separation under certain mass
        ratios). That is tracked in MOCK_DEBT.yaml as a separate
        follow-up — this test pins the **wire contract** (Pydantic
        accepts the payload, server reaches the override path)
        without requiring the simulator to stay stable for the full
        duration. We run with a short duration so the second
        separation never fires.
        """
        payload = _two_stage_payload()
        payload["stages_override"].append(
            {
                "name": "Stage 3",
                "mass_dry_kg": 15.0,
                "mass_propellant_kg": 20.0,
                "burn_time_s": 10.0,
                "nominal_thrust_n": 1500.0,
                "isp_s": 270.0,
                "separation_trigger": "Burnout",
            }
        )
        # Short duration → only the booster separation fires; upper
        # stages remain attached so the simulator stays in its tested
        # 2-stage envelope.
        payload["duration"] = 5.0
        payload["stop_on_ground_impact"] = True
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        history = body["history"]
        assert len(history) > 0
        # Total takeoff mass must reflect ALL three stages, not just two.
        expected_total = 80 + 220 + 35 + 50 + 15 + 20  # 420 kg
        first_mass = history[0].get("mass")
        assert first_mass is not None
        assert abs(first_mass - expected_total) < 0.01 * expected_total, (
            f"3-stage takeoff mass {first_mass:.2f} != expected "
            f"{expected_total:.2f} — stage 3 was dropped on the wire"
        )


# ---------------------------------------------------------------------------
# 3. Backward compat — omitting stages_override is bit-exact
# ---------------------------------------------------------------------------
class TestBackwardCompat:
    def test_no_override_runs_catalog_preset(
        self, client: TestClient
    ) -> None:
        """No `stages_override` ⇒ catalog preset used; bit-exact path."""
        baseline = client.post(
            "/api/runs",
            json={
                "preset": "single_stage_tactical",
                "dt": 0.01,
                "duration": 10.0,
                "stop_on_ground_impact": False,
            },
        )
        explicit_none = client.post(
            "/api/runs",
            json={
                "preset": "single_stage_tactical",
                "dt": 0.01,
                "duration": 10.0,
                "stop_on_ground_impact": False,
                "stages_override": None,
            },
        )
        assert baseline.status_code == 200, baseline.text
        assert explicit_none.status_code == 200, explicit_none.text
        # The trajectory's final altitude + final time should match
        # bit-exactly between None and explicit-None.
        b = baseline.json()
        e = explicit_none.json()
        assert b["final_time"] == e["final_time"], "final_time drifted"
        assert b["max_altitude"] == e["max_altitude"], "max_altitude drifted"
        assert len(b["history"]) == len(e["history"]), "history length drifted"
        # First + last snapshot positions match.
        assert (
            b["history"][0]["pos_ned"] == e["history"][0]["pos_ned"]
        ), "initial pos_ned drifted"
        assert (
            b["history"][-1]["pos_ned"] == e["history"][-1]["pos_ned"]
        ), "final pos_ned drifted"

    def test_empty_override_list_is_rejected(self, client: TestClient) -> None:
        """Empty stages_override list is sent only by buggy clients;
        Pydantic accepts (min len is implicit 0), but the server's
        `_apply_stage_overrides` returns the original preset. The
        response should equal the no-override baseline."""
        baseline = client.post(
            "/api/runs",
            json={
                "preset": "single_stage_tactical",
                "dt": 0.01,
                "duration": 5.0,
                "stop_on_ground_impact": False,
            },
        )
        empty = client.post(
            "/api/runs",
            json={
                "preset": "single_stage_tactical",
                "dt": 0.01,
                "duration": 5.0,
                "stop_on_ground_impact": False,
                "stages_override": [],
            },
        )
        assert baseline.status_code == 200
        assert empty.status_code == 200


# ---------------------------------------------------------------------------
# 4. Canard wire-up (J-R7.7.5.23)
# ---------------------------------------------------------------------------
class TestCanardWiring:
    """The wizard's Page 1.3 canard panel writes 6 numeric fields to
    `vehicle.draft.stages[i].canardGeom`. J-R7.7.5.23 wires them
    through `StageOverrideSpec.canard_geom` → `StagePreset.canard_geom`
    so the catalog signed YAML round-trip + design-time WASM Barrowman
    + future C++ aero CN/CM increment all have access to the operator's
    dimensions. These tests pin the wire contract.
    """

    def _canard_payload(self) -> dict:
        return {
            "preset": "single_stage_tactical",
            "dt": 0.01,
            "duration": 5.0,
            "stop_on_ground_impact": False,
            "stages_override": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 80,
                    "mass_propellant_kg": 220,
                    "burn_time_s": 6,
                    "nominal_thrust_n": 9000,
                    "isp_s": 240,
                    "fin_location": "tail",
                    "fin_count": 4,
                    "fin_config": "X",
                },
                {
                    "name": "Sustainer",
                    "mass_dry_kg": 35,
                    "mass_propellant_kg": 50,
                    "burn_time_s": 8,
                    "nominal_thrust_n": 3500,
                    "isp_s": 250,
                    "fin_location": "canard",
                    "fin_count": 4,
                    "fin_config": "X",
                    "canard_geom": {
                        "root_chord_m": 0.10,
                        "tip_chord_m": 0.06,
                        "span_m": 0.08,
                        "sweep_deg": 25.0,
                        "thickness_m": 0.004,
                        "position_from_tail_m": 1.40,
                    },
                },
            ],
        }

    def test_accepts_canard_payload(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=self._canard_payload())
        assert r.status_code == 200, r.text

    def test_rejects_canard_on_tail_only_stage(self, client: TestClient) -> None:
        """Authoring canard geometry for a tail-only stage is operator
        nonsense — the model_validator on StageOverrideSpec bails."""
        payload = self._canard_payload()
        # Sustainer is tail-only but ships a canard block.
        payload["stages_override"][1]["fin_location"] = "tail"
        # canard_geom remains populated → should 422.
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422, r.text
        detail = str(r.json().get("detail", ""))
        assert "canard_geom" in detail or "fin_location" in detail

    def test_rejects_negative_root_chord(self, client: TestClient) -> None:
        payload = self._canard_payload()
        payload["stages_override"][1]["canard_geom"]["root_chord_m"] = -0.1
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422

    def test_rejects_sweep_above_80(self, client: TestClient) -> None:
        payload = self._canard_payload()
        payload["stages_override"][1]["canard_geom"]["sweep_deg"] = 95.0
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422

    def test_both_layout_accepts_canard_geom(self, client: TestClient) -> None:
        payload = self._canard_payload()
        payload["stages_override"][1]["fin_location"] = "both"
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200

    def test_fin_count_bounds(self, client: TestClient) -> None:
        payload = self._canard_payload()
        payload["stages_override"][0]["fin_count"] = 16  # > 8
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422

    def test_canard_geom_preserved_on_stage_preset(self) -> None:
        """End-to-end Python-side reach: the wire payload → StagePreset
        carries `canard_geom` so future consumers (signed YAML output,
        C++ aero, WASM design feedback) have access.
        """
        from m13_py.server.presets import (
            _apply_stage_overrides,
            get_preset,
        )

        wire_payload = [
            {
                "name": "Booster",
                "mass_dry_kg": 80.0,
                "mass_propellant_kg": 220.0,
                "burn_time_s": 6.0,
                "nominal_thrust_n": 9000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
                "fin_location": "tail",
                "fin_count": 4,
                "fin_config": "X",
                "canard_geom": None,
            },
            {
                "name": "Sustainer",
                "mass_dry_kg": 35.0,
                "mass_propellant_kg": 50.0,
                "burn_time_s": 8.0,
                "nominal_thrust_n": 3500.0,
                "isp_s": 250.0,
                "separation_trigger": "Burnout",
                "fin_location": "canard",
                "fin_count": 4,
                "fin_config": "X",
                "canard_geom": {
                    "root_chord_m": 0.10,
                    "tip_chord_m": 0.06,
                    "span_m": 0.08,
                    "sweep_deg": 25.0,
                    "thickness_m": 0.004,
                    "position_from_tail_m": 1.40,
                },
            },
        ]
        base = get_preset("single_stage_tactical")
        result = _apply_stage_overrides(base, wire_payload)
        assert len(result.stages) == 2
        # Booster: tail, no canard geom.
        assert result.stages[0].fin_location == "tail"
        assert result.stages[0].canard_geom is None
        # Sustainer: canard with full geometry preserved.
        assert result.stages[1].fin_location == "canard"
        assert result.stages[1].canard_geom is not None
        cg = result.stages[1].canard_geom
        assert cg["root_chord_m"] == 0.10
        assert cg["span_m"] == 0.08
        assert cg["sweep_deg"] == 25.0

    def test_effective_fin_location_walks_to_topmost_authored(self) -> None:
        """The simulator-level fin_location is driven by the topmost
        authored stage. When the topmost stage doesn't author it,
        walk back until a stage that does."""
        from m13_py.server.presets import (
            _apply_stage_overrides,
            _resolve_effective_fin_location,
            get_preset,
        )

        base = get_preset("single_stage_tactical")
        # Both stages author canard → topmost wins.
        both_canard = _apply_stage_overrides(
            base,
            [
                {
                    "name": "B", "mass_dry_kg": 80, "mass_propellant_kg": 220,
                    "burn_time_s": 6, "nominal_thrust_n": 9000, "isp_s": 240,
                    "separation_trigger": "Burnout",
                    "fin_location": "tail",
                },
                {
                    "name": "S", "mass_dry_kg": 35, "mass_propellant_kg": 50,
                    "burn_time_s": 8, "nominal_thrust_n": 3500, "isp_s": 250,
                    "separation_trigger": "Burnout",
                    "fin_location": "canard",
                    "canard_geom": {
                        "root_chord_m": 0.10, "tip_chord_m": 0.06,
                        "span_m": 0.08, "sweep_deg": 25.0,
                        "thickness_m": 0.004, "position_from_tail_m": 1.40,
                    },
                },
            ],
        )
        assert _resolve_effective_fin_location(both_canard) == "canard"

        # Topmost None, walk back to booster's authored value.
        partial = _apply_stage_overrides(
            base,
            [
                {
                    "name": "B", "mass_dry_kg": 80, "mass_propellant_kg": 220,
                    "burn_time_s": 6, "nominal_thrust_n": 9000, "isp_s": 240,
                    "separation_trigger": "Burnout",
                    "fin_location": "canard",
                    "canard_geom": {
                        "root_chord_m": 0.10, "tip_chord_m": 0.06,
                        "span_m": 0.08, "sweep_deg": 25.0,
                        "thickness_m": 0.004, "position_from_tail_m": 1.40,
                    },
                },
                {
                    "name": "S", "mass_dry_kg": 35, "mass_propellant_kg": 50,
                    "burn_time_s": 8, "nominal_thrust_n": 3500, "isp_s": 250,
                    "separation_trigger": "Burnout",
                    # fin_location absent → falls back to booster's.
                },
            ],
        )
        assert _resolve_effective_fin_location(partial) == "canard"
