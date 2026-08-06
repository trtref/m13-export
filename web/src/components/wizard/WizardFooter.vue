<script setup lang="ts">
/**
 * Unified wizard footer: Back / Continue navigation.
 *
 * Accepts any page list that has `slug`, `routeName`, and `title`.
 * Replaces 7 per-wizard footer clones (Burn/Mission/GNC/Sim/Verify/
 * Validate/Hardware) with a single component + `:pages` prop.
 *
 * J-I18N.AR-EXPAND (2026-06-05) — the "Continue · <next>" label
 * localises via `wizardChrome.continueTo` ({next} placeholder). The
 * Back chevron flips automatically under `<html dir="rtl">` because
 * Tailwind's `<ChevronLeft>` is a pure SVG icon — the parent's flex
 * container handles the visual mirroring via `dir="rtl"`. Same for
 * `<ChevronRight>` on the Continue button.
 *
 * @req SR-DSN-REUSABILITY-001 Rule #23 — shared-helper-first
 */
import { computed, inject, useSlots, type Ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ChevronLeft, ChevronRight } from "lucide-vue-next";
import { t } from "@/i18n/useI18n";
import { pushWizardRoute } from "@/router/wizardNavigation";

interface PageMeta {
  slug: string;
  routeName: string;
  title: string;
  /** Optional locale key for operator-facing navigation labels. */
  titleKey?: string;
}

const props = defineProps<{
  /** The ordered page list for this wizard stage. */
  pages: readonly PageMeta[];
  /** Whether the current page's data is complete. Disables Continue when false. */
  canContinue: boolean;
  /** Optional override label for the Continue button. */
  continueLabel?: string;
  /** Keep the footer visible while long forms scroll. */
  sticky?: boolean;
}>();

const router = useRouter();
const route = useRoute();
const slots = useSlots();
const wizardLocked = inject<Ref<boolean>>(
  "wizardLocked",
  computed(() => false),
);

// J-GAP6 — Server-divergence gate (Rule #13 fail-loud + Rule #3 backend
// = source of truth). The debounced autosave can REJECT the last write
// (server 4xx/5xx) while the local draft still looks "complete", so
// `canContinue` alone would let the operator advance over unsaved,
// server-rejected state — a silent UI↔server divergence. Any wizard
// layout that saves to a backend `provide("wizardServerRejected", ref)`
// (+ optional reason) so Continue blocks until the divergence clears.
// Wizards without a backend hop never provide it → default false → no
// behaviour change.
const wizardServerRejected = inject<Ref<boolean>>(
  "wizardServerRejected",
  computed(() => false),
);
const wizardServerRejectedReason = inject<Ref<string | null>>(
  "wizardServerRejectedReason",
  computed(() => null),
);

const idx = computed(() => {
  const slug = route.meta?.wizardSlug as string | undefined;
  return props.pages.findIndex((p) => p.slug === slug);
});
const prev = computed(() =>
  idx.value > 0 ? props.pages[idx.value - 1] : null,
);
const next = computed(() =>
  idx.value >= 0 && idx.value < props.pages.length - 1
    ? props.pages[idx.value + 1]
    : null,
);
const canNavigateNext = computed(
  () =>
    next.value !== null &&
    (props.canContinue || wizardLocked.value) &&
    !wizardServerRejected.value,
);

function pageTitle(page: PageMeta | null): string {
  if (page === null) return t("wizardChrome.done");
  return page.titleKey ? t(page.titleKey) : page.title;
}

function goNext(): void {
  if (!canNavigateNext.value || next.value === null) return;
  void pushWizardRoute(router, route, { name: next.value.routeName });
}

function goPrev(): void {
  if (prev.value === null) return;
  void pushWizardRoute(router, route, { name: prev.value.routeName });
}
</script>

<template>
  <!--
 J-FIX-WIZARD-FOOTER-BUTTON-PARITY (2026-06-08, Rule #94 #3 +
 Rule #38 verdict-honesty). Pre-fix the Back button was a bare
 text link (`text-text-secondary` + chevron, no border, no
 fill) sitting next to the Continue button's bright white pill
 (`rounded-full bg-text-primary px-6 py-2.5 text-sm`). Visually
 the two looked like they came from different design systems —
 Back read as a footnote, Continue read as a hero CTA. Operator-
 reported visual eval (2026-06-08): "انظر الى الازرار مقارنة
 بالصفحة السابقة" + earlier pass noting the Continue button
 felt "floating + detached" from its sibling.
 
 Post-fix both buttons share the SAME pill geometry (rounded-
 full, comparable padding) so they read as a balanced primary /
 secondary pair:
 * Back — outlined pill: `border + transparent fill +
 text-text-secondary`, slightly smaller padding (px-5 py-2).
 Visible as an interactive element without competing with
 the primary CTA. Hover lifts the border + text colour.
 * Continue — filled pill (unchanged emphasis): white fill,
 px-6 py-2.5, soft shadow on hover. Stays the visual
 anchor — the operator's eye still lands on the primary
 action first.
 The 1-unit padding gap (px-5 vs px-6, py-2 vs py-2.5) gives
 Continue ~8 px of additional surface on each axis — enough to
 preserve hierarchy without making Back invisible. Same `text-
 sm + gap-2(.5)` carries through so the icon + label rhythm
 matches between them.
 
 Disabled treatments mirror: Back drops to opacity-30 + no
 hover lift, Continue drops to opacity-40 + no shadow. The
 `group-hover:-translate-x-0.5` on Back's chevron mirrors the
 `group-hover:translate-x-0.5` on Continue's chevron so the
 micro-interaction is symmetric (`dir="rtl"` flips both
 automatically — they're plain SVG icons inside flex items).
 -->
  <div
    class="flex min-w-0 flex-col items-stretch justify-between gap-3 border-t border-line bg-graphite/80 px-0 py-4 backdrop-blur-md sm:flex-row sm:items-center sm:gap-4 sm:px-6"
    :class="props.sticky ? 'sticky bottom-0 z-20' : ''"
  >
    <button
      class="group inline-flex min-w-0 items-center justify-center gap-2 rounded-full border border-line bg-transparent px-4 py-2 font-display text-sm font-medium text-text-secondary transition-colors hover:border-text-secondary hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-30 disabled:hover:border-line disabled:hover:text-text-secondary sm:px-5"
      :disabled="!prev"
      @click="goPrev"
    >
      <ChevronLeft
        :size="14"
        :stroke-width="1.8"
        class="transition-transform group-hover:-translate-x-0.5"
      />
      <span class="min-w-0 truncate">{{ prev ? pageTitle(prev) : "—" }}</span>
    </button>

    <div class="flex min-w-0 flex-col items-stretch justify-end gap-3 sm:flex-row sm:items-center">
      <slot
        v-if="slots.secondary"
        name="secondary"
      />

      <p
        v-if="wizardServerRejected"
        role="alert"
        data-testid="wizard-footer-server-rejected"
        class="max-w-xs text-right text-2xs leading-snug text-red-400"
      >
        {{ wizardServerRejectedReason ?? t("wizardChrome.serverRejected") }}
      </p>

      <button
        class="group inline-flex min-w-0 items-center justify-center gap-2.5 rounded-full bg-text-primary px-4 py-2.5 text-sm font-medium tracking-tight text-graphite-deeper shadow-[0_4px_18px_rgba(255,255,255,0.06)] transition-shadow duration-300 ease-aerospace hover:shadow-[0_8px_28px_rgba(255,255,255,0.14)] focus:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-graphite-deeper disabled:cursor-not-allowed disabled:opacity-40 disabled:shadow-none sm:px-6"
        :disabled="!canNavigateNext"
        :title="
          wizardServerRejected
            ? (wizardServerRejectedReason ?? t('wizardChrome.serverRejected'))
            : undefined
        "
        @click="goNext"
      >
        <span class="min-w-0 truncate">{{
          props.continueLabel ??
            t("wizardChrome.continueTo", {
              next: pageTitle(next),
            })
        }}</span>
        <ChevronRight
          :size="14"
          :stroke-width="1.8"
          class="transition-transform group-hover:translate-x-0.5"
        />
      </button>
    </div>
  </div>
</template>
