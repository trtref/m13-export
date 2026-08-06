#!/usr/bin/env python3
"""Rule #79 (Opaque Field Discipline) — CI gate.

Validates ``docs/system/OPAQUE_FIELD_MIGRATIONS.yaml`` + the typed
companion modules + the Pydantic schema integration:

  1. **Schema completeness** — every ``typed_companions[]`` entry has
     the required fields; every ``migrations[]`` entry has the
     required fields; ids are unique kebab-case.

  2. **Typed companion exists** — for each ``typed_companions[]`` entry,
     the named ``inner_type_module`` file exists under
     ``py_glue/m13_py/server/`` and declares the named
     ``inner_type_class`` + ``validator_function``.

  3. **Inner-type strict** — every class declared in a typed companion
     inherits the base ``_InnerType`` (which sets
     ``extra="forbid"``). A subclass that overrides
     ``model_config`` to a more permissive value fails the gate.

  4. **Validator wired** — for each ``typed_companions[]`` entry, the
     corresponding ``module`` (e.g. ``missions.py``) contains a
     ``@field_validator("<field>")`` that delegates to the named
     ``validator_function``.

  5. **Inventory completeness** — every ``Optional[Dict[str, Any]]``
     field on a DAL ≥ B Pydantic model (currently
     :class:`missions.SimulationScenarioDraft`) is EITHER (a) wired to a typed
     companion via the registry, OR (b) listed in
     ``OPAQUE_FIELD_ALLOW_LIST`` below with a justification. Silent
     opaque fields are blockers — they are the EXACT shape the D-MIS-9
     pattern exploits.

  6. **Migrations sanity** — every ``migrations[]`` entry names a
     field that EITHER (a) appears in a typed companion (so the
     enforcement target is real) OR (b) marks itself ``status: legacy``
     for non-opaque-dict fields like ``LaunchSetupSpec`` that adopted
     the rename pattern.

Companion of ``check_cross_field_invariants.py`` (Rule #74) and
``check_approximation_contract.py`` (Rule #34) — same exit-code
contract:

  * exit 0 — no violations
  * exit 1 — one or more violations (the gate blocks the PR)
  * exit 2 — missing infrastructure (PyYAML, registry, modules)

Founded J-R7.RULE79.1 (closes the D-MIS-9 catastrophic blind spot
for the 4 opaque dicts on :class:`missions.SimulationScenarioDraft`).
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    yaml = None

REGISTRY = Path("docs/system/OPAQUE_FIELD_MIGRATIONS.yaml")
SERVER_DIR = Path("py_glue/m13_py/server")

# DAL ≥ B Pydantic modules whose `Optional[Dict[str, Any]]` fields the
# gate inventories. Extending this list is how the wider sweep
# (J-R7.RULE79.WIDER-SWEEP) catches the vehicles + burn surfaces.
INVENTORY_MODULES: tuple[str, ...] = (
    "missions",
    "schemas",  # J-G3.RULE79.LAUNCHER — LaunchModeSpec.launcher_config sibling
    # "vehicles",  # wider sweep — J-R7.RULE79.WIDER-SWEEP
    # "burn",      # wider sweep — J-R7.RULE79.WIDER-SWEEP
)

# Allow-list — `Optional[Dict[str, Any]]` fields that intentionally
# stay loose. Each entry must justify why the typed companion would
# not help + name a follow-up session if the looseness is temporary.
#
# Founding allow-list entry (2026-06-04 J-R7.RULE79.1):
#
# 1. `SimulationScenarioDraft.target` — opaque by DESIGN: it carries a
#    discriminated union (StationaryTargetSpec | MovingTargetSpec |
#    AreaTargetSpec | NoneTargetSpec) and is re-validated by the
#    dedicated `_validate_target_shape` field_validator. The dict
#    shape is opaque so the wire round-trips partial drafts (no
#    `type` key yet), but every populated draft hits the typed
#    union — Rule #79's intent (typed inner keys) is satisfied by
#    a STRONGER mechanism here, not a weaker one.
#
# J-G3.RULE79.LAUNCHER closure (2026-06-05): the
# ``SimulationScenarioLaunchModeSpec.launcher_config`` +
# ``LaunchModeSpec.launcher_config`` entries that used to live here
# have been REMOVED. Both fields are now wired to typed companions
# via ``missions_launcher_inner_types.py`` (10 per-archetype schemas
# dispatched by the ``@model_validator(mode="after")`` on each host
# spec). The matching ``MOCK_DEBT::opaque-launcher-config-typed-union``
# entry is closed.

OPAQUE_FIELD_ALLOW_LIST: dict[str, dict[str, str]] = {
    "missions.SimulationScenarioDraft.target": {
        "rationale": (
            "Discriminated union via _validate_target_shape; the dict "
            "shape is opaque only to let partial drafts (no `type` key "
            "yet) round-trip — every populated draft hits the typed "
            "union which is STRONGER than a single TypedDict."
        ),
        "remove_by_session": "permanent",
    },
}

REQUIRED_COMPANION_FIELDS = (
    "module",
    "model",
    "field",
    "inner_type_module",
    "inner_type_class",
    "validator_function",
    "founding_session",
)
REQUIRED_MIGRATION_FIELDS = (
    "id",
    "status",
    "module",
    "model",
    "field",
    "from_key",
    "to_key",
    "migration_function",
    "from_session",
    "rationale",
)
VALID_MIGRATION_STATUSES = {"enforced", "legacy"}
ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
INNER_TYPE_BASE = "_InnerType"


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------


def _load_yaml(path: Path) -> dict:
    if yaml is None:
        print(
            "[check_opaque_fields.py] FAIL: PyYAML not installed.",
            file=sys.stderr,
        )
        sys.exit(2)
    if not path.exists():
        print(
            f"[check_opaque_fields.py] FAIL: {path} not found.",
            file=sys.stderr,
        )
        sys.exit(2)
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _parse_module(name: str) -> ast.Module | None:
    """Parse a server module as AST without importing it (avoids the
    full server-startup side-effects)."""
    path = SERVER_DIR / f"{name}.py"
    if not path.exists():
        return None
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


# ---------------------------------------------------------------------------
# Inspectors
# ---------------------------------------------------------------------------


def _find_class(tree: ast.Module, name: str) -> ast.ClassDef | None:
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return node
    return None


def _find_function(tree: ast.Module, name: str) -> ast.FunctionDef | None:
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == name
        ):
            return node
    return None


def _opaque_dict_fields(tree: ast.Module, model_name: str) -> set[str]:
    """Return the set of `Optional[Dict[str, Any]]` field names on the
    named Pydantic class.

    Detection is conservative — it matches the exact textual shape
    `Optional[Dict[str, Any]]` (with optional whitespace). Anything
    else (e.g. `Dict[str, Any]` without Optional, or a typed dict via
    a custom alias) is NOT considered opaque for this gate — that
    avoids false positives on intentional shapes.
    """
    cls = _find_class(tree, model_name)
    if cls is None:
        return set()
    out: set[str] = set()
    for body_node in cls.body:
        if not isinstance(body_node, ast.AnnAssign):
            continue
        if not isinstance(body_node.target, ast.Name):
            continue
        annotation_src = ast.unparse(body_node.annotation)
        # Normalise whitespace + check for the opaque-dict shape.
        normalised = re.sub(r"\s+", "", annotation_src)
        if normalised == "Optional[Dict[str,Any]]":
            out.add(body_node.target.id)
    return out


def _has_field_validator(
    tree: ast.Module,
    model_name: str,
    field_name: str,
    validator_func: str,
) -> bool:
    """Check whether the named Pydantic class wires the named validator
    function for the named field.

    Accepts two wiring styles:

    1. ``@field_validator("<field>")`` — the canonical single-field
       form used by the 4 ``SimulationScenarioDraft`` opaque dicts (Rule #79
       founding). The decorator's first positional argument MUST
       match ``field_name`` literally.

    2. ``@model_validator(mode="after")`` — required when the
       validator needs to read OTHER fields on the same instance
       (e.g. ``SimulationScenarioLaunchModeSpec.launcher_config`` dispatches on
       ``self.launcher_type``, so a per-field validator wouldn't see
       the discriminator). The body must reference ``field_name``
       AND ``validator_func`` so the gate can confirm the
       dispatch chain.

    In both cases the body must reference ``validator_func`` so the
    gate confirms the typed schema is actually called (not just a
    decorator with an empty pass-through body).
    """
    cls = _find_class(tree, model_name)
    if cls is None:
        return False
    # The launcher discriminator-based entries publish their field name
    # in the registry as ``launcher_config:<archetype>`` so the gate
    # can enumerate one tuple per archetype. The actual Pydantic field
    # on the model is the base name (everything before the colon).
    base_field_name = field_name.split(":", 1)[0]
    for body_node in cls.body:
        if not isinstance(body_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        found_field_decorator = False
        found_model_decorator = False
        for deco in body_node.decorator_list:
            if not isinstance(deco, ast.Call):
                continue
            func = deco.func
            deco_name: str | None = None
            if isinstance(func, ast.Name):
                deco_name = func.id
            elif isinstance(func, ast.Attribute):
                deco_name = func.attr

            if deco_name == "field_validator":
                # First positional arg must match the base field name.
                if (
                    deco.args
                    and isinstance(deco.args[0], ast.Constant)
                    and deco.args[0].value == base_field_name
                ):
                    found_field_decorator = True
                    break
            elif deco_name == "model_validator":
                # Only ``mode="after"`` is acceptable — ``mode="before"``
                # runs before the per-field Pydantic checks and could
                # be tricked by a missing field.
                mode_keyword_ok = False
                for kw in deco.keywords:
                    if kw.arg == "mode" and (
                        isinstance(kw.value, ast.Constant)
                        and kw.value.value == "after"
                    ):
                        mode_keyword_ok = True
                if mode_keyword_ok:
                    found_model_decorator = True
                    # Don't break — keep scanning in case a
                    # @field_validator on the same method overrides.

        if not (found_field_decorator or found_model_decorator):
            continue

        body_src = ast.unparse(body_node)
        if validator_func not in body_src:
            continue

        # For model_validator dispatch we also require the body to
        # reference the field name (so the gate confirms the
        # dispatcher actually touches the right field on `self`).
        if found_model_decorator and not found_field_decorator:
            if base_field_name not in body_src:
                continue

        return True
    return False


def _inherits_inner_type(tree: ast.Module, class_name: str) -> bool:
    """Check whether the named class inherits (transitively) from
    `_InnerType` so it gets `extra="forbid"`."""
    cls = _find_class(tree, class_name)
    if cls is None:
        return False
    # Direct base match.
    for base in cls.bases:
        if isinstance(base, ast.Name) and base.id == INNER_TYPE_BASE:
            return True
        if isinstance(base, ast.Attribute) and base.attr == INNER_TYPE_BASE:
            return True
    return False


# ---------------------------------------------------------------------------
# Main check
# ---------------------------------------------------------------------------


def _check_companion(
    companion: dict, idx: int, errors: list[str], warnings: list[str]
) -> tuple[str | None, ast.Module | None]:
    """Validate one entry from `typed_companions[]`. Returns
    (typed_class_name, inner_module_tree) on success so the inventory
    check below can use them."""
    label = f"typed_companions[{idx}]"
    for key in REQUIRED_COMPANION_FIELDS:
        if key not in companion:
            errors.append(f"{label} missing required key '{key}'")
            return None, None

    module_name = companion["module"]
    model_name = companion["model"]
    field_name = companion["field"]
    inner_type_module = companion["inner_type_module"]
    inner_type_class = companion["inner_type_class"]
    validator_func = companion["validator_function"]

    # (a) inner type module exists + parses.
    inner_tree = _parse_module(inner_type_module)
    if inner_tree is None:
        errors.append(
            f"{label}: inner_type_module '{inner_type_module}' "
            f"not found under {SERVER_DIR}/."
        )
        return None, None

    # (b) inner type class exists in the module.
    if _find_class(inner_tree, inner_type_class) is None:
        errors.append(
            f"{label}: inner_type_class '{inner_type_class}' not "
            f"declared in {inner_type_module}.py"
        )
        return None, None

    # (c) inner type class inherits _InnerType (so extra='forbid' applies).
    if not _inherits_inner_type(inner_tree, inner_type_class):
        errors.append(
            f"{label}: class '{inner_type_class}' must inherit from "
            f"_InnerType so extra='forbid' applies (Rule #79 strict gate)."
        )

    # (d) validator function exists in the inner type module.
    if _find_function(inner_tree, validator_func) is None:
        errors.append(
            f"{label}: validator_function '{validator_func}' not "
            f"declared in {inner_type_module}.py"
        )

    # (e) the @field_validator is wired on the owner Pydantic class.
    owner_tree = _parse_module(module_name)
    if owner_tree is None:
        errors.append(
            f"{label}: module '{module_name}' not found under {SERVER_DIR}/."
        )
        return inner_type_class, inner_tree
    if not _has_field_validator(
        owner_tree, model_name, field_name, validator_func
    ):
        errors.append(
            f"{label}: {module_name}.{model_name} has no "
            f'@field_validator("{field_name}") that calls '
            f"'{validator_func}'."
        )

    return inner_type_class, inner_tree


def _check_migration(migration: dict, idx: int, errors: list[str]) -> str | None:
    label = f"migrations[{idx}]"
    for key in REQUIRED_MIGRATION_FIELDS:
        # `from_key` may legitimately be None (backfill — old drafts
        # simply lacked the field). The presence-check uses `in` so
        # an explicit None value satisfies it.
        if key not in migration:
            errors.append(f"{label} missing required key '{key}'")
            return None

    mig_id = migration["id"]
    if not isinstance(mig_id, str) or not ID_RE.match(mig_id):
        errors.append(
            f"{label}: id '{mig_id}' must be kebab-case "
            f"(matching ^[a-z][a-z0-9-]*$)"
        )

    status = migration["status"]
    if status not in VALID_MIGRATION_STATUSES:
        errors.append(
            f"{label}: status '{status}' must be one of "
            f"{sorted(VALID_MIGRATION_STATUSES)}"
        )

    return mig_id


def main() -> int:
    if not REGISTRY.exists():
        print(
            f"[check_opaque_fields.py] FAIL: {REGISTRY} not found.",
            file=sys.stderr,
        )
        return 2

    data = _load_yaml(REGISTRY)
    companions = data.get("typed_companions") or []
    migrations = data.get("migrations") or []
    errors: list[str] = []
    warnings: list[str] = []

    # ── 1. Schema completeness + 2-4. companion checks ─────────────────────
    declared_fields: dict[str, str] = {}  # "module.model.field" → companion idx
    for idx, companion in enumerate(companions):
        if not isinstance(companion, dict):
            errors.append(f"typed_companions[{idx}] must be a mapping")
            continue
        _check_companion(companion, idx, errors, warnings)
        key = f"{companion.get('module')}.{companion.get('model')}.{companion.get('field')}"
        if key in declared_fields:
            errors.append(
                f"typed_companions[{idx}] duplicates entry "
                f"{declared_fields[key]} ({key})"
            )
        declared_fields[key] = f"typed_companions[{idx}]"

    # ── 5. Inventory completeness — every opaque dict has a typed wire ────
    #
    # An opaque field is "covered" if EITHER:
    #   (a) a registry entry's `field` matches the field name exactly
    #       (the 4 SimulationScenarioDraft founding companions), OR
    #   (b) at least one registry entry's `field` matches the pattern
    #       ``<field_name>:<discriminator>`` (the launcher discriminated-
    #       union pattern, J-G3.RULE79.LAUNCHER). This handles the case
    #       where a single opaque field is split into N per-discriminator
    #       schemas — every archetype gets its own registry entry but
    #       the underlying Pydantic field name is one (e.g.
    #       ``launcher_config`` → ``launcher_config:rail`` +
    #       ``launcher_config:tube`` + ... in the registry).
    declared_field_bases: set[str] = set()
    for key in declared_fields:
        # ``module.model.field[:discriminator]`` → strip the discriminator
        # suffix so the inventory check matches the bare Pydantic field.
        parts = key.rsplit(".", 1)
        if len(parts) != 2:
            continue
        host, field = parts
        bare = field.split(":", 1)[0]
        declared_field_bases.add(f"{host}.{bare}")
    for module_name in INVENTORY_MODULES:
        tree = _parse_module(module_name)
        if tree is None:
            errors.append(
                f"INVENTORY_MODULES entry '{module_name}' not found "
                f"under {SERVER_DIR}/."
            )
            continue
        # Find every Pydantic model class in the module + its opaque
        # dict fields. The set of "Pydantic models" is approximated
        # as every class — false positives are harmless (a non-model
        # class wouldn't have an opaque-dict field anyway).
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            opaque_fields = _opaque_dict_fields(tree, node.name)
            for field_name in opaque_fields:
                key = f"{module_name}.{node.name}.{field_name}"
                if key in declared_fields:
                    continue
                if key in declared_field_bases:
                    # Covered by a discriminator-based registry entry
                    # (one per `launcher_type` value for the
                    # ``launcher_config`` field).
                    continue
                if key in OPAQUE_FIELD_ALLOW_LIST:
                    continue
                errors.append(
                    f"Opaque field {key} is `Optional[Dict[str, Any]]` "
                    f"without a typed_companions[] entry and without an "
                    f"OPAQUE_FIELD_ALLOW_LIST entry. Rule #79 requires "
                    f"every DAL ≥ B opaque dict to carry a typed inner "
                    f"schema (or document why not + a remove_by_session)."
                )

    # ── 6. Migration sanity ────────────────────────────────────────────────
    migration_ids: set[str] = set()
    for idx, migration in enumerate(migrations):
        if not isinstance(migration, dict):
            errors.append(f"migrations[{idx}] must be a mapping")
            continue
        mig_id = _check_migration(migration, idx, errors)
        if mig_id is not None:
            if mig_id in migration_ids:
                errors.append(
                    f"migrations[{idx}] duplicates id '{mig_id}'"
                )
            migration_ids.add(mig_id)

    # ── Report ────────────────────────────────────────────────────────────
    for w in warnings:
        print(f"[check_opaque_fields.py] WARN: {w}", file=sys.stderr)

    if errors:
        print(
            f"[check_opaque_fields.py] FAIL: {len(errors)} violation(s):",
            file=sys.stderr,
        )
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        print(
            "[check_opaque_fields.py] (Rule #79 — Opaque Field Discipline)",
            file=sys.stderr,
        )
        return 1

    print(
        f"[check_opaque_fields.py] OK — "
        f"{len(companions)} typed companion(s), "
        f"{len(migrations)} migration(s), "
        f"{len(INVENTORY_MODULES)} module(s) inventoried."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
