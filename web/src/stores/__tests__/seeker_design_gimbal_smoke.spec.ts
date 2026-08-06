// SPDX-License-Identifier: Apache-2.0
//
// J-R7.CH8.4/.5 — the SeekerDesignerPane store authors the gimbal travel
// envelope + deployed smoke screens into `seekerOverrideRequest`, which
// Page33bSeeker forwards to `gnc.draft.seeker.config` → `/api/runs` (the live
// gate gimbal/smoke gating proven wire-level in
// py_glue/tests/test_seeker_los_warning.py). The emit is CONDITIONAL so the
// default request stays bit-identical to the strap-down / no-smoke path.
import { beforeEach, describe, expect, it } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { useSeekerDesignStore } from '../useSeekerDesignStore'

beforeEach(() => {
  setActivePinia(createPinia())
})

describe('useSeekerDesignStore gimbal + smoke (J-R7.CH8.4/.5)', () => {
  it('omits gimbal + smoke from the request by default (bit-exact)', () => {
    const s = useSeekerDesignStore()
    const req = s.seekerOverrideRequest
    expect(req.is_gimballed).toBeUndefined()
    expect(req.gimbal_az_limit_rad).toBeUndefined()
    expect(req.gimbal_el_limit_rad).toBeUndefined()
    expect(req.smoke_screens).toBeUndefined()
    expect(req.low_transmittance_threshold).toBeUndefined()
  })

  it('emits the gimbal travel envelope (deg→rad) when gimballed', () => {
    const s = useSeekerDesignStore()
    s.is_gimballed = true
    s.gimbal_az_limit_deg = 30
    s.gimbal_el_limit_deg = 20
    const req = s.seekerOverrideRequest
    expect(req.is_gimballed).toBe(true)
    expect(req.gimbal_az_limit_rad).toBeCloseTo((30 * Math.PI) / 180, 9)
    expect(req.gimbal_el_limit_rad).toBeCloseTo((20 * Math.PI) / 180, 9)
  })

  it('emits smoke screens + threshold once a screen is deployed', () => {
    const s = useSeekerDesignStore()
    expect(s.smoke_screens.length).toBe(0)
    s.addSmokeScreen()
    expect(s.smoke_screens.length).toBe(1)
    const req = s.seekerOverrideRequest
    expect(req.smoke_screens).toHaveLength(1)
    expect(req.smoke_screens?.[0].kind).toBe('WhitePhosphorus')
    expect(req.low_transmittance_threshold).toBe(0.05)
    s.removeSmokeScreen(0)
    expect(s.seekerOverrideRequest.smoke_screens).toBeUndefined()
  })

  it('round-trips gimbal + smoke through loadFromOverride', () => {
    const s = useSeekerDesignStore()
    s.loadFromOverride({
      kind: 'IR',
      is_gimballed: true,
      gimbal_az_limit_rad: Math.PI / 4,
      gimbal_el_limit_rad: Math.PI / 6,
      smoke_screens: [{ kind: 'CS', deploy_position_ned: [1, 2, 3] }],
      low_transmittance_threshold: 0.1,
    })
    expect(s.is_gimballed).toBe(true)
    expect(s.gimbal_az_limit_deg).toBeCloseTo(45, 6)
    expect(s.gimbal_el_limit_deg).toBeCloseTo(30, 6)
    expect(s.smoke_screens).toHaveLength(1)
    expect(s.smoke_screens[0].kind).toBe('CS')
    expect(s.low_transmittance_threshold).toBe(0.1)
  })
})
