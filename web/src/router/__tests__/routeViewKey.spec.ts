import { describe, expect, it } from 'vitest'

import { routeViewKey } from '../routeViewKey'

describe('routeViewKey', () => {
  it('keeps nested wizard layouts mounted while child pages change', () => {
    expect(
      routeViewKey({
        fullPath: '/stage/vehicle/mass',
        matched: [{ path: '/stage/vehicle' }, { path: 'mass' }],
      } as any),
    ).toBe('/stage/vehicle')
  })

  it('continues keying standalone routes by fullPath', () => {
    expect(
      routeViewKey({
        fullPath: '/library/qabthah1?tab=specs',
        matched: [{ path: '/library/:rocketId' }],
      } as any),
    ).toBe('/library/qabthah1?tab=specs')
  })
})
