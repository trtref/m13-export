// SPDX-License-Identifier: Apache-2.0
// web/src/composers/buildTargetPoseForRun.ts
//
// J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE (2026-06-08) — shared composer
// extracted from `useSimStore.startMockRun` (lines 1520-1572 pre-fix).
//
// Founding incident: the GNC Live Comparison Lab (`GncFlowView`,
// J-GNC-LIVE-LAB.2.A) shipped a parallel `buildCurrentRequest` that
// forwards `seeker_override` from `useGncStore` but NEVER builds
// `target_pose` from `useSimulationScenarioStore`. The server validator
// `RunRequest._seeker_requires_target` (`schemas.py:4944-4955`) then
// rejects every live re-run with HTTP 422 the moment the operator
// enables the seeker on Page 3.3b.
//
// Why a shared composer (Rule #23): the 60-line mission→target_pose
// + seeker-fail-safe block lived inline in `useSimStore` since
// J-R7.55. When the new Flow View was authored that contract walked
// out of the room with the original code — a textbook copy-loss
// failure mode. The composer pulls the contract into one file so
// every future run-wire consumer (Live Lab, MC panel, fault
// injection panel, scenario replay, …) imports the SAME pair.
//
// What the composer guarantees:
//
//   1. The Mission store is the only engagement-target authority:
//      catalog-native `targetPose` or the target authored on Stage 2.4/2.5.
//      Historical vehicle/component target fields are intentionally ignored.
//
//   2. Seeker fail-safe: when no target survives, the seeker override
//      is silently dropped (returned as `null`) so the client never
//      emits a `seeker_override + null target_pose` pair the server's
//      `_seeker_requires_target` validator would 422 on. The
//      `target_pose` itself stays decoupled — a target with no seeker
//      is a valid closed-loop guidance run (J-R7.37.3).
//
//   3. Pure function: no store reads, no side effects, deterministic.
//      Callers pass plain inputs; mounting the helper outside of a
//      Vue/Pinia context (in unit tests, Web Workers, future SSR) is
//      a no-op.
//
// @req SR-GUI-WIRE-001 SR-SEE-WIRE-001 Rule #13 Rule #23 Rule #36
//      Rule #41 Rule #84
import type { LaunchSiteSpec, TargetSpec } from '@/types/simulationScenario'
import type {
  GeodeticTargetRequest,
  SeekerOverrideRequest,
  TargetPoseRequest,
} from '@/api/sim'
import { missionTargetToGeodetic } from '@/lib/missionTarget'

/**
 * Inputs to `buildTargetPoseForRun`.
 *
 * Every field is optional in spirit (each may be `null`); the composer
 * decides the result from whichever combination is present. Callers
 * SHOULD pass the latest snapshot of each store rather than reading
 * them inside this module so the composer stays pure + testable.
 */
export interface TargetPoseInputs {
  /** Canonical launch-frame authority carried by an untouched catalog fork. */
  missionTargetPose?: TargetPoseRequest | null
  /** Mission target (Stage 2.4/2.5 — primary engagement source). */
  missionTarget: TargetSpec | null
  /** Mission launch site (Stage 2.3 anchor for geodetic → NED). */
  missionLaunchSite: LaunchSiteSpec | null
  /** GNC seeker override from `useGncStore.draft.seeker.config`
   *  (Page 3.3b). Pass `null` when the seeker is disabled or unset. */
  seekerOverride: SeekerOverrideRequest | null
}

/** Output pair the caller forwards into `RunRequest`. */
export interface TargetPoseResult {
  /** `RunRequest.target_pose` — null ⇒ open-loop / Standby. */
  targetPose: TargetPoseRequest | null
  /** Geographic mission target. The backend derives its NED pose through the
   * WGS84 SSOT. */
  targetGeodetic: GeodeticTargetRequest | null
  /** `RunRequest.seeker_override` — null when no target is available
   *  (Rule #13 fail-loud client-side: prevents the deterministic
   *  `/api/runs` 422 from `RunRequest._seeker_requires_target`). The
   *  operator-authored seeker is preserved verbatim otherwise. */
  seekerOverrideForRun: SeekerOverrideRequest | null
}

/**
 * Resolve the official Mission inputs into a `(target_pose,
 * seeker_override)` pair that satisfies the server's
 * `_seeker_requires_target` invariant.
 *
 * Resolution order for `target_pose`:
 *
 *   1. **Mission target** (`missionTargetToPose(missionTarget,
 *      missionLaunchSite)`) — primary path. Stage 2.4/2.5 authors
 *      this in geodetic; the converter anchors it at the launch site
 *      and returns a launch-anchored NED pose.
 *
 *   2. **null** — neither official source produced a usable target ⇒ the run
 *      stays open-loop / Standby (Rule #36: never fabricate an aim
 *      point).
 *
 * Seeker fail-safe:
 *
 *   * `target_pose !== null` ⇒ forward the operator-authored seeker
 *     override verbatim.
 *
 *   * `target_pose === null` ⇒ drop the seeker override (return
 *     `null`). Without a target, the server's
 *     `_seeker_requires_target` validator deterministically rejects
 *     the run with HTTP 422; we surface this client-side so the
 *     operator never sees that error. The seeker stays enabled on
 *     the GNC draft — once a target is authored on Stage 2 the
 *     seeker re-engages automatically on the next live re-run.
 *
 * @example Mission target + enabled seeker (the common case)
 * ```ts
 * const { targetPose, seekerOverrideForRun } = buildTargetPoseForRun({
 *   missionTarget: mission.draft.target,
 *   missionLaunchSite: mission.draft.launchSite,
 *   seekerOverride: gnc.draft.seeker?.enabled
 *     ? gnc.draft.seeker.config
 *     : null,
 * })
 * // targetPose: launch-anchored NED pose from Stage 2's geodetic target
 * // seekerOverrideForRun: the GNC seeker config, unchanged
 * ```
 *
 * @example Enabled seeker, no target authored anywhere (the 422 trap)
 * ```ts
 * const { targetPose, seekerOverrideForRun } = buildTargetPoseForRun({
 *   missionTarget: null,
 *   missionLaunchSite: null,
 *   seekerOverride: { kind: 'IR' },
 * })
 * // targetPose: null (no aimable target ⇒ open-loop / Standby)
 * // seekerOverrideForRun: null (dropped — would have 422'd otherwise)
 * ```
 */
export function buildTargetPoseForRun(
  opts: TargetPoseInputs,
): TargetPoseResult {
  // (1) Catalog-fork execution authority. The geographic mission target may
  //     coexist as a derived map seed; it only becomes authoritative after an
  //     operator edit clears `missionTargetPose` in useSimulationScenarioStore.
  const explicitMissionTargetPose = opts.missionTargetPose ?? null

  // (2) Primary authored target (Stage 2.4/2.5 → backend WGS84 authority).
  const missionTargetGeodetic =
    explicitMissionTargetPose != null || opts.missionLaunchSite == null
      ? null
      : missionTargetToGeodetic(opts.missionTarget)

  // `target_pose` is the single engagement-target source consumed by
  // BOTH the closed-loop runner (PN/APN/optimal-PN home on it) AND
  // the post-run seeker analyser (J-R7.37.3 — decoupled from
  // `seekerOverride`). Historical component targets never participate.
  // `null` ⇒ honest open-loop / Standby.
  const targetPose = explicitMissionTargetPose

  // Seeker fail-safe (Rule #13 fail-loud client-side): the post-run
  // seeker analyser REQUIRES a target (server validator
  // `_seeker_requires_target` → 422 otherwise). Drop the seeker
  // override when no target is available so the client never emits
  // an invalid `seeker_override + null target_pose` pair. The
  // `target_pose` itself stays decoupled above — a target with no
  // seeker is valid and drives the closed-loop guidance.
  const hasTarget = targetPose != null || missionTargetGeodetic != null
  const seekerOverrideForRun = hasTarget ? opts.seekerOverride : null

  return {
    targetPose,
    targetGeodetic: missionTargetGeodetic,
    seekerOverrideForRun,
  }
}
