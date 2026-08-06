<script setup lang="ts">
/**
 * Generic card-picker grid: selectable icon + title + hint cards.
 *
 * Replaces 4+ duplicated `<ul class="grid ...">` card-selection
 * patterns across Stage 1 wizard pages (family, mission class, aero
 * presets, stabilization mode, ablation material).
 *
 * @req SR-DSN-REUSABILITY-001 Rule #23 — shared-helper-first
 */

interface CardItem {
  value: string
  title: string
  hint: string
  icon: unknown
}

const props = withDefaults(
  defineProps<{
    items: CardItem[]
    selected: string | null
    columns?: number
    disabled?: Set<string>
    disabledTooltip?: string
    readOnlyDisabled?: boolean
  }>(),
  {
    columns: 2,
    disabled: () => new Set<string>(),
    disabledTooltip: '',
    readOnlyDisabled: false,
  },
)

const emit = defineEmits<{ select: [value: string] }>()

function onSelect(value: string) {
  if (props.disabled.has(value)) return
  emit('select', value)
}
</script>

<template>
  <ul
    class="grid grid-cols-1 gap-2"
    :class="`sm:grid-cols-${columns}`"
    data-testid="card-picker"
  >
    <li v-for="item in items" :key="item.value">
      <button
        class="group flex w-full items-start gap-3 rounded-lg border px-4 py-3.5 text-left shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.30)] transition-all duration-200"
        :class="[
          selected === item.value
            ? 'border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.45),0_0_28px_rgba(79,184,214,0.22)]'
            : 'border-line bg-gradient-to-b from-graphite-elevated/60 to-graphite-surface/20 hover:border-text-muted/60 hover:from-graphite-elevated/80 hover:to-graphite-surface/40',
          disabled.has(item.value)
            ? props.readOnlyDisabled
              ? 'cursor-not-allowed'
              : 'cursor-not-allowed opacity-60'
            : '',
        ]"
        :title="disabled.has(item.value) ? disabledTooltip : undefined"
        :data-testid="'card-' + item.value"
        @click="onSelect(item.value)"
      >
        <span
          class="grid h-8 w-8 shrink-0 place-items-center rounded-md bg-graphite-deeper ring-1 ring-line"
          :class="selected === item.value ? 'text-accent ring-accent/40' : 'text-text-secondary'"
        >
          <component :is="(item.icon as any)" :size="14" :stroke-width="1.5" />
        </span>
        <div class="flex-1 space-y-0.5">
          <div
            class="font-display text-sm font-medium"
            :class="selected === item.value ? 'text-accent' : 'text-text-primary'"
          >
            {{ item.title }}
          </div>
          <div class="text-2xs leading-relaxed text-text-muted">{{ item.hint }}</div>
        </div>
      </button>
    </li>
  </ul>
</template>
