# Telemetry Archive — System Reference (R5.13)

> **Scope.** Operator + flight-engineer reference for the JIHAD telemetry
> archive subsystem. Read this if you need to (a) record a flight, (b)
> replay one, (c) compare two reconstructions, (d) integrate a new
> ground-station tool, or (e) understand retention policy.

> **Status.** R5.13 closed (16/18 sessions). Sessions 11 + 14 deferred —
> see *Open work* at the bottom.

---

## 1. The big picture

Every JIHAD flight (real or simulated) produces a single timestamped
**archive** describing what the system saw and what it did. The archive
format is a **JSONL stream** with the structure of an MCAP file
(header → schemas → channels → messages → footer) but in human-readable
JSON instead of binary CDR. We pay a small size cost in exchange for
trivial inspection (`grep`, `jq`, `head`) and zero binary parsing in
tests.

```
/api/mcap/start         (POST)   ─┐
/api/mcap/{id}/append   (POST)    ├─→  tmp/mcap_archives/<id>.jsonl
/api/mcap/{id}/stop     (POST)   ─┘
/api/mcap                          ←  list_archives()
/api/mcap/{id}                     ←  iter_records()
/ws/foxglove?archive_id=…          ←  live tail (legacy)
/ws/foxglove/mdb                   ←  R5.13.15 — Foxglove WS over MDB
/api/mcap/parity                   ←  RMS / max-abs comparator
```

The **on-disk format** is documented inline in
`py_glue/m13_py/server/mcap_archive.py`. The **wire format** for
external tooling is documented in this file.

---

## 2. Archive lifecycle

### 2.1 Start

```http
POST /api/mcap/start
{ "label": "preflight-burn-2026-05-10",
  "profile": "jihad-r5.13",
  "library": "jihad-py/20260510" }
```

Creates `tmp/mcap_archives/<archive_id>.jsonl` and registers it in the
in-memory recorder map. The first record is a `header` carrying the
profile + label + creation timestamp.

### 2.2 Append

```http
POST /api/mcap/{archive_id}/append
{ "schemas":  [ {schema_id, name, encoding, schema_text?} ],
  "channels": [ {channel_id, schema_id, topic, message_encoding?} ],
  "messages": [ {channel_id, publish_time_ns, log_time_ns?,
                 sequence?, data} ] }
```

Schemas + channels must be declared **before** any messages reference
them. The recorder rejects messages whose `channel_id` was never
declared (HTTP 400), which prevents the off-by-one drift that bit
older versions of MCAP.

### 2.3 Stop

```http
POST /api/mcap/{archive_id}/stop
```

Writes a `footer` record with the message count + duration, closes the
file handle, and **flips the file to read-only mode (`0o444`)**. From
that moment forward, any process attempting `open(path, 'a')` gets
`PermissionError`. This is R5.13.17 — the cheap defense-in-depth
against the "oops, I appended to a closed archive" class of bug.

> **Important.** A determined caller can still `chmod` again. The
> read-only bit is not an authorisation boundary; it is a developer
> ergonomics + audit-chain hint. Real authorisation lives in the
> Ed25519 manifest signature attached to bench bundles (R5.0.4).

---

## 3. Schemas — single source of truth

Channels reference schemas by id. The schemas come from
**`docs/system/MDB.yaml`** via the codegen pipeline:

```
docs/system/MDB.yaml
       │
       ▼ tools/mdb_codegen.py
       │
       ├── shared/schemas/mdb/parameters.proto         (proto3 — for MCAP binary writers)
       ├── shared/schemas/mdb/parameters.foxglove.json (Foxglove WS protocol)
       └── shared/schemas/mdb/jihad_mdb.xtce.xml       (CCSDS XTCE 1.2)
```

Three downstream consumers:

| Consumer | File | Purpose |
|---|---|---|
| MCAP binary writers (R5.13 future) | `parameters.proto` | one proto3 message per parameter, canonical `(timestamp_ns, value)` shape |
| Foxglove WebSocket Protocol | `parameters.foxglove.json` | `schemas` + `channels` arrays advertised on `/ws/foxglove/mdb` |
| External ground stations (Yamcs, COSMOS, ESA SCOS) | `jihad_mdb.xtce.xml` | XTCE 1.2 — every parameter has type + unit + range + DAL alias |

**CI gate.** `tools/mdb_codegen.py --check` is wired into
`.github/workflows/test.yml` (J-R3.15.12). Any change to `MDB.yaml`
that does not regenerate the five derived files (C++/Python/proto/
foxglove/xtce) fails CI. There is no way to drift.

---

## 4. The Foxglove WebSocket endpoint (R5.13.15)

Endpoint: `ws://<host>/ws/foxglove/mdb`

Implements a subset of the
[Foxglove WebSocket Protocol](https://github.com/foxglove/ws-protocol)
sufficient for Foxglove Studio to discover MDB-defined channels and
visualise live values.

### 4.1 Frame sequence (text JSON)

```
1. server → client   {"op": "serverInfo", "name": "JIHAD MDB",
                      "supportedEncodings": ["json"], "capabilities": []}
2. server → client   {"op": "advertise",
                      "channels": [
                        {"id": 1, "topic": "/altitude_msl_m",
                         "encoding": "json",
                         "schemaName": "jihad.mdb.AltitudeMslM",
                         "schemaEncoding": "jsonschema",
                         "schema": "{...inline JSON Schema...}"},
                        ...
                      ]}
3. client → server   {"op": "subscribe",
                      "subscriptions": [{"id": 100, "channelId": 1}]}
4. server → client   {"op": "messageData", "subscriptionId": 100,
                      "receiveTimestamp": 1700000000000000000,
                      "value": {"timestamp_ns": ..., "value": 42.5}}
5. client → server   {"op": "unsubscribe", "subscriptionIds": [100]}
6. either side       {"op": "ping"}  /  {"op": "pong"}
```

### 4.2 Producer side

Anywhere in the Python codebase:

```python
from m13_py.server.foxglove_mdb import publish

publish("altitude_msl_m", 1234.5)        # uses time.time_ns()
publish("propellant_pressure", 4.1e7,    # explicit timestamp
        ts_ns=1_700_000_000_000_000_000)
```

The bus drops samples on slow consumers (queue is bounded at 1024
records). For lossless capture, write to the MCAP archive instead.

### 4.3 Why text frames

Foxglove Studio accepts both binary and text JSON frames. We chose
text for the first cut because:

1. Trivial to debug — `websocat ws://...` prints human-readable JSON.
2. Reuses the same encoding as the on-disk archive.
3. Test suite uses FastAPI `TestClient` which speaks text WS.

A binary frame variant is on the R5.14+ roadmap behind
`JIHAD_FOXGLOVE_BINARY=1` if bandwidth becomes a concern.

---

## 5. Parity comparator (R5.13.10)

Endpoint: `POST /api/mcap/parity`

Compares two archives by aligning messages on `(channel_id, sequence)`
and computing per-field statistics:

* `overall_rms` — `√(Σ(a−b)² / N)` across every leaf numeric field.
* `overall_max_abs` — peak absolute difference.
* `topics[].fields[]` — per-field RMS + max + first-divergence timestamp.
* `unmatched_a / unmatched_b` — messages present on one side only.
* `unmatched_topics` — channels present on one side only.

Use cases:

* **Flight-vs-sim** — record one MCAP from the simulator and one from
  the real flight, then call `/api/mcap/parity` to surface every
  divergence with timestamp + magnitude.
* **C++ vs Python** — run the same scenario through both engines,
  archive both, compare. Catches bindings drift.
* **Replay determinism** — archive a run, replay it, archive the
  replay, compare. Anything > 0 is a non-determinism bug.

### 5.1 Threshold

`POST` body accepts `"threshold": <float>` — differences ≤ threshold
are folded to zero before squaring. Use `0.0` for bit-exact runs and
something like `1e-9` for floating-point noise.

---

## 6. Migration tool (R5.13.13)

`tools/migrate_bundles_to_mcap.py` converts R5.0 bench bundles
(`bench_artifacts/<unit>/<run_id>/data.csv` + `metadata.json`) into
MCAP-compatible JSONL archives.

```bash
# Dry-run (no files written)
python tools/migrate_bundles_to_mcap.py

# Commit + filter to one unit
python tools/migrate_bundles_to_mcap.py --commit --unit U-001

# Custom output root
python tools/migrate_bundles_to_mcap.py --commit \
    --bundle-root bench_artifacts \
    --archive-root /var/lib/jihad/mcap
```

### 6.1 Mapping rules

* CSV column `timestamp_s` / `time_s` / `t` / `timestamp` / `time` is
  the time axis (seconds → ns).
* Every other column whose name matches an MDB parameter id verbatim
  is wired to the existing MDB schema + channel id.
* Unmapped columns get a `jihad.legacy.<name>` schema with the generic
  `(timestamp_ns, value)` shape — Foxglove Studio still plots them but
  without MDB-derived bounds.

### 6.2 Idempotency

The archive_id is derived deterministically from `(unit, run_id)`, so
re-running migration on the same bundle produces a byte-identical
archive. This is verified by
`py_glue/tests/test_bundle_to_mcap_migration.py::TestIdempotency`.

---

## 7. Storage policy (R5.13.17)

### 7.1 Layout

```
${JIHAD_MCAP_ARCHIVE_ROOT:-tmp/mcap_archives}/
  <archive_id>.jsonl       ← finalised archives are 0o444 (read-only)
```

### 7.2 Retention

Set `JIHAD_MCAP_RETENTION_DAYS=<float>` and call:

```python
from m13_py.server.mcap_archive import sweep_expired_archives
deleted = sweep_expired_archives()    # returns deleted archive_ids
```

Or via cron / systemd timer:

```
[Service]
ExecStart=/usr/bin/python -c "from m13_py.server.mcap_archive import sweep_expired_archives; print(sweep_expired_archives())"
Environment=JIHAD_MCAP_RETENTION_DAYS=30
Environment=JIHAD_MCAP_ARCHIVE_ROOT=/var/lib/jihad/mcap

[Timer]
OnCalendar=daily
```

**Safety properties** (verified in
`py_glue/tests/test_mcap_storage_policy.py`):

* No-op when env var is unset, zero, negative, or non-numeric.
* Open archives (writable mode) are **never** swept, even if their
  mtime is older than the horizon.
* Only finalised (read-only) archives older than `now − N days` get
  deleted.

### 7.3 Thread safety

The recorder uses an `asyncio.Queue` per WebSocket subscriber and a
`threading.Lock` around the in-memory `_OPEN` map. The retention
sweeper does not touch `_OPEN` — it only inspects the on-disk file
mode. There is no race window where a still-open archive could be
swept.

---

## 8. UI surface

| Component | Purpose | DAL |
|---|---|---|
| `web/src/components/replay/ArchiveListPanel.vue` | Browse archives, filter by label/profile | D |
| `web/src/components/replay/TimelineScrubber.vue` | Per-channel time-series scrubbing | D |
| `web/src/components/replay/TopicLatestPanel.vue` | Latest value per topic, live | D |
| `web/src/views/MdbBrowserView.vue` | Read-only catalogue of every MDB parameter | C |

Live tab uses `/ws/foxglove/mdb`. Archive tab uses `/api/mcap`.

---

## 9. Failure modes & recovery

| Symptom | Likely cause | Fix |
|---|---|---|
| `PermissionError: open(... 'a')` | Trying to append to a finalised archive | Start a new archive — finalised ones are immutable. |
| `HTTPException 400 — channel_id` | Message before channel declaration | Send `schemas` + `channels` in the same `append` call as the first messages, or in a prior call. |
| Foxglove Studio shows no channels | `parameters.foxglove.json` not regenerated after MDB.yaml change | Run `python tools/mdb_codegen.py`. CI gate (R3.15.12) catches this on push. |
| Migration tool drops cells | Non-numeric value in CSV | Expected — only numeric fields are emitted. Use the raw CSV for forensic work. |
| Sweeper deleted a fresh archive | Wrong `JIHAD_MCAP_ARCHIVE_ROOT` or clock skew | Verify both env vars; reproduce in dry-run by reading file mtimes manually. |

---

## 10. Open work

The following sessions are deferred to a later release because they
need infrastructure outside R5.13's scope:

| Session | Why deferred |
|---|---|
| **J-R5.13.11** Flight-vs-sim parity test framework wrapper | Needs the simulator integration story (R5.0 closed but flight HW path is on R6). The comparator (R5.13.10) is in place; framework wrapping is the missing piece. |
| ~~**J-R5.13.12** Replay determinism vaporware audit~~ | ✅ **Closed 2026-05-16** via `mcap_archive.replay_archive()` + `tools/mcap_replay_audit.py` + `test_mcap_replay_determinism.py` (11 pytests PASS). The earlier "needs R5.14 replay engine" rationale was a misclassification — the contract is round-trip byte determinism (read → re-emit → SHA-256 match), achievable with the existing recorder once header timestamps are propagated rather than re-generated. See SR-MCAP-REPLAY-001. |
| ~~**J-R5.13.14** Foxglove Studio compatibility integration test~~ | ✅ **Closed 2026-05-12** via headless emulation (`py_glue/m13_py/server/foxglove_compat.py` + `tools/foxglove_compat_check.py`). Foxglove Studio Electron is not required in CI — the validator drives the same WS handshake + MCAP schema rules Foxglove uses internally. 33 pytests. See SR-MCAP-FOX-001. |

When R6 (real flight HW) lands, the remaining J-R5.13.11 becomes a
single-session follow-up. The schema + endpoint surface is already
in place.

---

## 11. Quick reference

```bash
# Regenerate every MDB-derived schema (5 outputs).
python tools/mdb_codegen.py

# Verify nothing is out of sync.
python tools/mdb_codegen.py --check

# Migrate every bench bundle.
python tools/migrate_bundles_to_mcap.py --commit

# Run the full R5.13 test sweep.
cd py_glue && python -m pytest \
    tests/test_mcap_archive_endpoint.py \
    tests/test_foxglove_mdb_ws.py \
    tests/test_bundle_to_mcap_migration.py \
    tests/test_mcap_storage_policy.py \
    tests/test_mdb_codegen_extensions.py
```

---

> **Cross-references.**
> * `docs/system/SRS.yaml` — SR-MCAP-001..008, SR-MDB-001..013
> * `docs/system/MDB.yaml` — single source of truth for parameter metadata
> * `PENDING_PLAN.md` §R3.15 — codegen pipeline rationale
> * `PENDING_PLAN.md` §R5.13 — full session breakdown
> * `PROGRESS.md` — append-only history of R5.13 closures
