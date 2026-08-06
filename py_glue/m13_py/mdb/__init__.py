"""m13_py.mdb — runtime access to the JIHAD Mission Database.

The MDB is the single source of truth for every telemetry parameter and
command in the JIHAD GNC system. This Python package provides:

  * :data:`PARAMETERS`      — generated dict[name → ParameterMeta]
  * :data:`COMMANDS`        — generated dict[name → CommandMeta]
  * :func:`reader.load_mdb` — load + validate ``docs/system/MDB.yaml`` directly
  * :func:`validator.validate_value` — range-check a value against MDB
  * :data:`SCHEMA_SHA256`   — sha256 of the source YAML (drift detection)
  * :data:`cpp`             — C++ runtime mirror (R3.15.3, optional)

The catalog itself (``parameters_generated.py``) is produced by
``tools/mdb_codegen.py`` from ``docs/system/MDB.yaml`` — keep them in sync.

The C++ runtime ``cpp`` exposes the same catalog through the C++
``MdbRegistry`` — used for parity tests and for code paths that need to
call the C++ validator from Python.

Phase: R3.15 — Mission Database foundation.
@req SR-MDB-001 single source of truth
@req SR-MDB-005 Python ↔ MDB.yaml parity
@req SR-MDB-006 C++ ↔ Python catalog parity
"""
from __future__ import annotations

from .parameters_generated import (
    ALGORITHMS,
    COMMANDS,
    COMPONENTS,
    PARAMETERS,
    SCHEMA_SHA256,
    SCHEMA_VERSION,
    AlgorithmMeta,
    CommandArg,
    CommandMeta,
    ComponentMeta,
    ParameterMeta,
)
from .reader import MDB_YAML_PATH, load_mdb, source_sha256
from .validator import (
    MdbValidationError,
    validate_command,
    validate_value,
)

# R3.15.3 — Optional C++ runtime mirror. If the native extension is not built
# (or built without the mdb submodule), ``cpp`` is None — callers should guard.
try:
    import jihad_py as _native_mdb_pkg
    cpp = getattr(_native_mdb_pkg, "mdb", None)
except ImportError:
    cpp = None

__all__ = [
    # Generated catalog
    "PARAMETERS",
    "COMMANDS",
    "ALGORITHMS",
    "COMPONENTS",
    "SCHEMA_SHA256",
    "SCHEMA_VERSION",
    "ParameterMeta",
    "CommandArg",
    "CommandMeta",
    "AlgorithmMeta",
    "ComponentMeta",
    # Reader
    "MDB_YAML_PATH",
    "load_mdb",
    "source_sha256",
    # Validator
    "MdbValidationError",
    "validate_value",
    "validate_command",
    # C++ runtime (R3.15.3) — None when native extension unavailable
    "cpp",
]
