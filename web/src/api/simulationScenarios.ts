/** Canonical Stage-2 design API. Simulation scenarios never authorize flight. */
import { api } from "./client";
import type { SimulationScenarioDraft } from "@/types/simulationScenario";
import type {
  BuildEnvironment,
  ProvenanceVerification,
} from "./vehicles";

const BASE = "/design/simulation-scenarios";

export interface CompletionRatio {
  visitedPages: string[];
  totalPages: number;
  skippedPages: string[];
  ratio: number;
  autoVisitedVia: string | null;
}

export interface SimulationScenarioSignManifest {
  manifestVersion: 4;
  draftHash: string;
  buildEnvironment: BuildEnvironment;
  vehiclePin: string;
  completionRatio: CompletionRatio;
}

/** Signed design-evidence dependency; the only upstream is VehicleDesign. */
export interface SimulationScenarioChainPin {
  kind: "vehicle";
  targetId: string | null;
  capturedSignedHash: string | null;
  currentSignedHash: string | null;
  matches: boolean;
  reason: string | null;
}

export interface SimulationScenarioChainVerification {
  ok: boolean;
  scenarioSigned: boolean;
  reason: string | null;
  pins: SimulationScenarioChainPin[];
}

export interface SimulationScenarioRecord {
  id: string;
  ownerActor: string;
  draft: SimulationScenarioDraft;
  version: number;
  signedAt: string | null;
  signedBy: string | null;
  signedHash: string | null;
  signedHashAlgorithmVersion: number;
  signedManifest: SimulationScenarioSignManifest | null;
}

export interface SimulationScenarioReadinessGap {
  field: string;
  detail: string;
}

export interface SimulationScenarioSignabilityIssue {
  severity: "error" | "warning" | "info";
  code: string;
  message: string;
  field: string | null;
}

export interface SimulationScenarioSignabilityReport {
  scenarioId: string;
  valid: boolean;
  errorCount: number;
  warningCount: number;
  issues: SimulationScenarioSignabilityIssue[];
}

export type SimulationScenarioListFilter = {
  scenarioType?:
    | "ballistic"
    | "glide"
    | "cruise"
    | "intercept"
    | "data-collection";
  signed?: boolean;
  owner?: string;
};

export function isSimulationScenarioCompletenessError(
  detail: unknown,
): detail is { message: string; gaps: SimulationScenarioReadinessGap[] } {
  return (
    typeof detail === "object" &&
    detail !== null &&
    "gaps" in detail &&
    Array.isArray((detail as { gaps?: unknown }).gaps)
  );
}

export async function createSimulationScenario(
  draft: Partial<SimulationScenarioDraft>,
): Promise<SimulationScenarioRecord> {
  const response = await api.post<SimulationScenarioRecord>(BASE, draft);
  return response.data;
}

export async function listSimulationScenarios(
  filter: SimulationScenarioListFilter = {},
): Promise<SimulationScenarioRecord[]> {
  const response = await api.get<SimulationScenarioRecord[]>(BASE, {
    params: filter,
  });
  return response.data;
}

export async function getSimulationScenario(
  id: string,
): Promise<SimulationScenarioRecord> {
  const response = await api.get<SimulationScenarioRecord>(
    `${BASE}/${encodeURIComponent(id)}`,
  );
  return response.data;
}

export async function validateSimulationScenarioSignability(
  id: string,
): Promise<SimulationScenarioSignabilityReport> {
  const response = await api.get<SimulationScenarioSignabilityReport>(
    `${BASE}/${encodeURIComponent(id)}/validate-signability`,
  );
  return response.data;
}

export async function patchSimulationScenarioDraft(
  id: string,
  patch: Partial<SimulationScenarioDraft>,
  expectedVersion?: number,
): Promise<SimulationScenarioRecord> {
  const config = expectedVersion === undefined
    ? undefined
    : { headers: { "If-Match": String(expectedVersion) } };
  const response = await api.patch<SimulationScenarioRecord>(
    `${BASE}/${encodeURIComponent(id)}/draft`,
    patch,
    config,
  );
  return response.data;
}

export async function signSimulationScenario(
  id: string,
  summary = "",
  expectedVersion?: number,
  acknowledgePartial?: boolean,
): Promise<SimulationScenarioRecord> {
  const body: {
    summary: string;
    expectedVersion?: number;
    acknowledgePartial?: boolean;
  } = { summary };
  if (expectedVersion !== undefined) body.expectedVersion = expectedVersion;
  if (acknowledgePartial === true) body.acknowledgePartial = true;
  const response = await api.post<SimulationScenarioRecord>(
    `${BASE}/${encodeURIComponent(id)}/sign`,
    body,
  );
  return response.data;
}

export async function verifySimulationScenarioSignProvenance(
  id: string,
): Promise<ProvenanceVerification> {
  const response = await api.get<ProvenanceVerification>(
    `${BASE}/${encodeURIComponent(id)}/verify-provenance`,
  );
  return response.data;
}

export async function verifySimulationScenarioChain(
  id: string,
): Promise<SimulationScenarioChainVerification> {
  const response = await api.get<SimulationScenarioChainVerification>(
    `${BASE}/${encodeURIComponent(id)}/verify-chain`,
  );
  return response.data;
}

export type { ProvenanceVerification };
