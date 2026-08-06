<script setup lang="ts">
/**
 * Generic horizontal tab bar — same look as the inline tabs in
 * ComplianceDashboardView so the studio fits the existing visual
 * language without forking a new design system.
 *
 * Emits via `update:active` (v-model:active) so the parent can keep the
 * active tab in URL / store state. Each tab entry is `{ id, label, icon? }`.
 */
import { computed } from 'vue'

export interface TabItem {
  id: string
  label: string
  icon?: string
}

const props = defineProps<{
  tabs: readonly TabItem[]
  active: string
  dataTest?: string
}>()

const emit = defineEmits<{
  (e: 'update:active', value: string): void
}>()

const testidRoot = computed(() => props.dataTest ?? 'tab-bar')

function select(id: string): void {
  if (id !== props.active) emit('update:active', id)
}
</script>

<template>
  <nav class="tab-bar" role="tablist" :data-test="testidRoot">
    <button
      v-for="tab in tabs"
      :key="tab.id"
      type="button"
      class="tab-bar__btn"
      :class="{ 'tab-bar__btn--active': active === tab.id }"
      role="tab"
      :aria-selected="active === tab.id"
      :data-test="`${testidRoot}-${tab.id}`"
      @click="select(tab.id)"
    >
      <span v-if="tab.icon" class="tab-bar__icon">{{ tab.icon }}</span>
      <span class="tab-bar__label">{{ tab.label }}</span>
    </button>
  </nav>
</template>

<style scoped>
.tab-bar {
  display: flex;
  gap: 4px;
  margin-bottom: 20px;
  border-bottom: 1px solid #e5e7eb;
  flex-wrap: wrap;
}
.tab-bar__btn {
  padding: 8px 16px;
  background: transparent;
  border: 0;
  border-bottom: 2px solid transparent;
  color: #6b7280;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.tab-bar__btn:hover {
  color: #374151;
}
.tab-bar__btn--active {
  color: #1f2937;
  border-bottom-color: #1f2937;
  font-weight: 600;
}
.tab-bar__icon {
  font-size: 12px;
  opacity: 0.7;
  font-family: 'JetBrains Mono', ui-monospace, monospace;
}
</style>
