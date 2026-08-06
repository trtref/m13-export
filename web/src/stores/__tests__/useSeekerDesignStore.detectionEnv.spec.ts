/**
 * J-OOSC (2026-06-23) — seeker detection-environment + LOS-noise behavioral
 * tests. These instantiate the real Pinia store (not a source-text match) and
 * prove the two invariants that matter for closing the J-GNC-LIVE-LAB.2.B.8
 * "out of scope" seeker residual:
 *
 *   * Rule #20 (bit-exact) — an untouched pane emits NONE of the new fields,
 *     so a run that never opened the advanced fieldset stays byte-identical on
 *     the `seeker_override` wire.
 *   * Rule #16 (runtime reachability) — once the operator changes a field it
 *     IS emitted on `seekerOverrideRequest` (the exact payload `useSimStore`
 *     forwards to `/api/runs::seeker_override`, which the backend
 *     `SeekerOverride` already consumes), and round-trips through
 *     `loadFromOverride` (Rule #14 wire parity).
 *
 * @req SR-UX-SEE-DESIGNER-001 Rule #14 Rule #16 Rule #20
 */
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'

import {
  SEEKER_DESIGN_DEFAULTS,
  useSeekerDesignStore,
} from '@/stores/useSeekerDesignStore'

describe('useSeekerDesignStore — J-OOSC detection-environment + LOS-noise', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('Rule #20 — untouched pane omits ALL advanced env/noise fields', () => {
    const s = useSeekerDesignStore()
    const req = s.seekerOverrideRequest
    expect(req.arw_sigma_rad).toBeUndefined()
    expect(req.bias_sigma_rad).toBeUndefined()
    expect(req.daylight_zenith_max_rad).toBeUndefined()
    expect(req.illuminator_on).toBeUndefined()
    expect(req.countermeasure).toBeUndefined()
  })

  it('Rule #16 — countermeasure reaches the wire only when toggled on', () => {
    const s = useSeekerDesignStore()
    expect(s.seekerOverrideRequest.countermeasure).toBeUndefined()
    s.countermeasure = true
    expect(s.seekerOverrideRequest.countermeasure).toBe(true)
  })

  it('Rule #16 — illuminator_on reaches the wire only when toggled off', () => {
    const s = useSeekerDesignStore()
    expect(s.seekerOverrideRequest.illuminator_on).toBeUndefined()
    s.illuminator_on = false
    expect(s.seekerOverrideRequest.illuminator_on).toBe(false)
  })

  it('daylight gate is emitted in RADIANS, converted from the °-UI value', () => {
    const s = useSeekerDesignStore()
    s.daylight_zenith_max_deg = 45
    expect(s.seekerOverrideRequest.daylight_zenith_max_rad).toBeCloseTo(
      Math.PI / 4,
      10,
    )
  })

  it('ARW / bias sigma reach the wire only when changed from the server default', () => {
    const s = useSeekerDesignStore()
    expect(s.seekerOverrideRequest.arw_sigma_rad).toBeUndefined()
    s.arw_sigma_rad = 1e-3
    s.bias_sigma_rad = 2e-3
    expect(s.seekerOverrideRequest.arw_sigma_rad).toBe(1e-3)
    expect(s.seekerOverrideRequest.bias_sigma_rad).toBe(2e-3)
  })

  it('Rule #14 — round-trips through loadFromOverride', () => {
    const s = useSeekerDesignStore()
    s.loadFromOverride({
      kind: 'Optical',
      countermeasure: true,
      illuminator_on: false,
      daylight_zenith_max_rad: Math.PI / 3,
      arw_sigma_rad: 3e-3,
      bias_sigma_rad: 4e-3,
    })
    expect(s.countermeasure).toBe(true)
    expect(s.illuminator_on).toBe(false)
    expect(s.daylight_zenith_max_deg).toBeCloseTo(60, 10)
    expect(s.arw_sigma_rad).toBe(3e-3)
    expect(s.bias_sigma_rad).toBe(4e-3)
    const req = s.seekerOverrideRequest
    expect(req.countermeasure).toBe(true)
    expect(req.illuminator_on).toBe(false)
    expect(req.daylight_zenith_max_rad).toBeCloseTo(Math.PI / 3, 10)
  })

  it('resetToDefaults restores the canonical values + re-omits them on the wire', () => {
    const s = useSeekerDesignStore()
    s.countermeasure = true
    s.arw_sigma_rad = 1e-2
    s.daylight_zenith_max_deg = 30
    s.resetToDefaults()
    expect(s.countermeasure).toBe(SEEKER_DESIGN_DEFAULTS.countermeasure)
    expect(s.arw_sigma_rad).toBe(SEEKER_DESIGN_DEFAULTS.arw_sigma_rad)
    expect(s.daylight_zenith_max_deg).toBe(
      SEEKER_DESIGN_DEFAULTS.daylight_zenith_max_deg,
    )
    const req = s.seekerOverrideRequest
    expect(req.countermeasure).toBeUndefined()
    expect(req.arw_sigma_rad).toBeUndefined()
    expect(req.daylight_zenith_max_rad).toBeUndefined()
  })
})
