/**
 * Upstream-signed INDICATOR for the GNC wizard (Rule #34 / Page 3.7 / Rule #9).
 *
 * The GNC stack is bundled into the mission and designed against the vehicle,
 * so when either upstream artifact is signed the wizard surfaces a banner
 * (`gnc.isUpstreamSigned`) warning that GNC edits apply to sandbox runs only.
 *
 * Crucially this is NOT a lock: the GNC draft carries no `signed_at` of its
 * own, and per Rule #34 the only frozen drafts are those with their own
 * signed_at ("كُلّ شَيء editable دائماً — لا أَقفال"). So `update()` must keep
 * working even while the upstream is signed (sandbox experimentation). The
 * cross-store read is verified with a non-default value crossing the real
 * store boundary (Rule #9).
 *
 * `createdAt` (string | null) is the canary patch so the assertions need
 * no SensorSelectionSpec / NavigationSpec scaffolding. (Previously the
 * removed `tuning` slot served this role — J-D2.TUNING-DELETE.)
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useGncStore } from '../useGncStore'
import { useSimulationScenarioStore } from '../useSimulationScenarioStore'
import { useVehicleStore } from '../useVehicleStore'

describe('useGncStore — upstream-signed indicator (editable, not locked)', () => {
  beforeEach(() => {
    // Fresh Pinia per test ⇒ fresh mission/vehicle/gnc drafts. The stores'
    // localStorage load() is try/caught, so the node test env (no DOM) is fine.
    setActivePinia(createPinia())
  })

  it('is false while the upstream mission + vehicle are unsigned', () => {
    const gnc = useGncStore()
    expect(gnc.isUpstreamSigned).toBe(false)
    expect(gnc.upstreamSignedAt).toBeNull()
    expect(gnc.isAuthoringLocked).toBe(false)
    gnc.update({ createdAt: '2026-06-19T00:00:01Z' })
    expect(gnc.draft.createdAt).toEqual('2026-06-19T00:00:01Z')
  })

  it('flags signed when the MISSION is signed — but edits still apply (Rule #34)', () => {
    const gnc = useGncStore()
    const mission = useSimulationScenarioStore()
    // Mimic signDraftServer freezing the mission record.
    mission.signedAt = new Date().toISOString()
    expect(gnc.isUpstreamSigned).toBe(true)
    expect(gnc.isAuthoringLocked).toBe(false)
    // Sandbox: the unsigned GNC draft is NOT locked — the edit lands.
    gnc.update({ createdAt: '2026-06-19T00:00:02Z' })
    expect(gnc.draft.createdAt).toEqual('2026-06-19T00:00:02Z')
  })

  it('flags signed when the VEHICLE is signed — but edits still apply', () => {
    const gnc = useGncStore()
    const vehicle = useVehicleStore()
    vehicle.signedAt = new Date().toISOString()
    expect(gnc.isUpstreamSigned).toBe(true)
    expect(gnc.isAuthoringLocked).toBe(false)
    gnc.update({ createdAt: '2026-06-19T00:00:03Z' })
    expect(gnc.draft.createdAt).toEqual('2026-06-19T00:00:03Z')
  })

  it('exposes the signing timestamp for the layout banner', () => {
    const gnc = useGncStore()
    const mission = useSimulationScenarioStore()
    const ts = new Date().toISOString()
    mission.signedAt = ts
    expect(gnc.upstreamSignedAt).toBe(ts)
  })

  it('clears the flag after the upstream draft resets', () => {
    const gnc = useGncStore()
    const mission = useSimulationScenarioStore()
    mission.signedAt = new Date().toISOString()
    expect(gnc.isUpstreamSigned).toBe(true)
    mission.reset() // clears signedAt
    expect(gnc.isUpstreamSigned).toBe(false)
  })

  it('locks authoring only for this GNC record or an explicit reference lock', () => {
    const gnc = useGncStore()

    gnc.signedAt = '2026-07-13T05:00:00Z'
    expect(gnc.isAuthoringLocked).toBe(true)
    gnc.update({ createdAt: 'must-not-land' })
    expect(gnc.draft.createdAt).not.toBe('must-not-land')

    gnc.signedAt = null
    gnc.setAuthoringLocked(true)
    expect(gnc.isAuthoringLocked).toBe(true)
    gnc.update({ createdAt: 'also-must-not-land' })
    expect(gnc.draft.createdAt).not.toBe('also-must-not-land')

    gnc.setAuthoringLocked(false)
    expect(gnc.isAuthoringLocked).toBe(false)
    gnc.update({ createdAt: '2026-07-13T05:00:01Z' })
    expect(gnc.draft.createdAt).toBe('2026-07-13T05:00:01Z')
  })
})
