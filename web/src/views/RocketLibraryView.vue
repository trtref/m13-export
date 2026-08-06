<script setup lang="ts">
/**
 * RocketLibraryView — direct-to-catalogue rocket browser.
 *
 * Founding context — J-LIBRARY-DIRECT-TO-GRID (2026-06-08)
 * ────────────────────────────────────────────────────────
 * The operator asked for the library page to "start exactly from the
 * Compare Rockets button" — the catalogue opens directly on its
 * actionable surface. We collapsed the view to a
 * single toolbar (Compare + New vehicle) + the filterable grid.
 *
 * Rule #94 (Operator Decision-Support) condition #4 — cognitive load
 * managed: the operator lands directly on the actionable surface
 * without decorative full-viewport sections before it.
 *
 * The retired cinematic introduction was permanently removed on 2026-07-15.
 * Interactive product-page hotspots remain implemented independently
 * through `useRocketHotspots.ts`.
 */
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ArrowRight, GitCompareArrows, Plus, X } from "lucide-vue-next";
import {
  fetchRocketManifest,
  fetchRocketSpec,
  type RocketManifestEntry,
} from "@/api/rockets";
import type { RocketSpec } from "@/types/rocket";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useRocketStore } from "@/stores/useRocketStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useToastStore } from "@/stores/useToastStore";
import { useBodyScrollLock } from "@/composables/useBodyScrollLock";
import LibraryGrid from "@/components/library/LibraryGrid.vue";
import { t } from "@/i18n/useI18n";

// J-LIBRARY-PAGINATED-GRID (2026-06-08) — the operator asked for the
// library to STOP scrolling vertically. The catalogue is paginated to
// 3 cards per page; this lock makes sure no stray wheel / touch event
// leaks past the contract, identical to the homepage slideshow.
useBodyScrollLock();

const router = useRouter();
const vehicle = useVehicleStore();
const scenario = useScenarioStore();
const toast = useToastStore();
// J-R7.1.6 follow-up — keep the central rocket store in sync with the
// operator's library pick. Until this wire-up, only `vehicle.draft.cloneSource`
// recorded the choice; useSimStore's preset resolver could fall through to the
// catalog default for any caller that hadn't walked Stage 1. Setting
// `rocketStore.selectedId` here means EVERY downstream consumer (telemetry,
// charts, comparator) sees the same id.
const rocketStore = useRocketStore();

const manifest = ref<RocketManifestEntry[]>([]);
const specs = ref<Record<string, RocketSpec>>({});
const loading = ref(true);
const loadError = ref<string | null>(null);
const actionPending = ref<string | null>(null);
const MAX_COMPARE_ROCKETS = 4;
const compareMode = ref(false);
const compareSelectedIds = ref<string[]>([]);
const compareSelectedNames = computed(() =>
  compareSelectedIds.value.map((id) => {
    const meta = manifest.value.find((m) => m.id === id);
    return meta?.name ?? id;
  }),
);

/**
 * Backend-owned catalog mode gate. The component chooses only a rocket id
 * + mode; `useScenarioStore.createFromCatalog` waits for the server to
 * build/stamp/persist the Scenario before any wizard state changes.
 */
// J-CAT-SCEN.FORK-NO-DIFF + J-CAT-FORK-COMMIT (2026-07-03) — the library
// now offers exactly ONE catalog authoring entry per rocket: simulate the
// catalog data as-is (locked reference). The direct card "Fork" action was
// removed because it forked the VehicleRecord WITHOUT re-seeding the
// mission/GNC drafts from the catalog (Rule #89 identity-continuity
// hazard). Fork now happens from the wizard header on a locked reference,
// where `useScenarioStore.saveVehicleVariant` re-seeds all three drafts
// from the server catalog projection by contract.
async function startCatalogScenario(id: string) {
  actionPending.value = `reference:${id}`;
  try {
    if (scenario.returnToActiveSignedVehicleForCatalog(id)) {
      rocketStore.select(id);
      toast.success(
        "Signed vehicle ready",
        "Returning to the signed fork for this catalog rocket.",
      );
      router.push({ name: "stage.vehicle.entry" });
      return;
    }
    const meta = manifest.value.find((m) => m.id === id);
    await scenario.createFromCatalog(id, "reference", meta?.name);
    rocketStore.select(id);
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

/**
 * Start a blank wizard — full reset of the local draft.
 *
 * J-R7.RULE94.BLANK Phase H (2026-06-08) — wired through the canonical
 * `startBlankDraft()` helper instead of calling `reset()` directly.
 *
 * Founding context: this entry point was missed in the original
 * J-R7.RULE94.BLANK sweep; the library grid "+ Add new rocket" CTA
 * still called `vehicle.reset()` directly.
 * Operators clicking "+ Add new rocket" got the right behaviour (reset
 * delegates to the same code path startBlankDraft does today) but the
 * Rule #23 single-source-of-truth contract was violated — a future
 * refactor of `startBlankDraft()` (e.g. adding the audit row or the
 * cross-tab publish that the founding wrapper documents) would not have
 * applied to this caller.
 *
 * Post-fix: every "Start blank" / "Add new rocket" CTA in the codebase
 * routes through the same helper. The CI gate
 * `tools/check_start_blank_coverage.py` enforces this for all 4 entry
 * points now (Rule #61 universal scope).
 *
 * @req SR-DSN-VEHICLE-BLANK-002 Rule #23 + Rule #61 + Rule #94
 */
function newVehicle() {
  vehicle.startBlankDraft();
  scenario.clearCurrentScenario();
  router.push({ name: "stage.vehicle.entry" });
}

/**
 * Open the side-by-side comparator. Pre J-LIBRARY-DIRECT-TO-GRID this
 * deep-linked with the cinematic hero's "featured" pick; with the hero
 * gone the comparator now opens against its own default selection so
 * the operator picks freely there.
 *
 * Rule #10 consumer-reach for the `compare.rockets` route.
 */
function toggleCompareMode() {
  compareMode.value = !compareMode.value;
}

function toggleCompareRocket(id: string) {
  if (compareSelectedIds.value.includes(id)) {
    compareSelectedIds.value = compareSelectedIds.value.filter((x) => x !== id);
    return;
  }
  if (compareSelectedIds.value.length >= MAX_COMPARE_ROCKETS) return;
  compareSelectedIds.value = [...compareSelectedIds.value, id];
  compareMode.value = true;
}

function clearCompareSelection() {
  compareSelectedIds.value = [];
}

function compareRockets() {
  if (compareSelectedIds.value.length === 0) {
    compareMode.value = true;
    return;
  }
  router.push({
    name: "compare.rockets",
    query: { rockets: compareSelectedIds.value.join(",") },
  });
}

/** Optional family pre-filter (unused today — kept as a hook for
 *  deep-link queries such as `?family=tactical`). */
const initialFamily = ref<"all" | RocketManifestEntry["display_family"]>("all");

onMounted(async () => {
  try {
    manifest.value = await fetchRocketManifest();
    // Load specs in parallel — small files, all local from /public.
    const results = await Promise.allSettled(
      manifest.value.map((m) => fetchRocketSpec(m.id, m.name)),
    );
    const next: Record<string, RocketSpec> = {};
    results.forEach((r, i) => {
      if (r.status === "fulfilled") next[manifest.value[i].id] = r.value;
    });
    specs.value = next;
  } catch (e) {
    loadError.value = (e as Error).message;
  } finally {
    loading.value = false;
  }
});
</script>

<template>
  <!--
    J-LIBRARY-PAGINATED-GRID (2026-06-08) — full-bleed under the
    navbar (MainLayout.isFullBleed includes 'rocket-library') so the
    paginated grid has the FULL `calc(100vh - 3rem)` window to host
    its 3-cards-per-page layout without leaking vertical scroll.
  -->
  <div class="flex h-[calc(100vh-3rem)] flex-col bg-graphite-deeper">
    <!-- Loading / error states sit above the catalogue grid -->
    <div
      v-if="loading"
      class="grid flex-1 place-items-center text-2xs text-text-muted"
    >
      {{ t("library.loadingManifest") }}
    </div>
    <div
      v-else-if="loadError"
      class="grid flex-1 place-items-center text-2xs text-danger"
    >
      {{ t("library.loadFailed") }} · {{ loadError }}
    </div>

    <template v-else>
      <!--
        J-LIBRARY-DIRECT-TO-GRID (2026-06-08) — single toolbar that
        exposes both primary library actions. Both buttons
        sit on the same row so the operator sees their two top-level
        actions without scrolling:
          • Compare Rockets  (secondary — text + arrow, opens the
                              side-by-side comparator view)
          • + New vehicle    (primary  — filled, jumps into the
                              wizard with a blank draft)
        Rule #88 disclosure proximity — both affordances live one
        click away from the catalogue grid below.
      -->
      <div
        class="mx-auto flex w-full max-w-screen-2xl flex-shrink-0 items-center justify-between gap-4 px-6 pb-2 pt-2.5 sm:px-12"
      >
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <h1 class="library-title text-text-primary">
              {{ t("library.title") }}
            </h1>
            <span class="library-metric-pill">
              {{ t("library.catalogCount", { count: manifest.length }) }}
            </span>
            <span class="library-page-pill hidden sm:inline-flex">
              {{ t("library.pageSize") }}
            </span>
          </div>
          <p
            class="library-subtitle mt-1 max-w-4xl truncate text-text-secondary"
          >
            {{ t("library.subtitle") }}
          </p>
        </div>

        <div class="flex shrink-0 items-center gap-3">
          <button
            type="button"
            data-testid="library-compare-link"
            class="library-command-button group inline-flex items-center gap-2 rounded-full border px-4 py-2 transition-colors"
            :class="
              compareMode
                ? 'border-accent/60 bg-accent/15 text-accent'
                : 'border-line/70 bg-graphite-surface/70 text-text-secondary hover:border-accent/60 hover:text-text-primary'
            "
            :aria-pressed="compareMode"
            @click="toggleCompareMode"
          >
            <GitCompareArrows :size="15" :stroke-width="1.9" />
            <span>{{
              compareMode
                ? t("library.compareSelecting")
                : t("library.compareRockets")
            }}</span>
          </button>
          <button
            type="button"
            data-testid="library-new-vehicle"
            class="library-primary-button group inline-flex items-center gap-2 rounded-full bg-text-primary px-4 py-2 text-graphite-deeper transition-shadow duration-300 ease-aerospace hover:shadow-[0_12px_48px_rgba(255,255,255,0.22)]"
            @click="newVehicle"
          >
            <Plus :size="16" :stroke-width="2.4" />
            <span>{{ t("libraryGrid.newVehicle") }}</span>
          </button>
        </div>
      </div>
      <div
        v-if="compareMode || compareSelectedIds.length > 0"
        data-testid="library-compare-tray"
        class="mx-auto flex w-full max-w-screen-2xl flex-shrink-0 flex-wrap items-center gap-3 px-6 pb-2 sm:px-12"
      >
        <div
          class="flex min-w-0 flex-1 items-center gap-2 rounded-lg border border-accent/25 bg-accent/[0.075] px-3 py-2 text-xs text-text-secondary"
        >
          <GitCompareArrows
            :size="15"
            :stroke-width="1.8"
            class="shrink-0 text-accent"
          />
          <span
            class="shrink-0 font-mono uppercase tracking-[0.16em] text-accent"
          >
            {{
              t("library.compareTrayCount", {
                count: compareSelectedIds.length,
                max: MAX_COMPARE_ROCKETS,
              })
            }}
          </span>
          <span
            v-if="compareSelectedIds.length === 0"
            class="truncate text-text-muted"
          >
            {{ t("library.compareTrayHint") }}
          </span>
          <span
            v-for="name in compareSelectedNames"
            v-else
            :key="name"
            class="min-w-0 max-w-[14rem] truncate rounded-full border border-white/[0.08] bg-graphite-deeper/70 px-2.5 py-1 text-text-primary"
          >
            {{ name }}
          </span>
        </div>
        <button
          v-if="compareSelectedIds.length > 0"
          type="button"
          data-testid="library-compare-clear"
          class="inline-flex items-center gap-1.5 rounded-full border border-line/70 bg-graphite-surface/60 px-3 py-2 text-[11px] font-semibold uppercase tracking-[0.14em] text-text-secondary transition hover:border-text-secondary/60 hover:text-text-primary"
          @click="clearCompareSelection"
        >
          <X :size="14" :stroke-width="2" />
          <span>{{ t("library.compareClear") }}</span>
        </button>
        <button
          type="button"
          data-testid="library-compare-open"
          class="inline-flex items-center gap-2 rounded-full bg-accent px-4 py-2 text-[11px] font-semibold uppercase tracking-[0.14em] text-graphite-deeper transition hover:shadow-[0_10px_30px_rgba(79,184,214,0.32)] disabled:cursor-not-allowed disabled:bg-line disabled:text-text-muted"
          :disabled="compareSelectedIds.length === 0"
          @click="compareRockets"
        >
          <span>{{ t("library.compareOpen") }}</span>
          <ArrowRight :size="14" :stroke-width="2" />
        </button>
      </div>
      <div
        v-if="actionPending"
        data-testid="library-catalog-action-pending"
        class="mx-auto w-full max-w-screen-2xl px-6 pb-2 text-2xs text-accent sm:px-12"
      >
        Contacting backend for {{ actionPending }}…
      </div>

      <!-- ═══════════════════════════════════════════════════════════
           CATALOGUE GRID (paginated, 3 per page — fills remaining
           viewport height via `flex-1 min-h-0`).
           ═══════════════════════════════════════════════════════ -->
      <LibraryGrid
        id="library-grid"
        class="min-h-0 flex-1"
        :manifest="manifest"
        :specs="specs"
        :initial-family="initialFamily"
        :compare-mode="compareMode"
        :compare-selected-ids="compareSelectedIds"
        :compare-max="MAX_COMPARE_ROCKETS"
        @simulate-catalog="(id: string) => startCatalogScenario(id)"
        @compare-toggle="toggleCompareRocket"
        @view-details="
          (id: string) =>
            router.push({ name: 'library.product', params: { rocketId: id } })
        "
        @new-vehicle="newVehicle"
      />
    </template>
  </div>
</template>

<style scoped>
.library-title {
  font-family: var(--font-display-sans);
  font-size: 2rem;
  font-weight: 760;
  font-feature-settings: var(--font-settings, "cv01", "ss03");
  font-variation-settings:
    "opsz" 44,
    "wght" 760;
  letter-spacing: 0;
  line-height: 0.96;
  text-transform: uppercase;
  text-shadow: 0 0 28px rgba(79, 184, 214, 0.08);
}

.library-subtitle {
  font-size: 0.84rem;
  font-weight: 510;
  letter-spacing: 0;
  line-height: 1.35;
}

.library-metric-pill,
.library-page-pill,
.library-command-button {
  min-height: 2.25rem;
  font-family:
    "JetBrains Mono", ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas,
    monospace;
  font-size: 0.69rem;
  font-weight: 700;
  letter-spacing: 0;
  line-height: 1;
  text-transform: uppercase;
}

.library-metric-pill,
.library-page-pill {
  display: inline-flex;
  align-items: center;
  border-radius: 999px;
  padding: 0 0.9rem;
}

.library-metric-pill {
  border: 1px solid rgba(79, 184, 214, 0.36);
  background: rgba(79, 184, 214, 0.08);
  color: rgb(79, 184, 214);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04);
}

.library-page-pill {
  border: 1px solid rgba(148, 163, 184, 0.16);
  background: rgba(28, 28, 31, 0.72);
  color: rgba(194, 201, 216, 0.92);
}

.library-primary-button {
  min-height: 2.35rem;
  font-family: var(--font-ui-sans);
  font-size: 0.92rem;
  font-weight: 720;
  font-variation-settings:
    "opsz" 16,
    "wght" 720;
  letter-spacing: 0;
  line-height: 1;
}

@media (min-width: 640px) {
  .library-title {
    font-size: 2.46rem;
  }
}
</style>
