/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * J-R7.A18-P3-FOLLOWUP-ZERO-TEST-STAGES-REMAINING (2026-06-02) — Rule #29
 *
 * Stage 7 HwSuiteRunnerPage — zero-test surface from the A19 matrix.
 * Generic hardware-probe runner reused by Pages 7.1-7.4 (sensor cal +
 * actuator latency + power budget + telemetry link). Mirror of the
 * Stage 5 SuiteRunnerPage (Rule #23 reuse) — drives POST /api/validate
 * /run.
 *
 * @req SR-VALIDATE-RUNNER-001 Rule #23 + Rule #36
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

describe('Stage 7 HwSuiteRunnerPage — contract', () => {
  const src = readSrc('src/views/stage7/HwSuiteRunnerPage.vue')

  it('Rule #23 — route-driven ProbeId resolution (mirrors Stage 5 generic runner)', () => {
    expect(src).toMatch(/route\.meta\?\.wizardSlug/)
    expect(src).toMatch(/VALIDATE_PAGE_BY_SLUG\[slug\.value\]/)
    expect(src).toMatch(/meta\.value\.suiteId/)
  })

  it('Rule #16 — run() dispatches to backend validate.runProbe(suiteId)', () => {
    expect(src).toMatch(/await validate\.runProbe\(meta\.value\.suiteId\)/)
  })

  it('Rule #36 — verdictTone covers every backend status (6 cases + IDLE default)', () => {
    expect(src).toMatch(/case 'pass':/)
    expect(src).toMatch(/case 'fail':/)
    expect(src).toMatch(/case 'error':/)
    expect(src).toMatch(/case 'skip':/)
    expect(src).toMatch(/case 'running':/)
    // i18n: the IDLE label resolves through t('stage7.status.idle').
    expect(src).toMatch(/default:[\s\S]{0,200}label: t\('stage7\.status\.idle'\)/)
  })

  it('Rule #36 — measurements panel renders backend measurements (no fabrication)', () => {
    // The measurements list MUST come from suite.measurements — a
    // regression that hardcoded a list would fabricate the validation
    // record. Each row shows name + value + unit + threshold + pass.
    expect(src).toMatch(/v-if="\(suite\.measurements\?\.length \?\? 0\) > 0"/)
    expect(src).toMatch(/data-testid="probe-measurements"/)
    expect(src).toMatch(/v-for="m in suite\.measurements"/)
    expect(src).toMatch(/ValidateBulletGauge/)
    expect(src).toMatch(/:measurement="m"/)
    expect(src).toMatch(/probeGauge\.syntheticDisclosure/)
  })

  it('Rule #36 — formatNumber handles non-finite values honestly (no silent zero)', () => {
    expect(src).toMatch(/if \(!Number\.isFinite\(v\)\) return String\(v\)/)
  })

  it('Rule #36 — formatMetric handles null/undefined → "—" (no fake zero)', () => {
    // null/undefined render as "—" so the operator sees missing data
    // distinctly from a literal zero. A regression that returned "0"
    // would hide a missing reading as a passing value.
    expect(src).toMatch(/if \(v === null \|\| v === undefined\) return '—'/)
  })

  it('Rule #16 — issues panel surfaces backend findings with severity', () => {
    expect(src).toMatch(/v-if="\(suite\.issues\?\.length \?\? 0\) > 0"/)
    expect(src).toMatch(/data-testid="probe-issues"/)
    expect(src).toMatch(/issue\.severity === 'error'/)
    expect(src).toMatch(/issue\.severity === 'warning'/)
  })

  it('canRun gates against double-fire (Rule #16 idempotency)', () => {
    expect(src).toMatch(/canRun = computed\([\s\S]{0,100}!isRunning\.value/)
    expect(src).toMatch(/:disabled="!canRun"/)
  })

  it('canContinue allows pass / fail / skip — operator can navigate to Review', () => {
    expect(src).toMatch(/canContinue = computed\([\s\S]{0,200}hasPass\.value \|\| hasFail\.value \|\| hasSkip\.value/)
  })

  it('uses /api/validate/run (NOT /api/verify/run — different gate)', () => {
    // Stage 7 = hardware probes (validate). Stage 5 = software suites
    // (verify). Mixing them would fire the wrong backend.
    expect(src).toMatch(/\/api\/validate\/run/)
    expect(src).not.toMatch(/\/api\/verify\/run/)
  })

  it('uses VALIDATE_PAGES routing (not VERIFY_PAGES)', () => {
    expect(src).toMatch(/import \{[\s\S]{0,200}VALIDATE_PAGES[\s\S]{0,200}\} from '@\/types\/validate'/)
  })
})
