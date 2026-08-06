# Scenario Storage Contract

Status: J-CAT-SCEN.2 closed 2026-06-10.

## Decision

Scenarios are durable backend records, not session memory.
`py_glue/m13_py/server/scenarios.py` stores them in SQLite at:

```text
py_glue/m13_py/server/scenarios.db
```

The in-memory `_SCENARIOS` map is a cache only. SQLite is the source of
truth.

## Semantics

- Scope: shared single-tenant scenario library for the current backend
  process. Per-user partitioning is deferred until auth/tenancy policy
  exists for vehicles, missions, and scenarios together.
- Concurrency: last-write-wins, matching the pre-existing `PUT
  /api/scenarios/{id}` contract.
- Write order: disk first, cache second. If SQLite write fails, the cache
  is not mutated.
- Load path: `_ensure_db()` loads all rows on first access. Missing DB
  file is first boot and returns an empty library.
- Restart evidence: `_simulate_restart_for_tests()` drops the cache and
  reloads from SQLite; tests prove create/update/delete/template-load
  survive this path.
- Corruption handling: one corrupt row raises
  `ScenarioRecordCorruptError`, a subclass of
  `_record_durability.RecordCorruptError`. The server must not silently
  skip bad rows or start with a partial scenario library.
- Audit boundary: locked scenario draft mutation writes an audit row
  before returning HTTP 409.

## Non-Goals

- This does not complete `/api/scenarios/{id}/run`; that remains
  J-CAT-SCEN.5.
- This does not create catalog scenarios from rocket ids; that remains
  J-CAT-SCEN.3.
- This does not introduce per-user scenario ownership. The current app
  already treats vehicles/missions/scenarios as shared server resources.

## Evidence

- `py_glue/tests/test_scenarios_durability.py`
- `py_glue/tests/test_scenarios.py` J-CAT-SCEN.1 domain-contract tests
- `docs/system/MOCK_DEBT.yaml::scenario-storage-in-memory` closed
