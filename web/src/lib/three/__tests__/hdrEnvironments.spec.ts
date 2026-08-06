/**
 * Vitest unit tests for HDR environment loader (R-PBR.A2).
 *
 * The actual `applyEnvironment()` requires a real WebGL context
 * (PMREMGenerator + RoomEnvironment shader compilation) so we test the
 * pure metadata helpers here. End-to-end loading is exercised in the
 * Vue component playground.
 */
import { describe, expect, it } from 'vitest'

import {
  getPresetSpec,
  listEnvironmentPresets,
  type EnvironmentPreset,
} from '../lighting/hdrEnvironments'

describe('hdrEnvironments — listEnvironmentPresets', () => {
  it('returns the 4 documented presets', () => {
    const presets = listEnvironmentPresets()
    expect(presets.sort()).toEqual(['outdoor', 'room', 'space', 'studio'])
  })
})

describe('hdrEnvironments — getPresetSpec', () => {
  it.each([
    ['studio',  '/envs/studio.hdr',  1.0,  false],
    ['outdoor', '/envs/outdoor.hdr', 0.9,  true],
    ['space',   '/envs/space.hdr',   0.4,  true],
    ['room',    null,                1.0,  false],
  ] as const)('preset %s has expected spec', (preset, url, intensity, bg) => {
    const spec = getPresetSpec(preset as EnvironmentPreset)
    expect(spec.url).toBe(url)
    expect(spec.intensity).toBeCloseTo(intensity)
    expect(spec.background).toBe(bg)
  })

  it('throws on unknown preset', () => {
    expect(() =>
      getPresetSpec('nope' as EnvironmentPreset),
    ).toThrow(/unknown environment preset/)
  })

  it('procedural-fallback preset (room) has null url', () => {
    expect(getPresetSpec('room').url).toBeNull()
  })
})
