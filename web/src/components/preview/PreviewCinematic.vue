<!--
  J-PMV Phase 5 -- cinematic stage shell for PreviewMultiView.

  This component owns the canvas frame, theater chrome, and overlay slots. The
  shared scene lifecycle lives beside it in usePreviewCinematicSceneLifecycle;
  Page44Cinema still owns the renderer-specific Three.js scene for now.
-->
<script setup lang="ts">
import { ref } from 'vue'
import { Maximize2, Minimize2 } from 'lucide-vue-next'

interface Props {
  theater: boolean
  expandLabel: string
  collapseLabel: string
  toggleable?: boolean
  /**
   * J-CINEMA-HYBRID — drop the opaque space backdrop so a real-world layer
   * placed BEHIND this component's transparent canvas (Cesium globe) shows
   * through. The canvas is raised above the backdrop layer so the rocket +
   * effects composite over the world.
   */
  transparentBg?: boolean
  /**
   * Whether the caller should allocate the optional renderer/effects layer.
   * The shell always exposes its stable DOM canvas because renderer-free asset
   * preparation (for example, exporting the authored vehicle GLB for Cesium)
   * must still run when this enhancement is disabled.
   */
  canvasActive?: boolean
  /**
   * Where the `#toolbar` slot (camera-mode toggle, etc.) is anchored. The
   * default top-right collides with a top-right charts/telemetry panel on the
   * Cinema page, so callers with such a panel pass `top-left` to keep the
   * camera controls clear of it.
   */
  toolbarAnchor?: 'top-right' | 'top-left'
}

const props = withDefaults(defineProps<Props>(), {
  toggleable: true,
  transparentBg: false,
  canvasActive: true,
  toolbarAnchor: 'top-right',
})
const emit = defineEmits<{
  (e: 'toggle-theater'): void
}>()

const canvasEl = ref<HTMLCanvasElement | null>(null)

function getCanvasElement(): HTMLCanvasElement | null {
  return canvasEl.value
}

defineExpose({ getCanvasElement })
</script>

<template>
  <section
    class="overflow-hidden transition-[border-color,box-shadow] duration-300"
    data-testid="preview-cinematic"
    :data-theater="props.theater ? 'true' : 'false'"
    :class="[
      props.theater
        ? 'absolute inset-0 z-20 rounded-none border-0 shadow-none'
        : 'relative rounded-lg border border-line',
      props.transparentBg ? '' : 'bg-graphite-deeper',
    ]"
    :style="
      props.transparentBg
        ? undefined
        : 'background: radial-gradient(ellipse 70% 60% at 50% 35%, rgba(79, 184, 214, 0.12), transparent 70%), #060708;'
    "
  >
    <!-- J-CINEMA-HYBRID — real-world backdrop layer (e.g. Cesium globe) renders
         BEHIND the transparent canvas via this slot. -->
    <slot name="worldBackdrop" />

    <canvas
      ref="canvasEl"
      class="block w-full"
      data-testid="preview-cinematic-canvas"
      :data-renderer-active="props.canvasActive ? 'true' : 'false'"
      :class="[
        props.theater ? 'h-full min-h-0' : 'h-[72vh] min-h-[460px]',
        props.transparentBg ? 'relative z-[1]' : '',
      ]"
    />

    <slot />

    <div
      class="pointer-events-auto absolute z-30 flex flex-col gap-2"
      :class="
        props.toolbarAnchor === 'top-left'
          ? 'left-3 top-14 items-start'
          : 'right-4 top-4 items-end'
      "
      data-testid="preview-cinematic-toolbar"
    >
      <button
        v-if="props.toggleable"
        type="button"
        class="grid h-8 w-8 place-items-center rounded-full border border-white/10 bg-graphite/85 text-text-secondary backdrop-blur-md transition-colors hover:text-text-primary"
        :aria-label="props.theater ? props.collapseLabel : props.expandLabel"
        :title="props.theater ? props.collapseLabel : props.expandLabel"
        data-action="toggle-theater"
        @click="emit('toggle-theater')"
      >
        <Minimize2
          v-if="props.theater"
          :size="14"
          :stroke-width="1.8"
        />
        <Maximize2
          v-else
          :size="14"
          :stroke-width="1.8"
        />
      </button>
      <slot name="toolbar" />
    </div>
  </section>
</template>
