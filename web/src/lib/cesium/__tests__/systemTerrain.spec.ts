import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  LOCAL_YEMEN_TERRAIN_LAYER,
  LOCAL_YEMEN_TERRAIN_ROOT,
  ONLINE_WORLD_TERRAIN_URL,
  cesiumTerrainStatusLabel,
  ensureCesiumTerrain,
  refreshCesiumTerrain,
  type CesiumTerrainStatus,
} from "../systemTerrain";

interface FakeViewer {
  terrainProvider: unknown;
  destroyed: boolean;
  isDestroyed: () => boolean;
}

function makeViewer(): FakeViewer {
  const viewer: FakeViewer = {
    terrainProvider: { kind: "ellipsoid" },
    destroyed: false,
    isDestroyed: () => viewer.destroyed,
  };
  return viewer;
}

function makeProvider(kind: string) {
  let tileErrorListener: ((error: { message?: string }) => void) | null = null;
  return {
    kind,
    errorEvent: {
      addEventListener: vi.fn(
        (listener: (error: { message?: string }) => void) => {
          tileErrorListener = listener;
        },
      ),
    },
    emitTileError(message: string) {
      tileErrorListener?.({ message });
    },
  };
}

const terrainFromUrl = vi.fn();
const arcGisFromUrl = vi.fn();
const Cesium = {
  CesiumTerrainProvider: { fromUrl: terrainFromUrl },
  ArcGISTiledElevationTerrainProvider: { fromUrl: arcGisFromUrl },
} as unknown as typeof import("cesium");

function typedViewer(viewer: FakeViewer): import("cesium").Viewer {
  return viewer as unknown as import("cesium").Viewer;
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("system terrain policy", () => {
  it("uses a configured terrain source before online or local sources", async () => {
    const viewer = makeViewer();
    const configured = makeProvider("configured");
    const probeAsset = vi.fn(async () => true);
    terrainFromUrl.mockResolvedValue(configured);

    const status = await ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: "https://terrain.example.test/root/",
      online: true,
      probeAsset,
    });

    expect(terrainFromUrl).toHaveBeenCalledWith(
      "https://terrain.example.test/root",
      {
        requestVertexNormals: true,
        requestWaterMask: false,
      },
    );
    expect(arcGisFromUrl).not.toHaveBeenCalled();
    expect(probeAsset).not.toHaveBeenCalled();
    expect(viewer.terrainProvider).toBe(configured);
    expect(status).toMatchObject({ state: "terrain3d", source: "configured" });
  });

  it("uses worldwide ArcGIS terrain online without probing local caches", async () => {
    const viewer = makeViewer();
    const worldwide = makeProvider("worldwide");
    const probeAsset = vi.fn(async () => true);
    arcGisFromUrl.mockResolvedValue(worldwide);

    const status = await ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: true,
      probeAsset,
    });

    expect(arcGisFromUrl).toHaveBeenCalledWith(ONLINE_WORLD_TERRAIN_URL);
    expect(terrainFromUrl).not.toHaveBeenCalled();
    expect(probeAsset).not.toHaveBeenCalled();
    expect(viewer.terrainProvider).toBe(worldwide);
    expect(status).toEqual({
      state: "terrain3d",
      source: "online-world",
      url: ONLINE_WORLD_TERRAIN_URL,
      failures: [],
    });
  });

  it("falls back from a rejected online provider to the Yemen cache", async () => {
    const viewer = makeViewer();
    const yemen = makeProvider("yemen");
    const probeAsset = vi.fn(async (url: string) => {
      return url === LOCAL_YEMEN_TERRAIN_LAYER;
    });
    arcGisFromUrl.mockRejectedValue(new Error("network unreachable"));
    terrainFromUrl.mockResolvedValue(yemen);

    const status = await ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: true,
      probeAsset,
    });

    expect(probeAsset).toHaveBeenCalledTimes(1);
    expect(probeAsset).toHaveBeenCalledWith(LOCAL_YEMEN_TERRAIN_LAYER);
    expect(terrainFromUrl).toHaveBeenCalledWith(LOCAL_YEMEN_TERRAIN_ROOT, {
      requestVertexNormals: false,
      requestWaterMask: false,
    });
    expect(status).toMatchObject({
      state: "terrain3d",
      source: "local-yemen",
      failures: [{ source: "online-world", message: "network unreachable" }],
    });
    expect(viewer.terrainProvider).toBe(yemen);
  });

  it("bounds a stalled online provider and falls back to Yemen", async () => {
    vi.useFakeTimers();
    const viewer = makeViewer();
    const yemen = makeProvider("yemen");
    arcGisFromUrl.mockReturnValue(new Promise<never>(() => undefined));
    terrainFromUrl.mockResolvedValue(yemen);

    const pending = ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: true,
      probeAsset: async (url) => url === LOCAL_YEMEN_TERRAIN_LAYER,
      timeoutMs: 25,
    });
    await vi.advanceTimersByTimeAsync(25);

    await expect(pending).resolves.toMatchObject({
      state: "terrain3d",
      source: "local-yemen",
      failures: [
        {
          source: "online-world",
          message: "online-world terrain provider timed out after 25 ms",
        },
      ],
    });
    expect(viewer.terrainProvider).toBe(yemen);
  });

  it("goes directly to Yemen offline and never calls ArcGIS", async () => {
    const viewer = makeViewer();
    const yemen = makeProvider("yemen");
    const probeAsset = vi.fn(
      async (url: string) => url === LOCAL_YEMEN_TERRAIN_LAYER,
    );
    terrainFromUrl.mockResolvedValue(yemen);

    const status = await ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: false,
      probeAsset,
    });

    expect(arcGisFromUrl).not.toHaveBeenCalled();
    expect(probeAsset.mock.calls.map((call) => call[0])).toEqual([
      LOCAL_YEMEN_TERRAIN_LAYER,
    ]);
    expect(status).toMatchObject({ state: "terrain3d", source: "local-yemen" });
    expect(viewer.terrainProvider).toBe(yemen);
  });

  it("discloses missing offline caches without changing the ellipsoid", async () => {
    const viewer = makeViewer();
    const original = viewer.terrainProvider;

    const status = await ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: false,
      probeAsset: async () => false,
    });

    expect(arcGisFromUrl).not.toHaveBeenCalled();
    expect(terrainFromUrl).not.toHaveBeenCalled();
    expect(viewer.terrainProvider).toBe(original);
    expect(status).toEqual({
      state: "ellipsoid",
      source: null,
      reason: "not-installed",
      failures: [],
    });
  });

  it("publishes loading before the settled status and joins repeated calls", async () => {
    const viewer = makeViewer();
    const yemen = makeProvider("yemen");
    const statuses: CesiumTerrainStatus[] = [];
    const probeAsset = vi.fn(async () => true);
    terrainFromUrl.mockResolvedValue(yemen);

    const first = ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: false,
      probeAsset,
      onStatus: (status) => statuses.push(status),
    });
    const second = ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: false,
      probeAsset,
    });

    expect(second).toBe(first);
    await Promise.all([first, second]);
    expect(statuses.map((status) => status.state)).toEqual([
      "loading",
      "terrain3d",
    ]);
    expect(probeAsset).toHaveBeenCalledTimes(1);
    expect(terrainFromUrl).toHaveBeenCalledTimes(1);
  });

  it("requires refresh when the connectivity policy changes", async () => {
    const viewer = makeViewer();
    terrainFromUrl.mockResolvedValue(makeProvider("yemen"));
    await ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: false,
      probeAsset: async () => true,
    });

    await expect(
      ensureCesiumTerrain(typedViewer(viewer), Cesium, {
        configuredUrl: null,
        online: true,
      }),
    ).rejects.toThrow("use refreshCesiumTerrain");
  });

  it("refreshes from offline Yemen to worldwide terrain after reconnect", async () => {
    const viewer = makeViewer();
    const yemen = makeProvider("yemen");
    const worldwide = makeProvider("worldwide");
    terrainFromUrl.mockResolvedValue(yemen);
    arcGisFromUrl.mockResolvedValue(worldwide);

    await ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: false,
      probeAsset: async () => true,
    });
    expect(viewer.terrainProvider).toBe(yemen);

    const status = await refreshCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: true,
      probeAsset: async () => true,
    });

    expect(status).toMatchObject({
      state: "terrain3d",
      source: "online-world",
    });
    expect(viewer.terrainProvider).toBe(worldwide);
    expect(arcGisFromUrl).toHaveBeenCalledWith(ONLINE_WORLD_TERRAIN_URL);
  });

  it("prevents a late pre-refresh provider from overwriting the reconnect result", async () => {
    const viewer = makeViewer();
    const staleYemen = makeProvider("stale-yemen");
    const worldwide = makeProvider("worldwide");
    let resolveStale!: (provider: typeof staleYemen) => void;
    terrainFromUrl.mockReturnValue(
      new Promise<typeof staleYemen>((resolve) => {
        resolveStale = resolve;
      }),
    );
    arcGisFromUrl.mockResolvedValue(worldwide);

    const stalePending = ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: false,
      probeAsset: async () => true,
    });
    await vi.waitFor(() => expect(terrainFromUrl).toHaveBeenCalledTimes(1));

    const refreshed = refreshCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: true,
      probeAsset: async () => true,
    });
    await expect(refreshed).resolves.toMatchObject({
      state: "terrain3d",
      source: "online-world",
    });
    resolveStale(staleYemen);

    await expect(stalePending).resolves.toMatchObject({
      state: "terrain3d",
      source: "online-world",
    });
    expect(viewer.terrainProvider).toBe(worldwide);
    expect(staleYemen.errorEvent.addEventListener).not.toHaveBeenCalled();
  });

  it("does not write a late provider into a destroyed Viewer", async () => {
    const viewer = makeViewer();
    const worldwide = makeProvider("worldwide");
    let resolveProvider!: (provider: typeof worldwide) => void;
    arcGisFromUrl.mockReturnValue(
      new Promise<typeof worldwide>((resolve) => {
        resolveProvider = resolve;
      }),
    );

    const pending = ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: true,
      probeAsset: async () => true,
    });
    await vi.waitFor(() => expect(arcGisFromUrl).toHaveBeenCalledTimes(1));
    viewer.destroyed = true;
    resolveProvider(worldwide);

    await expect(pending).resolves.toMatchObject({
      state: "ellipsoid",
      reason: "load-failed",
      failures: [{ source: "online-world" }],
    });
    expect(viewer.terrainProvider).toEqual({ kind: "ellipsoid" });
  });

  it("attaches a fail-loud tile error listener", async () => {
    const viewer = makeViewer();
    const worldwide = makeProvider("worldwide");
    arcGisFromUrl.mockResolvedValue(worldwide);
    await ensureCesiumTerrain(typedViewer(viewer), Cesium, {
      configuredUrl: null,
      online: true,
    });

    worldwide.emitTileError("tile 13/1/2 failed");

    expect(worldwide.errorEvent.addEventListener).toHaveBeenCalledTimes(1);
    expect(console.warn).toHaveBeenCalledWith(
      "[systemTerrain] online-world tile unavailable:",
      "tile 13/1/2 failed",
    );
  });

  it("uses truthful labels for worldwide, Yemen, and ellipsoid states", () => {
    expect(
      cesiumTerrainStatusLabel({
        state: "terrain3d",
        source: "online-world",
        url: ONLINE_WORLD_TERRAIN_URL,
        failures: [],
      }),
    ).toContain("Worldwide");
    expect(
      cesiumTerrainStatusLabel({
        state: "terrain3d",
        source: "local-yemen",
        url: LOCAL_YEMEN_TERRAIN_ROOT,
        failures: [],
      }),
    ).toContain("offline Yemen");
    expect(
      cesiumTerrainStatusLabel({
        state: "ellipsoid",
        source: null,
        reason: "not-installed",
        failures: [],
      }),
    ).toContain("not installed");
  });
});
