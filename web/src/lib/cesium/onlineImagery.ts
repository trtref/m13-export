// SPDX-License-Identifier: Apache-2.0

type CesiumNS = typeof import("cesium");

export const ESRI_WORLD_IMAGERY_URL =
  "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}";
export const ESRI_WORLD_LABELS_URL =
  "https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}";
export const ESRI_WORLD_IMAGERY_MAXIMUM_LEVEL = 19;

const installedLayers = new WeakMap<
  import("cesium").Viewer,
  import("cesium").ImageryLayer[]
>();

function removeLayer(
  viewer: import("cesium").Viewer,
  layer: import("cesium").ImageryLayer,
): void {
  try {
    viewer.scene.imageryLayers.remove(layer, true);
  } catch {
    // Viewer teardown may already have destroyed the collection.
  }
}

/** Install the two public Esri layers once for a connected Viewer. */
export function installOnlineImagery(
  viewer: import("cesium").Viewer,
  Cesium: CesiumNS,
): import("cesium").ImageryLayer[] {
  const existing = installedLayers.get(viewer);
  if (
    existing?.length === 2 &&
    existing.every((layer) => viewer.scene.imageryLayers.contains(layer))
  ) {
    return existing;
  }
  if (existing) {
    for (const layer of existing) removeLayer(viewer, layer);
  }

  const layers: import("cesium").ImageryLayer[] = [];
  const add = (
    provider: import("cesium").ImageryProvider,
  ): import("cesium").ImageryLayer => {
    provider.errorEvent.addEventListener((tileError) => {
      console.warn(
        "[onlineImagery] public tile unavailable:",
        tileError?.message ?? tileError,
      );
    });
    const layer = viewer.scene.imageryLayers.addImageryProvider(provider);
    layers.push(layer);
    return layer;
  };

  try {
    add(
      new Cesium.UrlTemplateImageryProvider({
        url: ESRI_WORLD_IMAGERY_URL,
        credit: new Cesium.Credit(
          "Tiles © Esri — Source: Esri, Vantor, Earthstar Geographics, Airbus, USDA, USGS, AeroGRID, IGN, and the GIS User Community",
          false,
        ),
        // Z19 is the last useful level at the operational Sanaa/Raj sites.
        // Esri advertises deeper levels, but Z20+ returns the same visible
        // no-data placeholder there instead of additional ground detail.
        maximumLevel: ESRI_WORLD_IMAGERY_MAXIMUM_LEVEL,
        // World Imagery is JPEG and opaque. Avoid allocating/uploading an
        // unused alpha channel for every visible high-resolution tile.
        hasAlphaChannel: false,
      }),
    );
  } catch (error) {
    console.warn("[onlineImagery] Esri World Imagery unavailable:", error);
  }

  try {
    add(
      new Cesium.UrlTemplateImageryProvider({
        url: ESRI_WORLD_LABELS_URL,
        credit: new Cesium.Credit(
          "Reference labels © Esri, HERE, Garmin, OpenStreetMap contributors, and the GIS user community",
          false,
        ),
        maximumLevel: 23,
      }),
    );
  } catch (error) {
    console.warn("[onlineImagery] Esri place labels unavailable:", error);
  }

  installedLayers.set(viewer, layers);
  return layers;
}

/** Remove public layers immediately so an offline Viewer performs no retries. */
export function removeOnlineImagery(viewer: import("cesium").Viewer): void {
  const layers = installedLayers.get(viewer);
  if (!layers) return;
  for (const layer of layers) removeLayer(viewer, layer);
  installedLayers.delete(viewer);
}
