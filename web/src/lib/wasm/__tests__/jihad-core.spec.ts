import { describe, expect, it } from 'vitest'

import { assertWasmBuildFingerprint } from '@/lib/wasm/jihad-core'
import { EXPECTED_WASM_SOURCE_FINGERPRINT } from '@/lib/wasm/wasm-build-fingerprint.generated'
import type { JihadCoreModule } from '@/lib/wasm/types'

function moduleWithFingerprint(value: string): JihadCoreModule {
  return {
    physicsBuildFingerprint: () => value,
  } as unknown as JihadCoreModule
}

describe('browser physics WASM freshness contract', () => {
  it('accepts the module built from the expected C++ source', () => {
    expect(() =>
      assertWasmBuildFingerprint(
        moduleWithFingerprint(EXPECTED_WASM_SOURCE_FINGERPRINT),
      ),
    ).not.toThrow()
  })

  it('rejects a module without the embedded source fingerprint', () => {
    expect(() =>
      assertWasmBuildFingerprint({} as JihadCoreModule),
    ).toThrow(/stale.*physicsBuildFingerprint/i)
  })

  it('rejects a module built from different physics source', () => {
    expect(() =>
      assertWasmBuildFingerprint(moduleWithFingerprint('0'.repeat(64))),
    ).toThrow(/module\/source mismatch/i)
  })
})
