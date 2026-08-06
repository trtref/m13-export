"""Plan §E.2 (J-MARGINS-MIGRATE) — Jackson §VII margin gate at GNC sign.

`POST /api/gnc-config/drafts/{id}/sign` runs a server-side (Rule #76)
GM/PM Mach sweep of the lineage vehicle + the draft's controller before
sealing. Floors: GM ≥ 6 dB / PM ≥ 30° (Jackson §VII).

Covered:
  1. passthrough → signed with an explicit recorded waiver (Rule #17;
     precedent MOCK_DEBT::acceptance-waiver-passthrough-no-control).
  2. no control section → signed with a `no-control-section` waiver.
  3. no vehicle lineage supplied → signed with a `no-vehicle-lineage`
     waiver (honest absence, not a silent pass).
  4. dynamic-inversion (INDI) → signed with the `approximate-
     linearization` tag (Rule #34; MOCK_DEBT::margins-indi-discrete-
     linearization) — no silent block on an approximate model.
  5. catalog-tuned pid-cascade on Qabthah1 → gate PASSES, outcome
     recorded on `signMarginGate`.
  6. destabilising gains → HTTP 409 whose detail NAMES the failing
     point (Mach / altitude / GM / PM — Rule #50), draft stays
     unsigned and can be re-signed after a fix.
  7. unknown lineage preset → 422 (Rule #76 existence check).
"""
from __future__ import annotations

import os
import hashlib
import copy
import struct
import zlib

# Pin the audit signing key BEFORE importing server modules.
os.environ.setdefault(
    "JIHAD_AUTH_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, controls_design, gnc  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402

PRESET = "Qabthah1"

# Qabthah1 catalog tune (recommended_gnc.control_tuning) — verified to
# clear the Jackson floors (worst PM ≈ 49.5°, no GM crossover).
_GOOD_CONTROL = {
    "backend": "pid-cascade",
    "perAxisGains": {"kpPitch": 5.0, "kiPitch": 0.05, "kdPitch": 0.05},
    "attitudeLoop": {"kAttPitch": 4.0},
}

# Deliberately destabilising: huge attitude + rate gains drive the
# crossover far beyond the servo pole (verified GM ≈ −83 dB, PM ≈ −36°).
_BAD_CONTROL = {
    "backend": "pid-cascade",
    "perAxisGains": {"kpPitch": 50.0, "kiPitch": 200.0, "kdPitch": 0.0},
    "attitudeLoop": {"kAttPitch": 80.0},
}

_LQR_CONTROL = {"backend": "lqr", "gainScheduleEnabled": True}


def _qualification_context() -> dict:
    return {
        "qualified_envelope": {
            "altitude_m_min": 0,
            "altitude_m_max": 100_000,
            "speed_m_s_min": 0,
            "speed_m_s_max": 3_000,
            "mach_min": 0,
            "mach_max": 10,
            "qbar_pa_min": 0,
            "qbar_pa_max": 200_000,
            "mass_kg_min": 10,
            "mass_kg_max": 1_000,
            "max_target_range_m": 200_000,
            "max_waypoints": 8,
            "allowed_launch_modes": ["ground"],
        },
        "derived_runtime_models": [],
    }


@pytest.fixture()
def client() -> TestClient:
    gnc._reset_gnc_store_for_tests()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    os.environ.pop("JIHAD_USERS", None)
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def _login(c: TestClient) -> str:
    r = c.post(
        "/api/auth/login",
        json={"username": "operator", "password": "operator"},
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create(
    c: TestClient,
    token: str,
    draft: dict,
    *,
    attach_qualification: bool = True,
) -> dict:
    body = copy.deepcopy(draft)
    body.setdefault(
        "discreteCommands",
        {
            "schemaVersion": "m13.gnc-discrete-commands.v2",
            "transitions": [],
        },
    )
    if attach_qualification and "flightPackageQualification" not in body:
        body["flightPackageQualification"] = _qualification_context()
    r = c.post("/api/gnc-config/drafts", json=body, headers=_h(token))
    assert r.status_code == 201, r.text
    return r.json()


def _sign(c: TestClient, token: str, draft_id: str, body: dict):
    return c.post(
        f"/api/gnc-config/drafts/{draft_id}/sign",
        json=body,
        headers=_h(token),
    )


def test_sign_rejects_discrete_boundaries_that_do_not_match_reviewed_vehicle(
    client,
):
    token = _login(client)
    rec = _create(client, token, {"control": {"backend": "passthrough"}})

    r = _sign(
        client,
        token,
        rec["id"],
        {
            "summary": "topology mismatch",
            "vehiclePresetId": PRESET,
            "vehicleStageCount": 2,
        },
    )

    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "gnc_discrete_commands_topology_mismatch"
    assert detail["expected_boundaries"] == 1
    assert detail["actual_boundaries"] == 0


# ---------------------------------------------------------------------------
# Waivers — recorded explicitly, never silent
# ---------------------------------------------------------------------------
def test_passthrough_signs_with_recorded_waiver(client):
    token = _login(client)
    rec = _create(client, token, {"control": {"backend": "passthrough"}})
    r = _sign(client, token, rec["id"],
              {"summary": "ok", "vehiclePresetId": PRESET})
    assert r.status_code == 200, r.text
    gate = r.json()["signMarginGate"]
    assert gate["status"] == "waived"
    assert gate["reason"] == "passthrough-no-feedback-loop"
    assert any("acceptance-waiver-passthrough-no-control" in n
               for n in gate["notes"])
    assert r.json()["signedHash"] is not None


def test_no_control_section_signs_with_waiver(client):
    token = _login(client)
    rec = _create(client, token, {"navigation": {"backend": "ekf15"}})
    r = _sign(client, token, rec["id"],
              {"summary": "ok", "vehiclePresetId": PRESET})
    assert r.status_code == 200, r.text
    gate = r.json()["signMarginGate"]
    assert gate["status"] == "waived"
    assert gate["reason"] == "no-control-section"


def test_fused_reserve_signs_with_merged_controller_waiver(client):
    token = _login(client)
    rec = _create(
        client,
        token,
        {"gncMode": "fused-reserve", "navigation": {"backend": "truth"}},
    )
    r = _sign(client, token, rec["id"], {"summary": "FRG reference"})
    assert r.status_code == 200, r.text
    gate = r.json()["signMarginGate"]
    assert gate["status"] == "waived"
    assert gate["reason"] == "fused-reserve-merged-controller"
    assert gate["control_backend"] == "fused-reserve"


def test_no_lineage_signs_with_waiver(client):
    token = _login(client)
    rec = _create(client, token, {"control": _GOOD_CONTROL})
    r = _sign(client, token, rec["id"], {"summary": "ok"})
    assert r.status_code == 200, r.text
    gate = r.json()["signMarginGate"]
    assert gate["status"] == "waived"
    assert gate["reason"] == "no-vehicle-lineage"


def test_indi_signs_with_approximate_linearization_tag(client):
    token = _login(client)
    rec = _create(client, token,
                  {"control": {"backend": "dynamic-inversion"}})
    r = _sign(client, token, rec["id"],
              {"summary": "ok", "vehiclePresetId": PRESET})
    assert r.status_code == 200, r.text
    gate = r.json()["signMarginGate"]
    assert gate["status"] == "waived"
    assert gate["reason"] == "approximate-linearization"
    assert any("margins-indi-discrete-linearization" in n
               for n in gate["notes"])


# ---------------------------------------------------------------------------
# Gate verdicts
# ---------------------------------------------------------------------------
def test_catalog_tuned_pid_cascade_passes_gate(client):
    token = _login(client)
    rec = _create(client, token, {"control": _GOOD_CONTROL})
    r = _sign(client, token, rec["id"],
              {"summary": "ok", "vehiclePresetId": PRESET})
    assert r.status_code == 200, r.text
    body = r.json()
    gate = body["signMarginGate"]
    assert gate["status"] == "passed"
    assert gate["vehicle_preset_id"] == PRESET
    assert gate["control_backend"] == "pid-cascade"
    assert gate["required_gm_db"] == 6.0
    assert gate["required_pm_deg"] == 30.0
    if gate["worst_pm_deg"] is not None:
        assert gate["worst_pm_deg"] >= 30.0
    if gate["worst_gm_db"] is not None:
        assert gate["worst_gm_db"] >= 6.0
    assert gate["points_swept"] > 0
    assert body["signedAt"] is not None
    assert body["signedHash"] is not None


def test_sign_refuses_to_invent_flight_package_qualification_context(client):
    token = _login(client)
    rec = _create(
        client,
        token,
        {"control": _GOOD_CONTROL},
        attach_qualification=False,
    )

    r = _sign(client, token, rec["id"],
              {"summary": "release-ready", "vehiclePresetId": PRESET})

    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "gnc_qualification_context_missing"
    assert "will not invent qualified_envelope" in detail["message"]


def test_sign_seals_existing_flight_package_qualification_context(client):
    token = _login(client)
    rec = _create(client, token, {"control": _GOOD_CONTROL})

    r = _sign(client, token, rec["id"],
              {"summary": "release-ready", "vehiclePresetId": PRESET})

    assert r.status_code == 200, r.text
    body = r.json()
    qualification = body["draft"]["flightPackageQualification"]
    assert qualification["qualified_envelope"]["allowed_launch_modes"] == [
        "ground",
    ]
    assert qualification["derived_runtime_models"] == []
    canonical = gnc.canonical_gnc_signature_bytes(
        body["draft"], body["signMarginGate"])
    assert hashlib.sha256(canonical).hexdigest() == body["signedHash"]

    tampered_draft = copy.deepcopy(body["draft"])
    tampered_draft["flightPackageQualification"][
        "qualified_envelope"
    ]["mach_max"] = 99
    assert hashlib.sha256(gnc.canonical_gnc_signature_bytes(
        tampered_draft, body["signMarginGate"])).hexdigest() != body["signedHash"]


def test_destabilising_gains_blocked_409_naming_point(client):
    token = _login(client)
    rec = _create(client, token, {"control": _BAD_CONTROL})
    r = _sign(client, token, rec["id"],
              {"summary": "ok", "vehiclePresetId": PRESET})
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    # Rule #50 — the failing point is NAMED, not a generic "failed".
    assert "Jackson" in detail["message"]
    assert "Mach" in detail["message"]
    assert detail["vehicle_preset_id"] == PRESET
    assert detail["control_backend"] == "pid-cascade"
    assert detail["required_gm_db"] == 6.0
    assert detail["required_pm_deg"] == 30.0
    worst = detail["worst_pm"] or detail["worst_gm"]
    assert worst is not None
    assert worst["mach"] is not None
    assert worst["altitude_m"] is not None

    # The draft stays unsigned...
    g = client.get(f"/api/gnc-config/drafts/{rec['id']}", headers=_h(token))
    assert g.json()["signedAt"] is None

    # ...and can be fixed + signed afterwards.
    p = client.patch(
        f"/api/gnc-config/drafts/{rec['id']}",
        json={"control": _GOOD_CONTROL},
        headers=_h(token),
    )
    assert p.status_code == 200, p.text
    r2 = _sign(client, token, rec["id"],
               {"summary": "fixed", "vehiclePresetId": PRESET})
    assert r2.status_code == 200, r2.text
    assert r2.json()["signMarginGate"]["status"] == "passed"


def test_unknown_lineage_preset_rejected_422(client):
    token = _login(client)
    rec = _create(client, token, {"control": _GOOD_CONTROL})
    r = _sign(client, token, rec["id"],
              {"summary": "ok", "vehiclePresetId": "no_such_rocket_xyz"})
    assert r.status_code == 422, r.text
    assert "no_such_rocket_xyz" in str(r.json()["detail"])


def test_lqr_static_gain_cannot_be_signed_for_flight(client):
    token = _login(client)
    rec = _create(client, token, {"control": {"backend": "lqr"}})
    r = _sign(client, token, rec["id"],
              {"summary": "unsafe static", "vehiclePresetId": "brimstone_lite"})
    assert r.status_code == 422, r.text
    assert "static LQR gain" in str(r.json()["detail"])


def test_lqr_without_vehicle_identity_cannot_receive_waiver(client):
    token = _login(client)
    rec = _create(client, token, {"control": _LQR_CONTROL})
    r = _sign(client, token, rec["id"], {"summary": "missing identity"})
    assert r.status_code == 422, r.text
    assert "vehiclePresetId" in str(r.json()["detail"])


def test_lqr_seal_binds_exact_v2_bytes_and_full_2d_verification_grid(
    client, monkeypatch,
):
    """The signed hash covers the exact board artifact, not a static K."""
    captured: dict = {}
    point = controls_design.StabilitySweepPoint(
        mach=1.25, altitude_m=7500.0,
        gm_db=12.0, pm_deg=50.0, gm_found=True, pm_found=True,
        gm_omega_rad_s=10.0, pm_omega_rad_s=12.0)

    def safe_exact_sweep(preset_id, backend, params,
                         *, lqr_gain_table_bytes=None, **_kwargs):
        captured["blob"] = lqr_gain_table_bytes
        return controls_design.StabilitySweepResult(
            preset_id=preset_id, control_backend=backend,
            points=[point] * 63,
            worst_gm_mach=point.mach, worst_gm_db=point.gm_db,
            worst_gm_altitude_m=point.altitude_m,
            worst_pm_mach=point.mach, worst_pm_deg=point.pm_deg,
            worst_pm_altitude_m=point.altitude_m,
            meets_jackson=True, all_crossovers_found=True, notes=[],
            mass_kg=1.0, iyy_kgm2=1.0)

    monkeypatch.setattr(
        controls_design, "vehicle_stability_sweep", safe_exact_sweep)
    token = _login(client)
    rec = _create(client, token, {"control": _LQR_CONTROL})
    r = _sign(client, token, rec["id"], {
        "summary": "exact scheduled controller",
        "vehiclePresetId": "brimstone_lite",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    artifact = body["signMarginGate"]["execution_artifact"]
    assert captured["blob"] is not None
    assert artifact["sha256"] == hashlib.sha256(
        captured["blob"]).hexdigest()
    assert artifact["byte_length"] == len(captured["blob"])
    assert artifact["design_dt_s"] > 0.0
    assert artifact["vehicle_id"] == "brimstone_lite"
    assert artifact["format"] == "jgtb"
    assert artifact["verification_mach_count"] == 9
    assert artifact["verification_altitude_count"] == 7
    assert body["signMarginGate"]["points_swept"] == 63

    canonical = gnc.canonical_gnc_signature_bytes(
        body["draft"], body["signMarginGate"])
    assert hashlib.sha256(canonical).hexdigest() == body["signedHash"]
    tampered_gate = copy.deepcopy(body["signMarginGate"])
    tampered_gate["execution_artifact"]["sha256"] = "0" * 64
    assert hashlib.sha256(gnc.canonical_gnc_signature_bytes(
        body["draft"], tampered_gate)).hexdigest() != body["signedHash"]


def _install_mutated_lqr_artifact(tmp_path, monkeypatch, mutate) -> None:
    from m13_py.server import gain_schedule_loader as gsl

    source = (
        gsl.rocket_directory("brimstone_lite") / "gain_table.bin"
    ).read_bytes()
    blob = bytearray(source)
    mutate(blob)
    struct.pack_into(
        "<I", blob, len(blob) - 4, zlib.crc32(blob[:-4]) & 0xFFFFFFFF)
    fake_root = tmp_path / "rocket_models"
    rocket_dir = fake_root / "brimstone_lite"
    rocket_dir.mkdir(parents=True)
    (rocket_dir / "gain_table.bin").write_bytes(blob)
    monkeypatch.setattr(gsl, "_CATALOG_ROOT", fake_root)


def test_lqr_sign_rejects_stale_design_source_digest(
    client, tmp_path, monkeypatch,
):
    def mutate(blob: bytearray) -> None:
        blob[40] ^= 0x01  # design_source_sha256 starts at header byte 40

    _install_mutated_lqr_artifact(tmp_path, monkeypatch, mutate)
    token = _login(client)
    rec = _create(client, token, {"control": _LQR_CONTROL})
    r = _sign(client, token, rec["id"], {
        "summary": "stale source",
        "vehiclePresetId": "brimstone_lite",
    })
    assert r.status_code == 422, r.text
    assert "design_source_sha256 is stale" in str(r.json()["detail"])


@pytest.mark.parametrize(
    ("field_offset", "expected_detail"),
    [
        (160 + 448, "A does not match live vehicle sources"),
        (160 + 880, "moment limits do not match live vehicle authority"),
    ],
)
def test_lqr_sign_rederives_stamped_model_and_authority(
    client, tmp_path, monkeypatch, field_offset, expected_detail,
):
    def mutate(blob: bytearray) -> None:
        value = struct.unpack_from("<d", blob, field_offset)[0]
        struct.pack_into("<d", blob, field_offset, value + 1.0e-5)

    _install_mutated_lqr_artifact(tmp_path, monkeypatch, mutate)
    token = _login(client)
    rec = _create(client, token, {"control": _LQR_CONTROL})
    r = _sign(client, token, rec["id"], {
        "summary": "forged model",
        "vehiclePresetId": "brimstone_lite",
    })
    assert r.status_code == 422, r.text
    assert expected_detail in str(r.json()["detail"])


def test_gate_record_absent_before_sign(client):
    token = _login(client)
    rec = _create(client, token, {"control": _GOOD_CONTROL})
    assert rec["signMarginGate"] is None


def test_lqr_source_digest_excludes_only_generated_artifact_registration(
    tmp_path, monkeypatch,
):
    """Registering the artifact cannot invalidate its own source digest."""
    vehicle_yaml = tmp_path / "rocket_properties.yaml"
    vehicle_yaml.write_text(
        "mass_kg: 10.0\n"
        "recommended_gnc:\n"
        "  control_gain_table:\n"
        "    sha256: first\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        controls_design, "_catalog_yaml_path", lambda _preset: vehicle_yaml)
    monkeypatch.setattr(
        controls_design, "_resolve_aero_csv_paths", lambda _preset: [])
    monkeypatch.setattr(
        controls_design, "_resolve_atmosphere_profile", lambda _preset: "test")
    monkeypatch.setattr(
        controls_design.atmosphere_lookup, "profile_sha256",
        lambda _profile: "a" * 64,
    )

    before = controls_design.lqr_design_source_sha256("vehicle")
    vehicle_yaml.write_text(
        "recommended_gnc:\n"
        "  control_gain_table:\n"
        "    sha256: second\n"
        "mass_kg: 10.0\n",
        encoding="utf-8",
    )
    assert controls_design.lqr_design_source_sha256("vehicle") == before

    vehicle_yaml.write_text(
        "mass_kg: 11.0\nrecommended_gnc: {}\n", encoding="utf-8")
    assert controls_design.lqr_design_source_sha256("vehicle") != before
