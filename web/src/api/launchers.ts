// SPDX-License-Identifier: Apache-2.0
//
// web/src/api/launchers.ts — Launcher registry + auto-derive client.
//
// Companion to `py_glue/m13_py/server/launchers.py` (the FastAPI
// surface) — closes the wizard form generator's data dependency for
// G4 (MOCK_DEBT::launcher-config-form-deferred, J-R7.21.16).
//
// Two functions, mirroring the two endpoints:
//
//   * `fetchLauncherList()`          — GET /api/launchers
//     Returns every registered archetype with its full JSON Schema. The
//     C++ launcher registry is populated at static-init and never
//     mutates, so the list is cached for the page lifetime (Rule #23 —
//     one fetch per session).
//
//   * `deriveLauncherConfig(archetype, length, diameter)`
//     POST /api/launchers/{id}/derive
//     Returns the AUTO-DERIVED per-field config the run pipeline would
//     use for a given rocket geometry. Same helper the server uses in
//     `presets._resolve_launcher_config` (Rule #23 single source); the
//     wizard captures these values in the mission-owned launcher config
//     so display, signability, and execution consume the same artifact.
//
// Provenance discipline (Rule #36 + Rule #34)
// -------------------------------------------
// Every derived field carries an explicit `source: "auto_derived"` tag
// so the LauncherConfigForm can render the `<EstimateBadge>` only on
// auto-derived starting values — the operator's manual entries are
// authoritative (no badge).

import type { LauncherArchetype } from "@/types/rocket";

import { api } from "./client";

// ─── Wire types — mirror the Pydantic shapes in launchers.py ───────────

/**
 * Subset of JSON Schema we actually consume — the C++ registry only
 * uses `type` (always "number" or "integer" for now), `minimum`,
 * `maximum`, and `description`. Keeping this narrow keeps the form
 * generator honest: a future schema feature has to be added here
 * EXPLICITLY (Rule #14) instead of silently rendering as a fallback
 * text input.
 */
export interface LauncherParamProperty {
  type?: "number" | "integer" | "string" | "boolean" | "object";
  minimum?: number;
  maximum?: number;
  description?: string;
  enum?: string[];
  properties?: Record<string, LauncherParamProperty>;
  /**
   * Free-form rest — the wizard ignores anything it doesn't recognise
   * rather than guessing. Keeps us honest about schema-feature scope.
   */
  [extra: string]: unknown;
}

export interface LauncherParamSchema {
  type?: "object";
  required?: string[];
  properties?: Record<string, LauncherParamProperty>;
  [extra: string]: unknown;
}

export interface LauncherEntry {
  id: LauncherArchetype;
  displayName: string;
  description: string;
  reference: string;
  dal: "A" | "B" | "C" | "D";
  availability:
    | "available"
    | "beta"
    | "experimental"
    | "deprecated"
    | "unavailable";
  requiredCapabilities: string[];
  applicablePhases: string[];
  /**
   * J-LAUNCH-MODE-SSOT — launch modes (`ground` / `air` / `ship`) this
   * archetype is physically valid in. The SINGLE SOURCE OF TRUTH for the
   * Stage 2.3 mode→archetype picker: `Page23LaunchSetup.vue` derives its
   * mode-applicability from this list instead of a hand-maintained map, so
   * adding/renaming an archetype in the C++ registry can never drift from
   * the UI (mirrors `launchers.py::LauncherEntry.applicable_launch_modes`,
   * which mirrors `AlgorithmMetadata::applicable_launch_modes`).
   */
  applicableLaunchModes: string[];
  paramSchema: LauncherParamSchema;
}

export interface LauncherListResponse {
  archetypes: LauncherEntry[];
}

export type LauncherFieldSource = "auto_derived" | "operator_override";

export interface DerivedFieldEntry {
  value: number;
  source: "auto_derived";
}

export interface LauncherDeriveRequest {
  rocketLengthM: number;
  rocketDiameterM: number;
}

export interface LauncherDeriveResponse {
  launcherType: LauncherArchetype;
  /**
   * Map of `launcher_config` key (snake_case, as the C++ param_schema
   * declares it) → derived value. Empty for archetypes without
   * rocket-driven dimensions (`free_body`, `aircraft_pylon`).
   */
  fields: Record<string, DerivedFieldEntry>;
}

// ─── Cache — registry is immutable per process ─────────────────────────

let _listPromise: Promise<LauncherListResponse> | null = null;

/**
 * Fetch every registered launcher archetype with metadata + the full
 * JSON Schema for `launcher_config`. Cached across the page lifetime
 * because the C++ registry never mutates.
 *
 * Pass `{ force: true }` to bypass the cache (used by tests).
 */
export async function fetchLauncherList(
  opts: { force?: boolean } = {},
): Promise<LauncherListResponse> {
  if (opts.force || _listPromise === null) {
    _listPromise = api
      .get<LauncherListResponse>("/launchers")
      .then((r) => r.data)
      // On failure, drop the cache so the next call retries.
      .catch((err) => {
        _listPromise = null;
        throw err;
      });
  }
  return _listPromise;
}

/** Test helper — clears the in-memory cache. */
export function resetLauncherCacheForTests(): void {
  _listPromise = null;
}

/**
 * Ask the server for the auto-derived `launcher_config` values for a
 * given rocket geometry. Returns one entry per field the run pipeline
 * would populate when `launcher_config` is empty (Rule #23 — the
 * server calls `presets._derive_launcher_config_for_rocket` which is
 * the SAME helper used inside `_resolve_launcher_config`).
 *
 * The wizard materialises these values into the mission-owned
 * `launcher_config` and labels them with an `<EstimateBadge>` (Rule #34).
 * This makes the displayed value identical to the artifact consumed by
 * sign-off and reference-trajectory generation.
 */
export async function deriveLauncherConfig(
  launcherId: LauncherArchetype,
  body: LauncherDeriveRequest,
): Promise<LauncherDeriveResponse> {
  const r = await api.post<LauncherDeriveResponse>(
    `/launchers/${encodeURIComponent(launcherId)}/derive`,
    body,
  );
  return r.data;
}
