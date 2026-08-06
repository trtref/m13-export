// SPDX-License-Identifier: Apache-2.0
//
// J-R7.8.4 — ApprovalGate fail-loud contracts (BUG-04 regression).
//
// The 2026-05-20 audit caught the ApprovalGate component committing
// the local dependency-store entry — and showing "Signed ✓" — even
// when the strong-auth approval API returned a 4xx or the network
// dropped. That breached:
//
//   * Rule #3  — DAL ≥ B requires synchronous backend confirmation.
//   * Rule #13 — fail-loud, no silent fallback. Every `try/except` (or
//                `try/catch`) on a DAL ≥ B path must terminate with
//                `raise` / propagation OR an audit row + visible error.
//
// Every stage this component fronts (vehicle, mission, gnc, simulate,
// verify, hardware, validate, burn) is DAL ≥ B; none of them tolerate
// optimistic local commit. These contracts pin the post-fix shape of
// `onSign()` so the regression cannot reappear without a deliberate
// edit + reviewer override.
//
// @req SR-GOV-APPROVAL-FAILLOUD-001
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

const __dirname = dirname(fileURLToPath(import.meta.url))
const SRC = readFileSync(
  resolve(__dirname, '..', 'ApprovalGate.vue'),
  'utf-8',
)

describe('ApprovalGate fail-loud contracts (J-R7.8.4)', () => {
  // ─────────────────────────────────────────────────────────────────
  // 1. The legacy direct-audit fallback is gone.
  //
  // Pre-fix: when the strong-auth challenge call threw, the gate fell
  // through to `auditApi.append(...).catch(() => {})` — a best-effort
  // single-shot audit append that committed locally regardless of
  // outcome. The approvals service writes the audit row server-side
  // on success; the legacy fallback was the silent-degradation hatch.
  // ─────────────────────────────────────────────────────────────────

  it('does not import @/api/audit', () => {
    expect(SRC).not.toMatch(/from\s+['"]@\/api\/audit['"]/)
    expect(SRC).not.toMatch(/import\s+\*\s+as\s+auditApi/)
  })

  it('contains no auditApi.append call', () => {
    expect(SRC).not.toContain('auditApi.append')
    expect(SRC).not.toContain('auditApi.append(')
  })

  // ─────────────────────────────────────────────────────────────────
  // 2. The silent inner catch on the approvals call is gone.
  //
  // Pre-fix shape:
  //   try { ...approvalsApi.requestChallenge / submit... }
  //   catch { /* fall through */ }
  //
  // That swallowed every backend rejection. The fix removes the
  // wrapper entirely — failures throw into the outer catch which
  // surfaces `errorMessage` and leaves the dependency store
  // untouched.
  // ─────────────────────────────────────────────────────────────────

  it('contains no "fall through" / "offline tolerated" silent catches', () => {
    expect(SRC).not.toMatch(/fall through to the legacy/i)
    expect(SRC).not.toMatch(/offline tolerated/i)
    expect(SRC).not.toMatch(/Backend down or refused/i)
  })

  it('does not flag `usedStrongAuth` (legacy fallback bookkeeping)', () => {
    // The pre-fix logic carried a `usedStrongAuth` boolean to gate
    // the audit-append fallback. Its presence implies the silent
    // fallback path is back.
    expect(SRC).not.toContain('usedStrongAuth')
  })

  it('does not gate the local commit on `!usedStrongAuth`', () => {
    // The buggy line read:
    //   const shouldCommitLocal = !usedStrongAuth || !pendingPartner
    // Any reappearance of `!usedStrongAuth` means the local commit is
    // happening even when the backend never confirmed.
    expect(SRC).not.toMatch(/shouldCommitLocal\s*=\s*!usedStrongAuth/)
    expect(SRC).not.toMatch(/!usedStrongAuth/)
  })

  // ─────────────────────────────────────────────────────────────────
  // 3. The await on the approvals service is on the *outer* try/catch.
  //
  // After the fix, `approvalsApi.requestChallenge` and `submitApproval`
  // are awaited inline so an exception bubbles into
  // the outer catch. The `deps.commitArtifact` + `deps.signArtifact`
  // calls live below the await — only reachable on the success path.
  // ─────────────────────────────────────────────────────────────────

  it('awaits requestChallenge without an inner try/catch', () => {
    // Look for any inner try directly preceding requestChallenge.
    // The fix puts requestChallenge in the outer try only.
    const challengeIdx = SRC.indexOf('approvalsApi.requestChallenge(')
    expect(challengeIdx).toBeGreaterThan(0)
    // No `} catch {` between requestChallenge and the dependency
    // store mutation — the call is on the same try as the commit.
    const after = SRC.slice(challengeIdx)
    const commitIdx = after.indexOf('deps.commitArtifact(')
    expect(commitIdx).toBeGreaterThan(0)
    const between = after.slice(0, commitIdx)
    // Allow the pendingPartner early `return` but no catch swallow.
    expect(between).not.toMatch(/}\s*catch\s*\{[^}]*\}/)
  })

  it('keeps deps.commitArtifact AFTER the approvals submit await', () => {
    const submitIdx = SRC.indexOf('approvalsApi.submitApproval(')
    // ApprovalGate also has an earlier, mutually exclusive
    // serverOwnsApproval branch. Pin the commit belonging to the generic
    // strong-auth branch instead of the first commit in the whole file.
    const commitIdx = SRC.indexOf('deps.commitArtifact(', submitIdx)
    expect(submitIdx).toBeGreaterThan(0)
    expect(commitIdx).toBeGreaterThan(submitIdx)
  })

  it('fails contained stages before the first approval mutation', () => {
    const guardIdx = SRC.indexOf('if (containedStage.value)')
    const challengeIdx = SRC.indexOf('approvalsApi.requestChallenge(')
    const submitIdx = SRC.indexOf('approvalsApi.submitApproval(')

    expect(guardIdx).toBeGreaterThan(0)
    expect(SRC.slice(guardIdx, challengeIdx)).toContain(
      'flight_execution_v2_contained',
    )
    expect(guardIdx).toBeLessThan(challengeIdx)
    expect(guardIdx).toBeLessThan(submitIdx)
    expect(SRC).not.toContain('approvalsApi.submitBurn(')
  })

  // ─────────────────────────────────────────────────────────────────
  // 4. The outer catch is fail-loud (Rule #13).
  //
  // It must populate `errorMessage.value` with the backend `detail`
  // (or the JS error), and must NOT touch `deps.commitArtifact` or
  // `router.push` from inside the catch.
  // ─────────────────────────────────────────────────────────────────

  it('populates errorMessage.value inside the outer catch', () => {
    // The catch block surfaces the failure to the operator.
    const catchIdx = SRC.lastIndexOf('} catch (err)')
    expect(catchIdx).toBeGreaterThan(0)
    const finallyIdx = SRC.indexOf('} finally {', catchIdx)
    expect(finallyIdx).toBeGreaterThan(catchIdx)
    const catchBlock = SRC.slice(catchIdx, finallyIdx)

    expect(catchBlock).toContain('errorMessage.value')
    // J-I18N.COMPONENTS — the operator-facing diagnostics moved to the
    // i18n catalogue (`approvalGate.signRejected` / `.signFailed`). The
    // Rule #13 fail-loud contract is unchanged: the catch still assigns
    // a loud, specific diagnostic to `errorMessage.value` — we now pin
    // the t() key references instead of the (now-localised) literals.
    expect(catchBlock).toMatch(
      /approvalGate\.signRejected|approvalGate\.signFailed/,
    )
    // No silent commit / advance from inside the catch.
    expect(catchBlock).not.toContain('deps.commitArtifact')
    expect(catchBlock).not.toContain('deps.signArtifact')
    expect(catchBlock).not.toContain('router.push')
    expect(catchBlock).not.toContain("emit('signed'")
  })

  it('contains no retired burn-partner lifecycle', () => {
    expect(SRC).not.toContain('pendingPartner')
    expect(SRC).not.toContain('pendingCommitGroup')
    expect(SRC).not.toContain('BurnApprovalCountdown')
  })

  // ─────────────────────────────────────────────────────────────────
  // 6. The doctrine comment is in place so future authors know why.
  // ─────────────────────────────────────────────────────────────────

  it('documents Rule #3 / Rule #13 in the onSign doctrine comment', () => {
    expect(SRC).toMatch(/Rule\s*#3/)
    expect(SRC).toMatch(/Rule\s*#13/)
    expect(SRC).toMatch(/fail[-\s]loud/i)
  })
})
