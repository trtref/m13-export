import type { FinSet, RocketSpec } from '@/types/rocket'
import type { StageSpec, VehicleDraft } from '@/types/vehicle'
import { isQabthahFamily } from '@/composers/buildRocket'
import { wingSetToMidBodyFins } from '@/composers/wingSetToFinSet'
import { defaultCanardFinSet } from '@/composers/defaultFinGeometry'

/** Match javelin / fgm-148 ids/names (mirrors buildRocket.isJavelinFamily
 * but local so this module stays independent of the renderer). */
function isJavelinId(id: string): boolean {
  const n = id.replace(/[-_ ]/g, '').toLowerCase()
  return n.startsWith('javelin') || n.startsWith('fgm148')
}

function buildStageTailFins(
  stage: StageSpec,
  stageLength: number,
  bodyRadius: number,
): FinSet | null {
  const loc = stage.finLocation ?? 'tail'
  if (loc !== 'tail' && loc !== 'both') return null
  const root_chord = Math.min(stageLength * 0.22, bodyRadius * 2 * 4.5)
  return {
    count: stage.finCount ?? 4,
    root_chord_m: root_chord,
    tip_chord_m: root_chord * 0.45,
    span_m: bodyRadius * 2 * 1.05,
    sweep_deg: 30,
    thickness_m: bodyRadius * 2 * 0.03,
    position_from_tail_m: 0,
    roll_phase_rad: stage.finConfig === '+' ? 0 : Math.PI / 4,
  }
}

function buildStageCanardFins(
  stage: StageSpec,
  stageLength: number,
  bodyRadius: number,
): FinSet | null {
  const loc = stage.finLocation ?? 'tail'
  if (loc !== 'canard' && loc !== 'both') return null
  const cg = stage.canardGeom ?? null
  const diameter = bodyRadius * 2
  if (cg) {
    return {
      count: stage.finCount ?? 4,
      root_chord_m: cg.root_chord_m,
      tip_chord_m: cg.tip_chord_m,
      span_m: cg.span_m,
      sweep_deg: cg.sweep_deg,
      thickness_m: cg.thickness_m,
      position_from_tail_m: stageLength * 0.65,
      roll_phase_rad: stage.finConfig === '+' ? 0 : Math.PI / 4,
    }
  }
  return defaultCanardFinSet({
    diameter_m: diameter,
    body_length_m: stageLength,
    position_from_tail_m: stageLength * 0.65,
    count: stage.finCount ?? 4,
    config_type: stage.finConfig === '+' ? '+' : 'X',
  })
}

/**
 * Convert an in-progress `VehicleDraft` into a `RocketSpec` the design preview
 * can render. Returns `null` until the draft has at least frame geometry; the
 * wizard keeps its explicit empty state rather than displaying another vehicle.
 *
 * Geometry holes (nose, fins, motor case, nozzle) are filled with the same
 * Barrowman / NASA-1135 defaults `inferGeometry()` uses for YAML-loaded specs,
 * so the in-wizard 3D preview stays visually consistent with the Library.
 */
export function vehicleDraftToSpec(draft: VehicleDraft): RocketSpec | null {
  const frame = draft.frame
  if (!frame || frame.length_m <= 0 || frame.diameter_m <= 0) return null

  const ref_diameter_m = frame.diameter_m
  const ref_length_m = frame.length_m
  const radius = ref_diameter_m / 2
  const ref_area_m2 = Math.PI * radius * radius

  // Stage count from draft.stages (default 1).
  const num_stages = Math.max(1, draft.stages.length || 1)

  // For multi-stage: booster (stages[0]) owns the rocket-tail fins;
  // each upper stage carries its fins in stage_geometries[].fins.
  // For single-stage: the sole stage owns everything (legacy path).
  const boosterStage = draft.stages[0] ?? null
  const lastStage = draft.stages[draft.stages.length - 1]
  const finSourceStage = num_stages >= 2 ? boosterStage : lastStage
  const config_type: 'X' | '+' = finSourceStage?.finConfig ?? 'X'
  const fin_location = finSourceStage?.finLocation ?? 'tail'

  // Family detection: prefer the lineage representative id (e.g.
  // `javelin_lite` / `tomahawk_lite`) so the rendered procedural geometry
  // matches the family the operator started from — whether they cloned
  // it (library-clone arm → representativeId === cloneSource) or seeded
  // physics from it (family-default arm → representativeId is the rep
  // they reset to). Pre-plan this used `cloneSource` directly, which
  // missed the family-default arm entirely (and silently mis-rendered
  // the geometry as a generic ogive once the §54 leak got plugged at
  // other consumers). Final fallback is the typed draft name.
  // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22).
  const familySourceId =
    draft.physicsLineage?.representativeId ||
    // J-CLONESOURCE-OPT-OUT: write path — atomic co-write of cloneSource + physicsLineage on library-clone arm
    draft.cloneSource ||
    draft.name ||
    ''
  const draftFamily = draft.family ?? undefined
  const isQabthah = isQabthahFamily(familySourceId)
  const isJavelin = isJavelinId(familySourceId)
  const isQabthahLike = isQabthah || isJavelin
  const fam = (draftFamily ?? '').toLowerCase()
  const isCruise = fam.includes('cruise')
  const isHGV = fam.includes('hypersonic') || fam.includes('glide')
  const isAAM = fam.includes('air_to_air') || fam === 'aam'
  const isATGM = fam.includes('anti_tank')

  // Nose proportions — mirror the catalog YAML loader's family heuristics so
  // a library rocket does not become a generic ogive cylinder after forking.
  const nose_type = isQabthahLike
    ? 'hemispherical'
    : isHGV || isATGM
      ? 'conical'
      : isCruise
        ? 'parabolic'
        : 'ogive'
  const nose_length = isQabthahLike
    ? Math.min(ref_length_m * 0.10, ref_diameter_m * 1.0)
    : isHGV
      ? Math.min(ref_length_m * 0.08, ref_diameter_m * 0.5)
      : isCruise
        ? Math.min(ref_length_m * 0.15, ref_diameter_m * 3.0)
        : isATGM
          ? Math.min(ref_length_m * 0.12, ref_diameter_m * 2.0)
          : Math.min(ref_length_m * 0.25, ref_diameter_m * 5.0)
  const body_length = Math.max(0.001, ref_length_m - nose_length)

  // Fin geometry — Qabthah gets Javelin-specific small tail fins.
  // GAPS §1.3: tailFins is only emitted when finLocation ∈ {tail, both}.
  // canardFins is emitted when finLocation ∈ {canard, both}.
  const wantsTail = fin_location === 'tail' || fin_location === 'both'
  const wantsCanard = fin_location === 'canard' || fin_location === 'both'

  const tailFins =
    !wantsTail || isHGV
      ? null
      : isJavelin
        ? (() => {
            // FGM-148 Javelin — tail fins visible but smaller than the
            // mid-body blades.
            const rc = Math.min(body_length * 0.08, ref_diameter_m * 1.2)
            return {
              count: 4,
              root_chord_m: rc,
              tip_chord_m: rc * 0.75,
              span_m: ref_diameter_m * 0.95,
              sweep_deg: 12,
              thickness_m: ref_diameter_m * 0.04,
              position_from_tail_m: rc * 1.05,
              roll_phase_rad: config_type === 'X' ? Math.PI / 4 : 0,
            }
          })()
        : isQabthah
          ? (() => {
              const rc = Math.min(body_length * 0.10, ref_diameter_m * 1.6)
              return {
                count: 4,
                root_chord_m: rc,
                tip_chord_m: rc * 0.85,
                span_m: ref_diameter_m * 0.55,
                sweep_deg: 10,
                thickness_m: ref_diameter_m * 0.025,
                position_from_tail_m: rc,
                roll_phase_rad: config_type === 'X' ? Math.PI / 4 : 0,
              }
            })()
          : (() => {
              const scale = isCruise ? 0.6 : 1.0
              const root_chord =
                Math.min(body_length * 0.22, ref_diameter_m * 4.5) * scale
              return {
                count: finSourceStage?.finCount ?? 4,
                root_chord_m: root_chord,
                tip_chord_m: root_chord * 0.45,
                span_m: ref_diameter_m * 1.05 * scale,
                sweep_deg: 30,
                thickness_m: ref_diameter_m * 0.03,
                position_from_tail_m: root_chord,
                roll_phase_rad: config_type === 'X' ? Math.PI / 4 : 0,
              }
            })()

  // Canard geometry — GAPS §5.1.
  // When the operator has captured explicit dimensions in Page 1.3
  // (`lastStage.canardGeom`), they win 1:1 — Sprint 2 control-authority
  // calculations then reflect the actual design instead of a wizard
  // guess. The legacy 40–60 % heuristic is the fallback for drafts that
  // haven't opened the canard panel yet.
  const canardFins = !wantsCanard
    ? null
    : (() => {
        const operatorCanard = finSourceStage?.canardGeom ?? null
        if (operatorCanard) {
          return {
            count: finSourceStage?.finCount ?? 4,
            root_chord_m: operatorCanard.root_chord_m,
            tip_chord_m: operatorCanard.tip_chord_m,
            span_m: operatorCanard.span_m,
            sweep_deg: operatorCanard.sweep_deg,
            thickness_m: operatorCanard.thickness_m,
            position_from_tail_m: operatorCanard.position_from_tail_m,
            roll_phase_rad: config_type === 'X' ? Math.PI / 4 : 0,
          }
        }
        // Heuristic fallback — kept bit-exact for backwards compat with
        // existing drafts and the test_aero_override_e2e fixtures.
        return defaultCanardFinSet({
          diameter_m: ref_diameter_m,
          body_length_m: body_length,
          // Position canards near the front of the body (just aft of the nose).
          position_from_tail_m: body_length - nose_length * 0.5,
          count: finSourceStage?.finCount ?? 4,
          config_type,
        })
      })()

  // Mid-body wings — an authored `wing_set` is the source of truth; family
  // heuristics only fill legacy catalogs that still omit explicit geometry.
  const authoredWingFins = wingSetToMidBodyFins(
    frame.wingSet,
    ref_length_m,
    body_length,
    radius,
    config_type,
  )

  const midBodyFins =
    authoredWingFins ??
    (frame.wingRemoved === true
      ? null
      : isJavelin
        ? {
            count: 4,
            // FGM-148 blades: short chord (≈ diameter) but very wide span
            // (≈ 2.5 × diameter). Almost rectangular, zero sweep — these are
            // flat aerodynamic plates, not airfoils.
            root_chord_m: ref_diameter_m * 1.05,
            tip_chord_m: ref_diameter_m * 1.0,
            span_m: ref_diameter_m * 2.6,
            sweep_deg: 0,
            thickness_m: ref_diameter_m * 0.04,
            // Position between the bright sleeve (0.38–0.58) and the lower
            // dark motor segment, so they straddle the lower stage joint.
            position_from_tail_m: body_length * 0.32,
            roll_phase_rad: config_type === 'X' ? Math.PI / 4 : 0,
          }
        : isCruise
          ? {
              count: 2,
              root_chord_m: Math.min(body_length * 0.32, ref_diameter_m * 5.5),
              tip_chord_m: Math.min(body_length * 0.16, ref_diameter_m * 2.2),
              span_m: ref_diameter_m * 2.8,
              sweep_deg: 35,
              thickness_m: ref_diameter_m * 0.035,
              position_from_tail_m: body_length * 0.48,
              roll_phase_rad: 0,
            }
          : isAAM && ref_length_m > 3.0
            ? {
                count: 4,
                root_chord_m: Math.min(
                  body_length * 0.24,
                  ref_diameter_m * 5.0,
                ),
                tip_chord_m: Math.min(body_length * 0.08, ref_diameter_m * 1.6),
                span_m: ref_diameter_m * 0.55,
                sweep_deg: 55,
                thickness_m: ref_diameter_m * 0.02,
                position_from_tail_m: body_length * 0.44,
                roll_phase_rad: config_type === 'X' ? Math.PI / 4 : 0,
              }
            : null)

  // Motor case — same fraction as inferGeometry.
  const motor_case_length = body_length * 0.4
  const motor_case_radius = radius * 0.985
  // Without a thrust curve we don't have a real exit area — derive from a
  // typical area ratio (~6:1 for tactical motors).
  const exit_radius_m = radius * 0.32
  const motor_length = Math.max(ref_diameter_m * 0.6, exit_radius_m * 2.4)

  return {
    // Keep the clone source as spec.id so the renderer's family detectors
    // (isTomahawkFamily, isQabthahFamily, etc.) pick up the right
    // signature parts. The displayed name still uses the operator's
    // typed draft.name.
    id: familySourceId || 'draft',
    name: draft.name || 'Untitled',

    // Mass / inertia — placeholders until Page 1.6 captures them
    mass_dry_kg: 0,
    propellant_mass_kg: 0,
    cg_dry_body_m: [ref_length_m * 0.55, 0, 0],
    cg_propellant_body_m: [ref_length_m * 0.6, 0, 0],
    inertia_dry_kgm2: [0, 0, 0],
    inertia_full_kgm2: [0, 0, 0],

    ref_diameter_m,
    ref_length_m,
    ref_area_m2,
    nozzle_exit_area_m2: Math.PI * exit_radius_m * exit_radius_m,
    // Rule #16 + Rule #14 Gap #1 — forward the wizard wall thickness into
    // the live-preview spec so the 3D viewer + downstream analyzers see
    // the operator's authored value (matches the loader's catalog path).
    wall_thickness_m: (frame.wallThicknessMm ?? 2.0) * 1e-3,

    config_type,
    fin_location,
    num_stages,
    stage_mass_semantics: draft.stageMassSemantics ?? 'component_stack',

    nose: { type: nose_type, length_m: nose_length, base_radius_m: radius },
    body: { length_m: body_length, radius_m: radius },
    tailFins,
    canardFins,
    midBodyFins,
    motor: {
      case_length_m: motor_case_length,
      case_radius_m: motor_case_radius,
      exit_radius_m,
      throat_radius_m: exit_radius_m * 0.45,
      length_m: motor_length,
    },
    // Preserve the canonical family when a catalog rocket becomes an editable
    // draft. Renderer family gates (notably hypersonic lifting bodies) read the
    // same `spec._v2.meta.family` field as catalog-loaded specs.
    _v2: draftFamily
      ? {
          schema_version: { major: 2 },
          stage_mass_semantics: draft.stageMassSemantics ?? 'component_stack',
          meta: {
            id: familySourceId || 'draft',
            display_name: draft.name || 'Untitled',
            family: draftFamily,
          },
        }
      : undefined,
    // J-R7.11.3 Phase D — Wizard-side multi-stage 3D geometry.
    //
    // When the operator picked "Two-stage" or "Multi-stage" on Page 1.1
    // (which set `draft.stages.length >= 2`), render the rocket as
    // stacked cylinders instead of one body. Length split heuristics:
    //
    //   * If every stage carries an authored `length_m`, treat it as the
    //     FULL visual length that Page 1.2 shows to the operator. The
    //     final stage owns the nose/payload, so only its cylindrical
    //     portion sent to the renderer is `length_m - nose_length`.
    //     Without this, the top stage was drawn as cylinder + nose and
    //     the nose looked like an extra piece outside the stage split.
    //   * If lengths are not authored, split body_length proportionally to
    //     mass (heavier stages get longer cylinders — slender-cylinder
    //     density approximation).
    //   * Otherwise equal-split body_length across stages.
    //
    // The booster (stage 0) sits at the tail (-Y in builder frame);
    // upper stages climb toward the nose tip (+Y). Per-stage motor
    // visuals are deferred to Phase F (wizard composer doesn't have
    // a per-stage nozzle UI yet — the rocket-level `motor` above
    // still renders the booster's bell).
    stage_geometries:
      num_stages >= 2
        ? (() => {
            const stagesArr = draft.stages
            const allAuthored = stagesArr.every(
              (s) => s.length_m != null && s.length_m > 0,
            )
            let lengths: number[]
            if (allAuthored) {
              // Every two-stage catalog row is a complete configuration
              // snapshot: row 0 = intact full rocket, row 1 = surviving
              // upper vehicle. Convert those overlapping lengths into two
              // non-overlapping render segments instead of stacking both.
              if (
                stagesArr.length === 2 &&
                stagesArr[0].length_m! > stagesArr[1].length_m!
              ) {
                lengths = [
                  Math.max(
                    0.001,
                    stagesArr[0].length_m! - stagesArr[1].length_m!,
                  ),
                  Math.max(0.001, stagesArr[1].length_m! - nose_length),
                ]
              } else {
                lengths = stagesArr.map((s, idx) =>
                  Math.max(
                    0.001,
                    s.length_m! -
                      (idx === stagesArr.length - 1 ? nose_length : 0),
                  ),
                )
              }
              const sum = lengths.reduce((a, b) => a + b, 0)
              if (sum > 0 && Math.abs(sum - body_length) > 1e-6) {
                const scale = body_length / sum
                lengths = lengths.map((len) => Math.max(0.001, len * scale))
              }
            } else {
              const weights = stagesArr.map((s) => {
                const p = s.propulsion
                if (!p) return 1.0
                return Math.max(
                  0.1,
                  (p.dry_mass_kg ?? 0) + (p.propellant_mass_kg ?? 0),
                )
              })
              const sumW = weights.reduce((a, b) => a + b, 0)
              const fractions =
                sumW > 0
                  ? weights.map((w) => w / sumW)
                  : weights.map(() => 1.0 / num_stages)
              lengths = fractions.map((f) => Math.max(0.05, body_length * f))
            }
            return stagesArr.map((s, idx) => {
              const stageLen = lengths[idx]
              const sharedPhysicalFinSet =
                typeof s.finSetId === 'string' &&
                s.finSetId.length > 0 &&
                stagesArr.some(
                  (other, otherIdx) =>
                    otherIdx !== idx && other.finSetId === s.finSetId,
                )
              return {
                name: s.name || (idx === 0 ? 'Booster' : `Stage ${idx + 1}`),
                length_m: stageLen,
                radius_m: radius,
                fin_set_id: s.finSetId ?? null,
                fin_location_kind: s.finLocation,
                motor: null,
                // A shared set is already drawn once by the intact-vehicle
                // top-level geometry. Do not draw a second tail copy on the
                // upper segment merely because its post-separation reference
                // classifies the same hardware as `tail`.
                fins:
                  idx > 0 && !sharedPhysicalFinSet
                    ? buildStageTailFins(s, stageLen, radius)
                    : null,
                canardFins:
                  idx > 0 && !sharedPhysicalFinSet
                    ? buildStageCanardFins(s, stageLen, radius)
                    : null,
              }
            })
          })()
        : undefined,
  }
}
