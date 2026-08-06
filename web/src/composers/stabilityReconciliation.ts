// SPDX-License-Identifier: Apache-2.0
//
// stabilityReconciliation.ts — J-STAGE1-STABILITY-RECONCILIATION
//
// Closes MOCK_DEBT::sm-card-vs-catalog-stability-reconciliation.
//
// The wizard reads stability from TWO sources:
//   1. Page 1.9 SM card — live WASM Barrowman on the draft's current
//      geometry (heuristic tail fins when no canard is authored).
//   2. Page 3.4 controller picker — catalog stability classification
//      from `compute_rocket_stability.py` (full Barrowman on real
//      catalog geometry, Rule #18 derived).
//
// These disagree when the operator clones a rocket then edits the
// frame: Page 1.9 recomputes on the new geometry, Page 3.4 still
// reads the stale catalog classification. This module provides the
// shared reconciliation logic so both surfaces always agree.
//
// Reconciliation policy:
//   * cloneSource exists AND frame matches catalog → catalog
//     classification is canonical (Rule #18 derived, higher fidelity).
//   * cloneSource exists AND frame was edited → derive classification
//     from the live WASM static margin (catalog is stale).
//   * no cloneSource (scratch/family-default) → derive from live WASM
//     static margin (no catalog truth to defer to).
//   * F-FE-5 SAFETY FALLBACK (Rule #18 F14): when we can NEITHER confirm
//     the frame matches (catalog geometry absent) NOR derive a live class
//     (WASM margin not yet available), but the catalog DID publish an
//     explicit classification, trust the catalog rather than returning
//     null. Returning null meant "no filter" → the picker showed PID for
//     a catalog-unstable airframe (the catastrophic physics-blind picker).
//     This is strictly fail-safe: any path where a live margin exists is
//     unchanged; we only fall back to the catalog's own derived verdict
//     when no better signal exists. Real catalog entries always carry
//     geometry, so in production this only fires during the brief
//     pre-WASM transient — where showing the catalog verdict is safer
//     than briefly showing every controller.
//
// @req SR-DSN-STABILITY-RECONCILIATION-001
// @req Rule #18 (derive-cache-verify) + Rule #23 (single SSOT)

import type { VehicleDraft } from "@/types/vehicle";

export type StabilityClassification = "stable" | "marginal" | "unstable";

export interface StabilityReconciliationInput {
  /** The operator's draft. */
  draft: VehicleDraft;
  /** The catalog rocket id this draft points at (from resolveLineagePresetId). */
  presetId: string | null;
  /** The catalog's stability classification (from propertiesById[presetId]?.stability?.classification). */
  catalogClassification: StabilityClassification | null;
  /** The live WASM static margin in calibers (worst-case: min of wet/dry). */
  liveStaticMarginCal: number | null;
  /** The catalog's geometry length_m (from propertiesById[presetId]?.geometry?.length_m). */
  catalogLengthM: number | null;
  /** The catalog's geometry diameter_m (from propertiesById[presetId]?.geometry?.diameter_m). */
  catalogDiameterM: number | null;
}

export interface StabilityReconciliationResult {
  /** The reconciled classification both pages should display/use. */
  classification: StabilityClassification | null;
  /** WHY this source was chosen — drives UI tooltips + test assertions. */
  source: "catalog" | "live-wasm" | "none";
  /** True when the frame matches the catalog (clone unedited). */
  frameMatchesCatalog: boolean;
}

const FRAME_TOLERANCE_M = 1e-4;

/**
 * Check whether the draft's frame matches the catalog's geometry.
 * When true, the catalog stability classification is canonical
 * (Rule #18 — derived from the same geometry the operator sees).
 */
export function frameMatchesCatalog(
  draft: VehicleDraft,
  catalogLengthM: number | null,
  catalogDiameterM: number | null,
): boolean {
  if (catalogLengthM == null || catalogDiameterM == null) return false;
  const frame = draft.frame;
  if (!frame) return false;
  const lengthMatch =
    Math.abs(frame.length_m - catalogLengthM) < FRAME_TOLERANCE_M;
  const diameterMatch =
    Math.abs(frame.diameter_m - catalogDiameterM) < FRAME_TOLERANCE_M;
  return lengthMatch && diameterMatch;
}

/**
 * Derive a stability classification from a live static-margin value
 * (in calibers). Mirrors the `classifyStaticMargin` thresholds used
 * by Page 1.9's traffic light + `compute_rocket_stability.py`'s
 * classification bands:
 *
 *   SM < 0    → unstable
 *   0 ≤ SM < 1 → marginal (barely stable — needs active control)
 *   SM ≥ 1    → stable
 */
export function classifyFromLiveMargin(
  smCal: number | null,
): StabilityClassification | null {
  if (smCal == null || !Number.isFinite(smCal)) return null;
  if (smCal < 0) return "unstable";
  if (smCal < 1.0) return "marginal";
  return "stable";
}

/**
 * Reconcile the catalog and live stability classifications into a
 * single canonical answer. Both Page 1.9 and Page 3.4 call this
 * with the same inputs so they always agree (Rule #23).
 */
export function reconcileStability(
  input: StabilityReconciliationInput,
): StabilityReconciliationResult {
  const { draft, presetId, catalogClassification, liveStaticMarginCal,
          catalogLengthM, catalogDiameterM } = input;

  const matches = frameMatchesCatalog(draft, catalogLengthM, catalogDiameterM);

  if (presetId && matches && catalogClassification) {
    return {
      classification: catalogClassification,
      source: "catalog",
      frameMatchesCatalog: matches,
    };
  }

  const liveClass = classifyFromLiveMargin(liveStaticMarginCal);
  if (liveClass) {
    return {
      classification: liveClass,
      source: "live-wasm",
      frameMatchesCatalog: matches,
    };
  }

  // F-FE-5 safety fallback (Rule #18 F14): no frame-match confirmation and
  // no live margin to derive from, but the catalog gave us an explicit
  // verdict — defer to it (source still "catalog") instead of returning a
  // null that disables the controller-compatibility filter entirely. The
  // null path is reserved for the genuinely-blind case (scratch draft, no
  // catalog verdict, no live margin).
  if (presetId && catalogClassification) {
    return {
      classification: catalogClassification,
      source: "catalog",
      frameMatchesCatalog: matches,
    };
  }

  return {
    classification: null,
    source: "none",
    frameMatchesCatalog: matches,
  };
}
