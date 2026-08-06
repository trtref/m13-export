"""Unit tests for ``server._overrides.OperatorOverride`` (Rule #47).

Phase 0.3 of ``UI_PARAMETER_REACH_PLAN.md``. Locks the contract that
every override schema enforces audience tagging at class-construction
time — the failure must surface immediately, not in a CI report.

@req SR-RULE47-003 Rule #47 — operator-override base
"""
from __future__ import annotations

from typing import Optional

import pytest
from pydantic import Field

from m13_py.server._audience import audience
from m13_py.server._overrides import (
    MissingAudienceError,
    OperatorOverride,
)


# ---------------------------------------------------------------------------
# Happy paths — every tag should be accepted
# ---------------------------------------------------------------------------


def test_subclass_with_only_operator_fields_constructs_cleanly():
    """The canonical Phase 1-11 pattern: operator-tagged fields only."""

    class _PidOverride(OperatorOverride):
        kp_pitch: Optional[float] = Field(
            None, ge=0.0, le=100.0, **audience("operator"),
        )
        ki_pitch: Optional[float] = Field(
            None, ge=0.0, **audience("operator"),
        )

    instance = _PidOverride(kp_pitch=4.5, ki_pitch=0.1)
    assert instance.kp_pitch == 4.5
    assert instance.ki_pitch == 0.1


def test_subclass_with_mixed_audience_tags_constructs_cleanly():
    """Mixing operator + expert + design_time + deprecated is allowed."""

    class _Mixed(OperatorOverride):
        op_field: Optional[float] = Field(None, **audience("operator"))
        ex_field: Optional[float] = Field(
            None,
            description="Consumer: tools/foo.py",
            **audience("expert"),
        )
        dt_field: Optional[float] = Field(None, **audience("design_time"))
        dep_field: Optional[float] = Field(None, **audience("deprecated"))

    _Mixed(op_field=1.0)


def test_subclass_inherits_camel_alias_contract():
    """OperatorOverride MUST inherit CamelAliasModel's wire-format guarantee."""

    class _CtrlOverride(OperatorOverride):
        kp_pitch: Optional[float] = Field(None, **audience("operator"))

    # camelCase alias works
    instance = _CtrlOverride.model_validate({"kpPitch": 1.5})
    assert instance.kp_pitch == 1.5

    # snake_case ALSO works (populate_by_name=True)
    instance2 = _CtrlOverride.model_validate({"kp_pitch": 2.5})
    assert instance2.kp_pitch == 2.5

    # extra="forbid" rejects unknown fields
    import pydantic
    with pytest.raises(pydantic.ValidationError):
        _CtrlOverride.model_validate({"kpPitch": 1.5, "unknown_extra": "x"})

    # Dumping by alias yields camelCase
    dumped = _CtrlOverride(kp_pitch=3.5).model_dump(by_alias=True)
    assert "kpPitch" in dumped


# ---------------------------------------------------------------------------
# Sad paths — Rule #47 violations must raise at class construction
# ---------------------------------------------------------------------------


def test_subclass_with_untagged_field_raises_at_class_construction():
    """The canonical Phase R audit failure mode."""
    with pytest.raises(MissingAudienceError, match="untagged"):
        class _Bad(OperatorOverride):  # noqa: F841
            forgotten: float = Field(0.0)  # no audience tag


def test_error_message_names_the_offending_field():
    """The MissingAudienceError must point at the offender so devs can fix fast."""
    try:
        class _Bad(OperatorOverride):  # noqa: F841
            forgotten_one: float = Field(0.0)
            forgotten_two: float = Field(0.0)
    except MissingAudienceError as exc:
        msg = str(exc)
        assert "forgotten_one" in msg
        assert "forgotten_two" in msg
        assert "Rule #47" in msg


def test_subclass_with_invalid_tag_raises_at_class_construction():
    """A non-enum audience value (e.g. typo) must be rejected loudly."""
    # We can't go through `audience()` itself because that rejects
    # invalid tags. Instead, simulate the failure mode where a dev
    # writes ``json_schema_extra={"audience": "researcher"}`` directly.
    with pytest.raises(MissingAudienceError, match="invalid tag"):
        class _Bogus(OperatorOverride):  # noqa: F841
            field_with_bad_tag: float = Field(
                0.0, json_schema_extra={"audience": "researcher"},
            )


def test_partial_violation_lists_both_problems():
    """When a subclass mixes untagged + invalid-tag, both surface."""
    try:
        class _DoubleBad(OperatorOverride):  # noqa: F841
            untagged_one: float = Field(0.0)
            bad_tag_one: float = Field(
                0.0, json_schema_extra={"audience": "BOGUS"},
            )
    except MissingAudienceError as exc:
        msg = str(exc)
        assert "untagged" in msg
        assert "invalid tag" in msg


def test_intermediate_subclass_can_be_empty():
    """An abstract intermediate subclass (no fields of its own) is allowed."""

    class _Intermediate(OperatorOverride):
        """No fields here; concrete children add the fields + tags."""

    class _Concrete(_Intermediate):
        kp: Optional[float] = Field(None, **audience("operator"))

    _Concrete(kp=1.0)
