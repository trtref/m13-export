# Log Event Taxonomy (Rule #33)

> Canonical registry of every `EventType` value emitted by JIHAD
> structured loggers (`shared/observability/structured_logger.py`).
>
> Founding session: **J-R7.33.2** (2026-06-29) — closes
> `MOCK_DEBT::partition-builder-structured-logger-pending` +
> `MOCK_DEBT::logger-free-text-15-files` +
> `MOCK_DEBT::wall-clock-in-control-flow-debt`.
>
> See `AGENTS.md` §1 Rule #33 for the canonical 6-field schema and the
> contract every entry obeys.

## Adding a new event

1. Add an enum member to `shared/observability/log_schema.py::EventType`
 with `UPPER_SNAKE` name + `lower_snake` value.
2. Add a row in the relevant section of this file documenting:
 - When the event fires (1-2 sentences)
 - Required `payload` keys + their unit suffix (Rule #25)
 - Severity (`INFO` / `WARN` / `ERROR`) — `DEBUG` reserved for
 future opt-in verbose logging
3. Update the test fixture in
 `py_glue/tests/test_structured_logger.py` covering the new event.

## Naming convention

- `<subject>_<verb>_<outcome>`:
 - `PARTITION_SIGNED` — subject=partition, verb=signed, outcome=ok
 - `PARTITION_EMPTY_PAYLOAD_REJECTED` — subject=partition,
 verb=rejected, qualifier=empty_payload
- Failure variants end in `_REJECTED` / `_FAILED` / `_TIMEOUT` /
 `_MISMATCH` / `_DRIFT`.
- Successful variants are bare past-participle (`_SIGNED`, `_LOADED`,
 `_FLUSHED`).

## Events (founding scope J-R7.33.2)

### CLI / build tooling

| Event | Severity | When fires | Required `payload` keys |
|---|---|---|---|
| `PARTITION_SIGNED` | INFO | `partition_builder.py::main` completed a successful Ed25519 sign on a non-empty firmware payload. | `payload_bytes`, `output_path`, `header_bytes`, `signed_total_bytes` |
| `PARTITION_EMPTY_PAYLOAD_REJECTED` | ERROR | `partition_builder.py::main` refused to sign because the input payload file was zero-bytes (Rule #13 fail-loud precondition). | `payload_path` |

### Generic diagnostic escape hatch

| Event | Severity | When fires | Required `payload` keys |
|---|---|---|---|
| `SERVER_DIAGNOSTIC` | INFO / WARN / ERROR | Wider-sweep migration aid (J-R7.33.3) — server-startup or single-shot diagnostic emission that has not yet been narrowed to a domain-specific `EventType`. Each migrated call still ships a typed `payload` dict (Rule #33 §5). The event type narrows when the call site's owner picks a domain-specific value (tracked in `MOCK_DEBT::logger-event-type-narrowing-followup`). | call-site-specific |

## Cross-references

- **Rule #33** — canonical schema + 6-field contract (`AGENTS.md` §1).
- **Rule #62** — registry taxonomy governance (this file IS such a
 registry; the `EventType` enum is the closed-set taxonomy).
- **Rule #20** — `timestamp_us` MUST be sim time in flight code; the
 wall-clock fallback is honest about its source via
 `payload["_source"] = "wall_clock"`.
- **Rule #36** — output provenance (`_source` stamp is the disclosure).
- **Rule #25** — `payload` keys carry unit suffixes
 (`payload_bytes` not `payload`; `timeout_ms` not `timeout`).
- **Rule #14** — `LogEntry` Pydantic model + future C++ mirror
 (`core_cpp/include/jihad/observability/log_schema.hpp`) must parity-
 match; gate will land with the C++ side (deferred to J-R7.33.5).

## Schema evolution

The `EventType` enum is **closed** (Rule #24) — adding a member is a
PR-reviewable change with a registry entry above. Removing or renaming
a member is a Rule #24 deprecation (mark `Deprecated` in the docstring
+ keep the member for one release + then remove with a migration tool).

## Wider-sweep plan

J-R7.33.3 migrates the ~15 server files currently emitting via
`logger.X("..." , arg)` to the structured logger (each call site picks
a domain-specific event type or temporarily uses `SERVER_DIAGNOSTIC`
with a `MOCK_DEBT::logger-event-type-narrowing-followup` tracker).

J-R7.33.4 lands the CI gates:
- `tools/check_no_print_in_flight.py`
- `tools/check_structured_logging.py`
- `tools/check_log_schema.py`
- `tools/check_log_volume_budget.py`

See `AGENTS.md` §1 Rule #33 `#### Enforcement` for the full schedule.
