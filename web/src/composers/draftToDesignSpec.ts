/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// draftToDesignSpec.ts — wizard → WASM DesignSpec adapter.
//
// Powers the **N3 Live Design Feedback** badge overlay (SR-UX-045)
// via `useDesignFeedback`. Every C++ estimator (Barrowman static
// margin, T/W, 3-DoF ballistic) consumes the `DesignSpec` this
// function emits, so any field that is silently filled here drives
// the wizard's whole stability + T/W + apogee narrative.
//
// Wiring sources, in priority order:
//   1. `draft.frame.{length_m, diameter_m}` — frame UI (Page 1.2).
//   2. `draft.stages[*].canardGeom`           — canard panel (Page 1.3).
//      Honoured 1:1 when `finLocation` includes a forward surface.
//      Without this wiring the static margin is computed on a tail-only
//      airframe — over-stable by 1-3 calibers for every ATGM/AAM.
//   3. `draft.stages[0].propulsion` (liftoff motor) — propulsion composer
//      (Page 1.3). Multi-stage stacks grade the FIRST powered stage +
//      summed stack mass (GAP-26), not the terminal/sustainer motor.
//   4. `draft.massProperties.{dry, wet}`      — mass page (Page 1.6).
//   5. Heuristic defaults                      — last resort, only used
//      when no operator input has landed for a field yet.
//
// Tail fin geometry intentionally remains heuristic until a tail-fin UI
// lands (the wizard exposes canard panels but no tail-chord/span
// inputs). Documented in `docs/system/N3_LIVE_FEEDBACK_AUDIT.md`.
//
// @req SR-UX-045 SR-DSN-CANARD-WIRE-001 SR-DSN-PROP-WIRE-001
//
// J-R7.7.5.8 — Live Design Feedback Wiring Audit.

import type {
  VehicleDraft,
  CanardGeomSpec,
  StageSpec,
  WingSetSpec,
} from '@/types/vehicle'
import type { DesignSpec, FinSetGeom, WingSetGeom } from '@/lib/wasm/types'
import {
  NoseShape,
  defaultDesignSpec,
  defaultWingSetGeom,
} from '@/lib/wasm/types'
import type { StagePreviewInput } from '@/api/propulsionPreview'
import {
  componentStageMassAnchorsKg,
  propulsionMassAnchorsKg,
} from '@/composers/stageMassReadiness'
import { G0_MS2, realizedSolidBurnTimeS } from '@/lib/realizedSolidBurnTime'
import { integrateOperatorThrustCurve } from '@/lib/operatorThrustCurve'

/** Liftoff mass anchors for the design-feedback WASM estimators. */
export interface LiftoffMassAnchors {
  dryKg: number
  wetKg: number
  /** Booster propellant only (for burn-time clip on the liftoff motor). */
  boosterPropKg: number
}

/**
 * First powered stage in the stack — the motor that fires at liftoff.
 * Coast / bus stages are skipped; falls back to `stages[0]`.
 */
export function liftoffPropulsionStage(
  draft: VehicleDraft,
): StageSpec | undefined {
  for (const stage of draft.stages) {
    const kind = stage.propulsion?.kind
    if (kind != null && kind !== 'coast') return stage
  }
  return draft.stages[0]
}

/**
 * Aggregate liftoff mass for T/W + ballistic design feedback.
 *
 * Single-stage: unchanged (stage-0 propulsion anchors, then
 * `massProperties` fallback).
 *
 * Multi-stage meaning is explicit:
 *
 * - ``component_stack``: sum every physical component;
 * - ``configuration_snapshots``: record zero is already the complete intact
 *   vehicle (Raj v4), so adding later records would double-count payload.
 *
 * `boosterPropKg` always stays on the liftoff motor for the propellant-
 * consistency burn clip.
 */
export function liftoffMassFromDraft(draft: VehicleDraft): LiftoffMassAnchors {
  const L = draft.frame?.length_m ?? 1.0
  const d = draft.frame?.diameter_m ?? 0.2
  const mass = draft.massProperties
  const liftoffStage = liftoffPropulsionStage(draft)
  const liftoffAnchors = propulsionMassAnchorsKg(liftoffStage?.propulsion)

  if (draft.stages.length <= 1) {
    const dryKg =
      liftoffAnchors?.dryKg ?? mass?.dry.mass_kg ?? Math.max(1.0, L * d * 300)
    const wetKg = liftoffAnchors?.wetKg ?? mass?.wet.mass_kg ?? dryKg * 1.6
    const boosterPropKg =
      liftoffAnchors != null
        ? Math.max(0, liftoffAnchors.wetKg - liftoffAnchors.dryKg)
        : Math.max(0, wetKg - dryKg)
    return { dryKg, wetKg, boosterPropKg }
  }

  if (
    draft.stageMassSemantics === 'configuration_snapshots' &&
    liftoffAnchors != null
  ) {
    return {
      dryKg: liftoffAnchors.dryKg,
      wetKg: liftoffAnchors.wetKg,
      boosterPropKg: Math.max(0, liftoffAnchors.wetKg - liftoffAnchors.dryKg),
    }
  }

  const componentAnchors = componentStageMassAnchorsKg(draft.stages)
  if (componentAnchors != null) {
    const boosterPropKg =
      liftoffAnchors != null
        ? Math.max(0, liftoffAnchors.wetKg - liftoffAnchors.dryKg)
        : Math.max(0, componentAnchors.wetKg - componentAnchors.dryKg)
    return {
      dryKg: componentAnchors.dryKg,
      wetKg: componentAnchors.wetKg,
      boosterPropKg,
    }
  }

  const dryKg = mass?.dry.mass_kg ?? Math.max(1.0, L * d * 300)
  const wetKg = mass?.wet.mass_kg ?? dryKg * 1.6
  return {
    dryKg,
    wetKg,
    boosterPropKg: Math.max(0, wetKg - dryKg),
  }
}

// Standard gravity (mirrors `jihad::constants::G0` — re-exported from shared clip helper).
const G0 = G0_MS2

/**
 * Convert a `CanardGeomSpec` to the WASM `FinSetGeom` POD.
 *
 * Coordinate conventions (kept consistent with `draftToSpec.ts`):
 *   - `CanardGeomSpec.span_m`             = **semi-span** (one-side wing length).
 *   - `CanardGeomSpec.position_from_tail_m` = distance from rocket aft to canard root LE.
 *   - `FinSetGeom.semi_span_m`            = semi-span (Barrowman convention).
 *   - `FinSetGeom.position_from_nose_m`   = distance from nose tip to canard root LE.
 *
 * Sweep: `CanardGeomSpec.sweep_deg` is the swept-back angle of the
 * leading edge. Barrowman expects `sweep_length_m` (linear offset of the
 * tip LE from root LE in the chord-wise direction), so we project:
 *   sweep_length = span × tan(sweep_deg).
 */
export function canardGeomToFinSet(
  canard: CanardGeomSpec,
  finCount: number,
  totalLengthM: number,
): FinSetGeom {
  const sweepRad = (canard.sweep_deg * Math.PI) / 180
  // tan(0)=0, tan(80°)≈5.7 — cap at 80° to avoid pathological values.
  const tan = Math.tan(Math.min(Math.max(sweepRad, 0), (80 * Math.PI) / 180))
  const sweep_length_m = canard.span_m * tan
  const position_from_nose_m = Math.max(
    0,
    totalLengthM - canard.position_from_tail_m,
  )
  return {
    count: Math.max(0, finCount),
    root_chord_m: Math.max(0, canard.root_chord_m),
    tip_chord_m: Math.max(0, canard.tip_chord_m),
    semi_span_m: Math.max(0, canard.span_m),
    sweep_length_m,
    position_from_nose_m,
  }
}

/**
 * Pull (thrust_max_N, burn_time_s) out of an operator-supplied propulsion
 * spec. Returns `null` if the spec is empty / insufficient — the caller
 * then falls back to the legacy `T/W = 3.0`, `Isp = 250 s` heuristic.
 *
 * GAP-26 — MODE-AWARE resolution. This mirrors the backend
 * `propulsion_preview.py::preview_propulsion` dispatch so the design-
 * constraint badges (T/W, max-g, burn) track the SAME thrust source the
 * ΔV composer shows. Pre-GAP-26 this read ONLY the manual scalar
 * `solid.nominal_thrust_N`, so a booster whose thrust was authored through
 * the operator thrust TABLE (or an uploaded CSV) moved the ΔV composer
 * while the badges stayed frozen on the stale/catalog scalar — the values
 * matched neither the old nor the new thrust (Rule #99 input-influence,
 * Rule #100 sim-path convergence).
 *
 * Resolution order (matches the backend):
 *   - **table** (`propulsion_mode === 'table'`): impulse-avg thrust +
 *     curve-span burn from `operator_thrust_curve`, via the shared
 *     `integrateOperatorThrustCurve` helper (Rule #23, Rule #14 parity
 *     with `_preview_from_points`). Kind-agnostic, like the backend.
 *   - **curve** (`propulsion_mode === 'curve'`): the catalog CSV. The
 *     scalar `nominal_thrust_N` / `burn_time_s` are SEEDED from that CSV
 *     at hydration (`solidInputFromSummary`) and are non-editable in curve
 *     mode, so the scalar branch below already mirrors the catalog curve.
 *     Fetching the CSV here would need an async round-trip the synchronous
 *     design-feedback path can't make (Rule #34 documented approximation).
 *   - **manual** (default): per-kind scalars.
 *
 * Per-kind extraction (manual mode):
 *   - **solid**:    use `nominal_thrust_N` and `burn_time_s` directly.
 *                   Dual-thrust (boost+sustain) uses the impulse-weighted
 *                   average thrust + total burn (mirrors `_preview_solid`).
 *   - **liquid**:   thrust = `nominal_thrust_vac_N`; burn time = m_prop / m_dot,
 *                   m_dot = thrust / (Isp_vac × g0).
 *   - **hybrid**:   thrust ≈ m_dot_total × Isp × g0, with
 *                   m_dot_total = max_ox_flow × (1 + 1/OF).
 *                   burn time = m_prop / m_dot_total.
 *   - **ramjet**:   thrust depends on flight regime, no peak available
 *                   from the design spec alone → returns null.
 *   - **scramjet**: same as ramjet → returns null.
 */
export function extractPropulsionFromStage(
  prop: StagePreviewInput | null | undefined,
  totalPropMassKg: number,
): { thrust_N: number; burn_time_s: number } | null {
  if (!prop) return null

  // ── Table mode (operator-authored / uploaded thrust profile) ────
  // Kind-agnostic (mirrors the backend `propulsion_mode == 'table'`
  // branch, which dispatches BEFORE the kind switch). An invalid table
  // falls through to the kind scalars below (defensive — the composer +
  // backend both guarantee a valid table in table mode, so this only
  // guards forged/partial drafts).
  if (prop.propulsion_mode === 'table') {
    const integ = integrateOperatorThrustCurve(prop.operator_thrust_curve)
    if (integ) {
      return { thrust_N: integ.avg_thrust_N, burn_time_s: integ.burn_time_s }
    }
  }

  switch (prop.kind) {
    case 'solid': {
      const s = prop.solid
      if (!s) return null
      // Dual-thrust SRM (boost + sustain): impulse-weighted average
      // thrust + total burn, mirroring `_preview_solid`'s dual branch.
      // Pre-GAP-26 the badges read the single scalar and ignored the 4
      // boost/sustain fields, so editing the dual-thrust profile froze
      // the badges the same way the operator table did.
      if (
        s.dual_thrust === true &&
        s.boost_thrust_N != null &&
        s.boost_thrust_N > 0 &&
        s.boost_duration_s != null &&
        s.boost_duration_s > 0 &&
        s.sustain_thrust_N != null &&
        s.sustain_thrust_N > 0 &&
        s.sustain_duration_s != null &&
        s.sustain_duration_s > 0
      ) {
        const totalImpulse =
          s.boost_thrust_N * s.boost_duration_s +
          s.sustain_thrust_N * s.sustain_duration_s
        const totalBurn = s.boost_duration_s + s.sustain_duration_s
        const avgThrust = totalBurn > 0 ? totalImpulse / totalBurn : 0
        if (avgThrust <= 0) return null
        const realizedDualBurnS = realizedSolidBurnTimeS(
          avgThrust,
          s.isp_s,
          totalBurn,
          totalPropMassKg,
        )
        return { thrust_N: avgThrust, burn_time_s: realizedDualBurnS }
      }
      if (s.nominal_thrust_N <= 0 || s.burn_time_s <= 0) return null
      // Propellant-consistency clip (J-R7.7.5.12).
      //
      // The operator can input any (thrust, Isp, burn_time) triple in
      // the propulsion composer — there is no UI-side guard that
      // enforces `thrust × burn ≤ Isp × g₀ × m_prop` (the propellant
      // budget). When the triple is inconsistent (e.g. Qabthah1 ATGM
      // with thrust=5000 N, burn=39 s, Isp=248 s, m_prop=1.63 kg), the
      // operator's `burn_time_s` exceeds the realized burn duration
      // (`m_prop / ṁ` where `ṁ = thrust / (Isp · g₀)`).
      //
      // Without this clip, the C++ ballistic estimator faithfully
      // integrates a 39 s burn with linear mass depletion 12.74→11.11 kg,
      // producing an impulse of 5000 × 39 = 195,000 N·s — vs the
      // physically realisable 248 × 1.63 × 9.81 = 3,964 N·s. The
      // resulting V_burnout (~1400 m/s vs realistic ~300 m/s) inflates
      // the Range badge by ~25× — the visible symptom that drove this
      // session.
      //
      // The liquid + hybrid cases already enforce this implicitly via
      // `burn_time = m_prop / ṁ`; this clip closes the parity gap for
      // solid. The composer's preview API already shows the realized
      // burn time (operator sees the warning) — the wizard's TS
      // adapter must propagate the same realism to the C++ estimator.
      //
      // @req SR-UX-PROPULSION-CLIP-001
      const realizedBurnS = realizedSolidBurnTimeS(
        s.nominal_thrust_N,
        s.isp_s,
        s.burn_time_s,
        totalPropMassKg,
      )
      return { thrust_N: s.nominal_thrust_N, burn_time_s: realizedBurnS }
    }
    case 'liquid': {
      const l = prop.liquid
      if (!l) return null
      if (l.nominal_thrust_vac_N <= 0 || l.isp_vac_s <= 0) return null
      const thrust = l.nominal_thrust_vac_N
      const isp = l.isp_vac_s
      const mdot = thrust / (isp * G0)
      if (mdot <= 0) return null
      // m_prop must be positive for a finite burn time. When the wizard
      // hasn't filled the mass page yet we cannot derive burn time —
      // bail out to the heuristic fallback.
      if (totalPropMassKg <= 0) return null
      return { thrust_N: thrust, burn_time_s: totalPropMassKg / mdot }
    }
    case 'hybrid': {
      const h = prop.hybrid
      if (!h) return null
      if (
        h.isp_vac_design_s <= 0 ||
        h.max_ox_flow_kg_s <= 0 ||
        h.of_design <= 0
      )
        return null
      // Total mass flow = ox_flow × (1 + 1/OF).
      const mdot_total = h.max_ox_flow_kg_s * (1 + 1 / h.of_design)
      const thrust = mdot_total * h.isp_vac_design_s * G0
      if (thrust <= 0) return null
      if (totalPropMassKg <= 0) return null
      return { thrust_N: thrust, burn_time_s: totalPropMassKg / mdot_total }
    }
    case 'coast':
      // Unpowered stage (boost-glide / MIRV bus / midcourse coast) —
      // zero thrust by definition. Return null so the caller uses its
      // documented fallback rather than fabricating a burn. (Also makes
      // the switch exhaustive over `StageKind`, satisfying the
      // non-undefined return contract.)
      return null
    case 'turbofan':
    case 'turbojet':
    case 'ramjet':
    case 'scramjet':
      // Air-breathing thrust is condition-dependent (throttle + Mach +
      // altitude). The design feedback layer can't supply a meaningful peak
      // without a run — fall through to heuristic fallback.
      return null
  }
}

/**
 * Convert an in-progress `VehicleDraft` into the WASM `DesignSpec` POD
 * for design-time physics feedback (static margin, T/W, ballistic).
 *
 * Returns `null` until the draft has enough geometry (frame defined).
 * Missing fields are filled with conservative defaults so the estimators
 * always produce physically meaningful results.
 */
export function vehicleDraftToDesignSpec(
  draft: VehicleDraft,
): DesignSpec | null {
  const frame = draft.frame
  if (!frame || frame.length_m <= 0 || frame.diameter_m <= 0) return null

  const d = frame.diameter_m
  const L = frame.length_m

  // ── Nose (heuristic until a nose-cone UI lands) ────────────────
  const nose_length = Math.min(L * 0.25, d * 5.0)
  const body_length = Math.max(0.001, L - nose_length)

  // ── Per-stage operator inputs (Page 1.3) ───────────────────────
  // GAP-26 — design-constraint badges (T/W, max-g, burn) grade the
  // LIFTOFF motor + total stack mass, not the terminal/sustainer stage.
  // `buildTemplateInput` (Page 1.9 C-clauses) intentionally keeps
  // grading the last stage — that path is separate (Rule #23).
  const liftoffStage =
    liftoffPropulsionStage(draft) ?? draft.stages[draft.stages.length - 1]
  const finCount = liftoffStage?.finCount ?? 4
  const finLocation = liftoffStage?.finLocation ?? 'tail'
  const wantsTail = finLocation === 'tail' || finLocation === 'both'
  const wantsCanard = finLocation === 'canard' || finLocation === 'both'
  // A canard topology without its planform is not a wingless vehicle. Returning
  // null clears prior feedback and waits for catalog rehydration/operator input
  // instead of silently computing CP for a nose-only body (the -7 cal SAIER
  // founding failure).
  if (wantsCanard && !liftoffStage?.canardGeom) return null
  const root_chord = Math.min(body_length * 0.22, d * 4.5)

  // ── Mass (J-MASS-SINGLE-SOURCE + multi-stage stack sum) ────────
  const mass = draft.massProperties
  const liftoffMass = liftoffMassFromDraft(draft)
  const vehicle_mass_dry = liftoffMass.dryKg
  const mass_wet = liftoffMass.wetKg
  const mass_prop = liftoffMass.boosterPropKg
  const xcg_dry = mass?.dry.cg_x_m ?? L * 0.55
  const xcg_full = mass?.wet.cg_x_m ?? L * 0.6

  // ── Payload (warhead / cargo) — METADATA ONLY ─────────────────
  // mass_dry already includes the warhead (catalog convention). The
  // payload_mass_kg field is sent as 0 to the C++ DesignSpec so it
  // does NOT double-count the warhead in total_dry_mass_kg /
  // total_mass_kg. The UI no longer collects this field.
  //
  // @req SR-DSN-PAYLOAD-WIRE-001 @req SR-RULE-15-ROOT-CAUSE-001
  const payload_mass = 0
  const mass_dry = vehicle_mass_dry

  // ── Propulsion (J-R7.7.5.8 fix F2) ─────────────────────────────
  // Prefer the operator-supplied propulsion spec from Page 1.3 so the
  // T/W badge and the ballistic estimator both reflect the actual
  // engine + propellant the user committed to. The legacy `T/W = 3.0`
  // fallback only kicks in when no propulsion has landed yet.
  const propRealized = extractPropulsionFromStage(
    liftoffStage?.propulsion,
    mass_prop,
  )
  const thrust_max = propRealized?.thrust_N ?? mass_wet * G0 * 3.0
  const burn_time =
    propRealized?.burn_time_s ??
    (mass_prop > 0 ? Math.max(1.0, mass_prop / (thrust_max / (G0 * 250))) : 6.0)

  // ── Tail fins (heuristic until a tail-fin UI lands) ────────────
  // `finLocation` is a physical topology contract: canard-only must not
  // acquire a second, hidden tail set merely because the WASM DesignSpec
  // has a `fins_tail` slot. Only `both` is allowed to emit both sets.
  const fins_tail: FinSetGeom = {
    count: wantsTail ? finCount : 0,
    root_chord_m: wantsTail ? root_chord : 0,
    tip_chord_m: wantsTail ? root_chord * 0.45 : 0,
    semi_span_m: wantsTail ? d * 1.05 : 0,
    sweep_length_m: wantsTail ? root_chord * 0.25 : 0,
    position_from_nose_m: wantsTail ? nose_length + body_length * 0.85 : 0,
  }

  // ── Canard fins (J-R7.7.5.8 fix F1) ────────────────────────────
  // Read the operator-supplied canard geometry from Page 1.3 when
  // `finLocation` includes a forward control surface. Without this
  // wiring, canard-controlled vehicles (Qabthah1, every ATGM/AAM)
  // had their static margin computed without the canard's forward
  // CN_α contribution — over-stable by 1-3 calibers.
  const has_canard = Boolean(wantsCanard && liftoffStage?.canardGeom)
  const fins_canard: FinSetGeom = has_canard
    ? canardGeomToFinSet(liftoffStage!.canardGeom!, finCount, L)
    : {
        count: 0,
        root_chord_m: 0,
        tip_chord_m: 0,
        semi_span_m: 0,
        sweep_length_m: 0,
        position_from_nose_m: 0,
      }

  // ── Wing (fixed lifting surface) — WING_LIFTING_SURFACE_MODELING_PLAN.md ──
  // Read the operator-authored wing from the Page 1.2 frame panel. When no
  // wing is authored, has_wing stays false ⇒ the static margin + ballistic
  // are computed exactly as before (bit-exact wingless, Rule #20). The wing's
  // lifting-surface effect on the live preview is applied via the TS mirror
  // (web/src/lib/wingLift.ts::applyWingToMargin) because the deployed WASM
  // binary is wing-blind (no emcc to rebuild) — see MOCK_DEBT.
  const wingSpec: WingSetSpec | null = frame.wingSet ?? null
  const has_wing = Boolean(
    wingSpec &&
    wingSpec.count > 0 &&
    wingSpec.span_m > 0 &&
    wingSpec.root_chord_m > 0,
  )
  const wing: WingSetGeom = has_wing
    ? {
        count: Math.max(1, Math.round(wingSpec!.count)),
        root_chord_m: Math.max(0, wingSpec!.root_chord_m),
        tip_chord_m: Math.max(0, wingSpec!.tip_chord_m),
        span_m: Math.max(0, wingSpec!.span_m),
        sweep_deg: wingSpec!.sweep_deg,
        position_from_nose_m: Math.max(0, wingSpec!.position_from_nose_m),
        incidence_deg: wingSpec!.incidence_deg,
      }
    : defaultWingSetGeom()

  return {
    ...defaultDesignSpec(),
    nose: {
      shape: NoseShape.Ogive,
      length_m: nose_length,
      base_diameter_m: d,
    },
    body: {
      length_m: body_length,
      diameter_m: d,
    },
    fins_tail,
    has_canard,
    fins_canard,
    has_wing,
    wing,
    mass_dry_kg: mass_dry,
    mass_propellant_kg: mass_prop,
    // payload_mass_kg = 0 (metadata only). mass_dry_kg already includes
    // the warhead; adding payload would double-count it.
    payload_mass_kg: payload_mass,
    xcg_dry_m: xcg_dry,
    xcg_full_m: xcg_full,
    thrust_max_N: thrust_max,
    burn_time_s: burn_time,
  }
}
