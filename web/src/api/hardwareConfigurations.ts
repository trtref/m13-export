/** Thin client for the durable Stage-6 HardwareConfigurationV2 service. */
import type { AxiosResponse } from "axios";

import { api } from "./client";
import type {
  HardwareBuildBinding,
  HardwareConfigurationCreate,
  HardwareConfigurationListFilter,
  HardwareConfigurationPatch,
  HardwareConfigurationRecord,
  HardwareConfigurationRevisionCreate,
  HardwareCatalogV2,
  HardwareEvidenceCaptureRequest,
  HardwareEvidenceRecord,
  HardwareIdentityBinding,
  HardwareLiveBoardSnapshot,
  HardwareMaterializationResult,
  HardwareProbePlan,
  HardwarePreflightFlashRequest,
  HardwarePreflightFlashResponse,
  HardwareSignRequest,
  HardwareSignResponse,
  HardwareTopologyProjection,
  HardwareValidationResult,
  HardwareVersionedResponse,
} from "@/types/hardwareConfiguration";

const HARDWARE_CATALOG_PATH = "/hardware/catalog";
const HARDWARE_CONFIGURATIONS_PATH = "/hardware-configurations";

type ResponseHeaders = {
  get?: (name: string) => unknown;
  etag?: unknown;
  ETag?: unknown;
};

/** Read the exact opaque ETag emitted by the server; absence is a wire error. */
export function readHardwareConfigurationEtag(
  response: Pick<AxiosResponse<unknown>, "headers">,
): string {
  const headers = response.headers as unknown as ResponseHeaders;
  const raw =
    (typeof headers.get === "function" ? headers.get("etag") : undefined) ??
    headers.etag ??
    headers.ETag;
  const value = Array.isArray(raw) ? raw[0] : raw;
  if (typeof value !== "string" || value.trim().length === 0) {
    throw new Error("Hardware configuration response is missing its ETag.");
  }
  return value;
}

function versioned<T>(
  response: AxiosResponse<T>,
): HardwareVersionedResponse<T> {
  return {
    data: response.data,
    etag: readHardwareConfigurationEtag(response),
  };
}

function ifMatch(etag: string): { headers: { "If-Match": string } } {
  if (typeof etag !== "string" || etag.trim().length === 0) {
    throw new TypeError(
      "An exact non-empty ETag is required for this mutation.",
    );
  }
  return { headers: { "If-Match": etag } };
}

function configurationPath(configurationId: string): string {
  return `${HARDWARE_CONFIGURATIONS_PATH}/${encodeURIComponent(configurationId)}`;
}

export async function fetchHardwareCatalogV2(): Promise<HardwareCatalogV2> {
  const response = await api.get<HardwareCatalogV2>(HARDWARE_CATALOG_PATH);
  return response.data;
}

export async function listHardwareConfigurations(
  filter: HardwareConfigurationListFilter = {},
): Promise<HardwareConfigurationRecord[]> {
  const response = await api.get<HardwareConfigurationRecord[]>(
    HARDWARE_CONFIGURATIONS_PATH,
    { params: filter },
  );
  return response.data;
}

export async function createHardwareConfiguration(
  body: HardwareConfigurationCreate,
): Promise<HardwareVersionedResponse<HardwareConfigurationRecord>> {
  const response = await api.post<HardwareConfigurationRecord>(
    HARDWARE_CONFIGURATIONS_PATH,
    body,
  );
  return versioned(response);
}

export async function getHardwareConfiguration(
  configurationId: string,
): Promise<HardwareVersionedResponse<HardwareConfigurationRecord>> {
  const response = await api.get<HardwareConfigurationRecord>(
    configurationPath(configurationId),
  );
  return versioned(response);
}

export async function patchHardwareConfiguration(
  configurationId: string,
  body: HardwareConfigurationPatch,
  etag: string,
): Promise<HardwareVersionedResponse<HardwareConfigurationRecord>> {
  const response = await api.patch<HardwareConfigurationRecord>(
    configurationPath(configurationId),
    body,
    ifMatch(etag),
  );
  return versioned(response);
}

export async function rebindHardwareConfiguration(
  configurationId: string,
  identity: HardwareIdentityBinding,
  etag: string,
): Promise<HardwareVersionedResponse<HardwareConfigurationRecord>> {
  const response = await api.post<HardwareConfigurationRecord>(
    `${configurationPath(configurationId)}/rebind`,
    identity,
    ifMatch(etag),
  );
  return versioned(response);
}

export async function createHardwareConfigurationRevision(
  configurationId: string,
  body: HardwareConfigurationRevisionCreate = {},
): Promise<HardwareVersionedResponse<HardwareConfigurationRecord>> {
  const response = await api.post<HardwareConfigurationRecord>(
    `${configurationPath(configurationId)}/revisions`,
    body,
  );
  return versioned(response);
}

export async function archiveHardwareConfiguration(
  configurationId: string,
  etag: string,
): Promise<HardwareVersionedResponse<HardwareConfigurationRecord>> {
  const response = await api.delete<HardwareConfigurationRecord>(
    configurationPath(configurationId),
    ifMatch(etag),
  );
  return versioned(response);
}

export async function validateHardwareConfiguration(
  configurationId: string,
  etag: string,
): Promise<HardwareVersionedResponse<HardwareValidationResult>> {
  const response = await api.post<HardwareValidationResult>(
    `${configurationPath(configurationId)}/validate`,
    undefined,
    ifMatch(etag),
  );
  return versioned(response);
}

export async function materializeHardwareConfiguration(
  configurationId: string,
  etag: string,
): Promise<HardwareVersionedResponse<HardwareMaterializationResult>> {
  const response = await api.post<HardwareMaterializationResult>(
    `${configurationPath(configurationId)}/materialize`,
    undefined,
    ifMatch(etag),
  );
  return versioned(response);
}

export async function buildHardwareConfiguration(
  configurationId: string,
  etag: string,
): Promise<HardwareVersionedResponse<HardwareBuildBinding>> {
  const response = await api.post<HardwareBuildBinding>(
    `${configurationPath(configurationId)}/build`,
    undefined,
    ifMatch(etag),
  );
  return versioned(response);
}

export async function flashHardwarePreflight(
  configurationId: string,
  body: HardwarePreflightFlashRequest,
  etag: string,
): Promise<HardwareVersionedResponse<HardwarePreflightFlashResponse>> {
  const response = await api.post<HardwarePreflightFlashResponse>(
    `${configurationPath(configurationId)}/preflight/flash`,
    body,
    ifMatch(etag),
  );
  return versioned(response);
}

export async function getHardwareTopology(
  configurationId: string,
): Promise<HardwareTopologyProjection> {
  const response = await api.get<HardwareTopologyProjection>(
    `${configurationPath(configurationId)}/topology`,
  );
  return response.data;
}

export async function getHardwareProbePlan(
  configurationId: string,
): Promise<HardwareProbePlan> {
  const response = await api.get<HardwareProbePlan>(
    `${configurationPath(configurationId)}/probe-plan`,
  );
  return response.data;
}

export async function getHardwareLiveBoardSnapshot(
  configurationId: string,
  resetFirst = true,
): Promise<HardwareLiveBoardSnapshot> {
  const response = await api.get<HardwareLiveBoardSnapshot>(
    `${configurationPath(configurationId)}/live-board-snapshot`,
    { params: { reset_first: resetFirst } },
  );
  return response.data;
}

export async function listHardwareEvidence(
  configurationId: string,
): Promise<HardwareEvidenceRecord[]> {
  const response = await api.get<HardwareEvidenceRecord[]>(
    `${configurationPath(configurationId)}/evidence`,
  );
  return response.data;
}

export async function recordHardwareEvidence(
  configurationId: string,
  body: HardwareEvidenceCaptureRequest,
): Promise<HardwareEvidenceRecord> {
  const response = await api.post<HardwareEvidenceRecord>(
    `${configurationPath(configurationId)}/evidence`,
    body,
  );
  return response.data;
}

export async function signHardwareConfiguration(
  configurationId: string,
  body: HardwareSignRequest,
): Promise<HardwareSignResponse> {
  const response = await api.post<HardwareSignResponse>(
    `${configurationPath(configurationId)}/sign`,
    body,
  );
  return response.data;
}
