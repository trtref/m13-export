<!--
  R3.2 — Template picker grid.

  Renders one card per stock template returned by `GET /api/templates`.
  Clicking a card emits `pick` with the full `TemplateInfo` payload —
  the parent wizard threads that into `useRocketWizard.pickTemplate()`.

  @req SR-SCHEMA-002 SR-AWARE-001  (consumer of `/api/templates`)
-->
<script setup lang="ts">
import type { TemplateInfo } from '../../api/rocketsV2'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

interface Props {
  templates: TemplateInfo[]
  selectedId?: string | null
  loading?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  selectedId: null,
  loading: false,
})

const emit = defineEmits<{
  (event: 'pick', info: TemplateInfo): void
}>()

function familyTone(family: string): string {
  if (family.startsWith('air_to_air'))     return 'border-sky-400 bg-sky-50'
  if (family.startsWith('surface_to_air')) return 'border-emerald-400 bg-emerald-50'
  if (family.includes('ballistic'))        return 'border-purple-400 bg-purple-50'
  return 'border-zinc-300 bg-zinc-50'
}
</script>

<template>
  <section
    class="template-picker"
    :aria-label="t('templatePicker.aria')"
  >
    <header class="mb-3 flex items-center justify-between">
      <h2 class="text-lg font-semibold">{{ t('templatePicker.heading') }}</h2>
      <span v-if="props.loading" class="text-xs text-zinc-500">
        {{ t('templatePicker.loading') }}
      </span>
    </header>

    <ul
      class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4"
      role="list"
    >
      <li
        v-for="info in props.templates"
        :key="info.template_id"
      >
        <button
          type="button"
          :class="[
            'w-full h-full rounded-lg border-2 p-4 text-left transition shadow-sm hover:shadow-md',
            familyTone(info.family),
            props.selectedId === info.template_id
              ? 'ring-2 ring-sky-500'
              : 'opacity-90 hover:opacity-100',
          ]"
          @click="emit('pick', info)"
        >
          <div class="mb-1 flex items-baseline justify-between gap-2">
            <h3 class="text-sm font-semibold text-zinc-800">
              {{ info.display_name }}
            </h3>
            <span
              class="rounded bg-white/70 px-2 py-0.5 font-mono text-[10px] text-zinc-500"
            >
              {{ info.template_id }}
            </span>
          </div>
          <p class="mt-2 text-xs leading-relaxed text-zinc-700">
            {{ info.description || '—' }}
          </p>
          <p class="mt-3 font-mono text-[10px] text-zinc-500">
            {{ t('templatePicker.familyPrefix', { x: info.family }) }}
          </p>
        </button>
      </li>

      <li
        v-if="!props.templates.length && !props.loading"
        class="col-span-full rounded border border-dashed border-zinc-300 p-6 text-center text-sm text-zinc-500"
      >
        {{ t('templatePicker.none') }} <code>data/templates/</code>.
      </li>
    </ul>
  </section>
</template>
