<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { Crosshair, Loader2, MapPinned } from "lucide-vue-next";
import CesiumViewer from "@/components/cesium/CesiumViewer.vue";
import type { LandmarkBbox, PublicLandmark } from "@/types/publicLandmark";
import { t } from "@/i18n/useI18n";

type CesiumNS = typeof import("cesium");
const props = defineProps<{
  items: PublicLandmark[];
  selectedId?: string | null;
  placementMode?: boolean;
}>();
const emit = defineEmits<{
  select: [id: string];
  bbox: [bbox: LandmarkBbox];
  place: [point: { lat: number; lon: number }];
}>();

const ready = ref(false);
const error = ref<string | null>(null);
let viewer: import("cesium").Viewer | null = null;
let C: CesiumNS | null = null;
let clickHandler: import("cesium").ScreenSpaceEventHandler | null = null;
let moveEndHandler: (() => void) | null = null;
const entityIds = new Set<string>();
const mapClass = computed(() =>
  props.placementMode ? "cursor-crosshair" : "",
);
const DOMAIN_COLORS = {
  civilian_public: { base: "#4FB8D6", selected: "#7AC9DF" },
  infrastructure: { base: "#8B5CF6", selected: "#C4B5FD" },
  security_public: { base: "#F59E0B", selected: "#FCD34D" },
} as const;

function clearEntities(): void {
  if (!viewer) return;
  entityIds.forEach((id) => viewer?.entities.removeById(id));
  entityIds.clear();
}

function positionsFromGeometry(
  geometry: PublicLandmark["geometry"],
): number[][] {
  if (geometry.type === "Polygon")
    return (geometry.coordinates as number[][][])[0] ?? [];
  if (geometry.type === "MultiPolygon")
    return (geometry.coordinates as number[][][][])[0]?.[0] ?? [];
  return [];
}

function linesFromGeometry(geometry: PublicLandmark["geometry"]): number[][][] {
  if (geometry.type === "LineString")
    return [geometry.coordinates as number[][]];
  if (geometry.type === "MultiLineString")
    return geometry.coordinates as number[][][];
  return [];
}

function draw(): void {
  if (!viewer || !C) return;
  clearEntities();
  props.items.forEach((item) => {
    const id = `public-landmark:${item.id}`;
    entityIds.add(id);
    const selected = item.id === props.selectedId;
    const domainColor = DOMAIN_COLORS[item.domain];
    if (item.geometry.type === "Point") {
      const coords = item.geometry.coordinates as number[];
      viewer!.entities.add({
        id,
        position: C!.Cartesian3.fromDegrees(coords[0], coords[1], 3),
        point: {
          pixelSize: selected ? 13 : 8,
          color: selected
            ? C!.Color.fromCssColorString(domainColor.selected)
            : C!.Color.fromCssColorString(domainColor.base),
          outlineColor: C!.Color.fromCssColorString("#08090a"),
          outlineWidth: selected ? 3 : 2,
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
        },
      });
    } else if (
      item.geometry.type === "LineString" ||
      item.geometry.type === "MultiLineString"
    ) {
      linesFromGeometry(item.geometry).forEach((line, lineIndex) => {
        if (line.length < 2) return;
        const lineId = `${id}:line:${lineIndex}`;
        entityIds.add(lineId);
        viewer!.entities.add({
          id: lineId,
          polyline: {
            positions: line.map(([lon, lat]) =>
              C!.Cartesian3.fromDegrees(lon, lat, 3),
            ),
            width: selected ? 5 : 3,
            material: C!.Color.fromCssColorString(
              selected ? domainColor.selected : domainColor.base,
            ),
            clampToGround: true,
          },
        });
      });
    } else {
      const ring = positionsFromGeometry(item.geometry);
      if (ring.length < 3) return;
      viewer!.entities.add({
        id,
        polygon: {
          hierarchy: new C!.PolygonHierarchy(
            ring.map(([lon, lat]) => C!.Cartesian3.fromDegrees(lon, lat)),
          ),
          material: C!.Color.fromCssColorString(
            selected ? domainColor.selected : domainColor.base,
          ).withAlpha(selected ? 0.35 : 0.18),
          outline: true,
          outlineColor: C!.Color.fromCssColorString(
            selected ? domainColor.selected : domainColor.base,
          ),
        },
      });
    }
  });
  viewer.scene.requestRender?.();
}

function publishBbox(): void {
  if (!viewer || !C) return;
  const rectangle = viewer.camera.computeViewRectangle(
    viewer.scene.globe.ellipsoid,
  );
  if (!rectangle) return;
  emit("bbox", {
    minLon: C.Math.toDegrees(rectangle.west),
    minLat: C.Math.toDegrees(rectangle.south),
    maxLon: C.Math.toDegrees(rectangle.east),
    maxLat: C.Math.toDegrees(rectangle.north),
  });
}

async function onReady(nextViewer: import("cesium").Viewer): Promise<void> {
  viewer = nextViewer;
  C = await import("cesium");
  ready.value = true;
  draw();
  moveEndHandler = publishBbox;
  viewer.camera.moveEnd.addEventListener(moveEndHandler);
  clickHandler = new C.ScreenSpaceEventHandler(viewer.scene.canvas);
  clickHandler.setInputAction(
    (movement: { position: import("cesium").Cartesian2 }) => {
      if (!viewer || !C) return;
      if (props.placementMode) {
        const ray = viewer.camera.getPickRay(movement.position);
        const cartesian = ray
          ? viewer.scene.globe.pick(ray, viewer.scene)
          : undefined;
        if (!cartesian) return;
        const position = C.Cartographic.fromCartesian(cartesian);
        emit("place", {
          lat: C.Math.toDegrees(position.latitude),
          lon: C.Math.toDegrees(position.longitude),
        });
        return;
      }
      const picked = viewer.scene.pick(movement.position) as
        | { id?: { id?: string } | string }
        | undefined;
      const rawId = typeof picked?.id === "string" ? picked.id : picked?.id?.id;
      if (rawId?.startsWith("public-landmark:"))
        emit(
          "select",
          rawId.slice("public-landmark:".length).split(":line:", 1)[0],
        );
    },
    C.ScreenSpaceEventType.LEFT_CLICK,
  );
  publishBbox();
}

function cleanup(): void {
  if (viewer && moveEndHandler)
    viewer.camera.moveEnd.removeEventListener(moveEndHandler);
  clickHandler?.destroy();
  clickHandler = null;
  moveEndHandler = null;
  clearEntities();
  viewer = null;
  C = null;
}

watch(
  () => [props.items, props.selectedId] as const,
  draw,
  { deep: true },
);
onBeforeUnmount(cleanup);
</script>

<template>
  <section
    class="relative h-full min-h-[300px] overflow-hidden bg-graphite-deeper"
    :class="mapClass"
    data-testid="public-landmarks-map"
  >
    <CesiumViewer
      :anchor="{ lat: 23.3, lon: 48.4 }"
      :camera-distance="3400000"
      height="100%"
      class="absolute inset-0 !rounded-none !border-0"
      @ready="onReady"
      @error="error = $event"
    />
    <div
      class="pointer-events-none absolute inset-0 bg-[linear-gradient(rgba(79,184,214,.035)_1px,transparent_1px),linear-gradient(90deg,rgba(79,184,214,.035)_1px,transparent_1px)] bg-[size:64px_64px]"
    />
    <div
      class="pointer-events-none absolute end-3 top-3 z-10 w-fit max-w-[calc(100%-1.5rem)] border border-line bg-graphite/90 px-2 py-1.5 shadow-panel backdrop-blur"
      data-testid="landmark-domain-legend"
      :aria-label="t('landmarks.mapLegend')"
    >
      <p
        class="mb-1 hidden font-mono text-[8px] uppercase tracking-widest text-text-muted sm:block"
      >
        {{ t("landmarks.mapLegend") }}
      </p>
      <div
        class="flex flex-wrap justify-end gap-x-2.5 gap-y-1 text-[9px] leading-none text-text-secondary"
      >
        <div class="flex items-center gap-1.5">
          <span class="h-1.5 w-1.5 bg-[#4FB8D6]" />{{
            t("landmarks.domains.civilian_public")
          }}
        </div>
        <div class="flex items-center gap-1.5">
          <span class="h-1.5 w-1.5 bg-[#8B5CF6]" />{{
            t("landmarks.domains.infrastructure")
          }}
        </div>
        <div class="flex items-center gap-1.5">
          <span class="h-1.5 w-1.5 bg-[#F59E0B]" />{{
            t("landmarks.domains.security_public")
          }}
        </div>
      </div>
    </div>
    <div
      v-if="placementMode"
      class="absolute start-1/2 top-4 z-10 -translate-x-1/2 border border-accent/40 bg-graphite/90 px-3 py-2 text-xs text-accent shadow-glow backdrop-blur"
      data-testid="map-placement-hint"
    >
      <Crosshair :size="13" class="me-1 inline" />
      {{ t("landmarks.placeHint") }}
    </div>
    <div
      v-if="!ready && !error"
      class="absolute inset-0 grid place-items-center bg-graphite-deeper/80"
    >
      <Loader2 class="animate-spin text-accent" :size="20" />
    </div>
    <div
      v-if="error"
      class="absolute inset-0 grid place-items-center bg-graphite-deeper/90 p-8 text-center text-xs text-danger"
    >
      <MapPinned :size="20" class="mb-2" />{{ error }}
    </div>
  </section>
</template>
