<script setup lang="ts">
/**
 * LibraryGrid — paginated rocket catalogue (3 per page).
 *
 * Founding context — J-LIBRARY-PAGINATED-GRID (2026-06-08)
 * ────────────────────────────────────────────────────────
 * The operator first asked for the rocket cards to be MUCH smaller,
 * with exactly 6 rockets per page, then tightened the visual brief to
 * 3 rockets per page for maximum clarity. The card row is height-capped
 * on desktop so the cards read large without stretching into a full
 * viewport takeover. The next set is reached via floating arrow buttons
 * on the right + left — no vertical scrolling.
 * («نسف الشيء قم بتصغير بطاقة الصواريخ واجعل في كل صفحة 6 صواريخ
 *  والانتقال الى الست الاخرى ليس بالتمرير للاسفل بل بازرار على
 *  اليمين واليسار لا اريد التمرير للاسفل»).
 *
 * Layout
 *   • Filters row (top) — family chips + search + counter.
 *   • Medium 3 × 1 grid (3 cols × 1 row = 3 cards) on ≥ md; falls
 *     to 1 × 3 on small.
 *   • Floating prev / next arrow buttons on the physical left + right
 *     edges (Rule #88 disclosure proximity — affordance one click
 *     from the catalogue).
 *   • Dot indicator + "page X of Y" counter at the bottom; clicking
 *     a dot jumps directly to that page.
 *
 * Pagination semantics
 *   • `itemsPerPage` is constant (3) by design — clarity wins, with
 *     a desktop height cap to keep the larger cards controlled.
 *   • When the filters change (family, search), the page resets to 0
 *     so the operator never lands on an empty page after narrowing
 *     the result set (Rule #56 label semantic conditional — the
 *     "page X of Y" counter never lies).
 *
 * Card design (compact)
 *   • Showcase reduced from `aspect-[4/5]` (tall portrait) to
 *     `aspect-[5/4]` (gentle landscape) so each card eats less
 *     vertical real estate and 2 rows comfortably fit in
 *     `100vh - navbar - toolbar - filters - pagination`.
 *   • Spec rail collapsed to ONE row (name + hero metric).
 *   • Open / spec-sheet buttons kept but slimmer.
 */
import { computed, ref, watch, type CSSProperties } from "vue";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  FileText,
  Play,
  RotateCw,
} from "lucide-vue-next";
import RocketSnapshot from "@/components/library/RocketSnapshot.vue";
import type { RocketManifestEntry } from "@/api/rockets";
import type { RocketSpec } from "@/types/rocket";
import { t } from "@/i18n/useI18n";

/** Localised label for a family filter chip; falls back to the raw value. */
function filterLabel(f: string): string {
  const key = `libraryGrid.filter${f.charAt(0).toUpperCase()}${f.slice(1)}`;
  const tr = t(key);
  return tr === key ? f : tr;
}

function heroSpec(spec: RocketSpec | undefined): {
  value: string;
  unit: string;
  label: string;
} {
  if (!spec) return { value: "—", unit: "", label: "spec" };
  const env = spec._v2?.envelope;
  if (env?.speed_max_mach != null) {
    return {
      value: env.speed_max_mach.toFixed(1),
      unit: "M",
      label: "top speed",
    };
  }
  if (env?.range_max_km != null) {
    return {
      value: String(Math.round(env.range_max_km)),
      unit: "km",
      label: "max range",
    };
  }
  return {
    value: spec.ref_length_m.toFixed(2),
    unit: "m",
    label: "length",
  };
}

type TelemetryKey = "mass" | "range" | "speed" | "status";

interface TelemetryItem {
  key: TelemetryKey;
  label: string;
  value: string;
  tone: "neutral" | "accent" | "success" | "warning";
}

const FAMILY_THEME: Record<
  RocketManifestEntry["display_family"],
  { rgb: string; start: string; end: string; code: string; label: string }
> = {
  tactical: {
    rgb: "79 184 214",
    start: "#0b1519",
    end: "#050708",
    code: "TAC",
    label: "Tactical",
  },
  sounding: {
    rgb: "232 184 87",
    start: "#171307",
    end: "#060606",
    code: "SND",
    label: "Sounding",
  },
  glide: {
    rgb: "107 210 179",
    start: "#061612",
    end: "#050708",
    code: "GLD",
    label: "Glide",
  },
};

const STATUS_THEME: Record<
  RocketManifestEntry["status"],
  { rgb: string; alpha: string; borderAlpha: string; railAlpha: string }
> = {
  "flight-cert": {
    rgb: "190 242 100",
    alpha: "0.26",
    borderAlpha: "0.7",
    railAlpha: "0.14",
  },
  verified: {
    rgb: "79 184 214",
    alpha: "0.24",
    borderAlpha: "0.68",
    railAlpha: "0.13",
  },
  draft: {
    rgb: "234 179 8",
    alpha: "0.22",
    borderAlpha: "0.62",
    railAlpha: "0.12",
  },
};

function cardStyle(r: RocketManifestEntry): CSSProperties {
  const family = FAMILY_THEME[r.display_family] ?? FAMILY_THEME.tactical;
  const status = STATUS_THEME[r.status] ?? STATUS_THEME.draft;
  return {
    "--library-family-rgb": family.rgb,
    "--library-status-rgb": status.rgb,
    "--library-status-alpha": status.alpha,
    "--library-status-border-alpha": status.borderAlpha,
    "--library-status-rail-alpha": status.railAlpha,
    "--library-surface-start": family.start,
    "--library-surface-end": family.end,
    "--tilt-x": "0deg",
    "--tilt-y": "0deg",
  } as CSSProperties;
}

function familyTheme(r: RocketManifestEntry) {
  return FAMILY_THEME[r.display_family] ?? FAMILY_THEME.tactical;
}

function formatMassKg(spec: RocketSpec | undefined): string {
  if (!spec) return "—";
  const mass_kg = spec.mass_dry_kg + spec.propellant_mass_kg;
  if (!Number.isFinite(mass_kg) || mass_kg <= 0) return "—";
  const rounded_kg =
    mass_kg >= 100 ? Math.round(mass_kg) : Number(mass_kg.toFixed(1));
  return `${rounded_kg} kg`;
}

function formatRangeKm(spec: RocketSpec | undefined): string {
  const range_km =
    spec?._v2?.envelope?.range_max_km ?? spec?._v2?.envelope?.range_typical_km;
  if (range_km == null || !Number.isFinite(range_km) || range_km <= 0)
    return "—";
  const rounded_km =
    range_km >= 10 ? Math.round(range_km) : Number(range_km.toFixed(1));
  return `${rounded_km} km`;
}

function formatSpeedMach(spec: RocketSpec | undefined): string {
  const mach = spec?._v2?.envelope?.speed_max_mach;
  if (mach == null || !Number.isFinite(mach) || mach <= 0) return "—";
  return `M${mach.toFixed(1)}`;
}

function statusShort(s: RocketManifestEntry["status"]): string {
  switch (s) {
    case "flight-cert":
      return "cert";
    case "verified":
      return "verified";
    default:
      return "draft";
  }
}

function telemetryItems(
  r: RocketManifestEntry,
  spec: RocketSpec | undefined,
): TelemetryItem[] {
  const status = statusShort(r.status);
  return [
    { key: "mass", label: "mass", value: formatMassKg(spec), tone: "neutral" },
    {
      key: "range",
      label: "range",
      value: formatRangeKm(spec),
      tone: "accent",
    },
    {
      key: "speed",
      label: "speed",
      value: formatSpeedMach(spec),
      tone: "accent",
    },
    {
      key: "status",
      label: "status",
      value: status,
      tone:
        r.status === "flight-cert"
          ? "success"
          : r.status === "verified"
            ? "accent"
            : "warning",
    },
  ];
}

const props = withDefaults(defineProps<{
  manifest: RocketManifestEntry[];
  specs: Record<string, RocketSpec>;
  /** Optional family filter from the carousel above. */
  initialFamily?: "all" | RocketManifestEntry["display_family"];
  /** Library-page compare selection mode, owned by the view. */
  compareMode?: boolean;
  compareSelectedIds?: string[];
  compareMax?: number;
}>(), {
  initialFamily: "all",
  compareMode: false,
  compareSelectedIds: () => [],
  compareMax: 4,
});

const emit = defineEmits<{
  simulateCatalog: [id: string];
  viewDetails: [id: string];
  newVehicle: [];
  compareToggle: [id: string];
}>();

// F-4 closure: filter by `display_family` (legacy bucket) because the
// library grid groups rockets visually by `tactical`/`glide`. The
// canonical `family` (e.g. `anti_tank_atgm`) is too fine-grained for
// a 3-bucket UI filter — use it elsewhere (wizard, controller picker).
const familyFilter = ref<"all" | RocketManifestEntry["display_family"]>(
  props.initialFamily ?? "all",
);
const search = ref("");

const filtered = computed(() =>
  props.manifest.filter((r) => {
    if (familyFilter.value !== "all" && r.display_family !== familyFilter.value)
      return false;
    if (
      search.value &&
      !r.name.toLowerCase().includes(search.value.toLowerCase())
    )
      return false;
    return true;
  }),
);

// ─── Pagination state ─────────────────────────────────────────────────
// `itemsPerPage` is a fixed contract (the operator explicitly asked
// for 3, not 4); desktop CSS caps the row height to keep the cards
// large but controlled.
// `page` is 0-indexed; `pageCount` is at least 1 even if `filtered` is
// empty so the "page 1 of 1 · 0 results" footer stays readable
// instead of rendering "page 1 of 0".
const ITEMS_PER_PAGE = 3;
const page = ref(0);
const pageCount = computed(() =>
  Math.max(1, Math.ceil(filtered.value.length / ITEMS_PER_PAGE)),
);
const pagedRockets = computed(() =>
  filtered.value.slice(
    page.value * ITEMS_PER_PAGE,
    (page.value + 1) * ITEMS_PER_PAGE,
  ),
);
const canPrev = computed(() => page.value > 0);
const canNext = computed(() => page.value < pageCount.value - 1);
const compareSelectedSet = computed(
  () => new Set(props.compareSelectedIds ?? []),
);
const compareSelectionFull = computed(
  () => (props.compareSelectedIds?.length ?? 0) >= props.compareMax,
);

// Reset to page 0 whenever the filtered set changes — without this the
// operator could narrow the search to 5 results while sitting on page
// 3 and end up staring at an empty grid (Rule #56 label semantic
// conditional — the counter would say "page 3 of 1" otherwise).
watch(filtered, () => {
  if (page.value !== 0) page.value = 0;
});

function nextPage(): void {
  if (canNext.value) page.value += 1;
}
function prevPage(): void {
  if (canPrev.value) page.value -= 1;
}
function goToPage(i: number): void {
  if (i < 0 || i >= pageCount.value) return;
  page.value = i;
}

function isCompareSelected(id: string): boolean {
  return compareSelectedSet.value.has(id);
}

function compareToggleDisabled(id: string): boolean {
  return compareSelectionFull.value && !isCompareSelected(id);
}

function statusTone(s: RocketManifestEntry["status"]) {
  switch (s) {
    case "flight-cert":
      return { color: "text-success", dot: "bg-success", label: "FLIGHT-CERT" };
    case "verified":
      return { color: "text-accent", dot: "bg-accent", label: "VERIFIED" };
    default:
      return { color: "text-warning", dot: "bg-warning", label: "DRAFT" };
  }
}
</script>

<template>
  <!--
    Height is governed by the parent (`RocketLibraryView` passes
    `flex-1 min-h-0` so this section eats whatever vertical room is
    left under the toolbar). `h-full` here propagates that
    constraint into the inner column-flex so the grid + pagination
    footer split the available height predictably.
  -->
  <section
    class="library-grid-shell relative flex h-full flex-col overflow-hidden px-6 pb-4 pt-3 sm:px-12"
  >
    <!-- Blueprint grid backdrop -->
    <div
      class="pointer-events-none absolute inset-0 opacity-[0.04]"
      style="
        background-image:
          linear-gradient(to right, #4fb8d6 1px, transparent 1px),
          linear-gradient(to bottom, #4fb8d6 1px, transparent 1px);
        background-size: 56px 56px;
      "
    />
    <div
      class="pointer-events-none absolute inset-0"
      style="
        background: radial-gradient(
          ellipse 70% 35% at 50% 0%,
          rgba(79, 184, 214, 0.06),
          transparent 60%
        );
      "
    />

    <div
      class="relative mx-auto flex h-full w-full max-w-screen-2xl flex-col gap-4"
    >
      <!-- Filters -->
      <section
        class="library-filter-bar flex flex-wrap items-center gap-5 rounded-lg px-4 py-2.5 text-xs backdrop-blur-sm"
      >
        <div class="flex items-center gap-3">
          <span
            class="library-filter-label"
          >{{ t("libraryGrid.familyLabel") }}</span>
          <div
            class="flex overflow-hidden rounded-md border border-line/70 bg-graphite-deeper/80"
          >
            <button
              v-for="f in ['all', 'tactical', 'sounding', 'glide'] as const"
              :key="f"
              class="filter-chip"
              :class="[
                `filter-chip--${f}`,
                familyFilter === f ? 'is-active' : '',
              ]"
              @click="familyFilter = f"
            >
              {{ filterLabel(f) }}
            </button>
          </div>
        </div>
        <div class="flex flex-1 items-center gap-3">
          <span
            class="library-filter-label"
          >{{ t("libraryGrid.searchLabel") }}</span>
          <input
            v-model="search"
            type="text"
            :placeholder="t('libraryGrid.searchPlaceholder')"
            class="library-search-input form-input w-full max-w-sm rounded-md border border-line/70 bg-graphite-deeper/[0.85] px-3.5 py-2 text-text-primary placeholder:text-text-secondary/70 focus:border-accent focus:outline-none focus:ring-0"
          >
        </div>
        <div
          class="library-showing-counter ml-auto rounded-md border border-line/60 bg-graphite-deeper/80 px-3.5 py-2 text-text-secondary"
        >
          <span>{{ t("libraryGrid.showing") }} </span>
          <span class="font-semibold text-text-primary">{{
            filtered.length
          }}</span>
          <span class="text-text-secondary/[0.85]">
            of {{ manifest.length }}</span>
        </div>
      </section>

      <!--
        Medium VERTICAL card grid — 3 × 1 on ≥ md (3 cards fully
        visible in 100vh), 1 × 3 on small. Each card
        stacks the showcase on TOP and the info / action rail on the
        BOTTOM so the layout is resilient on every viewport width:
        the legacy horizontal "image on the LEFT" design clipped the
        info column (and its buttons!) on narrow viewports because
        the `aspect-square` showcase claimed more width than the card
        had to give — a bug the operator reported as "the buttons on
        every card disappeared completely" (2026-06-08).
      -->
      <div class="relative min-h-0 flex-1">
        <!--
          Grid breakpoint cascade:
            • <  md (768 px) → 1 col × 3 rows (mobile / Cursor pane)
            • ≥ md (768 px) → 3 cols × 1 row (the 3-per-page contract)
          Switched the threshold from `lg` (1024 px) → `md` (768 px)
          after the "buttons disappeared" regression. The later
          The 3-per-page pass keeps one row on desktop; CSS caps the
          row height so the cards stay medium-sized instead of becoming
          oversized; later operator feedback asked for a larger row,
          so the cap intentionally sits closer to the available viewport.
        -->
        <ul
          class="library-card-grid grid w-full grid-cols-1 grid-rows-3 gap-3 md:grid-cols-3 md:grid-rows-1 md:gap-4"
          role="list"
          data-testid="library-grid-cards"
        >
          <li
            v-for="(r, idx) in pagedRockets"
            :key="r.id"
            class="card-premium group relative isolate flex min-h-0 flex-col overflow-hidden rounded-lg transition-transform duration-500 ease-aerospace"
            :style="cardStyle(r)"
            :data-family="r.display_family"
            :data-status="r.status"
            :data-testid="`library-grid-card-${r.id}`"
          >
            <!-- Gradient border (pseudo via padding ring) -->
            <span
              class="card-ring pointer-events-none absolute inset-0 z-30 rounded-lg"
            />
            <span
              class="family-band pointer-events-none absolute inset-x-0 top-0 z-20 h-1"
              aria-hidden="true"
            />

            <!--
              Showcase fills ALL remaining card height (`flex-1`
              against the bottom strip's `shrink-0`). The operator
              follow-up «البطاقة كبيرة اسم الصاروخ في المنتصف اريد
              اسمه اسفل البطاقة والصاروخ يملئ البطاقة» (2026-06-08)
              rejected the 60 / 40 split that left the rocket name
              floating in the middle of an oversized info column.
              Now the rocket dominates the card and the name sits in
              a slim bottom rail next to the Open button.
            -->
            <div
              class="card-showcase relative w-full min-h-0 flex-1 overflow-hidden"
            >
              <!--
                Live 3D presentation per card (J-LIBRARY-LIVE-3D,
                2026-06-08). The operator rejected the horizontal-
                stretched static-PNG path («الصواريخ ممتدة افقيا
                على البطاقة وجامدة، اريد عروض 3d احترافي لكل صاروخ»):
                a flat sticker pointing right was visually rigid and
                broke the rocket-as-tall-silhouette mental model.
                `live` keeps a per-card WebGL context alive with a
                slow auto-rotation around the rocket body and pauses
                the rAF loop via IntersectionObserver when the card
                scrolls off-screen. `fillFactor=0.86` shows the full
                vehicle more reliably, while `interactive` lets the
                operator drag the preview when close inspection is
                needed.
                Render resolution 480 × 360 with `setPixelRatio` up
                to 2× gives a 960 × 720 backing store on retina
                displays (sharp; the original 320 × 240 was sampled
                up to ~620 × 460 device pixels and looked blurry —
                the operator caught it as «جودة الصواريخ ضعيفة جدا
                في البطايق»). 3 contexts × 960 × 720 × 60 fps ≈
                2 Mpx/frame total — comfortable for any modern GPU
                and the IntersectionObserver pauses off-page cards.
              -->
              <RocketSnapshot
                v-if="specs[r.id]"
                :spec="specs[r.id]"
                :width="480"
                :height="360"
                :fill-factor="0.86"
                live
                interactive
              />
              <div
                v-else
                class="grid h-full place-items-center text-[9px] text-text-muted"
              >
                missing yaml
              </div>

              <!-- Stage badge top-right -->
              <span
                class="absolute right-2.5 top-2.5 z-10 rounded-full border border-white/[0.12] bg-graphite-deeper/90 px-2.5 py-1 font-mono text-[10px] font-semibold uppercase tracking-[0.18em] text-text-secondary backdrop-blur-md"
              >
                {{ r.stages === 1 ? "1×" : `${r.stages}×` }}
              </span>

              <!-- Status pill top-left -->
              <span
                class="status-pill absolute left-2.5 top-2.5 z-10 inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[10px] font-semibold uppercase tracking-[0.2em] backdrop-blur-md"
                :class="statusTone(r.status).color"
              >
                <span
                  :class="[
                    'h-1.5 w-1.5 rounded-full',
                    statusTone(r.status).dot,
                  ]"
                />
                {{ statusTone(r.status).label }}
              </span>

              <button
                v-if="compareMode"
                type="button"
                class="compare-toggle absolute right-2.5 top-11 z-10 inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[10px] font-semibold uppercase tracking-[0.14em] backdrop-blur-md transition"
                :class="
                  isCompareSelected(r.id)
                    ? 'is-selected'
                    : compareToggleDisabled(r.id)
                      ? 'is-disabled'
                      : ''
                "
                :disabled="compareToggleDisabled(r.id)"
                :aria-pressed="isCompareSelected(r.id)"
                :aria-label="
                  isCompareSelected(r.id)
                    ? `${t('libraryGrid.compareSelected')} ${r.name}`
                    : `${t('libraryGrid.compareSelect')} ${r.name}`
                "
                :data-testid="`library-grid-compare-toggle-${r.id}`"
                @click="emit('compareToggle', r.id)"
              >
                <Check
                  v-if="isCompareSelected(r.id)"
                  :size="12"
                  :stroke-width="2.2"
                />
                <span>{{
                  isCompareSelected(r.id)
                    ? t("libraryGrid.compareSelected")
                    : t("libraryGrid.compareSelect")
                }}</span>
              </button>

              <span
                class="rotate-hint pointer-events-none absolute bottom-2 left-2.5 z-10 inline-flex items-center gap-1.5 rounded-full border border-white/[0.1] bg-graphite-deeper/70 px-2.5 py-1 font-mono text-[9px] font-semibold uppercase tracking-[0.16em] text-text-secondary backdrop-blur-md"
              >
                <RotateCw
                  :size="12"
                  :stroke-width="1.8"
                />
                {{ t("libraryGrid.rotateHint") }}
              </span>

              <!-- Watermark index — readable but discrete -->
              <span
                class="pointer-events-none absolute bottom-1 right-2 z-10 select-none font-display font-light tracking-tighter text-text-primary/[0.08]"
                style="
                  font-size: 3.25rem;
                  line-height: 0.8;
                  letter-spacing: -0.05em;
                "
              >
                {{ String(page * ITEMS_PER_PAGE + idx + 1).padStart(2, "0") }}
              </span>
            </div>

            <!--
              Slim bottom rail — name + meta on top, backend-backed
              actions below. J-CAT-FORK-COMMIT (2026-07-03) removed the
              direct "Fork" card action: it forked the VehicleRecord
              WITHOUT re-seeding the mission/GNC drafts from the catalog
              (Rule #89 hazard). The single catalog entry is now
              "Simulate" (locked reference) → fork from the wizard
              header, which re-seeds all three drafts by contract.
              `shrink-0` keeps the rail at its natural height so the
              showcase above eats every available pixel; `border-t`
              + a slightly darker tint separates it visually from the
              rocket panel without claiming a chunk of card height
              for whitespace.
            -->
            <div
              class="card-rail relative z-10 flex shrink-0 flex-col gap-2.5 border-t px-4 py-3 backdrop-blur-sm"
            >
              <div class="min-w-0">
                <h3
                  class="truncate font-display font-medium leading-tight text-text-primary"
                  style="font-size: 1.12rem; letter-spacing: 0"
                >
                  {{ r.name }}
                </h3>
                <div
                  class="mt-1 flex min-w-0 items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.16em]"
                >
                  <span class="family-chip inline-flex shrink-0 items-center gap-1.5">
                    <span class="family-dot h-1.5 w-1.5 rounded-full" />
                    {{ familyTheme(r).code }}
                  </span>
                  <span
                    v-if="specs[r.id]"
                    class="min-w-0 truncate font-medium text-text-secondary"
                  >
                    {{ heroSpec(specs[r.id]).value
                    }}{{ heroSpec(specs[r.id]).unit }}
                    {{ heroSpec(specs[r.id]).label }}
                  </span>
                </div>
              </div>
              <div
                class="telemetry-strip grid grid-cols-4 gap-1"
                :data-testid="`library-grid-telemetry-${r.id}`"
              >
                <div
                  v-for="item in telemetryItems(r, specs[r.id])"
                  :key="item.key"
                  class="telemetry-cell min-w-0 rounded border border-white/[0.06] px-1.5 py-1"
                  :data-testid="`library-grid-telemetry-${r.id}-${item.key}`"
                >
                  <div class="telemetry-label truncate">
                    {{ item.label }}
                  </div>
                  <div
                    class="telemetry-value truncate"
                    :class="`telemetry-value--${item.tone}`"
                  >
                    {{ item.value }}
                  </div>
                </div>
              </div>
              <div class="grid min-w-0 shrink-0 grid-cols-2 items-center gap-2">
                <button
                  class="group/btn inline-flex min-w-0 items-center justify-center gap-1.5 rounded-full border border-line/75 bg-white/[0.035] px-3 py-1.5 text-[10px] font-semibold uppercase tracking-[0.12em] text-text-secondary transition-all duration-300 hover:border-text-secondary/70 hover:bg-white/[0.07] hover:text-text-primary"
                  :data-testid="`library-grid-details-${r.id}`"
                  :aria-label="`${t('libraryGrid.specSheet')} ${r.name}`"
                  :title="t('libraryGrid.specSheet')"
                  @click="emit('viewDetails', r.id)"
                >
                  <FileText
                    :size="13"
                    :stroke-width="1.8"
                    class="shrink-0"
                  />
                  <span class="truncate">{{ t("libraryGrid.specSheet") }}</span>
                </button>
                <button
                  class="group/btn inline-flex min-w-0 items-center justify-center gap-1.5 rounded-full border border-accent/[0.55] bg-accent/[0.12] px-3 py-1.5 text-[10px] font-semibold uppercase tracking-[0.12em] text-accent transition-all duration-300 hover:bg-accent/20"
                  :data-testid="`library-grid-simulate-catalog-${r.id}`"
                  :aria-label="`Simulate catalog data for ${r.name}`"
                  @click="emit('simulateCatalog', r.id)"
                >
                  <Play
                    :size="13"
                    :stroke-width="1.9"
                    class="shrink-0"
                  />
                  <span class="truncate">Simulate</span>
                </button>
              </div>
            </div>
          </li>
        </ul>
      </div>

      <!--
        Pagination footer — dot indicator + page counter. The floating
        prev / next side arrows below sit ABOVE this row in z-order so
        they remain clickable on every viewport size.
      -->
      <footer
        class="flex items-center justify-center gap-3 pt-1 text-[10px] font-mono uppercase tracking-[0.24em] text-text-muted"
        data-testid="library-grid-pagination"
      >
        <div
          class="flex items-center gap-1.5 rounded-full border border-line/60 bg-graphite-surface/60 px-3 py-1.5 backdrop-blur-md"
          role="tablist"
          :aria-label="
            t('libraryGrid.pagination.page', {
              current: page + 1,
              total: pageCount,
            })
          "
        >
          <button
            v-for="i in pageCount"
            :key="i"
            type="button"
            role="tab"
            :aria-selected="i - 1 === page"
            :aria-label="t('libraryGrid.pagination.goto', { n: i })"
            class="h-1.5 rounded-full transition-all duration-300"
            :class="[
              i - 1 === page
                ? 'w-5 bg-accent shadow-[0_0_8px_rgba(79,184,214,0.45)]'
                : 'w-1.5 bg-white/25 hover:bg-white/50',
            ]"
            @click="goToPage(i - 1)"
          />
        </div>
        <span>
          {{
            t("libraryGrid.pagination.page", {
              current: page + 1,
              total: pageCount,
            })
          }}
        </span>
      </footer>
    </div>

    <!--
      Floating prev / next arrow buttons — same pattern as the
      homepage slideshow (Rule #23 reusability). The PREV arrow sits
      on the physical LEFT edge; the NEXT arrow on the physical RIGHT
      edge ("بازرار على اليمين واليسار" — the operator's literal
      ask). Hidden when the corresponding direction is exhausted.
    -->
    <button
      v-if="canPrev"
      type="button"
      class="absolute left-2 top-1/2 z-30 hidden h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full border border-line/60 bg-graphite-deeper/80 text-text-secondary backdrop-blur-md transition-colors hover:border-accent/50 hover:text-accent md:flex"
      :aria-label="t('libraryGrid.pagination.prev')"
      data-testid="library-grid-prev"
      @click="prevPage"
    >
      <ChevronLeft
        :size="20"
        :stroke-width="1.6"
      />
    </button>
    <button
      v-if="canNext"
      type="button"
      class="absolute right-2 top-1/2 z-30 hidden h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full border border-accent/40 bg-accent/[0.15] text-accent backdrop-blur-md transition-colors hover:border-accent/70 hover:bg-accent/25 md:flex"
      :aria-label="t('libraryGrid.pagination.next')"
      data-testid="library-grid-next"
      @click="nextPage"
    >
      <ChevronRight
        :size="20"
        :stroke-width="1.6"
      />
    </button>
  </section>
</template>

<style scoped>
.library-card-grid {
  height: 100%;
}

.library-grid-shell {
  background:
    linear-gradient(
      180deg,
      rgba(20, 25, 29, 0.98) 0%,
      rgba(15, 19, 23, 0.98) 44%,
      rgba(13, 17, 20, 1) 100%
    ),
    linear-gradient(
      115deg,
      rgba(79, 184, 214, 0.055),
      transparent 34%,
      rgba(232, 184, 87, 0.032) 78%,
      transparent
    );
}

.library-filter-bar {
  border: 1px solid rgba(33, 40, 49, 0.78);
  background:
    linear-gradient(
      135deg,
      rgba(79, 184, 214, 0.08),
      rgba(255, 255, 255, 0.025) 38%,
      rgba(232, 184, 87, 0.045)
    ),
    rgba(12, 15, 19, 0.76);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.04),
    0 14px 34px -30px rgba(79, 184, 214, 0.42);
}

.filter-chip {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 4.45rem;
  min-height: 2.15rem;
  border-inline-end: 1px solid rgba(33, 40, 49, 0.72);
  padding: 0.5rem 0.85rem;
  font-family:
    "JetBrains Mono", ui-monospace, SFMono-Regular, "SF Mono", Menlo,
    Consolas, monospace;
  font-size: 0.68rem;
  font-weight: 700;
  letter-spacing: 0;
  line-height: 1;
  text-transform: uppercase;
  color: rgba(185, 197, 207, 0.82);
  transition:
    color 220ms,
    background 220ms,
    box-shadow 220ms;
}

.filter-chip:last-child {
  border-inline-end: 0;
}

.filter-chip:hover {
  color: rgba(248, 250, 252, 0.96);
  background: rgba(255, 255, 255, 0.045);
}

.filter-chip.is-active {
  color: rgb(79, 184, 214);
  background: rgba(79, 184, 214, 0.14);
  box-shadow: inset 0 0 0 1px rgba(79, 184, 214, 0.22);
}

.filter-chip--sounding.is-active {
  color: rgb(232, 184, 87);
  background: rgba(232, 184, 87, 0.14);
  box-shadow: inset 0 0 0 1px rgba(232, 184, 87, 0.24);
}

.filter-chip--glide.is-active {
  color: rgb(107, 210, 179);
  background: rgba(107, 210, 179, 0.14);
  box-shadow: inset 0 0 0 1px rgba(107, 210, 179, 0.24);
}

.library-filter-label,
.library-showing-counter {
  font-family:
    "JetBrains Mono", ui-monospace, SFMono-Regular, "SF Mono", Menlo,
    Consolas, monospace;
  font-size: 0.64rem;
  font-weight: 700;
  letter-spacing: 0;
  line-height: 1;
  text-transform: uppercase;
}

.library-filter-label {
  color: rgba(194, 201, 216, 0.82);
}

.library-search-input {
  min-height: 2.15rem;
  font-family: var(--font-ui-sans);
  font-size: 0.82rem;
  font-weight: 510;
  letter-spacing: 0;
  line-height: 1;
}

.library-search-input::placeholder {
  color: rgba(143, 152, 166, 0.74);
}

@media (min-width: 768px) {
  .library-card-grid {
    height: min(100%, 46rem);
    margin-block: auto;
  }
}

@media (min-width: 1536px) {
  .library-card-grid {
    height: min(100%, 50rem);
  }
}

.card-premium {
  transform: perspective(1200px) rotateX(var(--tilt-x)) rotateY(var(--tilt-y));
  background:
    linear-gradient(
      180deg,
      rgba(27, 33, 37, 0.96),
      rgba(17, 22, 25, 0.98) 58%,
      rgba(12, 16, 19, 0.98)
    ),
    #11161a;
  box-shadow:
    inset 0 0 0 1px rgba(203, 213, 225, 0.13),
    0 12px 28px -20px rgba(0, 0, 0, 0.62);
  transition:
    transform 600ms cubic-bezier(0.22, 0.61, 0.36, 1),
    box-shadow 600ms cubic-bezier(0.22, 0.61, 0.36, 1);
}

.card-premium::before {
  position: absolute;
  inset: 0 auto 0 0;
  z-index: 28;
  width: 3px;
  pointer-events: none;
  content: "";
  background: linear-gradient(
    180deg,
    rgba(148, 163, 184, 0.28),
    rgba(148, 163, 184, 0.06)
  );
  box-shadow: none;
}

.family-band {
  background: linear-gradient(
    90deg,
    rgba(148, 163, 184, 0.22),
    rgba(148, 163, 184, 0.03)
  );
  box-shadow: none;
}

.card-premium[data-family="tactical"] .family-band {
  background:
    repeating-linear-gradient(
      90deg,
      rgba(148, 163, 184, 0.08) 0 0.55rem,
      transparent 0.55rem 1.1rem
    ),
    linear-gradient(90deg, rgba(148, 163, 184, 0.2), transparent);
}

.card-premium[data-family="sounding"] .family-band {
  background:
    repeating-linear-gradient(
      135deg,
      rgba(148, 163, 184, 0.08) 0 0.4rem,
      transparent 0.4rem 0.85rem
    ),
    linear-gradient(90deg, rgba(148, 163, 184, 0.2), transparent);
}

.card-premium[data-family="glide"] .family-band {
  background:
    radial-gradient(
      circle at 1rem 50%,
      rgba(148, 163, 184, 0.22) 0 0.16rem,
      transparent 0.18rem
    ),
    linear-gradient(90deg, rgba(148, 163, 184, 0.2), transparent);
  background-size:
    1.25rem 100%,
    100% 100%;
}

.card-premium:hover {
  box-shadow:
    inset 0 0 0 1px rgba(203, 213, 225, 0.22),
    0 18px 42px -18px rgba(0, 0, 0, 0.68),
    0 8px 16px -8px rgba(0, 0, 0, 0.52);
}

.card-showcase {
  /* Keep the model inspection area neutral; status/family colors stay in small metadata controls. */
  background:
    radial-gradient(
      ellipse 75% 60% at 50% 28%,
      rgba(203, 213, 225, 0.105),
      transparent 66%
    ),
    radial-gradient(
      ellipse 42% 24% at 88% 8%,
      rgba(255, 255, 255, 0.055),
      transparent 70%
    ),
    linear-gradient(180deg, #172026 0%, #10171b 52%, #0d1316 100%);
}

.card-showcase::after {
  position: absolute;
  inset: auto 0 0;
  height: 34%;
  pointer-events: none;
  content: "";
  background: linear-gradient(180deg, transparent, rgba(148, 163, 184, 0.045));
}

.card-ring {
  padding: 1px;
  background: linear-gradient(
    140deg,
    rgba(255, 255, 255, 0.09) 0%,
    rgba(148, 163, 184, 0.06) 42%,
    rgba(255, 255, 255, 0.02) 100%
  );
  -webkit-mask:
    linear-gradient(#000 0 0) content-box,
    linear-gradient(#000 0 0);
  -webkit-mask-composite: xor;
  mask-composite: exclude;
  opacity: 0.7;
  transition: opacity 500ms;
}

.card-premium:hover .card-ring {
  opacity: 1;
  background: linear-gradient(
    140deg,
    rgba(203, 213, 225, 0.18) 0%,
    rgba(255, 255, 255, 0.1) 50%,
    rgba(203, 213, 225, 0.14) 100%
  );
}

.status-pill {
  border-color: rgb(var(--library-status-rgb) / 0.58);
  background: linear-gradient(
    135deg,
    rgb(var(--library-status-rgb) / 0.18),
    rgba(3, 5, 7, 0.82)
  );
  box-shadow: 0 0 18px rgb(var(--library-status-rgb) / 0.16);
}

.compare-toggle {
  border-color: rgba(255, 255, 255, 0.12);
  color: rgba(185, 197, 207, 0.9);
  background: rgba(3, 5, 7, 0.72);
}

.compare-toggle:not(.is-disabled):hover {
  border-color: rgb(var(--library-family-rgb) / 0.5);
  color: rgb(var(--library-family-rgb));
  background: rgb(var(--library-family-rgb) / 0.1);
}

.compare-toggle.is-selected {
  border-color: rgb(var(--library-family-rgb) / 0.78);
  color: #030507;
  background: rgb(var(--library-family-rgb) / 0.92);
  box-shadow: 0 0 18px rgb(var(--library-family-rgb) / 0.28);
}

.compare-toggle.is-disabled {
  cursor: not-allowed;
  color: rgba(100, 116, 139, 0.78);
  background: rgba(3, 5, 7, 0.48);
}

.rotate-hint {
  box-shadow: 0 0 18px rgb(var(--library-family-rgb) / 0.12);
}

.family-chip {
  color: rgb(var(--library-family-rgb));
}

.family-dot {
  background: rgb(var(--library-family-rgb));
  box-shadow: 0 0 10px rgb(var(--library-family-rgb) / 0.72);
}

.card-rail {
  border-color: rgba(203, 213, 225, 0.13);
  background:
    linear-gradient(
      135deg,
      rgba(203, 213, 225, 0.07),
      rgba(15, 20, 23, 0.9) 48%
    ),
    rgba(15, 20, 23, 0.92);
}

.telemetry-strip {
  padding: 0.45rem;
  border: 1px solid rgba(148, 163, 184, 0.14);
  border-radius: 0.45rem;
  background:
    linear-gradient(
      135deg,
      rgba(203, 213, 225, 0.07),
      rgba(255, 255, 255, 0.018)
    ),
    rgba(11, 15, 18, 0.66);
}

.telemetry-cell {
  min-height: 2.55rem;
  background: rgba(255, 255, 255, 0.04);
}

.telemetry-label {
  font-family:
    ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono",
    "Courier New", monospace;
  font-size: 0.52rem;
  line-height: 1;
  color: rgba(185, 197, 207, 0.9);
  text-transform: uppercase;
  letter-spacing: 0.16em;
}

.telemetry-value {
  margin-top: 0.3rem;
  font-family:
    ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono",
    "Courier New", monospace;
  font-size: 0.75rem;
  font-weight: 700;
  line-height: 1;
  letter-spacing: 0;
}

.telemetry-value--neutral {
  color: rgba(248, 250, 252, 0.96);
}

.telemetry-value--accent {
  color: rgb(var(--library-family-rgb));
}

.telemetry-value--success {
  color: #86efac;
}

.telemetry-value--warning {
  color: #facc15;
}
</style>
