<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import TopNav from "@/components/TopNav.vue";
import { t } from "@/i18n/useI18n";

const route = useRoute();

/** Full-bleed routes own their own padding + layout (no max-w cap, no
 *  outer `pt-24 pb-24`). Today this is the home slideshow and the
 *  paginated rocket library, and the single Stage 4 Cinema surface — these
 *  lock or own viewport-scale interaction and need the full viewport below
 *  the TopNav without the default `px-6` side gutters. */
const isFullBleed = computed(
  () =>
    route.name === "home" ||
    route.name === "rocket-library" ||
    route.name === "landmarks.catalog" ||
    route.name === "stage.simulate.cinema",
);

/**
 * Wizard routes (`/stage/<vehicle|mission|gnc|simulate|verify|hardware|validate|burn>/...`)
 * opt into a WIDER container than the default 1536px cap.
 *
 * Background (J-WIZARD-WIDE-CONTAINER, 2026-06-07): the operator
 * reported that after J-WIZARD-HORIZONTAL-NAV moved the wizard's
 * left rail to a top strip, the freed space went into the inner
 * 12-col redistribution (form + preview) but the OUTER page was
 * still capped at `max-w-screen-2xl` (1536px). On a 1920px monitor
 * that left ~190px of unused graphite on each side of the wizard —
 * the form + 3D preview gained some real estate but the overall
 * visual density remained cramped because the cap clipped the
 * row before it could spread.
 *
 * The fix is opt-in for `/stage/*` only — the other capped routes
 * (library, scenarios, fleet, GCS, etc.) keep the 1536px cap because
 * their content (cards, tables, plots) is designed against it.
 * Removing the cap for the wizards lets the form + per-page right
 * rail use the entire viewport on wide screens, mirroring the
 * full-bleed pattern the Home page already uses.
 *
 * The horizontal padding (`px-6`) is preserved so even at 4K+
 * widths the content doesn't kiss the viewport edges.
 *
 * Rule #94 (Operator Decision-Support) — this is the OUTER half of
 * the de-cramping the operator asked for; J-WIZARD-HORIZONTAL-NAV
 * was the INNER half.
 */
const isWideWizard = computed(() => route.path.startsWith("/stage/"));

const isGncLiveLab = computed(() => route.name === "stage.gnc.live-lab");
</script>

<template>
  <div class="min-h-screen bg-graphite text-text-primary">
    <a
      href="#main-content"
      class="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[9999] focus:rounded-full focus:bg-accent focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-graphite-deeper focus:shadow-lg"
    >
      {{ t("common.skipToContent") }}
    </a>
    <TopNav />

    <main v-if="isFullBleed" id="main-content" class="pt-12">
      <slot />
    </main>

    <main
      v-else
      id="main-content"
      :class="[
        'mx-auto',
        isGncLiveLab
          ? 'px-0 pb-0 pt-12'
          : isWideWizard
            ? 'px-6 pb-24 pt-12'
            : 'px-6 pb-24 pt-24',
        isWideWizard ? 'max-w-none' : 'max-w-screen-2xl',
      ]"
    >
      <slot />
    </main>
  </div>
</template>
