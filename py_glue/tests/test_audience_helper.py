"""Unit tests for ``server._audience`` (Rule #47 audience-tag helper).

Phase 0.1 of ``UI_PARAMETER_REACH_PLAN.md``. Locks the contract that
every other Phase 0/R/1-11 session depends on.

@req SR-RULE47-001 Rule #47 — UI Exposure Discipline
"""
from __future__ import annotations

import pytest
from pydantic import BaseModel, Field

from m13_py.server._audience import (
    VALID_AUDIENCES,
    AudienceTag,
    audience,
    extract_audience,
    merge_audience,
)


# ---------------------------------------------------------------------------
# audience() helper — one test per taxonomy value + reject path
# ---------------------------------------------------------------------------


def test_audience_operator_emits_correct_json_schema_extra():
    """``audience('operator')`` returns the canonical wrapper dict."""
    result = audience("operator")
    assert result == {"json_schema_extra": {"audience": "operator"}}


def test_audience_expert_emits_correct_json_schema_extra():
    result = audience("expert")
    assert result == {"json_schema_extra": {"audience": "expert"}}


def test_audience_design_time_emits_correct_json_schema_extra():
    result = audience("design_time")
    assert result == {"json_schema_extra": {"audience": "design_time"}}


def test_audience_deprecated_emits_correct_json_schema_extra():
    result = audience("deprecated")
    assert result == {"json_schema_extra": {"audience": "deprecated"}}


@pytest.mark.parametrize(
    "bogus",
    ["", "user", "researcher", "OPERATOR", "operatr", "design-time", "Design_Time"],
)
def test_audience_rejects_typos_loudly(bogus: str):
    """Rule #13 fail-loud — ad-hoc tags must raise immediately."""
    with pytest.raises(ValueError, match="Rule #47"):
        audience(bogus)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Integration with Pydantic Field (the real-world usage path)
# ---------------------------------------------------------------------------


def test_audience_unpacks_into_pydantic_field():
    """The ``**audience(...)`` unpack is the canonical idiom in overrides."""

    class _Foo(BaseModel):
        kp: float = Field(0.5, ge=0.0, le=1.0, **audience("operator"))

    schema = _Foo.model_json_schema()
    prop = schema["properties"]["kp"]
    assert prop["audience"] == "operator"
    # Pydantic preserves the rest of the Field metadata.
    assert prop["minimum"] == 0.0
    assert prop["maximum"] == 1.0


def test_audience_unpack_does_not_collide_with_other_field_kwargs():
    """``**audience()`` only carries ``json_schema_extra`` — must coexist."""

    class _Bar(BaseModel):
        timeout_s: float = Field(
            1.0,
            gt=0.0,
            description="Tick budget for the controller (s).",
            **audience("expert"),
        )

    schema = _Bar.model_json_schema()
    prop = schema["properties"]["timeout_s"]
    assert prop["audience"] == "expert"
    assert prop["exclusiveMinimum"] == 0.0
    assert "controller" in prop["description"]


# ---------------------------------------------------------------------------
# merge_audience() — for fields that already carry json_schema_extra
# ---------------------------------------------------------------------------


def test_merge_audience_preserves_existing_keys():
    """Merging into a dict with non-audience keys keeps them intact."""
    existing = {"x-flight-mode": "boost", "x-team": "gnc"}
    merged = merge_audience(existing, "operator")
    assert merged == {
        "x-flight-mode": "boost",
        "x-team": "gnc",
        "audience": "operator",
    }


def test_merge_audience_accepts_none_existing():
    """``existing=None`` is the equivalent of starting fresh."""
    merged = merge_audience(None, "expert")
    assert merged == {"audience": "expert"}


def test_merge_audience_idempotent_for_same_tag():
    """Setting the SAME tag twice is a no-op (not a conflict)."""
    merged = merge_audience({"audience": "operator"}, "operator")
    assert merged == {"audience": "operator"}


def test_merge_audience_rejects_conflicting_tags():
    """Rule #15 + #13 — overwriting a different audience is forbidden."""
    with pytest.raises(ValueError, match="conflicting audience"):
        merge_audience({"audience": "operator"}, "expert")


def test_merge_audience_rejects_invalid_tag():
    with pytest.raises(ValueError, match="Rule #47"):
        merge_audience({}, "researcher")  # type: ignore[arg-type]


def test_merge_audience_does_not_mutate_input():
    """Defensive copy: caller's dict stays untouched (Rule #20 determinism)."""
    existing = {"x-foo": "bar"}
    snapshot = dict(existing)
    merge_audience(existing, "expert")
    assert existing == snapshot


# ---------------------------------------------------------------------------
# extract_audience() — used by the CI gate
# ---------------------------------------------------------------------------


def test_extract_audience_returns_tag_when_present():
    assert extract_audience({"audience": "operator"}) == "operator"
    assert extract_audience({"audience": "expert", "x-foo": "bar"}) == "expert"


def test_extract_audience_returns_none_when_absent():
    assert extract_audience(None) is None
    assert extract_audience({}) is None
    assert extract_audience({"x-foo": "bar"}) is None


def test_extract_audience_roundtrips_with_audience():
    """The output of ``audience()`` is consumable by ``extract_audience()``."""
    wrapper = audience("design_time")
    inner = wrapper["json_schema_extra"]
    assert extract_audience(inner) == "design_time"


# ---------------------------------------------------------------------------
# Taxonomy completeness
# ---------------------------------------------------------------------------


def test_valid_audiences_exactly_four():
    """Rule #47 closed-enum — exactly 4 tags, no more, no less."""
    assert VALID_AUDIENCES == frozenset(
        {"operator", "expert", "design_time", "deprecated"}
    )


def test_audience_tag_literal_matches_valid_audiences():
    """The ``AudienceTag`` Literal mirrors the frozenset exactly."""
    from typing import get_args

    assert frozenset(get_args(AudienceTag)) == VALID_AUDIENCES
