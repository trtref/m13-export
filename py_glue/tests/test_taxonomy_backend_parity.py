"""SR-DSN-TAXONOMY-001 — Backend Pydantic types track the canonical taxonomy (DAL B).

The Vue UI consumes the generated TypeScript module. The FastAPI backend
consumes the generated Python module. This test asserts that the backend
``VehicleFamily`` and ``MissionClass`` Literal types accept exactly the same
set of values as the canonical YAML — no more, no less.

If this fails, the most likely cause is that ``py_glue/m13_py/server/vehicles.py``
was edited to override ``VehicleFamily`` with a hand-written Literal again
(regression to the pre-R3.1.6 state).

@req SR-DSN-TAXONOMY-001
"""
from __future__ import annotations

import sys
import typing
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
TAXONOMY_YAML = REPO_ROOT / "shared/schemas/vehicle_taxonomy.yaml"

# Match the sys.path bootstrap used by test_vehicles.py so `m13_py.server` resolves.
sys.path.insert(0, str(REPO_ROOT / "py_glue"))


@pytest.fixture(scope="module")
def yaml_data() -> dict:
    with TAXONOMY_YAML.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _literal_values(tp: object) -> set[str]:
    """Return the value set of a ``typing.Literal[...]`` alias."""
    args = typing.get_args(tp)
    if not args:
        raise AssertionError(f"Type {tp!r} is not a Literal alias")
    return {str(a) for a in args}


def test_backend_vehicle_family_matches_yaml(yaml_data: dict) -> None:
    """Backend ``VehicleFamily`` Literal must equal the YAML canonical set."""
    from m13_py.server.vehicles import VehicleFamily

    backend_set = _literal_values(VehicleFamily)
    yaml_set = {f["id"] for f in yaml_data["canonical_families"]}
    assert backend_set == yaml_set, (
        f"VehicleFamily ↔ YAML drift.\n"
        f"  backend only: {sorted(backend_set - yaml_set)}\n"
        f"  yaml only:    {sorted(yaml_set - backend_set)}\n"
        f"Fix: re-run python3 tools/taxonomy_codegen.py and import "
        f"VehicleFamily from .vehicle_taxonomy_generated."
    )


def test_backend_mission_class_matches_yaml(yaml_data: dict) -> None:
    """Backend ``MissionClass`` Literal must equal the YAML mission_classes set."""
    from m13_py.server.vehicles import MissionClass

    backend_set = _literal_values(MissionClass)
    yaml_set = {c["id"] for c in yaml_data["mission_classes"]}
    assert backend_set == yaml_set, (
        f"MissionClass ↔ YAML drift.\n"
        f"  backend only: {sorted(backend_set - yaml_set)}\n"
        f"  yaml only:    {sorted(yaml_set - backend_set)}\n"
    )


def test_backend_rejects_legacy_simple_family() -> None:
    """A draft submitted with the pre-R3.1.6 simple value 'tactical' must be rejected.

    Before J-R3.1.6, the backend accepted ``family: 'tactical'``. After, the
    only valid values are canonical (``single_stage_tactical``, ``manpads``, …).
    Submitting the legacy string must now raise a Pydantic ValidationError.
    """
    from pydantic import ValidationError

    from m13_py.server.vehicles import VehicleDraft

    with pytest.raises(ValidationError):
        VehicleDraft(
            name="LegacyShouldFail",
            family="tactical",  # pre-R3.1.6 value — must NOT validate
            source="new",
        )


def test_backend_accepts_canonical_family() -> None:
    """A canonical value (e.g. ``single_stage_tactical``) must validate cleanly."""
    from m13_py.server.vehicles import VehicleDraft

    draft = VehicleDraft(
        name="CanonicalShouldPass",
        family="single_stage_tactical",
        source="new",
    )
    assert draft.family == "single_stage_tactical"


def test_backend_rejects_legacy_mission_class() -> None:
    """``missionClass: 'glide'`` (pre-R3.1.6) must now be rejected."""
    from pydantic import ValidationError

    from m13_py.server.vehicles import VehicleDraft

    with pytest.raises(ValidationError):
        VehicleDraft(
            name="LegacyMissionClass",
            missionClass="glide",  # pre-R3.1.6 dynamics-regime value
            source="new",
        )
