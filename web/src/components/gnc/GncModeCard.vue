<script setup lang="ts">
/**
 * Stage 3 — GNC Mode Card — J-FRG (Fused Reserve GNC).
 *
 * The separate operator button/option that selects the GNC execution mode
 * for the current run (PLANS/FUSED_RESERVE_GNC/ §8):
 *
 *   * "separated" (default) — the pluggable guidance + autopilot + allocator
 *     chain authored in the Sensors/Nav/Guidance/Control/Allocation cards.
 *     This is the primary, certified path; the wire is byte-identical to a
 *     legacy request (Rule #20).
 *   * "fused-reserve" — the opt-in MERGED v4-clone core. ONE unit owns both
 *     guidance and control and emits fin deflections directly (the runner
 *     bypasses the autopilot + allocator). A DAL-B optional path; when it is
 *     selected the per-law pickers are inert for the run (the fused core owns
 *     the loops).
 *
 * Rule #103 (mode-invariant surface): the mode changes which actions apply,
 * it does not hide the vehicle/mission identity. Rule #106 (co-location): the
 * picker lives on the GNC decision surface, not a detached route. Writes go
 * through `useGncStore().update({ gncMode })`, which is a no-op when the draft
 * is signed/locked (`isAuthoringLocked`) — inspection stays live.
 *
 * @req Rule #20 Rule #94 Rule #103 Rule #106
 */
import { computed } from 'vue'
import { Layers, GitMerge, Lock } from 'lucide-vue-next'

import { useGncStore } from '@/stores/useGncStore'
import type { GncMode } from '@/types/gnc'

const gnc = useGncStore()

const mode = computed<GncMode>(() => gnc.draft.gncMode ?? 'separated')
const locked = computed(() => gnc.isAuthoringLocked)

interface ModeOption {
  value: GncMode
  title: string
  hint: string
  badge?: string
}

const OPTIONS: ModeOption[] = [
  {
    value: 'separated',
    title: 'Separated (default)',
    hint: 'Pluggable guidance + autopilot + allocator. Primary certified path.',
  },
  {
    value: 'fused-reserve',
    title: 'Fused Reserve GNC',
    hint: 'Merged v4-clone core — one unit owns guidance + control, direct-fin.',
    badge: 'DAL-B · optional',
  },
]

function select(next: GncMode): void {
  if (locked.value) return
  if (next === mode.value) return
  gnc.update({ gncMode: next })
}
</script>

<template>
  <section
    class="gnc-mode-card"
    data-testid="gnc-mode-card"
    aria-label="GNC execution mode"
  >
    <header class="gnc-mode-card__head">
      <GitMerge class="gnc-mode-card__icon" :size="16" aria-hidden="true" />
      <h3 class="gnc-mode-card__title">GNC mode</h3>
      <Lock
        v-if="locked"
        class="gnc-mode-card__lock"
        :size="13"
        aria-hidden="true"
      />
    </header>

    <div class="gnc-mode-card__options" role="radiogroup" aria-label="GNC execution mode">
      <button
        v-for="opt in OPTIONS"
        :key="opt.value"
        type="button"
        role="radio"
        :aria-checked="mode === opt.value"
        :data-testid="`gnc-mode-${opt.value}`"
        :data-selected="mode === opt.value ? 'true' : 'false'"
        :disabled="locked && mode !== opt.value"
        class="gnc-mode-card__opt"
        :class="{
          'gnc-mode-card__opt--active': mode === opt.value,
          'gnc-mode-card__opt--locked': locked,
        }"
        @click="select(opt.value)"
      >
        <component
          :is="opt.value === 'separated' ? Layers : GitMerge"
          :size="15"
          class="gnc-mode-card__opt-icon"
          aria-hidden="true"
        />
        <span class="gnc-mode-card__opt-body">
          <span class="gnc-mode-card__opt-title">
            {{ opt.title }}
            <span v-if="opt.badge" class="gnc-mode-card__badge">{{ opt.badge }}</span>
          </span>
          <span class="gnc-mode-card__opt-hint">{{ opt.hint }}</span>
        </span>
      </button>
    </div>

    <p v-if="mode === 'fused-reserve'" class="gnc-mode-card__warn" data-testid="gnc-mode-fused-note">
      Fused Reserve owns both loops — the guidance/control pickers below are
      inert for this run. The separated chain is untouched when you switch back.
    </p>
  </section>
</template>

<style scoped>
.gnc-mode-card {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  padding: 0.75rem 0.25rem;
}
.gnc-mode-card__head {
  display: flex;
  align-items: center;
  gap: 0.4rem;
}
.gnc-mode-card__icon {
  color: rgb(34 211 238);
}
.gnc-mode-card__title {
  font-size: 0.8rem;
  font-weight: 600;
  letter-spacing: 0.02em;
  color: rgb(226 232 240);
  margin: 0;
}
.gnc-mode-card__lock {
  color: rgb(148 163 184);
  margin-inline-start: 0.15rem;
}
.gnc-mode-card__options {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
}
.gnc-mode-card__opt {
  display: flex;
  align-items: flex-start;
  gap: 0.55rem;
  padding: 0.55rem 0.6rem;
  border: 1px solid rgb(51 65 85);
  border-radius: 0.5rem;
  background: rgb(15 23 42 / 0.4);
  text-align: start;
  cursor: pointer;
  transition: border-color 120ms ease, background 120ms ease;
}
.gnc-mode-card__opt:hover:not(:disabled) {
  border-color: rgb(71 85 105);
}
.gnc-mode-card__opt--active {
  border-color: rgb(34 211 238);
  background: rgb(8 145 178 / 0.12);
}
.gnc-mode-card__opt--locked {
  cursor: not-allowed;
}
.gnc-mode-card__opt:disabled {
  opacity: 0.55;
}
.gnc-mode-card__opt-icon {
  margin-top: 0.1rem;
  color: rgb(148 163 184);
  flex: none;
}
.gnc-mode-card__opt--active .gnc-mode-card__opt-icon {
  color: rgb(34 211 238);
}
.gnc-mode-card__opt-body {
  display: flex;
  flex-direction: column;
  gap: 0.1rem;
}
.gnc-mode-card__opt-title {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  font-size: 0.78rem;
  font-weight: 600;
  color: rgb(226 232 240);
}
.gnc-mode-card__badge {
  font-size: 0.6rem;
  font-weight: 600;
  letter-spacing: 0.03em;
  text-transform: uppercase;
  color: rgb(251 191 36);
  border: 1px solid rgb(251 191 36 / 0.4);
  border-radius: 0.25rem;
  padding: 0.05rem 0.3rem;
}
.gnc-mode-card__opt-hint {
  font-size: 0.68rem;
  line-height: 1.35;
  color: rgb(148 163 184);
}
.gnc-mode-card__warn {
  font-size: 0.68rem;
  line-height: 1.4;
  color: rgb(251 191 36);
  margin: 0;
  padding-inline-start: 0.15rem;
}
</style>
