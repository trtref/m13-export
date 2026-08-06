<script setup lang="ts">
/**
 * `<GuidedTourControls>` — overlay HUD that sits above the 3D canvas
 * and exposes the tour's `start / prev / next / pause / stop` actions.
 *
 * Two display modes, driven entirely by `tour.isActive`:
 *
 *   ┌─ inactive ────────┐    ┌─ active ───────────────────────────────────┐
 *   │ [▶ Start Tour]    │    │ [◀] 3 / 6 [▶]   [⏸ Pause]   [✕ Stop]       │
 *   └───────────────────┘    │ ● ● ● ● ○ ○                                 │
 *                            └────────────────────────────────────────────┘
 *
 * Compose pattern — receives a `GuidedTourState` (from `useGuidedTour`)
 * and a `hotspots` array (for the dot count + per-dot titles). All state
 * lives in the parent's composable instance so a future home (Stage 4
 * Verify, Compare view, …) can wire the same HUD without changes.
 *
 * Accessibility:
 *   - Each control button carries an `aria-label` describing the action.
 *   - The progress dot strip is keyboard-traversable (`<button type=…>`
 *     each, so Tab + Enter just works).
 *   - When `tour.isAtLastStop` flips `true`, the Next button disables
 *     itself with `aria-disabled` (visual + semantic).
 *
 * @req SR-DSN-TOUR-002
 */
import { Play, Pause, ChevronLeft, ChevronRight, X, Compass } from 'lucide-vue-next'

import type { RocketHotspot } from '@/composables/useRocketHotspots'
import type { GuidedTourState } from '@/composables/useGuidedTour'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

const props = defineProps<{
  /** Live composable state — drives reactivity in this view. */
  tour: GuidedTourState
  /** Hotspot playlist — used for dot count + click-to-jump titles. */
  hotspots: RocketHotspot[]
}>()
</script>

<template>
  <div
    class="absolute right-6 top-6 z-10 select-none"
    data-testid="guided-tour-controls"
  >
    <!-- ── INACTIVE: single "Start Tour" CTA ─────────────────────── -->
    <button
      v-if="!props.tour.isActive.value"
      type="button"
      data-testid="guided-tour-start"
      class="inline-flex items-center gap-2 rounded-md border border-accent/50 bg-accent/[0.08] px-4 py-2 text-2xs uppercase tracking-wider text-accent shadow-lg backdrop-blur-md transition hover:bg-accent/[0.16] focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
      :disabled="props.hotspots.length === 0"
      :aria-disabled="props.hotspots.length === 0"
      :aria-label="t('tourControls.startAria')"
      @click="props.tour.start()"
    >
      <Compass
        :size="14"
        :stroke-width="1.8"
      />
      <span>{{ t('tourControls.startTour') }}</span>
      <span
        v-if="props.hotspots.length > 0"
        class="font-mono tabular-nums opacity-70"
      >({{ props.hotspots.length }})</span>
    </button>

    <!-- ── ACTIVE: full control bar + progress dots ──────────────── -->
    <div
      v-else
      class="rounded-lg border border-line bg-graphite-deeper/85 px-4 py-3 shadow-2xl backdrop-blur-md"
      data-testid="guided-tour-active-bar"
    >
      <!-- Top row — Prev / Step counter / Next / Pause / Stop. -->
      <div class="flex items-center gap-1.5">
        <button
          type="button"
          data-testid="guided-tour-prev"
          class="rounded-md p-1.5 text-text-secondary transition hover:bg-graphite-surface/60 hover:text-text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:cursor-not-allowed disabled:opacity-30"
          :disabled="!props.tour.hasPrev.value"
          :aria-disabled="!props.tour.hasPrev.value"
          :aria-label="t('guidedTour.prevAria')"
          @click="props.tour.prev()"
        >
          <ChevronLeft
            :size="16"
            :stroke-width="1.8"
          />
        </button>

        <div
          class="px-2 font-mono text-2xs tabular-nums text-text-primary"
          data-testid="guided-tour-progress-label"
        >
          {{ props.tour.progressLabel.value }}
        </div>

        <button
          type="button"
          data-testid="guided-tour-next"
          class="rounded-md p-1.5 text-text-secondary transition hover:bg-graphite-surface/60 hover:text-text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:cursor-not-allowed disabled:opacity-30"
          :disabled="!props.tour.hasNext.value"
          :aria-disabled="!props.tour.hasNext.value"
          :aria-label="t('guidedTour.nextAria')"
          @click="props.tour.next()"
        >
          <ChevronRight
            :size="16"
            :stroke-width="1.8"
          />
        </button>

        <!-- Divider -->
        <div
          class="mx-1 h-4 w-px bg-line"
          aria-hidden="true"
        />

        <button
          type="button"
          data-testid="guided-tour-toggle-play"
          class="inline-flex items-center gap-1 rounded-md px-2 py-1 text-2xs text-text-secondary transition hover:bg-graphite-surface/60 hover:text-text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
          :aria-label="props.tour.isAutoplaying.value ? t('tourControls.pauseAria') : t('tourControls.resumeAria')"
          @click="props.tour.togglePlay()"
        >
          <Pause
            v-if="props.tour.isAutoplaying.value"
            :size="12"
            :stroke-width="1.8"
          />
          <Play
            v-else
            :size="12"
            :stroke-width="1.8"
          />
          <span>{{ props.tour.isAutoplaying.value ? t('tourControls.pause') : t('tourControls.play') }}</span>
        </button>

        <button
          type="button"
          data-testid="guided-tour-stop"
          class="ml-1 rounded-md p-1.5 text-text-secondary transition hover:bg-danger/[0.15] hover:text-danger focus:outline-none focus-visible:ring-2 focus-visible:ring-danger/60"
          :aria-label="t('guidedTour.exitAria')"
          @click="props.tour.stop()"
        >
          <X
            :size="14"
            :stroke-width="1.8"
          />
        </button>
      </div>

      <!-- Progress dots — clickable, one per stop. -->
      <div
        class="mt-2.5 flex items-center justify-center gap-1.5"
        data-testid="guided-tour-progress-dots"
      >
        <button
          v-for="(stop, idx) in props.hotspots"
          :key="stop.id"
          type="button"
          :data-testid="`guided-tour-dot-${idx}`"
          class="h-1.5 rounded-full transition-all focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
          :class="
            idx === props.tour.currentIndex.value
              ? 'w-6 bg-accent'
              : idx < props.tour.currentIndex.value
                ? 'w-1.5 bg-text-muted/60 hover:bg-text-secondary'
                : 'w-1.5 bg-text-muted/30 hover:bg-text-muted/70'
          "
          :aria-label="t('tourControls.jumpAria', { n: idx + 1, total: props.hotspots.length, title: stop.title })"
          @click="props.tour.goTo(idx)"
        />
      </div>
    </div>
  </div>
</template>
