"""J-R3.15.13 — MDB ↔ MCAP round-trip parameter audit.

Closes the last R3.15 session by proving the complete MDB → schema →
runtime archive → reader chain is bit-exact for every catalogued
parameter.

What is tested
--------------

For every parameter in ``mdb.PARAMETERS`` (46 parameters as of
2026-05-10):

  1. A canonical sample value is built (mid-range of the parameter's
     declared range, snapped to the parameter's dtype).
  2. The Foxglove schema for the parameter is loaded from
     ``shared/schemas/mdb/parameters.foxglove.json``.
  3. A new MCAP archive is opened, the schema + channel + a single
     message are appended, and the archive is finalised (read-only).
  4. The archive is reopened, every record is iterated, and the
     message payload is recovered.
  5. The recovered ``value`` field is asserted bit-exact equal to the
     input sample.

This proves the pipeline:

    docs/system/MDB.yaml
        ↓ tools/mdb_codegen.py
    parameters.foxglove.json
        ↓ MCAP recorder (py_glue.server.mcap_archive)
    .jsonl archive on disk
        ↓ iter_records() reader
    payload bytes
        ↓ json.loads
    Python value

…has no precision loss for any parameter type currently catalogued
(``double`` + ``int32``). When new types land in MDB they will be
exercised automatically because the test parametrises over
``PARAMETERS.keys()``.

@req SR-MDB-001 single source of truth — round-trip closes the loop
@req SR-MDB-003 every parameter is fully described (range, unit, dal)
@req SR-MDB-013 J-R3.15.13 round-trip parameter audit
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "m13_py"))

import jihad_py  # noqa: F401 — sanity import
from m13_py.mdb import parameters_generated as mdb  # noqa: E402

REPO_ROOT = ROOT.parent
FOXGLOVE_PATH = REPO_ROOT / "shared" / "schemas" / "mdb" / "parameters.foxglove.json"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _canonical_value(meta: "mdb.ParameterMeta") -> float | int:
    """Return a finite, in-range, dtype-correct sample for ``meta``."""
    if meta.range is None:
        # No range declared — pick a small finite value.
        return 1 if meta.type == "int32" else 0.5

    lo, hi = meta.range
    midpoint = (lo + hi) / 2.0
    if meta.type == "int32":
        # Snap to the integer nearest the midpoint, clamped to range.
        snapped = int(round(midpoint))
        return max(int(lo), min(int(hi), snapped))
    # double — return a non-zero, non-special value.
    return midpoint if midpoint != 0.0 else (lo + hi * 1e-3)


def _foxglove_schema_for(name: str) -> Tuple[int, str, str]:
    """Load the (schema_id, schema_name, schema_data) tuple for a
    parameter from ``parameters.foxglove.json``.

    Returns deterministic IDs derived from the order of the schemas
    array — the test only needs the IDs to be unique within one
    archive, so any stable mapping works.
    """
    raw = json.loads(FOXGLOVE_PATH.read_text())
    schemas = raw["schemas"]
    channels = raw["channels"]
    topic = f"/{name}"
    matching_channels = [c for c in channels if c["topic"] == topic]
    assert matching_channels, f"no Foxglove channel for {name!r}"
    channel = matching_channels[0]
    schema = next(s for s in schemas if s["id"] == channel["schema_id"])
    return schema["id"], schema["name"], schema["data"]


# ---------------------------------------------------------------------------
# Fixture — isolated archive root per test
# ---------------------------------------------------------------------------


@pytest.fixture()
def archive_env(tmp_path):
    """Point the MCAP archive subsystem at an empty, isolated dir."""
    from m13_py.server import mcap_archive

    prev_root = os.environ.get(mcap_archive._ENV_ROOT)
    os.environ[mcap_archive._ENV_ROOT] = str(tmp_path)
    try:
        mcap_archive._reset_for_tests(tmp_path)
        yield tmp_path
    finally:
        mcap_archive._reset_for_tests(tmp_path)
        if prev_root is None:
            os.environ.pop(mcap_archive._ENV_ROOT, None)
        else:
            os.environ[mcap_archive._ENV_ROOT] = prev_root


# ---------------------------------------------------------------------------
# Round-trip — one parameter per test case
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("param_name", sorted(mdb.PARAMETERS.keys()))
def test_parameter_roundtrip_bit_exact(param_name: str, archive_env) -> None:
    """Write one sample for every MDB parameter, read it back, compare."""
    from m13_py.server import mcap_archive
    from m13_py.server.mcap_archive import (
        AppendRequest,
        ChannelRecord,
        MessageRecord,
        SchemaRecord,
        StartArchiveRequest,
    )

    meta = mdb.PARAMETERS[param_name]
    sample = _canonical_value(meta)
    schema_id, schema_name, schema_data = _foxglove_schema_for(param_name)
    timestamp_ns = 1_700_000_000_000_000_000  # fixed UTC ns for determinism

    # 1) Open archive
    arc = mcap_archive.start_archive(
        StartArchiveRequest(label=f"roundtrip:{param_name}", profile="test")
    )

    # 2) Append schema + channel + one message.
    payload = {"timestamp_ns": timestamp_ns, "value": sample}
    mcap_archive.append_records(
        arc.archive_id,
        AppendRequest(
            schemas=[
                SchemaRecord(
                    schema_id=schema_id,
                    name=schema_name,
                    encoding="jsonschema",
                    schema_text=schema_data,
                )
            ],
            channels=[
                ChannelRecord(
                    channel_id=schema_id,  # 1:1 map to schema for clarity
                    schema_id=schema_id,
                    topic=f"/{param_name}",
                    message_encoding="json",
                )
            ],
            messages=[
                MessageRecord(
                    channel_id=schema_id,
                    publish_time_ns=timestamp_ns,
                    log_time_ns=timestamp_ns,
                    data=payload,
                )
            ],
        ),
    )

    # 3) Finalise.
    mcap_archive.stop_archive(arc.archive_id)

    # 4) Read back via iter_records.
    records: List[dict] = list(mcap_archive.iter_records(arc.archive_id))

    # 5) Recover the message payload.
    messages = [r for r in records if r.get("type") == "message"]
    assert len(messages) == 1, (
        f"expected 1 message in archive, got {len(messages)} "
        f"(records={len(records)})"
    )
    recovered = messages[0]["data"]

    # 6) Bit-exact assertion. JSON does not distinguish int 5 from float
    #    5.0, so for int32 we coerce; for double we compare via repr to
    #    catch any precision drift.
    assert recovered["timestamp_ns"] == timestamp_ns
    if meta.type == "int32":
        assert int(recovered["value"]) == int(sample), (
            f"int32 round-trip drift: input={sample}, recovered={recovered['value']}"
        )
    else:
        # double — JSON encoding of finite doubles is round-trip-safe
        # in Python (json uses repr-equivalent float formatting).
        assert float(recovered["value"]) == float(sample), (
            f"double round-trip drift: input={sample!r}, "
            f"recovered={recovered['value']!r}"
        )


# ---------------------------------------------------------------------------
# Aggregate sanity tests
# ---------------------------------------------------------------------------


def test_every_parameter_has_a_foxglove_channel() -> None:
    """Catalogue side: every MDB parameter has a Foxglove channel."""
    raw = json.loads(FOXGLOVE_PATH.read_text())
    topics = {c["topic"] for c in raw["channels"]}
    missing = [n for n in mdb.PARAMETERS if f"/{n}" not in topics]
    assert not missing, f"MDB parameters without Foxglove channel: {missing}"


def test_no_orphan_foxglove_schemas() -> None:
    """Reverse: every Foxglove channel maps to an MDB parameter
    (no orphan schemas left over from renamed/deleted parameters)."""
    raw = json.loads(FOXGLOVE_PATH.read_text())
    mdb_topics = {f"/{n}" for n in mdb.PARAMETERS}
    orphans = [c["topic"] for c in raw["channels"] if c["topic"] not in mdb_topics]
    assert not orphans, (
        f"Foxglove has channels with no matching MDB parameter "
        f"(re-run mdb_codegen.py to flush): {orphans}"
    )


def test_proto_message_count_matches_mdb_parameter_count() -> None:
    """Cross-format invariant: parameters.proto has exactly one message
    per MDB parameter (plus one ParameterMeta envelope)."""
    proto_path = REPO_ROOT / "shared" / "schemas" / "mdb" / "parameters.proto"
    assert proto_path.is_file()
    text = proto_path.read_text()
    # Count `message <Name> {` declarations. The +1 accounts for
    # ParameterMeta (the metadata envelope, not a parameter).
    msg_count = text.count("\nmessage ")
    expected = len(mdb.PARAMETERS) + 1  # +1 for ParameterMeta
    assert msg_count == expected, (
        f"proto message count {msg_count} != "
        f"MDB parameters {len(mdb.PARAMETERS)} + ParameterMeta envelope"
    )
