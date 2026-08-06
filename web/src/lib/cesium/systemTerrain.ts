// SPDX-License-Identifier: Apache-2.0
//
// Shared Cesium terrain ownership for every geographic map surface.
//
// Policy: configured deployment terrain -> authoritative local Yemen
// terrain -> online worldwide ArcGIS terrain -> disclosed ellipsoid.
// Installation is concurrency-safe and idempotent per Viewer. A connectivity
// refresh advances a generation so a late provider can never overwrite the
// provider selected by a newer policy run.

import { probeAssetExists } from "@/lib/probeAsset";

type CesiumNS = typeof import("cesium");

export const ONLINE_WORLD_TERRAIN_URL =
  "https://elevation3d.arcgis.com/arcgis/rest/services/WorldElevation3D/Terrain3D/ImageServer";

export const LOCAL_YEMEN_TERRAIN_ROOT = "/tiles/terrain/yemen";
export const LOCAL_YEMEN_TERRAIN_LAYER = `${LOCAL_YEMEN_TERRAIN_ROOT}/layer.json`;

export const DEFAULT_TERRAIN_OPERATION_TIMEOUT_MS = 5_000;

export type CesiumTerrainSource =
  | "configured"
  | "online-world"
  | "local-yemen";

export interface CesiumTerrainFailure {
  source: CesiumTerrainSource;
  url: string;
  message: string;
}

export type CesiumTerrainStatus =
  | { state: "loading"; source: null }
  | {
      state: "terrain3d";
      source: CesiumTerrainSource;
      url: string;
      failures: readonly CesiumTerrainFailure[];
    }
  | {
      state: "ellipsoid";
      source: null;
      reason: "not-installed" | "load-failed";
      failures: readonly CesiumTerrainFailure[];
    };

export type CesiumTerrainSettledStatus = Exclude<
  CesiumTerrainStatus,
  { state: "loading" }
>;

export interface EnsureCesiumTerrainOptions {
  /** Explicit deployment source. undefined reads the Vite environment. */
  configuredUrl?: string | null;
  /** false skips every online-world attempt; configured sources remain first. */
  online?: boolean;
  /** Prefer installed HAE terrain so rendered ground matches local physics. */
  preferLocal?: boolean;
  /** Receives loading and final status. Repeated callers join one install. */
  onStatus?: (status: CesiumTerrainStatus) => void;
  /** Test seam; production uses the shared static-asset probe. */
  probeAsset?: (url: string) => Promise<boolean>;
  /** Bound for each manifest probe / provider load operation. */
  timeoutMs?: number;
}

interface LocalTerrainLayerMetadata {
  heightDatum?: unknown;
  sourceHeightDatum?: unknown;
}

async function validateLocalTerrainDatum(layerUrl: string): Promise<void> {
  const response = await fetch(layerUrl, { cache: "no-cache" });
  if (!response.ok) {
    throw new Error(`terrain layer metadata returned HTTP ${response.status}`);
  }
  const metadata = (await response.json()) as LocalTerrainLayerMetadata;
  if (
    metadata.heightDatum !== "WGS84/HAE" ||
    metadata.sourceHeightDatum !== "EGM96/MSL"
  ) {
    throw new Error(
      "terrain layer vertical datum is legacy or unknown; expected " +
        "EGM96/MSL converted to WGS84/HAE",
    );
  }
}

interface TerrainEntry {
  configKey: string;
  generation: number;
  status: CesiumTerrainStatus;
  listeners: Set<(status: CesiumTerrainStatus) => void>;
  promise: Promise<CesiumTerrainSettledStatus>;
}

interface TerrainSelection {
  status: CesiumTerrainSettledStatus;
  provider?: import("cesium").TerrainProvider;
}

interface ResolvedTerrainPolicy {
  configuredUrl: string | null;
  online: boolean;
  preferLocal: boolean;
  configKey: string;
}

const SUPERSEDED = Symbol("superseded terrain installation");
type TerrainSelectionResult = TerrainSelection | typeof SUPERSEDED;

const installations = new WeakMap<import("cesium").Viewer, TerrainEntry>();

function normaliseUrl(raw: string | null | undefined): string | null {
  const trimmed = typeof raw === "string" ? raw.trim() : "";
  if (!trimmed) return null;
  return trimmed.replace(/\/+$/, "");
}

function configuredTerrainUrl(): string | null {
  return normaliseUrl(import.meta.env.VITE_JIHAD_CESIUM_TERRAIN_URL);
}

function resolvePolicy(
  options: EnsureCesiumTerrainOptions,
): ResolvedTerrainPolicy {
  const configuredUrl = normaliseUrl(
    options.configuredUrl === undefined
      ? configuredTerrainUrl()
      : options.configuredUrl,
  );
  const online = options.online !== false;
  const preferLocal = options.preferLocal === true;
  return {
    configuredUrl,
    online,
    preferLocal,
    configKey: JSON.stringify([configuredUrl ?? "", online, preferLocal]),
  };
}

function messageOf(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return String(error);
}

function tileErrorMessage(error: unknown): unknown {
  if (typeof error === "object" && error !== null && "message" in error) {
    return (error as { message?: unknown }).message ?? error;
  }
  return error;
}

function operationTimeoutMs(value: number | undefined): number {
  return typeof value === "number" && Number.isFinite(value) && value > 0
    ? value
    : DEFAULT_TERRAIN_OPERATION_TIMEOUT_MS;
}

function withTimeout<T>(
  operation: Promise<T>,
  timeoutMs: number,
  label: string,
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = globalThis.setTimeout(() => {
      reject(new Error(`${label} timed out after ${timeoutMs} ms`));
    }, timeoutMs);

    operation.then(
      (value) => {
        globalThis.clearTimeout(timer);
        resolve(value);
      },
      (error: unknown) => {
        globalThis.clearTimeout(timer);
        reject(error);
      },
    );
  });
}

function isViewerDestroyed(viewer: import("cesium").Viewer): boolean {
  try {
    return typeof viewer.isDestroyed === "function" && viewer.isDestroyed();
  } catch {
    return true;
  }
}

function isCurrentGeneration(
  viewer: import("cesium").Viewer,
  entry: TerrainEntry,
  generation: number,
): boolean {
  return installations.get(viewer) === entry && entry.generation === generation;
}

function notifyListener(
  entry: TerrainEntry,
  listener: (status: CesiumTerrainStatus) => void,
  status: CesiumTerrainStatus,
): void {
  try {
    listener(status);
  } catch (error) {
    // Status observers are presentation concerns. A broken observer must not
    // reject the provider installation promise or poison the per-Viewer entry.
    entry.listeners.delete(listener);
    console.warn(`[systemTerrain] status listener failed: ${messageOf(error)}`);
  }
}

function notify(entry: TerrainEntry, status: CesiumTerrainStatus): void {
  entry.status = status;
  for (const listener of [...entry.listeners]) {
    notifyListener(entry, listener, status);
  }
}

function failure(
  source: CesiumTerrainSource,
  url: string,
  error: unknown,
): CesiumTerrainFailure {
  return { source, url, message: messageOf(error) };
}

function destroyedSelection(
  source: CesiumTerrainSource,
  url: string,
  failures: readonly CesiumTerrainFailure[],
): TerrainSelection {
  return {
    status: {
      state: "ellipsoid",
      source: null,
      reason: "load-failed",
      failures: [
        ...failures,
        failure(
          source,
          url,
          new Error("viewer destroyed before terrain installation"),
        ),
      ],
    },
  };
}

async function selectTerrain(
  viewer: import("cesium").Viewer,
  Cesium: CesiumNS,
  policy: ResolvedTerrainPolicy,
  probeAsset: (url: string) => Promise<boolean>,
  validateInstalledDatum: boolean,
  timeoutMs: number,
  isCurrent: () => boolean,
): Promise<TerrainSelectionResult> {
  const failures: CesiumTerrainFailure[] = [];

  const tryProvider = async (
    source: CesiumTerrainSource,
    url: string,
    createProvider: () => Promise<import("cesium").TerrainProvider>,
  ): Promise<TerrainSelectionResult | null> => {
    if (!isCurrent()) return SUPERSEDED;
    if (isViewerDestroyed(viewer)) {
      return destroyedSelection(source, url, failures);
    }

    try {
      const provider = await withTimeout(
        Promise.resolve().then(createProvider),
        timeoutMs,
        `${source} terrain provider`,
      );
      if (!isCurrent()) return SUPERSEDED;
      if (isViewerDestroyed(viewer)) {
        return destroyedSelection(source, url, failures);
      }
      provider.errorEvent.addEventListener((tileError: unknown) => {
        console.warn(
          `[systemTerrain] ${source} tile unavailable:`,
          tileErrorMessage(tileError),
        );
      });
      return {
        provider,
        status: {
          state: "terrain3d",
          source,
          url,
          failures: [...failures],
        },
      };
    } catch (error) {
      if (!isCurrent()) return SUPERSEDED;
      const item = failure(source, url, error);
      failures.push(item);
      console.warn(
        `[systemTerrain] ${source} source unavailable: ${item.message}`,
      );
      return null;
    }
  };

  const tryLocal = async (
    source: "local-yemen",
    rootUrl: string,
    layerUrl: string,
  ): Promise<TerrainSelectionResult | null> => {
    if (!isCurrent()) return SUPERSEDED;
    if (isViewerDestroyed(viewer)) {
      return destroyedSelection(source, rootUrl, failures);
    }

    let installed = false;
    try {
      installed = await withTimeout(
        Promise.resolve().then(() => probeAsset(layerUrl)),
        timeoutMs,
        `${source} terrain manifest probe`,
      );
    } catch (error) {
      if (!isCurrent()) return SUPERSEDED;
      const item = failure(source, layerUrl, error);
      failures.push(item);
      console.warn(
        `[systemTerrain] ${source} manifest unavailable: ${item.message}`,
      );
      return null;
    }

    if (!isCurrent()) return SUPERSEDED;
    if (!installed) return null;
    // A legacy MSL cache is structurally readable by Cesium but vertically
    // disagrees with the backend's WGS84/HAE collision surface. Production
    // validates the manifest contents, not merely its existence. Unit callers
    // that provide an explicit probe seam own the synthetic manifest contract.
    if (validateInstalledDatum) {
      try {
        await withTimeout(
          validateLocalTerrainDatum(layerUrl),
          timeoutMs,
          `${source} terrain vertical-datum validation`,
        );
      } catch (error) {
        if (!isCurrent()) return SUPERSEDED;
        const item = failure(source, layerUrl, error);
        failures.push(item);
        console.warn(
          `[systemTerrain] ${source} rejected: ${item.message}`,
        );
        return null;
      }
    }
    if (isViewerDestroyed(viewer)) {
      return destroyedSelection(source, rootUrl, failures);
    }
    return tryProvider(source, rootUrl, () =>
      Cesium.CesiumTerrainProvider.fromUrl(rootUrl, {
        requestVertexNormals: false,
        requestWaterMask: false,
      }),
    );
  };

  if (policy.configuredUrl) {
    const configured = await tryProvider(
      "configured",
      policy.configuredUrl,
      () =>
        Cesium.CesiumTerrainProvider.fromUrl(policy.configuredUrl!, {
          requestVertexNormals: true,
          requestWaterMask: false,
        }),
    );
    if (configured) return configured;
  }

  const tryOnline = () =>
    tryProvider("online-world", ONLINE_WORLD_TERRAIN_URL, () =>
      Cesium.ArcGISTiledElevationTerrainProvider.fromUrl(
        ONLINE_WORLD_TERRAIN_URL,
      ),
    );

  if (policy.online && !policy.preferLocal) {
    const online = await tryOnline();
    if (online) return online;
  }

  // With preferLocal, the backend collision provider and Cinema read the same
  // installed SRTM+EGM96 WGS84/HAE surface even while connected.
  if (policy.configuredUrl !== LOCAL_YEMEN_TERRAIN_ROOT) {
    const yemen = await tryLocal(
      "local-yemen",
      LOCAL_YEMEN_TERRAIN_ROOT,
      LOCAL_YEMEN_TERRAIN_LAYER,
    );
    if (yemen) return yemen;
  }

  if (policy.online && policy.preferLocal) {
    const online = await tryOnline();
    if (online) return online;
  }

  return {
    status: {
      state: "ellipsoid",
      source: null,
      reason: failures.length === 0 ? "not-installed" : "load-failed",
      failures: [...failures],
    },
  };
}

function beginTerrainSelection(
  viewer: import("cesium").Viewer,
  Cesium: CesiumNS,
  entry: TerrainEntry,
  policy: ResolvedTerrainPolicy,
  options: EnsureCesiumTerrainOptions,
): Promise<CesiumTerrainSettledStatus> {
  const generation = entry.generation + 1;
  entry.generation = generation;
  entry.configKey = policy.configKey;
  notify(entry, { state: "loading", source: null });

  let promise!: Promise<CesiumTerrainSettledStatus>;
  promise = Promise.resolve()
    .then(() =>
      selectTerrain(
        viewer,
        Cesium,
        policy,
        options.probeAsset ?? probeAssetExists,
        options.probeAsset === undefined,
        operationTimeoutMs(options.timeoutMs),
        () => isCurrentGeneration(viewer, entry, generation),
      ),
    )
    .then(
      (
        selection,
      ): Promise<CesiumTerrainSettledStatus> | CesiumTerrainSettledStatus => {
        // A newer refresh owns the Viewer. Joining its promise gives every old
        // caller the authoritative final state without allowing a stale write.
        if (
          selection === SUPERSEDED ||
          !isCurrentGeneration(viewer, entry, generation)
        ) {
          return entry.promise;
        }

        let status = selection.status;
        if (selection.provider && selection.status.state === "terrain3d") {
          if (isViewerDestroyed(viewer)) {
            status = destroyedSelection(
              selection.status.source,
              selection.status.url,
              selection.status.failures,
            ).status;
          } else {
            viewer.terrainProvider = selection.provider;
          }
        }
        notify(entry, status);
        return status;
      },
    );
  entry.promise = promise;
  return promise;
}

function createEntry(
  viewer: import("cesium").Viewer,
  policy: ResolvedTerrainPolicy,
  onStatus: ((status: CesiumTerrainStatus) => void) | undefined,
): TerrainEntry {
  const listeners = new Set<(status: CesiumTerrainStatus) => void>();
  if (onStatus) listeners.add(onStatus);
  const entry: TerrainEntry = {
    configKey: policy.configKey,
    generation: 0,
    status: { state: "loading", source: null },
    listeners,
    promise: Promise.resolve({
      state: "ellipsoid",
      source: null,
      reason: "not-installed",
      failures: [],
    }),
  };
  installations.set(viewer, entry);
  return entry;
}

/** Install the current system terrain policy once for a Viewer. */
export function ensureCesiumTerrain(
  viewer: import("cesium").Viewer,
  Cesium: CesiumNS,
  options: EnsureCesiumTerrainOptions = {},
): Promise<CesiumTerrainSettledStatus> {
  const policy = resolvePolicy(options);
  const existing = installations.get(viewer);
  if (existing) {
    if (existing.configKey !== policy.configKey) {
      return Promise.reject(
        new Error(
          "terrain policy changed for one Viewer; use refreshCesiumTerrain after a connectivity or configuration change",
        ),
      );
    }
    if (options.onStatus) {
      existing.listeners.add(options.onStatus);
      notifyListener(existing, options.onStatus, existing.status);
    }
    return existing.promise;
  }

  const entry = createEntry(viewer, policy, options.onStatus);
  return beginTerrainSelection(viewer, Cesium, entry, policy, options);
}

/**
 * Re-run the policy after a connectivity/configuration change.
 *
 * Refresh is generation-safe: any older in-flight provider may settle, but it
 * cannot write to the Viewer or publish a stale final status.
 */
export function refreshCesiumTerrain(
  viewer: import("cesium").Viewer,
  Cesium: CesiumNS,
  options: EnsureCesiumTerrainOptions = {},
): Promise<CesiumTerrainSettledStatus> {
  const policy = resolvePolicy(options);
  let entry = installations.get(viewer);
  if (!entry) {
    entry = createEntry(viewer, policy, options.onStatus);
  } else if (options.onStatus) {
    entry.listeners.add(options.onStatus);
  }
  return beginTerrainSelection(viewer, Cesium, entry, policy, options);
}

export function cesiumTerrainStatusLabel(status: CesiumTerrainStatus): string {
  if (status.state === "loading") return "Loading terrain…";
  if (status.state === "terrain3d") {
    switch (status.source) {
      case "configured":
        return "3D terrain · configured deployment source";
      case "online-world":
        return "Worldwide 3D terrain · ArcGIS World Elevation (online)";
      case "local-yemen":
        return status.failures.some((item) => item.source === "online-world")
          ? "3D terrain · compact offline Yemen cache (~71–76 m; online terrain unavailable)"
          : "3D terrain · compact offline Yemen cache (~71–76 m)";
    }
  }
  return status.reason === "not-installed"
    ? "Smooth globe · Yemen offline terrain not installed"
    : "Smooth globe · terrain unavailable";
}
