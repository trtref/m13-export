# Command Verification (R5.12) — DAL-A State Machine

> **Status**: backend state/history ✅ — automatic timeout watchdog ✅ (2026-07-31) — read-only historical UI ✅ (Phase 0B containment) — FC stub ✅ — containment E2E ✅ — cache-rebuild on restart ✅ (J-R7.RULE66.COMMAND-VERIFIER.CACHE-REBUILD 2026-06-06) — fc_stub auto-build ✅ (J-R5.12.GAP5.CLI-AUTOBUILD 2026-06-06) — backend WebSocket protocol ✅ (no current UI consumer) — independent reviewer ⏳ (DAL-A board-pick gated).
> **Owner**: GNC Software (state machine), Flight Software (FC ack emitter), GCS Software (operator UI).
> **DAL**: A (a command in the chain can ignite pyro, arm the vehicle, or commit a maneuver).
> **Replaces**: `approvals.py` binary `approve / reject` state (R3.10) — preserved as backward-compat layer.
> **Inspired by**: the ECSS PUS-1 telecommand-verification service model, Yamcs command-verifier windows, and the NASA cFS command pattern. The local stage names and numeric defaults are project choices, not verbatim standard values.

---

## 1. Why a State Machine, Not a Boolean

The pre-R5.12 design recorded `approvals[seq_id] = {approved | rejected}`. That model has a **silent-failure window** for DAL-A operations:

| Scenario | Boolean record | Reality | Operator sees |
|---|---|---|---|
| Operator clicks "Burn" | `approved = true` | Radio link dropped between operator and FC | "Burn approved" — assumes vehicle is burning |
| FC NACKs the burn | `approved = true` | FC rejected (safety check, e.g., outside engagement envelope) | Still "approved" |
| Burn starts but pyro line opens mid-burn | `approved = true` | `Failed` mid-execution | "Approved" — no failure surfaced |

For a DAL-A vehicle, **ground state must equal flight state**, always — otherwise a Flight Authority sign-off becomes meaningless. The state machine forces every transition to acknowledge a real-world event (FC ack frame, exec start, exec done, or an explicit failure) before flipping a ground bit.

> **Reference scenario** (`PENDING_PLAN.md §R5.12`): "Operator presses 'burn' → UI shows 'burning' → reality: radio link dropped → rocket never received the command → divergence between ground state and flight state." The state machine eliminates this case by gating ground "burning" on a positive `AckedByFc` from the vehicle.

---

## 2. State Machine — 9 Stages, 8 Forward Transitions, 16 Failure Transitions

The canonical definition lives in `core_cpp/include/jihad/command/command_verifier.hpp`:

```text
                ┌─────────────────────────────────────────────────────────┐
                │                  FAILURE TRANSITIONS                    │
                │     (any non-terminal stage → one terminal failure)     │
                │                                                         │
                │     ┌─────────┐  ┌──────┐  ┌──────────┐  ┌────────┐     │
                │     │ Timeout │  │ Nack │  │ Rejected │  │ Failed │     │
                │     │   -1    │  │  -2  │  │    -3    │  │   -4   │     │
                │     └────▲────┘  └──▲───┘  └────▲─────┘  └───▲────┘     │
                └──────────┼──────────┼───────────┼────────────┼──────────┘
                           │          │           │            │
                ┌──────────┴──────────┴───────────┴────────────┴──────────┐
                │                                                         │
                │   ┌────────┐   ┌──────────┐   ┌───────────┐             │
   Loaded ─────►│   │Uplinked│──►│AckedByFc │──►│ Executing │──► Completed│
   (0)          │   │   (1)  │   │    (2)   │   │     (3)   │      (4)   │
                │   └────────┘   └──────────┘   └───────────┘             │
                │                                                         │
                └─────────────────────────────────────────────────────────┘
```

**Forward path (DAL-A invariant: must walk every stage, no skipping)**:

| From | To | Endpoint | Trigger |
|---|---|---|---|
| `<absent>` | `Loaded` | `POST /api/commands` | Operator queues command on ground |
| `Loaded` | `Uplinked` | `POST /api/commands/{id}/uplink` | Radio layer reports byte stream on the wire |
| `Uplinked` | `AckedByFc` | `POST /api/commands/{id}/ack` | FC `Ack` frame received (J-R5.12.12 emitter) |
| `AckedByFc` | `Executing` | `POST /api/commands/{id}/executing` | FC `ExecStart` frame received |
| `Executing` | `Completed` | `POST /api/commands/{id}/completed` | FC `ExecDone` frame received |

**Failure paths (any non-terminal stage admits all four)**:

| To | Endpoint | Trigger | Reason field |
|---|---|---|---|
| `Timeout` | automatic watchdog; manual `POST /api/commands/{id}/timeout` remains as an explicit force override | Stage verification window expired, or an authorised external watchdog declares expiry | fixed `"timeout"` in the native event; detailed automatic reason in audit metadata |
| `Nack` | `POST /api/commands/{id}/nack` | FC `Nack` frame received | operator-supplied |
| `Rejected` | `POST /api/commands/{id}/rejected` | Ground-side rejection (range safety, geofence, RBAC veto) | operator-supplied |
| `Failed` | `POST /api/commands/{id}/failed` | FC `ExecFail` frame received during execution | operator-supplied |

**Terminal classification**:

```cpp
bool is_terminal(CommandStage s)        { return s == Completed || is_terminal_failure(s); }
bool is_terminal_success(CommandStage s) { return s == Completed; }
bool is_terminal_failure(CommandStage s) { return s == Timeout || s == Nack ||
                                                   s == Rejected || s == Failed; }
```

A terminal stage rejects every further transition with `CommandVerifierError` → HTTP `409 Conflict`. There is **no reset** transition — a failed command stays failed in the audit chain forever.

---

## 3. Timeouts (`CommandTimeouts`)

The defaults below are project operational values. PUS motivates timed
telecommand verification and Yamcs supports configurable verifier windows;
neither source mandates these three numbers or a "profile B (manned ops)":

| Stage gap | Default | Bound (server-side) | Source |
|---|---|---|---|
| `Uplinked → AckedByFc` | **500 ms** | (0, 600 000] ms | Round-trip on a healthy radio (CCSDS uplink + FC ISR) |
| `AckedByFc → Executing` | **1 000 ms** | (0, 600 000] ms | FC scheduler latch — typically 1 control tick |
| `Executing → Completed` | **30 000 ms** | (0, 3 600 000] ms | Worst-case burn duration for tactical motors |

Per-command override is allowed in `CommandLoadRequest.timeouts_ms` — useful for `pyro_test` (extend `executing_to_done_ms`) or `arm` (tighten `uplink_to_ack_ms` so a slow FC trips Timeout instead of false-arming).

**Runtime enforcement**: the C++ state machine remains deterministic and
clock-injected: `is_timeout_due(now_ns)` never reads a clock itself. The FastAPI
server owns a 100 ms periodic watchdog that calls this predicate for every
`Uplinked`, `AckedByFc`, and `Executing` command. A due command is committed as
`Timeout` with actor `system:command-timeout-watchdog` through the same signed,
hash-chained audit transaction as a manual transition. `GET` list/detail and WS
join also sweep as recovery backstops, so a delayed or unavailable background
task cannot leave a due row silently active.

The stage deadline has two representations: monotonic microseconds for runtime
decisions and an ISO-8601 UTC projection persisted in the transition audit row.
On restart the UTC value is rebased onto the new monotonic epoch. Consequently,
a restart (including a machine reboot that resets monotonic time) does not grant
an in-flight command a fresh timeout window. The strict C++ boundary is retained:
`elapsed_ms == timeout_ms` is not due; the first due instant is the following
whole millisecond.

---

## 4. Wire Format (`CommandSnapshot`)

The read-model returned by every endpoint — UI consumes this without transformation:

```jsonc
{
  "seq_id":               42,
  "kind":                 "arm",
  "stage":                "Executing",            // CommandStage::name
  "payload":              { "target": "ALPHA-1" }, // opaque to verifier
  "timeouts_ms":          { "uplink_to_ack_ms": 500,
                            "ack_to_executing_ms": 1000,
                            "executing_to_done_ms": 30000 },
  "last_transition_us":   2034567890,             // JS-safe µs since boot
  "last_event": {
    "seq_id":       42,
    "from_stage":   "AckedByFc",
    "to_stage":     "Executing",
    "timestamp_us": 2034567890,                   // JS-safe µs since boot
    "reason":       null                          // present on failure transitions
  },
  "is_terminal":          false,
  "is_terminal_success":  false,
  "is_terminal_failure":  false,
  "created_at":           "2026-05-12T02:36:00Z",
  "created_by":           "operator"
}
```

Field invariants:

- `seq_id` is allocated monotonically and resumes above the largest durable audit-chain value after restart.
- `stage` is the C++ `CommandStage` enum `.name` — never `.value`. The UI must not switch on the integer.
- `last_event` is `null` for a freshly-loaded command (no transition yet); first populated by `mark_uplinked`.
- `is_terminal_*` are computed server-side from `cmd.is_terminal*(stage)` — **the UI MUST NOT decide terminality on its own** (Rule #3 — backend single source of truth).
- `timestamp_us` / `last_transition_us` are **microseconds since the server's boot** (monotonic). NOT nanoseconds: JavaScript's `Number` type loses precision above 2^53-1 ≈ 9.007e15, so `time.monotonic_ns()` values overflow after ~104 days of uptime — silently corrupting the ordering of adjacent transitions on this DAL-A surface. Microseconds buy ~285 years of headroom while preserving every bit of resolution the 500 / 1000 / 30000 ms project thresholds need. The C++ `CommandVerifier` is unchanged internally (still int64 ns — SR-CMD-001..007 contract intact); only the HTTP wire crosses the unit. See `J-R7.RULE14.COMMAND-VERIFIER.TIMESTAMP-FIX` (2026-06-06) for the founding rationale.

---

## 5. REST Surface

All routes mount under `/api/commands` via `py_glue/m13_py/server/command_verifier.py`. Every transition endpoint returns the *updated* `CommandSnapshot` so the client cache is patched atomically with the server-side state change — no polling race.

| Method | Path | Body | Role gate | Audit action |
|---|---|---|---|---|
| `POST` | `/api/commands` | `CommandLoadRequest` | `engineer ∨ operator ∨ flight_director` | `edit` (`<absent> → Loaded`) |
| `GET`  | `/api/commands` | — | `current_user` | — |
| `GET`  | `/api/commands/{seq_id}` | — | `current_user` | — |
| `POST` | `/api/commands/{seq_id}/uplink` | `CommandTransitionRequest` | `operator ∨ flight_director` | `edit` |
| `POST` | `/api/commands/{seq_id}/ack` | `CommandTransitionRequest` | `operator ∨ flight_director` | `edit` |
| `POST` | `/api/commands/{seq_id}/executing` | `CommandTransitionRequest` | `operator ∨ flight_director` | `edit` |
| `POST` | `/api/commands/{seq_id}/completed` | `CommandTransitionRequest` | `operator ∨ flight_director` | `approve` |
| `POST` | `/api/commands/{seq_id}/timeout` | `CommandFailureRequest` | `operator ∨ flight_director` | `reject` |
| `POST` | `/api/commands/{seq_id}/nack` | `CommandFailureRequest` | `operator ∨ flight_director` | `reject` |
| `POST` | `/api/commands/{seq_id}/rejected` | `CommandFailureRequest` | `operator ∨ flight_director` | `reject` |
| `POST` | `/api/commands/{seq_id}/failed` | `CommandFailureRequest` | `operator ∨ flight_director` | `reject` |
| internal | 100 ms watchdog sweep | — | `system:command-timeout-watchdog` | `reject` on due timeout |

**Error contract**:

- Illegal transition (e.g. `mark_ack` from `Loaded` without prior `mark_uplink`) → `409 Conflict` with the C++ `CommandVerifierError.what()` message.
- Unknown `seq_id` → `404 Not Found`.
- Insufficient role → `403 Forbidden` (auth layer; pre-routes).
- Bindings missing (development server without `jihad_py.command`) → `503 Service Unavailable`.
- A stopped/failed timeout-watchdog task → `503 Service Unavailable` on subsequent command operations, with the task error in `detail`.

---

## 6. Audit Chain Integration

Every transition is first applied to a private verifier candidate. Only after
validation succeeds is a hash-chained audit row appended; only after that durable
write succeeds is the candidate published to the in-memory cache. The state lock
covers this whole transaction, serialising FC/operator events against watchdog
expiry. An audit failure therefore leaves the visible state unchanged. If the
process crashes after the audit append but before publication, replay publishes
the durable transition on restart.

**Cache rebuild on restart** (Rule #66 + Rule #87; closed J-R7.RULE66.COMMAND-VERIFIER.CACHE-REBUILD 2026-06-06):

Pre-rebuild, the in-memory `_RECORDS: Dict[int, _CommandRecord]` was wiped on every process restart while the audit chain — the source of truth — persisted on disk via Rule #66's SQLite store. Outcome: a `burn` command in `Executing` disappeared from the operator UI if the FastAPI pod restarted mid-burn, even though every transition was hash-chained to disk. Ground state ≠ flight state, exactly the DAL-A invariant the state machine exists to prevent.

Post-rebuild (lazy hydration via `_ensure_records_hydrated()`, mirroring `audit._ensure_db` / `vehicles._ensure_db` / `missions._ensure_db` — Rule #23 reuse): on startup or the first endpoint call, the rebuild walks every audit row with `stageId="system" AND pageNumber="5.12"` in counter-ascending order, parses the canonical summary `R5.12 cmd seq=<N> kind=<K> <from> -> <to>[ reason=...]`, groups by `seq_id`, and replays each command's transition history against a fresh `CommandVerifier`. The Loaded transition's `notes` field carries deterministic `{payload, timeouts}` JSON. Every later row uses the `m13.command-transition.v1` notes schema containing `timestamp_us`, `reason`, and `deadline_utc`. Legacy Loaded rows fall back to empty payload + default timeouts with a WARN; legacy active-stage rows derive a conservative deadline from the audit timestamp.

Synthetic monotonic timestamps are used for native replay because a persisted
boot-relative value is invalid after a machine reboot. The persisted UTC deadline
is then rebased onto the current monotonic clock. If that deadline is already past,
the startup sweep commits `Timeout` immediately; it does not start a new full
stage window.

`ChainReplayError` (subclass of `RuntimeError`) is raised on any inconsistency: a `seq_id`'s first chain row is not `<absent> → Loaded`, a transition the C++ state machine refuses, or an unknown `to_stage`. Rule #13 fail-loud — the rebuild does NOT silently swallow corruption to a partial cache, because a partial cache means ground state ≠ chain ≠ flight state.

**Row schema** (matches `AuditEntry` in `audit.py:92`):

| Field | Value for R5.12 |
|---|---|
| `id` | UUIDv4, server-allocated |
| `ts` | ISO-8601 UTC |
| `actor` | Bearer-token `sub` claim, or `system:command-timeout-watchdog` for automatic expiry |
| `stageId` | `"system"` (the command verifier is a system actor, not a wizard page) |
| `pageNumber` | `"5.12"` (R5.12 phase tag) |
| `action` | `approve` for `→Completed`, `reject` for `→{Timeout, Nack, Rejected, Failed}`, `edit` for every other transition |
| `summary` | `"R5.12 cmd seq=<N> kind=<K> <from> -> <to>[ reason=<R!r>]"` |
| `notes` | Loaded metadata JSON, or canonical `m13.command-transition.v1` JSON with timestamp/reason/deadline |
| `prevHash` | SHA-256 of the previous chain row's `entryHash`; `null` on the genesis row only |
| `entryHash` | SHA-256 over canonical-JSON of every other field |
| `signature` | Base64 Ed25519 signature over `entryHash` if `JIHAD_AUDIT_SIGNING_KEY` is set |

**External verification**: an auditor with the Ed25519 public key can replay the chain offline (`tools/audit_verify.py`) and confirm each row's `entryHash` + `signature` without contacting the server. The verification logic does **not** depend on the verifier's in-memory state — that is the whole point.

---

## 7. UI Integration

### 7.1 Historical command client (`web/src/api/commands.ts`)

The browser client exposes only `GET /api/commands` and
`GET /api/commands/{seq_id}`. It retains the full `CommandSnapshot` wire type so
historical records remain interpretable, but it has no command-loading,
forward-transition, or failure-transition method.

### 7.2 `<GcsCommandView>` (`web/src/views/GcsCommandView.vue`)

The operator-facing route at `/gcs/commands` is a read-only durable-history
surface under Phase 0B containment:

- it displays the stable reason `flight_execution_v2_contained` next to the
  history;
- it lists backend-owned `seq_id`, stage, kind, payload, creator, and creation
  time without deriving a new stage locally;
- it exposes a GET-only refresh action;
- it contains no form, command-kind selector, payload textarea, load action,
  per-row transition action, or rejection control.

The previous interactive tracker, browser transition composable, and burn
countdown were removed with the operational Execution-v2 UI path. Historical
inspection does not restore command or flight authority.

---

## 8. FC Stub (J-R5.12.12) — Counterparty in CI

The real flight computer is hardware-gated on Rule #2 (board pick + DAL-A firmware). To exercise the full transition matrix in CI before the real FC firmware lands, we ship a **host-runnable stub** at `embedded/fc_stub/`. The stub is:

- A C++17 library (`jihad_fc_stub`) emitting `CommandAckFrame` packets (`{ seq_id, kind, timestamp_ns, optional reason }`) through a pluggable `TransportSink` interface — happy path emits `Ack → ExecStart → ExecDone` with configurable inter-frame latencies.
- A `MemoryTransportSink` (thread-safe deque) used by GTest unit tests.
- A CLI driver (`embedded/fc_stub/cli/fc_stub_cli.cpp`) emitting one JSON object per line so Python parity tests can drive the stub from outside the C++ process.
- **Not flight code** — lives at `embedded/fc_stub/`, NOT `embedded/firmware/`. A CMake guard rejects a flight build that pulls in `jihad_fc_stub`.

**Build command** (R5.12 Gap #5 closure J-R5.12.GAP5.CLI-AUTOBUILD 2026-06-06):

```sh
cmake -S embedded -B embedded/build-fc-stub -DCMAKE_BUILD_TYPE=Release
cmake --build embedded/build-fc-stub --target fc_stub_cli
# → embedded/build-fc-stub/fc_stub/fc_stub_cli
```

Pre-Gap-5 the `python-tests` CI job did NOT build this binary (only the separate `cpp-embedded` job did, and its artefacts don't cross jobs), so the 8 ↔ ground-verifier round-trip tests in `py_glue/tests/test_fc_stub_round_trip.py` had been silently skipping since R5.12 founded. Post-fix:

1. **CI**: the python-test workflow runs the build command above before invoking pytest, so all 9 tests (4 CLI smoke + 4 round-trip + 1 contract freshness) execute every PR.
2. **Local dev**: `test_fc_stub_round_trip.py::_find_cli()` checks the canonical paths first; if the binary is missing, attempts an inline `cmake --build` (reusing any existing build dir for ~1-second incremental rebuild, else a ~30-second fresh configure+build). If the build itself fails, `pytest.fail()` raises with the cmake stderr tail + the manual command — silent skip is no longer reachable except via the explicit `JIHAD_FC_STUB_SKIP=1` escape hatch (intended only for bare runners without cmake).
3. **Rule #13 fail-loud**: DAL-A wire integrity SHOULD block merge, so the default behaviour is loud fail not silent skip.

**Ack-kind → ground-transition mapping** (round-trip parity tested by `py_glue/tests/test_fc_stub_round_trip.py`):

| FC ack kind | Ground endpoint | Verifier method |
|---|---|---|
| `Ack` | `POST /ack` | `mark_acked` |
| `Nack` | `POST /nack` | `mark_nack` |
| `ExecStart` | `POST /executing` | `mark_executing` |
| `ExecDone` | `POST /completed` | `mark_completed` |
| `ExecFail` | `POST /failed` | `mark_failed` |

Fault-injection latches:

- **NACK latch** (`set_inject_nack(reason)`) — emits a single `Nack` frame, then auto-clears.
- **ExecFail latch** (`set_inject_exec_fail(reason)`) — emits `Ack + ExecStart + ExecFail(reason)`, then auto-clears.

These let the HIL bench reproduce the four failure transitions deterministically without yanking real hardware.

---

## 9. E2E Verification (J-R5.12.11)

`web/e2e/command_verifier.spec.ts` exercises one current operator journey against
a live Vite (`:5173`) + FastAPI (`:8000`) stack. After authentication it proves:

1. the history route and containment disclosure are visible;
2. `flight_execution_v2_contained` is rendered verbatim;
3. the number of displayed history records equals the real
   `GET /api/commands` response;
4. refreshing the surface produces GET requests only; and
5. the removed tracker, load form, selects, textareas, and transition controls
   are absent.

The E2E does not create or advance a command merely to seed a fixture. Doing so
would reintroduce the retired operator-authority path that this containment test
exists to prevent.

---

## 10. RBAC Matrix

Roles are seeded in `py_glue/m13_py/server/auth.py` (`DEFAULT_ROLES`). The dev user `operator:operator` is granted `viewer | engineer | approver | flight_director` so a single login covers every endpoint.

| Endpoint | Roles |
|---|---|
| `POST /api/commands` | `engineer` ∨ `operator` ∨ `flight_director` |
| `GET /api/commands` & `/{id}` | any authenticated `current_user` |
| Every `POST .../{forward}` | `operator` ∨ `flight_director` |
| Every `POST .../{failure}` | `operator` ∨ `flight_director` |

> **Discipline note**: the `engineer` role is intentionally **not** allowed to flip transitions. An engineer can queue a command for review but cannot uplink, ack, or close it — the operator/flight-director gate is the human-in-the-loop boundary for DAL-A.

---

## 11. Standards Provenance

| Standard | Section | What it gives us |
|---|---|---|
| **ECSS-E-ST-70-41C** (PUS-1 Telecommand Verification Service) | service model | Timed positive/negative telecommand-verification semantics; it does not prescribe this project's stage names or numeric defaults |
| **NASA cFS CMD** application | `cmd/fsw/src/cmd_api.h` | The "FC ack frame" pattern (5 kinds: Ack, Nack, ExecStart, ExecDone, ExecFail) |
| **DO-178C** | §6.4.4 Robustness Test Cases | Failure-transition matrix (every non-terminal stage admits every failure stage) |
| **MIL-STD-882E** | §4.4.3 Safety Order of Precedence | "Software mitigation" rejected — every transition leaves a signed audit row a Flight Authority can verify offline |
| **SAE ARP4754A** | §5.4 System Validation | Independent reviewer (J-R5.12.13) audits state-machine completeness (5 × 4 transition matrix) |
| **Yamcs** (open-source ground software) | command verification | Production precedent for automatically evaluating configured verifier windows; its windows are mission-command configuration, not these hard-coded project values |

---

## 12. Open Work

| Session | Status | Blocker |
|---|---|---|
| J-R5.12.13 — Independent reviewer audit | ⏳ open | DAL-A board-pick gate (Rule #2). Reviewer must sign off on the C++ state machine alongside the real FC firmware, not the host stub. |
| Automatic timeout enforcement | ✅ closed 2026-07-31 | Server-owned 100 ms watchdog plus transition/read/WS recovery checks consume `is_timeout_due`; production lifecycle wiring, atomic audit-before-publish, deterministic stage ordering, fail-loud worker health, and durable cross-restart deadlines are covered by 12 integration tests. |
| Cache-rebuild from audit chain on restart | ✅ closed | **J-R7.RULE66.COMMAND-VERIFIER.CACHE-REBUILD (2026-06-06)**. `_ensure_records_hydrated()` (lazy, idempotent) walks the chain on first endpoint access and replays every R5.12 transition against a fresh `CommandVerifier`. Payload + timeouts restored from JSON-encoded `notes` on the Loaded row; legacy pre-rebuild rows fall back to defaults + WARN. 24 dedicated tests in `py_glue/tests/test_command_verifier_cache_rebuild.py` cover empty chain, all 5 forward stages, all 4 failure stages, mixed states, payload+timeouts fidelity, post-restart behaviour (terminal rejects, non-terminal accepts), idempotency, seq_id allocator resumption, legacy fallback, corrupt-chain fail-loud, encoder round-trip. |
| WebSocket protocol (`WS /api/commands/ws`) | ✅ backend retained; UI consumer removed | The server broadcaster and REST/WS `CommandSnapshot` parity remain covered by `py_glue/tests/test_command_verifier_ws_broadcast.py`. The Phase 0B historical UI deliberately consumes GET only and does not reconnect the removed interactive browser tracker. |

---

## 13. Cross-References

- **State machine source of truth**: `core_cpp/include/jihad/command/command_verifier.hpp` (`CommandStage`, `CommandTimeouts`, `CommandVerifier::mark_*`).
- **Python binding**: `m13_py.command` (built from `py_glue/bindings/`).
- **REST surface**: `py_glue/m13_py/server/command_verifier.py`.
- **Read-only UI**: `web/src/views/GcsCommandView.vue` + `web/src/api/commands.ts`.
- **FC stub**: `embedded/fc_stub/include/jihad/fc_stub/command_ack_emitter.hpp` + `embedded/fc_stub/command_ack_emitter.cpp` + `embedded/fc_stub/cli/fc_stub_cli.cpp`.
- **Audit chain**: `py_glue/m13_py/server/audit.py` (`AuditEntry`, `append_internal`).
- **Tests**:
  - C++ — `core_cpp/tests/test_command_verifier.cpp` (20 native state-machine unit tests)
  - Server contract — `py_glue/tests/test_command_verifier_endpoint.py` (TestClient endpoint scenarios)
  - Automatic timeout enforcement — `py_glue/tests/test_command_verifier_timeouts.py` (12 scenarios: strict boundary, all three timed stages, periodic no-read expiry, production lifecycle wiring, read fallback, fail-loud worker health, restart/reboot deadline continuity, audit rollback, late-ACK rejection, and ACK/timeout race)
  - Cache-rebuild (Rule #66, J-R7.RULE66.COMMAND-VERIFIER.CACHE-REBUILD) — `py_glue/tests/test_command_verifier_cache_rebuild.py` (24 scenarios: empty chain + 5 forward × 4 failure + mixed states + payload/timeouts fidelity + post-restart behaviour + idempotency + seq-id resumption + legacy fallback + corrupt-chain fail-loud + encoder round-trip)
  - WebSocket broadcast parity (Rule #14 + #53, J-R5.12.GAP6.WS-PUSH) — `py_glue/tests/test_command_verifier_ws_broadcast.py` (10 scenarios: auth-reject 4401 × 2 + initial joined frame × 2 + push on load + full forward walk + failure transition + cross-protocol shape parity + multi-client fanout + unsubscribe-on-disconnect)
  - Read-only frontend API — `web/src/api/__tests__/commands.spec.ts` (stage predicates plus GET-only list/read contract)
  - Historical UI containment — `web/src/views/__tests__/GcsCommandView.spec.ts` (history rendering, no authoring/transition controls, and stale-browser-state rejection)
  - FC stub — `embedded/fc_stub/tests/test_command_ack_emitter.cpp` + `py_glue/tests/test_fc_stub_round_trip.py`
  - UI E2E — `web/e2e/command_verifier.spec.ts` (one GET-only history/containment scenario × chromium)
- **SRs**: SR-CMD-001..007 (C++ + REST + audit), SR-CMD-008 (FC stub), SR-CMD-E2E-001 (UI E2E).
- **Plan rows**: `PENDING_PLAN.md §R5.12 J-R5.12.1..14`.
