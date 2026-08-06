#!/usr/bin/env python3
"""J-R3.1.2 — Universal Rocket Schema v2 loader + validator (Python side).

Reads ``rocket_properties.yaml`` (v2 layout) into a plain ``dict`` matching
``shared/schemas/universal_spec_v2.json`` and ``jihad::schema::UniversalSpec``
in ``core_cpp/include/jihad/schema/universal_spec.hpp``. The C++ runtime
consumes the resulting dict via pybind11; the simulator never reads YAML
directly.

Pipeline (deterministic, ordered):

    yaml.safe_load(path)
        → _check_schema_version           (SR-SCHEMA-001)
        → jsonschema.validate(structural) (SR-SCHEMA-002, -005, -006, -007)
        → _check_stages_semantic          (SR-SCHEMA-003)
        → _check_propulsion_discriminator (SR-SCHEMA-004)
        → _check_launch_semantics         (SR-SCHEMA-005)
        → _check_rcs_semantics            (SR-SCHEMA-007)
        → _fill_derived                   (ref_area, root mass roll-up,
                                           rcs direction normalisation)
        → return dict

Every error is a :class:`SchemaError` subclass with a deterministic message
of the form ``"{path}: {field_path}: {reason}"``. The first check that
fails short-circuits — partial data is not handed to downstream code.

@req SR-SCHEMA-001 @req SR-SCHEMA-002 @req SR-SCHEMA-003 @req SR-SCHEMA-004
@req SR-SCHEMA-005 @req SR-SCHEMA-006 @req SR-SCHEMA-007
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

# ---------------------------------------------------------------------------
# Repo layout
# ---------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parents[3]
# J-R7.21.14 — default to v2.1 (the launcher minor revision). v2.1 is a
# backwards-compatible superset of v2.0: every v2.0 document validates
# cleanly because `launch.launcher_type` and `launch.launcher_config`
# are optional. The v2.0 schema document still ships in the repo at
# ``universal_spec_v2.json`` for any consumer that wants the strict
# pre-launcher grammar — request it explicitly via ``load_json_schema(
# path=v2_path)`` or the ``/api/schema/v2`` endpoint.
_V2_SCHEMA_PATH = _REPO_ROOT / "shared" / "schemas" / "universal_spec_v2.json"
_V2_1_SCHEMA_PATH = _REPO_ROOT / "shared" / "schemas" / "universal_spec_v2_1_launcher.json"
_DEFAULT_SCHEMA_PATH = _V2_1_SCHEMA_PATH

# Pinned schema major. Must equal ``kSchemaMajor`` in ``universal_spec.hpp``.
SCHEMA_MAJOR_PINNED = 2

# J-R7.21.14 — canonical 10-archetype launcher enum. Mirrors
# ``LAUNCHER_ARCHETYPES`` in ``tools/migrate_universal_spec_v2_to_v2_1_launcher.py``
# and the ``launch.launcher_type`` enum in
# ``shared/schemas/universal_spec_v2_1_launcher.json``. Used by both the
# semantic check (validate accepts only canonical values) and by the
# pydantic Literal type in ``rockets.py.LaunchSpec``.
LAUNCHER_ARCHETYPES = (
    "free_body",
    "rail",
    "tube",
    "soft_tube",
    "canister_vls",
    "silo",
    "tel",
    "tower",
    "aircraft_pylon",
    "aircraft_rail",
)

# Catalogue keys that need string normalisation before discriminator checks.
# Mirrors the YAML enum strings in ``shared/schemas/universal_spec_v2.json``.
# Mirrors the discriminator enum in ``shared/schemas/universal_spec_v2.json``
# (`stages[].propellant`).  R10.6.1 (2026-05-19 batch 10) added `ramjet` +
# `scramjet` for the Meteor / ASMP-A / X-43A air-breathing fleet — they
# were enabled in the JSON schema then but the Python validator constant
# was missed.  Re-aligned in J-R10.6.3 (2026-05-19) so the
# ``schema_loader.validate_universal_spec_dict`` accepts the same set as
# ``jsonschema.validate`` against the JSON schema.
_POWERED_PROPELLANTS = (
    "solid", "liquid", "hybrid", "turbofan", "turbojet", "ramjet", "scramjet"
)
_VALID_PROPELLANTS = (*_POWERED_PROPELLANTS, "coast")
_VALID_LAUNCH_MODES = ("ground", "air", "ship", "submarine", "shoulder")


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class SchemaError(ValueError):
    """Base class for every Universal Schema v2 validation error."""


class SchemaVersionError(SchemaError):
    """``schema_version.major`` does not match :data:`SCHEMA_MAJOR_PINNED`."""


class StageError(SchemaError):
    """``stages`` array fails ordering / uniqueness / count rules."""


class PropulsionDiscriminatorError(SchemaError):
    """A stage's ``propellant`` discriminator does not match its sub-block."""


class LaunchModeError(SchemaError):
    """``launch.mode`` is missing required companion fields."""


class RcsError(SchemaError):
    """``rcs`` violates SR-SCHEMA-007 (tank/thruster constraints)."""


class JsonSchemaError(SchemaError):
    """Generic JSON Schema validation failure (structural)."""


# ---------------------------------------------------------------------------
# Schema cache
# ---------------------------------------------------------------------------

@lru_cache(maxsize=4)
def _load_schema(path: str) -> dict:
    """Read ``universal_spec_v2.json`` from disk. Cached by absolute path."""
    text = Path(path).read_text(encoding="utf-8")
    return json.loads(text)


def load_json_schema(path: Path | None = None) -> dict:
    """Public accessor for the v2 JSON Schema. Defaults to repo location.

    The returned dict is the cached canonical document — do not mutate.
    """
    target = (path or _DEFAULT_SCHEMA_PATH).resolve()
    return _load_schema(str(target))


@lru_cache(maxsize=4)
def _validator_for(path: str) -> Draft202012Validator:
    """Lazy-build a Draft 2020-12 validator pinned to the v2 schema."""
    schema = _load_schema(path)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------

def load_universal_spec_yaml(
    path: Path | str,
    *,
    schema_path: Path | None = None,
) -> dict:
    """Read a v2 ``rocket_properties.yaml`` into a validated dict.

    On success, the returned dict has every derived field populated
    (``ref_area_m2``, root ``mass`` roll-up, normalised RCS directions).
    The dict can be passed directly to pybind11 binders that expect the
    JSON shape produced by ``shared/schemas/universal_spec_v2.json``.

    Raises :class:`SchemaError` (or a subclass) on the first failure.
    """
    yaml_path = Path(path).resolve()
    text = yaml_path.read_text(encoding="utf-8")
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as err:
        raise SchemaError(f"{yaml_path}: invalid YAML: {err}") from err
    if not isinstance(raw, Mapping):
        raise SchemaError(
            f"{yaml_path}: expected a YAML mapping at top level, got "
            f"{type(raw).__name__}"
        )
    return validate_universal_spec_dict(
        dict(raw), source=str(yaml_path), schema_path=schema_path
    )


def validate_universal_spec_dict(
    data: dict,
    *,
    source: str = "<dict>",
    schema_path: Path | None = None,
    fill_derived: bool = True,
) -> dict:
    """Validate an in-memory dict against UniversalSpec v2.

    Performs the full pipeline: schema-version check → JSON Schema validation
    → semantic checks → derived field auto-fill. Returns the (possibly
    updated) dict on success; raises :class:`SchemaError` on the first
    failure.

    The input dict is treated as a working copy — derived fields are written
    back into the same dict reference, so the caller sees the post-fill view.
    """
    if not isinstance(data, Mapping):
        raise SchemaError(
            f"{source}: expected a mapping, got {type(data).__name__}"
        )

    _check_schema_version(data, source=source)

    validator = _validator_for(str((schema_path or _DEFAULT_SCHEMA_PATH).resolve()))
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    if errors:
        raise JsonSchemaError(_format_jsonschema_error(errors[0], source))

    _check_stages_semantic(data, source=source)
    _check_propulsion_discriminator(data, source=source)
    _check_launch_semantics(data, source=source)
    _check_rcs_semantics(data, source=source)

    if fill_derived:
        _fill_derived(data)

    return data


# ---------------------------------------------------------------------------
# Semantic checks (each maps 1:1 to an SR-SCHEMA-NNN)
# ---------------------------------------------------------------------------

def _check_schema_version(data: Mapping[str, Any], *, source: str) -> None:
    """SR-SCHEMA-001 — ``schema_version.major`` must equal pinned major."""
    sv = data.get("schema_version")
    if not isinstance(sv, Mapping):
        raise SchemaVersionError(
            f"{source}: schema_version: missing or not a mapping"
        )
    major = sv.get("major")
    if major != SCHEMA_MAJOR_PINNED:
        raise SchemaVersionError(
            f"{source}: schema_version.major: expected "
            f"{SCHEMA_MAJOR_PINNED}, got {major!r}"
        )


def _check_stages_semantic(data: Mapping[str, Any], *, source: str) -> None:
    """SR-SCHEMA-003 — stage_id uniqueness + single-stage convention."""
    stages = data.get("stages")
    if not isinstance(stages, list) or not stages:
        # JSON Schema already rejects empty/non-list, but defensive in case
        # the validator was bypassed via fill_derived=False.
        raise StageError(f"{source}: stages: must be a non-empty list")

    seen: dict[str, int] = {}
    for idx, stage in enumerate(stages):
        if not isinstance(stage, Mapping):
            raise StageError(
                f"{source}: stages[{idx}]: must be a mapping"
            )
        stage_id = stage.get("stage_id")
        if not isinstance(stage_id, str) or not stage_id:
            raise StageError(
                f"{source}: stages[{idx}].stage_id: missing or empty"
            )
        if stage_id in seen:
            raise StageError(
                f"{source}: stages[{idx}].stage_id: "
                f"duplicate {stage_id!r} (also at stages[{seen[stage_id]}])"
            )
        seen[stage_id] = idx

    if len(stages) == 1:
        only = stages[0].get("stage_id")
        if only != "main":
            # Soft-warn semantics: SR-SCHEMA-003 says single-stage = "main".
            # Treated as a hard reject so YAML and SRS stay aligned.
            raise StageError(
                f"{source}: stages[0].stage_id: single-stage rocket must "
                f"be named 'main' (got {only!r})"
            )


def _check_propulsion_discriminator(
    data: Mapping[str, Any], *, source: str
) -> None:
    """SR-SCHEMA-004 — propellant kind matches exactly one populated block."""
    for idx, stage in enumerate(data.get("stages", [])):
        kind = stage.get("propellant")
        if kind not in _VALID_PROPELLANTS:
            raise PropulsionDiscriminatorError(
                f"{source}: stages[{idx}].propellant: expected one of "
                f"{_VALID_PROPELLANTS}, got {kind!r}"
            )

        populated = [
            sub for sub in _POWERED_PROPELLANTS
            if isinstance(stage.get(sub), Mapping) and stage[sub]
        ]
        # Exactly-one rule: the chosen sub-block may exist; the other two
        # must be absent or empty mappings. A non-matching populated block
        # is a hard reject.
        bad = [sub for sub in populated if sub != kind]
        if bad:
            raise PropulsionDiscriminatorError(
                f"{source}: stages[{idx}]: propellant={kind!r} but "
                f"sub-block(s) {bad} are also populated — exactly-one rule "
                f"violated (SR-SCHEMA-004)"
            )


def _check_launch_semantics(data: Mapping[str, Any], *, source: str) -> None:
    """SR-SCHEMA-005 — launch mode requires its companion fields."""
    launch = data.get("launch")
    if not isinstance(launch, Mapping):
        return  # launch is optional at top level (defaults to ground)

    mode = launch.get("mode", "ground")
    if mode not in _VALID_LAUNCH_MODES:
        raise LaunchModeError(
            f"{source}: launch.mode: expected one of {_VALID_LAUNCH_MODES}, "
            f"got {mode!r}"
        )

    if mode == "air":
        for required in ("altitude_m", "carrier_speed_mps"):
            if required not in launch:
                raise LaunchModeError(
                    f"{source}: launch.{required}: required when mode='air'"
                )
    elif mode == "ship":
        for required in ("latitude_deg", "longitude_deg"):
            if required not in launch:
                raise LaunchModeError(
                    f"{source}: launch.{required}: required when mode='ship'"
                )


def _check_rcs_semantics(data: Mapping[str, Any], *, source: str) -> None:
    """SR-SCHEMA-007 — RCS thrusters need a non-zero direction; tank pos."""
    rcs = data.get("rcs")
    if not isinstance(rcs, Mapping):
        return  # RCS is optional

    thrusters = rcs.get("thrusters", [])
    if not isinstance(thrusters, list):
        raise RcsError(f"{source}: rcs.thrusters: must be a list")

    for idx, t in enumerate(thrusters):
        if not isinstance(t, Mapping):
            raise RcsError(f"{source}: rcs.thrusters[{idx}]: must be a mapping")
        d = t.get("direction_body")
        if d is None:
            continue  # loader will fill UnitX default in C++ struct
        if not (isinstance(d, list) and len(d) == 3):
            raise RcsError(
                f"{source}: rcs.thrusters[{idx}].direction_body: "
                f"expected [x, y, z], got {d!r}"
            )
        norm_sq = sum(float(c) ** 2 for c in d)
        if norm_sq <= 0.0:
            raise RcsError(
                f"{source}: rcs.thrusters[{idx}].direction_body: "
                f"zero-magnitude vector — direction undefined"
            )

    tank = rcs.get("tank")
    if tank is not None:
        if not isinstance(tank, Mapping):
            raise RcsError(f"{source}: rcs.tank: must be a mapping")
        # If thrusters are declared, the tank must have positive volume +
        # pressure. (Empty thruster lists are tolerated — used to be the
        # placeholder for "RCS planned, tank not sized yet".)
        if thrusters:
            for fld in ("pressure_initial_bar", "volume_liters"):
                v = tank.get(fld)
                if v is not None and float(v) <= 0.0:
                    raise RcsError(
                        f"{source}: rcs.tank.{fld}: must be > 0 when "
                        f"thrusters are declared (got {v!r})"
                    )


# ---------------------------------------------------------------------------
# Derived field auto-fill
# ---------------------------------------------------------------------------

def _fill_derived(data: dict) -> None:
    """Populate derived fields the loader is expected to compute.

    Mutates ``data`` in place. Run only after every check above passes —
    we trust the discriminator + structural shape.

    1. ``geometry.ref_area_m2 = π·(D/2)²`` if zero or missing.
    2. Root ``mass`` roll-up = sum of stage masses + rolled inertia.
    3. ``rcs.thrusters[*].direction_body`` re-normalised to unit vectors.
    """
    geom = data.setdefault("geometry", {})
    diameter = float(geom.get("diameter_m", 0.0))
    if not geom.get("ref_area_m2") and diameter > 0.0:
        geom["ref_area_m2"] = math.pi * (diameter * 0.5) ** 2

    _rollup_mass(data)
    _normalise_rcs_directions(data)


def _rollup_mass(data: dict) -> None:
    """Compute root MassProperties as the sum of per-stage masses.

    Per SR-SCHEMA-003, the per-stage entries are the source of truth and
    the root is a roll-up. We only overwrite the root when (a) the stages
    declare masses and (b) the existing root values are zero or missing.
    """
    stages = data.get("stages", [])
    stage_masses = [
        stage.get("mass", {}) for stage in stages
        if isinstance(stage, Mapping) and isinstance(stage.get("mass"), Mapping)
    ]
    if not stage_masses:
        return

    root = data.setdefault("mass", {})

    def _sum(field: str) -> float | None:
        vals = [m.get(field) for m in stage_masses if m.get(field) is not None]
        return float(sum(vals)) if vals else None

    for fld in ("mass_dry_kg", "mass_propellant_kg"):
        if not root.get(fld):
            s = _sum(fld)
            if s is not None:
                root[fld] = s

    # Inertia roll-up: diagonal terms summed; off-diagonal preserved if
    # explicitly set (otherwise zero — the dispatcher treats missing as 0).
    for tensor_field in ("inertia_dry", "inertia_full"):
        if isinstance(root.get(tensor_field), Mapping) and root[tensor_field]:
            continue  # respect explicit root inertia
        rolled: dict[str, float] = {}
        for axis in ("Ixx", "Iyy", "Izz", "Ixy", "Ixz", "Iyz"):
            vals = [
                m.get(tensor_field, {}).get(axis)
                for m in stage_masses
                if isinstance(m.get(tensor_field), Mapping)
                and m[tensor_field].get(axis) is not None
            ]
            if vals:
                rolled[axis] = float(sum(vals))
        if rolled:
            root[tensor_field] = rolled


def _normalise_rcs_directions(data: dict) -> None:
    """Unit-normalise every ``rcs.thrusters[i].direction_body`` (SR-SCHEMA-007)."""
    rcs = data.get("rcs")
    if not isinstance(rcs, Mapping):
        return
    thrusters = rcs.get("thrusters")
    if not isinstance(thrusters, list):
        return
    for t in thrusters:
        if not isinstance(t, Mapping):
            continue
        d = t.get("direction_body")
        if not (isinstance(d, list) and len(d) == 3):
            continue
        norm = math.sqrt(sum(float(c) ** 2 for c in d))
        if norm > 0.0:
            t["direction_body"] = [float(c) / norm for c in d]


# ---------------------------------------------------------------------------
# Error formatting
# ---------------------------------------------------------------------------

def _format_jsonschema_error(err: ValidationError, source: str) -> str:
    """Render a jsonschema ValidationError as ``{source}: {path}: {reason}``."""
    if err.absolute_path:
        path = ".".join(_path_to_strs(err.absolute_path))
    else:
        path = "<root>"
    reason = err.message
    return f"{source}: {path}: {reason}"


def _path_to_strs(path: Iterable[Any]) -> list[str]:
    """Convert deque of jsonschema path components to dotted strings."""
    out: list[str] = []
    for p in path:
        if isinstance(p, int):
            out[-1] = f"{out[-1]}[{p}]" if out else f"[{p}]"
        else:
            out.append(str(p))
    return out


__all__ = [
    "SCHEMA_MAJOR_PINNED",
    "SchemaError",
    "SchemaVersionError",
    "StageError",
    "PropulsionDiscriminatorError",
    "LaunchModeError",
    "RcsError",
    "JsonSchemaError",
    "load_json_schema",
    "load_universal_spec_yaml",
    "validate_universal_spec_dict",
]
