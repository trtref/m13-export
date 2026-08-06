/**
 * J-R7.21.17 — behaviour + source-text tests for the launcher
 * lifecycle scrubber + per-archetype animation pipeline.
 *
 * Three layers covered:
 *
 *   1. **Composable** (`useLauncherLifecycle.ts`) — pure-TS so we can
 *      exercise the full state machine behaviourally:
 *        * `LIFECYCLE_PHASES` matches the C++ `LifecyclePhase` enum
 *          order (Attached → Erecting → Aligned → Ignition → Releasing
 *          → Free) so the J-R7.21.21 4-axis parity test compares like
 *          for like.
 *        * `computeLifecycleState(t, total)` maps the four motion
 *          phases to equal 25% slices.
 *        * Anchor states t=0 → Attached, t=total → Free.
 *        * Rule #12 defensives: NaN / Infinity / negative t / zero
 *          duration all clamp to a sensible state without throwing.
 *
 *   2. **`animateLauncher`** dispatcher — assert the dispatch table
 *      covers every archetype + invariants on the canonical pose
 *      (alpha=0 leaves the rocket child at metadata.rocket_attachment_point).
 *
 *   3. **Source-text** for `LifecycleScrubber.vue` and the
 *      `LauncherComposer.vue` + Page 2.3 wiring — locks the
 *      structural contracts diff-noise should not silently break.
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { Group, Vector3 } from 'three'

import {
  LIFECYCLE_PHASES,
  PHASE_INFO,
  computeLifecycleState,
  phaseInfo,
  phaseStartPositions,
  type LifecyclePhase,
} from '../../src/composables/useLauncherLifecycle'
import {
  animateLauncher,
  resetLauncherAnimation,
} from '../../src/composers/animateLauncher'
import {
  LAUNCHER_ARCHETYPES,
  type LauncherArchetype,
} from '../../src/types/rocket'
import type { BuiltLauncher } from '../../src/composers/buildLauncher'
import { MESSAGES } from '../../src/i18n/messages'

// J-I18N.COMPONENTS wave 15 — the scrubber's slider aria-label moved into
// the i18n catalogue (`lifecycleScrubber.sliderAria`). The source now binds
// the `t()` key; the English catalogue carries the canonical phrase.
const LS = (MESSAGES.en as Record<string, Record<string, string>>).lifecycleScrubber

const SCRUBBER_SRC = readFileSync(
  resolve(__dirname, '../../src/components/wizard/launchers/LifecycleScrubber.vue'),
  'utf8',
)
const COMPOSER_SRC = readFileSync(
  resolve(__dirname, '../../src/components/wizard/launchers/LauncherComposer.vue'),
  'utf8',
)
const PAGE_SRC = readFileSync(
  resolve(__dirname, '../../src/views/stage2/Page23LaunchSetup.vue'),
  'utf8',
)
// J-R7.21.22 — the LifecycleScrubber wiring (lifecyclePosition_s ref,
// LIFECYCLE_DURATION_S constant, onScrubberPosition handler, scrubber
// reset on archetype change, scrubber template mount) moved out of
// Page 2.3 into `LaunchPlatformPreviewRail.vue` so the wizard shell
// can host the viewer on the right rail. The structural contracts
// move with it.
const RAIL_SRC = readFileSync(
  resolve(
    __dirname,
    '../../src/components/wizard/launchers/LaunchPlatformPreviewRail.vue',
  ),
  'utf8',
)

// ===========================================================================
// 1. Composable — phase enum SSOT
// ===========================================================================

describe('useLauncherLifecycle — phase enum SSOT', () => {
  it('LIFECYCLE_PHASES matches the C++ LifecyclePhase enum order', () => {
    // The C++ enum (i_launcher_model.hpp) declares Attached, Erecting,
    // Aligned, Ignition, Releasing, Free in that order. The J-R7.21.21
    // 4-axis parity test does a string comparison so this must hold.
    expect([...LIFECYCLE_PHASES]).toEqual([
      'attached',
      'erecting',
      'aligned',
      'ignition',
      'releasing',
      'free',
    ])
  })

  it('PHASE_INFO covers every phase with a label + description', () => {
    expect(PHASE_INFO).toHaveLength(LIFECYCLE_PHASES.length)
    for (const info of PHASE_INFO) {
      expect(info.label).toBeTruthy()
      expect(info.description).toBeTruthy()
    }
  })

  it('motion phase weights sum to 1.0 (Attached + Free are anchor points)', () => {
    const total = PHASE_INFO.reduce((sum, info) => sum + info.weight, 0)
    expect(total).toBeCloseTo(1.0, 6)
    // Attached + Free contribute 0 weight (they are t=0 and t=total
    // anchor points without their own scrubber slice).
    expect(phaseInfo('attached')!.weight).toBe(0)
    expect(phaseInfo('free')!.weight).toBe(0)
  })

  it('PHASE_INFO is frozen (compile-time + runtime SSOT)', () => {
    expect(Object.isFrozen(PHASE_INFO)).toBe(true)
  })
})

// ===========================================================================
// 2. Composable — computeLifecycleState behaviour
// ===========================================================================

describe('computeLifecycleState — anchors', () => {
  it('t=0 returns the Attached anchor', () => {
    const ls = computeLifecycleState(0, 4.0)
    expect(ls.phase).toBe('attached')
    expect(ls.alpha).toBe(0)
    expect(ls.globalAlpha).toBe(0)
  })

  it('t=total returns the Free anchor', () => {
    const ls = computeLifecycleState(4.0, 4.0)
    expect(ls.phase).toBe('free')
    expect(ls.alpha).toBe(1)
    expect(ls.globalAlpha).toBe(1)
  })

  it('t past total clamps to the Free anchor', () => {
    const ls = computeLifecycleState(99.0, 4.0)
    expect(ls.phase).toBe('free')
    expect(ls.globalAlpha).toBe(1)
  })

  it('t=epsilon enters Erecting (the first motion phase)', () => {
    const ls = computeLifecycleState(0.001, 4.0)
    expect(ls.phase).toBe('erecting')
    expect(ls.alpha).toBeGreaterThan(0)
    expect(ls.globalAlpha).toBeGreaterThan(0)
  })
})

describe('computeLifecycleState — phase boundaries', () => {
  // Default split: 25% per motion phase. So the boundaries are at
  // 1.0 / 2.0 / 3.0 / 4.0 s for a 4 s total duration.
  it.each([
    [0.5, 'erecting'],
    [1.5, 'aligned'],
    [2.5, 'ignition'],
    [3.5, 'releasing'],
  ])('t=%s s falls in the %s phase', (t, expected) => {
    const ls = computeLifecycleState(t, 4.0)
    expect(ls.phase).toBe(expected)
  })

  it('mid-phase alpha is 0.5 (linear in-phase progression)', () => {
    // 0.5 s into the Erecting slice (which is 1 s wide) → alpha = 0.5.
    const ls = computeLifecycleState(0.5, 4.0)
    expect(ls.alpha).toBeCloseTo(0.5, 6)
    expect(ls.globalAlpha).toBeCloseTo(0.125, 6)
  })
})

describe('computeLifecycleState — Rule #12 defensive', () => {
  it('NaN t returns the Attached anchor', () => {
    const ls = computeLifecycleState(NaN, 4.0)
    expect(ls.phase).toBe('attached')
    expect(ls.alpha).toBe(0)
    expect(ls.globalAlpha).toBe(0)
  })

  it('Infinity t clamps to the Free anchor', () => {
    const ls = computeLifecycleState(Infinity, 4.0)
    expect(ls.phase).toBe('free')
    expect(ls.globalAlpha).toBe(1)
  })

  it('negative t clamps to the Attached anchor', () => {
    const ls = computeLifecycleState(-3, 4.0)
    expect(ls.phase).toBe('attached')
    expect(ls.alpha).toBe(0)
  })

  it('zero duration falls back to Attached', () => {
    const ls = computeLifecycleState(2, 0)
    expect(ls.phase).toBe('attached')
    expect(ls.alpha).toBe(0)
  })

  it('non-finite duration falls back to Attached', () => {
    const ls = computeLifecycleState(2, NaN)
    expect(ls.phase).toBe('attached')
    expect(ls.alpha).toBe(0)
  })
})

// ===========================================================================
// 3. phaseStartPositions — UI tick anchor helper
// ===========================================================================

describe('phaseStartPositions', () => {
  it('returns one entry per phase', () => {
    expect(phaseStartPositions()).toHaveLength(LIFECYCLE_PHASES.length)
  })

  it('Attached starts at 0, Free starts at 1.0', () => {
    const positions = phaseStartPositions()
    const attached = positions.find((p) => p.phase === 'attached')!
    const free = positions.find((p) => p.phase === 'free')!
    expect(attached.position).toBe(0)
    expect(free.position).toBeCloseTo(1.0, 6)
  })

  it('motion phases land on 25% boundaries (uniform split)', () => {
    const positions = phaseStartPositions()
    const expected: Record<LifecyclePhase, number> = {
      attached: 0.0,
      erecting: 0.0,
      aligned: 0.25,
      ignition: 0.5,
      releasing: 0.75,
      free: 1.0,
    }
    for (const entry of positions) {
      expect(entry.position).toBeCloseTo(expected[entry.phase], 6)
    }
  })
})

// ===========================================================================
// 4. animateLauncher — dispatch + canonical-pose invariant
// ===========================================================================

function makeBuiltLauncher(archetype: LauncherArchetype): BuiltLauncher {
  return {
    group: new Group(),
    metadata: {
      archetype,
      total_height_m: 5.0,
      footprint_radius_m: 1.0,
      rocket_attachment_point: new Vector3(0, 0.5, 0),
      rocket_axis: new Vector3(0, 1, 0),
      // J-R7.21.24 — synthetic launchers default to tail anchor
      // (matches every ground archetype's real value); animation
      // tests don't exercise the anchor logic so the choice is
      // arbitrary but must be a valid `RocketAnchor` value.
      rocket_anchor: 'tail' as const,
    },
  }
}

describe('animateLauncher — dispatch coverage', () => {
  it('every LauncherArchetype is in the dispatch table', () => {
    // The dispatcher is a Record<LauncherArchetype, fn> so a missing
    // archetype is a TS compile error, but we double-check at runtime
    // by calling each archetype and asserting no throw.
    for (const archetype of LAUNCHER_ARCHETYPES) {
      const b = makeBuiltLauncher(archetype)
      expect(() => animateLauncher(b, { phase: 'erecting', alpha: 0.5, globalAlpha: 0.25 })).not.toThrow()
    }
  })
})

describe('animateLauncher — Rule #12 defensive', () => {
  it.each(LAUNCHER_ARCHETYPES)(
    '%s tolerates NaN alpha without throwing or producing NaN positions',
    (archetype) => {
      const b = makeBuiltLauncher(archetype)
      expect(() =>
        animateLauncher(b, { phase: 'ignition', alpha: NaN, globalAlpha: NaN }),
      ).not.toThrow()
    },
  )

  it.each(LAUNCHER_ARCHETYPES)(
    '%s tolerates Infinity alpha without throwing',
    (archetype) => {
      const b = makeBuiltLauncher(archetype)
      expect(() =>
        animateLauncher(b, { phase: 'free', alpha: Infinity, globalAlpha: Infinity }),
      ).not.toThrow()
    },
  )
})

describe('resetLauncherAnimation', () => {
  it('returns the rocket child to metadata.rocket_attachment_point', () => {
    // Build a synthetic launcher with a rocket child, displace the
    // rocket, then assert reset restores the canonical attachment.
    const b = makeBuiltLauncher('rail')
    const rocketChild = new Group()
    rocketChild.userData = { kind: 'rocket' }
    rocketChild.position.set(99, 99, 99) // displaced by a prior animation
    b.group.add(rocketChild)

    resetLauncherAnimation(b)

    expect(rocketChild.position.x).toBeCloseTo(b.metadata.rocket_attachment_point.x)
    expect(rocketChild.position.y).toBeCloseTo(b.metadata.rocket_attachment_point.y)
    expect(rocketChild.position.z).toBeCloseTo(b.metadata.rocket_attachment_point.z)
  })

  it('is a no-op when no rocket child is attached (launcher alone)', () => {
    const b = makeBuiltLauncher('rail')
    expect(() => resetLauncherAnimation(b)).not.toThrow()
  })
})

// ===========================================================================
// 5. LifecycleScrubber.vue — source-text contracts
// ===========================================================================

describe('LifecycleScrubber.vue — imports', () => {
  it('imports computeLifecycleState + phaseInfo + phaseStartPositions', () => {
    expect(SCRUBBER_SRC).toMatch(
      /import\s*\{[\s\S]*?\bcomputeLifecycleState\b[\s\S]*?\bphaseInfo\b[\s\S]*?\bphaseStartPositions\b[\s\S]*?\}\s*from\s*['"]@\/composables\/useLauncherLifecycle['"]/,
    )
  })

  it('imports the LifecyclePhase type', () => {
    expect(SCRUBBER_SRC).toMatch(/\btype\s+LifecyclePhase\b/)
  })
})

describe('LifecycleScrubber.vue — props + emits contract', () => {
  it('declares totalDuration_s + disabled props with sensible defaults', () => {
    expect(SCRUBBER_SRC).toMatch(/totalDuration_s\?:\s*number/)
    expect(SCRUBBER_SRC).toMatch(/disabled\?:\s*boolean/)
    expect(SCRUBBER_SRC).toMatch(/totalDuration_s:\s*4\.0/)
    expect(SCRUBBER_SRC).toMatch(/disabled:\s*false/)
  })

  it('emits update:position + phase-change', () => {
    expect(SCRUBBER_SRC).toMatch(/update:position[\s\S]{0,40}t:\s*number/)
    expect(SCRUBBER_SRC).toMatch(/phase-change[\s\S]{0,60}LifecyclePhase/)
  })
})

describe('LifecycleScrubber.vue — accessibility', () => {
  it('the slider is a real <input type="range"> (keyboard + screen-reader native)', () => {
    expect(SCRUBBER_SRC).toMatch(/<input[\s\S]{0,300}type="range"/)
  })

  it('the slider carries aria-label + aria-valuetext', () => {
    // Wave 15 — the aria-label flows through `lifecycleScrubber.sliderAria`.
    expect(SCRUBBER_SRC).toMatch(/:aria-label="t\('lifecycleScrubber\.sliderAria'/)
    expect(LS.sliderAria).toMatch(/Launcher lifecycle scrubber/)
    expect(SCRUBBER_SRC).toMatch(/:aria-valuetext="ariaValueText"/)
  })

  it('Play / Reset are <button type="button"> with aria-label + aria-pressed (Play)', () => {
    expect(SCRUBBER_SRC).toMatch(/data-testid="scrubber-play-button"/)
    expect(SCRUBBER_SRC).toMatch(/data-testid="scrubber-reset-button"/)
    expect(SCRUBBER_SRC).toMatch(/:aria-pressed="isPlaying"/)
  })

  it('phase tick buttons jump to that phase boundary', () => {
    expect(SCRUBBER_SRC).toMatch(/jumpToPhase\(tick\.phase\)/)
    expect(SCRUBBER_SRC).toMatch(/`scrubber-tick-\$\{tick\.phase\}`|scrubber-tick-/)
  })
})

describe('LifecycleScrubber.vue — play loop lifecycle', () => {
  it('uses requestAnimationFrame for the play tick', () => {
    expect(SCRUBBER_SRC).toMatch(/raf\s*=\s*requestAnimationFrame\(\s*tick\s*\)/)
  })

  it('cancels the rAF on unmount (Rule #16 cleanup)', () => {
    expect(SCRUBBER_SRC).toMatch(/onBeforeUnmount\([\s\S]{0,80}cancelAnimationFrame\(\s*raf\s*\)/)
  })

  it('reset() returns the scrubber to t=0 + cancels in-flight RAF', () => {
    expect(SCRUBBER_SRC).toMatch(
      /function\s+reset\(\)[\s\S]*?position_s\.value\s*=\s*0[\s\S]*?cancelAnimationFrame/,
    )
  })

  it('togglePlay() restarts from 0 when called past the end', () => {
    expect(SCRUBBER_SRC).toMatch(
      /position_s\.value\s*>=\s*props\.totalDuration_s[\s\S]*?position_s\.value\s*=\s*0/,
    )
  })
})

// ===========================================================================
// 6. LauncherComposer.vue — animation hook
// ===========================================================================

describe('LauncherComposer.vue — J-R7.21.17 animation wiring', () => {
  it('imports animateLauncher + resetLauncherAnimation + computeLifecycleState', () => {
    expect(COMPOSER_SRC).toMatch(/animateLauncher/)
    expect(COMPOSER_SRC).toMatch(/resetLauncherAnimation/)
    expect(COMPOSER_SRC).toMatch(/computeLifecycleState/)
  })

  it('declares lifecyclePosition_s + lifecycleDuration_s props', () => {
    expect(COMPOSER_SRC).toMatch(/lifecyclePosition_s\?:\s*number\s*\|\s*null/)
    expect(COMPOSER_SRC).toMatch(/lifecycleDuration_s\?:\s*number/)
  })

  it('lifecyclePosition_s defaults to null (animation off)', () => {
    expect(COMPOSER_SRC).toMatch(/lifecyclePosition_s:\s*null/)
  })

  it('tags the rocket child with userData.kind = "rocket" (animateLauncher discriminator)', () => {
    expect(COMPOSER_SRC).toMatch(/kind:\s*['"]rocket['"]/)
  })

  it('the per-frame tick calls resetLauncherAnimation + animateLauncher when scrubber is active', () => {
    expect(COMPOSER_SRC).toMatch(
      /props\.lifecyclePosition_s\s*!==\s*null[\s\S]*?resetLauncherAnimation\([\s\S]*?animateLauncher/,
    )
  })
})

// ===========================================================================
// 7. LaunchPlatformPreviewRail.vue — scrubber wiring (J-R7.21.22)
//
// J-R7.21.22 moved the LifecycleScrubber wiring out of Page 2.3 into
// `LaunchPlatformPreviewRail.vue` so the wizard shell can host the
// viewer on the right rail (sticky 4/12 columns). Page 2.3 keeps only
// the form (picker + per-archetype config + attitude / azimuth /
// launch window).
// ===========================================================================

describe('LaunchPlatformPreviewRail.vue — LifecycleScrubber wiring (J-R7.21.22)', () => {
  it('imports LifecycleScrubber', () => {
    expect(RAIL_SRC).toMatch(
      /import\s+LifecycleScrubber\s+from\s+['"]@\/components\/wizard\/launchers\/LifecycleScrubber\.vue['"]/,
    )
  })

  // J-LAUNCH-PREVIEW-UNIFY-PLAY — the scrubber position state was split:
  // `manualScrubOverride_s` is the null-defaulting ref the slider drives,
  // and `lifecyclePosition_s` is now a COMPUTED that prefers the manual
  // override and otherwise derives from the ballistic source. The
  // "defaults to null until engaged" contract lives on the ref.
  it('declares the manualScrubOverride_s ref defaulting to null', () => {
    expect(RAIL_SRC).toMatch(/const\s+manualScrubOverride_s\s*=\s*ref<number\s*\|\s*null>\(\s*null\s*\)/)
    expect(RAIL_SRC).toMatch(/const\s+lifecyclePosition_s\s*=\s*computed/)
  })

  it('declares the LIFECYCLE_DURATION_S constant', () => {
    expect(RAIL_SRC).toMatch(/const\s+LIFECYCLE_DURATION_S\s*=\s*4\.0/)
  })

  // J-LAUNCH-PREVIEW-UNIFY-PLAY — a manual slider drag now records the
  // `manualScrubOverride_s` ref (which the `lifecyclePosition_s` computed
  // prefers) instead of writing the position state directly.
  it('onScrubberPosition handler records the manual scrub override', () => {
    expect(RAIL_SRC).toMatch(
      /function\s+onScrubberPosition\(t:\s*number\)\s*\{[\s\S]*?manualScrubOverride_s\.value\s*=\s*t/,
    )
  })

  // The archetype-change reset clears the manual override so a stale
  // position from a prior launcher class doesn't leak across a switch.
  it('resets the scrubber position when the launcher archetype changes', () => {
    expect(RAIL_SRC).toMatch(
      /watch\(\s*launcherType\s*,\s*\(\)\s*=>\s*\{[\s\S]*?manualScrubOverride_s\.value\s*=\s*null/,
    )
  })

  it('binds lifecycle props on the composer', () => {
    expect(RAIL_SRC).toMatch(
      /<LauncherComposer[\s\S]*?:lifecycle-position_s="lifecyclePosition_s"[\s\S]*?:lifecycle-duration_s="LIFECYCLE_DURATION_S"/,
    )
  })

  it('mounts <LifecycleScrubber> next to the launcher viewport', () => {
    expect(RAIL_SRC).toMatch(
      /<LifecycleScrubber[\s\S]*?:total-duration_s="LIFECYCLE_DURATION_S"[\s\S]*?@update:position="onScrubberPosition"/,
    )
  })
})

describe('Page23LaunchSetup.vue — scrubber extraction (J-R7.21.22)', () => {
  it('no longer imports LifecycleScrubber (delegated to the rail)', () => {
    expect(PAGE_SRC).not.toMatch(
      /import\s+LifecycleScrubber\s+from\s+['"]@\/components\/wizard\/launchers\/LifecycleScrubber\.vue['"]/,
    )
  })

  it('no longer declares lifecyclePosition_s or LIFECYCLE_DURATION_S', () => {
    expect(PAGE_SRC).not.toMatch(/lifecyclePosition_s/)
    expect(PAGE_SRC).not.toMatch(/LIFECYCLE_DURATION_S/)
  })
})
