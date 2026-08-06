"""Direct reader for ``docs/system/MDB.yaml``.

The :mod:`m13_py.mdb.parameters_generated` module exposes the *generated*
catalog (frozen at codegen time). This module loads the *live* YAML — useful
for tooling, the FastAPI server, and parity tests that compare codegen
output against the canonical source.

Phase: R3.15 — MDB foundation.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, Tuple

import yaml

# ---------------------------------------------------------------------------
# Source location resolution
# ---------------------------------------------------------------------------
def _resolve_mdb_path() -> Path:
    """Walk up from this file until we find the repo root containing docs/system/MDB.yaml."""
    here = Path(__file__).resolve()
    for ancestor in here.parents:
        candidate = ancestor / "docs" / "system" / "MDB.yaml"
        if candidate.exists():
            return candidate
    # Fall back to the canonical location even if missing (call sites will error meaningfully).
    return here.parents[3] / "docs" / "system" / "MDB.yaml"


MDB_YAML_PATH: Path = _resolve_mdb_path()


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------
def load_mdb(path: Path | None = None) -> Dict[str, Any]:
    """Load the MDB YAML and return the parsed dict.

    Raises :class:`FileNotFoundError` if the file is missing.
    """
    target = path or MDB_YAML_PATH
    if not target.exists():
        raise FileNotFoundError(f"MDB source not found: {target}")
    with target.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"MDB YAML did not parse to a dict: {target}")
    return data


def source_sha256(path: Path | None = None) -> str:
    """Return the SHA-256 of the raw bytes of the MDB YAML."""
    target = path or MDB_YAML_PATH
    if not target.exists():
        raise FileNotFoundError(f"MDB source not found: {target}")
    return hashlib.sha256(target.read_bytes()).hexdigest()


def parameter_categories(mdb: Dict[str, Any] | None = None) -> Tuple[str, ...]:
    """Return the sorted set of category strings used in MDB parameters."""
    data = mdb or load_mdb()
    cats = {
        spec.get("category", "")
        for spec in data.get("parameters", {}).values()
        if isinstance(spec, dict)
    }
    cats.discard("")
    return tuple(sorted(cats))


__all__ = ["MDB_YAML_PATH", "load_mdb", "source_sha256", "parameter_categories"]
