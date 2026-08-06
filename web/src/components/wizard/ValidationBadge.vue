<!--
  R3.2 — Validation badge for a single field.

  Inspects `errors` for any entry whose `path` matches `fieldPath`,
  then renders a coloured icon + tooltip. When `errors` is empty
  for the field the badge falls back to a green check.

  @req SR-SCHEMA-002 SR-SCHEMA-003 SR-SCHEMA-004
-->
<script setup lang="ts">
import { computed } from 'vue'

import type { ValidationError } from '../../api/rocketsV2'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

interface Props {
  /** Dotted path of the field this badge represents. */
  fieldPath: string
  /** Full error list from the most recent validation response. */
  errors: ValidationError[]
  /** When true, suppress the green ✓ for clean fields (used inline). */
  hideOnPass?: boolean
}

const props = withDefaults(defineProps<Props>(), { hideOnPass: false })

const matched = computed<ValidationError[]>(() =>
  props.errors.filter((e) => {
    if (e.path === props.fieldPath) return true
    // Also match when the user-supplied path is a parent of the error
    // path, e.g. fieldPath='geometry' should pick up 'geometry.diameter_m'.
    return e.path.startsWith(`${props.fieldPath}.`) ||
            e.path.startsWith(`${props.fieldPath}[`)
  }),
)

const hasError = computed(() => matched.value.length > 0)

const tooltip = computed(() => {
  if (!hasError.value) return t('validationBadge.valid')
  return matched.value
    .map((e) => `${e.path}: ${e.message}`)
    .join('\n')
})
</script>

<template>
  <span
    v-if="hasError"
    class="validation-badge validation-badge--error"
    role="status"
    :title="tooltip"
    :aria-label="t('validationBadge.errorAria', { n: matched.length })"
  >
    <span aria-hidden="true">✗</span>
    <span class="ml-1 text-[10px] font-medium tabular-nums">
      {{ matched.length }}
    </span>
  </span>

  <span
    v-else-if="!props.hideOnPass"
    class="validation-badge validation-badge--ok"
    role="status"
    :title="tooltip"
    :aria-label="t('validationBadge.validAria')"
  >
    <span aria-hidden="true">✓</span>
  </span>
</template>

<style scoped>
.validation-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 1rem;
  height: 1rem;
  padding: 0 0.25rem;
  border-radius: 999px;
  font-size: 0.7rem;
  line-height: 1;
}
.validation-badge--ok {
  background-color: rgba(16, 185, 129, 0.15);
  color: rgb(6, 95, 70);
}
.validation-badge--error {
  background-color: rgba(220, 38, 38, 0.15);
  color: rgb(127, 29, 29);
}
</style>
