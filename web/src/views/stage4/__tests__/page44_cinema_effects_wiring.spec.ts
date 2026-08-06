// SPDX-License-Identifier: Apache-2.0
// web/src/views/stage4/__tests__/page44_cinema_effects_wiring.spec.ts
//
// @req SR-UX-070 SR-UX-071 SR-UX-072 SR-UX-073 SR-UX-076
//
// Source-text regression guard for J-R7.35.1 Phase B+C+D wiring on
// Page 4.4 Cinema. Mounting the full component would require a working
// WebGL context (not available in jsdom), so we instead audit the
// `<script>` source to confirm:
//
//   1. The 5 new effects are imported from `@/lib/three/effects`.
//   2. Each is instantiated and added by the shared effects host.
//   3. The effects-frame driver drives each effect from the unified `activeSnapshot`.
//   4. The HeatShimmer ShaderPass is inserted into the composer chain.
//   5. Disposal on unmount delegates to the effects host.
//   6. The legacy `particles.plume` is left dormant (`setEmitting(false)`)
//      so the new ExhaustPlume is the single source of plume rendering.
//
// Rule #15: pure source-text guards prevent the wiring from quietly
// regressing if a future refactor reverts a tick-body update or drops
// a dispose call.

import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const SOURCE = readFileSync(
  resolve(__dirname, '../Page44Cinema.vue'),
  'utf-8',
)
const COMPOSER_SOURCE = readFileSync(
  resolve(__dirname, '../../../components/preview/usePreviewCinematicComposer.ts'),
  'utf-8',
)
const EFFECTS_SOURCE = readFileSync(
  resolve(__dirname, '../../../components/preview/usePreviewCinematicEffectsScene.ts'),
  'utf-8',
)
const EFFECTS_FRAME_SOURCE = readFileSync(
  resolve(__dirname, '../../../components/preview/usePreviewCinematicEffectsFrame.ts'),
  'utf-8',
)

describe('Page44Cinema — R7.35.1 effects wiring', () => {
  // -- Imports -----------------------------------------------------------
  it('imports ExhaustPlume + EngineGlow + SonicCone + HeatShimmer from the canonical barrel', () => {
    expect(EFFECTS_SOURCE).toMatch(
      /from\s+['"]@\/lib\/three\/effects['"]/,
    )
    expect(EFFECTS_SOURCE).toContain('ExhaustPlume')
    expect(EFFECTS_SOURCE).toContain('EngineGlow')
    expect(EFFECTS_SOURCE).toContain('SonicCone')
    expect(EFFECTS_SOURCE).toContain('HeatShimmer')
    expect(EFFECTS_SOURCE).not.toContain('ImpactCircle')
  })

  it('imports the Mach + dynamic-pressure derivations from useSimHud', () => {
    // SR-UX-072 (Mach drives sonic cone) + SR-UX-073 (Q drives shimmer).
    expect(EFFECTS_FRAME_SOURCE).toContain('machNumber as computeMachNumber')
    expect(EFFECTS_FRAME_SOURCE).toContain('dynamicPressurePa as computeDynamicPressurePa')
  })

  it('imports the thrust-curve engine audio synthesizer', () => {
    expect(EFFECTS_SOURCE).toMatch(/from\s+['"]@\/lib\/audio\/engine-thrust-sound['"]/)
    expect(EFFECTS_SOURCE).toContain('EngineThrustSound')
  })

  // -- Instantiation -----------------------------------------------------
  it('instantiates each new effect exactly once and adds it to the scene', () => {
    expect(SOURCE).toMatch(/effectsScene = buildPreviewCinematicEffectsScene\(\{ scene \}\)/)
    expect(EFFECTS_SOURCE).toMatch(/exhaustPlume\s*=\s*buildExhaustPlume\(scene\)/)
    expect(EFFECTS_SOURCE).toMatch(/const engineGlow\s*=\s*new\s+EngineGlow\s*\(/)
    expect(EFFECTS_SOURCE).toMatch(/const sonicCone\s*=\s*new\s+SonicCone\s*\(/)
    expect(EFFECTS_SOURCE).toMatch(/const heatShimmer\s*=\s*new\s+HeatShimmer\s*\(/)
    expect(EFFECTS_SOURCE).toMatch(/const engineThrustSound\s*=\s*new\s+EngineThrustSound\s*\(/)

    expect(EFFECTS_SOURCE).toContain('scene.add(exhaustPlume.points)')
    expect(EFFECTS_SOURCE).toContain('scene.add(engineGlow.group)')
    expect(EFFECTS_SOURCE).toContain('scene.add(sonicCone.mesh)')
  })

  it('does not mount the legacy CinemaParticleSystem plume (SR-UX-070 single source of truth)', () => {
    expect(EFFECTS_SOURCE).toContain('particles.plume.setEmitting(false)')
    expect(EFFECTS_SOURCE).not.toContain('particles.addTo(scene)')
    expect(EFFECTS_SOURCE).toContain('scene.add(particles.dust.mesh)')
    expect(EFFECTS_SOURCE).toContain('scene.add(particles.debris.mesh)')
  })

  // -- Reference values --------------------------------------------------
  it('normalises plume/glow against the run thrust peak, with a fallback reference', () => {
    expect(SOURCE).toMatch(/FALLBACK_PLUME_THRUST_REF_N\s*=\s*\d+/)
    expect(SOURCE).toMatch(/const plumeThrustRefN = computed\(/)
    expect(SOURCE).toMatch(/sample\.thrust/)
    expect(SOURCE).toMatch(/maxThrustN > 0 \? maxThrustN : FALLBACK_PLUME_THRUST_REF_N/)
  })

  it('publishes a fallback rocket length for the plume + cone geometry', () => {
    expect(SOURCE).toMatch(/FALLBACK_ROCKET_LENGTH_M\s*=\s*[\d.]+/)
  })

  // -- Tick loop wiring --------------------------------------------------
  it('drives the plume from snapshot.thrust + altitude per frame', () => {
    expect(SOURCE).toMatch(/effectsFrame\.applyFrame\(\{/)
    expect(EFFECTS_FRAME_SOURCE).toMatch(
      /handles\.exhaustPlume\?\.update\(\s*\n?\s*dt,\s*\n?\s*nozzlePos,\s*\n?\s*nozzleDir,\s*\n?\s*liveSnapshotOrNull,\s*\n?\s*thrustRefN,\s*\n?\s*massAttenuationDryMassKg/,
    )
  })

  it('drives the engine glow from snapshot.thrust per frame', () => {
    expect(EFFECTS_FRAME_SOURCE).toMatch(
      /handles\.engineGlow\?\.update\(\s*nozzlePos,\s*nozzleDir,\s*liveSnapshotOrNull,\s*thrustRefN,\s*nozzleRadiusSceneUnits/,
    )
  })

  it('drives engine audio from the same thrust curve and respects play/mute/crash state', () => {
    expect(EFFECTS_FRAME_SOURCE).toMatch(/handles\.engineThrustSound\?\.update\(activeSnapshot\?\.thrust \?\? 0,\s*thrustRefN/)
    expect(EFFECTS_FRAME_SOURCE).toContain('enabled: soundEnabled && !crashed')
    expect(SOURCE).toContain('soundEnabled: !sound.muted && playing.value')
    expect(SOURCE).toContain('playbackRate: playSpeed.value')
  })

  it('primes and stops engine audio with replay controls', () => {
    expect(SOURCE).toContain('engineThrustSound?.prime(!sound.muted)')
    expect(SOURCE).toMatch(/engineThrustSound\?\.stop\(\)/)
  })

  it('places the nozzle at the rocket tail instead of a fixed centre offset', () => {
    expect(SOURCE).toContain('rocketNozzleExitOffsetM() *')
    expect(SOURCE).toContain('rocketNozzleExitRadiusM() *')
    expect(EFFECTS_FRAME_SOURCE).toContain('NOZZLE_EXIT_CLEARANCE_RADII')
    expect(EFFECTS_FRAME_SOURCE).toMatch(
      /const nozzleOffsetSceneUnits =\s*authoredNozzleExitOffset \+\s*Math\.max\(0, nozzleRadiusSceneUnits\) \* NOZZLE_EXIT_CLEARANCE_RADII/,
    )
    expect(EFFECTS_FRAME_SOURCE).toMatch(/nozzleDir\[0\] \* nozzleOffsetSceneUnits/)
  })

  it('anchors Cesium smoke in launch space so it remains over the pad and path', () => {
    expect(SOURCE).toContain('exhaustWorldAnchorSceneUnits:')
    expect(SOURCE).toContain('activeSnapshot.posNed[0]')
    expect(SOURCE).toContain('-activeSnapshot.posNed[2]')
    expect(EFFECTS_FRAME_SOURCE).toContain('exhaustWorldAnchorSceneUnits,')
  })

  it('advances exhaust in replay time and freezes it while paused', () => {
    expect(SOURCE).toContain(
      'dt: playing.value ? dt * playSpeed.value : 0',
    )
  })

  it('drives the sonic cone from computed Mach number per frame', () => {
    expect(EFFECTS_FRAME_SOURCE).toContain('const mach = computeMachNumber(activeSnapshot)')
    expect(EFFECTS_FRAME_SOURCE).toContain(
      'handles.sonicCone?.update(noseTip, rocketAxis, mach, rocketLengthSceneUnits)',
    )
  })

  it('drives the heat shimmer from dynamic pressure + sim time per frame', () => {
    expect(EFFECTS_FRAME_SOURCE).toContain('const dynamicPressurePa = computeDynamicPressurePa(activeSnapshot)')
    expect(EFFECTS_FRAME_SOURCE).toContain('handles.heatShimmer?.update(dynamicPressurePa, elapsedSec)')
  })

  it('does not fabricate a fixed-radius impact marker from the current vehicle position', () => {
    expect(EFFECTS_SOURCE).not.toContain('ImpactCircle')
    expect(EFFECTS_FRAME_SOURCE).not.toContain('impactCircle')
  })

  it('feeds null to plume + glow during a crash to cut emission (Rule #12)', () => {
    expect(EFFECTS_FRAME_SOURCE).toMatch(/crashed\s*\?\s*null/)
  })

  // -- Composer integration ---------------------------------------------
  it('inserts the HeatShimmer ShaderPass just before the OutputPass on high/ultra quality', () => {
    expect(EFFECTS_SOURCE).toMatch(/const heatShimmer\s*=\s*new\s+HeatShimmer\s*\(/)
    expect(SOURCE).toMatch(/heatShimmer:\s*\(\) => heatShimmer/)
    expect(COMPOSER_SOURCE).toContain('builtComposer.composer.insertPass(heatShimmer.pass')
    expect(COMPOSER_SOURCE).toMatch(/quality\s*===\s*'ultra'\s*\|\|\s*quality\s*===\s*'high'/)
  })

  // -- Disposal ----------------------------------------------------------
  it('disposes every new effect on unmount', () => {
    expect(SOURCE).toMatch(/effectsScene\?\.dispose\(\)/)
    expect(EFFECTS_SOURCE).toMatch(/exhaustPlume\.dispose\s*\(\s*\)/)
    expect(EFFECTS_SOURCE).toMatch(/engineGlow\.dispose\s*\(\s*\)/)
    expect(EFFECTS_SOURCE).toMatch(/sonicCone\.dispose\s*\(\s*\)/)
    expect(EFFECTS_SOURCE).toMatch(/engineThrustSound\.dispose\s*\(\s*\)/)
    expect(SOURCE).toMatch(/engineThrustSound = effectsScene\?\.engineThrustSound \?\? null/)
    // HeatShimmer.pass disposal is handled by composer.dispose(); guard
    // against a future refactor that re-introduces a manual dispose path
    // by asserting the reference is nulled out (cleanup hygiene).
    expect(SOURCE).toMatch(/effectsScene = null[\s\S]{0,80}syncEffectHandles\(\)/)
  })

  // -- Replay reset ------------------------------------------------------
  it('rebuilds the exhaust plume on crash replay so the pool starts empty', () => {
    expect(SOURCE).toContain('exhaustPlume = effectsScene?.resetExhaustPlume() ?? exhaustPlume')
    expect(EFFECTS_SOURCE).toMatch(/exhaustPlume\s*=\s*buildExhaustPlume\(scene\)/g)
    // Should appear twice: once in initial build, once in resetExhaustPlume.
    const matches = EFFECTS_SOURCE.match(/exhaustPlume\s*=\s*buildExhaustPlume\(scene\)/g) ?? []
    expect(matches.length).toBeGreaterThanOrEqual(2)
  })
})
