<script setup lang="ts">
/**
 * Unified wizard sub-step rail (vertical nav).
 *
 * Renders the ordered page list with a per-page status icon
 * (completed / current / locked / pending) + accessibility gating.
 * Replaces the duplicated `<ol>…<button>` template across the six
 * canonical per-wizard navs (Vehicle / Burn / Mission / GNC / Sim /
 * Hardware). Each caller stays a thin wrapper that supplies its own
 * page list + completion/accessibility predicates — those genuinely
 * differ per wizard (different stores + sequential-vs-BASICS-first
 * gating), so only the shared chrome is hoisted here.
 *
 * The suite-based navs (Verify / Validate) intentionally keep their own
 * template: they carry a richer icon set (running / fail) and a
 * suite-status model that does not fit this slug-based shape.
 *
 * Mirrors the WizardFooter.vue extraction (dumb component, parent owns
 * the logic).
 *
 * J-I18N.AR-EXPAND wave 2 (2026-06-05) — accepts an optional
 * `i18nPrefix` so each wizard's sidebar localises title + hint via
 * `t('${prefix}.${slug}.title')` / `t('${prefix}.${slug}.hint')`. The
 * `meta.title` / `meta.hint` literals (still present on the
 * `WIZARD_PAGES` constants) serve as the EN fallback so callers
 * without a prefix render exactly as before — zero behaviour change
 * for un-wired wizards.
 *
 * @req SR-DSN-REUSABILITY-001 Rule #23 — shared-helper-first
 */
import { computed, inject, type Ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { Check, Circle, CircleDot, Lock } from "lucide-vue-next";
import { t } from "@/i18n/useI18n";
import { pushWizardRoute } from "@/router/wizardNavigation";

interface PageMeta {
  slug: string;
  number: string;
  title: string;
  /**
   * Optional compact label used in `orientation="horizontal"` mode
   * when the full title would be too wide for a pill. Falls back to
   * `title` when absent so callers without a `shortLabel` on their
   * meta keep rendering exactly as before.
   */
  shortLabel?: string;
  hint: string;
  routeName: string;
}

const props = withDefaults(
  defineProps<{
    /** Ordered page list for this wizard stage. */
    pages: readonly PageMeta[];
    /** Per-page completion predicate (reads the wizard's own store). */
    isCompleted: (slug: string) => boolean;
    /** Per-page accessibility predicate (sequential vs BASICS-first policy). */
    isAccessible: (slug: string) => boolean;
    /**
     * Accessible label for the `<ol>`, e.g. "Burn wizard pages". Named
     * `label` (not `ariaLabel`) so vue-tsc binds it as a prop rather
     * than treating the `aria-label` HTML global attribute as a
     * fallthrough.
     */
    label: string;
    /**
     * Optional i18n key prefix — e.g. `'stage1.pages'`. When set, each
     * page's visible title and hint are resolved through
     * `t('${i18nPrefix}.${slug}.title')` / `…hint`. When omitted (or
     * when the catalogue key is missing), the renderer falls back to
     * the `meta.title` / `meta.hint` literals so legacy callers keep
     * rendering exactly as before.
     */
    i18nPrefix?: string;
    /**
     * Layout orientation. Default `vertical` (left/right rail) preserves
     * every existing caller (Mission, GNC, Burn, Sim, Hardware navs).
     * `horizontal` lays the buttons out as a single scrollable strip of
     * compact pills (icon + number + shortLabel/title, hint moved to
     * the `title=` tooltip only) — used by the Vehicle wizard layout
     * when the operator asks for more form + 3D-preview width.
     *
     * Rule #94 (Operator Decision-Support) — the horizontal mode trades
     * the per-row `hint` line for ~3× more horizontal real estate for
     * the form + live preview, which is where the operator's eye lives
     * during the actual decision.
     */
    orientation?: "vertical" | "horizontal";
  }>(),
  { orientation: "vertical" },
);

/** Resolve the visible title for a page: prefer i18n key, fall back to literal. */
function pageTitle(meta: PageMeta): string {
  if (!props.i18nPrefix) return meta.title;
  const key = `${props.i18nPrefix}.${meta.slug}.title`;
  const translated = t(key);
  // `t()` returns the raw key when neither catalogue resolves it —
  // detect that and fall back to the EN literal on the page meta so
  // the operator never sees a raw dot-path.
  return translated === key ? meta.title : translated;
}

/** Resolve the visible hint for a page: prefer i18n key, fall back to literal. */
function pageHint(meta: PageMeta): string {
  if (!props.i18nPrefix) return meta.hint;
  const key = `${props.i18nPrefix}.${meta.slug}.hint`;
  const translated = t(key);
  return translated === key ? meta.hint : translated;
}

/**
 * Compact label used by the horizontal pills. Resolution ladder:
 *   1. `shortLabel` from the page i18n catalogue when present — keeps
 *      the pill width predictable without leaking English literals.
 *   2. `shortLabel` from the page meta (e.g. `'TPS'` for Thermal
 *      Protection) for legacy callers / missing catalogue entries.
 *   3. `pageTitle()` — already i18n-aware, used as a fallback for
 *      callers (Mission/GNC/etc.) whose page metas have no
 *      `shortLabel` field today.
 *
 * Vertical mode still calls `pageTitle()` directly to preserve the
 * existing rail rendering bit-identically.
 */
function pageShortLabel(meta: PageMeta): string {
  if (props.i18nPrefix) {
    const key = `${props.i18nPrefix}.${meta.slug}.shortLabel`;
    const translated = t(key);
    if (translated !== key) return translated;
  }
  return meta.shortLabel ?? pageTitle(meta);
}

/**
 * Tooltip shown on every horizontal pill — collapses the three
 * vertical-mode lines (number / title / hint) into one accessible
 * string so the operator can still read the long-form description on
 * hover. Vertical mode keeps the inline hint and does NOT use this.
 */
function pageTooltip(meta: PageMeta): string {
  return `${meta.number} · ${pageTitle(meta)} — ${pageHint(meta)}`;
}

const router = useRouter();
const route = useRoute();
const wizardLocked = inject<Ref<boolean>>(
  "wizardLocked",
  computed(() => false),
);

const currentSlug = computed(
  () => (route.meta?.wizardSlug as string | undefined) ?? "",
);

function canAccess(meta: PageMeta): boolean {
  return wizardLocked.value || props.isAccessible(meta.slug);
}

function go(meta: PageMeta) {
  if (!canAccess(meta)) return;
  void pushWizardRoute(router, route, { name: meta.routeName });
}
</script>

<template>
  <!--
    Horizontal mode (J-WIZARD-HORIZONTAL-NAV, 2026-06-07) — opt-in
    layout used by the Vehicle wizard to free up width for the form +
    3D preview. Each pill carries icon + number + shortLabel/title on
    a single line, the hint moves into the `title=` tooltip so screen
    readers + mouse hover still surface it. `overflow-x-auto` lets the
    strip scroll on narrow viewports without forcing a wrap that would
    re-cramp the page. Rule #94 (operator decision-support) — trade
    per-row hint visibility for ~3× more form/preview real estate.

    Vertical branch below is left BIT-IDENTICAL to the pre-fix
    template so all other wizard navs (Mission, GNC, Burn, Sim,
    Hardware) keep their existing rail rendering. Rule #15 root-cause
    discipline — the change is additive, not a rewrite of the shared
    base.
  -->
  <ol
    v-if="orientation === 'horizontal'"
    class="wizard-nav-strip flex max-w-full flex-nowrap items-stretch gap-2 overflow-x-auto py-1"
    :aria-label="label"
    aria-orientation="horizontal"
  >
    <li v-for="meta in pages" :key="meta.slug" class="shrink-0">
      <button
        class="wizard-nav-pill group relative flex items-center gap-2 whitespace-nowrap rounded-md border px-3 py-2 text-start transition-colors"
        :class="[
          currentSlug === meta.slug
            ? 'border-accent/55 bg-accent/[0.09] text-text-primary'
            : canAccess(meta)
              ? isCompleted(meta.slug)
                ? 'border-line/40 bg-graphite-surface/20 text-text-secondary hover:border-line hover:bg-graphite-surface/55'
                : 'border-line/30 bg-graphite-deeper/35 text-text-muted hover:border-line hover:bg-graphite-surface/45'
              : 'cursor-not-allowed border-transparent opacity-50',
        ]"
        :data-state="
          currentSlug === meta.slug
            ? 'active'
            : isCompleted(meta.slug)
              ? 'done'
              : canAccess(meta)
                ? 'pending'
                : 'locked'
        "
        :disabled="!canAccess(meta)"
        :aria-current="currentSlug === meta.slug ? 'page' : undefined"
        :title="pageTooltip(meta)"
        @click="go(meta)"
      >
        <span
          class="wizard-nav-status flex h-5 w-5 shrink-0 items-center justify-center rounded border border-line/60 bg-graphite-panel/80"
        >
          <CircleDot
            v-if="currentSlug === meta.slug"
            :size="14"
            :stroke-width="2"
            class="text-accent"
          />
          <Check
            v-else-if="isCompleted(meta.slug)"
            :size="14"
            :stroke-width="2"
            class="text-success"
          />
          <Lock
            v-else-if="!canAccess(meta)"
            :size="11"
            :stroke-width="1.6"
            class="text-text-muted"
          />
          <Circle
            v-else
            :size="14"
            :stroke-width="1.4"
            class="text-text-muted"
          />
        </span>
        <span
          class="wizard-nav-number font-mono text-2xs tabular-nums"
          :class="currentSlug === meta.slug ? 'text-accent' : 'text-text-muted'"
          >{{ meta.number }}</span
        >
        <span
          class="wizard-nav-label font-display text-sm"
          :class="
            currentSlug === meta.slug
              ? 'font-semibold text-text-primary'
              : isCompleted(meta.slug)
                ? 'font-medium text-text-secondary'
                : 'font-medium text-text-tertiary'
          "
        >
          {{ pageShortLabel(meta) }}
        </span>
      </button>
    </li>
  </ol>

  <ol v-else class="space-y-1.5" :aria-label="label">
    <li v-for="meta in pages" :key="meta.slug">
      <button
        class="group relative flex w-full items-start gap-3 rounded-md px-3 py-2.5 text-left transition-colors"
        :class="[
          currentSlug === meta.slug
            ? 'bg-accent/[0.10] text-text-primary ring-1 ring-accent/60 shadow-glow'
            : canAccess(meta)
              ? isCompleted(meta.slug)
                ? 'text-text-secondary hover:bg-graphite-surface/60'
                : 'text-text-muted hover:bg-graphite-surface/60'
              : 'cursor-not-allowed opacity-50',
        ]"
        :disabled="!canAccess(meta)"
        :aria-current="currentSlug === meta.slug ? 'page' : undefined"
        @click="go(meta)"
      >
        <!-- Status icon -->
        <span class="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center">
          <CircleDot
            v-if="currentSlug === meta.slug"
            :size="14"
            :stroke-width="2"
            class="text-accent"
          />
          <Check
            v-else-if="isCompleted(meta.slug)"
            :size="14"
            :stroke-width="2"
            class="text-success"
          />
          <Lock
            v-else-if="!canAccess(meta)"
            :size="11"
            :stroke-width="1.6"
            class="text-text-muted"
          />
          <Circle
            v-else
            :size="14"
            :stroke-width="1.4"
            class="text-text-muted"
          />
        </span>

        <div class="min-w-0 flex-1">
          <div class="flex items-baseline gap-2">
            <span
              class="text-2xs tabular-nums"
              :class="
                currentSlug === meta.slug ? 'text-accent' : 'text-text-muted'
              "
              >{{ meta.number }}</span
            >
            <span
              class="truncate font-display text-sm"
              :class="
                currentSlug === meta.slug
                  ? 'font-semibold text-text-primary'
                  : isCompleted(meta.slug)
                    ? 'font-medium text-text-secondary'
                    : 'font-medium text-text-tertiary'
              "
            >
              {{ pageTitle(meta) }}
            </span>
          </div>
          <div class="mt-0.5 line-clamp-1 text-2xs font-light text-text-muted">
            {{ pageHint(meta) }}
          </div>
        </div>
      </button>
    </li>
  </ol>
</template>

<style scoped>
.wizard-nav-strip,
.wizard-nav-pill,
.wizard-nav-number,
.wizard-nav-label {
  letter-spacing: 0;
}

.wizard-nav-strip {
  scrollbar-width: thin;
}

.wizard-nav-pill {
  min-height: 2.75rem;
  min-width: 8.35rem;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.035),
    0 8px 18px rgba(0, 0, 0, 0.14);
}

.wizard-nav-pill::after {
  position: absolute;
  right: 0.75rem;
  bottom: -1px;
  left: 0.75rem;
  height: 1px;
  content: "";
  background: var(--color-accent);
  opacity: 0;
  transition: opacity var(--motion-fast) var(--ease-aerospace);
}

.wizard-nav-pill[data-state="active"]::after {
  opacity: 1;
}

.wizard-nav-pill[data-state="active"] .wizard-nav-status {
  border-color: color-mix(in srgb, var(--color-accent) 62%, transparent);
  background: color-mix(in srgb, var(--color-accent) 12%, transparent);
}

.wizard-nav-label {
  max-width: 6.25rem;
  overflow: hidden;
  text-overflow: ellipsis;
}

@media (max-width: 640px) {
  .wizard-nav-pill {
    min-width: 7.25rem;
  }

  .wizard-nav-label {
    max-width: 5.1rem;
  }
}
</style>
