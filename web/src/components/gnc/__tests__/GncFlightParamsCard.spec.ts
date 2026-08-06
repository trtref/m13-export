// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-GNC-LIVE-LAB.FLIGHT-PARAMS — source contract for the GNC Flight Params
// card. This card re-homes the UNIQUE surfaces of the retired Page 3.6
// (scheduler rates + signed ParameterStore commits/history/rollback) into the
// Live Lab. The duplicate gain sliders (PN/APN/PID/LQR/EKF) were deliberately
// NOT migrated — they live on the dedicated Live Lab cards (Rule #23). This
// guard locks both the kept surface and the absence of the dropped one without
// mounting the heavy store stack.
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)

function readCard(): string {
  return readFileSync(resolve(__dirname, '..', 'GncFlightParamsCard.vue'), 'utf-8')
}

function readFlowView(): string {
  return readFileSync(
    resolve(__dirname, '..', '..', '..', 'views', 'stage3', 'GncFlowView.vue'),
    'utf-8',
  )
}

function readMessages(): string {
  return readFileSync(
    resolve(__dirname, '..', '..', '..', 'i18n', 'messages.ts'),
    'utf-8',
  )
}

describe('GncFlightParamsCard — scheduler rates (J-PIPELINE.E2E.13.1)', () => {
  it('renders all five backend scheduler ParameterStore rows', () => {
    const src = readCard()
    expect(src).toContain('data-testid="scheduler-rate-section"')
    expect(src).toContain('id: SCHEDULER_RATE_IDS.nav_rate_hz')
    expect(src).toContain('id: SCHEDULER_RATE_IDS.control_rate_hz')
    expect(src).toContain('id: SCHEDULER_RATE_IDS.guidance_rate_hz')
    expect(src).toContain('id: SCHEDULER_RATE_IDS.telemetry_rate_hz')
    expect(src).toContain('id: SCHEDULER_RATE_IDS.health_rate_hz')
  })

  it('keeps nav/control read-only and labels them engineering-fixed', () => {
    const src = readCard()
    expect(src).toContain("slug: 'nav_rate_hz'")
    expect(src).toContain("slug: 'control_rate_hz'")
    expect(src).toContain('readonly: true')
    expect(src).toContain("t('tuningBody.engineeringFixed')")

    const messages = readMessages()
    expect(messages).toContain('Engineering-fixed (Nyquist + seqlock)')
  })

  it('exposes guidance/telemetry/health using MDB-owned integer envelopes', () => {
    const src = readCard()
    expect(src).toContain("slug: 'guidance_rate_hz'")
    expect(src).toContain("slug: 'telemetry_rate_hz'")
    expect(src).toContain("slug: 'health_rate_hz'")
    expect(src).toContain('schedulerRateRange(s)')
    expect(src).toContain("Number.isSafeInteger(parsed)")
    expect(src).toContain("schedulerRatesFromParameterStore(store.get)")
    expect(src).not.toContain('defaultValue')
    expect(src).toContain(':data-testid="`scheduler-rate-input-${s.slug}`"')
    expect(src).toContain("t('tuningBody.expertAudience')")
    expect(src).toContain("t('tuningBody.schedulerRateAria'")
  })
})

describe('GncFlightParamsCard — signed ParameterStore subsystem', () => {
  it('commits through the signed ParameterStore (Ed25519, audit-first)', () => {
    const src = readCard()
    expect(src).toContain("import { signCandidate } from '@/api/parameters'")
    expect(src).toContain("import { useParametersStore } from '@/stores/useParametersStore'")
    expect(src).toContain('await signCandidate(id, row.pendingValue)')
    expect(src).toContain('await store.apply(id, {')
  })

  it('surfaces the history + rollback subsystem', () => {
    const src = readCard()
    expect(src).toContain('data-testid="history-section"')
    expect(src).toContain('store.refreshHistory()')
    expect(src).toContain('store.rollback(h.store_version - 1')
  })

  it('does NOT re-host the duplicate gain sliders (Rule #23 — they live on the Live Lab cards)', () => {
    const src = readCard()
    // The gain scalars (PN/APN/PID/LQR/EKF) must not reappear here.
    expect(src).not.toContain("id: 'pn_gain_n'")
    expect(src).not.toContain("id: 'lqr_q_scalar'")
    expect(src).not.toContain("id: 'ekf_process_noise_scalar'")
  })
})

describe('GncFlightParamsCard — Live Lab wiring (no orphan page)', () => {
  it('is hosted as the `params` inspector section in the Live Lab', () => {
    const flow = readFlowView()
    expect(flow).toContain(
      "import GncFlightParamsCard from \"@/components/gnc/GncFlightParamsCard.vue\"",
    )
    expect(flow).toContain('section.id === \'params\'')
    expect(flow).toContain("t(\"gncFlowView.sectionFlightParams\")")
  })

  it('the i18n label exists in both locales', () => {
    const messages = readMessages()
    expect(messages).toContain('sectionFlightParams: "Flight Params"')
    expect(messages).toContain('sectionFlightParams: "مُعامِلات الطَيَران"')
  })
})
