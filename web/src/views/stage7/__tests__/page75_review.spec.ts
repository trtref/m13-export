/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * J-R7.A18-P3-FOLLOWUP-ZERO-TEST-STAGES-REMAINING (2026-06-02) — Rule #29
 *
 * Page 7.5 Validate Report — zero-test surface from the A19 matrix.
 * Final hardware test gate — Burn (offline signing) is locked until
 * all 4 hardware probes pass. Mirror of Page 5.5 Verify Report at the
 * hardware-side gate.
 *
 * @req SR-VALIDATE-REPORT-001 Rule #36 + Rule #13
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..', '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

describe('Page 7.5 Validate Report — contract', () => {
  const src = readSrc('src/views/stage7/Page75Review.vue')

  it('Rule #16 — all 4 canonical probes listed', () => {
    // sensor_calibration + actuator_latency + power_budget +
    // telemetry_link = 4 hardware gates. Dropping one would let an
    // untested subsystem pass the validate gate.
    expect(src).toMatch(/id: 'sensor_calibration'/)
    expect(src).toMatch(/id: 'actuator_latency'/)
    expect(src).toMatch(/id: 'power_budget'/)
    expect(src).toMatch(/id: 'telemetry_link'/)
  })

  it('Rule #36 — per-probe status reads from validate.draft.suites[id]', () => {
    expect(src).toMatch(/validate\.draft\.suites\[s\.id\]\.status === 'pass'/)
    expect(src).toMatch(/validate\.draft\.suites\[s\.id\]\.status === 'fail'/)
    expect(src).toMatch(/validate\.draft\.suites\[s\.id\]\.status === 'error'/)
    expect(src).toMatch(/validate\.draft\.suites\[s\.id\]\.status === 'skip'/)
  })

  it('Rule #16 — runAll dispatches to backend validate.runAllProbes()', () => {
    expect(src).toMatch(/async function runAll\(\)[\s\S]{0,80}await validate\.runAllProbes\(\)/)
    expect(src).toMatch(/data-testid="run-all-probes-button"/)
  })

  it('Rule #36 — aggregate status mirrors validate.draft.lastOverallStatus', () => {
    expect(src).toMatch(/validate\.draft\.lastOverallStatus === 'pass'/)
    expect(src).toMatch(/validate\.draft\.lastOverallStatus === 'fail'/)
    expect(src).toMatch(/validate\.draft\.lastOverallStatus === 'skip'/)
  })

  it('Rule #16 — totalRuntime aggregates suite.durationSec (computed)', () => {
    expect(src).toMatch(/totalRuntime = computed\([\s\S]{0,200}validate\.draft\.suites\[s\.id\]\.durationSec/)
  })

  it('Rule #13 — validate.lastError surfaces backend failures', () => {
    expect(src).toMatch(/v-if="validate\.lastError"/)
  })

  it('J-VALIDATE-HONESTY — surfaces the SYNTHETIC-probe disclosure (probes are not hardware-in-the-loop)', () => {
    // validate.py documents the probes are synthetic/mock in code only; the
    // page renders passed/4 + an ApprovalGate, so a prominent operator-facing
    // banner MUST disclose that a pass is NOT a hardware certification.
    expect(src).toMatch(/data-testid="validate-synthetic-banner"/)
    expect(src).toMatch(/t\('validateReviewBody\.syntheticBanner'\)/)
    // The i18n strings must exist in BOTH catalogues (EN + AR).
    const msgs = readSrc('src/i18n/messages.ts')
    expect((msgs.match(/syntheticBanner:/g) ?? []).length).toBeGreaterThanOrEqual(2)
    expect((msgs.match(/syntheticBannerTitle:/g) ?? []).length).toBeGreaterThanOrEqual(2)
  })

  it('Rule #16 — anyRunning gates Run-all button against double-fire', () => {
    expect(src).toMatch(/anyRunning = computed\([\s\S]{0,200}validate\.draft\.suites\[s\.id\]\.status === 'running'/)
    expect(src).toMatch(/:disabled="anyRunning"/)
  })

  it('Rule #13 — gate-lock warning surfaces when not all probes pass', () => {
    expect(src).toMatch(/v-if="!validate\.allPass"/)
    // i18n: the lock-warning prose lives in validateReviewBody.burnLocked.
    expect(readSrc('src/i18n/messages.ts')).toMatch(/Burn remains locked until all 4 hardware probes pass/)
  })

  it('Rule #16 — ApprovalGate is the canonical sign-off (Rule #23)', () => {
    expect(src).toMatch(/import ApprovalGate from '@\/components\/ApprovalGate\.vue'/)
    expect(src).toMatch(/<ApprovalGate[\s\S]{0,200}stage-id="validate"[\s\S]{0,200}:payload="validate\.draft"/)
  })

  it('YAML preview reads validateDraftToYaml(validate.draft) (Rule #14 serialiser)', () => {
    expect(src).toMatch(/yamlText = computed\(\(\) => validateDraftToYaml\(validate\.draft\)\)/)
  })

  it('YAML download uses Blob + revokeObjectURL (Rule #20 memory hygiene)', () => {
    expect(src).toMatch(/URL\.revokeObjectURL\(url\)/)
  })

  it('exports validate.yaml (canonical validate gate artifact name — J-R7.FINDING10)', () => {
    // J-R7.FINDING10 — content is YAML (validateDraftToYaml), MIME is
    // text/yaml; the filename must match the content. Pre-fix this
    // test pinned the bug (`.json` for YAML bytes) — locked-the-bug
    // anti-pattern (Rule #15 root-cause smell). Now pins the contract.
    expect(src).toMatch(/a\.download = 'validate\.yaml'/)
  })
})
