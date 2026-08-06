# JIHAD — DAL-A Independent Reviewer Queue

> **Document ID**: `docs/security/REVIEWER_QUEUE.md`
> **Owner**: JIHAD program lead
> **Audience**: DAL-A independent reviewer (DO-178C consultant), program lead, EE/safety auditor
> **Purpose**: a single ledger of every artefact that requires an *independent* DAL-A sign-off before it is allowed onto a flight target. New rows are appended at the bottom; the reviewer drops a PGP-signed ack into `data/audit/reviewer_acks/<reviewer-id>_<artefact-id>.asc` and the row's `Status` column flips from `🟡 queued` to `✅ acked`.

This file is the JIHAD-side counterpart of
`docs/system/cert/DO178C_DAL_B_audit_package/reviewer_checklist.md`,
narrowed to **DAL-A only** items that come up before a full cert pack
is produced.

---

## How an artefact gets onto this queue

1. The author closes the implementation session (gtest + parity test
   green, SR rows added to `docs/system/SRS.yaml`, PROVENANCE entry
   written).
2. The author appends a row in §"Active queue" below with a stable
   `Artefact id`, links to source/tests/SRs, the per-row reviewer
   checklist, and the SHA-256(16) of the head files at submission
   time. The row enters the queue with `Status: 🟡 queued`.
3. The reviewer reads the row, walks the per-row checklist, exercises
   the tests on a fresh checkout, and commits an ack file at
   `data/audit/reviewer_acks/<reviewer-id>_<artefact-id>.asc`. The
   author then flips the row's `Status` to `✅ acked` in the same PR
   that introduces the ack file.
4. The artefact is *not* allowed onto a flight target until that flip
   has happened. Software-only / sim-only use is fine before sign-off.

> Every artefact MUST stay on this queue until either acked or
> formally `🚫 withdrawn` (with a documented reason in the row).
> Silent removal is a roadmap-honesty violation per JIHAD User Rule #4
> (full-stack honesty).

---

## Active queue

| # | Artefact id | Phase | Owner | Status | SRs | Files (sha256/16) |
|---|---|---|---|---|---|---|
| 1 | `SEC-AUTHORITY-BOUNDARY-20260731` | Identity / approval authority | program lead | 🟡 queued | `SR-SEC-004`; Rules #50/#66 | `auth.py a83a17e300793404`; `approvals.py c3331bd8f351bc88`; `audit.py db31302159c7fec2` |
| 2 | `CERT-STRICT-PHYSICS-20260731` | Simulation / certification | program lead | 🟡 queued | Rules #18/#32/#50/#87 | `app.py 015f963957abbd5a`; `schemas.py ccff8ec19f67b8c1`; `cert_pack.py e392e98452d1314d` |
| 3 | `PYRO-TWO-PERSON-AUTHORITY-20260731` | Burn / launch authority | program lead | 🟡 queued | `SR-PYR-MCDC-001`; Rules #50/#87 | `burn.py cb7f42e6edf228bf`; `pyro_arming.cpp 7d980ee4a805def3` |

### `SEC-AUTHORITY-BOUNDARY-20260731` reviewer checklist

- [ ] Confirm `operator` is a superuser by explicit policy while a single
  identity still cannot satisfy a two-person signature gate twice.
- [ ] Exercise registration, role change, password change, logout, and
  immediate session revocation from a fresh checkout.
- [ ] Verify production/development startup fails when the HMAC secret,
  durable operator identity, audit key, or audit-chain integrity is missing.
- [ ] Verify the submitted sha256/16 values before signing the ack.

### `CERT-STRICT-PHYSICS-20260731` reviewer checklist

- [ ] Confirm the canonical wizard run requests strict physics and the server
  echoes the authoritative bit into the approval snapshot.
- [ ] Confirm direct API approval rejects absent/false strict evidence.
- [ ] Confirm a signed cert pack requires a mission id and a valid complete
  authority chain, and that audit-write failure rolls the bundle back.
- [ ] Verify the submitted sha256/16 values before signing the ack.

### `PYRO-TWO-PERSON-AUTHORITY-20260731` reviewer checklist

- [ ] Re-run the 42 controller and 69 arming tests plus the 100% line/branch
  pyro coverage gate from a fresh checkout.
- [ ] Confirm two distinct human identities are required even when each has
  the `operator` superuser role.
- [ ] Inspect all bypass paths and confirm any accepted bypass is explicit,
  audited, and prohibited by the production profile.
- [ ] Verify the submitted sha256/16 values before signing the ack.

No row above is an independent approval. Each remains a flight blocker until
the required external reviewer commits the corresponding PGP-signed ack and
the status changes to `✅ acked`.
