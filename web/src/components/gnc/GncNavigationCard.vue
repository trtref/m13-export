<script setup lang="ts">
/**
 * Stage 3 — GNC Navigation Card — `J-GNC-LIVE-LAB.2.B.2`.
 *
 * Second real card on the GNC Live Lab dock. Wraps `GncStepCard`
 * and exposes every nav backend from the runtime-backed algorithm registry
 * (Rule #84 SSOT), including the native EstimatorChain composer,
 * with the run-wire essentials the C++ filter actually consumes.
 *
 * Per-backend essentials (operator-tunable, NOT design-time):
 *   * truth    — no scalars (perfect-knowledge passthrough; note only).
 *   * noisy    — no scalars on THIS card; sensor noise multipliers live
 *                on Stage 3.1 (Sensors). The card is honest about that
 *                via the placeholder text (Rule #38).
 *   * ekf15 / ukf15 / ckf15 — 2 essentials from `NavigationParamsRequest`:
 *       ekf_q_diag[0] → accel noise spectral density (Zarchan Ch.4)
 *       ekf_r_diag[0] → GPS position variance
 *   * ekf22   — same 2 essentials; the full 7-entry Q / 4-entry R
 *               diagonal editor lives in this card's Advanced slot
 *               (J-GNC-LIVE-LAB.NAV-ADV).
 *
 * Per Rule #83 founding: we write through `NavigationSpec.ekfQDiag` /
 * `.ekfRDiag` (the run-wire fields), NOT `q` / `r` (the design-time
 * persist-side covariances `useSimStore.startMockRun` deliberately
 * drops — see the comment block + `gnc_param_wireup.spec.ts`
 * regression guard).
 *
 * Surfaced in the in-card Tuning tab (J-GNC-LIVE-LAB.NAV-ADV): the
 * full Q (4/7-entry) + R (3/4-entry) diagonal editors, per-backend
 * layout via `QR_LAYOUTS`, writing the run-wire `ekfQDiag` /
 * `ekfRDiag` arrays. This replaces the former single long Advanced
 * wall so the inspector remains scannable in a bounded panel.
 *
 * Per-phase sensor activation remains on Page 3.1 / Stage 3.1 Sensors.
 *
 * @req Rule #1 Rule #23 Rule #38 Rule #83 Rule #84 Rule #94
 */
import { computed, ref } from 'vue'

import GncStepCard from './GncStepCard.vue'
import { t } from '@/i18n/useI18n'
import type {
  NavigationBackend,
  NavigationChainChildBackend,
  NavigationChainStage,
  NavigationSpec,
  SensorPhase,
} from '@/types/gnc'
import { defaultNavigationSpec } from '@/types/gnc'
import { useGncStore } from '@/stores/useGncStore'
import { useGncLiveComparison } from '@/stores/useGncLiveComparison'
import type { GncTraceSample } from '@/lib/mock-telemetry'
import {
  covarianceEllipse,
  effectiveCadenceHz,
  sensorEventTime,
  type NavigationConfidence,
  type NavigationPlane,
} from '@/lib/navigationDiagnostics'
import { useGncFieldValidation } from '@/composables/useGncFieldValidation'
import {
  NAVIGATION_DIAGONAL_LAYOUTS,
  transitionNavigationBackend,
} from '@/composers/navigationTuning'
import { useAlgorithmRegistry } from '@/composables/useAlgorithmRegistry'

const gnc = useGncStore()
const live = useGncLiveComparison()
const {
  algorithms,
  loading: registryLoading,
  error: registryError,
  isSelectable,
} = useAlgorithmRegistry('navigation')
type NavCardTab = 'essentials' | 'tuning' | 'diagnostics'

/**
 * The 4 Kalman-family backends that consume `ekf_q_diag` / `ekf_r_diag`
 * on the run-wire. truth + noisy use neither.
 */
const KALMAN_FAMILY: ReadonlySet<NavigationBackend> = new Set<NavigationBackend>([
  'ekf15' as NavigationBackend,
  'ekf22' as NavigationBackend,
  'ukf15' as NavigationBackend,
  'ckf15' as NavigationBackend,
])

const props = withDefaults(
  defineProps<{
    active?: boolean
    /** Catalog/reference mode: allow inspection, block data mutation. */
    readOnly?: boolean
  }>(),
  { active: false, readOnly: false },
)

const isReadOnly = computed<boolean>(() => props.readOnly)
const pickerOpen = ref<boolean>(false)
const activeTab = ref<NavCardTab>('essentials')

const selectedBackend = computed<NavigationBackend | null>(
  () => gnc.draft.navigation?.backend ?? null,
)

const selectedLabel = computed<string | null>(() => {
  const id = selectedBackend.value
  if (id === null) return null
  return algorithms.value.find((entry) => entry.id === id)?.display_name ?? String(id)
})

const chainChildren = computed(() =>
  algorithms.value.filter((entry) => entry.chain_child === true && isSelectable(entry)),
)

const isKalman = computed<boolean>(
  () => selectedBackend.value !== null && KALMAN_FAMILY.has(selectedBackend.value),
)

/**
 * Default `ekfQDiag` (4 entries, accel/gyro noise density + accel/gyro
 * bias random walk — Zarchan Ch.4) for ekf15/ukf15/ckf15. ekf22 also
 * starts here; the +3 mag/baro entries land when the operator opens
 * this card's Advanced full-diagonal editor (J-GNC-LIVE-LAB.NAV-ADV).
 * These mirror the
 * C++ `_Q_DENSITY_FIELDS_15` calibrated defaults that the runner
 * falls through to when the wire field is omitted — seeding them
 * here means the Kalman essentials sliders read non-zero values
 * the moment the operator picks the backend (Rule #94 starting-point).
 */
/**
 * Pick a nav backend. Seeds `defaultNavigationSpec()` (covariance
 * diagonals — design-time per Rule #83) PLUS the Kalman run-wire
 * defaults so the essentials sliders never land on null. Existing
 * fields are preserved (R7.34 sandbox — switching backends keeps
 * the operator's tuning around).
 */
function selectBackend(id: NavigationBackend): void {
  if (isReadOnly.value) return
  const entry = algorithms.value.find((candidate) => candidate.id === id)
  if (!entry || !isSelectable(entry)) return
  const existing = gnc.draft.navigation
  const seed = defaultNavigationSpec()
  const seeded: NavigationSpec = {
    ...seed,
    ...(existing ?? {}),
  }
  const next = transitionNavigationBackend(seeded, id)
  gnc.update({ navigation: next })
  pickerOpen.value = false
  activeTab.value = 'essentials'
}

function chainStages(): NavigationChainStage[] {
  return gnc.draft.navigation?.chain?.stages ?? []
}

function updateChainStages(stages: NavigationChainStage[]): void {
  if (isReadOnly.value) return
  const navigation = gnc.draft.navigation
  if (!navigation || navigation.backend !== 'chain' || !navigation.chain) return
  gnc.update({
    navigation: {
      ...navigation,
      chain: { ...navigation.chain, stages },
    },
  })
}

function updateChainStage(
  index: number,
  patch: Partial<NavigationChainStage>,
): void {
  updateChainStages(chainStages().map((stage, stageIndex) =>
    stageIndex === index ? { ...stage, ...patch } : { ...stage },
  ))
}

function availableChainChildren(index: number) {
  const used = new Set(
    chainStages()
      .filter((_, stageIndex) => stageIndex !== index)
      .map((stage) => stage.backend),
  )
  return chainChildren.value.filter(
    (entry) => !used.has(entry.id as NavigationChainChildBackend),
  )
}

function addChainStage(): void {
  const used = new Set(chainStages().map((stage) => stage.backend))
  const entry = chainChildren.value.find(
    (candidate) => !used.has(candidate.id as NavigationChainChildBackend),
  )
  if (!entry || chainStages().length >= 8) return
  updateChainStages([
    ...chainStages().map((stage) => ({ ...stage })),
    {
      backend: entry.id as NavigationChainChildBackend,
      phase: null,
      enabled: true,
    },
  ])
}

function removeChainStage(index: number): void {
  if (chainStages().length <= 1) return
  const stages = chainStages().filter((_, stageIndex) => stageIndex !== index)
  if (!stages.some((stage) => stage.enabled)) stages[0]!.enabled = true
  updateChainStages(stages)
}

function setChainPhase(index: number, value: string): void {
  updateChainStage(index, { phase: value === '' ? null : value as SensorPhase })
}

function onChange(): void {
  if (isReadOnly.value) return
  pickerOpen.value = true
}

// ── Kalman essentials (run-wire ekfQDiag[0] + ekfRDiag[0]) ────────────

/**
 * The accel-noise spectral density (Zarchan Ch.4 process-noise
 * representation). Layout per backend matches `_Q_DENSITY_FIELDS_15`
 * in `gnc_factories.py`: index 0 is always `accel_noise_density`
 * for every Kalman backend (ekf15/22/ukf/ckf).
 */
const ekfQ0 = computed<number>(() => {
  const v = gnc.draft.navigation?.ekfQDiag
  return Array.isArray(v) && v.length > 0 ? v[0] : 0.05
})

const ekfR0 = computed<number>(() => {
  const v = gnc.draft.navigation?.ekfRDiag
  return Array.isArray(v) && v.length > 0 ? v[0] : 4.0
})

// H8 (Rule #13 + #94): per-field validation for Q/R inputs.
const ekfQ0Valid = useGncFieldValidation(ekfQ0, { min: 0 })
const ekfR0Valid = useGncFieldValidation(ekfR0, { min: 0 })

const tuningSourceLabel = computed<string>(() =>
  isReadOnly.value
    ? t('gncNavigationCard.tuningSourceCatalog')
    : t('gncNavigationCard.tuningSourceDraft'),
)

function updateEkfQ0(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.navigation
  if (!existing) return
  // Preserve the rest of the diagonal — operator only edits index 0
  // here. The full editor lives on Page 3.2 (Advanced link).
  const diag = Array.isArray(existing.ekfQDiag) && existing.ekfQDiag.length > 0
    ? [...existing.ekfQDiag]
    : [0.05, 0.005, 1e-4, 1e-6]  // 4-entry default for ekf15/ukf/ckf
  diag[0] = value
  gnc.update({ navigation: { ...existing, ekfQDiag: diag } })
}

function updateEkfR0(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.navigation
  if (!existing) return
  const diag = Array.isArray(existing.ekfRDiag) && existing.ekfRDiag.length > 0
    ? [...existing.ekfRDiag]
    : [4.0, 0.04, 1.0]  // 3-entry default for ekf15/ukf/ckf
  diag[0] = value
  gnc.update({ navigation: { ...existing, ekfRDiag: diag } })
}

// ── Advanced — full Q + R diagonals (J-GNC-LIVE-LAB.NAV-ADV) ─────────
// (ekf15/ukf15/ckf15 → 4 Q + 3 R. ekf22 → 7 Q + 4 R. Each null/missing
// entry falls through to the C++ canonical default in
// `_Q_DENSITY_FIELDS_15`/`_R_DEFAULTS_15` server-side.)

const qLayout = computed(() => {
  const id = selectedBackend.value ?? ''
  return NAVIGATION_DIAGONAL_LAYOUTS[id as NavigationBackend]?.q ?? NAVIGATION_DIAGONAL_LAYOUTS.ekf15!.q
})

const rLayout = computed(() => {
  const id = selectedBackend.value ?? ''
  return NAVIGATION_DIAGONAL_LAYOUTS[id as NavigationBackend]?.r ?? NAVIGATION_DIAGONAL_LAYOUTS.ekf15!.r
})

function ekfQAt(i: number): number {
  const arr = gnc.draft.navigation?.ekfQDiag
  if (Array.isArray(arr) && Number.isFinite(arr[i])) return arr[i]!
  return qLayout.value.defaults[i] ?? 0
}

function ekfRAt(i: number): number {
  const arr = gnc.draft.navigation?.ekfRDiag
  if (Array.isArray(arr) && Number.isFinite(arr[i])) return arr[i]!
  return rLayout.value.defaults[i] ?? 0
}

function updateEkfQAt(i: number, value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.navigation
  if (!existing) return
  const n = qLayout.value.defaults.length
  const next: number[] = Array.from(
    { length: n },
    (_, k) => (k === i ? value : (existing.ekfQDiag?.[k] ?? qLayout.value.defaults[k] ?? 0)),
  )
  gnc.update({ navigation: { ...existing, ekfQDiag: next } })
}

function updateEkfRAt(i: number, value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.navigation
  if (!existing) return
  const n = rLayout.value.defaults.length
  const next: number[] = Array.from(
    { length: n },
    (_, k) => (k === i ? value : (existing.ekfRDiag?.[k] ?? rLayout.value.defaults[k] ?? 0)),
  )
  gnc.update({ navigation: { ...existing, ekfRDiag: next } })
}

// F-EKFDROP: the Q/R grids are badged "run-wire", but `useSimStore`'s
// `buildEkfDiagWire` drops the WHOLE authored array to C++ defaults if any
// entry is <=0 / non-finite (the schema requires strictly-positive). That
// drop was silent — the operator kept the "reaches the wire" badge while
// their densities were discarded. This predicate MIRRORS the store's drop
// condition (Rule #23 — same test) so the card can surface it explicitly.
function ekfDiagWouldDrop(
  arr: readonly (number | null | undefined)[] | null | undefined,
): boolean {
  if (!Array.isArray(arr) || arr.length === 0) return false
  return arr.some((v) => v == null || !Number.isFinite(v) || (v as number) <= 0)
}
const ekfQWouldDrop = computed<boolean>(() =>
  ekfDiagWouldDrop(gnc.draft.navigation?.ekfQDiag),
)
const ekfRWouldDrop = computed<boolean>(() =>
  ekfDiagWouldDrop(gnc.draft.navigation?.ekfRDiag),
)
const ekfDiagDropWarning = computed<boolean>(
  () => ekfQWouldDrop.value || ekfRWouldDrop.value,
)

// ── J-UKF15-SIGMA (2026-07-10) ─— UKF sigma-point tuning ─────────────
// The DEFINING UKF tuning params (Wan-van der Merwe scaled UKF). Before
// J-UKF15-SIGMA the tuning tab was a byte-copy of ekf15, so an operator
// picking `ukf15` could not touch what makes the UKF a UKF (audit's real
// gap). Only shown when backend is `ukf15`; wire-forwarded only in that
// case as well (structurally meaningless for ekf15/ckf15/ekf22).
// allow-hardcoded-physics: UI starting points mirror the C++
// `UKF15NavConfig` defaults (α=0.1, β=2, κ=0).
const UKF_SIGMA_DEFAULTS = {
  alpha: 0.1,
  beta: 2.0,
  kappa: 0.0,
}

const isUkf15Backend = computed<boolean>(
  () => selectedBackend.value === 'ukf15',
)
const ukfAlpha = computed<number>(
  () => gnc.draft.navigation?.ukfAlpha ?? UKF_SIGMA_DEFAULTS.alpha,
)
const ukfBeta = computed<number>(
  () => gnc.draft.navigation?.ukfBeta ?? UKF_SIGMA_DEFAULTS.beta,
)
const ukfKappa = computed<number>(
  () => gnc.draft.navigation?.ukfKappa ?? UKF_SIGMA_DEFAULTS.kappa,
)

function updateUkfAlpha(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.navigation
  if (!existing) return
  gnc.update({ navigation: { ...existing, ukfAlpha: value } })
}
function updateUkfBeta(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.navigation
  if (!existing) return
  gnc.update({ navigation: { ...existing, ukfBeta: value } })
}
function updateUkfKappa(value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.navigation
  if (!existing) return
  gnc.update({ navigation: { ...existing, ukfKappa: value } })
}

// ── J-EKF15-AIDING (2026-07-10) ── EKF15 aiding + FDIR reacquire knobs ─────
// 11 fields that ``_apply_ekf15_stability_flooring`` was setting server-side
// with hardcoded literals (gnc_factories.py:411-449), rendering them
// operator-invisible (Rule #36 provenance gap) and un-tunable (Rule #99 gap).
// Only shown when backend is ``ekf15`` and only forwarded to the run wire in
// that case (structurally meaningless for ukf15/ckf15/ekf22). The C++ gate
// (sensor mode ∈ {library, custom}) is preserved server-side, so overrides
// in ideal mode remain a no-op (Rule #20 legacy path unchanged).
// allow-hardcoded-physics: UI starting points mirror the tuned Qabthah1
// defaults documented alongside the C++ EKF15 (Titterton & Weston / Groves).
const EKF15_AIDING_DEFAULTS = {
  covFloorAtt: 0.0175,
  covFloorGyroBias: 0.02,
  covFloorAccelBias: 0.1,
  nhcAoaTol: 0.105,
  nhcMinSpeed: 30.0,
  gravAccelTol: 2.0,
  gravSigma: 0.5,
  reacqAttSigma: 0.5,
  reacqGyroSigma: 0.05,
  reacqThreshold: 30.0,
  reacqDecay: 0.9,
}

const isEkf15Backend = computed<boolean>(
  () => selectedBackend.value === 'ekf15',
)

const ekf15CovFloorAtt = computed<number>(
  () => gnc.draft.navigation?.ekf15CovFloorAttRad ?? EKF15_AIDING_DEFAULTS.covFloorAtt,
)
const ekf15CovFloorGyroBias = computed<number>(
  () => gnc.draft.navigation?.ekf15CovFloorGyroBiasRadS ?? EKF15_AIDING_DEFAULTS.covFloorGyroBias,
)
const ekf15CovFloorAccelBias = computed<number>(
  () => gnc.draft.navigation?.ekf15CovFloorAccelBiasMS2 ?? EKF15_AIDING_DEFAULTS.covFloorAccelBias,
)
const ekf15NhcAoaTol = computed<number>(
  () => gnc.draft.navigation?.ekf15VelocityAttitudeAoaTolRad ?? EKF15_AIDING_DEFAULTS.nhcAoaTol,
)
const ekf15NhcMinSpeed = computed<number>(
  () => gnc.draft.navigation?.ekf15VelocityAttitudeMinSpeedMS ?? EKF15_AIDING_DEFAULTS.nhcMinSpeed,
)
const ekf15GravAccelTol = computed<number>(
  () => gnc.draft.navigation?.ekf15GravityLevelingAccelTolMS2 ?? EKF15_AIDING_DEFAULTS.gravAccelTol,
)
const ekf15GravSigma = computed<number>(
  () => gnc.draft.navigation?.ekf15GravityLevelingSigmaMS2 ?? EKF15_AIDING_DEFAULTS.gravSigma,
)
const ekf15ReacqAttSigma = computed<number>(
  () => gnc.draft.navigation?.ekf15ReacquireAttSigmaRad ?? EKF15_AIDING_DEFAULTS.reacqAttSigma,
)
const ekf15ReacqGyroSigma = computed<number>(
  () => gnc.draft.navigation?.ekf15ReacquireGyroBiasSigmaRadS ?? EKF15_AIDING_DEFAULTS.reacqGyroSigma,
)
const ekf15ReacqThreshold = computed<number>(
  () => gnc.draft.navigation?.ekf15ReacquireRejectionAccumThreshold ?? EKF15_AIDING_DEFAULTS.reacqThreshold,
)
const ekf15ReacqDecay = computed<number>(
  () => gnc.draft.navigation?.ekf15ReacquireRejectionDecay ?? EKF15_AIDING_DEFAULTS.reacqDecay,
)

type Ekf15AidingField =
  | 'ekf15CovFloorAttRad'
  | 'ekf15CovFloorGyroBiasRadS'
  | 'ekf15CovFloorAccelBiasMS2'
  | 'ekf15VelocityAttitudeAoaTolRad'
  | 'ekf15VelocityAttitudeMinSpeedMS'
  | 'ekf15GravityLevelingAccelTolMS2'
  | 'ekf15GravityLevelingSigmaMS2'
  | 'ekf15ReacquireAttSigmaRad'
  | 'ekf15ReacquireGyroBiasSigmaRadS'
  | 'ekf15ReacquireRejectionAccumThreshold'
  | 'ekf15ReacquireRejectionDecay'

function updateEkf15AidingField(field: Ekf15AidingField, value: number): void {
  if (isReadOnly.value) return
  const existing = gnc.draft.navigation
  if (!existing) return
  gnc.update({ navigation: { ...existing, [field]: value } })
}

// ── Current-run diagnostics (backend telemetry only; never inferred) ─────
const diagnosticsPlane = ref<NavigationPlane>('NE')
const diagnosticsConfidence = ref<NavigationConfidence>('1sigma')
const diagnosticsTrace = computed<readonly GncTraceSample[]>(
  () => live.currentTrajectory?.gncTrace ?? [],
)
const diagnosticsSample = computed<GncTraceSample | null>(() => {
  const trace = diagnosticsTrace.value
  return trace.length > 0 ? trace[trace.length - 1]! : null
})
const diagnosticsEllipse = computed(() => {
  const nav = diagnosticsSample.value?.nav
  if (!nav?.has_position_covariance) return null
  return covarianceEllipse(
    nav.position_covariance_ned_m2,
    diagnosticsPlane.value,
    diagnosticsConfidence.value,
  )
})
const ellipseVisualStyle = computed<Record<string, string>>(() => {
  const ellipse = diagnosticsEllipse.value
  if (!ellipse || ellipse.majorM <= 0) return {} as Record<string, string>
  const minorRatio = Math.max(0.04, ellipse.minorM / ellipse.majorM)
  return {
    width: '68%',
    height: `${68 * minorRatio}%`,
    transform: `translate(-50%, -50%) rotate(${ellipse.angleDeg}deg)`,
  }
})

const NAV_HEALTH_LABELS = ['INITIALIZING', 'NOMINAL', 'DEGRADED', 'FAILED'] as const
const SENSOR_STATUS_LABELS = ['WAIT', 'FUSED', 'REJECTED', 'PROPAGATED', 'INVALID', 'NOT SUPPORTED'] as const

const diagnosticsHealth = computed(() => {
  const code = diagnosticsSample.value?.nav.health ?? 0
  return NAV_HEALTH_LABELS[code] ?? 'UNKNOWN'
})

function formatAge(eventTime: number | null): string {
  const now = diagnosticsSample.value?.t
  if (eventTime === null || !Number.isFinite(now)) return '—'
  return `${Math.max(0, Number(now) - eventTime).toFixed(2)} s`
}

function formatCadence(value: number | null): string {
  return value === null ? '—' : `${value.toFixed(value >= 10 ? 0 : 1)} Hz`
}

const diagnosticsSensors = computed(() => {
  const trace = diagnosticsTrace.value
  const nav = diagnosticsSample.value?.nav
  const rows = [
    {
      id: 'gps', label: 'GPS', sensor: nav?.gps,
      cadence: effectiveCadenceHz(trace, sample => sample.nav.gps?.attempts),
      counters: nav?.gps ? `${nav.gps.accepted} / ${nav.gps.rejected}` : '—',
      counterLabel: 'F/R',
    },
    {
      id: 'imu', label: 'IMU', sensor: nav?.imu,
      cadence: effectiveCadenceHz(trace, sample => sample.nav.imu?.propagated),
      counters: nav?.imu ? `${nav.imu.propagated} / ${nav.imu.invalid}` : '—',
      counterLabel: 'P/I',
    },
    {
      id: 'baro', label: 'BARO', sensor: nav?.baro,
      cadence: effectiveCadenceHz(trace, sample => sample.nav.baro?.attempts),
      counters: nav?.baro ? `${nav.baro.accepted} / ${nav.baro.rejected}` : '—',
      counterLabel: 'F/R',
    },
    {
      id: 'mag', label: 'MAG', sensor: nav?.mag,
      cadence: effectiveCadenceHz(trace, sample => sample.nav.mag?.attempts),
      counters: nav?.mag ? `${nav.mag.accepted} / ${nav.mag.rejected}` : '—',
      counterLabel: 'F/R',
    },
  ]
  return rows.map(row => {
    const supported = row.sensor?.supported === true
    const eventTime = sensorEventTime(row.sensor)
    const now = diagnosticsSample.value?.t
    const ageSeconds = eventTime !== null && Number.isFinite(now)
      ? Math.max(0, Number(now) - eventTime)
      : null
    const rawStatus = SENSOR_STATUS_LABELS[row.sensor?.last_status ?? 0] ?? 'UNKNOWN'
    const staleThresholdS = row.cadence !== null && row.cadence > 0
      ? Math.max(0.5, 3 / row.cadence)
      : 1.5
    const stale = supported && ageSeconds !== null &&
      (rawStatus === 'FUSED' || rawStatus === 'PROPAGATED') &&
      ageSeconds > staleThresholdS
    const status = stale ? 'STALE' : rawStatus
    const tone = !supported
      ? 'unavailable'
      : status === 'REJECTED' || status === 'INVALID'
        ? 'danger'
        : status === 'FUSED'
          ? 'success'
          : status === 'PROPAGATED'
            ? 'propagated'
            : 'warning'
    return {
      ...row,
      supported,
      status,
      tone,
      age: formatAge(eventTime),
    }
  })
})

const diagnosticsEvents = computed(() => {
  const trace = diagnosticsTrace.value
  if (trace.length < 2) return []
  const endTime = trace[trace.length - 1]!.t
  const startTime = Math.max(trace[0]!.t, endTime - 8)
  const events: Array<{
    key: string
    left: number
    kind: 'accepted' | 'rejected' | 'imu'
    count: number
    sensor: string
    title: string
  }> = []
  for (let index = 1; index < trace.length; index += 1) {
    const previous = trace[index - 1]!
    const current = trace[index]!
    if (current.t < startTime) continue
    const left = ((current.t - startTime) / Math.max(1e-9, endTime - startTime)) * 100
    let acceptedTotal = 0
    let rejectedTotal = 0
    const acceptedSensors: string[] = []
    const rejectedSensors: string[] = []
    for (const id of ['gps', 'baro', 'mag'] as const) {
      const before = previous.nav[id]
      const after = current.nav[id]
      const accepted = (after?.accepted ?? 0) - (before?.accepted ?? 0)
      const rejected = (after?.rejected ?? 0) - (before?.rejected ?? 0)
      if (accepted > 0) {
        acceptedTotal += accepted
        acceptedSensors.push(id.toUpperCase())
      }
      if (rejected > 0) {
        rejectedTotal += rejected
        rejectedSensors.push(id.toUpperCase())
      }
    }
    if (acceptedTotal > 0) events.push({
      key: `${index}-measurement-a`, left, kind: 'accepted', count: acceptedTotal,
      sensor: acceptedSensors.join('+'),
      title: `${acceptedSensors.join(', ')} fused ×${acceptedTotal}`,
    })
    if (rejectedTotal > 0) events.push({
      key: `${index}-measurement-r`, left, kind: 'rejected', count: rejectedTotal,
      sensor: rejectedSensors.join('+'),
      title: `${rejectedSensors.join(', ')} rejected ×${rejectedTotal}`,
    })
    const propagated = (current.nav.imu?.propagated ?? 0) - (previous.nav.imu?.propagated ?? 0)
    if (propagated > 0) events.push({ key: `${index}-imu`, left, kind: 'imu', count: propagated, sensor: 'IMU', title: `IMU propagated ×${propagated}` })
  }
  return events.slice(-160)
})

const TABS: readonly NavCardTab[] = ['essentials', 'tuning', 'diagnostics'] as const
</script>

<template>
  <GncStepCard
    :title="t('gncNavigationCard.title')"
    :selected-label="selectedLabel"
    :active="active"
    :picker-open="pickerOpen"
    :change-disabled="isReadOnly"
    :change-disabled-title="t('gncNavigationCard.readOnlySelection')"
    data-rule94-surface="gnc-navigation-card"
    @change="onChange"
  >
    <!-- ── Picker — runtime registry (Rule #84 SSOT) ─────────────── -->
    <template #picker>
      <div class="space-y-2">
        <p class="text-3xs text-text-tertiary">
          {{ t('gncNavigationCard.pickerHelp') }}
        </p>
        <p
          v-if="registryLoading"
          class="text-3xs text-text-tertiary"
          data-testid="navigation-registry-loading"
        >
          {{ t('gncNavigationCard.registryLoading') }}
        </p>
        <p
          v-else-if="registryError"
          class="rounded border border-danger/40 bg-danger/10 px-2 py-1 text-3xs text-danger"
          data-testid="navigation-registry-error"
        >
          {{ t('gncNavigationCard.registryError') }}: {{ registryError }}
        </p>
        <div class="flex flex-wrap gap-2">
          <button
            v-for="chip in algorithms"
            :key="chip.id"
            type="button"
            class="rounded-md border border-line bg-graphite-panel px-3 py-1.5 text-xs text-text-secondary transition-colors disabled:cursor-not-allowed disabled:opacity-100"
            :class="[
              isReadOnly
                ? 'disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04] disabled:text-text-secondary'
                : 'hover:border-accent hover:text-accent',
              { 'border-accent text-accent': selectedBackend === chip.id },
            ]"
            :data-chip="chip.id"
            :data-runtime-runnable="chip.runnable === false ? 'false' : 'true'"
            :data-flight-runnable="chip.flight_runnable === true ? 'true' : 'false'"
            :disabled="isReadOnly || !isSelectable(chip)"
            :title="isReadOnly ? t('gncNavigationCard.readOnlySelection') : (chip.reason ?? undefined)"
            @click="selectBackend(chip.id as NavigationBackend)"
          >
            <span>{{ chip.display_name }}</span>
            <span
              v-if="chip.runnable !== false && chip.flight_runnable === false"
              class="ms-1 rounded border border-warning-foreground/35 px-1 text-[9px] text-warning-foreground"
              data-badge="simulation-only"
            >{{ t('gncNavigationCard.simulationOnly') }}</span>
            <span
              v-else-if="chip.runnable === false"
              class="ms-1 rounded border border-line px-1 text-[9px] text-text-tertiary"
              data-badge="not-runtime"
            >{{ t('gncNavigationCard.notRuntime') }}</span>
          </button>
        </div>
      </div>
    </template>

    <!-- ── Essentials per backend ────────────────────────────────── -->
    <template #essentials>
      <!-- Truth — no scalars, honest note -->
      <div
        v-if="selectedBackend === 'truth'"
        class="rounded-md border border-line/70 bg-graphite-deeper/55 px-3 py-2 text-3xs leading-relaxed text-text-tertiary"
        data-essentials="truth"
      >
        {{ t('gncNavigationCard.truthNote') }}
      </div>

      <!-- Noisy — no scalars here, point at Stage 3.1 (honest) -->
      <div
        v-else-if="selectedBackend === 'noisy'"
        class="rounded-md border border-line/70 bg-graphite-deeper/55 px-3 py-2 text-3xs leading-relaxed text-text-tertiary"
        data-essentials="noisy"
      >
        {{ t('gncNavigationCard.noisyNote') }}
      </div>

      <!-- EstimatorChain — ordered/phase-tagged native runtime topology -->
      <div
        v-else-if="selectedBackend === 'chain'"
        class="space-y-2"
        data-essentials="chain"
      >
        <div class="rounded-md border border-warning-foreground/35 bg-warning-foreground/[0.06] px-3 py-2 text-3xs leading-relaxed text-text-secondary">
          {{ t('gncNavigationCard.chainSimulationNote') }}
        </div>
        <div
          v-for="(stage, index) in chainStages()"
          :key="`${stage.backend}-${index}`"
          class="grid grid-cols-[minmax(0,1fr)_7rem_auto_auto] items-center gap-2 rounded-md border border-line/70 bg-graphite-deeper/55 p-2"
          :data-chain-stage="index"
        >
          <select
            :value="stage.backend"
            :disabled="isReadOnly"
            class="min-w-0 rounded border border-line bg-graphite-panel px-2 py-1 text-xs text-text-primary"
            :aria-label="t('gncNavigationCard.chainBackend')"
            @change="updateChainStage(index, { backend: ($event.target as HTMLSelectElement).value as NavigationChainChildBackend })"
          >
            <option
              v-for="entry in availableChainChildren(index)"
              :key="entry.id"
              :value="entry.id"
            >{{ entry.display_name }}</option>
          </select>
          <select
            :value="stage.phase ?? ''"
            :disabled="isReadOnly"
            class="rounded border border-line bg-graphite-panel px-2 py-1 text-xs text-text-primary"
            :aria-label="t('gncNavigationCard.chainPhase')"
            @change="setChainPhase(index, ($event.target as HTMLSelectElement).value)"
          >
            <option value="">{{ t('gncNavigationCard.chainAnyPhase') }}</option>
            <option value="boost">boost</option>
            <option value="coast">coast</option>
            <option value="terminal">terminal</option>
          </select>
          <label class="flex items-center gap-1 text-3xs text-text-secondary">
            <input
              type="checkbox"
              :checked="stage.enabled"
              :disabled="isReadOnly || (stage.enabled && chainStages().filter((item) => item.enabled).length === 1)"
              @change="updateChainStage(index, { enabled: ($event.target as HTMLInputElement).checked })"
            >
            {{ t('gncNavigationCard.chainEnabled') }}
          </label>
          <button
            type="button"
            class="rounded border border-line px-2 py-1 text-3xs text-text-tertiary disabled:opacity-40"
            :disabled="isReadOnly || chainStages().length <= 1"
            :aria-label="t('gncNavigationCard.chainRemove')"
            @click="removeChainStage(index)"
          >×</button>
        </div>
        <button
          type="button"
          class="rounded border border-accent/50 px-2 py-1 text-3xs text-accent disabled:opacity-40"
          data-action="add-chain-stage"
          :disabled="isReadOnly || chainStages().length >= 8 || availableChainChildren(-1).length === 0"
          @click="addChainStage"
        >
          {{ t('gncNavigationCard.chainAdd') }}
        </button>
      </div>

      <!-- EKF/UKF/CKF — 2 run-wire scalars -->
      <div
        v-else-if="isKalman"
        class="space-y-3"
        :data-essentials="selectedBackend ?? ''"
        data-layout-section="nav-professional-card"
      >
        <nav
          class="grid grid-cols-3 rounded-md border border-line/70 bg-graphite-deeper/70 p-0.5"
          aria-label="Navigation editor tabs"
          role="tablist"
          data-section="nav-tabs"
        >
          <button
            v-for="tab in TABS"
            :key="tab"
            type="button"
            role="tab"
            class="min-h-9 min-w-0 rounded px-2 py-1 text-[10px] text-text-tertiary transition-colors hover:text-text-secondary sm:min-h-0 sm:text-3xs"
            :class="activeTab === tab ? 'bg-accent/20 text-accent shadow-[0_0_0_1px_rgba(79,184,214,0.22)]' : ''"
            :aria-selected="activeTab === tab"
            :aria-pressed="activeTab === tab"
            :data-tab="tab"
            :data-selected="activeTab === tab ? 'true' : 'false'"
            @click="activeTab = tab"
          >
            {{ t(`gncNavigationCard.tab.${tab}`) }}
          </button>
        </nav>

        <div
          v-if="activeTab === 'essentials'"
          class="space-y-2"
          data-tab-panel="essentials"
        >
          <div class="grid grid-cols-2 gap-2">
            <label class="min-w-0 rounded-md border border-line/70 bg-graphite-deeper/55 px-2.5 py-2">
              <div class="flex items-center justify-between gap-1">
                <span class="block truncate text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekfQShort') }}
                </span>
                <span
                  class="inline-flex items-center rounded border border-accent/40 bg-accent/10 px-1 py-0.5 text-[9px] font-mono uppercase tracking-wide text-accent/80"
                  data-rule88-banner
                  data-audience="run-wire"
                  :aria-label="t('gncNavigationCard.qrRunWireBadgeAria')"
                >{{ t('gncNavigationCard.qrRunWireBadge') }}</span>
              </div>
              <input
                type="number"
                step="0.01"
                min="0"
                :value="ekfQ0"
                data-field="ekf-q"
                :aria-invalid="ekfQ0Valid.ariaInvalid"
                :aria-errormessage="ekfQ0Valid.errorMessage ? 'nav-ekf-q-error' : undefined"
                class="mt-2 w-full rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04] disabled:text-text-primary disabled:opacity-100 disabled:[-webkit-text-fill-color:var(--color-text-primary)]"
                :disabled="isReadOnly"
                :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                @input="(ev) => updateEkfQ0(Number((ev.target as HTMLInputElement).value))"
              >
              <span class="mt-1 block truncate text-3xs text-text-tertiary">
                {{ t('gncNavigationCard.ekfQUnit') }}
              </span>
              <p
                v-if="ekfQ0Valid.errorMessage"
                :id="'nav-ekf-q-error'"
                class="mt-1 text-3xs text-danger"
                role="alert"
                data-error="nav-ekf-q"
              >{{ ekfQ0Valid.errorMessage }}</p>
            </label>
            <label class="min-w-0 rounded-md border border-line/70 bg-graphite-deeper/55 px-2.5 py-2">
              <div class="flex items-center justify-between gap-1">
                <span class="block truncate text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekfRShort') }}
                </span>
                <span
                  class="inline-flex items-center rounded border border-accent/40 bg-accent/10 px-1 py-0.5 text-[9px] font-mono uppercase tracking-wide text-accent/80"
                  data-rule88-banner
                  data-audience="run-wire"
                  :aria-label="t('gncNavigationCard.qrRunWireBadgeAria')"
                >{{ t('gncNavigationCard.qrRunWireBadge') }}</span>
              </div>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="ekfR0"
                data-field="ekf-r"
                :aria-invalid="ekfR0Valid.ariaInvalid"
                :aria-errormessage="ekfR0Valid.errorMessage ? 'nav-ekf-r-error' : undefined"
                class="mt-2 w-full rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04] disabled:text-text-primary disabled:opacity-100 disabled:[-webkit-text-fill-color:var(--color-text-primary)]"
                :disabled="isReadOnly"
                :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                @input="(ev) => updateEkfR0(Number((ev.target as HTMLInputElement).value))"
              >
              <span class="mt-1 block truncate text-3xs text-text-tertiary">
                {{ t('gncNavigationCard.ekfRUnit') }}
              </span>
              <p
                v-if="ekfR0Valid.errorMessage"
                :id="'nav-ekf-r-error'"
                class="mt-1 text-3xs text-danger"
                role="alert"
                data-error="nav-ekf-r"
              >{{ ekfR0Valid.errorMessage }}</p>
            </label>
          </div>
          <p
            class="rounded-md border border-warning-foreground/30 bg-warning-foreground/5 px-2.5 py-2 text-3xs leading-relaxed text-warning-foreground"
            data-rule88-source="navigation-tuning"
            :data-source="isReadOnly ? 'recommended_gnc.navigation_tuning' : 'draft.navigation.ekfQDiag/ekfRDiag'"
          >
            {{ tuningSourceLabel }}
          </p>
        </div>

        <div
          v-else-if="activeTab === 'tuning'"
          class="space-y-3"
          :data-advanced="selectedBackend ?? ''"
          data-tab-panel="tuning"
        >
          <div class="space-y-1.5">
            <div class="flex items-center justify-between gap-2">
              <h4 class="text-3xs font-semibold uppercase tracking-wide text-text-tertiary">
                {{ t('gncNavigationCard.noiseModelTitle') }}
              </h4>
              <span class="font-mono text-3xs text-text-muted">
                Q{{ qLayout.defaults.length }} / R{{ rLayout.defaults.length }}
              </span>
            </div>
            <p class="text-3xs leading-relaxed text-text-muted">
              {{ t('gncNavigationCard.advancedHelp') }}
            </p>
            <p
              class="rounded-md border border-warning-foreground/30 bg-warning-foreground/5 px-2.5 py-2 text-3xs leading-relaxed text-warning-foreground"
              data-rule88-source="navigation-tuning"
              :data-source="isReadOnly ? 'recommended_gnc.navigation_tuning' : 'draft.navigation.ekfQDiag/ekfRDiag'"
            >
              {{ tuningSourceLabel }}
            </p>
          </div>

          <section
            class="space-y-1.5"
            data-section="nav-q-grid"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="font-mono text-3xs text-text-muted">
                {{ t('gncNavigationCard.qGroupTitle', { count: qLayout.defaults.length }) }}
              </div>
              <span
                class="inline-flex items-center rounded border border-accent/40 bg-accent/10 px-1 py-0.5 text-[9px] font-mono uppercase tracking-wide text-accent/80"
                data-rule88-banner
                data-audience="run-wire"
                :aria-label="t('gncNavigationCard.qrRunWireBadgeAria')"
              >{{ t('gncNavigationCard.qrRunWireBadge') }}</span>
            </div>
            <label
              v-for="(key, i) in qLayout.keys"
              :key="`q-${key}`"
              class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2 rounded-md border border-line/60 bg-graphite-deeper/45 px-2 py-1.5"
            >
              <span
                class="truncate font-mono text-3xs text-text-muted"
                :title="key"
              >{{ key }}</span>
              <input
                type="number"
                step="1e-6"
                min="0"
                :value="ekfQAt(i)"
                :data-field="`nav-q-${i}`"
                class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04] disabled:text-text-primary disabled:opacity-100 disabled:[-webkit-text-fill-color:var(--color-text-primary)]"
                :disabled="isReadOnly"
                :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                @input="(ev) => updateEkfQAt(i, Number((ev.target as HTMLInputElement).value))"
              >
            </label>
          </section>

          <section
            class="space-y-1.5"
            data-section="nav-r-grid"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="font-mono text-3xs text-text-muted">
                {{ t('gncNavigationCard.rGroupTitle', { count: rLayout.defaults.length }) }}
              </div>
              <span
                class="inline-flex items-center rounded border border-accent/40 bg-accent/10 px-1 py-0.5 text-[9px] font-mono uppercase tracking-wide text-accent/80"
                data-rule88-banner
                data-audience="run-wire"
                :aria-label="t('gncNavigationCard.qrRunWireBadgeAria')"
              >{{ t('gncNavigationCard.qrRunWireBadge') }}</span>
            </div>
            <label
              v-for="(key, i) in rLayout.keys"
              :key="`r-${key}`"
              class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2 rounded-md border border-line/60 bg-graphite-deeper/45 px-2 py-1.5"
            >
              <span
                class="truncate font-mono text-3xs text-text-muted"
                :title="key"
              >{{ key }}</span>
              <input
                type="number"
                step="0.01"
                min="0"
                :value="ekfRAt(i)"
                :data-field="`nav-r-${i}`"
                class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04] disabled:text-text-primary disabled:opacity-100 disabled:[-webkit-text-fill-color:var(--color-text-primary)]"
                :disabled="isReadOnly"
                :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                @input="(ev) => updateEkfRAt(i, Number((ev.target as HTMLInputElement).value))"
              >
            </label>
          </section>

          <!-- F-EKFDROP: make the silent drop-to-defaults visible so the
               "run-wire" badge above doesn't over-promise. Shown only when an
               authored Q/R density is <=0 / non-finite (the exact condition
               under which the store discards the whole array). -->
          <div
            v-if="ekfDiagDropWarning"
            data-testid="ekf-diag-drop-warning"
            role="status"
            class="rounded-md border border-warning-foreground/50 bg-warning-foreground/10 px-2 py-1.5 font-mono text-3xs text-warning-foreground"
          >
            {{ t('gncNavigationCard.ekfDiagDropWarning') }}
          </div>

          <!-- J-UKF15-SIGMA (2026-07-10) — sigma-point tuning, UKF-only.
               Applied ONLY when backend='ukf15' (structurally meaningless
               for ekf15/ckf15/ekf22 — those have no sigma-point spread). -->
          <section
            v-if="isUkf15Backend"
            class="space-y-1.5"
            data-section="ukf-sigma-grid"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="font-mono text-3xs text-text-muted">
                {{ t('gncNavigationCard.ukfSigmaTitle') }}
              </div>
              <span
                class="inline-flex items-center rounded border border-accent/40 bg-accent/10 px-1 py-0.5 text-[9px] font-mono uppercase tracking-wide text-accent/80"
              >UKF only</span>
            </div>
            <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2 rounded-md border border-line/60 bg-graphite-deeper/45 px-2 py-1.5">
              <span class="truncate font-mono text-3xs text-text-muted" title="alpha">
                α — {{ t('gncNavigationCard.ukfAlphaHint') }}
              </span>
              <input
                type="number"
                step="0.01"
                min="0.0001"
                max="1"
                :value="ukfAlpha"
                data-field="ukf-alpha"
                :disabled="isReadOnly"
                :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                @input="(ev) => updateUkfAlpha(Number((ev.target as HTMLInputElement).value))"
              >
            </label>
            <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2 rounded-md border border-line/60 bg-graphite-deeper/45 px-2 py-1.5">
              <span class="truncate font-mono text-3xs text-text-muted" title="beta">
                β — {{ t('gncNavigationCard.ukfBetaHint') }}
              </span>
              <input
                type="number"
                step="0.5"
                min="0"
                :value="ukfBeta"
                data-field="ukf-beta"
                :disabled="isReadOnly"
                :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                @input="(ev) => updateUkfBeta(Number((ev.target as HTMLInputElement).value))"
              >
            </label>
            <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2 rounded-md border border-line/60 bg-graphite-deeper/45 px-2 py-1.5">
              <span class="truncate font-mono text-3xs text-text-muted" title="kappa">
                κ — {{ t('gncNavigationCard.ukfKappaHint') }}
              </span>
              <input
                type="number"
                step="0.5"
                :value="ukfKappa"
                data-field="ukf-kappa"
                :disabled="isReadOnly"
                :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                @input="(ev) => updateUkfKappa(Number((ev.target as HTMLInputElement).value))"
              >
            </label>
            <p class="text-3xs leading-relaxed text-text-tertiary">
              {{ t('gncNavigationCard.ukfSigmaNote') }}
            </p>
          </section>

          <!-- J-EKF15-AIDING (2026-07-10) — EKF15 aiding + FDIR reacquire.
               Only shown when backend='ekf15'. Server-side gate on sensor
               mode ∈ {library, custom} preserved: ideal-mode runs remain a
               no-op even when the operator sets these knobs (Rule #20). -->
          <section
            v-if="isEkf15Backend"
            class="space-y-1.5"
            data-section="ekf15-aiding-grid"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="font-mono text-3xs text-text-muted">
                {{ t('gncNavigationCard.ekf15AidingTitle') }}
              </div>
              <span
                class="inline-flex items-center rounded border border-accent/40 bg-accent/10 px-1 py-0.5 text-[9px] font-mono uppercase tracking-wide text-accent/80"
              >EKF15 only</span>
            </div>

            <!-- Sub-group 1: Covariance floors (3 fields) -->
            <div class="rounded-md border border-line/60 bg-graphite-deeper/45 p-2 space-y-1.5">
              <div class="font-mono text-3xs text-text-muted">
                {{ t('gncNavigationCard.ekf15CovFloorTitle') }}
              </div>
              <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2">
                <span class="truncate font-mono text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekf15CovFloorAtt') }}
                </span>
                <input
                  type="number" step="0.001" min="0.001" max="0.5"
                  :value="ekf15CovFloorAtt"
                  data-field="ekf15-cov-floor-att"
                  :disabled="isReadOnly"
                  :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                  class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                  @input="(ev) => updateEkf15AidingField('ekf15CovFloorAttRad', Number((ev.target as HTMLInputElement).value))"
                >
              </label>
              <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2">
                <span class="truncate font-mono text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekf15CovFloorGyro') }}
                </span>
                <input
                  type="number" step="0.001" min="0.001" max="1"
                  :value="ekf15CovFloorGyroBias"
                  data-field="ekf15-cov-floor-gyro"
                  :disabled="isReadOnly"
                  :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                  class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                  @input="(ev) => updateEkf15AidingField('ekf15CovFloorGyroBiasRadS', Number((ev.target as HTMLInputElement).value))"
                >
              </label>
              <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2">
                <span class="truncate font-mono text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekf15CovFloorAccel') }}
                </span>
                <input
                  type="number" step="0.01" min="0.01" max="5"
                  :value="ekf15CovFloorAccelBias"
                  data-field="ekf15-cov-floor-accel"
                  :disabled="isReadOnly"
                  :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                  class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                  @input="(ev) => updateEkf15AidingField('ekf15CovFloorAccelBiasMS2', Number((ev.target as HTMLInputElement).value))"
                >
              </label>
            </div>

            <!-- Sub-group 2: NHC (velocity-vector attitude aid) -->
            <div class="rounded-md border border-line/60 bg-graphite-deeper/45 p-2 space-y-1.5">
              <div class="font-mono text-3xs text-text-muted">
                {{ t('gncNavigationCard.ekf15NhcTitle') }}
              </div>
              <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2">
                <span class="truncate font-mono text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekf15NhcAoaTol') }}
                </span>
                <input
                  type="number" step="0.005" min="0" max="0.26"
                  :value="ekf15NhcAoaTol"
                  data-field="ekf15-nhc-aoa-tol"
                  :disabled="isReadOnly"
                  :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                  class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                  @input="(ev) => updateEkf15AidingField('ekf15VelocityAttitudeAoaTolRad', Number((ev.target as HTMLInputElement).value))"
                >
              </label>
              <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2">
                <span class="truncate font-mono text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekf15NhcMinSpeed') }}
                </span>
                <input
                  type="number" step="1" min="5" max="100"
                  :value="ekf15NhcMinSpeed"
                  data-field="ekf15-nhc-min-speed"
                  :disabled="isReadOnly"
                  :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                  class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                  @input="(ev) => updateEkf15AidingField('ekf15VelocityAttitudeMinSpeedMS', Number((ev.target as HTMLInputElement).value))"
                >
              </label>
            </div>

            <!-- Sub-group 3: Gravity leveling -->
            <div class="rounded-md border border-line/60 bg-graphite-deeper/45 p-2 space-y-1.5">
              <div class="font-mono text-3xs text-text-muted">
                {{ t('gncNavigationCard.ekf15GravityTitle') }}
              </div>
              <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2">
                <span class="truncate font-mono text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekf15GravAccelTol') }}
                </span>
                <input
                  type="number" step="0.1" min="0" max="5"
                  :value="ekf15GravAccelTol"
                  data-field="ekf15-grav-accel-tol"
                  :disabled="isReadOnly"
                  :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                  class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                  @input="(ev) => updateEkf15AidingField('ekf15GravityLevelingAccelTolMS2', Number((ev.target as HTMLInputElement).value))"
                >
              </label>
              <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2">
                <span class="truncate font-mono text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekf15GravSigma') }}
                </span>
                <input
                  type="number" step="0.1" min="0.05" max="5"
                  :value="ekf15GravSigma"
                  data-field="ekf15-grav-sigma"
                  :disabled="isReadOnly"
                  :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                  class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                  @input="(ev) => updateEkf15AidingField('ekf15GravityLevelingSigmaMS2', Number((ev.target as HTMLInputElement).value))"
                >
              </label>
            </div>

            <!-- Sub-group 4: FDIR reacquire -->
            <div class="rounded-md border border-line/60 bg-graphite-deeper/45 p-2 space-y-1.5">
              <div class="font-mono text-3xs text-text-muted">
                {{ t('gncNavigationCard.ekf15ReacqTitle') }}
              </div>
              <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2">
                <span class="truncate font-mono text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekf15ReacqAttSigma') }}
                </span>
                <input
                  type="number" step="0.05" min="0" max="1.5"
                  :value="ekf15ReacqAttSigma"
                  data-field="ekf15-reacq-att-sigma"
                  :disabled="isReadOnly"
                  :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                  class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                  @input="(ev) => updateEkf15AidingField('ekf15ReacquireAttSigmaRad', Number((ev.target as HTMLInputElement).value))"
                >
              </label>
              <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2">
                <span class="truncate font-mono text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekf15ReacqGyroSigma') }}
                </span>
                <input
                  type="number" step="0.01" min="0" max="0.5"
                  :value="ekf15ReacqGyroSigma"
                  data-field="ekf15-reacq-gyro-sigma"
                  :disabled="isReadOnly"
                  :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                  class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                  @input="(ev) => updateEkf15AidingField('ekf15ReacquireGyroBiasSigmaRadS', Number((ev.target as HTMLInputElement).value))"
                >
              </label>
              <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2">
                <span class="truncate font-mono text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekf15ReacqThreshold') }}
                </span>
                <input
                  type="number" step="1" min="1" max="200"
                  :value="ekf15ReacqThreshold"
                  data-field="ekf15-reacq-threshold"
                  :disabled="isReadOnly"
                  :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                  class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                  @input="(ev) => updateEkf15AidingField('ekf15ReacquireRejectionAccumThreshold', Number((ev.target as HTMLInputElement).value))"
                >
              </label>
              <label class="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-2">
                <span class="truncate font-mono text-3xs text-text-muted">
                  {{ t('gncNavigationCard.ekf15ReacqDecay') }}
                </span>
                <input
                  type="number" step="0.01" min="0" max="0.999"
                  :value="ekf15ReacqDecay"
                  data-field="ekf15-reacq-decay"
                  :disabled="isReadOnly"
                  :title="isReadOnly ? t('gncNavigationCard.readOnlyControl') : undefined"
                  class="min-w-0 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-3xs text-text-primary disabled:cursor-not-allowed disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04]"
                  @input="(ev) => updateEkf15AidingField('ekf15ReacquireRejectionDecay', Number((ev.target as HTMLInputElement).value))"
                >
              </label>
            </div>

            <p class="text-3xs leading-relaxed text-text-tertiary">
              {{ t('gncNavigationCard.ekf15AidingNote') }}
            </p>
          </section>

          <p class="rounded-md border border-accent/25 bg-accent/5 px-2.5 py-2 text-3xs leading-relaxed text-text-tertiary">
            {{ t('gncNavigationCard.tuningNote') }}
          </p>
        </div>

        <div
          v-else
          class="space-y-2.5"
          data-tab-panel="diagnostics"
          data-testid="navigation-live-diagnostics"
        >
          <div class="flex items-center justify-between gap-2 border-b border-line/60 pb-2">
            <div class="min-w-0">
              <div class="truncate font-mono text-[10px] uppercase tracking-[0.14em] text-text-primary">
                {{ selectedBackend ?? 'NO BACKEND' }} · {{ diagnosticsHealth }}
              </div>
              <div class="mt-0.5 text-[9px] text-text-muted">current run telemetry</div>
            </div>
            <div class="shrink-0 font-mono text-[10px] text-accent">
              T+{{ diagnosticsSample?.t.toFixed(2) ?? '—' }} s
            </div>
          </div>

          <section class="overflow-hidden rounded-md border border-line/70 bg-graphite-deeper/65" aria-label="Position uncertainty">
            <div class="flex flex-col items-stretch gap-2 border-b border-line/50 px-2.5 py-2 sm:flex-row sm:items-center sm:justify-between">
              <span class="text-[10px] font-semibold uppercase tracking-[0.15em] text-text-tertiary sm:text-[9px]">Position uncertainty</span>
              <div class="grid grid-cols-[repeat(3,minmax(0,1fr))_auto_repeat(2,minmax(0,1fr))] gap-1" role="group" aria-label="Covariance projection and confidence">
                <button
                  v-for="plane in (['NE', 'ND', 'ED'] as const)"
                  :key="plane"
                  type="button"
                  class="min-h-9 rounded border px-2 font-mono text-[10px] transition-colors sm:min-h-0 sm:px-1.5 sm:py-0.5 sm:text-[9px]"
                  :class="diagnosticsPlane === plane ? 'border-accent/70 bg-accent/10 text-accent' : 'border-line/70 text-text-muted hover:text-text-secondary'"
                  :aria-pressed="diagnosticsPlane === plane"
                  :aria-label="`${plane.slice(0, 1)} ${plane.slice(1)} covariance plane`"
                  @click="diagnosticsPlane = plane"
                >{{ plane.slice(0, 1) }}/{{ plane.slice(1) }}</button>
                <span class="mx-0.5 h-4 w-px bg-line/70" />
                <button
                  v-for="confidence in (['1sigma', '95'] as const)"
                  :key="confidence"
                  type="button"
                  class="min-h-9 rounded border px-2 font-mono text-[10px] transition-colors sm:min-h-0 sm:px-1.5 sm:py-0.5 sm:text-[9px]"
                  :class="diagnosticsConfidence === confidence ? 'border-accent/70 bg-accent/10 text-accent' : 'border-line/70 text-text-muted hover:text-text-secondary'"
                  :aria-pressed="diagnosticsConfidence === confidence"
                  :aria-label="confidence === '1sigma' ? 'One sigma confidence' : '95 percent confidence'"
                  @click="diagnosticsConfidence = confidence"
                >{{ confidence === '1sigma' ? '1σ' : '95%' }}</button>
              </div>
            </div>

            <div class="grid min-h-[148px] grid-cols-[minmax(0,1fr)_5.7rem]">
              <div class="relative min-h-[148px] overflow-hidden border-r border-line/45 bg-[linear-gradient(rgba(66,190,220,0.055)_1px,transparent_1px),linear-gradient(90deg,rgba(66,190,220,0.055)_1px,transparent_1px)] bg-[size:24px_24px]">
                <div class="absolute left-1/2 top-0 h-full w-px bg-accent/20" />
                <div class="absolute left-0 top-1/2 h-px w-full bg-accent/20" />
                <template v-if="diagnosticsEllipse">
                  <div
                    class="absolute left-1/2 top-1/2 rounded-[50%] border border-accent bg-accent/[0.07] shadow-[0_0_18px_rgba(62,196,225,0.13)]"
                    :style="ellipseVisualStyle"
                    data-testid="navigation-covariance-ellipse"
                  >
                    <div class="absolute left-1/2 top-1/2 h-px w-full -translate-x-1/2 bg-accent/55" />
                  </div>
                  <div class="absolute left-1/2 top-1/2 h-1.5 w-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-accent shadow-[0_0_8px_rgba(62,196,225,0.8)]" />
                </template>
                <div v-else class="absolute inset-0 grid place-items-center px-5 text-center text-[10px] leading-relaxed text-text-muted">
                  <span>{{ diagnosticsSample ? 'Position covariance unavailable or invalid' : 'Run the current design to inspect filter uncertainty' }}</span>
                </div>
                <span class="absolute bottom-1.5 left-2 font-mono text-[9px] text-text-muted">{{ diagnosticsEllipse?.axisX ?? diagnosticsPlane[0] }}</span>
                <span class="absolute right-2 top-1.5 font-mono text-[9px] text-text-muted">{{ diagnosticsEllipse?.axisY ?? diagnosticsPlane[1] }}</span>
              </div>
              <div class="flex flex-col justify-center gap-3 px-2.5 font-mono">
                <div>
                  <div class="text-[8px] uppercase tracking-wider text-text-muted">Major</div>
                  <div class="mt-0.5 text-[11px] text-text-primary">{{ diagnosticsEllipse ? diagnosticsEllipse.majorM.toFixed(2) : '—' }} m</div>
                </div>
                <div>
                  <div class="text-[8px] uppercase tracking-wider text-text-muted">Minor</div>
                  <div class="mt-0.5 text-[11px] text-text-primary">{{ diagnosticsEllipse ? diagnosticsEllipse.minorM.toFixed(2) : '—' }} m</div>
                </div>
                <div>
                  <div class="text-[8px] uppercase tracking-wider text-text-muted">Bearing</div>
                  <div class="mt-0.5 text-[11px] text-text-primary">{{ diagnosticsEllipse ? diagnosticsEllipse.angleDeg.toFixed(1) : '—' }}°</div>
                </div>
              </div>
            </div>
          </section>

          <section class="overflow-hidden rounded-md border border-line/70" aria-label="Sensor fusion status">
            <div class="grid grid-cols-[2.8rem_minmax(0,1fr)_3.4rem_4.5rem] gap-1 border-b border-line/55 bg-graphite-deeper/65 px-2 py-1.5 text-[9px] uppercase tracking-wider text-text-muted sm:text-[8px]">
              <span>Sensor</span><span>Status · age</span><span class="text-right">Rate</span><span class="text-right">Counts</span>
            </div>
            <div
              v-for="row in diagnosticsSensors"
              :key="row.id"
              class="grid min-h-9 grid-cols-[2.8rem_minmax(0,1fr)_3.4rem_4.5rem] items-center gap-1 border-b border-line/35 px-2 py-1.5 last:border-b-0 sm:min-h-0"
              :data-sensor="row.id"
              :data-status-tone="row.tone"
            >
              <span class="font-mono text-[10px] text-text-secondary sm:text-[9px]">{{ row.label }}</span>
              <span class="flex min-w-0 items-center gap-1.5">
                <span
                  class="h-2 w-2 shrink-0 rounded-full border"
                  :class="row.tone === 'success' ? 'border-success bg-success shadow-[0_0_6px_rgba(39,166,68,0.55)]' : row.tone === 'danger' ? 'border-danger bg-danger shadow-[0_0_6px_rgba(235,87,87,0.55)]' : row.tone === 'propagated' ? 'border-accent bg-accent shadow-[0_0_6px_rgba(79,184,214,0.5)]' : row.tone === 'warning' ? 'border-warning bg-warning' : 'border-text-muted/40 bg-text-muted/30'"
                  :data-status-marker="row.tone"
                />
                <span
                  class="truncate font-mono text-[10px] sm:text-[9px]"
                  :class="row.tone === 'success' ? 'text-success' : row.tone === 'danger' ? 'text-danger' : row.tone === 'propagated' ? 'text-accent' : row.tone === 'warning' ? 'text-warning' : 'text-text-muted'"
                >{{ row.status }} · {{ row.age }}</span>
              </span>
              <span class="text-right font-mono text-[10px] text-text-tertiary sm:text-[9px]">{{ formatCadence(row.cadence) }}</span>
              <span class="text-right font-mono text-[9px] text-text-tertiary"><span class="text-[8px] text-text-muted">{{ row.counterLabel }}</span> {{ row.counters }}</span>
            </div>
          </section>

          <section class="rounded-md border border-line/70 bg-graphite-deeper/55 px-2.5 py-2" aria-label="Recent navigation events">
            <div class="mb-2 flex flex-wrap items-center justify-between gap-2 text-[9px] uppercase tracking-[0.12em] text-text-muted sm:text-[8px]">
              <span>Sensor events · last 8 s</span>
              <div class="flex flex-wrap items-center gap-x-2 gap-y-1 normal-case tracking-normal" aria-label="Event legend">
                <span class="inline-flex items-center gap-1 text-success"><i class="h-1.5 w-1.5 rounded-full bg-success" />Fused</span>
                <span class="inline-flex items-center gap-1 text-danger"><i class="h-1.5 w-1.5 rotate-45 bg-danger" />Rejected</span>
                <span class="inline-flex items-center gap-1 text-accent"><i class="h-2 w-px bg-accent" />IMU</span>
              </div>
            </div>
            <div class="overflow-hidden rounded border border-line/45 bg-[linear-gradient(90deg,rgba(255,255,255,0.035)_1px,transparent_1px)] bg-[size:12.5%_100%]">
              <div class="grid min-h-6 grid-cols-[2.9rem_minmax(0,1fr)] items-center border-b border-line/35">
                <span class="px-1.5 font-mono text-[8px] text-success">FUSED</span>
                <div class="relative h-6 border-l border-line/35">
                  <span
                    v-for="event in diagnosticsEvents.filter(item => item.kind === 'accepted')"
                    :key="event.key"
                    class="absolute top-1/2 flex min-h-2 min-w-2 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border border-success bg-success text-[7px] font-bold leading-none text-white shadow-[0_0_7px_rgba(39,166,68,0.62)]"
                    :class="event.count > 1 ? 'h-3.5 px-1' : 'h-2 w-2'"
                    :style="{ left: `${event.left}%` }"
                    :title="event.title"
                    data-event-kind="accepted"
                    :data-event-count="event.count"
                  >{{ event.count > 1 ? `×${event.count}` : '' }}</span>
                </div>
              </div>
              <div class="grid min-h-6 grid-cols-[2.9rem_minmax(0,1fr)] items-center border-b border-line/35">
                <span class="px-1.5 font-mono text-[8px] text-danger">REJECT</span>
                <div class="relative h-6 border-l border-line/35">
                  <span
                    v-for="event in diagnosticsEvents.filter(item => item.kind === 'rejected')"
                    :key="event.key"
                    class="absolute top-1/2 flex min-h-2 min-w-2 -translate-x-1/2 -translate-y-1/2 items-center justify-center border border-danger bg-danger text-[7px] font-bold leading-none text-white shadow-[0_0_7px_rgba(235,87,87,0.65)]"
                    :class="event.count > 1 ? 'h-3.5 rounded px-1' : 'h-2 w-2 rotate-45'"
                    :style="{ left: `${event.left}%` }"
                    :title="event.title"
                    data-event-kind="rejected"
                    :data-event-count="event.count"
                  >{{ event.count > 1 ? `×${event.count}` : '' }}</span>
                </div>
              </div>
              <div class="grid min-h-5 grid-cols-[2.9rem_minmax(0,1fr)] items-center">
                <span class="px-1.5 font-mono text-[8px] text-accent/75">IMU</span>
                <div class="relative h-5 border-l border-line/35">
                  <span
                    v-for="event in diagnosticsEvents.filter(item => item.kind === 'imu')"
                    :key="event.key"
                    class="absolute top-1/2 h-1.5 w-px -translate-y-1/2 bg-accent/45"
                    :style="{ left: `${event.left}%` }"
                    :title="event.title"
                    data-event-kind="imu"
                    :data-event-count="event.count"
                  />
                </div>
              </div>
              <span v-if="diagnosticsEvents.length === 0" class="block border-t border-line/35 py-1 text-center text-[9px] text-text-muted">No retained events</span>
            </div>
            <div class="mt-1 flex justify-between font-mono text-[9px] text-text-muted"><span>−8 s</span><span>now</span></div>
          </section>
        </div>
      </div>
    </template>
  </GncStepCard>
</template>
