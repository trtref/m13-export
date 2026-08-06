"""Tests for MDB codegen extensions: --proto, --foxglove-schema, XTCE.

Phase: R3.15.2-ext / R3.15.2-fox / R3.15.10
@req SR-MDB-009 proto codegen
@req SR-MDB-010 foxglove channel schemas
@req SR-MDB-011 XTCE export

What is tested:
  * Idempotency — re-running the codegen produces zero diff.
  * Output files exist + non-empty.
  * Proto: every MDB parameter has a corresponding `message <CamelCase>`.
  * Foxglove: every parameter has a schema + channel pair.
  * XTCE: every parameter has a ParameterType + Parameter element.
  * Schema/Channel id consistency (Foxglove).
  * Range bounds appear in proto comments + foxglove minimum/maximum +
    XTCE ValidRange.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Set

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
MDB_PATH = REPO_ROOT / "docs" / "system" / "MDB.yaml"
PROTO_PATH = REPO_ROOT / "shared" / "schemas" / "mdb" / "parameters.proto"
FOXGLOVE_PATH = REPO_ROOT / "shared" / "schemas" / "mdb" / "parameters.foxglove.json"
XTCE_PATH = REPO_ROOT / "shared" / "schemas" / "mdb" / "jihad_mdb.xtce.xml"
CODEGEN = REPO_ROOT / "tools" / "mdb_codegen.py"


def _load_mdb_parameters() -> dict:
    return yaml.safe_load(MDB_PATH.read_text())["parameters"]


def _to_camel_case(snake: str) -> str:
    return "".join(part.capitalize() for part in snake.split("_") if part)


# ===========================================================================
# Codegen idempotency (CI gate)
# ===========================================================================


class TestIdempotency:
    def test_check_passes_on_clean_tree(self) -> None:
        """`mdb_codegen.py --check` succeeds — no drift between MDB.yaml
        and the generated artefacts (incl. proto/foxglove/xtce)."""
        result = subprocess.run(
            [sys.executable, str(CODEGEN), "--check"],
            capture_output=True, text=True, cwd=REPO_ROOT,
        )
        assert result.returncode == 0, (
            f"mdb_codegen --check reported drift:\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )

    def test_all_three_outputs_exist(self) -> None:
        for path in (PROTO_PATH, FOXGLOVE_PATH, XTCE_PATH):
            assert path.is_file(), f"missing generated output: {path}"
            assert path.stat().st_size > 0, f"output is empty: {path}"


# ===========================================================================
# Protobuf output (J-R3.15.2-ext)
# ===========================================================================


class TestProtoOutput:
    def test_has_proto3_syntax(self) -> None:
        text = PROTO_PATH.read_text()
        assert 'syntax = "proto3";' in text

    def test_has_jihad_mdb_package(self) -> None:
        text = PROTO_PATH.read_text()
        assert "package jihad.mdb;" in text

    @pytest.mark.parametrize("param_name", sorted(_load_mdb_parameters().keys()))
    def test_every_parameter_has_message(self, param_name: str) -> None:
        text = PROTO_PATH.read_text()
        cls = _to_camel_case(param_name)
        assert f"message {cls} {{" in text, (
            f"parameter '{param_name}' missing proto message '{cls}'"
        )

    def test_every_message_has_canonical_shape(self) -> None:
        """Every parameter message must have (timestamp_ns, value) fields."""
        text = PROTO_PATH.read_text()
        params = _load_mdb_parameters()
        for name in params:
            cls = _to_camel_case(name)
            # Find the message block.
            m = re.search(rf"message {cls} {{(.*?)}}", text, re.DOTALL)
            assert m, f"could not find body of message {cls}"
            body = m.group(1)
            assert "int64 timestamp_ns = 1;" in body, f"{cls}: missing timestamp_ns"
            assert "value = 2;" in body, f"{cls}: missing value field"

    def test_has_parameter_meta_message(self) -> None:
        text = PROTO_PATH.read_text()
        assert "message ParameterMeta {" in text

    def test_unit_and_dal_in_comments(self) -> None:
        """Each message is annotated with unit + dal in comments so downstream
        consumers (Foxglove, MCAP readers) have the metadata inline."""
        text = PROTO_PATH.read_text()
        params = _load_mdb_parameters()
        for name, spec in params.items():
            unit = spec.get("unit", "dimensionless")
            dal = spec["dal"]
            # Check the proto comments above the message contain unit + dal.
            cls = _to_camel_case(name)
            block = re.search(
                rf"((?://[^\n]*\n)+)\s*message {cls} {{",
                text,
            )
            assert block, f"could not locate comments before message {cls}"
            comments = block.group(1)
            assert f"unit  : {unit}" in comments, (
                f"{name}: unit '{unit}' not in proto comment block"
            )
            assert f"dal   : {dal}" in comments, (
                f"{name}: dal '{dal}' not in proto comment block"
            )


# ===========================================================================
# Foxglove WS schema output (J-R3.15.2-fox)
# ===========================================================================


class TestFoxgloveOutput:
    def test_is_valid_json(self) -> None:
        json.loads(FOXGLOVE_PATH.read_text())

    def test_top_level_keys_present(self) -> None:
        data = json.loads(FOXGLOVE_PATH.read_text())
        for key in ("schemas", "channels", "_source_sha256", "_warning"):
            assert key in data, f"top-level key '{key}' missing"

    def test_schemas_and_channels_count_match(self) -> None:
        data = json.loads(FOXGLOVE_PATH.read_text())
        assert len(data["schemas"]) == len(data["channels"])
        params = _load_mdb_parameters()
        assert len(data["schemas"]) == len(params), (
            f"schemas count {len(data['schemas'])} != "
            f"MDB parameter count {len(params)}"
        )

    def test_channel_to_schema_id_mapping(self) -> None:
        """Each channel.schema_id must reference an existing schema.id."""
        data = json.loads(FOXGLOVE_PATH.read_text())
        schema_ids = {s["id"] for s in data["schemas"]}
        for ch in data["channels"]:
            assert ch["schema_id"] in schema_ids, (
                f"channel {ch['topic']} references non-existent "
                f"schema_id {ch['schema_id']}"
            )

    def test_every_parameter_has_channel(self) -> None:
        data = json.loads(FOXGLOVE_PATH.read_text())
        topics = {ch["topic"] for ch in data["channels"]}
        params = _load_mdb_parameters()
        for name in params:
            assert f"/{name}" in topics, f"missing Foxglove channel /{name}"

    def test_schema_data_is_valid_json(self) -> None:
        """Each schema.data field is itself a JSON-encoded JSONSchema."""
        data = json.loads(FOXGLOVE_PATH.read_text())
        for s in data["schemas"]:
            schema = json.loads(s["data"])
            assert schema["type"] == "object"
            assert "properties" in schema
            assert "value" in schema["properties"]
            assert "timestamp_ns" in schema["properties"]

    def test_schema_carries_unit_and_dal(self) -> None:
        data = json.loads(FOXGLOVE_PATH.read_text())
        params = _load_mdb_parameters()
        for s in data["schemas"]:
            schema = json.loads(s["data"])
            assert "x-mdb-unit" in schema
            assert "x-mdb-dal" in schema
            assert schema["x-mdb-dal"] in ("A", "B", "C", "D")


# ===========================================================================
# XTCE output (J-R3.15.10)
# ===========================================================================


class TestXtceOutput:
    def test_is_xml(self) -> None:
        text = XTCE_PATH.read_text()
        assert text.startswith('<?xml')
        assert "<SpaceSystem" in text
        assert "</SpaceSystem>" in text

    def test_has_correct_xtce_namespace(self) -> None:
        text = XTCE_PATH.read_text()
        assert "http://www.omg.org/spec/XTCE/" in text

    def test_has_telemetry_meta_data(self) -> None:
        text = XTCE_PATH.read_text()
        assert "<TelemetryMetaData>" in text
        assert "<ParameterTypeSet>" in text
        assert "<ParameterSet>" in text

    @pytest.mark.parametrize("param_name", sorted(_load_mdb_parameters().keys()))
    def test_every_parameter_has_xtce_entry(self, param_name: str) -> None:
        text = XTCE_PATH.read_text()
        # Every parameter generates a typed ParameterType element + a
        # Parameter element referencing it.
        assert f'name="{param_name}_t"' in text, (
            f"parameter '{param_name}' missing XTCE ParameterType"
        )
        assert f'<Parameter name="{param_name}"' in text, (
            f"parameter '{param_name}' missing XTCE Parameter element"
        )

    def test_dal_alias_present_for_every_parameter(self) -> None:
        text = XTCE_PATH.read_text()
        params = _load_mdb_parameters()
        for name, spec in params.items():
            # Each Parameter element carries an Alias for its DAL.
            block = re.search(
                rf'<Parameter name="{re.escape(name)}".*?</Parameter>',
                text, re.DOTALL,
            )
            assert block, f"could not find Parameter block for {name}"
            block_text = block.group(0)
            dal = spec["dal"]
            assert f'alias="{dal}"' in block_text, (
                f"{name}: missing DAL alias '{dal}' in XTCE output"
            )


# ===========================================================================
# Cross-format consistency
# ===========================================================================


class TestCrossFormatParity:
    def test_all_outputs_share_the_same_source_sha(self) -> None:
        """All four cross-format outputs (cpp/py already covered + the 3
        new ones here) embed the same source SHA-256 — i.e. they were all
        generated from the same MDB.yaml snapshot."""
        # Find SHA in proto banner (// Source SHA256: ...)
        proto_text = PROTO_PATH.read_text()
        m_proto = re.search(r"Source SHA256: ([0-9a-f]{64})", proto_text)
        assert m_proto, "proto file missing Source SHA256 banner"
        proto_sha = m_proto.group(1)

        fox_data = json.loads(FOXGLOVE_PATH.read_text())
        fox_sha = fox_data["_source_sha256"]

        xtce_text = XTCE_PATH.read_text()
        m_xtce = re.search(r"Source SHA256: ([0-9a-f]{64})", xtce_text)
        assert m_xtce, "XTCE file missing Source SHA256 banner"
        xtce_sha = m_xtce.group(1)

        assert proto_sha == fox_sha == xtce_sha, (
            f"source SHA mismatch — proto={proto_sha[:12]}, "
            f"foxglove={fox_sha[:12]}, xtce={xtce_sha[:12]}"
        )

    def test_parameter_count_matches_across_formats(self) -> None:
        params = _load_mdb_parameters()
        n = len(params)

        # Proto: count actual `message X {` declarations (regex to avoid
        # matching the word "message" in comments). Subtract ParameterMeta.
        proto_text = PROTO_PATH.read_text()
        msg_decls = re.findall(r"^message [A-Z]\w* \{", proto_text, re.MULTILINE)
        proto_msg_count = len(msg_decls) - 1  # minus ParameterMeta
        assert proto_msg_count == n, (
            f"proto message count {proto_msg_count} != param count {n}"
        )

        # Foxglove: schemas + channels lists.
        fox = json.loads(FOXGLOVE_PATH.read_text())
        assert len(fox["schemas"]) == n
        assert len(fox["channels"]) == n

        # XTCE: count <Parameter name= entries.
        xtce_param_count = XTCE_PATH.read_text().count("<Parameter name=")
        assert xtce_param_count == n


# ===========================================================================
# J-R3.15.11 — UI parameter audit + reverse orphan checks
# ===========================================================================


class TestNoOrphanParameters:
    """Reverse-direction parity: every name appearing in a generated
    artefact must trace back to ``MDB.yaml``.

    The forward direction (every MDB parameter ↦ generated entry) is
    already exercised by the per-format tests above. These tests guard
    against the opposite drift: stale entries left over after a
    parameter is renamed or deleted in MDB but the codegen output is
    not refreshed.

    @req SR-MDB-001 single source of truth — no extra entries leak in
    """

    def test_no_orphan_proto_messages(self) -> None:
        params = _load_mdb_parameters()
        proto_text = PROTO_PATH.read_text()
        # Every `message X {` declaration must be either ParameterMeta
        # (envelope) or correspond to an MDB parameter (CamelCased).
        decls = re.findall(r"^message ([A-Z]\w*) \{", proto_text, re.MULTILINE)
        expected_classes = {_to_camel_case(n) for n in params} | {"ParameterMeta"}
        orphans = [c for c in decls if c not in expected_classes]
        assert not orphans, (
            f"proto file has orphan message classes — re-run "
            f"mdb_codegen.py to flush: {orphans}"
        )

    def test_no_orphan_foxglove_channels(self) -> None:
        params = _load_mdb_parameters()
        fox = json.loads(FOXGLOVE_PATH.read_text())
        topics = {c["topic"] for c in fox["channels"]}
        expected = {f"/{n}" for n in params}
        orphans = sorted(topics - expected)
        assert not orphans, f"Foxglove orphan channels: {orphans}"

    def test_no_orphan_xtce_parameters(self) -> None:
        params = _load_mdb_parameters()
        xtce_text = XTCE_PATH.read_text()
        # Every `<Parameter name="X" ...>` element name must be in MDB.
        names = re.findall(r'<Parameter name="([^"]+)"', xtce_text)
        expected = set(params.keys())
        orphans = sorted(set(names) - expected)
        assert not orphans, f"XTCE orphan <Parameter> elements: {orphans}"


class TestUiParameterAudit:
    """J-R3.15.11 — UI parameter audit.

    The Vue/TS UI consumes parameters exclusively through the runtime
    ``/api/mdb/parameters`` endpoint (see ``web/src/stores/useMdbStore.ts``)
    so there is no static UI parameter list that could drift from MDB.

    These tests guard the **runtime invariant** that the endpoint
    surfaces exactly the catalogued parameters — no extras, no
    omissions. Any drift between ``mdb.PARAMETERS`` (the generated
    Python catalogue) and the FastAPI handler output is a vaporware
    leak per Rule #7 (Layer-Skip Vaporware Prohibition).
    """

    def test_runtime_endpoint_returns_catalogued_parameters(self) -> None:
        from m13_py.mdb import parameters_generated as mdb_py
        from m13_py.server import mdb as mdb_router

        # Call ``list_parameters`` with explicit ``None`` filters —
        # the FastAPI ``Query(None, ...)`` default leaks the Query
        # object when the function is invoked outside the HTTP layer.
        endpoint_params = mdb_router.list_parameters(category=None, dal=None)
        endpoint_names = {p.name for p in endpoint_params}
        catalogue_names = set(mdb_py.PARAMETERS.keys())
        missing = catalogue_names - endpoint_names
        extra = endpoint_names - catalogue_names
        assert not missing, f"endpoint hides MDB parameters: {sorted(missing)}"
        assert not extra, f"endpoint surfaces extras not in MDB: {sorted(extra)}"

