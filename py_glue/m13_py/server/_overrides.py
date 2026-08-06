"""Shared base model for operator-tunable override schemas (Rule #47).

Phase 0.3 of ``UI_PARAMETER_REACH_PLAN.md``. Provides a single
:class:`OperatorOverride` base that:

* Inherits ``CamelAliasModel`` (Rule #14 — TS↔Py schema parity via
  camelCase aliases + ``extra="forbid"``).
* Forces every field declared on the subclass to carry a Rule #47
  ``audience`` tag, raising at class-construction time when a field
  is untagged. This is a **stronger** check than the import-time CI
  gate: it fails the test suite the moment a developer adds an
  untagged field to an override class, before any commit can hide it.

Usage::

    from ._overrides import OperatorOverride
    from ._audience import audience
    from pydantic import Field

    class PidPitchOverride(OperatorOverride):
        '''Operator-tunable pitch-channel PID gains (DAL B).'''

        kp: Optional[float] = Field(
            None, ge=0.0, le=100.0,
            description="Pitch-rate proportional gain (rad/s per rad).",
            **audience("operator"),
        )
        ki: Optional[float] = Field(
            None, ge=0.0,
            description="Pitch-rate integral gain.",
            **audience("operator"),
        )

If a future field is added without ``**audience(...)``, instantiating
the class raises a :class:`MissingAudienceError` listing the offenders.
Subclasses that legitimately need ``expert``/``design_time``/
``deprecated`` fields tag them the same way — the check only requires
the tag to be PRESENT, not to be any specific value.

@req SR-RULE47-003 Rule #47 — operator-override base
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from ._aliasing import CamelAliasModel
from ._audience import VALID_AUDIENCES


class MissingAudienceError(TypeError):
    """Raised when an ``OperatorOverride`` subclass declares a field
    without an ``audience`` tag (Rule #47 — UI Exposure Discipline)."""


def _audience_of(field_info: Any) -> str | None:
    """Read the audience tag off a Pydantic v2 FieldInfo, if any."""
    extra = getattr(field_info, "json_schema_extra", None)
    if isinstance(extra, dict):
        tag = extra.get("audience")
        if isinstance(tag, str):
            return tag
    return None


def _untagged_fields(model_cls: type[BaseModel]) -> list[str]:
    """Return the names of fields declared on *model_cls* with no audience."""
    out: list[str] = []
    model_fields = getattr(model_cls, "model_fields", {}) or {}
    for name, info in model_fields.items():
        if _audience_of(info) is None:
            out.append(name)
    return out


def _invalid_tag_fields(model_cls: type[BaseModel]) -> list[tuple[str, str]]:
    """Return ``[(field, bad_tag), ...]`` for fields with non-enum tags."""
    bad: list[tuple[str, str]] = []
    model_fields = getattr(model_cls, "model_fields", {}) or {}
    for name, info in model_fields.items():
        tag = _audience_of(info)
        if tag is None:
            continue
        if tag not in VALID_AUDIENCES:
            bad.append((name, tag))
    return bad


class OperatorOverride(CamelAliasModel):
    """Pydantic base class that enforces Rule #47 audience tagging.

    Every field declared directly on a subclass MUST carry an audience
    tag (via ``**audience(...)`` from ``server._audience``). The check
    runs once, at class-construction time, via ``__init_subclass__`` —
    so the failure surfaces at import time / first test run, not buried
    in a CI report.

    Subclasses inherit ``CamelAliasModel``'s contract:
    * ``alias_generator=to_camel`` (snake_case ↔ camelCase wire format)
    * ``populate_by_name=True``
    * ``extra="forbid"``
    """

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        # Use ``__pydantic_init_subclass__`` (NOT ``__init_subclass__``):
        # Pydantic v2's metaclass populates ``model_fields`` AFTER the
        # standard ``__init_subclass__`` runs but BEFORE this hook fires.
        # See https://docs.pydantic.dev/latest/api/base_model/#pydantic.BaseModel.__pydantic_init_subclass__
        super().__pydantic_init_subclass__(**kwargs)

        untagged = _untagged_fields(cls)
        invalid = _invalid_tag_fields(cls)

        problems: list[str] = []
        if untagged:
            problems.append(
                f"{len(untagged)} untagged field(s): {sorted(untagged)}"
            )
        if invalid:
            problems.append(
                f"{len(invalid)} invalid tag(s): {invalid}"
            )

        if problems:
            raise MissingAudienceError(
                f"OperatorOverride subclass {cls.__qualname__!r} violates "
                "Rule #47 (UI Exposure Discipline). Every Field MUST carry "
                "`**audience(...)`. Issues:\n  - "
                + "\n  - ".join(problems)
                + "\nSee py_glue/m13_py/server/_audience.py for the helper."
            )


__all__ = [
    "MissingAudienceError",
    "OperatorOverride",
]
