<!--
  R3.2 — Rocket spec form (overrides editor).

  Renders editable fields for the most-tweaked v2 properties:
  meta.id / meta.display_name, geometry.length_m / diameter_m,
  mass.mass_dry_kg / mass_propellant_kg.

  Every change pipes through `setOverride()` (deep-merged in the
  composable, debounce-validated in the backend). Validation badges
  per field reflect the latest server response — never local logic.

  @req SR-SCHEMA-001 SR-SCHEMA-002 SR-SCHEMA-003 SR-AWARE-001
-->
<script setup lang="ts">
import { computed } from 'vue'

import type { ValidationError } from '../../api/rocketsV2'
import { getByPath } from '../../api/rocketsV2'
import ValidationBadge from './ValidationBadge.vue'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

interface Props {
  /** Server-validated post-derived spec (the `spec` field from the response). */
  spec: Record<string, unknown> | null
  errors: ValidationError[]
  /** Suppresses inputs while the catalog is loading the first response. */
  loading?: boolean
}

const props = withDefaults(defineProps<Props>(), { loading: false })

const emit = defineEmits<{
  (event: 'change', payload: { path: string; value: unknown }): void
}>()

interface Field {
  path: string
  label: string
  unit?: string
  type: 'text' | 'number'
  step?: number
  min?: number
  max?: number
}

const META_FIELDS = computed<Field[]>(() => [
  { path: 'meta.id',           label: t('rocketSpecForm.fieldRocketId'),     type: 'text' },
  { path: 'meta.display_name', label: t('rocketSpecForm.fieldDisplayName'),  type: 'text' },
  { path: 'meta.family',       label: t('rocketSpecForm.fieldFamily'),       type: 'text' },
])

const GEOMETRY_FIELDS = computed<Field[]>(() => [
  { path: 'geometry.length_m',   label: t('rocketSpecForm.fieldLength'),   unit: 'm',  type: 'number', step: 0.01, min: 0 },
  { path: 'geometry.diameter_m', label: t('rocketSpecForm.fieldDiameter'), unit: 'm',  type: 'number', step: 0.001, min: 0 },
])

const MASS_FIELDS = computed<Field[]>(() => [
  { path: 'mass.mass_dry_kg',        label: t('rocketSpecForm.fieldDryMass'),  unit: 'kg', type: 'number', step: 0.1, min: 0 },
  { path: 'mass.mass_propellant_kg', label: t('rocketSpecForm.fieldPropMass'), unit: 'kg', type: 'number', step: 0.1, min: 0 },
])

function valueFor(field: Field): string {
  if (props.spec === null) return ''
  const v = getByPath(props.spec, field.path)
  if (v === undefined || v === null) return ''
  return String(v)
}

function onInput(field: Field, raw: string): void {
  if (field.type === 'number') {
    const n = Number.parseFloat(raw)
    emit('change', { path: field.path, value: Number.isNaN(n) ? null : n })
  } else {
    emit('change', { path: field.path, value: raw })
  }
}

const sectionDisabled = computed(() => props.spec === null || props.loading)
</script>

<template>
  <section
    class="rocket-spec-form rounded-lg border border-zinc-200 bg-white p-4 shadow-sm dark:border-zinc-700 dark:bg-zinc-900"
    :aria-label="t('rocketSpecForm.aria')"
  >
    <header class="mb-4">
      <h2 class="text-lg font-semibold">{{ t('rocketSpecForm.heading') }}</h2>
      <p class="text-xs text-zinc-500">
        {{ t('rocketSpecForm.blurbPre') }}
        <code>POST /api/rockets/from_template</code>.
      </p>
    </header>

    <fieldset
      :disabled="sectionDisabled"
      class="space-y-6"
    >
      <!-- Meta -->
      <div>
        <h3 class="mb-2 text-sm font-semibold uppercase tracking-wide text-zinc-500">
          {{ t('rocketSpecForm.sectionIdentity') }}
        </h3>
        <div class="grid grid-cols-1 gap-3 md:grid-cols-3">
          <label
            v-for="field in META_FIELDS"
            :key="field.path"
            class="block text-sm"
          >
            <span class="mb-1 flex items-center gap-1 text-xs uppercase tracking-wide text-zinc-500">
              {{ field.label }}
              <ValidationBadge :field-path="field.path" :errors="props.errors" hide-on-pass />
            </span>
            <input
              :type="field.type"
              :value="valueFor(field)"
              class="w-full rounded border border-zinc-300 px-2 py-1 font-mono text-sm dark:border-zinc-700 dark:bg-zinc-800"
              @input="onInput(field, ($event.target as HTMLInputElement).value)"
            />
          </label>
        </div>
      </div>

      <!-- Geometry -->
      <div>
        <h3 class="mb-2 text-sm font-semibold uppercase tracking-wide text-zinc-500">
          {{ t('rocketSpecForm.sectionGeometry') }}
        </h3>
        <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
          <label
            v-for="field in GEOMETRY_FIELDS"
            :key="field.path"
            class="block text-sm"
          >
            <span class="mb-1 flex items-center gap-1 text-xs uppercase tracking-wide text-zinc-500">
              {{ field.label }}
              <span v-if="field.unit" class="font-mono text-zinc-400">
                ({{ field.unit }})
              </span>
              <ValidationBadge :field-path="field.path" :errors="props.errors" hide-on-pass />
            </span>
            <input
              type="number"
              :value="valueFor(field)"
              :step="field.step"
              :min="field.min"
              :max="field.max"
              class="w-full rounded border border-zinc-300 px-2 py-1 font-mono text-sm dark:border-zinc-700 dark:bg-zinc-800"
              @input="onInput(field, ($event.target as HTMLInputElement).value)"
            />
          </label>
        </div>
      </div>

      <!-- Mass -->
      <div>
        <h3 class="mb-2 text-sm font-semibold uppercase tracking-wide text-zinc-500">
          {{ t('rocketSpecForm.sectionMass') }}
        </h3>
        <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
          <label
            v-for="field in MASS_FIELDS"
            :key="field.path"
            class="block text-sm"
          >
            <span class="mb-1 flex items-center gap-1 text-xs uppercase tracking-wide text-zinc-500">
              {{ field.label }}
              <span v-if="field.unit" class="font-mono text-zinc-400">
                ({{ field.unit }})
              </span>
              <ValidationBadge :field-path="field.path" :errors="props.errors" hide-on-pass />
            </span>
            <input
              type="number"
              :value="valueFor(field)"
              :step="field.step"
              :min="field.min"
              :max="field.max"
              class="w-full rounded border border-zinc-300 px-2 py-1 font-mono text-sm dark:border-zinc-700 dark:bg-zinc-800"
              @input="onInput(field, ($event.target as HTMLInputElement).value)"
            />
          </label>
        </div>
      </div>
    </fieldset>
  </section>
</template>
