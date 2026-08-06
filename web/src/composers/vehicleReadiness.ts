// SPDX-License-Identifier: Apache-2.0
//
// F5 — Page 1.9 readiness checklist, extracted to a pure, store-free helper.
//
// Why extract:
//   * The per-stage multi-stage logic is the J-R7.11.0 bug surface (the
//     checklist used to light "✓ propulsion authored" on an empty sustainer
//     carrying the SOLID_DEFAULTS sentinel). Inline in `<script setup>` it
//     was untestable without mounting the page (which spins up WASM +
//     stores); as a pure function the branches are unit-tested directly.
//   * Every row mirrors the backend sign gate
//     (`py_glue/m13_py/server/vehicles.py::_check_completeness`, Rule #3).
//     A signed vehicle cannot inherit unaudited engine defaults, so powered
//     propulsion, mass, aero, and TPS are blocking for single- and
//     multi-stage vehicles.
//
// @req SR-DSN-MULTISTAGE-WIRE-002 SR-UX-WIZARD-REVIEW-001 Rule #3 + Rule #23

import type { VehicleDraft } from '@/types/vehicle'
import type { SimulationScenarioDraft } from '@/types/simulationScenario'
import {
  isStageMassComplete,
  isStageUnpowered,
} from '@/composers/stageMassReadiness'
import { isStagePropulsionDefault } from '@/composers/loadCatalogPropulsion'
import { isTargetTypeCompatible } from '@/types/simulationScenario'
import { isMissionOwnedLauncherConfigReady } from '@/composers/launcherTypeTransition'

export interface ReadinessRow {
  label: string
  labelKey?: string
  labelParams?: Record<string, string | number>
  ok: boolean
  /**
   * True iff this row is mirrored by the server's *blocking* sign gate
   * (`_check_completeness`). `false` rows are advisory audit-trail display
   * that signing never fails on server-side.
   */
  blocking: boolean
}

/**
 * Build the Stage 1.9 readiness checklist for a draft.
 *
 * `hasAuthoredStages` comes from `useVehicleStore.hasAuthoredStages` — it
 * encodes whether every stage carries propulsion that is NOT the literal
 * SOLID_DEFAULTS sentinel (the store owns that comparison so this helper
 * stays free of the sentinel constant).
 */
export function buildVehicleReadinessChecklist(
  draft: VehicleDraft,
  hasAuthoredStages: boolean,
): ReadinessRow[] {
  const base: ReadinessRow[] = [
    {
      label: 'Name set',
      labelKey: 'reviewBody.readinessRows.nameSet',
      ok: draft.name.trim().length > 0,
      blocking: true,
    },
    {
      label: 'Family chosen',
      labelKey: 'reviewBody.readinessRows.familyChosen',
      ok: draft.family !== null,
      blocking: true,
    },
    {
      label: 'Mission class chosen',
      labelKey: 'reviewBody.readinessRows.missionClassChosen',
      ok: draft.missionClass !== null,
      blocking: true,
    },
    {
      label: 'Frame defined',
      labelKey: 'reviewBody.readinessRows.frameDefined',
      ok: draft.frame !== null,
      blocking: true,
    },
    {
      label: 'At least one stage',
      labelKey: 'reviewBody.readinessRows.atLeastOneStage',
      ok: draft.stages.length > 0,
      blocking: true,
    },
  ]

  const canardGeometryRows: ReadinessRow[] = draft.stages.map((stage, i) => {
    const stageLabel = stage.name || String(i + 1)
    const requiresCanardGeometry =
      stage.finLocation === 'canard' || stage.finLocation === 'both'
    return {
      label: `${stageLabel} canard geometry complete`,
      labelKey: 'reviewBody.readinessRows.stageCanardGeometryComplete',
      labelParams: { stage: stageLabel },
      ok: !requiresCanardGeometry || stage.canardGeom != null,
      blocking: true,
    }
  })

  // Append the same physical-authority rows for every stage. Single-stage
  // mass is authored at draft level; multi-stage mass follows the stage-level
  // or sealed-catalog lineage semantics used by the backend.
  const perStage: ReadinessRow[] = draft.stages.flatMap((s, i) => {
    const stageName =
      s.name || (i === 0 ? 'Booster' : i === 1 ? 'Sustainer' : `Stage ${i + 1}`)
    const stageLabel = s.name || String(i + 1)
    // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — "has catalog backing"
    // predicate honours family-default (cloneSource is null on that arm
    // post-plan but the family rep still provides catalog mass).
    const hasLineagePhysicsBacking =
      (draft.physicsLineage?.kind ?? 'scratch') !== 'scratch' ||
      draft.cloneSource != null
    const propulsionMassIsAuthored =
      s.propulsion != null && !isStagePropulsionDefault(s.propulsion)
    const massAuthored =
      draft.stages.length === 1
        ? draft.massProperties != null || hasLineagePhysicsBacking
        : (isStageMassComplete(s, hasLineagePhysicsBacking) &&
            propulsionMassIsAuthored) ||
          hasLineagePhysicsBacking
    return [
      {
        label: `${stageName} propulsion authored`,
        labelKey: 'reviewBody.readinessRows.stagePropulsionAuthored',
        labelParams: { stage: stageLabel },
        // Blocking — mirrors backend `_is_propulsion_authored` per stage.
        ok:
          isStageUnpowered(s) ||
          hasLineagePhysicsBacking ||
          (hasAuthoredStages &&
            s.propulsion !== null &&
            s.propulsion !== undefined),
        blocking: true,
      },
      {
        label: `${stageName} mass authored`,
        labelKey: 'reviewBody.readinessRows.stageMassAuthored',
        labelParams: { stage: stageLabel },
        ok: massAuthored,
        blocking: true,
      },
      {
        label: `${stageName} aero preset selected`,
        labelKey: 'reviewBody.readinessRows.stageAeroPresetSelected',
        labelParams: { stage: stageLabel },
        // GAP 7/8/23 — a null per-stage aero blob is NOT "unconfigured": it
        // INHERITS the rocket-level `draft.aerodynamics` (usePerStageAuthoring
        // `active` fallback + the run-wire per-stage swap in presets.py, where
        // `aero_preset: null` ⇒ the rocket-level scalar applies). Pre-fix this
        // checked `s.aerodynamics != null` only, so authoring aero on the
        // booster (which also writes the rocket-level block) still lit ✗ on
        // every inheriting stage — the checklist contradicted what the
        // operator did. It is only genuinely missing (engine default) when
        // BOTH the stage AND the rocket level are null.
        ok:
          s.aerodynamics != null ||
          draft.aerodynamics != null ||
          hasLineagePhysicsBacking,
        blocking: true,
      },
      {
        label: `${stageName} TPS configured`,
        labelKey: 'reviewBody.readinessRows.stageTpsConfigured',
        labelParams: { stage: stageLabel },
        // Same inheritance semantics as aero above — a null per-stage thermal
        // blob inherits the rocket-level ablation scalars (run wire emits
        // `thermal: null` ⇒ rocket-level applies), so it is "configured" when
        // either the stage OR the rocket level carries a TPS block.
        ok:
          s.thermal != null ||
          draft.thermal != null ||
          hasLineagePhysicsBacking,
        blocking: true,
      },
    ]
  })
  return [...base, ...canardGeometryRows, ...perStage]
}

/**
 * Build the Stage 2.10 mission readiness checklist for a draft.
 *
 * Mirrors the server sign gate `missions.py::_check_completeness` EXACTLY
 * (Rule #3 backend-as-truth): mission type, launch site, target type, the
 * regime↔target consistency invariant (J-R7.52), and a mission-owned Page
 * 2.3 payload whenever a concrete non-free-body launcher is selected.
 *
 * The consistency row only appears once BOTH the regime and the target type are
 * set — a null is already reported by the rows above, so it never double-counts
 * a missing field, and it matches the server's `if mission_type and target_type`
 * guard. Both sides consume the SAME generated coupling table
 * (`MISSION_TYPE_ALLOWED_TARGETS`): the server imports the codegen, this reads
 * the TS mirror via `isTargetTypeCompatible` (Rule #14/#15/#23 — one source).
 *
 * Pre-fix the inline Page 2.10 checklist had only the 3 null-checks while
 * claiming to mirror `_check_completeness` "exactly"; an inconsistent combo
 * (e.g. data-collection + a stationary target) showed all-green readiness then
 * 400'd on sign. Page 2.4 disables those combos and the gate is still fail-loud
 * (Rule #13), but the preview now tells the truth (Rule #11 doc-drift closure).
 */
export function buildMissionReadinessChecklist(
  draft: SimulationScenarioDraft,
): ReadinessRow[] {
  const mt = draft.missionType
  const tt = draft.targetType
  const rows: ReadinessRow[] = [
    {
      label: 'Mission type chosen',
      labelKey: 'missionReviewBody.readinessRows.missionTypeChosen',
      ok: mt !== null,
      blocking: true,
    },
    {
      label: 'Launch site set',
      labelKey: 'missionReviewBody.readinessRows.launchSiteSet',
      ok: draft.launchSite !== null,
      blocking: true,
    },
    {
      label: 'Target type chosen',
      labelKey: 'missionReviewBody.readinessRows.targetTypeChosen',
      ok: tt !== null,
      blocking: true,
    },
  ]
  const launcherType = draft.launchMode?.launcher_type
  if (launcherType != null && launcherType !== 'free_body') {
    rows.push({
      label: 'Launcher configuration owned by mission',
      labelKey: 'missionReviewBody.readinessRows.launcherConfigOwned',
      ok: isMissionOwnedLauncherConfigReady(draft.launchMode),
      blocking: true,
    })
  }
  if (mt !== null && tt !== null) {
    rows.push({
      label: 'Target type valid for mission',
      labelKey: 'missionReviewBody.readinessRows.targetTypeValidForMission',
      ok: isTargetTypeCompatible(mt, tt),
      blocking: true,
    })
  }
  return rows
}

/**
 * The two buckets the review banner (Page 1.9 / 2.10) must present
 * DIFFERENTLY:
 *
 *   * `blockingMissing` — rows the *server* sign gate rejects on
 *     (`vehicles.py` / `missions.py` `_check_completeness`), so signing
 *     returns a hard 400. The banner must say "signing will be rejected",
 *     NOT "signing is still possible".
 *   * `advisoryMissing` — retained for other review surfaces that may add
 *     explicitly advisory rows. Vehicle physics-authority rows are all
 *     blocking and therefore never enter this bucket.
 *
 * F2 closure (Rule #15 + #16): pre-fix the banners ignored the `blocking`
 * flag entirely and lumped both buckets under one "signing is still
 * possible (placeholders kept, engine falls back to defaults)" message —
 * a lie for blocking gaps (the operator was told sign would work, then the
 * server refused it, and pre-finding-#1 with a misleading "check
 * connectivity"). The flag was computed + unit-tested but had no view
 * consumer; this helper is that consumer.
 */
export interface ReadinessSummary {
  blockingMissing: ReadinessRow[]
  advisoryMissing: ReadinessRow[]
}

export function summarizeReadiness(rows: ReadinessRow[]): ReadinessSummary {
  return {
    blockingMissing: rows.filter((r) => !r.ok && r.blocking),
    advisoryMissing: rows.filter((r) => !r.ok && !r.blocking),
  }
}
