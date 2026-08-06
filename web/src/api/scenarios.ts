/**
 * Sandbox Mode — `/api/scenarios/*` typed client.
 *
 * Mirrors `py_glue/m13_py/server/scenarios.py`. Used by the J-R7.34.8
 * Scenario Library view + J-R7.34.9 Compare view.
 *
 * The axios singleton uses `baseURL = /api`, so every path here is
 * prefix-relative (`/scenarios/...`, not `/api/scenarios/...`).
 *
 * @req SR-DSN-SCENARIO-PERSIST-006
 */
import { api } from "./client";
import {
  postCancellableRun,
  type CancellableRunTransportOptions,
} from "./runCancellation";
export type { CancellableRunTransportOptions } from "./runCancellation";
import type {
  Scenario,
  ScenarioListEntry,
  ScenarioCreate,
  ScenarioUpdate,
  ScenarioRunResponse,
  ScenarioRunOptions,
  CatalogScenarioMode,
} from "@/types/scenario";

/** `POST /api/scenarios` — server stamps id + timestamps; 201 on success. */
export async function createScenario(body: ScenarioCreate): Promise<Scenario> {
  const r = await api.post<Scenario>("/scenarios", body);
  return r.data;
}

/** `POST /api/scenarios/from-catalog/{rocket_id}` — backend-owned catalog mode. */
export async function createScenarioFromCatalog(
  rocketId: string,
  mode: CatalogScenarioMode,
  name?: string,
): Promise<Scenario> {
  const body: { mode: CatalogScenarioMode; name?: string } = { mode };
  if (name?.trim()) body.name = name.trim();
  const r = await api.post<Scenario>(
    `/scenarios/from-catalog/${encodeURIComponent(rocketId)}`,
    body,
  );
  return r.data;
}

/** `GET /api/scenarios` — list (meta projection, sorted newest-first). */
export async function listScenarios(): Promise<ScenarioListEntry[]> {
  const r = await api.get<ScenarioListEntry[]>("/scenarios");
  return r.data;
}

/** `GET /api/scenarios/{id}` — fetch full triplet. 404 if unknown. */
export async function getScenario(id: string): Promise<Scenario> {
  const r = await api.get<Scenario>(`/scenarios/${encodeURIComponent(id)}`);
  return r.data;
}

/**
 * `PUT /api/scenarios/{id}` — last-write-wins patch.
 *
 * Send only the keys the operator touched. Empty body is a valid
 * "touch" that bumps `updatedAt` without changing semantic content.
 */
export async function updateScenario(
  id: string,
  body: ScenarioUpdate,
): Promise<Scenario> {
  const r = await api.put<Scenario>(
    `/scenarios/${encodeURIComponent(id)}`,
    body,
  );
  return r.data;
}

/** `DELETE /api/scenarios/{id}` — 204 on success, 404 if unknown. */
export async function deleteScenario(id: string): Promise<void> {
  await api.delete(`/scenarios/${encodeURIComponent(id)}`);
}

/**
 * `POST /api/scenarios/{id}/run` — convenience dispatch.
 *
 * J-CAT-SCEN.5 wires this through the backend `scenario_run_builder` and
 * the same run service used by `/api/runs`. J-CAT-SCEN.10 also returns the
 * full `runResponse` so Compare can consume backend replay instead of the
 * old TS-only minimal marshaller.
 */
export async function runScenario(
  id: string,
  options: ScenarioRunOptions = {},
  transport?: CancellableRunTransportOptions,
): Promise<ScenarioRunResponse> {
  return postCancellableRun<ScenarioRunResponse>(
    `/scenarios/${encodeURIComponent(id)}/run`,
    options,
    transport,
  );
}

/**
 * J-NCS.B1 — Pre-built scenario templates.
 *
 * Template entry points call this to load a vetted no-control template in
 * one click instead of authoring ~30 wizard pages. The server returns a
 * FRESH Scenario instance with a
 * newly-minted UUID and `kind: 'template'` so subsequent edits persist
 * in the right slot (the canonical template id stays reserved).
 *
 * Returns 404 with `{available_templates: [...]}` if the template id is
 * unknown — the wizard renders that as an actionable error.
 */
export async function loadTemplate(templateId: string): Promise<Scenario> {
  const r = await api.post<Scenario>(
    `/scenarios/templates/${encodeURIComponent(templateId)}`,
  );
  return r.data;
}

/** Canonical id of the J-NCS.B1 founding template. */
export const BALLISTIC_BASELINE_TEMPLATE_ID = "ballistic-baseline" as const;
