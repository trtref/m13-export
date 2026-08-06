<script setup lang="ts">
/**
 * Reusable wizard page header: page number, title, description slot.
 *
 * Replaces 11 identical `<header class="space-y-3">` blocks across
 * Stage 1 wizard pages with a single component + props + slot.
 *
 * J-I18N.AR-EXPAND (2026-06-05) — the "Page X.Y" label localises via
 * `wizardChrome.pageLabel` ({page} placeholder). The title + body
 * stay as caller-provided props/slot so the caller's locale choice
 * (typically `t('stage1.pageXY.title')`) drives them — same flip
 * behaviour, callers own their own translations.
 *
 * @req SR-DSN-REUSABILITY-001 Rule #23 — shared-helper-first
 */
import { t } from '@/i18n/useI18n'

const props = withDefaults(defineProps<{
  page: string
  title: string
  descriptionClass?: string
}>(), {
  descriptionClass: 'max-w-md text-sm font-light leading-relaxed text-text-secondary',
})
</script>

<template>
  <header class="space-y-3">
    <div class="text-2xs text-text-tertiary">{{ t('wizardChrome.pageLabel', { page }) }}</div>
    <h2
      class="font-display font-light text-text-primary"
      style="font-size: clamp(1.6rem, 3vw, 2.25rem); line-height: 1.1; letter-spacing: -0.025em"
    >
      {{ title }}
    </h2>
    <p :class="props.descriptionClass">
      <slot />
    </p>
  </header>
</template>
