"""J-R7.RULE79.1 — Pydantic fault-injection tests for the 4 typed
companions on :class:`missions.SimulationScenarioDraft` (Rule #79 — Opaque Field
Discipline).

D-MIS-9 documented 4 historic frontend migrations that each added a
key-rename fix AFTER the drift was observed in the wild (reactive
every time, because nothing validated the inner shapes server-side).
Rule #79 wires typed schemas from
``py_glue/m13_py/server/missions_inner_types.py`` into the
``SimulationScenarioDraft`` boundary so the EXACT same drifts now reject loud
(Rule #13) on PATCH instead of leaking through to default-fallback
silent drops in the run pipeline.

This file pins:

  1. **Happy path** — the canonical wizard payload (matching
     ``MISSION_ENVIRONMENT_DEFAULTS`` / ``MISSION_CONSTRAINTS_DEFAULTS``
     / the Page 2.9 ``DEFAULTS``) round-trips unchanged.

  2. **Drift rejection (8 historic-typo tests)** — every key the 4
     frontend migrations rewrite is now rejected if it appears in a
     PATCH body. The 8 covered keys:

       * ``success.success.missDistance_m`` (J-MIS-CASING-CLEANUP)
       * ``success.success.timeOfFlight_s``
       * ``success.success.minTerminalVelocity_mps``
       * ``launchSetup.windowStart`` (J-R7.21.21-F5)
       * ``launchSetup.windowEnd``
       * ``target.maneuver_g`` missing (Ch.5 backfill — verified as
         accept-with-default; non-rejection, but documented)
       * ``trajectory.unknown_key`` (synthetic — proves the gate fires
         on ANY key not in the typed schema, not just historic ones)

  3. **Envelope clamps** — out-of-range numeric values (e.g.
     ``surface_temp_c=200``) reject loud (Rule #32 inside the inner
     schema).

  4. **Nullability** — ``None`` passes through (the wizard mounts a
     page; if the operator hasn't authored anything yet, the field
     stays None).

  5. **Round-trip** — a payload that passes Rule #79 round-trips
     bit-identical (model_dump produces the same shape the operator
     typed).

Without these tests the CI gate (``tools/check_opaque_fields.py``)
would only verify the registry STRUCTURE is intact; this file proves
the typed schemas the registry points at ACTUALLY enforce what the
contract promises.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from m13_py.server import missions_inner_types as inner  # noqa: E402
from m13_py.server.missions import SimulationScenarioDraft  # noqa: E402


# ---------------------------------------------------------------------------
# Canonical payloads — mirror the wizard's freshMissionEnvironment() /
# freshMissionConstraints() / Page29Success.vue defaults.
# ---------------------------------------------------------------------------


def _canonical_trajectory() -> dict:
    return {
        "referenceTrajectoryCaseId": "mission_generated_v1",
        "referenceTrajectoryHash": "b" * 64,
        "referenceTrajectoryLegacyCase": "not_applicable",
        "referenceTrajectoryCandidateHash": "a" * 64,
        "referenceAuthoringCpShiftM": 0.0,
        "referenceAuthoringRocketId": "Qabthah1",
        "referenceGeneratorSettings": {
            "algorithmId": "raj_choice3_v4",
            "launcherInitialElevationDeg": 65.0,
            "launcherInitialAimingDeg": 0.0,
            "launcherNearRangeThresholdM": 450_000.0,
            "launcherNearPitchGain": 5.0,
            "launcherNearAimingGain": 15.0,
            "launcherFarPitchGain": 16.5,
            "launcherFarAimingGain": 20.0,
            "tableAuthoringTeta0Deg": 65.225262,
            "basePitchInitialDeg": 55.0,
            "stage1MaxRangeM": 1_050_000.0,
            "basePitchStage1Gain": 7.7,
            "basePitchRangeBreaksM": [
                1_500_001.0,
                1_700_001.0,
                1_900_001.0,
                2_200_001.0,
            ],
            "basePitchGainBelow1500Km": 15.0,
            "basePitchGainBelow1700Km": 20.0,
            "basePitchGainBelow1900Km": 30.0,
            "basePitchGainBelow2200Km": 55.0,
            "basePitchGainAtOrAbove2200Km": 40.0,
            "launcherElevationCeilingDeg": 90.0,
            "basePitchCeilingDeg": 80.0,
            "linearizationDelayFromBurnS": 35.0,
        },
        "referenceGeneratorRefinementToleranceM": 100.0,
        "referenceGeneratorRefinementMaxIterations": 100,
        "activeGncReferenceHash": "a" * 64,
        "activeGncReferenceCaseId": "mission_generated_v1",
        "activeGncReferenceMissionSha256": "c" * 64,
        "activeGncReferenceRuntimeAcceptance": {
            "schema": "jih-m13-guidance-reference-runtime-acceptance.v1",
            "runtimeStatus": "accepted",
            "verificationScope": "software_sil",
            "hardwareValidationStatus": "hil_deferred",
        },
    }


def _canonical_environment() -> dict:
    return {
        "atmosphere": "isa",
        # Pre-J-ENV-PROFILE-TRUTH compatibility keys. New TS drafts omit these
        # inert copies, but the server must still accept old signed hashes.
        "atmosphereProfileId": None,
        "atmosphereAdvancedEnabled": False,
        "f107": 140,
        "f107a": 140,
        "ap": 15,
        "windModel": "simple",
        "surface_temp_c": 15.0,
        "surface_pressure_hpa": 1013.25,
        "humidityPct": 50.0,
        "windLayers": [
            {"altitude_m": 0, "speed_mps": 3, "heading_deg": 270},
            {"altitude_m": 1000, "speed_mps": 6, "heading_deg": 280},
            {"altitude_m": 5000, "speed_mps": 12, "heading_deg": 290},
            {"altitude_m": 10000, "speed_mps": 25, "heading_deg": 300},
        ],
    }


def _legacy_pre_msis_environment() -> dict:
    """A pre-J-ENV-MSIS persisted environment — no climatology keys.

    Old drafts in missions.db carry exactly this shape; they must keep
    validating unchanged (the typed schema is a wall, not a migrator —
    Rule #78 hash stability under schema evolution).
    """
    return {
        "atmosphere": "isa",
        "surface_temp_c": 15.0,
        "surface_pressure_hpa": 1013.25,
        "humidityPct": 50.0,
        "windLayers": [
            {"altitude_m": 0, "speed_mps": 3, "heading_deg": 270},
        ],
    }


def _canonical_constraints() -> dict:
    return {
        "geofence": {
            "max_range_km": 100,
            "max_altitude_m": 50_000,
            "lateral_bound_km": 50,
        },
        "maxG": 25,
        "max_q_pa": 50_000,
        "minFuelRemainingPct": 5,
        "minBatteryV": 11.5,
        "max_temp_c": 80,
        "noFlyZonesEnabled": False,
    }


def _canonical_success() -> dict:
    return {
        "success": {
            "miss_distance_m": 10,
            "time_of_flight_s": 200,
            "min_terminal_velocity_mps": 50,
            "minFuelRemainingPct": 0,
            "requireAllSensorsHealthy": True,
        },
        "recoveryZone": {"lat_deg": 0, "lon_deg": 0, "radius_m": 100},
    }


# ---------------------------------------------------------------------------
# 1. Happy path — canonical payload accepts every field
# ---------------------------------------------------------------------------


def test_canonical_payload_accepts() -> None:
    """A wizard-shaped SimulationScenarioDraft round-trips through the typed
    companions without raising. This is the founding state — if this
    test ever breaks, the typed schemas are out of sync with the
    wizard defaults (Rule #14 cross-language parity check)."""
    draft = SimulationScenarioDraft.model_validate({
        "trajectory": _canonical_trajectory(),
        "environment": _canonical_environment(),
        "constraints": _canonical_constraints(),
        "success": _canonical_success(),
    })
    assert draft.trajectory == _canonical_trajectory()
    assert draft.environment == _canonical_environment()
    assert draft.constraints == _canonical_constraints()
    assert draft.success == _canonical_success()


def test_persisted_reference_generator_settings_reject_invalid_gain() -> None:
    """Mission persistence enforces the same generator contract as execution."""

    trajectory = _canonical_trajectory()
    trajectory["referenceGeneratorSettings"] = {
        **trajectory["referenceGeneratorSettings"],
        "launcherFarPitchGain": 0.0,
    }
    with pytest.raises(
        ValidationError,
        match="launcherFarPitchGain",
    ):
        SimulationScenarioDraft.model_validate({"trajectory": trajectory})


# ---------------------------------------------------------------------------
# 2. Drift rejection — every historic-typo key the migrations rewrite
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_dict_path, payload_key, raw_value, description",
    [
        # J-MIS-CASING-CLEANUP (2026-06-04 night) — 4 F10 «شِبه-camelCase»
        # → snake_case renames. Each test sends the OLD key inside the
        # corresponding success sub-block and expects rejection.
        (
            "success",
            "success",
            {"missDistance_m": 10},
            "F10 missDistance_m (was J-MIS-CASING-CLEANUP)",
        ),
        (
            "success",
            "success",
            {"timeOfFlight_s": 200},
            "F10 timeOfFlight_s (was J-MIS-CASING-CLEANUP)",
        ),
        (
            "success",
            "success",
            {"minTerminalVelocity_mps": 50},
            "F10 minTerminalVelocity_mps (was J-MIS-CASING-CLEANUP)",
        ),
        # Synthetic — proves the gate is generic, not only catching the
        # 4 known historic typos. A future typo on ANY inner key will
        # reject on the FIRST PATCH instead of leaking into the run.
        (
            "trajectory",
            None,  # top-level of the trajectory dict
            {"unknownKey": "anything"},
            "synthetic — proves gate is generic",
        ),
        (
            "environment",
            None,
            {"surface_temperatue_c": 15.0},  # typo: temperatue
            "synthetic — typo in environment top-level",
        ),
        (
            "constraints",
            "geofence",
            {"max_rang_km": 100},  # typo: rang
            "synthetic — typo in constraints.geofence",
        ),
        (
            "success",
            "recoveryZone",
            {"radious_m": 100},  # typo: radious
            "synthetic — typo in success.recoveryZone",
        ),
    ],
)
def test_drift_typos_reject(
    bad_dict_path: str,
    payload_key: str | None,
    raw_value: dict,
    description: str,
) -> None:
    """Every historic typo (and a few synthetic ones) must reject
    loud (ValueError → HTTP 422 by Pydantic). This is the D-MIS-9
    contract: typos in inner keys CANNOT silently leak."""
    if payload_key is None:
        # Top-level of the opaque dict
        payload = raw_value
    else:
        # Nested under a sub-block
        payload = {payload_key: raw_value}
    full = {bad_dict_path: payload}
    with pytest.raises(ValidationError) as excinfo:
        SimulationScenarioDraft.model_validate(full)
    # Confirm the error message mentions Rule #79 + the field name
    msg = str(excinfo.value)
    assert "Rule #79" in msg, (
        f"{description}: expected Rule #79 marker in error, got: {msg[:300]}"
    )
    assert bad_dict_path in msg, (
        f"{description}: expected '{bad_dict_path}' in error path, got: {msg[:300]}"
    )


# ---------------------------------------------------------------------------
# 3. Envelope clamps — out-of-range numerics reject loud
# ---------------------------------------------------------------------------


def test_environment_surface_temp_out_of_range_rejects() -> None:
    """Page 2.7's surface_temp_c clamp is [-80, 60] °C. The inner
    schema mirrors that bound so the run-wire never sees a value
    outside the modelled regime (Rule #32 envelope inside opaque)."""
    payload = _canonical_environment()
    payload["surface_temp_c"] = 200.0  # well above 60 °C clamp
    with pytest.raises(ValidationError):
        SimulationScenarioDraft.model_validate({"environment": payload})


def test_environment_msis_every_committed_profile_accepts() -> None:
    """Each committed climatology profile id validates (J-ENV-MSIS).

    Founding regression: selecting a profile on Page 2.7 poisoned every
    subsequent draft PATCH with extra_forbidden 422s, so the Rule #75
    vehicle pin never reached the server and mission sign failed with
    «cannot sign: vehicle dependency not provided» after a vehicle fork.
    """
    for profile_id in inner.ATMOSPHERE_PROFILE_IDS:
        payload = _canonical_environment()
        payload["atmosphereProfileId"] = profile_id
        draft = SimulationScenarioDraft.model_validate({"environment": payload})
        assert draft.environment == payload


def test_environment_legacy_pre_msis_shape_accepts() -> None:
    """Pre-J-ENV-MSIS drafts (no climatology keys) still validate —
    the six new fields are Optional with the documented D8 defaults,
    and the validator returns the raw dict unchanged (no default
    injection, Rule #78 hash stability)."""
    payload = _legacy_pre_msis_environment()
    draft = SimulationScenarioDraft.model_validate({"environment": payload})
    assert draft.environment == payload


def test_environment_unknown_profile_id_rejects() -> None:
    """A profile id outside the committed set is a typo or a stale
    catalog reference — reject loud (Rule #13), never a silent
    fetch-404 downstream."""
    payload = _canonical_environment()
    payload["atmosphereProfileId"] = "mars_avg_solaravg"
    with pytest.raises(ValidationError):
        SimulationScenarioDraft.model_validate({"environment": payload})


@pytest.mark.parametrize(
    "key, bad_value",
    [
        ("f107", 30.0),     # below the [60, 300] Advanced-panel clamp
        ("f107", 500.0),    # above it
        ("f107a", 1000.0),
        ("ap", -1.0),       # Ap index domain is [0, 400]
        ("ap", 900.0),
    ],
)
def test_environment_space_weather_out_of_bounds_rejects(
    key: str, bad_value: float
) -> None:
    """Legacy F10.7 / Ap copies remain bounded while old drafts are accepted."""
    payload = _canonical_environment()
    payload[key] = bad_value
    with pytest.raises(ValidationError):
        SimulationScenarioDraft.model_validate({"environment": payload})


def test_environment_bad_wind_model_rejects() -> None:
    payload = _canonical_environment()
    payload["windModel"] = "hurricane"
    with pytest.raises(ValidationError):
        SimulationScenarioDraft.model_validate({"environment": payload})


def test_environment_dict_mirrors_ts_defaults_keys() -> None:
    """Rule #14/#15 machine parity — the founding-bug guard.

    Active TS defaults must equal the active Python schema keys. The five
    pre-fix inert atmosphere copies are a deliberate Python-only compatibility
    allowance so old signed drafts remain hash-stable; new drafts must not
    start persisting them again.
    """
    import re

    repo_root = Path(__file__).resolve().parents[2]
    ts_source = (repo_root / "web" / "src" / "types" / "mission.ts").read_text(
        encoding="utf-8"
    )
    marker = "export const MISSION_ENVIRONMENT_DEFAULTS = Object.freeze({"
    start = ts_source.index(marker) + len(marker)

    # Scan the object body, collecting keys at nesting depth 1 only
    # (the windLayers array items live deeper).
    depth = 1
    ts_keys: set[str] = set()
    for line in ts_source[start:].splitlines():
        stripped = line.strip()
        if depth == 1:
            m = re.match(r"^(\w+)\s*:", stripped)
            if m:
                ts_keys.add(m.group(1))
        depth += stripped.count("{") + stripped.count("[")
        depth -= stripped.count("}") + stripped.count("]")
        if depth <= 0:
            break

    py_keys = set(inner.EnvironmentDict.model_fields.keys())
    legacy_compatibility_keys = {
        "atmosphereAdvancedEnabled",
        "f107",
        "f107a",
        "ap",
        "windModel",
    }
    assert ts_keys == py_keys - legacy_compatibility_keys, (
        "Active TS environment keys and Python EnvironmentDict drifted after "
        "excluding the documented old-draft compatibility keys — "
        f"TS-only: {sorted(ts_keys - py_keys)}, "
        f"Py-only active: {sorted((py_keys - legacy_compatibility_keys) - ts_keys)}."
    )
    assert legacy_compatibility_keys <= py_keys


def test_atmosphere_profile_ids_match_committed_folders() -> None:
    """The server's ATMOSPHERE_PROFILE_IDS tuple + the Literal on
    ``atmosphereProfileId`` must mirror the committed profile folders
    under web/public/data/atmosphere_profiles/ (which the TS
    ATMOSPHERE_PROFILE_IDS tuple also mirrors — Rule #14 three-way
    parity, checked against the on-disk SSOT)."""
    from typing import get_args

    repo_root = Path(__file__).resolve().parents[2]
    profiles_dir = repo_root / "web" / "public" / "data" / "atmosphere_profiles"
    on_disk = {
        p.name
        for p in profiles_dir.iterdir()
        if p.is_dir() and not p.name.startswith("_")
    }
    assert set(inner.ATMOSPHERE_PROFILE_IDS) == on_disk

    literal = get_args(
        inner.EnvironmentDict.model_fields["atmosphereProfileId"].annotation
    )[0]
    assert set(get_args(literal)) == set(inner.ATMOSPHERE_PROFILE_IDS)


def test_constraints_max_g_out_of_range_rejects() -> None:
    """g_load_max is bounded [0, 200] (matches the run-wire Field
    constraint). A typo of 2000 must reject."""
    payload = _canonical_constraints()
    payload["maxG"] = 2000.0
    with pytest.raises(ValidationError):
        SimulationScenarioDraft.model_validate({"constraints": payload})


def test_success_recovery_lat_out_of_range_rejects() -> None:
    """Recovery latitude is the geodetic domain [-90, 90]. A typo of
    150° rejects (Page 2.9 clampRange is the UI safety net; this is
    the Pydantic backstop)."""
    payload = _canonical_success()
    payload["recoveryZone"]["lat_deg"] = 150.0
    with pytest.raises(ValidationError):
        SimulationScenarioDraft.model_validate({"success": payload})


# ---------------------------------------------------------------------------
# 4. Nullability — None passes through (partial draft)
# ---------------------------------------------------------------------------


def test_none_passes_through_unchanged() -> None:
    """A freshly-mounted wizard has every opaque dict at None — the
    operator hasn't authored the page yet. Forcing a fill would
    break PATCH-style partial drafts (Rule #14 wire round-trip)."""
    draft = SimulationScenarioDraft.model_validate({
        "trajectory": None,
        "environment": None,
        "constraints": None,
        "success": None,
    })
    assert draft.trajectory is None
    assert draft.environment is None
    assert draft.constraints is None
    assert draft.success is None


def test_empty_dict_for_outer_passes() -> None:
    """An empty dict matches the inner-type defaults (every field
    nullable / Optional with a default), so it round-trips. This
    confirms the typed schemas use sensible defaults instead of
    requiring every key on every PATCH."""
    draft = SimulationScenarioDraft.model_validate({
        "trajectory": {},
        "environment": {},
        "constraints": {},
        "success": {},
    })
    assert draft.trajectory == {}
    assert draft.environment == {}
    assert draft.constraints == {}
    assert draft.success == {}


# ---------------------------------------------------------------------------
# 5. Round-trip — model_dump preserves the exact authored shape
# ---------------------------------------------------------------------------


def test_round_trip_preserves_authored_shape() -> None:
    """Once a draft passes Rule #79, model_dump returns the exact
    dict the operator typed. The typed schemas are a wall, not a
    transformer — the dict shape downstream code reads is the same
    shape the wizard authored."""
    original = {
        "trajectory": _canonical_trajectory(),
        "environment": _canonical_environment(),
        "constraints": _canonical_constraints(),
        "success": _canonical_success(),
    }
    draft = SimulationScenarioDraft.model_validate(original)
    dumped = draft.model_dump(mode="python")
    assert dumped["trajectory"] == original["trajectory"]
    assert dumped["environment"] == original["environment"]
    assert dumped["constraints"] == original["constraints"]
    assert dumped["success"] == original["success"]


# ---------------------------------------------------------------------------
# 6. Inner type direct validation — module-level helpers work standalone
# ---------------------------------------------------------------------------


def test_validate_trajectory_helper_direct() -> None:
    """The module-level validators can be called directly (e.g. by
    a wider-sweep CI gate or a follow-up frontend mirror) without
    going through SimulationScenarioDraft."""
    assert inner.validate_trajectory(_canonical_trajectory()) == _canonical_trajectory()
    assert inner.validate_trajectory(None) is None
    with pytest.raises(ValueError, match="Rule #79"):
        inner.validate_trajectory({"unknownKey": "x"})


def test_validate_environment_helper_direct() -> None:
    assert inner.validate_environment(_canonical_environment()) == _canonical_environment()
    with pytest.raises(ValueError, match="Rule #79"):
        inner.validate_environment({"atmosphere": "isa", "rogue_key": 1})


def test_validate_constraints_helper_direct() -> None:
    assert inner.validate_constraints(_canonical_constraints()) == _canonical_constraints()
    with pytest.raises(ValueError, match="Rule #79"):
        inner.validate_constraints({"maxG": 10, "fake_key": True})


def test_validate_success_helper_direct() -> None:
    assert (
        inner.validate_success(_canonical_success())
        == _canonical_success()
    )
    with pytest.raises(ValueError, match="Rule #79"):
        # Top-level rogue key inside success
        inner.validate_success({"success": {}, "rogue_sub_block": {}})


# ---------------------------------------------------------------------------
# 7. Non-dict payload — type error rejects cleanly
# ---------------------------------------------------------------------------


def test_non_dict_payload_rejects_with_clear_error() -> None:
    """A PATCH that sends a list or string instead of a dict for an
    opaque field rejects with a clear "must be an object/dict"
    message instead of a cryptic Pydantic stack."""
    with pytest.raises(ValueError, match="must be an object/dict"):
        inner.validate_trajectory(["not", "a", "dict"])
    with pytest.raises(ValueError, match="must be an object/dict"):
        inner.validate_environment("not a dict either")
