// SPDX-License-Identifier: Apache-2.0
//
// J-R7.21.21-F8 — launcher lifecycle scrubber is archetype-aware.
//
// Pre-fix the scrubber rendered the full TEL-shaped 6-phase set for EVERY
// archetype, so a `tube` (which never erects or aligns) still showed
// Erecting/Aligned readouts + tick marks. The mesh animation was already
// per-archetype (animateLauncher DISPATCH); this pins the PHASE LABELS to the
// archetype's actual lifecycle subset (Finding #6 of the Page 2.3 Rule #31
// deep inspection — cosmetic accuracy).
//
// @req SR-LAUNCH-3D-003 Rule #31
import { describe, expect, it } from 'vitest'

import {
  LIFECYCLE_PHASES,
  computeLifecycleState,
  phaseStartPositions,
  phasesForArchetype,
  type LifecyclePhase,
} from '@/composables/useLauncherLifecycle'
import { LAUNCHER_ARCHETYPES, type LauncherArchetype } from '@/types/rocket'

const DUR = 4.0

function sweepPhases(archetype: LauncherArchetype, steps = 200): Set<LifecyclePhase> {
  const phases = phasesForArchetype(archetype)
  const seen = new Set<LifecyclePhase>()
  for (let i = 0; i <= steps; i++) {
    const t = (i / steps) * DUR
    seen.add(computeLifecycleState(t, DUR, phases).phase)
  }
  return seen
}

describe('phasesForArchetype — per-archetype lifecycle subset (F8)', () => {
  it('maps all 10 archetypes to a non-empty subset', () => {
    for (const a of LAUNCHER_ARCHETYPES) {
      expect(phasesForArchetype(a).length).toBeGreaterThan(0)
    }
  })

  it('null archetype → the full 6-phase superset', () => {
    expect(phasesForArchetype(null)).toEqual(LIFECYCLE_PHASES)
  })

  it('every subset is an in-order subsequence of LIFECYCLE_PHASES with attached+free anchors', () => {
    for (const a of LAUNCHER_ARCHETYPES) {
      const sub = phasesForArchetype(a)
      const idx = sub.map((p) => LIFECYCLE_PHASES.indexOf(p))
      expect(idx.every((i) => i >= 0)).toBe(true) // all valid phases
      expect(idx).toEqual([...idx].sort((x, y) => x - y)) // monotonic = in-order
      expect(sub).toContain('attached')
      expect(sub).toContain('free')
    }
  })

  it('erecting only for tel + silo; aligned only for tel + tower (mirrors C++ schema fields)', () => {
    for (const a of LAUNCHER_ARCHETYPES) {
      const sub = phasesForArchetype(a)
      expect(sub.includes('erecting')).toBe(a === 'tel' || a === 'silo')
      expect(sub.includes('aligned')).toBe(a === 'tel' || a === 'tower')
    }
  })
})

describe('computeLifecycleState — archetype-aware (F8)', () => {
  it('tube never shows erecting/aligned across a full scrub (the founding bug)', () => {
    const seen = sweepPhases('tube')
    expect(seen.has('erecting')).toBe(false)
    expect(seen.has('aligned')).toBe(false)
    expect(seen.has('ignition')).toBe(true)
    expect(seen.has('releasing')).toBe(true)
  })

  it('tel reaches all 6 phases across a full scrub', () => {
    const seen = sweepPhases('tel')
    for (const p of LIFECYCLE_PHASES) expect(seen.has(p)).toBe(true)
  })

  it('silo shows erecting but not aligned', () => {
    const seen = sweepPhases('silo')
    expect(seen.has('erecting')).toBe(true)
    expect(seen.has('aligned')).toBe(false)
  })

  it('tower shows aligned but not erecting', () => {
    const seen = sweepPhases('tower')
    expect(seen.has('aligned')).toBe(true)
    expect(seen.has('erecting')).toBe(false)
  })

  it('free_body only ever shows attached / free', () => {
    const seen = sweepPhases('free_body')
    expect([...seen].sort()).toEqual(['attached', 'free'])
  })

  it('default (no phases arg) is unchanged — 4 uniform motion phases at 0.25 each', () => {
    // Backward-compat: full set, dur=4 ⇒ erecting [0,1), aligned [1,2),
    // ignition [2,3), releasing [3,4). Identical to the pre-F8 fixed weights.
    expect(computeLifecycleState(0, DUR).phase).toBe('attached')
    expect(computeLifecycleState(0.5, DUR).phase).toBe('erecting')
    expect(computeLifecycleState(1.5, DUR).phase).toBe('aligned')
    expect(computeLifecycleState(2.5, DUR).phase).toBe('ignition')
    expect(computeLifecycleState(3.5, DUR).phase).toBe('releasing')
    expect(computeLifecycleState(DUR, DUR).phase).toBe('free')
  })

  it('tube splits the budget 50/50 across ignition + releasing', () => {
    const tube = phasesForArchetype('tube')
    expect(computeLifecycleState(1.0, DUR, tube).phase).toBe('ignition') // [0,2)
    expect(computeLifecycleState(3.0, DUR, tube).phase).toBe('releasing') // [2,4)
  })
})

describe('phaseStartPositions — archetype-aware (F8)', () => {
  it('tube interior ticks omit erecting/aligned (only releasing remains)', () => {
    const tube = phasesForArchetype('tube')
    const interior = phaseStartPositions(tube).filter(
      (e) => e.position > 0 && e.position < 1,
    )
    expect(interior.map((e) => e.phase)).toEqual(['releasing'])
  })

  it('default keeps the original interior ticks (aligned / ignition / releasing)', () => {
    const interior = phaseStartPositions().filter(
      (e) => e.position > 0 && e.position < 1,
    )
    expect(interior.map((e) => e.phase)).toEqual(['aligned', 'ignition', 'releasing'])
  })
})
