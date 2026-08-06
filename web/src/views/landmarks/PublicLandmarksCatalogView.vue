<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { storeToRefs } from "pinia";
import {
  AlertTriangle,
  Archive,
  Database,
  Loader2,
  MapPinPlus,
  RefreshCw,
  ScanSearch,
  Search,
  X,
} from "lucide-vue-next";
import PublicLandmarksMap from "@/components/landmarks/PublicLandmarksMap.vue";
import LandmarkDetailsPanel from "@/components/landmarks/LandmarkDetailsPanel.vue";
import LandmarkEditorDrawer from "@/components/landmarks/LandmarkEditorDrawer.vue";
import { usePublicLandmarksStore } from "@/stores/usePublicLandmarksStore";
import type {
  LandmarkBbox,
  PublicLandmarkCreate,
} from "@/types/publicLandmark";
import { t, useLocale } from "@/i18n/useI18n";

const store = usePublicLandmarksStore();
const locale = useLocale();
const {
  items,
  total,
  meta,
  selected,
  selectedId,
  query,
  countryCode,
  domain,
  category,
  publicationState,
  includeArchived,
  bbox,
  loading,
  saving,
  scanning,
  scanResult,
  scanError,
  error,
  mutationError,
} = storeToRefs(store);

const editorOpen = ref(false);
const editing = ref(false);
const placementMode = ref(false);
const placedPoint = ref<{ lat: number; lon: number } | null>(null);
const archiveConfirmOpen = ref(false);
let searchTimer: ReturnType<typeof setTimeout> | null = null;
const verifiedSources = computed(
  () =>
    meta.value?.sources.filter(
      (source) => source.enabled && source.sourceTier <= 2,
    ).length ?? 0,
);
const groupedCategories = computed(() =>
  (meta.value?.domains ?? []).map((domainName) => ({
    domain: domainName,
    categories: (meta.value?.categories ?? []).filter(
      (categoryName) =>
        meta.value?.categoryDomains[categoryName] === domainName,
    ),
  })),
);
const scanAreaDegrees = computed(() =>
  bbox.value
    ? (bbox.value.maxLon - bbox.value.minLon) *
      (bbox.value.maxLat - bbox.value.minLat)
    : null,
);
const canScanCurrentArea = computed(
  () =>
    Boolean(countryCode.value && bbox.value) &&
    scanAreaDegrees.value !== null &&
    scanAreaDegrees.value > 0 &&
    scanAreaDegrees.value <= 1,
);

function scheduleSearch(delay = 280): void {
  if (searchTimer) clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    void store.search();
  }, delay);
}

function beginAdd(): void {
  selectedId.value = null;
  placedPoint.value = null;
  editorOpen.value = false;
  editing.value = false;
  placementMode.value = true;
}

function cancelPlacement(): void {
  placementMode.value = false;
  placedPoint.value = null;
}

function onPlace(point: { lat: number; lon: number }): void {
  placedPoint.value = point;
  placementMode.value = false;
  editing.value = false;
  editorOpen.value = true;
}

function beginEdit(): void {
  if (!selected.value) return;
  editing.value = true;
  placedPoint.value = null;
  mutationError.value = null;
  editorOpen.value = true;
}

function closeEditor(): void {
  editorOpen.value = false;
  editing.value = false;
  placedPoint.value = null;
  mutationError.value = null;
}

async function saveLandmark(body: PublicLandmarkCreate): Promise<void> {
  try {
    if (editing.value && selected.value) {
      await store.update(selected.value.id, {
        ...body,
        expectedVersion: selected.value.version,
      });
    } else {
      await store.create(body);
    }
    closeEditor();
  } catch {
    // The store exposes a user-visible mutationError and keeps the drawer open.
  }
}

async function archiveSelected(): Promise<void> {
  if (!selected.value) return;
  try {
    await store.archive(selected.value.id, selected.value.version);
    archiveConfirmOpen.value = false;
  } catch {
    // The confirmation stays open and surfaces mutationError.
  }
}

function onBbox(next: LandmarkBbox): void {
  store.setBbox(next);
  scheduleSearch(450);
}

function showAllRegions(): void {
  store.clearBbox();
  void store.search();
}

async function scanCurrentArea(): Promise<void> {
  if (!canScanCurrentArea.value) return;
  try {
    await store.scanCurrentArea();
  } catch {
    // scanError is rendered beside the map control; the catalogue stays usable.
  }
}

watch(domain, (nextDomain) => {
  if (
    category.value &&
    nextDomain &&
    meta.value?.categoryDomains[category.value] !== nextDomain
  )
    category.value = "";
});
watch(
  [query, countryCode, domain, category, publicationState, includeArchived],
  () => scheduleSearch(),
);

onMounted(async () => {
  await Promise.allSettled([store.loadMeta(), store.search()]);
});
onBeforeUnmount(() => {
  if (searchTimer) clearTimeout(searchTimer);
});
</script>

<template>
  <div
    class="flex h-[calc(100dvh-3rem)] min-h-[620px] flex-col overflow-hidden bg-graphite"
    data-testid="public-landmarks-catalog"
  >
    <header
      class="relative z-20 flex h-14 shrink-0 items-center gap-4 border-b border-line bg-graphite-panel px-4 lg:px-5"
    >
      <div class="min-w-0">
        <div class="flex items-baseline gap-2">
          <h1
            class="truncate font-display text-sm font-semibold text-text-primary"
          >
            {{ t("landmarks.title") }}
          </h1>
          <span
            class="font-mono text-[10px] tabular-nums text-accent"
            data-testid="landmark-result-count"
            >{{ total }}</span
          >
        </div>
        <p class="hidden text-[10px] text-text-muted sm:block">
          {{ t("landmarks.subtitle") }}
        </p>
      </div>
      <div
        class="ms-auto hidden items-center gap-2 border-s border-line ps-4 md:flex"
      >
        <Database :size="12" class="text-success" />
        <span class="text-[10px] text-text-muted">{{
          t("landmarks.sourceHealth", { count: verifiedSources })
        }}</span>
      </div>
      <button
        class="ms-auto inline-flex items-center gap-1.5 rounded border border-accent/40 bg-accent/10 px-3 py-2 text-xs font-medium text-accent transition hover:bg-accent/20 focus:outline-none focus:ring-1 focus:ring-accent md:ms-0"
        data-testid="add-landmark"
        @click="beginAdd"
      >
        <MapPinPlus :size="14" />{{ t("landmarks.addLandmark") }}
      </button>
    </header>

    <div
      class="flex min-h-0 flex-1 flex-col-reverse lg:grid lg:grid-cols-[410px_minmax(0,1fr)]"
    >
      <aside
        class="flex h-[58%] min-h-0 flex-col border-t border-line bg-graphite-panel lg:h-auto lg:border-e lg:border-t-0"
        aria-label="Landmark evidence ledger"
      >
        <LandmarkDetailsPanel
          v-if="selected"
          :landmark="selected"
          :sources="meta?.sources ?? []"
          @back="store.select(null)"
          @edit="beginEdit"
          @archive="archiveConfirmOpen = true"
        />
        <template v-else>
          <div class="space-y-3 border-b border-line p-3">
            <label class="relative block">
              <Search
                :size="13"
                class="absolute start-3 top-1/2 -translate-y-1/2 text-text-muted"
              />
              <input
                v-model="query"
                class="form-input w-full rounded border-line-strong bg-graphite-tint py-2 pe-8 ps-9 text-xs text-text-primary placeholder:text-text-muted focus:border-accent focus:ring-1 focus:ring-accent"
                :placeholder="t('landmarks.searchPlaceholder')"
                data-testid="landmark-search"
              />
              <button
                v-if="query"
                class="absolute end-2 top-1/2 -translate-y-1/2 p-1 text-text-muted hover:text-text-primary"
                @click="query = ''"
              >
                <X :size="11" />
              </button>
            </label>
            <div class="grid grid-cols-2 gap-2 xl:grid-cols-4">
              <select
                v-model="countryCode"
                class="filter-select"
                data-testid="landmark-country-filter"
              >
                <option value="">
                  {{ t("landmarks.allCountries") }}
                </option>
                <option
                  v-for="(country, code) in meta?.countries"
                  :key="code"
                  :value="code"
                >
                  {{ locale === "ar" ? country.nameAr : country.nameEn }}
                </option>
              </select>
              <select
                v-model="domain"
                class="filter-select"
                data-testid="landmark-domain-filter"
              >
                <option value="">
                  {{ t("landmarks.allDomains") }}
                </option>
                <option
                  v-for="domainName in meta?.domains"
                  :key="domainName"
                  :value="domainName"
                >
                  {{ t(`landmarks.domains.${domainName}`) }}
                </option>
              </select>
              <select
                v-model="category"
                class="filter-select"
                data-testid="landmark-category-filter"
              >
                <option value="">
                  {{ t("landmarks.allCategories") }}
                </option>
                <optgroup
                  v-for="group in groupedCategories"
                  :key="group.domain"
                  :label="t(`landmarks.domains.${group.domain}`)"
                >
                  <option
                    v-for="item in group.categories"
                    :key="item"
                    :value="item"
                  >
                    {{ t(`landmarks.categories.${item}`) }}
                  </option>
                </optgroup>
              </select>
              <select v-model="publicationState" class="filter-select">
                <option value="">
                  {{ t("landmarks.allStates") }}
                </option>
                <option
                  v-for="state in meta?.publicationStates"
                  :key="state"
                  :value="state"
                >
                  {{ t(`landmarks.states.${state}`) }}
                </option>
              </select>
            </div>
            <div class="flex items-center justify-between text-[10px]">
              <label class="flex items-center gap-2 text-text-muted"
                ><input
                  v-model="includeArchived"
                  type="checkbox"
                  class="form-checkbox h-3.5 w-3.5 rounded border-line-strong bg-graphite-tint text-accent focus:ring-accent"
                />{{ t("landmarks.includeArchived") }}</label
              >
              <button
                v-if="bbox"
                class="text-accent hover:text-accent-glow"
                data-testid="landmark-clear-bbox"
                @click="showAllRegions"
              >
                {{ t("landmarks.showAllRegions") }}
              </button>
              <span v-else class="text-text-muted">{{
                t("landmarks.allRegions")
              }}</span>
            </div>
          </div>

          <div
            class="min-h-0 flex-1 overflow-y-auto"
            data-testid="landmark-ledger"
          >
            <div
              v-if="loading"
              class="space-y-px p-3"
              data-testid="landmark-loading"
            >
              <div
                v-for="n in 6"
                :key="n"
                class="h-16 animate-pulse border-b border-line bg-white/[0.018]"
              />
            </div>
            <div
              v-else-if="error"
              class="grid h-full place-items-center p-8 text-center"
              data-testid="landmark-error"
            >
              <div>
                <AlertTriangle :size="22" class="mx-auto mb-3 text-danger" />
                <p class="text-xs text-text-secondary">
                  {{ error }}
                </p>
                <button
                  class="mt-4 inline-flex items-center gap-1 text-xs text-accent"
                  @click="store.search"
                >
                  <RefreshCw :size="12" />{{ t("common.retry") }}
                </button>
              </div>
            </div>
            <div
              v-else-if="items.length === 0"
              class="grid h-full place-items-center p-8 text-center"
              data-testid="landmark-empty"
            >
              <div>
                <Database :size="24" class="mx-auto mb-3 text-text-muted" />
                <p class="text-sm text-text-secondary">
                  {{ t("landmarks.empty") }}
                </p>
                <p class="mt-1 text-[10px] leading-relaxed text-text-muted">
                  {{ t("landmarks.emptyHint") }}
                </p>
              </div>
            </div>
            <button
              v-for="item in items"
              v-else
              :key="item.id"
              class="group block w-full border-b border-line px-4 py-3 text-start transition hover:bg-white/[0.025] focus:bg-accent/[0.06] focus:outline-none"
              :data-testid="`landmark-row-${item.id}`"
              @click="store.select(item.id)"
            >
              <div class="flex items-start justify-between gap-3">
                <div class="min-w-0">
                  <p
                    class="truncate text-xs font-medium text-text-primary"
                    dir="auto"
                  >
                    {{ item.nameAr }}
                  </p>
                  <p
                    class="mt-0.5 truncate text-[10px] text-text-muted"
                    dir="auto"
                  >
                    {{
                      item.nameEn || t(`landmarks.categories.${item.category}`)
                    }}
                  </p>
                </div>
                <span
                  class="mt-0.5 h-1.5 w-1.5 shrink-0 rounded-full"
                  :class="
                    [
                      'official_source',
                      'human_reviewed',
                      'cross_source_matched',
                    ].includes(item.verificationState)
                      ? 'bg-success'
                      : item.verificationState === 'conflict'
                        ? 'bg-danger'
                        : 'bg-warning'
                  "
                />
              </div>
              <div
                class="mt-2 flex items-center gap-2 font-mono text-[9px] text-text-muted"
              >
                <span
                  class="rounded-sm border px-1 py-0.5 font-sans text-[8px] font-semibold"
                  :class="
                    item.domain === 'security_public'
                      ? 'border-amber-400/35 bg-amber-400/10 text-amber-300'
                      : item.domain === 'infrastructure'
                        ? 'border-violet-400/35 bg-violet-400/10 text-violet-300'
                        : 'border-accent/35 bg-accent/10 text-accent'
                  "
                  :data-testid="`landmark-domain-badge-${item.id}`"
                  >{{ t(`landmarks.domains.${item.domain}`) }}</span
                ><span>{{ item.countryCode }}</span
                ><span>·</span
                ><span class="truncate">{{ item.locality || "—" }}</span
                ><span class="ms-auto"
                  >±{{ Math.round(item.locationAccuracyM) }}m</span
                ><span>v{{ item.version }}</span>
              </div>
            </button>
          </div>
        </template>
      </aside>

      <div class="relative h-[42%] min-h-[260px] lg:h-auto">
        <PublicLandmarksMap
          :items="items"
          :selected-id="selectedId"
          :placement-mode="placementMode"
          @select="store.select"
          @bbox="onBbox"
          @place="onPlace"
        />
        <div
          class="absolute bottom-4 start-4 z-20 max-w-[min(24rem,calc(100%-2rem))]"
        >
          <div
            class="flex flex-wrap items-center gap-2"
            data-testid="landmark-map-controls"
          >
            <button
              class="inline-flex items-center gap-1.5 rounded border border-accent/40 bg-graphite/90 px-3 py-2 text-xs font-medium text-accent shadow-panel backdrop-blur transition hover:bg-graphite-panel disabled:cursor-not-allowed disabled:border-line disabled:text-text-muted disabled:opacity-80"
              :disabled="!canScanCurrentArea || scanning"
              data-testid="scan-public-landmarks-area"
              @click="scanCurrentArea"
            >
              <Loader2 v-if="scanning" :size="13" class="animate-spin" />
              <ScanSearch v-else :size="13" />
              {{
                scanning ? t("landmarks.scanningArea") : t("landmarks.scanArea")
              }}
            </button>
          </div>
          <p
            v-if="scanError"
            class="mt-1 rounded bg-graphite/90 px-2 py-1 text-[10px] text-danger"
            data-testid="landmark-scan-error"
          >
            {{ scanError }}
          </p>
          <p
            v-else-if="scanResult"
            class="mt-1 rounded bg-graphite/90 px-2 py-1 text-[10px] text-success"
            data-testid="landmark-scan-result"
          >
            {{
              t("landmarks.scanComplete", {
                created: scanResult.created,
                updated: scanResult.updated,
                skipped: scanResult.skipped,
              })
            }}
          </p>
          <p
            v-else-if="!canScanCurrentArea"
            class="mt-1 rounded bg-graphite/90 px-2 py-1 text-[10px] text-text-muted"
          >
            {{
              !countryCode
                ? t("landmarks.scanChooseCountry")
                : t("landmarks.scanZoomHint")
            }}
          </p>
        </div>
        <button
          v-if="placementMode"
          class="absolute end-4 top-4 z-20 rounded border border-line-strong bg-graphite/90 px-3 py-2 text-xs text-text-secondary shadow-panel hover:text-text-primary"
          data-testid="cancel-map-placement"
          @click="cancelPlacement"
        >
          {{ t("common.cancel") }}
        </button>
      </div>
    </div>

    <LandmarkEditorDrawer
      :open="editorOpen"
      :meta="meta"
      :landmark="editing ? selected : null"
      :initial-point="placedPoint"
      :saving="saving"
      :server-error="mutationError"
      @close="closeEditor"
      @save="saveLandmark"
    />

    <div
      v-if="archiveConfirmOpen && selected"
      class="fixed inset-0 z-[80] grid place-items-center bg-black/70 p-4"
      data-testid="archive-confirmation"
      @click.self="archiveConfirmOpen = false"
    >
      <section
        class="w-full max-w-sm border border-danger/30 bg-graphite-elevated p-5 shadow-elevated"
        role="alertdialog"
        aria-modal="true"
      >
        <Archive :size="20" class="mb-3 text-danger" />
        <h2 class="text-base font-semibold">
          {{ t("landmarks.archiveTitle") }}
        </h2>
        <p class="mt-2 text-xs leading-relaxed text-text-secondary">
          {{ t("landmarks.archiveBody", { name: selected.nameAr }) }}
        </p>
        <p v-if="mutationError" class="mt-3 text-xs text-danger">
          {{
            mutationError === "version-conflict"
              ? t("landmarks.versionConflict")
              : mutationError
          }}
        </p>
        <div class="mt-5 flex justify-end gap-2">
          <button
            class="rounded border border-line px-3 py-2 text-xs"
            @click="archiveConfirmOpen = false"
          >
            {{ t("common.cancel") }}</button
          ><button
            class="inline-flex items-center gap-1 rounded bg-danger px-3 py-2 text-xs font-semibold text-white disabled:opacity-40"
            :disabled="saving"
            data-testid="archive-confirm"
            @click="archiveSelected"
          >
            <Loader2 v-if="saving" :size="12" class="animate-spin" />{{
              t("landmarks.archive")
            }}
          </button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.filter-select {
  @apply form-select w-full rounded border-line-strong bg-graphite-tint py-1.5 pe-7 ps-2 text-[10px] text-text-secondary focus:border-accent focus:ring-1 focus:ring-accent;
}
</style>
