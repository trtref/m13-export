<script setup lang="ts">
/**
 * Static Cesium-owned renderer for the Stage-1 vehicle-authoring rail.
 *
 * Three.js is intentionally confined to the offscreen authored-geometry build
 * and GLB export. The only visible WebGL canvas belongs to CesiumJS. No globe,
 * map, telemetry, or flight replay is created for this design-time surface.
 */
import { onBeforeUnmount, onMounted, ref, watch } from "vue";

import { enhanceRocketWithParts } from "@/composers/applyParts";
import {
  buildRocket,
  disposeRocket,
  materialsForSpec,
  partMaterialMap,
} from "@/composers/buildRocket";
import type { CpCgMarkers } from "@/composables/useCpCgMarkers";
import { useI18n } from "@/i18n/useI18n";
import type { RocketSpec } from "@/types/rocket";
import CesiumVehicleEngineeringOverlay from "./CesiumVehicleEngineeringOverlay.vue";
import { exportCesiumVehicleGlbUrl } from "./exportCesiumVehicleGlb";
import { suppressUnauthoredCesiumNoseTip } from "./suppressUnauthoredCesiumNoseTip";

type CesiumNS = typeof import("cesium");
type PreviewStatus = "empty" | "loading" | "ready" | "error";

// Neutral aerospace product-studio lighting. These values are deliberately
// fleet-wide: the shared authored PBR palette remains the only material truth.
// The direct key is restrained to keep polished aluminum below white clip,
// while the broader specular IBL term makes shadow-side metal and fins readable.
const STUDIO_KEY_DIRECTION = [-0.45, 1, -0.24] as const;
const STUDIO_SCENE_KEY_INTENSITY = 1.8;
const STUDIO_MODEL_LIGHT_RGB = [1.24, 1.27, 1.23] as const;
const STUDIO_IBL_FACTOR = [1, 0.84] as const;
const STUDIO_AMBIENT_SH_RGB = [5.4, 5.45, 5.47] as const;

const props = defineProps<{
  spec: RocketSpec | null;
  markers: CpCgMarkers | null;
}>();
const { t, isRtl } = useI18n();

const containerEl = ref<HTMLDivElement | null>(null);
const status = ref<PreviewStatus>("empty");
const errorMessage = ref<string | null>(null);

let Cesium: CesiumNS | null = null;
let viewer: import("cesium").Viewer | null = null;
let viewerPromise: Promise<import("cesium").Viewer> | null = null;
let visibleModel: import("cesium").Model | null = null;
let visibleModelUrl: string | null = null;
let buildAbort: AbortController | null = null;
let resizeObserver: ResizeObserver | null = null;
let lifecycleActive = false;
let buildRevision = 0;

function isModelDestroyed(model: import("cesium").Model): boolean {
  return typeof model.isDestroyed === "function" && model.isDestroyed();
}

function releaseModel(
  model: import("cesium").Model | null,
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
  releaseModel(visibleModel, visibleModelUrl);
  visibleModel = null;
  visibleModelUrl = null;
  viewer?.scene.requestRender();
}

function configureInstrumentScene(
  C: CesiumNS,
  candidate: import("cesium").Viewer,
): void {
  const scene = candidate.scene;
  scene.globe.show = false;
  if (scene.skyBox) scene.skyBox.show = false;
  if (scene.sun) scene.sun.show = false;
  if (scene.moon) scene.moon.show = false;
  if (scene.skyAtmosphere) scene.skyAtmosphere.show = false;
  scene.fog.enabled = false;
  scene.backgroundColor = C.Color.TRANSPARENT;
  scene.highDynamicRange = true;
  scene.light = new C.DirectionalLight({
    direction: C.Cartesian3.normalize(
      // Camera sits at (+X, -Y). Emit the key toward the vehicle from that
      // same front quarter. IBL supplies the broad fill; this light retains
      // body curvature, panel relief, and one controlled metallic highlight.
      new C.Cartesian3(...STUDIO_KEY_DIRECTION),
      new C.Cartesian3(),
    ),
    color: C.Color.fromCssColorString("#f3f6f7"),
    intensity: STUDIO_SCENE_KEY_INTENSITY,
  });

  const controls = scene.screenSpaceCameraController;
  controls.enableRotate = false;
  controls.enableTranslate = false;
  controls.enableZoom = false;
  controls.enableTilt = false;
  controls.enableLook = false;

  candidate.resolutionScale = Math.min(window.devicePixelRatio || 1, 2);
  (candidate.cesiumWidget.creditContainer as HTMLElement).style.display =
    "none";
}

async function ensureViewer(): Promise<import("cesium").Viewer> {
  if (viewer) return viewer;
  if (viewerPromise) return viewerPromise;

  viewerPromise = (async () => {
    const C = await import("cesium");
    if (!lifecycleActive || !containerEl.value) {
      throw new Error("Vehicle preview was disposed before Cesium initialised");
    }
    Cesium = C;
    C.Ion.defaultAccessToken = "";
    const candidate = new C.Viewer(containerEl.value, {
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
      throw new Error(
        "Vehicle preview was disposed during Cesium initialisation",
      );
    }
    configureInstrumentScene(C, candidate);
    viewer = candidate;
    resizeObserver = new ResizeObserver(() => {
      if (!viewer || viewer.isDestroyed()) return;
      viewer.resize();
      viewer.scene.requestRender();
    });
    resizeObserver.observe(containerEl.value);
    return candidate;
  })();

  try {
    return await viewerPromise;
  } catch (error) {
    viewerPromise = null;
    throw error;
  }
}

function frameAuthoredVehicle(
  C: CesiumNS,
  candidate: import("cesium").Viewer,
  authoredLengthM: number,
): void {
  const camera = candidate.camera;
  const frustum = camera.frustum as import("cesium").PerspectiveFrustum;
  frustum.fov = C.Math.toRadians(45);

  const cameraDistanceM = Math.max(0.25, authoredLengthM * 1.55);
  const destination = new C.Cartesian3(
    cameraDistanceM * 0.32,
    -cameraDistanceM,
    authoredLengthM * 0.015,
  );
  const direction = C.Cartesian3.normalize(
    C.Cartesian3.negate(destination, new C.Cartesian3()),
    new C.Cartesian3(),
  );
  camera.setView({
    destination,
    orientation: {
      direction,
      up: C.Cartesian3.UNIT_Z,
    },
  });
}

async function rebuildAuthoredModel(): Promise<void> {
  const revision = ++buildRevision;
  buildAbort?.abort();
  buildAbort = new AbortController();
  const signal = buildAbort.signal;
  clearVisibleModel();
  errorMessage.value = null;

  const spec = props.spec;
  if (!spec) {
    status.value = "empty";
    return;
  }
  status.value = "loading";

  let nextModel: import("cesium").Model | null = null;
  let nextUrl: string | null = null;
  try {
    const candidate = await ensureViewer();
    if (!lifecycleActive || signal.aborted || revision !== buildRevision)
      return;
    const C = Cesium;
    if (!C) throw new Error("Cesium module did not initialise");

    const materials = materialsForSpec(spec);
    const built = buildRocket(spec, materials);
    try {
      await enhanceRocketWithParts(
        built.group,
        partMaterialMap(materials),
        signal,
      );
      if (!lifecycleActive || signal.aborted || revision !== buildRevision)
        return;
      suppressUnauthoredCesiumNoseTip(built);
      nextUrl = await exportCesiumVehicleGlbUrl(built);
    } finally {
      disposeRocket(built.group);
    }
    if (!nextUrl) throw new Error("Authored vehicle GLB export is unavailable");
    if (!lifecycleActive || signal.aborted || revision !== buildRevision) {
      URL.revokeObjectURL(nextUrl);
      return;
    }

    const uprightModelMatrix = C.Matrix4.fromRotationTranslation(
      C.Matrix3.fromRotationY(-C.Math.PI_OVER_TWO),
    );
    nextModel = await C.Model.fromGltfAsync({
      url: nextUrl,
      modelMatrix: uprightModelMatrix,
      scale: 1,
      minimumPixelSize: 0,
      maximumScale: 1,
      allowPicking: false,
      incrementallyLoadTextures: false,
      asynchronous: true,
      // A restrained near-neutral HDR key preserves the authored response
      // without clipping the aluminum highlight or recoloring olive/brass.
      lightColor: new C.Cartesian3(...STUDIO_MODEL_LIGHT_RGB),
      silhouetteSize: 0,
    });
    // The default model-owned IBL object has no useful Earth/sky irradiance at
    // our origin-centred, globe-free studio. Supply neutral diffuse ambient
    // plus broad specular fill so rear-facing metal and fins remain readable
    // without flattening the directional key or changing material values.
    nextModel.imageBasedLighting.imageBasedLightingFactor = new C.Cartesian2(
      ...STUDIO_IBL_FACTOR,
    );
    nextModel.imageBasedLighting.sphericalHarmonicCoefficients = [
      new C.Cartesian3(...STUDIO_AMBIENT_SH_RGB),
      ...Array.from({ length: 8 }, () => new C.Cartesian3(0, 0, 0)),
    ];
    if (!lifecycleActive || signal.aborted || revision !== buildRevision) {
      releaseModel(nextModel, nextUrl);
      return;
    }

    candidate.scene.primitives.add(nextModel);
    visibleModel = nextModel;
    visibleModelUrl = nextUrl;
    nextModel = null;
    nextUrl = null;
    frameAuthoredVehicle(C, candidate, built.metadata.total_length_m);
    candidate.scene.requestRender();
    status.value = "ready";
  } catch (error) {
    releaseModel(nextModel, nextUrl);
    if (!lifecycleActive || signal.aborted || revision !== buildRevision)
      return;
    status.value = "error";
    errorMessage.value =
      error instanceof Error ? error.message : "Unknown Cesium preview error";
  }
}

watch(
  () => props.spec,
  () => {
    void rebuildAuthoredModel();
  },
  { deep: true },
);

onMounted(() => {
  lifecycleActive = true;
  void rebuildAuthoredModel();
});

onBeforeUnmount(() => {
  lifecycleActive = false;
  buildRevision += 1;
  buildAbort?.abort();
  resizeObserver?.disconnect();
  resizeObserver = null;
  clearVisibleModel();
  if (viewer && !viewer.isDestroyed()) viewer.destroy();
  viewer = null;
  viewerPromise = null;
  Cesium = null;
});
</script>

<template>
  <section
    class="relative h-full w-full overflow-hidden"
    :aria-label="t('vehiclePreview.aria')"
    data-testid="cesium-vehicle-preview"
    data-renderer="cesium"
  >
    <div
      ref="containerEl"
      class="absolute inset-0"
      data-testid="cesium-vehicle-canvas"
    />

    <div
      v-if="status !== 'ready'"
      class="pointer-events-none absolute inset-0 z-20 grid place-items-center"
      data-testid="cesium-vehicle-preview-state"
      :data-state="status"
    >
      <div
        class="max-w-[78%] border-l border-cyan-400/35 bg-graphite-deeper/85 px-3 py-2 shadow-panel backdrop-blur-sm"
        :class="isRtl ? 'font-display' : 'font-mono'"
      >
        <p
          class="text-[10px] text-cyan-300/80"
          :class="isRtl ? 'font-display tracking-normal' : 'font-mono uppercase tracking-[0.22em]'"
        >
          {{ t('vehiclePreview.designPreview') }}
        </p>
        <p
          v-if="status === 'loading'"
          class="mt-1 text-xs text-text-secondary"
        >
          {{ t('vehiclePreview.building') }}
        </p>
        <p
          v-else-if="status === 'empty'"
          class="mt-1 text-xs text-text-secondary"
        >
          {{ t('vehiclePreview.geometryNotReady') }}
        </p>
        <template v-else>
          <p class="mt-1 text-xs text-danger">
            {{ t('vehiclePreview.unavailable') }}
          </p>
          <p class="mt-1 line-clamp-2 text-[10px] text-text-muted">
            {{ errorMessage }}
          </p>
        </template>
      </div>
    </div>

    <CesiumVehicleEngineeringOverlay
      v-if="status === 'ready' && markers"
      :markers="markers"
    />

    <div
      v-else-if="status === 'ready'"
      class="pointer-events-none absolute bottom-[10%] left-1/2 z-10 -translate-x-1/2 whitespace-nowrap border-l border-text-muted/50 bg-graphite-deeper/80 px-2 py-1 text-[9px] text-text-muted sm:text-[10px]"
      :class="isRtl ? 'font-display tracking-normal' : 'font-mono uppercase tracking-wider'"
      data-testid="cesium-cp-cg-awaiting"
    >
      {{ t('vehiclePreview.awaitingPhysics') }}
    </div>

    <div
      class="pointer-events-none absolute right-2 top-2 z-10 border border-white/10 bg-graphite-deeper/75 px-2 py-1 text-[9px] text-text-muted"
      :class="isRtl ? 'font-display tracking-normal' : 'font-mono uppercase tracking-[0.16em]'"
    >
      {{ t('vehiclePreview.authoredGeometry') }}
    </div>
  </section>
</template>

<style scoped>
:deep(.cesium-viewer),
:deep(.cesium-viewer-cesiumWidgetContainer),
:deep(.cesium-widget),
:deep(.cesium-widget canvas) {
  width: 100%;
  height: 100%;
  background: transparent !important;
}
</style>
