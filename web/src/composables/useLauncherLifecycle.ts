/**
 * `useLauncherLifecycle` — pure-TS launcher lifecycle state machine.
 *
 * J-R7.21.17 — TypeScript mirror of the C++ `LifecyclePhase` enum
 * declared in `core_cpp/include/jihad/sim/launchers/i_launcher_model.hpp`.
 * Same 6 phases (Attached / Erecting / Aligned / Ignition / Releasing /
 * Free) in the same enum order so the J-R7.21.21 4-axis parity test
 * (host / pybind / WASM / 3D) compares like for like.
 *
 * Two responsibilities:
 *
 *   1. **Phase enum SSOT** — `LIFECYCLE_PHASES` frozen tuple plus the
 *      `LifecyclePhase` literal union. Every UI consumer (scrubber,
 *      composer, hotspot panel) reads from this single source.
 *
 *   2. **`computeLifecycleState(t, totalDuration_s)` pure helper** —
 *      maps a scrubber position (`t ∈ [0, totalDuration_s]`) to:
 *        - `phase`: which lifecycle phase t falls into
 *        - `alpha`: phase-local progress in [0, 1] (used by the
 *                   per-archetype animation functions)
 *        - `globalAlpha`: total progress in [0, 1] (used by the
 *                         scrubber's slider thumb)
 *
 * The phase split is fixed proportions — Attached takes 0%, Erecting
 * 25%, Aligned 25%, Ignition 25%, Releasing 25%, Free 0% (Free is the
 * terminal state, no progress). A future J-R7.21.x can per-archetype
 * customise the split (silo erecting takes longer than aircraft pylon
 * ignition, etc.); the current uniform split is "good enough for an
 * infographic visualisation" and matches what the typical operator
 * expects to see when scrubbing through a launcher animation.
 *
 * @req SR-LAUNCH-3D-003 SR-LAUNCH-PHASE-PARITY-001
 */
import type { LauncherArchetype } from '@/types/rocket'

// ──────────────────────────────────────────────────────────────────────────
// Phase enum — SSOT mirror of C++ LifecyclePhase
// ──────────────────────────────────────────────────────────────────────────

/**
 * 6-state launcher state machine. Order MUST match
 * `core_cpp/include/jihad/sim/launchers/i_launcher_model.hpp::LifecyclePhase`
 * since the J-R7.21.21 4-axis parity test does a string comparison
 * against `lifecycle_phase_str(p)` from the C++ side.
 */
export const LIFECYCLE_PHASES = [
  'attached',
  'erecting',
  'aligned',
  'ignition',
  'releasing',
  'free',
] as const

export type LifecyclePhase = (typeof LIFECYCLE_PHASES)[number]

/**
 * Phase metadata — duration weight + human-readable label + tooltip.
 * Weight sums to 1.0 across the 4 motion phases (Attached + Free are
 * t = 0 / t = 1 anchor points, no progress). The split is uniform
 * today; a future per-archetype customisation can vary it.
 */
export interface PhaseInfo {
  phase: LifecyclePhase
  /** Fraction of the total animation budget this phase consumes. */
  weight: number
  /** Operator-facing short label (used by the scrubber tick marks). */
  label: string
  /** Operator-facing description (used by the scrubber tooltips). */
  description: string
}

export const PHASE_INFO: readonly PhaseInfo[] = Object.freeze([
  {
    phase: 'attached',
    weight: 0.0,
    label: 'Attached',
    description: 'Rocket on launcher, no motion, no ignition. The starting state.',
  },
  {
    phase: 'erecting',
    weight: 0.25,
    label: 'Erecting',
    description:
      'Launcher moving — TEL erection, silo lid open, tower swing arm retract. ' +
      'Per-archetype motion that prepares the rocket for ignition.',
  },
  {
    phase: 'aligned',
    weight: 0.25,
    label: 'Aligned',
    description:
      'Launcher in launch position, INS settling, GPS lock. The rocket ' +
      'holds station while last-mile guidance state is established.',
  },
  {
    phase: 'ignition',
    weight: 0.25,
    label: 'Ignition',
    description:
      'Motor lit, launcher still constraining the rocket along its ' +
      'kinematic constraint (rail axis, tube axis, etc.).',
  },
  {
    phase: 'releasing',
    weight: 0.25,
    label: 'Releasing',
    description:
      'Hold-down releases, umbilicals retract, rocket clears the launcher.',
  },
  {
    phase: 'free',
    weight: 0.0,
    label: 'Free',
    description:
      'Rocket fully released. Simulator switches to the 6-DOF fast path.',
  },
])

// ──────────────────────────────────────────────────────────────────────────
// Per-archetype phase subset (J-R7.21.21-F8)
// ──────────────────────────────────────────────────────────────────────────

/**
 * Which of the 6 lifecycle phases each archetype actually traverses — the
 * visual scrubber + 3D animation show ONLY these. Before this, every archetype
 * rendered the full TEL-shaped 6-phase scrubber, so a `tube` (which never
 * "erects" or "aligns") still displayed Erecting/Aligned tick marks +
 * readouts. The mesh animation was already per-archetype (`animateLauncher`
 * DISPATCH); this makes the PHASE LABELS archetype-accurate too.
 *
 * Mirrors the C++ launcher lifecycle, derivable from each archetype's registry
 * `param_schema`:
 *   - `erecting` ⇔ an erection / lid-open step exists
 *     (TEL `erection_time_s`, silo `silo_lid_open_duration_s`).
 *   - `aligned`  ⇔ an INS-settle / align step exists
 *     (TEL `alignment_time_s`, tower `pre_ignition_align_time_s`).
 *   - `attached` / `ignition` / `releasing` / `free` are the universal
 *     boost-launch anchors (every constrained launcher).
 *   - `free_body` is degenerate — instant 6-DOF, no constraint phase.
 * Each subset is an in-order subsequence of `LIFECYCLE_PHASES` (the C++ enum
 * advances monotonically; archetypes skip the states they don't use). The
 * structural invariants are pinned by
 * `web/src/composables/__tests__/launcherLifecycle.spec.ts`.
 *
 * @see core_cpp/src/sim/launchers/launcher_registrations.cpp (phase prose)
 */
const ARCHETYPE_PHASES: Record<LauncherArchetype, readonly LifecyclePhase[]> =
  Object.freeze({
    free_body: Object.freeze(['attached', 'free']),
    rail: Object.freeze(['attached', 'ignition', 'releasing', 'free']),
    tube: Object.freeze(['attached', 'ignition', 'releasing', 'free']),
    soft_tube: Object.freeze(['attached', 'ignition', 'releasing', 'free']),
    canister_vls: Object.freeze(['attached', 'ignition', 'releasing', 'free']),
    silo: Object.freeze(['attached', 'erecting', 'ignition', 'releasing', 'free']),
    tel: Object.freeze([
      'attached', 'erecting', 'aligned', 'ignition', 'releasing', 'free',
    ]),
    tower: Object.freeze(['attached', 'aligned', 'ignition', 'releasing', 'free']),
    aircraft_pylon: Object.freeze(['attached', 'ignition', 'releasing', 'free']),
    aircraft_rail: Object.freeze(['attached', 'ignition', 'releasing', 'free']),
  }) as Record<LauncherArchetype, readonly LifecyclePhase[]>

/**
 * The lifecycle phases the given archetype traverses (the subset the scrubber +
 * animation should show). `null` ⇒ the full 6-phase set (no archetype picked
 * yet — the scrubber renders the generic superset). Unknown archetype falls
 * back to the full set defensively.
 */
export function phasesForArchetype(
  archetype: LauncherArchetype | null,
): readonly LifecyclePhase[] {
  if (archetype === null) return LIFECYCLE_PHASES
  return ARCHETYPE_PHASES[archetype] ?? LIFECYCLE_PHASES
}

// ──────────────────────────────────────────────────────────────────────────
// Pure helper — compute lifecycle state from scrubber position
// ──────────────────────────────────────────────────────────────────────────

export interface LifecycleState {
  /** Which phase t falls into. */
  phase: LifecyclePhase
  /** Phase-local progress in [0, 1]. */
  alpha: number
  /** Total animation progress in [0, 1]. */
  globalAlpha: number
}

/**
 * Compute the lifecycle phase + per-phase alpha for a scrubber position.
 *
 * Pure (same `t` + `totalDuration_s` → same `LifecycleState`). Defensive
 * against degenerate inputs (Rule #12):
 *
 *   * `totalDuration_s ≤ 0` or non-finite → returns the Attached anchor
 *     (alpha = 0, globalAlpha = 0).
 *   * `t < 0` clamped to 0 → Attached.
 *   * `t > totalDuration_s` clamped to totalDuration_s → Free.
 *   * `t` non-finite → Attached anchor.
 *
 * @param t Scrubber position in seconds, clamped to [0, totalDuration_s].
 * @param totalDuration_s Total animation duration in seconds. Defaults
 *                       to 4.0 s (1 s per motion phase).
 */
export function computeLifecycleState(
  t: number,
  totalDuration_s = 4.0,
  phases: readonly LifecyclePhase[] = LIFECYCLE_PHASES,
): LifecycleState {
  // Defensive: NaN t / NaN duration / non-positive duration → Attached
  // anchor (no animation can be derived).
  if (
    Number.isNaN(t) ||
    !Number.isFinite(totalDuration_s) ||
    totalDuration_s <= 0
  ) {
    return { phase: 'attached', alpha: 0, globalAlpha: 0 }
  }

  // +Infinity is semantically "past the end" — clamp to Free.
  // -Infinity is "before the start" — clamp to Attached. The
  // Math.min(t, totalDuration_s) below would otherwise propagate the
  // infinite value (Math.min(+Inf, X) === X, but Math.max(-Inf, 0) === 0).
  if (t === Number.POSITIVE_INFINITY) {
    return { phase: 'free', alpha: 1, globalAlpha: 1 }
  }
  if (t === Number.NEGATIVE_INFINITY) {
    return { phase: 'attached', alpha: 0, globalAlpha: 0 }
  }

  const clampedT = Math.max(0, Math.min(t, totalDuration_s))
  const globalAlpha = clampedT / totalDuration_s

  // J-R7.21.21-F8 — motion phases the archetype actually traverses (the subset
  // minus the zero-weight attached/free anchors). The budget is split UNIFORMLY
  // across them, so a 2-motion-phase tube spends 0.5 each on ignition/releasing
  // while a 4-motion-phase TEL spends 0.25 each — and a tube never shows
  // erecting/aligned. Default (full 6-phase set) ⇒ the original fixed 0.25 split.
  const motion = phases.filter((p) => {
    const info = phaseInfo(p)
    return info !== undefined && info.weight > 0
  })

  // Attached anchor — t = 0 sits before any motion.
  if (clampedT === 0) {
    return { phase: 'attached', alpha: 0, globalAlpha: 0 }
  }
  // Free anchor — t at or past the end.
  if (clampedT >= totalDuration_s) {
    return { phase: 'free', alpha: 1, globalAlpha: 1 }
  }
  // No motion phases (free_body) — hold the Attached pose through the scrub.
  if (motion.length === 0) {
    return { phase: 'attached', alpha: 0, globalAlpha }
  }

  // Walk the subset's motion phases; each gets an equal slice of the budget.
  const phaseSeconds = totalDuration_s / motion.length
  let cursor = 0
  for (const phase of motion) {
    const phaseEnd = cursor + phaseSeconds
    if (clampedT < phaseEnd) {
      const alpha = (clampedT - cursor) / phaseSeconds
      return { phase, alpha, globalAlpha }
    }
    cursor = phaseEnd
  }
  // Fallback — should never reach here given the clamp + Free-anchor
  // shortcut above, but guards against rounding drift on the upper edge.
  return { phase: 'free', alpha: 1, globalAlpha: 1 }
}

// ──────────────────────────────────────────────────────────────────────────
// Phase progression helpers (UI affordances)
// ──────────────────────────────────────────────────────────────────────────

/**
 * Return the cumulative scrubber position in [0, 1] where each phase of the
 * given subset STARTS. Used by the scrubber's tick marks to anchor phase
 * labels. The subset's motion phases are spaced uniformly (matching
 * `computeLifecycleState`); `attached` anchors at 0 and `free` at 1. Default
 * (full 6-phase set) reproduces the original 0 / 0 / 0.25 / 0.5 / 0.75 / 1.0
 * layout (J-R7.21.21-F8).
 */
export function phaseStartPositions(
  phases: readonly LifecyclePhase[] = LIFECYCLE_PHASES,
): { phase: LifecyclePhase; position: number }[] {
  const motion = phases.filter((p) => (phaseInfo(p)?.weight ?? 0) > 0)
  const out: { phase: LifecyclePhase; position: number }[] = []
  if (phases.includes('attached')) out.push({ phase: 'attached', position: 0 })
  const step = motion.length > 0 ? 1 / motion.length : 0
  let cursor = 0
  for (const phase of motion) {
    out.push({ phase, position: cursor })
    cursor += step
  }
  if (phases.includes('free')) out.push({ phase: 'free', position: cursor })
  return out
}

/**
 * Lookup helper — `PHASE_INFO[phase]` style access without indexing
 * the readonly array manually. Returns `undefined` for unknown phases
 * (defensive — should never happen given the closed enum).
 */
export function phaseInfo(phase: LifecyclePhase): PhaseInfo | undefined {
  return PHASE_INFO.find((p) => p.phase === phase)
}
