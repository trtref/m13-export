import type { CanardGeomSpec, VehicleDraft } from '@/types/vehicle'
import {
  dumpWizardYaml,
  wizardYamlProvenanceHeader,
  type YamlProvenance,
} from './wizard-yaml'

/**
 * Serialize the wizard's draft into the same shape the engine expects in
 * `data/rocket_models/<id>/rocket_properties.yaml` (DESIGN_VISION §3.2).
 *
 * Fields that haven't been captured yet are left as sentinels so the // allow-todo: doc comment describing sentinel pattern
 * file is still parseable and the engine can fall back to defaults.
 *
 * J-R7.7.5.23 — Honest canard wire. Pre-J-R7.7.5.23 this serialiser:
 *   * Hardcoded `fin_location: 'tail'` even when Page 1.3 had the
 *     operator pick `canard` or `both` on the topmost stage.
 *   * Dropped `canardGeom` entirely — the operator authored 6 numeric
 *     fields on Page 1.3, then the signed YAML emitted to disk had no
 *     trace of them.
 * Both gaps violated Rule #16 (Runtime Reachability) and Rule #15
 * (Root-Cause): the wizard's canard authoring **never reached the
 * downstream catalog YAML** that gets signed and consumed by burn /
 * mission paths.
 *
 * Now: `fin_location` comes from the topmost stage's `finLocation` and
 * `canardGeom` is emitted under the `canard` block (matching the
 * `RocketProperties` v2 schema used by the catalog SSOT). Catalog
 * rockets that ship `canardGeom` in their YAML round-trip through the
 * wizard → clone → re-sign cycle without losing data.
 *
 * F1 closure (Rule #31 / #16 / #15) — the per-stage map and the
 * top-level payload now emit EVERY authored field that reaches the
 * simulator: per-stage `propulsion` (the motor — there is no
 * rocket-level motor, so it was previously invisible in the preview),
 * per-stage `mass_properties/aerodynamics/thermal`, the staging-
 * physical behaviour fields (`role/separationMode`),
 * plus rocket-level `payloadMassKg` and `seekerConfig`. Pre-fix the
 * operator reviewed + downloaded a "truth" YAML that silently omitted
 * the engine and payload, so the review surface diverged from what the
 * run pipeline actually consumes. A completeness regression
 * (`vehicle_yaml_completeness.spec.ts`) locks this against re-drift.
 */
function _canardGeomToYaml(c: CanardGeomSpec): Record<string, number> {
  // Pure snake_case both sides since J-R7.8.4 (TS interface
  // CanardGeomSpec uses sweep_deg, not sweepDeg). This helper stays
  // explicit so the on-disk YAML field order is deterministic and so
  // the contract is documented in one place.
  return {
    root_chord_m: c.root_chord_m,
    tip_chord_m: c.tip_chord_m,
    span_m: c.span_m,
    sweep_deg: c.sweep_deg,
    thickness_m: c.thickness_m,
    position_from_tail_m: c.position_from_tail_m,
  }
}

export function vehicleDraftToYaml(
  draft: VehicleDraft,
  provenance?: YamlProvenance,
): string {
  const ref_diameter_m = draft.frame?.diameter_m ?? 0
  const ref_length_m = draft.frame?.length_m ?? 0
  const ref_area_m2 =
    ref_diameter_m > 0 ? Math.PI * (ref_diameter_m / 2) ** 2 : 0

  // Pick fin config + location from the topmost stage (last in launch order).
  // Multi-stage rockets typically mount control surfaces on the upper
  // stage (sustainer), so the topmost stage drives the airframe-level
  // fin choice. Per-stage fin authoring is preserved on the `stages[]`
  // entries below; this rocket-level field is the headline summary.
  const lastStage = draft.stages[draft.stages.length - 1]
  const rocketFinLocation = lastStage?.finLocation ?? 'tail'
  const rocketCanardGeom =
    lastStage?.canardGeom && (lastStage.finLocation === 'canard' || lastStage.finLocation === 'both')
      ? _canardGeomToYaml(lastStage.canardGeom)
      : null

  const payload = {
    // Identity
    name: draft.name || 'untitled',
    family: draft.family,
    mission_class: draft.missionClass,

    // Reference geometry
    ref_diameter_m,
    ref_length_m,
    ref_area_m2,

    // Frame properties (extension over base schema — engine ignores unknown keys)
    // FrameMaterial was REMOVED 2026-05-12 — vaporware cleanup, no consumer
    // in the simulator actually read it.
    frame: draft.frame
      ? {
          length_m: draft.frame.length_m,
          diameter_m: draft.frame.diameter_m,
          fineness_ratio: Number(draft.frame.finenessRatio.toFixed(3)),
          wall_thickness_mm: draft.frame.wallThicknessMm,
        }
      : null,

    // Configuration — honest fin_location + canard block (J-R7.7.5.23).
    config_type: lastStage?.finConfig ?? 'X',
    fin_location: rocketFinLocation,
    canard: rocketCanardGeom,
    num_stages: Math.max(1, draft.stages.length || 1),

    // Legacy rocket-level payload metadata retained only so historical
    // signed/exported YAML round-trips. Current authoring and run builders do
    // not emit it; vehicle dry mass is the sole physical mass authority.
    payload_mass_kg: draft.payloadMassKg ?? null,

    // Stages (booster first) — the FULL per-stage authored content so the
    // signed / exported YAML preserves the authored historical artifact.
    //
    // F1 closure (Rule #31 / #16 / #15): pre-fix this map emitted only
    // index/name/fin_*/canard, silently dropping the
    // authored `propulsion` (the motor — REQUIRED by the multi-stage
    // sign-off gate), the per-stage `mass_properties/aerodynamics/thermal`
    // (Pages 1.6/1.7/1.8), and the staging-behaviour fields
    // physical role/separationMode fields used by the run pipeline.
    stages: draft.stages.map((s) => ({
      index: s.index,
      name: s.name,
      role: s.role ?? null,
      fin_config: s.finConfig,
      fin_count: s.finCount,
      fin_location: s.finLocation,
      canard:
        s.canardGeom && (s.finLocation === 'canard' || s.finLocation === 'both')
          ? _canardGeomToYaml(s.canardGeom)
          : null,
      separation_mode: s.separationMode ?? null,
      separation_device: s.separationDevice
        ? {
            enabled: s.separationDevice.enabled,
            thruster_count: s.separationDevice.thrusterCount,
            force_per_thruster_n: s.separationDevice.forcePerThrusterN,
            duration_s: s.separationDevice.durationS,
            axial_cant_deg: s.separationDevice.axialCantDeg,
            ring_station_from_nose_m:
              s.separationDevice.ringStationFromNoseM,
            ring_radius_m: s.separationDevice.ringRadiusM,
            clocking_offset_deg: s.separationDevice.clockingOffsetDeg,
          }
        : null,
      length_m: s.length_m ?? null,
      // Authored sub-specs (raw shape, matching the rocket-level
      // mass/aero/thermal spread below). `null` ⇒ the stage inherits the
      // rocket-level block. `propulsion` is per-stage ONLY — there is no
      // rocket-level motor — so without this line the YAML never showed a
      // motor at all (the core of F1).
      propulsion: s.propulsion ?? null,
      mass_properties: s.massProperties ?? null,
      aerodynamics: s.aerodynamics ?? null,
      thermal: s.thermal ?? null,
    })),

    // Sentinels for downstream pages — kept as keys so the schema is stable // allow-todo: design-intentional placeholders
    //
    // GAP 7/8/23 — a placeholder MUST name a surface the operator can reach
    // TODAY. Pre-fix these carried pre-J-FIX-WIZARD-NUMBERING (2026-06-08)
    // references: `components` pointed at the retired Page 1.4 (Components
    // moved to Stage 6.0, J-ARCH-HARDWARE-MOVE), and mass/aero/thermal used
    // the OLD internal 1.6/1.7/1.8. After the renumber the operator sees
    // mass=1.4, aero=1.5, thermal=1.6 — so "from Page 1.6" actually pointed
    // at the Thermal tab, and "from Page 1.4" at Mass. They now name the live
    // operator-visible pages / the Stage 6.0 hardware surface (the `→ Stage`
    // arrow mirrors the pyrotechnics sentinel below).
    components: draft.components ?? '# Hardware components → Stage 6.0',
    // J-ARCH-PYRO-MOVE — pyro hardware now in Stage 6.5.
    pyrotechnics: draft.pyrotechnics ?? '# Pyro hardware → Stage 6.5',
    // Seeker design (Stage 1.5b / 3.3b). When non-null it is forwarded to
    // the run as `RunRequest.seeker_override`, so F1 surfaces it here too.
    seeker_config: draft.seekerConfig ?? null,
    mass_properties: draft.massProperties ?? '# TODO: from Page 1.4',
    aerodynamics: draft.aerodynamics ?? '# TODO: from Page 1.5',
    thermal: draft.thermal ?? '# TODO: from Page 1.6',

    // Provenance
    source: draft.source,
    // J-CLONESOURCE-OPT-OUT: YAML export field — operator's library pick, preserved verbatim across save/load
    clone_source: draft.cloneSource,
    created_at: draft.createdAt,
    last_edited_at: draft.lastEditedAt,
  }

  const body = dumpWizardYaml(payload)
  // Provenance banner is opt-in so the completeness / canard regression
  // specs (which call this with one arg + `parse()` the result) see the
  // unchanged body. The wizard UI always passes it (finding #3).
  return provenance ? wizardYamlProvenanceHeader(provenance) + body : body
}
