<script setup lang="ts">
/**
 * J-R12.1.4 — RocketProductPageView (Roketsan-style per-rocket page).
 *
 * Mounted at ``/library/:rocketId``. Closes the R12 vertical slice:
 * user opens a rocket → sees the marketing-grade product card → drags
 * to rotate the 3D viewer → clicks a hotspot → drawer surfaces details
 * → downloads the PDF datasheet → opens the rocket in the Stage-1
 * wizard pre-filled from the SAME spec.
 *
 * Layout (16:10 → 12 col grid on ≥ md):
 *
 *   ╭ HEADER bar — back to library + classification badge ─────────────╮
 *   ┃                                                                  ┃
 *   ┃   3D PANE (60%)                  │  INFO PANE (40%, scroll)      ┃
 *   ┃   - interactive RocketComposer   │  - display_name + family       ┃
 *   ┃   - Rocket3DHotspots overlay     │  - summary                     ┃
 *   ┃   - 4 preset buttons             │  - mission capabilities        ┃
 *   ┃   - soft contact shadow          │  - potential targets           ┃
 *   ┃                                  │  - tech specs (grouped table)  ┃
 *   ┃                                  │  - [Download PDF] [Open Wizard]┃
 *   ┃                                                                  ┃
 *   ┃   FOOTER strip — other vehicles in this family (clickable cards) ┃
 *   ╰──────────────────────────────────────────────────────────────────╯
 *
 * Backend-First (Rule #1)
 * -----------------------
 *
 *   - `productCard` ← `GET /api/rockets/{id}/product_card` (J-R12.1.1)
 *   - PDF download → `GET /api/rockets/{id}/datasheet.pdf` (J-R12.1.4)
 *   - J-CAT-SCEN.7 mode button → `POST /api/scenarios/from-catalog/{id}`
 *     for the locked catalog reference. The product page no longer
 *     manufactures a catalog scenario locally, and the direct vehicle
 *     fork entry was removed (J-CAT-FORK-COMMIT) — fork happens from the
 *     wizard header on the locked reference.
 *
 * 3D + Hotspot wiring (J-R12.1.2 + J-R12.1.3)
 * -------------------------------------------
 *
 *   - `RocketComposer` receives `interactive`, `cameraPreset`,
 *     `contactShadow`. Its `defineExpose` triplet (`getCamera`,
 *     `getRenderer`) feeds the overlay so the hotspot dots track the
 *     rocket while the user orbits the camera.
 *   - `Rocket3DHotspots` mounts directly on top of the composer canvas
 *     and projects every hotspot every animation frame.
 *   - `RocketHotspotDrawer` slides in from the right when the user
 *     clicks a dot; the page owns `selectedHotspot` so the drawer is
 *     stateless.
 *
 * @req SR-PRODPAGE-006 SR-PRODPAGE-007
 */
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";

import RocketComposer from "@/components/RocketComposer.vue";
import Rocket3DHotspots from "@/components/library/Rocket3DHotspots.vue";
import RocketHotspotDrawer from "@/components/library/RocketHotspotDrawer.vue";
import GuidedTourControls from "@/components/library/GuidedTourControls.vue";
import GuidedTourInfoCard from "@/components/library/GuidedTourInfoCard.vue";
import {
  useRocketHotspots,
  type RocketHotspot,
} from "@/composables/useRocketHotspots";
import { useGuidedTour } from "@/composables/useGuidedTour";
import {
  fetchProductCard,
  getDatasheetPdfUrl,
  type ProductCard,
  type SpecRow,
} from "@/api/rocketProduct";
import {
  fetchRocketManifest,
  fetchRocketSpec,
  type RocketManifestEntry,
} from "@/api/rockets";
import type { RocketSpec } from "@/types/rocket";
import { useRocketStore } from "@/stores/useRocketStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useToastStore } from "@/stores/useToastStore";

// ──────────────────────────────────────────────────────────────────────────
// Routing + stores
// ──────────────────────────────────────────────────────────────────────────

const route = useRoute();
const router = useRouter();
const scenario = useScenarioStore();
const toast = useToastStore();
// J-R7.1.6 follow-up — same rationale as RocketLibraryView: keep the
// central useRocketStore in sync with this product page's id so a
// shareable URL like /library/AIM_9_Lite + Open lands a complete state.
const rocketStore = useRocketStore();

const rocketId = computed(() => String(route.params.rocketId));

// ──────────────────────────────────────────────────────────────────────────
// Reactive state
// ──────────────────────────────────────────────────────────────────────────

const productCard = ref<ProductCard | null>(null);
const spec = ref<RocketSpec | null>(null);
const manifest = ref<RocketManifestEntry[]>([]);
const loading = ref(true);
const loadError = ref<string | null>(null);
const actionPending = ref<string | null>(null);

type CameraPreset = "front" | "side" | "3q" | "top";
const cameraPreset = ref<CameraPreset | null>(null);
function setPreset(p: CameraPreset): void {
  cameraPreset.value = p;
}

// Hotspot composable — derives the five anchor positions from the spec.
const { hotspots } = useRocketHotspots(spec);
const selectedHotspot = ref<RocketHotspot | null>(null);
// SHOWCASE F12 (derived) — active hotspot id forwarded to `RocketComposer`
// so clicking a dot tweens the camera onto the matching component.
// Independent of `cameraPreset` (front/side/3q/top) — a preset click
// overrides the focus tween via the composer's existing watcher chain.
const focusHotspotId = ref<string | null>(null);

// J-R7.21-TOUR — Guided Tour sequencer (ROCKET_3D_PLAN F24).
//
// Drives the camera + info card through the canonical hotspot playlist
// (4-5 stops for a single-stage rocket, 4 + N + (N-1) for a multi-stage
// stack). When `tour.isActive`, the tour owns `focusHotspotId` and the
// drawer hides — the tour's own info card takes over. Clicking a
// hotspot dot during the tour jumps to that stop (`tour.goTo`) so
// operator input is absorbed without breaking the playlist.
//
// @req SR-DSN-TOUR-001 SR-DSN-TOUR-005
const tour = useGuidedTour(hotspots);
// Effective focus id — tour takes priority while active, otherwise
// fall back to the click-driven `focusHotspotId`. The composer's
// existing watcher chain handles the tween either way.
const effectiveFocusId = computed<string | null>(() => {
  if (tour.isActive.value) return tour.currentStop.value?.id ?? null;
  return focusHotspotId.value;
});

function onHotspotClick(h: RocketHotspot): void {
  // During a tour, absorb the click as a jump-to-stop. Outside of tour
  // mode, fall back to the legacy "open drawer + tween" behaviour.
  if (tour.isActive.value) {
    const idx = hotspots.value.findIndex((stop) => stop.id === h.id);
    if (idx >= 0) tour.goTo(idx);
    return;
  }
  selectedHotspot.value = h;
  // J-R12.2.1 wire-up: forward the click to the composer's focus tween.
  // The composer derives the anchor from the SAME `useRocketHotspots`
  // composable used here (Rule #9 single SSOT), so the dot the operator
  // clicks and the camera pose it triggers are guaranteed to align.
  focusHotspotId.value = h.id;
}
function closeDrawer(): void {
  selectedHotspot.value = null;
}

// Hide the click-driven drawer while the tour is running. Operators who
// click a dot during a tour see the tour card update (not a competing
// sidebar drawer) — single source of attention.
const drawerHotspot = computed<RocketHotspot | null>(() => {
  if (tour.isActive.value) return null;
  return selectedHotspot.value;
});

// RocketComposer ref → forward camera + canvas to the overlay.
const composerRef = ref<InstanceType<typeof RocketComposer> | null>(null);
function getCamera() {
  return composerRef.value?.getCamera?.() ?? null;
}
function getCanvas() {
  return composerRef.value?.getRenderer?.()?.domElement ?? null;
}

// ──────────────────────────────────────────────────────────────────────────
// PDF datasheet URL — direct <a href> target.
// ──────────────────────────────────────────────────────────────────────────
const pdfHref = computed<string>(() => getDatasheetPdfUrl(rocketId.value));

// ──────────────────────────────────────────────────────────────────────────
// Catalog scenario mode gate — every action waits for a backend response
// before mutating wizard state (J-CAT-SCEN.7).
// ──────────────────────────────────────────────────────────────────────────
// J-CAT-SCEN.FORK-NO-DIFF + J-CAT-FORK-COMMIT (2026-07-03) — the product
// page now offers exactly ONE catalog authoring entry: simulate the
// catalog data as-is (locked reference). The direct "Fork vehicle" button
// was removed because it forked the VehicleRecord WITHOUT re-seeding the
// mission/GNC drafts from the catalog (Rule #89 identity-continuity
// hazard). Fork now happens from the wizard header on a locked reference,
// where `useScenarioStore.saveVehicleVariant` re-seeds all three drafts
// from the server catalog projection by contract.
async function startCatalogScenario(): Promise<void> {
  actionPending.value = "reference";
  try {
    if (scenario.returnToActiveSignedVehicleForCatalog(rocketId.value)) {
      rocketStore.select(rocketId.value);
      toast.success(
        "Signed vehicle ready",
        "Returning to the signed fork for this catalog rocket.",
      );
      router.push({ name: "stage.vehicle.entry" });
      return;
    }
    await scenario.createFromCatalog(
      rocketId.value,
      "reference",
      productCard.value?.display_name,
    );
    rocketStore.select(rocketId.value);
    toast.success(
      "Catalog scenario ready",
      "Backend created a locked catalog-reference scenario.",
    );
    router.push({ name: "stage.vehicle.entry" });
  } catch {
    toast.error("Catalog scenario failed", scenario.error ?? "request failed");
  } finally {
    actionPending.value = null;
  }
}

// ──────────────────────────────────────────────────────────────────────────
// Spec rows — group by category for sectioned display.
// ──────────────────────────────────────────────────────────────────────────
const GROUP_ORDER: SpecRow["group"][] = [
  "geometry",
  "mass",
  "propulsion",
  "performance",
  "envelope",
  "guidance",
];
const GROUP_LABELS: Record<SpecRow["group"], string> = {
  geometry: "Geometry",
  mass: "Mass",
  propulsion: "Propulsion",
  performance: "Performance",
  envelope: "Operating Envelope",
  guidance: "Guidance",
};

const specsByGroup = computed<Record<string, SpecRow[]>>(() => {
  const out: Record<string, SpecRow[]> = {};
  for (const row of productCard.value?.technical_specs ?? []) {
    if (!out[row.group]) out[row.group] = [];
    out[row.group].push(row);
  }
  return out;
});

// ──────────────────────────────────────────────────────────────────────────
// Related vehicles — siblings in the same canonical family.
//
// F-4 closure (J-F4.INDEX-CANONICAL-FAMILY, 2026-06-05): match on the
// canonical `family` (e.g. `anti_tank_atgm`) instead of the legacy
// 3-bucket `display_family`. Pre-F-4 this filter walked the entire
// `tactical` bucket (~14 rockets) and showed unrelated siblings as
// "related"; post-fix the related list is exactly the canonical-family
// siblings — much smaller, much more useful.
// ──────────────────────────────────────────────────────────────────────────
const relatedVehicles = computed<RocketManifestEntry[]>(() => {
  const entry = manifest.value.find((m) => m.id === rocketId.value);
  if (!entry) return [];
  return manifest.value
    .filter((m) => m.id !== entry.id && m.family === entry.family)
    .slice(0, 6);
});

function openRelated(id: string): void {
  router.push({ name: "library.product", params: { rocketId: id } });
}

// ──────────────────────────────────────────────────────────────────────────
// Lifecycle
// ──────────────────────────────────────────────────────────────────────────
onMounted(async () => {
  loading.value = true;
  loadError.value = null;
  try {
    const [card, rocketSpec, mfst] = await Promise.all([
      fetchProductCard(rocketId.value),
      fetchRocketSpec(rocketId.value),
      fetchRocketManifest().catch(() => [] as RocketManifestEntry[]),
    ]);
    productCard.value = card;
    spec.value = rocketSpec;
    manifest.value = mfst;
  } catch (e: unknown) {
    loadError.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
});
</script>

<template>
  <div
    data-testid="rocket-product-page"
    class="min-h-screen bg-graphite-deeper text-text-primary"
  >
    <!-- Loading state -->
    <div
      v-if="loading"
      data-testid="rocket-product-loading"
      class="grid h-screen place-items-center"
    >
      <div class="font-mono text-2xs text-text-muted">
        loading {{ rocketId }}…
      </div>
    </div>

    <!-- Error state -->
    <div
      v-else-if="loadError"
      data-testid="rocket-product-error"
      class="grid h-screen place-items-center px-6 text-center"
    >
      <div>
        <div class="font-display text-xl text-amber-400">
          Failed to load {{ rocketId }}
        </div>
        <div class="mt-2 font-mono text-2xs text-text-muted">
          {{ loadError }}
        </div>
        <button
          class="mt-6 rounded-md border border-line bg-graphite-surface/40 px-4 py-2 text-2xs text-text-secondary hover:border-accent hover:text-accent"
          @click="router.push('/library')"
        >
          ← Back to library
        </button>
      </div>
    </div>

    <!-- Main layout -->
    <div v-else-if="productCard && spec" class="flex h-screen flex-col">
      <!-- ═══════════════════════════════════════════════════════════
           HEADER bar — back link + classification badge + raw id
           ═══════════════════════════════════════════════════════ -->
      <header
        class="flex items-center justify-between border-b border-line px-6 py-4"
      >
        <button
          data-testid="back-to-library"
          class="font-mono text-2xs text-text-muted hover:text-accent"
          type="button"
          @click="router.push('/library')"
        >
          ← Back to library
        </button>
        <div class="flex items-center gap-3">
          <span
            data-testid="rocket-product-classification"
            class="rounded-full border border-accent/40 bg-accent/10 px-3 py-1 text-2xs uppercase tracking-wider text-accent"
          >
            {{ productCard.classification }}
          </span>
          <span class="font-mono text-2xs text-text-muted">
            {{ productCard.id }}
          </span>
        </div>
      </header>

      <!-- ═══════════════════════════════════════════════════════════
           3D PANE (60%) + INFO PANE (40%)
           ═══════════════════════════════════════════════════════ -->
      <div class="flex flex-1 overflow-hidden">
        <!-- 3D PANE -->
        <section
          data-testid="rocket-product-3d-pane"
          class="relative flex-[3] border-r border-line"
          style="
            background: radial-gradient(
              ellipse at 50% 60%,
              #0c1117 0%,
              #050608 70%
            );
          "
        >
          <RocketComposer
            ref="composerRef"
            :spec="spec"
            :interactive="true"
            :camera-preset="cameraPreset"
            :focus-hotspot-id="effectiveFocusId"
            :contact-shadow="true"
            :auto-fit="true"
            :bloom="true"
            :idle-auto-rotate="!tour.isActive.value"
          />
          <!-- Hotspot overlay — sits on top of the canvas. -->
          <Rocket3DHotspots
            :hotspots="hotspots"
            :get-camera="getCamera"
            :get-canvas="getCanvas"
            @hotspot-click="onHotspotClick"
          />
          <!-- Guided Tour HUD — top-right corner of the 3D pane. -->
          <GuidedTourControls :tour="tour" :hotspots="hotspots" />
          <!-- Camera preset buttons (bottom-left). -->
          <div
            class="absolute bottom-6 left-6 flex gap-2"
            data-testid="rocket-product-presets"
          >
            <button
              v-for="p in ['front', 'side', '3q', 'top'] as const"
              :key="p"
              :data-testid="`preset-${p}`"
              class="rounded-md border px-3 py-1.5 text-2xs uppercase tracking-wider transition"
              :class="
                cameraPreset === p
                  ? 'border-accent bg-accent/10 text-accent'
                  : 'border-line bg-graphite-surface/50 text-text-muted hover:text-text-primary'
              "
              type="button"
              @click="setPreset(p)"
            >
              {{ p }}
            </button>
          </div>
        </section>

        <!-- INFO PANE -->
        <aside
          data-testid="rocket-product-info"
          class="flex-[2] overflow-y-auto px-8 py-6"
        >
          <h1
            data-testid="rocket-product-name"
            class="font-display text-3xl font-light tracking-tight"
          >
            {{ productCard.display_name }}
          </h1>
          <div class="mt-1 text-2xs uppercase tracking-wider text-text-muted">
            <span v-if="productCard.family">{{ productCard.family }}</span>
            <span v-if="productCard.nation"> · {{ productCard.nation }}</span>
            <span v-if="productCard.operator_class">
              · {{ productCard.operator_class.replace(/_/g, " ") }}
            </span>
          </div>

          <p
            v-if="productCard.summary"
            data-testid="rocket-product-summary"
            class="mt-6 text-sm leading-relaxed text-text-secondary"
          >
            {{ productCard.summary }}
          </p>

          <!-- System Capabilities -->
          <section
            v-if="productCard.mission_capabilities.length > 0"
            data-testid="rocket-product-capabilities"
            class="mt-8"
          >
            <h2
              class="font-display text-sm font-medium uppercase tracking-wider text-accent"
            >
              System Capabilities
            </h2>
            <ul class="mt-3 space-y-1.5 text-sm text-text-secondary">
              <li
                v-for="(c, i) in productCard.mission_capabilities"
                :key="i"
                class="flex gap-2"
              >
                <span class="text-accent">•</span>
                <span>{{ c }}</span>
              </li>
            </ul>
          </section>

          <!-- Potential Targets -->
          <section
            v-if="productCard.potential_targets.length > 0"
            data-testid="rocket-product-targets"
            class="mt-8"
          >
            <h2
              class="font-display text-sm font-medium uppercase tracking-wider text-accent"
            >
              Potential Targets
            </h2>
            <ul class="mt-3 space-y-1.5 text-sm text-text-secondary">
              <li
                v-for="(t, i) in productCard.potential_targets"
                :key="i"
                class="flex gap-2"
              >
                <span class="text-accent">•</span>
                <span>{{ t }}</span>
              </li>
            </ul>
          </section>

          <!-- Technical Specifications -->
          <section
            v-if="productCard.technical_specs.length > 0"
            data-testid="rocket-product-specs"
            class="mt-8"
          >
            <h2
              class="font-display text-sm font-medium uppercase tracking-wider text-accent"
            >
              Technical Specifications
            </h2>
            <template v-for="group in GROUP_ORDER" :key="group">
              <div v-if="specsByGroup[group]" class="mt-4">
                <h3
                  class="mb-2 text-2xs uppercase tracking-wider text-text-muted"
                >
                  {{ GROUP_LABELS[group] }}
                </h3>
                <dl
                  class="grid grid-cols-2 gap-x-4 gap-y-1.5 rounded-md border border-line bg-graphite-surface/30 p-3 text-sm"
                  :data-testid="`rocket-product-specs-group-${group}`"
                >
                  <template
                    v-for="(row, i) in specsByGroup[group]"
                    :key="`${group}-${i}`"
                  >
                    <dt class="text-text-muted">
                      {{ row.label }}
                    </dt>
                    <dd class="font-mono text-text-primary">
                      {{ row.value }}
                    </dd>
                  </template>
                </dl>
              </div>
            </template>
          </section>

          <div
            v-if="actionPending"
            data-testid="rocket-product-action-pending"
            class="mt-8 rounded-md border border-accent/30 bg-accent/10 px-4 py-3 text-2xs text-accent"
          >
            Contacting backend for {{ actionPending }}…
          </div>

          <!-- Action row — backend-backed mode decisions (J-CAT-SCEN.7). -->
          <div class="mt-10 grid grid-cols-1 gap-2 sm:grid-cols-2">
            <a
              data-testid="rocket-product-download-pdf"
              :href="pdfHref"
              target="_blank"
              rel="noopener"
              class="rounded-md border border-line bg-graphite-surface/40 px-6 py-3 text-center text-sm font-medium text-text-secondary transition hover:border-accent hover:text-accent"
            >
              Download Datasheet (PDF)
            </a>
            <button
              data-testid="rocket-product-simulate-catalog"
              class="rounded-md border border-accent bg-accent/10 px-6 py-3 text-sm font-medium text-accent transition hover:bg-accent/20 disabled:cursor-wait disabled:opacity-60"
              type="button"
              :disabled="actionPending !== null"
              @click="startCatalogScenario()"
            >
              Simulate catalog data
            </button>
          </div>
        </aside>
      </div>

      <!-- ═══════════════════════════════════════════════════════════
           RELATED VEHICLES strip — siblings in the same family
           ═══════════════════════════════════════════════════════ -->
      <section
        v-if="relatedVehicles.length > 0"
        data-testid="rocket-product-related"
        class="border-t border-line bg-graphite-deeper px-6 py-6"
      >
        <h3 class="mb-3 text-2xs uppercase tracking-wider text-text-muted">
          Other Vehicles in this Family
        </h3>
        <div
          class="flex snap-x snap-mandatory gap-3 overflow-x-auto pb-2"
          style="scrollbar-width: thin"
        >
          <button
            v-for="r in relatedVehicles"
            :key="r.id"
            :data-testid="`rocket-product-related-${r.id}`"
            class="group snap-start rounded-md border border-line bg-graphite-surface/40 px-4 py-3 text-left transition hover:border-accent hover:bg-graphite-surface/60"
            type="button"
            @click="openRelated(r.id)"
          >
            <div class="text-2xs uppercase tracking-wider text-text-muted">
              <!-- F-4: show the legacy bucket here (short, fits the chip);
                   the canonical family lives in `family` for the related
                   filter above. -->
              {{ r.display_family }}
            </div>
            <div
              class="mt-1 font-display text-sm text-text-primary group-hover:text-accent"
            >
              {{ r.name }}
            </div>
          </button>
        </div>
      </section>

      <!-- Hotspot drawer — fixed-positioned, owns its own transition.
           Hidden while the Guided Tour is running so the operator sees a
           single info surface (the tour card) instead of two competing
           panels. -->
      <RocketHotspotDrawer :hotspot="drawerHotspot" @close="closeDrawer" />

      <!-- Guided Tour info card — slides in from the right when the tour
           is active. Mutually exclusive with the click-driven drawer
           above (see `drawerHotspot` computed). -->
      <GuidedTourInfoCard :tour="tour" :spec="spec" :card="productCard" />
    </div>
  </div>
</template>
