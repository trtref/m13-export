// SPDX-License-Identifier: Apache-2.0
// useDesignFeedback.ts — Vue 3 composable for live design-time physics feedback.
//
// Usage:
//   const { staticMargin, twRatio, isReady, update } = useDesignFeedback()
//   watch(vehicleStore.designSpec, (spec) => update(spec))
//
// Internally calls into the WASM module via getJihadCore(). The composable
// handles the async initialization transparently — before the module is
// loaded, all values are `null`. After initialization, values update
// synchronously (Barrowman + T/W are ~1µs each in WASM).

import {
  ref,
  readonly,
  type Ref,
  type DeepReadonly,
  type InjectionKey,
} from 'vue'
import { getJihadCore } from './jihad-core'
import type {
  JihadCoreModule,
  DesignSpec,
  StaticMarginResult,
  BallisticResult,
  BallisticOptions,
} from './types'
import { defaultBallisticOptions } from './types'
import { applyWingToMargin } from '@/lib/wingLift'

export interface DesignFeedback {
  /** Full Barrowman result at full-tank (worst-case stability). */
  staticMarginFull: DeepReadonly<Ref<StaticMarginResult | null>>
  /** Full Barrowman result at dry (burnout). */
  staticMarginDry: DeepReadonly<Ref<StaticMarginResult | null>>
  /** Liftoff T/W ratio. */
  twRatioLiftoff: DeepReadonly<Ref<number | null>>
  /** Burnout T/W ratio. */
  twRatioBurnout: DeepReadonly<Ref<number | null>>
  /** 3-DoF ballistic estimate (apogee, max-Q, max-g, max-Mach). */
  ballistic: DeepReadonly<Ref<BallisticResult | null>>
  /**
   * J-F-G.1 (2026-06-05) — Derived trim L/D ratio for the wizard's
   * Range badge. Evaluated at the ballistic estimator's burnout Mach
   * (sea-level reference frame, matching `ballistic.burnout_speed_mps`)
   * via `core.derive_trim_ld(spec, mach, 0)`.
   *
   * `null` when WASM is not yet loaded OR the deployed WASM bundle
   * predates the trim_ld binding (post-J-F-G WASM rebuild required —
   * `typeof core.derive_trim_ld === 'function'` is the gate). The
   * `deriveTacticalRangeM` consumer treats null + 0 as "fall back to
   * the family-constant L/D lookup" (MOCK_DEBT::trim-ld-wasm-rebuild
   * tracks the rebuild deadline).
   *
   * Closes the partial Rule #37 violation that drove the badge's
   * range estimate to ignore fin/wing/body geometry edits — see
   * `web/src/composers/familyDesignProfile.ts::deriveTrimLdFromSpec`
   * for the consumer + fallback ladder.
   */
  trimLd: DeepReadonly<Ref<number | null>>
  /**
   * Launch elevation (degrees from horizontal) used for the most recent
   * ballistic estimate. Mirrors `BallisticOptions.launch_angle_deg`.
   * Consumers (range estimators, badge overlays) need this value to
   * de-project the 1-DoF along-trajectory result back to a horizontal
   * range.
   */
  launchAngleDeg: DeepReadonly<Ref<number>>
  /** True once the WASM module is loaded and ready. */
  isReady: DeepReadonly<Ref<boolean>>
  /**
   * Recompute all feedback values for the supplied DesignSpec.
   *
   * `launchAngleDegOverride` lets the caller swap the default 90° launch
   * elevation for a data-supplied design angle. When omitted the legacy
   * vertical-launch behaviour is preserved.
   *
   * `cdMultiplier` (F12-A closure) folds the Page 1.7 CA multiplier into
   * the ballistic estimate via `BallisticOptions.cd_override`. When 1.0
   * (default) or omitted, `cd_override` stays at 0 — the C++ estimator
   * computes Cd from geometry (legacy bit-exact). When != 1.0, we
   * compute `baseCd × cdMultiplier` so the badges respond immediately.
   */
  update: (
    spec: DesignSpec,
    launchAngleDegOverride?: number,
    cdMultiplier?: number,
  ) => void
  /** Clear all spec-dependent outputs when the draft becomes incomplete. */
  clear?: () => void
}

/**
 * Injection key for sharing a SINGLE `useDesignFeedback` instance from the
 * wizard layout down to its child pages.
 *
 * F3 closure (Rule #23 / #20 / #31) — `VehicleWizardLayout` owns one
 * instance: it drives `feedback.update(...)` on every draft / aero
 * change (`immediate: true`) and feeds the 3D CP/CG markers + the constraint
 * badge overlay. A child page that needs the same Barrowman / ballistic
 * numbers (`Page19Review`) MUST `inject(designFeedbackKey)` instead of
 * calling `useDesignFeedback()` again — a second instance spins up its own
 * async WASM-load race and recomputes the identical physics, so the two
 * surfaces on one screen can disagree (the review card sat at "Awaiting…"
 * while the overlay already had numbers). One owner, one update driver, one
 * source of truth.
 *
 * `Page34Control` (Stage 3, a different layout) legitimately owns its own
 * instance — it is not a descendant of `VehicleWizardLayout`.
 */
export const designFeedbackKey: InjectionKey<DesignFeedback> = Symbol(
  'jihad.designFeedback',
)

export function useDesignFeedback(): DesignFeedback {
  const staticMarginFull = ref<StaticMarginResult | null>(null)
  const staticMarginDry = ref<StaticMarginResult | null>(null)
  const twRatioLiftoff = ref<number | null>(null)
  const twRatioBurnout = ref<number | null>(null)
  const ballistic = ref<BallisticResult | null>(null)
  const trimLd = ref<number | null>(null) // J-F-G.1
  const ballisticOpt: BallisticOptions = defaultBallisticOptions()
  const launchAngleDeg = ref<number>(ballisticOpt.launch_angle_deg)
  const isReady = ref(false)

  let core: JihadCoreModule | null = null

  // Pending-call replay (J-R7.7.5.10 fix).
  //
  // Callers (`VehicleWizardLayout`, `Page34Control`) register their
  // `watch` / `watchEffect` with `immediate: true`, which fires the first
  // `update(spec, angle)` synchronously at mount time. (`Page19Review`
  // shares the layout's instance via `designFeedbackKey` inject since the
  // F3 closure, so it has no driver of its own under the live wizard.)
  // The WASM module however loads asynchronously, so that first call
  // hits the `!core` early-return and silently drops on the floor.
  // Because the reactive inputs (designSpec, launchAngle) usually do
  // NOT change between mount and WASM-ready, the watch never re-fires
  // and the entire badge overlay sits at "--" until the user edits a
  // field.
  //
  // Fix: stash the most recent call arguments and replay them inside
  // the WASM-load callback. Idempotent — `update()` overwrites the
  // pending slot, so only the latest spec ever runs.
  let pendingSpec: DesignSpec | null = null
  let pendingAngle: number | undefined
  let pendingCdMult: number | undefined

  // Start loading immediately (non-blocking).
  getJihadCore().then((m) => {
    core = m
    isReady.value = true
    if (pendingSpec) {
      const spec = pendingSpec
      const angle = pendingAngle
      const cdMult = pendingCdMult
      pendingSpec = null
      pendingAngle = undefined
      pendingCdMult = undefined
      update(spec, angle, cdMult)
    }
  })

  function update(
    spec: DesignSpec,
    launchAngleDegOverride?: number,
    cdMultiplier?: number,
  ): void {
    if (!core) {
      pendingSpec = spec
      pendingAngle = launchAngleDegOverride
      pendingCdMult = cdMultiplier
      if (
        typeof launchAngleDegOverride === 'number' &&
        Number.isFinite(launchAngleDegOverride)
      ) {
        ballisticOpt.launch_angle_deg = launchAngleDegOverride
        launchAngleDeg.value = launchAngleDegOverride
      }
      return
    }

    if (
      typeof launchAngleDegOverride === 'number' &&
      Number.isFinite(launchAngleDegOverride)
    ) {
      ballisticOpt.launch_angle_deg = launchAngleDegOverride
      launchAngleDeg.value = launchAngleDegOverride
    }

    // F12-A closure (Rule #31 / Rule #16) — Page 1.7 CA multiplier.
    //
    // When the operator adjusts the CA multiplier knob (or enables
    // high-mach corrections), the badges must respond immediately.
    // The C++ ballistic estimator honours `cd_override > 0` as a
    // direct Cd value. We compute `baseCd × cdMultiplier` so the
    // badges track the drag change without a WASM ABI extension.
    //
    // When cdMultiplier is 1.0 (default) or absent, cd_override
    // stays at 0 — the C++ estimator computes from geometry
    // (legacy bit-exact). Custom-CSV Cd is not representable as
    // a single scalar — badges show the geometric estimate; the
    // full CSV runs in the simulator (documented limitation, see
    // MOCK_DEBT::wasm-design-spec-aero-full-csv).
    if (
      typeof cdMultiplier === 'number' &&
      Number.isFinite(cdMultiplier) &&
      cdMultiplier > 0 &&
      cdMultiplier !== 1.0
    ) {
      const finenessRatio = spec.body.length_m / spec.body.diameter_m
      const baseCd = core.estimate_cd_from_fineness(finenessRatio)
      ballisticOpt.cd_override = baseCd * cdMultiplier
    } else {
      ballisticOpt.cd_override = 0.0
    }

    // WING_LIFTING_SURFACE_MODELING_PLAN.md — fold the wing's CP shift into the
    // live static-margin badge (Rule #18 design-feedback). The currently-deployed
    // WASM binary predates the wing model and IGNORES spec.wing (Embind reads only
    // its registered fields), so the C++ `compute_static_margin` returns the
    // no-wing margin; `applyWingToMargin` (the TS mirror, parity-tested vs the
    // same frozen Helmbold/Polhamus baseline) re-weights the CP + recomputes the
    // margin. When the WASM is rebuilt with the wing bindings
    // (`core.wing_contribution` becomes defined), the WASM already includes the
    // wing, so the mirror is skipped to avoid double-counting — it retires itself
    // (MOCK_DEBT::wing-lift-wasm-rebuild).
    const wasmWingAware = typeof core.wing_contribution === 'function'
    let smFull = core.compute_static_margin(spec, 1.0)
    let smDry = core.compute_static_margin(spec, 0.0)
    if (spec.has_wing && !wasmWingAware) {
      smFull = applyWingToMargin(smFull, spec.wing)
      smDry = applyWingToMargin(smDry, spec.wing)
    }
    staticMarginFull.value = smFull
    staticMarginDry.value = smDry
    twRatioLiftoff.value = core.compute_tw_ratio_liftoff(spec)
    twRatioBurnout.value = core.compute_tw_ratio_burnout(spec)
    ballistic.value = core.estimate_ballistic_3dof(spec, ballisticOpt)

    // J-F-G.1 (2026-06-05) — Derived trim L/D for the Range badge.
    // Evaluate at the burnout Mach (sea-level reference frame, same
    // as the ballistic estimator) so the Range badge consumer in
    // `familyDesignProfile.ts::deriveTacticalRangeM` can plug in the
    // value the airframe ACTUALLY produces instead of the family
    // constant. Skip when:
    //   (a) the deployed WASM bundle predates the trim_ld binding
    //       (MOCK_DEBT::trim-ld-wasm-rebuild — `null` ⇒ TS consumer
    //       falls back to family constant), OR
    //   (b) the ballistic estimator returned no valid burnout speed
    //       (degenerate spec — keeps `trimLd` null so the consumer
    //       falls back rather than evaluating L/D at Mach=0).
    if (
      typeof core.derive_trim_ld === 'function' &&
      ballistic.value != null &&
      Number.isFinite(ballistic.value.burnout_speed_mps) &&
      ballistic.value.burnout_speed_mps > 0
    ) {
      // Convert burnout speed to Mach at sea level. `derive_trim_ld`
      // internally converts Mach back to airspeed with the C++ analytic
      // ISA `speed_of_sound(0)` = √(γ·R·T₀) = √(1.4·287.058·288.15)
      // ≈ 340.26 m/s (ballistic_estimator.cpp) — NOT 343 m/s (that is
      // a(20 °C), a different regime; the pre-fix 343.0 divisor biased
      // Mach ~0.8% low and its comment falsely attributed the value to
      // the C++ function — F7, Rule #108 single-source). Prefer the
      // live WASM binding so the round-trip is bit-exact; fall back to
      // the same analytic constant for bundles predating the binding.
      // Sea level stays the most conservative regime for L/D (highest
      // q ⇒ highest required C_L ⇒ highest induced drag).
      const seaLevelSoundMps =
        typeof core.speed_of_sound === 'function'
          ? core.speed_of_sound(0.0)
          : Math.sqrt(1.4 * 287.058 * 288.15)
      const machBurnout = ballistic.value.burnout_speed_mps / seaLevelSoundMps
      const ld = core.derive_trim_ld(spec, machBurnout, 0.0)
      trimLd.value = Number.isFinite(ld) && ld > 0 ? ld : null
    } else {
      trimLd.value = null
    }
  }

  function clear(): void {
    pendingSpec = null
    pendingAngle = undefined
    pendingCdMult = undefined
    staticMarginFull.value = null
    staticMarginDry.value = null
    twRatioLiftoff.value = null
    twRatioBurnout.value = null
    ballistic.value = null
    trimLd.value = null
  }

  return {
    staticMarginFull: readonly(staticMarginFull),
    staticMarginDry: readonly(staticMarginDry),
    twRatioLiftoff: readonly(twRatioLiftoff),
    twRatioBurnout: readonly(twRatioBurnout),
    ballistic: readonly(ballistic),
    trimLd: readonly(trimLd),
    launchAngleDeg: readonly(launchAngleDeg),
    isReady: readonly(isReady),
    update,
    clear,
  }
}
