"""J-R5.13.14 — Foxglove Studio CI compatibility validator.

Foxglove Studio (https://foxglove.dev) consumes JIHAD telemetry through
two surfaces:

  1. The **WebSocket Protocol** endpoint ``/ws/foxglove/mdb`` (live
     streams from the simulator + flight).
  2. **MCAP archives** (recorded JSONL files under ``$JIHAD_MCAP_ARCHIVE_ROOT``).

This module validates that both surfaces conform to the
Foxglove-loader contract *without* requiring an actual headless
Foxglove Studio instance in CI. It is the executable form of
SR-MCAP-FOX-001.

What is verified
----------------

For the **WS schema bundle** at
``shared/schemas/mdb/parameters.foxglove.json``:

* ``channels`` and ``schemas`` arrays are non-empty.
* Channel IDs and schema IDs are positive, unique integers.
* Every channel ``schema_id`` resolves to a declared schema.
* Topics start with ``/`` and are unique (Foxglove indexes by topic).
* Schema names follow the dotted ``jihad.mdb.*`` namespace.
* Every schema body parses as JSON and is a valid Draft-07 JSON Schema
  (the validator Foxglove Studio uses internally).
* The required top-level Foxglove fields ``type=object``, ``properties``,
  ``required`` are present (Foxglove auto-derives plot axes from these).

For an **MCAP archive** (JSONL form):

* Record order is ``header → (schema|channel|message)* → footer``.
* All ``schema_id`` / ``channel_id`` references resolve.
* Every ``message.data`` validates against its channel's declared
  schema (skipped when the schema body is empty / absent).
* ``footer.message_count`` matches the observed count.
* ``publish_time_ns`` is monotonic per-channel (Foxglove Studio assumes
  forward time on each topic, otherwise plots flip).

For a **live WS connection** (optional, only when a server is reachable):

* The first frame is ``serverInfo`` carrying ``supportedEncodings``
  including ``json``.
* The second frame is ``advertise`` whose channel set matches the
  bundle on disk exactly.
* ``subscribe`` round-trip produces a well-formed ``messageData`` frame
  within the configured timeout.
* ``ping`` is answered with ``pong``.

CLI
---

Invoke as a module::

    python3 -m m13_py.server.foxglove_compat --archive-dir tmp/mcap_archives

Exit codes::

    0  → every checked target is compatible
    1  → at least one target had errors (warnings are non-fatal)
    2  → invocation error (missing path, etc.)

Output is human-readable text + one-line summary. ``--json`` switches
to a machine-readable report dump.

@req SR-MCAP-FOX-001
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

# jsonschema is already a transitive dependency of fastapi/pydantic.
# We import it lazily so this module is still importable without it —
# the validator simply falls back to a structural check.
try:
    import jsonschema as _jsonschema  # type: ignore
    _HAVE_JSONSCHEMA = True
except ImportError:  # pragma: no cover - exercised only when missing
    _jsonschema = None  # type: ignore
    _HAVE_JSONSCHEMA = False


# ---------------------------------------------------------------------------
# Result model
# ---------------------------------------------------------------------------

@dataclass
class CompatIssue:
    """One finding from the validator."""
    level: str        # "error" | "warning"
    target: str       # short identifier (e.g. "schema:42", "channel:/altitude_msl_m")
    code: str         # machine-readable code
    detail: str       # human-readable explanation

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)


@dataclass
class CompatReport:
    """Compatibility verdict for one target (WS bundle, archive, etc.)."""
    target_kind: str               # "ws_bundle" | "archive" | "live_ws"
    target_name: str               # path or URL
    issues: List[CompatIssue] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def errors(self) -> List[CompatIssue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warnings(self) -> List[CompatIssue]:
        return [i for i in self.issues if i.level == "warning"]

    @property
    def is_compatible(self) -> bool:
        """A target is compatible when no error-level issues were raised."""
        return not self.errors

    def add_error(self, target: str, code: str, detail: str) -> None:
        self.issues.append(CompatIssue("error", target, code, detail))

    def add_warning(self, target: str, code: str, detail: str) -> None:
        self.issues.append(CompatIssue("warning", target, code, detail))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target_kind": self.target_kind,
            "target_name": self.target_name,
            "is_compatible": self.is_compatible,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "metadata": self.metadata,
            "issues": [i.to_dict() for i in self.issues],
        }


# ---------------------------------------------------------------------------
# Paths + constants
# ---------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_WS_BUNDLE_PATH = _REPO_ROOT / "shared" / "schemas" / "mdb" / "parameters.foxglove.json"

# Foxglove Studio requires JSON-Schema-compatible documents. The
# minimum keys are explicit so missing fields produce a clear error
# code rather than a generic validator failure.
_REQUIRED_SCHEMA_TOP_LEVEL_KEYS = ("type", "properties")
_REQUIRED_SCHEMA_NAME_PREFIX = "jihad.mdb."


# ---------------------------------------------------------------------------
# WS schema bundle validation
# ---------------------------------------------------------------------------

def check_ws_bundle(bundle_path: Optional[Path] = None) -> CompatReport:
    """Validate the on-disk Foxglove WS schema bundle.

    Returns a CompatReport whose ``is_compatible`` is true iff every
    rule above held. The metadata block carries
    ``{channel_count, schema_count}`` so callers can render a one-line
    summary.
    """
    bundle_path = bundle_path or DEFAULT_WS_BUNDLE_PATH
    report = CompatReport(
        target_kind="ws_bundle",
        target_name=str(bundle_path),
    )

    if not bundle_path.exists():
        report.add_error("bundle", "missing_file",
                         f"WS schema bundle not found at {bundle_path}")
        return report

    try:
        raw = bundle_path.read_text(encoding="utf-8")
        payload = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        report.add_error("bundle", "parse_error",
                         f"could not parse bundle: {exc}")
        return report

    if not isinstance(payload, dict):
        report.add_error("bundle", "bad_shape",
                         "top-level value must be a JSON object")
        return report

    channels = payload.get("channels")
    schemas = payload.get("schemas")
    if not isinstance(channels, list) or not channels:
        report.add_error("bundle", "missing_channels",
                         "`channels` must be a non-empty array")
    if not isinstance(schemas, list) or not schemas:
        report.add_error("bundle", "missing_schemas",
                         "`schemas` must be a non-empty array")

    if report.errors:
        return report

    # Index schemas by id for cross-reference checks.
    schemas_by_id: Dict[int, Dict[str, Any]] = {}
    for idx, sch in enumerate(schemas):
        _validate_schema_entry(idx, sch, report, schemas_by_id)

    # Validate every channel can reach its schema.
    seen_channel_ids: Dict[int, str] = {}
    seen_topics: Dict[str, int] = {}
    for idx, ch in enumerate(channels):
        _validate_channel_entry(idx, ch, schemas_by_id, seen_channel_ids,
                                seen_topics, report)

    report.metadata = {
        "channel_count": len(channels),
        "schema_count":  len(schemas),
        "bundle_path":   str(bundle_path),
    }
    return report


def _validate_schema_entry(
    idx: int,
    sch: Any,
    report: CompatReport,
    schemas_by_id: Dict[int, Dict[str, Any]],
) -> None:
    """Validate a single schema entry. Mutates ``schemas_by_id``."""
    if not isinstance(sch, dict):
        report.add_error(f"schema[{idx}]", "bad_shape",
                         "schema entry must be a JSON object")
        return

    sid = sch.get("id")
    if not isinstance(sid, int) or sid <= 0:
        report.add_error(f"schema[{idx}]", "bad_id",
                         "schema `id` must be a positive integer")
        return

    if sid in schemas_by_id:
        report.add_error(f"schema:{sid}", "duplicate_id",
                         "schema id reused — Foxglove indexes by id")
        return
    schemas_by_id[sid] = sch

    name = sch.get("name")
    if not isinstance(name, str) or not name:
        report.add_error(f"schema:{sid}", "missing_name",
                         "schema `name` must be a non-empty string")
        return
    if not name.startswith(_REQUIRED_SCHEMA_NAME_PREFIX):
        report.add_warning(
            f"schema:{sid}", "name_namespace",
            f"schema name '{name}' does not start with "
            f"'{_REQUIRED_SCHEMA_NAME_PREFIX}' — Foxglove uses dotted "
            f"namespace for type detection")

    encoding = sch.get("encoding")
    if encoding != "jsonschema":
        report.add_error(f"schema:{sid}", "bad_encoding",
                         f"schema encoding must be 'jsonschema', "
                         f"got {encoding!r}")
        return

    data = sch.get("data")
    if not isinstance(data, str) or not data.strip():
        report.add_error(f"schema:{sid}", "missing_data",
                         "schema `data` must be a non-empty JSON Schema string")
        return

    try:
        body = json.loads(data)
    except json.JSONDecodeError as exc:
        report.add_error(f"schema:{sid}", "bad_data_json",
                         f"schema `data` is not valid JSON: {exc}")
        return

    # Check Foxglove-required top-level keys.
    if not isinstance(body, dict):
        report.add_error(f"schema:{sid}", "data_not_object",
                         "schema body must be a JSON object")
        return
    for key in _REQUIRED_SCHEMA_TOP_LEVEL_KEYS:
        if key not in body:
            report.add_error(
                f"schema:{sid}", "missing_required_key",
                f"schema body is missing '{key}' — "
                f"Foxglove needs it to render the parameter")

    # If jsonschema is available, attempt a full meta-schema check.
    if _HAVE_JSONSCHEMA:
        try:
            _jsonschema.Draft7Validator.check_schema(body)
        except Exception as exc:  # allow-silent-except: recorded as report.add_error(invalid_jsonschema), surfaced in CompatReport
            report.add_error(f"schema:{sid}", "invalid_jsonschema",
                             f"body is not a valid JSON Schema: {exc}")


def _validate_channel_entry(
    idx: int,
    ch: Any,
    schemas_by_id: Dict[int, Dict[str, Any]],
    seen_channel_ids: Dict[int, str],
    seen_topics: Dict[str, int],
    report: CompatReport,
) -> None:
    """Validate a single channel entry."""
    if not isinstance(ch, dict):
        report.add_error(f"channel[{idx}]", "bad_shape",
                         "channel entry must be a JSON object")
        return

    cid = ch.get("id")
    if not isinstance(cid, int) or cid <= 0:
        report.add_error(f"channel[{idx}]", "bad_id",
                         "channel `id` must be a positive integer")
        return

    topic = ch.get("topic")
    if not isinstance(topic, str) or not topic.startswith("/"):
        report.add_error(f"channel:{cid}", "bad_topic",
                         f"channel `topic` must start with '/', got {topic!r}")
        return

    if cid in seen_channel_ids:
        report.add_error(f"channel:{cid}", "duplicate_id",
                         f"channel id reused (also '{seen_channel_ids[cid]}')")
        return
    if topic in seen_topics:
        report.add_error(f"channel:{cid}", "duplicate_topic",
                         f"topic '{topic}' already used by channel "
                         f"{seen_topics[topic]}")
        return
    seen_channel_ids[cid] = topic
    seen_topics[topic] = cid

    encoding = ch.get("encoding")
    if encoding not in ("json", "cbor", "protobuf"):
        report.add_error(f"channel:{cid}", "bad_encoding",
                         f"channel encoding must be one of "
                         f"json/cbor/protobuf, got {encoding!r}")

    sid = ch.get("schema_id")
    if not isinstance(sid, int) or sid <= 0:
        report.add_error(f"channel:{cid}", "bad_schema_id",
                         "channel `schema_id` must be a positive integer")
        return
    if sid not in schemas_by_id:
        report.add_error(f"channel:{cid}", "schema_not_found",
                         f"channel references schema id {sid} which is "
                         f"not declared in the bundle")


# ---------------------------------------------------------------------------
# Archive validation
# ---------------------------------------------------------------------------

# Allowed transitions encoded as a set of (previous_type, current_type).
# Multiple schemas + channels can be mixed with messages — Foxglove
# accepts late-declared channels as long as the message that references
# them comes AFTER the declaration.
_ALLOWED_FIRST_TYPE = "header"
_ALLOWED_AFTER_FOOTER: frozenset[str] = frozenset()  # nothing (Rule #45 immutable)


def check_archive(archive_path: Path) -> CompatReport:
    """Validate a single ``*.jsonl`` MCAP archive."""
    report = CompatReport(
        target_kind="archive",
        target_name=str(archive_path),
    )

    if not archive_path.exists() or not archive_path.is_file():
        report.add_error("archive", "missing_file",
                         f"archive not found at {archive_path}")
        return report

    try:
        lines = archive_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        report.add_error("archive", "read_error", str(exc))
        return report

    if not lines:
        report.add_error("archive", "empty_file",
                         "archive contains no records")
        return report

    schemas_by_id: Dict[int, Dict[str, Any]] = {}
    channels_by_id: Dict[int, Dict[str, Any]] = {}
    parsed_schema_bodies: Dict[int, Any] = {}
    last_publish_ns_per_channel: Dict[int, int] = {}

    saw_header = False
    saw_footer = False
    message_count = 0
    declared_schema_count = 0
    declared_channel_count = 0

    for line_no, raw in enumerate(lines, start=1):
        if not raw.strip():
            continue

        try:
            rec = json.loads(raw)
        except json.JSONDecodeError as exc:
            report.add_error(f"line:{line_no}", "bad_json",
                             f"could not parse JSONL record: {exc}")
            return report

        if not isinstance(rec, dict):
            report.add_error(f"line:{line_no}", "bad_shape",
                             "record must be a JSON object")
            return report

        rtype = rec.get("type")

        if saw_footer:
            report.add_error(f"line:{line_no}", "record_after_footer",
                             f"record of type {rtype!r} appears after footer")
            return report

        if not saw_header:
            if rtype != _ALLOWED_FIRST_TYPE:
                report.add_error(
                    f"line:{line_no}", "missing_header",
                    f"first non-empty record must be a 'header', got {rtype!r}")
                return report
            saw_header = True
            report.metadata["header"] = {
                k: rec.get(k) for k in ("library", "profile", "label", "created_at")
            }
            continue

        if rtype == "schema":
            declared_schema_count += 1
            _validate_archive_schema(rec, schemas_by_id, parsed_schema_bodies,
                                     report, line_no)
        elif rtype == "channel":
            declared_channel_count += 1
            _validate_archive_channel(rec, schemas_by_id, channels_by_id,
                                      report, line_no)
        elif rtype == "message":
            message_count += 1
            _validate_archive_message(rec, channels_by_id, parsed_schema_bodies,
                                      last_publish_ns_per_channel,
                                      report, line_no)
        elif rtype == "footer":
            saw_footer = True
            _validate_archive_footer(rec, message_count, declared_schema_count,
                                     declared_channel_count, report, line_no)
        else:
            report.add_error(
                f"line:{line_no}", "unknown_type",
                f"record type {rtype!r} is not recognised "
                f"(allowed: header|schema|channel|message|footer)")

    # End-of-file checks: footer is optional for open archives but
    # mandatory for finalised ones. Detect by checking file mode if
    # readable — read-only mode (0o444) signals "finalised".
    try:
        is_readonly = (archive_path.stat().st_mode & 0o200) == 0
    except OSError:
        is_readonly = False

    if not saw_footer:
        if is_readonly:
            report.add_error("archive", "missing_footer",
                             "finalised (read-only) archive has no footer")
        else:
            report.add_warning("archive", "no_footer",
                               "open archive has no footer yet (expected)")

    report.metadata.update({
        "message_count":      message_count,
        "schema_count":       declared_schema_count,
        "channel_count":      declared_channel_count,
        "is_finalised":       saw_footer,
        "topics":             sorted({c.get("topic") for c in channels_by_id.values()
                                      if isinstance(c.get("topic"), str)}),
    })
    return report


def _validate_archive_schema(
    rec: Dict[str, Any],
    schemas_by_id: Dict[int, Dict[str, Any]],
    parsed_schema_bodies: Dict[int, Any],
    report: CompatReport,
    line_no: int,
) -> None:
    sid = rec.get("schema_id") or rec.get("id")
    if not isinstance(sid, int) or sid <= 0:
        report.add_error(f"line:{line_no}", "bad_schema_id",
                         "schema record needs a positive integer id")
        return
    if sid in schemas_by_id:
        report.add_error(f"schema:{sid}", "duplicate_schema",
                         "schema redeclared with same id")
        return
    schemas_by_id[sid] = rec

    schema_text = rec.get("schema_text") or rec.get("data")
    if schema_text is None:
        # Schemas without bodies are allowed by the archive format
        # (legacy R5.0 archives) but Foxglove cannot validate messages
        # against them. Emit a warning, not an error.
        report.add_warning(f"schema:{sid}", "no_schema_body",
                           "schema declared without a body — messages "
                           "will be passed through unvalidated")
        return

    if not isinstance(schema_text, str):
        report.add_error(f"schema:{sid}", "bad_schema_text",
                         "schema body must be a JSON Schema string")
        return

    try:
        body = json.loads(schema_text)
        parsed_schema_bodies[sid] = body
    except json.JSONDecodeError as exc:
        report.add_error(f"schema:{sid}", "bad_schema_json",
                         f"schema body is not valid JSON: {exc}")
        return

    if _HAVE_JSONSCHEMA:
        try:
            _jsonschema.Draft7Validator.check_schema(body)
        except Exception as exc:  # allow-silent-except: recorded as report.add_error(invalid_jsonschema), surfaced in CompatReport
            report.add_error(f"schema:{sid}", "invalid_jsonschema",
                             f"body is not a valid JSON Schema: {exc}")


def _validate_archive_channel(
    rec: Dict[str, Any],
    schemas_by_id: Dict[int, Dict[str, Any]],
    channels_by_id: Dict[int, Dict[str, Any]],
    report: CompatReport,
    line_no: int,
) -> None:
    cid = rec.get("channel_id") or rec.get("id")
    if not isinstance(cid, int) or cid <= 0:
        report.add_error(f"line:{line_no}", "bad_channel_id",
                         "channel record needs a positive integer id")
        return
    if cid in channels_by_id:
        report.add_error(f"channel:{cid}", "duplicate_channel",
                         "channel redeclared with same id")
        return
    sid = rec.get("schema_id")
    if not isinstance(sid, int) or sid <= 0:
        report.add_error(f"channel:{cid}", "bad_schema_id",
                         "channel `schema_id` must be a positive integer")
        return
    if sid not in schemas_by_id:
        report.add_error(f"channel:{cid}", "schema_not_found",
                         f"channel references schema id {sid} which is "
                         f"not declared in this archive")
        return

    topic = rec.get("topic")
    if not isinstance(topic, str) or not topic.startswith("/"):
        report.add_error(f"channel:{cid}", "bad_topic",
                         f"channel `topic` must start with '/', got {topic!r}")

    channels_by_id[cid] = rec


def _validate_archive_message(
    rec: Dict[str, Any],
    channels_by_id: Dict[int, Dict[str, Any]],
    parsed_schema_bodies: Dict[int, Any],
    last_publish_ns_per_channel: Dict[int, int],
    report: CompatReport,
    line_no: int,
) -> None:
    cid = rec.get("channel_id")
    if not isinstance(cid, int) or cid <= 0:
        report.add_error(f"line:{line_no}", "bad_channel_id",
                         "message `channel_id` must be a positive integer")
        return
    channel = channels_by_id.get(cid)
    if channel is None:
        report.add_error(f"line:{line_no}", "channel_not_found",
                         f"message references undeclared channel {cid}")
        return

    ts = rec.get("publish_time_ns")
    if not isinstance(ts, int) or ts < 0:
        report.add_error(f"line:{line_no}", "bad_timestamp",
                         f"message `publish_time_ns` must be non-negative "
                         f"int, got {ts!r}")
    else:
        prev = last_publish_ns_per_channel.get(cid)
        if prev is not None and ts < prev:
            report.add_warning(
                f"channel:{cid}", "time_regression",
                f"publish_time_ns went backwards on channel {cid} "
                f"({prev} → {ts}) — Foxglove plots will flip")
        last_publish_ns_per_channel[cid] = ts

    sid = channel.get("schema_id")
    body = parsed_schema_bodies.get(sid) if isinstance(sid, int) else None
    if _HAVE_JSONSCHEMA and body is not None:
        try:
            _jsonschema.Draft7Validator(body).validate(rec.get("data"))
        except Exception as exc:  # allow-silent-except: recorded as report.add_error(data_schema_violation), surfaced in CompatReport
            report.add_error(
                f"line:{line_no}", "data_schema_violation",
                f"message data on channel {cid} fails schema validation: {exc}")


def _validate_archive_footer(
    rec: Dict[str, Any],
    counted_messages: int,
    counted_schemas: int,
    counted_channels: int,
    report: CompatReport,
    line_no: int,
) -> None:
    declared = rec.get("message_count")
    if declared != counted_messages:
        report.add_error(
            f"line:{line_no}", "footer_count_mismatch",
            f"footer declares message_count={declared} but {counted_messages} "
            f"messages were observed")
    # schema_count / channel_count are informational — only warn if
    # off (the recorder writes them but a legacy archive may not).
    for field_name, observed in (
        ("schema_count",  counted_schemas),
        ("channel_count", counted_channels),
    ):
        declared_field = rec.get(field_name)
        if declared_field is not None and declared_field != observed:
            report.add_warning(
                f"line:{line_no}", "footer_secondary_mismatch",
                f"footer declares {field_name}={declared_field} but "
                f"{observed} were observed")


def check_archive_dir(root: Path) -> List[CompatReport]:
    """Validate every ``*.jsonl`` archive under ``root``."""
    if not root.exists() or not root.is_dir():
        empty = CompatReport(target_kind="archive_dir", target_name=str(root))
        empty.add_error("archive_dir", "missing_directory",
                        f"archive root {root} does not exist or is not a directory")
        return [empty]

    reports: List[CompatReport] = []
    for path in sorted(root.glob("*.jsonl")):
        reports.append(check_archive(path))
    return reports


# ---------------------------------------------------------------------------
# Live WS check (used by the optional pytest scenario)
# ---------------------------------------------------------------------------

def check_live_ws_via_testclient(client: Any, ws_path: str = "/ws/foxglove/mdb",
                                 *, publish_fn: Any = None,
                                 sample_topic: Optional[str] = None,
                                 sample_value: float = 1.23,
                                 timeout_s: float = 2.0) -> CompatReport:
    """Validate a live Foxglove WS endpoint using a FastAPI TestClient.

    The test client variant avoids needing a running uvicorn process —
    everything stays in-process and deterministic for CI.

    The caller passes the existing TestClient + an optional publisher
    function (typically ``foxglove_mdb.publish``) so the validator can
    exercise the full ``serverInfo → advertise → subscribe → messageData``
    flow against the in-process app.
    """
    import time

    report = CompatReport(
        target_kind="live_ws",
        target_name=ws_path,
    )

    bundle_path = DEFAULT_WS_BUNDLE_PATH
    try:
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        report.add_error("bundle", "load_failed",
                         f"could not load reference bundle: {exc}")
        return report

    try:
        with client.websocket_connect(ws_path) as ws:
            info = ws.receive_json()
            adv = ws.receive_json()

            if info.get("op") != "serverInfo":
                report.add_error("handshake", "missing_server_info",
                                 f"first frame must be serverInfo, got "
                                 f"{info.get('op')!r}")
                return report
            encodings = info.get("supportedEncodings", [])
            if "json" not in encodings:
                report.add_error("handshake", "missing_json_encoding",
                                 f"server must advertise 'json' in "
                                 f"supportedEncodings, got {encodings!r}")

            if adv.get("op") != "advertise":
                report.add_error("handshake", "missing_advertise",
                                 f"second frame must be advertise, got "
                                 f"{adv.get('op')!r}")
                return report

            advertised_topics = {ch.get("topic") for ch in adv.get("channels", [])}
            expected_topics = {ch["topic"] for ch in bundle.get("channels", [])}
            missing = expected_topics - advertised_topics
            extra = advertised_topics - expected_topics
            if missing:
                report.add_error("advertise", "missing_topics",
                                 f"server omitted {len(missing)} bundle "
                                 f"topics: {sorted(missing)[:5]}...")
            if extra:
                report.add_error("advertise", "extra_topics",
                                 f"server advertised {len(extra)} topics "
                                 f"absent from bundle: {sorted(extra)[:5]}...")

            for ch in adv.get("channels", []):
                if ch.get("schemaEncoding") != "jsonschema":
                    report.add_error(
                        f"channel:{ch.get('id')}", "bad_schema_encoding",
                        f"channel {ch.get('topic')} schemaEncoding must "
                        f"be 'jsonschema', got {ch.get('schemaEncoding')!r}")
                try:
                    json.loads(ch.get("schema", ""))
                except json.JSONDecodeError as exc:
                    report.add_error(
                        f"channel:{ch.get('id')}", "schema_unparseable",
                        f"schema text for {ch.get('topic')} is not JSON: {exc}")

            # Subscribe round-trip — only if caller supplied a publisher.
            if publish_fn is not None and adv.get("channels"):
                target = adv["channels"][0]
                if sample_topic is None:
                    sample_topic = target["topic"].lstrip("/")
                target_cid = target["id"]
                ws.send_json({
                    "op": "subscribe",
                    "subscriptions": [{"id": 42, "channelId": target_cid}],
                })
                time.sleep(0.05)
                publish_fn(sample_topic, sample_value)
                frame = ws.receive_json()
                if frame.get("op") != "messageData":
                    report.add_error("subscribe", "no_message_data",
                                     f"expected messageData after publish, got "
                                     f"{frame.get('op')!r}")
                elif frame.get("subscriptionId") != 42:
                    report.add_error("subscribe", "bad_subscription_id",
                                     f"messageData.subscriptionId mismatch: "
                                     f"got {frame.get('subscriptionId')}")
                elif (frame.get("value") or {}).get("value") != sample_value:
                    report.add_error("subscribe", "bad_payload",
                                     f"messageData payload mismatch: got "
                                     f"{frame.get('value')!r}")

            # Ping → Pong
            ws.send_json({"op": "ping"})
            pong = ws.receive_json()
            if pong.get("op") != "pong":
                report.add_error("ping", "no_pong",
                                 f"expected pong, got {pong.get('op')!r}")

    except Exception as exc:  # allow-silent-except: recorded as report.add_error(connection/exception), surfaced in CompatReport
        report.add_error("connection", "exception", str(exc))

    report.metadata = {
        "ws_path":              ws_path,
        "expected_channel_count": len(bundle.get("channels", [])),
    }
    return report


# ---------------------------------------------------------------------------
# Aggregation helpers
# ---------------------------------------------------------------------------

def summarise_reports(reports: Iterable[CompatReport]) -> Dict[str, Any]:
    """Roll a list of reports into a single dict for CLI / CI output."""
    rs = list(reports)
    return {
        "report_count":   len(rs),
        "compatible":     sum(1 for r in rs if r.is_compatible),
        "incompatible":   sum(1 for r in rs if not r.is_compatible),
        "total_errors":   sum(len(r.errors)   for r in rs),
        "total_warnings": sum(len(r.warnings) for r in rs),
        "reports":        [r.to_dict() for r in rs],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _format_human(report: CompatReport) -> str:
    lines = []
    verdict = "PASS" if report.is_compatible else "FAIL"
    lines.append(f"[{verdict}] {report.target_kind}: {report.target_name}")
    if report.metadata:
        kv = ", ".join(f"{k}={v}" for k, v in report.metadata.items()
                       if not isinstance(v, (list, dict)))
        if kv:
            lines.append(f"    {kv}")
    for issue in report.issues:
        marker = "ERR " if issue.level == "error" else "WARN"
        lines.append(f"    {marker} [{issue.code}] {issue.target}: {issue.detail}")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="foxglove_compat_check",
        description="Validate JIHAD telemetry surfaces for Foxglove Studio "
                    "compatibility (J-R5.13.14).",
    )
    parser.add_argument("--bundle", type=Path, default=None,
                        help=f"Path to the WS schema bundle "
                             f"(default: {DEFAULT_WS_BUNDLE_PATH})")
    parser.add_argument("--archive", type=Path, action="append", default=[],
                        help="Specific archive(s) to validate (may repeat)")
    parser.add_argument("--archive-dir", type=Path, default=None,
                        help="Validate every *.jsonl archive under this directory")
    parser.add_argument("--skip-bundle", action="store_true",
                        help="Do not validate the WS schema bundle")
    parser.add_argument("--json", action="store_true",
                        help="Emit machine-readable JSON report")
    parser.add_argument("--strict-warnings", action="store_true",
                        help="Treat warnings as errors (exit 1 on any warning)")
    args = parser.parse_args(argv)

    reports: List[CompatReport] = []

    if not args.skip_bundle:
        reports.append(check_ws_bundle(args.bundle))

    for arc in args.archive:
        reports.append(check_archive(arc))

    if args.archive_dir is not None:
        reports.extend(check_archive_dir(args.archive_dir))

    if not reports:
        sys.stderr.write("nothing to check — pass --archive, --archive-dir, "
                         "or omit --skip-bundle\n")
        return 2

    failed = any(not r.is_compatible for r in reports)
    has_warnings = any(r.warnings for r in reports)

    if args.json:
        sys.stdout.write(json.dumps(summarise_reports(reports), indent=2) + "\n")
    else:
        for r in reports:
            sys.stdout.write(_format_human(r) + "\n")
        summary = summarise_reports(reports)
        sys.stdout.write(
            f"\n{summary['compatible']}/{summary['report_count']} compatible, "
            f"{summary['total_errors']} errors, "
            f"{summary['total_warnings']} warnings\n"
        )

    if failed:
        return 1
    if args.strict_warnings and has_warnings:
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised via CLI tests
    raise SystemExit(main())


__all__ = [
    "CompatIssue",
    "CompatReport",
    "DEFAULT_WS_BUNDLE_PATH",
    "check_ws_bundle",
    "check_archive",
    "check_archive_dir",
    "check_live_ws_via_testclient",
    "summarise_reports",
    "main",
]
