"""Runtime validator — checks values against MDB ranges.

The MDB declares a ``range`` for every numeric parameter; the validator
guards every server-side ingestion point so that out-of-range values can
never enter the system silently.

Used by:
    * ``py_glue/m13_py/server/mdb.py`` — POST /api/mdb/validate
    * ``py_glue/m13_py/server/telemetry_validator.py`` (R3.15.5) — runtime WS frames
    * Future command pipeline (R5.12) — every command argument validated

Phase: R3.15 — MDB foundation.
@req SR-MDB-004 Out-of-range values rejected at ingestion.
@req SR-MDB-014 Telemetry stream values gated by MDB ranges at runtime.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from .parameters_generated import COMMANDS, PARAMETERS, CommandMeta, ParameterMeta


class MdbValidationError(ValueError):
    """Raised when a value fails MDB validation."""


# ---------------------------------------------------------------------------
# Type coercion table
# ---------------------------------------------------------------------------
_INT_TYPES = {"int32", "int64", "uint32", "uint64"}
_FLOAT_TYPES = {"double", "float"}


def _coerce_numeric(value: Any, mdb_type: str, name: str) -> float:
    """Coerce ``value`` to a Python float for range comparison.

    Raises :class:`MdbValidationError` if the value is not numeric.
    Booleans are rejected explicitly (Python treats bool as int subclass).
    """
    if isinstance(value, bool):
        raise MdbValidationError(
            f"parameter '{name}' expects numeric type '{mdb_type}', got bool"
        )
    if isinstance(value, (int, float)):
        if mdb_type in _INT_TYPES and not isinstance(value, int):
            # Allow integer-valued floats; reject genuine floats for int parameters.
            if float(value).is_integer():
                return float(value)
            raise MdbValidationError(
                f"parameter '{name}' expects integer type '{mdb_type}', "
                f"got non-integer float {value}"
            )
        return float(value)
    raise MdbValidationError(
        f"parameter '{name}' expects numeric type '{mdb_type}', got {type(value).__name__}"
    )


def validate_value(name: str, value: Any) -> ParameterMeta:
    """Validate ``value`` against MDB metadata for parameter ``name``.

    Returns the resolved :class:`ParameterMeta` on success.
    Raises :class:`MdbValidationError` on:
      * unknown parameter name
      * type mismatch
      * range violation (numeric parameters)
    """
    meta = PARAMETERS.get(name)
    if meta is None:
        raise MdbValidationError(f"unknown MDB parameter: {name!r}")

    mdb_type = meta.type
    if mdb_type == "bool":
        if not isinstance(value, bool):
            raise MdbValidationError(
                f"parameter '{name}' expects bool, got {type(value).__name__}"
            )
        return meta
    if mdb_type == "string":
        if not isinstance(value, str):
            raise MdbValidationError(
                f"parameter '{name}' expects string, got {type(value).__name__}"
            )
        return meta

    # Numeric path: coerce + range-check.
    numeric = _coerce_numeric(value, mdb_type, name)
    # Non-finite values (NaN, ±Inf) are NEVER acceptable for a
    # physically-meaningful telemetry value. NaN compares False
    # against any bound, so the range check below would silently
    # accept it; reject explicitly.
    if not math.isfinite(numeric):
        raise MdbValidationError(
            f"parameter '{name}' value {numeric} is not finite "
            f"(NaN/±Inf rejected, unit={meta.unit})"
        )
    if meta.range is not None:
        rmin, rmax = meta.range
        if numeric < rmin or numeric > rmax:
            raise MdbValidationError(
                f"parameter '{name}' value {numeric} outside range "
                f"[{rmin}, {rmax}] (unit={meta.unit})"
            )
    return meta


def validate_command(name: str, args: Mapping[str, Any] | None = None) -> CommandMeta:
    """Validate that ``args`` are well-formed for command ``name``.

    Each argument is range-checked / value-checked according to its
    declared ``CommandArg`` spec. Extra args (not declared in MDB) are rejected.
    """
    meta = COMMANDS.get(name)
    if meta is None:
        raise MdbValidationError(f"unknown MDB command: {name!r}")

    args = args or {}
    declared = {a.name: a for a in meta.args}
    extras = set(args.keys()) - set(declared.keys())
    if extras:
        raise MdbValidationError(
            f"command '{name}' got unexpected args: {sorted(extras)}"
        )

    for arg_name, arg_spec in declared.items():
        if arg_name not in args:
            raise MdbValidationError(f"command '{name}' missing arg: {arg_name!r}")
        value = args[arg_name]
        if arg_spec.type == "string":
            if not isinstance(value, str):
                raise MdbValidationError(
                    f"command '{name}' arg '{arg_name}' must be string"
                )
            if arg_spec.max_length is not None and len(value) > arg_spec.max_length:
                raise MdbValidationError(
                    f"command '{name}' arg '{arg_name}' exceeds max_length="
                    f"{arg_spec.max_length}"
                )
        elif arg_spec.type == "enum":
            if value not in arg_spec.values:
                raise MdbValidationError(
                    f"command '{name}' arg '{arg_name}' must be one of "
                    f"{list(arg_spec.values)}; got {value!r}"
                )
        elif arg_spec.type in _FLOAT_TYPES or arg_spec.type in _INT_TYPES:
            numeric = _coerce_numeric(value, arg_spec.type, f"{name}.{arg_name}")
            if arg_spec.range is not None:
                rmin, rmax = arg_spec.range
                if numeric < rmin or numeric > rmax:
                    raise MdbValidationError(
                        f"command '{name}' arg '{arg_name}' value {numeric} "
                        f"outside range [{rmin}, {rmax}]"
                    )
        else:
            # Unknown arg type — be strict, fail rather than silently accept.
            raise MdbValidationError(
                f"command '{name}' arg '{arg_name}' has unsupported type "
                f"'{arg_spec.type}'"
            )
    return meta


__all__ = ["MdbValidationError", "validate_value", "validate_command"]
