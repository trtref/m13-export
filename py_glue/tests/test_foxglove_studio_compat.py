"""J-R5.13.14 — Foxglove Studio CI compatibility test.

Exercises ``m13_py.server.foxglove_compat`` against the three archive
flavours we ship today (flight / bench / sim) plus the live WS endpoint
served by ``m13_py.server.foxglove_mdb``. This is the executable form
of SR-MCAP-FOX-001 — it replaces "manually open in Foxglove Studio"
with a deterministic, headless CI gate.

The tests cover:

* The shipped WS schema bundle at ``shared/schemas/mdb/parameters.foxglove.json``
  is Foxglove-loadable.
* Synthetic archives that mimic flight / bench / sim profiles pass the
  archive validator.
* The validator catches every class of malformed archive we know about
  (missing header, dangling channel reference, duplicate ids, message
  data that violates the declared schema, footer count mismatch, etc.).
* A live ``/ws/foxglove/mdb`` connection driven by the FastAPI
  TestClient produces the exact Foxglove handshake Foxglove Studio
  needs (``serverInfo`` → ``advertise`` → ``subscribe`` → ``messageData`` →
  ``pong``).
* The CLI entry point ``python -m m13_py.server.foxglove_compat`` exits
  0 on a fresh checkout and 1 on any synthetic bad archive.

@req SR-MCAP-FOX-001
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server import foxglove_compat  # noqa: E402
from m13_py.server.foxglove_compat import (  # noqa: E402
    CompatReport,
    check_archive,
    check_archive_dir,
    check_live_ws_via_testclient,
    check_ws_bundle,
    main,
    summarise_reports,
)

pytest.importorskip("fastapi")


# ---------------------------------------------------------------------------
# Helpers — write synthetic archives that mimic the on-wire JSONL format.
# ---------------------------------------------------------------------------

# A minimal but Foxglove-valid schema body for synthetic archives. Keeps
# the test self-contained and avoids depending on the MDB codegen output.
_SAMPLE_SCHEMA_BODY = {
    "title": "jihad.test.AltitudeM",
    "description": "Synthetic test schema.",
    "type": "object",
    "properties": {
        "timestamp_ns": {"type": "integer"},
        "value":        {"type": "number"},
    },
    "required": ["timestamp_ns", "value"],
}


def _write_jsonl(path: Path, records: list[dict]) -> None:
    """Write a list of records to ``path`` as JSONL."""
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n",
                    encoding="utf-8")


def _good_archive(
    path: Path,
    *,
    profile: str = "jihad-r5.13",
    label: str = "smoke",
    library: str = "jihad-test",
    n_messages: int = 5,
    schema_body: dict | None = None,
    omit_footer: bool = False,
) -> list[dict]:
    """Write a well-formed archive and return the record list."""
    body = json.dumps(schema_body or _SAMPLE_SCHEMA_BODY)
    records: list[dict] = [
        {"type": "header", "library": library, "profile": profile,
         "label": label, "created_at": "2026-05-12T00:00:00Z"},
        {"type": "schema",  "schema_id": 1, "name": "jihad.test.AltitudeM",
         "encoding": "json", "schema_text": body},
        {"type": "channel", "channel_id": 1, "schema_id": 1,
         "topic": "/altitude_m", "message_encoding": "json"},
    ]
    for i in range(n_messages):
        records.append({
            "type": "message", "channel_id": 1,
            "publish_time_ns": 1_700_000_000_000_000_000 + i * 1_000_000,
            "log_time_ns":     1_700_000_000_000_000_000 + i * 1_000_000,
            "sequence": i,
            "data": {"timestamp_ns": 1_700_000_000_000_000_000 + i * 1_000_000,
                     "value": 1000.0 + i},
        })
    if not omit_footer:
        records.append({
            "type": "footer", "message_count": n_messages,
            "schema_count": 1, "channel_count": 1,
            "duration_ns": n_messages * 1_000_000,
            "finalized_at": "2026-05-12T00:00:30Z",
        })
    _write_jsonl(path, records)
    return records


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def archive_dir(tmp_path: Path) -> Path:
    """Provide an isolated archive directory."""
    d = tmp_path / "mcap_archives"
    d.mkdir()
    return d


@pytest.fixture
def test_client():
    """Build a FastAPI TestClient — used for the live-WS scenarios."""
    os.environ.setdefault(
        "JIHAD_AUDIT_SIGNING_KEY",
        "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=",  # base64 of 32 zero+seq bytes
    )
    os.environ.setdefault(
        "JIHAD_USERS",
        "engineer:engineer:engineer|approver|viewer,"
        "fd:fd:flight_director|approver|engineer|viewer,"
        "viewer:viewer:viewer",
    )
    from fastapi.testclient import TestClient
    from m13_py.server import auth, foxglove_mdb
    from m13_py.server.app import create_app

    # Ensure the WS bus has no leftover subscribers from earlier tests.
    foxglove_mdb._reset_for_tests()
    auth._USERS["engineer"] = auth._hash("engineer")
    auth._USERS["fd"]       = auth._hash("fd")
    auth._USERS["viewer"]   = auth._hash("viewer")
    auth._ROLES["engineer"] = ["engineer", "approver", "viewer"]
    auth._ROLES["fd"]       = ["flight_director", "approver", "engineer", "viewer"]
    auth._ROLES["viewer"]   = ["viewer"]
    yield TestClient(create_app())
    foxglove_mdb._reset_for_tests()


# ===========================================================================
# WS Bundle validation
# ===========================================================================


class TestWsBundle:
    def test_shipped_bundle_is_compatible(self) -> None:
        """The bundle generated by mdb_codegen.py must pass on a fresh checkout."""
        report = check_ws_bundle()
        assert report.is_compatible, (
            f"WS bundle reported errors: "
            f"{[i.to_dict() for i in report.errors]}"
        )
        assert report.metadata["channel_count"] > 0
        assert report.metadata["schema_count"] > 0

    def test_missing_bundle_path_reports_error(self, tmp_path: Path) -> None:
        report = check_ws_bundle(tmp_path / "does_not_exist.json")
        assert not report.is_compatible
        codes = {i.code for i in report.errors}
        assert "missing_file" in codes

    def test_invalid_json_reports_parse_error(self, tmp_path: Path) -> None:
        bad = tmp_path / "bundle.json"
        bad.write_text("{ this is not json", encoding="utf-8")
        report = check_ws_bundle(bad)
        assert not report.is_compatible
        assert any(i.code == "parse_error" for i in report.errors)

    def test_empty_channels_or_schemas_reports_error(self, tmp_path: Path) -> None:
        bundle = tmp_path / "bundle.json"
        bundle.write_text(json.dumps({"channels": [], "schemas": []}),
                          encoding="utf-8")
        report = check_ws_bundle(bundle)
        assert not report.is_compatible
        codes = {i.code for i in report.errors}
        assert "missing_channels" in codes
        assert "missing_schemas"  in codes

    def test_duplicate_channel_id_reports_error(self, tmp_path: Path) -> None:
        bundle = tmp_path / "bundle.json"
        bundle.write_text(json.dumps({
            "schemas": [{
                "id": 1, "name": "jihad.mdb.Foo", "encoding": "jsonschema",
                "data": json.dumps(_SAMPLE_SCHEMA_BODY),
            }],
            "channels": [
                {"id": 1, "schema_id": 1, "encoding": "json", "topic": "/a"},
                {"id": 1, "schema_id": 1, "encoding": "json", "topic": "/b"},
            ],
        }), encoding="utf-8")
        report = check_ws_bundle(bundle)
        assert not report.is_compatible
        assert any(i.code == "duplicate_id" for i in report.errors)

    def test_dangling_schema_reference_reports_error(self, tmp_path: Path) -> None:
        bundle = tmp_path / "bundle.json"
        bundle.write_text(json.dumps({
            "schemas": [{
                "id": 1, "name": "jihad.mdb.Foo", "encoding": "jsonschema",
                "data": json.dumps(_SAMPLE_SCHEMA_BODY),
            }],
            "channels": [
                {"id": 1, "schema_id": 999, "encoding": "json", "topic": "/a"},
            ],
        }), encoding="utf-8")
        report = check_ws_bundle(bundle)
        assert not report.is_compatible
        assert any(i.code == "schema_not_found" for i in report.errors)

    def test_non_mdb_schema_name_emits_warning_not_error(self, tmp_path: Path) -> None:
        bundle = tmp_path / "bundle.json"
        bundle.write_text(json.dumps({
            "schemas": [{
                "id": 1, "name": "other.namespace.Foo", "encoding": "jsonschema",
                "data": json.dumps(_SAMPLE_SCHEMA_BODY),
            }],
            "channels": [
                {"id": 1, "schema_id": 1, "encoding": "json", "topic": "/a"},
            ],
        }), encoding="utf-8")
        report = check_ws_bundle(bundle)
        # Warning, not error.
        assert report.is_compatible
        assert any(i.code == "name_namespace" for i in report.warnings)

    def test_bad_channel_encoding_reports_error(self, tmp_path: Path) -> None:
        bundle = tmp_path / "bundle.json"
        bundle.write_text(json.dumps({
            "schemas": [{
                "id": 1, "name": "jihad.mdb.Foo", "encoding": "jsonschema",
                "data": json.dumps(_SAMPLE_SCHEMA_BODY),
            }],
            "channels": [
                {"id": 1, "schema_id": 1, "encoding": "binary", "topic": "/a"},
            ],
        }), encoding="utf-8")
        report = check_ws_bundle(bundle)
        assert not report.is_compatible
        assert any(i.code == "bad_encoding" for i in report.errors)


# ===========================================================================
# Archive validation — happy path for each profile
# ===========================================================================


class TestArchiveProfiles:
    """Foxglove Studio must be able to open the three archive flavours
    we ship: flight, bench, sim. The validator should accept each one
    without warnings."""

    def test_flight_profile_passes(self, archive_dir: Path) -> None:
        arc = archive_dir / "flight.jsonl"
        _good_archive(arc, profile="jihad-flight-r2", label="flight smoke")
        report = check_archive(arc)
        assert report.is_compatible, [i.to_dict() for i in report.errors]
        assert report.metadata["message_count"] == 5
        assert report.metadata["channel_count"] == 1
        assert report.metadata["schema_count"]  == 1
        assert report.metadata["is_finalised"]

    def test_bench_profile_passes(self, archive_dir: Path) -> None:
        arc = archive_dir / "bench.jsonl"
        _good_archive(arc, profile="jihad-bench-r5", label="bench smoke")
        report = check_archive(arc)
        assert report.is_compatible
        assert report.metadata["header"]["profile"] == "jihad-bench-r5"

    def test_sim_profile_passes(self, archive_dir: Path) -> None:
        arc = archive_dir / "sim.jsonl"
        _good_archive(arc, profile="jihad-r5.13", label="sim smoke")
        report = check_archive(arc)
        assert report.is_compatible

    def test_check_archive_dir_returns_one_report_per_file(
        self, archive_dir: Path,
    ) -> None:
        _good_archive(archive_dir / "flight.jsonl", profile="jihad-flight-r2")
        _good_archive(archive_dir / "bench.jsonl",  profile="jihad-bench-r5")
        _good_archive(archive_dir / "sim.jsonl",    profile="jihad-r5.13")
        reports = check_archive_dir(archive_dir)
        assert len(reports) == 3
        assert all(r.is_compatible for r in reports)
        target_names = {Path(r.target_name).name for r in reports}
        assert target_names == {"flight.jsonl", "bench.jsonl", "sim.jsonl"}


# ===========================================================================
# Archive validation — malformed inputs that Foxglove Studio would reject
# ===========================================================================


class TestArchiveErrors:
    def test_missing_archive(self, tmp_path: Path) -> None:
        report = check_archive(tmp_path / "nope.jsonl")
        assert not report.is_compatible
        assert any(i.code == "missing_file" for i in report.errors)

    def test_empty_archive(self, archive_dir: Path) -> None:
        arc = archive_dir / "empty.jsonl"
        arc.write_text("", encoding="utf-8")
        report = check_archive(arc)
        assert not report.is_compatible
        assert any(i.code == "empty_file" for i in report.errors)

    def test_archive_without_header_fails(self, archive_dir: Path) -> None:
        arc = archive_dir / "no_header.jsonl"
        _write_jsonl(arc, [
            {"type": "schema", "schema_id": 1, "name": "X", "encoding": "json",
             "schema_text": json.dumps(_SAMPLE_SCHEMA_BODY)},
        ])
        report = check_archive(arc)
        assert not report.is_compatible
        assert any(i.code == "missing_header" for i in report.errors)

    def test_message_references_undeclared_channel(self, archive_dir: Path) -> None:
        arc = archive_dir / "dangling.jsonl"
        _write_jsonl(arc, [
            {"type": "header", "library": "x", "profile": "p", "label": "l",
             "created_at": "now"},
            {"type": "message", "channel_id": 99, "publish_time_ns": 1,
             "data": {"timestamp_ns": 1, "value": 1.0}},
            {"type": "footer", "message_count": 1, "schema_count": 0,
             "channel_count": 0, "duration_ns": 0, "finalized_at": "x"},
        ])
        report = check_archive(arc)
        assert not report.is_compatible
        assert any(i.code == "channel_not_found" for i in report.errors)

    def test_channel_references_undeclared_schema(self, archive_dir: Path) -> None:
        arc = archive_dir / "ghost_schema.jsonl"
        _write_jsonl(arc, [
            {"type": "header", "library": "x", "profile": "p", "label": "l",
             "created_at": "now"},
            {"type": "channel", "channel_id": 1, "schema_id": 999, "topic": "/a",
             "message_encoding": "json"},
            {"type": "footer", "message_count": 0},
        ])
        report = check_archive(arc)
        assert not report.is_compatible
        assert any(i.code == "schema_not_found" for i in report.errors)

    def test_duplicate_schema_id_fails(self, archive_dir: Path) -> None:
        arc = archive_dir / "dup_schema.jsonl"
        body = json.dumps(_SAMPLE_SCHEMA_BODY)
        _write_jsonl(arc, [
            {"type": "header", "library": "x", "profile": "p", "label": "l",
             "created_at": "now"},
            {"type": "schema", "schema_id": 1, "name": "A", "encoding": "json",
             "schema_text": body},
            {"type": "schema", "schema_id": 1, "name": "B", "encoding": "json",
             "schema_text": body},
            {"type": "footer", "message_count": 0},
        ])
        report = check_archive(arc)
        assert not report.is_compatible
        assert any(i.code == "duplicate_schema" for i in report.errors)

    def test_message_data_violates_schema(self, archive_dir: Path) -> None:
        """Foxglove Studio drops plots silently when the wire data fails
        the declared schema. The validator must surface this loudly."""
        arc = archive_dir / "schema_violation.jsonl"
        body = json.dumps(_SAMPLE_SCHEMA_BODY)
        _write_jsonl(arc, [
            {"type": "header", "library": "x", "profile": "p", "label": "l",
             "created_at": "now"},
            {"type": "schema",  "schema_id": 1, "name": "X", "encoding": "json",
             "schema_text": body},
            {"type": "channel", "channel_id": 1, "schema_id": 1, "topic": "/a",
             "message_encoding": "json"},
            {"type": "message", "channel_id": 1, "publish_time_ns": 1,
             "data": {"timestamp_ns": "not-an-int", "value": "not-a-number"}},
            {"type": "footer", "message_count": 1},
        ])
        report = check_archive(arc)
        # Requires jsonschema. If absent, the validator skips this check
        # and the archive may still pass — assert behaviour accordingly.
        if foxglove_compat._HAVE_JSONSCHEMA:
            assert not report.is_compatible
            assert any(i.code == "data_schema_violation"
                       for i in report.errors)
        else:
            # Soft path: warning still acceptable when jsonschema absent.
            assert report.is_compatible

    def test_footer_count_mismatch(self, archive_dir: Path) -> None:
        arc = archive_dir / "wrong_count.jsonl"
        _good_archive(arc, n_messages=5)
        # Tamper: rewrite footer with message_count=999.
        records = [json.loads(line) for line in arc.read_text().splitlines()
                   if line.strip()]
        records[-1]["message_count"] = 999
        _write_jsonl(arc, records)
        report = check_archive(arc)
        assert not report.is_compatible
        assert any(i.code == "footer_count_mismatch" for i in report.errors)

    def test_time_regression_emits_warning_not_error(self, archive_dir: Path) -> None:
        arc = archive_dir / "time_reverse.jsonl"
        records = _good_archive(arc, n_messages=2)
        records[-2]["publish_time_ns"] = records[-3]["publish_time_ns"] - 1
        _write_jsonl(arc, records)
        report = check_archive(arc)
        # Time regression is a Foxglove rendering footgun, not a hard
        # error — emit warning.
        assert any(i.code == "time_regression" for i in report.warnings)

    def test_open_archive_without_footer_emits_warning_only(
        self, archive_dir: Path,
    ) -> None:
        arc = archive_dir / "open.jsonl"
        _good_archive(arc, omit_footer=True)
        report = check_archive(arc)
        # Open archive is acceptable — only a warning, no errors.
        assert report.is_compatible
        assert any(i.code == "no_footer" for i in report.warnings)

    def test_malformed_jsonl_line_fails(self, archive_dir: Path) -> None:
        arc = archive_dir / "bad_json.jsonl"
        arc.write_text(
            json.dumps({"type": "header", "library": "x", "profile": "p",
                        "label": "l", "created_at": "now"}) + "\n"
            "{not valid json\n",
            encoding="utf-8",
        )
        report = check_archive(arc)
        assert not report.is_compatible
        assert any(i.code == "bad_json" for i in report.errors)


# ===========================================================================
# Live WS validation against the in-process FastAPI app
# ===========================================================================


class TestLiveWebsocket:
    def test_handshake_matches_bundle(self, test_client) -> None:
        from m13_py.server import foxglove_mdb
        report = check_live_ws_via_testclient(
            test_client,
            publish_fn=foxglove_mdb.publish,
            sample_value=12.34,
        )
        assert report.is_compatible, [i.to_dict() for i in report.errors]
        assert report.metadata["expected_channel_count"] > 0

    def test_live_check_works_without_publisher(self, test_client) -> None:
        # When publish_fn is None we still validate the handshake +
        # advertise + ping/pong. messageData is skipped.
        report = check_live_ws_via_testclient(test_client, publish_fn=None)
        assert report.is_compatible


# ===========================================================================
# CLI smoke
# ===========================================================================


class TestCli:
    def test_default_invocation_passes(self, capsys) -> None:
        rc = main([])
        captured = capsys.readouterr()
        assert rc == 0, captured.out
        assert "compatible" in captured.out
        assert "PASS" in captured.out

    def test_archive_dir_pass(self, archive_dir: Path, capsys) -> None:
        _good_archive(archive_dir / "a.jsonl", profile="jihad-flight-r2")
        _good_archive(archive_dir / "b.jsonl", profile="jihad-bench-r5")
        rc = main(["--skip-bundle", "--archive-dir", str(archive_dir)])
        captured = capsys.readouterr()
        assert rc == 0, captured.out
        assert "2/2 compatible" in captured.out

    def test_bad_archive_exits_nonzero(self, archive_dir: Path, capsys) -> None:
        bad = archive_dir / "broken.jsonl"
        bad.write_text("{not json", encoding="utf-8")
        rc = main(["--skip-bundle", "--archive", str(bad)])
        captured = capsys.readouterr()
        assert rc == 1, captured.out
        assert "FAIL" in captured.out

    def test_json_output_is_parseable(self, archive_dir: Path, capsys) -> None:
        _good_archive(archive_dir / "x.jsonl")
        rc = main(["--skip-bundle", "--archive-dir", str(archive_dir), "--json"])
        captured = capsys.readouterr()
        assert rc == 0
        payload = json.loads(captured.out)
        assert payload["report_count"] == 1
        assert payload["compatible"] == 1
        assert payload["incompatible"] == 0

    def test_nothing_to_check_exits_two(self, capsys) -> None:
        rc = main(["--skip-bundle"])
        assert rc == 2
        assert "nothing to check" in capsys.readouterr().err

    def test_strict_warnings_flag(self, archive_dir: Path) -> None:
        # An open archive (no footer) raises a warning; with
        # --strict-warnings the CLI should exit 1.
        arc = archive_dir / "open.jsonl"
        _good_archive(arc, omit_footer=True)
        rc_default = main(["--skip-bundle", "--archive", str(arc)])
        rc_strict  = main(["--skip-bundle", "--archive", str(arc),
                           "--strict-warnings"])
        assert rc_default == 0
        assert rc_strict  == 1


# ===========================================================================
# Roll-up summary
# ===========================================================================


class TestSummary:
    def test_summarise_reports_counts_correctly(self, archive_dir: Path) -> None:
        _good_archive(archive_dir / "ok.jsonl")
        bad = archive_dir / "bad.jsonl"
        bad.write_text("{not json", encoding="utf-8")
        reports = check_archive_dir(archive_dir)
        rollup = summarise_reports(reports)
        assert rollup["report_count"] == 2
        assert rollup["compatible"]   == 1
        assert rollup["incompatible"] == 1
        assert rollup["total_errors"] >= 1

    def test_to_dict_includes_metadata(self, archive_dir: Path) -> None:
        _good_archive(archive_dir / "x.jsonl", label="metadata-test",
                       profile="jihad-bench-r5")
        report = check_archive(archive_dir / "x.jsonl")
        d = report.to_dict()
        assert d["is_compatible"]
        assert d["error_count"] == 0
        assert d["metadata"]["header"]["label"]   == "metadata-test"
        assert d["metadata"]["header"]["profile"] == "jihad-bench-r5"
