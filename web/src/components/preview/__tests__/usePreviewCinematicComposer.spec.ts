// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5E -- source-level contract for PreviewCinematic composer host.

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

const WEB_ROOT = resolve(__dirname, '..', '..', '..')
const SRC = readFileSync(
  resolve(WEB_ROOT, 'components/preview/usePreviewCinematicComposer.ts'),
  'utf-8',
)

describe('usePreviewCinematicComposer', () => {
  it('centralizes renderer configuration and BuiltComposer ownership', () => {
    expect(SRC).toMatch(/configureRenderer as configureThreeRenderer/)
    expect(SRC).toMatch(/type BuiltComposer/)
    expect(SRC).toMatch(/let builtComposer: BuiltComposer \| null = null/)
    expect(SRC).toMatch(/configureThreeRenderer\(renderer, \{ exposure: 1\.05 \}\)/)
  })

  it('rebuilds the cinema post-processing pipeline from current getters', () => {
    expect(SRC).toMatch(/builtComposer\?\.dispose\(\)/)
    expect(SRC).toMatch(/builtComposer = buildComposer\(\{/)
    expect(SRC).toMatch(/quality,\s*\n\s*bloomStrength: 0\.32,\s*\n\s*bloomThreshold: 0\.92/)
    expect(SRC).toMatch(/motionBlur: quality === 'ultra' \|\| quality === 'high'/)
  })

  it('inserts HeatShimmer before the output pass on high and ultra quality', () => {
    expect(SRC).toMatch(/const heatShimmer = options\.heatShimmer\(\)/)
    expect(SRC).toMatch(/quality === 'ultra' \|\| quality === 'high'/)
    expect(SRC).toMatch(/const passes = builtComposer\.composer\.passes/)
    expect(SRC).toMatch(/const outputIdx = passes\.length - 1/)
    expect(SRC).toMatch(/builtComposer\.composer\.insertPass\(heatShimmer\.pass, outputIdx\)/)
  })

  it('owns composer resize, render, disposal, and readiness checks', () => {
    expect(SRC).toMatch(/renderer\.setSize\(dimensions\.width, dimensions\.height, false\)/)
    expect(SRC).toMatch(/builtComposer\?\.setSize\(dimensions\.width, dimensions\.height\)/)
    expect(SRC).toMatch(/camera\.aspect = dimensions\.width \/ dimensions\.height/)
    expect(SRC).toMatch(/camera\.updateProjectionMatrix\(\)/)
    expect(SRC).toMatch(/builtComposer\?\.composer\.render\(\)/)
    expect(SRC).toMatch(/builtComposer\?\.dispose\(\)/)
    expect(SRC).toMatch(/builtComposer = null/)
    expect(SRC).toMatch(/return builtComposer != null/)
  })
})
