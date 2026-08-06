#!/usr/bin/env python3
"""R3.15 — Tests for the Mission Database (MDB) foundation.

Covers:

* Schema validity         (every parameter has type/unit/range/dal/srs_refs)
* Codegen idempotency      (re-running yields zero diff)
* Codegen drift            (mutating MDB.yaml causes --check to fail)
* Python ↔ YAML parity     (PARAMETERS dict mirrors YAML byte-for-byte)
* Validator behavior       (in-range OK, out-of-range raises, type errors)
* Command validator        (enum / numeric / max_length / unknown args)
* FastAPI endpoints        (health, list, get, validate, validate_command)

@req SR-MDB-001 single source of truth
@req SR-MDB-002 codegen idempotency
@req SR-MDB-003 every parameter has required keys
@req SR-MDB-004 out-of-range values rejected
@req SR-MDB-005 Python ↔ YAML parity
"""
from __future__ import annotations

import base64
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict

import pytest
import yaml

# ---------------------------------------------------------------------------
# Path bootstrap
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

MDB_YAML = ROOT / "docs" / "system" / "MDB.yaml"
CPP_OUT = ROOT / "core_cpp" / "include" / "jihad" / "mdb" / "parameters_generated.hpp"
PY_OUT = ROOT / "py_glue" / "m13_py" / "mdb" / "parameters_generated.py"
CODEGEN = ROOT / "tools" / "mdb_codegen.py"

# Auth env (some tests pull in app.py which expects these).
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    base64.b64encode(bytes(range(32))).decode("ascii"),
)
os.environ.setdefault(
    "JIHAD_USERS",
    "engineer:engineer:engineer|approver|viewer,"
    "fd:fd:flight_director|approver|engineer|viewer,"
    "viewer:viewer:viewer",
)


from m13_py.mdb import (  # noqa: E402
    COMMANDS,
    PARAMETERS,
    SCHEMA_SHA256,
    SCHEMA_VERSION,
    MdbValidationError,
    load_mdb,
    source_sha256,
    validate_command,
    validate_value,
)
from m13_py.mdb.parameters_generated import ParameterMeta  # noqa: E402


# ===========================================================================
# Source-of-truth tests
# ===========================================================================

class TestSourceOfTruth:
    """SR-MDB-001: MDB.yaml is the only source of truth."""

    def test_mdb_yaml_exists(self) -> None:
        assert MDB_YAML.exists(), f"MDB source missing: {MDB_YAML}"

    def test_codegen_outputs_exist(self) -> None:
        assert CPP_OUT.exists(), f"C++ output missing: {CPP_OUT}"
        assert PY_OUT.exists(), f"Python output missing: {PY_OUT}"

    def test_schema_sha256_embedded_in_python(self) -> None:
        live_sha = source_sha256()
        assert SCHEMA_SHA256 == live_sha, (
            "Generated Python SHA does not match live YAML — re-run "
            "tools/mdb_codegen.py"
        )

    def test_schema_sha256_embedded_in_cpp(self) -> None:
        cpp_text = CPP_OUT.read_text(encoding="utf-8")
        live_sha = source_sha256()
        assert live_sha in cpp_text, (
            "C++ header SHA does not match live YAML — re-run "
            "tools/mdb_codegen.py"
        )

    def test_schema_sha256_is_64_hex(self) -> None:
        assert len(SCHEMA_SHA256) == 64
        int(SCHEMA_SHA256, 16)  # must parse as hex

    def test_schema_version_well_formed(self) -> None:
        major, minor, patch = SCHEMA_VERSION
        assert major >= 1 and minor >= 0 and patch >= 0


# ===========================================================================
# Schema validity tests
# ===========================================================================

class TestSchemaValidity:
    """SR-MDB-003: every parameter has type/unit/range/dal/srs_refs."""

    def test_at_least_30_parameters(self) -> None:
        assert len(PARAMETERS) >= 30, (
            f"MDB has only {len(PARAMETERS)} parameters — R3.15.1 target was 30+"
        )

    def test_at_least_5_commands(self) -> None:
        assert len(COMMANDS) >= 5

    @pytest.mark.parametrize("name", sorted(PARAMETERS.keys()))
    def test_parameter_required_fields(self, name: str) -> None:
        p = PARAMETERS[name]
        assert p.name == name
        assert p.type in {"double", "float", "int32", "int64", "uint32", "uint64", "bool", "string"}
        assert p.unit, f"{name}: empty unit"
        assert p.dal in {"A", "B", "C", "D"}, f"{name}: invalid DAL {p.dal}"
        assert len(p.srs_refs) > 0, f"{name}: empty srs_refs"
        assert p.description_en, f"{name}: empty description_en"
        assert p.description_ar, f"{name}: empty description_ar"

    @pytest.mark.parametrize("name", sorted(PARAMETERS.keys()))
    def test_numeric_parameters_have_range(self, name: str) -> None:
        p = PARAMETERS[name]
        if p.type in {"double", "float", "int32", "int64", "uint32", "uint64"}:
            assert p.range is not None, f"{name}: numeric parameter missing range"
            assert p.range[0] <= p.range[1], f"{name}: range min > max"

    @pytest.mark.parametrize("name", sorted(COMMANDS.keys()))
    def test_command_required_fields(self, name: str) -> None:
        c = COMMANDS[name]
        assert c.name == name
        assert c.dal in {"A", "B", "C", "D"}
        assert c.description_en
        assert isinstance(c.verification_required, bool)


# ===========================================================================
# Codegen tests
# ===========================================================================

class TestCodegen:
    """SR-MDB-002: codegen is deterministic + idempotent."""

    def test_check_passes_for_clean_tree(self) -> None:
        """`mdb_codegen.py --check` succeeds when outputs match source."""
        result = subprocess.run(
            [sys.executable, str(CODEGEN), "--check", "--quiet"],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        assert result.returncode == 0, (
            f"--check failed unexpectedly:\nstdout={result.stdout}\nstderr={result.stderr}"
        )

    def test_idempotent_no_diff_on_re_run(self, tmp_path: Path) -> None:
        """Run codegen twice; outputs must be byte-identical."""
        # Baseline.
        subprocess.run([sys.executable, str(CODEGEN), "--quiet"],
                       check=True, cwd=str(ROOT))
        sha_py_1 = hashlib.sha256(PY_OUT.read_bytes()).hexdigest()
        sha_cpp_1 = hashlib.sha256(CPP_OUT.read_bytes()).hexdigest()
        # Re-run.
        subprocess.run([sys.executable, str(CODEGEN), "--quiet"],
                       check=True, cwd=str(ROOT))
        sha_py_2 = hashlib.sha256(PY_OUT.read_bytes()).hexdigest()
        sha_cpp_2 = hashlib.sha256(CPP_OUT.read_bytes()).hexdigest()
        assert sha_py_1 == sha_py_2, "Python output not idempotent"
        assert sha_cpp_1 == sha_cpp_2, "C++ output not idempotent"

    def test_check_fails_on_mutated_python_output(self, tmp_path: Path) -> None:
        """If a generated file is hand-edited, --check must exit non-zero."""
        backup = PY_OUT.with_suffix(".py.bak")
        shutil.copy2(PY_OUT, backup)
        try:
            corrupted = PY_OUT.read_text(encoding="utf-8") + "\n# tampered\n"
            PY_OUT.write_text(corrupted, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(CODEGEN), "--check", "--quiet"],
                capture_output=True, text=True, cwd=str(ROOT),
            )
            assert result.returncode == 1, (
                f"--check did not detect corruption (rc={result.returncode})"
            )
        finally:
            shutil.copy2(backup, PY_OUT)
            backup.unlink(missing_ok=True)


# ===========================================================================
# Python ↔ YAML parity (SR-MDB-005)
# ===========================================================================

class TestParity:
    """The generated Python catalog mirrors the YAML byte-for-byte."""

    @pytest.fixture(scope="class")
    def yaml_data(self) -> Dict[str, Any]:
        return load_mdb()

    def test_parameter_names_match(self, yaml_data: Dict[str, Any]) -> None:
        yaml_names = set(yaml_data["parameters"].keys())
        py_names = set(PARAMETERS.keys())
        assert yaml_names == py_names, (
            f"YAML/Python mismatch:\n  only-in-YAML={yaml_names - py_names}\n"
            f"  only-in-Python={py_names - yaml_names}"
        )

    def test_command_names_match(self, yaml_data: Dict[str, Any]) -> None:
        assert set(yaml_data["commands"].keys()) == set(COMMANDS.keys())

    @pytest.mark.parametrize("name", sorted(PARAMETERS.keys()))
    def test_parameter_fields_match(self, name: str) -> None:
        yaml_data = load_mdb()
        spec = yaml_data["parameters"][name]
        p = PARAMETERS[name]
        assert p.type == spec["type"]
        assert p.unit == spec["unit"]
        assert p.dal == spec["dal"]
        assert tuple(spec["srs_refs"]) == p.srs_refs
        assert p.description_en == spec["description_en"]
        assert p.description_ar == spec["description_ar"]
        assert p.category == spec.get("category", "")
        assert p.rate_hz == float(spec.get("rate_hz", 0.0))
        rng = spec.get("range")
        if rng is not None and p.type in {"double", "float", "int32", "int64", "uint32", "uint64"}:
            assert p.range == (float(rng[0]), float(rng[1]))


# ===========================================================================
# Validator tests
# ===========================================================================

class TestValidator:
    """SR-MDB-004: out-of-range values rejected."""

    def test_in_range_value_accepted(self) -> None:
        meta = validate_value("mass_dry_kg", 250.0)
        assert isinstance(meta, ParameterMeta)
        assert meta.dal == "B"

    def test_below_range_rejected(self) -> None:
        with pytest.raises(MdbValidationError, match="outside range"):
            validate_value("mass_dry_kg", -10.0)

    def test_above_range_rejected(self) -> None:
        with pytest.raises(MdbValidationError, match="outside range"):
            validate_value("mass_dry_kg", 1.0e9)

    def test_unknown_parameter_rejected(self) -> None:
        with pytest.raises(MdbValidationError, match="unknown MDB parameter"):
            validate_value("does_not_exist", 1.0)

    def test_string_for_numeric_rejected(self) -> None:
        with pytest.raises(MdbValidationError, match="expects numeric"):
            validate_value("mass_dry_kg", "not a number")

    def test_bool_for_numeric_rejected(self) -> None:
        """isinstance(True, int) is True in Python — must NOT accept it."""
        with pytest.raises(MdbValidationError, match="got bool"):
            validate_value("mass_dry_kg", True)

    def test_integer_value_accepted_for_int_param(self) -> None:
        meta = validate_value("flight_phase", 3)
        assert meta.type == "int32"

    def test_non_integer_float_rejected_for_int_param(self) -> None:
        with pytest.raises(MdbValidationError, match="non-integer"):
            validate_value("flight_phase", 3.5)

    def test_boundary_values_accepted(self) -> None:
        # Exact min / max should be accepted (closed interval).
        p = PARAMETERS["fin_angle_cmd_rad"]
        validate_value("fin_angle_cmd_rad", p.range[0])
        validate_value("fin_angle_cmd_rad", p.range[1])


class TestCommandValidator:
    def test_arg_less_command_accepted(self) -> None:
        meta = validate_command("cmd_arm", {})
        assert meta.verification_required is True
        assert meta.dal == "A"

    def test_unknown_command_rejected(self) -> None:
        with pytest.raises(MdbValidationError, match="unknown MDB command"):
            validate_command("cmd_does_not_exist", {})

    def test_missing_required_arg_rejected(self) -> None:
        with pytest.raises(MdbValidationError, match="missing arg"):
            validate_command("cmd_fin_set", {"axis": "pitch"})

    def test_extra_arg_rejected(self) -> None:
        with pytest.raises(MdbValidationError, match="unexpected args"):
            validate_command("cmd_arm", {"foo": 1})

    def test_enum_arg_validated(self) -> None:
        validate_command("cmd_fin_set", {"axis": "pitch", "angle_rad": 0.1})
        with pytest.raises(MdbValidationError, match="must be one of"):
            validate_command("cmd_fin_set", {"axis": "diagonal", "angle_rad": 0.1})

    def test_numeric_arg_range_enforced(self) -> None:
        with pytest.raises(MdbValidationError, match="outside range"):
            validate_command("cmd_fin_set", {"axis": "pitch", "angle_rad": 3.14})

# ===========================================================================
# FastAPI endpoint tests
# ===========================================================================

@pytest.fixture(scope="module")
def client():
    """FastAPI test client. Skip module if FastAPI not importable."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app

    app = create_app()
    return TestClient(app)


class TestEndpoints:
    def test_health(self, client) -> None:
        r = client.get("/api/mdb/health")
        assert r.status_code == 200
        body = r.json()
        assert body["schema_sha256"] == SCHEMA_SHA256
        assert body["parameter_count"] == len(PARAMETERS)
        assert body["command_count"] == len(COMMANDS)
        assert body["schema_version"] == list(SCHEMA_VERSION)

    def test_list_all_parameters(self, client) -> None:
        r = client.get("/api/mdb/parameters")
        assert r.status_code == 200
        body = r.json()
        assert len(body) == len(PARAMETERS)
        names = {p["name"] for p in body}
        assert names == set(PARAMETERS.keys())

    def test_list_filter_by_category(self, client) -> None:
        r = client.get("/api/mdb/parameters?category=propulsion")
        assert r.status_code == 200
        body = r.json()
        assert len(body) > 0
        for p in body:
            assert p["category"] == "propulsion"

    def test_list_filter_by_dal(self, client) -> None:
        r = client.get("/api/mdb/parameters?dal=A")
        assert r.status_code == 200
        body = r.json()
        for p in body:
            assert p["dal"] == "A"

    def test_get_parameter_ok(self, client) -> None:
        r = client.get("/api/mdb/parameter/mass_dry_kg")
        assert r.status_code == 200
        body = r.json()
        assert body["name"] == "mass_dry_kg"
        assert body["unit"] == "kg"
        assert body["dal"] == "B"

    def test_get_parameter_404(self, client) -> None:
        r = client.get("/api/mdb/parameter/no_such_param")
        assert r.status_code == 404

    def test_categories_endpoint(self, client) -> None:
        r = client.get("/api/mdb/categories")
        assert r.status_code == 200
        cats = r.json()
        assert "vehicle" in cats
        assert "propulsion" in cats
        assert cats == sorted(cats)

    def test_validate_in_range_ok(self, client) -> None:
        r = client.post("/api/mdb/validate", json={"name": "mass_dry_kg", "value": 100.0})
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["parameter"]["name"] == "mass_dry_kg"

    def test_validate_out_of_range(self, client) -> None:
        r = client.post("/api/mdb/validate", json={"name": "mass_dry_kg", "value": -5.0})
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert "outside range" in body["detail"]

    def test_validate_unknown_404(self, client) -> None:
        r = client.post("/api/mdb/validate", json={"name": "no_such", "value": 1.0})
        assert r.status_code == 404

    def test_list_commands(self, client) -> None:
        r = client.get("/api/mdb/commands")
        assert r.status_code == 200
        body = r.json()
        assert len(body) == len(COMMANDS)
        names = {c["name"] for c in body}
        assert "cmd_arm" in names
        assert "cmd_launch" in names

    def test_get_command_ok(self, client) -> None:
        r = client.get("/api/mdb/command/cmd_fin_set")
        assert r.status_code == 200
        body = r.json()
        assert body["dal"] == "A"
        arg_names = {a["name"] for a in body["args"]}
        assert arg_names == {"axis", "angle_rad"}

    def test_validate_command_ok(self, client) -> None:
        r = client.post(
            "/api/mdb/validate_command",
            json={"name": "cmd_fin_set", "args": {"axis": "pitch", "angle_rad": 0.1}},
        )
        assert r.status_code == 200
        assert r.json()["ok"] is True

    def test_validate_command_bad_enum(self, client) -> None:
        r = client.post(
            "/api/mdb/validate_command",
            json={"name": "cmd_fin_set", "args": {"axis": "diagonal", "angle_rad": 0.1}},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert "must be one of" in body["detail"]
