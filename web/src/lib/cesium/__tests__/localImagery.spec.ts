// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0

import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  OFFLINE_IMAGERY_MANIFEST_URL,
  addLocalOfflineImagery,
  bestCompleteOpaqueOfflineImagerySourceAt,
} from "@/lib/cesium/localImagery";

interface Harness {
  viewer: import("cesium").Viewer;
  Cesium: typeof import("cesium");
  addImageryProvider: ReturnType<typeof vi.fn>;
  providers: Array<{
    options: Record<string, unknown>;
    errorEvent: { listener?: (error: { message?: string }) => void };
  }>;
  rectangleCalls: number[][];
  destroy: () => void;
}

function makeHarness(): Harness {
  let destroyed = false;
  const providers: Harness["providers"] = [];
  const rectangleCalls: number[][] = [];
  class UrlTemplateImageryProvider {
    readonly options: Record<string, unknown>;
    readonly errorEvent: { listener?: (error: { message?: string }) => void } =
      {};

    constructor(options: Record<string, unknown>) {
      this.options = options;
      this.errorEvent = {
        listener: undefined,
        addEventListener: (listener: (error: { message?: string }) => void) => {
          this.errorEvent.listener = listener;
        },
      } as typeof this.errorEvent;
      providers.push(this);
    }
  }
  class Credit {
    constructor(
      readonly text: string,
      readonly showOnScreen: boolean,
    ) {}
  }
  const addImageryProvider = vi.fn((provider: unknown) => ({ provider }));
  const viewer = {
    isDestroyed: vi.fn(() => destroyed),
    scene: { imageryLayers: { addImageryProvider } },
  } as unknown as import("cesium").Viewer;
  const Cesium = {
    UrlTemplateImageryProvider,
    Credit,
    Rectangle: {
      fromDegrees: vi.fn((...bounds: number[]) => {
        rectangleCalls.push(bounds);
        return { bounds };
      }),
    },
  } as unknown as typeof import("cesium");
  return {
    viewer,
    Cesium,
    addImageryProvider,
    providers,
    rectangleCalls,
    destroy: () => {
      destroyed = true;
    },
  };
}

function source(id: string, url: string, complete = true, transparent = false) {
  return {
    id,
    label: id,
    url,
    minimumLevel: 8,
    maximumLevel: 12,
    rectangle: {
      west: 43.59375,
      south: 13.923403897723347,
      east: 46.40625,
      north: 16.636191878397657,
    },
    tileCount: 10,
    complete,
    credit: `credit-${id}`,
    ...(transparent ? { transparent: true } : {}),
  };
}

function manifestResponse(
  sources: unknown[],
  complete = true,
): Pick<Response, "ok" | "status" | "json"> {
  return {
    ok: true,
    status: 200,
    json: vi.fn(async () => ({
      version: 2,
      complete,
      resolutionProfile: "sanaa-single-source-z12",
      derivation: "downsampled-single-source",
      sourceLevel: 12,
      sources,
    })),
  };
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("manifest-driven local imagery", () => {
  it("installs one coherent Sanaa source with one shared Promise", async () => {
    const fetchMock = vi.fn(
      async () =>
        manifestResponse([
          source(
            "sanaa-uniform",
            "/tiles/sanaa-uniform/{z}/{x}/{y}.jpg",
          ),
        ]) as Response,
    );
    vi.stubGlobal("fetch", fetchMock);
    const harness = makeHarness();

    const first = addLocalOfflineImagery(harness.viewer, harness.Cesium);
    const second = addLocalOfflineImagery(harness.viewer, harness.Cesium);

    expect(first).toBe(second);
    const layers = await first;
    expect(layers).toHaveLength(1);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(OFFLINE_IMAGERY_MANIFEST_URL, {
      cache: "no-store",
      headers: { Accept: "application/json" },
    });
    expect(harness.providers.map((provider) => provider.options.url)).toEqual([
      "/tiles/sanaa-uniform/{z}/{x}/{y}.jpg",
    ]);
    expect(harness.rectangleCalls).toEqual([
      [
        43.5937501,
        13.923403997723347,
        46.4062499,
        16.636191778397657,
      ],
    ]);
  });

  it("selects the uniform Sanaa source only inside its covered rectangle", async () => {
    const sanaa = source(
      "sanaa-uniform",
      "/tiles/sanaa-uniform/{z}/{x}/{y}.jpg",
    );
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => manifestResponse([sanaa])),
    );
    const harness = makeHarness();

    const coveredSource = await bestCompleteOpaqueOfflineImagerySourceAt(
      harness.viewer,
      harness.Cesium,
      44.191,
      15.3694,
    );
    const outsideSource = await bestCompleteOpaqueOfflineImagerySourceAt(
      harness.viewer,
      harness.Cesium,
      42,
      15,
    );

    expect(coveredSource?.id).toBe("sanaa-uniform");
    expect(coveredSource?.maximumLevel).toBe(12);
    expect(outsideSource).toBeNull();
  });

  it("announces and rejects an incomplete Sanaa source", async () => {
    const warning = vi
      .spyOn(console, "warn")
      .mockImplementation(() => undefined);
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        manifestResponse([
          source(
            "sanaa-uniform",
            "/tiles/sanaa-uniform/{z}/{x}/{y}.jpg",
            false,
          ),
        ]),
      ),
    );
    const harness = makeHarness();

    const layers = await addLocalOfflineImagery(harness.viewer, harness.Cesium);

    expect(layers).toHaveLength(0);
    expect(warning.mock.calls.flat().join(" ")).toContain(
      'Ignoring incomplete offline source "sanaa-uniform"',
    );
  });

  it("rejects a source whose zoom differs from the uniform profile", async () => {
    const error = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined);
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        manifestResponse([
          {
            ...source(
              "sanaa-uniform",
              "/tiles/sanaa-uniform/{z}/{x}/{y}.jpg",
            ),
            maximumLevel: 18,
          },
        ]),
      ),
    );
    const harness = makeHarness();

    const layers = await addLocalOfflineImagery(harness.viewer, harness.Cesium);

    expect(layers).toEqual([]);
    expect(error).toHaveBeenCalledWith(
      expect.stringContaining("does not match the sanaa-single-source-z12"),
    );
  });

  it("does not invent a city-only fallback when the manifest is absent", async () => {
    const warning = vi
      .spyOn(console, "warn")
      .mockImplementation(() => undefined);
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: false, status: 404 }) as Response),
    );
    const harness = makeHarness();

    const layers = await addLocalOfflineImagery(harness.viewer, harness.Cesium);

    expect(layers).toHaveLength(0);
    expect(harness.addImageryProvider).not.toHaveBeenCalled();
    expect(warning).toHaveBeenCalledWith(expect.stringContaining("HTTP 404"));
  });

  it("fails loudly without a lying fallback when a present manifest is malformed", async () => {
    const error = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined);
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        status: 200,
        json: vi.fn(async () => ({
          version: 2,
          complete: true,
          resolutionProfile: "sanaa-single-source-z12",
          sources: [],
        })),
      })) as unknown as typeof fetch,
    );
    const harness = makeHarness();

    const layers = await addLocalOfflineImagery(harness.viewer, harness.Cesium);

    expect(layers).toEqual([]);
    expect(harness.addImageryProvider).not.toHaveBeenCalled();
    expect(error).toHaveBeenCalledWith(
      expect.stringContaining("schema version 2"),
    );
  });

  it("does not mutate a Viewer destroyed while its manifest request is pending", async () => {
    let resolveResponse: ((response: Response) => void) | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            resolveResponse = resolve;
          }),
      ),
    );
    const harness = makeHarness();
    const installation = addLocalOfflineImagery(harness.viewer, harness.Cesium);
    harness.destroy();
    resolveResponse?.(
      manifestResponse([
        source(
          "sanaa-uniform",
          "/tiles/sanaa-uniform/{z}/{x}/{y}.jpg",
        ),
      ]) as Response,
    );

    await expect(installation).resolves.toEqual([]);
    expect(harness.addImageryProvider).not.toHaveBeenCalled();
  });

  it("attributes runtime tile errors to the exact manifest source", async () => {
    const warning = vi
      .spyOn(console, "warn")
      .mockImplementation(() => undefined);
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        manifestResponse([
          source(
            "sanaa-uniform",
            "/tiles/sanaa-uniform/{z}/{x}/{y}.jpg",
          ),
        ]),
      ),
    );
    const harness = makeHarness();
    await addLocalOfflineImagery(harness.viewer, harness.Cesium);

    harness.providers[0]?.errorEvent.listener?.({ message: "404" });

    expect(warning).toHaveBeenCalledWith(
      '[localImagery] Tile unavailable from "sanaa-uniform":',
      "404",
    );
  });
});
