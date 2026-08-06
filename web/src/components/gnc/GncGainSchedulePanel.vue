<script setup lang="ts">
/**
 * Stage 3 — GNC Live Lab — gain-schedule wrapper card.
 *
 * Implements `J-GNC-LIVE-LAB.GAINSCHEDULE-MIGRATION`. This is NOT a
 * re-implementation of the heatmap + cell editor — it's a Rule #23
 * wrapper that lazy-loads the existing `Page34bGainSchedule.vue`
 * (J-GS.3.4) the same way `Page34Control.vue` does. Identical
 * behaviour, identical store (`useGainScheduleStore`), identical
 * provenance + sandbox semantics — just surfaced inside the Live
 * Lab single-page flow instead of buried in a wizard sub-tab.
 *
 * The wrapper adds 3 things the bare embed doesn't:
 *
 *   1. Controller-kind awareness (Rule #46 `supports_scheduling`):
 *      - `lqr` / `three-loop` / `h-infinity` / `sliding-mode-control` /
 *        `pid-cascade` ⇒ FULL support, embed visible. The C++ runner
 *        consumes the schedule per tick AND a full authoring pipeline
 *        (design-from-aero + JSON/binary loader + regenerate endpoint)
 *        produces a runnable gain table. SMC + pid-cascade joined this
 *        bucket when their wire-through debts closed (J-R-CTRL-1-WIRE-smc
 *        + J-R-CTRL-1-WIRE-pid-cascade, 2026-06-03).
 *      - `indi` / `linear-mpc` / `l1-adaptive` ⇒ `declared_but_scalar` —
 *        the controller accepts a schedule but there is no authoring
 *        pipeline yet (no `design_*_schedule`, not in the regenerate
 *        endpoint's supported set), so the editor cannot produce a
 *        runnable table. Honest amber note instead of the editor.
 *      - `passthrough` ⇒ NOT APPLICABLE. Honest grey note.
 *      - `nonlinear-mpc` / `autothrottle` ⇒ `supports_scheduling: false`
 *        by design (NMPC re-solves the QP per tick; autothrottle
 *        plant IS Mach). Honest note.
 *
 *   2. Collapse-by-default. The heatmap + editor pull the full
 *      catalog gain table (up to 36 anchors × controller-kind fields)
 *      so we ship the card collapsed and let the operator click to
 *      expand. The summary header alone is enough for the operator
 *      to know whether the table exists + how many cells diverge
 *      from baseline.
 *
 *   3. Honest "no rocket id" state. The Live Lab can run on a
 *      from-scratch draft with no `cloneSource` yet — the embed
 *      requires a rocket id, so we surface that constraint instead
 *      of mounting an editor that immediately errors.
 *
 * Rule #16 runtime reachability — every operator action terminates
 * in the embedded `Page34bGainSchedule.vue` which routes through
 * `useGainScheduleStore` (loadForRocket / editCell / resetCell /
 * resetAll / regenerate). No UI state captured in vain here.
 *
 * Rule #36 honesty — the controller-kind branches name the EXACT
 * state (`declared_but_scalar` vs `false` vs `true`) so the
 * operator knows whether their edits will actually reach the
 * runtime or be silently scalar-fallback-dropped.
 *
 * Rule #94 — collapse + explicit "open editor" CTA so the operator
 * sees the status without paying for the full editor load until
 * they actually want it.
 *
 * @req SR-DSN-GAIN-SCHEDULE-UI-001 Rule #16 Rule #23 Rule #36 Rule #46 Rule #94
 */
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { ChevronDown, ChevronRight, Grid3X3 } from 'lucide-vue-next'

import { t } from '@/i18n/useI18n'
import { useGncStore } from '@/stores/useGncStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { resolveLineagePresetId } from '@/composers/lineage'
import {
  SCHEDULE_SUPPORT,
  type ScheduleSupport,
} from '@/lib/gncScheduleSupport'

// Lazy-load the heavy editor (heatmap + cell modal) — same pattern as
// `Page34Control.vue::Page34bGainSchedule`. Rule #23 reuse: this IS
// the deep editor; we don't fork it.
const Page34bGainSchedule = defineAsyncComponent(
  () => import('@/views/stage3/Page34bGainSchedule.vue'),
)

// ── Controller-kind classification (Rule #46) ────────────────────────

// The per-controller scheduling bucket (full / scalar / none) is the shared
// SSOT in `@/lib/gncScheduleSupport` — the same map the run-wire builder
// (`useSimStore`) reads to gate `gain_schedule_enabled` (Rule #23 + #46,
// F-SCHEDENABLE). See that module for the per-bucket rationale.

const gnc = useGncStore()
const vehicle = useVehicleStore()

const props = withDefaults(
  defineProps<{
    /** Catalog/reference read-only mode from the Live Lab inspector. */
    readOnly?: boolean
  }>(),
  { readOnly: false },
)

const controlBackend = computed<string>(() => {
  // useGncStore.draft.control.backend is the live-edit source of
  // truth for the Live Lab (Rule #14 + Rule #16).
  return (gnc.draft as { control?: { backend?: string } })?.control?.backend ?? ''
})

const support = computed<ScheduleSupport>(() => {
  const b = controlBackend.value
  return SCHEDULE_SUPPORT[b] ?? 'none'
})

const rocketId = computed<string | null>(() => {
  // Same source useGncLiveComparison.runReference / runCurrent use
  // (Rule #23). null ⇒ from-scratch draft with no catalog backing.
  // J-CLONESOURCE-SEMANTIC-SPLIT — funnels through the SSOT helper so
  // family-default reps are honoured as catalog backing too.
  return vehicle.draft ? resolveLineagePresetId(vehicle.draft) : null
})

// ── Collapse state (collapsed by default — Rule #94) ─────────────────

const expanded = ref<boolean>(false)

function toggle(): void {
  expanded.value = !expanded.value
}

// Binary operator state (Rule #36/#88):
//   true                  => SCHEDULE; the table drives flight.
//   false/legacy undefined => STATIC; the table is suppressed.
type GainSourceMode = 'static' | 'schedule'

const gainScheduleFlag = computed<boolean | undefined>(
  () => (gnc.draft as { control?: { gainScheduleEnabled?: boolean } })
    ?.control?.gainScheduleEnabled,
)
const gainMode = computed<GainSourceMode>(() => {
  if (gainScheduleFlag.value === true) return 'schedule'
  return 'static'
})
const isExplicitStaticMode = computed<boolean>(() => gainMode.value === 'static')

// J-OOSC-GAIN-SCHEDULE-2D-EDITOR — auto-expand when the operator switches
// to SCHEDULE mode so the 2D heatmap + per-cell editor is immediately
// visible without an extra click. Auto-collapse on STATIC so the editor
// doesn't crowd the card when it's not driving the flight.
watch(
  () => gainMode.value,
  (mode) => {
    if (mode === 'schedule' && support.value === 'full' && rocketId.value !== null) {
      expanded.value = true
    } else if (mode === 'static') {
      expanded.value = false
    }
  },
  { immediate: true },
)

// Strict-mode lock. The embed honours `readonly` to disable Regenerate +
// Reset all + every editor input. The store's `isAuthoringLocked` is the
// canonical GNC lock (this GNC record signed, or an explicit catalog lock).
// A signed upstream vehicle/mission is warning-only and MUST NOT make this
// sandbox editor unreachable. STATIC also locks the dormant schedule editor.
const readonly = computed<boolean>(() => {
  return (
    props.readOnly ||
    gnc.isAuthoringLocked ||
    isExplicitStaticMode.value
  )
})

// ── Display labels (Rule #36 — honest about state) ───────────────────

const supportLabel = computed<string>(() => {
  switch (support.value) {
    case 'full':
      return t('gncGainSchedule.supportFull', { backend: controlBackend.value })
    case 'scalar':
      return t('gncGainSchedule.supportScalar', { backend: controlBackend.value })
    case 'none':
      return t('gncGainSchedule.supportNone', { backend: controlBackend.value })
  }
  // `support` is the exhaustive ScheduleSupport union (full/scalar/none), so
  // the switch always returns at runtime; this trailing return guarantees a
  // value on every path (vue/return-in-computed-property) for any future
  // backend that resolves outside the union.
  return t('gncGainSchedule.supportNone', { backend: controlBackend.value })
})
</script>

<template>
  <section
    class="gain-schedule-card space-y-2"
    :data-expanded="expanded ? 'true' : 'false'"
    :data-gain-mode="gainMode"
    data-rule94-surface="gnc-gain-schedule"
    data-testid="gnc-gain-schedule-panel"
  >
    <!-- ── Collapsible header ──────────────────────────────────────── -->
    <header
      class="gain-schedule-card__header flex items-center justify-between gap-3"
      :class="support === 'full' ? 'cursor-pointer' : ''"
      @click="support === 'full' && toggle()"
    >
      <div class="flex items-center gap-2">
        <component
          :is="support === 'full' ? (expanded ? ChevronDown : ChevronRight) : Grid3X3"
          :size="14"
          class="gain-schedule-card__icon shrink-0 text-text-tertiary"
          aria-hidden="true"
        />
        <h4
          class="gain-schedule-card__title text-3xs font-medium uppercase tracking-wide text-text-secondary"
        >
          {{ t('gncGainSchedule.title') }}
        </h4>
      </div>
      <span
        class="gain-schedule-card__badge rounded-full border px-2 py-0.5 text-3xs"
        :class="{
          'border-accent/40 bg-accent/10 text-accent': support === 'full',
          'border-amber-500/40 bg-amber-500/10 text-amber-600': support === 'scalar',
          'border-line bg-graphite-panel text-text-tertiary': support === 'none',
        }"
        :data-support="support"
      >{{ supportLabel }}</span>
    </header>

    <!-- ── Honest scalar-fallback note (declared_but_scalar) ───────── -->
    <p
      v-if="support === 'scalar'"
      class="gain-schedule-card__note text-3xs leading-relaxed text-text-tertiary"
      data-state="scalar-note"
    >{{ t('gncGainSchedule.scalarNote', { backend: controlBackend }) }}</p>

    <!-- ── Honest not-applicable note (passthrough / NMPC / autothrottle) -->
    <p
      v-if="support === 'none'"
      class="gain-schedule-card__note text-3xs leading-relaxed text-text-tertiary"
      data-state="none-note"
    >{{ t('gncGainSchedule.noneNote', { backend: controlBackend }) }}</p>

    <!-- ── No-rocket-id state (from-scratch draft) ─────────────────── -->
    <p
      v-if="support === 'full' && rocketId === null"
      class="gain-schedule-card__note is-warning text-3xs leading-relaxed text-warning-foreground"
      data-state="no-rocket-id"
    >{{ t('gncGainSchedule.noRocketIdNote') }}</p>

    <!-- ── Static-mode lock (J-R-CTRL-1-WIRE-pid-cascade) ──────────── -->
    <p
      v-if="support === 'full' && isExplicitStaticMode"
      class="gain-schedule-card__note text-3xs leading-relaxed text-text-tertiary"
      data-state="static-mode-note"
    >{{ props.readOnly ? t('gncGainSchedule.staticModeReadOnlyNote') : t('gncGainSchedule.staticModeNote') }}</p>

    <!-- ── Embedded editor (full support + rocket id + expanded) ───── -->
    <div
      v-if="support === 'full' && rocketId !== null && expanded"
      class="gain-schedule-card__editor pt-2"
      data-state="editor-expanded"
    >
      <Page34bGainSchedule
        :rocket-id="rocketId"
        :readonly="readonly"
      />
    </div>

    <!-- ── Collapsed-but-available helper text ─────────────────────── -->
    <p
      v-if="support === 'full' && rocketId !== null && !expanded"
      class="gain-schedule-card__hint text-3xs text-text-tertiary"
      data-state="collapsed-hint"
    >{{ t('gncGainSchedule.collapsedHint') }}</p>
  </section>
</template>

<style scoped>
.gain-schedule-card {
  position: relative;
  overflow: hidden;
  padding: 0.72rem 0.78rem;
  border: 1px solid rgb(79 184 214 / 0.18);
  border-radius: 8px;
  background:
    linear-gradient(180deg, rgb(79 184 214 / 0.055), transparent 42%),
    rgb(6 8 10 / 0.58);
}

.gain-schedule-card::before {
  position: absolute;
  inset: 0 auto 0 0;
  width: 2px;
  background: linear-gradient(180deg, rgb(79 184 214 / 0.62), transparent 76%);
  content: "";
}

.gain-schedule-card__header {
  min-height: 1.9rem;
  padding-inline-start: 0.1rem;
}

.gain-schedule-card__title {
  letter-spacing: 0;
}

.gain-schedule-card__icon {
  color: rgb(79 184 214 / 0.72);
}

.gain-schedule-card__badge {
  max-width: 52%;
  overflow: hidden;
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.gain-schedule-card__note,
.gain-schedule-card__hint {
  padding: 0.52rem 0.6rem;
  border: 1px solid rgb(255 255 255 / 0.075);
  border-radius: 7px;
  background: rgb(0 0 0 / 0.22);
}

.gain-schedule-card__note.is-accent {
  border-color: rgb(79 184 214 / 0.26);
  background: rgb(79 184 214 / 0.075);
}

.gain-schedule-card__note.is-warning {
  border-color: rgb(245 158 11 / 0.3);
  background: rgb(245 158 11 / 0.08);
}

.gain-schedule-card__editor {
  margin-inline: -0.25rem;
}
</style>
