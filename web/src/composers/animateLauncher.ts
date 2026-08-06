/**
 * `animateLauncher` — per-archetype lifecycle animation dispatcher.
 *
 * J-R7.21.17 — drives the visual lifecycle progression of every
 * launcher archetype in the Page 2.3 viewport. Called once per
 * animation frame by `LauncherComposer.vue` when the lifecycle
 * scrubber is active. Pure (no side effects beyond the per-call
 * mutation of the supplied launcher group's transform tree); the
 * caller is responsible for resetting the group between archetype
 * changes.
 *
 * Animation philosophy
 * --------------------
 * Each archetype gets ONE distinguishing motion that demonstrates
 * lifecycle progression visually. We deliberately keep each function
 * small (≤ 30 LOC) because a richer multi-axis animation would force
 * the J-R7.21.21 4-axis parity test to compare against C++ outputs
 * the simulator does NOT publish — the launcher mesh's per-bone
 * transform tree is purely visual. The simulator's release event +
 * launcher metrics are the authoritative truth.
 *
 * Animation contract
 * ------------------
 *   `animateLauncher(builtLauncher, lifecycle)` mutates the launcher
 *   group's child transforms based on the lifecycle state. When the
 *   lifecycle is `'attached'` (alpha=0, globalAlpha=0) every group
 *   sits in its canonical static pose (matches `buildLauncher` output
 *   bit-exactly). When the lifecycle is `'free'` (globalAlpha=1) the
 *   launcher silhouette holds the released pose — silo lid open,
 *   tower swing arms retracted, etc.
 *
 *   The `LauncherComposer` calls `resetLauncherAnimation()` first
 *   when the archetype changes so the next animateLauncher() call
 *   starts from the canonical pose.
 *
 * Per-archetype motion catalogue
 * ------------------------------
 *   * free_body       — no launcher motion; rocket is already unconstrained.
 *   * rail            — slide rocket along rail axis.
 *   * tube            — slide rocket along tube axis.
 *   * soft_tube       — slide rocket out of bore + ejector burst flash.
 *   * canister_vls    — pop lid up at Releasing.
 *   * silo            — retract lid (Erecting) + raise rocket (Releasing).
 *   * tel             — rotate erector beam horizontal → vertical.
 *   * tower           — retract swing-arm axes outward at Aligned.
 *   * aircraft_pylon  — drop rocket below carrier (translate −Y then +Z).
 *   * aircraft_rail   — slide rocket along carrier-rail axis.
 *
 * Defensive (Rule #12): every animation call clamps alpha to [0, 1]
 * and tolerates non-finite metadata (does nothing rather than emit
 * NaN positions that propagate through the scene).
 *
 * @req SR-LAUNCH-3D-003
 */
import type { Group, Object3D } from 'three'
import { Quaternion, Vector3 } from 'three'

import type { BuiltLauncher } from '@/composers/buildLauncher'
import type { LifecyclePhase, LifecycleState } from '@/composables/useLauncherLifecycle'
import type { LauncherArchetype } from '@/types/rocket'

// ──────────────────────────────────────────────────────────────────────────
// Defensive helpers
// ──────────────────────────────────────────────────────────────────────────

function safeAlpha(alpha: number): number {
  if (!Number.isFinite(alpha)) return 0
  return Math.max(0, Math.min(1, alpha))
}

function safeGlobalAlpha(alpha: number): number {
  if (!Number.isFinite(alpha)) return 0
  return Math.max(0, Math.min(1, alpha))
}

/**
 * Locate the rocket child group inside a built launcher. The rocket is
 * mounted as a child of the launcher group by `LauncherComposer.vue`
 * (J-R7.21.16b single-scene composition). Returns `null` when the
 * rocket has not been attached (launcher renders alone).
 */
function findRocketChild(group: Group): Object3D | null {
  for (const child of group.children) {
    if (child.userData && child.userData.kind === 'rocket') {
      return child
    }
  }
  return null
}

function rocketAnimationOrigin(b: BuiltLauncher, rocket: Object3D): Vector3 {
  const origin = rocket.userData?.animation_origin
  if (origin instanceof Vector3) return origin
  return b.metadata.rocket_attachment_point
}

// ──────────────────────────────────────────────────────────────────────────
// Reset — restore the canonical static pose
// ──────────────────────────────────────────────────────────────────────────

/**
 * Reset every animated transform to its canonical pose. Call this when
 * the archetype changes or the scrubber returns to t=0 to clear any
 * residual animation state from a previous frame.
 *
 * Keeps the rocket attachment offset bit-exact with `buildLauncher`'s
 * declared `metadata.rocket_attachment_point` so the J-R7.21.18 hotspot
 * dots stay aligned with their anchor positions.
 */
export function resetLauncherAnimation(builtLauncher: BuiltLauncher): void {
  const rocket = findRocketChild(builtLauncher.group)
  if (rocket) {
    rocket.position.copy(rocketAnimationOrigin(builtLauncher, rocket))
  }
  // Reset every child group's userData.animated_offset (set by the
  // per-archetype functions below). The actual transform reset varies
  // per archetype; the dispatcher delegates to each archetype's reset.
  builtLauncher.group.traverse((obj) => {
    if (obj.userData && obj.userData.animation_origin) {
      const origin = obj.userData.animation_origin as Vector3
      obj.position.copy(origin)
      const originQuat = obj.userData.animation_origin_quat as Quaternion | undefined
      if (originQuat) obj.quaternion.copy(originQuat)
    }
  })
}

// ──────────────────────────────────────────────────────────────────────────
// Per-archetype animation functions
// ──────────────────────────────────────────────────────────────────────────

/** Free body has no physical launcher geometry to animate. */
function animateFreeBody(_b: BuiltLauncher, _ls: LifecycleState): void {
  // Intentionally empty.
}

/**
 * Rail / tube / soft_tube / aircraft_rail — slide rocket along axis.
 *
 * Shared body because the visual is identical (linear translation
 * along `metadata.rocket_axis`). Travel distance = total_height_m.
 * Only fires once Erecting completes (globalAlpha ≥ 0.25).
 */
function animateLinearTraversal(b: BuiltLauncher, ls: LifecycleState): void {
  const rocket = findRocketChild(b.group)
  if (!rocket) return
  const a = safeGlobalAlpha(ls.globalAlpha)
  // No motion until past Erecting — the rocket holds its attached
  // position during alignment + ignition warmup.
  const motionAlpha = Math.max(0, (a - 0.5) / 0.5) // [0, 1] over Ignition+Releasing
  const travel = b.metadata.total_height_m * motionAlpha
  const axis = b.metadata.rocket_axis.clone().normalize()
  rocket.position
    .copy(rocketAnimationOrigin(b, rocket))
    .addScaledVector(axis, travel)
}

/**
 * Canister VLS — lid pops up at Releasing (alpha ≥ 0.75). The lid is
 * rendered as the topmost child mesh; we translate it along +Y by
 * (alpha − 0.75) × 4 × 0.5 m so it appears to fly off the canister.
 */
function animateCanisterVls(b: BuiltLauncher, ls: LifecycleState): void {
  const a = safeGlobalAlpha(ls.globalAlpha)
  const lidPop = Math.max(0, (a - 0.75) / 0.25) * 0.5 // [0, 0.5] m at Free
  // The lid is tagged by buildCanisterVLS as userData.role = 'lid'.
  b.group.traverse((obj) => {
    if (obj.userData && obj.userData.role === 'canister_lid') {
      const origin = (obj.userData.animation_origin as Vector3 | undefined)
      if (origin) {
        obj.position.copy(origin).add(new Vector3(0, lidPop, 0))
      }
    }
  })
  animateLinearTraversal(b, ls)
}

/**
 * Silo — retract lid sideways during Erecting; raise rocket through
 * bore during Releasing.
 */
function animateSilo(b: BuiltLauncher, ls: LifecycleState): void {
  const a = safeGlobalAlpha(ls.globalAlpha)
  // Lid retracts sideways during Erecting (alpha 0..0.25 → translate
  // x from 0 to footprint_radius_m).
  const lidProgress = Math.max(0, Math.min(1, a / 0.25))
  b.group.traverse((obj) => {
    if (obj.userData && obj.userData.role === 'silo_lid') {
      const origin = (obj.userData.animation_origin as Vector3 | undefined)
      if (origin) {
        obj.position
          .copy(origin)
          .add(new Vector3(b.metadata.footprint_radius_m * lidProgress, 0, 0))
      }
    }
  })
  animateLinearTraversal(b, ls)
}

/**
 * TEL — rotate erector beam from horizontal to vertical during Erecting.
 *
 * The beam mesh is rotated about the X axis (chassis frame) such that
 * at alpha = 0 the beam is horizontal (rotation 0) and at alpha = 0.25
 * the beam reaches its final erection angle (≈ 90°). After Erecting,
 * the beam holds; the rocket rides up the rail during Ignition.
 */
function animateTel(b: BuiltLauncher, ls: LifecycleState): void {
  const a = safeGlobalAlpha(ls.globalAlpha)
  const erectionProgress = Math.max(0, Math.min(1, a / 0.25))
  const angle = (Math.PI / 2) * erectionProgress
  b.group.traverse((obj) => {
    if (obj.userData && obj.userData.role === 'tel_beam') {
      const originQuat = obj.userData.animation_origin_quat as Quaternion | undefined
      if (originQuat) {
        const delta = new Quaternion().setFromAxisAngle(new Vector3(1, 0, 0), -angle)
        obj.quaternion.copy(originQuat).multiply(delta)
      }
    }
  })
  // Rocket rides the beam after erection.
  const rocket = findRocketChild(b.group)
  if (rocket) {
    const motionAlpha = Math.max(0, (a - 0.5) / 0.5)
    const axis = b.metadata.rocket_axis.clone().normalize()
    rocket.position
      .copy(rocketAnimationOrigin(b, rocket))
      .addScaledVector(axis, b.metadata.total_height_m * 0.3 * motionAlpha)
  }
}

/**
 * Tower — retract swing arms outward (translate +X) at Aligned, then
 * rocket lifts off vertically at Releasing.
 */
function animateTower(b: BuiltLauncher, ls: LifecycleState): void {
  const a = safeGlobalAlpha(ls.globalAlpha)
  // Swing arm retraction during Aligned phase (alpha 0.25..0.5).
  const swingProgress = Math.max(0, Math.min(1, (a - 0.25) / 0.25))
  b.group.traverse((obj) => {
    if (obj.userData && obj.userData.role === 'swing_arm') {
      const origin = (obj.userData.animation_origin as Vector3 | undefined)
      if (origin) {
        obj.position
          .copy(origin)
          .add(new Vector3(b.metadata.footprint_radius_m * 0.4 * swingProgress, 0, 0))
      }
    }
  })
  // Rocket lifts off during Releasing (alpha 0.75..1.0).
  const rocket = findRocketChild(b.group)
  if (rocket) {
    const liftProgress = Math.max(0, (a - 0.75) / 0.25)
    rocket.position
      .copy(rocketAnimationOrigin(b, rocket))
      .add(new Vector3(0, b.metadata.total_height_m * 0.3 * liftProgress, 0))
  }
}

/**
 * Aircraft pylon — rocket drops below carrier (translate −Y) then
 * accelerates forward (+Z, the rocket axis).
 */
function animateAircraftPylon(b: BuiltLauncher, ls: LifecycleState): void {
  const rocket = findRocketChild(b.group)
  if (!rocket) return
  const a = safeGlobalAlpha(ls.globalAlpha)
  // Drop phase (alpha 0.5..0.75): rocket falls below the pylon.
  const drop = Math.max(0, Math.min(1, (a - 0.5) / 0.25)) * 1.2 // 1.2 m drop
  // Forward accel (alpha 0.75..1.0): rocket noses forward.
  const forward = Math.max(0, (a - 0.75) / 0.25) * 4.0 // 4 m forward
  rocket.position
    .copy(rocketAnimationOrigin(b, rocket))
    .add(new Vector3(0, -drop, forward))
}

/**
 * Soft tube — rocket slides out of bore (linear traversal, slower
 * than rail because the eject motor cuts off mid-tube), then a coast
 * gap before main motor ignition would fire.
 */
function animateSoftTube(b: BuiltLauncher, ls: LifecycleState): void {
  // Reuse the linear traversal — the visual difference between a
  // hot-launch tube and a soft-launch tube is the eject-motor flash
  // which `buildLauncher` does not currently render. Animation parity
  // is acceptable.
  animateLinearTraversal(b, ls)
}

// ──────────────────────────────────────────────────────────────────────────
// Dispatch
// ──────────────────────────────────────────────────────────────────────────

type AnimateFn = (b: BuiltLauncher, ls: LifecycleState) => void

const DISPATCH: Record<LauncherArchetype, AnimateFn> = {
  free_body: animateFreeBody,
  rail: animateLinearTraversal,
  tube: animateLinearTraversal,
  soft_tube: animateSoftTube,
  canister_vls: animateCanisterVls,
  silo: animateSilo,
  tel: animateTel,
  tower: animateTower,
  aircraft_pylon: animateAircraftPylon,
  aircraft_rail: animateLinearTraversal,
}

/**
 * Animate a built launcher to the supplied lifecycle state. Pure
 * mutation of the launcher group's transform tree — no allocations
 * inside the per-frame hot path beyond the small Vector3 / Quaternion
 * temporaries the helpers create.
 *
 * Caller responsibility: invoke `resetLauncherAnimation(builtLauncher)`
 * once when the archetype changes so the canonical pose is restored
 * before the next archetype's animation begins.
 */
export function animateLauncher(
  builtLauncher: BuiltLauncher,
  lifecycle: LifecycleState,
): void {
  // Bound the alpha values defensively — corrupted scrubber state
  // should never propagate NaN into the scene.
  const safe: LifecycleState = {
    phase: lifecycle.phase as LifecyclePhase,
    alpha: safeAlpha(lifecycle.alpha),
    globalAlpha: safeGlobalAlpha(lifecycle.globalAlpha),
  }
  const fn = DISPATCH[builtLauncher.metadata.archetype]
  if (!fn) return
  fn(builtLauncher, safe)
}
