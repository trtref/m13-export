"""Rule #59 self-tests for the Rule #117 catalog-fork identity gate."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_catalog_fork_identity as gate  # noqa: E402


def _catalog(root: Path, rocket_id: str, aero: object) -> None:
    path = root / rocket_id
    path.mkdir(parents=True)
    (path / "rocket_properties.yaml").write_text(
        yaml.safe_dump({"schema_version": "2.0", "aero": aero}),
        encoding="utf-8",
    )


def test_explicit_boolean_policies_pass(tmp_path: Path) -> None:
    _catalog(tmp_path, "on", {"enable_high_mach_corrections": True})
    _catalog(tmp_path, "off", {"enable_high_mach_corrections": False})
    issues, count = gate.catalog_policy_issues(tmp_path)
    assert count == 2
    assert issues == []


def test_missing_policy_fails(tmp_path: Path) -> None:
    _catalog(tmp_path, "missing", {"ca_multiplier": 1.0})
    issues, _ = gate.catalog_policy_issues(tmp_path)
    assert any("explicit boolean" in issue for issue in issues)


@pytest.mark.parametrize("bad_value", [1, "true", None])
def test_non_boolean_policy_fails(tmp_path: Path, bad_value: object) -> None:
    _catalog(tmp_path, "bad", {"enable_high_mach_corrections": bad_value})
    issues, _ = gate.catalog_policy_issues(tmp_path)
    assert any("explicit boolean" in issue for issue in issues)


def test_legacy_policy_name_fails_even_with_new_policy(tmp_path: Path) -> None:
    _catalog(
        tmp_path,
        "legacy",
        {
            "hypersonic_corrections": True,
            "enable_high_mach_corrections": True,
        },
    )
    issues, _ = gate.catalog_policy_issues(tmp_path)
    assert any("legacy" in issue for issue in issues)


def test_catalog_integrator_policy_fails(tmp_path: Path) -> None:
    path = tmp_path / "bad-integrator"
    path.mkdir(parents=True)
    (path / "rocket_properties.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": "2.0",
                "aero": {"enable_high_mach_corrections": True},
                "reference_scenario": {
                    "sim_policy": {"integrator": "rk4"},
                },
            }
        ),
        encoding="utf-8",
    )
    issues, _ = gate.catalog_policy_issues(tmp_path)
    assert any(
        "reference_scenario.sim_policy.integrator is forbidden" in issue
        for issue in issues
    )


@pytest.mark.parametrize(
    "boost",
    [
        {"time_s": [0.0, 1.0]},
        {"pitch_deg": [60.0, 50.0]},
        {"bearing_deg": [10.0, 10.0]},
        {
            "lateral_deviation": {
                "time_s": [0.0, 1.0],
                "pos_cmd_m": [0.0, 1.0],
                "vel_cmd_mps": [0.0, 1.0],
            }
        },
    ],
)
def test_catalog_mission_reference_tables_fail(
    tmp_path: Path, boost: dict[str, object]
) -> None:
    path = tmp_path / "bad-mission-table"
    path.mkdir(parents=True)
    (path / "rocket_properties.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": "2.0",
                "aero": {"enable_high_mach_corrections": True},
                "frg_guidance": {"boost": boost},
            }
        ),
        encoding="utf-8",
    )
    issues, _ = gate.catalog_policy_issues(tmp_path)
    assert any(
        "belong to the generated mission reference package" in issue
        for issue in issues
    )


@pytest.mark.parametrize(
    "key", ["launcher_handoff_policy", "launcherHandoffPolicy"]
)
def test_catalog_launcher_handoff_policy_fails(
    tmp_path: Path, key: str
) -> None:
    path = tmp_path / "bad-launcher-handoff"
    path.mkdir(parents=True)
    (path / "rocket_properties.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": "2.0",
                "aero": {"enable_high_mach_corrections": True},
                "reference_scenario": {
                    "sim_policy": {key: "legacy_gill"},
                },
            }
        ),
        encoding="utf-8",
    )
    issues, _ = gate.catalog_policy_issues(tmp_path)
    assert any(
        "launcher-release numerical handoff is system/operator policy"
        in issue
        for issue in issues
    )


@pytest.mark.parametrize("key", ["integration_frame", "integrationFrame"])
def test_catalog_earth_model_policy_fails(tmp_path: Path, key: str) -> None:
    path = tmp_path / "bad-earth-model"
    path.mkdir(parents=True)
    (path / "rocket_properties.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": "2.0",
                "aero": {"enable_high_mach_corrections": True},
                "reference_scenario": {"sim_policy": {key: "flat_ned"}},
            }
        ),
        encoding="utf-8",
    )
    issues, _ = gate.catalog_policy_issues(tmp_path)
    assert any(
        "Earth-model integration frame is system/operator policy" in issue
        for issue in issues
    )


@pytest.mark.parametrize(
    ("key", "value", "policy_name"),
    [
        ("enable_coriolis_force", True, "Coriolis-force activation"),
        ("enableCoriolisForce", True, "Coriolis-force activation"),
        (
            "enable_centrifugal_force",
            True,
            "centrifugal-force activation",
        ),
        (
            "enableCentrifugalForce",
            True,
            "centrifugal-force activation",
        ),
    ],
)
def test_catalog_earth_rotation_force_policy_fails(
    tmp_path: Path,
    key: str,
    value: bool,
    policy_name: str,
) -> None:
    path = tmp_path / "bad-earth-rotation-force"
    path.mkdir(parents=True)
    (path / "rocket_properties.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": "2.0",
                "aero": {"enable_high_mach_corrections": True},
                "reference_scenario": {"sim_policy": {key: value}},
            }
        ),
        encoding="utf-8",
    )
    issues, _ = gate.catalog_policy_issues(tmp_path)
    assert any(
        f"{policy_name} is system/operator policy" in issue
        for issue in issues
    )


@pytest.mark.parametrize(
    "key", ["round_earth_gravity_model", "roundEarthGravityModel"]
)
def test_catalog_round_earth_gravity_policy_fails(
    tmp_path: Path, key: str
) -> None:
    path = tmp_path / "bad-round-earth-gravity"
    path.mkdir(parents=True)
    (path / "rocket_properties.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": "2.0",
                "aero": {"enable_high_mach_corrections": True},
                "reference_scenario": {
                    "sim_policy": {key: "firing_frame_j2"}
                },
            }
        ),
        encoding="utf-8",
    )
    issues, _ = gate.catalog_policy_issues(tmp_path)
    assert any(
        "round-Earth gravity convention is system/operator policy" in issue
        for issue in issues
    )


def test_empty_catalog_root_fails_loudly(tmp_path: Path) -> None:
    issues, count = gate.catalog_policy_issues(tmp_path)
    assert count == 0
    assert issues == [f"no root rocket catalogs found under {tmp_path}"]


def test_exact_request_comparison_has_no_exemptions() -> None:
    reference = {"preset": "Qabthah1", "geometry_override": None}
    forked = {"preset": "Qabthah1", "geometry_override": {"length_m": 1.094}}
    assert gate.exact_request_difference(reference, forked) == [
        "geometry_override"
    ]


def test_authored_atmosphere_profile_discovery_is_explicit_only() -> None:
    assert (
        gate.authored_atmosphere_profile_id(
            {
                "reference_scenario": {
                    "environment": {
                        "atmosphere": "isa",
                        "atmosphere_profile_id": " raj_v4_bl5t1_legacy ",
                    }
                }
            }
        )
        == "raj_v4_bl5t1_legacy"
    )
    assert (
        gate.authored_atmosphere_profile_id(
            {"reference_scenario": {"environment": {"atmosphere": "isa"}}}
        )
        is None
    )


def test_authored_catalog_target_pose_is_exact_ned_not_geodetic() -> None:
    assert gate.authored_catalog_target_pose(
        {
            "recommended_mission": {
                "target": {
                    "range_m": 3500.0,
                    "cross_m": 25.0,
                    "altitude_m": 10.0,
                }
            }
        }
    ) == {
        "position_ned": [3500.0, 25.0, -10.0],
        "velocity_ned": [0.0, 0.0, 0.0],
        "acceleration_ned": [0.0, 0.0, 0.0],
        "moving": False,
        "maneuver_kind": "constant",
        "maneuver_freq_rad_s": 0.0,
    }
    assert (
        gate.authored_catalog_target_pose(
            {"recommended_mission": {"target": {"range_m": 3500.0}}}
        )
        is None
    )


def test_complete_catalog_without_explicit_target_fails() -> None:
    issue = gate.runnable_catalog_target_issue(
        "missing-target",
        completeness_ok=True,
        authored_target_pose=None,
    )
    assert issue is not None
    assert "no explicit recommended_mission.target NED coordinate" in issue
    assert (
        gate.runnable_catalog_target_issue(
            "incomplete-reference",
            completeness_ok=False,
            authored_target_pose=None,
        )
        is None
    )


def test_source_contract_reports_missing_token(tmp_path: Path) -> None:
    for relative in gate.SOURCE_CONTRACTS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("// intentionally empty", encoding="utf-8")
    issues = gate.source_contract_issues(tmp_path)
    assert issues
    assert any("high-mach-policy-key" in issue for issue in issues)


def test_source_contract_rejects_catalog_table_consumer(tmp_path: Path) -> None:
    for relative in gate.SOURCE_CONTRACTS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "\n".join(gate.SOURCE_CONTRACTS[relative]),
            encoding="utf-8",
        )
    forbidden_path = tmp_path / "web/src/composers/gncSpecToDraft.ts"
    forbidden_path.parent.mkdir(parents=True, exist_ok=True)
    forbidden_path.write_text(
        "guidanceTuning.pitch_program_schedule_s\n",
        encoding="utf-8",
    )
    issues = gate.source_contract_issues(tmp_path)
    assert any(
        "forbidden Rule #117 catalog-table consumer" in issue
        for issue in issues
    )


def test_source_contract_rejects_second_manual_table_authority(
    tmp_path: Path,
) -> None:
    for relative in gate.SOURCE_CONTRACTS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "\n".join(gate.SOURCE_CONTRACTS[relative]),
            encoding="utf-8",
        )
    for relative in gate.SOURCE_FORBIDDEN_TOKENS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("// clean", encoding="utf-8")
    forbidden_path = (
        tmp_path / "web/src/components/gnc/FrgGainScheduleCard.vue"
    )
    forbidden_path.write_text(
        '<details data-testid="frg-boost-editor"></details>',
        encoding="utf-8",
    )
    issues = gate.source_contract_issues(tmp_path)
    assert any("frg-boost-editor" in issue for issue in issues)


def test_live_repo_smoke_is_clean() -> None:
    result = gate.run_audit()
    assert result["issues"] == [], result["issues"]
    assert result["summary"]["catalog_policies"] >= 1
    assert result["summary"]["complete_runtime_catalogs"] >= 1
    assert (
        result["summary"]["signed_binding_catalogs"]
        == result["summary"]["catalog_policies"]
    )
    assert result["summary"]["authored_atmosphere_profiles"] >= 1
    assert result["summary"]["authored_target_poses"] >= 1
    assert result["summary"]["exemptions"] == 0
