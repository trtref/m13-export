/**
 * web/src/composers/lineage.ts — J-CLONESOURCE-SEMANTIC-SPLIT
 * (2026-06-22) — shared lineage-aware id resolver.
 *
 * The 12 cloneSource consumers enumerated by the plan converge on ONE
 * derivation: "which catalog rocket id should this code path use, given
 * the operator's lineage decision?" Pre-plan that question collapsed to
 * `vehicle.draft.cloneSource` and the §54 silent-data-leak followed
 * (a family-default reset wrote cloneSource silently). Post-plan the
 * answer depends on `physicsLineage.kind`:
 *
 *   * `library-clone`  → `cloneSource` (validator guarantees ===
 *                        physicsLineage.representativeId on this arm).
 *   * `family-default` → `physicsLineage.representativeId` (the rep the
 *                        operator borrowed frame/mass shape from via
 *                        Page 1.0 "Reset physics to family defaults").
 *   * `scratch`        → null (operator started blank — no inherited
 *                        physics, no preset id).
 *
 * Callers that need to know HOW they got the id (sim-run audit envelope,
 * Stage-2 status banners) use {@link resolveLineagePresetIdWithSource}
 * instead. Callers that just want the id use {@link resolveLineagePresetId}.
 *
 * This is the SSOT for "which rocket does this draft point at, honestly."
 * Reading `vehicle.draft.cloneSource` directly is allowed only for the
 * legacy-shape backfill in `vehicleRecordToDraft.ts` /
 * `vehicles.py::_backfill_legacy_lineage`.
 * Every other read funnels through this module so `tools/check_clonesource_consumers.py`
 * (Workstream E anti-scope-creep gate) can refuse new direct reads.
 *
 * @req J-CLONESOURCE-SEMANTIC-SPLIT (Workstream C, lane 3 — run-wire)
 * @req Rule #23 (Single SSOT)
 * @req Rule #54 (No Silent Data Leak)
 */
import type { PhysicsLineage, VehicleDraft } from "@/types/vehicle";

export type LineagePresetSource =
  | "library-clone"
  | "family-default"
  | "scratch";

export interface LineagePresetIdResolution {
  /** The catalog id this draft is rooted at, or null if scratch. */
  presetId: string | null;
  /** WHICH channel produced the id — drives audit + UI banner copy. */
  source: LineagePresetSource;
  /**
   * Mirror of `physicsLineage.representativeId` for cheap downstream
   * comparisons (e.g. the run wire's audit envelope checks whether the
   * resolved preset equals the recorded rep).
   */
  representativeId: string | null;
}

function _readLineage(draft: VehicleDraft): PhysicsLineage {
  // Defensive: drafts coming back from legacy v3 storage / pre-plan
  // backend payloads can land here before `_backfill_legacy_lineage` /
  // `_migrateV3ToV4PhysicsLineage` has run. Treat as scratch so the
  // resolver never returns a phantom catalog id.
  return (
    draft.physicsLineage ?? {
      kind: "scratch",
      representativeId: null,
      recordedAt: "",
    }
  );
}

/**
 * Resolve the catalog rocket id this draft points at, honoring the
 * lineage. Returns `null` for scratch drafts.
 */
export function resolveLineagePresetId(draft: VehicleDraft): string | null {
  const lineage = _readLineage(draft);
  if (lineage.kind === "library-clone") {
    // Read `cloneSource` directly here — the validator guarantees it
    // equals representativeId on this arm. We INTENTIONALLY do not fall
    // back to representativeId: if a mid-mutation transient sets
    // cloneSource=null while lineage still reads library-clone, returning
    // null is the honest answer (the operator's pick is in flux). The
    // Pinia store's `update()` backfill + the Pydantic mode='before'
    // backfill keep this transient narrow in real callers.
    return draft.cloneSource ?? null;
  }
  if (lineage.kind === "family-default") {
    return lineage.representativeId ?? null;
  }
  return null;
}

/**
 * Resolve the catalog rocket id AND the channel it came from. Used by
 * the sim-run wire (`useSimStore.runSim`) + the Stage-2 status banners
 * + the signed audit-chain envelope (Workstream D) so they can label
 * the same preset honestly across surfaces.
 */
export function resolveLineagePresetIdWithSource(
  draft: VehicleDraft,
): LineagePresetIdResolution {
  const lineage = _readLineage(draft);
  if (lineage.kind === "library-clone") {
    return {
      presetId: draft.cloneSource ?? null,
      source: "library-clone",
      representativeId: lineage.representativeId,
    };
  }
  if (lineage.kind === "family-default") {
    return {
      presetId: lineage.representativeId ?? null,
      source: "family-default",
      representativeId: lineage.representativeId,
    };
  }
  return {
    presetId: null,
    source: "scratch",
    representativeId: null,
  };
}
