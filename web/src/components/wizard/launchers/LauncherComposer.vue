<script setup lang="ts">
/**
 * J-R7.21.16b + J-R7.21.23 — cinematic 3D viewport for the launcher
 * subsystem.
 *
 * Mirrors the outdoor replay visual stack so the launcher preview reads
 * as a real launch scene: procedural sky/ground world, sky IBL,
 * three-point + cyan rim lighting, ResizeObserver + IntersectionObserver
 * pause-when-offscreen, OrbitControls + idle auto-rotate, plus the
 * post-processing trio that lifts the launcher meshes out of the
 * "low-poly toy" feel:
 *
 *   * **UnrealBloom** — soft glow on emissive accents (cap LEDs,
 *     accent rings, sight lenses). Gated by `useGraphicsSettings`
 *     quality preset (off at 'low'/'medium', on at 'high'/'ultra').
 *   * **ACES filmic tone mapping** — cinematic exposure curve.
 *   * **Contact shadow** — soft circular gradient under the launcher
 *     so it reads as sitting on a surface instead of floating.
 *   * **Ground plane + grid** — subtle floor that anchors the scale.
 *   * **5 camera presets** — front / side / 3q / top / operator-eye,
 *     tweened with the same easing the rocket studio uses.
 *
 * Architectural choice — single-scene composition over nested canvases
 * --------------------------------------------------------------------
 * The plan called for a "nested `<RocketComposer>`" mounted on top of
 * the launcher. A literal nested-canvas approach has two problems:
 *
 *   1. Two `WebGLRenderer` instances are heavy (each owns a WebGL
 *      context; browsers throttle pages with >4 active contexts) and
 *      the Z-order across canvases is fragile.
 *   2. The rocket and launcher must share lighting + shadows + PMREM
 *      environment to look like one object — running two scenes makes
 *      that visually inconsistent (one bright PMREM-lit rocket sitting
 *      in a flat-shaded launcher).
 *
 * Instead this component builds BOTH in the same Three.js scene:
 *   * `buildLauncher(archetype, config)` returns the launcher group.
 *   * When `rocketSpec` is provided, `buildRocket(spec)` returns the
 *     rocket group; we orient it from `+Y` → `metadata.rocket_axis`
 *     via a unit-vector quaternion, translate it to
 *     `metadata.rocket_attachment_point`, and add it as a child of
 *     the launcher group so it inherits future per-tick animations
 *     (J-R7.21.17 lifecycle scrubber).
 *
 * AutoFit
 * -------
 * The camera distance is sized off the larger of the launcher's
 * declared `total_height_m` and `2 × footprint_radius_m`, so a Falcon-9
 * tower (70 m) and an AIM-9 rail (~1.5 m) both fit cleanly without per-
 * archetype tuning. The camera target is the launcher's geometric
 * centre, not the origin — silos sit BELOW y = 0 so the operator needs
 * to be able to see down into the bore.
 *
 * @req SR-LAUNCH-3D-001
 */
import {
  computed,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'

import {
  buildLauncher,
  disposeLauncher,
  launcherPartMaterialMap,
  type BuiltLauncher,
  type LauncherConfig,
} from '@/composers/buildLauncher'
import {
  buildRocket,
  disposeRocket,
  materialsForSpec,
  partMaterialMap,
  type BuiltRocket,
} from '@/composers/buildRocket'
import { enhanceRocketWithParts } from '@/composers/applyParts'
// J-LPL Phase 7 reach closure (Stage 2.3 half) — Stage-4 cinema already
// upgrades the launcher to Level-2 GLBs via this enhancer; the wizard
// preview rail was left on procedural primitives because LauncherComposer
// never called it. The plan's §Reach promised BOTH surfaces; this import
// (+ the call in `applyBuiltLauncher` + the cleanup in `disposeBuilt`)
// closes the half that was operator-visible-but-still-Level-1.
import {
  enhanceLauncherWithParts,
  revertLauncherParts,
} from '@/composers/applyLauncherParts'
import {
  animateLauncher,
  resetLauncherAnimation,
} from '@/composers/animateLauncher'
import {
  DEFAULT_CINEMA_CAMERA,
  applyCameraMode,
  type CinemaCameraConfig,
} from '@/components/playground/cinemaCamera'
import {
  computeLifecycleState,
  phasesForArchetype,
} from '@/composables/useLauncherLifecycle'
import {
  frameLauncher,
  frameLauncherInspection,
  launcherPresetPose,
} from '@/lib/three/launcherCamera'
import type { LauncherCameraPreset } from '@/components/wizard/launchers/cameraPresetTypes'
import { buildComposer, type BuiltComposer } from '@/lib/three/postFx/composer'
import {
  buildSkyEnvironment,
  type BuiltSkyEnvironment,
} from '@/lib/three/lighting/proceduralSky'
import {
  buildWorldEnvironment,
  type BuiltWorldEnvironment,
} from '@/lib/three/worldEnvironment'
import { useGraphicsSettings } from '@/composables/useGraphicsSettings'
import type { LauncherArchetype, RocketSpec } from '@/types/rocket'

/**
 * Camera preset names. The shell mounts a button bar so the operator
 * can frame the launcher cinematically without learning OrbitControls.
 * Preset positions are computed in `applyCameraPreset` from the live
 * launcher bounds so the same preset frames a 1.1 m Javelin tube and
 * a 70 m Falcon-9 tower without per-archetype tuning.
 */
export type { LauncherCameraPreset }

/**
 * J-PMV Phase 8D — ballistic pose sample piped from a `TrajectorySource`
 * (`source.tickAt(currentTimeS)`) plus a release-time flag derived from
 * `launcher_release_metrics.release_time_s`.
 *
 * Why a struct, not raw `TickState`:
 *
 *   * The composer does not know the source kind (Wasm/Cached/Mock) and
 *     should not import the source contract. The caller distils the tick
 *     down to (released, pos_ned, pitch/roll/yaw) so the composer only
 *     touches what it needs.
 *   * `released` lets the caller decide the pre/post-release boundary in
 *     ONE place; the composer just trusts the flag and either detaches +
 *     drives the world pose (post-release) or leaves the rocket parented
 *     to the launcher group (pre-release).
 *
 * Coordinate convention (kept identical to Stage-4 replay):
 *
 *   * `pos_ned` is in METERS in the simulator's NED frame.
 *     - N = pos_ned[0]
 *     - E = pos_ned[1]
 *     - D = pos_ned[2]
 *     The composer scene uses Three.js right-handed coordinates with
 *     +Y up, so it maps (N, E, D) → (x=N, y=-D, z=E), optionally with
 *     the same adaptive scale the post-GNC Cinema replay uses.
 *   * `pitch/roll/yaw` are the simulator's aerospace 3-2-1 Euler angles
 *     in DEGREES. Stage 2.3 gives `vel_ned` visual precedence after
 *     release so the body points along the actual launch vector; zero-
 *     speed release frames fall back to the attached launcher attitude.
 */
export interface LauncherBallisticPose {
  released: boolean
  t_s?: number
  releaseTime_s?: number
  pos_ned: [number, number, number]
  vel_ned?: [number, number, number]
  pitch: number
  roll: number
  yaw: number
  sceneScale?: {
    horizontalScale: number
    altitudeScale: number
  }
}

const props = withDefaults(
  defineProps<{
    /** Which archetype to render. `null` ⇒ blank canvas (placeholder). */
    archetype: LauncherArchetype | null
    /** Per-archetype configuration bag forwarded to `buildLauncher`. */
    config?: LauncherConfig
    /**
     * Optional rocket to mount inside the launcher at
     * `metadata.rocket_attachment_point` aligned to
     * `metadata.rocket_axis`. `null` ⇒ launcher alone.
     */
    rocketSpec?: RocketSpec | null
    /** Enable OrbitControls (drag + wheel zoom). */
    interactive?: boolean
    /** Fit the camera to the launcher's bounding silhouette. */
    autoFit?: boolean
    /** Static reference inspection: tight launcher-only, side-on framing. */
    inspectionMode?: boolean
    /** Gentle auto-rotate after 8s of idle. */
    idleAutoRotate?: boolean
    /**
     * J-R7.21.17 — lifecycle scrubber position in seconds. When non-null
     * the per-frame tick animates the launcher group to the matching
     * lifecycle state via `animateLauncher`. Null disables animation
     * (the launcher renders in its canonical Attached pose).
     */
    lifecyclePosition_s?: number | null
    /**
     * J-R7.21.17 — total lifecycle animation duration in seconds.
     * Defaults to 4.0 s (matches `LifecycleScrubber.vue`'s default).
     */
    lifecycleDuration_s?: number
    /**
     * J-R7.21.23 — add UnrealBloom postprocessing for emissive accents
     * (sight lenses, cap LEDs, accent rings). Gated further by the
     * user's `useGraphicsSettings` quality preset (no bloom on 'low').
     */
    bloom?: boolean
    /**
     * J-R7.21.23 — render a soft circular shadow beneath the launcher
     * so it reads as sitting on a surface, not floating in void.
     */
    contactShadow?: boolean
    /**
     * J-R7.21.23 — render a faint disc + grid floor under the
     * launcher to give the operator a scale anchor.
     */
    groundPlane?: boolean
    /**
     * J-R7.21.23 — active camera preset. When set, smoothly tween the
     * camera into the matching pose (front / side / 3q / top /
     * operator-eye). `null` keeps the autoFit / OrbitControls pose.
     */
    cameraPreset?: LauncherCameraPreset | null
    /**
     * J-PMV Phase 8D — ballistic pose pulled from a `TrajectorySource`
     * at the shared `currentSimTime`. When `null` (no source attached,
     * or the source's tick is null) the composer behaves exactly as it
     * did before Phase 8D — the rocket stays parented to the launcher
     * group and either renders the canonical Attached pose or follows
     * the `lifecyclePosition_s` scrubber. When non-null:
     *   * `released=false`  ⇒ rocket stays attached, lifecycle still
     *     applies. This handles the pre-release portion of the source
     *     timeline.
     *   * `released=true`  ⇒ rocket is detached from the launcher group
     *     into the scene root, its world transform driven from
     *     `pos_ned` (meters) and the velocity/launcher-axis attitude.
     *     The launcher group continues to animate (lifecycle)
     *     independently so the operator still sees the rail/erector/lid
     *     behaviour.
     */
    ballisticPose?: LauncherBallisticPose | null
  }>(),
  {
    config: () => ({}),
    rocketSpec: null,
    interactive: true,
    autoFit: true,
    inspectionMode: false,
    idleAutoRotate: true,
    lifecyclePosition_s: null,
    lifecycleDuration_s: 4.0,
    bloom: true,
    contactShadow: true,
    groundPlane: true,
    cameraPreset: null,
    ballisticPose: null,
  },
)

const emit = defineEmits<{
  fallbackChange: [count: number]
}>()

// ── Imperative Three.js handles (kept out of reactive refs to avoid
// Vue's reactivity proxying every Vector3 + Euler internally) ───────
const canvasEl = ref<HTMLCanvasElement | null>(null)
const rootEl = ref<HTMLElement | null>(null)
let renderer: THREE.WebGLRenderer | null = null
let scene: THREE.Scene | null = null
let camera: THREE.PerspectiveCamera | null = null
let controls: OrbitControls | null = null
let builtLauncher: BuiltLauncher | null = null
let builtRocket: BuiltRocket | null = null
let builtComposer: BuiltComposer | null = null
let shadowMesh: THREE.Mesh | null = null
let worldEnv: BuiltWorldEnvironment | null = null
let skyEnv: BuiltSkyEnvironment | null = null
let enhanceGen = 0

let raf = 0
let visible = true
let resizeObs: ResizeObserver | null = null
let intersectionObs: IntersectionObserver | null = null
let baseCameraZ = 10.0
let cameraTarget = new THREE.Vector3(0, 0, 0)
let baseMaxDistance = 0
let lastUserInputAt = 0
let userCameraOverrideActive = false
let lastAutoFitArchetype: LauncherArchetype | null = null
const IDLE_MS_BEFORE_AUTO_ROTATE = 8000

// J-LAUNCH-PREVIEW-CAMERA-FOLLOW — after release, the source reports
// real metres. A compact Stage 2.3 viewport cannot keep a 500-1500 m
// flight framed from the launcher auto-fit camera, so the idle camera
// switches into a restrained chase pose: target + camera position both
// follow the rocket, while the charts/map remain the authoritative
// full-scale telemetry views.
const CAMERA_FOLLOW_LERP = 0.08
const CAMERA_FOLLOW_USER_IDLE_MS = 600
const CAMERA_FOLLOW_DISTANCE_PAD_M = 100
const CAMERA_FOLLOW_CHASE_MIN_M = 8
const CAMERA_FOLLOW_CHASE_MAX_M = 95
const LAUNCH_PREVIEW_CAMERA_FAR_M = 12_000
// Stage 2.3 is an inspection bay first. A 6 km terrain disc made compact
// hardware read as runway debris; the chase camera still has a 12 km far
// plane for live release, while the visible local ground stays compact.
const LAUNCH_PREVIEW_GROUND_RADIUS_M = 320
const LAUNCH_PREVIEW_SKY_RADIUS_M = 8_000
const LAUNCH_PREVIEW_FOG_NEAR_M = 180
const LAUNCH_PREVIEW_FOG_FAR_M = 1_200
const AIRBORNE_ARCHETYPES: ReadonlySet<LauncherArchetype> = new Set([
  'aircraft_pylon',
  'aircraft_rail',
])
const launcherPartFallbacks = ref<string[]>([])
const rocketFollowTarget = new THREE.Vector3()
const rocketFollowForward = new THREE.Vector3()
const rocketReleaseWorldQuat = new THREE.Quaternion()
const rocketReleaseWorldPos = new THREE.Vector3()
const rocketReleaseAxisWorld = new THREE.Vector3(0, 1, 0)
const rocketReleaseAxisLocal = new THREE.Vector3(0, 1, 0)
const rocketReleasePosNed: [number, number, number] = [0, 0, 0]
const rocketTrajectoryOffsetScene = new THREE.Vector3()
const rocketVelocityForward = new THREE.Vector3()
const launcherCinemaCameraConfig: CinemaCameraConfig = {
  ...DEFAULT_CINEMA_CAMERA,
  groundAnchor: DEFAULT_CINEMA_CAMERA.groundAnchor.clone(),
}

function positiveFiniteOr(value: number | undefined, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0
    ? value
    : fallback
}

function applyRocketQuaternionFromVelocityOrRelease(
  pose: LauncherBallisticPose,
): void {
  if (!builtRocket) return
  const vel = pose.vel_ned
  if (vel) {
    const [vn, ve, vd] = vel
    rocketVelocityForward.set(vn, -vd, ve)
    const speedSq = rocketVelocityForward.lengthSq()
    if (Number.isFinite(speedSq) && speedSq > 1e-6) {
      builtRocket.group.quaternion.copy(
        rocketOrientationQuat(rocketVelocityForward),
      )
      return
    }
  }

  // At the instant after launcher release some WASM launcher branches
  // can report V_exit ~= 0 or a default Euler attitude. In that case
  // the physically honest visual state is the attached world attitude
  // the rocket had on the launcher a frame earlier.
  builtRocket.group.quaternion.copy(rocketReleaseWorldQuat)
}

function applyTrajectoryRelativeReleasePose(
  pose: LauncherBallisticPose,
): void {
  if (!builtRocket) return
  const horizontalScale = positiveFiniteOr(pose.sceneScale?.horizontalScale, 1)
  const altitudeScale = positiveFiniteOr(pose.sceneScale?.altitudeScale, 1)
  const [n, e, d] = pose.pos_ned
  const dn = (n - rocketReleasePosNed[0]) * horizontalScale
  const de = (e - rocketReleasePosNed[1]) * horizontalScale
  const dd = (d - rocketReleasePosNed[2]) * altitudeScale
  rocketTrajectoryOffsetScene.set(dn, -dd, de)
  builtRocket.group.position
    .copy(rocketReleaseWorldPos)
    .add(rocketTrajectoryOffsetScene)
  applyRocketQuaternionFromVelocityOrRelease(pose)
}

function captureLauncherReleaseFrame(): void {
  if (!builtLauncher || !builtRocket) return
  builtLauncher.group.updateWorldMatrix(true, true)
  builtRocket.group.updateWorldMatrix(true, true)
  // Capture the visible centre from the animated rocket after the
  // lifecycle frame has run, so tube/rail/TEL release starts where the
  // operator actually sees the body leave the platform.
  builtRocket.group.getWorldPosition(rocketReleaseWorldPos)

  // The direction must come from the launcher's declared release axis,
  // not from a stale rocket body quaternion. This is the Stage 2.3
  // launcher-release inspection contract: the released body and the
  // launcher mouth share one world-space axis at POST.
  rocketReleaseAxisLocal.copy(builtLauncher.metadata.rocket_axis)
  const axisLenSq = rocketReleaseAxisLocal.lengthSq()
  if (!Number.isFinite(axisLenSq) || axisLenSq < 1e-12) {
    rocketReleaseAxisWorld.set(0, 1, 0)
  } else {
    rocketReleaseAxisWorld
      .copy(rocketReleaseAxisLocal.normalize())
      .transformDirection(builtLauncher.group.matrixWorld)
      .normalize()
  }
  rocketReleaseWorldQuat.copy(rocketOrientationQuat(rocketReleaseAxisWorld))
  builtRocket.group.quaternion.copy(rocketReleaseWorldQuat)
}

// J-R7.21.23 — camera preset tween state. When `cameraPreset` flips,
// we capture the current pose and tween toward the preset pose over
// `PRESET_TWEEN_MS`. While the tween is in flight OrbitControls is
// muted so the user doesn't fight the animation.
const PRESET_TWEEN_MS = 700
const ROCKET_GROUND_CLEARANCE_M = 0.025
const SUBTERRANEAN_ROCKET_ARCHETYPES: ReadonlySet<LauncherArchetype> =
  new Set(['silo'])
interface PresetTween {
  startTime: number
  durationMs: number
  fromPos: THREE.Vector3
  toPos: THREE.Vector3
  fromTarget: THREE.Vector3
  toTarget: THREE.Vector3
}
let presetTween: PresetTween | null = null

// J-PMV Phase 8D — true while the rocket has been reparented from the
// launcher group into the scene root because the ballistic pose said it
// has released. The reattach branch in `tick()` puts it back when the
// flag flips false (operator scrubs back before release, or the source
// is detached entirely).
let rocketDetached = false

// J-PMV Phase 8 (visual-regression closure) — test / inspection probe.
// `applyBallisticPoseFrame` mirrors the rocket group's GENUINE world
// position + detach state onto the root element's dataset every frame
// so a browser e2e can assert the mesh actually moves post-release.
// Rule #36: the probe reflects real scene state, it never fabricates
// motion — if a regression stops moving the rocket, the dataset stops
// changing and the gate fails.
const rocketProbeWorld = new THREE.Vector3()

const settings = useGraphicsSettings()

function stableBuildSignature(value: unknown): string {
  if (value === null || value === undefined) return 'null'
  if (typeof value !== 'object') return JSON.stringify(value)
  if (Array.isArray(value)) {
    return `[${value.map((item) => stableBuildSignature(item)).join(',')}]`
  }
  const record = value as Record<string, unknown>
  return `{${Object.keys(record)
    .sort()
    .map((key) => `${JSON.stringify(key)}:${stableBuildSignature(record[key])}`)
    .join(',')}}`
}

// ── Primitive signature so the rebuild watch fires on archetype OR
// config contents OR rocketSpec contents without relying on object
// identity from the Pinia/computed boundary. This is what makes a
// manual `tube_length_m` / `tube_inner_diameter_m` edit rebuild the
// actual WebGL geometry, not only the WASM/charts config.
const buildKey = computed(() => [
  props.archetype ?? 'none',
  stableBuildSignature(props.config ?? {}),
  stableBuildSignature(props.rocketSpec ?? null),
].join('|'))

// ---------------------------------------------------------------------------
// Geometry helpers
// ---------------------------------------------------------------------------

/**
 * Compute the geometric centre + radius of the launcher group. Used
 * by `autoFit` to position the camera so the launcher fills ~80 % of
 * the viewport regardless of archetype size.
 */
function launcherBounds(
  group: THREE.Group,
  inspectionOnly: boolean,
): { center: THREE.Vector3; radius: number; size: THREE.Vector3 } {
  const bbox = new THREE.Box3()
  let hasIncludedMesh = !inspectionOnly
  if (!inspectionOnly) {
    bbox.setFromObject(group)
  } else {
    group.updateWorldMatrix(true, true)
    group.traverse((object) => {
      if (!(object as THREE.Mesh).isMesh || !object.visible) return
      if (object.userData.cameraBoundsExclude === true) return
      let parent: THREE.Object3D | null = object
      while (parent !== null) {
        if (
          parent.name.startsWith('manifest:') ||
          parent.userData.kind === 'rocket' ||
          parent.userData.cameraBoundsExclude === true
        ) {
          return
        }
        parent = parent.parent
      }
      bbox.expandByObject(object, true)
      hasIncludedMesh = true
    })
  }
  if (!hasIncludedMesh) bbox.setFromObject(group)
  const center = new THREE.Vector3()
  bbox.getCenter(center)
  const size = new THREE.Vector3()
  bbox.getSize(size)
  // Treat the bounding sphere of the box as the framing radius. We
  // halve the diagonal since `size` is the full diagonal of the box.
  const radius = Math.max(1e-3, size.length() / 2)
  return { center, radius, size }
}

/**
 * Compute the quaternion that rotates the rocket's default nose-up
 * direction (`+Y` per `buildRocket.ts`) onto the launcher's declared
 * `rocket_axis`. Defensive: if the axis is degenerate (zero / NaN),
 * fall back to identity rather than producing a non-finite quaternion.
 */
function rocketOrientationQuat(rocketAxis: THREE.Vector3): THREE.Quaternion {
  const target = rocketAxis.clone()
  const lenSq = target.lengthSq()
  if (!Number.isFinite(lenSq) || lenSq < 1e-12) {
    return new THREE.Quaternion()
  }
  target.normalize()
  const up = new THREE.Vector3(0, 1, 0)
  return new THREE.Quaternion().setFromUnitVectors(up, target)
}

// ---------------------------------------------------------------------------
// Build / dispose
// ---------------------------------------------------------------------------

function applyBuiltLauncher(b: BuiltLauncher) {
  if (!scene || !camera) return
  builtLauncher = b
  launcherPartFallbacks.value = []
  scene.add(b.group)

  // Optionally mount the rocket as a child of the launcher group so
  // future per-tick launcher animations (J-R7.21.17) carry the rocket
  // with them. The rocket's local +Y is rotated onto `rocket_axis`,
  // then translated to `rocket_attachment_point`, then shifted along
  // the axis by `metadata.rocket_anchor` so the right point on the
  // rocket lands on the attachment point.
  if (props.rocketSpec) {
    const rocketMats = materialsForSpec(props.rocketSpec)
    builtRocket = buildRocket(props.rocketSpec, rocketMats)
    const r = builtRocket.group
    r.quaternion.copy(rocketOrientationQuat(b.metadata.rocket_axis))
    r.position.copy(b.metadata.rocket_attachment_point)

    // J-R7.21.24 — Anchor the rocket according to the launcher's
    // declared `rocket_anchor`. Replaces the J-R7.21.23b hard-coded
    // `TAIL_ANCHORED` set in this composer, which was a Rule #24
    // OCP violation (every new archetype required editing this
    // composer file alongside the builder, and missing archetypes
    // silently defaulted to `center` — which buried half the rocket
    // below the ground plane for tube/silo/canister/tower, hiding
    // the launcher mesh behind the bisected rocket silhouette).
    //
    // `buildRocket` returns a rocket whose centre sits at the local
    // origin and whose nose points along +Y. So:
    //   - `tail`   ⇒ shift by `+axis * (length / 2)` so the tail
    //                (nozzle end) lands on the attachment point and
    //                the body extends along `+axis`.
    //   - `center` ⇒ no shift; geometric centre on the attachment
    //                point. Used for aircraft pylons (mid-body
    //                clamp) and free-body (no real attachment).
    //   - `nose`   ⇒ shift by `-axis * (length / 2)` so the nose
    //                tip lands on the attachment point. No archetype
    //                uses this today; reserved for future use.
    const rocketLen = builtRocket.metadata.total_length_m
    const axisN = b.metadata.rocket_axis.clone().normalize()
    switch (b.metadata.rocket_anchor) {
      case 'tail':
        r.position.addScaledVector(axisN, rocketLen / 2)
        break
      case 'nose':
        r.position.addScaledVector(axisN, -rocketLen / 2)
        break
      case 'center':
        // Geometric centre already sits on the attachment point.
        break
    }

    // J-R7.21.17 — tag the child so `animateLauncher` can locate it
    // without scanning every group descendant. `animation_origin` preserves
    // the post-anchor position; otherwise resetLauncherAnimation would copy
    // `rocket_attachment_point` and bury tail-anchored rockets halfway into
    // rails/tubes/ground as soon as the static Attached pose is restored.
    r.userData = {
      ...(r.userData ?? {}),
      kind: 'rocket',
      animation_origin: r.position.clone(),
    }
    b.group.add(r)

    const gen = ++enhanceGen
    const rocketGroup = r
    void enhanceRocketWithParts(rocketGroup, partMaterialMap(rocketMats)).then(() => {
      if (gen !== enhanceGen || builtRocket?.group !== rocketGroup) return
    })
  }

  // J-R7.21.17 — restore canonical pose so the next animation frame
  // starts from a deterministic transform tree.
  resetLauncherAnimation(b)
  ensureRocketAboveGround(b)

  if (
    props.autoFit &&
    (!userCameraOverrideActive || lastAutoFitArchetype !== b.metadata.archetype)
  ) {
    autoFitCamera(b)
  }
  lastAutoFitArchetype = b.metadata.archetype

  // J-R7.21.23 — (re)build the contact shadow + ground plane sized
  // to the new launcher silhouette.
  rebuildContactShadow()

  // J-LPL Phase 7 reach closure (Stage 2.3 half) — load any shipped
  // launcher GLBs (hosts + slot parts) and swap them in for the
  // procedural primitives. Mirrors the Stage-4 cinema call site in
  // usePreviewCinematicVehicleScene.ts:124. Reuses the `enhanceGen`
  // counter so a fast rebuild (archetype switch) cancels a pending
  // enhancement for the old launcher group. Never throws; resolves
  // `enhanced: 0` when no GLB is reachable, leaving the procedural
  // silhouette byte-identical (Rule #20 load-or-fallback).
  const launcherGen = ++enhanceGen
  const launcherGroup = b.group
  void enhanceLauncherWithParts(
    launcherGroup,
    launcherPartMaterialMap(b.metadata.archetype),
  ).then((result) => {
    if (launcherGen !== enhanceGen || builtLauncher?.group !== launcherGroup) return
    launcherPartFallbacks.value = (result.fallbacks ?? []).map(
      ({ category, partId, reason }) => `${category}/${partId}: ${reason}`,
    )
    emit('fallbackChange', launcherPartFallbacks.value.length)
    if (launcherPartFallbacks.value.length > 0) {
      console.error(
        `[LauncherComposer] ${b.metadata.archetype} detailed assets unavailable; ` +
          `procedural fallback active: ${launcherPartFallbacks.value.join(', ')}`,
      )
    }
    if (result.enhanced > 0) {
      // The enhanced silhouette can change the contact-shadow extent
      // (e.g. host GLB widens the footprint); rebuild to match. Mirrors
      // setLauncherShadow() in the Stage-4 path.
      rebuildContactShadow()
    }
  })
}

function disposeBuilt() {
  if (!scene) return
  enhanceGen++
  launcherPartFallbacks.value = []
  emit('fallbackChange', 0)
  if (builtRocket) {
    // Remove from parent (launcher group OR scene root if we detached
    // it for the ballistic post-release phase) before disposing
    // geometries. J-PMV Phase 8D made the parent ambiguous.
    if (builtRocket.group.parent) {
      builtRocket.group.parent.remove(builtRocket.group)
    }
    disposeRocket(builtRocket.group)
    builtRocket = null
  }
  if (builtLauncher) {
    // J-LPL Phase 7 reach closure — undo any GLB enhancement BEFORE
    // disposing the procedural launcher group. `revertLauncherParts`
    // calls `disposeLauncherPart` on each enhanced module (frees its
    // own geometry + non-palette materials so GLB textures don't leak
    // across archetype switches). Safe no-op when no enhancement landed.
    revertLauncherParts(builtLauncher.group)
    scene.remove(builtLauncher.group)
    disposeLauncher(builtLauncher.group)
    builtLauncher = null
  }
  // Any in-flight detachment is now irrelevant — the next applyBuilt
  // will re-add the rocket as a launcher-group child from scratch.
  rocketDetached = false
  disposeShadowMesh()
}

function ensureRocketAboveGround(b: BuiltLauncher) {
  if (!builtRocket || SUBTERRANEAN_ROCKET_ARCHETYPES.has(b.metadata.archetype)) {
    return
  }
  b.group.updateWorldMatrix(true, true)
  // Use the full launcher group, not the rocket alone. Otherwise a
  // tilted launcher can leave its support geometry below the terrain
  // while the rocket itself already satisfies the clearance check.
  const bbox = new THREE.Box3().setFromObject(b.group)
  if (!Number.isFinite(bbox.min.y)) return
  const lift = ROCKET_GROUND_CLEARANCE_M - bbox.min.y
  if (lift > 0) {
    b.group.position.y += lift
  }
}

// ---------------------------------------------------------------------------
// J-R7.21.23 — contact shadow + ground plane helpers
// ---------------------------------------------------------------------------

/**
 * Build the soft-edge radial gradient texture used by the contact
 * shadow. Centre is `rgba(0,0,0,0.55)`, the edge is `rgba(0,0,0,0)`.
 * Mirrors `RocketComposer.buildContactShadowTexture` so the rocket
 * + launcher render in the same studio aesthetic.
 */
function buildContactShadowTexture(): THREE.CanvasTexture {
  const canvas = document.createElement('canvas')
  canvas.width = 256
  canvas.height = 256
  const ctx = canvas.getContext('2d')!
  const grad = ctx.createRadialGradient(128, 128, 0, 128, 128, 128)
  grad.addColorStop(0, 'rgba(0, 0, 0, 0.55)')
  grad.addColorStop(1, 'rgba(0, 0, 0, 0)')
  ctx.fillStyle = grad
  ctx.fillRect(0, 0, 256, 256)
  const tex = new THREE.CanvasTexture(canvas)
  tex.needsUpdate = true
  return tex
}

function disposeShadowMesh() {
  if (!shadowMesh) return
  if (shadowMesh.parent) shadowMesh.parent.remove(shadowMesh)
  shadowMesh.geometry.dispose()
  const mat = shadowMesh.material as THREE.MeshBasicMaterial
  mat.map?.dispose()
  mat.dispose()
  shadowMesh = null
}

/** (Re)create the contact-shadow plane sized to the current launcher. */
function rebuildContactShadow() {
  disposeShadowMesh()
  if (!props.contactShadow || !scene || !builtLauncher) return
  // Free body deliberately has no physical pad/rail/tube under it; drawing the
  // generic launcher contact disc here reads as a fake platform around the
  // rocket.
  if (
    builtLauncher.metadata.archetype === 'free_body' ||
    AIRBORNE_ARCHETYPES.has(builtLauncher.metadata.archetype)
  ) return
  // Size the shadow to the larger of total height / footprint so
  // ground archetypes (rail, tube) get a tight shadow and tower
  // archetypes (Falcon-9) get a footprint-spanning one.
  const m = builtLauncher.metadata
  const radius = Math.max(m.footprint_radius_m * 1.3, m.total_height_m * 0.18, 0.4)
  const geom = new THREE.CircleGeometry(radius, 64)
  const mat = new THREE.MeshBasicMaterial({
    color: 0x000000,
    transparent: true,
    opacity: 0.36,
    depthWrite: false,
    map: buildContactShadowTexture(),
  })
  shadowMesh = new THREE.Mesh(geom, mat)
  // Sit just above the world's y=0 plane so the shadow doesn't
  // z-fight with the ground plane below.
  shadowMesh.position.y = -0.005
  shadowMesh.rotation.x = -Math.PI / 2
  scene.add(shadowMesh)
}

function disposeWorldEnvironment() {
  if (worldEnv?.group.parent) worldEnv.group.parent.remove(worldEnv.group)
  if (scene && skyEnv && scene.environment === skyEnv.texture) {
    scene.environment = null
  }
  skyEnv?.dispose()
  skyEnv = null
  worldEnv?.dispose()
  worldEnv = null
  if (scene) scene.fog = null
}

function rebuildWorldEnvironment() {
  disposeWorldEnvironment()
  if (!props.groundPlane || !scene || !renderer) {
    renderer?.setClearColor(0x000000, 0)
    return
  }

  const airborne =
    props.archetype !== null && AIRBORNE_ARCHETYPES.has(props.archetype)
  worldEnv = buildWorldEnvironment({
    presentation: airborne ? 'airborne' : 'ground',
    groundColor: airborne ? 0x516174 : 0x586145,
    horizonColor: 0xb9cfe0,
    zenithColor: 0x3f79b5,
    groundRadius: LAUNCH_PREVIEW_GROUND_RADIUS_M,
    skyRadius: LAUNCH_PREVIEW_SKY_RADIUS_M,
    showGrid: !airborne,
    // The compact launcher viewport sits close to low-altitude rockets. The
    // shared world cloud cards read as huge blue discs here, so keep this
    // preview to horizon, terrain, and lighting; trajectory cinema can own
    // distant atmosphere set dressing.
    showClouds: airborne,
    showSurfaceCues: !airborne,
    cloudBanks: airborne ? 7 : 0,
    cloudAltitude: airborne ? -22 : 118,
  })
  scene.add(worldEnv.group)
  if (airborne) {
    // Presentation-only underside fill: it separates the mounted weapon and
    // load path from the carrier skin without implying a verified airframe.
    const undersideFill = new THREE.DirectionalLight(0xd9efff, 0.52)
    undersideFill.name = 'airborne-underside-fill'
    undersideFill.position.set(4, -9, 7)
    worldEnv.group.add(undersideFill)
  }
  scene.fog = new THREE.Fog(
    worldEnv.horizonColor,
    LAUNCH_PREVIEW_FOG_NEAR_M,
    LAUNCH_PREVIEW_FOG_FAR_M,
  )
  renderer.setClearColor(worldEnv.horizonColor, 1)

  const sunDirection = worldEnv.sun.position.clone().normalize()
  skyEnv = buildSkyEnvironment(renderer, {
    horizonColor: worldEnv.horizonColor,
    zenithColor: worldEnv.zenithColor,
    groundColor: worldEnv.groundColor,
    sunDirection,
  })
  scene.environment = skyEnv.texture
}

// ---------------------------------------------------------------------------
// J-R7.21.23 — camera preset tween (front / side / 3q / top / operator)
// ---------------------------------------------------------------------------

/**
 * Compute the world-space camera pose for a named preset. Distances
 * scale with `baseCameraZ` so a 1 m Javelin tube and a 70 m Falcon-9
 * tower both frame correctly without per-archetype tuning.
 */
function computePresetPose(
  preset: LauncherCameraPreset,
): { position: THREE.Vector3; target: THREE.Vector3 } {
  // J-LPL Phase 6 — preset distances + offsets now live in the pure,
  // unit-tested `launcherCamera` module (shared with Stage-4 cinema).
  return launcherPresetPose(preset, cameraTarget, baseCameraZ)
}

function startPresetTween(preset: LauncherCameraPreset) {
  if (!camera || !controls) return
  const pose = computePresetPose(preset)
  userCameraOverrideActive = true
  presetTween = {
    startTime: performance.now(),
    durationMs: PRESET_TWEEN_MS,
    fromPos: camera.position.clone(),
    toPos: pose.position,
    fromTarget: controls.target.clone(),
    toTarget: pose.target,
  }
  controls.autoRotate = false
  lastUserInputAt = performance.now()
}

/** Cubic ease-in-out — same curve `RocketComposer` uses for parity. */
function easeInOutCubic(t: number): number {
  return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2
}

function rebuild() {
  disposeBuilt()
  if (props.archetype === null) return
  try {
    applyBuiltLauncher(buildLauncher(props.archetype, props.config ?? {}))
  } catch (e) {
    // `UnknownLauncherArchetype` is the only documented throw; surface
    // it to the console but keep the scene alive so the operator can
    // pick a valid archetype without page reload.
    console.error('[LauncherComposer] buildLauncher failed:', e)
  }
}

function autoFitCamera(b: BuiltLauncher) {
  if (!camera || !canvasEl.value) return
  userCameraOverrideActive = false
  const { center, radius, size } = launcherBounds(b.group, props.inspectionMode)
  // J-LPL Phase 6 — bounding-sphere → orbit distance + three-quarter
  // pose + OrbitControls clamps, computed by the pure, unit-tested
  // `launcherCamera` module. The aspect is fed so the silhouette fits
  // on the tighter screen axis (portrait viewports bind horizontally).
  const frame = AIRBORNE_ARCHETYPES.has(b.metadata.archetype)
    ? frameLauncherInspection({
        archetype: b.metadata.archetype,
        size,
        center,
        fovDeg: camera.fov,
        aspect: camera.aspect,
      })
    : props.inspectionMode
      ? frameLauncherInspection({
          archetype: b.metadata.archetype,
          size,
          center,
          fovDeg: camera.fov,
          aspect: camera.aspect,
        })
      : frameLauncher({
          radius,
          center,
          fovDeg: camera.fov,
          aspect: camera.aspect,
        })
  baseCameraZ = frame.distance
  cameraTarget = frame.target
  // J-LAUNCH-PREVIEW-CAMERA-FOLLOW — remember the launcher-framing
  // maxDistance so the follow logic can expand it post-release without
  // losing the canonical zoom clamp on reset.
  baseMaxDistance = frame.maxDistance

  camera.position.copy(frame.position)
  camera.lookAt(cameraTarget)

  if (controls) {
    controls.minDistance = frame.minDistance
    controls.maxDistance = frame.maxDistance
    controls.target.copy(cameraTarget)
    controls.update()
  }
}

/**
 * J-LAUNCH-PREVIEW-CAMERA-FOLLOW — keep the released rocket in frame.
 *
 * Why: post-release the rocket flies hundreds of metres in seconds (the
 * scene is in metres, not the cinematic 1/500). `autoFitCamera` only
 * fires once per archetype rebuild and frames the launcher silhouette
 * (~tens of metres), so without follow the rocket leaves the viewport
 * in the first second after Play and operators conclude "nothing
 * happens" — the J-LAUNCH-PREVIEW-UNIFY-PLAY twin gap.
 *
 * How:
 *   * Detached & idle → lerp `controls.target` AND the camera position
 *     toward a compact chase pose around the rocket. The old target-only
 *     follow preserved the launcher-era camera position, so the rocket
 *     quickly became a tiny far-plane/sky-dome casualty while charts
 *     continued to move.
 *   * Attached & idle → gently relax target back toward the autoFit
 *     launcher centre + relax the maxDistance clamp toward
 *     `baseMaxDistance`. The next Reset → Play cycle starts framed.
 *   * User active (orbit/pan within `CAMERA_FOLLOW_USER_IDLE_MS`) → no-op,
 *     so a deliberate pan is never overwritten mid-gesture.
 */
function followBallisticFrame(): void {
  if (!camera || !controls) return
  if (userCameraOverrideActive) return
  const userIsActive =
    performance.now() - lastUserInputAt < CAMERA_FOLLOW_USER_IDLE_MS
  if (userIsActive) return

  if (rocketDetached && builtRocket) {
    builtRocket.group.getWorldPosition(rocketFollowTarget)
    const rocketLen = Math.max(0.25, builtRocket.metadata.total_length_m)
    const chaseDistance = THREE.MathUtils.clamp(
      Math.max(baseCameraZ, rocketLen * 8, CAMERA_FOLLOW_CHASE_MIN_M),
      CAMERA_FOLLOW_CHASE_MIN_M,
      CAMERA_FOLLOW_CHASE_MAX_M,
    )
    launcherCinemaCameraConfig.chaseDistance = chaseDistance
    launcherCinemaCameraConfig.chaseHeight = Math.max(
      rocketLen * 1.2,
      chaseDistance * 0.38,
    )
    rocketFollowForward
      .set(0, 1, 0)
      .applyQuaternion(builtRocket.group.quaternion)
      .normalize()
    controls.target.lerp(rocketFollowTarget, CAMERA_FOLLOW_LERP)
    // Use the same camera law as the post-GNC Cinema replay. The launcher
    // scene stays in real metres (not Cinema's adaptive scale), so only the
    // config distances are re-scaled to the current rocket/body size.
    applyCameraMode(
      camera,
      { position: controls.target, forward: rocketFollowForward },
      'chase',
      performance.now() / 1_000,
      launcherCinemaCameraConfig,
      CAMERA_FOLLOW_LERP,
    )
    // Expand max-distance with altitude so a 440 m climb is reachable
    // by zoom-out. The hysteresis (1.5× headroom) avoids re-clamping
    // every frame as the rocket climbs.
    const desiredMax = Math.max(
      controls.target.length() + CAMERA_FOLLOW_DISTANCE_PAD_M,
      chaseDistance * 4,
    )
    if (controls.maxDistance < desiredMax) {
      controls.maxDistance = desiredMax * 1.5
    }
    return
  }

  // Reattached / pre-release — relax target + zoom clamp back to the
  // canonical launcher framing so a subsequent Play begins from a
  // composed viewport.
  controls.target.lerp(cameraTarget, CAMERA_FOLLOW_LERP * 0.5)
  if (baseMaxDistance > 0 && controls.maxDistance > baseMaxDistance) {
    controls.maxDistance = Math.max(
      baseMaxDistance,
      controls.maxDistance * 0.95,
    )
  }
}

// ---------------------------------------------------------------------------
// Render loop
// ---------------------------------------------------------------------------

function resize() {
  if (!renderer || !camera || !canvasEl.value) return
  const parent = canvasEl.value.parentElement
  if (!parent) return
  const w = parent.clientWidth
  const h = parent.clientHeight
  if (w === 0 || h === 0) return
  const nextAspect = w / h
  const aspectChanged = Math.abs(camera.aspect - nextAspect) > 1e-6
  renderer.setSize(w, h, false)
  builtComposer?.setSize(w, h)
  camera.aspect = nextAspect
  camera.updateProjectionMatrix()
  // Framing distance depends on horizontal FOV, which depends on aspect.
  // Refit after a real responsive-size change; otherwise the camera keeps
  // the distance solved for the previous viewport and the aircraft shrinks
  // dramatically when the rail changes from square to landscape.
  if (
    aspectChanged &&
    builtLauncher &&
    props.autoFit &&
    !userCameraOverrideActive
  ) {
    autoFitCamera(builtLauncher)
  }
}

/**
 * J-PMV Phase 8D — reparent the rocket back to the launcher group and
 * restore the canonical Attached pose recorded in `animation_origin`
 * (set by `applyBuiltLauncher` once the rocket has been placed at the
 * launcher's attachment point + rocket-axis quaternion + anchor shift).
 *
 * Idempotent: a no-op when the rocket is already attached, so it is
 * safe to call from both the post-release → pre-release transition AND
 * the source-detached cleanup path inside `applyBallisticPoseFrame`.
 */
function reattachRocketToLauncher(): void {
  if (!rocketDetached || !builtRocket || !builtLauncher) return
  // The detach branch left the rocket parented to the scene root with a
  // world-space transform; move it back into the launcher group, then
  // restore the local pose captured at `applyBuiltLauncher` time.
  if (builtRocket.group.parent) {
    builtRocket.group.parent.remove(builtRocket.group)
  }
  builtLauncher.group.add(builtRocket.group)
  const origin = builtRocket.group.userData?.animation_origin as
    | THREE.Vector3
    | undefined
  if (origin) {
    builtRocket.group.position.copy(origin)
  } else {
    // Defensive fallback — recompute from launcher metadata so the
    // rocket lands on the attachment point if `userData` was clobbered.
    builtRocket.group.position.copy(builtLauncher.metadata.rocket_attachment_point)
  }
  builtRocket.group.quaternion.copy(
    rocketOrientationQuat(builtLauncher.metadata.rocket_axis),
  )
  rocketDetached = false
}

function keepDetachedRocketAboveGround(): void {
  if (!builtRocket) return
  // A post-impact ballistic sample can continue below y=0 while the
  // charts remain perfectly valid. The compact 3D preview should not
  // hide the mesh under an opaque ground plane; clamp the visual body to
  // the terrain surface and let the Altitude chart report the true
  // negative value.
  builtRocket.group.updateWorldMatrix(true, true)
  const bbox = new THREE.Box3().setFromObject(builtRocket.group)
  if (!Number.isFinite(bbox.min.y)) return
  const lift = ROCKET_GROUND_CLEARANCE_M - bbox.min.y
  if (lift > 0) {
    builtRocket.group.position.y += lift
    builtRocket.group.updateWorldMatrix(true, true)
  }
}

/**
 * J-PMV Phase 8D — drive the rocket's world pose from the ballistic
 * source's `tickAt(t)` after release, while keeping the launcher group
 * free to animate (rail elevate / lid open / TEL erect) independently.
 *
 * Branches:
 *   1. `ballisticPose == null` ⇒ no source attached. Make sure the
 *      rocket is back inside the launcher group (in case the operator
 *      removed the source while detached) and exit.
 *   2. `released == false` ⇒ pre-release. The lifecycle animation owns
 *      the rocket transform; reattach if we'd previously detached.
 *   3. `released == true`  ⇒ post-release. Detach (once), then apply the
 *      full simulator-published NED displacement relative to the visible
 *      release point. Scene mapping is [N, E, D] → [x=N, y=-D, z=E].
 *      No launcher-axis projection is permitted after release because it
 *      would erase lateral dispersion, gravity curvature and tip-off.
 */
function applyBallisticPoseFrame(): void {
  if (!scene || !builtRocket) return
  const pose = props.ballisticPose
  if (pose === null || pose === undefined || !pose.released) {
    // No source attached, or pre-release: the rocket stays parented to
    // the launcher group (lifecycle animation owns its transform).
    reattachRocketToLauncher()
    writeRocketProbe()
    return
  }
  // Post-release: detach (idempotent) so the rocket no longer inherits
  // the launcher group's transform.
  if (!rocketDetached) {
    captureLauncherReleaseFrame()
    rocketReleasePosNed[0] = pose.pos_ned[0]
    rocketReleasePosNed[1] = pose.pos_ned[1]
    rocketReleasePosNed[2] = pose.pos_ned[2]
    scene.attach(builtRocket.group)
    rocketDetached = true
  }
  // Every archetype follows the same full 6-DoF trajectory after release.
  // The release-relative origin preserves visual continuity at the launcher
  // mouth without projecting the real motion onto a decorative axis.
  applyTrajectoryRelativeReleasePose(pose)
  // Free-body launches release at t=0, and post-impact samples may keep
  // integrating below terrain. In both cases the datum is not a safe
  // visible mesh centre, so keep the 3D body above the ground plane; the
  // charts still show the true source altitude.
  keepDetachedRocketAboveGround()
  writeRocketProbe()
}

/**
 * J-PMV Phase 8 (visual-regression closure) — mirror the rocket group's
 * genuine world position + detach flag onto the root element's dataset.
 *
 * This is the inspection hook the Stage 2.3 ballistic-motion e2e
 * (`web/e2e/preview_multiview_ballistic.spec.ts`) reads to assert the
 * mesh actually moves after release — without pixel screenshots of a
 * non-deterministic WebGL scene. It reflects real scene state (Rule
 * #36): `getWorldPosition` reads the live transform, so a regression
 * that stopped driving the rocket would freeze the value and fail the
 * gate.
 */
function writeRocketProbe(): void {
  const el = rootEl.value
  if (!el) return
  if (!builtRocket) {
    delete el.dataset.rocketWorld
    delete el.dataset.rocketDetached
    return
  }
  builtRocket.group.getWorldPosition(rocketProbeWorld)
  el.dataset.rocketWorld = [
    rocketProbeWorld.x.toFixed(3),
    rocketProbeWorld.y.toFixed(3),
    rocketProbeWorld.z.toFixed(3),
  ].join(',')
  el.dataset.rocketDetached = rocketDetached ? 'true' : 'false'
}

function tick() {
  raf = requestAnimationFrame(tick)
  if (!renderer || !scene || !camera) return
  if (!visible) {
    renderAuto()
    return
  }

  // J-R7.21.17 — drive the per-frame lifecycle animation when the
  // scrubber is active. `lifecyclePosition_s` of `null` means the
  // operator has not engaged the scrubber, so the launcher renders
  // in its canonical Attached pose (no animation overhead).
  if (builtLauncher && props.lifecyclePosition_s !== null) {
    const ls = computeLifecycleState(
      props.lifecyclePosition_s,
      props.lifecycleDuration_s,
      phasesForArchetype(props.archetype),
    )
    // Reset first so each frame starts from the canonical pose; the
    // animator then mutates the transform tree to the target alpha.
    // This makes the animation idempotent (same alpha → same scene
    // state) which the J-R7.21.21 4-axis parity test will rely on.
    resetLauncherAnimation(builtLauncher)
    animateLauncher(builtLauncher, ls)
  }

  // J-PMV Phase 8D — drive the rocket from the ballistic source AFTER
  // the launcher lifecycle pose for this frame is applied. The release
  // capture must see the same launcher attitude the operator sees;
  // capturing first and animating second makes the post-release rocket
  // point one way while the tube/rail points another.
  applyBallisticPoseFrame()
  // J-LAUNCH-PREVIEW-CAMERA-FOLLOW — keep the rocket framed post-release.
  // Runs after applyBallisticPoseFrame so the world transform we read
  // is the up-to-date pose for this frame.
  followBallisticFrame()

  // J-R7.21.23 — advance the camera preset tween (if any). Once
  // complete the tween nulls itself and OrbitControls regains parity.
  if (presetTween && camera && controls) {
    const elapsed = performance.now() - presetTween.startTime
    const progress = Math.min(1, elapsed / presetTween.durationMs)
    const eased = easeInOutCubic(progress)
    camera.position.lerpVectors(presetTween.fromPos, presetTween.toPos, eased)
    controls.target.lerpVectors(presetTween.fromTarget, presetTween.toTarget, eased)
    camera.lookAt(controls.target)
    if (progress >= 1) presetTween = null
  }

  if (props.interactive && controls) {
    if (
      props.idleAutoRotate &&
      presetTween === null &&
      !userCameraOverrideActive
    ) {
      const idleFor = performance.now() - lastUserInputAt
      controls.autoRotate = idleFor >= IDLE_MS_BEFORE_AUTO_ROTATE
    } else {
      controls.autoRotate = false
    }
    controls.update()
  }
  renderAuto()
}

/**
 * Render either through the post-FX composer (bloom + ACES) or
 * directly through the renderer when the composer is unavailable
 * (low-quality preset, WebGL context loss recovery, etc.).
 */
function renderAuto() {
  if (!renderer || !scene || !camera) return
  if (builtComposer) {
    builtComposer.composer.render()
  } else {
    renderer.render(scene, camera)
  }
}

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------

onMounted(() => {
  if (!canvasEl.value) return
  scene = new THREE.Scene()

  camera = new THREE.PerspectiveCamera(
    32,
    1,
    0.05,
    LAUNCH_PREVIEW_CAMERA_FAR_M,
  )
  camera.position.set(baseCameraZ * 0.5, 1.0, baseCameraZ * 0.85)
  camera.lookAt(0, 0, 0)

  try {
    renderer = new THREE.WebGLRenderer({
      canvas: canvasEl.value,
      antialias: true,
      alpha: true,
      powerPreference: 'default',
    })
  } catch (e) {
    console.error('[LauncherComposer] WebGL context creation failed:', e)
    return
  }

  renderer.setClearColor(0x000000, 0)
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1))
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = 1.05

  rebuildWorldEnvironment()

  // Three-point + cyan rim — retained as a subtle modeling-light layer on
  // top of the outdoor sun/sky environment so hard-surface launcher detail
  // remains readable in the compact right rail.
  scene.add(new THREE.AmbientLight(0x6e7a8f, 0.2))
  const key = new THREE.DirectionalLight(0xffffff, 0.65)
  key.position.set(6, 8, 10)
  scene.add(key)
  const fill = new THREE.DirectionalLight(0xb0c4de, 0.28)
  fill.position.set(-6, 4, 6)
  scene.add(fill)
  const rim = new THREE.DirectionalLight(0x4fb8d6, 0.38)
  rim.position.set(-4, -2, -6)
  scene.add(rim)

  if (props.interactive) {
    controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.enableZoom = true
    controls.enablePan = true
    controls.minPolarAngle = 0
    controls.maxPolarAngle = Math.PI
    controls.autoRotateSpeed = 0.4
    controls.rotateSpeed = 0.9
    controls.zoomSpeed = 0.8
    controls.addEventListener('start', () => {
      lastUserInputAt = performance.now()
      userCameraOverrideActive = true
      presetTween = null
      if (controls) controls.autoRotate = false
    })
    controls.addEventListener('end', () => {
      lastUserInputAt = performance.now()
    })
    lastUserInputAt = performance.now()
  }

  resize()
  // `autoFitCamera()` consumes camera.aspect. Size the renderer/camera first
  // so the initial frame is solved for the real 16:10 rail, not aspect=1.
  rebuild()

  // J-R7.21.23 — wire the post-FX composer (bloom + ACES) gated by
  // the user's quality preset. `bloom={false}` downgrades to 'medium'
  // (no bloom) so the operator opt-out wins over the auto-detect.
  rebuildPostFx()

  resizeObs = new ResizeObserver(resize)
  if (canvasEl.value.parentElement) resizeObs.observe(canvasEl.value.parentElement)

  intersectionObs = new IntersectionObserver(
    (entries) => {
      for (const e of entries) visible = e.isIntersecting
    },
    { threshold: 0.05 },
  )
  intersectionObs.observe(canvasEl.value)

  raf = requestAnimationFrame(tick)
})

onBeforeUnmount(() => {
  cancelAnimationFrame(raf)
  resizeObs?.disconnect()
  intersectionObs?.disconnect()
  controls?.dispose()
  controls = null
  presetTween = null
  disposeBuilt()
  builtComposer?.dispose()
  builtComposer = null
  disposeWorldEnvironment()
  if (renderer) {
    renderer.dispose()
    renderer.forceContextLoss()
    renderer = null
  }
  scene = null
  camera = null
})

// ── Reactive rebuilds — archetype, config, or rocketSpec change ─────
watch(
  buildKey,
  () => {
    if (!scene) return // mount hasn't run yet
    rebuildWorldEnvironment()
    rebuild()
  },
)

// Compatibility authority can change after the launcher already mounted.
// Reframe the existing procedural group when the surface switches between
// live flight and static reference inspection; never steal a camera the
// operator has manually moved.
watch(
  () => props.inspectionMode,
  () => {
    if (
      !camera ||
      !builtLauncher ||
      !props.autoFit ||
      userCameraOverrideActive
    ) {
      return
    }
    autoFitCamera(builtLauncher)
  },
)

// J-R7.21.23 — rebuild the post-FX composer when the user's quality
// preset changes (settings panel) or when the `bloom` prop flips.
watch(
  [() => settings.quality.value, () => props.bloom],
  () => {
    if (!renderer) return
    rebuildPostFx()
  },
)

// J-R7.21.23 — toggle the contact shadow / ground plane on demand.
watch(() => props.contactShadow, () => rebuildContactShadow())
watch(() => props.groundPlane, () => rebuildWorldEnvironment())

// J-R7.21.23 — react to camera preset changes by tweening the camera.
watch(
  () => props.cameraPreset,
  (next) => {
    if (next) startPresetTween(next)
  },
)

/**
 * (Re)build the post-FX composer for the current quality preset.
 * Mirrors the `RocketComposer.rebuildComposer` pattern so the two
 * studios share a single composer factory + quality matrix.
 */
function rebuildPostFx() {
  if (!renderer || !scene || !camera || !canvasEl.value) return
  builtComposer?.dispose()
  builtComposer = null
  // `bloom={false}` opts out by downgrading to 'medium' (no bloom).
  const q = props.bloom === false
    ? (settings.quality.value === 'low' ? 'low' : 'medium')
    : settings.quality.value
  // 'low' uses bare RenderPass through the renderer — no composer.
  if (q === 'low') return
  const parent = canvasEl.value.parentElement
  if (!parent) return
  const w = parent.clientWidth
  const h = parent.clientHeight
  if (w === 0 || h === 0) return
  try {
    builtComposer = buildComposer({
      scene, camera, renderer,
      width: w, height: h,
      quality: q,
      bloomStrength: 0.36,
      bloomThreshold: 0.88,
    })
  } catch (e) {
    // Bloom failures must not block the scene — fall back to direct
    // renderer.render.
    console.warn('[LauncherComposer] post-FX setup failed:', e)
    builtComposer = null
  }
}

defineExpose({
  /** True when WebGL initialised successfully. */
  isReady: () => renderer !== null,
  /** True when OrbitControls is currently active. */
  isInteractive: () => props.interactive === true && controls !== null,
  /** Latest built-launcher metadata, or null when nothing is mounted. */
  getMetadata: () => builtLauncher?.metadata ?? null,
  getWorldMatrix: () => {
    if (!builtLauncher) return new THREE.Matrix4()
    builtLauncher.group.updateWorldMatrix(true, false)
    return builtLauncher.group.matrixWorld.clone()
  },
  getWorldOffset: () => builtLauncher?.group.position.clone() ?? new THREE.Vector3(0, 0, 0),
  getCamera: () => camera,
  getScene: () => scene,
  getRenderer: () => renderer,
})
</script>

<template>
  <div
    ref="rootEl"
    class="relative h-full w-full"
    data-testid="launcher-composer"
    :data-launcher-part-fallback-count="launcherPartFallbacks.length"
  >
    <canvas
      ref="canvasEl"
      class="h-full w-full"
      data-testid="launcher-composer-canvas"
    />
    <div
      v-if="archetype && AIRBORNE_ARCHETYPES.has(archetype)"
      class="pointer-events-none absolute bottom-3 left-3 border border-cyan-400/25 bg-black/55 px-2 py-1 font-mono text-[9px] uppercase tracking-[0.14em] text-cyan-100/75"
      data-testid="representative-carrier-label"
    >
      Representative carrier aircraft
    </div>
    <!--
      Empty-state hint — shows when the operator has not yet picked an
      archetype. The picker on Page 2.3 sits above this viewport, so
      the hint nudges them to click a card. Hidden once an archetype is
      chosen and `buildLauncher` returns a group.
    -->
    <div
      v-if="archetype === null"
      class="pointer-events-none absolute inset-0 grid place-items-center text-2xs text-text-muted"
      data-testid="launcher-composer-empty"
    >
      Pick a launcher archetype above to preview it here.
    </div>
  </div>
</template>
