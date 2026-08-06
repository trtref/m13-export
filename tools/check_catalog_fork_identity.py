#!/usr/bin/env python3
"""Rule #117 gate: a no-edit catalog fork must preserve effective physics.

The gate has three independent layers:

* every root rocket catalog explicitly authors the high-Mach policy;
* no rocket catalog authors system/operator integration policy (numerical
  integrator, Earth-model frame, or round-Earth gravity convention);
* no rocket catalog stores mission-generated tetac/psic/zm reference tables;
* every catalog-authored atmosphere profile survives the catalog scenario
  compiler and reaches the runtime payload unchanged;
* the public UI/wire path keeps the policy and authoritative target visible;
* every complete catalog compiles an exact-equal ``RunRequest`` in locked
  reference and freshly-forked modes.
* every catalog VehicleDraft seed remains inheritance-only through the
  signed-vehicle binder, including callers that materialise the full seed.

There is intentionally no waiver list. A fork is copy-on-write: before the
first operator edit, identity/provenance may differ but executable physics may
not. Any new request field is automatically covered because the comparison is
the complete Pydantic ``model_dump`` rather than a hand-maintained field list.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parent.parent
CATALOG_ROOT = ROOT / "web" / "public" / "data" / "rocket_models"

SOURCE_CONTRACTS = {
    "core_cpp/include/jihad/sim/simulator.hpp": (
        "IntegratorKind integrator_kind = IntegratorKind::Rk4",
    ),
    "py_glue/m13_py/server/integrator_policy.py": (
        "DEFAULT_SIM_INTEGRATOR",
        '"rk4"',
    ),
    "py_glue/m13_py/server/earth_model_policy.py": (
        "DEFAULT_INTEGRATION_FRAME",
        '"ecef"',
        "DEFAULT_ROUND_EARTH_GRAVITY_MODEL",
        '"firing_frame_j2"',
    ),
    "web/src/types/sim.ts": (
        "DEFAULT_SIM_INTEGRATOR",
        "'rk4'",
        "DEFAULT_ROUND_EARTH_GRAVITY_MODEL",
        "'firing_frame_j2'",
    ),
    "web/src/types/simulationScenario.ts": (
        "DEFAULT_INTEGRATION_FRAME",
        "'ecef'",
    ),
    "py_glue/m13_py/server/schemas.py": (
        "DEFAULT_INTEGRATION_FRAME",
        "integration_frame: IntegrationFrameId",
        "_resolve_null_integration_frame",
        "round_earth_gravity_model",
    ),
    "py_glue/m13_py/server/scenario_run_builder.py": (
        "_is_unmodified_catalog_fork",
        "_apply_catalog_vehicle_policy",
        "_apply_environment_draft",
        '"atmosphere_profile_id"',
        "DEFAULT_INTEGRATION_FRAME",
    ),
    "py_glue/m13_py/server/missions_inner_types.py": (
        '"raj_v4_bl5t1_legacy"',
    ),
    "web/src/api/sim.ts": (
        "effectiveIntegrationFrame",
        "DEFAULT_ROUND_EARTH_GRAVITY_MODEL",
        "round_earth_gravity_model",
    ),
    "web/src/stores/useScenarioStore.ts": (
        "missionDraft.integrationFrame =",
        "DEFAULT_INTEGRATION_FRAME",
        "draftPatch: customizedForFork",
        "? {}",
    ),
    "web/src/views/stage2/Page25TargetDetails.vue": (
        "() => mission.draft.integrationFrame ?? DEFAULT_INTEGRATION_FRAME",
    ),
    "web/src/stores/useGncLiveComparison.ts": (
        "integrator: DEFAULT_SIM_INTEGRATOR",
    ),
    "shared/schemas/universal_spec_v2.json": (
        '"enable_high_mach_corrections"',
    ),
    "py_glue/m13_py/server/catalog_scenarios.py": (
        '"enable_high_mach_corrections"',
        '"targetPose"',
    ),
    "py_glue/m13_py/server/_run_vehicle_binding.py": (
        "_SIGNED_DRAFT_BOUND_FIELDS",
        "_catalog_baseline_for_signed_draft",
        "Untouched catalog physics",
    ),
    "py_glue/m13_py/server/vehicles.py": (
        "_catalog_rocket_draft_seed",
        "nozzle_exit_pressure_pa",
        "nozzle_exit_station_from_nose_m",
    ),
    "web/src/composers/vehicleRecordToDraft.ts": (
        "finSetId: hasEither",
    ),
    "web/src/composers/loadCatalogPropulsion.ts": (
        "impulse / burn",
        "dual_thrust: solidInput.dual_thrust ?? false",
    ),
    "web/src/views/stage1/Page17Aerodynamics.vue": (
        'data-testid="high-mach-policy-key"',
        "enable_high_mach_corrections",
        'data-testid="high-mach-policy-source"',
    ),
    "web/src/composers/buildTargetPoseForRun.ts": (
        "missionTargetPose",
    ),
    "web/src/composers/missionRecordToDraft.ts": (
        "targetPoseFromRecord",
        "positionNed",
        "targetPose: targetPoseFromRecord",
    ),
}

SOURCE_FORBIDDEN_TOKENS = {
    # Mission tables are not part of the catalog schema/projection. Keeping
    # these negative contracts prevents a future change from passing the YAML
    # check while quietly reintroducing a catalog consumer.
    "py_glue/m13_py/server/rockets.py": (
        "pitch_program_schedule_s: Optional[List[float]]",
        "pitch_program_schedule_deg: Optional[List[float]]",
        "pitch_program_bearing_schedule_deg: Optional[List[float]]",
        'guidance_tuning_raw.get("pitch_program_schedule_s")',
        'guidance_tuning_raw.get("pitch_program_schedule_deg")',
        'guidance_tuning_raw.get("pitch_program_bearing_schedule_deg")',
    ),
    "web/src/composers/gncSpecToDraft.ts": (
        "guidanceTuning.pitch_program_schedule_s",
        "guidanceTuning.pitch_program_schedule_deg",
        "guidanceTuning.pitch_program_bearing_schedule_deg",
    ),
    "web/src/components/gnc/FrgGainScheduleCard.vue": (
        'data-testid="frg-boost-editor"',
        "function updateBoost(",
        "Boost guidance reference (manual override)",
    ),
}


def _exact_key_paths(value: Any, key: str, prefix: str = "") -> list[str]:
    paths: list[str] = []
    if isinstance(value, dict):
        for child_key, child in value.items():
            child_path = f"{prefix}.{child_key}" if prefix else str(child_key)
            if child_key == key:
                paths.append(child_path)
            paths.extend(_exact_key_paths(child, key, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            paths.extend(_exact_key_paths(child, key, f"{prefix}[{index}]"))
    return paths


def catalog_policy_issues(catalog_root: Path) -> tuple[list[str], int]:
    issues: list[str] = []
    catalogs = sorted(catalog_root.glob("*/rocket_properties.yaml"))
    if not catalogs:
        return [f"no root rocket catalogs found under {catalog_root}"], 0

    for path in catalogs:
        rel = path.relative_to(catalog_root).as_posix()
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            issues.append(f"{rel}: unreadable YAML: {exc}")
            continue
        if not isinstance(raw, dict):
            issues.append(f"{rel}: catalog root must be a mapping")
            continue
        for forbidden_key, policy_name in (
            ("integrator", "numerical integration"),
            ("integration_frame", "Earth-model integration frame"),
            ("integrationFrame", "Earth-model integration frame"),
            ("round_earth_gravity_model", "round-Earth gravity convention"),
            ("roundEarthGravityModel", "round-Earth gravity convention"),
            ("enable_coriolis_force", "Coriolis-force activation"),
            ("enableCoriolisForce", "Coriolis-force activation"),
            ("enable_centrifugal_force", "centrifugal-force activation"),
            ("enableCentrifugalForce", "centrifugal-force activation"),
            ("launcher_handoff_policy", "launcher-release numerical handoff"),
            ("launcherHandoffPolicy", "launcher-release numerical handoff"),
        ):
            for key_path in _exact_key_paths(raw, forbidden_key):
                issues.append(
                    f"{rel}: catalog key {key_path} is forbidden; "
                    f"{policy_name} is system/operator policy"
                )
        aero = raw.get("aero")
        if not isinstance(aero, dict):
            issues.append(f"{rel}: missing mapping aero")
            continue
        if "hypersonic_corrections" in aero:
            issues.append(
                f"{rel}: legacy aero.hypersonic_corrections is forbidden; "
                "use aero.enable_high_mach_corrections"
            )
        value = aero.get("enable_high_mach_corrections")
        if not isinstance(value, bool):
            issues.append(
                f"{rel}: aero.enable_high_mach_corrections must be an "
                f"explicit boolean, got {value!r}"
            )
        frg_guidance = raw.get("frg_guidance")
        if isinstance(frg_guidance, dict):
            boost = frg_guidance.get("boost")
            if isinstance(boost, dict):
                for key in (
                    "time_s",
                    "pitch_deg",
                    "bearing_deg",
                    "lateral_deviation",
                ):
                    if key in boost:
                        issues.append(
                            f"{rel}: catalog key frg_guidance.boost.{key} is "
                            "forbidden; tetac/psic/zm belong to the generated "
                            "mission reference package"
                        )
        recommended = raw.get("recommended_gnc")
        if isinstance(recommended, dict):
            guidance_tuning = recommended.get("guidance_tuning")
            if isinstance(guidance_tuning, dict):
                for key in (
                    "pitch_program_schedule_s",
                    "pitch_program_schedule_deg",
                    "pitch_program_bearing_schedule_deg",
                ):
                    if key in guidance_tuning:
                        issues.append(
                            f"{rel}: catalog key recommended_gnc."
                            f"guidance_tuning.{key} is forbidden; mission "
                            "reference tables are runtime package data"
                        )
    return issues, len(catalogs)


def source_contract_issues(source_root: Path) -> list[str]:
    issues: list[str] = []
    for relative, tokens in SOURCE_CONTRACTS.items():
        path = source_root / relative
        if not path.is_file():
            issues.append(f"source contract file missing: {relative}")
            continue
        text = path.read_text(encoding="utf-8")
        for token in tokens:
            if token not in text:
                issues.append(f"{relative}: missing Rule #117 token {token!r}")
    for relative, tokens in SOURCE_FORBIDDEN_TOKENS.items():
        path = source_root / relative
        if not path.is_file():
            issues.append(f"source contract file missing: {relative}")
            continue
        text = path.read_text(encoding="utf-8")
        for token in tokens:
            if token in text:
                issues.append(
                    f"{relative}: forbidden Rule #117 catalog-table consumer "
                    f"token {token!r}"
                )
    return issues


def exact_request_difference(
    reference: dict[str, Any], forked: dict[str, Any]
) -> list[str]:
    """Return every differing top-level field; no physics exemptions exist."""

    keys = sorted(set(reference) | set(forked))
    return [key for key in keys if reference.get(key) != forked.get(key)]


def authored_atmosphere_profile_id(raw: Any) -> str | None:
    """Return an explicitly authored reference profile, never a derived one."""

    if not isinstance(raw, dict):
        return None
    reference = raw.get("reference_scenario")
    if not isinstance(reference, dict):
        return None
    environment = reference.get("environment")
    if not isinstance(environment, dict):
        return None
    profile_id = environment.get("atmosphere_profile_id")
    return (
        profile_id.strip()
        if isinstance(profile_id, str) and profile_id.strip()
        else None
    )


def authored_catalog_target_pose(raw: Any) -> dict[str, Any] | None:
    """Build the exact launch-frame pose authored by recommended_mission."""

    if not isinstance(raw, dict):
        return None
    recommended = raw.get("recommended_mission")
    if not isinstance(recommended, dict):
        return None
    target = recommended.get("target")
    if not isinstance(target, dict):
        return None
    exact = target.get("position_ned_m")
    if isinstance(exact, list) and len(exact) == 3:
        if all(
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(float(value))
            for value in exact
        ):
            return {
                "position_ned": [float(value) for value in exact],
                "velocity_ned": [0.0, 0.0, 0.0],
                "acceleration_ned": [0.0, 0.0, 0.0],
                "moving": False,
                "maneuver_kind": "constant",
                "maneuver_freq_rad_s": 0.0,
            }
    values: list[float] = []
    for field in ("range_m", "cross_m", "altitude_m"):
        value = target.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        number = float(value)
        if not math.isfinite(number):
            return None
        values.append(number)
    launch = recommended.get("launch")
    azimuth_deg = 0.0
    if isinstance(launch, dict):
        azimuth = launch.get("azimuth_deg")
        if (
            not isinstance(azimuth, bool)
            and isinstance(azimuth, (int, float))
            and math.isfinite(float(azimuth))
        ):
            azimuth_deg = float(azimuth)
    azimuth_rad = math.radians(azimuth_deg)
    north = values[0] * math.cos(azimuth_rad) - values[1] * math.sin(azimuth_rad)
    east = values[0] * math.sin(azimuth_rad) + values[1] * math.cos(azimuth_rad)
    return {
        "position_ned": [north, east, -values[2]],
        "velocity_ned": [0.0, 0.0, 0.0],
        "acceleration_ned": [0.0, 0.0, 0.0],
        "moving": False,
        "maneuver_kind": "constant",
        "maneuver_freq_rad_s": 0.0,
    }


def canonical_target_pose(value: Any) -> dict[str, Any] | None:
    """Normalize persistence/runtime default expansion before comparison."""

    if not isinstance(value, dict):
        return None
    output: dict[str, Any] = {}
    for field in ("position_ned", "velocity_ned", "acceleration_ned"):
        vector = value.get(field)
        if not isinstance(vector, list) or len(vector) != 3:
            return None
        output[field] = vector
    moving = value.get("moving", False)
    if not isinstance(moving, bool):
        return None
    output["moving"] = moving
    output["maneuver_kind"] = value.get("maneuver_kind", "constant")
    output["maneuver_freq_rad_s"] = value.get("maneuver_freq_rad_s", 0.0)
    return output


def runnable_catalog_target_issue(
    rocket_id: str,
    *,
    completeness_ok: bool,
    authored_target_pose: dict[str, Any] | None,
) -> str | None:
    """A runnable reference must own an explicit coordinate, never derive one."""

    if completeness_ok and authored_target_pose is None:
        return (
            f"{rocket_id}: complete catalog reference has no explicit "
            "recommended_mission.target NED coordinate"
        )
    return None


def runtime_fork_identity_issues() -> tuple[
    list[str], list[str], list[str], list[str], list[str]
]:
    """Compile all complete catalogs through the production request builder."""

    py_glue = ROOT / "py_glue"
    if str(py_glue) not in sys.path:
        sys.path.insert(0, str(py_glue))

    from m13_py.server import catalog_scenarios, scenario_run_builder
    from m13_py.server._run_vehicle_binding import (
        _SIGNED_DRAFT_BOUND_FIELDS,
        _apply_draft_to_request,
        apply_signed_vehicle_to_request,
    )
    from m13_py.server.schemas import RunRequest
    from m13_py.server.vehicles import _catalog_rocket_draft_seed

    manifest = json.loads(
        (CATALOG_ROOT / "catalog_manifest.json").read_text(encoding="utf-8")
    )
    rockets = manifest.get("rockets")
    if not isinstance(rockets, dict):
        return ["catalog manifest rockets must be a mapping"], [], [], [], []

    issues: list[str] = []
    checked: list[str] = []
    atmosphere_checked: list[str] = []
    target_checked: list[str] = []
    signed_binding_checked: list[str] = []
    for rocket_id in sorted(rockets):
        catalog_path = CATALOG_ROOT / rocket_id / "rocket_properties.yaml"
        try:
            catalog_raw = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            issues.append(f"{rocket_id}: atmosphere audit cannot read catalog: {exc}")
            continue
        authored_profile = authored_atmosphere_profile_id(catalog_raw)
        authored_target_pose = authored_catalog_target_pose(catalog_raw)

        # Direct /api/runs path: a signed VehicleRecord contains a complete
        # editable draft, but an untouched catalog clone must still inherit
        # physics from preset. Exercise both a clean caller and the historical
        # UI shape that materialised the complete signed seed.
        try:
            catalog_draft = _catalog_rocket_draft_seed(
                rocket_id, f"{rocket_id} Rule 117 audit"
            )
            neutral_request = RunRequest(
                integration_frame="flat_ned",
                preset=rocket_id,
                vehicle_id=f"rule117-{rocket_id}",
            )
            clean_bound = apply_signed_vehicle_to_request(
                neutral_request, catalog_draft
            )
            materialised_request = _apply_draft_to_request(
                neutral_request, catalog_draft
            )
            materialised_bound = apply_signed_vehicle_to_request(
                materialised_request, catalog_draft
            )
            for label, bound in (
                ("clean", clean_bound),
                ("materialised", materialised_bound),
            ):
                changed_fields = [
                    field
                    for field in _SIGNED_DRAFT_BOUND_FIELDS
                    if getattr(bound, field) != getattr(neutral_request, field)
                ]
                if changed_fields:
                    issues.append(
                        f"{rocket_id}: signed {label} no-edit fork "
                        "materialises RunRequest fields: "
                        + ", ".join(changed_fields)
                    )
            signed_binding_checked.append(rocket_id)
        except Exception as exc:  # allow-silent-except: appended issue makes the gate fail closed (J-AUTH-SECURITY-CLOSURE)
            issues.append(
                f"{rocket_id}: signed no-edit binding audit failed: "
                f"{type(exc).__name__}: {exc}"
            )

        reference = catalog_scenarios.build_catalog_scenario(
            rocket_id,
            catalog_scenarios.CatalogScenarioCreate(mode="reference"),
        )
        completeness_ok = bool(
            reference.catalog_completeness is not None
            and reference.catalog_completeness.ok
        )
        missing_target_issue = runnable_catalog_target_issue(
            rocket_id,
            completeness_ok=completeness_ok,
            authored_target_pose=authored_target_pose,
        )
        if missing_target_issue is not None:
            issues.append(missing_target_issue)
        if authored_profile is not None or authored_target_pose is not None:
            compiled_payload = scenario_run_builder._catalog_native_payload(
                reference, enforce_completeness=False
            )
        else:
            compiled_payload = {}
        if authored_profile is not None:
            atmosphere_checked.append(rocket_id)
            projected_environment = (
                reference.mission_draft.get("environment")
                if isinstance(reference.mission_draft, dict)
                else None
            )
            projected_profile = (
                projected_environment.get("atmosphereProfileId")
                if isinstance(projected_environment, dict)
                else None
            )
            if projected_profile != authored_profile:
                issues.append(
                    f"{rocket_id}: catalog atmosphere {authored_profile!r} "
                    f"projected as {projected_profile!r}"
                )
            compiled_profile = compiled_payload.get("atmosphere_profile_id")
            if compiled_profile != authored_profile:
                issues.append(
                    f"{rocket_id}: catalog atmosphere {authored_profile!r} "
                    f"reached runtime payload as {compiled_profile!r}"
                )
        if authored_target_pose is not None:
            target_checked.append(rocket_id)
            projected_pose = (
                reference.mission_draft.get("targetPose")
                if isinstance(reference.mission_draft, dict)
                else None
            )
            if canonical_target_pose(projected_pose) != authored_target_pose:
                issues.append(
                    f"{rocket_id}: catalog target pose {authored_target_pose!r} "
                    f"projected as {projected_pose!r}"
                )
            compiled_pose = compiled_payload.get("target_pose")
            if canonical_target_pose(compiled_pose) != authored_target_pose:
                issues.append(
                    f"{rocket_id}: catalog target pose {authored_target_pose!r} "
                    f"reached runtime payload as {compiled_pose!r}"
                )
        if not completeness_ok:
            continue
        checked.append(rocket_id)
        try:
            forked = catalog_scenarios.build_catalog_scenario(
                rocket_id,
                catalog_scenarios.CatalogScenarioCreate(mode="customize"),
            )
            reference_request = scenario_run_builder.build_run_request(
                reference
            ).model_dump(mode="json")
            forked_request = scenario_run_builder.build_run_request(
                forked
            ).model_dump(mode="json")
        except Exception as exc:  # allow-silent-except: appended issue makes the gate fail closed (J-AUTH-SECURITY-CLOSURE)
            issues.append(
                f"{rocket_id}: complete catalog fork cannot compile: "
                f"{type(exc).__name__}: {exc}"
            )
            continue
        differences = exact_request_difference(reference_request, forked_request)
        if differences:
            issues.append(
                f"{rocket_id}: no-edit fork changes RunRequest fields: "
                + ", ".join(differences)
            )
    if not checked:
        issues.append("no complete catalog scenarios were checked")
    if not signed_binding_checked:
        issues.append("no signed catalog bindings were checked")
    return (
        issues,
        checked,
        atmosphere_checked,
        target_checked,
        signed_binding_checked,
    )


def run_audit(
    *,
    catalog_root: Path = CATALOG_ROOT,
    source_root: Path = ROOT,
    check_sources: bool = True,
    check_runtime: bool = True,
) -> dict[str, Any]:
    issues, catalog_count = catalog_policy_issues(catalog_root)
    if check_sources:
        issues.extend(source_contract_issues(source_root))
    runtime_checked: list[str] = []
    atmosphere_checked: list[str] = []
    target_checked: list[str] = []
    signed_binding_checked: list[str] = []
    if check_runtime:
        (
            runtime_issues,
            runtime_checked,
            atmosphere_checked,
            target_checked,
            signed_binding_checked,
        ) = runtime_fork_identity_issues()
        issues.extend(runtime_issues)
    return {
        "issues": issues,
        "summary": {
            "catalog_policies": catalog_count,
            "complete_runtime_catalogs": len(runtime_checked),
            "runtime_catalog_ids": runtime_checked,
            "authored_atmosphere_profiles": len(atmosphere_checked),
            "atmosphere_catalog_ids": atmosphere_checked,
            "authored_target_poses": len(target_checked),
            "target_catalog_ids": target_checked,
            "signed_binding_catalogs": len(signed_binding_checked),
            "signed_binding_catalog_ids": signed_binding_checked,
            "exemptions": 0,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    try:
        result = run_audit()
    except Exception as exc:  # allow-silent-except: stderr plus exit code 2 is the CLI failure contract (J-AUTH-SECURITY-CLOSURE)
        print(f"catalog-fork-identity gate failed to execute: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        summary = result["summary"]
        print(
            "Rule #117 catalog fork identity: "
            f"{summary['catalog_policies']} explicit policies, "
            f"{summary['complete_runtime_catalogs']} complete runtime forks, "
            f"{summary['signed_binding_catalogs']} signed bindings, "
            f"{summary['authored_atmosphere_profiles']} authored atmospheres, "
            f"{summary['authored_target_poses']} authored targets, "
            f"{len(result['issues'])} issue(s)"
        )
        for issue in result["issues"]:
            print(f"  - {issue}")
    return 1 if result["issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
