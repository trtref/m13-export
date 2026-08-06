// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
// web/src/components/playground/__tests__/SimHudSchedulerRates.spec.ts
//
// J-PIPELINE.E2E.13.3 - SimHud rate-provenance proximity guard.

import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const VIEW = resolve(__dirname, '..', 'SimHud.vue')

function readView(): string {
  return readFileSync(VIEW, 'utf-8')
}

describe('SimHud - scheduler-rate provenance chip', () => {
  it('declares the schedulerRates prop and renders RunSchedulerRatesChip in the KPI card', () => {
    const src = readView()

    expect(src).toContain("import RunSchedulerRatesChip from '@/components/verify/RunSchedulerRatesChip.vue'")
    expect(src).toMatch(/schedulerRates\?:\s*SchedulerRatesRequest \| null/)
    expect(src).toMatch(/<RunSchedulerRatesChip\s+:rates="schedulerRates"\s+compact\s+\/>/)
  })
})
