"""Rule #47 audience-tag helper for Pydantic field annotations.

Single source of truth for the ``audience`` taxonomy required by every
Pydantic ``Field`` in the DAL ≥ B run-time path (``schemas.py``,
``gnc_config.py``, ``vehicles.py``, ``missions.py``, ``*_overrides.py``).

Rule #47 defines four mutually-exclusive audience buckets:

* ``operator``    — the wizard user tunes this knob during normal use.
                    REQUIRES a Vue input + ``<ModifiedBadge>`` +
                    ``UI_RUNTIME_REACH.yaml`` entry in the SAME commit.
* ``expert``      — mission engineer / researcher uses this via the API,
                    notebook, or CLI. MUST carry a ``Consumer:`` reference
                    in its ``description`` and an entry in
                    ``docs/system/EXPERT_PARAMS.yaml``.
* ``design_time`` — belongs to a design tool / CLI / codegen, NOT the
                    run-time path. ``tools/check_param_audience.py``
                    rejects any ``design_time`` field that appears in
                    ``RunRequest`` or any run-time-reachable schema.
* ``deprecated``  — legacy, scheduled for removal. MUST link to a
                    ``MOCK_DEBT.yaml`` entry with ``remove_by_session``.

Usage::

    from ._audience import audience
    from ._aliasing import CamelAliasModel
    from pydantic import Field

    class FooOverride(CamelAliasModel):
        kp_pitch: Optional[float] = Field(
            None, ge=0.0, le=100.0,
            description="Pitch-rate proportional gain (rad/s per rad).",
            **audience("operator"),
        )

The helper returns ``{"json_schema_extra": {"audience": value}}`` so it
plugs into ``Field(...)`` via ``**`` keyword expansion without colliding
with any other Pydantic option. Callers that ALREADY pass
``json_schema_extra`` should merge manually (see :func:`merge_audience`).

@req SR-RULE47-001 Rule #47 — UI Exposure Discipline (Audience Taxonomy)
"""
from __future__ import annotations

from typing import Any, Literal, Mapping, get_args

# ---------------------------------------------------------------------------
# Taxonomy
# ---------------------------------------------------------------------------

AudienceTag = Literal["operator", "expert", "design_time", "deprecated"]
"""The four mutually-exclusive Rule #47 audience values."""

VALID_AUDIENCES: frozenset[str] = frozenset(get_args(AudienceTag))
"""Runtime-checkable set of valid tags (mirror of ``AudienceTag``)."""


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def audience(value: AudienceTag) -> dict[str, Any]:
    """Emit a ``Field(...)`` keyword fragment that tags the audience.

    >>> audience("operator")
    {'json_schema_extra': {'audience': 'operator'}}
    >>> audience("expert")
    {'json_schema_extra': {'audience': 'expert'}}

    The returned dict is intended to be unpacked into ``Field``::

        Field(None, ge=0, le=100, description="...", **audience("operator"))

    Raises:
        ValueError: when ``value`` is not one of the four taxonomy tags.
            Fail-loud (Rule #13) — silently accepting a typo would defeat
            the entire Rule #47 enforcement chain.
    """
    if value not in VALID_AUDIENCES:
        raise ValueError(
            f"audience({value!r}): not one of {sorted(VALID_AUDIENCES)}; "
            "Rule #47 forbids ad-hoc tags."
        )
    return {"json_schema_extra": {"audience": value}}


def merge_audience(
    existing: Mapping[str, Any] | None,
    value: AudienceTag,
) -> dict[str, Any]:
    """Merge an audience tag into an existing ``json_schema_extra`` dict.

    Use when a Field already carries ``json_schema_extra=...`` for some
    other purpose (e.g. an OpenAPI extension) and we want to layer the
    audience tag without clobbering the existing keys::

        Field(
            None,
            json_schema_extra=merge_audience(
                {"x-foo": "bar"},
                "operator",
            ),
        )

    Raises:
        ValueError: when ``value`` is invalid or when ``existing`` already
            sets a *different* audience (the audit failure mode this
            helper exists to prevent — Rule #15 root-cause discipline:
            never overwrite a conflicting tag silently).
    """
    if value not in VALID_AUDIENCES:
        raise ValueError(
            f"merge_audience({value!r}): not one of {sorted(VALID_AUDIENCES)}; "
            "Rule #47 forbids ad-hoc tags."
        )
    merged: dict[str, Any] = dict(existing) if existing else {}
    prior = merged.get("audience")
    if prior is not None and prior != value:
        raise ValueError(
            f"merge_audience: conflicting audience tags "
            f"(existing={prior!r}, new={value!r}); Rule #47 + #15 "
            "forbid silent override."
        )
    merged["audience"] = value
    return merged


def extract_audience(json_schema_extra: Mapping[str, Any] | None) -> str | None:
    """Return the audience tag from a field's ``json_schema_extra`` dict.

    Returns ``None`` when no audience is set (the field is untagged —
    the CI gate will flag this once Rule #47 enforcement is blocking).

    >>> extract_audience({"audience": "operator"})
    'operator'
    >>> extract_audience({"audience": "expert", "x-foo": "bar"})
    'expert'
    >>> extract_audience(None)
    >>> extract_audience({})
    >>> extract_audience({"x-foo": "bar"})

    Used by ``tools/check_param_audience.py`` to read tags via the
    Pydantic model's ``model_json_schema()`` output (which surfaces
    ``json_schema_extra`` under each property).
    """
    if not json_schema_extra:
        return None
    return json_schema_extra.get("audience")


__all__ = [
    "AudienceTag",
    "VALID_AUDIENCES",
    "audience",
    "merge_audience",
    "extract_audience",
]
