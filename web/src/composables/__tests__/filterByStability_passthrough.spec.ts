// @vitest-environment jsdom
/**
 * J-NCS.A3 — Rule #18 parity guard for the `passthrough` control backend.
 *
 * Cross-language parity (Rule #14) MUST hold between:
 *   - TS  `CONTROL_INCOMPATIBLE_BY_CLASS` in `web/src/composables/useAlgorithmRegistry.ts`
 *   - Python `_CONTROL_INCOMPATIBLE_BY_CLASS` in `py_glue/m13_py/server/_warnings.py`
 *
 * J-NCS.A1 added `passthrough` to BOTH frozensets. This vitest exercises the
 * TS half end-to-end through `filterByStability` (the pure picker filter),
 * mirroring `py_glue/tests/test_run_endpoint_physics_compat.py` (the Python
 * collector tests). A regression in either side would land the wizard in a
 * state where the picker shows `passthrough` for an unstable rocket but the
 * endpoint then warns / rejects — exactly the F-EXPERT-D4 cross-endpoint
 * agreement gap Rule #84 sub-clause (J-NCS.D1) closes.
 *
 * @req Rule #14 (cross-language parity) Rule #18 (physics-architecture)
 *      Rule #84 (cross-endpoint dispatch)
 */
import { describe, expect, it } from 'vitest'

import { filterByStability } from '@/composables/useAlgorithmRegistry'
import type { AlgorithmEntry } from '@/api/algorithms'

function ctrl(id: string): AlgorithmEntry {
  return {
    id,
    display_name: id,
    description: '',
    reference: '',
    dal: 'B',
    availability: 'available',
    required_capabilities: [],
    applicable_phases: [],
    param_schema: {},
    runnable: true,
    reason: null,
    runtime_backend: null,
    applicable_actuators: [],
  }
}

const CONTROL_ALGOS: AlgorithmEntry[] = [
  ctrl('passthrough'),
  ctrl('pid-cascade'),
  ctrl('three-loop'),
  ctrl('lqr'),
  ctrl('h-infinity'),
  ctrl('sliding-mode-control'),
  ctrl('dynamic-inversion'),
]

describe('Rule #18 (J-NCS.A1) — passthrough hidden on unstable airframes', () => {
  it('keeps passthrough on stable rockets', () => {
    const filtered = filterByStability('control', CONTROL_ALGOS, {
      classification: 'stable',
      staticMarginCal: null,
      stabilizationMode: null,
    })
    expect(filtered.map((e) => e.id)).toContain('passthrough')
  })

  it('keeps passthrough on marginal rockets (positive margin ⇒ advisory only)', () => {
    // J-RULE18-SEVERITY (2026-08-01): `marginal` means the static margin is
    // POSITIVE but under one caliber, so the passive restoring moment the
    // operator is trusting DOES exist — the pre-2026-08 justification ("zero
    // moment + reduced margin = divergent") only holds for a NEGATIVE margin.
    // The endpoint downgraded this class to `warn`, so the picker must not
    // hide the entry or the grey-out contradicts the run verdict (Rule #14).
    const filtered = filterByStability('control', CONTROL_ALGOS, {
      classification: 'marginal',
      staticMarginCal: null,
      stabilizationMode: null,
    })
    const ids = filtered.map((e) => e.id)
    expect(ids).toContain('passthrough')
    expect(ids).toContain('pid-cascade')
    expect(ids).toContain('lqr')
    expect(ids).toContain('h-infinity')
    expect(ids).toContain('three-loop')
  })

  it('hides passthrough on unstable rockets (catastrophic — passive stability undefined)', () => {
    const filtered = filterByStability('control', CONTROL_ALGOS, {
      classification: 'unstable',
      staticMarginCal: null,
      stabilizationMode: null,
    })
    const ids = filtered.map((e) => e.id)
    expect(ids).not.toContain('passthrough')
    expect(ids).not.toContain('pid-cascade')
    expect(ids).not.toContain('three-loop')  // also hidden on unstable
    expect(ids).toContain('lqr')
    expect(ids).toContain('h-infinity')
  })

  it('keeps passthrough when classification is unknown (custom rocket, no catalog stability block)', () => {
    // Custom rockets without a `stability:` block in rocket_properties.yaml
    // have `classification: null`. The filter falls back to the WASM static
    // margin sign — only blocks the most catastrophic controllers when the
    // SM is negative. `passthrough` does NOT belong to
    // `CONTROLLERS_REQUIRING_STABLE_PLANT` (that set guards LQR/MPC, not
    // passthrough), so it survives the unknown-classification path. (The
    // operator gets to pick it; the Page 1.9 design feedback would surface
    // the marginal/unstable warning separately.)
    const filtered = filterByStability('control', CONTROL_ALGOS, {
      classification: null,
      staticMarginCal: -0.5,
      stabilizationMode: null,
    })
    expect(filtered.map((e) => e.id)).toContain('passthrough')
  })
})
