// SPDX-License-Identifier: Apache-2.0
// web/src/lib/__tests__/stageEventDetection.spec.ts
//
// Rule #91 — Multi-Stage Event Preservation Discipline unit tests.
// Founded J-EXPERT-D7.RULE91 (2026-06-05).
//
// `stageEventDetection.ts` is the pure heuristic detector that walks a
// snapshot stream and flags every stage transition (ignition / burnout
// / separation / thrust-step) so the downsampler
// (`RequiredSampleIndices.stageEvents`) keeps those samples through
// the 10 K-cap stride. Pre-Rule-91 a multi-stage ZO_n stage-2
// ignition spike (0 → 80 kN in one tick) would disappear into a
// stride boundary; F-EXPERT-D7 catastrophic misleading-analysis case.
//
// This suite locks every detection rule, every default threshold, the
// edge cases (empty / single sample / monotone mass / no thrust /
// thrust never crosses the deadband), and the convenience extractor.

import { describe, expect, it } from 'vitest'
import type { SnapshotOut } from '@/api/sim'
import {
  IGNITION_OFF_THRUST_N,
  IGNITION_ON_THRUST_N,
  SEPARATION_MASS_DROP_RATIO,
  THRUST_DROP_FACTOR,
  detectStageEvents,
  stageEventIndices,
} from '@/lib/stageEventDetection'

/**
 * Build a SnapshotOut with the 2 fields the detector reads + the
 * minimum-viable defaults for the others. The detector reads ONLY
 * `mass` + `thrust` + `t`; everything else is unused — set to 0 / [].
 */
function snap(
  t: number,
  mass: number,
  thrust: number,
  overrides: Partial<SnapshotOut> = {},
): SnapshotOut {
  return {
    t,
    pos_ned: [0, 0, 0],
    vel_ned: [0, 0, 0],
    gravity_ned_m_s2: [0, 0, 9.80665],
    quat: [1, 0, 0, 0],
    omega_body: [0, 0, 0],
    mass,
    altitude: 0,
    mach: 0,
    dynamic_pressure: 0,
    thrust,
    motor_on: thrust > 0,
    flight_phase: 0,
    fin_deflections: [],
    ...overrides,
    drag_force_n: overrides.drag_force_n ?? 0,
  }
}

describe('Rule #91 — detectStageEvents edge cases', () => {
  it('returns an empty array on empty input', () => {
    expect(detectStageEvents([])).toEqual([])
  })

  it('returns an empty array on a single sample (no edges to detect)', () => {
    expect(detectStageEvents([snap(0, 100, 0)])).toEqual([])
  })

  it('returns an empty array on a strictly-monotone mass + zero thrust run', () => {
    // No edges anywhere — pure ballistic glide / no motor.
    const samples = [
      snap(0, 100, 0),
      snap(0.1, 99.99, 0),
      snap(0.2, 99.98, 0),
      snap(0.3, 99.97, 0),
    ]
    expect(detectStageEvents(samples)).toEqual([])
  })
})

describe('Rule #91 — ignition + burnout edge detection', () => {
  it('flags an ignition where thrust crosses the on-threshold', () => {
    const samples = [
      snap(0, 100, 0), // motor off (< OFF threshold)
      snap(0.1, 100, IGNITION_ON_THRUST_N + 1), // motor on (> ON)
    ]
    const events = detectStageEvents(samples)
    expect(events).toHaveLength(1)
    expect(events[0].kind).toBe('ignition')
    expect(events[0].sampleIndex).toBe(1)
    expect(events[0].tSec).toBe(0.1)
  })

  it('flags a burnout where thrust drops below the off-threshold', () => {
    const samples = [
      snap(0, 100, IGNITION_ON_THRUST_N + 1),
      snap(0.1, 100, IGNITION_OFF_THRUST_N - 1),
    ]
    const events = detectStageEvents(samples)
    expect(events).toHaveLength(1)
    expect(events[0].kind).toBe('burnout')
  })

  it('does NOT flag a transient deadband crossing (jitter immunity)', () => {
    // Sits in the deadband [OFF, ON]. Neither edge fires because both
    // points stay between the thresholds. This is the founding reason
    // for the deadband — one-sample jitter near 500 N must not mint a
    // spurious event pair.
    const mid = (IGNITION_OFF_THRUST_N + IGNITION_ON_THRUST_N) / 2
    const samples = [
      snap(0, 100, 50),
      snap(0.1, 100, mid),
      snap(0.2, 100, mid + 100),
      snap(0.3, 100, 50),
    ]
    expect(detectStageEvents(samples)).toEqual([])
  })

  it('flags a paired ignition+burnout for a single-stage boost phase', () => {
    const samples = [
      snap(0, 100, 0),
      snap(0.1, 100, 50_000), // ignition
      snap(0.2, 100, 50_000), // burn
      snap(0.3, 100, 50_000), // burn
      snap(0.4, 100, 0), // burnout
    ]
    const events = detectStageEvents(samples)
    expect(events).toHaveLength(2)
    expect(events[0].kind).toBe('ignition')
    expect(events[0].sampleIndex).toBe(1)
    expect(events[1].kind).toBe('burnout')
    expect(events[1].sampleIndex).toBe(4)
  })
})

describe('Rule #91 — separation event (mass discontinuity)', () => {
  it('flags a cold-staging booster jettison (mass drop > 10%)', () => {
    // A 70% mass drop in a single sample step — the canonical
    // cold-staging signature for a 2-stage rocket.
    const samples = [
      snap(0, 850, 80_000), // booster + sustainer, motor on
      snap(0.1, 200, 0), // booster dropped, motor off (coast)
    ]
    const events = detectStageEvents(samples)
    const separations = events.filter((e) => e.kind === 'separation')
    expect(separations).toHaveLength(1)
    expect(separations[0].sampleIndex).toBe(1)
    expect(separations[0].tSec).toBe(0.1)
  })

  it('flags a fairing separation (~10% mass drop is at the threshold)', () => {
    // Just above the SEPARATION_MASS_DROP_RATIO threshold — must
    // still fire (the boundary case is the founding fault's most
    // common variant: small payload-fairing drops).
    const before = 100
    const dropAmount = before * (SEPARATION_MASS_DROP_RATIO + 0.001)
    const samples = [snap(0, before, 0), snap(0.1, before - dropAmount, 0)]
    const events = detectStageEvents(samples)
    expect(events.filter((e) => e.kind === 'separation')).toHaveLength(1)
  })

  it('does NOT flag normal motor mass-flow (~1-2% per sample)', () => {
    // A burning motor sheds propellant gradually — must NOT fire
    // every step (would cap the downsampler with spurious events).
    const samples = [
      snap(0, 100, 50_000),
      snap(0.1, 99, 50_000), // 1% drop — below threshold
      snap(0.2, 98, 50_000), // 1% drop
      snap(0.3, 97, 50_000),
    ]
    expect(detectStageEvents(samples).filter((e) => e.kind === 'separation')).toEqual([])
  })

  it('does NOT flag a mass INCREASE (defensive — no physical event)', () => {
    const samples = [snap(0, 50, 0), snap(0.1, 100, 0)]
    expect(detectStageEvents(samples).filter((e) => e.kind === 'separation')).toEqual([])
  })
})

describe('Rule #91 — in-flight thrust step (dual-thrust SRM idiom)', () => {
  it('flags AIM-9-class boost→sustain transition (50 kN → 8 kN)', () => {
    // Both samples sit ABOVE the on-threshold — neither end of the
    // deadband fires. The thrust-step rule catches the structural
    // change via the drop ratio. The Plotly chart marks this so an
    // operator scrubbing through a dual-thrust burn can SEE the
    // boost→sustain handoff.
    const samples = [
      snap(0, 100, 50_000),
      snap(0.1, 100, 8_000), // 6.25× drop, both > on-threshold
    ]
    const events = detectStageEvents(samples)
    const steps = events.filter((e) => e.kind === 'thrust_step')
    expect(steps).toHaveLength(1)
    expect(steps[0].sampleIndex).toBe(1)
  })

  it('does NOT flag small throttle modulations (< 2× drop)', () => {
    // Smooth throttle reduction — operator-commanded modulation,
    // not a structural stage event. The detector must stay quiet
    // (otherwise it would mark every closed-loop throttle command).
    const samples = [snap(0, 100, 50_000), snap(0.1, 100, 30_000)]
    expect(
      detectStageEvents(samples).filter((e) => e.kind === 'thrust_step'),
    ).toEqual([])
  })

  it('does NOT double-tag a burnout AS a thrust step (else-chain check)', () => {
    // A genuine burnout (above-on → below-off) crosses both
    // discriminators in principle. The detector's `else-if` chain
    // tags it ONLY as a burnout — otherwise the marker count would
    // double for every burnout.
    const samples = [snap(0, 100, 50_000), snap(0.1, 100, 0)]
    const events = detectStageEvents(samples)
    expect(events).toHaveLength(1)
    expect(events[0].kind).toBe('burnout')
  })
})

describe('Rule #91 — full multi-stage rocket reproduction', () => {
  // Synthesise a 2-stage cold-staging ZO_n-class run with REALISTIC
  // per-sample mass loss (sub-1% per 0.1 s tick — well below the 10 %
  // separation threshold) so the detector only flags the structural
  // events, not the burning motor's mass-flow.
  //
  // Event timeline (with the realistic sample stream around each):
  //   i=1  — ignition (stage 1)
  //   i=4  — burnout (stage 1)
  //   i=6  — separation (cold stage, mass 698 → 200)
  //   i=8  — ignition (stage 2)
  //   i=11 — burnout (stage 2)
  //
  // The downsampler integration test then verifies all 5 indices
  // survive the 10 K-cap stride.
  it('flags all 5 stage transitions in a ZO_n-class 2-stage run', () => {
    // Each sample step has < 10 % mass loss from burning (the
    // realistic case at 0.1 s history dt) so the detector does NOT
    // false-positive on propellant flow. The two genuine separations
    // (one absent from this run — single cold-stage only) + the
    // 4 ignition/burnout edges are the structural events.
    const samples: SnapshotOut[] = [
      snap(0.0, 850, 0),
      snap(0.1, 849, 80_000), // i=1 ignition (stage 1)
      snap(2.0, 805, 80_000), // ~5 % drop — burning, below threshold
      snap(4.0, 760, 80_000),
      snap(4.1, 759, 0), // i=4 burnout (stage 1)
      snap(6.0, 759, 0), // coast (no thrust, no mass loss)
      snap(6.1, 200, 0), // i=6 separation (cold stage: 759 → 200)
      snap(7.5, 200, 0),
      snap(7.6, 199, 30_000), // i=8 ignition (stage 2)
      snap(8.5, 185, 30_000), // ~7 % drop / 0.9 s — below threshold
      snap(9.5, 173, 30_000),
      snap(10.5, 162, 30_000),
      snap(11.5, 152, 30_000),
      snap(11.6, 151, 0), // i=13 burnout (stage 2)
      snap(40.0, 151, 0), // apogee + descend
    ]
    const events = detectStageEvents(samples)
    expect(events.map((e) => e.kind)).toEqual([
      'ignition',
      'burnout',
      'separation',
      'ignition',
      'burnout',
    ])
    // The 5 indices the downsampler MUST pin so the chart doesn't
    // turn the booster-separation + stage-2 ignition pair into a
    // smooth ramp through a stride boundary.
    expect(events.map((e) => e.sampleIndex)).toEqual([1, 4, 6, 8, 13])
  })
})

describe('Rule #91 — stageEventIndices extractor', () => {
  it('returns an empty array for no events', () => {
    expect(stageEventIndices([])).toEqual([])
  })

  it('returns sorted + deduplicated indices', () => {
    const events = [
      { kind: 'burnout' as const, sampleIndex: 10, tSec: 1 },
      { kind: 'ignition' as const, sampleIndex: 5, tSec: 0.5 },
      { kind: 'separation' as const, sampleIndex: 10, tSec: 1.0 }, // dup
      { kind: 'ignition' as const, sampleIndex: 3, tSec: 0.3 },
    ]
    expect(stageEventIndices(events)).toEqual([3, 5, 10])
  })
})

describe('Rule #91 — thresholds locked', () => {
  // Pin the thresholds so a future refactor cannot silently widen
  // them (which would let real events fall through the deadband)
  // or tighten them (which would mint spurious events on jitter).
  it('IGNITION_OFF_THRUST_N is 100 N', () => {
    expect(IGNITION_OFF_THRUST_N).toBe(100)
  })

  it('IGNITION_ON_THRUST_N is 1000 N', () => {
    expect(IGNITION_ON_THRUST_N).toBe(1000)
  })

  it('SEPARATION_MASS_DROP_RATIO is 10 %', () => {
    expect(SEPARATION_MASS_DROP_RATIO).toBe(0.1)
  })

  it('THRUST_DROP_FACTOR is 2×', () => {
    expect(THRUST_DROP_FACTOR).toBe(2.0)
  })
})
