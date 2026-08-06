"""Shared Pydantic base models for camelCase ↔ snake_case wire format.

Single source of truth for the alias-generation pattern used across
``vehicles.py``, ``missions.py``, ``gnc_config.py``, ``sensor_library.py``,
``schemas.py``, and any future endpoint module.

Two base classes are exported:

* :class:`CamelAliasModel` — auto-generates camelCase aliases from
  snake_case field names via ``alias_generator``.  Use when the TS
  interface mirrors the Python model 1:1 and no per-field ``alias=``
  overrides are needed (e.g. ``FrameSpec``, ``LaunchSiteSpec``).

* :class:`StrictModel` — same ``populate_by_name`` + ``extra="forbid"``
  contract but **no** auto alias generator.  Use when individual fields
  carry explicit ``alias="camelCase"`` annotations (e.g. the 25 models
  in ``gnc_config.py``).

Both accept input in either naming convention and reject unknown fields.

Also exported (J-R7.RULE71.MISSIONS, Rule #23 reusability promotion):
:func:`normalize_patch_keys` — schema-aware snake → camel key rewriter
used by every ``_merge_patch`` to keep the deep-merged dict in a single
canonical shape (prevents the J-R7.RULE14.MIX ``extra_forbidden`` 422
that surfaces when a TS interface mixes ``length_m`` snake with
``wallThicknessMm`` camel and the deep merge keeps BOTH spellings).

@req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #14 — single alias source.
@req SR-DSN-WIZARD-MERGE-PARITY-001 Rule #23 + Rule #14 — shared
     ``_merge_patch`` normalizer for every alias-model wizard surface
     (vehicles + missions today, gnc + burn future).
"""
from __future__ import annotations

from typing import Any, Dict

from pydantic import BaseModel, ConfigDict


def to_camel(snake: str) -> str:
    """Convert a snake_case name to camelCase for the wire format.

    >>> to_camel("wall_thickness_mm")
    'wallThicknessMm'
    >>> to_camel("id")
    'id'
    """
    head, *tail = snake.split("_")
    return head + "".join(part.title() for part in tail)


class CamelAliasModel(BaseModel):
    """Base that auto-generates camelCase aliases from snake_case fields.

    Round-trips ``camelCase ↔ snake_case`` without per-field annotations.
    ``model_dump(by_alias=True)`` emits camelCase for the UI;
    ``populate_by_name=True`` lets Python callers stay in snake_case.
    """

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
    )


class StrictModel(BaseModel):
    """Base with ``populate_by_name`` + ``extra="forbid"`` but no auto alias.

    Use when fields carry explicit ``alias="camelCase"`` annotations
    (e.g. ``gnc_config.py`` sensor overrides).
    """

    model_config = ConfigDict(
        populate_by_name=True,
        extra="forbid",
    )


# ---------------------------------------------------------------------------
# Patch-key normaliser — J-R7.RULE71.MISSIONS promotion (Rule #23 + #14)
#
# Originally added in J-R7.RULE14.MIX (2026-06-04 vehicles) as a module-
# private helper. Promoted to the shared module on the same day's
# J-R7.RULE71.MISSIONS closure because the missions deep-merge upgrade
# hit the IDENTICAL ``extra_forbidden`` 422 — Rule #23: one normaliser
# for every alias-model ``_merge_patch``, not one per endpoint.
# ---------------------------------------------------------------------------


def is_alias_model(cls: Any) -> bool:
    """Return ``True`` if ``cls`` is a Pydantic model that uses the
    camelCase alias generator (i.e. inherits from :class:`CamelAliasModel`
    or any future model that adopts the same ``alias_generator=to_camel``
    configuration).

    Detection is by config inspection, not by ``isinstance``, so the
    rule works for any future model that adopts the same convention
    without needing to inherit from the named base class explicitly.
    """
    if not (isinstance(cls, type) and hasattr(cls, "model_config")):
        return False
    cfg = getattr(cls, "model_config", {})
    try:
        return cfg.get("alias_generator") is to_camel
    except AttributeError:
        return False


def _unwrap_annotation(annotation: Any) -> Any:
    """Strip ``Optional[X]`` / ``Union[X, None]`` / ``List[X]`` /
    ``Tuple[X, ...]`` wrappers to get to the inner Pydantic model type
    (or whatever leaf type sits inside). Returns the unwrapped type,
    or ``None`` if the leaf isn't a usable class (e.g. ``Any``, scalars,
    ``Dict[str, Any]``).
    """
    from typing import Union, get_args, get_origin
    import types as _types

    if annotation is None or annotation is type(None):
        return None
    origin = get_origin(annotation)
    if origin is None:
        return annotation if isinstance(annotation, type) else None
    # Optional[X] = Union[X, None] — pick the non-None arm.
    if origin is Union or (
        hasattr(_types, "UnionType") and isinstance(annotation, _types.UnionType)
    ):
        non_none = [a for a in get_args(annotation) if a is not type(None)]
        if len(non_none) == 1:
            return _unwrap_annotation(non_none[0])
        return None  # complex Union with multiple non-None arms — bail
    if origin in (list, tuple):
        args = get_args(annotation)
        if args:
            return _unwrap_annotation(args[0])
        return None
    return None  # Dict, Callable, etc. — no inner model to recurse into


def normalize_patch_keys(patch: Any, model_cls: Any = None) -> Any:
    """Recursively convert snake_case keys in ``patch`` to camelCase
    aliases — but ONLY for fields whose target Pydantic model uses the
    camelCase alias generator (a :class:`CamelAliasModel` subclass).

    Rule #14 (Schema Parity) + Rule #23 (Reusability) — F10 schema-drift
    closure originally founded in J-R7.RULE14.MIX (vehicles, 2026-06-04)
    and promoted to this shared module in J-R7.RULE71.MISSIONS the same
    day so missions + every future ``_merge_patch`` caller can route
    through ONE normaliser.

    Background
    ----------
    The TypeScript draft interfaces mix snake_case and camelCase keys
    (e.g. ``frame.length_m`` snake + ``frame.wallThicknessMm`` camel,
    or ``launchSetup.attitude_deg`` snake + ``launchSetup`` camel
    parent). Both shapes are individually accepted by Pydantic when the
    model uses ``populate_by_name=True`` (the field name AND the alias
    are valid inputs). What Pydantic does NOT accept is BOTH names for
    the same field in the same input dict — that trips
    ``extra_forbidden``.

    Pre-J-R7.RULE71.* ``_merge_patch`` used a SHALLOW merge that
    REPLACED ``base[parent]`` entirely with ``patch[parent]``. The
    Pydantic validator then saw a single shape (whatever the TS sent)
    and accepted it — the mixed naming was masked by the shape
    replacement.

    The Rule #71 deep merge preserves base keys (which come out of
    ``model_dump(by_alias=True)`` in camelCase) and adds patch keys
    verbatim. When the patch carries ``parent.field_a`` (snake) but
    the base already has ``parent.fieldA`` (camel alias), the merged
    dict holds BOTH. Pydantic then trips ``extra_forbidden`` on
    ``field_a`` because the alias has already absorbed the value —
    surfacing as the 422 the wizard sees on every save.

    Fix (root-cause per Rule #15)
    ----------------------------
    Walk the patch with the target model class in hand. At each level:

      * If the current target is a :class:`CamelAliasModel` subclass,
        rewrite snake_case field names to their canonical camelCase
        aliases so the patch shape matches the base shape (which is
        always emitted in alias form via ``model_dump(by_alias=True)``).
      * If the current target is a plain :class:`BaseModel` (e.g.
        ``StagePreviewInput`` in ``propulsion_preview.py`` — no alias
        generator), pass keys through verbatim. The author of that
        model chose snake_case as the wire format; rewriting would
        break it.
      * If the target is unknown (the patch carries a key the model
        doesn't declare), pass through verbatim — Pydantic's
        ``extra_forbidden`` will catch it loud with the operator's
        original spelling.

    Edge cases
    ----------
    * ``length_m`` and ``lengthM`` both present in the patch → after
      normalisation both become ``lengthM`` → the second-seen key wins
      (standard Python dict semantics). Pydantic accepts the single
      surviving entry. Rare, well-defined.
    * Typo with underscore (``lenght_m``) → becomes ``lenghtM`` →
      Pydantic rejects as ``extra_forbidden`` with the canonicalised
      form, which is the spelling the operator should fix.
    * String VALUES with underscores (e.g. ``cloneSource: 'aim9_lite'``)
      → walked only as VALUES, never as keys. The catalog id survives.
    * ``Optional[StagePreviewInput]`` field on a :class:`CamelAliasModel`
      parent → at the parent level, ``propulsion`` stays as-is (already
      camel-friendly single word); recursion descends into the value
      with target ``StagePreviewInput`` (plain :class:`BaseModel`), so
      inner keys like ``dry_mass_kg`` pass through verbatim instead of
      being rewritten to ``dryMassKg`` (which Pydantic would then
      reject).
    * Lists of dicts (e.g. ``stages: [{index: 1, mass_properties: ...}]``)
      → recursed element-by-element with the item type extracted from
      the ``List[X]`` annotation. Same canonicalisation applies at
      every depth.

    Verified by
    -----------
    * :file:`py_glue/tests/test_vehicles_schema_drift_mixed_shape.py`
      — 14 tests covering the founding mixed-shape patches + edge
      cases + parameterised helper-direct coverage (vehicles surface).
    * :file:`py_glue/tests/test_missions_mutation_concurrency.py`
      — 12 tests including ``test_partial_nested_patch_preserves_sibling_keys``
      which would 422 without this normaliser when the launchSetup
      patch sends snake_case keys.
    """
    if isinstance(patch, list):
        # For ``List[X]`` / ``Tuple[X, ...]`` fields, descend into items
        # carrying the inner-element type (if we can recover it).
        item_type = _unwrap_annotation(model_cls) if model_cls else None
        return [normalize_patch_keys(item, item_type) for item in patch]
    if not isinstance(patch, dict):
        return patch

    # Decide rewrite policy from the CURRENT model context.
    rewrite_keys = is_alias_model(model_cls)
    fields = (
        getattr(model_cls, "model_fields", {}) if isinstance(model_cls, type) else {}
    )

    # Pre-compute a {field_name|alias -> field_name} index so the
    # recursion can find the child annotation regardless of which form
    # the patch used.
    name_index: Dict[str, str] = {}
    for fname, finfo in fields.items():
        name_index[fname] = fname
        alias = getattr(finfo, "alias", None)
        if alias:
            name_index[alias] = fname

    out: Dict[str, Any] = {}
    for key, value in patch.items():
        # Resolve the canonical field name (used for child-type lookup
        # only — the OUTPUT key follows the rewrite policy above).
        field_name = name_index.get(key)
        if field_name is None and rewrite_keys and "_" in key:
            # The key isn't a known field name OR alias verbatim, but
            # might match a field once canonicalised. Try its camelCase
            # form against the alias index.
            field_name = name_index.get(to_camel(key))

        # Drill into the child type for the recursive call.
        child_type = None
        if field_name and field_name in fields:
            child_type = _unwrap_annotation(fields[field_name].annotation)

        # Compute the output key.
        if rewrite_keys and "_" in key:
            new_key = to_camel(key)
        else:
            new_key = key

        out[new_key] = normalize_patch_keys(value, child_type)
    return out
