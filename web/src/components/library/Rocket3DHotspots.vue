<script setup lang="ts">
/**
 * `Rocket3DHotspots` — DOM overlay that renders every `RocketHotspot`
 * as a clickable dot positioned via the parent viewer's live camera.
 *
 * Mounts a transparent absolute layer on top of an existing 3D rocket
 * canvas (e.g. `RocketComposer.vue`'s output). For every hotspot in the
 * `hotspots` prop, the overlay projects the world-space anchor through
 * the live `PerspectiveCamera` every animation frame and updates the
 * badge's CSS `left` / `top` so the dot tracks the rocket as the user
 * orbits the camera, zooms, or the rocket auto-rotates.
 *
 * Wiring contract (matches `RocketComposer.vue`'s `defineExpose`):
 *
 *   - `getCamera()`  → live `PerspectiveCamera` or `null` while the
 *                      parent viewer is still mounting.
 *   - `getCanvas()`  → live `HTMLCanvasElement` or `null` while the
 *                      parent viewer is still mounting.
 *
 * Both callbacks return null-safely so this overlay can mount before
 * the parent viewer's `onMounted` finishes.
 *
 * Visibility caveat — current implementation:
 *
 *   `v.z < 1.0` only filters hotspots BEHIND the camera. Full
 *   mesh-raycasting occlusion (so hotspots whose anchor sits BEHIND
 *   the rocket body are also hidden) is deferred to a follow-up
 *   session. Today, a dot on the "back" side of the rocket stays
 *   visible — it just sits at the same screen pixel as the front
 *   dot. This is acceptable for the initial product page because the
 *   five canonical hotspots are spread along the rocket axis (not on
 *   opposite faces), so they rarely overlap.
 *
 * @req SR-PRODPAGE-005
 */
import { onBeforeUnmount, onMounted, ref } from 'vue'
import type { PerspectiveCamera } from 'three'

import {
  projectHotspots,
  type HotspotScreenPosition,
  type RocketHotspot,
} from '@/composables/useRocketHotspots'

const props = defineProps<{
  hotspots: RocketHotspot[]
  /** Returns the camera, or null while the parent viewer is still mounting. */
  getCamera: () => PerspectiveCamera | null
  /** Returns the canvas element so we can map NDC → pixels. */
  getCanvas: () => HTMLCanvasElement | null
}>()

const emit = defineEmits<{
  (e: 'hotspot-click', hotspot: RocketHotspot): void
}>()

const screenPositions = ref<Record<string, HotspotScreenPosition>>({})

let raf = 0
function updatePositions(): void {
  raf = requestAnimationFrame(updatePositions)
  screenPositions.value = projectHotspots(
    props.hotspots,
    props.getCamera(),
    props.getCanvas(),
  )
}

onMounted(() => {
  raf = requestAnimationFrame(updatePositions)
})

onBeforeUnmount(() => {
  cancelAnimationFrame(raf)
})

/**
 * J-R7.11.3 Phase D — Hotspot kind discriminator for per-stage and
 * separation dots. Returns one of {'default'|'stage'|'separation'}
 * so the template can pick a distinct colour for each kind without
 * leaking class-name strings into the composable.
 *
 *   - 'separation' (yellow): interstage joints — clicking surfaces
 *     the per-stage `separation_mode` + trigger value so the operator
 *     can verify the staging sequence visually.
 *   - 'stage' (cyan): per-stage motor dot — clicking surfaces the
 *     stage's mass / propellant / burn / Isp summary.
 *   - 'default' (accent): canonical nose / avionics / motor / fins /
 *     canards dots (the original 5).
 */
function hotspotKind(id: string): 'default' | 'stage' | 'separation' {
  if (id.startsWith('separation:')) return 'separation'
  if (id.startsWith('stage:')) return 'stage'
  return 'default'
}
</script>

<template>
  <div
    class="pointer-events-none absolute inset-0"
    data-testid="rocket-3d-hotspots"
  >
    <button
      v-for="hs in hotspots"
      v-show="screenPositions[hs.id]?.visible !== false"
      :key="hs.id"
      class="pointer-events-auto absolute -translate-x-1/2 -translate-y-1/2 transition-all duration-200 focus:outline-none focus-visible:ring-2"
      :class="{
        'focus-visible:ring-accent/60': hotspotKind(hs.id) === 'default',
        'focus-visible:ring-cyan-400/60': hotspotKind(hs.id) === 'stage',
        'focus-visible:ring-yellow-400/60': hotspotKind(hs.id) === 'separation',
      }"
      :style="{
        left: (screenPositions[hs.id]?.x ?? 0) + 'px',
        top: (screenPositions[hs.id]?.y ?? 0) + 'px',
      }"
      :data-testid="`rocket-3d-hotspot-${hs.id}`"
      :data-hotspot-kind="hotspotKind(hs.id)"
      :title="hs.title"
      type="button"
      @click="emit('hotspot-click', hs)"
    >
      <!-- Default (accent), stage (cyan), and separation (yellow) renderers -->
      <template v-if="hotspotKind(hs.id) === 'separation'">
        <span class="block h-3 w-3 rounded-full bg-yellow-400 ring-4 ring-yellow-400/15 hover:ring-yellow-400/40" />
        <span
          class="absolute left-1/2 top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 animate-ping rounded-full bg-yellow-400 opacity-50"
        />
      </template>
      <template v-else-if="hotspotKind(hs.id) === 'stage'">
        <span class="block h-3 w-3 rounded-full bg-cyan-400 ring-4 ring-cyan-400/15 hover:ring-cyan-400/40" />
        <span
          class="absolute left-1/2 top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 animate-ping rounded-full bg-cyan-400 opacity-50"
        />
      </template>
      <template v-else>
        <span class="block h-3 w-3 rounded-full bg-accent ring-4 ring-accent/15 hover:ring-accent/40" />
        <span
          class="absolute left-1/2 top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 animate-ping rounded-full bg-accent opacity-50"
        />
      </template>
    </button>
  </div>
</template>
