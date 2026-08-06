#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regenerate the measured Fleet launch-altitude envelope artifact.

Each v3 profile is independently bound to the scoped plant/run sources that
can influence its launch mode, its own catalog model bundle, and its terrain
samples.  Sibling rocket updates and unrelated native/UI edits therefore do
not invalidate the selected profile. Copying a new fingerprint onto old ranges
is never a valid recovery.

Usage::

    PYTHONPATH=py_glue python3 tools/generate_fleet_launch_envelopes.py \
        --write --rocket Qabthah1
    PYTHONPATH=py_glue python3 tools/generate_fleet_launch_envelopes.py \
        --check --rocket Qabthah1

``--write`` runs the canonical simulator sequentially and merges only the
requested profiles after all of them succeed. Omitting ``--rocket`` remains an
explicit full-fleet campaign. ``--check`` is fast and performs no simulation.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from tools import compute_rocket_mission_envelope as mission_envelope  # noqa: E402
from m13_py import fleet_envelope_provenance as envelope_provenance  # noqa: E402


OUTPUT_PATH = ROOT / "data" / "derived" / "fleet_launch_envelopes_v2.json"

# Explicit acceptance roster. Catalog rockets not listed here remain blocked
# until their mission/GNC campaign and two-condition physical measurement are
# complete; the generator never fabricates a range merely because a preset is
# discoverable.
FLEET_ROSTER = (
    "Qabthah1",
    "agm88_lite",
    "aim120_amraam_lite",
    "aim9_lite",
    "bm21_lite",
    "brimstone_lite",
    "dart_lite",
    "lrasm_lite",
    "m180_is_01_v2",
    "patriot_lite",
    "patriot_pac3_lite",
    "rocket_canard_warhead_raj",
    "rocket_tail_single_s",
    "sm2_lite",
    "spice_lite",
    "storm_shadow_lite",
    "tow_lite",
)

_SITE_SPECS: dict[str, dict[str, Any]] = {
    "vandenberg_ground": {
        "launch_site_id": "vandenberg_slc8_terrain_locked",
        "altitude_kind": "ground_site_msl",
        "latitude_deg": 34.57611,
        "longitude_deg": -120.63222,
        "atmosphere_profile_id": "midlat_avg_solaravg",
    },
    "sanaa_ground": {
        "launch_site_id": "sanaa_terrain_locked",
        "altitude_kind": "ground_site_msl",
        "latitude_deg": 15.3694,
        "longitude_deg": 44.191,
        "atmosphere_profile_id": "midlat_avg_solaravg",
    },
    "bl5_ground": {
        "launch_site_id": "bl5_catalog_terrain_locked",
        "altitude_kind": "ground_site_msl",
        "latitude_deg": 15.333333,
        "longitude_deg": 44.183333,
        "atmosphere_profile_id": "raj_v4_bl5t1_legacy",
    },
    "sanaa_air_ground_reference": {
        "launch_site_id": "sanaa_air_release_reference",
        "altitude_kind": "air_release_agl",
        "latitude_deg": 15.3694,
        "longitude_deg": 44.191,
        "atmosphere_profile_id": "midlat_avg_solaravg",
    },
}

_VANDENBERG = (34.57611, -120.63222)
_SANAA = (15.3694, 44.191)
_BL5 = (15.333333, 44.183333)
_SITE_TOLERANCE_DEG = 1e-6
_AIR_RELEASE_FRACTIONS = (0.75, 1.0)
_MAX_ACCEPTANCE_RANGE_FRACTION = 0.90


def _native_build_fingerprint() -> str:
    import m13_py

    fingerprint = getattr(m13_py, "native_fingerprint", None)
    if (
        not isinstance(fingerprint, str)
        or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None
        or m13_py.native_fingerprint_ok is not True
    ):
        raise RuntimeError(
            "the loaded jihad_py module is not fingerprint-matched to the "
            "current native source tree"
        )
    return fingerprint


def _resolve_launch_conditions() -> dict[str, dict[str, Any]]:
    from m13_py.server import elevation

    conditions: dict[str, dict[str, Any]] = {}
    for condition_id, spec in _SITE_SPECS.items():
        terrain = elevation.lookup_elevation(
            float(spec["latitude_deg"]),
            float(spec["longitude_deg"]),
            datum=elevation.VerticalDatum.EGM96_MSL,
        )
        if not terrain.authoritative:
            raise RuntimeError(f"{condition_id}: terrain source is not authoritative")
        conditions[condition_id] = {
            **spec,
            "ground_reference_altitude_msl_m": terrain.height_m,
            "terrain_source": terrain.source,
            "terrain_source_tile": terrain.source_tile,
            "terrain_source_sha256": terrain.source_sha256,
        }
    return conditions


def _same_site(
    latitude_deg: float,
    longitude_deg: float,
    expected: tuple[float, float],
) -> bool:
    return math.isclose(
        latitude_deg, expected[0], rel_tol=0.0, abs_tol=_SITE_TOLERANCE_DEG
    ) and math.isclose(longitude_deg, expected[1], rel_tol=0.0, abs_tol=_SITE_TOLERANCE_DEG)


def _ground_condition_ids(run_request: Any) -> tuple[str, str]:
    """Return the low-altitude reference plus the catalog ground condition."""
    latitude_deg = float(run_request.launch_latitude_deg)
    longitude_deg = float(run_request.launch_longitude_deg)
    if _same_site(latitude_deg, longitude_deg, _BL5):
        catalog_condition = "bl5_ground"
    elif _same_site(latitude_deg, longitude_deg, _SANAA):
        catalog_condition = "sanaa_ground"
    elif _same_site(latitude_deg, longitude_deg, _VANDENBERG):
        # Vandenberg is already the common low condition, so Sanaa supplies the
        # required independent high-altitude slice.
        catalog_condition = "sanaa_ground"
    else:
        raise ValueError(
            "catalog ground launch site has no declared Fleet measurement "
            f"condition: ({latitude_deg}, {longitude_deg})"
        )
    return "vandenberg_ground", catalog_condition


def _catalog_target_range_m(run_request: Any) -> float:
    target = run_request.target_pose
    if target is None or len(target.position_ned) < 2:
        raise ValueError("catalog reference target geometry is unavailable")
    target_range_m = math.hypot(float(target.position_ned[0]), float(target.position_ned[1]))
    if not math.isfinite(target_range_m) or target_range_m <= 0.0:
        raise ValueError("catalog reference target range is invalid")
    return target_range_m


def _measured_slice(
    condition_id: str,
    launch_altitude_m: float,
    measured_reach_m: float,
    sample_count: int,
    catalog_target_range_m: float,
) -> dict[str, Any]:
    values = (launch_altitude_m, measured_reach_m, catalog_target_range_m)
    if not all(math.isfinite(value) for value in values):
        raise ValueError(f"{condition_id}: measurement contains a non-finite value")
    if measured_reach_m <= 0.0 or catalog_target_range_m <= 0.0:
        raise ValueError(f"{condition_id}: measurement range must be positive")
    return {
        "launch_condition_id": condition_id,
        "launch_altitude_m": launch_altitude_m,
        "measured_physical_reach_m": measured_reach_m,
        "max_range_m": min(
            measured_reach_m,
            catalog_target_range_m / _MAX_ACCEPTANCE_RANGE_FRACTION,
        ),
        "sample_count": sample_count,
    }


def _measure_ground_slices(
    client: Any,
    rocket_id: str,
    run_request: Any,
    conditions: dict[str, dict[str, Any]],
    catalog_target_range_m: float,
) -> list[dict[str, Any]]:
    declared_launch = dict(mission_envelope._declared_launch(rocket_id))
    declared_launch["mode"] = "ground"
    context = mission_envelope._declared_measurement_context(rocket_id)
    slices: list[dict[str, Any]] = []
    for condition_id in _ground_condition_ids(run_request):
        condition = conditions[condition_id]
        launch_site = {
            "lat_deg": condition["latitude_deg"],
            "lon_deg": condition["longitude_deg"],
            "alt_m": condition["ground_reference_altitude_msl_m"],
        }
        samples = [
            sample
            for loft_deg in mission_envelope.LOFT_SWEEP_DEG
            if (
                sample := mission_envelope._ballistic(
                    client,
                    rocket_id,
                    loft_deg,
                    declared_launch,
                    initial_duration_s=float(context["duration_s"]),
                    atmosphere_profile_id=str(condition["atmosphere_profile_id"]),
                    launch_site=launch_site,
                )
            )
            is not None
        ]
        if len(samples) < 2:
            raise RuntimeError(
                f"{rocket_id}/{condition_id}: only {len(samples)} valid "
                "ground-impact samples; at least two are required"
            )
        measured_reach_m = max(float(item["downrange_m"]) for item in samples)
        slices.append(
            _measured_slice(
                condition_id,
                float(condition["ground_reference_altitude_msl_m"]),
                measured_reach_m,
                len(samples),
                catalog_target_range_m,
            )
        )
    return sorted(slices, key=lambda item: float(item["launch_altitude_m"]))


def _air_release_altitudes(run_request: Any) -> tuple[float, float]:
    launch_mode = run_request.launch_mode
    catalog_altitude_m = (
        float(launch_mode.carrier_altitude_m)
        if launch_mode is not None
        and getattr(launch_mode, "mode", None) == "air"
        and launch_mode.carrier_altitude_m is not None
        else math.nan
    )
    if not math.isfinite(catalog_altitude_m) or catalog_altitude_m <= 0.0:
        raise ValueError("air-launch catalog reference lacks carrier altitude")
    return tuple(catalog_altitude_m * fraction for fraction in _AIR_RELEASE_FRACTIONS)


def _measure_air_slices(
    client: Any,
    rocket_id: str,
    run_request: Any,
    conditions: dict[str, dict[str, Any]],
    catalog_target_range_m: float,
) -> list[dict[str, Any]]:
    condition_id = "sanaa_air_ground_reference"
    condition = conditions[condition_id]
    launch_site = {
        "lat_deg": condition["latitude_deg"],
        "lon_deg": condition["longitude_deg"],
        "alt_m": condition["ground_reference_altitude_msl_m"],
    }
    family = mission_envelope._family_of(rocket_id)
    regimes = mission_envelope._FAMILY_REGIMES.get(family, mission_envelope._DEFAULT_REGIMES)
    base_launch = dict(mission_envelope._declared_launch(rocket_id))
    base_launch["mode"] = "air"
    slices: list[dict[str, Any]] = []
    for release_altitude_m in _air_release_altitudes(run_request):
        declared_launch = {
            **base_launch,
            "altitude_m": release_altitude_m,
        }
        result = mission_envelope._air_launch_reach(
            client,
            rocket_id,
            family,
            regimes,
            declared_launch=declared_launch,
            atmosphere_profile_id=str(condition["atmosphere_profile_id"]),
            launch_site=launch_site,
        )
        if result is None:
            raise RuntimeError(f"{rocket_id}/{release_altitude_m}m: air-launch measurement failed")
        slices.append(
            _measured_slice(
                condition_id,
                release_altitude_m,
                float(result["max_range_m"]),
                1,
                catalog_target_range_m,
            )
        )
    return slices


def _artifact_shell() -> dict[str, Any]:
    return {
        "schema_version": 3,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "generated_by": "tools/generate_fleet_launch_envelopes.py",
        "selection_policy": (
            "Per rocket, use two deterministic ascending launch conditions: "
            "terrain-verified ground sites for ground launch, or 75% then "
            "100% of the catalog carrier-release AGL altitude for air launch."
        ),
        "range_policy": (
            "Each slice cap is the lesser of empirically demonstrated physical "
            "reach and catalog target range divided by 0.90, so the mandatory "
            "90% cell exceeds neither physical reach nor catalog target scope."
        ),
        "rockets": {},
    }


def _migrate_v2_for_selective_update(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep legacy siblings readable-but-stale while refreshing one profile.

    A v2 profile is never promoted to current evidence by copying a new
    fingerprint onto it.  We retain its original provenance and measurements,
    but deliberately omit the v3 measurement digest so the production loader
    rejects that sibling until it is explicitly re-measured.
    """
    artifact = _artifact_shell()
    artifact["generated_at"] = str(payload.get("generated_at") or artifact["generated_at"])
    legacy_conditions = payload.get("launch_conditions")
    legacy_conditions = legacy_conditions if isinstance(legacy_conditions, dict) else {}
    legacy_rockets = payload.get("rockets")
    legacy_rockets = legacy_rockets if isinstance(legacy_rockets, dict) else {}
    migrated: dict[str, dict[str, Any]] = {}
    for rocket_id, raw_profile in legacy_rockets.items():
        if not isinstance(rocket_id, str) or not isinstance(raw_profile, dict):
            continue
        profile = dict(raw_profile)
        used_condition_ids = {
            str(item.get("launch_condition_id"))
            for item in profile.get("slices", [])
            if isinstance(item, dict) and item.get("launch_condition_id") is not None
        }
        profile.update({
            "profile_schema_version": 0,
            "generated_at": str(payload.get("generated_at") or "unknown"),
            "legacy_native_build_fingerprint": payload.get("native_build_fingerprint"),
            "legacy_source_inputs_sha256": payload.get("source_inputs_sha256"),
            "launch_conditions": {
                condition_id: legacy_conditions[condition_id]
                for condition_id in sorted(used_condition_ids)
                if condition_id in legacy_conditions
            },
        })
        migrated[rocket_id] = profile
    artifact["rockets"] = migrated
    return artifact


def _load_artifact_for_update() -> dict[str, Any]:
    if not OUTPUT_PATH.is_file():
        return _artifact_shell()
    try:
        payload = json.loads(OUTPUT_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"existing Fleet envelope artifact is invalid: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("existing Fleet envelope artifact is not an object")
    if payload.get("schema_version") == 2:
        return _migrate_v2_for_selective_update(payload)
    if payload.get("schema_version") != 3 or not isinstance(payload.get("rockets"), dict):
        raise ValueError("unsupported Fleet launch-altitude envelope schema")
    return payload


def _profile_conditions(
    slices: list[dict[str, Any]],
    conditions: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    condition_ids = sorted({str(item["launch_condition_id"]) for item in slices})
    return {condition_id: conditions[condition_id] for condition_id in condition_ids}


def build_profiles(rocket_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Measure only the requested rockets and return self-contained profiles."""
    from m13_py.server import batch_runs

    native_fingerprint = _native_build_fingerprint()
    conditions = _resolve_launch_conditions()
    client = mission_envelope.make_client()
    profiles: dict[str, dict[str, Any]] = {}
    try:
        for index, rocket_id in enumerate(rocket_ids, 1):
            run_request = batch_runs.build_fleet_catalog_run_request(rocket_id)
            catalog_target_range_m = _catalog_target_range_m(run_request)
            launch_mode = getattr(run_request.launch_mode, "mode", None)
            effective_mode = "air" if launch_mode == "air" else "ground"
            measurement_digest, source_manifest = (
                envelope_provenance.measurement_inputs_sha256(effective_mode)
            )
            bundle_hash = batch_runs._rocket_model_bundle_sha256(rocket_id)
            if effective_mode == "air":
                slices = _measure_air_slices(
                    client,
                    rocket_id,
                    run_request,
                    conditions,
                    catalog_target_range_m,
                )
            else:
                slices = _measure_ground_slices(
                    client,
                    rocket_id,
                    run_request,
                    conditions,
                    catalog_target_range_m,
                )

            # Reject a mixed-generation profile when its exact scoped sources,
            # model bundle, or loaded native module changed during the sweep.
            digest_after, manifest_after = (
                envelope_provenance.measurement_inputs_sha256(effective_mode)
            )
            if digest_after != measurement_digest or manifest_after != source_manifest:
                raise RuntimeError(
                    f"{rocket_id}: measurement sources changed during generation"
                )
            if batch_runs._rocket_model_bundle_sha256(rocket_id) != bundle_hash:
                raise RuntimeError(
                    f"{rocket_id}: rocket model bundle changed during generation"
                )
            if _native_build_fingerprint() != native_fingerprint:
                raise RuntimeError("native build changed during generation")

            profiles[rocket_id] = {
                "profile_schema_version": 1,
                "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                # Informational build identity retained for audit; freshness is
                # decided by the scoped measurement digest below, not ABI-wide
                # header churn.
                "native_build_fingerprint": native_fingerprint,
                "measurement_inputs_sha256": measurement_digest,
                "measurement_source_inputs_sha256": source_manifest,
                "launch_mode": effective_mode,
                "rocket_model_bundle_sha256": bundle_hash,
                "catalog_target_range_m": catalog_target_range_m,
                "launch_conditions": _profile_conditions(slices, conditions),
                "slices": slices,
            }
            reaches = ", ".join(
                f"{float(item['measured_physical_reach_m']) / 1000.0:.3f}km"
                for item in slices
            )
            print(
                f"[{index:02d}/{len(rocket_ids)}] {rocket_id}: "
                f"{effective_mode} {reaches}",
                flush=True,
            )
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            close()
    return profiles


def build_artifact(rocket_ids: list[str]) -> dict[str, Any]:
    """Merge freshly measured profiles without modifying sibling evidence."""
    artifact = _load_artifact_for_update()
    measured_profiles = build_profiles(rocket_ids)
    rockets = dict(artifact["rockets"])
    rockets.update(measured_profiles)
    artifact.update({
        "schema_version": 3,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "generated_by": "tools/generate_fleet_launch_envelopes.py",
        "rockets": rockets,
    })
    return artifact


def _write_atomic(path: Path, artifact: dict[str, Any]) -> None:
    payload = (json.dumps(artifact, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode(
        "utf-8"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as temporary:
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary_path = Path(temporary.name)
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def check_artifact(rocket_ids: list[str]) -> None:
    from m13_py.server import batch_runs

    for rocket_id in rocket_ids:
        batch_runs.load_fleet_launch_altitude_profile(rocket_id)


def _selected_rockets(raw_rocket_ids: list[str] | None) -> list[str]:
    if not raw_rocket_ids:
        return list(FLEET_ROSTER)
    selected = list(dict.fromkeys(raw_rocket_ids))
    unknown = sorted(set(selected) - set(FLEET_ROSTER))
    if unknown:
        raise ValueError(
            f"rockets are outside the measured Fleet roster: {unknown}"
        )
    return selected


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate or validate the measured Fleet altitude envelope"
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--write", action="store_true")
    action.add_argument("--check", action="store_true")
    parser.add_argument(
        "--rocket",
        dest="rocket_ids",
        action="append",
        metavar="ID",
        help=(
            "measure/check only this rocket; repeat for multiple rockets. "
            "Omitting it retains the explicit full-fleet campaign."
        ),
    )
    args = parser.parse_args(argv)
    rocket_ids = _selected_rockets(args.rocket_ids)

    if args.check:
        check_artifact(rocket_ids)
        print(
            "Fleet launch-altitude envelope fresh: "
            f"{len(rocket_ids)} selected profile(s)"
        )
        return 0

    artifact = build_artifact(rocket_ids)
    _write_atomic(OUTPUT_PATH, artifact)
    # Validate the exact bytes through the production consumer after replace.
    check_artifact(rocket_ids)
    print(
        f"Wrote {OUTPUT_PATH.relative_to(ROOT)} with "
        f"{len(rocket_ids)} refreshed profile(s)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
