/**
 * R7.35.1 Phase A — RocketComposer HDR wiring regression guard.
 *
 * Source-text contract test (vue-test-utils not wired here — see
 * `propulsion_composer.spec.ts` for the established source-text
 * pattern). Locks the contracts that any refactor would silently
 * break:
 *
 *   1. RocketComposer routes its lighting through the canonical
 *      `applyEnvironment` helper from `lib/three/lighting/hdrEnvironments`.
 *   2. RocketComposer does NOT re-instantiate `RoomEnvironment`
 *      inline (regression guard — Rule #15 root-cause discipline:
 *      the duplicated PMREM+RoomEnvironment block was deleted in
 *      Phase A and must not creep back).
 *   3. The async `ApplyEnvironmentResult` is disposed on unmount so
 *      its PMREM-generated cube texture frees GPU memory.
 *
 * @req SR-UX-070
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const here = dirname(fileURLToPath(import.meta.url))

const source = readFileSync(
  resolve(here, '..', 'RocketComposer.vue'),
  'utf-8',
)

describe('RocketComposer HDR wiring (R7.35.1 Phase A)', () => {
  it('routes lighting through the canonical applyEnvironment helper', () => {
    expect(source).toContain("from '../lib/three/lighting/hdrEnvironments'")
    expect(source).toMatch(/applyEnvironment\s*\(\s*scene\s*,\s*['"]studio['"]/)
  })

  it('does not re-instantiate RoomEnvironment inline (regression guard)', () => {
    expect(source).not.toContain('new RoomEnvironment()')
  })

  it('disposes the environment result on unmount', () => {
    expect(source).toMatch(/envResult\s*\?\.\s*dispose\s*\(\s*\)/)
  })

  it('imports ApplyEnvironmentResult as a type-only import', () => {
    expect(source).toMatch(/type\s+ApplyEnvironmentResult/)
  })

  it('no longer imports RoomEnvironment from three/examples', () => {
    expect(source).not.toMatch(/from\s+['"]three\/examples\/jsm\/environments\/RoomEnvironment\.js['"]/)
  })
})
