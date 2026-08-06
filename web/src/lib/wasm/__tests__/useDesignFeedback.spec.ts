// SPDX-License-Identifier: Apache-2.0
//
// useDesignFeedback.spec.ts — race-condition regression coverage.
//
// Locks the contract introduced by J-R7.7.5.10 (Live Design Feedback
// WASM-race fix):
//
//   - When `update(spec, angle)` is called BEFORE the WASM module
//     resolves, the composable MUST stash the latest arguments and
//     replay them inside the WASM-load callback. Otherwise every
//     wizard mount drops the initial physics computation on the floor
//     and the badge overlay sits at "--" until the user edits a field.
//
//   - When `update(spec, angle)` is called AFTER WASM ready, the
//     stashed-call slot stays untouched (we are NOT building a queue,
//     just covering the mount-time race).
//
//   - The launch-angle override is honoured immediately on the
//     `launchAngleDeg` ref, even before the first WASM compute lands,
//     so consumers can show the same data-supplied angle the moment
//     the wizard mounts.
//
// @req SR-UX-045 SR-UX-FEEDBACK-RACE-001
import { describe, it, expect, vi, beforeEach } from 'vitest'

import type {
  DesignSpec,
  JihadCoreModule,
  StaticMarginResult,
  BallisticResult,
  BallisticOptions,
} from '../types'
import { defaultDesignSpec } from '../types'

// ─────────────────────────────────────────────────────────────────────
// Controlled WASM-load mock
// ─────────────────────────────────────────────────────────────────────
//
// Tests resolve the WASM "load" by calling `resolveCore(fakeCore)`.
// Until then, `getJihadCore()` returns a never-resolving promise, so
// the composable's `update()` calls hit the pending-replay branch.

type ResolveFn = (core: JihadCoreModule) => void

let resolveCore: ResolveFn | null = null
let corePromise: Promise<JihadCoreModule> | null = null

vi.mock('../jihad-core', () => ({
  getJihadCore: vi.fn(() => {
    if (!corePromise) {
      corePromise = new Promise<JihadCoreModule>((resolve) => {
        resolveCore = resolve
      })
    }
    return corePromise
  }),
  isJihadCoreReady: () => resolveCore == null,
}))

// ─────────────────────────────────────────────────────────────────────
// Fake JihadCoreModule (records every call so we can assert wiring).
// ─────────────────────────────────────────────────────────────────────

function fakeStaticMargin(propFrac: number): StaticMarginResult {
  return {
    CN_alpha_total_per_rad: 4.2,
    x_cp_m_from_nose: 1.1,
    x_cg_m_from_nose: 0.9 + 0.1 * propFrac,
    static_margin_calibers: 1.8 - 0.2 * propFrac,
    d_ref_m: 0.13,
  }
}

function fakeBallistic(): BallisticResult {
  return {
    apogee_m: 1234,
    max_q_pa: 56_000,
    max_g: 8.5,
    max_mach: 1.3,
    flight_time_s: 42,
    burnout_alt_m: 600,
    burnout_speed_mps: 280,
    impact_speed_mps: 190,
  }
}

function makeFakeCore() {
  const calls = {
    static_margin: [] as Array<{ propFrac: number }>,
    tw_liftoff: 0,
    tw_burnout: 0,
    ballistic: [] as BallisticOptions[],
  }
  const core = {
    compute_static_margin: vi.fn((_spec: DesignSpec, propFrac: number) => {
      calls.static_margin.push({ propFrac })
      return fakeStaticMargin(propFrac)
    }),
    compute_tw_ratio_liftoff: vi.fn((_spec: DesignSpec) => {
      calls.tw_liftoff++
      return 3.7
    }),
    compute_tw_ratio_burnout: vi.fn((_spec: DesignSpec) => {
      calls.tw_burnout++
      return 9.4
    }),
    estimate_ballistic_3dof: vi.fn((_spec: DesignSpec, opt: BallisticOptions) => {
      calls.ballistic.push({ ...opt })
      return fakeBallistic()
    }),
    estimate_cd_from_fineness: vi.fn((fr: number) => {
      return 0.3 + 0.01 * fr
    }),
    // F7 (2026-07-13) — analytic ISA a(0) = √(γ·R·T₀), the value the C++
    // ballistic_estimator.cpp speed_of_sound(0) actually returns (≈340.26,
    // NOT the 343 the pre-fix comment claimed).
    speed_of_sound: vi.fn((_alt: number) => Math.sqrt(1.4 * 287.058 * 288.15)),
    // J-F-G.1 (2026-06-05) — trim L/D mock returns a deterministic
    // value the J-F-G test below can pin (and asserts is exposed via
    // feedback.trimLd post-replay).
    derive_trim_ld: vi.fn(
      (_spec: DesignSpec, mach: number, _alt: number) => {
        if (!Number.isFinite(mach) || mach <= 0) return 0.0
        return 0.95 // arbitrary deterministic value, between fin-only floor + cruise ceiling
      },
    ),
  } as unknown as JihadCoreModule
  return { core, calls }
}

beforeEach(() => {
  resolveCore = null
  corePromise = null
  vi.resetModules()
})

// ─────────────────────────────────────────────────────────────────────
// Tests
// ─────────────────────────────────────────────────────────────────────

describe('useDesignFeedback — WASM-load race regression (J-R7.7.5.10)', () => {
  it('replays the pending update() once the WASM module resolves', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core, calls } = makeFakeCore()
    const feedback = useDesignFeedback()

    // Pre-WASM: every WASM-backed ref is null.
    expect(feedback.isReady.value).toBe(false)
    expect(feedback.staticMarginFull.value).toBeNull()
    expect(feedback.ballistic.value).toBeNull()
    expect(feedback.twRatioLiftoff.value).toBeNull()

    // Simulate the wizard mount: watch fires with immediate:true and
    // calls update() before the WASM has loaded.
    const spec = defaultDesignSpec()
    feedback.update(spec, 60)

    // Still pre-WASM — values must stay null; the call is queued.
    expect(feedback.staticMarginFull.value).toBeNull()
    expect(feedback.ballistic.value).toBeNull()
    expect(calls.tw_liftoff).toBe(0)
    expect(calls.ballistic.length).toBe(0)

    // …but the launch-angle override is honoured immediately so the
    // overlay's range derivation has a sensible angle from t=0.
    expect(feedback.launchAngleDeg.value).toBe(60)

    // Now the WASM module finishes loading. The composable MUST
    // replay the queued update() call.
    expect(resolveCore).not.toBeNull()
    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    expect(feedback.isReady.value).toBe(true)
    expect(feedback.staticMarginFull.value).not.toBeNull()
    expect(feedback.staticMarginDry.value).not.toBeNull()
    expect(feedback.twRatioLiftoff.value).toBe(3.7)
    expect(feedback.twRatioBurnout.value).toBe(9.4)
    expect(feedback.ballistic.value).not.toBeNull()
    expect(feedback.ballistic.value?.apogee_m).toBe(1234)

    // Replay must use the override angle (not the default 90°).
    expect(calls.ballistic.length).toBe(1)
    expect(calls.ballistic[0]!.launch_angle_deg).toBe(60)

    // Both propellant fractions exercised (full + dry margin).
    expect(calls.static_margin.map((c) => c.propFrac).sort()).toEqual([0.0, 1.0])
  })

  it('only replays the most recent update() when multiple race before WASM ready', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core, calls } = makeFakeCore()
    const feedback = useDesignFeedback()

    const specA: DesignSpec = { ...defaultDesignSpec() }
    const specB: DesignSpec = {
      ...defaultDesignSpec(),
      mass_dry_kg: 999, // tag to distinguish the spec
    }
    feedback.update(specA, 60)
    feedback.update(specB, 45)

    // Still pre-WASM, nothing computed yet.
    expect(calls.ballistic.length).toBe(0)

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    // Exactly ONE replay (not two), and it MUST be the latest spec.
    expect(calls.ballistic.length).toBe(1)
    expect(calls.ballistic[0]!.launch_angle_deg).toBe(45)
    expect(feedback.launchAngleDeg.value).toBe(45)
  })

  it('does not double-fire when update() is called AFTER WASM ready', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core, calls } = makeFakeCore()
    const feedback = useDesignFeedback()

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()
    expect(feedback.isReady.value).toBe(true)

    // No pending call → load callback must not have triggered an
    // unprompted compute (only the explicit update below should fire).
    expect(calls.ballistic.length).toBe(0)

    feedback.update(defaultDesignSpec(), 30)
    expect(calls.ballistic.length).toBe(1)
    expect(calls.ballistic[0]!.launch_angle_deg).toBe(30)
  })

  it('ignores invalid launch-angle overrides (NaN / non-finite)', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core, calls } = makeFakeCore()
    const feedback = useDesignFeedback()

    // Pre-WASM, angle=NaN must NOT clobber the default 90°.
    feedback.update(defaultDesignSpec(), Number.NaN)
    expect(feedback.launchAngleDeg.value).toBe(90)

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    expect(calls.ballistic.length).toBe(1)
    expect(calls.ballistic[0]!.launch_angle_deg).toBe(90)
  })
})

// ─────────────────────────────────────────────────────────────────────
// J-F-G.1 (2026-06-05) — Trim L/D wired through useDesignFeedback.
// Founding regression: the wizard's Range badge needs `trimLd` to
// drive `deriveTacticalRangeM` per-spec instead of the family
// constant. Pre-J-F-G the composable did not call derive_trim_ld at
// all; this block pins that it DOES, with the right Mach + altitude,
// and that the result lands on `feedback.trimLd`.
// ─────────────────────────────────────────────────────────────────────
describe('useDesignFeedback — trim L/D wiring (J-F-G.1)', () => {
  it('calls core.derive_trim_ld(spec, mach_burnout, 0) after the ballistic estimate lands', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core, calls } = makeFakeCore()
    const feedback = useDesignFeedback()

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    feedback.update(defaultDesignSpec(), 45)

    // The ballistic estimate ran first (returns burnout_speed = 280
    // m/s from fakeBallistic), then the trim_ld call should use
    // mach = 280 / core.speed_of_sound(0) ≈ 280 / 340.26 ≈ 0.823 and
    // altitude = 0 (F7: the divisor is the C++ a(0), not 343).
    expect(calls.ballistic.length).toBe(1)
    expect(core.derive_trim_ld).toHaveBeenCalledTimes(1)
    const args = (core.derive_trim_ld as ReturnType<typeof vi.fn>).mock.calls[0]!
    expect(args[1]).toBeCloseTo(280 / Math.sqrt(1.4 * 287.058 * 288.15), 6)
    expect(args[2]).toBe(0.0)

    // The derived L/D lands on the public ref.
    expect(feedback.trimLd.value).toBe(0.95)
  })

  it('falls back to the analytic ISA a(0) when the bundle lacks speed_of_sound (F7)', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core } = makeFakeCore()
    // Simulate a pre-binding bundle: remove speed_of_sound entirely.
    delete (core as unknown as Record<string, unknown>).speed_of_sound
    const feedback = useDesignFeedback()

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    feedback.update(defaultDesignSpec(), 45)

    // Same divisor as the WASM path — √(1.4·287.058·288.15) ≈ 340.26 —
    // NOT the false 343.0 the pre-F7 code used.
    const args = (core.derive_trim_ld as ReturnType<typeof vi.fn>).mock.calls[0]!
    expect(args[1]).toBeCloseTo(280 / Math.sqrt(1.4 * 287.058 * 288.15), 6)
  })

  it('exposes null when derive_trim_ld returns 0 (degenerate spec sentinel)', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core } = makeFakeCore()
    // Override the mock to return 0 — the helper's "fall back" signal.
    ;(core.derive_trim_ld as ReturnType<typeof vi.fn>).mockReturnValue(0)
    const feedback = useDesignFeedback()

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    feedback.update(defaultDesignSpec(), 45)

    // 0.0 from the C++ side is the "spec was degenerate; fall back
    // to family constant" sentinel. The TS layer must propagate that
    // by exposing null on the public ref (NOT 0 — the consumer's
    // `derivedTrimLd > 0` guard would otherwise see 0 as a valid L/D
    // and produce a zero range estimate).
    expect(feedback.trimLd.value).toBeNull()
  })

  it('exposes null when the WASM bundle predates the trim_ld binding', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core } = makeFakeCore()
    // Simulate the pre-J-F-G WASM bundle by removing the binding —
    // the TS composable must skip the call entirely (not throw) and
    // keep trimLd null. The consumer falls back to family constant.
    delete (core as unknown as Record<string, unknown>).derive_trim_ld
    const feedback = useDesignFeedback()

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    feedback.update(defaultDesignSpec(), 45)

    expect(feedback.trimLd.value).toBeNull()
    // No exception thrown — the wizard stays responsive.
    expect(feedback.ballistic.value).not.toBeNull()
  })

  it('exposes null when ballistic estimate produced no burnout speed', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core } = makeFakeCore()
    // Pretend the ballistic estimator returned a degenerate result —
    // no burnout speed. derive_trim_ld should NOT be called (Mach
    // would be 0 / NaN), and trimLd stays null.
    ;(core.estimate_ballistic_3dof as ReturnType<typeof vi.fn>).mockReturnValue({
      apogee_m: 0,
      max_q_pa: 0,
      max_g: 0,
      max_mach: 0,
      flight_time_s: 0,
      burnout_alt_m: 0,
      burnout_speed_mps: 0,
      impact_speed_mps: 0,
    })
    const feedback = useDesignFeedback()

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    feedback.update(defaultDesignSpec(), 45)

    expect(core.derive_trim_ld).not.toHaveBeenCalled()
    expect(feedback.trimLd.value).toBeNull()
  })
})

// ─────────────────────────────────────────────────────────────────────
// F12-A closure — CA multiplier → badge parity (J-R7.32.1)
// ─────────────────────────────────────────────────────────────────────
describe('useDesignFeedback — CA multiplier badge parity (F12-A / Rule #31)', () => {
  it('sets cd_override = baseCd × cdMultiplier when multiplier != 1', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core, calls } = makeFakeCore()
    const feedback = useDesignFeedback()

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    const spec = defaultDesignSpec()
    feedback.update(spec, 45, 3.0)

    expect(calls.ballistic.length).toBe(1)
    const opt = calls.ballistic[0]!
    const finenessRatio = spec.body.length_m / spec.body.diameter_m
    const expectedBaseCd = 0.3 + 0.01 * finenessRatio
    expect(opt.cd_override).toBeCloseTo(expectedBaseCd * 3.0, 6)
  })

  it('keeps cd_override = 0 when cdMultiplier is 1.0 (legacy bit-exact)', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core, calls } = makeFakeCore()
    const feedback = useDesignFeedback()

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    feedback.update(defaultDesignSpec(), 45, 1.0)

    expect(calls.ballistic.length).toBe(1)
    expect(calls.ballistic[0]!.cd_override).toBe(0)
  })

  it('keeps cd_override = 0 when cdMultiplier is omitted', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core, calls } = makeFakeCore()
    const feedback = useDesignFeedback()

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    feedback.update(defaultDesignSpec(), 45)

    expect(calls.ballistic.length).toBe(1)
    expect(calls.ballistic[0]!.cd_override).toBe(0)
  })

  it('resets cd_override back to 0 when cdMultiplier returns to 1.0', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core, calls } = makeFakeCore()
    const feedback = useDesignFeedback()

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    const spec = defaultDesignSpec()
    feedback.update(spec, 45, 2.5)
    expect(calls.ballistic[0]!.cd_override).toBeGreaterThan(0)

    feedback.update(spec, 45, 1.0)
    expect(calls.ballistic[1]!.cd_override).toBe(0)
  })

  it('replays cdMultiplier when queued before WASM ready', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core, calls } = makeFakeCore()
    const feedback = useDesignFeedback()

    feedback.update(defaultDesignSpec(), 60, 2.0)
    expect(calls.ballistic.length).toBe(0)

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    expect(calls.ballistic.length).toBe(1)
    expect(calls.ballistic[0]!.cd_override).toBeGreaterThan(0)
  })

  it('ignores invalid cdMultiplier values (NaN, 0, negative)', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core, calls } = makeFakeCore()
    const feedback = useDesignFeedback()

    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    feedback.update(defaultDesignSpec(), 45, Number.NaN)
    expect(calls.ballistic[0]!.cd_override).toBe(0)

    feedback.update(defaultDesignSpec(), 45, 0)
    expect(calls.ballistic[1]!.cd_override).toBe(0)

    feedback.update(defaultDesignSpec(), 45, -1)
    expect(calls.ballistic[2]!.cd_override).toBe(0)
  })
})

// ─────────────────────────────────────────────────────────────────────
// WING_LIFTING_SURFACE_MODELING_PLAN.md W5 — the wing folds into the live
// static-margin badge (the deployed WASM is wing-blind; the TS mirror
// applyWingToMargin re-weights the CP). Skipped when the WASM is wing-aware.
// ─────────────────────────────────────────────────────────────────────
describe('useDesignFeedback — wing fold-in (J-WING W5)', () => {
  it('adds the wing CN_α to the static margin when has_wing (WASM wing-blind)', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core } = makeFakeCore() // no wing_contribution ⇒ wasm wing-blind
    const feedback = useDesignFeedback()

    const winged = defaultDesignSpec()
    winged.has_wing = true
    winged.wing = {
      count: 2, root_chord_m: 1.0, tip_chord_m: 0.45, span_m: 2.4,
      sweep_deg: 30, position_from_nose_m: 1.0, incidence_deg: 0,
    }
    feedback.update(winged)
    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()

    // The fake WASM returns CN_alpha_total = 4.2 (no-wing). The mirror must
    // ADD the wing's CN_α on top, so the displayed total is strictly larger.
    expect(feedback.staticMarginFull.value!.CN_alpha_total_per_rad).toBeGreaterThan(4.2)
    expect(feedback.staticMarginDry.value!.CN_alpha_total_per_rad).toBeGreaterThan(4.2)
  })

  it('leaves the static margin untouched for a wingless spec (bit-exact)', async () => {
    const { useDesignFeedback } = await import('../useDesignFeedback')
    const { core } = makeFakeCore()
    const feedback = useDesignFeedback()
    feedback.update(defaultDesignSpec()) // has_wing=false by default
    resolveCore!(core)
    await Promise.resolve()
    await Promise.resolve()
    // No wing ⇒ exactly the WASM value (4.2), no mirror applied.
    expect(feedback.staticMarginFull.value!.CN_alpha_total_per_rad).toBe(4.2)
  })
})
