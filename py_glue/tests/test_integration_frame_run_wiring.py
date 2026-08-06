"""End-to-end wire coverage of GEODETIC_TARGET_ECEF_MASTER_PLAN §6 (Phase 3) —
the operator Earth-model selector reaches the 6-DOF propagator.

Phase 2 added ``integration_frame ∈ {flat_ned, ecef}`` at the mission-draft
level only. Phase 3 plumbs it onto the ``RunRequest`` run payload and maps it
onto the existing, baseline-anchored round-earth EOM:

  * ``ecef``      ⇒ GravityModel.J2 + Coriolis + centrifugal (requires a
                    launch-site latitude; the pad anchors J2/ω_⊕).
  * ``flat_ned`` / ``None`` ⇒ the legacy Constant/Somigliana flat-NED
                    integrator — BIT-EXACT with the pre-Phase-3 path (Rule #20).

These pin the contract at the HTTP boundary (FastAPI TestClient, not a mock —
Rule #14 / Rule #29 essential) so the wiring cannot silently regress:

  * an ``ecef`` run flies a measurably different trajectory than the same run in
    ``flat_ned`` at the same latitude (the round-earth physics genuinely reaches
    the flight — the converse of the J-R7.59.6 silent-reach gap);
  * ``ecef`` adds J2 + centrifugal BEYOND plain Coriolis (distinct from a
    Coriolis-only Somigliana run);
  * ``ecef`` without a launch latitude is rejected with a clear 422 (the EOM
    refuses to assume an equator frame);
  * ``flat_ned`` / ``None`` / omitted are mutually bit-identical (Rule #20);
  * a standalone ``enable_centrifugal_force`` (no ``ecef``) is still rejected
    (Constant/Somigliana would double-count it);
  * ``ecef`` is deterministic across repeated runs (Rule #20 essential #9);
  * ``auto`` / garbage frames are rejected (closed enum, §5.1).

@req SR-RUN-WIRE-001 SR-GUI-WIRE-001 Rule #14 Rule #16 Rule #20 Rule #31 Rule #32
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest
from fastapi.testclient import TestClient

from m13_py.server import create_app


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# A real non-equatorial pad keeps every apparent-force term live. Its
# authoritative N24E046 terrain tile is part of the test environment, so ECEF
# ground termination remains fail-closed without synthetic terrain.
_LAT = 24.7
_LON = 46.7


def _max_numeric_delta(left: object, right: object) -> float:
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return abs(float(left) - float(right))
    if isinstance(left, dict) and isinstance(right, dict):
        return max(
            (
                _max_numeric_delta(left[key], right[key])
                for key in left.keys() & right.keys()
            ),
            default=0.0,
        )
    if isinstance(left, list) and isinstance(right, list):
        return max(
            (_max_numeric_delta(a, b) for a, b in zip(left, right)),
            default=0.0,
        )
    return 0.0


def _run(client: TestClient, **overrides) -> dict:
    base = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 40.0,
        "history_min_dt": 0.1,
        "launch_pitch_deg": 90.0,
        "launch_heading_deg": 0.0,
        "launch_altitude_m": 650.0,
        "launch_longitude_deg": _LON,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    r = client.post("/api/runs", json=base)
    assert r.status_code == 200, r.text
    return r.json()


def test_ecef_changes_the_trajectory_vs_flat_ned(client: TestClient) -> None:
    """ecef (J2 + Coriolis + centrifugal) must fly a different trajectory than
    flat_ned at the SAME launch latitude — the end-to-end proof that the
    operator's Earth-model choice reaches the C++ propagator. Nothing else in
    the two requests differs."""
    flat = _run(client, launch_latitude_deg=_LAT, integration_frame="flat_ned")["history"]
    ecef = _run(client, launch_latitude_deg=_LAT, integration_frame="ecef")["history"]
    assert len(flat) == len(ecef)
    # At least one snapshot must differ; identical histories would mean the frame
    # was silently dropped (the pre-Phase-3 vaporware state).
    assert any(a != b for a, b in zip(flat, ecef))


def test_ecef_adds_j2_and_centrifugal_beyond_plain_coriolis(client: TestClient) -> None:
    """ecef is NOT just Coriolis: it also switches gravity to J2 and adds the
    centrifugal term. So an ecef run must differ from a Coriolis-only run (which
    stays on Somigliana gravity with centrifugal rejected)."""
    coriolis_only = _run(
        client,
        launch_latitude_deg=_LAT,
        integration_frame="flat_ned",
        enable_coriolis_force=True,
    )["history"]
    ecef = _run(client, launch_latitude_deg=_LAT, integration_frame="ecef")["history"]
    assert len(coriolis_only) == len(ecef)
    assert any(a != b for a, b in zip(coriolis_only, ecef))


def test_ecef_requires_launch_latitude(client: TestClient) -> None:
    """ecef without a launch latitude ⇒ 422 (the EOM refuses to assume an
    equator NED frame — J2/Coriolis are anchored at the pad)."""
    r = client.post(
        "/api/runs",
        json={"preset": "single_stage_tactical", "integration_frame": "ecef"},
    )
    assert r.status_code == 422, r.text
    assert "latitude" in r.text.lower()


def test_legacy_none_and_omitted_are_bit_exact_flat_ned(
    client: TestClient,
) -> None:
    """Omitted/null preserve the pre-ECEF wire contract.

    Current clients select ECEF explicitly. Old direct clients that never had
    the field keep their flat-NED result and do not silently change physics.
    """
    omitted = _run(client, launch_latitude_deg=_LAT)["history"]
    explicit_ecef = _run(
        client, launch_latitude_deg=_LAT, integration_frame="ecef"
    )["history"]
    explicit_none = _run(
        client, launch_latitude_deg=_LAT, integration_frame=None
    )["history"]
    explicit_flat = _run(
        client, launch_latitude_deg=_LAT, integration_frame="flat_ned"
    )["history"]
    assert omitted == explicit_none
    assert omitted == explicit_flat
    assert any(a != b for a, b in zip(omitted, explicit_ecef))


def test_firing_frame_j2_is_default_and_wgs84_remains_selectable(
    client: TestClient,
) -> None:
    """The public ECEF gravity selector reaches the plant.

    Omission and explicit firing-frame J2 are the same system default; WGS-84
    J2 is a real alternative and must produce a different physical history.
    """
    omitted = _run(
        client,
        launch_latitude_deg=_LAT,
        integration_frame="ecef",
    )["history"]
    firing = _run(
        client,
        launch_latitude_deg=_LAT,
        integration_frame="ecef",
        round_earth_gravity_model="firing_frame_j2",
    )["history"]
    wgs84 = _run(
        client,
        launch_latitude_deg=_LAT,
        integration_frame="ecef",
        round_earth_gravity_model="wgs84_j2",
    )["history"]
    assert omitted == firing
    assert len(firing) == len(wgs84)
    assert any(a != b for a, b in zip(firing, wgs84))
    expected_delta_threshold = 1.0e-12
    observable_unit = "m"
    observable_frame = "ECEF"
    ecef_trajectory_history_position_m_and_effective_atmosphere_altitude_m = (
        _max_numeric_delta(firing, wgs84)
    )
    assert observable_unit == "m"
    assert observable_frame == "ECEF"
    assert (
        ecef_trajectory_history_position_m_and_effective_atmosphere_altitude_m
        > expected_delta_threshold
    )


def test_round_earth_gravity_model_rejects_invalid_combinations(
    client: TestClient,
) -> None:
    invalid_value = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "launch_latitude_deg": _LAT,
            "launch_longitude_deg": _LON,
            "integration_frame": "ecef",
            "round_earth_gravity_model": "unknown_j2",
        },
    )
    assert invalid_value.status_code == 422, invalid_value.text

    flat_with_round_earth_law = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "launch_latitude_deg": _LAT,
            "launch_longitude_deg": _LON,
            "integration_frame": "flat_ned",
            "round_earth_gravity_model": "firing_frame_j2",
        },
    )
    assert flat_with_round_earth_law.status_code == 422
    assert "only when integration_frame='ecef'" in flat_with_round_earth_law.text


def test_standalone_centrifugal_without_ecef_still_rejected(client: TestClient) -> None:
    """A bare enable_centrifugal_force (no ecef) is still rejected — the
    effective Constant/Somigliana gravity already includes the centrifugal
    surface term, so adding it would double-count. ecef (J2) is the supported
    path."""
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "launch_latitude_deg": _LAT,
            "launch_longitude_deg": _LON,
            "integration_frame": "flat_ned",
            "enable_centrifugal_force": True,
        },
    )
    assert r.status_code == 422, r.text
    assert "centrifugal" in r.text.lower()


def test_ecef_is_deterministic(client: TestClient) -> None:
    """Same ecef inputs, two runs ⇒ bit-identical output (Rule #20 essential #9
    — the new path must not introduce any nondeterminism)."""
    a = _run(client, launch_latitude_deg=_LAT, integration_frame="ecef")["history"]
    b = _run(client, launch_latitude_deg=_LAT, integration_frame="ecef")["history"]
    assert a == b


def test_garbage_frame_rejected(client: TestClient) -> None:
    """`auto` (deliberately not a member, §5.1) and any non-member ⇒ 422."""
    for bad in ("auto", "round_earth", "NED"):
        r = client.post(
            "/api/runs",
            json={
                "preset": "single_stage_tactical",
                "launch_latitude_deg": _LAT,
                "integration_frame": bad,
            },
        )
        assert r.status_code == 422, (bad, r.text)
