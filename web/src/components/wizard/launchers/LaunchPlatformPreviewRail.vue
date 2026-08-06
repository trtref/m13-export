<script setup lang="ts">
/**
 * J-R7.21.22 — Launch platform preview rail (right-rail content for
 * Stage 2 Page 2.3, Launch platform).
 *
 * Encapsulates the launcher 3D viewer + hotspot overlay + lifecycle
 * scrubber + hotspot info panel into one self-contained component the
 * wizard shell mounts on the right rail when
 * `route.meta.rightRail === 'launcher3d'`.
 *
 * Why a separate component (Rule #15 root-cause):
 *
 *   * The viewer was previously inlined in `Page23LaunchSetup.vue`
 *     where it competed with the form for horizontal space. The
 *     mission wizard shell forced every page to display a Cesium globe
 *     in the right rail (4/12 = 33% of screen), leaving the launcher
 *     viewer crammed inside the form's 5/12 column. Combined with the
 *     local `max-w-5xl` cap and the 18rem hotspot sidebar this gave
 *     the launcher mesh ~448 px of width on a 1080p screen — too small
 *     to read launcher detail.
 *   * The Cesium globe is meaningful on Pages 2.2 (launch site), 2.5
 *     (target details), 2.6 (trajectory), 2.10 (review). It is *not*
 *     meaningful on Page 2.3 because lat/lon is locked from Page 2.2;
 *     the user is picking a launcher *type* here.
 *   * Per-page right-rail content (driven by `meta.rightRail` in the
 *     router) lets the launcher viewer occupy the rail's 4/12 columns
 *     (sticky, ~33% of viewport) instead of being crammed inside the
 *     5/12 form column. Page 2.3's centre column then breathes.
 *
 * State sources:
 *
 *   * `mission.draft.launchMode.launcher_type` → `archetype` prop on
 *     LauncherComposer. When null, the composer renders its own empty
 *     hint ("Pick a launcher archetype above to preview it here") so
 *     the rail surface stays meaningful even before the user picks.
 *   * `vehicle.draft` → `RocketSpec` via `vehicleDraftToSpec`. Lets
 *     the viewer show the rocket inside the launcher when the vehicle
 *     wizard has produced enough geometry.
 *
 * Local UI state (selectedHotspot, lifecyclePosition_s, composerRef,
 * metadataTick) lives here so the page form (centre column) stays
 * unaware of the viewer. Cross-component coupling is via the shared
 * Pinia stores only — no prop drilling, no event bus.
 *
 * Test ids preserved verbatim from the previous Page 2.3 wiring so the
 * Playwright e2e suite (`launcher_platform_journey.spec.ts`) and the
 * Vitest source-text guards (`launcher_composer.spec.ts`,
 * `launcher_hotspots.spec.ts`) continue to pass without rewrites of
 * the operator-visible contract.
 *
 * @req SR-LAUNCH-UI-001 SR-LAUNCH-3D-001 SR-LAUNCH-3D-002 SR-LAUNCH-3D-003
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { Matrix4, PerspectiveCamera, Vector3 } from 'three'

import PreviewMultiView from '@/components/preview/PreviewMultiView.vue'
import LauncherComposer from '@/components/wizard/launchers/LauncherComposer.vue'
import type { LauncherBallisticPose } from '@/components/wizard/launchers/LauncherComposer.vue'
import LauncherHotspots from '@/components/wizard/launchers/LauncherHotspots.vue'
import LifecycleScrubber from '@/components/wizard/launchers/LifecycleScrubber.vue'
import {
  computeLauncherHotspots,
  type LauncherHotspot,
} from '@/composables/useLauncherHotspots'
import type { BuiltLauncher, LauncherConfig } from '@/composers/buildLauncher'
import {
  deriveLauncherConfigForRocket,
  representativeLauncherConfig,
} from '@/composers/launcherScale'
import { resolveLineagePresetId } from '@/composers/lineage'
import { getDefaultLaunchAngleDeg } from '@/composers/familyDesignProfile'
import {
  physicalLaunchHeadingDeg,
  resolveLaunchAzimuth,
} from '@/lib/launchAzimuth'
import { switchLauncherArchetype } from '@/composers/launcherTypeTransition'
import { vehicleDraftToDesignSpec } from '@/composers/draftToDesignSpec'
import { vehicleDraftToSpec } from '@/composers/draftToSpec'
import { usePreviewTimeCursor } from '@/composables/usePreviewTimeCursor'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { useRocketStore } from '@/stores/useRocketStore'
import { useScenarioStore } from '@/stores/useScenarioStore'
import { useSimStore } from '@/stores/useSimStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { useI18n } from '@/i18n/useI18n'
import {
  WasmBallisticSource,
  formatWasmPreviewError,
  type WasmBallisticLaunchState,
} from '@/lib/preview/wasmBallisticSource'
import { scaleForApogee } from '@/lib/scene-scaling'
import type { SimConfig } from '@/lib/wasm/types'
import type {
  TrajectorySource,
  TrajectoryTimeRange,
} from '@/lib/preview/trajectoryTypes'
import { freshLaunchModeSpec } from '@/types/simulationScenario'
import type { LaunchModeSpec } from '@/types/simulationScenario'
import type { LauncherArchetype, RocketSpec } from '@/types/rocket'
import { DEFAULT_SIM_DT_S } from '@/types/sim'

const { t } = useI18n()

const props = withDefaults(
  defineProps<{
    compact?: boolean
  }>(),
  {
    compact: false,
  },
)

const mission = useSimulationScenarioStore()
const vehicle = useVehicleStore()
const rocketStore = useRocketStore()
const scenarioStore = useScenarioStore()
const sim = useSimStore()

// ── Archetype + rocket-spec inputs (read from shared stores) ─────────
const launchMode = computed<LaunchModeSpec>(
  () => mission.draft.launchMode ?? freshLaunchModeSpec(),
)

const launcherType = computed<LauncherArchetype | null>(
  () =>
    (launchMode.value.launcher_type as LauncherArchetype | undefined) ?? null,
)

const rocketSpec = computed<RocketSpec | null>(() => {
  return vehicleDraftToSpec(vehicle.draft)
})

const designSpec = computed(() => vehicleDraftToDesignSpec(vehicle.draft))

// ── Rule #18 incompatibility detection (J-R7.21.25) ──────────────────
//
// Same precedence as `Page23LaunchSetup.vue`: cloneSource id wins over
// the rocket-store selectedId. When the resolved rocket declares
// `applicable_launcher_types` and the picked archetype is absent from
// that list, the launcher is physically incompatible with the rocket
// (Rule #18 mismatch).
//
// Why this gate exists in the preview rail (and not just on the picker):
//
//   The picker disables incompatible cards going forward, but a user
//   who picked a launcher BEFORE the rocket data finished loading
//   (or who switched rockets after picking) lands on a permanent
//   visual contradiction — the wizard draft still carries the
//   incompatible `launcher_type`, the picker shows the red disabled
//   tooltip, but the 3D viewport happily renders the rocket inside a
//   launcher it cannot physically use. Worse, the launcher
//   defaults (e.g. `tube_length_m=1.0`) bear no relation to the
//   rocket dimensions, so the rocket dwarfs the launcher and the
//   operator perceives the launcher mesh as a tiny disc under a
//   giant rocket ("التصميم التافه" report 2026-05-24).
//
// The fix: when incompatible, the rail renders the launcher alone
// (auto-scaled to a representative archetype size, NOT the rocket) and
// posts a banner explaining the violation. This makes Rule #18 a
// first-class visual signal instead of a soft tooltip easy to miss.
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — lineage-aware resolution
// so family-default drafts still preview the rep's launcher archetype
// recommendation without re-reading raw cloneSource (null on that arm).
const resolvedRocketId = computed<string | null>(() => {
  const fromLineage = resolveLineagePresetId(vehicle.draft)
  if (typeof fromLineage === 'string' && fromLineage.length > 0)
    return fromLineage
  return rocketStore.selectedId
})

const applicableArchetypes = computed<LauncherArchetype[]>(() => {
  const id = resolvedRocketId.value
  if (!id) return []
  const props = rocketStore.propertiesById[id]
  if (!props) return []
  const apps = props.applicable_launcher_types
  if (!Array.isArray(apps)) return []
  return apps as LauncherArchetype[]
})

type LauncherCompatibilityState = 'pending' | 'compatible' | 'incompatible'

const compatibilityState = computed<LauncherCompatibilityState>(() => {
  const archetype = launcherType.value
  if (archetype === null) return 'pending'
  const id = resolvedRocketId.value
  if (!id) return 'pending'
  const properties = rocketStore.propertiesById[id]
  if (!properties) return 'pending'
  const apps = applicableArchetypes.value
  // Compatibility is authoritative data, not an optimistic visual guess.
  // A missing/empty declaration stays pending and therefore cannot create a
  // live WASM source; this prevents a false-live first frame while catalog
  // properties are still loading.
  if (apps.length === 0) return 'pending'
  return apps.includes(archetype) ? 'compatible' : 'incompatible'
})

const isIncompatible = computed(
  () => compatibilityState.value === 'incompatible',
)

const isReferenceInspection = computed(
  () =>
    launcherType.value !== null && compatibilityState.value !== 'compatible',
)

const ARCHETYPE_TITLE_KEYS: Readonly<Record<LauncherArchetype, string>> = {
  free_body: 'launcherTax.freeBodyTitle',
  rail: 'launcherTax.railTitle',
  tube: 'launcherTax.tubeTitle',
  soft_tube: 'launcherTax.softTubeTitle',
  canister_vls: 'launcherTax.canisterVlsTitle',
  silo: 'launcherTax.siloTitle',
  tel: 'launcherTax.telTitle',
  tower: 'launcherTax.towerTitle',
  aircraft_pylon: 'launcherTax.aircraftPylonTitle',
  aircraft_rail: 'launcherTax.aircraftRailTitle',
}

function launcherArchetypeLabel(archetype: LauncherArchetype): string {
  return t(ARCHETYPE_TITLE_KEYS[archetype])
}

// ── Launcher config (J-R7.21.25 auto-scale + Rule #41 attitude wire) ──
//
// Today there is no user-facing form for `launcher_config` (planned
// J-R7.21.26 schema-driven generator). Until that lands, the rail
// derives a config from the rocket dimensions so a 5 m rocket sits in
// a 5 m × 1.15 tube, not a 1 m default tube. When the rocket is
// incompatible or absent, we pass `{}` so the launcher renders at
// its representative archetype defaults (the rocket isn't shown
// anyway in the incompatible case).
//
// Once the form generator lands, the launcher_config from
// `mission.draft.launchMode.launcher_config` takes precedence; the
// auto-scale only fills in missing fields. The composable signature
// (`deriveLauncherConfigForRocket(archetype, rocketSpec, explicitConfig?)`)
// already supports this merge order.
//
// J-LAUNCH-PREVIEW-ATTITUDE (Rule #41 closure, 2026-06-05) — the
// Stage 2.3 form elevation (`mission.draft.launchSetup.elevation_deg`
// = "° from HORIZONTAL") routes through to whichever elevation field
// the active archetype consumes, so the 3D preview tilts with the
// user input. The mesh elevation field is ALSO measured from
// horizontal, so this is now a straight pass-through with no
// converter (J-LAUNCH-ELEVATION-UNIFY 2026-06-12).
// Vertical-only archetypes (canister_vls / silo / tower) ignore
// the form value because they are vertical by physical design.
// `free_body` (no launcher mesh) likewise ignores the mesh pose; the
// WASM launchState below owns the rocket's elevation/azimuth.
const launcherConfig = computed<LauncherConfig>(() => {
  const archetype = launcherType.value
  if (archetype === null) return {}
  const explicitConfig =
    (launchMode.value.launcher_config as LauncherConfig | null | undefined) ??
    {}
  // When incompatible, still honor the operator-authored launcher_config,
  // but do not auto-scale missing fields from a rocket that cannot use this
  // launcher. The rocket is hidden separately by composerRocketSpec.
  const base =
    compatibilityState.value !== 'compatible'
      ? representativeLauncherConfig(archetype, explicitConfig)
      : deriveLauncherConfigForRocket(
          archetype,
          rocketSpec.value,
          explicitConfig,
        )

  // Rule #41 wire: form elevation → per-archetype elevation field.
  // The form elevation defaults to null until the user visits Page
  // 2.3; the lazy watchEffect there materialises a family-aware
  // default (TBM → 90, ATGM → 5). When absent here, we leave the
  // launcher at the canonical vertical pose so first-paint stays
  // stable.
  const { elevationDeg, headingDeg } = previewLaunchSetup()
  const poseAzimuth = headingDeg

  switch (archetype) {
    // Legacy per-archetype elevation fields (existing internal-rotation
    // pipeline in buildRail / buildTel — we route into them so the
    // builders' existing math still applies).
    case 'rail':
      return {
        ...base,
        rail_elevation_deg: elevationDeg,
        rail_azimuth_deg: poseAzimuth,
        pose_azimuth_deg: poseAzimuth,
      }
    case 'tel':
      return {
        ...base,
        target_erection_angle_deg: elevationDeg,
        pose_azimuth_deg: poseAzimuth,
      }
    // Universal pose pipeline for launchers whose mount follows the weapon.
    case 'tube':
    case 'soft_tube':
      return {
        ...base,
        pose_elevation_deg: elevationDeg,
        pose_azimuth_deg: poseAzimuth,
      }
    // The aircraft is the carrier. Generic launch elevation/azimuth belong to
    // the weapon trajectory; only the existing air-carrier attitude fields may
    // orient the aircraft preview. Safe defaults are level flight / heading 0.
    case 'aircraft_rail':
    case 'aircraft_pylon':
      return {
        ...base,
        carrier_pitch_deg: Number.isFinite(launchMode.value.carrier_pitch_deg)
          ? launchMode.value.carrier_pitch_deg
          : 0,
        // In target mode the complete carrier/weapon presentation turns with
        // the live site→target bearing. In manual mode this is the authored
        // scalar. Carrier pitch remains an independent air-launch attitude.
        carrier_heading_deg: poseAzimuth,
      }
    case 'free_body':
      return base
    // Vertical-only by physical design — VLS bay, ICBM silo, Saturn-V
    // gantry. The form attitude still reaches the run pipeline via
    // RunRequest.launch_pitch_deg (Rule #41 launch-attitude-to-boost-
    // guidance entry), but the launcher mesh stays vertical because
    // the real-world launcher mesh does too.
    case 'canister_vls':
    case 'silo':
    case 'tower':
      return base
  }
  // The switch covers every LauncherArchetype, so this is unreachable at
  // runtime; it guarantees a return on all paths
  // (vue/return-in-computed-property) for any archetype outside the union.
  return base
})

// Pass `null` to the composer when the launcher is incompatible so the
// rocket doesn't render inside a platform it cannot physically use. `free_body`
// still shows the rocket: it has no launcher mesh, but the operator still
// needs to see the vehicle leaving the unconstrained 6-DOF origin glyph.
const composerRocketSpec = computed<RocketSpec | null>(() => {
  if (compatibilityState.value !== 'compatible') return null
  return rocketSpec.value
})

const ballisticLauncherType = computed<LauncherArchetype | null>(() => {
  if (isIncompatible.value) return null
  return launcherType.value
})

const ballisticPreviewSource = ref<TrajectorySource | null>(null)
const ballisticPreviewLoading = ref(false)
const ballisticPreviewError = ref<string | null>(null)
let ballisticPreviewSeq = 0
let ballisticPreviewDisposed = false

const ballisticPreviewTimeRange = computed<TrajectoryTimeRange>(() => {
  return ballisticPreviewSource.value?.timeRange ?? { start_s: 0, end_s: 0 }
})
const ballisticPreviewCursor = usePreviewTimeCursor({
  timeRange: ballisticPreviewTimeRange,
  resumeOnRangeExpand: false,
})
const ballisticPreviewCurrentTime = ballisticPreviewCursor.currentSimTime
const ballisticPreviewPlaying = ballisticPreviewCursor.isPlaying
const ballisticPreviewPlaySpeed = ballisticPreviewCursor.playSpeed
const trajectoryInspectionOpen = ref(false)
const manualScrubOverride_s = ref<number | null>(null)

function positiveFinite(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value > 0
    ? value
    : null
}

const ballisticPreviewSimConfig = computed<Partial<SimConfig>>(() => {
  const cfg = sim.draft.config
  const dt = positiveFinite(cfg?.dt_s) ?? DEFAULT_SIM_DT_S
  const duration = positiveFinite(cfg?.end_time_s) ?? 30
  return {
    dt,
    duration,
    // Match the official /api/runs history cadence unless dt is coarser.
    historyMinDt: Math.max(dt, 0.05),
    logHistory: false,
    // Match /api/runs default. The Stage 2.3 preview must not continue
    // under terrain after the GNC run would have stopped at impact.
    stopOnGroundImpact: true,
  }
})

watch(
  [
    designSpec,
    ballisticLauncherType,
    launcherConfig,
    () => mission.draft.launchSetup,
    ballisticPreviewSimConfig,
  ],
  ([spec, archetype, config, _launchSetup, simConfig]) => {
    if (
      compatibilityState.value !== 'compatible' ||
      launcherType.value === null
    ) {
      suspendBallisticPreview()
      return
    }
    void rebuildBallisticPreview(
      spec,
      archetype,
      config,
      previewLaunchState(),
      simConfig,
    )
  },
  { immediate: true, deep: true },
)

function suspendBallisticPreview(): void {
  ballisticPreviewSeq++
  ballisticPreviewSource.value = null
  ballisticPreviewLoading.value = false
  ballisticPreviewError.value = null
  trajectoryInspectionOpen.value = false
  manualScrubOverride_s.value = null
  ballisticPreviewCursor.reset()
}

function quatFromLaunchAngles(
  elevationDeg: number,
  headingDeg: number,
): [number, number, number, number] {
  const pitch = (elevationDeg * Math.PI) / 180
  const yaw = (headingDeg * Math.PI) / 180
  const cp = Math.cos(pitch / 2)
  const sp = Math.sin(pitch / 2)
  const cy = Math.cos(yaw / 2)
  const sy = Math.sin(yaw / 2)
  return [cp * cy, -sp * sy, sp * cy, cp * sy]
}

function previewLaunchSetup(): { elevationDeg: number; headingDeg: number } {
  const setup = mission.draft.launchSetup
  if (setup && Number.isFinite(setup.elevation_deg)) {
    const azimuth = resolveLaunchAzimuth(
      setup,
      mission.draft.launchSite,
      mission.draft.target,
    )
    return {
      elevationDeg: setup.elevation_deg,
      // Neutral north-facing presentation while target inputs are incomplete;
      // the form owns the explicit unavailable diagnostic. Never reuse the
      // dormant manual scalar in target mode.
      headingDeg:
        azimuth.azimuthDeg === null
          ? 0
          : physicalLaunchHeadingDeg(
              azimuth.azimuthDeg,
              setup.aiming_azimuth_offset_deg ?? 0,
            ),
    }
  }

  const sourceRocketId = scenarioStore.currentScenarioMeta?.sourceRocketId
  const catalogLaunch = sourceRocketId
    ? rocketStore.propertiesById[sourceRocketId]?.recommended_mission?.launch
    : null
  if (
    catalogLaunch &&
    typeof catalogLaunch.elevation_deg === 'number' &&
    Number.isFinite(catalogLaunch.elevation_deg) &&
    typeof catalogLaunch.azimuth_deg === 'number' &&
    Number.isFinite(catalogLaunch.azimuth_deg)
  ) {
    return {
      elevationDeg: catalogLaunch.elevation_deg,
      headingDeg: physicalLaunchHeadingDeg(
        catalogLaunch.azimuth_deg,
        catalogLaunch.aiming_azimuth_offset_deg ?? 0,
      ),
    }
  }

  return {
    elevationDeg: getDefaultLaunchAngleDeg(vehicle.draft.family),
    headingDeg: 90,
  }
}

function previewLaunchState(): Partial<WasmBallisticLaunchState> {
  const { elevationDeg, headingDeg } = previewLaunchSetup()
  const pitch = (elevationDeg * Math.PI) / 180
  const heading = (headingDeg * Math.PI) / 180
  const archetype = launcherType.value
  const authoredCarrierSpeed = launcherConfig.value.carrier_velocity_m_s
  const speed =
    archetype === 'aircraft_pylon' || archetype === 'aircraft_rail'
      ? typeof authoredCarrierSpeed === 'number' &&
        Number.isFinite(authoredCarrierSpeed)
        ? authoredCarrierSpeed
        : 250
      : archetype === 'free_body'
        ? 50
        : 0
  const horizontal = Math.cos(pitch) * speed
  return {
    vel: [
      horizontal * Math.cos(heading),
      horizontal * Math.sin(heading),
      -Math.sin(pitch) * speed,
    ],
    quat: quatFromLaunchAngles(elevationDeg, headingDeg),
  }
}

async function rebuildBallisticPreview(
  spec: ReturnType<typeof vehicleDraftToDesignSpec>,
  archetype: LauncherArchetype | null,
  config: LauncherConfig,
  launchState: Partial<WasmBallisticLaunchState>,
  simConfig: Partial<SimConfig>,
): Promise<void> {
  const seq = ++ballisticPreviewSeq
  ballisticPreviewLoading.value = true
  ballisticPreviewError.value = null
  try {
    const source = await WasmBallisticSource.create({
      label: 'Stage 2.3 live launcher',
      ...(spec ? { spec } : {}),
      launcherType: archetype,
      launcherConfig: archetype ? config : null,
      launchState,
      simConfig,
    })
    if (ballisticPreviewDisposed || seq !== ballisticPreviewSeq) return
    ballisticPreviewSource.value = source
  } catch (err: unknown) {
    if (ballisticPreviewDisposed || seq !== ballisticPreviewSeq) return
    ballisticPreviewSource.value = null
    ballisticPreviewError.value = formatWasmPreviewError(err)
  } finally {
    if (!ballisticPreviewDisposed && seq === ballisticPreviewSeq) {
      ballisticPreviewLoading.value = false
    }
  }
}

function toggleBallisticPreviewPlay(): void {
  if (!ballisticPreviewSource.value) return
  // J-LAUNCH-PREVIEW-UNIFY-PLAY — pressing Play hands platform-lifecycle
  // control back to the sim-derived timeline. Any manual slider drag
  // performed while paused is discarded so playback resumes from the
  // authoritative t=0 of the flight cursor.
  manualScrubOverride_s.value = null
  ballisticPreviewCursor.togglePlay()
}

function resetBallisticPreview(): void {
  // J-LAUNCH-PREVIEW-UNIFY-PLAY — Reset clears the manual override too;
  // the launcher snaps back to its canonical Attached pose alongside
  // the rocket returning to t=0.
  manualScrubOverride_s.value = null
  ballisticPreviewCursor.reset()
}

function seekBallisticPreview(t_s: number): void {
  ballisticPreviewCursor.seek(t_s)
}

function setBallisticPreviewSpeed(speed: number): void {
  ballisticPreviewCursor.setSpeed(speed)
}

function toggleTrajectoryInspection(): void {
  trajectoryInspectionOpen.value = !trajectoryInspectionOpen.value
}

// ── J-PMV Phase 8D — ballistic pose for the 3D rocket mesh ──────────
//
// Until Phase 8D, pressing Play advanced the source for Charts/Map but
// the cinematic slot still showed the rocket parented to the launcher
// in its canonical Attached (or lifecycle-scrubbed) pose, so the
// operator could not SEE the ballistic effect of their launcher
// settings in 3D.
//
// This computed turns the live `currentSimTime` into a (released,
// pos_ned, pitch/roll/yaw) triple the LauncherComposer consumes per
// frame: pre-release ⇒ rocket stays parented to the launcher; post-
// release ⇒ rocket detaches into the scene root and follows the source
// pose so changing `tube_length_m` / elevation visibly changes the 3D
// flight, not just the chart lines.
//
// `release_time_s` falls back to 0 when the source omits it (e.g.
// `free_body` returns null launcher_release_metrics today), so the
// rocket follows the source from t=0 — the legitimate "no launcher to
// hold me" behaviour.
const ballisticPose = computed<LauncherBallisticPose | null>(() => {
  const source = ballisticPreviewSource.value
  if (!source) return null
  const t = ballisticPreviewCurrentTime.value
  const tick = source.tickAt(t)
  if (!tick) return null
  if (!tick.pos_ned) return null
  const releaseTimeS =
    source.metadata.launcher_release_metrics?.release_time_s ?? 0
  return {
    released: t >= releaseTimeS,
    t_s: t,
    releaseTime_s: releaseTimeS,
    pos_ned: tick.pos_ned,
    vel_ned: tick.vel_ned,
    pitch: tick.pitch,
    roll: tick.roll,
    yaw: tick.yaw,
    sceneScale: scaleForApogee(source.metadata.apogee_m),
  }
})

// In Rule #18 mode the 3D viewport is a static launcher inspection surface,
// not a flight-follow camera: the rocket is intentionally hidden, so feeding
// a live ballistic pose into the composer can preserve a stale trajectory
// camera from the previously compatible selection. Force null + remount on
// compatibility changes so every incompatible launcher starts from auto-fit.
const composerBallisticPose = computed<LauncherBallisticPose | null>(() => {
  if (compatibilityState.value !== 'compatible') return null
  return ballisticPose.value
})

const composerKey = computed(() => {
  return `${launcherType.value ?? 'none'}:${compatibilityState.value}`
})

// Banner copy when Rule #18 fires. Surfaces the rocket id + the
// allowed archetypes so the operator has both pieces of context they
// need to choose: switch the launcher to a compatible one, or change
// the rocket to one that permits this launcher.
const rule18Banner = computed<{
  title: string
  detail: string
  alternatives: LauncherArchetype[]
} | null>(() => {
  if (!isIncompatible.value) return null
  const rocketId = resolvedRocketId.value ?? t('launchRail.unknownRocket')
  const apps = applicableArchetypes.value
  const list =
    apps.length > 0
      ? apps.map(launcherArchetypeLabel).join(', ')
      : t('launchRail.noCompatible')
  return {
    title: t('launchRail.incompatibleTitle'),
    detail: t('launchRail.incompatibleDetail', { rocketId, list }),
    alternatives: apps,
  }
})

function selectCompatibleArchetype(archetype: LauncherArchetype): void {
  if (!applicableArchetypes.value.includes(archetype)) return
  mission.update({
    launchMode: switchLauncherArchetype(launchMode.value, archetype),
  })
}

// ── Hotspot overlay wiring (J-R7.21.18) ──────────────────────────────
type ComposerHandle = {
  getCamera: () => PerspectiveCamera | null
  getMetadata: () => BuiltLauncher['metadata'] | null
  getWorldMatrix?: () => Matrix4 | null
  getWorldOffset?: () => Vector3 | null
}

const composerRef = ref<ComposerHandle | null>(null)
const launcherFallbackCount = ref(0)
const selectedHotspot = ref<LauncherHotspot | null>(null)
// Bumped each rAF tick so the hotspot list re-evaluates after the
// composer's metadata stabilises (after autoFit fires once on
// archetype change). Keeps `launcherHotspots` reactive without forcing
// a deep watch on the metadata Vector3 instances (which mutate in
// place inside the composer for camera framing efficiency).
const metadataTick = ref(0)

const launcherHotspots = computed<LauncherHotspot[]>(() => {
  const archetype = launcherType.value
  if (!archetype) return []
  // Read the tick to register reactivity, then pull metadata.
  void metadataTick.value
  const metadata = composerRef.value?.getMetadata?.() ?? null
  if (!metadata) return []
  const hotspots = computeLauncherHotspots(archetype, metadata)
  const matrix = composerRef.value?.getWorldMatrix?.() ?? null
  if (matrix) {
    return hotspots.map((hotspot) => ({
      ...hotspot,
      anchorWorld: hotspot.anchorWorld.clone().applyMatrix4(matrix),
    }))
  }

  const offset = composerRef.value?.getWorldOffset?.() ?? null
  if (!offset || (offset.x === 0 && offset.y === 0 && offset.z === 0)) {
    return hotspots
  }
  return hotspots.map((hotspot) => ({
    ...hotspot,
    anchorWorld: hotspot.anchorWorld.clone().add(offset),
  }))
})

function getComposerCanvas(): HTMLCanvasElement | null {
  // The composer renders one canvas with `data-testid="launcher-composer-canvas"`.
  // Querying via the document keeps this code framework-agnostic and
  // avoids drilling another ref through the LauncherComposer surface.
  return document.querySelector(
    '[data-testid="launcher-composer-canvas"]',
  ) as HTMLCanvasElement | null
}

function onLauncherFallbackChange(count: number): void {
  launcherFallbackCount.value = Math.max(0, Math.trunc(count))
}

function getComposerCamera(): PerspectiveCamera | null {
  return composerRef.value?.getCamera?.() ?? null
}

function onHotspotClick(hs: LauncherHotspot) {
  // Clicking the same dot twice toggles the panel off — operator
  // gesture for "I've read it, hide it now".
  if (selectedHotspot.value?.id === hs.id) {
    selectedHotspot.value = null
  } else {
    selectedHotspot.value = hs
  }
}

// Hotspot ids embed the archetype prefix (`tube:muzzle`); reset
// the selection whenever the archetype changes so a stale panel
// doesn't outlive the picker click.
watch(launcherType, () => {
  selectedHotspot.value = null
})

// ── Lifecycle scrubber wiring (J-R7.21.17 + J-LAUNCH-PREVIEW-UNIFY-PLAY)
//
// Pre-unify the LifecycleScrubber had its own Play button + RAF loop,
// and the cinematic PreviewPlayControls had a *second* Play button that
// flew the rocket. Operators (rightly) hit the wrong one ("Two-Plays
// trap"): pressing the lifecycle button articulated the platform but
// never launched, leaving the operator to conclude "nothing happens"
// even though the flight Play sat next to it.
//
// J-LAUNCH-PREVIEW-UNIFY-PLAY collapses the two: only the cinematic
// Play remains. Pressing it drives the SAME timeline that the flight
// uses, and the platform lifecycle is mapped onto [0, release_time_s]
// of the sim so the platform finishes articulating (lid open / rail
// erect / etc.) at exactly the instant the rocket releases.
//
// `manualScrubOverride_s` lets the operator still drag the slider when
// playback is paused — useful for design exploration. It is cleared by
// Play / Reset so subsequent playback authoritatively re-drives the
// scrubber.
const LIFECYCLE_DURATION_S = 4.0
const lifecyclePosition_s = computed<number | null>(() => {
  // Manual slider drag wins until Play/Reset clears it.
  if (manualScrubOverride_s.value !== null) return manualScrubOverride_s.value
  const source = ballisticPreviewSource.value
  if (!source) return null
  const releaseTimeS =
    source.metadata.launcher_release_metrics?.release_time_s ?? null
  // No measurable release moment (e.g. `free_body` has no launcher to
  // articulate). Render the launcher in its canonical Attached pose by
  // returning `null` — matches the pre-unify "no scrubber engagement"
  // branch the composer already handles.
  if (
    releaseTimeS === null ||
    !Number.isFinite(releaseTimeS) ||
    releaseTimeS <= 0
  ) {
    return null
  }
  const t = ballisticPreviewCurrentTime.value
  if (t <= 0) return 0
  const norm = Math.min(t / releaseTimeS, 1)
  return norm * LIFECYCLE_DURATION_S
})

function onScrubberPosition(t: number) {
  // Manual slider drag — record the override. Auto-derivation resumes
  // when Play/Reset clears this value.
  manualScrubOverride_s.value = t
}

// Reset the manual override whenever the archetype changes — a stale
// position from a prior archetype makes no physical sense once the
// rocket switches to a different launcher class.
watch(launcherType, () => {
  manualScrubOverride_s.value = null
})

// Bump the tick on every animation frame — cheap reactivity nudge so
// `launcherHotspots` re-evaluates after the composer's metadata
// stabilises (after autoFit fires once on archetype change).
let metadataRaf = 0
function pollMetadata() {
  metadataRaf = requestAnimationFrame(pollMetadata)
  metadataTick.value++
}
onMounted(() => {
  metadataRaf = requestAnimationFrame(pollMetadata)
})
onBeforeUnmount(() => {
  ballisticPreviewDisposed = true
  ballisticPreviewSeq++
  cancelAnimationFrame(metadataRaf)
})
</script>

<template>
  <div
    class="flex flex-col"
    :class="props.compact ? 'gap-2' : 'gap-3'"
    data-testid="launch-platform-rail"
    :data-compact="props.compact ? 'true' : 'false'"
  >
    <PreviewMultiView
      :source="ballisticPreviewSource"
      :current-time-s="ballisticPreviewCurrentTime"
      :is-playing="ballisticPreviewPlaying"
      :play-speed="ballisticPreviewPlaySpeed"
      :can-play="ballisticPreviewSource !== null"
      :waiting-for-range="ballisticPreviewLoading"
      :step-s="ballisticPreviewSource?.metadata.dtHistorySec ?? 0.02"
      :analysis-open="trajectoryInspectionOpen"
      :analysis-toggle-label="t('launchRail.inspectTrajectory')"
      :analysis-close-label="t('launchRail.hideTrajectory')"
      :foreground-min-height="props.compact ? '220px' : '320px'"
      :chart-height="props.compact ? 116 : 168"
      :map-height="props.compact ? '260px' : '360px'"
      :compact="props.compact"
      @toggle-play="toggleBallisticPreviewPlay"
      @reset="resetBallisticPreview"
      @seek="seekBallisticPreview"
      @speed-change="setBallisticPreviewSpeed"
      @analysis-toggle="toggleTrajectoryInspection"
    >
      <template #cinematic>
        <div class="flex flex-col gap-3">
          <!-- 3D viewport (J-R7.21.16b) + hotspot overlay (J-R7.21.18) +
         Rule #18 banner (J-R7.21.25). The composer renders the
         launcher mesh + (when the wizard draft has frame geometry
         AND the rocket is compatible with the launcher) the rocket
         at the launcher's attachment point. The overlay sits on top
         and projects per-archetype anchors to screen-space dots;
         clicking a dot reveals the info panel beside the viewport.

         The composer's `:config` is the auto-scaled launcher config
         (J-R7.21.25 `deriveLauncherConfigForRocket`) so the
         launcher dimensions follow the rocket dimensions when the
         operator hasn't supplied an explicit `launcher_config` yet
         (the schema-driven form generator lands in a follow-up).

         The composer's `:rocket-spec` is `null` when Rule #18 fires
         (incompatible rocket / launcher combo). The Rule #18 banner
         then explains why the rocket disappeared, with the
         compatible archetypes listed so the operator knows where to
         go next. Without this gate, the operator landed on a
         permanent visual contradiction (red tooltip on the picker +
         the rocket happily floating inside the wrong launcher with
         a broken scale ratio) — see the 2026-05-24
         "تصميم تافه" incident that founded Rule #18-in-preview. -->
          <div
            class="relative aspect-[16/10] w-full overflow-hidden rounded-md border border-line bg-graphite-deeper"
            :class="isIncompatible ? 'ring-1 ring-danger/40' : ''"
            data-testid="launcher-viewport"
          >
            <LauncherComposer
              :key="composerKey"
              ref="composerRef"
              :archetype="launcherType"
              :config="launcherConfig"
              :rocket-spec="composerRocketSpec"
              :interactive="true"
              :auto-fit="true"
              :inspection-mode="isReferenceInspection"
              :idle-auto-rotate="!isReferenceInspection"
              :lifecycle-position_s="lifecyclePosition_s"
              :lifecycle-duration_s="LIFECYCLE_DURATION_S"
              :ballistic-pose="composerBallisticPose"
              @fallback-change="onLauncherFallbackChange"
            />
            <LauncherHotspots
              :hotspots="launcherHotspots"
              :get-camera="getComposerCamera"
              :get-canvas="getComposerCanvas"
              @hotspot-click="onHotspotClick"
            />
          </div>

          <!-- Rule #18 is decision support, not scene content. Keep it in the
         disclosure stack below the viewport so it never occludes launcher
         feet, hold-downs or other load-path hardware. -->
          <aside
            v-if="rule18Banner"
            class="rounded-md border border-danger/50 bg-graphite-deeper/95 p-2.5 text-2xs leading-relaxed"
            data-testid="launcher-rule18-banner"
            role="status"
            aria-live="polite"
          >
            <div class="font-medium uppercase tracking-wider text-danger">
              {{ rule18Banner.title }}
            </div>
            <p class="mt-1 text-text-secondary">
              {{ rule18Banner.detail }}
            </p>
            <div
              v-if="rule18Banner.alternatives.length > 0"
              class="mt-2 flex flex-wrap items-center gap-1.5"
              data-testid="launcher-compatible-alternatives"
            >
              <span
                class="mr-1 font-mono text-3xs uppercase tracking-wide text-text-muted"
              >
                {{ t('launchRail.chooseCompatible') }}
              </span>
              <button
                v-for="alternative in rule18Banner.alternatives"
                :key="alternative"
                type="button"
                class="rounded border border-accent/45 bg-accent/10 px-2 py-1 font-mono text-3xs text-accent transition-colors hover:bg-accent/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                :data-testid="`launcher-compatible-${alternative}`"
                @click="selectCompatibleArchetype(alternative)"
              >
                {{ launcherArchetypeLabel(alternative) }}
              </button>
            </div>
          </aside>

          <!-- J-R7.21.17 + J-LAUNCH-PREVIEW-UNIFY-PLAY — Lifecycle scrubber
         sits beneath the viewport so the operator can scrub through the
         5 canonical phases (Attached → Erecting → Aligned → Ignition →
         Releasing → Free). Animation is purely visual; the C++ sim
         remains the authoritative truth source. The scrubber's own
         Play/Reset buttons are HIDDEN here — the one Play button lives
         in PreviewPlayControls above, and the lifecycle pose is
         driven by the flight cursor (lifecycle reaches Free exactly at
         release_time_s). The slider remains active for manual scrubbing
         while playback is paused. Disabled when no archetype picked. -->
          <LifecycleScrubber
            v-if="!isReferenceInspection"
            :total-duration_s="LIFECYCLE_DURATION_S"
            :disabled="launcherType === null"
            :archetype="launcherType"
            :hide-play-controls="true"
            :position_s="lifecyclePosition_s ?? 0"
            @update:position="onScrubberPosition"
          />
          <p
            v-if="!isReferenceInspection"
            class="px-1 font-mono text-3xs leading-relaxed text-text-muted"
            data-testid="launcher-lifecycle-physics-disclosure"
          >
            {{ t('launchRail.lifecyclePhysicsDisclosure') }}
          </p>
          <div
            v-else
            class="grid gap-1.5 rounded border border-warning/30 bg-warning/[0.06] px-3 py-2 font-mono text-3xs"
            data-testid="launcher-reference-state"
            role="status"
            aria-live="polite"
          >
            <div
              class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1"
            >
              <span class="uppercase tracking-wider text-warning">
                {{ t('launchRail.referenceState') }}
              </span>
              <span class="text-text-muted">
                {{
                  isIncompatible
                    ? t('launchRail.playbackUnavailable')
                    : t('launchRail.compatibilityUnavailable')
                }}
              </span>
            </div>
            <span
              class="text-warning"
              data-testid="launcher-reference-disclosure"
            >
              {{
                isIncompatible
                  ? t('launchRail.referenceOnly')
                  : t('launchRail.compatibilityPending')
              }}
            </span>
            <span
              v-if="launcherFallbackCount > 0"
              class="text-text-muted"
              data-testid="launcher-part-fallback"
            >
              {{
                t('launchRail.assetFallback', {
                  count: launcherFallbackCount,
                })
              }}
            </span>
          </div>

          <p
            v-if="!selectedHotspot && launcherHotspots.length > 0"
            class="px-1 font-mono text-3xs text-text-muted"
            data-testid="launcher-hotspot-summary"
          >
            {{ launcherHotspots.length }} anchor(s) available.
          </p>

          <!-- Info panel — drawer into the geometric feature the operator
         clicked. Hidden until a hotspot is selected, so the rail does not
         reserve a large empty block under the preview. -->
          <aside
            v-if="selectedHotspot"
            class="flex min-h-[6.5rem] flex-col gap-2 rounded-md border border-line bg-graphite-surface/25 p-3 text-xs text-text-secondary"
            data-testid="launcher-hotspot-panel"
          >
            <h4
              class="text-2xs font-medium uppercase tracking-wide text-accent"
              data-testid="launcher-hotspot-panel-title"
            >
              {{ selectedHotspot.title }}
            </h4>
            <p
              class="leading-relaxed"
              data-testid="launcher-hotspot-panel-detail"
            >
              {{ selectedHotspot.detail }}
            </p>
            <code class="mt-auto pt-2 text-2xs font-mono text-text-muted">
              id: {{ selectedHotspot.id }}
            </code>
          </aside>
        </div>
      </template>
    </PreviewMultiView>

    <p
      v-if="ballisticPreviewError"
      class="rounded-md border border-warning/40 bg-warning/[0.08] px-3 py-2 font-mono text-2xs text-warning"
      data-testid="launcher-ballistic-preview-error"
    >
      {{ ballisticPreviewError }}
    </p>
  </div>
</template>
