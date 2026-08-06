/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * Phase 12.6 J-12.6.3 — GNC config API client.
 *
 * Surfaces the three endpoints registered in
 * ``py_glue/m13_py/server/gnc.py`` so the Stage 3 wizard can stop being
 * pure-localStorage (Backend-First Discipline gap flagged in
 * PROGRESS.md Phase 12.6).
 *
 * Wire format
 * -----------
 *
 * The server accepts BOTH camelCase (the UI's localStorage shape) and
 * snake_case via Pydantic ``populate_by_name=True``. We send camelCase
 * verbatim — no key rewriter.
 *
 * The server emits camelCase too (``response_model_by_alias=True`` on
 * every route) so the response can drop straight back into the UI's
 * typed shape.
 */
import { api } from "./client";
import type { GncDraft } from "@/types/gnc";

// ---------------------------------------------------------------------------
// Response types — mirror the Pydantic models in ``server/gnc.py``
// ---------------------------------------------------------------------------

/**
 * One validation error pinned to a (possibly nested) field path.
 * ``loc`` is ordered outermost → innermost — the UI joins it with `.`
 * for display but keeps the structured form for inline highlighting.
 */
export interface ValidationIssue {
  loc: string[];
  msg: string;
  type: string;
}

/** Stage 3.7 release-gate snapshot. */
export interface ReadinessReport {
  isReady: boolean;
  gaps: string[];
}

/**
 * Result of ``POST /api/gnc-config/validate`` — always returned 200,
 * even on validation failure.
 *
 * On a partial failure, ``config`` holds the sub-set of sections that
 * DID validate (the rest are nulled out) so the UI can still drive
 * its readiness UI off the structured response.
 */
export interface ValidateResult {
  valid: boolean;
  config: GncDraft | null;
  errors: ValidationIssue[];
  /** Predictive/operator warnings; never change structural validity. */
  warnings?: ValidationIssue[];
  readiness: ReadinessReport;
}

export interface GncValidationContext {
  /** Fresh closed-loop/reference prediction used only for reachability warnings. */
  expectedFlightEndS: number;
  /** Human-readable provenance displayed verbatim in the warning. */
  expectedFlightEndSource: string;
  /**
   * Closed evidence taxonomy. A passive no-control diagnostic is deliberately
   * absent: guidance/control can extend the flight, so it is not an upper
   * bound for phase reachability.
   */
  expectedFlightEndBasis: "closed_loop_current" | "mission_reference";
}

/**
 * Result of ``POST /api/gnc-config/compile-to-sim``.
 *
 * ``summary`` is human-readable bullet text; ``compiled`` is a flat
 * key/value map keyed by canonical names ("navigation.backend",
 * "control.gains.kp", …) — the same keys the C++ adapter will use once
 * J-12.6.4 lands. Everything is stringified so the UI can dump the
 * compiled blob into a YAML preview without per-key formatting.
 */
export interface CompileResult {
  summary: string[];
  compiled: Record<string, string>;
}

export interface TemplateInfo {
  name: string;
  title: string;
  description: string;
  config: GncDraft;
}

export interface TemplatesResponse {
  templates: TemplateInfo[];
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

/**
 * J-UI-REACH-PH1.5 + J-ATH-PERSIST-DRIFT — strip run-wire-only fields
 * before the persist/validate POST.
 *
 * The GNC draft carries a small set of operator-authored knobs that are
 * destined for `RunRequest` on `POST /api/runs` but deliberately NOT
 * part of the persist/validate schema (`gnc_config.GncConfig` +
 * `NavigationConfig` are `StrictModel` with `extra="forbid"` so any
 * unknown key trips the release-gate jam pattern already documented
 * inline in `gnc_config.py` around `pitch_program_mode`). Stripping
 * here keeps Page 3.7's auto-validate POST clean while leaving the
 * draft round-trip identity-preserving for everything else.
 *
 *  - `navigation.ekfQDiag` / `navigation.ekfRDiag` (J-UI-REACH-PH1.5) —
 *    EKF process-noise densities + measurement variances destined for
 *    `RunRequest.navigation_params`.
 *  - `control` is projected onto the strict `ControlConfig` allow-list:
 *    `backend`, `gains`, and `threeLoop`. Every other `ControlSpec` field
 *    (`params`, schedules, per-axis/attitude/rate tuning, alpha/altitude hold,
 *    and backend-specific run knobs) belongs to `RunRequest.control_params`.
 *    An allow-list prevents each newly surfaced run knob from jamming the
 *    validation/sign gate with Pydantic `extra="forbid"` (Rule #15).
 *  - `autothrottle` (J-ATH) — speed-hold autothrottle (Mach-hold for
 *    air-breathing cruise). Authored on Page 3.3 + persisted in the
 *    `GncDraft` for UI convenience but consumed by the run pipeline
 *    only (`useSimStore.runSim` → `RunRequest.autothrottle` →
 *    `schemas.AutothrottleParams`). `GncConfig` does NOT have an
 *    `autothrottle` field, so leaving it on the validate body would
 *    surface "autothrottle — Extra inputs are not permitted" (the same
 *    F10 schema-parity drift this strip exists to prevent).
 *
 *  - **10 fault-injection holders** (J-GNC-STRIP-FAULTS 2026-06-08) —
 *    the Live Lab Fault panel writes 10 optional fault-injection
 *    fields onto `GncDraft` for UX convenience (`pogoFault`,
 *    `recontactFault`, `plumeImpingementFault`, `tumbleFault`,
 *    `separationFault`, `engineFaults`, `fcsFault`, `commsFault`,
 *    `powerFault`, `environmentFault`). All 10 are RunRequest-only
 *    (aliases in `schemas.py:3623-3914`); none of them appear on
 *    `GncConfig`. Pre-strip, the operator saw 10 stacked "Extra
 *    inputs are not permitted" errors on Page 3.7 Review the moment
 *    the wizard auto-validated the draft (the screenshot operator
 *    reported on 2026-06-08).
 *
 *    Same Rule #14 + Rule #15 + Rule #23 fix shape as `autothrottle`,
 *    just on a 10-field family. The Rule #61 (Universal Scope
 *    Discipline) audit that introduced this comment block confirmed
 *    these are the ONLY run-wire-only top-level keys today; any
 *    future addition (J-FAULT.5+ injectors etc.) must extend the
 *    `RUN_WIRE_ONLY_FAULT_KEYS` constant below.
 */
// J-GNC-STRIP-FAULTS (2026-06-08) — Rule #23 single source of truth for
// the run-wire-only fault-injection key list. Used by the strip helper
// below + cited by tests that pin the strip contract. Adding a new
// fault holder to `GncDraft` REQUIRES adding its TS key here so the
// next validate POST doesn't 422.
//
// Audit anchor: the 10 entries below are confirmed by
// `grep -nE "^  ([a-zA-Z]+Fault[s]?)\??: " web/src/types/gnc.ts`
// against `grep -nE "alias=\"[a-zA-Z]+Fault[s]?\"" py_glue/m13_py/server/schemas.py`.
// Both greps return the same 10 names — they're a closed set today.
const RUN_WIRE_ONLY_FAULT_KEYS = [
  "pogoFault",
  "recontactFault",
  "plumeImpingementFault",
  "tumbleFault",
  "separationFault",
  "engineFaults",
  "fcsFault",
  "commsFault",
  "powerFault",
  "environmentFault",
] as const;

const LEGACY_CATALOG_GNC_METADATA_KEYS = [
  "sourceRocketId",
  "recommendedGncStatus",
  "controlGainTable",
] as const;

// J-NAV-EKF15-STRIP — nested navigation run-wire-only tuning keys. These mirror
// `NavigationParams.ekf_q_diag` / `ekf_r_diag` / `ekf15_*` (RunRequest.
// navigation_params) and are NOT part of the strict `GncConfig` navigation
// schema. Same strip contract as the fault holders (Rule #23 single source):
// adding a nav run-wire knob to `GncDraft.navigation` REQUIRES listing its TS
// key here, or the next validate/sign POST 422s with "Extra inputs are not
// permitted" (the exact hazard this projection exists to prevent, Rule #15).
const NAVIGATION_RUN_WIRE_ONLY_KEYS = [
  "ekfQDiag",
  "ekfRDiag",
  "ekf15CovFloorAttRad",
  "ekf15CovFloorGyroBiasRadS",
  "ekf15CovFloorAccelBiasMS2",
  "ekf15VelocityAttitudeAoaTolRad",
  "ekf15VelocityAttitudeMinSpeedMS",
  "ekf15GravityLevelingAccelTolMS2",
  "ekf15GravityLevelingSigmaMS2",
  "ekf15ReacquireAttSigmaRad",
  "ekf15ReacquireGyroBiasSigmaRadS",
  "ekf15ReacquireRejectionAccumThreshold",
  "ekf15ReacquireRejectionDecay",
] as const;

// J-FRG — `frgParams` is a large run-wire-only FusedReserveConfig payload.
// `gncMode`, however, is also the release/readiness discriminator, so the
// persist validator must see it and must not require the inert separated
// guidance/control/allocation stack in fused-reserve mode.
const RUN_WIRE_ONLY_MODE_KEYS = ["frgParams"] as const;

function stripNavigationRunWireFields(draft: GncDraft): GncDraft {
  const out: GncDraft = { ...draft };
  // (1) navigation.* run-wire-only tuning: ekfQDiag/ekfRDiag plus the ekf15
  // stability-flooring / velocity-attitude / gravity-leveling / reacquire
  // knobs. All destined for RunRequest.navigation_params, none on the strict
  // GncConfig navigation schema. Driven by NAVIGATION_RUN_WIRE_ONLY_KEYS
  // (Rule #23 single source) so a new nav knob is a one-line list edit.
  if (out.navigation != null) {
    const persistNav = { ...out.navigation };
    for (const key of NAVIGATION_RUN_WIRE_ONLY_KEYS) {
      if (key in persistNav) {
        delete (persistNav as Record<string, unknown>)[key];
      }
    }
    out.navigation = persistNav;
  }
  // (1b) ControlConfig is a strict three-field persist contract. Project the
  // richer frontend ControlSpec onto that allow-list rather than maintaining
  // an ever-growing deny-list of run-wire fields. The source draft remains
  // untouched, so the UI, run builder, flight-package compiler, and draft store retain
  // the complete operator/catalog tuning.
  if (out.control != null) {
    const control = out.control;
    out.control = {
      backend: control.backend,
      ...(control.gains !== undefined ? { gains: control.gains } : {}),
      ...(control.threeLoop !== undefined
        ? { threeLoop: control.threeLoop }
        : {}),
    };
  }
  // (2) autothrottle — run-wire-only top-level field (J-ATH).
  //
  // J-ATH-STRIP-DELETE-NOT-NULL (2026-06-08) — Pydantic `StrictModel`
  // with `extra="forbid"` rejects ANY unknown key, regardless of its
  // value. Setting `autothrottle = null` (the pre-fix behaviour) was
  // ineffective — the server STILL returned "autothrottle — Extra
  // inputs are not permitted" because the KEY was still in the body.
  // Verified live via `curl POST /api/gnc-config/validate` with
  // `{"autothrottle":null, ...}` — the server rejected it.
  //
  // The correct fix DELETES the key entirely so the wire body's
  // shape matches the Pydantic model exactly (Rule #14). The `delete`
  // operator is the right tool here — we want the key GONE, not
  // assigned to a sentinel.
  if ("autothrottle" in out) {
    delete (out as Partial<GncDraft>).autothrottle;
  }
  // (2b) tuning — REMOVED field (J-D2.TUNING-DELETE). `GncDraft.tuning` no
  // longer exists, but a legacy localStorage draft persisted before the
  // deletion still carries `tuning: null` at runtime. Same StrictModel
  // `extra="forbid"` hazard as autothrottle — delete the key so the validate
  // body matches the (now tuning-less) `gnc_config.GncConfig` shape exactly.
  if ("tuning" in out) {
    delete (out as Record<string, unknown>).tuning;
  }
  // (3) 10 fault-injection holders — run-wire-only top-level fields
  // (J-GNC-STRIP-FAULTS 2026-06-08). Same delete-not-null contract as
  // autothrottle above. Driven by the `RUN_WIRE_ONLY_FAULT_KEYS`
  // single-source list (Rule #23) so adding a new fault holder is a
  // one-line edit at the top of this file rather than a scattered
  // grep-and-paste hazard.
  for (const key of RUN_WIRE_ONLY_FAULT_KEYS) {
    if (key in out) {
      delete (out as Partial<GncDraft>)[key];
    }
  }
  // (3b) frgParams — the full inline override remains run-wire-only.
  // `gncMode` deliberately stays in the persist projection so the server can
  // select the matching readiness contract.
  for (const key of RUN_WIRE_ONLY_MODE_KEYS) {
    if (key in out) {
      delete (out as unknown as Record<string, unknown>)[key];
    }
  }
  // (4) visitedPages — J-R7.RULE82.GNC UI-only field for completion-ratio
  // tracking. GncConfig (StrictModel extra=forbid) doesn't have it; the
  // backend reads it from the approval's verdictSnapshot, not the validate
  // body. Same delete-not-null contract as autothrottle above.
  if ("visitedPages" in out) {
    delete (out as Partial<GncDraft>).visitedPages;
  }
  // (4b) flightPackageQualification — sign-time release evidence. It belongs
  // to the free-form durable GNC record so signedHash can seal the Live Lab
  // qualification summary. It is not part of strict GncConfig validation or
  // compile-to-sim, so remove it from those projection bodies.
  if ("flightPackageQualification" in out) {
    delete (out as Partial<GncDraft>).flightPackageQualification;
  }
  // (5) Legacy catalog metadata — no longer part of strict GncDraft. New
  // catalog projection keeps this in Scenario provenance/completeness, but
  // old saved scenarios/localStorage payloads may still carry these keys.
  for (const key of LEGACY_CATALOG_GNC_METADATA_KEYS) {
    if (key in out) {
      delete (out as unknown as Record<string, unknown>)[key];
    }
  }
  return out;
}

/**
 * Validate a GNC draft.
 *
 * Always resolves successfully (200). Inspect ``valid`` and ``errors``
 * for the verdict. Use this on draft mutation (debounced) to drive
 * inline-error UI without parsing FastAPI's default 422 envelope.
 */
export async function validateGncConfig(
  draft: GncDraft,
  context: GncValidationContext | null = null,
): Promise<ValidateResult> {
  const body = stripNavigationRunWireFields(draft);
  const { data } =
    context === null
      ? await api.post<ValidateResult>("/gnc-config/validate", body)
      : await api.post<ValidateResult>("/gnc-config/validate", body, {
          params: {
            expected_flight_end_s: context.expectedFlightEndS,
            expected_flight_end_source: context.expectedFlightEndSource,
            expected_flight_end_basis: context.expectedFlightEndBasis,
          },
        });
  return data;
}

/**
 * Compile a *valid* GNC draft into the flat sim-config summary.
 *
 * Throws on invalid drafts (the server returns 422). This is the
 * committed compile path — used on Page 3.7 Review when the user
 * presses "Sign", and rejected drafts cannot reach the simulator.
 *
 * J-GNC-COMPILE-STRIP-PARITY (2026-06-08) — applies the SAME
 * `stripNavigationRunWireFields` projection the validate path uses.
 * Pre-fix the compile body was sent verbatim, so `autothrottle` (a
 * run-wire-only field — see strip helper docblock above) tripped the
 * server's `GncConfig` StrictModel `extra="forbid"` with "Extra inputs
 * are not permitted" on Sign — the operator saw the same error the
 * validate strip was designed to prevent, just on a different button.
 * Rule #23 — both committed entry points share one projection.
 */
export async function compileGncConfig(
  draft: GncDraft,
): Promise<CompileResult> {
  const { data } = await api.post<CompileResult>(
    "/gnc-config/compile-to-sim",
    stripNavigationRunWireFields(draft),
  );
  return data;
}

/**
 * Fetch the three vetted starting-point templates (single-stage
 * tactical, boost-glide, sounding). Each template is a fully populated
 * ``GncDraft`` that passes ``is_ready()`` server-side, so a freshly
 * loaded template is releasable without further edits.
 */
export async function fetchGncTemplates(): Promise<TemplatesResponse> {
  const { data } = await api.get<TemplatesResponse>("/gnc-config/templates");
  return data;
}

// ---------------------------------------------------------------------------
// Versioned GNC draft store — Rule #71 (Mutation Concurrency) + Rule #70
// (Workflow Atomicity) closure for GNC.
//
// Mirrors the vehicles.ts / missions.ts API client pattern: create a
// server-side record, PATCH with If-Match for OCC, and pass draftId +
// expectedVersion to the sign flow.
// ---------------------------------------------------------------------------

export interface GncRecord {
  id: string;
  ownerActor: string;
  draft: Record<string, unknown>;
  version: number;
  signedAt: string | null;
  signedBy: string | null;
  signedHash: string | null;
  /** Plan §E.2 (J-MARGINS-MIGRATE) — Jackson §VII margin-gate outcome
   *  recorded at sign time: `{ status: 'passed' | 'waived', ... }`.
   *  `null` for records signed before the gate existed. */
  signMarginGate: Record<string, unknown> | null;
  createdAt: string | null;
  lastEditedAt: string | null;
}

export async function createGncDraft(draft: GncDraft): Promise<GncRecord> {
  const { data } = await api.post<GncRecord>("/gnc-config/drafts", draft);
  return data;
}

export async function getGncDraft(id: string): Promise<GncRecord> {
  const { data } = await api.get<GncRecord>(
    `/gnc-config/drafts/${encodeURIComponent(id)}`,
  );
  return data;
}

export async function patchGncDraft(
  id: string,
  patch: Partial<GncDraft>,
  expectedVersion?: number,
): Promise<GncRecord> {
  const config =
    expectedVersion !== undefined
      ? { headers: { "If-Match": String(expectedVersion) } }
      : undefined;
  const { data } = await api.patch<GncRecord>(
    `/gnc-config/drafts/${encodeURIComponent(id)}`,
    patch,
    config,
  );
  return data;
}

export async function signGncDraft(
  id: string,
  summary: string = "",
  expectedVersion?: number,
  vehiclePresetId?: string,
  vehicleStageCount?: number,
): Promise<GncRecord> {
  const { data } = await api.post<GncRecord>(
    `/gnc-config/drafts/${encodeURIComponent(id)}/sign`,
    // vehiclePresetId carries the catalog lineage of the vehicle this GNC
    // was tuned against — the server runs the Jackson §VII margin gate on
    // it (plan §E.2, Rule #76). Absent ⇒ recorded no-lineage waiver.
    { summary, expectedVersion, vehiclePresetId, vehicleStageCount },
  );
  return data;
}
