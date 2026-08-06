<!--
  R3.2 — Rocket Wizard.

  Three-step UI consumer of the R3.1 endpoints:

      1. <TemplatePicker>     ← GET /api/templates
      2. <RocketSpecForm>     → POST /api/rockets/from_template (debounced)
      3. Review + download    ← spec from the latest validation response

  Backend-First (Rule #1): every keystroke that matters submits to
  the server. The UI never decides "valid" — it renders the verdict.

  @req SR-SCHEMA-001..008 + SR-AWARE-001
-->
<script setup lang="ts">
import { computed, ref } from 'vue'

import GraphicsSettingsPanel from '../components/graphics/GraphicsSettingsPanel.vue'
import RocketSpecForm from '../components/wizard/RocketSpecForm.vue'
import TemplatePicker from '../components/wizard/TemplatePicker.vue'
import { useRocketWizard } from '../composables/useRocketWizard'

const wizard = useRocketWizard({ debounceMs: 250 })
const downloadHref = ref<string | null>(null)
const downloadName = ref<string>('rocket_properties.yaml')

// Floating graphics-settings drawer (collapsed by default — opt-in per SR-UX-055).
const showGraphicsPanel = ref<boolean>(false)

function onPick(info: import('../api/rocketsV2').TemplateInfo): void {
  void wizard.pickTemplate(info)
}

function onChange(payload: { path: string; value: unknown }): void {
  wizard.setOverride(payload.path, payload.value)
}

const errorCount = computed(() => wizard.lastResponse.value?.error_count ?? 0)

function generateDownload(): void {
  const spec = wizard.spec.value
  if (spec === null) return
  const blob = new Blob([JSON.stringify(spec, null, 2)], {
    type: 'application/json',
  })
  if (downloadHref.value) URL.revokeObjectURL(downloadHref.value)
  downloadHref.value = URL.createObjectURL(blob)
  const id = (spec.meta as Record<string, unknown> | undefined)?.id ?? 'rocket'
  downloadName.value = `${String(id)}.json`
}
</script>

<template>
  <main class="mx-auto max-w-7xl space-y-6 p-6">
    <header class="flex items-center justify-between gap-4">
      <div>
        <h1 class="text-2xl font-bold">Rocket Designer (R3.2)</h1>
        <p class="text-sm text-zinc-500">
          UniversalSpec v2 wizard. Templates → live-validated overrides →
          download a server-validated spec.
        </p>
      </div>
      <button
        type="button"
        class="rounded border border-zinc-300 px-3 py-1 text-xs hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800"
        :aria-pressed="showGraphicsPanel"
        @click="showGraphicsPanel = !showGraphicsPanel"
      >
        ⚙ Graphics
      </button>
    </header>

    <!-- Floating graphics drawer (top-right, opt-in via SR-UX-055). -->
    <Transition
      enter-active-class="transition duration-150 ease-out"
      enter-from-class="opacity-0 -translate-y-2"
      enter-to-class="opacity-100 translate-y-0"
      leave-active-class="transition duration-100 ease-in"
      leave-from-class="opacity-100 translate-y-0"
      leave-to-class="opacity-0 -translate-y-2"
    >
      <div
        v-if="showGraphicsPanel"
        class="fixed right-6 top-24 z-30 w-80 max-w-[calc(100vw-3rem)]"
      >
        <GraphicsSettingsPanel compact />
      </div>
    </Transition>

    <!-- Step 1 -->
    <TemplatePicker
      :templates="wizard.templates.value"
      :loading="wizard.isLoadingTemplates.value"
      :selected-id="wizard.selectedTemplate.value?.template_id ?? null"
      @pick="onPick"
    />

    <!-- Errors banner (top-level) -->
    <div
      v-if="errorCount > 0"
      class="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-800"
      role="alert"
    >
      <strong>{{ errorCount }}</strong>
      validation error<span v-if="errorCount !== 1">s</span>
      from
      <code>POST /api/rockets/from_template</code>:
      <ul class="mt-2 list-disc space-y-1 pl-5">
        <li
          v-for="err in wizard.lastResponse.value?.errors ?? []"
          :key="`${err.path}::${err.message}`"
        >
          <span class="font-mono text-xs">{{ err.path }}</span>:
          {{ err.message }}
          <span class="ml-1 rounded bg-white/60 px-1 text-[10px] font-medium">
            {{ err.error_class }}
          </span>
        </li>
      </ul>
    </div>

    <div
      v-else-if="wizard.isValid.value"
      class="rounded-lg border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-800"
      role="status"
    >
      ✓ Spec validates. Server-derived fields auto-filled (ref_area_m2,
      root mass, RCS unit-norm).
    </div>

    <!-- Step 2 -->
    <RocketSpecForm
      :spec="wizard.spec.value"
      :errors="wizard.lastResponse.value?.errors ?? []"
      :loading="wizard.isValidating.value"
      @change="onChange"
    />

    <!-- Step 3: review + download -->
    <section
      class="rounded-lg border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-700 dark:bg-zinc-900"
      aria-label="Review and download"
    >
      <header class="mb-3 flex items-center justify-between">
        <h2 class="text-lg font-semibold">3 — Review &amp; download</h2>
        <span class="text-xs text-zinc-500">
          spec snapshot ({{ wizard.isValidating.value ? 'updating…' : 'live' }})
        </span>
      </header>

      <pre
        v-if="wizard.spec.value"
        class="max-h-72 overflow-auto rounded border border-zinc-200 bg-zinc-50 p-3 text-xs text-zinc-700 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
      >{{ JSON.stringify(wizard.spec.value, null, 2) }}</pre>

      <p
        v-else
        class="rounded border border-dashed border-zinc-300 p-4 text-center text-xs text-zinc-500"
      >
        Pick a template above to start.
      </p>

      <footer class="mt-3 flex items-center justify-end gap-3">
        <button
          type="button"
          class="rounded border border-zinc-300 px-3 py-1 text-sm hover:bg-zinc-50 disabled:cursor-not-allowed disabled:text-zinc-400"
          :disabled="wizard.spec.value === null"
          @click="generateDownload"
        >
          Generate JSON download
        </button>
        <a
          v-if="downloadHref"
          :href="downloadHref"
          :download="downloadName"
          class="rounded bg-sky-600 px-3 py-1 text-sm text-white hover:bg-sky-700"
        >
          Download {{ downloadName }}
        </a>
      </footer>
    </section>
  </main>
</template>
