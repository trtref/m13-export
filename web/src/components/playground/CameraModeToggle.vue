<script setup lang="ts">
/**
 * R4.5.4 — CameraModeToggle
 *
 * Camera segmented toggle for the Cinema viewer:
 * Follow / Close / Fins / Director / Flyby / Chase / Ground / Target / Free. The component is a thin emitter;
 * the parent (Page44Cinema) owns the active mode and applies it via
 * ``cinemaCamera.applyCameraMode`` in the render tick.
 */
import {
  Clapperboard,
  Compass,
  Crosshair,
  MapPin,
  Move3d,
  Target,
  Video,
  ZoomIn,
} from "lucide-vue-next";

import { CAMERA_MODE_META, type CinemaCameraMode } from "./cinemaCamera";
import { useI18n } from "@/i18n/useI18n";

const { t } = useI18n();

interface Props {
  modelValue: CinemaCameraMode;
  compact?: boolean;
}

withDefaults(defineProps<Props>(), {
  compact: false,
});
defineEmits<(e: "update:modelValue", value: CinemaCameraMode) => void>();

const ICONS: Record<CinemaCameraMode, typeof Compass> = {
  follow: Compass,
  close: ZoomIn,
  fins: Move3d,
  director: Clapperboard,
  flyby: Video,
  chase: Crosshair,
  ground: MapPin,
  target: Target,
  free: Move3d,
};
</script>

<template>
  <div
    class="inline-flex max-w-[calc(100vw-2rem)] flex-wrap items-center gap-1 rounded-lg border border-white/10 bg-graphite/85 p-1 backdrop-blur-md"
    role="radiogroup"
    :aria-label="t('cameraToggle.aria')"
  >
    <button
      v-for="m in CAMERA_MODE_META"
      :key="m.id"
      type="button"
      role="radio"
      :aria-checked="modelValue === m.id"
      :title="m.description"
      class="flex items-center rounded-md text-2xs font-medium transition-colors"
      :class="[
        compact ? 'h-7 w-7 justify-center' : 'gap-1.5 px-2.5 py-1.5',
        modelValue === m.id
          ? 'bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40'
          : 'text-text-secondary hover:bg-white/5',
      ]"
      :aria-label="compact ? m.label : undefined"
      @click="$emit('update:modelValue', m.id)"
    >
      <component :is="ICONS[m.id]" :size="13" :stroke-width="2" />
      <span :class="compact ? 'sr-only' : ''">{{ m.label }}</span>
    </button>
  </div>
</template>
