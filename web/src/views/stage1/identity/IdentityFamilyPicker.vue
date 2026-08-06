<script setup lang="ts">
/**
 * Stage 1.0 Identity - broad vehicle class picker.
 *
 * The page intentionally exposes only the four high-level display
 * groups (Tactical / Interceptor / Cruise / Glide). The old detailed
 * canonical-family refinement select was removed on 2026-07-03: a
 * manual authoring session should not relabel physical data with
 * fine-grained catalog taxonomy from this page.
 */
import { computed, inject, type Ref } from 'vue'
import { Plane, Shield, Spline, Target } from 'lucide-vue-next'

import { useVehicleStore } from '@/stores/useVehicleStore'
import {
  DISPLAY_GROUPS,
  FAMILY_META,
  GROUP_META,
  type DisplayGroup,
  type VehicleFamily,
} from '@/types/vehicle'
import { t } from '@/i18n/useI18n'

const GROUP_ICONS: Record<DisplayGroup, unknown> = {
  tactical: Target,
  interceptor: Shield,
  cruise: Plane,
  glide: Spline,
}

const vehicle = useVehicleStore()
const isSigned = inject<Ref<boolean>>(
  'wizardSigned',
  computed(() => false),
)

const groups = DISPLAY_GROUPS.map((id) => GROUP_META[id])

const currentGroup = computed<DisplayGroup | null>(() => {
  const family = vehicle.draft.family as VehicleFamily | null
  return family ? FAMILY_META[family].displayGroup : null
})

function groupLabel(id: DisplayGroup, fallback: string): string {
  const key = `identity.group${id.charAt(0).toUpperCase()}${id.slice(1)}`
  const tr = t(key)
  return tr === key ? fallback : tr
}

function groupDescription(id: DisplayGroup, fallback: string): string {
  const key = `identity.group${id.charAt(0).toUpperCase()}${id.slice(1)}Desc`
  const tr = t(key)
  return tr === key ? fallback : tr
}

function setGroup(group: DisplayGroup): void {
  if (isSigned.value) return
  const currentFamily = vehicle.draft.family as VehicleFamily | null
  if (currentFamily && FAMILY_META[currentFamily].displayGroup === group) return
  const groupDefault = GROUP_META[group].defaultFamily
  vehicle.update({ family: groupDefault })
}
</script>

<template>
  <section class="space-y-3" data-testid="family-section">
    <div class="text-3xs font-medium uppercase tracking-wide text-text-secondary">
      {{ t('identity.familyLabel') }}
    </div>


      <ul class="grid grid-cols-1 gap-2 sm:grid-cols-2 sm:auto-rows-fr">
        <li v-for="g in groups" :key="g.id" class="min-w-0">
          <button
            type="button"
            class="group h-full min-h-[4.75rem] w-full rounded-lg border px-4 py-3.5 text-start shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.30)] transition-all duration-200 disabled:cursor-not-allowed"
            :class="
              currentGroup === g.id
                ? 'border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.45),0_0_28px_rgba(79,184,214,0.22)]'
                : 'border-line bg-gradient-to-b from-graphite-elevated/60 to-graphite-surface/20 hover:border-text-muted/60 hover:from-graphite-elevated/80 hover:to-graphite-surface/40'
            "
            :disabled="isSigned"
            :data-testid="`family-group-${g.id}`"
            @click="setGroup(g.id)"
          >
            <div class="flex items-start gap-3">
              <span
                class="grid h-10 w-10 shrink-0 place-items-center rounded-md bg-graphite-deeper ring-1 ring-line"
                :class="
                  currentGroup === g.id
                    ? 'text-accent ring-accent/40'
                    : 'text-text-secondary'
                "
                :data-testid="`family-group-${g.id}-icon`"
              >
                <component :is="GROUP_ICONS[g.id]" :size="20" :stroke-width="1.75" />
              </span>
              <div class="min-w-0 flex-1">
                <div
                  class="font-display text-sm font-medium"
                  :class="currentGroup === g.id ? 'text-accent' : 'text-text-primary'"
                >
                  {{ groupLabel(g.id, g.label) }}
                </div>
                <div class="mt-0.5 text-2xs leading-relaxed text-text-secondary">
                  {{ groupDescription(g.id, g.description) }}
                </div>
              </div>
            </div>
          </button>
        </li>
      </ul>

  </section>
</template>
