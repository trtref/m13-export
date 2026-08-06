# JIHAD — Identity and Flight Authority Charter

> **Status**: v1 active application policy (2026-07-31).
> **Scope**: application roles, approval authority, burn/launch authority, and
> the evidence recorded by the current server.
> **External authority**: range, airspace, safety, legal, and independent
> certification requirements remain additive and cannot be overridden by an
> application role.

## 1. Authoritative role model

The application has three decision roles:

| Role | Application authority |
|---|---|
| `operator` | Superuser. May manage users and roles and may execute every application action, including actions normally assigned to `approver` or `flight_director`. |
| `approver` | Reviews and approves authored content, configuration, verification evidence, and changes. |
| `flight_director` | Grants burn/launch authority and participates in the two-person burn gate. |

`operator` is an explicit role, not a display label. At authorization time it
satisfies every application role check. Tokens do not grant authority from
their embedded role list: the server reloads current roles from the identity
store on every request.

### 1.1 Superuser does not mean two people

An operator can perform either side of any role-based action, but one
authenticated identity counts as one person. Where a safety gate requires two
distinct people, the same operator cannot sign twice. A second, different
identity holding either `operator` or `flight_director` must provide the second
burn signature.

### 1.2 External constraints are not application roles

Range Safety Officer approval, permits, airspace clearance, hardware custody,
and independent DAL review are external evidence/constraints. An operator can
administer their records but cannot manufacture, self-issue, or waive them.
Missing external evidence keeps the applicable physical-flight gate closed.

## 2. Decision matrix

| Decision | Minimum application authority | Additional invariant |
|---|---|---|
| Manage accounts, passwords, roles, and revoke sessions | `operator` | The last operator cannot be demoted. |
| Create, edit, run, build, configure, and administer | Role named by the endpoint, or `operator` | Content and safety validators still apply. |
| Approve content or a configuration change | `approver` or `operator` | Signed intent must match the exact reviewed content. |
| First burn/launch authorization | `flight_director` or `operator` | Opens a 60-second commit group. |
| Final burn/launch authorization | A *different* `flight_director` or `operator` | Must reference the same authoritative artifact and close the same group. |
| Issue the final flight certificate | `flight_director` or `operator` | Requires the most recently completed two-person burn commit group. |

An application role never bypasses content completeness, artifact provenance,
physical-evidence, independent-review, or range-authority gates.

## 3. Identity security contract

Runtime identity is fail-closed:

- There is no production default HMAC secret, account, or password.
- Passwords use salted PBKDF2-HMAC-SHA256; raw SHA-256 password storage is not
  accepted.
- Self-registration is disabled. Only an authenticated operator creates users
  and assigns roles.
- Sessions have bounded lifetimes, unique IDs, and durable revocation state.
- Logout revokes the current session; password or role changes revoke all of
  the affected user's sessions immediately.
- A token is bound to the user's current password hash and current roles.
  Editing either invalidates already-issued tokens.
- `operator` resolves to the complete current role set and remains an explicit
  superuser role.

The repository's `operator:operator` fixture exists only when tests explicitly
set `JIHAD_AUTH_MODE=test`. Production and development modes cannot activate
that fixture or plaintext `JIHAD_USERS` credentials.

## 4. Approval signature contract

The current approval mechanism is server-attested, session-authenticated
Ed25519 intent signing:

1. An authenticated user requests a one-time challenge.
2. The request includes the actor, stage, page, artifact SHA-256, summary,
   reviewed context, acknowledgement state, draft identity, and expected
   version.
3. The server hashes that canonical intent and signs a payload containing the
   intent digest, actor, stage, random challenge, and expiry with the audit
   Ed25519 key.
4. Submission must return that exact assertion. The server verifies the
   Ed25519 signature and recomputes the intent digest from the submitted
   content before consuming the challenge.
5. A changed field, different actor, expired challenge, malformed signature,
   or replay is rejected before approval is recorded.
6. The durable audit row records the intent digest and assertion SHA-256 and is
   itself part of the signed audit chain.

This proves that the authoritative server accepted a particular approval
intent from a particular authenticated, non-revoked session. It is not a claim
that the current password-based identity is a personal HSM/FIDO2
non-repudiation credential. If regulatory scope requires personal hardware-key
non-repudiation, WebAuthn/HSM enrollment is an additional gate, not something
this charter pretends is already present.

## 5. Burn/launch two-person gate

The burn endpoint enforces the following server-side state machine:

```text
no group
  -> signer A (`flight_director` or `operator`) opens group, pending 1/2
  -> signer A again: reject
  -> distinct signer B within 60 s: commit 2/2
  -> timeout before B: roll back and audit rejection
```

Both approvals use separate one-time signed intents. The final certificate can
only reference the completed commit group. The UI is a projection of this
server state and cannot locally manufacture a committed result.

## 6. Audit and durability invariants

Security-relevant decisions are write-through durable evidence. Each audit row
binds at least the server timestamp, actor, stage, page, action, summary,
artifact hash, previous row hash, entry hash, and—when the signing key is
available—its Ed25519 signature.

Approval cannot silently degrade to an unsigned local UI state. If the identity
secret, approval/audit signing key, authority record, or durable store is
unavailable or corrupt, the operation fails visibly.

The local launcher generates unique owner-readable files under `.run/` for the
auth secret, operator bootstrap password, and audit signing key. Deployed
systems must supply equivalent secrets through their managed secret store and
must not copy local development credentials.

## 7. Independent and physical authority

These remain separate from the three application roles:

- A DAL-independent reviewer must be a genuinely independent person where the
  assurance plan requires independence. Operator access cannot satisfy both
  author and reviewer identities.
- Physical/HIL/range evidence must originate from the declared real campaign
  and signed artifacts. Application authority cannot convert simulation or
  synthetic data into physical proof.
- The external range safety authority retains its legal/operational veto. No
  software role overrides a range stop, permit restriction, or emergency
  action.

## 8. Implementation references

- `py_glue/m13_py/server/auth.py` — password hashing, durable users/sessions,
  live-role authorization, operator administration, logout, and revocation.
- `py_glue/m13_py/server/approvals.py` — signed approval intents, content
  binding, replay prevention, two-person burn gate, and certificate issuance.
- `py_glue/m13_py/server/audit.py` — durable hash chain and Ed25519 signing.
- `tools/app/jihad.sh` — unique local secret/bootstrap generation.

This document describes the implemented application policy. Claims about
external personnel, permits, independent reviewers, hardware validation, or
range readiness must be supported by their own durable evidence before they
are treated as closed.
