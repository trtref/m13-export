// SPDX-License-Identifier: Apache-2.0
//
// wingLift.ts — TypeScript mirror of the C++ lifting-surface estimator
// (core_cpp/src/design/wing_lift.cpp), for the Stage-1 wing-authoring live
// preview ONLY.
//
// WHY a mirror (Rule #23 tension, documented): the live design-feedback path
// runs the C++ math compiled to WASM. The currently-deployed WASM binary
// predates the wing model and there is no emcc toolchain available to rebuild
// it here, so the wing preview cannot call into WASM. This file reproduces the
// SAME closed-form (Helmbold/Polhamus + Prandtl-Glauert) the C++ uses, and the
// vitest `__tests__/wingLift.spec.ts` asserts parity against the exact same
// frozen baseline values as the C++ test (core_cpp/tests/test_wing_lift.cpp).
// When the WASM module is rebuilt with the wing bindings, this mirror is
// retired (MOCK_DEBT::wing-lift-wasm-rebuild).
//
// This is a Tier-A ESTIMATE (subsonic cruise band); the UI marks it with an
// <EstimateBadge> (Rule #34). It is NOT CFD.

import type { WingSetSpec } from '@/types/vehicle'
import type { StaticMarginResult, AeroContribution } from '@/lib/wasm/types'

// Mirror of the C++ named constants (wing_lift.cpp).
const WING_BODY_EFFICIENCY = 0.9
const OSWALD_EFFICIENCY = 0.8
const DEG2RAD = Math.PI / 180

function geometryOk(w: WingSetSpec | null | undefined): w is WingSetSpec {
  return (
    !!w &&
    w.count > 0 &&
    Number.isFinite(w.span_m) &&
    w.span_m > 0 &&
    Number.isFinite(w.root_chord_m) &&
    w.root_chord_m > 0 &&
    Number.isFinite(w.tip_chord_m) &&
    w.tip_chord_m > 0
  )
}

/** Exposed planform area of ONE pair: S_pair = (b/2)*(Cr+Ct). */
export function wingPairAreaM2(w: WingSetSpec | null | undefined): number {
  if (!geometryOk(w)) return 0
  return 0.5 * w.span_m * (w.root_chord_m + w.tip_chord_m)
}

/** Total exposed planform area: S_total = (count/2)*S_pair. */
export function wingTotalAreaM2(w: WingSetSpec | null | undefined): number {
  const sPair = wingPairAreaM2(w)
  if (sPair <= 0 || !w) return 0
  return 0.5 * w.count * sPair
}

/** Aspect ratio of one pair: AR = b^2 / S_pair. */
export function wingAspectRatio(w: WingSetSpec | null | undefined): number {
  const sPair = wingPairAreaM2(w)
  if (sPair <= 0 || !w) return 0
  return (w.span_m * w.span_m) / sPair
}

/** Mean aerodynamic chord: MAC = (2/3)*Cr*(1+l+l^2)/(1+l), l = Ct/Cr. */
export function wingMacM(w: WingSetSpec | null | undefined): number {
  if (!geometryOk(w)) return 0
  const lambda = w.tip_chord_m / w.root_chord_m
  const denom = 1 + lambda
  if (denom <= 0) return 0
  return (2 / 3) * w.root_chord_m * (1 + lambda + lambda * lambda) / denom
}

/**
 * Finite-wing lift-curve slope CL_alpha (per rad, ref wing area).
 * CL_a = 2*pi*AR / (2 + sqrt(4 + AR^2*(beta^2 + tan^2(Lambda)))).
 */
export function wingLiftCurveSlopePerRad(
  w: WingSetSpec | null | undefined,
  mach: number,
): number {
  const ar = wingAspectRatio(w)
  if (ar <= 0 || !w || !Number.isFinite(mach)) return 0
  const beta2 = Math.abs(1 - mach * mach)
  const tanSweep = Math.tan(w.sweep_deg * DEG2RAD)
  const inner = ar * ar * (beta2 + tanSweep * tanSweep)
  const denom = 2 + Math.sqrt(4 + inner)
  if (denom <= 0) return 0
  return (2 * Math.PI * ar) / denom
}

/** Induced-drag coefficient CD_i = CL^2/(pi*AR*e), ref wing area. */
export function wingInducedDragCoeff(
  CL: number,
  aspectRatio: number,
  oswaldE: number = OSWALD_EFFICIENCY,
): number {
  if (!Number.isFinite(CL) || aspectRatio <= 0 || oswaldE <= 0) return 0
  return (CL * CL) / (Math.PI * aspectRatio * oswaldE)
}

/**
 * Barrowman-style per-surface contribution (CN_alpha ref S_ref + x_cp), so the
 * wing sums into the same static-margin roll-up as the fins (Rule #18).
 */
export function wingContribution(
  w: WingSetSpec | null | undefined,
  mach: number,
  dRefM: number,
): AeroContribution {
  if (!geometryOk(w) || !Number.isFinite(dRefM) || dRefM <= 0) {
    return { CN_alpha_per_rad: 0, x_cp_m_from_nose: 0 }
  }
  const sRef = 0.25 * Math.PI * dRefM * dRefM
  if (sRef <= 0) return { CN_alpha_per_rad: 0, x_cp_m_from_nose: 0 }

  const clAlpha = wingLiftCurveSlopePerRad(w, mach)
  const sTotal = wingTotalAreaM2(w)
  const cnAlpha = clAlpha * (sTotal / sRef) * WING_BODY_EFFICIENCY

  const mac = wingMacM(w)
  let cpFrac = 0.25
  if (mach > 1.2) cpFrac = 0.5
  else if (mach > 0.8) cpFrac = 0.25 + 0.25 * ((mach - 0.8) / 0.4)

  return {
    CN_alpha_per_rad: cnAlpha,
    x_cp_m_from_nose: w.position_from_nose_m + cpFrac * mac,
  }
}

/**
 * Fold a wing's contribution into a wingless StaticMarginResult (the one the
 * deployed WASM returns), recomputing the CN-weighted CP + margin in TS so the
 * live badge reflects the wing even though the WASM binary is wing-blind.
 *
 * The wing reference Mach matches the C++ static-margin roll-up (M=0.3,
 * incompressible Barrowman regime — wing_lift.cpp / static_margin.cpp).
 */
export function applyWingToMargin(
  noWing: StaticMarginResult,
  w: WingSetSpec | null | undefined,
  mach = 0.3,
): StaticMarginResult {
  if (!geometryOk(w) || noWing.d_ref_m <= 0) return noWing
  const c = wingContribution(w, mach, noWing.d_ref_m)
  if (c.CN_alpha_per_rad <= 0) return noWing

  const cnTotal = noWing.CN_alpha_total_per_rad + c.CN_alpha_per_rad
  if (cnTotal <= 0) return noWing
  const xCp =
    (noWing.CN_alpha_total_per_rad * noWing.x_cp_m_from_nose +
      c.CN_alpha_per_rad * c.x_cp_m_from_nose) /
    cnTotal
  return {
    CN_alpha_total_per_rad: cnTotal,
    x_cp_m_from_nose: xCp,
    x_cg_m_from_nose: noWing.x_cg_m_from_nose,
    static_margin_calibers: (xCp - noWing.x_cg_m_from_nose) / noWing.d_ref_m,
    d_ref_m: noWing.d_ref_m,
  }
}
