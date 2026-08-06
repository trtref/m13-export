<script setup lang="ts">
/**
 * Per-stage WIP info banner for wizard pages.
 *
 * Replaces duplicated yellow warning banners across Pages 1.6, 1.7,
 * and 1.8 that inform the operator their per-stage edits are captured
 * in the draft but may not yet reach the simulator runtime.
 *
 * @req SR-DSN-REUSABILITY-001 Rule #23 — shared-helper-first
 */
defineProps<{
  show: boolean
  testId?: string
}>()
</script>

<template>
  <div
    v-if="show"
    class="rounded-md border border-yellow-500/30 bg-yellow-500/[0.06] px-3 py-2 text-2xs text-yellow-300"
    :data-testid="testId"
  >
    <slot />
  </div>
</template>
