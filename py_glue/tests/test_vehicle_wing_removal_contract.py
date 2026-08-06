"""Persistent three-state wing contract: inherit / replace / remove."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from m13_py.server.schemas import RunRequest
from m13_py.server.vehicles import (
    FrameSpec,
    VehicleRecord,
    _catalog_rocket_draft_seed,
    _draft_hash,
    _merge_patch,
)


def test_qabthah_catalog_wing_is_never_classified_from_its_dimensions() -> None:
    """Geometry equality is content, never proof that a wing was generated."""
    draft = _catalog_rocket_draft_seed("Qabthah1", "Qabthah1")

    assert draft.frame is not None
    assert draft.frame.wing_set is not None
    assert draft.frame.wing_removed is None
    assert draft.frame.wing_set.model_dump(mode="json") == {
        "count": 4,
        "root_chord_m": 0.151,
        "tip_chord_m": 0.14,
        "span_m": 0.231,
        "sweep_deg": 0.0,
        "position_from_nose_m": 0.5,
        "incidence_deg": 0.0,
        "aero_active": False,
    }


def test_frame_rejects_geometry_and_removal_tombstone_together() -> None:
    draft = _catalog_rocket_draft_seed("lrasm_lite", "mixed wing state")
    assert draft.frame is not None and draft.frame.wing_set is not None
    with pytest.raises(ValidationError, match="mutually exclusive"):
        FrameSpec.model_validate(
            {
                **draft.frame.model_dump(by_alias=True, mode="json"),
                "wingRemoved": True,
            }
        )


def test_partial_patch_removal_clears_old_geometry_atomically() -> None:
    draft = _catalog_rocket_draft_seed("lrasm_lite", "remove wing")
    assert draft.frame is not None and draft.frame.wing_set is not None
    record = VehicleRecord(id="wing-remove", owner_actor="operator", draft=draft)

    removed = _merge_patch(record, {"frame": {"wingRemoved": True}})

    assert removed.frame is not None
    assert removed.frame.wing_set is None
    assert removed.frame.wing_removed is True


def test_partial_patch_install_clears_old_removal_tombstone() -> None:
    draft = _catalog_rocket_draft_seed("lrasm_lite", "restore wing")
    assert draft.frame is not None and draft.frame.wing_set is not None
    geometry = draft.frame.wing_set.model_dump(mode="json")
    draft.frame.wing_set = None
    draft.frame.wing_removed = True
    record = VehicleRecord(id="wing-restore", owner_actor="operator", draft=draft)

    restored = _merge_patch(record, {"frame": {"wingSet": geometry}})

    assert restored.frame is not None
    assert restored.frame.wing_set is not None
    assert restored.frame.wing_removed is None


def test_removal_tombstone_survives_record_round_trip() -> None:
    draft = _catalog_rocket_draft_seed("lrasm_lite", "round trip")
    assert draft.frame is not None
    draft.frame.wing_set = None
    draft.frame.wing_removed = True
    record = VehicleRecord(id="wing-round-trip", owner_actor="operator", draft=draft)

    loaded = VehicleRecord.model_validate_json(record.model_dump_json(by_alias=True))

    assert loaded.draft.frame is not None
    assert loaded.draft.frame.wing_set is None
    assert loaded.draft.frame.wing_removed is True


def test_legacy_absent_wing_remains_inheritance_not_deletion() -> None:
    frame = FrameSpec(
        length_m=2.0,
        diameter_m=0.2,
        fineness_ratio=10.0,
        wall_thickness_mm=2.0,
    )
    assert frame.wing_set is None
    assert frame.wing_removed is None
    assert "wingRemoved" not in frame.model_dump(
        by_alias=True,
        mode="json",
        exclude_none=True,
    )


def test_removal_tombstone_changes_the_signed_draft_fingerprint() -> None:
    inherited = _catalog_rocket_draft_seed("lrasm_lite", "same identity")
    removed = inherited.model_copy(deep=True)
    assert removed.frame is not None and removed.frame.wing_set is not None
    removed.frame.wing_set = None
    removed.frame.wing_removed = True

    assert _draft_hash(removed) != _draft_hash(inherited)


def test_run_wire_rejects_mixed_remove_and_geometry_command() -> None:
    with pytest.raises(ValidationError):
        RunRequest.model_validate(
            {
                "integration_frame": "flat_ned",
                "wing_override": {
                    "remove": True,
                    "count": 2,
                    "root_chord_m": 1.0,
                    "tip_chord_m": 0.5,
                    "span_m": 2.0,
                    "sweep_deg": 20.0,
                    "position_from_nose_m": 2.0,
                },
            }
        )
