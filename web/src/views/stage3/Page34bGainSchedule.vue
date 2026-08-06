<script setup lang="ts">
/**
 * Stage 3.4b — Gain Schedule authoring (FULL implementation, J-GS.3.4).
 *
 * Operator-facing surface that lets the wizard inspect + (in sandbox
 * mode) edit a rocket's per-anchor gain table. Wires three sibling
 * Wave-1 deliverables together:
 *
 *   * `useGainScheduleStore` (J-GS.3.1) — loads the catalog baseline,
 *     owns the per-cell sandbox overlay, persists Reset-all + Reset-cell,
 *     and round-trips Regenerate-from-aero through the FastAPI surface.
 *   * `<GainScheduleHeatmap>` (J-GS.3.2) — paints the Mach × altitude
 *     grid with ‖K‖_F (LQR), |k_a| (three-loop), or ‖A_K‖ (H∞) per
 *     cell, plus the amber-dot modified indicator + red-× design-error
 *     glyph (Rule #38 honesty).
 *   * `<GainCellEditor>` (J-GS.3.3) — controlled modal that surfaces
 *     the per-cell K-matrix / scalar editor with Rule #12 NaN guards.
 *
 * Prop contract pinned from the J-GS.3.4 placeholder (B5) so J-GS.3.5's
 * `defineAsyncComponent(() => import('./Page34bGainSchedule.vue'))` wire
 * in `Page34Control.vue` stays bit-exact across the overwrite:
 *
 *   * `rocketId: string | null` — `string` ⇒ load that rocket's table;
 *     `null` ⇒ render the empty state without a fetch (the parent
 *     wires `_presetId()` which falls back to `single_stage_tactical`,
 *     so in practice a string lands, but the null branch stays honest
 *     for the catalog-less custom-rocket case).
 *   * `readonly?: boolean` — strict-mode lock (R7.34 sandbox philosophy
 *     + Rule #18/#32). Disables Regenerate + Reset all + every editor
 *     input. The parent derives it from the GNC draft's own authoring lock
 *     (or catalog-reference lock). A signed upstream vehicle/mission is a
 *     sandbox warning, not an authoring lock.
 *
 * Rule #14 cross-language parity — `K`, `k_a..k_roll`, `A_K..D_K` field
 * names round-trip byte-for-byte with the Pydantic `GainTableJson`
 * model (see `web/src/api/gainTable.ts`); no camelCase drift.
 *
 * Rule #16 runtime reachability — every operator action terminates in
 * a store call (`loadForRocket`, `editCell`, `resetCell`, `resetAll`,
 * `regenerate`); no UI state is captured in vain.
 *
 * Rule #25 unit suffixes — `altitude_m`, `mach`, `altitude_grid_m`,
 * `mach_grid`, `q_attitude`, `q_rate`, `r_scale` (the latter three are
 * dimensionless weights, suffix omitted by convention).
 *
 * Rule #31 cat 9 handler-execution proof — the heatmap → editor wire
 * fires through `onCellClick` (selectedCell + editorOpen); the editor's
 * `save` round-trips through `onEditorSave → store.editCell` and the
 * `modifiedCount` badge surfaces from the store's computed.
 *
 * Rule #34 sandbox philosophy — every cell stays editable until the
 * parent flips `readonly = true`. The Regenerate modal validates the
 * Mach + altitude grids inline (no `window.alert` — Rule #13 fail-loud
 * surfaces in the DOM so the test harness + the operator both see it).
 *
 * Rule #38 honest disclosure — design failures surface as a count on
 * the provenance footer + as red × cells on the heatmap (the heatmap
 * component itself paints them); the page never claims a failed
 * anchor as a low-gain success.
 *
 * @req SR-DSN-GAIN-SCHEDULE-UI-001 SR-DSN-GAIN-SCHEDULE-UI-002
 * @req Rule #13 Rule #14 Rule #16 Rule #18 Rule #25 Rule #29 Rule #31 Rule #34 Rule #38
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useGainScheduleStore } from '@/stores/useGainScheduleStore'
import type { GainCellEdit } from '@/stores/useGainScheduleStore'
import { t } from '@/i18n/useI18n'
import GainScheduleHeatmap from '@/components/gain-schedule/GainScheduleHeatmap.vue'
import GainCellEditor from '@/components/gain-schedule/GainCellEditor.vue'
import type { HeatmapCell } from '@/components/gain-schedule/GainScheduleHeatmap.vue'
import type { GainCellSavePayload } from '@/components/gain-schedule/GainCellEditor.vue'
import { fetchDerivedGrid } from '@/api/gainTable'
import type {
  DerivedGrid,
  GainTableAnchor,
  GainTableRegenerateOverrides,
} from '@/api/gainTable'

const props = withDefaults(
  defineProps<{
    rocketId: string | null
    readonly?: boolean
  }>(),
  { readonly: false },
)

const store = useGainScheduleStore()

// ── Editor wire ────────────────────────────────────────────────────────
//
// `selectedCell` is the (i_mach, i_alt) the operator most recently
// clicked; `editorOpen` is the modal's controlled visibility flag (the
// editor never toggles itself — it only emits `close`).

const selectedCell = ref<{ i_mach: number; i_alt: number } | null>(null)
const editorOpen = ref(false)

// ── Regenerate dialog state ────────────────────────────────────────────
//
// §8 / §11.2 — the Mach × altitude grid is DERIVED from the rocket's aero
// coverage (the knots the CSVs actually cover ∩ the reachable operating
// envelope), NOT typed by the operator. It is fetched on dialog-open from
// GET /gain-table/derived-grid and rendered read-only; `onRegenerate`
// sends these exact axes, so a Mach with no aerodynamic data behind it
// (the founding defect: a 0.5..3.0 literal on a rocket whose aero ends at
// 1.0) can no longer reach the design pass (Rule #37 input-derived).

const regenerateDialogOpen = ref(false)
const derivedGrid = ref<DerivedGrid | null>(null)
const derivedGridLoading = ref(false)
const derivedGridError = ref<string | null>(null)
const regenerateQAttitude = ref(2.0)
const regenerateQRate = ref(0.1)
const regenerateRScale = ref(0.1)
// J-GAIN-REGENERATE-CONTROLLER (2026-06-08) — `controller` is REQUIRED
// by the Pydantic `GainTableRegenerateRequest` (no default). Pre-fix
// the dialog had no picker, the regenerate POST landed `body.controller:
// Field required` (HTTP 422), and the operator saw a generic "Request
// failed with status code 422" with no actionable remediation.
//
// The picker defaults to the CURRENT baseline's controller_kind (so the
// operator's most common workflow — "regenerate the existing table with
// new Q/R" — is the no-extra-click default) and falls back to `lqr` if
// no baseline has loaded yet. Rule #94 starting-point.
const regenerateController = ref<
  'lqr' | 'three-loop' | 'h-infinity' | 'sliding-mode-control' | 'pid-cascade'
>('lqr')
// Sliding-mode-control knobs (J-R-CTRL-1-WIRE-smc). Defaults mirror
// `controls_design.design_smc_schedule` so the no-touch path reproduces
// the documented schedule.
const regenerateLambdaSurface = ref(10.0)
const regenerateKFrac = ref(0.5)
const regenerateEtaFrac = ref(0.3)
const regeneratePhi = ref(1.0)
// PID-cascade knobs (J-R-CTRL-1-WIRE-pid-cascade). Defaults mirror
// `controls_design.design_pid_schedule` so the no-touch path reproduces
// the documented schedule.
const regeneratePidZetaRate = ref(0.7)
const regeneratePidRateBwFactor = ref(3.0)
const regeneratePidLoopSeparation = ref(4.0)
const regeneratePidIntegralSeparation = ref(6.0)
const regenerateError = ref<string | null>(null)

// ── Lifecycle wire ────────────────────────────────────────────────────
//
// Mount + watcher BOTH route through `store.loadForRocket`. The store
// short-circuits on an empty id (clears `baseline` + `cellEdits` without
// a network call) so the parent can pass `null` freely.

onMounted(() => {
  if (props.rocketId) {
    void store.loadForRocket(props.rocketId)
  }
})

watch(
  () => props.rocketId,
  (id) => {
    if (id) {
      void store.loadForRocket(id)
    } else {
      // Empty id clears the baseline + edits without a network call.
      void store.loadForRocket('')
    }
  },
)

// ── Heatmap cell projection ────────────────────────────────────────────
//
// Walks the baseline anchors, overlays per-cell edits, computes the
// magnitude metric per controller kind:
//
//   * LQR        — Frobenius norm of K (3×6).
//   * three-loop — |k_a| (the acceleration loop gain dominates).
//   * H∞         — Frobenius norm of A_K.
//   * SMC        — |K_pitch| (the dominant robust gain; J-R-CTRL-1-WIRE-smc).
//   * pid-cascade — |Kp_rate_pitch| (the dominant inner-loop gain;
//                   J-R-CTRL-1-WIRE-pid-cascade).
//
// Anchors whose design failed (`design_error != null`) keep `magnitude =
// 0` but carry the error through so the heatmap renders the red × glyph
// instead of a low-gain success cell (Rule #38).

function computeMagnitude(
  anchor: GainTableAnchor,
  // Type mirrors GainTableJson.controller_kind so that any baseline the
  // server ships — including newer archetypes not yet visualized here —
  // type-checks. The body falls through to `return 0` for archetypes
  // that don't carry a recognized magnitude payload, so adding new
  // kinds here is intentionally optional (the heatmap just renders
  // zero magnitude cells until a per-archetype branch is authored).
  kind:
    | 'lqr'
    | 'three-loop'
    | 'three-loop-q-normalised'
    | 'h-infinity'
    | 'sliding-mode-control'
    | 'pid-cascade'
    | 'dynamic-inversion'
    | 'linear-mpc',
): number {
  if (kind === 'lqr' && Array.isArray(anchor.K)) {
    let s = 0
    for (const row of anchor.K) {
      if (!Array.isArray(row)) continue
      for (const v of row) {
        const num = typeof v === 'number' ? v : 0
        s += num * num
      }
    }
    return Math.sqrt(s)
  }
  if (kind === 'three-loop') {
    return Math.abs(typeof anchor.k_a === 'number' ? anchor.k_a : 0)
  }
  if (kind === 'h-infinity' && Array.isArray(anchor.A_K)) {
    let s = 0
    for (const row of anchor.A_K) {
      if (!Array.isArray(row)) continue
      for (const v of row) {
        const num = typeof v === 'number' ? v : 0
        s += num * num
      }
    }
    return Math.sqrt(s)
  }
  if (kind === 'sliding-mode-control' && Array.isArray(anchor.smc_K)) {
    // Pitch robust gain dominates the SMC payload (roll/yaw track it for a
    // symmetric airframe). |K_pitch| is the most legible heatmap metric.
    const kPitch = anchor.smc_K[1]
    return Math.abs(typeof kPitch === 'number' ? kPitch : 0)
  }
  if (kind === 'pid-cascade') {
    // The inner rate-loop proportional gain dominates the PID-cascade
    // payload (pitch≡yaw for a cruciform airframe). |Kp_rate_pitch| is the
    // most legible heatmap metric — it scales with the airframe inertia ×
    // rate-loop bandwidth at each (Mach, altitude) anchor.
    return Math.abs(
      typeof anchor.pid_kp_rate_pitch === 'number'
        ? anchor.pid_kp_rate_pitch
        : 0,
    )
  }
  return 0
}

const heatmapCells = computed<HeatmapCell[]>(() => {
  const baseline = store.baseline
  if (!baseline) return []
  const kind = baseline.controller_kind
  return baseline.anchors.map((anchor) => {
    const effective = store.effectiveAnchor(anchor.i_mach, anchor.i_alt) ?? anchor
    return {
      i_mach: anchor.i_mach,
      i_alt: anchor.i_alt,
      mach: anchor.mach,
      altitude_m: anchor.altitude_m,
      magnitude: computeMagnitude(effective, kind),
      modified: store.isCellModified(anchor.i_mach, anchor.i_alt),
      design_error: anchor.design_error ?? null,
    }
  })
})

// ── Selected-cell anchor (editor `cell` prop source) ───────────────────
//
// `effectiveAnchor` returns the baseline anchor with the cell edit
// overlaid — exactly what the editor should pre-fill its inputs with.
// Returns null when no cell is selected OR the baseline is empty (the
// editor then keeps its v-if guard false and never mounts).

const selectedCellAnchor = computed<GainTableAnchor | null>(() => {
  const cell = selectedCell.value
  if (!cell) return null
  return store.effectiveAnchor(cell.i_mach, cell.i_alt)
})

// ── Heatmap → editor wire (Rule #31 cat 9 — handler-execution proof) ──

function onCellClick(cell: HeatmapCell): void {
  selectedCell.value = { i_mach: cell.i_mach, i_alt: cell.i_alt }
  editorOpen.value = true
}

function onEditorSave(edit: GainCellSavePayload): void {
  // J-GS.3.4 — persist the cell edit to the backend (PUT /gain-table/cell)
  // AND stage it in-memory for immediate heatmap feedback. The store's
  // persistCellEdit handles both: in-memory stage + HTTP PUT + baseline
  // refresh on success.
  if (props.rocketId) {
    void store.persistCellEdit(props.rocketId, edit as GainCellEdit)
  } else {
    store.editCell(edit as GainCellEdit)
  }
}

function onEditorClose(): void {
  editorOpen.value = false
}

function onEditorReset(): void {
  const cell = selectedCell.value
  if (cell) {
    store.resetCell(cell.i_mach, cell.i_alt)
  }
  editorOpen.value = false
}

// ── Reset all (sandbox philosophy — every change reversible) ──────────

function onResetAll(): void {
  // Defence in depth — the button is also `:disabled="readonly"`.
  if (props.readonly) return
  store.resetAll()
}

// ── Regenerate dialog ─────────────────────────────────────────────────

function openRegenerateDialog(): void {
  regenerateError.value = null
  // J-GAIN-REGENERATE-CONTROLLER (2026-06-08) — seed the controller
  // picker from the current baseline so the operator's most common
  // workflow ("regenerate THIS table with new Q/R") is the no-extra-
  // click default. Falls back to `lqr` if no baseline has loaded yet
  // or if the baseline controller is a newer archetype this picker
  // doesn't yet ship UI knobs for (e.g. `dynamic-inversion`,
  // `linear-mpc`, `three-loop-q-normalised`) — see Rule #27 (no
  // fall-through, explicit handling of every branch).
  const k = store.baseline?.controller_kind
  if (k === 'lqr' || k === 'three-loop' || k === 'h-infinity' || k === 'sliding-mode-control' || k === 'pid-cascade') {
    regenerateController.value = k
  }
  regenerateDialogOpen.value = true
  // §8 / §11.2 — fetch the aero-derived grid so the dialog shows the real
  // designable Mach × altitude knots (read-only) instead of a free-text
  // literal. A rocket whose aero cannot support a grid surfaces the
  // by-name 422 reason inline (Rule #13 fail-loud).
  if (props.rocketId) void loadDerivedGrid(props.rocketId)
}

async function loadDerivedGrid(rocketId: string): Promise<void> {
  derivedGrid.value = null
  derivedGridError.value = null
  derivedGridLoading.value = true
  try {
    derivedGrid.value = await fetchDerivedGrid(rocketId)
  } catch (e: unknown) {
    const detail = (e as { response?: { data?: { detail?: unknown } } })
      ?.response?.data?.detail
    derivedGridError.value =
      typeof detail === 'string'
        ? detail
        : t('gainScheduleBody.derivedGridUnavailable')
  } finally {
    derivedGridLoading.value = false
  }
}

function closeRegenerateDialog(): void {
  regenerateDialogOpen.value = false
  regenerateError.value = null
}

async function onRegenerate(): Promise<void> {
  const id = props.rocketId
  if (!id) return
  // §8 — the grid is the aero-derived one fetched on dialog-open, not
  // operator free-text. If it failed to derive (or is still loading) the
  // regenerate is blocked with the by-name reason (Rule #13 fail-loud).
  const grid = derivedGrid.value
  if (!grid || grid.mach_axis.length === 0 || grid.altitude_axis_m.length === 0) {
    regenerateError.value =
      derivedGridError.value ?? t('gainScheduleBody.derivedGridUnavailable')
    return
  }
  const machGrid = grid.mach_axis
  const altGrid = grid.altitude_axis_m

  regenerateError.value = null
  // Per-controller knob assembly. The design functions reject foreign
  // kwargs (`design_three_loop_schedule` has no `q_attitude`,
  // `design_smc_schedule` has no `r_scale`, …) so sending the wrong
  // family's knobs would 400. Only the selected family's knobs are
  // attached; everything else falls back to the documented default.
  const controller = regenerateController.value
  const overrides: GainTableRegenerateOverrides = {
    // Rule #14 cross-language parity — `controller` is REQUIRED by
    // the Pydantic `GainTableRegenerateRequest`. The picker seeds
    // from `store.baseline.controller_kind` on open (J-GAIN-
    // REGENERATE-CONTROLLER 2026-06-08).
    controller,
    mach_grid: machGrid,
    altitude_grid_m: altGrid,
  }
  if (controller === 'lqr' || controller === 'h-infinity') {
    overrides.q_attitude = regenerateQAttitude.value
    overrides.q_rate = regenerateQRate.value
    overrides.r_scale = regenerateRScale.value
  } else if (controller === 'sliding-mode-control') {
    overrides.lambda_surface = regenerateLambdaSurface.value
    overrides.k_frac = regenerateKFrac.value
    overrides.eta_frac = regenerateEtaFrac.value
    overrides.phi = regeneratePhi.value
  } else if (controller === 'pid-cascade') {
    overrides.zeta_rate = regeneratePidZetaRate.value
    overrides.rate_bw_factor = regeneratePidRateBwFactor.value
    overrides.loop_separation = regeneratePidLoopSeparation.value
    overrides.integral_separation = regeneratePidIntegralSeparation.value
  }
  // three-loop: no scalar knobs surfaced in this dialog yet — the
  // design tool's zeta_inner / loop_gain / split_ratio defaults apply.
  try {
    await store.regenerate(id, overrides)
    closeRegenerateDialog()
  } catch (e) {
    // The store has already populated `error.value`; surface the
    // message inline so the operator can adjust knobs without losing
    // the dialog (Rule #13 fail-loud — the failure stays visible).
    regenerateError.value =
      e instanceof Error ? e.message : (store.error ?? t('gainScheduleBody.regenerateFailed'))
  }
}

// ── Display helpers ───────────────────────────────────────────────────

function is404ishError(msg: string | null): boolean {
  if (!msg) return false
  const lower = msg.toLowerCase()
  return (
    lower.includes('no gain table') ||
    lower.includes('not found') ||
    msg.includes('404')
  )
}
</script>

<template>
  <section
    class="page-34b-gain-schedule space-y-3"
    data-testid="page34b-gain-schedule"
    aria-labelledby="gain-schedule-heading"
  >
    <!-- ─── Header — controller kind + grid info + action buttons ──── -->
    <header class="flex flex-wrap items-center justify-between gap-2">
      <h2
        id="gain-schedule-heading"
        class="font-display text-base font-light text-text-primary"
      >
        {{ t('stage3.page34b.title') }}
      </h2>
      <div
        v-if="store.baseline"
        class="controller-info flex items-center gap-3"
      >
        <span
          class="controller-kind"
          :data-testid="`controller-kind-${store.baseline.controller_kind}`"
        >
          {{ store.baseline.controller_kind.toUpperCase() }}
        </span>
        <span
          data-testid="grid-info"
          class="grid-info text-xs text-text-muted"
        >
          {{ store.baseline.mach_count }} × {{ store.baseline.altitude_count }}
          {{ t('gainScheduleBody.gridInfo', { n: store.baseline.anchor_count }) }}
        </span>
        <span
          v-if="store.modifiedCount > 0"
          class="modified-badge"
          data-testid="modified-badge"
          :aria-label="t('gainScheduleBody.cellsModifiedAria', { n: store.modifiedCount })"
        >
          {{ t('gainScheduleBody.modified', { n: store.modifiedCount }) }}
        </span>
      </div>
      <div class="actions flex gap-2">
        <button
          v-if="store.modifiedCount > 0"
          type="button"
          class="action-btn"
          data-testid="reset-all"
          :disabled="props.readonly"
          @click="onResetAll"
        >
          {{ t('gainScheduleBody.resetAll') }}
        </button>
        <button
          type="button"
          class="action-btn primary"
          data-testid="regenerate"
          :disabled="props.readonly || !props.rocketId"
          @click="openRegenerateDialog"
        >
          {{ t('gainScheduleBody.regenerateFromAero') }}
        </button>
      </div>
    </header>

    <!-- ─── Lifecycle states (loading / error / empty / content) ───── -->
    <div
      v-if="store.isLoading"
      class="status-loading"
      data-testid="status-loading"
      role="status"
    >
      {{ t('gainScheduleBody.loading') }}
    </div>

    <div
      v-else-if="store.error"
      class="status-error"
      data-testid="status-error"
      role="alert"
    >
      <p>{{ store.error }}</p>
      <p v-if="is404ishError(store.error)" class="status-error-hint text-xs">
        {{ t('gainScheduleBody.error404Hint') }}
      </p>
    </div>

    <div
      v-else-if="!store.baseline"
      class="status-empty"
      data-testid="status-empty"
      role="status"
    >
      <p>{{ t('gainScheduleBody.emptyTitle') }}</p>
      <p class="text-xs text-text-muted">
        {{ t('gainScheduleBody.emptyHint') }}
      </p>
    </div>

    <!-- ─── Heatmap + provenance footer (Rule #36 derive-cache-verify) -->
    <div v-else class="content space-y-3">
      <div data-testid="heatmap" class="heatmap-wrapper">
        <GainScheduleHeatmap
          :cells="heatmapCells"
          :mach-axis="store.baseline.mach_axis"
          :altitude-axis-m="store.baseline.altitude_axis_m"
          :selected-cell="selectedCell"
          :width="700"
          :height="450"
          @cell-click="onCellClick"
        />
      </div>

      <div
        v-if="store.baseline.derived"
        class="derived-info text-xs text-text-muted"
        data-testid="derived-info"
      >
        {{ t('gainScheduleBody.derivedFrom', { n: store.baseline.derived_from.length, at: store.baseline.derived_at }) }}
        <code class="font-mono">{{ store.baseline.derived_by }}</code>.
        {{ t('gainScheduleBody.derivedSuccess', { s: store.baseline.success_count, total: store.baseline.anchor_count }) }}
        <span
          v-if="store.baseline.failure_count > 0"
          class="design-failures ml-2 text-warning"
          data-testid="design-failures"
        >
          {{ t('gainScheduleBody.designFailures', { n: store.baseline.failure_count }) }}
        </span>
      </div>
    </div>

    <!-- ─── Cell editor modal (controlled visibility) ──────────────── -->
    <GainCellEditor
      :is-open="editorOpen"
      :cell="selectedCellAnchor"
      :controller-kind="store.baseline?.controller_kind ?? 'lqr'"
      :readonly="props.readonly"
      @close="onEditorClose"
      @save="onEditorSave"
      @reset="onEditorReset"
    />

    <!-- ─── Regenerate dialog ──────────────────────────────────────── -->
    <div
      v-if="regenerateDialogOpen"
      class="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="regenerate-dialog-title"
      data-testid="regenerate-dialog"
      @click.self="closeRegenerateDialog"
    >
      <div class="modal">
        <header class="modal-header">
          <h3 id="regenerate-dialog-title" class="font-display text-base">
            {{ t('gainScheduleBody.regenerateTitle') }}
          </h3>
          <button
            type="button"
            class="modal-close"
            :aria-label="t('gainScheduleBody.close')"
            data-testid="regenerate-close"
            @click="closeRegenerateDialog"
          >
            ×
          </button>
        </header>
        <p class="modal-hint text-xs text-text-muted">
          {{ t('gainScheduleBody.regenerateHint') }}
        </p>
        <!--
          J-GAIN-REGENERATE-CONTROLLER (2026-06-08) — `controller` is
          REQUIRED by the Pydantic `GainTableRegenerateRequest`. The
          picker seeds from `store.baseline.controller_kind` on
          dialog-open so the operator's default workflow (re-derive
          THIS table with new Q/R) is the no-extra-click default.
          Rule #94 starting-point + Rule #18 physics-architecture
          coupling (regenerating an LQR table for an H∞ rocket is
          mismatched on purpose if the operator deliberately picks
          a different family).
        -->
        <label>
          <span>Controller family</span>
          <select
            v-model="regenerateController"
            data-testid="regen-controller"
          >
            <option value="lqr">LQR</option>
            <option value="three-loop">Three-loop autopilot</option>
            <option value="h-infinity">H∞</option>
            <option value="sliding-mode-control">Sliding-mode control</option>
            <option value="pid-cascade">PID cascade</option>
          </select>
        </label>
        <!--
          §8 / §11.2 — the scheduling grid is DERIVED from the rocket's
          aero coverage, not typed. Rendered read-only so the operator
          cannot request a Mach with no aerodynamic data behind it (the
          founding defect). The source line names WHY the grid stops where
          it does (aero / envelope / mission).
        -->
        <div class="derived-grid" data-testid="regen-derived-grid">
          <span class="derived-grid__title">{{
            t('gainScheduleBody.derivedGridTitle')
          }}</span>
          <p
            v-if="derivedGridLoading"
            class="text-xs text-text-muted"
            data-testid="regen-derived-grid-loading"
          >
            {{ t('gainScheduleBody.derivedGridLoading') }}
          </p>
          <p
            v-else-if="derivedGridError"
            class="regenerate-error"
            data-testid="regen-derived-grid-error"
            role="alert"
          >
            {{ derivedGridError }}
          </p>
          <dl v-else-if="derivedGrid" class="derived-grid__rows">
            <div>
              <dt>{{ t('gainScheduleBody.derivedMachLabel') }}</dt>
              <dd data-testid="regen-derived-mach">
                {{ derivedGrid.mach_axis.join(', ') }}
              </dd>
            </div>
            <div>
              <dt>{{ t('gainScheduleBody.derivedAltLabel') }}</dt>
              <dd data-testid="regen-derived-alt">
                {{ derivedGrid.altitude_axis_m.join(', ') }}
              </dd>
            </div>
            <div>
              <dt>{{ t('gainScheduleBody.derivedGridSource') }}</dt>
              <dd data-testid="regen-derived-source">
                Mach [{{ derivedGrid.envelope.mach_min }},
                {{ derivedGrid.envelope.mach_max }}] ·
                {{ derivedGrid.envelope.altitude_datum }} ·
                {{ derivedGrid.envelope.clipped_by.join(' / ') || '—' }}
              </dd>
            </div>
          </dl>
        </div>
        <!-- LQR / H∞ quadratic weights (hidden for families that reject them). -->
        <template v-if="regenerateController === 'lqr' || regenerateController === 'h-infinity'">
          <label>
            <span>Q<sub>attitude</sub></span>
            <input
              v-model.number="regenerateQAttitude"
              type="number"
              step="0.1"
              data-testid="regen-q-attitude"
            />
          </label>
          <label>
            <span>Q<sub>rate</sub></span>
            <input
              v-model.number="regenerateQRate"
              type="number"
              step="0.01"
              data-testid="regen-q-rate"
            />
          </label>
          <label>
            <span>R<sub>scale</sub></span>
            <input
              v-model.number="regenerateRScale"
              type="number"
              step="0.01"
              data-testid="regen-r-scale"
            />
          </label>
        </template>
        <!-- Sliding-mode-control knobs (J-R-CTRL-1-WIRE-smc). -->
        <template v-if="regenerateController === 'sliding-mode-control'">
          <label>
            <span>λ<sub>surface</sub></span>
            <input
              v-model.number="regenerateLambdaSurface"
              type="number"
              step="0.5"
              data-testid="regen-lambda-surface"
            />
          </label>
          <label>
            <span>K<sub>frac</sub></span>
            <input
              v-model.number="regenerateKFrac"
              type="number"
              step="0.05"
              data-testid="regen-k-frac"
            />
          </label>
          <label>
            <span>η<sub>frac</sub></span>
            <input
              v-model.number="regenerateEtaFrac"
              type="number"
              step="0.05"
              data-testid="regen-eta-frac"
            />
          </label>
          <label>
            <span>Φ<sub>boundary</sub></span>
            <input
              v-model.number="regeneratePhi"
              type="number"
              step="0.1"
              data-testid="regen-phi"
            />
          </label>
        </template>
        <!-- PID-cascade pole-placement targets (J-R-CTRL-1-WIRE-pid-cascade). -->
        <template v-if="regenerateController === 'pid-cascade'">
          <label>
            <span>ζ<sub>rate</sub></span>
            <input
              v-model.number="regeneratePidZetaRate"
              type="number"
              step="0.05"
              data-testid="regen-pid-zeta-rate"
            />
          </label>
          <label>
            <span>rate bw factor</span>
            <input
              v-model.number="regeneratePidRateBwFactor"
              type="number"
              step="0.5"
              data-testid="regen-pid-rate-bw-factor"
            />
          </label>
          <label>
            <span>loop separation</span>
            <input
              v-model.number="regeneratePidLoopSeparation"
              type="number"
              step="0.5"
              data-testid="regen-pid-loop-separation"
            />
          </label>
          <label>
            <span>integral separation</span>
            <input
              v-model.number="regeneratePidIntegralSeparation"
              type="number"
              step="0.5"
              data-testid="regen-pid-integral-separation"
            />
          </label>
        </template>

        <p
          v-if="regenerateError"
          class="regenerate-error"
          data-testid="regenerate-error"
          role="alert"
        >
          {{ regenerateError }}
        </p>

        <footer class="modal-footer flex gap-2 justify-end mt-3">
          <button
            type="button"
            class="action-btn"
            data-testid="regenerate-cancel"
            @click="closeRegenerateDialog"
          >
            {{ t('gainScheduleBody.cancel') }}
          </button>
          <button
            type="button"
            class="action-btn primary"
            data-testid="regenerate-confirm"
            :disabled="store.isLoading || derivedGridLoading || !derivedGrid"
            @click="onRegenerate"
          >
            {{ t('gainScheduleBody.generate') }}
          </button>
        </footer>
      </div>
    </div>
  </section>
</template>

<style scoped>
.controller-kind {
  background: #1e40af;
  color: #ffffff;
  padding: 2px 8px;
  border-radius: 4px;
  font-weight: 600;
  font-size: 0.85em;
}

.modified-badge {
  background: #fbbf24;
  color: #1a1a1a;
  padding: 2px 8px;
  border-radius: 4px;
  font-weight: 600;
  font-size: 0.85em;
}

.action-btn {
  padding: 6px 14px;
  border: 1px solid var(--color-line, #444444);
  background: var(--color-graphite-tint, #2a2a2a);
  color: var(--color-text-primary, #eeeeee);
  border-radius: 4px;
  cursor: pointer;
  font-size: 12px;
}
.action-btn:hover:not(:disabled) {
  background: var(--color-graphite-elevated, rgba(255, 255, 255, 0.1));
}
.action-btn.primary {
  background: #2563eb;
  border-color: #2563eb;
  color: #ffffff;
  font-weight: 600;
}
.action-btn.primary:hover:not(:disabled) {
  background: #1d4ed8;
  border-color: #1d4ed8;
}
.action-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.status-loading,
.status-empty,
.status-error {
  padding: 40px;
  text-align: center;
  color: var(--color-text-muted, #888888);
}
.status-error {
  color: #ef4444;
}
.status-error-hint {
  margin-top: 8px;
  color: var(--color-text-muted, #888888);
}

.heatmap-wrapper {
  padding: 8px 0;
}

.derived-info {
  padding: 8px 0;
}
.derived-info code {
  background: var(--color-graphite-deeper, rgba(255, 255, 255, 0.04));
  padding: 1px 6px;
  border-radius: 3px;
}

.modal-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.55);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
}

.modal {
  background: var(--color-graphite-surface, #1a1a1a);
  color: var(--color-text-primary, #eeeeee);
  border: 1px solid var(--color-line, #2d2d2d);
  border-radius: 8px;
  padding: 20px;
  min-width: 420px;
  max-width: 600px;
  max-height: 85vh;
  overflow: auto;
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.5);
}

.modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.modal-close {
  background: transparent;
  color: inherit;
  border: none;
  font-size: 22px;
  line-height: 1;
  cursor: pointer;
  padding: 4px 8px;
  border-radius: 4px;
}
.modal-close:hover,
.modal-close:focus {
  background: var(--color-graphite-tint, rgba(255, 255, 255, 0.08));
  outline: none;
}

.modal label {
  display: grid;
  grid-template-columns: 200px 1fr;
  align-items: center;
  gap: 12px;
  margin: 8px 0;
  font-size: 12px;
}

.modal input {
  padding: 4px 6px;
  font-family: monospace;
  font-size: 12px;
  border: 1px solid var(--color-line, #444444);
  background: var(--color-graphite-deeper, rgba(255, 255, 255, 0.03));
  color: var(--color-text-primary, #eeeeee);
  border-radius: 3px;
}

.modal-hint {
  margin-bottom: 12px;
}

.modal-footer {
  border-top: 1px solid var(--color-line, #2d2d2d);
  padding-top: 16px;
  margin-top: 16px;
}

.regenerate-error {
  margin-top: 12px;
  padding: 8px 12px;
  background: rgba(127, 29, 29, 0.85);
  color: #fee2e2;
  border-radius: 4px;
  font-size: 12px;
}

/* §8 / §11.2 — aero-derived grid, read-only (replaces the free-form
   Mach/altitude inputs; the operator inspects, never types, the grid). */
.derived-grid {
  margin: 10px 0;
  padding: 10px 12px;
  background: rgba(30, 64, 175, 0.12);
  border: 1px solid var(--color-line, #2d2d2d);
  border-radius: 4px;
}

.derived-grid__title {
  display: block;
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 6px;
}

.derived-grid__rows {
  display: grid;
  gap: 4px;
  margin: 0;
}

.derived-grid__rows > div {
  display: flex;
  gap: 8px;
  font-size: 12px;
}

.derived-grid__rows dt {
  flex: 0 0 40%;
  color: var(--color-text-muted, #9ca3af);
}

.derived-grid__rows dd {
  margin: 0;
  font-variant-numeric: tabular-nums;
}
</style>

