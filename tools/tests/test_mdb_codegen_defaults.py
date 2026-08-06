"""Rule #59 tests for typed MDB defaults consumed by ParameterStore."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CODEGEN = REPO_ROOT / "tools" / "mdb_codegen.py"


def _load_codegen():
    spec = importlib.util.spec_from_file_location("mdb_codegen_defaults", CODEGEN)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _mdb(*, default=100, param_type: str = "uint32", bounds=None):
    return {
        "mdb_version": {"major": 1, "minor": 0, "patch": 0},
        "parameters": {
            "scheduler.guidance_rate_hz": {
                "type": param_type,
                "unit": "Hz",
                "range": [10, 200] if bounds is None else bounds,
                "dal": "B",
                "srs_refs": ["SR-PARAM-001"],
                "category": "tuning",
                "description_en": "Guidance cadence.",
                "description_ar": "معدل التوجيه.",
                **({} if default is _MISSING else {"default": default}),
            }
        },
        "commands": {},
    }


_MISSING = object()


def test_tuning_parameter_requires_explicit_default() -> None:
    codegen = _load_codegen()
    with pytest.raises(codegen.MdbSchemaError, match="missing required 'default'"):
        codegen.validate_mdb(_mdb(default=_MISSING))


def test_integer_default_must_be_integral() -> None:
    codegen = _load_codegen()
    with pytest.raises(codegen.MdbSchemaError, match="must be integral"):
        codegen.validate_mdb(_mdb(default=100.5))


def test_unsigned_default_must_not_be_negative() -> None:
    codegen = _load_codegen()
    with pytest.raises(codegen.MdbSchemaError, match="must be non-negative"):
        codegen.validate_mdb(_mdb(default=-1, bounds=[-5, 200]))


def test_default_must_be_inside_mdb_range() -> None:
    codegen = _load_codegen()
    with pytest.raises(codegen.MdbSchemaError, match="outside range"):
        codegen.validate_mdb(_mdb(default=201))


def test_valid_typed_tuning_default_is_emitted_to_cpp_and_python() -> None:
    codegen = _load_codegen()
    mdb = _mdb()
    codegen.validate_mdb(mdb)
    cpp = codegen.emit_cpp(mdb, "0" * 64)
    python = codegen.emit_py(mdb, "0" * 64)
    assert "100.0, true," in cpp
    assert "default=100," in python
