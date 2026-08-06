<script setup lang="ts">
/**
 * `LauncherHotspots` — DOM overlay for the launcher 3D viewport.
 *
 * J-R7.21.18 — mirrors `Rocket3DHotspots.vue` for the launcher
 * subsystem. Renders every `LauncherHotspot` from `useLauncherHotspots`
 * as a clickable dot positioned via the parent viewer's live camera.
 * The overlay sits on top of `LauncherComposer.vue`'s canvas and uses
 * the composer's `getCamera()` + `getCanvas()` callbacks to project
 * world-space anchors to screen pixels every animation frame.
 *
 * Wiring contract (matches `LauncherComposer.vue`'s `defineExpose`):
 *
 *   - `getCamera()` → live `PerspectiveCamera` or `null` while the
 *                     parent viewer is still mounting.
 *   - `getCanvas()` → live `HTMLCanvasElement` or `null` while the
 *                     parent viewer is still mounting.
 *
 * Both callbacks return null-safely so this overlay can mount before
 * the parent viewer's `onMounted` finishes.
 *
 * Keyboard accessibility (J-R7.21.18 acceptance):
 *
 *   - Each dot is a real `<button>` (focusable + activates on Enter /
 *     Space natively).
 *   - Visible focus ring via `focus-visible:ring-2 focus-visible:ring-accent/60`.
 *   - `aria-label` includes the hotspot title so screen-readers announce
 *     "tube muzzle, button" rather than just "button".
 *   - Buttons participate in normal Tab order (no `tabindex="-1"`).
 *
 * Visibility caveat — same as `Rocket3DHotspots.vue` today:
 *
 *   The `v.z < 1.0` filter only hides anchors BEHIND the camera. Full
 *   raycasting occlusion (so a tip hotspot hidden behind the launcher
 *   body is also hidden) is deferred. For the 10 launcher archetypes
 *   the canonical 4 anchors are spread along the launcher axis or on
 *   well-separated faces, so overlap is rare in the default camera
 *   pose.
 *
 * @req SR-LAUNCH-3D-002
 */
import { onBeforeUnmount, onMounted, ref } from 'vue'
import type { PerspectiveCamera } from 'three'

import { projectHotspots, type HotspotScreenPosition } from '@/composables/useRocketHotspots'
import type { LauncherHotspot } from '@/composables/useLauncherHotspots'

const props = defineProps<{
  /**
   * The launcher hotspots to render. Pass an empty array (or omit
   * the overlay entirely) when no archetype is picked — the overlay
   * gracefully renders nothing.
   */
  hotspots: LauncherHotspot[]
  /** Returns the live camera (or null while the composer is mounting). */
  getCamera: () => PerspectiveCamera | null
  /** Returns the live canvas so we can map NDC → pixels. */
  getCanvas: () => HTMLCanvasElement | null
}>()

const emit = defineEmits<{
  (e: 'hotspot-click', hotspot: LauncherHotspot): void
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
 * Discriminate hotspot kind from the `id` prefix. The launcher anchor
 * table (`useLauncherHotspots.ts`) prefixes every id with the archetype
 * (`tube:muzzle`, `silo:bore_top`, etc.). The "rocket_attachment"
 * suffix is shared across all archetypes, so it gets a distinct colour
 * so the operator can quickly spot where the rocket sits.
 */
function hotspotKind(id: string): 'attachment' | 'default' {
  return id.endsWith(':rocket_attachment') ? 'attachment' : 'default'
}
</script>

<template>
  <div
    class="pointer-events-none absolute inset-0"
    data-testid="launcher-3d-hotspots"
  >
    <button
      v-for="hs in hotspots"
      v-show="screenPositions[hs.id]?.visible !== false"
      :key="hs.id"
      class="pointer-events-auto absolute -translate-x-1/2 -translate-y-1/2 transition-all duration-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-offset-1"
      :class="{
        'focus-visible:ring-accent/60': hotspotKind(hs.id) === 'default',
        'focus-visible:ring-cyan-400/60': hotspotKind(hs.id) === 'attachment',
      }"
      :style="{
        left: (screenPositions[hs.id]?.x ?? 0) + 'px',
        top: (screenPositions[hs.id]?.y ?? 0) + 'px',
      }"
      :data-testid="`launcher-3d-hotspot-${hs.id}`"
      :data-hotspot-kind="hotspotKind(hs.id)"
      :title="hs.title"
      :aria-label="`${hs.title} hotspot`"
      type="button"
      @click="emit('hotspot-click', hs)"
    >
      <template v-if="hotspotKind(hs.id) === 'attachment'">
        <span class="block h-2 w-2 rounded-full bg-cyan-300/90 shadow-[0_0_10px_rgba(34,211,238,0.45)] ring-2 ring-cyan-300/20 hover:ring-cyan-300/50" />
        <span
          class="absolute left-1/2 top-1/2 h-2 w-2 -translate-x-1/2 -translate-y-1/2 rounded-full border border-cyan-200/35"
        />
      </template>
      <template v-else>
        <span class="block h-2 w-2 rounded-full bg-accent/85 shadow-[0_0_10px_rgba(79,184,214,0.35)] ring-2 ring-accent/20 hover:ring-accent/50" />
        <span
          class="absolute left-1/2 top-1/2 h-2 w-2 -translate-x-1/2 -translate-y-1/2 rounded-full border border-accent/35"
        />
      </template>
    </button>
  </div>
</template>
