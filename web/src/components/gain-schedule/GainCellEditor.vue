<script setup lang="ts">
/**
 * GainCellEditor — J-GS.3.3 (GAIN_SCHEDULING_PLAN.md Phase 3).
 *
 * Controlled modal that lets the operator inspect (and, in sandbox
 * mode, edit) one anchor of a per-rocket gain schedule. Three editor
 * modes wire the same surface to the three controller families the
 * scheduler supports:
 *
 *   * `lqr`         — full K matrix (3 × 6) editor
 *   * `three-loop`  — four scalar gains (k_a / k_q / k_d / k_roll)
 *   * `h-infinity`  — view-only placeholder until J-GS.1.3 lands the
 *                     H∞ scheduler binary format (deferred honestly per
 *                     the plan §3 row J-GS.1.3 + Rule #38).
 *
 * Lifecycle contract (mirrors `<SaveScenarioDialog>` / `<WizardDiffModal>`):
 *
 *   * Parent controls visibility via `isOpen`. The editor never toggles
 *     its own visibility — it only emits `close` (Cancel / backdrop /
 *     × button), `save` (Save button on success), and `reset` (Reset
 *     to derived button).
 *   * Form state re-syncs from `cell` every time the prop changes, so
 *     re-opening on a different anchor never leaks stale values from
 *     a previous edit (the same gotcha that `<SaveScenarioDialog>`
 *     guards against with its `watch(open)` reset).
 *
 * Strict-mode posture (Rule #18 + #32 + R7.34 sandbox philosophy):
 *
 *   * `readonly` ⇒ all inputs disabled + a one-line warning banner.
 *     The wizard sets `readonly = true` when the run pipeline is in
 *     strict mode (`RunRequest.strict_physics_check = true`) so a
 *     hand-edit cannot violate Rule #18 (derive-don't-declare) silently.
 *   * Sandbox mode ⇒ inputs editable + a `design_error` banner if the
 *     anchor failed at design time. The plan calls this out: editing
 *     manually overrides a failed anchor for what-if exploration only.
 *
 * Validation:
 *
 *   * `hasInvalid` rejects NaN / Infinity / empty strings via
 *     `Number.isFinite`. The Save button stays disabled while any
 *     cell is non-finite — the operator never lands a NaN K into the
 *     scheduler (Rule #12 adversarial input hardening).
 *
 * @req SR-DSN-GAIN-SCHEDULE-UI-002 Rule #12 Rule #13 Rule #18 Rule #28 Rule #38
 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import type { GainTableJson } from '@/api/gainTable'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

export type GainControllerKind = GainTableJson['controller_kind']

/**
 * Anchor cell payload the host passes when it opens the editor. All
 * gain shapes are optional so the same prop can carry an LQR cell
 * (K + P populated), a three-loop cell (k_a..k_roll populated), or
 * an H∞ cell (A_K..D_K populated) — each editor mode reads only the
 * fields it cares about. `design_error` is surfaced so a sandbox edit
 * over a failed anchor still shows the failure context to the operator.
 */
export interface GainCellPayload {
  i_mach: number
  i_alt: number
  mach: number
  altitude_m: number
  K?: number[][] | null
  P?: number[][] | null
  k_a?: number | null
  k_q?: number | null
  k_d?: number | null
  k_roll?: number | null
  A_K?: number[][] | null
  B_K?: number[][] | null
  C_K?: number[][] | null
  D_K?: number[][] | null
  smc_K?: [number, number, number] | null
  smc_Phi?: [number, number, number] | null
  smc_eta?: number | null
  pid_kp_rate_pitch?: number | null
  pid_ki_rate_pitch?: number | null
  pid_kd_rate_pitch?: number | null
  pid_kp_rate_yaw?: number | null
  pid_ki_rate_yaw?: number | null
  pid_kd_rate_yaw?: number | null
  pid_kp_rate_roll?: number | null
  pid_ki_rate_roll?: number | null
  pid_kd_rate_roll?: number | null
  pid_k_att_pitch?: number | null
  pid_k_att_yaw?: number | null
  pid_k_att_roll?: number | null
  design_error?: string | null
}

/** Sliding-mode-control 7-scalar gain set (J-R-CTRL-1-WIRE-smc). */
export interface SmcGains {
  k_roll: number
  k_pitch: number
  k_yaw: number
  phi_roll: number
  phi_pitch: number
  phi_yaw: number
  eta: number
}

/** PID-cascade 12-scalar gain set (J-R-CTRL-1-WIRE-pid-cascade). */
export interface PidGains {
  kp_rate_pitch: number
  ki_rate_pitch: number
  kd_rate_pitch: number
  kp_rate_yaw: number
  ki_rate_yaw: number
  kd_rate_yaw: number
  kp_rate_roll: number
  ki_rate_roll: number
  kd_rate_roll: number
  k_att_pitch: number
  k_att_yaw: number
  k_att_roll: number
}

/** Zeroed PID-cascade gain set — the empty-state default. */
const ZERO_PID_GAINS: PidGains = {
  kp_rate_pitch: 0,
  ki_rate_pitch: 0,
  kd_rate_pitch: 0,
  kp_rate_yaw: 0,
  ki_rate_yaw: 0,
  kd_rate_yaw: 0,
  kp_rate_roll: 0,
  ki_rate_roll: 0,
  kd_rate_roll: 0,
  k_att_pitch: 0,
  k_att_yaw: 0,
  k_att_roll: 0,
}

/** Three-loop scalar gain set (mirrors `ThreeLoopScheduler` anchor). */
export interface ThreeLoopGains {
  k_a: number
  k_q: number
  k_d: number
  k_roll: number
}

interface Props {
  isOpen: boolean
  cell: GainCellPayload | null
  controllerKind: GainControllerKind
  /** Strict-mode lock — disables every input + shows the lock banner. */
  readonly?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  readonly: false,
})

/**
 * `save` payload carries the same (i_mach, i_alt) the host opened with
 * so the parent store can land the update at the right anchor without
 * having to remember which cell triggered the edit.
 */
export interface GainCellSavePayload {
  i_mach: number
  i_alt: number
  K?: number[][]
  k_a?: number
  k_q?: number
  k_d?: number
  k_roll?: number
  A_K?: number[][]
  B_K?: number[][]
  C_K?: number[][]
  D_K?: number[][]
  smc_K?: [number, number, number]
  smc_Phi?: [number, number, number]
  smc_eta?: number
  pid_kp_rate_pitch?: number
  pid_ki_rate_pitch?: number
  pid_kd_rate_pitch?: number
  pid_kp_rate_yaw?: number
  pid_ki_rate_yaw?: number
  pid_kd_rate_yaw?: number
  pid_kp_rate_roll?: number
  pid_ki_rate_roll?: number
  pid_kd_rate_roll?: number
  pid_k_att_pitch?: number
  pid_k_att_yaw?: number
  pid_k_att_roll?: number
}

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'save', edit: GainCellSavePayload): void
  (e: 'reset'): void
}>()

// ── Editing state ───────────────────────────────────────────────────
//
// Local deep copies of the cell's gain matrices / scalars. We never
// mutate the `cell` prop directly — the parent owns the catalog data
// and decides whether to land the `save` payload.

const editingK = ref<number[][] | null>(null)
const editingThreeLoop = ref<ThreeLoopGains>({
  k_a: 0,
  k_q: 0,
  k_d: 0,
  k_roll: 0,
})
const editingSmc = ref<SmcGains>({
  k_roll: 0,
  k_pitch: 0,
  k_yaw: 0,
  phi_roll: 0,
  phi_pitch: 0,
  phi_yaw: 0,
  eta: 0,
})
const editingPid = ref<PidGains>({ ...ZERO_PID_GAINS })

function canEditControllerKind(kind: GainControllerKind): boolean {
  return (
    kind === 'lqr' ||
    kind === 'three-loop' ||
    kind === 'sliding-mode-control' ||
    kind === 'pid-cascade'
  )
}

function syncFromCell(c: GainCellPayload | null): void {
  if (c === null) {
    editingK.value = null
    editingThreeLoop.value = { k_a: 0, k_q: 0, k_d: 0, k_roll: 0 }
    editingSmc.value = {
      k_roll: 0, k_pitch: 0, k_yaw: 0,
      phi_roll: 0, phi_pitch: 0, phi_yaw: 0, eta: 0,
    }
    editingPid.value = { ...ZERO_PID_GAINS }
    return
  }
  if (props.controllerKind === 'lqr' && Array.isArray(c.K)) {
    editingK.value = c.K.map((row) => [...row])
  } else if (props.controllerKind === 'three-loop') {
    editingThreeLoop.value = {
      k_a: c.k_a ?? 0,
      k_q: c.k_q ?? 0,
      k_d: c.k_d ?? 0,
      k_roll: c.k_roll ?? 0,
    }
  } else if (props.controllerKind === 'sliding-mode-control') {
    const k = Array.isArray(c.smc_K) ? c.smc_K : [0, 0, 0]
    const phi = Array.isArray(c.smc_Phi) ? c.smc_Phi : [0, 0, 0]
    editingSmc.value = {
      k_roll: k[0] ?? 0,
      k_pitch: k[1] ?? 0,
      k_yaw: k[2] ?? 0,
      phi_roll: phi[0] ?? 0,
      phi_pitch: phi[1] ?? 0,
      phi_yaw: phi[2] ?? 0,
      eta: c.smc_eta ?? 0,
    }
  } else if (props.controllerKind === 'pid-cascade') {
    editingPid.value = {
      kp_rate_pitch: c.pid_kp_rate_pitch ?? 0,
      ki_rate_pitch: c.pid_ki_rate_pitch ?? 0,
      kd_rate_pitch: c.pid_kd_rate_pitch ?? 0,
      kp_rate_yaw: c.pid_kp_rate_yaw ?? 0,
      ki_rate_yaw: c.pid_ki_rate_yaw ?? 0,
      kd_rate_yaw: c.pid_kd_rate_yaw ?? 0,
      kp_rate_roll: c.pid_kp_rate_roll ?? 0,
      ki_rate_roll: c.pid_ki_rate_roll ?? 0,
      kd_rate_roll: c.pid_kd_rate_roll ?? 0,
      k_att_pitch: c.pid_k_att_pitch ?? 0,
      k_att_yaw: c.pid_k_att_yaw ?? 0,
      k_att_roll: c.pid_k_att_roll ?? 0,
    }
  }
}

// Re-sync every time the cell prop changes (host opened a new anchor)
// AND every time the controller kind changes (LQR ↔ three-loop), so a
// state swap mid-flight cannot leak the wrong shape into the matrix
// editor.
watch(
  () => [props.cell, props.controllerKind] as const,
  ([c]) => syncFromCell(c),
  { immediate: true },
)

// ── Validation ──────────────────────────────────────────────────────

function isFiniteNumber(value: number | string): boolean {
  const n = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(n)
}

/**
 * True ⇒ at least one editable field is NaN / Infinity / empty. The
 * Save button binds `:disabled` to this so a non-finite K cell cannot
 * round-trip to the catalog (Rule #12 / Rule #13).
 */
const hasInvalid = computed<boolean>(() => {
  if (props.controllerKind === 'lqr' && editingK.value !== null) {
    for (const row of editingK.value) {
      for (const v of row) {
        if (!isFiniteNumber(v)) return true
      }
    }
    return false
  }
  if (props.controllerKind === 'three-loop') {
    const g = editingThreeLoop.value
    return !(
      isFiniteNumber(g.k_a) &&
      isFiniteNumber(g.k_q) &&
      isFiniteNumber(g.k_d) &&
      isFiniteNumber(g.k_roll)
    )
  }
  if (props.controllerKind === 'sliding-mode-control') {
    const g = editingSmc.value
    return !(
      isFiniteNumber(g.k_roll) &&
      isFiniteNumber(g.k_pitch) &&
      isFiniteNumber(g.k_yaw) &&
      isFiniteNumber(g.phi_roll) &&
      isFiniteNumber(g.phi_pitch) &&
      isFiniteNumber(g.phi_yaw) &&
      isFiniteNumber(g.eta)
    )
  }
  if (props.controllerKind === 'pid-cascade') {
    const g = editingPid.value
    return !(
      isFiniteNumber(g.kp_rate_pitch) &&
      isFiniteNumber(g.ki_rate_pitch) &&
      isFiniteNumber(g.kd_rate_pitch) &&
      isFiniteNumber(g.kp_rate_yaw) &&
      isFiniteNumber(g.ki_rate_yaw) &&
      isFiniteNumber(g.kd_rate_yaw) &&
      isFiniteNumber(g.kp_rate_roll) &&
      isFiniteNumber(g.ki_rate_roll) &&
      isFiniteNumber(g.kd_rate_roll) &&
      isFiniteNumber(g.k_att_pitch) &&
      isFiniteNumber(g.k_att_yaw) &&
      isFiniteNumber(g.k_att_roll)
    )
  }
  return false
})

const saveDisabled = computed<boolean>(
  () => props.readonly || hasInvalid.value || !canEditControllerKind(props.controllerKind),
)

// ── Cell input handlers ─────────────────────────────────────────────
//
// We parse via `Number()` (not `parseFloat`) so trailing junk like
// `"1.5abc"` resolves to NaN — hasInvalid then flips and the Save
// button disables. Defensive: a blank input gives `Number("") === 0`,
// which is a legitimate edit; we accept it but the operator still
// sees the value flip to 0 in the field so there's no surprise.

function onKCellInput(i: number, j: number, raw: string): void {
  if (editingK.value === null) return
  const parsed = Number(raw)
  editingK.value[i][j] = Number.isFinite(parsed) ? parsed : NaN
}

// ── Save / close / reset ────────────────────────────────────────────

function onSave(): void {
  if (props.cell === null) return
  if (props.readonly) return // belt + suspenders, button is also disabled
  if (hasInvalid.value) return // double-guard: Rule #12

  if (props.controllerKind === 'lqr' && editingK.value !== null) {
    emit('save', {
      i_mach: props.cell.i_mach,
      i_alt: props.cell.i_alt,
      // Deep copy outwards so any subsequent local edit does not
      // mutate the parent's reference (Rule #15 root-cause: avoid
      // the F11 hazard of "everything else changed too").
      K: editingK.value.map((row) => [...row]),
    })
    emit('close')
    return
  }
  if (props.controllerKind === 'three-loop') {
    const g = editingThreeLoop.value
    emit('save', {
      i_mach: props.cell.i_mach,
      i_alt: props.cell.i_alt,
      k_a: g.k_a,
      k_q: g.k_q,
      k_d: g.k_d,
      k_roll: g.k_roll,
    })
    emit('close')
    return
  }
  if (props.controllerKind === 'sliding-mode-control') {
    const g = editingSmc.value
    emit('save', {
      i_mach: props.cell.i_mach,
      i_alt: props.cell.i_alt,
      smc_K: [g.k_roll, g.k_pitch, g.k_yaw],
      smc_Phi: [g.phi_roll, g.phi_pitch, g.phi_yaw],
      smc_eta: g.eta,
    })
    emit('close')
    return
  }
  if (props.controllerKind === 'pid-cascade') {
    const g = editingPid.value
    emit('save', {
      i_mach: props.cell.i_mach,
      i_alt: props.cell.i_alt,
      pid_kp_rate_pitch: g.kp_rate_pitch,
      pid_ki_rate_pitch: g.ki_rate_pitch,
      pid_kd_rate_pitch: g.kd_rate_pitch,
      pid_kp_rate_yaw: g.kp_rate_yaw,
      pid_ki_rate_yaw: g.ki_rate_yaw,
      pid_kd_rate_yaw: g.kd_rate_yaw,
      pid_kp_rate_roll: g.kp_rate_roll,
      pid_ki_rate_roll: g.ki_rate_roll,
      pid_kd_rate_roll: g.kd_rate_roll,
      pid_k_att_pitch: g.k_att_pitch,
      pid_k_att_yaw: g.k_att_yaw,
      pid_k_att_roll: g.k_att_roll,
    })
    emit('close')
    return
  }
  // View-only controller kinds fall through. The Save button stays
  // disabled in the template, so this branch is defensive only.
}

function onClose(): void {
  emit('close')
}

function onReset(): void {
  emit('reset')
}

// ── ESC-to-close (parity with SaveScenarioDialog / WizardDiffModal) ──

function onDocKey(e: KeyboardEvent): void {
  if (props.isOpen && e.key === 'Escape') {
    e.preventDefault()
    emit('close')
  }
}

onMounted(() => {
  if (typeof document !== 'undefined') {
    document.addEventListener('keydown', onDocKey)
  }
})
onUnmounted(() => {
  if (typeof document !== 'undefined') {
    document.removeEventListener('keydown', onDocKey)
  }
})

// ── Display helpers ─────────────────────────────────────────────────

const machText = computed(() =>
  props.cell ? props.cell.mach.toFixed(2) : '—',
)
const altitudeKmText = computed(() =>
  props.cell ? (props.cell.altitude_m / 1000).toFixed(1) : '—',
)
const ariaTitle = computed(() => {
  if (!props.cell) return t('gainCell.ariaDefault')
  return t('gainCell.aria', { mach: machText.value, alt: props.cell.altitude_m.toFixed(0) })
})
</script>

<template>
  <Transition name="gain-cell-editor-fade">
    <div
      v-if="isOpen && cell"
      class="gain-cell-editor-backdrop"
      role="dialog"
      aria-modal="true"
      :aria-label="ariaTitle"
      data-testid="gain-cell-editor"
      @click.self="onClose"
    >
      <div class="gain-cell-editor-modal" data-testid="gain-cell-editor-modal">
        <header class="gain-cell-editor-header">
          <h2 id="gain-cell-editor-title" data-testid="gain-cell-editor-title">
            {{ t('gainCell.heading', { mach: machText, km: altitudeKmText }) }}
          </h2>
          <button
            type="button"
            class="gain-cell-editor-close"
            :aria-label="t('gainCell.close')"
            data-testid="gain-cell-editor-close"
            @click="onClose"
          >
            ×
          </button>
        </header>

        <div
          v-if="cell.design_error"
          class="gain-cell-editor-banner gain-cell-editor-banner-error"
          role="alert"
          data-testid="gain-cell-editor-design-error"
        >
          {{ t('gainCell.designError', { error: cell.design_error }) }}
        </div>

        <div
          v-if="readonly"
          class="gain-cell-editor-banner gain-cell-editor-banner-warning"
          role="status"
          data-testid="gain-cell-editor-readonly-banner"
        >
          {{ t('gainCell.readonly') }}
        </div>

        <!-- LQR K matrix editor (3 × 6) -->
        <div
          v-if="controllerKind === 'lqr' && editingK !== null"
          class="gain-cell-editor-matrix"
          data-testid="gain-cell-editor-lqr-panel"
        >
          <label class="gain-cell-editor-section-label">{{ t('gainCell.kMatrixLabel') }}</label>
          <table
            class="gain-cell-editor-matrix-table"
            :aria-label="t('gainCell.kMatrixAria')"
          >
            <tbody>
              <tr v-for="(row, i) in editingK" :key="`k-row-${i}`">
                <td v-for="(_, j) in row" :key="`k-cell-${i}-${j}`">
                  <input
                    type="number"
                    step="0.01"
                    :value="editingK[i][j]"
                    :disabled="readonly"
                    :aria-label="t('gainCell.kCellAria', { i: i + 1, j: j + 1 })"
                    :data-testid="`gain-cell-editor-k-${i}-${j}`"
                    @input="(e) => onKCellInput(i, j, (e.target as HTMLInputElement).value)"
                  />
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- Three-loop scalar editor (k_a, k_q, k_d, k_roll) -->
        <div
          v-if="controllerKind === 'three-loop'"
          class="gain-cell-editor-scalars"
          data-testid="gain-cell-editor-three-loop-panel"
        >
          <label>
            <span class="gain-cell-editor-scalar-label">K_a</span>
            <input
              v-model.number="editingThreeLoop.k_a"
              type="number"
              step="0.01"
              :disabled="readonly"
              :aria-label="t('gainCell.kaAria')"
              data-testid="gain-cell-editor-k-a"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">K_q</span>
            <input
              v-model.number="editingThreeLoop.k_q"
              type="number"
              step="0.01"
              :disabled="readonly"
              :aria-label="t('gainCell.kqAria')"
              data-testid="gain-cell-editor-k-q"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">K_d</span>
            <input
              v-model.number="editingThreeLoop.k_d"
              type="number"
              step="0.01"
              :disabled="readonly"
              :aria-label="t('gainCell.kdAria')"
              data-testid="gain-cell-editor-k-d"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">K_roll</span>
            <input
              v-model.number="editingThreeLoop.k_roll"
              type="number"
              step="0.01"
              :disabled="readonly"
              :aria-label="t('gainCell.krollAria')"
              data-testid="gain-cell-editor-k-roll"
            />
          </label>
        </div>

        <!-- Sliding-mode-control 7-scalar editor (J-R-CTRL-1-WIRE-smc):
             K_{roll,pitch,yaw} robust gains + Phi_{roll,pitch,yaw}
             boundary layers + scalar eta reaching gain. -->
        <div
          v-if="controllerKind === 'sliding-mode-control'"
          class="gain-cell-editor-scalars"
          data-testid="gain-cell-editor-smc-panel"
        >
          <label>
            <span class="gain-cell-editor-scalar-label">K_roll</span>
            <input
              v-model.number="editingSmc.k_roll"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-smc-k-roll"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">K_pitch</span>
            <input
              v-model.number="editingSmc.k_pitch"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-smc-k-pitch"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">K_yaw</span>
            <input
              v-model.number="editingSmc.k_yaw"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-smc-k-yaw"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">Φ_roll</span>
            <input
              v-model.number="editingSmc.phi_roll"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-smc-phi-roll"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">Φ_pitch</span>
            <input
              v-model.number="editingSmc.phi_pitch"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-smc-phi-pitch"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">Φ_yaw</span>
            <input
              v-model.number="editingSmc.phi_yaw"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-smc-phi-yaw"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">η</span>
            <input
              v-model.number="editingSmc.eta"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-smc-eta"
            />
          </label>
        </div>

        <!-- PID-cascade 12-scalar editor (J-R-CTRL-1-WIRE-pid-cascade).
             Inner rate-loop Kp/Ki/Kd per axis + outer attitude-loop K_att
             per axis. pitch≡yaw for a cruciform airframe but every axis is
             individually editable in the sandbox (Rule #34). -->
        <div
          v-if="controllerKind === 'pid-cascade'"
          class="gain-cell-editor-scalars"
          data-testid="gain-cell-editor-pid-panel"
        >
          <label>
            <span class="gain-cell-editor-scalar-label">Kp_rate_pitch</span>
            <input
              v-model.number="editingPid.kp_rate_pitch"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-pid-kp-rate-pitch"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">Ki_rate_pitch</span>
            <input
              v-model.number="editingPid.ki_rate_pitch"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-pid-ki-rate-pitch"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">Kd_rate_pitch</span>
            <input
              v-model.number="editingPid.kd_rate_pitch"
              type="number"
              step="0.001"
              :disabled="readonly"
              data-testid="gain-cell-editor-pid-kd-rate-pitch"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">Kp_rate_yaw</span>
            <input
              v-model.number="editingPid.kp_rate_yaw"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-pid-kp-rate-yaw"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">Ki_rate_yaw</span>
            <input
              v-model.number="editingPid.ki_rate_yaw"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-pid-ki-rate-yaw"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">Kd_rate_yaw</span>
            <input
              v-model.number="editingPid.kd_rate_yaw"
              type="number"
              step="0.001"
              :disabled="readonly"
              data-testid="gain-cell-editor-pid-kd-rate-yaw"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">Kp_rate_roll</span>
            <input
              v-model.number="editingPid.kp_rate_roll"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-pid-kp-rate-roll"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">Ki_rate_roll</span>
            <input
              v-model.number="editingPid.ki_rate_roll"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-pid-ki-rate-roll"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">Kd_rate_roll</span>
            <input
              v-model.number="editingPid.kd_rate_roll"
              type="number"
              step="0.001"
              :disabled="readonly"
              data-testid="gain-cell-editor-pid-kd-rate-roll"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">K_att_pitch</span>
            <input
              v-model.number="editingPid.k_att_pitch"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-pid-k-att-pitch"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">K_att_yaw</span>
            <input
              v-model.number="editingPid.k_att_yaw"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-pid-k-att-yaw"
            />
          </label>
          <label>
            <span class="gain-cell-editor-scalar-label">K_att_roll</span>
            <input
              v-model.number="editingPid.k_att_roll"
              type="number"
              step="0.1"
              :disabled="readonly"
              data-testid="gain-cell-editor-pid-k-att-roll"
            />
          </label>
        </div>

        <!-- H∞ placeholder — Rule #38 honesty: ship a clear "not yet"
             surface rather than render an empty editor. -->
        <div
          v-if="controllerKind === 'h-infinity'"
          class="gain-cell-editor-hinf-note"
          data-testid="gain-cell-editor-hinf-note"
        >
          {{ t('gainCell.hinfNote') }}
        </div>
        <div
          v-else-if="!canEditControllerKind(controllerKind)"
          class="gain-cell-editor-hinf-note"
          data-testid="gain-cell-editor-unsupported-note"
        >
          {{ t('gainCell.unsupportedController', { kind: controllerKind }) }}
        </div>

        <footer class="gain-cell-editor-footer">
          <button
            type="button"
            class="gain-cell-editor-button"
            :disabled="readonly"
            data-testid="gain-cell-editor-reset"
            @click="onReset"
          >
            {{ t('gainCell.reset') }}
          </button>
          <button
            type="button"
            class="gain-cell-editor-button"
            data-testid="gain-cell-editor-cancel"
            @click="onClose"
          >
            {{ t('gainCell.cancel') }}
          </button>
          <button
            type="button"
            class="gain-cell-editor-button gain-cell-editor-button-primary"
            :disabled="saveDisabled"
            data-testid="gain-cell-editor-save"
            @click="onSave"
          >
            {{ t('gainCell.save') }}
          </button>
        </footer>
      </div>
    </div>
  </Transition>
</template>

<style scoped>
.gain-cell-editor-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.55);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
}

.gain-cell-editor-modal {
  background: var(--color-graphite-surface, #1a1a1a);
  color: var(--color-text-primary, #f5f5f5);
  border: 1px solid var(--color-line, #2d2d2d);
  border-radius: 8px;
  padding: 20px;
  min-width: 500px;
  max-width: 720px;
  max-height: 80vh;
  overflow: auto;
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.5);
}

.gain-cell-editor-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
}

.gain-cell-editor-header h2 {
  font-size: 14px;
  font-weight: 600;
  margin: 0;
}

.gain-cell-editor-close {
  background: transparent;
  color: inherit;
  border: none;
  font-size: 22px;
  line-height: 1;
  cursor: pointer;
  padding: 4px 8px;
  border-radius: 4px;
}
.gain-cell-editor-close:hover,
.gain-cell-editor-close:focus {
  background: var(--color-graphite-tint, rgba(255, 255, 255, 0.08));
  outline: none;
}

.gain-cell-editor-banner {
  padding: 8px 12px;
  margin-bottom: 12px;
  border-radius: 4px;
  font-size: 12px;
}
.gain-cell-editor-banner-error {
  background: rgba(127, 29, 29, 0.85);
  color: #fee2e2;
}
.gain-cell-editor-banner-warning {
  background: rgba(120, 53, 15, 0.85);
  color: #fef3c7;
}

.gain-cell-editor-section-label {
  display: block;
  margin-bottom: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary, #cbd5e1);
}

.gain-cell-editor-matrix-table {
  border-collapse: collapse;
  margin: 4px 0 12px;
}
.gain-cell-editor-matrix-table td {
  padding: 2px;
}
.gain-cell-editor-matrix-table input {
  width: 78px;
  padding: 4px 6px;
  font-family: monospace;
  font-size: 12px;
}

.gain-cell-editor-scalars {
  display: grid;
  grid-template-columns: repeat(2, minmax(140px, 1fr));
  gap: 12px;
}
.gain-cell-editor-scalars label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px;
  background: var(--color-graphite-deeper, rgba(255, 255, 255, 0.03));
  border-radius: 4px;
}
.gain-cell-editor-scalar-label {
  font-family: monospace;
  font-size: 12px;
  color: var(--color-text-secondary, #cbd5e1);
}
.gain-cell-editor-scalars input {
  width: 110px;
  padding: 4px 6px;
  font-family: monospace;
  font-size: 12px;
}

.gain-cell-editor-hinf-note {
  padding: 12px;
  background: var(--color-graphite-deeper, rgba(255, 255, 255, 0.03));
  border: 1px dashed var(--color-line, #2d2d2d);
  border-radius: 4px;
  font-size: 12px;
  color: var(--color-text-secondary, #cbd5e1);
}

.gain-cell-editor-footer {
  display: flex;
  gap: 12px;
  justify-content: flex-end;
  margin-top: 20px;
  border-top: 1px solid var(--color-line, #2d2d2d);
  padding-top: 16px;
}

.gain-cell-editor-button {
  padding: 8px 16px;
  border-radius: 4px;
  cursor: pointer;
  font-size: 12px;
  border: 1px solid var(--color-line, #2d2d2d);
  background: var(--color-graphite-tint, rgba(255, 255, 255, 0.05));
  color: var(--color-text-primary, #f5f5f5);
}
.gain-cell-editor-button:hover:not(:disabled) {
  background: var(--color-graphite-elevated, rgba(255, 255, 255, 0.1));
}
.gain-cell-editor-button-primary {
  background: #2563eb;
  border-color: #2563eb;
  color: #ffffff;
  font-weight: 600;
}
.gain-cell-editor-button-primary:hover:not(:disabled) {
  background: #1d4ed8;
  border-color: #1d4ed8;
}
.gain-cell-editor-button:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.gain-cell-editor-fade-enter-active,
.gain-cell-editor-fade-leave-active {
  transition: opacity 0.15s ease;
}
.gain-cell-editor-fade-enter-from,
.gain-cell-editor-fade-leave-to {
  opacity: 0;
}
</style>
