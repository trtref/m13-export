<script setup lang="ts">
/**
 * `RocketHotspotDrawer` — right-aligned slide-in panel that surfaces the
 * selected `RocketHotspot`'s title + detail + raw anchor offset.
 *
 * Stateless: receives `hotspot` (or `null`) as a prop and emits `close`
 * when the user clicks the dismiss button. The parent owns the active
 * hotspot ref so the drawer can be driven from the overlay's
 * `hotspot-click` event without bouncing through a global store (this is
 * deliberately a UX/Rule-#1 design-only slice — no backend, no
 * persistence, no SR data flow).
 *
 * Transition: 300 ms ease-out slide on entry, 200 ms ease-in slide on
 * exit. `translate-x-full` ↔ `translate-x-0` keeps the panel mounted in
 * the layout, and the Vue `<Transition>` wraps the v-if so unmount-on-
 * close still triggers the leave animation.
 *
 * @req SR-PRODPAGE-005
 */
import { X } from 'lucide-vue-next'

import { useI18n } from '@/i18n/useI18n'
import type { RocketHotspot } from '@/composables/useRocketHotspots'

const { t } = useI18n()

defineProps<{ hotspot: RocketHotspot | null }>()
defineEmits<{ (e: 'close'): void }>()
</script>

<template>
  <Transition
    enter-active-class="transition-transform duration-300 ease-out"
    enter-from-class="translate-x-full"
    enter-to-class="translate-x-0"
    leave-active-class="transition-transform duration-200 ease-in"
    leave-from-class="translate-x-0"
    leave-to-class="translate-x-full"
  >
    <aside
      v-if="hotspot"
      data-testid="rocket-hotspot-drawer"
      class="fixed right-0 top-0 z-50 h-full w-96 border-l border-line bg-graphite-deeper/95 p-6 shadow-2xl backdrop-blur-sm"
    >
      <header class="flex items-start justify-between gap-3">
        <div>
          <div class="text-2xs uppercase tracking-wider text-accent">
            {{ t('hotspotDrawer.feature') }}
          </div>
          <h3
            data-testid="rocket-hotspot-drawer-title"
            class="mt-1 font-display text-xl font-medium text-text-primary"
          >
            {{ hotspot.title }}
          </h3>
        </div>
        <button
          data-testid="rocket-hotspot-drawer-close"
          class="rounded p-1 text-text-muted hover:bg-graphite-surface hover:text-text-primary"
          type="button"
          :aria-label="t('hotspotDrawer.close')"
          @click="$emit('close')"
        >
          <X :size="20" :stroke-width="1.5" />
        </button>
      </header>

      <p
        data-testid="rocket-hotspot-drawer-detail"
        class="mt-6 text-sm leading-relaxed text-text-secondary"
      >
        {{ hotspot.detail }}
      </p>

      <div
        data-testid="rocket-hotspot-drawer-anchor"
        class="mt-6 rounded-md border border-line bg-graphite-surface/40 p-3"
      >
        <div class="text-2xs text-text-muted">{{ t('hotspotDrawer.anchor') }}</div>
        <div class="mt-1 font-mono text-2xs text-text-secondary">
          {{ t('hotspotDrawer.axialOffset', { m: hotspot.anchorAxialOffset_m.toFixed(3) }) }}
        </div>
        <div class="mt-0.5 font-mono text-2xs text-text-secondary">
          id: <span class="text-text-primary">{{ hotspot.id }}</span>
        </div>
      </div>
    </aside>
  </Transition>
</template>
