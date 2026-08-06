"""J-CAT-SCEN.6 — Vehicle variant backend lineage.

The Fork action is not a UI-only affordance. It creates a new unsigned
VehicleRecord with backend-owned lineage:

  * catalog fork: `variantOfRocketId=<rocket>` + draft.cloneSource kept
  * signed vehicle fork: `parentVehicleId=<parent>` + catalog origin inherited

Physical edits stay in the VehicleRecord draft. They never overwrite the
catalog folder under `web/public/data/rocket_models/**`.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Dict

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
os.environ.setdefault(
    "JIHAD_USERS",
    "alice:passa:engineer|approver|viewer",
)

from m13_py.server import audit, auth, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


def _complete_variant_patch(name: str = "AGM Variant") -> dict:
    return {
        "name": name,
        "family": "single_stage_tactical",
        "missionClass": "single-stage",
        "frame": {
            "lengthM": 1.5,
            "diameterM": 0.155,
            "finenessRatio": 9.677,
            "wallThicknessMm": 3.0,
        },
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                "propulsion": {
                    "name": "Booster",
                    "kind": "solid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 200.0,
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": 240.0,
                        "burn_time_s": 30.0,
                    },
                },
            }
        ],
    }


def _catalog_bytes(root: Path) -> Dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture(autouse=True)
def _isolated_stores(tmp_path, monkeypatch):
    monkeypatch.setattr(vehicles, "_DB_PATH", tmp_path / "vehicles.db")
    monkeypatch.setenv(
        "JIHAD_USERS",
        "alice:passa:engineer|approver|viewer",
    )
    vehicles._reset_for_tests()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    yield
    vehicles._reset_for_tests()
    audit._reset_for_tests()


@pytest.fixture()
def catalog_root(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "rocket_models"
    rocket = root / "agm88_lite"
    rocket.mkdir(parents=True)
    (rocket / "rocket_properties.yaml").write_text(
        "meta:\n  id: agm88_lite\n  display_name: AGM-88 Lite\n",
        encoding="utf-8",
    )
    (rocket / "aero_coeffs.csv").write_text(
        "mach,cd\n0.5,0.42\n1.0,0.39\n",
        encoding="utf-8",
    )
    (rocket / "thrust_curve.csv").write_text(
        "t_s,thrust_n\n0,5000\n1,5000\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("JIHAD_CATALOG_PATH", str(root))
    monkeypatch.delenv("JIHAD_CATALOG_STRICT", raising=False)
    return root


@pytest.fixture()
def client(catalog_root: Path) -> TestClient:  # noqa: ARG001
    client = TestClient(create_app())
    login = client.post(
        "/api/auth/login",
        json={"username": "alice", "password": "passa"},
    )
    assert login.status_code == 200, login.text
    client.headers.update(
        {"Authorization": f"Bearer {login.json()['token']}"}
    )
    return client


def _fork_from_catalog(
    *,
    name: str = "AGM Variant",
    draft_patch: dict | None = None,
) -> vehicles.VehicleRecord:
    body = vehicles.VehicleForkRequest.model_validate(
        {
            "sourceType": "catalog-rocket",
            "rocketId": "agm88_lite",
            "name": name,
            "draftPatch": draft_patch or _complete_variant_patch(name),
        }
    )
    return vehicles.fork_vehicle(body, actor="alice")


def test_catalog_fork_creates_variant_without_mutating_catalog(catalog_root: Path) -> None:
    rocket_dir = catalog_root / "agm88_lite"
    before = _catalog_bytes(rocket_dir)

    rec = _fork_from_catalog(
        draft_patch={
            **_complete_variant_patch("Long Variant"),
            "frame": {
                "lengthM": 2.25,
                "diameterM": 0.155,
                "finenessRatio": 14.516,
                "wallThicknessMm": 3.0,
            },
        }
    )

    assert rec.parent_vehicle_id is None
    assert rec.variant_of_rocket_id == "agm88_lite"
    assert rec.signed_at is None
    assert rec.draft.source == "clone"
    assert rec.draft.clone_source == "agm88_lite"
    assert rec.draft.frame is not None
    assert rec.draft.frame.length_m == 2.25
    assert _catalog_bytes(rocket_dir) == before


def _fork_http(client: TestClient, patch: dict):
    return client.post(
        "/api/vehicles/fork",
        json={
            "sourceType": "catalog-rocket",
            "rocketId": "agm88_lite",
            "name": patch["name"],
            "draftPatch": patch,
        },
    )


def test_catalog_fork_rejects_retired_vehicle_separation_time(
    client: TestClient,
) -> None:
    patch = _complete_variant_patch("No Vehicle separation clock")
    patch["stages"][0]["separationTimeS"] = None

    response = _fork_http(client, patch)

    assert response.status_code == 422, response.text
    assert "separationTimeS" in response.text


def test_signing_catalog_variant_captures_catalog_snapshot(catalog_root: Path) -> None:  # noqa: ARG001
    rec = _fork_from_catalog()

    signed = vehicles.sign_vehicle(
        rec.id,
        # J-R7.RULE82.WIDER-SWEEP — a fork-from-catalog seed has no visited
        # pages; acknowledge the partial sign (this test covers lineage, not
        # authoring completeness).
        vehicles.SignRequest(summary="lineage fixture", acknowledgePartial=True),
        actor="alice",
    )

    assert signed.variant_of_rocket_id == "agm88_lite"
    assert signed.signed_manifest is not None
    assert signed.signed_manifest.catalog_snapshot is not None
    assert signed.signed_manifest.catalog_snapshot.catalog_id == "agm88_lite"
    assert signed.signed_manifest.catalog_snapshot.files
    assert signed.signed_hash is not None
    approval = audit.find_verified_approval("vehicle", signed.signed_hash)
    assert approval is not None
    assert approval.notes is not None
    assert (
        "physicalValidationAdvisory=["
        "agm88_lite:catalog_only<wind_tunnel_validated]"
    ) in approval.notes


def test_m397_catalog_variant_can_receive_durable_design_approval() -> None:
    """M397 follows the normal fork + server sign authority path."""
    body = vehicles.VehicleForkRequest.model_validate(
        {
            "sourceType": "catalog-rocket",
            "rocketId": "rocket_canard_warhead_mex397",
            "name": "M397 approved design",
            "draftPatch": {},
        }
    )
    record = vehicles.fork_vehicle(body, actor="alice")

    signed = vehicles.sign_vehicle(
        record.id,
        vehicles.SignRequest(
            summary="M397 catalog design reviewed",
            acknowledgePartial=True,
        ),
        actor="alice",
    )

    assert signed.variant_of_rocket_id == "rocket_canard_warhead_mex397"
    assert signed.signed_at is not None
    assert signed.signed_hash is not None
    assert signed.signed_manifest is not None
    assert signed.signed_manifest.catalog_snapshot is not None
    assert (
        signed.signed_manifest.catalog_snapshot.catalog_id
        == "rocket_canard_warhead_mex397"
    )
    approval = audit.find_verified_approval("vehicle", signed.signed_hash)
    assert approval is not None
    assert approval.notes is not None
    assert (
        "rocket_canard_warhead_mex397:catalog_only<wind_tunnel_validated"
        in approval.notes
    )


def test_signed_vehicle_fork_preserves_parent_and_catalog_lineage(catalog_root: Path) -> None:  # noqa: ARG001
    parent = _fork_from_catalog(name="Parent Variant")
    signed_parent = vehicles.sign_vehicle(
        parent.id,
        vehicles.SignRequest(summary="parent fixture", acknowledgePartial=True),
        actor="alice",
    )
    body = vehicles.VehicleForkRequest.model_validate(
        {
            "sourceType": "signed-vehicle",
            "vehicleId": signed_parent.id,
            "name": "Child Variant",
            "draftPatch": {"frame": {"lengthM": 2.0}},
        }
    )

    child = vehicles.fork_vehicle(body, actor="bob")

    assert child.parent_vehicle_id == signed_parent.id
    assert child.variant_of_rocket_id == "agm88_lite"
    assert child.signed_at is None
    assert child.signed_hash is None
    assert child.draft.name == "Child Variant"
    assert child.draft.source == "clone"
    assert child.draft.clone_source == "agm88_lite"
    assert child.draft.frame is not None
    assert child.draft.frame.length_m == 2.0
    assert signed_parent.draft.frame is not None
    assert signed_parent.draft.frame.length_m == 1.5


def test_signed_vehicle_fork_rejects_unsigned_parent(catalog_root: Path) -> None:  # noqa: ARG001
    parent = _fork_from_catalog(name="Unsigned Parent")
    body = vehicles.VehicleForkRequest.model_validate(
        {
            "sourceType": "signed-vehicle",
            "vehicleId": parent.id,
            "name": "Rejected Child",
        }
    )

    with pytest.raises(HTTPException) as exc_info:
        vehicles.fork_vehicle(body, actor="bob")

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["reason"] == "parent_vehicle_not_signed"


def test_fork_patch_cannot_rewrite_clone_source(catalog_root: Path) -> None:  # noqa: ARG001
    body = vehicles.VehicleForkRequest.model_validate(
        {
            "sourceType": "catalog-rocket",
            "rocketId": "agm88_lite",
            "draftPatch": {"cloneSource": "other_rocket"},
        }
    )

    with pytest.raises(HTTPException) as exc_info:
        vehicles.fork_vehicle(body, actor="alice")

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["reason"] == "fork_patch_forbidden_field"
    assert exc_info.value.detail["fields"] == ["cloneSource"]


def test_fork_patch_cannot_rewrite_physics_lineage(catalog_root: Path) -> None:  # noqa: ARG001
    body = vehicles.VehicleForkRequest.model_validate(
        {
            "sourceType": "catalog-rocket",
            "rocketId": "agm88_lite",
            "draftPatch": {
                "physicsLineage": {
                    "kind": "scratch",
                    "representativeId": None,
                    "recordedAt": "2026-06-27T22:00:00Z",
                },
            },
        }
    )

    with pytest.raises(HTTPException) as exc_info:
        vehicles.fork_vehicle(body, actor="alice")

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["reason"] == "fork_patch_forbidden_field"
    assert exc_info.value.detail["fields"] == ["physicsLineage"]


# ---------------------------------------------------------------------------
# J-CAT-SCEN.FORK-COPIES-DATA — Fork seeds the editable draft from the
# catalog rocket's real physical data (frame / mass / stages / family /
# staging), instead of handing back an empty name-only wizard.
# ---------------------------------------------------------------------------

_SEEDED_MANIFEST = """\
schema_version:
  major: 2
  minor: 0
meta:
  id: seeded_demo
  display_name: Seeded Demo
  family: anti_tank_atgm
geometry:
  length_m: 1.5
  diameter_m: 0.16
  wall_thickness_m: 0.003
  fin_config_type: X
  fin_location_kind: tail
  wing_set:
    count: 4
    root_chord_m: 0.151
    tip_chord_m: 0.14
    span_m: 0.231
    sweep_deg: 0.0
    position_from_nose_m: 0.5
    incidence_deg: 0.0
    aero_active: false
mass:
  mass_dry_kg: 40.0
  mass_propellant_kg: 12.0
  cg_dry_body_m: [0.8, 0.0, 0.0]
  cg_propellant_body_m: [0.85, 0.0, 0.0]
  inertia_dry:
    Ixx: 0.05
    Iyy: 6.0
    Izz: 6.0
  inertia_full:
    Ixx: 0.06
    Iyy: 6.6
    Izz: 6.6
aero:
  enable_high_mach_corrections: false
  reference_diameter_m: 0.12
  damping_units: per_degree
  sideslip_angle_policy: axial_yaw_plane
  ca_angle_policy: pitch_plane_alpha
stages:
  - stage_id: boost
    role: boost
    separation_mode: cold
    propellant: solid
    mass:
      mass_dry_kg: 40.0
      mass_propellant_kg: 12.0
    solid:
      thrust_curve_csv: thrust_curve.csv
      nozzle_exit_area_m2: 0.0012
"""


@pytest.fixture()
def seeded_catalog_root(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "rocket_models"
    rocket = root / "seeded_demo"
    rocket.mkdir(parents=True)
    (rocket / "rocket_properties.yaml").write_text(_SEEDED_MANIFEST, encoding="utf-8")
    (rocket / "thrust_curve.csv").write_text(
        "Time [second],Thrust [N],mdot [kg/s]\n"
        "0.0,0,0.0\n"
        "0.5,1000,0.4\n"
        "1.0,1000,0.4\n"
        "1.5,0,0.0\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("JIHAD_CATALOG_PATH", str(root))
    monkeypatch.delenv("JIHAD_CATALOG_STRICT", raising=False)
    return root


def test_catalog_fork_seeds_editable_physical_data(seeded_catalog_root: Path) -> None:  # noqa: ARG001
    # The UI fork sends only a name — no draftPatch. The new variant must
    # still arrive pre-populated with the catalog rocket's real, editable data.
    body = vehicles.VehicleForkRequest.model_validate(
        {
            "sourceType": "catalog-rocket",
            "rocketId": "seeded_demo",
            "name": "Seeded Variant",
        }
    )

    rec = vehicles.fork_vehicle(body, actor="alice")

    draft = rec.draft
    assert draft.source == "clone"
    assert draft.clone_source == "seeded_demo"
    assert draft.family == "anti_tank_atgm"
    assert draft.mission_class == "single-stage"

    assert draft.frame is not None
    assert draft.frame.length_m == 1.5
    assert draft.frame.diameter_m == 0.16
    assert draft.frame.wall_thickness_mm == pytest.approx(3.0)
    assert draft.frame.wing_set is not None
    assert draft.frame.wing_set.root_chord_m == pytest.approx(0.151)
    assert draft.frame.wing_set.span_m == pytest.approx(0.231)
    assert draft.frame.wing_set.aero_active is False

    assert draft.mass_properties is not None
    assert draft.mass_properties.wet.mass_kg == pytest.approx(52.0)
    assert draft.mass_properties.dry.mass_kg == pytest.approx(40.0)
    # cg_propellant_body_m is the propellant centroid, not the wet-vehicle CG.
    assert draft.mass_properties.wet.cg_x_m == pytest.approx(
        (40.0 * 0.8 + 12.0 * 0.85) / 52.0
    )
    assert draft.mass_properties.dry.inertia_kgm2 == (0.05, 6.0, 6.0)

    assert len(draft.stages) == 1
    assert draft.stages[0].role == "boost"
    assert draft.stages[0].propulsion is not None
    assert draft.stages[0].propulsion.kind == "solid"
    assert draft.stages[0].propulsion.propulsion_mode == "curve"
    assert draft.stages[0].propulsion.thrust_curve_ref == "seeded_demo/thrust_curve.csv"
    assert draft.stages[0].propulsion.dry_mass_kg == pytest.approx(40.0)
    assert draft.stages[0].propulsion.propellant_mass_kg == pytest.approx(12.0)
    assert draft.stages[0].propulsion.solid is not None
    assert draft.stages[0].propulsion.solid.burn_time_s == pytest.approx(1.5)
    assert draft.stages[0].propulsion.solid.nominal_thrust_N > 0.0
    assert draft.stages[0].propulsion.solid.nozzle_exit_area_m2 == pytest.approx(0.0012)
    assert draft.aerodynamics is not None
    assert draft.aerodynamics.preset == "tactical-tail"
    assert draft.aerodynamics.reference_diameter_m == pytest.approx(0.12)
    assert draft.aerodynamics.damping_units == "per_degree"
    assert draft.aerodynamics.sideslip_angle_policy == "axial_yaw_plane"
    assert draft.aerodynamics.ca_angle_policy == "pitch_plane_alpha"
    assert draft.aerodynamics.enable_high_mach_corrections is False
    assert draft.aerodynamics.spin_body_diameter_m == pytest.approx(0.16)
    assert draft.thermal is not None
    assert draft.thermal.enable_ablation is False
    assert draft.stages[0].separation_mode == "cold"
    assert draft.stages[0].fin_config == "X"


def test_catalog_fork_patch_overrides_seeded_data(seeded_catalog_root: Path) -> None:  # noqa: ARG001
    # An operator patch still wins over the seeded catalog values.
    body = vehicles.VehicleForkRequest.model_validate(
        {
            "sourceType": "catalog-rocket",
            "rocketId": "seeded_demo",
            "name": "Stretched Variant",
            "draftPatch": {"frame": {"lengthM": 2.4}},
        }
    )

    rec = vehicles.fork_vehicle(body, actor="alice")

    assert rec.draft.frame is not None
    assert rec.draft.frame.length_m == 2.4
    # Sibling seeded fields survive the partial nested patch (Rule #71 deep merge).
    assert rec.draft.frame.diameter_m == 0.16
    assert rec.draft.family == "anti_tank_atgm"


def test_catalog_baseline_endpoint_is_the_same_projection_as_fork(
    client: TestClient,
    seeded_catalog_root: Path,  # noqa: ARG001
) -> None:
    """An untouched fork and its comparison baseline share one converter."""
    baseline_response = client.get(
        "/api/vehicles/catalog/seeded_demo/draft-seed"
    )
    assert baseline_response.status_code == 200, baseline_response.text

    fork_response = client.post(
        "/api/vehicles/fork",
        json={
            "sourceType": "catalog-rocket",
            "rocketId": "seeded_demo",
            "name": "Seeded Demo",
            "draftPatch": {},
        },
    )
    assert fork_response.status_code == 201, fork_response.text

    baseline = baseline_response.json()
    fork = fork_response.json()["draft"]
    for draft in (baseline, fork):
        draft.pop("createdAt", None)
        draft.pop("lastEditedAt", None)
        draft.pop("visitedPages", None)
        lineage = draft.get("physicsLineage")
        if isinstance(lineage, dict):
            lineage.pop("recordedAt", None)
    assert fork == baseline


def test_catalog_baseline_endpoint_rejects_missing_rocket(client: TestClient) -> None:
    response = client.get(
        "/api/vehicles/catalog/does-not-exist/draft-seed"
    )
    assert response.status_code == 404
    assert response.json()["detail"]["reason"] == "catalog_rocket_not_found"
