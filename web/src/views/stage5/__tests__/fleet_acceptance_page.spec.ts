/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * J-R7.A18-P3-FOLLOWUP-ZERO-TEST-STAGES-REMAINING (2026-06-02) — Rule #29
 *
 * Stage 5 selected-rocket acceptance surface. Drives POST /api/runs/batch
 * for exactly the catalog rocket bound to the signed vehicle and surfaces
 * the SR-VER-011 gate. Pre-fix any
 * regression that fabricated the median/worst statistics would let an
 * unreleasable fleet pass the gate.
 *
 * Source-text contract test — locks the SR-VER-011 threshold, the
 * Rule #36 selected-rocket cell binding from real backend evidence, the
 * Rule #16 WebSocket dispatch, the Rule #13 error surfacing, and the
 * Rule #34 sampling-advisory non-blocking pattern.
 *
 * @req SR-VER-011 Rule #36 + Rule #16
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

describe('Stage 5 FleetAcceptancePage — contract', () => {
  const src = readSrc('src/views/stage5/FleetAcceptancePage.vue')

  it('SR-VER-011 — selected-rocket radial-miss P90 threshold is fixed at 15 m', () => {
    expect(src).toMatch(/SR_SELECTED_ROCKET_P90_LIMIT_M = 15\.0/)
    expect(src).toMatch(
      /fleet_median_cep_max_m: SR_SELECTED_ROCKET_P90_LIMIT_M/,
    )
    expect(src).toMatch(/fleet_worst_cep_max_m: SR_SELECTED_ROCKET_P90_LIMIT_M/)
  })

  it('Rule #36/#54 — selectedRocketP90 uses the worst honest radial-P90 across ranges', () => {
    expect(src).toMatch(
      /selectedRocketP90 = computed\([\s\S]{0,260}radial_miss_p90_m[\s\S]{0,220}Math\.max/,
    )
    expect(src).toMatch(/selectedRocketCells\.value/)
  })

  it('SR-VER-011 — keeps 50 seeds per selected cell and makes both matrix axes optional', () => {
    expect(src).toMatch(/SR_SELECTED_ROCKET_SEEDS_PER_RANGE = 50/)
    expect(src).toMatch(
      /SR_SELECTED_ROCKET_RANGE_FRACTIONS = \[0\.25, 0\.5, 0\.75, 0\.9\]/,
    )
    expect(src).toMatch(/seeds: SR_SELECTED_ROCKET_SEEDS_PER_RANGE/)
    expect(src).toMatch(/const rangeMatrixEnabled = ref\(false\)/)
    expect(src).toMatch(/const altitudeMatrixEnabled = ref\(false\)/)
    expect(src).toMatch(/range_matrix_enabled: rangeMatrixEnabled\.value/)
    expect(src).toMatch(/altitude_matrix_enabled: altitudeMatrixEnabled\.value/)
    expect(src).toMatch(
      /range_fractions: rangeMatrixEnabled\.value[\s\S]{0,100}SR_SELECTED_ROCKET_RANGE_FRACTIONS[\s\S]{0,40}undefined/,
    )
    expect(src).toMatch(/data-testid="fleet-range-matrix-toggle"/)
    expect(src).toMatch(/data-testid="fleet-altitude-matrix-toggle"/)
    expect(src).toMatch(/data-testid="selected-rocket-range-gate"/)
    expect(src).toMatch(/fleetBody\.rangeGate/)
    expect(src).toMatch(/report\.n_launch_altitude_scenarios/)
    expect(src).toMatch(/cell\.launch_altitude_m/)
    expect(src).toMatch(/report\.altitude_envelope_sha256/)
  })

  it('Rule #50 — restored evidence cannot relax the fixed 15 m authority', () => {
    expect(src).toMatch(
      /selectedRocketEffectiveP90Limit = computed\([\s\S]{0,260}Math\.min\([\s\S]{0,160}gate\.cep_max_m[\s\S]{0,80}gate\.fleet_median_cep_max_m[\s\S]{0,80}gate\.fleet_worst_cep_max_m/,
    )
  })

  it('Rule #36/#89 — displayed verdict requires backend PASS and the same rocket identity', () => {
    expect(src).toMatch(
      /fleetGatePasses = computed\([\s\S]{0,180}overall_pass === true[\s\S]{0,120}reportMatchesSelectedRocket/,
    )
  })

  it('Rule #16 — submit() dispatches to real backend POST /api/runs/batch', () => {
    expect(src).toMatch(/import \{[^}]*postBatchRun,/)
    expect(src).toMatch(/await postBatchRun\(\{[\s\S]{0,500}rocket_ids:/)
    expect(src).toMatch(/POST \/api\/runs\/batch/)
  })

  it('Rule #16 — WebSocket connects to the returned job_id (live cell streaming)', () => {
    expect(src).toMatch(/import \{ useBatchRunWebSocket \}/)
    expect(src).toMatch(/ws\.connect\(created\.job_id\)/)
  })

  it('Rule #13 — submitError + ws.error surface backend failures (no silent swallow)', () => {
    expect(src).toMatch(/const detail = err\.response\?\.data\?\.detail/)
    expect(src).toMatch(/JSON\.stringify\(detail, null, 2\)/)
    expect(src).toMatch(/v-if="ws\.error\.value"/)
    expect(src).toMatch(/v-if="submitError"/)
    expect(src).toMatch(/data-testid="fleet-acceptance-error"/)
    expect(src).toMatch(/data-testid="fleet-acceptance-submit-error"/)
  })

  it('Zarchan Ch.4 — sampling advisory is non-blocking (Rule #34 sandbox)', () => {
    // Seeds < 20 produce noisy per-cell CEP — the backend warns via
    // `created.sampling_advisory`. The UI surfaces it as advisory
    // (Rule #34) — NOT a hard block.
    expect(src).toMatch(/samplingAdvisory = ref<string \| null>/)
    expect(src).toMatch(
      /samplingAdvisory\.value = created\.sampling_advisory \?\? null/,
    )
    expect(src).toMatch(/v-if="samplingAdvisory"/)
    expect(src).toMatch(/data-testid="fleet-acceptance-sampling-advisory"/)
  })

  it('Rule #36 — selected rocket display resolves through the real catalog endpoint', () => {
    expect(src).toMatch(/import \{ fetchRockets,/)
    expect(src).toMatch(/await fetchRockets\(\)/)
  })

  it('Rule #16 — canSubmit requires selected-rocket identity and catalog readiness', () => {
    expect(src).toMatch(
      /canSubmit = computed\([\s\S]{0,400}if \(isRunning\.value\) return false[\s\S]{0,200}catalogLoading\.value \|\| readinessLoading\.value[\s\S]{0,200}selectedRocketId\.value !== null[\s\S]{0,120}catalogReferenceReady\.value/,
    )
  })

  it('Rule #13 — cancel button stops backend work, not only the socket', () => {
    expect(src).toMatch(/import \{[\s\S]{0,160}cancelBatchJob,/)
    expect(src).toMatch(
      /async function cancel\(\)[\s\S]{0,240}await cancelBatchJob\(ws\.jobId\.value\)/,
    )
    expect(src).not.toMatch(
      /function cancel\(\)[\s\S]{0,240}ws\.disconnect\(\)/,
    )
    expect(src).toMatch(/fleetBody\.cancelRun/)
  })

  it('Rule #89 — preflights only the rocket resolved from signed-vehicle lineage', () => {
    expect(src).toMatch(/import \{ resolveLineagePresetId \}/)
    expect(src).toMatch(/import \{ useVehicleStore \}/)
    expect(src).toMatch(
      /selectedRocketId = computed\(\(\) => resolveLineagePresetId\(vehicle\.draft\)\)/,
    )
    expect(src).toMatch(/await getCatalogReferenceReadiness\(/)
    expect(src).toMatch(/\[selectedRocketId\.value\]/)
    expect(src).toMatch(/selectedRocketIds = computed<string\[]>\(\(\) =>/)
    expect(src).toMatch(/data-testid="fleet-catalog-readiness-warning"/)
  })

  it('does not expose fleet-wide rocket selection in the signing workflow', () => {
    expect(src).not.toMatch(
      /toggleRocket|selectAllRockets|clearRocketSelection/,
    )
    expect(src).not.toMatch(/rocket-checkbox-/)
    expect(src).toMatch(/data-testid="selected-rocket-identity"/)
    expect(src).toMatch(/rocket_ids: \[\.\.\.selectedRocketIds\.value\]/)
  })

  it('imports useVerifyStore for the durable Fleet job pointer', () => {
    expect(src).toMatch(/import \{ useVerifyStore \}/)
    expect(src).toMatch(/const verify = useVerifyStore\(\)/)
  })

  it('writes status and counters from the unified backend report', () => {
    expect(src).toMatch(
      /status === ["']done["'] && ws\.report\.value[\s\S]{0,650}status: report\.overall_pass && identityMatches \? ["']pass["'] : ["']fail["'][\s\S]{0,120}failedCells: report\.n_fail/,
    )
  })

  it('never turns in-flight or execution failure into a nullable non-blocker', () => {
    expect(src).toMatch(
      /status === ["']queued["'] \|\| status === ["']running["'][\s\S]{0,300}status,[\s\S]{0,120}failedCells: 0/,
    )
    expect(src).toMatch(
      /status === ["']failed["'][\s\S]{0,500}status: ["']error["']/,
    )
    expect(src).not.toMatch(/fleetAcceptanceFailCount: null/)
  })

  it('restores the durable Fleet job after reload', () => {
    expect(src).toMatch(/durableJobId = verify\.draft\.fleetAcceptance\.jobId/)
    expect(src).toMatch(/await getBatchJob\(durableJobId\)/)
    expect(src).toMatch(/ws\.restoreJob\(snapshot\)/)
    expect(src).toMatch(
      /snapshot\.status === ["']queued["'] \|\| snapshot\.status === ["']running["']/,
    )
  })
})
