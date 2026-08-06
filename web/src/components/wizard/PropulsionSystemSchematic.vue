<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  useId,
  watch,
} from "vue";

import type { StageKind } from "@/api/propulsionPreview";
import { t } from "@/i18n/useI18n";
import { createPropulsionInspectionGlbUrl } from "./propulsionInspectionGlb";

type CesiumNS = typeof import("cesium");
type CesiumViewer = import("cesium").Viewer;
type CesiumModel = import("cesium").Model;
type LocalPoint = readonly [number, number, number];
type SceneStatus = "idle" | "loading" | "ready" | "fallback" | "error";
type Hotspot = { x: number; y: number };
type PoweredStageKind = Exclude<StageKind, "coast">;
type KindCopy = {
  title: string;
  summary: string;
  labels: [string, string, string];
};

const props = defineProps<{
  kind: StageKind;
  stageName: string;
}>();

const CAMERA_ZOOM_MIN_RANGE_M = 10.8;
const CAMERA_ZOOM_MAX_RANGE_M = 26.5;
const CAMERA_WHEEL_ZOOM_RATE = 0.105;

const id = useId();
const titleId = `propulsion-schematic-title-${id}`;
const descriptionId = `propulsion-schematic-description-${id}`;

const KIND_KEYS: Record<StageKind, KindCopy> = {
  solid: {
    title: "kindSolid",
    summary: "schematicSummarySolid",
    labels: ["schematicSolidCase", "schematicSolidPort", "schematicNozzle"],
  },
  liquid: {
    title: "kindLiquid",
    summary: "schematicSummaryLiquid",
    labels: ["schematicLiquidTanks", "schematicFeedChamber", "schematicNozzle"],
  },
  hybrid: {
    title: "kindHybrid",
    summary: "schematicSummaryHybrid",
    labels: ["schematicOxTank", "schematicFuelGrain", "schematicNozzle"],
  },
  turbofan: {
    title: "kindTurbofan",
    summary: "schematicSummaryTurbofan",
    labels: ["schematicInletFan", "schematicBypassCore", "schematicExhaust"],
  },
  turbojet: {
    title: "kindTurbojet",
    summary: "schematicSummaryTurbojet",
    labels: [
      "schematicInletCompressor",
      "schematicCombustor",
      "schematicExhaust",
    ],
  },
  ramjet: {
    title: "kindRamjet",
    summary: "schematicSummaryRamjet",
    labels: ["schematicDiffuser", "schematicCombustor", "schematicExhaust"],
  },
  scramjet: {
    title: "kindScramjet",
    summary: "schematicSummaryScramjet",
    labels: [
      "schematicRampInlet",
      "schematicSupersonicBurner",
      "schematicExhaust",
    ],
  },
  coast: {
    title: "kindCoast",
    summary: "schematicSummaryCoast",
    labels: ["schematicEmptyStage", "schematicCenterline", "schematicNoMotor"],
  },
};

const HOTSPOTS: Record<StageKind, [Hotspot, Hotspot, Hotspot]> = {
  solid: [
    { x: 20, y: 53 },
    { x: 48, y: 50 },
    { x: 79, y: 51 },
  ],
  liquid: [
    { x: 25, y: 51 },
    { x: 55, y: 50 },
    { x: 80, y: 51 },
  ],
  hybrid: [
    { x: 22, y: 51 },
    { x: 52, y: 50 },
    { x: 82, y: 51 },
  ],
  turbofan: [
    { x: 22, y: 51 },
    { x: 53, y: 49 },
    { x: 80, y: 51 },
  ],
  turbojet: [
    { x: 29, y: 51 },
    { x: 56, y: 50 },
    { x: 80, y: 52 },
  ],
  ramjet: [
    { x: 25, y: 51 },
    { x: 55, y: 50 },
    { x: 80, y: 52 },
  ],
  scramjet: [
    { x: 25, y: 50 },
    { x: 57, y: 50 },
    { x: 80, y: 52 },
  ],
  coast: [
    { x: 25, y: 52 },
    { x: 52, y: 51 },
    { x: 76, y: 51 },
  ],
};

const viewportEl = ref<HTMLDivElement | null>(null);
const activeFact = ref(0);
const componentInspectionActive = ref(false);
const inspectionBoost = ref(false);
const sceneStatus = ref<SceneStatus>("idle");
const sceneMessage = ref<string | null>(null);

let Cesium: CesiumNS | null = null;
let viewer: CesiumViewer | null = null;
let viewerPromise: Promise<CesiumViewer> | null = null;
let visibleModel: CesiumModel | null = null;
let visibleModelUrl: string | null = null;
let modelFrame: import("cesium").Matrix4 | null = null;
let resizeObserver: ResizeObserver | null = null;
let lifecycleActive = false;
let buildRevision = 0;

const copy = computed(() => {
  const keys = KIND_KEYS[props.kind];
  const kind = t(`propComposer.${keys.title}`);
  const summary = t(`propComposer.${keys.summary}`);
  return {
    kind,
    summary,
    labels: keys.labels.map((key) => t(`propComposer.${key}`)),
    ariaTitle: t("propComposer.schematicAriaTitle", {
      stage: props.stageName,
      kind,
    }),
    ariaDescription: t("propComposer.schematicAriaDescription", {
      summary,
    }),
  };
});

const activeHotspot = computed(() => HOTSPOTS[props.kind][activeFact.value]);

const isCoastStage = computed(() => props.kind === "coast");

const viewportStyle = computed(() => ({
  "--hotspot-x": `${activeHotspot.value.x}%`,
  "--hotspot-y": `${activeHotspot.value.y}%`,
}));

const miniSegments = computed(() => {
  const isAirBreathing = [
    "turbofan",
    "turbojet",
    "ramjet",
    "scramjet",
  ].includes(props.kind);
  if (props.kind === "coast") {
    return ["bay", "bus", "glide"] as const;
  }
  if (isAirBreathing) {
    return ["inlet", "core", "exhaust"] as const;
  }
  return ["stored", "feed", "nozzle"] as const;
});

function canCreateCesiumViewer(): boolean {
  if (typeof window === "undefined" || !viewportEl.value) return false;
  if (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) {
    return false;
  }
  try {
    const canvas = document.createElement("canvas");
    return Boolean(
      canvas.getContext("webgl2") ||
      canvas.getContext("webgl") ||
      canvas.getContext("experimental-webgl"),
    );
  } catch {
    return false;
  }
}

function isViewerDestroyed(candidate: CesiumViewer): boolean {
  return typeof candidate.isDestroyed === "function" && candidate.isDestroyed();
}

function isModelDestroyed(candidate: CesiumModel): boolean {
  return typeof candidate.isDestroyed === "function" && candidate.isDestroyed();
}

function releaseVisibleModel(
  model: CesiumModel | null,
  url: string | null,
): void {
  if (model && !isModelDestroyed(model)) {
    const primitives = viewer?.scene.primitives;
    if (primitives?.contains(model)) primitives.remove(model);
    else model.destroy();
  }
  if (url) URL.revokeObjectURL(url);
}

function clearVisibleModel(): void {
  releaseVisibleModel(visibleModel, visibleModelUrl);
  visibleModel = null;
  visibleModelUrl = null;
  viewer?.scene.requestRender();
}

function asPoweredKind(kind: StageKind): PoweredStageKind | null {
  return kind === "coast" ? null : kind;
}

function destroyViewer(): void {
  resizeObserver?.disconnect();
  resizeObserver = null;

  const candidate = viewer;
  clearVisibleModel();
  viewer = null;
  viewerPromise = null;
  modelFrame = null;
  if (candidate && !isViewerDestroyed(candidate)) {
    try {
      candidate.destroy();
    } catch {
      /* Cesium may already have torn down the WebGL context. */
    }
  }
}

function configureLocalCesiumScene(C: CesiumNS, candidate: CesiumViewer): void {
  const scene = candidate.scene;
  scene.globe.show = false;
  if (scene.skyBox) scene.skyBox.show = false;
  if (scene.sun) scene.sun.show = false;
  if (scene.moon) scene.moon.show = false;
  if (scene.skyAtmosphere) scene.skyAtmosphere.show = false;
  scene.fog.enabled = false;
  scene.backgroundColor = C.Color.fromCssColorString("#05070a");
  scene.highDynamicRange = true;
  scene.light = new C.DirectionalLight({
    direction: C.Cartesian3.normalize(
      new C.Cartesian3(-0.38, 0.7, -0.62),
      new C.Cartesian3(),
    ),
    color: C.Color.fromCssColorString("#f7fbff"),
    intensity: 2.4,
  });

  const controls = scene.screenSpaceCameraController;
  controls.enableRotate = true;
  controls.enableTranslate = false;
  // Cesium's default wheel zoom is globe-scale. This component is a small
  // engine inspection bay, so wheel zoom is handled locally with hard bounds.
  controls.enableZoom = false;
  controls.enableTilt = true;
  controls.enableLook = false;
  controls.enableCollisionDetection = false;

  candidate.resolutionScale = Math.min(window.devicePixelRatio || 1, 2);
  (candidate.cesiumWidget.creditContainer as HTMLElement).style.display =
    "none";
}

async function ensureViewer(): Promise<CesiumViewer | null> {
  if (viewer && !isViewerDestroyed(viewer)) return viewer;
  if (viewerPromise) return viewerPromise;
  if (!canCreateCesiumViewer()) {
    sceneStatus.value = "fallback";
    sceneMessage.value =
      "WebGL غير متاح في هذه البيئة؛ العرض الحي يعمل في المتصفح.";
    return null;
  }

  sceneStatus.value = "loading";
  sceneMessage.value = null;
  viewerPromise = (async () => {
    const C = await import("cesium");
    if (!lifecycleActive || !viewportEl.value) {
      throw new Error("Propulsion Cesium viewport disposed before init");
    }
    Cesium = C;
    C.Ion.defaultAccessToken = "";
    const candidate = new C.Viewer(viewportEl.value, {
      animation: false,
      timeline: false,
      geocoder: false,
      homeButton: false,
      sceneModePicker: false,
      baseLayerPicker: false,
      navigationHelpButton: false,
      fullscreenButton: false,
      infoBox: false,
      selectionIndicator: false,
      baseLayer: false,
      requestRenderMode: true,
      maximumRenderTimeChange: Number.POSITIVE_INFINITY,
      contextOptions: {
        webgl: {
          alpha: true,
          antialias: true,
          preserveDrawingBuffer: false,
        },
      },
    });
    if (!lifecycleActive) {
      candidate.destroy();
      throw new Error("Propulsion Cesium viewport disposed during init");
    }
    configureLocalCesiumScene(C, candidate);
    viewer = candidate;
    modelFrame = C.Transforms.eastNorthUpToFixedFrame(
      C.Cartesian3.fromDegrees(0, 0, 1200),
    );
    resizeObserver = new ResizeObserver(() => {
      if (!viewer || isViewerDestroyed(viewer)) return;
      viewer.resize();
      viewer.scene.requestRender();
    });
    resizeObserver.observe(viewportEl.value);
    return candidate;
  })();

  try {
    return await viewerPromise;
  } catch (error) {
    viewerPromise = null;
    sceneStatus.value = "error";
    sceneMessage.value =
      error instanceof Error ? error.message : "تعذّر تجهيز Cesium.";
    return null;
  }
}

function worldPoint(local: LocalPoint): import("cesium").Cartesian3 {
  if (!Cesium || !modelFrame) {
    throw new Error("Cesium model frame is not initialised");
  }
  return Cesium.Matrix4.multiplyByPoint(
    modelFrame,
    new Cesium.Cartesian3(local[0], local[1], local[2]),
    new Cesium.Cartesian3(),
  );
}

async function buildKindModel(
  kind: PoweredStageKind,
  revision: number,
): Promise<boolean> {
  if (!viewer || !Cesium || !modelFrame) return false;

  viewer.entities.removeAll();
  clearVisibleModel();
  const C = Cesium;
  let nextModel: CesiumModel | null = null;
  let nextUrl: string | null = null;
  try {
    nextUrl = createPropulsionInspectionGlbUrl(kind);
    nextModel = await C.Model.fromGltfAsync({
      url: nextUrl,
      modelMatrix: modelFrame,
      scale: 1,
      minimumPixelSize: 0,
      maximumScale: 1,
      allowPicking: false,
      incrementallyLoadTextures: false,
      asynchronous: true,
      cull: false,
      upAxis: C.Axis.Z,
      forwardAxis: C.Axis.X,
      backFaceCulling: false,
      lightColor:
        kind === "turbofan"
          ? new C.Cartesian3(1.42, 1.48, 1.56)
          : kind === "turbojet"
            ? new C.Cartesian3(1.34, 1.42, 1.55)
            : kind === "ramjet"
              ? new C.Cartesian3(0.88, 0.96, 1.02)
              : kind === "scramjet"
                ? new C.Cartesian3(1.2, 1.28, 1.38)
                : kind === "hybrid"
                  ? new C.Cartesian3(1.08, 1.1, 1.06)
                  : kind === "liquid"
                    ? new C.Cartesian3(1.32, 1.37, 1.35)
                    : new C.Cartesian3(1.28, 1.31, 1.26),
      silhouetteSize: 0,
      showOutline: false,
      enableShowOutline: false,
    });
    nextModel.imageBasedLighting.imageBasedLightingFactor =
      kind === "turbofan"
        ? new C.Cartesian2(0.82, 0.46)
        : kind === "turbojet"
          ? new C.Cartesian2(0.84, 0.5)
          : kind === "ramjet"
            ? new C.Cartesian2(0.62, 0.36)
            : kind === "scramjet"
              ? new C.Cartesian2(0.82, 0.5)
              : kind === "hybrid"
                ? new C.Cartesian2(0.92, 0.58)
                : kind === "liquid"
                  ? new C.Cartesian2(0.96, 0.58)
                  : new C.Cartesian2(0.92, 0.55);
    nextModel.imageBasedLighting.sphericalHarmonicCoefficients = [
      kind === "turbofan"
        ? new C.Cartesian3(1.9, 2.0, 2.2)
        : kind === "turbojet"
          ? new C.Cartesian3(1.95, 2.06, 2.24)
          : kind === "ramjet"
            ? new C.Cartesian3(1.38, 1.48, 1.56)
            : kind === "scramjet"
              ? new C.Cartesian3(1.92, 2.04, 2.18)
              : kind === "hybrid"
                ? new C.Cartesian3(2.08, 2.12, 2.09)
                : kind === "liquid"
                  ? new C.Cartesian3(2.08, 2.14, 2.16)
                  : new C.Cartesian3(2.25, 2.28, 2.26),
      ...Array.from({ length: 8 }, () => new C.Cartesian3(0, 0, 0)),
    ];
    if (!lifecycleActive || revision !== buildRevision) {
      releaseVisibleModel(nextModel, nextUrl);
      return false;
    }
    viewer.scene.primitives.add(nextModel);
    visibleModel = nextModel;
    visibleModelUrl = nextUrl;
    nextModel = null;
    nextUrl = null;
    viewer.scene.requestRender();
    return true;
  } catch (error) {
    releaseVisibleModel(nextModel, nextUrl);
    sceneStatus.value = "error";
    sceneMessage.value =
      error instanceof Error ? error.message : "تعذّر بناء نموذج الدفع.";
    return false;
  }
}

function cameraFocusFor(kind: StageKind): LocalPoint {
  if (kind === "solid") return [0.48, 0, 0.02];
  if (kind === "hybrid" && componentInspectionActive.value) {
    if (activeFact.value === 0) return [-4.55, -0.08, -0.08];
    if (activeFact.value === 1) return [1.0, 0, -0.03];
    return [4.45, 0, -0.1];
  }
  if (kind === "hybrid") return [0.24, 0, -0.2];
  if (kind === "liquid" && componentInspectionActive.value) {
    if (activeFact.value === 0) return [-3.72, 0, -0.18];
    if (activeFact.value === 1) return [0.38, -0.03, -0.08];
    return [4.25, 0, -0.12];
  }
  if (kind === "liquid") return [-0.08, 0, -0.62];
  if (kind === "turbofan" && componentInspectionActive.value) {
    if (activeFact.value === 0) return [-4.58, 0, -0.04];
    if (activeFact.value === 1) return [-0.75, 0, -0.08];
    return [3.82, 0, -0.08];
  }
  if (kind === "turbofan") return [-0.62, 0, -0.18];
  if (kind === "turbojet" && componentInspectionActive.value) {
    if (activeFact.value === 0) return [-3.3, 0, -0.04];
    if (activeFact.value === 1) return [0.05, 0, -0.02];
    return [3.35, 0, -0.08];
  }
  if (kind === "turbojet") return [0.04, 0, -0.18];
  if (kind === "ramjet" && componentInspectionActive.value) {
    if (activeFact.value === 0) return [-4.45, 0, -0.04];
    if (activeFact.value === 1) return [0.72, 0, -0.04];
    return [4.35, 0, -0.08];
  }
  if (kind === "ramjet") return [-0.05, 0, -0.2];
  if (kind === "scramjet" && componentInspectionActive.value) {
    if (activeFact.value === 0) return [-4.3, 0, -0.12];
    if (activeFact.value === 1) return [0.22, -0.08, 0.04];
    return [4.18, 0, -0.35];
  }
  if (kind === "scramjet") return [-0.18, 0, -0.28];
  return [0.08, 0, 0.08];
}

function cameraRangeFor(kind: StageKind): number {
  if (kind === "solid") return inspectionBoost.value ? 15.2 : 19.4;
  if (kind === "hybrid" && componentInspectionActive.value) {
    const componentRange = [12.4, 11.8, 11.5][activeFact.value] ?? 12.4;
    return inspectionBoost.value ? componentRange - 0.7 : componentRange;
  }
  if (kind === "hybrid") return inspectionBoost.value ? 16.8 : 20.8;
  if (kind === "liquid" && componentInspectionActive.value) {
    const componentRange = [13.6, 13.0, 12.7][activeFact.value] ?? 13.6;
    return inspectionBoost.value ? componentRange - 0.8 : componentRange;
  }
  if (kind === "liquid") return inspectionBoost.value ? 17.4 : 20.8;
  if (kind === "turbofan" && componentInspectionActive.value) {
    const componentRange = [12.4, 12.2, 12.4][activeFact.value] ?? 12.4;
    return inspectionBoost.value ? componentRange - 0.6 : componentRange;
  }
  if (kind === "turbofan") return inspectionBoost.value ? 15.5 : 18.5;
  if (kind === "turbojet" && componentInspectionActive.value) {
    const componentRange = [13.8, 13.0, 13.8][activeFact.value] ?? 13.8;
    return inspectionBoost.value ? componentRange - 0.5 : componentRange;
  }
  if (kind === "turbojet") return inspectionBoost.value ? 18.3 : 22.2;
  if (kind === "ramjet" && componentInspectionActive.value) {
    const componentRange = [12.6, 12.1, 12.3][activeFact.value] ?? 12.6;
    return inspectionBoost.value ? componentRange - 0.6 : componentRange;
  }
  if (kind === "ramjet") return inspectionBoost.value ? 15.9 : 18.8;
  if (kind === "scramjet" && componentInspectionActive.value) {
    const componentRange = [10.8, 10.4, 10.7][activeFact.value] ?? 10.8;
    return inspectionBoost.value ? componentRange - 0.65 : componentRange;
  }
  if (kind === "scramjet") return inspectionBoost.value ? 13.8 : 15.6;
  return inspectionBoost.value ? 13.8 : 18.6;
}

function cameraAxialOffsetFor(kind: StageKind): number {
  if (kind === "hybrid" && componentInspectionActive.value) {
    return [1.45, 3.8, 0.72][activeFact.value] ?? 1.45;
  }
  if (kind === "hybrid") return 0.6;
  if (kind === "liquid" && componentInspectionActive.value) {
    return [-2.2, 1.3, 4.3][activeFact.value] ?? -2.2;
  }
  if (kind === "liquid") return -5.2;
  if (kind === "turbofan" && componentInspectionActive.value) {
    return [-6.2, 2.25, 6.1][activeFact.value] ?? -6.2;
  }
  if (kind === "turbofan") return -4;
  if (kind === "turbojet" && componentInspectionActive.value) {
    return [-4.6, 0.4, 4.3][activeFact.value] ?? -4.6;
  }
  if (kind === "turbojet") return -1.9;
  if (kind === "ramjet" && componentInspectionActive.value) {
    return [-4.4, 0.75, 4.45][activeFact.value] ?? -4.4;
  }
  if (kind === "ramjet") return -8.35;
  if (kind === "scramjet" && componentInspectionActive.value) {
    return [-7.2, -1.35, 7.35][activeFact.value] ?? -7.2;
  }
  if (kind === "scramjet") return -10.2;
  return kind === "solid" ? 15.5 : 3.35;
}

function cameraVerticalOffsetFor(kind: StageKind): number {
  if (kind === "hybrid" && componentInspectionActive.value) {
    return [2.7, 2.5, 2.55][activeFact.value] ?? 2.65;
  }
  if (kind === "hybrid") return 2.65;
  if (kind === "liquid" && componentInspectionActive.value) {
    return [3.35, 3.05, 2.75][activeFact.value] ?? 3.35;
  }
  if (kind === "liquid") return 4.15;
  if (kind === "turbofan" && componentInspectionActive.value) {
    return [2.45, 2.62, 2.3][activeFact.value] ?? 2.45;
  }
  if (kind === "turbofan") return 2.5;
  if (kind === "turbojet" && componentInspectionActive.value) {
    return [2.4, 2.3, 2.2][activeFact.value] ?? 2.4;
  }
  if (kind === "turbojet") return 3.05;
  if (kind === "ramjet" && componentInspectionActive.value) {
    return [2.45, 2.55, 2.3][activeFact.value] ?? 2.45;
  }
  if (kind === "ramjet") return 4.05;
  if (kind === "scramjet" && componentInspectionActive.value) {
    return [3.7, 1.05, 3.2][activeFact.value] ?? 3.7;
  }
  if (kind === "scramjet") return 4.9;
  return kind === "solid" ? 3.15 : 3.35;
}

function clampCameraRange(rangeM: number): number {
  return Math.min(
    CAMERA_ZOOM_MAX_RANGE_M,
    Math.max(CAMERA_ZOOM_MIN_RANGE_M, rangeM),
  );
}

function normalisedWheelPixels(event: WheelEvent): number {
  if (event.deltaMode === 1) return event.deltaY * 16;
  if (event.deltaMode === 2) return event.deltaY * 240;
  return event.deltaY;
}

function handleWheelZoom(event: WheelEvent): void {
  if (!viewer || !Cesium || isCoastStage.value) return;
  event.preventDefault();
  event.stopPropagation();

  const target = worldPoint(cameraFocusFor(props.kind));
  const camera = viewer.camera;
  const offset = Cesium.Cartesian3.subtract(
    camera.positionWC,
    target,
    new Cesium.Cartesian3(),
  );
  const currentRange = Cesium.Cartesian3.magnitude(offset);
  if (!Number.isFinite(currentRange) || currentRange <= 0.01) {
    frameCamera(props.kind);
    return;
  }

  const wheelSteps = Math.max(
    -1,
    Math.min(1, normalisedWheelPixels(event) / 360),
  );
  const nextRange = clampCameraRange(
    currentRange * Math.exp(wheelSteps * CAMERA_WHEEL_ZOOM_RATE),
  );
  const radial = Cesium.Cartesian3.normalize(offset, new Cesium.Cartesian3());
  const destination = Cesium.Cartesian3.add(
    target,
    Cesium.Cartesian3.multiplyByScalar(
      radial,
      nextRange,
      new Cesium.Cartesian3(),
    ),
    new Cesium.Cartesian3(),
  );
  const direction = Cesium.Cartesian3.normalize(
    Cesium.Cartesian3.subtract(target, destination, new Cesium.Cartesian3()),
    new Cesium.Cartesian3(),
  );

  try {
    camera.setView({
      destination,
      orientation: {
        direction,
        up: camera.upWC,
      },
    });
    viewer.scene.requestRender();
  } catch {
    /* Ignore wheel events racing with WebGL teardown. */
  }
}

function frameCamera(kind = props.kind): void {
  if (!viewer || !Cesium) return;
  const focus = cameraFocusFor(kind);
  const target = worldPoint(focus);
  const range = clampCameraRange(cameraRangeFor(kind));
  const destination = worldPoint([
    focus[0] + cameraAxialOffsetFor(kind),
    -range,
    focus[2] + cameraVerticalOffsetFor(kind),
  ]);
  const direction = Cesium.Cartesian3.normalize(
    Cesium.Cartesian3.subtract(target, destination, new Cesium.Cartesian3()),
    new Cesium.Cartesian3(),
  );
  const localUpPoint = worldPoint([focus[0], 0, focus[2] + 1]);
  const up = Cesium.Cartesian3.normalize(
    Cesium.Cartesian3.subtract(localUpPoint, target, new Cesium.Cartesian3()),
    new Cesium.Cartesian3(),
  );
  const frustum = viewer.camera.frustum as import("cesium").PerspectiveFrustum;
  frustum.fov = Cesium.Math.toRadians(35);
  try {
    viewer.camera.setView({
      destination,
      orientation: {
        direction,
        up,
      },
    });
    viewer.scene.requestRender();
  } catch {
    /* Ignore camera failures from interrupted WebGL setup. */
  }
}

async function rebuildScene(): Promise<void> {
  if (isCoastStage.value) {
    destroyViewer();
    sceneStatus.value = "idle";
    sceneMessage.value = null;
    return;
  }
  const revision = ++buildRevision;
  const poweredKind = asPoweredKind(props.kind);
  if (!poweredKind) return;
  const candidate = await ensureViewer();
  if (!candidate || revision !== buildRevision || !lifecycleActive) return;
  const built = await buildKindModel(poweredKind, revision);
  if (!built || revision !== buildRevision || !lifecycleActive) return;
  sceneStatus.value = "ready";
  frameCamera();
}

function focusHotspot(index: number) {
  activeFact.value = index;
  componentInspectionActive.value =
    props.kind === "liquid" ||
    props.kind === "hybrid" ||
    props.kind === "turbofan" ||
    props.kind === "turbojet" ||
    props.kind === "ramjet" ||
    props.kind === "scramjet";
  frameCamera(props.kind);
}

watch(
  () => props.kind,
  async () => {
    activeFact.value = 0;
    componentInspectionActive.value = false;
    await nextTick();
    void rebuildScene();
  },
);

watch(inspectionBoost, () => frameCamera());

onMounted(() => {
  lifecycleActive = true;
  void rebuildScene();
});

onBeforeUnmount(() => {
  lifecycleActive = false;
  destroyViewer();
});
</script>

<template>
  <section
    class="propulsion-inspection mt-3 min-w-0 overflow-hidden rounded border border-line-strong bg-[#07090c]"
    data-testid="propulsion-system-schematic"
    :data-kind="kind"
    :data-inspection-component="
      componentInspectionActive ? `component-${activeFact + 1}` : 'full-system'
    "
  >
    <div class="deck-header">
      <div class="min-w-0">
        <p class="deck-kicker">{{ t("propComposer.schematicHeading") }}</p>
        <h5>{{ copy.kind }}</h5>
        <p>{{ copy.summary }}</p>
      </div>
      <button
        v-if="!isCoastStage"
        type="button"
        class="macro-toggle"
        :class="{ 'is-active': inspectionBoost }"
        :aria-pressed="inspectionBoost"
        @click="inspectionBoost = !inspectionBoost"
      >
        {{ inspectionBoost ? "CESIUM CLOSE" : "CESIUM ORBIT" }}
      </button>
    </div>

    <div class="inspection-layout">
      <!-- Physical flow is always left-to-right, including in Arabic locales. -->
      <div
        class="inspection-viewport"
        dir="ltr"
        tabindex="0"
        data-testid="propulsion-schematic-physical-flow"
        :style="viewportStyle"
        @focusin="focusHotspot(activeFact)"
      >
        <div
          v-if="!isCoastStage"
          class="cesium-stage"
          :class="{
            'is-ready': sceneStatus === 'ready',
            'is-boosted': inspectionBoost,
            'is-component-inspection': componentInspectionActive,
          }"
        >
          <div
            ref="viewportEl"
            class="cesium-host"
            data-testid="propulsion-cesium-viewer"
            :aria-label="copy.ariaTitle"
            @wheel.capture.prevent.stop="handleWheelZoom"
          />
          <div
            v-if="sceneStatus !== 'ready'"
            class="cesium-procedural-fallback"
            data-testid="propulsion-cesium-fallback"
          >
            <div class="fallback-engine" :data-kind="kind">
              <span
                v-for="segment in miniSegments"
                :key="segment"
                :class="['fallback-segment', `is-${segment}`]"
              />
            </div>
            <p>
              {{
                sceneStatus === "loading"
                  ? "Loading local Cesium inspection scene…"
                  : sceneMessage ||
                    "Cesium inspection scene is waiting for WebGL."
              }}
            </p>
          </div>

          <div class="scan-horizon" aria-hidden="true" />
          <div class="cesium-badge" aria-hidden="true">
            CESIUMJS · LOCAL GLB/PBR MODEL
          </div>
          <div class="orbit-hint" aria-hidden="true">
            DRAG TO ORBIT · SLOW WHEEL ZOOM
          </div>
        </div>

        <div
          v-else
          class="coast-stage-board"
          data-testid="propulsion-coast-stage"
        >
          <div class="coast-shell" aria-hidden="true">
            <span class="coast-nose" />
            <span class="coast-bay coast-bay-avionics" />
            <span class="coast-bay coast-bay-empty" />
            <span class="coast-bulkhead" />
            <span class="coast-aft-cap" />
            <span class="coast-fin coast-fin-top" />
            <span class="coast-fin coast-fin-bottom" />
            <span class="coast-centerline" />
          </div>
          <div class="coast-status-card">
            <span>UNPOWERED STAGE</span>
            <strong>NO MOTOR INSTALLED</strong>
            <p>
              Coast is a ballistic/glide body. The propulsion bay is
              intentionally empty.
            </p>
          </div>
          <div class="coast-badge" aria-hidden="true">
            STRUCTURAL BODY · NOT A MOTOR
          </div>
        </div>

        <div class="viewport-ruler" aria-hidden="true">
          <span v-for="tick in 9" :key="tick" />
        </div>

        <svg
          class="contract-svg"
          viewBox="0 0 760 230"
          preserveAspectRatio="xMidYMid meet"
          role="img"
          :aria-labelledby="`${titleId} ${descriptionId}`"
          :data-testid="`propulsion-schematic-kind-${kind}`"
        >
          <title :id="titleId">{{ copy.ariaTitle }}</title>
          <desc :id="descriptionId">{{ copy.ariaDescription }}</desc>

          <g v-if="kind === 'solid'" data-testid="schematic-solid">
            <path data-testid="schematic-solid-grain" />
            <path data-testid="schematic-nozzle" />
            <path data-testid="schematic-thrust-plume" />
          </g>
          <g v-else-if="kind === 'liquid'" data-testid="schematic-liquid">
            <g data-testid="schematic-liquid-tanks" />
            <path data-testid="schematic-nozzle" />
            <path data-testid="schematic-thrust-plume" />
          </g>
          <g v-else-if="kind === 'hybrid'" data-testid="schematic-hybrid">
            <path data-testid="schematic-hybrid-grain" />
            <path data-testid="schematic-nozzle" />
            <path data-testid="schematic-thrust-plume" />
          </g>
          <g v-else-if="kind === 'turbofan'" data-testid="schematic-turbofan">
            <path data-testid="schematic-turbofan-bypass" />
            <path data-testid="schematic-nozzle" />
            <path data-testid="schematic-thrust-plume" />
          </g>
          <g v-else-if="kind === 'turbojet'" data-testid="schematic-turbojet">
            <path data-testid="schematic-turbojet-compressor" />
            <path data-testid="schematic-nozzle" />
            <path data-testid="schematic-thrust-plume" />
          </g>
          <g v-else-if="kind === 'ramjet'" data-testid="schematic-ramjet">
            <path data-testid="schematic-ramjet-diffuser" />
            <path data-testid="schematic-nozzle" />
            <path data-testid="schematic-thrust-plume" />
          </g>
          <g v-else-if="kind === 'scramjet'" data-testid="schematic-scramjet">
            <path data-testid="schematic-scramjet-ramp" />
            <path data-testid="schematic-nozzle" />
            <path data-testid="schematic-thrust-plume" />
          </g>
          <g v-else data-testid="schematic-coast-empty-stage">
            <path data-testid="schematic-no-motor-marker" />
          </g>
        </svg>
      </div>

      <aside
        class="inspection-panel"
        :aria-label="t('propComposer.schematicComponents')"
        data-testid="propulsion-schematic-facts"
      >
        <div class="readout">
          <span>{{
            isCoastStage ? "UNPOWERED STAGE" : "ACTIVE CESIUM COMPONENT"
          }}</span>
          <strong>0{{ activeFact + 1 }} / {{ copy.labels[activeFact] }}</strong>
        </div>

        <button
          v-for="(label, index) in copy.labels"
          :key="label"
          type="button"
          class="fact-row"
          :class="{ 'is-active': activeFact === index }"
          :aria-pressed="activeFact === index"
          @click="focusHotspot(index)"
          @mouseenter="focusHotspot(index)"
          @focus="focusHotspot(index)"
        >
          <span class="fact-index">0{{ index + 1 }}</span>
          <span class="fact-label">{{ label }}</span>
          <span class="fact-signal" aria-hidden="true" />
        </button>

        <div class="mini-map" aria-hidden="true">
          <div class="mini-track">
            <span
              v-for="(segment, index) in miniSegments"
              :key="segment"
              :class="[
                'mini-segment',
                `is-${segment}`,
                { 'is-active': activeFact === index },
              ]"
            />
            <span
              v-for="(hotspot, index) in HOTSPOTS[kind]"
              :key="index"
              class="mini-pin"
              :class="{ 'is-active': activeFact === index }"
              :style="{ left: `${hotspot.x}%`, top: `${hotspot.y}%` }"
            />
          </div>
        </div>
      </aside>
    </div>
  </section>
</template>

<style scoped>
.propulsion-inspection {
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.04),
    0 18px 48px rgba(0, 0, 0, 0.18);
}

.deck-header {
  display: flex;
  align-items: start;
  justify-content: space-between;
  gap: 12px;
  border-bottom: 1px solid rgba(87, 98, 116, 0.34);
  padding: 10px 12px 8px;
  background:
    linear-gradient(90deg, rgba(101, 213, 238, 0.08), transparent 54%),
    rgba(255, 255, 255, 0.018);
}

.deck-kicker {
  margin: 0 0 2px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 8px;
  letter-spacing: 0.14em;
  color: rgba(101, 213, 238, 0.78);
}

.deck-header h5 {
  margin: 0;
  font-size: 13px;
  font-weight: 700;
  line-height: 1.1;
  color: #eef4fb;
}

.deck-header p:last-child {
  margin: 3px 0 0;
  font-size: 10px;
  line-height: 1.35;
  color: #8e9bae;
}

.macro-toggle {
  flex: 0 0 auto;
  border: 1px solid rgba(101, 213, 238, 0.35);
  background: rgba(8, 12, 16, 0.72);
  padding: 5px 8px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 9px;
  color: #bfeffc;
  transition:
    background 160ms ease,
    border-color 160ms ease;
}

.macro-toggle:hover,
.macro-toggle.is-active {
  border-color: rgba(101, 213, 238, 0.78);
  background: rgba(21, 58, 70, 0.62);
}

.inspection-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 168px;
  min-height: 344px;
}

.inspection-viewport {
  position: relative;
  min-width: 0;
  padding: 12px;
  outline: none;
  isolation: isolate;
}

.inspection-viewport:focus-visible .cesium-stage {
  box-shadow:
    0 0 0 1px rgba(101, 213, 238, 0.5),
    0 20px 44px rgba(0, 0, 0, 0.42);
}

.cesium-stage {
  position: relative;
  height: clamp(312px, 31vw, 430px);
  overflow: hidden;
  border: 1px solid rgba(176, 188, 205, 0.24);
  background:
    radial-gradient(circle at 45% 42%, rgba(25, 63, 78, 0.25), transparent 48%),
    linear-gradient(180deg, #090c11, #050609);
  box-shadow:
    inset 0 0 0 1px rgba(255, 255, 255, 0.035),
    0 20px 44px rgba(0, 0, 0, 0.32);
  transition:
    filter 180ms ease,
    transform 180ms ease,
    box-shadow 180ms ease;
}

.cesium-stage.is-ready,
.cesium-stage.is-boosted {
  filter: contrast(1.06) saturate(1.05);
}

.cesium-stage.is-boosted {
  transform: scale(1.012);
}

.cesium-host {
  position: absolute;
  inset: 0;
  z-index: 0;
}

.cesium-host :deep(.cesium-widget),
.cesium-host :deep(.cesium-widget canvas) {
  width: 100%;
  height: 100%;
}

.cesium-host :deep(.cesium-viewer-bottom),
.cesium-host :deep(.cesium-viewer-toolbar),
.cesium-host :deep(.cesium-viewer-animationContainer),
.cesium-host :deep(.cesium-viewer-timelineContainer) {
  display: none !important;
}

.cesium-stage::before {
  position: absolute;
  inset: 0;
  z-index: 1;
  content: "";
  background: radial-gradient(
    circle at 50% 50%,
    transparent 62%,
    rgba(0, 0, 0, 0.48)
  );
  pointer-events: none;
}

.cesium-stage.is-component-inspection::before {
  background:
    radial-gradient(
      circle at var(--hotspot-x, 50%) var(--hotspot-y, 50%),
      rgba(255, 255, 255, 0.035),
      rgba(101, 213, 238, 0.026) 12%,
      transparent 24%
    ),
    radial-gradient(circle at 50% 50%, transparent 62%, rgba(0, 0, 0, 0.48));
}

.scan-horizon {
  position: absolute;
  inset: 12px;
  z-index: 2;
  border: 1px solid rgba(217, 226, 239, 0.08);
  box-shadow:
    inset 0 0 48px rgba(101, 213, 238, 0.035),
    inset 0 -24px 42px rgba(0, 0, 0, 0.32);
  pointer-events: none;
}

.scan-horizon::before,
.scan-horizon::after {
  display: none;
}

.cesium-badge {
  position: absolute;
  right: 13px;
  top: 13px;
  z-index: 7;
  border: 1px solid rgba(101, 213, 238, 0.28);
  background: rgba(2, 5, 8, 0.62);
  padding: 4px 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 8px;
  letter-spacing: 0.12em;
  color: rgba(190, 238, 250, 0.76);
}

.orbit-hint {
  position: absolute;
  left: 13px;
  bottom: 13px;
  z-index: 7;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(2, 5, 8, 0.46);
  padding: 4px 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 8px;
  letter-spacing: 0.12em;
  color: rgba(217, 226, 239, 0.58);
}

.cesium-procedural-fallback {
  position: absolute;
  inset: 0;
  z-index: 0;
  display: grid;
  place-items: center;
  gap: 8px;
  padding: 22px;
  text-align: center;
  color: #92a4b7;
}

.fallback-engine {
  position: relative;
  width: min(78%, 540px);
  height: 96px;
  border: 1px solid rgba(176, 188, 205, 0.26);
  border-radius: 999px;
  background:
    linear-gradient(90deg, rgba(101, 213, 238, 0.12), rgba(255, 173, 93, 0.14)),
    rgba(255, 255, 255, 0.025);
}

.fallback-segment {
  position: absolute;
  top: 24px;
  bottom: 24px;
  border: 1px solid rgba(101, 213, 238, 0.38);
  background: rgba(101, 213, 238, 0.1);
}

.fallback-segment:nth-child(1) {
  left: 9%;
  width: 25%;
  border-color: rgba(101, 213, 238, 0.48);
}

.fallback-segment:nth-child(2) {
  left: 37%;
  width: 28%;
  border-color: rgba(255, 173, 93, 0.46);
}

.fallback-segment:nth-child(3) {
  left: 68%;
  width: 19%;
  border-color: rgba(217, 226, 239, 0.38);
  clip-path: polygon(0 0, 100% 24%, 100% 76%, 0 100%);
}

.cesium-procedural-fallback p {
  margin: 0;
  max-width: 430px;
  font-size: 10px;
  line-height: 1.35;
}

.coast-stage-board {
  position: relative;
  height: 236px;
  overflow: hidden;
  border: 1px solid rgba(176, 188, 205, 0.2);
  background:
    radial-gradient(
      circle at 34% 46%,
      rgba(101, 213, 238, 0.14),
      transparent 36%
    ),
    linear-gradient(180deg, #080c11, #050609);
  box-shadow:
    inset 0 0 0 1px rgba(255, 255, 255, 0.03),
    0 20px 44px rgba(0, 0, 0, 0.32);
}

.coast-stage-board::before {
  position: absolute;
  inset: 12px;
  content: "";
  border: 1px solid rgba(217, 226, 239, 0.08);
  box-shadow:
    inset 0 0 54px rgba(101, 213, 238, 0.04),
    inset 0 -30px 45px rgba(0, 0, 0, 0.38);
  pointer-events: none;
}

.coast-shell {
  position: absolute;
  left: 8%;
  right: 18%;
  top: 50%;
  height: 82px;
  transform: translateY(-50%);
}

.coast-shell::before {
  position: absolute;
  inset: 8px 0;
  content: "";
  border: 1px solid rgba(185, 196, 209, 0.32);
  border-radius: 999px 16px 16px 999px;
  background:
    linear-gradient(90deg, rgba(120, 135, 152, 0.28), rgba(46, 58, 73, 0.16)),
    rgba(255, 255, 255, 0.018);
  box-shadow:
    inset 0 18px 30px rgba(255, 255, 255, 0.08),
    inset 0 -26px 34px rgba(0, 0, 0, 0.28);
}

.coast-nose,
.coast-bay,
.coast-bulkhead,
.coast-aft-cap,
.coast-fin,
.coast-centerline {
  position: absolute;
  display: block;
}

.coast-nose {
  left: 0;
  top: 8px;
  width: 17%;
  height: 66px;
  border: 1px solid rgba(185, 196, 209, 0.32);
  border-radius: 999px 10px 10px 999px;
  background:
    radial-gradient(
      circle at 28% 44%,
      rgba(255, 255, 255, 0.18),
      transparent 38%
    ),
    rgba(154, 167, 184, 0.14);
}

.coast-bay {
  top: 16px;
  bottom: 16px;
  border: 1px solid rgba(101, 213, 238, 0.32);
  background: rgba(101, 213, 238, 0.06);
}

.coast-bay-avionics {
  left: 21%;
  width: 18%;
}

.coast-bay-empty {
  left: 43%;
  width: 32%;
  border-color: rgba(255, 173, 93, 0.24);
  background: rgba(255, 173, 93, 0.045);
}

.coast-bulkhead {
  left: 77%;
  top: 14px;
  bottom: 14px;
  width: 3px;
  background: rgba(217, 226, 239, 0.42);
  box-shadow: 0 0 16px rgba(217, 226, 239, 0.18);
}

.coast-aft-cap {
  right: 3%;
  top: 18px;
  width: 13%;
  height: 46px;
  border: 1px solid rgba(185, 196, 209, 0.26);
  background: rgba(122, 133, 150, 0.12);
  clip-path: polygon(0 0, 100% 22%, 100% 78%, 0 100%);
}

.coast-fin {
  right: 8%;
  width: 15%;
  height: 22px;
  border: 1px solid rgba(185, 196, 209, 0.28);
  background: rgba(154, 167, 184, 0.16);
}

.coast-fin-top {
  top: -4px;
  transform: skewX(-24deg);
}

.coast-fin-bottom {
  bottom: -4px;
  transform: skewX(24deg);
}

.coast-centerline {
  left: 5%;
  right: 4%;
  top: 50%;
  height: 1px;
  background: linear-gradient(
    90deg,
    transparent,
    rgba(101, 213, 238, 0.6),
    transparent
  );
}

.coast-status-card {
  position: absolute;
  right: 18px;
  top: 18px;
  z-index: 3;
  max-width: 245px;
  border: 1px solid rgba(255, 173, 93, 0.38);
  background: rgba(7, 9, 12, 0.72);
  padding: 10px 12px;
  box-shadow: 0 18px 38px rgba(0, 0, 0, 0.3);
}

.coast-status-card span,
.coast-badge {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  letter-spacing: 0.12em;
}

.coast-status-card span {
  display: block;
  margin-bottom: 4px;
  font-size: 8px;
  color: rgba(255, 173, 93, 0.82);
}

.coast-status-card strong {
  display: block;
  color: #f2f6fb;
  font-size: 13px;
}

.coast-status-card p {
  margin: 6px 0 0;
  color: #91a0b2;
  font-size: 10px;
  line-height: 1.4;
}

.coast-badge {
  position: absolute;
  right: 13px;
  bottom: 13px;
  z-index: 3;
  border: 1px solid rgba(101, 213, 238, 0.22);
  background: rgba(2, 5, 8, 0.62);
  padding: 4px 6px;
  font-size: 8px;
  color: rgba(190, 238, 250, 0.72);
}

.viewport-ruler {
  position: absolute;
  left: 22px;
  right: 22px;
  bottom: 17px;
  z-index: 8;
  display: none;
  justify-content: space-between;
  pointer-events: none;
}

.viewport-ruler span {
  width: 1px;
  height: 10px;
  background: rgba(217, 226, 239, 0.22);
}

.contract-svg {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  opacity: 0;
  pointer-events: none;
}

.inspection-panel {
  display: grid;
  align-content: center;
  gap: 9px;
  border-inline-start: 1px solid rgba(87, 98, 116, 0.36);
  background:
    linear-gradient(180deg, rgba(12, 15, 20, 0.98), rgba(5, 7, 10, 0.98)),
    radial-gradient(
      circle at 50% 20%,
      rgba(101, 213, 238, 0.1),
      transparent 46%
    );
  padding: 12px;
}

.readout {
  border-bottom: 1px solid rgba(101, 213, 238, 0.22);
  padding-bottom: 8px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.readout span {
  display: block;
  margin-bottom: 5px;
  font-size: 8px;
  letter-spacing: 0.12em;
  color: rgba(101, 213, 238, 0.72);
}

.readout strong {
  display: block;
  color: #edf7ff;
  font-size: 10px;
  line-height: 1.35;
}

.fact-row {
  position: relative;
  width: 100%;
  border: 0;
  border-left: 2px solid rgba(101, 213, 238, 0.36);
  background:
    linear-gradient(90deg, rgba(101, 213, 238, 0.08), transparent 72%),
    rgba(255, 255, 255, 0.018);
  padding: 8px 8px 8px 9px;
  text-align: start;
  cursor: crosshair;
  transition:
    background 160ms ease,
    border-color 160ms ease,
    transform 160ms ease;
}

.fact-row:hover,
.fact-row:focus-visible,
.fact-row.is-active {
  border-left-color: #65d5ee;
  background:
    linear-gradient(90deg, rgba(101, 213, 238, 0.18), transparent 76%),
    rgba(255, 255, 255, 0.035);
  outline: none;
}

.fact-row.is-active {
  transform: translateX(2px);
}

.fact-index {
  display: block;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 9px;
  color: #65d5ee;
}

.fact-label {
  display: block;
  margin-top: 3px;
  font-size: 10px;
  line-height: 1.25;
  color: #d4dce9;
}

.fact-signal {
  position: absolute;
  right: 7px;
  top: 10px;
  width: 5px;
  height: 5px;
  border-radius: 999px;
  background: rgba(101, 213, 238, 0.26);
  box-shadow: 0 0 10px rgba(101, 213, 238, 0.2);
}

.fact-row.is-active .fact-signal {
  background: #65d5ee;
}

.mini-map {
  margin-top: 2px;
  border: 1px solid rgba(176, 188, 205, 0.2);
  padding: 4px;
  background: rgba(0, 0, 0, 0.34);
}

.mini-track {
  position: relative;
  height: 52px;
  overflow: hidden;
  background:
    linear-gradient(90deg, transparent, rgba(101, 213, 238, 0.12), transparent),
    rgba(255, 255, 255, 0.018);
}

.mini-track::before {
  position: absolute;
  left: 6%;
  right: 8%;
  top: 50%;
  height: 1px;
  content: "";
  background: rgba(217, 226, 239, 0.32);
}

.mini-segment {
  position: absolute;
  top: 15px;
  height: 22px;
  border: 1px solid rgba(101, 213, 238, 0.26);
  background: rgba(101, 213, 238, 0.06);
}

.mini-segment:nth-child(1) {
  left: 9%;
  width: 25%;
}

.mini-segment:nth-child(2) {
  left: 38%;
  width: 28%;
  border-color: rgba(255, 173, 93, 0.32);
}

.mini-segment:nth-child(3) {
  left: 69%;
  width: 18%;
  clip-path: polygon(0 0, 100% 24%, 100% 76%, 0 100%);
}

.mini-segment.is-active {
  border-color: #ffad5d;
  background: rgba(255, 173, 93, 0.18);
}

.mini-pin {
  position: absolute;
  width: 7px;
  height: 7px;
  border: 1px solid rgba(101, 213, 238, 0.72);
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.62);
  transform: translate(-50%, -50%);
}

.mini-pin.is-active {
  border-color: #ffad5d;
  background: #ffad5d;
  box-shadow: 0 0 12px rgba(255, 173, 93, 0.42);
}

@media (max-width: 760px) {
  .inspection-layout {
    grid-template-columns: 1fr;
  }

  .inspection-panel {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    border-inline-start: 0;
    border-top: 1px solid rgba(87, 98, 116, 0.36);
  }

  .readout,
  .mini-map {
    grid-column: 1 / -1;
  }

  .cesium-stage {
    height: 190px;
  }
}

@media (prefers-reduced-motion: reduce) {
  *,
  *::before,
  *::after {
    transition-duration: 0.01ms !important;
  }
}
</style>
