/**
 * J-FIX-FAMILY-AS-ID (2026-06-04) — Rule #36 fabricated input closure.
 *
 * Pre-fix: 5 wizard surfaces (Page21MissionType / Page22LaunchSite /
 * Page26Trajectory / Page34Control / useIsAirBreathing) resolved the
 * active rocket id via:
 *
 *   vehicle.draft.cloneSource
 *   ?? rocket.selectedId
 *   ?? rocket.defaultRocketId
 *   ?? 'single_stage_tactical'   //  ← BUG: a FAMILY alias, NOT a rocket id
 *
 * The server understands `'single_stage_tactical'` ONLY as a `/api/runs`
 * preset (resolves server-side to Qabthah1). The `/api/rockets/<id>/properties`
 * endpoint expects a real catalog id and returns 404 for any family alias.
 * Every blank-draft wizard mount therefore issued a silent 404 on this
 * endpoint (×4 pages × 1-2 requests each). Page 3.4 went further: its
 * watchEffect missed the `.catch()` so the rejection escaped as an
 * uncaught `pageerror` (Rule #13 silent backdoor).
 *
 * The 5 callers now fall back to `null` (skipping the fetch entirely until
 * a real rocket id resolves). This spec pins the matching DEFENCE on the
 * store boundary: `propertiesFor()` rejects an id that is NOT in the
 * loaded catalog (Rule #13 fail-loud), and treats `null`/`''` as a no-op
 * (the legitimate "no rocket picked yet" path).
 *
 * @req Rule #13 Rule #16 Rule #36 J-FIX-FAMILY-AS-ID
 */
import { describe, expect, it, beforeEach, vi, afterEach } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '@/api/client'
import { useRocketStore } from '../useRocketStore'

describe('useRocketStore.propertiesFor — Rule #36 family-as-id defence', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('returns null synchronously when called with an empty id (no network round-trip)', async () => {
    const store = useRocketStore()
    const spy = vi.spyOn(api, 'get')
    await expect(store.propertiesFor('')).resolves.toBeNull()
    expect(spy).not.toHaveBeenCalled()
  })

  it('rejects with a Rule #36-grounded error when called with an id NOT in the loaded catalog', async () => {
    const store = useRocketStore()
    // Seed a real catalog that does NOT contain the family alias.
    vi.spyOn(api, 'get').mockResolvedValue({
      data: [
        { id: 'Qabthah1', display_name: 'Qabthah1', kind: 'single_stage' },
        { id: 'aim9_lite', display_name: 'AIM-9 Lite', kind: 'single_stage' },
      ],
    })
    await store.loadRockets()

    // Now the offence: a caller falls back to a family alias.
    await expect(store.propertiesFor('single_stage_tactical')).rejects.toThrow(
      /single_stage_tactical.*not a known rocket id/,
    )
    // The defence message MUST point operators to the rule + fix doc so
    // a future regression's stack trace is self-explanatory.
    await expect(store.propertiesFor('single_stage_tactical')).rejects.toThrow(
      /Rule #36/,
    )
    await expect(store.propertiesFor('single_stage_tactical')).rejects.toThrow(
      /J-FIX-FAMILY-AS-ID/,
    )
  })

  it('passes through (no early reject) before the catalog has been loaded — the legitimate first-paint race', async () => {
    const store = useRocketStore()
    // Loaded === false until loadRockets() succeeds. In this window the
    // store cannot assert the id is unknown (it has no list to check
    // against). The server's own 404 is the correct authority then.
    const getSpy = vi.spyOn(api, 'get').mockRejectedValue(
      Object.assign(new Error('Request failed with status code 404'), {
        response: { status: 404 },
      }),
    )
    await expect(
      store.propertiesFor('Qabthah1'),
    ).rejects.toThrow(/404/)
    // We hit the network (the legitimate path) — the defence did NOT
    // pre-empt the request before the catalog loaded.
    expect(getSpy).toHaveBeenCalledWith(
      expect.stringContaining('/rockets/Qabthah1/properties'),
    )
  })

  it('serves the cached value on the second call (existing memoisation contract preserved)', async () => {
    const store = useRocketStore()
    vi.spyOn(api, 'get')
      .mockResolvedValueOnce({
        data: [{ id: 'Qabthah1', display_name: 'Qabthah1', kind: 'single_stage' }],
      })
      .mockResolvedValueOnce({
        data: { id: 'Qabthah1', display_name: 'Qabthah1' },
      })
    await store.loadRockets()
    const first = await store.propertiesFor('Qabthah1')
    const second = await store.propertiesFor('Qabthah1')
    // Pinia wraps the cached value in a reactive Proxy so ref-equality
    // (`toBe`) doesn't hold across accesses — the structural equality is
    // the real contract. The memoisation proof is the call count below.
    expect(first).toStrictEqual(second)
    // Only 2 network calls happened (1× loadRockets + 1× properties).
    // The 2nd propertiesFor() call served from cache — proves Rule #20
    // memoisation contract is preserved post-fix.
    expect(api.get).toHaveBeenCalledTimes(2)
  })
})
