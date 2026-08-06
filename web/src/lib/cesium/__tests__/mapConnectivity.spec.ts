import { afterEach, describe, expect, it, vi } from 'vitest'

import { shouldUseOnlineMaps } from '../mapConnectivity'

afterEach(() => {
  vi.unstubAllEnvs()
})

describe('shouldUseOnlineMaps', () => {
  it('uses public providers when the browser reports connectivity', () => {
    expect(
      shouldUseOnlineMaps({
        forcedOfflineFlag: '',
        navigatorOnline: true,
      }),
    ).toBe(true)
  })

  it('switches to local providers when the browser reports offline', () => {
    expect(
      shouldUseOnlineMaps({
        forcedOfflineFlag: '',
        navigatorOnline: false,
      }),
    ).toBe(false)
  })

  it.each(['1', 'true', 'TRUE'])(
    'keeps an air-gapped deployment offline for flag %s',
    (forcedOfflineFlag) => {
      expect(
        shouldUseOnlineMaps({
          forcedOfflineFlag,
          navigatorOnline: true,
        }),
      ).toBe(false)
    },
  )
})
