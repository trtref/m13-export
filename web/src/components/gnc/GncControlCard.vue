<script setup lang="ts">
/**
 * Stage 3 — GNC Control Card — `J-GNC-LIVE-LAB.2.B.{1,2,3,4}`.
 *
 * Real card on the GNC Live Lab dock. Wraps `GncStepCard` (slice
 * 2.B.0) and exposes the operator-facing tuning surface for every
 * controller in `RUNNABLE_CONTROL_BACKENDS` minus `passthrough` (the
 * "no control" baseline lives on the Live Comparison reference
 * trajectory, never as an operator choice for the current run):
 *
 *   * PID Cascade — outer-loop {kp, ki, kd} broadcast essentials.
 *   * LQR — `lqrQDiag[0]` + `lqrRDiag[0]` raw essentials.
 *   * INDI — `indi.omegaDotCutoffHz` raw essential.
 *   * SMC — `smc.eta` raw essential.
 *   * LMPC — `lmpc.attitudeIntegralGain` raw essential.
 *   * Three-loop / H∞ — placeholder note (no scalar peer to
 *     the others; tuning lives on Page 3.4 / Page 3.4b).
 *
 * Chips are computed FROM `useAlgorithmRegistry('control', ...)`
 * (Rule #84 SSOT mirror) with the stability filter wired reactively.
 *
 *   * stability filter (Rule #18 reactive): `_presetId()` resolves
 *     the rocket id, `useRocketStore.propertiesFor(id)` lazy-fetches
 *     the catalog stability classification, `useDesignFeedback`
 *     publishes the live WASM static-margin, the combined
 *     `stabilityFilters` getter feeds both `useAlgorithmRegistry` AND
 *     a second-pass `filterByStability(...)` so a controller
 *     incompatible with the rocket's derived class is removed the
 *     moment the properties land — bit-exact with Page34Control.
 * Board/firmware compatibility is intentionally absent here. It belongs to
 * the later hardware-binding lifecycle and cannot feed back into GNC design.
 *
 * Surfaced in the PID-cascade Advanced section (J-OOSC, 2026-06-23):
 *   * Per-axis PID (`kp_pitch` / `ki_yaw` / ...) editor — the Kp/Ki/Kd
 *     grid writes `control.perAxisGains` → `control_params` kp_pitch/...
 *     (the same two-stage broadcast→per-axis precedence as the C++
 *     `gnc_factories._apply_pid_gains`); empty cell ⇒ broadcast (Rule #20).
 *   * Controllers expose a body-moment contract. Allocator→plant realization
 *     is enforced by GncAllocationCard and the run preflight, where the
 *     physical actuator model is actually known.
 *
 * Out of scope (tracked deferral):
 *   * Gain-schedule 2D cell editor (`MOCK_DEBT::gain-schedule-2d-editor-
 *     pending`) — the Static⟷Schedule toggle ships; the per-cell heatmap
 *     editor is the deferred follow-up.
 *
 * @req Rule #1 Rule #18 Rule #23 Rule #34 Rule #36 Rule #38 Rule #84 Rule #94
 */
import { computed, defineAsyncComponent, ref, watchEffect } from 'vue'

import GncStepCard from './GncStepCard.vue'
import GncClosedLoopPreview from './GncClosedLoopPreview.vue'
import {
  useAlgorithmRegistry,
  filterByStability,
} from '@/composables/useAlgorithmRegistry'
import { t } from '@/i18n/useI18n'
import type { ControlBackend, ControlSpec } from '@/types/gnc'
import type { AerodynamicsSpec } from '@/types/vehicle'
import { designThreeLoopFromAero } from '@/api/controlsPreview'
import type { AttitudeController, AirframeProvenance } from '@/api/controlsPreview'
import { useGncStore } from '@/stores/useGncStore'
import { useGncLiveComparison } from '@/stores/useGncLiveComparison'
import { useGncFieldValidation } from '@/composables/useGncFieldValidation'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { resolveLineagePresetId } from '@/composers/lineage'
import { classifyFromLiveMargin } from '@/composers/stabilityReconciliation'
import { resolveStaticStabilityAuthority } from '@/composers/staticStabilityAuthority'
import { useRocketStore } from '@/stores/useRocketStore'
import { useDesignFeedback } from '@/lib/wasm/useDesignFeedback'
import { vehicleDraftToDesignSpec } from '@/composers/draftToDesignSpec'
import { getDefaultLaunchAngleDeg } from '@/composers/familyDesignProfile'

// J-GNC-LIVE-LAB.CONTROL-PANES — 5 specialised tuning panes lazy-loaded.
// Each pane is the canonical authoring surface Page34Control uses today;
// the Card surfaces the essentials inline for the casual operator and
// reveals the heavy pane under a per-backend Advanced collapsible. Same
// `defineAsyncComponent` pattern as SEEKER-EXPERT + GAINSCHEDULE-MIGRATION
// — Rule #23 reuse so a future panel-shape change lands in one place.
const LqrTuningPane = defineAsyncComponent(
  () => import('@/components/wizard/controller_panes/LqrTuningPane.vue'),
)
const MpcTuningPane = defineAsyncComponent(
  () => import('@/components/wizard/controller_panes/MpcTuningPane.vue'),
)
const SmcTuningPane = defineAsyncComponent(
  () => import('@/components/wizard/controller_panes/SmcTuningPane.vue'),
)
const IndiInspectorPane = defineAsyncComponent(
  () => import('@/components/wizard/controller_panes/IndiInspectorPane.vue'),
)
const AttitudeDesignSummary = defineAsyncComponent(
  () => import('@/components/wizard/controller_panes/AttitudeDesignSummary.vue'),
)
// J-R-CTRL-1-WIRE-pid-cascade (card merge) — the Mach×altitude gain-schedule
// editor now lives INSIDE the Control card (the Static⟷Schedule toggle + the
// schedule it drives belong together — they were two separate inspector
// sections before). Thin wrapper that lazy-loads the heavy heatmap editor on
// expand, so co-locating it here costs nothing until the operator opens it.
const GncGainSchedulePanel = defineAsyncComponent(
  () => import('@/components/gnc/GncGainSchedulePanel.vue'),
)

// Same enum Page34Control consumes — every attitude-family controller
// gets the design-from-aero summary (LQR/LMPC/H∞/SMC). Bit-exact mirror
// (Rule #23 single source — drift would silently show / hide the panel
// for the wrong backend).
const ATTITUDE_FAMILY: readonly ControlBackend[] = [
  'lqr',
  'linear-mpc',
  'h-infinity',
  'sliding-mode-control',
] as const

const gnc = useGncStore()
const live = useGncLiveComparison()
const vehicle = useVehicleStore()
const rocket = useRocketStore()
const feedback = useDesignFeedback()

// ── Stability filter wiring (Rule #18 reactive — slice 2.B.4) ────────
//
// Resolve the catalog id the same way Page34Control does, lazy-load
// its properties on first need, and read the DERIVED stability
// classification. Null (custom in-wizard rocket / legacy) ⇒ the
// filter falls back to the live WASM static margin only.
//
// `_presetId()` mirrors Page34Control::_presetId verbatim:
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — lineage-aware
// resolution (library-clone → cloneSource, family-default →
// representativeId, scratch → null) → rocket.selectedId (rocket library
// pick) → rocket.defaultRocketId (initial fallback) → null (custom
// from-scratch). Rule #36 honest: null is null, NOT a fabricated
// 'single_stage_tactical' default (the J-FIX-FAMILY-AS-ID 2026-06-04
// catastrophic fix).
function _presetId(): string | null {
  return (
    resolveLineagePresetId(vehicle.draft)
    ?? rocket.selectedId
    ?? rocket.defaultRocketId
    ?? null
  )
}

watchEffect(() => {
  const id = _presetId()
  if (!id) return
  rocket.propertiesFor(id).catch(() => {})
})

const resolvedStability = computed(() => {
  const id = _presetId()
  return resolveStaticStabilityAuthority({
    draft: vehicle.draft,
    baseline: vehicle.baseline,
    catalogStability: id ? rocket.propertiesById[id]?.stability : null,
    liveFull: feedback.staticMarginFull?.value ?? null,
    liveDry: feedback.staticMarginDry?.value ?? null,
  })
})

const resolvedWorstMarginCal = computed<number | null>(() => {
  const full = resolvedStability.value.full?.static_margin_calibers
  const dry = resolvedStability.value.dry?.static_margin_calibers
  if (full == null || dry == null) return null
  if (!Number.isFinite(full) || !Number.isFinite(dry)) return null
  return Math.min(full, dry)
})

const resolvedStabilityClassification = computed(() => {
  const fromMargin = classifyFromLiveMargin(resolvedWorstMarginCal.value)
  if (fromMargin) return fromMargin
  // During the brief catalog-baseline load, retain the catalog's fail-safe
  // controller restriction even though numeric CP/CG/SM remains withheld.
  // Once baseline resolves, the shared authority resolver either confirms
  // the full aero payload or invalidates the catalog after an edit.
  if (
    vehicle.draft.physicsLineage?.kind === 'library-clone'
    && vehicle.baseline == null
  ) {
    const id = _presetId()
    return id
      ? (rocket.propertiesById[id]?.stability?.classification ?? null)
      : null
  }
  return null
})

// Live WASM static-margin: feeds the `staticMarginCal` filter input
// for custom (no-catalog-classification) rockets. The launch angle
// keeps the static-margin computation consistent with what Stage 1.9
// shows (same operator-facing number across pages).
watchEffect(() => {
  const designSpec = vehicleDraftToDesignSpec(vehicle.draft)
  if (!designSpec) {
    feedback.clear?.()
    return
  }
  const launchAngle = getDefaultLaunchAngleDeg(vehicle.draft.family)
  const cdMult =
    (vehicle.draft.aerodynamics as AerodynamicsSpec | null)?.caMultiplier ?? 1.0
  feedback.update(designSpec, launchAngle, cdMult)
})

const stabilityFilters = computed(() => ({
  staticMarginCal: resolvedWorstMarginCal.value,
  stabilizationMode:
    (vehicle.draft.aerodynamics as AerodynamicsSpec | null)?.stabilizationMode ?? null,
  classification: resolvedStabilityClassification.value,
}))

/**
 * Chips computed FROM the algorithm registry (Rule #84 SSOT mirror)
 * with the stability filter wired REACTIVELY. The registry
 * itself applies the filters once (snapshot at fetch time + reactive
 * re-derive on filter change); we run `filterByStability` AGAIN
 * downstream so the picker re-narrows the moment a late catalog-
 * properties fetch resolves (M1 pattern from Page34Control). The
 * `passthrough` controller is skipped — "no control" is the
 * comparison reference's job, not an operator choice.
 */
const { algorithms, boardIncompatibilityReason } =
  useAlgorithmRegistry(
    'control',
    undefined,
    () => stabilityFilters.value,
  )

const chips = computed<
  ReadonlyArray<{
    id: ControlBackend
    label: string
    runtimeRunnable: boolean
    incompatibilityReason?: string
  }>
>(() =>
  filterByStability('control', algorithms.value, stabilityFilters.value)
    .filter((a) => a.id !== 'passthrough')
    .map((a) => ({
      id: a.id as ControlBackend,
      label: a.display_name,
      runtimeRunnable: a.runnable !== false,
      // Controllers emit a generic body-moment contract. Physical actuator
      // backing is therefore validated at allocator→plant selection, not by a
      // fabricated per-controller actuator capability.
      incompatibilityReason:
        (a.runnable === false
          ? (a.reason
            ?? 'This catalog entry is a design-time tool and cannot run in the closed-loop simulator.')
          : null)
        ?? boardIncompatibilityReason(a.id)
        ?? undefined,
    })),
)

const props = withDefaults(
  defineProps<{
    /** Marks the card as the focused editing surface (cyan accent). */
    active?: boolean
    /**
     * Catalog/reference mode: values remain inspectable, but every
     * authoring write is blocked locally so the surrounding inspector
     * does not need to grey out the whole card.
     */
    readOnly?: boolean
  }>(),
  { active: false, readOnly: false },
)

const isReadOnly = computed<boolean>(() => props.readOnly)
const readOnlyControlTitle = computed<string | undefined>(() =>
  isReadOnly.value ? t('gncControlCard.readOnlyControl') : undefined,
)

// Local picker-open state — re-opens when the operator clicks
// "Change" on the underlying GncStepCard.
const pickerOpen = ref<boolean>(false)

const selectedBackend = computed<ControlBackend | null>(
  () => gnc.draft.control?.backend ?? null,
)

const selectedLabel = computed<string | null>(() => {
  const id = selectedBackend.value
  if (id === null) return null
  const chip = chips.value.find((c) => c.id === id)
  // For unknown ids (registry still loading on first paint), show
  // the raw id so the operator sees something honest rather than
  // the picker re-opening blindly — Rule #38 + #36.
  return chip ? chip.label : String(id)
})

/**
 * Pick a controller. Seeds reasonable defaults — Rule #94 shroud #1
 * "starting point": the operator never lands on zeros / "scratch
 * authoring", they always start from a value the chart can render.
 *
 * Three-loop carries no scalar essentials in the MVP — the
 * Page34bGainSchedule surface is where its real tuning happens.
 */
function selectBackend(id: ControlBackend): void {
  if (isReadOnly.value) return
  const chip = chips.value.find((candidate) => candidate.id === id)
  if (!chip || !chip.runtimeRunnable || chip.incompatibilityReason) return
  const existing = gnc.draft.control
  // Preserve gains across a switch — operator may swap PID ↔ LQR and
  // want to keep their PID broadcast around. Backend-specific fields
  // (lqr_q_diag / lqr_r_diag) live alongside on the same ControlSpec
  // (see §14-C: the spec is a "union of all backends" — we only
  // expose the slice that matches the current id).
  const next: ControlSpec = {
    backend: id,
    gains: existing?.gains ?? { kp: 1.5, ki: 0.05, kd: 0.4 },
    ...(existing ?? {}),
  }
  next.backend = id  // overwrite even if existing carried a different backend
  gnc.update({ control: next })
  pickerOpen.value = false
}

function onChange(): void {
  if (isReadOnly.value) return
  pickerOpen.value = true
}

// ── Control-start delay t_ctrl (J-GNC-CTRL-START-DELAY, Rule #105) ─────
//
// GNC control-start delay (s), the M130 launch-guard equivalent. General
// to EVERY controller (not a PID/LQR/guidance knob), so it lives at the
// ControlSpec top level and renders above the per-backend knobs. The
// runner holds guidance/control/allocation un-fired and the actuators
// neutral until sim time reaches this value — enforced at the
// ClosedLoopRunner tick, not the autopilot factory. 0 ⇒ armed from t=0.
const CONTROL_START_DELAY_MAX = 5.0
const controlStartDelayS = computed<number>(() => {
  const c = gnc.draft.control as unknown as { controlStartDelayS?: number } | null
  const v = c?.controlStartDelayS
  return typeof v === 'number' && isFinite(v) ? v : 0
})

function updateControlStartDelayS(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as Record<string, unknown> | null
  if (!existing) return
  const clamped = Number.isFinite(value)
    ? Math.min(Math.max(value, 0), CONTROL_START_DELAY_MAX)
    : 0
  gnc.update({
    control: { ...(existing as object), controlStartDelayS: clamped } as unknown as ControlSpec,
  })
}

// ── PID essentials ────────────────────────────────────────────────────

const pidKp = computed<number>(() => controlParamNumber('pid_kp') ?? gnc.draft.control?.gains?.kp ?? 1.5)
const pidKi = computed<number>(() => controlParamNumber('pid_ki') ?? gnc.draft.control?.gains?.ki ?? 0.05)
const pidKd = computed<number>(() => controlParamNumber('pid_kd') ?? gnc.draft.control?.gains?.kd ?? 0.4)
const controlParamsBag = computed<Record<string, unknown> | null>(() => {
  const raw = (gnc.draft.control as unknown as
    | { params?: Record<string, unknown> }
    | null
    | undefined)?.params
  return raw && typeof raw === 'object' ? raw : null
})

function controlParamNumber(key: string): number | null {
  const value = controlParamsBag.value?.[key]
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

const pidBroadcastIsCatalogAuthored = computed<boolean>(() => {
  const bag = controlParamsBag.value
  if (!bag) return false
  return (['pid_kp', 'pid_ki', 'pid_kd'] as const).some((key) => {
    const value = bag[key]
    return typeof value === 'number' && Number.isFinite(value)
  })
})
const showPidBroadcastFallbackNote = computed<boolean>(() => {
  const bag = controlParamsBag.value
  return (
    selectedBackend.value === 'pid-cascade' &&
    bag !== null &&
    Object.keys(bag).length > 0 &&
    !pidBroadcastIsCatalogAuthored.value
  )
})

// H8 (Rule #13 + #94) + F-FE-5 (Rule #32 envelope): per-field validation for
// PID essentials. The `max: 1000` mirrors the server Pydantic envelope
// (`ControlParams.pid_kp/ki/kd` ge=0.0, le=1000.0 — schemas.py) so an
// out-of-range gain surfaces a LOUD inline error at the point of entry
// (Rule #13) instead of silently failing the run with a 422 the operator
// cannot trace. The HTML inputs carry the matching `max="1000"` (spinner +
// native form validation); we deliberately do NOT clamp the typed value
// (Rule #34 sandbox: the operator sees their value + the error, never a
// silent rewrite).
const PID_GAIN_MAX = 1000
const pidKpValid = useGncFieldValidation(pidKp, { min: 0, max: PID_GAIN_MAX })
const pidKiValid = useGncFieldValidation(pidKi, { min: 0, max: PID_GAIN_MAX })
const pidKdValid = useGncFieldValidation(pidKd, { min: 0, max: PID_GAIN_MAX })

function updatePid(patch: { kp?: number; ki?: number; kd?: number }): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control
  if (!existing) return
  const existingParams = (existing as unknown as {
    params?: Record<string, unknown>
  }).params
  const nextParams =
    existingParams && typeof existingParams === 'object'
      ? { ...existingParams }
      : undefined
  if (nextParams) {
    if (typeof patch.kp === 'number' && Number.isFinite(patch.kp)) {
      nextParams.pid_kp = patch.kp
    }
    if (typeof patch.ki === 'number' && Number.isFinite(patch.ki)) {
      nextParams.pid_ki = patch.ki
    }
    if (typeof patch.kd === 'number' && Number.isFinite(patch.kd)) {
      nextParams.pid_kd = patch.kd
    }
  }
  gnc.update({
    control: {
      ...existing,
      ...(nextParams ? { params: nextParams } : {}),
      gains: {
        ...(existing.gains ?? { kp: 1.5, ki: 0.05, kd: 0.4 }),
        ...patch,
      },
    },
  })
}

// ── Gain source mode (J-R-CTRL-1-WIRE-pid-cascade + Rule #46) ────────
//
// The operator-facing model is deliberately binary:
// true ⇒ SCHEDULE: the Mach×altitude table drives the controller.
// false/legacy undefined ⇒ STATIC: scalar gains drive flight and suppress
// sidecars. The API may still accept an omitted legacy flag, but catalog-policy
// resolution is not an authoring mode and must not appear as a third choice.
type GainSourceMode = 'static' | 'schedule'

const emit = defineEmits<{
  (event: 'gain-source-changed', mode: GainSourceMode): void
}>()

const GAIN_SCHEDULE_MODE_BACKENDS = new Set<string>([
  'pid-cascade',
  'lqr',
  'three-loop',
  'h-infinity',
  'sliding-mode-control',
])

const scheduleMode = computed<GainSourceMode>(() => {
  const flag = gnc.draft.control?.gainScheduleEnabled
  if (flag === true) return 'schedule'
  return 'static'
})
const isScheduleMode = computed<boolean>(() => scheduleMode.value === 'schedule')
const isExplicitStaticMode = computed<boolean>(() => scheduleMode.value === 'static')
const supportsGainScheduleMode = computed<boolean>(() => {
  const backend = selectedBackend.value
  return backend !== null && GAIN_SCHEDULE_MODE_BACKENDS.has(backend)
})
const scalarInputsReadOnly = computed<boolean>(() =>
  isReadOnly.value || (supportsGainScheduleMode.value && !isExplicitStaticMode.value),
)
const staticSourceVisible = computed<boolean>(() =>
  !supportsGainScheduleMode.value || isExplicitStaticMode.value,
)
const staticAdvancedVisible = computed<boolean>(() => staticSourceVisible.value)
const scheduleModeLabel = computed<string>(() => {
  if (!supportsGainScheduleMode.value) return t('gncControlCard.gainModeStatic')
  if (isExplicitStaticMode.value) return t('gncControlCard.gainModeStatic')
  return t('gncControlCard.gainModeSchedule')
})
const controlOverviewItems = computed<ReadonlyArray<{ label: string; value: string }>>(() => [
  {
    label: t('gncControlCard.overviewController'),
    value: selectedLabel.value ?? '—',
  },
  {
    label: t('gncControlCard.overviewGainSource'),
    value: scheduleModeLabel.value,
  },
  {
    label: t('gncControlCard.overviewInputs'),
    value: supportsGainScheduleMode.value && !isExplicitStaticMode.value
      ? t('gncControlCard.overviewInputsNotApplicable')
      : isReadOnly.value
        ? t('gncControlCard.overviewInputsLocked')
        : t('gncControlCard.overviewInputsEditable'),
  },
])

function setScheduleMode(mode: GainSourceMode): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control
  if (!existing) return
  const next = { ...existing } as ControlSpec & { gainScheduleEnabled?: boolean }
  next.gainScheduleEnabled = mode === 'schedule'
  gnc.update({ control: next })
  // Same-tick semantic event: the parent must detach the old trajectory and
  // KPIs before debounce/request construction. The reactive watcher remains
  // a backstop, not the only invalidation mechanism (Rule #73).
  emit('gain-source-changed', mode)
}

// ── LQR essentials (option B — raw diag values, no intent layer) ──────

/**
 * Read the first rate-state weight from `lqr_q_diag` (index 0 in the
 * 6-element diagonal that maps to [δθ; ω]). A missing diag ⇒ the C++
 * canonical default 0.1 (per `Page34Control.vue::DEFAULT_LQR_Q_DIAG`).
 * Exposed as the dominant rate-state weight — the single knob with
 * the largest visible effect on autopilot stiffness.
 */
const lqrQRate = computed<number>(() => {
  // `ControlSpec` puts the diagonals on an inner `lqr` object — but
  // the actual schema used today writes them through Page34Control
  // directly on top-level `(c as any).lqrQDiag`. We tolerate both
  // shapes to stay forward-compatible while the Page34Control →
  // GncControlCard migration completes.
  const c = gnc.draft.control as unknown as { lqrQDiag?: number[]; lqr?: { qDiag?: number[] } } | null
  const diag = c?.lqrQDiag ?? c?.lqr?.qDiag
  return diag?.[0] ?? 0.1
})

const lqrR = computed<number>(() => {
  const c = gnc.draft.control as unknown as { lqrRDiag?: number[]; lqr?: { rDiag?: number[] } } | null
  const diag = c?.lqrRDiag ?? c?.lqr?.rDiag
  return diag?.[0] ?? 1.0
})

// H8 (Rule #13 + #94): per-field validation for LQR essentials.
const lqrQRateValid = useGncFieldValidation(lqrQRate, { min: 0 })
const lqrRValid = useGncFieldValidation(lqrR, { min: 0 })

function updateLqrQRate(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as { lqrQDiag?: number[] } | null
  if (!existing) return
  const diag = [...(existing.lqrQDiag ?? [0.1, 0.1, 0.1, 0.1, 0.1, 0.1])]
  diag[0] = value
  gnc.update({ control: { ...(existing as object), lqrQDiag: diag } as unknown as ControlSpec })
}

function updateLqrR(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as { lqrRDiag?: number[] } | null
  if (!existing) return
  const diag = [...(existing.lqrRDiag ?? [1.0, 1.0, 1.0])]
  diag[0] = value
  gnc.update({ control: { ...(existing as object), lqrRDiag: diag } as unknown as ControlSpec })
}

// ── INDI essentials (slice 2.B.3 — Rule #94 raw single-knob) ─────────
//
// The `omegaDotCutoffHz` is the single most-tuned INDI knob (the body-
// rate-derivative LPF cutoff Hz, Zarchan §4 — high cutoff means snappier
// response + more sensor noise on the moment command; low cutoff means
// smoother but laggier). Default 50 Hz matches the C++ canonical
// `IndiAutopilotParams.omega_dot_cutoff_hz`. The 4 remaining INDI knobs
// (`throwOnSingularG` + `momentMax{Roll,Pitch,Yaw}`) live in Advanced
// / Page 3.4 until that page migrates fully onto the dock.

const indiOmegaDotCutoffHz = computed<number>(() => {
  const c = gnc.draft.control as unknown as { indi?: { omegaDotCutoffHz?: number } } | null
  return c?.indi?.omegaDotCutoffHz ?? 50.0
})

function updateIndiOmegaDotCutoffHz(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as { indi?: Record<string, unknown> } | null
  if (!existing) return
  const nextIndi = { ...(existing.indi ?? {}), omegaDotCutoffHz: value }
  gnc.update({ control: { ...(existing as object), indi: nextIndi } as unknown as ControlSpec })
}

// ── SMC essentials (slice 2.B.3 — Rule #94 raw single-knob) ──────────
//
// The `eta` (linear reaching gain, scalar) is the SMC knob with the
// largest visible effect on convergence speed to the sliding manifold
// (Khalil §14, Slotine §7). Default 5.0 matches the C++ canonical
// `SmcAutopilotParams.eta`. The 9 remaining SMC knobs (per-axis K, Φ,
// moment_max) live in Advanced / Page 3.4.

const smcEta = computed<number>(() => {
  const c = gnc.draft.control as unknown as { smc?: { eta?: number } } | null
  return c?.smc?.eta ?? 5.0
})

function updateSmcEta(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as { smc?: Record<string, unknown> } | null
  if (!existing) return
  const nextSmc = { ...(existing.smc ?? {}), eta: value }
  gnc.update({ control: { ...(existing as object), smc: nextSmc } as unknown as ControlSpec })
}

// ── LMPC essentials (slice 2.B.3 — Rule #94 raw single-knob) ─────────
//
// The `attitudeIntegralGain` is the LMPC knob that closes the ~94%
// SS-attitude error on damped plants (Maciejowski §3.5 / Camacho-Bordons
// §4.5). Default 0.0 matches the C++ canonical bypass behaviour
// (`LinearMpcAutopilotParams.attitude_integral_gain`). The 4 remaining
// LMPC knobs (per-axis clamps + leak Hz) live in Advanced / Page 3.4;
// the 4 QP-solver knobs are expert (Rule #47 — API-only).

const lmpcAttitudeIntegralGain = computed<number>(() => {
  const c = gnc.draft.control as unknown as { lmpc?: { attitudeIntegralGain?: number } } | null
  return c?.lmpc?.attitudeIntegralGain ?? 0.0
})

function updateLmpcAttitudeIntegralGain(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as { lmpc?: Record<string, unknown> } | null
  if (!existing) return
  const nextLmpc = { ...(existing.lmpc ?? {}), attitudeIntegralGain: value }
  gnc.update({ control: { ...(existing as object), lmpc: nextLmpc } as unknown as ControlSpec })
}

// ── SDRE essentials (J-CTRL-SDRE — Rule #94 raw dominant-knob) ───────
//
// SDRE (State-Dependent Riccati Equation) is a full-state attitude
// controller — the nonlinear generalization of LQR (Çimen 2008). The
// operator tunes the same LQR-family cost weights the online SD-DARE
// re-solves against. We surface the PITCH attitude weight (index 1) and
// the PITCH control weight (index 1) as the dominant essentials — the
// ROLL channel (index 0) is rolled off by the factory (Rule #104) for
// tactical bodies with no roll authority, so its weight has no effect.
// Defaults 10.0 / 1.0 match `SdreControllerParams::make_default(dt)`
// (Q_attitude=[10,10,10], R_control=[1,1,1]).
//
// The `online_solve` toggle selects Path B (online SD-DARE re-solve).
// In the Live-Lab the run executes on the SERVER (a `linux` profile), so
// online solve always runs here regardless of the chosen firmware board.
// When the firmware target is an `mcu` board the online solve is not
// WCET-bounded on-device (Rule #8), so an advisory note tells the
// operator the deployed firmware will fall back to the tabulated Path A
// gain table. The firmware/build endpoint enforces this with HTTP 422
// (Phase 7); the Live-Lab run stays reachable (Rule #16).

const sdreQAttitudePitch = computed<number>(() => {
  const c = gnc.draft.control as unknown as { sdreQAttitude?: number[] } | null
  return c?.sdreQAttitude?.[1] ?? 10.0
})

const sdreRControlPitch = computed<number>(() => {
  const c = gnc.draft.control as unknown as { sdreRControl?: number[] } | null
  return c?.sdreRControl?.[1] ?? 1.0
})

const sdreOnlineSolve = computed<boolean>(() => {
  const c = gnc.draft.control as unknown as { sdreOnlineSolve?: boolean } | null
  return c?.sdreOnlineSolve ?? false
})

// Rule #8 advisory — an online SD-DARE solve is a simulation capability.
// Any later MCU binding must use the bounded tabulated implementation.
const sdreOnlineFlightAdvisory = computed<boolean>(() => sdreOnlineSolve.value)

const sdreQAttitudePitchValid = useGncFieldValidation(sdreQAttitudePitch, { min: 0 })
const sdreRControlPitchValid = useGncFieldValidation(sdreRControlPitch, { min: 0 })

function updateSdreQAttitudePitch(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as { sdreQAttitude?: number[] } | null
  if (!existing) return
  const diag = [...(existing.sdreQAttitude ?? [10.0, 10.0, 10.0])]
  diag[1] = value
  gnc.update({ control: { ...(existing as object), sdreQAttitude: diag } as unknown as ControlSpec })
}

function updateSdreRControlPitch(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as { sdreRControl?: number[] } | null
  if (!existing) return
  const diag = [...(existing.sdreRControl ?? [1.0, 1.0, 1.0])]
  diag[1] = value
  gnc.update({ control: { ...(existing as object), sdreRControl: diag } as unknown as ControlSpec })
}

function updateSdreOnlineSolve(value: boolean): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as object | null
  if (!existing) return
  gnc.update({ control: { ...existing, sdreOnlineSolve: value } as unknown as ControlSpec })
}

// ── J-SDRE-ADVANCED (2026-07-10) — full-axis + per-phase weight surface ──
// The founding MODERATE gap: `Q_rate` was HIDDEN across all 3 axes and the
// terminal-phase schedule was UNREACHABLE (no wire field existed). This
// block exposes the complete SDRE tuning matrix in an advanced pane.

// allow-hardcoded-physics: UI starting points mirror the C++
// `SdreControllerParams` defaults (Q_att=[10,10,10], Q_rate=[1,1,1],
// R=[1,1,1], Q_att_terminal=[2.5,2.5,2.5], Q_rate_terminal=[0.25,0.25,0.25],
// R_terminal=[3,3,3]). Roll axis is rolled off by the factory (Rule #104).
const SDRE_DEFAULTS = {
  qAttitude: [10, 10, 10] as const,
  qRate: [1, 1, 1] as const,
  rControl: [1, 1, 1] as const,
  qAttitudeTerminal: [2.5, 2.5, 2.5] as const,
  qRateTerminal: [0.25, 0.25, 0.25] as const,
  rControlTerminal: [3, 3, 3] as const,
}

type SdreVec3Field =
  | 'sdreQAttitude'
  | 'sdreQRate'
  | 'sdreRControl'
  | 'sdreQAttitudeTerminal'
  | 'sdreQRateTerminal'
  | 'sdreRControlTerminal'

function _sdreReadDiag(field: SdreVec3Field): number[] {
  const c = gnc.draft.control as unknown as Record<string, number[] | undefined> | null
  const defaults: Record<SdreVec3Field, readonly number[]> = {
    sdreQAttitude: SDRE_DEFAULTS.qAttitude,
    sdreQRate: SDRE_DEFAULTS.qRate,
    sdreRControl: SDRE_DEFAULTS.rControl,
    sdreQAttitudeTerminal: SDRE_DEFAULTS.qAttitudeTerminal,
    sdreQRateTerminal: SDRE_DEFAULTS.qRateTerminal,
    sdreRControlTerminal: SDRE_DEFAULTS.rControlTerminal,
  }
  return c?.[field] ?? [...defaults[field]]
}

function updateSdreDiagAxis(field: SdreVec3Field, axis: 0 | 1 | 2, value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as Record<string, unknown> | null
  if (!existing) return
  const current = _sdreReadDiag(field)
  const next = [...current]
  next[axis] = value
  gnc.update({ control: { ...(existing as object), [field]: next } as unknown as ControlSpec })
}

// Full 3-axis Q_attitude (pitch already exposed via sdreQAttitudePitch).
const sdreQAttitudeRoll = computed<number>(() => _sdreReadDiag('sdreQAttitude')[0])
const sdreQAttitudeYaw = computed<number>(() => _sdreReadDiag('sdreQAttitude')[2])
// Full 3-axis Q_rate (the founding MODERATE gap — hidden entirely pre-fix).
const sdreQRateRoll = computed<number>(() => _sdreReadDiag('sdreQRate')[0])
const sdreQRatePitch = computed<number>(() => _sdreReadDiag('sdreQRate')[1])
const sdreQRateYaw = computed<number>(() => _sdreReadDiag('sdreQRate')[2])
// Full 3-axis R_control (pitch already exposed via sdreRControlPitch).
const sdreRControlRoll = computed<number>(() => _sdreReadDiag('sdreRControl')[0])
const sdreRControlYaw = computed<number>(() => _sdreReadDiag('sdreRControl')[2])

// Per-phase weight schedule (unreachable pre-fix — no wire field existed).
const sdrePerPhaseWeights = computed<boolean>(() => {
  const c = gnc.draft.control as unknown as { sdrePerPhaseWeights?: boolean } | null
  return c?.sdrePerPhaseWeights ?? false
})
function updateSdrePerPhaseWeights(value: boolean): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as object | null
  if (!existing) return
  gnc.update({ control: { ...existing, sdrePerPhaseWeights: value } as unknown as ControlSpec })
}

// ── J-HINF-MOMENT-MAX (2026-07-10) ─— H∞ per-axis moment saturation ──────
// allow-hardcoded-physics: UI starting points mirror the C++
// `HInfControllerParams::moment_max` default {0.5, 5, 5} N·m.
const HINF_MOMENT_MAX_DEFAULTS = [0.5, 5.0, 5.0] as const

const hinfMomentMaxRoll = computed<number>(() => {
  const c = gnc.draft.control as unknown as { hInfinityMomentMax?: number[] } | null
  return c?.hInfinityMomentMax?.[0] ?? HINF_MOMENT_MAX_DEFAULTS[0]
})
const hinfMomentMaxPitch = computed<number>(() => {
  const c = gnc.draft.control as unknown as { hInfinityMomentMax?: number[] } | null
  return c?.hInfinityMomentMax?.[1] ?? HINF_MOMENT_MAX_DEFAULTS[1]
})
const hinfMomentMaxYaw = computed<number>(() => {
  const c = gnc.draft.control as unknown as { hInfinityMomentMax?: number[] } | null
  return c?.hInfinityMomentMax?.[2] ?? HINF_MOMENT_MAX_DEFAULTS[2]
})

function updateHinfMomentMaxAxis(axis: 0 | 1 | 2, value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as { hInfinityMomentMax?: number[] } | null
  if (!existing) return
  const current = existing.hInfinityMomentMax ?? [...HINF_MOMENT_MAX_DEFAULTS]
  const next = [...current]
  next[axis] = value
  gnc.update({
    control: { ...(existing as object), hInfinityMomentMax: next } as unknown as ControlSpec,
  })
}

// Terminal-phase diagonals (3-axis each).
const sdreQAttTermRoll = computed<number>(() => _sdreReadDiag('sdreQAttitudeTerminal')[0])
const sdreQAttTermPitch = computed<number>(() => _sdreReadDiag('sdreQAttitudeTerminal')[1])
const sdreQAttTermYaw = computed<number>(() => _sdreReadDiag('sdreQAttitudeTerminal')[2])
const sdreQRateTermRoll = computed<number>(() => _sdreReadDiag('sdreQRateTerminal')[0])
const sdreQRateTermPitch = computed<number>(() => _sdreReadDiag('sdreQRateTerminal')[1])
const sdreQRateTermYaw = computed<number>(() => _sdreReadDiag('sdreQRateTerminal')[2])
const sdreRCtrlTermRoll = computed<number>(() => _sdreReadDiag('sdreRControlTerminal')[0])
const sdreRCtrlTermPitch = computed<number>(() => _sdreReadDiag('sdreRControlTerminal')[1])
const sdreRCtrlTermYaw = computed<number>(() => _sdreReadDiag('sdreRControlTerminal')[2])

// ── PID-cascade advanced: outer attitude loop + rate-loop LPF ────────
// (J-UI-REACH-PH2.1 + PH2.2 wire fields surfaced in-card per J-GNC-LIVE-LAB.CONTROL-ADV
// — no redirect to Page 3.4 anymore. Each `undefined` ⇒ C++ default,
// bit-exact pre-write.)

// J-CAT-PID-MIGRATION (2026-07-02, Rule #15/#23/#100/#101) — the attitude-loop
// P-gains live on the CANONICAL `control.attitudeLoop.{kAttPitch,kAttYaw,kAttRoll}`
// and the rate-loop LPF on `control.rateLoop.omegaLpfCutoffHz` — the SAME fields
// gncSpecToDraft (catalog projection), useSimStore, and the flight-package compiler already
// read/write. The card previously wrote a legacy off-type `control.pid` bag, so a
// catalog `recommended_gnc` (which writes attitudeLoop) never reached the Live-Lab
// wire (buildCurrentRequest read `.pid`) — the roll-off k_att_roll=0 was silently
// dropped. Unifying on the typed fields closes that split-brain.
function kAttParamKey(axis: 'pitch' | 'yaw' | 'roll'): string {
  return `k_att_${axis}`
}

function pidKAttSource(axis: 'pitch' | 'yaw' | 'roll'): 'draft' | 'catalog' | 'default' {
  const structured = gnc.draft.control?.attitudeLoop?.[
    axis === 'pitch' ? 'kAttPitch' : axis === 'yaw' ? 'kAttYaw' : 'kAttRoll'
  ]
  if (typeof structured === 'number' && Number.isFinite(structured)) return 'draft'
  return controlParamNumber(kAttParamKey(axis)) !== null ? 'catalog' : 'default'
}

const pidKAttPitch = computed<number>(
  () => gnc.draft.control?.attitudeLoop?.kAttPitch ?? controlParamNumber('k_att_pitch') ?? 4.0,
)
const pidKAttYaw = computed<number>(
  () => gnc.draft.control?.attitudeLoop?.kAttYaw ?? controlParamNumber('k_att_yaw') ?? 4.0,
)
const pidKAttRoll = computed<number>(
  () => gnc.draft.control?.attitudeLoop?.kAttRoll ?? controlParamNumber('k_att_roll') ?? 4.0,
)
const pidOmegaLpfCutoffHz = computed<number>(
  () => gnc.draft.control?.rateLoop?.omegaLpfCutoffHz ?? 0, // 0 ⇒ legacy α path
)

function updatePidKAtt(axis: 'pitch' | 'yaw' | 'roll', value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control
  if (!existing) return
  const key = axis === 'pitch' ? 'kAttPitch' : axis === 'yaw' ? 'kAttYaw' : 'kAttRoll'
  const nextAttLoop = { ...(existing.attitudeLoop ?? {}), [key]: value }
  const existingParams = (existing as unknown as { params?: Record<string, unknown> }).params
  const nextParams =
    existingParams && typeof existingParams === 'object'
      ? { ...existingParams, [kAttParamKey(axis)]: value }
      : undefined
  gnc.update({
    control: {
      ...existing,
      attitudeLoop: nextAttLoop,
      ...(nextParams ? { params: nextParams } : {}),
    },
  })
}

function updatePidOmegaLpfCutoffHz(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control
  if (!existing) return
  const nextRateLoop = { ...(existing.rateLoop ?? {}), omegaLpfCutoffHz: value }
  gnc.update({ control: { ...existing, rateLoop: nextRateLoop } })
}

// ── PID-cascade advanced: alpha-hold authority (J-ALPHA-AUTH) ─────────
// Gives the cascade the moment authority to sustain a commanded angle-of-
// attack against the airframe's weathercock restoring moment. The 4 operator
// knobs live on the CANONICAL `control.alphaAuth.*` (mirrors types/gnc.ts) and
// are wired to control_params (useSimStore + flight-package compiler + GncFlowView
// buildCurrentRequest). The 4 aero terms (Cm_α, Cn_β, S_ref, d_ref) are NOT
// authored here — they are catalog-derived at runtime (Rule #37). All defaults
// leave the feature OFF ⇒ bit-exact legacy (Rule #20).
type AlphaAuthKey =
  | 'alphaTrimFfGain'
  | 'integralAuthorityQbarCoeff'
  | 'momentMaxQbarCoeff'
  | 'alphaFfLimitRad'

const pidAlphaTrimFfGain = computed<number>(
  () => gnc.draft.control?.alphaAuth?.alphaTrimFfGain ?? 0, // 0 ⇒ OFF
)
const pidIntegralAuthorityQbarCoeff = computed<number>(
  () => gnc.draft.control?.alphaAuth?.integralAuthorityQbarCoeff ?? 0,
)
const pidMomentMaxQbarCoeff = computed<number>(
  () => gnc.draft.control?.alphaAuth?.momentMaxQbarCoeff ?? 0,
)
const pidAlphaFfLimitRad = computed<number>(
  () => gnc.draft.control?.alphaAuth?.alphaFfLimitRad ?? 0.349, // C++ default ≈20°
)

const pidAlphaPolicyFields = computed(() => [
  { key: 'alphaTrimFfGain' as const, dataField: 'pid-alpha-trim-ff-gain', label: 'trim FF gain', value: pidAlphaTrimFfGain.value, step: 0.05, max: 1 },
  { key: 'integralAuthorityQbarCoeff' as const, dataField: 'pid-integral-authority-qbar-coeff', label: 'q̄ int coeff', value: pidIntegralAuthorityQbarCoeff.value, step: 0.5, max: 10 },
  { key: 'momentMaxQbarCoeff' as const, dataField: 'pid-moment-max-qbar-coeff', label: 'q̄ moment coeff', value: pidMomentMaxQbarCoeff.value, step: 0.5, max: 10 },
  { key: 'alphaFfLimitRad' as const, dataField: 'pid-alpha-ff-limit-rad', label: 'α FF limit (rad)', value: pidAlphaFfLimitRad.value, step: 0.05, max: 1.047 },
])

function updatePidAlphaAuth(key: AlphaAuthKey, value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control
  if (!existing) return
  if (!Number.isFinite(value)) return
  const nextAlphaAuth = { ...(existing.alphaAuth ?? {}), [key]: value }
  gnc.update({ control: { ...existing, alphaAuth: nextAlphaAuth } })
}

// ── PID-cascade advanced: control-layer altitude-hold PID (J-CTRL-ALT-HOLD) ──
// The q̄-scheduled altitude autopilot moved OUT of BoostAltHoldGuidance and
// INTO the pid-cascade controller (Rule #102 guidance=WHERE / control=HOW;
// Rule #104 catalog controller = PID). Guidance hands the target altitude down
// (GuidanceCmd.alt_setpoint_m); this loop closes it on fin authority. The 11
// knobs live on the CANONICAL `control.altHold.*` (mirrors types/gnc.ts) and
// are wired to control_params alt_hold_* (useSimStore + GncFlowView
// buildCurrentRequest). `directFinOutput=true` is the single-loop fin OUTPUT
// MODE (runner bypasses the allocator, emits ControlCmd.fin_cmd_direct).
// Defaults leave the feature OFF (kpPerQbar 0 ⇒ bit-exact legacy, Rule #20).
type AltHoldNumKey =
  | 'kpPerQbar'
  | 'ki'
  | 'kd'
  | 'errNormScale'
  | 'integralClamp'
  | 'pTermClampRad'
  | 'dTermClampRad'
  | 'kRateDamp'
  | 'rateFilterBeta'
  | 'cmdLimitRad'

const ALT_HOLD_PARAM_KEY: Record<AltHoldNumKey, string> = {
  kpPerQbar: 'alt_hold_kp_per_qbar',
  ki: 'alt_hold_ki',
  kd: 'alt_hold_kd',
  errNormScale: 'alt_hold_err_norm_scale',
  integralClamp: 'alt_hold_integral_clamp',
  pTermClampRad: 'alt_hold_p_term_clamp_rad',
  dTermClampRad: 'alt_hold_d_term_clamp_rad',
  kRateDamp: 'alt_hold_k_rate_damp',
  rateFilterBeta: 'alt_hold_rate_filter_beta',
  cmdLimitRad: 'alt_hold_cmd_limit_rad',
}

const pidAltHoldKpPerQbar = computed<number>(
  () => gnc.draft.control?.altHold?.kpPerQbar ?? 0, // 0 ⇒ OFF (feature gate)
)
const pidAltHoldKi = computed<number>(
  () => gnc.draft.control?.altHold?.ki ?? 0,
)
const pidAltHoldKd = computed<number>(
  () => gnc.draft.control?.altHold?.kd ?? 0,
)
const pidAltHoldErrNormScale = computed<number>(
  () => gnc.draft.control?.altHold?.errNormScale ?? 1.8, // C++ default
)
const pidAltHoldIntegralClamp = computed<number>(
  () => gnc.draft.control?.altHold?.integralClamp ?? 1.5,
)
const pidAltHoldPTermClampRad = computed<number>(
  () => gnc.draft.control?.altHold?.pTermClampRad ?? 0.15,
)
const pidAltHoldDTermClampRad = computed<number>(
  () => gnc.draft.control?.altHold?.dTermClampRad ?? 0.3,
)
const pidAltHoldKRateDamp = computed<number>(
  () => gnc.draft.control?.altHold?.kRateDamp ?? 0,
)
const pidAltHoldRateFilterBeta = computed<number>(
  () => gnc.draft.control?.altHold?.rateFilterBeta ?? 0.7,
)
const pidAltHoldCmdLimitRad = computed<number>(
  () => gnc.draft.control?.altHold?.cmdLimitRad ?? 0.174533, // ≈10°
)
const pidAltHoldDirectFinOutput = computed<boolean>(
  () => gnc.draft.control?.altHold?.directFinOutput ?? false,
)

const pidAltHoldPolicyFields = computed(() => [
  { key: 'kpPerQbar' as const, dataField: 'pid-alt-hold-kp-per-qbar', label: 'kp / q̄', value: pidAltHoldKpPerQbar.value, step: 0.005, max: undefined },
  { key: 'ki' as const, dataField: 'pid-alt-hold-ki', label: 'ki', value: pidAltHoldKi.value, step: 0.005, max: undefined },
  { key: 'kd' as const, dataField: 'pid-alt-hold-kd', label: 'kd', value: pidAltHoldKd.value, step: 0.005, max: undefined },
  { key: 'errNormScale' as const, dataField: 'pid-alt-hold-err-norm-scale', label: 'err norm scale', value: pidAltHoldErrNormScale.value, step: 0.1, max: undefined },
  { key: 'integralClamp' as const, dataField: 'pid-alt-hold-integral-clamp', label: 'integral clamp', value: pidAltHoldIntegralClamp.value, step: 0.1, max: undefined },
  { key: 'pTermClampRad' as const, dataField: 'pid-alt-hold-p-term-clamp-rad', label: 'P clamp (rad)', value: pidAltHoldPTermClampRad.value, step: 0.01, max: undefined },
  { key: 'dTermClampRad' as const, dataField: 'pid-alt-hold-d-term-clamp-rad', label: 'D clamp (rad)', value: pidAltHoldDTermClampRad.value, step: 0.01, max: undefined },
  { key: 'kRateDamp' as const, dataField: 'pid-alt-hold-k-rate-damp', label: 'rate damp', value: pidAltHoldKRateDamp.value, step: 0.05, max: undefined },
  { key: 'rateFilterBeta' as const, dataField: 'pid-alt-hold-rate-filter-beta', label: 'rate filter β', value: pidAltHoldRateFilterBeta.value, step: 0.05, max: 1 },
  { key: 'cmdLimitRad' as const, dataField: 'pid-alt-hold-cmd-limit-rad', label: 'cmd limit (rad)', value: pidAltHoldCmdLimitRad.value, step: 0.01, max: 1.047 },
])

function updatePidAltHold(key: AltHoldNumKey, value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control
  if (!existing) return
  if (!Number.isFinite(value)) return
  const nextAltHold = { ...(existing.altHold ?? {}), [key]: value }
  const existingParams = (existing as unknown as {
    params?: Record<string, unknown>
  }).params
  const nextParams =
    existingParams && typeof existingParams === 'object'
      ? { ...existingParams, [ALT_HOLD_PARAM_KEY[key]]: value }
      : undefined
  gnc.update({
    control: {
      ...existing,
      ...(nextParams ? { params: nextParams } : {}),
      altHold: nextAltHold,
    },
  })
}

function updatePidAltHoldDirectFin(value: boolean): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control
  if (!existing) return
  const nextAltHold = { ...(existing.altHold ?? {}), directFinOutput: value }
  const existingParams = (existing as unknown as {
    params?: Record<string, unknown>
  }).params
  const nextParams =
    existingParams && typeof existingParams === 'object'
      ? { ...existingParams, alt_hold_direct_fin_output: value }
      : undefined
  gnc.update({
    control: {
      ...existing,
      ...(nextParams ? { params: nextParams } : {}),
      altHold: nextAltHold,
    },
  })
}

// ── PID-cascade advanced: per-axis rate-loop gains (J-OOSC, 2026-06-23) ──
// Surfaces gnc.draft.control.perAxisGains.{kp,ki,kd}{Pitch,Yaw,Roll} — the
// per-axis overrides the serializer ALREADY forwards as control_params
// kp_pitch / ki_pitch / ... (useSimStore + gnc-lock-config buildControlParams,
// the SAME two-stage precedence the C++ gnc_factories._apply_pid_gains uses:
// broadcast triple first, per-axis wins on its axis). An empty cell ⇒ the axis
// inherits the broadcast gains.kp/ki/kd; clearing a cell DELETES the key so an
// untouched grid stays byte-identical to the broadcast-only wire (Rule #20).
const PID_AXES = ['pitch', 'yaw', 'roll'] as const
const PID_TERMS = ['kp', 'ki', 'kd'] as const
type PidAxis = (typeof PID_AXES)[number]
type PidTerm = (typeof PID_TERMS)[number]

type PerAxisGainsSpec = { perAxisGains?: Record<string, number | undefined> }

function perAxisGainKey(term: PidTerm, axis: PidAxis): string {
  // camelCase store keys: kpPitch / kiYaw / kdRoll (mirror types/gnc.ts).
  return `${term}${axis.charAt(0).toUpperCase()}${axis.slice(1)}`
}

function perAxisParamKey(term: PidTerm, axis: PidAxis): string {
  return `${term}_${axis}`
}

function perAxisGain(term: PidTerm, axis: PidAxis): number | null {
  const c = gnc.draft.control as unknown as PerAxisGainsSpec | null
  const v = c?.perAxisGains?.[perAxisGainKey(term, axis)]
  if (typeof v === 'number' && Number.isFinite(v)) return v
  return controlParamNumber(perAxisParamKey(term, axis))
}

function perAxisGainSource(term: PidTerm, axis: PidAxis): 'draft' | 'catalog' | 'broadcast' {
  const c = gnc.draft.control as unknown as PerAxisGainsSpec | null
  const v = c?.perAxisGains?.[perAxisGainKey(term, axis)]
  if (typeof v === 'number' && Number.isFinite(v)) return 'draft'
  return controlParamNumber(perAxisParamKey(term, axis)) !== null ? 'catalog' : 'broadcast'
}

function axisHasCatalogPerAxis(axis: PidAxis): boolean {
  return PID_TERMS.some((term) => perAxisGainSource(term, axis) === 'catalog')
}

function updatePerAxisGain(term: PidTerm, axis: PidAxis, raw: string): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as (PerAxisGainsSpec & object) | null
  if (!existing) return
  const key = perAxisGainKey(term, axis)
  const next: Record<string, number | undefined> = { ...(existing.perAxisGains ?? {}) }
  const existingParams = (existing as unknown as { params?: Record<string, unknown> }).params
  const nextParams =
    existingParams && typeof existingParams === 'object'
      ? { ...existingParams }
      : undefined
  const paramKey = perAxisParamKey(term, axis)
  const trimmed = raw.trim()
  if (trimmed === '') {
    delete next[key] // clear ⇒ fall back to the broadcast triple (Rule #20)
    if (nextParams) delete nextParams[paramKey]
  } else {
    const num = Number(trimmed)
    if (!Number.isFinite(num)) return
    next[key] = num
    if (nextParams) nextParams[paramKey] = num
  }
  gnc.update({
    control: {
      ...existing,
      perAxisGains: next,
      ...(nextParams ? { params: nextParams } : {}),
    } as unknown as ControlSpec,
  })
}

// ── LQR advanced: full 6-element Q + 3-element R diagonals ───────────
// (J-UI-REACH-PH1.3 — replaces the single-value display in essentials
// with the full canonical vector ([δθ_roll, δθ_pitch, δθ_yaw, ω_roll,
// ω_pitch, ω_yaw] for Q; [M_roll, M_pitch, M_yaw] for R). Each null ⇒
// C++ canonical default ⇒ DARE re-solves verbatim.)

const LQR_Q_DEFAULTS: readonly number[] = [2, 2, 2, 1, 1, 1] as const
const LQR_R_DEFAULTS: readonly number[] = [0.1, 0.1, 0.1] as const

function lqrQAt(i: number): number {
  const arr = (gnc.draft.control as unknown as { lqrQDiag?: number[] | null } | null)?.lqrQDiag
  if (arr && Number.isFinite(arr[i])) return arr[i]!
  return LQR_Q_DEFAULTS[i] ?? 1.0
}

function lqrRAt(i: number): number {
  const arr = (gnc.draft.control as unknown as { lqrRDiag?: number[] | null } | null)?.lqrRDiag
  if (arr && Number.isFinite(arr[i])) return arr[i]!
  return LQR_R_DEFAULTS[i] ?? 0.1
}

function updateLqrQAt(i: number, value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as { lqrQDiag?: number[] | null } | null
  if (!existing) return
  const next: number[] = Array.from(
    { length: 6 },
    (_, k) => (k === i ? value : (existing.lqrQDiag?.[k] ?? LQR_Q_DEFAULTS[k] ?? 1.0)),
  )
  gnc.update({ control: { ...(existing as object), lqrQDiag: next } as unknown as ControlSpec })
}

function updateLqrRAt(i: number, value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as { lqrRDiag?: number[] | null } | null
  if (!existing) return
  const next: number[] = Array.from(
    { length: 3 },
    (_, k) => (k === i ? value : (existing.lqrRDiag?.[k] ?? LQR_R_DEFAULTS[k] ?? 0.1)),
  )
  gnc.update({ control: { ...(existing as object), lqrRDiag: next } as unknown as ControlSpec })
}

// ── Three-loop advanced: outer accel-loop (Jackson §VIII) ────────────
// (J-UI-REACH-PH2.3 — `tA` lead time constant, `kIA` integrator gain,
// `accelIntClamp` anti-windup. Each undefined ⇒ C++ default; tA=0 +
// kIA=0 yields the bit-exact pure-P legacy path.)

type ThreeLoopAdvanced = {
  threeLoop?: {
    tA?: number
    kIA?: number
    accelIntClamp?: number
    qCmdMax?: number
    accelAuthorityQbarCoeff?: number
    accelAuthorityFloorMps2?: number
  }
}

const threeLoopTA = computed<number>(() => {
  const c = gnc.draft.control as unknown as ThreeLoopAdvanced | null
  return c?.threeLoop?.tA ?? 0.0
})
const threeLoopKIA = computed<number>(() => {
  const c = gnc.draft.control as unknown as ThreeLoopAdvanced | null
  return c?.threeLoop?.kIA ?? 0.0
})
const threeLoopAccelIntClamp = computed<number>(() => {
  const c = gnc.draft.control as unknown as ThreeLoopAdvanced | null
  return c?.threeLoop?.accelIntClamp ?? 1.0
})
const threeLoopQCmdMax = computed<number>(() => {
  const c = gnc.draft.control as unknown as ThreeLoopAdvanced | null
  return c?.threeLoop?.qCmdMax ?? 5.0
})
const threeLoopAccelAuthorityQbarCoeff = computed<number>(() => {
  const c = gnc.draft.control as unknown as ThreeLoopAdvanced | null
  return c?.threeLoop?.accelAuthorityQbarCoeff ?? 0.0
})
const threeLoopAccelAuthorityFloorMps2 = computed<number>(() => {
  const c = gnc.draft.control as unknown as ThreeLoopAdvanced | null
  return c?.threeLoop?.accelAuthorityFloorMps2 ?? 5.0
})

function updateThreeLoop(
  key:
    | 'tA'
    | 'kIA'
    | 'accelIntClamp'
    | 'qCmdMax'
    | 'accelAuthorityQbarCoeff'
    | 'accelAuthorityFloorMps2',
  value: number,
): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as (ThreeLoopAdvanced & object) | null
  if (!existing) return
  const nextThreeLoop = { ...(existing.threeLoop ?? {}), [key]: value }
  gnc.update({
    control: { ...existing, threeLoop: nextThreeLoop } as unknown as ControlSpec,
  })
}

// ── Three-loop essentials (J-CTRL-3L-UI — primary airframe gains) ────
//
// The 5 gains that DEFINE the three-loop autopilot response and reach
// the C++ `ThreeLoopAutopilot` verbatim via the run wire (GncFlowView
// `buildCurrentRequest` → `three_loop_k_a/k_q/k_d/k_roll` +
// `three_loop_moment_max`):
//   * K_a    — outer acceleration-loop proportional gain (Jackson §VIII)
//   * K_q    — pitch/yaw rate proportional gain
//   * K_d    — pitch/yaw rate damping gain
//   * K_roll — roll-rate damper gain (0 disables the damper — critical
//              for low-roll-inertia / zero-roll-authority airframes where
//              a non-zero damper seeds divergent roll, e.g. Qabthah1)
//   * moment_max — per-axis [roll, pitch, yaw] moment saturation (N·m)
//
// Catalog rockets project `recommended_gnc.control_tuning` into
// `control.threeLoop` (catalog_scenarios.py), so a LOCKED catalog
// reference now SHOWS the airframe-matched gains that actually fly
// (Rule #16 runtime-reach + Rule #36 output-provenance + Rule #103:
// the same fact visible in locked / fork / edit, action-gated only).
// Each undefined ⇒ the C++ `ThreeLoopAutopilotParams` canonical default
// (visible, never a silent blank — Rule #13).
const THREE_LOOP_KA_DEFAULT = 1.0
const THREE_LOOP_KQ_DEFAULT = 1.0
const THREE_LOOP_KD_DEFAULT = 0.5
const THREE_LOOP_KROLL_DEFAULT = 0.05
const THREE_LOOP_MOMENT_MAX_DEFAULT: readonly [number, number, number] = [0.5, 5.0, 5.0]

const threeLoopKA = computed<number>(
  () => gnc.draft.control?.threeLoop?.kA ?? THREE_LOOP_KA_DEFAULT,
)
const threeLoopKQ = computed<number>(
  () => gnc.draft.control?.threeLoop?.kQ ?? THREE_LOOP_KQ_DEFAULT,
)
const threeLoopKD = computed<number>(
  () => gnc.draft.control?.threeLoop?.kD ?? THREE_LOOP_KD_DEFAULT,
)
const threeLoopKRoll = computed<number>(
  () => gnc.draft.control?.threeLoop?.kRoll ?? THREE_LOOP_KROLL_DEFAULT,
)
const threeLoopMomentMaxRoll = computed<number>(
  () => gnc.draft.control?.threeLoop?.momentMax?.[0] ?? THREE_LOOP_MOMENT_MAX_DEFAULT[0],
)
const threeLoopMomentMaxPitch = computed<number>(
  () => gnc.draft.control?.threeLoop?.momentMax?.[1] ?? THREE_LOOP_MOMENT_MAX_DEFAULT[1],
)
const threeLoopMomentMaxYaw = computed<number>(
  () => gnc.draft.control?.threeLoop?.momentMax?.[2] ?? THREE_LOOP_MOMENT_MAX_DEFAULT[2],
)

// H8 (Rule #13 + #94) + F-FE-5 (Rule #32 envelope): per-field validation.
// Mirrors the server Pydantic envelope (gnc_config.ThreeLoopGains: k_a/k_q/
// k_d/k_roll ge=0; moment_max each 0<x≤1e7). K_roll may legitimately be 0
// (damper OFF) — only negative is rejected. Never clamp (Rule #34 sandbox).
const threeLoopKAValid = useGncFieldValidation(threeLoopKA, { min: 0 })
const threeLoopKQValid = useGncFieldValidation(threeLoopKQ, { min: 0 })
const threeLoopKDValid = useGncFieldValidation(threeLoopKD, { min: 0 })
const threeLoopKRollValid = useGncFieldValidation(threeLoopKRoll, { min: 0 })
const threeLoopMomentMaxRollValid = useGncFieldValidation(threeLoopMomentMaxRoll, { min: 0 })
const threeLoopMomentMaxPitchValid = useGncFieldValidation(threeLoopMomentMaxPitch, { min: 0 })
const threeLoopMomentMaxYawValid = useGncFieldValidation(threeLoopMomentMaxYaw, { min: 0 })

function updateThreeLoopGain(key: 'kA' | 'kQ' | 'kD' | 'kRoll', value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control
  if (!existing) return
  gnc.update({
    control: {
      ...existing,
      threeLoop: { ...(existing.threeLoop ?? {}), [key]: value },
    },
  })
}

function updateThreeLoopMomentMax(axis: 0 | 1 | 2, value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control
  if (!existing) return
  const current = existing.threeLoop?.momentMax
  const next: [number, number, number] = [
    current?.[0] ?? THREE_LOOP_MOMENT_MAX_DEFAULT[0],
    current?.[1] ?? THREE_LOOP_MOMENT_MAX_DEFAULT[1],
    current?.[2] ?? THREE_LOOP_MOMENT_MAX_DEFAULT[2],
  ]
  next[axis] = value
  gnc.update({
    control: {
      ...existing,
      threeLoop: { ...(existing.threeLoop ?? {}), momentMax: next },
    },
  })
}

// ── J-DFA.1 — "Design from aero" for three-loop ─────────────────────
// The full backend (controls_design.design_three_loop) + API client
// (designThreeLoopFromAero) + i18n keys ship today; this is the only
// consumer wiring (Rule #1 backend-first, Rule #16 runtime reach). One
// click synthesises {kA, kQ, kD, kRoll, momentMax} from THIS rocket's
// aero tables (Jackson §VII pole placement) and writes them into
// ControlSpec.threeLoop via the same store pattern as updateThreeLoop.
//
// Fail-loud (Rule #13/#36): 404 (unknown preset) / 422 (non-designable
// airframe, e.g. Cm_α≈0) surface as an amber message; gains are NEVER
// fabricated on failure — the operator keeps the C++ defaults. Reuses
// the AttitudeDesignSummary error-extraction shape (Rule #23).
const threeLoopDesigning = ref<boolean>(false)
const threeLoopDesignError = ref<string | null>(null)
const threeLoopDesignProvenance = ref<AirframeProvenance | null>(null)
const threeLoopDesignWarnings = ref<readonly string[]>([])

async function designThreeLoopGains(): Promise<void> {
  if (isReadOnly.value) return
  const preset = _presetId()
  if (!preset) {
    // Rule #36 — null preset is null (custom/from-scratch rocket has no
    // catalog aero to design from); do not invent one.
    threeLoopDesignError.value = t('controlBody.designNoPreset')
    threeLoopDesignProvenance.value = null
    return
  }
  const existing = gnc.draft.control as unknown as (ThreeLoopAdvanced & object) | null
  if (!existing) return

  threeLoopDesigning.value = true
  threeLoopDesignError.value = null
  try {
    const res = await designThreeLoopFromAero({ preset })
    const nextThreeLoop = {
      ...(existing.threeLoop ?? {}),
      kA: res.three_loop_k_a,
      kQ: res.three_loop_k_q,
      kD: res.three_loop_k_d,
      kRoll: res.three_loop_k_roll,
      momentMax: [
        res.three_loop_moment_max[0],
        res.three_loop_moment_max[1],
        res.three_loop_moment_max[2],
      ] as [number, number, number],
    }
    gnc.update({
      control: { ...existing, threeLoop: nextThreeLoop } as unknown as ControlSpec,
    })
    threeLoopDesignProvenance.value = res.airframe
    threeLoopDesignWarnings.value = res.warnings ?? []
  } catch (e: unknown) {
    // 404 = unknown preset, 422 = non-designable airframe. Mirror the
    // AttitudeDesignSummary detail shape so the operator sees WHY.
    const resp = (e as {
      response?: { status?: number; data?: { detail?: { what?: string } } }
    }).response
    const what = resp?.data?.detail?.what
    threeLoopDesignError.value = what
      ? t('controlBody.designErrMatched', { what })
      : t('controlBody.designErrUnavailable', { status: resp?.status ?? '?' })
    threeLoopDesignProvenance.value = null
    threeLoopDesignWarnings.value = []
  } finally {
    threeLoopDesigning.value = false
  }
}

// ── INDI advanced: moment saturation + DAL-B fail-loud switch ────────
// (J-UI-REACH-PH3.1 — `omegaDotCutoffHz` already in essentials; this
// section surfaces the moment_max_* saturation envelope + the
// throw_on_singular_g DAL-B switch. Each undefined ⇒ C++ default.)

type IndiAdvanced = {
  indi?: {
    omegaDotCutoffHz?: number; throwOnSingularG?: boolean;
    momentMaxRoll?: number; momentMaxPitch?: number; momentMaxYaw?: number;
  };
}

const indiMomentMaxRoll = computed<number>(
  () => (gnc.draft.control as unknown as IndiAdvanced | null)?.indi?.momentMaxRoll ?? 0.5,
)
const indiMomentMaxPitch = computed<number>(
  () => (gnc.draft.control as unknown as IndiAdvanced | null)?.indi?.momentMaxPitch ?? 5.0,
)
const indiMomentMaxYaw = computed<number>(
  () => (gnc.draft.control as unknown as IndiAdvanced | null)?.indi?.momentMaxYaw ?? 5.0,
)
const indiThrowOnSingularG = computed<boolean>(
  () => (gnc.draft.control as unknown as IndiAdvanced | null)?.indi?.throwOnSingularG ?? false,
)

function updateIndi(
  key: 'momentMaxRoll' | 'momentMaxPitch' | 'momentMaxYaw' | 'throwOnSingularG',
  value: number | boolean,
): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as (IndiAdvanced & object) | null
  if (!existing) return
  const nextIndi = { ...(existing.indi ?? {}), [key]: value }
  gnc.update({ control: { ...existing, indi: nextIndi } as unknown as ControlSpec })
}

// ── SMC advanced: per-axis robust gain K + boundary layer Φ ──────────
// (J-UI-REACH-PH3.2 — `eta` already in essentials; this section
// surfaces the 3+3 Vector3 per-axis pair. Lambda 3×3 stays
// design_time. Each undefined ⇒ C++ default {K=5, Φ=0.1}.)

type SmcAdvanced = {
  smc?: {
    kRoll?: number; kPitch?: number; kYaw?: number;
    phiRoll?: number; phiPitch?: number; phiYaw?: number;
    eta?: number;
    momentMaxRoll?: number; momentMaxPitch?: number; momentMaxYaw?: number;
  };
}

const SMC_K_DEFAULT = 5.0
const SMC_PHI_DEFAULT = 0.1
const SMC_MOMENT_MAX_DEFAULT = {
  roll: 0.5,
  pitch: 5.0,
  yaw: 5.0,
} as const

function smcKAt(axis: 'roll' | 'pitch' | 'yaw'): number {
  const smc = (gnc.draft.control as unknown as SmcAdvanced | null)?.smc
  if (!smc) return SMC_K_DEFAULT
  const key = `k${axis[0].toUpperCase()}${axis.slice(1)}` as 'kRoll' | 'kPitch' | 'kYaw'
  return smc[key] ?? SMC_K_DEFAULT
}

function smcPhiAt(axis: 'roll' | 'pitch' | 'yaw'): number {
  const smc = (gnc.draft.control as unknown as SmcAdvanced | null)?.smc
  if (!smc) return SMC_PHI_DEFAULT
  const key = `phi${axis[0].toUpperCase()}${axis.slice(1)}` as 'phiRoll' | 'phiPitch' | 'phiYaw'
  return smc[key] ?? SMC_PHI_DEFAULT
}

function smcMomentMaxAt(axis: 'roll' | 'pitch' | 'yaw'): number {
  const smc = (gnc.draft.control as unknown as SmcAdvanced | null)?.smc
  if (!smc) return SMC_MOMENT_MAX_DEFAULT[axis]
  const key = `momentMax${axis[0].toUpperCase()}${axis.slice(1)}` as
    | 'momentMaxRoll'
    | 'momentMaxPitch'
    | 'momentMaxYaw'
  return smc[key] ?? SMC_MOMENT_MAX_DEFAULT[axis]
}

function updateSmc(
  key:
    | 'kRoll'
    | 'kPitch'
    | 'kYaw'
    | 'phiRoll'
    | 'phiPitch'
    | 'phiYaw'
    | 'momentMaxRoll'
    | 'momentMaxPitch'
    | 'momentMaxYaw',
  value: number,
): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as (SmcAdvanced & object) | null
  if (!existing) return
  const nextSmc = { ...(existing.smc ?? {}), [key]: value }
  gnc.update({ control: { ...existing, smc: nextSmc } as unknown as ControlSpec })
}

// ── LMPC advanced: per-axis integral clamp + leak rate ───────────────
// (J-UI-REACH-PH3.3 — `attitudeIntegralGain` already in essentials.
// This section surfaces the 3 Vector3 clamps + the leak Hz. Each
// undefined ⇒ C++ default {clamp=1.0, leak=0}.)

type LmpcAdvanced = {
  lmpc?: {
    attitudeIntegralGain?: number;
    attitudeIntegralClampRoll?: number;
    attitudeIntegralClampPitch?: number;
    attitudeIntegralClampYaw?: number;
    attitudeIntegralLeakHz?: number;
  };
}

const LMPC_CLAMP_DEFAULT = 1.0

function lmpcClampAt(axis: 'roll' | 'pitch' | 'yaw'): number {
  const lmpc = (gnc.draft.control as unknown as LmpcAdvanced | null)?.lmpc
  if (!lmpc) return LMPC_CLAMP_DEFAULT
  const key = `attitudeIntegralClamp${axis[0].toUpperCase()}${axis.slice(1)}` as
    'attitudeIntegralClampRoll' | 'attitudeIntegralClampPitch' | 'attitudeIntegralClampYaw'
  return lmpc[key] ?? LMPC_CLAMP_DEFAULT
}

const lmpcLeakHz = computed<number>(
  () => (gnc.draft.control as unknown as LmpcAdvanced | null)?.lmpc?.attitudeIntegralLeakHz ?? 0.0,
)

function updateLmpc(
  key: 'attitudeIntegralClampRoll' | 'attitudeIntegralClampPitch' | 'attitudeIntegralClampYaw' | 'attitudeIntegralLeakHz',
  value: number,
): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.control as unknown as (LmpcAdvanced & object) | null
  if (!existing) return
  const nextLmpc = { ...(existing.lmpc ?? {}), [key]: value }
  gnc.update({ control: { ...existing, lmpc: nextLmpc } as unknown as ControlSpec })
}

// ── J-GNC-LIVE-LAB.CONTROL-PANES — per-backend deep tuning panes ─────
//
// 5 specialised panes live BELOW the existing per-backend essentials,
// each gated by `selectedBackend` (Rule #16 — wrong-backend pane never
// mounts so it cannot accidentally read state that doesn't apply).
// Collapsed by default (Rule #94 — the panes are heavy authoring
// surfaces, the casual operator with the essentials above never sees
// them open). The 5 toggles are independent — the operator can keep
// the LQR pane open while comparing essentials, no auto-close.

const lqrPaneOpen = ref<boolean>(false)
const mpcPaneOpen = ref<boolean>(false)
const smcPaneOpen = ref<boolean>(false)
const indiPaneOpen = ref<boolean>(false)
const designSummaryOpen = ref<boolean>(false)

// `AttitudeDesignSummary` needs `preset` + `controller` props. The
// preset comes from `_presetId()` (above — Rule #23 shared with the
// stability filter), the controller is the currently-picked backend
// narrowed to the attitude-family type alias from the controlsPreview
// API (the pane only accepts those 4 ids).
const presetIdForDesignSummary = computed<string>(() => _presetId() ?? '')
const attitudeControllerForSummary = computed<AttitudeController | null>(() => {
  const id = selectedBackend.value
  if (!id) return null
  if (!ATTITUDE_FAMILY.includes(id)) return null
  return id as AttitudeController
})

const showDesignSummary = computed<boolean>(
  () => attitudeControllerForSummary.value !== null,
)

// ── Refined input styling (J-CONTROL-REDESIGN) ───────────────────────
// Recessed #0F1217 background, thin border-line, hover/focus accent,
// monospace font for numbers. Shared across essentials + advanced
// inputs so the visual language is consistent (Rule #23 single source).
const INPUT_CLASS =
  'control-input w-24 rounded-md border border-line bg-[#0F1217] px-3 py-1.5 text-right font-mono text-xs text-text-primary transition-colors duration-150 hover:border-line-strong focus:border-accent focus:outline-none disabled:cursor-not-allowed disabled:opacity-50'

// Thin range slider class — accent-colored, subtle height for fine-tuning.
const SLIDER_CLASS = 'control-slider w-full accent-accent cursor-pointer'
</script>

<template>
  <GncStepCard
    :title="t('gncControlCard.title')"
    :selected-label="selectedLabel"
    :active="props.active"
    :picker-open="pickerOpen"
    :change-disabled="isReadOnly"
    :change-disabled-title="t('gncControlCard.readOnlySelection')"
    :advanced-visible="staticAdvancedVisible"
    :policy-visible="selectedBackend === 'pid-cascade' && staticSourceVisible"
    @change="onChange"
  >
    <!-- ── Picker (Rule #84 SSOT — chips computed from registry) ── -->
    <template #picker>
      <div class="space-y-2">
        <p class="text-3xs text-text-tertiary">
          {{ t('gncControlCard.pickerHelp') }}
        </p>
        <div class="flex flex-wrap gap-2">
          <button
            v-for="chip in chips"
            :key="chip.id"
            type="button"
            class="rounded-md border border-line bg-graphite-panel px-3 py-1.5 text-xs text-text-secondary transition-colors"
            :class="[
              chip.incompatibilityReason
                ? 'cursor-not-allowed opacity-50'
                : 'hover:border-accent hover:text-accent',
              { 'border-accent text-accent': selectedBackend === chip.id },
            ]"
            :data-chip="chip.id"
            :data-incompatible="chip.incompatibilityReason ? 'true' : undefined"
            :data-runtime-runnable="chip.runtimeRunnable ? 'true' : 'false'"
            :disabled="isReadOnly || Boolean(chip.incompatibilityReason)"
            :title="isReadOnly ? t('gncControlCard.readOnlySelection') : (chip.incompatibilityReason ?? undefined)"
            @click="selectBackend(chip.id)"
          >
            {{ chip.label }}
          </button>
        </div>
      </div>
    </template>

    <!-- ── Essentials (per backend — option B raw gains) ─────────── -->
    <template #essentials>
      <p
        v-if="isReadOnly"
        class="rounded-md border border-warning/50 bg-warning/10 px-3 py-2 text-3xs leading-relaxed text-warning-foreground"
        data-rule88-source="control-selection"
      >
        {{ t('gncControlCard.selectionSourceCatalog') }}
      </p>

      <dl class="control-overview" data-state="control-overview">
        <div v-for="item in controlOverviewItems" :key="item.label">
          <dt>{{ item.label }}</dt>
          <dd>{{ item.value }}</dd>
        </div>
      </dl>

      <GncClosedLoopPreview
        :dataset="live.currentTrajectory"
        :acceptance="live.currentAcceptance"
        :allocation-backend="gnc.draft.allocation?.backend ?? null"
      />

      <div
        v-if="supportsGainScheduleMode"
        class="control-gain-mode space-y-2 rounded-md border border-line bg-graphite-panel/35 px-3 py-2"
        data-field="gain-mode-toggle"
      >
        <div
          class="flex items-center gap-4 border-b border-line"
          role="radiogroup"
          :aria-label="t('gncControlCard.gainModeAria')"
        >
          <button
            type="button"
            role="radio"
            :aria-checked="isExplicitStaticMode"
            data-mode="static"
            class="relative -mb-px border-b-2 pb-1.5 text-3xs font-medium transition-colors disabled:cursor-not-allowed"
            :class="isExplicitStaticMode
              ? 'border-accent text-accent'
              : 'border-transparent text-text-tertiary hover:text-text-secondary disabled:hover:text-text-tertiary'"
            :disabled="isReadOnly"
            :title="readOnlyControlTitle"
            @click="setScheduleMode('static')"
          >{{ t('gncControlCard.gainModeStatic') }}</button>
          <button
            type="button"
            role="radio"
            :aria-checked="isScheduleMode"
            data-mode="schedule"
            class="relative -mb-px border-b-2 pb-1.5 text-3xs font-medium transition-colors disabled:cursor-not-allowed"
            :class="isScheduleMode
              ? 'border-accent text-accent'
              : 'border-transparent text-text-tertiary hover:text-text-secondary disabled:hover:text-text-tertiary'"
            :disabled="isReadOnly"
            :title="readOnlyControlTitle"
            @click="setScheduleMode('schedule')"
          >{{ t('gncControlCard.gainModeSchedule') }}</button>
        </div>
        <p
          class="control-note text-3xs leading-relaxed text-text-tertiary"
          data-rule88-source="control-gain-mode"
          :data-gain-mode="scheduleMode"
        >
          {{
            isExplicitStaticMode
              ? t('gncControlCard.gainModeStaticNote')
              : t('gncControlCard.gainScheduleFallbackNote')
          }}
        </p>
      </div>

      <div
        v-if="supportsGainScheduleMode && isScheduleMode"
        class="control-schedule-shell border-t border-line/40 pt-3"
        data-source-body="schedule"
        data-section="gain-schedule"
      >
        <GncGainSchedulePanel :read-only="isReadOnly" />
      </div>

      <div
        v-if="staticSourceVisible"
        class="space-y-3"
        data-source-body="static"
      >

      <!-- PID Cascade — 3 broadcast sliders -->
      <div
        v-if="selectedBackend === 'pid-cascade'"
        class="space-y-3"
        data-essentials="pid-cascade"
      >
        <p
          v-if="showPidBroadcastFallbackNote"
          class="control-note rounded-md border border-warning/50 bg-warning/10 px-3 py-2 text-3xs leading-relaxed text-warning-foreground"
          data-rule88-source="pid-broadcast-fallback"
        >
          {{ t('gncControlCard.pidBroadcastFallbackNote') }}
        </p>
          <label class="block space-y-1.5">
            <span class="flex items-center justify-between gap-2">
              <span class="text-3xs text-text-muted">
                {{ t('gncControlCard.kp') }}
                <span v-if="isScheduleMode" class="text-text-tertiary">{{ t('gncControlCard.gainFallbackTag') }}</span>
              </span>
              <input
                type="number"
                step="0.01"
                min="0"
                :max="PID_GAIN_MAX"
                :value="pidKp"
                :readonly="scalarInputsReadOnly"
                data-field="pid-kp"
                :title="readOnlyControlTitle"
                :aria-invalid="pidKpValid.ariaInvalid"
                :aria-errormessage="pidKpValid.errorMessage ? 'ctrl-pid-kp-error' : undefined"
                :class="INPUT_CLASS"
                @input="(ev) => updatePid({ kp: Number((ev.target as HTMLInputElement).value) })"
              />
            </span>
            <p
              v-if="pidKpValid.errorMessage"
              :id="'ctrl-pid-kp-error'"
              class="text-3xs text-danger"
              role="alert"
              data-error="ctrl-pid-kp"
            >{{ pidKpValid.errorMessage }}</p>
            <input
              type="range" min="0" max="10" step="0.01"
              :value="pidKp"
              :disabled="scalarInputsReadOnly"
              :class="SLIDER_CLASS"
              aria-hidden="true"
              @input="(ev) => updatePid({ kp: Number((ev.target as HTMLInputElement).value) })"
            />
          </label>
          <label class="block space-y-1.5">
            <span class="flex items-center justify-between gap-2">
              <span class="text-3xs text-text-muted">
                {{ t('gncControlCard.ki') }}
                <span v-if="isScheduleMode" class="text-text-tertiary">{{ t('gncControlCard.gainFallbackTag') }}</span>
              </span>
              <input
                type="number"
                step="0.01"
                min="0"
                :max="PID_GAIN_MAX"
                :value="pidKi"
                :readonly="scalarInputsReadOnly"
                data-field="pid-ki"
                :title="readOnlyControlTitle"
                :aria-invalid="pidKiValid.ariaInvalid"
                :aria-errormessage="pidKiValid.errorMessage ? 'ctrl-pid-ki-error' : undefined"
                :class="INPUT_CLASS"
                @input="(ev) => updatePid({ ki: Number((ev.target as HTMLInputElement).value) })"
              />
            </span>
            <p
              v-if="pidKiValid.errorMessage"
              :id="'ctrl-pid-ki-error'"
              class="text-3xs text-danger"
              role="alert"
              data-error="ctrl-pid-ki"
            >{{ pidKiValid.errorMessage }}</p>
            <input
              type="range" min="0" max="1" step="0.01"
              :value="pidKi"
              :disabled="scalarInputsReadOnly"
              :class="SLIDER_CLASS"
              aria-hidden="true"
              @input="(ev) => updatePid({ ki: Number((ev.target as HTMLInputElement).value) })"
            />
          </label>
          <label class="block space-y-1.5">
            <span class="flex items-center justify-between gap-2">
              <span class="text-3xs text-text-muted">
                {{ t('gncControlCard.kd') }}
                <span v-if="isScheduleMode" class="text-text-tertiary">{{ t('gncControlCard.gainFallbackTag') }}</span>
              </span>
              <input
                type="number"
                step="0.01"
                min="0"
                :max="PID_GAIN_MAX"
                :value="pidKd"
                :readonly="scalarInputsReadOnly"
                data-field="pid-kd"
                :title="readOnlyControlTitle"
                :aria-invalid="pidKdValid.ariaInvalid"
                :aria-errormessage="pidKdValid.errorMessage ? 'ctrl-pid-kd-error' : undefined"
                :class="INPUT_CLASS"
                @input="(ev) => updatePid({ kd: Number((ev.target as HTMLInputElement).value) })"
              />
            </span>
            <p
              v-if="pidKdValid.errorMessage"
              :id="'ctrl-pid-kd-error'"
              class="text-3xs text-danger"
              role="alert"
              data-error="ctrl-pid-kd"
            >{{ pidKdValid.errorMessage }}</p>
            <input
              type="range" min="0" max="10" step="0.01"
              :value="pidKd"
              :disabled="scalarInputsReadOnly"
              :class="SLIDER_CLASS"
              aria-hidden="true"
              @input="(ev) => updatePid({ kd: Number((ev.target as HTMLInputElement).value) })"
            />
          </label>
      </div>

      <!-- LQR — dominant Q + R essentials -->
      <div
        v-else-if="selectedBackend === 'lqr'"
        class="space-y-3"
        data-essentials="lqr"
      >
        <label class="block space-y-1.5">
          <span class="flex items-center justify-between gap-2">
            <span class="text-3xs text-text-muted">{{ t('gncControlCard.lqrQ') }}</span>
            <input
              type="number"
              step="0.01"
              min="0"
              :value="lqrQRate"
              data-field="lqr-q"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              :aria-invalid="lqrQRateValid.ariaInvalid"
              :aria-errormessage="lqrQRateValid.errorMessage ? 'ctrl-lqr-q-error' : undefined"
              :class="INPUT_CLASS"
              @input="(ev) => updateLqrQRate(Number((ev.target as HTMLInputElement).value))"
            />
          </span>
          <input
            type="range" min="0" max="20" step="0.01"
            :value="lqrQRate"
            :disabled="scalarInputsReadOnly"
            :class="SLIDER_CLASS"
            aria-hidden="true"
            @input="(ev) => updateLqrQRate(Number((ev.target as HTMLInputElement).value))"
          />
        </label>
        <label class="block space-y-1.5">
          <span class="flex items-center justify-between gap-2">
            <span class="text-3xs text-text-muted">{{ t('gncControlCard.lqrR') }}</span>
            <input
              type="number"
              step="0.01"
              min="0"
              :value="lqrR"
              data-field="lqr-r"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              :aria-invalid="lqrRValid.ariaInvalid"
              :aria-errormessage="lqrRValid.errorMessage ? 'ctrl-lqr-r-error' : undefined"
              :class="INPUT_CLASS"
              @input="(ev) => updateLqrR(Number((ev.target as HTMLInputElement).value))"
            />
          </span>
          <input
            type="range" min="0" max="5" step="0.01"
            :value="lqrR"
            :disabled="scalarInputsReadOnly"
            :class="SLIDER_CLASS"
            aria-hidden="true"
            @input="(ev) => updateLqrR(Number((ev.target as HTMLInputElement).value))"
          />
        </label>
      </div>

      <!-- SDRE — dominant pitch Q/R essentials + online-solve toggle (Rule #8 gated) -->
      <div
        v-else-if="selectedBackend === 'sdre'"
        class="space-y-3"
        data-essentials="sdre"
      >
        <label class="block space-y-1.5">
          <span class="flex items-center justify-between gap-2">
            <span class="text-3xs text-text-muted">{{ t('gncControlCard.sdreQAttitude') }}</span>
            <input
              type="number"
              step="0.5"
              min="0"
              :value="sdreQAttitudePitch"
              data-field="sdre-q-attitude"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              :aria-invalid="sdreQAttitudePitchValid.ariaInvalid"
              :aria-errormessage="sdreQAttitudePitchValid.errorMessage ? 'ctrl-sdre-q-error' : undefined"
              :class="INPUT_CLASS"
              @input="(ev) => updateSdreQAttitudePitch(Number((ev.target as HTMLInputElement).value))"
            />
          </span>
          <input
            type="range" min="0" max="50" step="0.5"
            :value="sdreQAttitudePitch"
            :disabled="scalarInputsReadOnly"
            :class="SLIDER_CLASS"
            aria-hidden="true"
            @input="(ev) => updateSdreQAttitudePitch(Number((ev.target as HTMLInputElement).value))"
          />
        </label>
        <label class="block space-y-1.5">
          <span class="flex items-center justify-between gap-2">
            <span class="text-3xs text-text-muted">{{ t('gncControlCard.sdreRControl') }}</span>
            <input
              type="number"
              step="0.1"
              min="0"
              :value="sdreRControlPitch"
              data-field="sdre-r-control"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              :aria-invalid="sdreRControlPitchValid.ariaInvalid"
              :aria-errormessage="sdreRControlPitchValid.errorMessage ? 'ctrl-sdre-r-error' : undefined"
              :class="INPUT_CLASS"
              @input="(ev) => updateSdreRControlPitch(Number((ev.target as HTMLInputElement).value))"
            />
          </span>
          <input
            type="range" min="0" max="10" step="0.1"
            :value="sdreRControlPitch"
            :disabled="scalarInputsReadOnly"
            :class="SLIDER_CLASS"
            aria-hidden="true"
            @input="(ev) => updateSdreRControlPitch(Number((ev.target as HTMLInputElement).value))"
          />
        </label>
        <label class="flex items-center justify-between gap-2">
          <span class="text-3xs text-text-muted">
            {{ t('gncControlCard.sdreOnlineSolve') }}
            <span
              v-if="sdreOnlineFlightAdvisory"
              class="text-text-tertiary"
              data-field="sdre-online-mcu-note"
            >{{ t('gncControlCard.sdreOnlineFlightNote') }}</span>
          </span>
          <input
            type="checkbox"
            data-field="sdre-online-solve"
            :checked="sdreOnlineSolve"
            :disabled="scalarInputsReadOnly"
            :title="readOnlyControlTitle"
            @change="(ev) => updateSdreOnlineSolve((ev.target as HTMLInputElement).checked)"
          />
        </label>
      </div>

      <!-- Three-loop — 5 primary airframe gains (K_a/K_q/K_d/K_roll + moment_max) -->
      <div
        v-else-if="selectedBackend === 'three-loop'"
        class="space-y-3"
        data-essentials="three-loop"
      >
        <label class="block space-y-1.5">
          <span class="flex items-center justify-between gap-2">
            <span class="text-3xs text-text-muted">
              {{ t('gncControlCard.threeLoopKa') }}
              <span v-if="isScheduleMode" class="text-text-tertiary">{{ t('gncControlCard.gainFallbackTag') }}</span>
            </span>
            <input
              type="number"
              step="0.1"
              min="0"
              :value="threeLoopKA"
              data-field="three-loop-k-a"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              :aria-invalid="threeLoopKAValid.ariaInvalid"
              :aria-errormessage="threeLoopKAValid.errorMessage ? 'ctrl-3l-ka-error' : undefined"
              :class="INPUT_CLASS"
              @input="(ev) => updateThreeLoopGain('kA', Number((ev.target as HTMLInputElement).value))"
            />
          </span>
          <p
            v-if="threeLoopKAValid.errorMessage"
            :id="'ctrl-3l-ka-error'"
            class="text-3xs text-danger"
            role="alert"
            data-error="ctrl-3l-ka"
          >{{ threeLoopKAValid.errorMessage }}</p>
          <input
            type="range" min="0" max="50" step="0.1"
            :value="threeLoopKA"
            :disabled="scalarInputsReadOnly"
            :class="SLIDER_CLASS"
            aria-hidden="true"
            @input="(ev) => updateThreeLoopGain('kA', Number((ev.target as HTMLInputElement).value))"
          />
        </label>
        <label class="block space-y-1.5">
          <span class="flex items-center justify-between gap-2">
            <span class="text-3xs text-text-muted">
              {{ t('gncControlCard.threeLoopKq') }}
              <span v-if="isScheduleMode" class="text-text-tertiary">{{ t('gncControlCard.gainFallbackTag') }}</span>
            </span>
            <input
              type="number"
              step="0.1"
              min="0"
              :value="threeLoopKQ"
              data-field="three-loop-k-q"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              :aria-invalid="threeLoopKQValid.ariaInvalid"
              :aria-errormessage="threeLoopKQValid.errorMessage ? 'ctrl-3l-kq-error' : undefined"
              :class="INPUT_CLASS"
              @input="(ev) => updateThreeLoopGain('kQ', Number((ev.target as HTMLInputElement).value))"
            />
          </span>
          <p
            v-if="threeLoopKQValid.errorMessage"
            :id="'ctrl-3l-kq-error'"
            class="text-3xs text-danger"
            role="alert"
            data-error="ctrl-3l-kq"
          >{{ threeLoopKQValid.errorMessage }}</p>
          <input
            type="range" min="0" max="10" step="0.1"
            :value="threeLoopKQ"
            :disabled="scalarInputsReadOnly"
            :class="SLIDER_CLASS"
            aria-hidden="true"
            @input="(ev) => updateThreeLoopGain('kQ', Number((ev.target as HTMLInputElement).value))"
          />
        </label>
        <label class="block space-y-1.5">
          <span class="flex items-center justify-between gap-2">
            <span class="text-3xs text-text-muted">
              {{ t('gncControlCard.threeLoopKd') }}
              <span v-if="isScheduleMode" class="text-text-tertiary">{{ t('gncControlCard.gainFallbackTag') }}</span>
            </span>
            <input
              type="number"
              step="0.05"
              min="0"
              :value="threeLoopKD"
              data-field="three-loop-k-d"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              :aria-invalid="threeLoopKDValid.ariaInvalid"
              :aria-errormessage="threeLoopKDValid.errorMessage ? 'ctrl-3l-kd-error' : undefined"
              :class="INPUT_CLASS"
              @input="(ev) => updateThreeLoopGain('kD', Number((ev.target as HTMLInputElement).value))"
            />
          </span>
          <p
            v-if="threeLoopKDValid.errorMessage"
            :id="'ctrl-3l-kd-error'"
            class="text-3xs text-danger"
            role="alert"
            data-error="ctrl-3l-kd"
          >{{ threeLoopKDValid.errorMessage }}</p>
          <input
            type="range" min="0" max="5" step="0.05"
            :value="threeLoopKD"
            :disabled="scalarInputsReadOnly"
            :class="SLIDER_CLASS"
            aria-hidden="true"
            @input="(ev) => updateThreeLoopGain('kD', Number((ev.target as HTMLInputElement).value))"
          />
        </label>
        <label class="block space-y-1.5">
          <span class="flex items-center justify-between gap-2">
            <span class="text-3xs text-text-muted">
              {{ t('gncControlCard.threeLoopKroll') }}
              <span v-if="isScheduleMode" class="text-text-tertiary">{{ t('gncControlCard.gainFallbackTag') }}</span>
            </span>
            <input
              type="number"
              step="0.01"
              min="0"
              :value="threeLoopKRoll"
              data-field="three-loop-k-roll"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              :aria-invalid="threeLoopKRollValid.ariaInvalid"
              :aria-errormessage="threeLoopKRollValid.errorMessage ? 'ctrl-3l-kroll-error' : undefined"
              :class="INPUT_CLASS"
              @input="(ev) => updateThreeLoopGain('kRoll', Number((ev.target as HTMLInputElement).value))"
            />
          </span>
          <p
            v-if="threeLoopKRollValid.errorMessage"
            :id="'ctrl-3l-kroll-error'"
            class="text-3xs text-danger"
            role="alert"
            data-error="ctrl-3l-kroll"
          >{{ threeLoopKRollValid.errorMessage }}</p>
          <input
            type="range" min="0" max="1" step="0.01"
            :value="threeLoopKRoll"
            :disabled="scalarInputsReadOnly"
            :class="SLIDER_CLASS"
            aria-hidden="true"
            @input="(ev) => updateThreeLoopGain('kRoll', Number((ev.target as HTMLInputElement).value))"
          />
          <p class="control-note text-3xs leading-relaxed text-text-tertiary">
            {{ t('gncControlCard.threeLoopKrollNote') }}
          </p>
        </label>

        <!-- moment_max saturation Vector3 [roll, pitch, yaw] (N·m) -->
        <div class="control-axis-panel space-y-1.5">
          <span class="text-3xs text-text-muted">{{ t('gncControlCard.threeLoopMomentMax') }}</span>
          <div class="grid grid-cols-3 gap-2">
            <label class="block space-y-1">
              <span class="text-3xs text-text-tertiary">{{ t('gncControlCard.threeLoopMomentMaxRoll') }}</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="threeLoopMomentMaxRoll"
                data-field="three-loop-moment-max-roll"
                :readonly="scalarInputsReadOnly"
                :title="readOnlyControlTitle"
                :aria-invalid="threeLoopMomentMaxRollValid.ariaInvalid"
                :class="INPUT_CLASS"
                @input="(ev) => updateThreeLoopMomentMax(0, Number((ev.target as HTMLInputElement).value))"
              />
            </label>
            <label class="block space-y-1">
              <span class="text-3xs text-text-tertiary">{{ t('gncControlCard.threeLoopMomentMaxPitch') }}</span>
              <input
                type="number"
                step="0.5"
                min="0"
                :value="threeLoopMomentMaxPitch"
                data-field="three-loop-moment-max-pitch"
                :readonly="scalarInputsReadOnly"
                :title="readOnlyControlTitle"
                :aria-invalid="threeLoopMomentMaxPitchValid.ariaInvalid"
                :class="INPUT_CLASS"
                @input="(ev) => updateThreeLoopMomentMax(1, Number((ev.target as HTMLInputElement).value))"
              />
            </label>
            <label class="block space-y-1">
              <span class="text-3xs text-text-tertiary">{{ t('gncControlCard.threeLoopMomentMaxYaw') }}</span>
              <input
                type="number"
                step="0.5"
                min="0"
                :value="threeLoopMomentMaxYaw"
                data-field="three-loop-moment-max-yaw"
                :readonly="scalarInputsReadOnly"
                :title="readOnlyControlTitle"
                :aria-invalid="threeLoopMomentMaxYawValid.ariaInvalid"
                :class="INPUT_CLASS"
                @input="(ev) => updateThreeLoopMomentMax(2, Number((ev.target as HTMLInputElement).value))"
              />
            </label>
          </div>
        </div>

        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.threeLoopEssentialsNote') }}
        </p>
      </div>

      <!-- H∞ — placeholder (uses LQR Q/R weights; tuning on Page 3.4 — 2.B.3) -->
      <div
        v-else-if="selectedBackend === 'h-infinity'"
        class="text-3xs leading-relaxed text-text-tertiary"
        data-essentials="h-infinity"
      >
        {{ t('gncControlCard.hinfEssentialsNote') }}
      </div>

      <!-- INDI / Dynamic Inversion — 1 essential (slice 2.B.3) -->
      <div
        v-else-if="selectedBackend === 'dynamic-inversion'"
        class="space-y-3"
        data-essentials="dynamic-inversion"
      >
        <label class="block space-y-1.5">
          <span class="flex items-center justify-between gap-2">
            <span class="text-3xs text-text-muted">{{ t('gncControlCard.indiOmegaDotCutoffHz') }}</span>
            <input
              type="number"
              step="1"
              min="0"
              :value="indiOmegaDotCutoffHz"
              data-field="indi-omega-dot-cutoff-hz"
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              :class="INPUT_CLASS"
              @input="(ev) => updateIndiOmegaDotCutoffHz(Number((ev.target as HTMLInputElement).value))"
            />
          </span>
          <input
            type="range" min="0" max="200" step="1"
            :value="indiOmegaDotCutoffHz"
            :disabled="isReadOnly"
            :class="SLIDER_CLASS"
            aria-hidden="true"
            @input="(ev) => updateIndiOmegaDotCutoffHz(Number((ev.target as HTMLInputElement).value))"
          />
        </label>
        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.indiEssentialsNote') }}
        </p>
      </div>

      <!-- SMC — 1 essential (slice 2.B.3) -->
      <div
        v-else-if="selectedBackend === 'sliding-mode-control'"
        class="space-y-2"
        data-essentials="sliding-mode-control"
      >
        <label class="flex items-center justify-between gap-2">
          <span class="text-3xs text-text-muted">{{ t('gncControlCard.smcEta') }}</span>
          <input
            type="number"
            step="0.1"
            min="0"
            :value="smcEta"
            data-field="smc-eta"
            :readonly="scalarInputsReadOnly"
            :title="readOnlyControlTitle"
            class="w-24 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
            @input="(ev) => updateSmcEta(Number((ev.target as HTMLInputElement).value))"
          />
        </label>
        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.smcEssentialsNote') }}
        </p>
      </div>

      <!-- LMPC — 1 essential (slice 2.B.3) -->
      <div
        v-else-if="selectedBackend === 'linear-mpc'"
        class="space-y-2"
        data-essentials="linear-mpc"
      >
        <label class="flex items-center justify-between gap-2">
          <span class="text-3xs text-text-muted">{{ t('gncControlCard.lmpcAttitudeIntegralGain') }}</span>
          <input
            type="number"
            step="0.01"
            min="0"
            :value="lmpcAttitudeIntegralGain"
            data-field="lmpc-attitude-integral-gain"
            :readonly="isReadOnly"
            :title="readOnlyControlTitle"
            class="w-24 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
            @input="(ev) => updateLmpcAttitudeIntegralGain(Number((ev.target as HTMLInputElement).value))"
          />
        </label>
        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.lmpcEssentialsNote') }}
        </p>
      </div>

      </div>

      <!-- Static controller policy belongs exclusively to the Static source.
           Schedule exposes no competing scalar-policy surface. -->
      <section
        v-if="staticSourceVisible"
        class="space-y-2 border-t border-line/50 pt-3"
        data-section="controller-general-policy"
      >
        <h4 class="text-3xs font-medium uppercase tracking-wide text-text-secondary">
          {{ t('gncControlCard.controllerPolicy') }}
        </h4>
        <label class="block space-y-1.5" data-essentials="control-start-delay">
          <span class="flex items-center justify-between gap-2">
            <span class="text-3xs text-text-muted">
              {{ t('gncControlCard.controlStartDelay') }}
            </span>
            <input
              type="number"
              step="0.05"
              min="0"
              :max="CONTROL_START_DELAY_MAX"
              :value="controlStartDelayS"
              :readonly="isReadOnly"
              data-field="control-start-delay"
              :title="readOnlyControlTitle"
              :class="INPUT_CLASS"
              @input="(ev) => updateControlStartDelayS(Number((ev.target as HTMLInputElement).value))"
            />
          </span>
          <p class="control-note text-3xs leading-relaxed text-text-tertiary">
            {{ t('gncControlCard.controlStartDelayNote') }}
          </p>
        </label>
      </section>
    </template>

    <template #policy>
      <div
        v-if="selectedBackend === 'pid-cascade'"
        class="space-y-4"
        data-section="pid-controller-policy"
      >
        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.controllerPolicyNote') }}
        </p>
        <label class="flex items-center justify-between gap-2 text-3xs">
          <span class="text-text-muted">ω LPF (Hz)</span>
          <input
            type="number" step="1" min="0"
            :value="pidOmegaLpfCutoffHz"
            data-field="pid-omega-lpf-cutoff-hz"
            :readonly="isReadOnly"
            :title="readOnlyControlTitle"
            :class="INPUT_CLASS"
            @input="(ev) => updatePidOmegaLpfCutoffHz(Number((ev.target as HTMLInputElement).value))"
          />
        </label>

        <div class="space-y-2" data-policy-group="alpha-authority" data-field="pid-alpha-auth-grid">
          <p class="control-note text-3xs text-text-muted">{{ t('gncControlCard.pidAlphaAuthHelp') }}</p>
          <div class="grid grid-cols-2 gap-1.5 text-3xs">
            <label
              v-for="field in pidAlphaPolicyFields"
              :key="field.key"
              class="flex items-center justify-between gap-1.5"
            >
              <span class="text-text-muted">{{ field.label }}</span>
              <input
                type="number" min="0"
                :step="field.step"
                :max="field.max"
                :value="field.value"
                :data-field="field.dataField"
                :readonly="isReadOnly"
                :title="readOnlyControlTitle"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                @input="(ev) => updatePidAlphaAuth(field.key, Number((ev.target as HTMLInputElement).value))"
              />
            </label>
          </div>
        </div>

        <div class="space-y-2" data-policy-group="altitude-hold" data-field="pid-alt-hold-grid">
          <p class="control-note text-3xs text-text-muted">{{ t('gncControlCard.pidAltHoldHelp') }}</p>
          <div class="grid grid-cols-2 gap-1.5 text-3xs">
            <label
              v-for="field in pidAltHoldPolicyFields"
              :key="field.key"
              class="flex items-center justify-between gap-1.5"
            >
              <span class="text-text-muted">{{ field.label }}</span>
              <input
                type="number" min="0"
                :step="field.step"
                :max="field.max"
                :value="field.value"
                :data-field="field.dataField"
                :readonly="isReadOnly"
                :title="readOnlyControlTitle"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                @input="(ev) => updatePidAltHold(field.key, Number((ev.target as HTMLInputElement).value))"
              />
            </label>
            <label class="col-span-2 flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncControlCard.pidAltHoldDirectFin') }}</span>
              <input
                type="checkbox"
                :checked="pidAltHoldDirectFinOutput"
                data-field="pid-alt-hold-direct-fin-output"
                :disabled="isReadOnly"
                :title="readOnlyControlTitle"
                class="h-3.5 w-3.5 rounded border border-line bg-graphite-panel"
                @change="(ev) => updatePidAltHoldDirectFin((ev.target as HTMLInputElement).checked)"
              />
            </label>
          </div>
        </div>
      </div>
    </template>

    <!-- ── Advanced — per-backend deep knobs (J-GNC-LIVE-LAB.CONTROL-ADV) -->
    <template #advanced>
      <!-- PID-cascade advanced: outer attitude loop + rate-loop LPF -->
      <div
        v-if="selectedBackend === 'pid-cascade'"
        class="space-y-2"
        data-advanced="pid-cascade"
      >
        <p class="control-note text-3xs text-text-muted">{{ t('gncControlCard.pidAdvancedHelp') }}</p>
        <div class="grid grid-cols-2 gap-1.5 text-3xs">
          <label class="flex items-center justify-between gap-1.5">
            <span class="text-text-muted">
              k_att pitch
              <span
                v-if="pidKAttSource('pitch') === 'catalog'"
                class="ml-1 rounded border border-cyan-400/40 px-1 font-mono text-[9px] text-cyan-300"
              >catalog</span>
            </span>
            <input
              type="number" step="0.1" min="0"
              :value="pidKAttPitch"
              data-field="pid-k-att-pitch"
              :data-source="pidKAttSource('pitch')"
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updatePidKAtt('pitch', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
          <label class="flex items-center justify-between gap-1.5">
            <span class="text-text-muted">
              k_att yaw
              <span
                v-if="pidKAttSource('yaw') === 'catalog'"
                class="ml-1 rounded border border-cyan-400/40 px-1 font-mono text-[9px] text-cyan-300"
              >catalog</span>
            </span>
            <input
              type="number" step="0.1" min="0"
              :value="pidKAttYaw"
              data-field="pid-k-att-yaw"
              :data-source="pidKAttSource('yaw')"
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updatePidKAtt('yaw', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
          <label class="flex items-center justify-between gap-1.5">
            <span class="text-text-muted">
              k_att roll
              <span
                v-if="pidKAttSource('roll') === 'catalog'"
                class="ml-1 rounded border border-cyan-400/40 px-1 font-mono text-[9px] text-cyan-300"
              >catalog</span>
            </span>
            <input
              type="number" step="0.1" min="0"
              :value="pidKAttRoll"
              data-field="pid-k-att-roll"
              :data-source="pidKAttSource('roll')"
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updatePidKAtt('roll', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
        </div>
        <!-- J-OOSC — per-axis rate-loop gains. Override the broadcast Kp/Ki/Kd
             per axis; an empty cell inherits the broadcast triple. Wired to
             control.perAxisGains → control_params kp_pitch/... (Rule #16). -->
        <p class="control-note mt-2 text-3xs text-text-muted">
          {{ t('gncControlCard.pidPerAxisHelp') }}
        </p>
        <div
          class="grid grid-cols-[auto_1fr_1fr_1fr] items-center gap-1.5 text-3xs"
          data-field="pid-per-axis-grid"
        >
          <span></span>
          <span class="text-center text-text-muted">Kp</span>
          <span class="text-center text-text-muted">Ki</span>
          <span class="text-center text-text-muted">Kd</span>
          <template v-for="axis in PID_AXES" :key="axis">
            <span class="text-text-muted">
              {{ axis }}
              <span
                v-if="axisHasCatalogPerAxis(axis)"
                class="ml-1 rounded border border-cyan-400/40 px-1 font-mono text-[9px] text-cyan-300"
              >catalog</span>
            </span>
            <input
              v-for="term in PID_TERMS"
              :key="term"
              type="number"
              step="0.1"
              min="0"
              :value="perAxisGain(term, axis) ?? ''"
              :placeholder="t('gncControlCard.pidPerAxisBroadcast')"
              :data-field="`pid-${term}-${axis}`"
              :data-source="perAxisGainSource(term, axis)"
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              class="w-full rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updatePerAxisGain(term, axis, (ev.target as HTMLInputElement).value)"
            />
          </template>
        </div>
        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.pidAdvancedNote') }}
        </p>
      </div>

      <!-- LQR advanced: full Q (6) + R (3) diagonals -->
      <div
        v-else-if="selectedBackend === 'lqr'"
        class="space-y-2"
        data-advanced="lqr"
      >
        <p class="control-note text-3xs text-text-muted">{{ t('gncControlCard.lqrAdvancedHelp') }}</p>
        <div class="space-y-1">
          <div class="font-mono text-3xs text-text-muted">Q diag (δθ_roll, δθ_pitch, δθ_yaw, ω_roll, ω_pitch, ω_yaw)</div>
          <div class="grid grid-cols-6 gap-1">
            <input
              v-for="i in 6" :key="`q${i - 1}`"
              type="number" step="0.1" min="0"
              :value="lqrQAt(i - 1)"
              :data-field="`lqr-q-${i - 1}`"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateLqrQAt(i - 1, Number((ev.target as HTMLInputElement).value))"
            />
          </div>
          <div class="font-mono text-3xs text-text-muted">R diag (M_roll, M_pitch, M_yaw)</div>
          <div class="grid grid-cols-3 gap-1">
            <input
              v-for="i in 3" :key="`r${i - 1}`"
              type="number" step="0.01" min="0"
              :value="lqrRAt(i - 1)"
              :data-field="`lqr-r-${i - 1}`"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateLqrRAt(i - 1, Number((ev.target as HTMLInputElement).value))"
            />
          </div>
        </div>
        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.lqrAdvancedNote') }}
        </p>
      </div>

      <!-- Three-loop advanced: outer accel-loop (Jackson §VIII) -->
      <div
        v-else-if="selectedBackend === 'three-loop'"
        class="space-y-2"
        data-advanced="three-loop"
      >
        <p class="control-note text-3xs text-text-muted">{{ t('gncControlCard.threeLoopAdvancedHelp') }}</p>
        <div class="grid grid-cols-3 gap-1.5 text-3xs">
          <label class="flex items-center justify-between gap-1.5">
            <span class="text-text-muted">T_a (s)</span>
            <input
              type="number" step="0.01" min="0"
              :value="threeLoopTA"
              data-field="three-loop-t-a"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="w-14 rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateThreeLoop('tA', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
          <label class="flex items-center justify-between gap-1.5">
            <span class="text-text-muted">K_i_a</span>
            <input
              type="number" step="0.1" min="0"
              :value="threeLoopKIA"
              data-field="three-loop-k-i-a"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="w-14 rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateThreeLoop('kIA', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
          <label class="flex items-center justify-between gap-1.5">
            <span class="text-text-muted">int clamp</span>
            <input
              type="number" step="0.1" min="0"
              :value="threeLoopAccelIntClamp"
              data-field="three-loop-accel-int-clamp"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="w-14 rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateThreeLoop('accelIntClamp', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
        </div>
        <div class="grid grid-cols-3 gap-1.5 text-3xs">
          <label class="space-y-1">
            <span class="block text-text-muted">q_cmd max (rad/s)</span>
            <input
              type="number" step="0.1" min="0" max="50"
              :value="threeLoopQCmdMax"
              data-field="three-loop-q-cmd-max"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="w-full rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateThreeLoop('qCmdMax', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
          <label class="space-y-1">
            <span class="block text-text-muted">a/q̄ coeff</span>
            <input
              type="number" step="0.0001" min="0" max="1"
              :value="threeLoopAccelAuthorityQbarCoeff"
              data-field="three-loop-accel-authority-qbar-coeff"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="w-full rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateThreeLoop('accelAuthorityQbarCoeff', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
          <label class="space-y-1">
            <span class="block text-text-muted">a floor (m/s²)</span>
            <input
              type="number" step="0.1" min="0" max="1000"
              :value="threeLoopAccelAuthorityFloorMps2"
              data-field="three-loop-accel-authority-floor-mps2"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="w-full rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateThreeLoop('accelAuthorityFloorMps2', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
        </div>

        <!-- J-DFA.1 — synthesise {kA,kQ,kD,kRoll,momentMax} from this
             airframe's aero tables (backend: controls_design). -->
        <div class="space-y-1.5">
          <button
            type="button"
            data-testid="three-loop-design-btn"
            :disabled="isReadOnly || threeLoopDesigning"
            :title="readOnlyControlTitle"
            class="w-full rounded border border-accent/40 bg-accent/[0.06] px-2 py-1 text-3xs font-medium text-accent transition hover:border-accent hover:bg-accent/[0.12] disabled:cursor-not-allowed disabled:opacity-50"
            @click="designThreeLoopGains"
          >
            {{ threeLoopDesigning ? t('controlBody.designing') : t('controlBody.designFromAero') }}
          </button>

          <p
            v-if="threeLoopDesignError"
            data-testid="three-loop-design-error"
            class="text-3xs leading-relaxed text-amber-400"
          >
            {{ threeLoopDesignError }}
          </p>

          <div
            v-else-if="threeLoopDesignProvenance"
            data-testid="three-loop-design-provenance"
            class="rounded border border-line bg-graphite-panel/60 px-2 py-1 text-3xs text-text-tertiary"
          >
            <span class="text-text-muted">{{ t('controlBody.designedAt') }}</span>
            Mach {{ threeLoopDesignProvenance.mach.toFixed(2) }},
            {{ threeLoopDesignProvenance.altitude_m.toFixed(0) }} m
            · ω_AF {{ threeLoopDesignProvenance.omega_af_rad_s.toFixed(1) }} rad/s
            ·
            <span
              :class="threeLoopDesignProvenance.classification === 'stable'
                ? 'text-emerald-400'
                : 'text-amber-400'"
            >{{ threeLoopDesignProvenance.classification }}</span>
          </div>

          <p
            v-for="(w, wi) in threeLoopDesignWarnings"
            :key="`tl-warn-${wi}`"
            data-testid="three-loop-design-warning"
            class="text-3xs leading-relaxed text-amber-400"
          >
            ⚠ {{ w }}
          </p>
        </div>

        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.threeLoopAdvancedNote') }}
        </p>
      </div>

      <!-- INDI advanced: moment saturation + DAL-B switch -->
      <div
        v-else-if="selectedBackend === 'dynamic-inversion'"
        class="space-y-2"
        data-advanced="indi"
      >
        <p class="control-note text-3xs text-text-muted">{{ t('gncControlCard.indiAdvancedHelp') }}</p>
        <div class="grid grid-cols-3 gap-1.5 text-3xs">
          <label class="flex items-center justify-between gap-1.5">
            <span class="text-text-muted">M_max roll</span>
            <input
              type="number" step="0.1" min="0"
              :value="indiMomentMaxRoll"
              data-field="indi-moment-max-roll"
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              class="w-14 rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateIndi('momentMaxRoll', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
          <label class="flex items-center justify-between gap-1.5">
            <span class="text-text-muted">M_max pitch</span>
            <input
              type="number" step="0.5" min="0"
              :value="indiMomentMaxPitch"
              data-field="indi-moment-max-pitch"
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              class="w-14 rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateIndi('momentMaxPitch', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
          <label class="flex items-center justify-between gap-1.5">
            <span class="text-text-muted">M_max yaw</span>
            <input
              type="number" step="0.5" min="0"
              :value="indiMomentMaxYaw"
              data-field="indi-moment-max-yaw"
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              class="w-14 rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateIndi('momentMaxYaw', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
        </div>
        <label class="flex items-center gap-2 text-3xs text-text-muted">
          <input
            type="checkbox"
            :checked="indiThrowOnSingularG"
            data-field="indi-throw-on-singular-g"
            :disabled="isReadOnly"
            :title="readOnlyControlTitle"
            class="accent-accent"
            @change="(ev) => updateIndi('throwOnSingularG', (ev.target as HTMLInputElement).checked)"
          />
          <span>{{ t('gncControlCard.indiThrowLabel') }}</span>
        </label>
        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.indiAdvancedNote') }}
        </p>
      </div>

      <!-- SMC advanced: per-axis K + Φ (boundary layer) -->
      <div
        v-else-if="selectedBackend === 'sliding-mode-control'"
        class="space-y-2"
        data-advanced="smc"
      >
        <p class="control-note text-3xs text-text-muted">{{ t('gncControlCard.smcAdvancedHelp') }}</p>
        <div class="grid grid-cols-3 gap-1.5 text-3xs">
          <div v-for="axis in (['roll', 'pitch', 'yaw'] as const)" :key="`smc-k-${axis}`" class="space-y-1">
            <div class="font-mono text-text-muted">K_{{ axis }}</div>
            <input
              type="number" step="0.5" min="0"
              :value="smcKAt(axis)"
              :data-field="`smc-k-${axis}`"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="w-full rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateSmc(`k${axis[0].toUpperCase()}${axis.slice(1)}` as never, Number((ev.target as HTMLInputElement).value))"
            />
          </div>
        </div>
        <div class="grid grid-cols-3 gap-1.5 text-3xs">
          <div v-for="axis in (['roll', 'pitch', 'yaw'] as const)" :key="`smc-phi-${axis}`" class="space-y-1">
            <div class="font-mono text-text-muted">Φ_{{ axis }}</div>
            <input
              type="number" step="0.01" min="0"
              :value="smcPhiAt(axis)"
              :data-field="`smc-phi-${axis}`"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="w-full rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateSmc(`phi${axis[0].toUpperCase()}${axis.slice(1)}` as never, Number((ev.target as HTMLInputElement).value))"
            />
          </div>
        </div>
        <div class="grid grid-cols-3 gap-1.5 text-3xs">
          <label class="space-y-1">
            <span class="block font-mono text-text-muted">M_max roll (N·m)</span>
            <input
              type="number" step="0.1" min="0" max="1000"
              :value="smcMomentMaxAt('roll')"
              data-field="smc-moment-max-roll"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="w-full rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateSmc('momentMaxRoll', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
          <label class="space-y-1">
            <span class="block font-mono text-text-muted">M_max pitch (N·m)</span>
            <input
              type="number" step="0.1" min="0" max="1000"
              :value="smcMomentMaxAt('pitch')"
              data-field="smc-moment-max-pitch"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="w-full rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateSmc('momentMaxPitch', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
          <label class="space-y-1">
            <span class="block font-mono text-text-muted">M_max yaw (N·m)</span>
            <input
              type="number" step="0.1" min="0" max="1000"
              :value="smcMomentMaxAt('yaw')"
              data-field="smc-moment-max-yaw"
              :readonly="scalarInputsReadOnly"
              :title="readOnlyControlTitle"
              class="w-full rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateSmc('momentMaxYaw', Number((ev.target as HTMLInputElement).value))"
            />
          </label>
        </div>
        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.smcAdvancedNote') }}
        </p>
      </div>

      <!-- LMPC advanced: integral clamps per axis + leak rate -->
      <div
        v-else-if="selectedBackend === 'linear-mpc'"
        class="space-y-2"
        data-advanced="lmpc"
      >
        <p class="control-note text-3xs text-text-muted">{{ t('gncControlCard.lmpcAdvancedHelp') }}</p>
        <div class="grid grid-cols-3 gap-1.5 text-3xs">
          <label v-for="axis in (['roll', 'pitch', 'yaw'] as const)" :key="`lmpc-clamp-${axis}`" class="flex items-center justify-between gap-1.5">
            <span class="text-text-muted">clamp_{{ axis }}</span>
            <input
              type="number" step="0.1" min="0"
              :value="lmpcClampAt(axis)"
              :data-field="`lmpc-clamp-${axis}`"
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              class="w-14 rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-text-primary"
              @input="(ev) => updateLmpc(`attitudeIntegralClamp${axis[0].toUpperCase()}${axis.slice(1)}` as never, Number((ev.target as HTMLInputElement).value))"
            />
          </label>
        </div>
        <label class="flex items-center justify-between gap-1.5 text-3xs text-text-muted">
          <span>integrator leak (Hz)</span>
          <input
            type="number" step="0.01" min="0"
            :value="lmpcLeakHz"
            data-field="lmpc-leak-hz"
            :readonly="isReadOnly"
            :title="readOnlyControlTitle"
            class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
            @input="(ev) => updateLmpc('attitudeIntegralLeakHz', Number((ev.target as HTMLInputElement).value))"
          />
        </label>
        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.lmpcAdvancedNote') }}
        </p>
      </div>

      <!-- SDRE advanced: full 3-axis Q_att / Q_rate / R_control + per-phase
           weight schedule (Q_att_terminal / Q_rate_terminal / R_terminal).
           J-SDRE-ADVANCED (2026-07-10) — closes the founding MODERATE gap
           (Q_rate hidden across all 3 axes + terminal weights unreachable).
           Rule #104: the factory rolls off the roll channel for tactical
           airframes; the roll entries stay editable here so the operator
           sees the honest picture. -->
      <div
        v-else-if="selectedBackend === 'sdre'"
        class="space-y-2"
        data-advanced="sdre"
      >
        <p class="control-note text-3xs text-text-muted">{{ t('gncControlCard.sdreAdvancedHelp') }}</p>
        <div class="space-y-1">
          <div class="font-mono text-3xs text-text-muted">Q_attitude (roll, pitch, yaw)</div>
          <div class="grid grid-cols-3 gap-1">
            <input
              type="number" step="0.5" min="0" :value="sdreQAttitudeRoll"
              data-field="sdre-q-att-roll" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreQAttitude', 0, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.5" min="0" :value="sdreQAttitudePitch"
              data-field="sdre-q-att-pitch" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreQAttitude', 1, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.5" min="0" :value="sdreQAttitudeYaw"
              data-field="sdre-q-att-yaw" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreQAttitude', 2, Number((ev.target as HTMLInputElement).value))"
            />
          </div>
          <div class="font-mono text-3xs text-text-muted">Q_rate (roll, pitch, yaw) — body-rate penalty</div>
          <div class="grid grid-cols-3 gap-1">
            <input
              type="number" step="0.05" min="0" :value="sdreQRateRoll"
              data-field="sdre-q-rate-roll" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreQRate', 0, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.05" min="0" :value="sdreQRatePitch"
              data-field="sdre-q-rate-pitch" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreQRate', 1, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.05" min="0" :value="sdreQRateYaw"
              data-field="sdre-q-rate-yaw" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreQRate', 2, Number((ev.target as HTMLInputElement).value))"
            />
          </div>
          <div class="font-mono text-3xs text-text-muted">R_control (M_roll, M_pitch, M_yaw)</div>
          <div class="grid grid-cols-3 gap-1">
            <input
              type="number" step="0.1" min="0" :value="sdreRControlRoll"
              data-field="sdre-r-ctrl-roll" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreRControl', 0, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.1" min="0" :value="sdreRControlPitch"
              data-field="sdre-r-ctrl-pitch" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreRControl', 1, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.1" min="0" :value="sdreRControlYaw"
              data-field="sdre-r-ctrl-yaw" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreRControl', 2, Number((ev.target as HTMLInputElement).value))"
            />
          </div>
        </div>

        <!-- Per-phase weight schedule toggle + terminal weights (default off) -->
        <label class="mt-2 flex items-center justify-between gap-2 border-t border-line/40 pt-2">
          <span class="text-3xs text-text-muted">{{ t('gncControlCard.sdrePerPhaseWeights') }}</span>
          <input
            type="checkbox"
            data-field="sdre-per-phase-weights"
            :checked="sdrePerPhaseWeights"
            :disabled="scalarInputsReadOnly"
            :title="readOnlyControlTitle"
            @change="(ev) => updateSdrePerPhaseWeights((ev.target as HTMLInputElement).checked)"
          />
        </label>
        <div
          v-if="sdrePerPhaseWeights"
          class="space-y-1 rounded border border-line/40 bg-graphite-panel/40 p-1.5"
          data-state="sdre-terminal-open"
        >
          <div class="font-mono text-3xs text-text-muted">Q_attitude_terminal (roll, pitch, yaw)</div>
          <div class="grid grid-cols-3 gap-1">
            <input
              type="number" step="0.25" min="0" :value="sdreQAttTermRoll"
              data-field="sdre-q-att-term-roll" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreQAttitudeTerminal', 0, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.25" min="0" :value="sdreQAttTermPitch"
              data-field="sdre-q-att-term-pitch" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreQAttitudeTerminal', 1, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.25" min="0" :value="sdreQAttTermYaw"
              data-field="sdre-q-att-term-yaw" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreQAttitudeTerminal', 2, Number((ev.target as HTMLInputElement).value))"
            />
          </div>
          <div class="font-mono text-3xs text-text-muted">Q_rate_terminal (roll, pitch, yaw)</div>
          <div class="grid grid-cols-3 gap-1">
            <input
              type="number" step="0.05" min="0" :value="sdreQRateTermRoll"
              data-field="sdre-q-rate-term-roll" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreQRateTerminal', 0, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.05" min="0" :value="sdreQRateTermPitch"
              data-field="sdre-q-rate-term-pitch" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreQRateTerminal', 1, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.05" min="0" :value="sdreQRateTermYaw"
              data-field="sdre-q-rate-term-yaw" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreQRateTerminal', 2, Number((ev.target as HTMLInputElement).value))"
            />
          </div>
          <div class="font-mono text-3xs text-text-muted">R_control_terminal (M_roll, M_pitch, M_yaw)</div>
          <div class="grid grid-cols-3 gap-1">
            <input
              type="number" step="0.5" min="0" :value="sdreRCtrlTermRoll"
              data-field="sdre-r-ctrl-term-roll" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreRControlTerminal', 0, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.5" min="0" :value="sdreRCtrlTermPitch"
              data-field="sdre-r-ctrl-term-pitch" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreRControlTerminal', 1, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.5" min="0" :value="sdreRCtrlTermYaw"
              data-field="sdre-r-ctrl-term-yaw" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateSdreDiagAxis('sdreRControlTerminal', 2, Number((ev.target as HTMLInputElement).value))"
            />
          </div>
        </div>
        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.sdreAdvancedNote') }}
        </p>
      </div>

      <!-- H∞: per-axis moment saturation knobs (J-HINF-MOMENT-MAX 2026-07-10).
           The realization matrices A_K/B_K/C_K/D_K are design-time facts
           (LQG/LTR synthesis), correctly NOT operator-editable; but the
           runtime moment_max clamp is a legit per-airframe tunable and
           was frozen at C++ defaults {0.5, 5, 5} pre-fix. -->
      <div
        v-else-if="selectedBackend === 'h-infinity'"
        class="space-y-2"
        data-advanced="h-infinity"
      >
        <p class="control-note text-3xs text-text-muted">{{ t('gncControlCard.hinfinityAdvancedHelp') }}</p>
        <div class="space-y-1">
          <div class="font-mono text-3xs text-text-muted">moment_max (M_roll, M_pitch, M_yaw) — N·m</div>
          <div class="grid grid-cols-3 gap-1">
            <input
              type="number" step="0.1" min="0" :value="hinfMomentMaxRoll"
              data-field="hinf-moment-max-roll" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateHinfMomentMaxAxis(0, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.5" min="0" :value="hinfMomentMaxPitch"
              data-field="hinf-moment-max-pitch" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateHinfMomentMaxAxis(1, Number((ev.target as HTMLInputElement).value))"
            />
            <input
              type="number" step="0.5" min="0" :value="hinfMomentMaxYaw"
              data-field="hinf-moment-max-yaw" :readonly="scalarInputsReadOnly" :title="readOnlyControlTitle"
              class="rounded border border-line bg-graphite-panel px-1 py-0.5 text-right font-mono text-3xs text-text-primary"
              @input="(ev) => updateHinfMomentMaxAxis(2, Number((ev.target as HTMLInputElement).value))"
            />
          </div>
        </div>
        <p class="control-note text-3xs leading-relaxed text-text-tertiary">
          {{ t('gncControlCard.hinfinityAdvancedNote') }}
        </p>
      </div>

      <!-- H∞: no scalar wire knobs (uses gain table — design-time only) -->
      <p
        v-else-if="false"
        class="text-3xs leading-relaxed text-text-tertiary"
        data-advanced="hinfinity-placeholder"
      >
        {{ t('gncControlCard.hinfinityAdvancedNote') }}
      </p>

      <!-- Other backends (passthrough etc.): honest placeholder -->
      <p
        v-else
        class="text-3xs leading-relaxed text-text-tertiary"
        data-advanced="placeholder"
      >
        {{ t('gncControlCard.advancedNotYet') }}
      </p>

      <!--
        J-GNC-LIVE-LAB.CONTROL-PANES — 5 specialised tuning panes.
        Each pane is the canonical authoring surface from Page34Control
        (Rule #23 reuse), gated by the matching backend (Rule #16 — no
        UI theatre for the wrong backend). Collapsed by default
        (Rule #94 progressive disclosure — the panes are heavy + the
        casual operator with the essentials above doesn't need them).
      -->

      <!-- LQR — Q/R matrices + Riccati solver step-response preview -->
      <div
        v-if="selectedBackend === 'lqr'"
        class="mt-3 border-t border-line/40 pt-3"
        data-section="lqr-pane"
        data-rule94-surface="control-lqr-tuning-pane"
      >
        <button
          type="button"
          class="flex items-center gap-1 text-3xs text-text-tertiary transition-colors hover:text-text-secondary"
          :aria-expanded="lqrPaneOpen"
          data-action="toggle-lqr-pane"
          @click="lqrPaneOpen = !lqrPaneOpen"
        >
          <span>{{ lqrPaneOpen ? '▾' : '▸' }}</span>
          <span>{{ t('gncControlCard.lqrPaneToggle') }}</span>
        </button>
        <div
          v-if="lqrPaneOpen"
          class="mt-2"
          data-state="lqr-pane-open"
        >
          <LqrTuningPane />
        </div>
      </div>

      <!-- Linear MPC — ADMM iteration knobs + horizon configurator -->
      <div
        v-if="selectedBackend === 'linear-mpc'"
        class="mt-3 border-t border-line/40 pt-3"
        data-section="mpc-pane"
        data-rule94-surface="control-mpc-tuning-pane"
      >
        <button
          type="button"
          class="flex items-center gap-1 text-3xs text-text-tertiary transition-colors hover:text-text-secondary"
          :aria-expanded="mpcPaneOpen"
          data-action="toggle-mpc-pane"
          @click="mpcPaneOpen = !mpcPaneOpen"
        >
          <span>{{ mpcPaneOpen ? '▾' : '▸' }}</span>
          <span>{{ t('gncControlCard.mpcPaneToggle') }}</span>
        </button>
        <div
          v-if="mpcPaneOpen"
          class="mt-2"
          data-state="mpc-pane-open"
        >
          <MpcTuningPane />
        </div>
      </div>

      <!-- Sliding-mode — sliding surface coefficients + chattering preview -->
      <div
        v-if="selectedBackend === 'sliding-mode-control'"
        class="mt-3 border-t border-line/40 pt-3"
        data-section="smc-pane"
        data-rule94-surface="control-smc-tuning-pane"
      >
        <button
          type="button"
          class="flex items-center gap-1 text-3xs text-text-tertiary transition-colors hover:text-text-secondary"
          :aria-expanded="smcPaneOpen"
          data-action="toggle-smc-pane"
          @click="smcPaneOpen = !smcPaneOpen"
        >
          <span>{{ smcPaneOpen ? '▾' : '▸' }}</span>
          <span>{{ t('gncControlCard.smcPaneToggle') }}</span>
        </button>
        <div
          v-if="smcPaneOpen"
          class="mt-2"
          data-state="smc-pane-open"
        >
          <SmcTuningPane />
        </div>
      </div>

      <!-- INDI — rate-loop diagnostic + virtual control allocation -->
      <div
        v-if="selectedBackend === 'dynamic-inversion'"
        class="mt-3 border-t border-line/40 pt-3"
        data-section="indi-pane"
        data-rule94-surface="control-indi-inspector-pane"
      >
        <button
          type="button"
          class="flex items-center gap-1 text-3xs text-text-tertiary transition-colors hover:text-text-secondary"
          :aria-expanded="indiPaneOpen"
          data-action="toggle-indi-pane"
          @click="indiPaneOpen = !indiPaneOpen"
        >
          <span>{{ indiPaneOpen ? '▾' : '▸' }}</span>
          <span>{{ t('gncControlCard.indiPaneToggle') }}</span>
        </button>
        <div
          v-if="indiPaneOpen"
          class="mt-2"
          data-state="indi-pane-open"
        >
          <IndiInspectorPane />
        </div>
      </div>

      <!-- AttitudeDesignSummary — read-only panel of the gains the
           run will actually use (LQR/LMPC/H∞/SMC), with airframe
           provenance (Rule #36 honest). Surfaces for every member of
           ATTITUDE_FAMILY. -->
      <div
        v-if="showDesignSummary"
        class="mt-3 border-t border-line/40 pt-3"
        data-section="design-summary-pane"
        data-rule94-surface="control-attitude-design-summary"
      >
        <button
          type="button"
          class="flex items-center gap-1 text-3xs text-text-tertiary transition-colors hover:text-text-secondary"
          :aria-expanded="designSummaryOpen"
          data-action="toggle-design-summary"
          @click="designSummaryOpen = !designSummaryOpen"
        >
          <span>{{ designSummaryOpen ? '▾' : '▸' }}</span>
          <span>{{ t('gncControlCard.designSummaryToggle') }}</span>
        </button>
        <div
          v-if="designSummaryOpen && attitudeControllerForSummary"
          class="mt-2"
          data-state="design-summary-open"
        >
          <AttitudeDesignSummary
            :preset="presetIdForDesignSummary"
            :controller="attitudeControllerForSummary"
          />
        </div>
      </div>
    </template>
  </GncStepCard>
</template>

<style scoped>
.control-overview {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.5rem;
  margin: 0;
}

.control-overview div {
  min-width: 0;
  padding: 0.48rem 0.6rem;
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 0.08);
  border-radius: 7px;
  background:
    linear-gradient(180deg, rgb(15 16 17 / 0.72), rgb(1 1 2 / 0.34)),
    rgb(8 9 10 / 0.52);
}

.control-overview dt {
  color: #8f98a6;
  font-size: 0.625rem;
  line-height: 0.8rem;
  text-transform: uppercase;
  letter-spacing: 0;
}

.control-overview dd {
  margin: 0.08rem 0 0;
  overflow: hidden;
  color: #f7f8f8;
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.75rem;
  line-height: 1rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.control-gain-mode,
[data-essentials],
[data-advanced],
.control-schedule-shell {
  position: relative;
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 0.08);
  border-radius: 8px;
  background:
    linear-gradient(180deg, rgb(15 16 17 / 0.7), rgb(1 1 2 / 0.25)),
    rgb(8 9 10 / 0.38);
}

.control-gain-mode::before,
[data-essentials]::before,
[data-advanced]::before,
.control-schedule-shell::before {
  position: absolute;
  inset: 0 auto 0 0;
  width: 2px;
  background: linear-gradient(180deg, rgb(79 184 214 / 0.55), transparent 72%);
  content: "";
}

[data-essentials],
[data-advanced] {
  padding: 0.85rem;
}

[data-essentials] > label,
[data-advanced] > label,
[data-advanced] > .grid,
[data-advanced] > [data-field],
[data-advanced] > .space-y-1,
[data-advanced] > .space-y-1\.5 {
  padding: 0.62rem 0.68rem;
  border: 1px solid rgb(255 255 255 / 0.075);
  border-radius: 7px;
  background: rgb(15 16 17 / 0.55);
}

[data-essentials] > label + label,
[data-advanced] > label + label {
  margin-top: 0.1rem;
}

[data-advanced] label,
[data-essentials] label {
  min-width: 0;
}

.control-axis-panel {
  padding: 0.72rem;
  border: 1px solid rgb(255 255 255 / 0.075);
  border-radius: 7px;
  background: rgb(15 16 17 / 0.55);
}

.control-input,
[data-advanced] input[type="number"],
[data-essentials] input[type="number"] {
  min-height: 2rem;
  border-color: rgb(255 255 255 / 0.1);
  border-radius: 6px;
  background: rgb(15 16 17 / 0.78);
  font-variant-numeric: tabular-nums;
}

.control-input:focus,
[data-advanced] input[type="number"]:focus,
[data-essentials] input[type="number"]:focus {
  border-color: rgb(79 184 214 / 0.72);
  box-shadow: 0 0 0 2px rgb(79 184 214 / 0.12);
}

.control-slider {
  min-height: 1.15rem;
  accent-color: #4fb8d6;
}

.control-note,
[data-essentials] > p:not([role="alert"]),
[data-advanced] > p {
  padding: 0.55rem 0.65rem;
  border: 1px solid rgb(255 255 255 / 0.075);
  border-radius: 7px;
  background: rgb(1 1 2 / 0.34);
}

.control-schedule-shell {
  padding: 0.72rem;
  border-top: 1px solid rgb(79 184 214 / 0.16);
}

[data-section$="-pane"],
[data-section="design-summary-pane"] {
  padding: 0.62rem 0.7rem;
  border: 1px solid rgb(255 255 255 / 0.075);
  border-radius: 7px;
  background: rgb(15 16 17 / 0.5);
}

@media (max-width: 620px) {
  .control-overview {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
