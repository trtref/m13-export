<!--
  R-PBR.A.2 — Graphics settings panel.

  Operator-facing controls for the visual quality of the 3D scene:
    - Quality preset radio (ultra / high / medium / low)
    - HDR environment selector (studio / outdoor / space / room)
    - Live diagnostics (active passes, GPU vendor, dpr)

  All state is read from `useGraphicsSettings()` — no local copies. The
  panel is a pure controller: it never decides "valid" or "best" itself,
  the composable does (Backend-First / single source of truth).

  @req SR-UX-052  (CSS-only motion budget)
  @req SR-UX-055  (visual additions opt-in via settings)
-->
<script setup lang="ts">
import { computed, ref } from 'vue'

import {
  QUALITY_FEATURES,
  QUALITY_PRESETS,
  useGraphicsSettings,
  type GraphicsQuality,
} from '../../composables/useGraphicsSettings'
import {
  listEnvironmentPresets,
  type EnvironmentPreset,
} from '../../lib/three/lighting/hdrEnvironments'
import { t } from '@/i18n/useI18n'

interface Props {
  /** Currently active environment preset (mirrors UI selection). */
  environment?: EnvironmentPreset
  /** Render as compact list rather than expanded card. */
  compact?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  environment: 'studio',
  compact: false,
})

const emit = defineEmits<{
  (e: 'update:environment', preset: EnvironmentPreset): void
  (e: 'update:quality', quality: GraphicsQuality): void
}>()

const settings = useGraphicsSettings()

// Local mirror of the environment selection (uncontrolled if parent omits prop).
const selectedEnv = ref<EnvironmentPreset>(props.environment)

const qualityLabel = computed<Record<GraphicsQuality, string>>(() => ({
  ultra: t('gfxSettings.qUltra'),
  high: t('gfxSettings.qHigh'),
  medium: t('gfxSettings.qMedium'),
  low: t('gfxSettings.qLow'),
}))

const envLabel = computed<Record<EnvironmentPreset, string>>(() => ({
  studio: t('gfxSettings.envStudio'),
  outdoor: t('gfxSettings.envOutdoor'),
  space: t('gfxSettings.envSpace'),
  room: t('gfxSettings.envRoom'),
}))

const activePasses = computed<string[]>(() => {
  const f = QUALITY_FEATURES[settings.quality.value]
  const out: string[] = ['RenderPass']
  if (f.ssao) out.push('SSAO')
  if (f.aces) out.push('ACES tone map')
  if (f.bloom) out.push('Bloom')
  out.push('Output')
  return out
})

const gpuDiag = computed(() => {
  if (typeof window === 'undefined') return { vendor: 'unknown', webgl2: false, webgpu: false, dpr: 1 }
  const webgpu = 'gpu' in navigator
  let vendor = 'unknown'
  let webgl2 = false
  try {
    const canvas = document.createElement('canvas')
    const gl = canvas.getContext('webgl2') ?? canvas.getContext('webgl')
    if (gl) {
      webgl2 = (typeof WebGL2RenderingContext !== 'undefined') &&
        (gl instanceof WebGL2RenderingContext)
      const ext = gl.getExtension('WEBGL_debug_renderer_info')
      if (ext) {
        vendor = String(gl.getParameter(ext.UNMASKED_VENDOR_WEBGL) ?? 'unknown')
      }
    }
  } catch {
    /* fallback values stay */
  }
  return {
    vendor,
    webgl2,
    webgpu,
    dpr: typeof window.devicePixelRatio === 'number'
      ? Math.round(window.devicePixelRatio * 10) / 10
      : 1,
  }
})

function pickQuality(q: GraphicsQuality): void {
  settings.setQuality(q)
  emit('update:quality', q)
}

function pickEnv(env: EnvironmentPreset): void {
  selectedEnv.value = env
  emit('update:environment', env)
}

function reset(): void {
  settings.reset()
  emit('update:quality', settings.quality.value)
}
</script>

<template>
  <section
    :class="[
      'gfx-panel rounded-lg border border-zinc-200 bg-white shadow-sm dark:border-zinc-700 dark:bg-zinc-900',
      props.compact ? 'p-3 text-xs' : 'p-4 text-sm',
    ]"
    :aria-label="t('gfxSettings.aria')"
  >
    <header class="mb-3 flex items-baseline justify-between gap-2">
      <h2 class="font-semibold">{{ t('gfxSettings.title') }}</h2>
      <button
        type="button"
        class="rounded border border-zinc-300 px-2 py-0.5 text-xs hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800"
        :title="t('gfxSettings.autoDetectTitle')"
        @click="reset"
      >
        {{ t('gfxSettings.autoDetect') }}
      </button>
    </header>

    <!--
      Quality preset picker (R-PBR.A.2 / A18-P0 follow-up, 2026-06-02).
      A18 audit flagged this as the GraphicsSettingsPanel radio gap (Rule #31
      category 7 / WCAG 4.1.2 Name, Role, Value): the four <button>s were
      mutually-exclusive presets but used `aria-pressed` (toggle-button
      pattern), so an assistive-tech operator could not tell the group was a
      radio set. Mirror the canonical wizard selector pattern (Rule #23):
      `role="radiogroup"` on
      the container + per-option `role="radio"` + `aria-checked`, named by the
      visible "Quality" heading via aria-labelledby.
    -->
    <fieldset class="mb-4">
      <legend
        id="gfx-quality-legend"
        class="mb-2 block text-[11px] uppercase tracking-wide text-zinc-500"
      >
        {{ t('gfxSettings.quality') }}
      </legend>
      <div
        class="flex flex-wrap gap-2"
        role="radiogroup"
        aria-labelledby="gfx-quality-legend"
        data-testid="gfx-quality-radiogroup"
      >
        <button
          v-for="q in QUALITY_PRESETS"
          :key="q"
          type="button"
          role="radio"
          :aria-checked="settings.quality.value === q"
          :data-testid="`gfx-quality-${q}`"
          :class="[
            'rounded border px-3 py-1 text-sm transition',
            settings.quality.value === q
              ? 'border-sky-500 bg-sky-50 font-medium text-sky-800 dark:bg-sky-900/40 dark:text-sky-200'
              : 'border-zinc-300 hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800',
          ]"
          @click="pickQuality(q)"
        >
          {{ qualityLabel[q] }}
        </button>
      </div>
    </fieldset>

    <!-- Environment -->
    <fieldset class="mb-4">
      <legend class="mb-2 block text-[11px] uppercase tracking-wide text-zinc-500">
        {{ t('gfxSettings.environment') }}
      </legend>
      <div class="flex flex-col gap-1">
        <label
          v-for="env in listEnvironmentPresets()"
          :key="env"
          class="flex items-center gap-2 rounded px-1 py-0.5 hover:bg-zinc-50 dark:hover:bg-zinc-800"
        >
          <input
            type="radio"
            name="gfx-env"
            :value="env"
            :checked="selectedEnv === env"
            @change="pickEnv(env)"
            class="accent-sky-500"
          />
          <span>{{ envLabel[env] }}</span>
        </label>
      </div>
    </fieldset>

    <!-- Diagnostics -->
    <fieldset>
      <legend class="mb-2 block text-[11px] uppercase tracking-wide text-zinc-500">
        {{ t('gfxSettings.diagnostics') }}
      </legend>
      <dl class="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[11px]">
        <dt class="text-zinc-500">{{ t('gfxSettings.gpuVendor') }}</dt>
        <dd class="truncate font-mono">{{ gpuDiag.vendor }}</dd>
        <dt class="text-zinc-500">WebGL2</dt>
        <dd class="font-mono">{{ gpuDiag.webgl2 ? '✓' : '✗' }}</dd>
        <dt class="text-zinc-500">WebGPU</dt>
        <dd class="font-mono">{{ gpuDiag.webgpu ? '✓' : '✗' }}</dd>
        <dt class="text-zinc-500">DPR</dt>
        <dd class="font-mono">{{ t('gfxSettings.dprValue', { dpr: gpuDiag.dpr, max: settings.features.value.maxDpr }) }}</dd>
        <dt class="text-zinc-500">{{ t('gfxSettings.activePasses') }}</dt>
        <dd class="font-mono">{{ activePasses.join(' → ') }}</dd>
        <dt class="text-zinc-500">{{ t('gfxSettings.hdrEnabled') }}</dt>
        <dd class="font-mono">{{ settings.features.value.hdr ? '✓' : '✗' }}</dd>
      </dl>
    </fieldset>
  </section>
</template>
