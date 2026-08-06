/**
 * J-R7.8.7 BUG-07 — Extract Page 1.9 Review's `buildTemplateInput`.
 *
 * Pre-extraction this lived inline in `Page19Review.vue::<script setup>`
 * and read `(draft.massProperties as Record<string, number>).mass_dry`
 * which always returned `undefined` because the canonical
 * `MassPropertiesSpec` shape is
 *
 *   { wet:{ mass_kg, cg_x_m, inertia_kgm2:[Ixx,Iyy,Izz] },
 *     dry:{ mass_kg, cg_x_m, inertia_kgm2:[Ixx,Iyy,Izz] } }
 *
 * — i.e. nested, not flat. Every `?? 80.0` / `?? 50.0` fallback won,
 * so the C1..C14 template validator silently graded a hardcoded 80 kg
 * dry / 50 kg propellant rocket regardless of what the operator typed
 * on Page 1.6.
 *
 * Extracting the function gives us a pure, store-free seam where we
 * can pin the wet→dry round-trip with vitest fixtures.
 *
 * @req SR-UX-WIZARD-REVIEW-001
 */
import type { TemplateInputDTO } from '@/api/templateValidator'
import type { VehicleDraft } from '@/types/vehicle'
import type { StaticMarginResult } from '@/lib/wasm/types'
import { extractPropulsionFromStage } from './draftToDesignSpec'

/**
 * WASM Barrowman static-margin results for the two loadings the Review page
 * already computes (`useDesignFeedback.staticMargin{Full,Dry}`).
 *
 * GAP-9 (Rule #16 / #31) — pre-fix `buildTemplateInput` hardcoded
 * `xcp_full = xcp_empty = 0`, so the C1..C14 C5 clause always warned
 * "xcp not provided — static margin cannot be verified" even though the
 * Static Margin card on the SAME page was showing a live Barrowman CP
 * (`x_cp_m_from_nose`). Two surfaces on one screen disagreed: the card
 * showed a real margin, the clause said it "cannot be verified".
 *
 * Passing this pair lets the C5 clause verify the EXACT margin the card
 * displays: it reuses both the CP *and* the CG from the same WASM run so
 * `xcp − xcg` matches `(x_cp − x_cg)/d_ref` on the card (Rule #31 — one
 * page, one static-margin truth). Each side is optional/nullable so a
 * still-loading engine (or an isolated unit test) falls back to the
 * legacy behaviour (xcp = 0 ⇒ honest "not verified" warning).
 */
export interface TemplateStaticMargin {
  full: Pick<StaticMarginResult, 'x_cp_m_from_nose' | 'x_cg_m_from_nose'> | null
  dry: Pick<StaticMarginResult, 'x_cp_m_from_nose' | 'x_cg_m_from_nose'> | null
}

function finiteOr(value: number | undefined, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}

/** Conservative last-resort defaults for a wholly empty Page 1.6. */
export const TEMPLATE_INPUT_DEFAULTS = {
  mass_dry: 80.0,
  mass_propellant: 50.0,
  Ixx_full: 5.0,
  Iyy_full: 60.0,
  Izz_full: 60.0,
  Ixx_empty: 3.5,
  Iyy_empty: 35.0,
  Izz_empty: 35.0,
  // CG defaults are relative to length — see `buildTemplateInput`.
  thrust_times_s: [0.0, 0.1, 1.0, 4.0, 5.5, 6.0] as const,
  thrust_newton: [0.0, 1500.0, 1900.0, 1700.0, 200.0, 0.0] as const,
  burn_time_s: 6.0,
  loop_rate_hz: 100.0,
  dt_sim_s: 0.01,
  duration_s: 30.0,
} as const

/**
 * Translate a `VehicleDraft` (the wizard store's working copy) into
 * the flat `TemplateInputDTO` the FastAPI C1..C14 validator expects.
 *
 * Behaviour notes:
 *   * `mass_propellant` is the wet→dry mass delta (Page 1.6 captures
 *     only the two anchors; the engine interpolates between them
 *     along the thrust curve). When the delta is non-positive (an
 *     operator mid-edit, or a draft where wet < dry by accident) we
 *     fall back to the conservative default so the validator can
 *     still surface the genuine missing-input warning rather than
 *     crashing on a negative propellant mass.
 *   * Inertia / CG fields fall back individually so a partially
 *     filled mass spec (e.g. wet mass typed, inertia not) still
 *     forwards the typed numbers and uses defaults only for the
 *     omissions.
 *   * `xcg_full` / `xcg_empty` defaults are *relative to length*, not
 *     absolute, so a 0.2-m rocket and a 10-m rocket both get
 *     plausible placeholders.
 *   * `thrust_times_s` / `thrust_newton` / `burn_time_s` are derived
 *     from the operator's authored propulsion (Page 1.3) via the same
 *     `extractPropulsionFromStage` the design-feedback badges + ballistic
 *     estimator use — so the C6 thrust-profile clause grades the real
 *     motor, not a placeholder (F-1 closure). The placeholder curve is
 *     only used when no peak thrust is derivable (air-breathing kinds, or
 *     propulsion not yet authored). See the inline note below.
 *   * `xcp_full` / `xcp_empty` (+ the matching `xcg_full` / `xcg_empty`)
 *     come from the WASM Barrowman result the Review page already computed
 *     (`staticMargin`), so the C5 static-margin clause verifies the SAME
 *     CP/CG the Static Margin card displays (GAP-9 / Rule #31). When no
 *     result is supplied (engine still loading, or a caller that has no
 *     design feedback) `xcp` stays 0 and C5 emits its honest
 *     "xcp not provided" warning — the legacy behaviour.
 */
export function buildTemplateInput(
  d: VehicleDraft,
  staticMargin?: TemplateStaticMargin | null,
): TemplateInputDTO {
  // Rule #23 — every Review-page surface grades the SAME stage: the last
  // one (sustainer / terminal). `vehicleDraftToDesignSpec` (static margin,
  // T/W, max-Q, ballistic) and the thrust-profile derivation below both
  // read `lastStage`, so the C-clause fin count must read it too. Reading
  // `stages[0]` here let the 14-clause check grade the BOOSTER's fins
  // against the SUSTAINER's motor on a multi-stage draft (Rule #16 — two
  // surfaces disagreeing inside one page).
  const lastStage = d.stages[d.stages.length - 1]
  const finCount = lastStage?.finCount ?? 0

  const mp = d.massProperties
  const wet = mp?.wet ?? null
  const dry = mp?.dry ?? null
  const massDeltaKg = (wet?.mass_kg ?? 0) - (dry?.mass_kg ?? 0)

  const comps = (d.components as Record<string, unknown> | null) ?? null
  const fins = (comps?.finActuators as string[] | undefined) ?? []
  const actuatorCount = fins.filter((id) => !!id).length

  const length_m = d.frame?.length_m ?? 1.0
  const D_body = d.frame?.diameter_m ?? 0.2
  const S_ref = (Math.PI * D_body * D_body) / 4

  // ── Thrust profile (F-1 closure — Rule #16 / Rule #34) ──────────
  //
  // Pre-fix this function hardcoded `TEMPLATE_INPUT_DEFAULTS.{thrust_times_s,
  // thrust_newton, burn_time_s}` — a fictional 1.5 kN / 6 s motor — so the
  // C6 thrust-profile clause graded a placeholder regardless of what the
  // operator authored on Page 1.3. This is the exact BUG-07 pattern (which
  // fixed mass but left the motor hardcoded): the right-rail "Burn time"
  // badge showed the real motor while the 14-clause check graded a
  // different one.
  //
  // Fix: reuse the same `extractPropulsionFromStage` the design-feedback
  // badges + ballistic estimator already consume (Rule #23) so every
  // surface on the Review page agrees. We read the LAST stage's propulsion
  // — matching `vehicleDraftToDesignSpec` (the source for static margin,
  // T/W, max-Q, ballistic) — and pass the same propellant mass so the
  // realized-burn clip (J-R7.7.5.12) stays consistent.
  //
  // The motor spec is a single (thrust, burn) pair, so the faithful curve
  // is a constant-thrust boxcar. A 2-point boxcar satisfies C6 exactly:
  // ≥2 strictly-increasing times, non-negative thrust, |span − burn| ≤ 0.5 s.
  //
  // Fallback to the documented placeholder only when no peak thrust is
  // derivable — air-breathing kinds (ramjet/scramjet, condition-dependent
  // thrust) or propulsion not yet authored — so the validator still runs
  // and surfaces the genuine "C6 default profile" rather than crashing.
  // (`lastStage` is declared at the top of the function — same source as
  // the fin count above, so the whole DTO grades one stage consistently.)
  const realizedThrust = extractPropulsionFromStage(
    lastStage?.propulsion,
    Math.max(0, massDeltaKg),
  )
  const thrust_times_s = realizedThrust
    ? [0, realizedThrust.burn_time_s]
    : [...TEMPLATE_INPUT_DEFAULTS.thrust_times_s]
  const thrust_newton = realizedThrust
    ? [realizedThrust.thrust_N, realizedThrust.thrust_N]
    : [...TEMPLATE_INPUT_DEFAULTS.thrust_newton]
  const burn_time_s = realizedThrust
    ? realizedThrust.burn_time_s
    : TEMPLATE_INPUT_DEFAULTS.burn_time_s

  // ── Static margin CP/CG (GAP-9 closure — Rule #31) ─────────────
  // Reuse the WASM Barrowman CP + CG the Review page already computed so the
  // C5 clause verifies the EXACT margin the Static Margin card shows instead
  // of warning "xcp not provided" while the card displays a live CP. Each
  // field falls back independently: xcp → 0 (C5 emits its honest
  // "not provided" warning), xcg → the massProperties-derived anchor
  // (length-relative default). When the WASM result IS present its CG is the
  // same massProperties source `xcg_*` already used, so the authored case is
  // unchanged bit-for-bit and only the un-authored fallback aligns to the
  // card.
  const xcg_full = finiteOr(
    staticMargin?.full?.x_cg_m_from_nose,
    wet?.cg_x_m ?? length_m * 0.5,
  )
  const xcg_empty = finiteOr(
    staticMargin?.dry?.x_cg_m_from_nose,
    dry?.cg_x_m ?? length_m * 0.45,
  )
  const xcp_full = finiteOr(staticMargin?.full?.x_cp_m_from_nose, 0.0)
  const xcp_empty = finiteOr(staticMargin?.dry?.x_cp_m_from_nose, 0.0)

  return {
    name: d.name,
    family: d.family ?? '',
    stages: Math.max(1, d.stages.length),

    mass_dry: dry?.mass_kg ?? TEMPLATE_INPUT_DEFAULTS.mass_dry,
    // Clamped: a non-positive wet→dry delta means the operator hasn't
    // captured a propellant mass yet (or is mid-edit). Use the
    // conservative default so the validator can still flag the gap.
    mass_propellant:
      massDeltaKg > 0 ? massDeltaKg : TEMPLATE_INPUT_DEFAULTS.mass_propellant,

    Ixx_full: wet?.inertia_kgm2?.[0] ?? TEMPLATE_INPUT_DEFAULTS.Ixx_full,
    Iyy_full: wet?.inertia_kgm2?.[1] ?? TEMPLATE_INPUT_DEFAULTS.Iyy_full,
    Izz_full: wet?.inertia_kgm2?.[2] ?? TEMPLATE_INPUT_DEFAULTS.Izz_full,
    Ixx_empty: dry?.inertia_kgm2?.[0] ?? TEMPLATE_INPUT_DEFAULTS.Ixx_empty,
    Iyy_empty: dry?.inertia_kgm2?.[1] ?? TEMPLATE_INPUT_DEFAULTS.Iyy_empty,
    Izz_empty: dry?.inertia_kgm2?.[2] ?? TEMPLATE_INPUT_DEFAULTS.Izz_empty,

    xcg_full,
    xcg_empty,

    S_ref,
    L_ref: D_body,
    D_body,

    // GAP-9 — WASM Barrowman CP (0 ⇒ C5 warns "xcp not provided"). See the
    // static-margin CP/CG block above.
    xcp_full,
    xcp_empty,

    thrust_times_s,
    thrust_newton,
    burn_time_s,

    fin_count: finCount,
    actuator_count: actuatorCount,

    loop_rate_hz: TEMPLATE_INPUT_DEFAULTS.loop_rate_hz,
    dt_sim_s: TEMPLATE_INPUT_DEFAULTS.dt_sim_s,
    duration_s: TEMPLATE_INPUT_DEFAULTS.duration_s,

    frame_ned_declared: true,
    frame_body_declared: true,

    seeker_enabled: false,
    seeker_kind: '',
  }
}
