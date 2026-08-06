<script setup lang="ts">
/**
 * CouplingDrawer — slide-out panel listing all coupling violations.
 * Clicking a violation navigates to the affected stage.
 */
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { AlertTriangle, XCircle, Info } from 'lucide-vue-next'
import { Severity } from '@/lib/wasm/types'
import type { CouplingViolation } from '@/lib/wasm/types'

const props = defineProps<{
  violations: CouplingViolation[]
  open: boolean
}>()

const emit = defineEmits<{ close: [] }>()
const router = useRouter()

const sorted = computed(() =>
  [...props.violations].sort((a, b) => b.severity - a.severity),
)

function severityIcon(s: number) {
  if (s === Severity.Error) return XCircle
  if (s === Severity.Warn) return AlertTriangle
  return Info
}

function severityColor(s: number) {
  if (s === Severity.Error) return 'text-red-400'
  if (s === Severity.Warn) return 'text-amber-400'
  return 'text-sky-400'
}

function navigate(v: CouplingViolation) {
  const stageMap: Record<string, string> = {
    vehicle: '/stage/vehicle',
    mission: '/stage/mission',
    gnc: '/stage/gnc',
  }
  const path = stageMap[v.affected_stage]
  if (path) router.push(path)
  emit('close')
}
</script>

<template>
  <Teleport to="body">
    <Transition name="drawer">
      <div
        v-if="open"
        id="coupling-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="coupling-drawer-title"
        class="fixed inset-y-0 right-0 z-[70] flex w-full max-w-full flex-col border-l border-border bg-graphite-surface shadow-xl sm:w-96"
      >
        <header class="flex items-center justify-between border-b border-border px-4 py-3">
          <h3
            id="coupling-drawer-title"
            class="font-mono text-xs tracking-widest text-text-muted"
          >
            Coupling Violations
            <span class="ml-2 font-bold text-text-primary">{{ violations.length }}</span>
          </h3>
          <button
            class="rounded p-1 text-text-muted hover:bg-surface-raised"
            @click="emit('close')"
          >
            ✕
          </button>
        </header>

        <div class="flex-1 overflow-y-auto p-3 space-y-2">
          <div v-if="sorted.length === 0" class="py-8 text-center text-sm text-text-muted">
            No coupling violations detected.
          </div>

          <button
            v-for="v in sorted"
            :key="v.rule_id"
            class="group flex w-full items-start gap-3 rounded-lg border border-border bg-surface-base p-3 text-left transition-colors hover:border-accent/30 hover:bg-surface-raised"
            @click="navigate(v)"
          >
            <component
              :is="severityIcon(v.severity)"
              :size="16"
              :class="severityColor(v.severity)"
              class="mt-0.5 shrink-0"
            />
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2">
                <span class="font-mono text-[10px] text-text-muted">{{ v.rule_id }}</span>
                <span class="font-mono text-[9px] text-text-muted">
                  {{ v.source_stage }} → {{ v.affected_stage }}
                </span>
              </div>
              <p class="mt-1 text-xs leading-relaxed text-text-secondary">
                {{ v.description }}
              </p>
            </div>
          </button>
        </div>
      </div>
    </Transition>

    <Transition name="overlay">
      <div
        v-if="open"
        class="fixed inset-0 z-[60] bg-black/40"
        @click="emit('close')"
      />
    </Transition>
  </Teleport>
</template>

<style scoped>
.drawer-enter-active,
.drawer-leave-active {
  transition: transform 0.25s ease;
}
.drawer-enter-from,
.drawer-leave-to {
  transform: translateX(100%);
}
.overlay-enter-active,
.overlay-leave-active {
  transition: opacity 0.2s ease;
}
.overlay-enter-from,
.overlay-leave-to {
  opacity: 0;
}
</style>
