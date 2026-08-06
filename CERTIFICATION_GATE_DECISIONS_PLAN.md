# Certification Gate Decisions — Sim-Only Burn Block + Two-Person Enforcement

**Scope:** Two findings that are NOT disclosure gaps but **behaviour / enforcement
changes** to the certification → burn path. Each changes what the system *allows*,
so each needs an explicit product decision before implementation. This document
lays out the verified current state, the options with trade-offs, and a
recommendation per item — it is a **decision brief**, not a green-light to ship.

| # | Decision | Current state (verified) | Risk if unchanged |
|---|----------|--------------------------|-------------------|
| 3 | Should `sim-only` tuned params **block / hard-warn** a burn? | inventory tracked + shown (4/30 wired); **nothing gates burn** | operator tunes PID, sees green KPIs, burns — board flies defaults |
| 5 | Should the **two-person rule** be backend-enforced? | enforced **client-side only**; secondary sig is **UI-only placeholder** | a non-UI caller (curl) can certify with one person |

> **ملخص.** بندان يغيّران سلوك الاعتماد/الحرق، لا مجرّد إفصاح: (٣) هل نجعل
> الپارامترات sim-only مانعاً (أو تحذيراً صلباً) قبل الحرق؟ (٥) هل نفرض قاعدة
> الشخصين في الباكند بدل الواجهة فقط (التوقيع الثانوي UI-only اليوم)؟ لكلٍّ خيارات
> ومفاضلات وتوصية — القرار لك قبل التنفيذ.

---

## 3. Sim-only parameters vs the burn gate

### 3.1 Current state (verified)
- Source of truth: `docs/system/BOARD_PAYLOAD_INVENTORY.yaml`, exposed read-only
  at `board_payload_inventory.py:85` (`/` full + `/summary` counts). Taxonomy:
  `flies-today` | `sim-only` | `unwired-pending` (Rule #96).
- `WizardScopeFooter.vue` groups the current page's inputs by delivery scope,
  while `Page85PayloadStatus.vue` shows the cross-category status before sign-off.
  Together they disclose that tuned simulation values may not reach the board.
- `Page85PayloadStatus.vue` renders the 7-category grid — today **4 of 30 wired
  (13%)**; the remaining 87% is `sim-only` or `pending wire`; the binary uses
  defaults (`:11, :23-24, :156-161`).
- **Nothing in the burn path consults this.** `burn.py` gates on the verify-chain
  + bench daemon + file-type (`:928, :1801, :2254`), **not** on payload wiring.
  So a design whose flight-critical tuning is all `sim-only` can be signed +
  burned with a fully green wizard.

### 3.2 The decision
Should a burn (or the FLIGHT bake specifically) be **blocked**, **soft-gated
(ack required)**, or **left informational** when the operator has tuned
parameters that are `sim-only` / `unwired-pending`?

| Option | Behaviour | Pros | Cons |
|--------|-----------|------|------|
| **A. Informational only (today)** | Badges + Page 8.5 status; burn proceeds | zero friction; honest labels exist | the 87% gap is easy to miss at burn time; false sim↔flight equivalence |
| **B. Soft gate (ack) — RECOMMENDED** | Pre-burn summary lists the operator-tuned `sim-only` params that won't fly; burn requires an explicit "I understand the board will use defaults for these N params" acknowledgement | preserves sandbox iteration; makes the gap impossible to miss at the decision point; reversible | one extra click; needs a "tuned ≠ default" diff |
| **C. Hard block** | Burn refused while any *operator-modified* flight-critical param is `sim-only` | strongest safety | blocks legitimate sandbox/bench burns; 87%-unwired today ⇒ would block almost everything until R-wiring lands |

**Recommendation: B (soft gate).** A hard block (C) is premature while only 13%
is wired — it would make the burn path unusable. B closes the real risk (silent
sim↔flight divergence at the burn decision) without breaking the sandbox.

### 3.3 Plan if B is chosen
1. **Detect "tuned sim-only":** diff the operator's draft against the catalog/
   default baseline (the wizard already has baseline diff machinery — Rule #13
   diff badges) and intersect the *modified* params with the inventory's
   `sim-only` + `unwired-pending` sets. Only **operator-modified** sim-only params
   trigger the gate (an untouched sim-only default is not a divergence).
2. **Pre-burn summary panel** (Stage 8 sign/burn): "N parameters you tuned will
   NOT reach the board (it uses defaults): [list with scope + MOCK_DEBT id]."
3. **Acknowledgement gate:** the burn/FLIGHT-bake button requires a checkbox ack;
   record the ack (who + when + the param list hash) in the burn audit row so the
   decision is traceable (mirrors how verify/validate stamp their verdicts).
4. **Backend belt-and-suspenders (optional):** `burn.py` FLIGHT bake re-checks the
   inventory and returns a structured 409 (`reason: sim_only_params_unacked`) if
   the ack is missing — so a non-UI caller can't skip it (Rule #13 fail-loud).

**Files:** `Page83Sign.vue` / `Page85PayloadStatus.vue` / the burn trigger,
`useBurnStore.ts`, the baseline-diff composer, `burn.py` (optional 409),
`messages.ts`. **Tests:** ack required iff a modified sim-only param exists; audit
row carries the ack; backend 409 on missing ack (if Phase 4). **Effort:** ~6–8 h
(frontend gate + diff) / +3 h backend 409.

### 3.4 Note
The real fix is closing the wires (move params `sim-only → flies-today`). The gate
is the *honest interim* so the 87% gap can't silently ride into a flight bake. As
wiring lands, fewer params trip the gate.

---

## 5. Two-person rule — UI enforcement vs backend enforcement

### 5.1 Current state (verified)
- **Primary** signature is backend-backed Ed25519 (`Page83Sign.vue:7`); the
  generic `ApprovalGate.vue:279` was already fixed to NOT swallow a backend
  failure with a local fallback (good — the prior local-only hazard is closed).
- **Secondary** signature is a **UI-only placeholder** for J-14.4
  (`Page83Sign.vue:12-15, :69-72`; there is an operator-facing `placeholderJ144`
  label, so the *disclosure* exists).
- The **two-person rule is enforced client-side** in `useBurnStore.ts::certify`
  (`:277-300`): secondary signer must differ from primary (`:283`), within a 60 s
  window (`:286-290`); `isCertified = certSignature.certifiedAt !== null`
  (`:359`). But because the secondary half is UI-only (no real second key), the
  rule is **not cryptographically enforced** — a caller bypassing the UI (curl on
  the burn endpoint) is not held to a real second signer.

### 5.2 The decision
Should the two-person rule become **backend-enforced** (a real, distinct,
cryptographic secondary signature required server-side before a FLIGHT burn), or
stay **UI-enforced** (labelled placeholder) until J-14.4?

| Option | Behaviour | Pros | Cons |
|--------|-----------|------|------|
| **A. Status quo (UI-only + label)** | client-side rule; placeholder secondary; label present | already shipped; honest label | rule is bypassable off-UI; "two-person" overstates the guarantee |
| **B. Backend two-person enforcement — RECOMMENDED (for FLIGHT)** | server requires two distinct valid Ed25519 signatures (primary + secondary, different signers, within window) before issuing a FLIGHT bake; sim/bench bakes unaffected | the rule becomes a real control, not a UI convention; matches the cert-chain stakes | needs a real secondary signer identity/key path (J-14.4 scope) |
| **C. Relabel only** | drop "two-person" language, call it "primary sign-off + advisory second reviewer" until B lands | cheap; removes overstatement | doesn't add the control; mostly wording |

**Recommendation: B for the FLIGHT path, with C's honest wording as the interim
until B ships.** Primary signing already being real makes B the natural close;
until then, the UI should not imply a guarantee the backend doesn't enforce.

### 5.3 Plan if B is chosen
1. **Secondary signer identity + key (J-14.4):** establish a real second
   Ed25519 identity path (distinct operator/key), parallel to the primary signer
   the backend already supports.
2. **Server-side gate:** the FLIGHT bake endpoint (`burn.py`) requires
   `cert_signature.primary` AND `cert_signature.secondary` to be present, valid,
   **distinct signers**, within the policy window — else structured 409
   (`reason: two_person_rule_unsatisfied`). Sim/bench bakes keep the lighter gate
   (the existing `FLIGHT_RUNNABLE ⊂ RUNNABLE` split, `burn.py:928`).
3. **UI:** replace the placeholder secondary with the real second-signer flow;
   `useBurnStore.certify` keeps the same UX (different signer + window) but now
   the secondary half hits the backend; remove `placeholderJ144`.
4. **Audit:** both signatures recorded in the burn audit chain (already the
   pattern for verify/validate verdicts).

**Files:** `burn.py` (FLIGHT two-sig gate + 409), the secondary-signer backend
path, `useBurnStore.ts`, `Page83Sign.vue`, `messages.ts`. **Tests:** backend
refuses FLIGHT bake without two distinct valid sigs; same-signer rejected;
window enforced server-side; sim bake unaffected. **Effort:** ~10–14 h (real
secondary signer + server gate) — this is genuinely J-14.4 backend scope.

### 5.4 Interim (if B is deferred)
Apply **C** now: change the Stage-8 wording from "two-person rule" /
"secondary signature" to "primary sign-off (enforced) + advisory second reviewer
(UI-only until J-14.4)", so the page does not present a UI convention as a
backend-enforced control. ~1 h, frontend-only, no behaviour change — this is the
honesty-safe subset and could fold into the disclosure batch.

---

## 6. Decision summary (what I need from you)

| # | Question | Recommended | If yes, effort |
|---|----------|-------------|----------------|
| 3 | Gate burn on tuned sim-only params? | **B — soft ack gate** | ~6–8 h (+3 h backend) |
| 5 | Backend-enforce two-person for FLIGHT? | **B — server gate** (interim **C** wording now) | ~10–14 h (J-14.4) / C ~1 h |

- **Lowest-risk immediate subset (no decision needed):** the #5 **interim C
  wording fix** — stop calling the UI-only secondary a backend "two-person rule".
  I can fold this into the disclosure batch if you want.
- **#3 B** and **#5 B** are real behaviour changes to the burn gate + a J-14.4
  backend feature respectively — I will not implement either until you pick the
  option.

---

*Authored 2026-06-17 alongside `VERIFY_VALIDATE_HARDWARE_HONESTY_PLAN.md`. That
file covers the safe disclosure batch (#2/#6/#7/#8); this file covers the two
gate/enforcement decisions (#3/#5) that change behaviour and need your call.*
