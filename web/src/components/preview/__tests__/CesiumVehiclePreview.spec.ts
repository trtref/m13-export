import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const WEB_ROOT = resolve(__dirname, "..", "..", "..");
const COMPONENT = readFileSync(
  resolve(WEB_ROOT, "components/preview/CesiumVehiclePreview.vue"),
  "utf-8",
);
const OVERLAY = readFileSync(
  resolve(WEB_ROOT, "components/preview/CesiumVehicleEngineeringOverlay.vue"),
  "utf-8",
);
const EXPORTER = readFileSync(
  resolve(WEB_ROOT, "components/preview/exportCesiumVehicleGlb.ts"),
  "utf-8",
);
const LAYOUT = readFileSync(
  resolve(WEB_ROOT, "views/stage1/VehicleWizardLayout.vue"),
  "utf-8",
);

function numericTuple(name: string): number[] {
  const match = COMPONENT.match(
    new RegExp(`const ${name} = \\[([^\\]]+)\\] as const`),
  );
  expect(match, `${name} must be an explicit named lighting tuple`).not.toBeNull();
  return match![1].split(",").map((value) => Number(value.trim()));
}

function numericScalar(name: string): number {
  const match = COMPONENT.match(new RegExp(`const ${name} = ([0-9.]+);`));
  expect(match, `${name} must be an explicit named lighting scalar`).not.toBeNull();
  return Number(match![1]);
}

function expectNeutralRgb(rgb: number[]): void {
  expect(rgb).toHaveLength(3);
  expect(rgb.every(Number.isFinite)).toBe(true);
  expect(Math.max(...rgb) - Math.min(...rgb)).toBeLessThanOrEqual(0.08);
}

describe("Stage-1 Cesium authored-vehicle preview contract", () => {
  // @req SR-DSN-CPCG-MARKER-002
  it("replaces the visible Three composer with the Cesium preview in VehicleWizardLayout", () => {
    expect(LAYOUT).toContain("import CesiumVehiclePreview");
    expect(LAYOUT).toMatch(
      /<CesiumVehiclePreview[\s\S]*?:spec="previewSpec"[\s\S]*?:markers="cpCgMarkers"/,
    );
    expect(LAYOUT).not.toContain("<RocketComposer");
    expect(LAYOUT).not.toContain("getComposerScene");
  });

  it("lazy-loads Cesium and gives it ownership of the only visible canvas", () => {
    expect(COMPONENT).toMatch(/await import\(["']cesium["']\)/);
    expect(COMPONENT).toContain("new C.Viewer");
    expect(COMPONENT).toContain("C.Model.fromGltfAsync");
    expect(COMPONENT).toContain('data-renderer="cesium"');
    expect(COMPONENT).not.toContain("<canvas");
    expect(COMPONENT).not.toContain("RocketComposer");
  });

  it("exports the reactive authored buildRocket model instead of fabricating flight telemetry", () => {
    expect(COMPONENT).toContain("materialsForSpec(spec)");
    expect(COMPONENT).toContain("buildRocket(spec, materials)");
    expect(COMPONENT).toContain("enhanceRocketWithParts(");
    expect(COMPONENT).toContain("exportCesiumVehicleGlbUrl(built)");
    expect(COMPONENT).toMatch(
      /watch\([\s\S]*?\(\) => props\.spec[\s\S]*?rebuildAuthoredModel/,
    );
    expect(COMPONENT).not.toMatch(/flightSamples|SampledPositionProperty/);
  });

  it("uses source-backed CP/CG stations and authored length for the overlay", () => {
    expect(COMPONENT).toContain("CesiumVehicleEngineeringOverlay");
    expect(OVERLAY).toContain(
      "axialPositionPercent(xFromNoseM, props.markers.refLength_m)",
    );
    expect(OVERLAY).toContain("props.markers.worst.cpFromNose_m");
    expect(OVERLAY).toContain("props.markers.worst.cgFromNose_m");
    expect(OVERLAY).toContain("markers.worst.staticMargin_cal");
  });

  it("revision-guards rebuilds and deterministically releases resources", () => {
    expect(COMPONENT).toContain("const revision = ++buildRevision");
    expect(COMPONENT).toContain("buildAbort?.abort()");
    expect(COMPONENT).toContain("revision !== buildRevision");
    expect(COMPONENT).toContain("URL.revokeObjectURL(url)");
    expect(COMPONENT).toContain("primitives.remove(model)");
    expect(COMPONENT).toContain("disposeRocket(built.group)");
    expect(COMPONENT).toContain("viewer.destroy()");
    expect(COMPONENT).toContain("resizeObserver?.disconnect()");
  });

  it("has compact explicit empty, loading, error, and populated states", () => {
    expect(COMPONENT).toMatch(
      /type PreviewStatus = ["']empty["'] \| ["']loading["'] \| ["']ready["'] \| ["']error["']/,
    );
    expect(COMPONENT).toMatch(/status\.value = ["']empty["']/);
    expect(COMPONENT).toMatch(/status\.value = ["']loading["']/);
    expect(COMPONENT).toMatch(/status\.value = ["']ready["']/);
    expect(COMPONENT).toMatch(/status\.value = ["']error["']/);
    expect(COMPONENT).toContain('data-testid="cesium-vehicle-preview-state"');
    expect(OVERLAY).toContain('data-testid="cesium-cp-cg-overlay"');
  });

  it("routes every operator-facing preview phrase through i18n", () => {
    for (const key of [
      "vehiclePreview.aria",
      "vehiclePreview.designPreview",
      "vehiclePreview.building",
      "vehiclePreview.geometryNotReady",
      "vehiclePreview.unavailable",
      "vehiclePreview.awaitingPhysics",
      "vehiclePreview.authoredGeometry",
    ]) {
      expect(COMPONENT).toContain(`t('${key}')`);
    }
    expect(COMPONENT).not.toMatch(/>\s*CesiumJS · authored geometry\s*</u);
    expect(COMPONENT).not.toMatch(/>\s*CP \/ CG · awaiting design physics\s*</u);
  });

  it("keeps the static design surface free of globe and map chrome", () => {
    expect(COMPONENT).toContain("scene.globe.show = false");
    expect(COMPONENT).toContain("scene.skyAtmosphere.show = false");
    expect(COMPONENT).toMatch(
      /candidate\.cesiumWidget\.creditContainer as HTMLElement[\s\S]*?\.style\.display =\s*["']none["']/,
    );
    expect(COMPONENT).toContain("baseLayer: false");
  });

  it("uses balanced neutral studio lighting while preserving authored PBR materials", () => {
    const modelLight = numericTuple("STUDIO_MODEL_LIGHT_RGB");
    const ambient = numericTuple("STUDIO_AMBIENT_SH_RGB");
    const ibl = numericTuple("STUDIO_IBL_FACTOR");
    expectNeutralRgb(modelLight);
    expectNeutralRgb(ambient);
    expect(numericScalar("STUDIO_SCENE_KEY_INTENSITY")).toBeLessThan(3);
    expect(ibl[0]).toBeGreaterThanOrEqual(0.8);
    expect(ibl[0]).toBeLessThanOrEqual(1);
    expect(ibl[1]).toBeGreaterThanOrEqual(0.45);
    expect(ibl[1]).toBeLessThanOrEqual(0.9);
    expect(COMPONENT).toContain(
      "new C.Cartesian3(...STUDIO_KEY_DIRECTION)",
    );
    expect(COMPONENT).toContain("intensity: STUDIO_SCENE_KEY_INTENSITY");
    expect(COMPONENT).toContain(
      "lightColor: new C.Cartesian3(...STUDIO_MODEL_LIGHT_RGB)",
    );
    expect(COMPONENT).toContain("...STUDIO_IBL_FACTOR");
    expect(COMPONENT).toContain("...STUDIO_AMBIENT_SH_RGB");
    expect(COMPONENT).not.toContain("new C.Cartesian3(2.6, 2.8, 2.5)");
    expect(COMPONENT).not.toContain("0.18");
    expect(COMPONENT).toContain("silhouetteSize: 0");
    expect(COMPONENT).not.toContain("C.ColorBlendMode");
    expect(COMPONENT).not.toMatch(/silhouetteColor|rgba\(79,184,214/);
    expect(EXPORTER).not.toContain("normalizeCesiumVehicleMaterials");
    expect(EXPORTER).not.toMatch(/metalness\s*=|roughness\s*=/);
    expect(EXPORTER).toContain("exportableCesiumVehicleTexture(value)");
    expect(EXPORTER).toContain("context.putImageData");
    expect(EXPORTER).toContain("!hasUv && UV_TEXTURE_SLOTS.has(key)");
    expect(COMPONENT).toContain("suppressUnauthoredCesiumNoseTip(built)");
    expect(COMPONENT).toContain(
      "nextModel.imageBasedLighting.imageBasedLightingFactor",
    );
    expect(COMPONENT).toContain(
      "nextModel.imageBasedLighting.sphericalHarmonicCoefficients",
    );
  });

  it("never substitutes or labels a fleet-default vehicle as authored", () => {
    expect(LAYOUT).toContain(
      "const previewSpec = computed(() => vehicleDraftToSpec(vehicle.draft))",
    );
    expect(LAYOUT).not.toContain("referenceSpec");
    expect(LAYOUT).not.toContain("fetchRocketSpec");
  });

  it("provides a compact two-line callout layout at phone width", () => {
    expect(OVERLAY).toContain("@media (max-width: 430px)");
    expect(OVERLAY).toMatch(
      /\.cesium-callout--value\s*\{[\s\S]*?flex-direction:\s*column/,
    );
    expect(OVERLAY).toMatch(
      /\.cesium-callout__status[\s\S]*?font-size:\s*0\.5rem/,
    );
    expect(OVERLAY).not.toContain("hidden text-[10px]");
  });
});
