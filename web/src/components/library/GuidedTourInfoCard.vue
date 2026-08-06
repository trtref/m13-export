<script setup lang="ts">
/**
 * `<GuidedTourInfoCard>` — slide-in panel that surfaces the active
 * tour stop's enrichment (eyebrow + title + spec rows + capability
 * bullets + Prev/Next nav).
 *
 * Layout (matches ROCKET_3D_PLAN.md §8.3 storyboard exactly):
 *
 *   ┌────────────────────────────────────────────────┐
 *   │  NOSE CONE · Ogive                              │  ← eyebrow + tag
 *   │  Ogive nose cone                                │  ← title
 *   │  Stop 1 / 6                                     │  ← progress
 *   │  ───────────────────────────────────────────    │
 *   │  Length         0.285 m                          │
 *   │  Base diameter  0.120 m                          │  ← specs[]
 *   │  Fineness       11.32                            │
 *   │  ───────────────────────────────────────────    │
 *   │  ▸ Tangent ogive reduces drag …                 │  ← capabilities[]
 *   │  ▸ Anchors forward CP at ~0.14 m                │
 *   │                                                  │
 *   │              [◀ Prev]    [Next ▶]               │  ← in-card nav
 *   └────────────────────────────────────────────────┘
 *
 * Distinct from `RocketHotspotDrawer` (which is click-driven) — this
 * card is playlist-driven by `useGuidedTour` and adds the spec rows +
 * capability bullets the design plan calls for. The two components are
 * mutually exclusive on the page: drawer when the operator is browsing,
 * tour card when the operator is being guided.
 *
 * The card is purely a presentation component — all logic lives in
 * `useGuidedTour` (sequencer) + `buildHotspotEnrichment` (text). Source-
 * text tests pin the DOM contract; integration tests on the page verify
 * the wiring.
 *
 * @req SR-DSN-TOUR-003
 */
import { computed } from 'vue'
import { ChevronLeft, ChevronRight, X } from 'lucide-vue-next'

import type { ProductCard } from '@/api/rocketProduct'
import type { RocketSpec } from '@/types/rocket'
import type { GuidedTourState } from '@/composables/useGuidedTour'
import { buildHotspotEnrichment } from '@/composers/hotspotCapabilities'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

const props = defineProps<{
  /** Live tour state — drives visibility + Prev/Next state. */
  tour: GuidedTourState
  /** Full vehicle spec — feeds the capability bullet composer. */
  spec: RocketSpec | null
  /** Product card (optional) — supplies curated performance numbers. */
  card: ProductCard | null
}>()

// Enrich the current stop into the panel's content. `null` when the tour
// is inactive OR the spec hasn't loaded yet — the wrapper `<Transition>`
// uses the null-ness to drive the slide-in / slide-out animation.
const enrichment = computed(() => {
  if (!props.tour.isActive.value) return null
  const stop = props.tour.currentStop.value
  if (!stop || !props.spec) return null
  return {
    stop,
    payload: buildHotspotEnrichment(stop, props.spec, props.card),
  }
})

// Convenience — current step number (1-based) and total, formatted for
// the panel header. Empty string while inactive so the template can hide
// the row without an extra `v-if`.
const stepLabel = computed(() => props.tour.progressLabel.value)
</script>

<template>
  <Transition
    enter-active-class="transition-all duration-300 ease-out"
    enter-from-class="translate-x-full opacity-0"
    enter-to-class="translate-x-0 opacity-100"
    leave-active-class="transition-all duration-200 ease-in"
    leave-from-class="translate-x-0 opacity-100"
    leave-to-class="translate-x-full opacity-0"
  >
    <aside
      v-if="enrichment"
      data-testid="guided-tour-info-card"
      class="fixed right-0 top-0 z-50 flex h-full w-[26rem] flex-col border-l border-line bg-graphite-deeper/95 p-6 shadow-2xl backdrop-blur-sm"
    >
      <!-- ── Header (eyebrow + close + title + step counter) ──────── -->
      <header class="flex items-start justify-between gap-3">
        <div class="min-w-0 flex-1">
          <div
            class="font-mono text-2xs uppercase tracking-wider text-accent"
            data-testid="guided-tour-card-eyebrow"
          >
            {{ enrichment.payload.eyebrow }}
          </div>
          <h3
            class="mt-1 truncate font-display text-xl font-medium text-text-primary"
            data-testid="guided-tour-card-title"
            :title="enrichment.payload.title"
          >
            {{ enrichment.payload.title }}
          </h3>
          <div
            class="mt-1 font-mono text-2xs tabular-nums text-text-muted"
            data-testid="guided-tour-card-step"
          >
            {{ t('guidedTour.stopPrefix', { label: stepLabel }) }}
          </div>
        </div>
        <button
          type="button"
          data-testid="guided-tour-card-close"
          class="rounded-md p-1 text-text-muted transition hover:bg-graphite-surface hover:text-text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
          :aria-label="t('guidedTour.exitAria')"
          @click="props.tour.stop()"
        >
          <X
            :size="18"
            :stroke-width="1.5"
          />
        </button>
      </header>

      <!-- ── Subtitle (raw hotspot detail) ─────────────────────────── -->
      <p
        v-if="enrichment.payload.subtitle"
        class="mt-4 text-sm leading-relaxed text-text-secondary"
        data-testid="guided-tour-card-subtitle"
      >
        {{ enrichment.payload.subtitle }}
      </p>

      <!-- ── Spec rows ─────────────────────────────────────────────── -->
      <section
        v-if="enrichment.payload.specs.length > 0"
        class="mt-6"
        data-testid="guided-tour-card-specs"
      >
        <div class="mb-2 h-px bg-line" />
        <dl class="space-y-1.5">
          <div
            v-for="(s, i) in enrichment.payload.specs"
            :key="`${s.label}-${i}`"
            class="flex items-baseline justify-between gap-3 text-sm"
            :data-testid="`guided-tour-card-spec-${i}`"
          >
            <dt class="text-text-muted">
              {{ s.label }}
            </dt>
            <dd class="font-mono tabular-nums text-text-primary">
              {{ s.value }}
            </dd>
          </div>
        </dl>
        <div class="mt-2 h-px bg-line" />
      </section>

      <!-- ── Capability bullets ────────────────────────────────────── -->
      <ul
        v-if="enrichment.payload.capabilities.length > 0"
        class="mt-5 space-y-2 text-sm leading-relaxed text-text-secondary"
        data-testid="guided-tour-card-capabilities"
      >
        <li
          v-for="(c, i) in enrichment.payload.capabilities"
          :key="i"
          class="flex gap-2"
          :data-testid="`guided-tour-card-capability-${i}`"
        >
          <span
            class="text-accent"
            aria-hidden="true"
          >▸</span>
          <span>{{ c }}</span>
        </li>
      </ul>

      <!-- Spacer pushes the nav to the bottom of the panel. -->
      <div class="flex-1" />

      <!-- ── In-card nav (Prev / Next) ─────────────────────────────── -->
      <footer
        class="mt-6 flex items-center justify-between gap-3 border-t border-line pt-4"
        data-testid="guided-tour-card-nav"
      >
        <button
          type="button"
          data-testid="guided-tour-card-prev"
          class="inline-flex items-center gap-1.5 rounded-md border border-line bg-graphite-surface/40 px-3 py-1.5 text-2xs text-text-secondary transition hover:border-text-muted hover:text-text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:cursor-not-allowed disabled:opacity-30"
          :disabled="!props.tour.hasPrev.value"
          :aria-disabled="!props.tour.hasPrev.value"
          :aria-label="t('guidedTour.prevAria')"
          @click="props.tour.prev()"
        >
          <ChevronLeft
            :size="13"
            :stroke-width="1.8"
          />
          <span>{{ t('guidedTour.prev') }}</span>
        </button>
        <button
          type="button"
          data-testid="guided-tour-card-next"
          class="inline-flex items-center gap-1.5 rounded-md border border-accent/50 bg-accent/[0.08] px-3 py-1.5 text-2xs text-accent transition hover:bg-accent/[0.16] focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:cursor-not-allowed disabled:opacity-30"
          :disabled="!props.tour.hasNext.value"
          :aria-disabled="!props.tour.hasNext.value"
          :aria-label="t('guidedTour.nextAria')"
          @click="props.tour.next()"
        >
          <span>{{ t('guidedTour.next') }}</span>
          <ChevronRight
            :size="13"
            :stroke-width="1.8"
          />
        </button>
      </footer>
    </aside>
  </Transition>
</template>
