// SPDX-License-Identifier: Apache-2.0
//
// Shared, manifest-driven offline imagery for every Cesium map. The manifest
// is generated only from the coherent Sanaa pyramid built by
// `tools/build_sanaa_uniform_imagery.py`. Z12 is the sole imagery authority;
// every lower level is a deterministic downsample of its children.

type CesiumNS = typeof import("cesium");

export interface OfflineImageryRectangle {
  west: number;
  south: number;
  east: number;
  north: number;
}

export interface OfflineImagerySourceV1 {
  id: string;
  label: string;
  url: string;
  minimumLevel: number;
  maximumLevel: number;
  rectangle: OfflineImageryRectangle;
  tileCount: number;
  complete: boolean;
  credit: string;
  transparent?: boolean;
}

export interface OfflineImageryManifestV2 {
  version: 2;
  complete: boolean;
  resolutionProfile: string;
  derivation: "downsampled-single-source";
  sourceLevel: number;
  sources: OfflineImagerySourceV1[];
}

export const OFFLINE_IMAGERY_MANIFEST_URL = "/tiles/offline-imagery.json";

// Cesium converts the provider rectangle back to Web-Mercator tile
// coordinates. When an edge is exactly on a tile boundary, floating-point
// round-off can classify it into the adjacent tile (for Sanaa, x=158 instead
// of the first cached x=159 at Z8). The failed edge request then makes Cesium
// walk all the way down through unavailable Z7..Z0 ancestors. Keep the
// manifest's exact coverage as provenance, but advertise an imperceptibly
// inset render rectangle so every requested tile is inside the verified set.
const PROVIDER_EDGE_INSET_DEGREES = 1e-7;

// A single asynchronous installation transaction owns each Viewer. Caching
// the Promise (rather than only the final layers) prevents simultaneous map
// consumers from fetching the manifest or stacking providers twice.
interface OfflineImageryInstallation {
  layers: import("cesium").ImageryLayer[];
  sources: OfflineImagerySourceV1[];
}

const installationPromises = new WeakMap<
  import("cesium").Viewer,
  Promise<OfflineImageryInstallation>
>();
const installedLayerPromises = new WeakMap<
  import("cesium").Viewer,
  Promise<import("cesium").ImageryLayer[]>
>();

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function parseRectangle(value: unknown): OfflineImageryRectangle | null {
  if (!isRecord(value)) return null;
  const { west, south, east, north } = value;
  if (
    !isFiniteNumber(west) ||
    !isFiniteNumber(south) ||
    !isFiniteNumber(east) ||
    !isFiniteNumber(north) ||
    west < -180 ||
    east > 180 ||
    south < -90 ||
    north > 90 ||
    west >= east ||
    south >= north
  ) {
    return null;
  }
  return { west, south, east, north };
}

function parseCompleteSource(
  value: unknown,
  index: number,
): OfflineImagerySourceV1 | null {
  if (!isRecord(value)) {
    console.error(
      `[localImagery] Ignoring malformed source at index ${index}: expected object.`,
    );
    return null;
  }

  const sourceId =
    typeof value.id === "string" && value.id.length > 0
      ? value.id
      : `index-${index}`;
  if (value.complete === false) {
    console.warn(
      `[localImagery] Ignoring incomplete offline source "${sourceId}"; run the downloader and --check before use.`,
    );
    return null;
  }
  if (value.complete !== true) {
    console.error(
      `[localImagery] Ignoring source "${sourceId}": missing boolean complete status.`,
    );
    return null;
  }

  const rectangle = parseRectangle(value.rectangle);
  const url = typeof value.url === "string" ? value.url : "";
  const minimumLevel = isFiniteNumber(value.minimumLevel)
    ? value.minimumLevel
    : Number.NaN;
  const maximumLevel = isFiniteNumber(value.maximumLevel)
    ? value.maximumLevel
    : Number.NaN;
  const urlIsSafe =
    url.startsWith("/tiles/") &&
    url.includes("{z}") &&
    url.includes("{x}") &&
    url.includes("{y}");
  const zoomsAreValid =
    Number.isInteger(minimumLevel) &&
    Number.isInteger(maximumLevel) &&
    minimumLevel >= 0 &&
    maximumLevel >= minimumLevel &&
    maximumLevel <= 22;
  if (
    typeof value.id !== "string" ||
    value.id.length === 0 ||
    typeof value.label !== "string" ||
    value.label.length === 0 ||
    !urlIsSafe ||
    !zoomsAreValid ||
    !rectangle ||
    !Number.isInteger(value.tileCount) ||
    !isFiniteNumber(value.tileCount) ||
    value.tileCount <= 0 ||
    typeof value.credit !== "string" ||
    value.credit.length === 0 ||
    (value.transparent !== undefined && typeof value.transparent !== "boolean")
  ) {
    console.error(
      `[localImagery] Ignoring malformed complete source "${sourceId}".`,
    );
    return null;
  }

  return {
    id: value.id,
    label: value.label,
    url,
    minimumLevel,
    maximumLevel,
    rectangle,
    tileCount: value.tileCount,
    complete: true,
    credit: value.credit,
    ...(value.transparent === true ? { transparent: true } : {}),
  };
}

function parseManifest(value: unknown): OfflineImageryManifestV2 | null {
  const resolutionProfile =
    isRecord(value) && typeof value.resolutionProfile === "string"
      ? value.resolutionProfile
      : null;
  const sourceLevel =
    isRecord(value) && isFiniteNumber(value.sourceLevel)
      ? value.sourceLevel
      : Number.NaN;
  const expectedProfile = `sanaa-single-source-z${sourceLevel}`;
  if (
    !isRecord(value) ||
    value.version !== 2 ||
    value.complete !== true ||
    resolutionProfile === null ||
    resolutionProfile !== expectedProfile ||
    value.derivation !== "downsampled-single-source" ||
    !Number.isInteger(sourceLevel) ||
    sourceLevel < 0 ||
    sourceLevel > 22 ||
    !Array.isArray(value.sources) ||
    value.sources.length !== 1
  ) {
    console.error(
      "[localImagery] Invalid offline imagery manifest; expected one complete Sanaa source with schema version 2 and a downsampled-single-source pyramid.",
    );
    return null;
  }

  const sources = value.sources
    .map((source, index) => parseCompleteSource(source, index))
    .filter((source): source is OfflineImagerySourceV1 => source !== null)
    .filter((source) => {
      if (
        source.id === "sanaa-uniform" &&
        source.url === "/tiles/sanaa-uniform/{z}/{x}/{y}.jpg" &&
        source.transparent !== true &&
        source.maximumLevel === sourceLevel
      ) {
        return true;
      }
      console.error(
        `[localImagery] Ignoring source "${source.id}": it does not match the ${resolutionProfile} single-source contract.`,
      );
      return false;
    });
  if (sources.length !== 1) {
    console.error(
      "[localImagery] Sanaa offline imagery source is absent or invalid; no local imagery will be installed.",
    );
    return null;
  }
  return {
    version: 2,
    complete: true,
    resolutionProfile,
    derivation: "downsampled-single-source",
    sourceLevel,
    sources,
  };
}

async function loadManifestSources(): Promise<OfflineImagerySourceV1[]> {
  if (typeof fetch !== "function") {
    console.warn(
      "[localImagery] Offline imagery manifest fetch is unavailable; no local source was installed.",
    );
    return [];
  }

  let response: Response;
  try {
    response = await fetch(OFFLINE_IMAGERY_MANIFEST_URL, {
      cache: "no-store",
      headers: { Accept: "application/json" },
    });
  } catch (error) {
    console.warn(
      "[localImagery] Offline imagery manifest is unavailable; no local source was installed:",
      error,
    );
    return [];
  }

  if (!response.ok) {
    console.warn(
      `[localImagery] Offline imagery manifest is absent (HTTP ${response.status}); no local source was installed.`,
    );
    return [];
  }

  let payload: unknown;
  try {
    payload = await response.json();
  } catch (error) {
    console.error(
      "[localImagery] Offline imagery manifest is not valid JSON; no manifest source was installed:",
      error,
    );
    return [];
  }
  const manifest = parseManifest(payload);
  return manifest?.sources ?? [];
}

function viewerIsDestroyed(viewer: import("cesium").Viewer): boolean {
  return viewer.isDestroyed();
}

async function installLocalImagery(
  viewer: import("cesium").Viewer,
  Cesium: CesiumNS,
): Promise<OfflineImageryInstallation> {
  const sources = await loadManifestSources();
  if (viewerIsDestroyed(viewer)) return { layers: [], sources };

  const layers: import("cesium").ImageryLayer[] = [];
  for (const source of sources) {
    if (viewerIsDestroyed(viewer)) break;
    try {
      const rectangle = Cesium.Rectangle.fromDegrees(
        source.rectangle.west + PROVIDER_EDGE_INSET_DEGREES,
        source.rectangle.south + PROVIDER_EDGE_INSET_DEGREES,
        source.rectangle.east - PROVIDER_EDGE_INSET_DEGREES,
        source.rectangle.north - PROVIDER_EDGE_INSET_DEGREES,
      );
      const provider = new Cesium.UrlTemplateImageryProvider({
        url: source.url,
        minimumLevel: source.minimumLevel,
        maximumLevel: source.maximumLevel,
        rectangle,
        credit: new Cesium.Credit(source.credit, false),
        // Manifest validation admits only the opaque JPEG ground source.
        // Declaring that contract saves one unused texture channel per tile.
        hasAlphaChannel: false,
      });
      provider.errorEvent.addEventListener((tileError) => {
        console.warn(
          `[localImagery] Tile unavailable from "${source.id}":`,
          tileError?.message ?? tileError,
        );
      });
      const layer = viewer.scene.imageryLayers.addImageryProvider(provider);
      layers.push(layer);
    } catch (error) {
      console.warn(
        `[localImagery] Could not install complete source "${source.id}":`,
        error,
      );
    }
  }
  return { layers, sources };
}

function ensureOfflineImageryInstallation(
  viewer: import("cesium").Viewer,
  Cesium: CesiumNS,
): Promise<OfflineImageryInstallation> {
  const existing = installationPromises.get(viewer);
  if (existing) return existing;
  const installation = installLocalImagery(viewer, Cesium).catch((error) => {
    console.error(
      "[localImagery] Unexpected offline imagery installation failure:",
      error,
    );
    return { layers: [], sources: [] };
  });
  installationPromises.set(viewer, installation);
  return installation;
}

function sourceContainsPoint(
  source: OfflineImagerySourceV1,
  longitudeDeg: number,
  latitudeDeg: number,
): boolean {
  const { west, south, east, north } = source.rectangle;
  return (
    source.transparent !== true &&
    longitudeDeg >= west &&
    longitudeDeg <= east &&
    latitudeDeg >= south &&
    latitudeDeg <= north
  );
}

/**
 * Install all validated local imagery sources in manifest order.
 *
 * The returned Promise and final Layer[] are shared by repeated calls for the
 * same Viewer. The legacy function name remains exported so existing map
 * owners migrate to the manifest without a second integration path.
 */
export function addLocalOfflineImagery(
  viewer: import("cesium").Viewer,
  Cesium: CesiumNS,
): Promise<import("cesium").ImageryLayer[]> {
  const existing = installedLayerPromises.get(viewer);
  if (existing) return existing;
  const layers = ensureOfflineImageryInstallation(viewer, Cesium).then(
    (installation) => installation.layers,
  );
  installedLayerPromises.set(viewer, layers);
  return layers;
}

/**
 * Whether an installed, manifest-validated opaque local source covers a point.
 * Consumers use this to avoid downloading a second public imagery stack under
 * the complete local cache.
 */
export async function hasCompleteOfflineImageryAt(
  viewer: import("cesium").Viewer,
  Cesium: CesiumNS,
  longitudeDeg: number,
  latitudeDeg: number,
): Promise<boolean> {
  return (
    (await bestCompleteOpaqueOfflineImagerySourceAt(
      viewer,
      Cesium,
      longitudeDeg,
      latitudeDeg,
    )) !== null
  );
}

/**
 * Highest-resolution manifest-validated opaque source at a point.
 *
 * Manifest order breaks equal-zoom ties so the result stays deterministic and
 * agrees with layer installation order. Transparent reference overlays never
 * qualify as local ground imagery, even when they advertise a higher zoom.
 */
export async function bestCompleteOpaqueOfflineImagerySourceAt(
  viewer: import("cesium").Viewer,
  Cesium: CesiumNS,
  longitudeDeg: number,
  latitudeDeg: number,
): Promise<OfflineImagerySourceV1 | null> {
  if (!Number.isFinite(longitudeDeg) || !Number.isFinite(latitudeDeg)) {
    return null;
  }
  const { sources } = await ensureOfflineImageryInstallation(viewer, Cesium);
  let bestSource: OfflineImagerySourceV1 | null = null;
  for (const source of sources) {
    if (
      sourceContainsPoint(source, longitudeDeg, latitudeDeg) &&
      (bestSource === null || source.maximumLevel > bestSource.maximumLevel)
    ) {
      bestSource = source;
    }
  }
  return bestSource;
}

export const addSanaaLocalImagery = addLocalOfflineImagery;
