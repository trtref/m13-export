# ADR R7-004 — Stage 5 Lock-in Workflow

## Status

SUPERSEDED (2026-08-05) by R7-005. Stage-2 lock/sign remains design evidence
only; it is not flight release, upload, or operational-mission authority.

## Context

The JIHAD wizard walks the operator through Stages 0–8: rocket
spec, mission profile, environment, **GNC backend selection**,
constraints, verify/validate, ground checklist, and burn. Between
Stage 3 (backend selection) and Stage 8 (burn), there is **no
freeze point**. Today:

- Operator picks LQR in Stage 3.
- Operator returns to Stage 1 and edits the rocket's `mass_dry_kg`.
- Operator advances to Stage 8 and clicks "Build & Burn".
- The build picks up the *current* draft — a rocket whose mass no
  longer matches the LQR gains tuned against the original mass.

The mismatch is silent. No diff, no warning, no audit row.

This is Fissure C in `FLIGHT_PLATFORM_GAP_ANALYSIS.md` and is the
root cause of two compliance failures:

1. **Rule #3 violation** (backend = single source of truth): the
   "mission" exists only as scattered Pinia store state. There is
   no canonical `MissionFile` artifact a reviewer can sign.
2. **DO-178C audit gap**: the certification dossier (`R3.10`,
   `R3.12`) cannot trace `firmware_v1.bin` back to a specific,
   immutable set of operator choices.

We need an explicit, signed **Lock** step.

## Options Considered

| ID | Option | Pros | Cons |
|---|---|---|---|
| A | No lock; build always uses live draft | what we have today | Fissure C; silent inconsistency; no audit trail |
| B | Auto-lock when operator first opens Stage 6 (Verify) | invisible to operator | silent; breaks "operator authorises every consequential mutation" (Rule #3); no rollback target |
| **C** | Explicit Stage 5 = LOCK button; produces signed `MissionFile`; subsequent edits create a new draft | operator-explicit; Ed25519 signed; rollback to any prior lock; clean audit chain | one extra wizard stage; operator must press the button |
| D | Per-stage micro-locks (every stage has its own lock) | granular | too many locks; UX nightmare; no clear "this is the mission" artifact |
| E | Git-style commit (operator types a message; locks the snapshot) | extremely rich history | requires Git mental model from operators; overkill |

## Decision

**(C) — Stage 5 is an explicit Lock-in step that emits a signed
`MissionFile` artifact and writes an audit row before any state
mutation.**

### UI

`web/src/views/stage5lock/Page51Lock.vue` — a single large
"LOCK MISSION" button. The button is:

- **disabled** when any prior stage has validation errors (the
  validator runs server-side, per Rule #3)
- **disabled** when the rocket has not been selected
- **enabled** once all prerequisites pass; a click triggers
  `POST /api/simulationScenarios/{id}/lock`

### Backend

`POST /api/simulationScenarios/{id}/lock` — implements the audit-before-mutate
ordering from `AGENTS.md` Rule #3:

```python
def lock_mission(mission_id: str, actor: str) -> MissionFile:
    draft = mission_store.get_draft(mission_id)
    if draft is None:
        raise HTTPException(404)

    # Compute the canonical payload first — needed for both audit
    # and signing — but DO NOT mutate state yet.
    canonical = build_canonical_mission_file(draft)
    canonical_sha256 = sha256(canonical)

    # 1. AUDIT (intent + outcome captured even on subsequent crash)
    audit_row = audit.append_internal(
        actor=actor,
        stageId="mission",
        pageNumber="5.1",
        action="approve",
        summary=f"R7.0 mission lock — {mission_id}",
        artifactHash=canonical_sha256,
    )

    # 2. SIGN
    signature = ed25519_sign(canonical)

    # 3. PERSIST (only after audit + sign succeed)
    locked = MissionFile(
        mission_id=mission_id,
        locked_at=utc_now_iso(),
        canonical_sha256=canonical_sha256,
        signature_b64=signature,
        audit_row_id=audit_row.id,
        # … full mission payload …
    )
    mission_store.persist_locked(mission_id, locked)
    return locked
```

### Re-edit semantics

Once a `MissionFile` is persisted:

- The wizard goes **read-only** for that mission_id.
- An "Edit a copy" button forks a new mission_id with the locked
  state as the starting draft.
- The original locked file is **immutable** (Ed25519 signed,
  audit-row-pinned, persisted on disk).

### Subsequent Stage 8 enforcement

`POST /api/hw/build` (Fissure D + F closure) **requires** a non-empty
`mission_id` whose `locked_at` is not null. Otherwise 412
Precondition Failed.

## Rationale

- **Operator-explicit** — Rule #3 says state mutations need the
  operator's intent captured in an audit row. A button click is
  the most operator-explicit gesture available.
- **Ed25519 signed payload** — the `MissionFile` is what the RSO
  ultimately archives (via the Mission Bundle, R7-001). Signature
  is non-negotiable for DO-178C audit trace.
- **Audit-before-mutate** — if signing fails or the disk write
  crashes, the audit row already records *what was attempted*.
  No orphan mutations; no orphan certs.
- **Rollback target** — every lock produces a numbered, immutable
  file. The post-flight investigator can replay any historical
  mission verbatim without git archeology.
- **One extra UI step** — UX cost is small (one click). UX benefit
  is large (no surprise inconsistencies; clear "mission ready"
  state visible across the wizard sidebar).

## Consequences

**Positive**:

- Closes Fissure C cleanly.
- Provides the `mission/mission_file.yaml` payload for R7-001
  (Mission Bundle).
- Unblocks Fissure D closure (de-mock burn refuses to build a
  mission that isn't locked → naturally fails-loud, never
  fails-silent).
- The audit chain at `data/audit/jihad_audit.jsonl` becomes a
  legible mission diary.
- DO-178C tracing has a clean root: every burn-cert points at
  exactly one `MissionFile.canonical_sha256`.

**Negative**:

- Operators must learn to press LOCK before BURN. Mitigation:
  Stage 8's "Build" button is disabled with a clear tooltip
  ("Mission must be locked first — go back to Stage 5.1") when
  the prerequisite is missing.
- Forking ("Edit a copy") creates a proliferation of
  near-identical mission_ids over time. Mitigation: post-R7
  cleanup tool prunes drafts > 30 days old that were never
  promoted to a locked file.
- The wizard sidebar gains a sixth state per stage
  (locked-and-pinned ✓, locked-by-other ⚠, draft ●, error ✗,
  awaiting prereq ◌, complete ⬤). The sidebar component must
  render the badge consistently.

## Implementation

| Artifact | Location | Owning session |
|---|---|---|
| `Page51Lock.vue` (the button + status panel) | `web/src/views/stage5lock/Page51Lock.vue` | **J-R7.1.2** |
| `MissionFile` Pydantic schema | `py_glue/m13_py/server/schemas.py` (extend) | J-R7.1.2 |
| `POST /api/simulationScenarios/{id}/lock` endpoint | `py_glue/m13_py/server/missions.py` | J-R7.1.2 |
| Audit row class + on-disk format | reuses existing `audit.append_internal` | already in place |
| Ed25519 signature path | reuses existing `audit.sign_bytes` | already in place |
| Subsequent build precondition (412) | `py_glue/m13_py/server/hw_build.py` | J-R7.1.3 (paired with Fissure D + F) |
| End-to-end test: "lock → build → burn → cert" | Playwright `web/e2e/lock_to_burn.spec.ts` | J-R7.1.5 |

## Cross-references

- **Fissures closed**: **C** (Stage 5 Lock missing). Provides the
  signed `MissionFile` payload that R7-001 (Mission Bundle) and the
  burn endpoint require.
- **Related ADRs**: R7-001 (bundle carries `mission/mission_file.yaml`
  produced here), R7-003 (per-mission build keys off `mission_id`
  produced here).
- **Discipline rules**: `AGENTS.md` §1 Rule #3 (audit-before-mutate),
  Rule #1 (no UI feature without backend).
- **SRs**: SR-MISSION-LOCK-001 (lock endpoint contract),
  SR-MISSION-LOCK-002 (audit + sign order), SR-MISSION-LOCK-003
  (immutability post-lock).
- **Plan rows**: `PENDING_PLAN.md` §P1b (J-R7.1.2).

## Signature

| Role | Name | Ed25519 fingerprint | Date | Audit row ID |
|---|---|---|---|---|
| **GNC technical lead** | _pending_ | _pending_ | — | — |
| **DAL-B reviewer** | _pending_ | _pending_ | — | — |
