/**
 * J-R7.21.25 — Auto-scale launcher dimensions to rocket dimensions.
 *
 * Why this exists
 * ---------------
 * `buildLauncher(archetype, config)` accepts a permissive config bag
 * and falls back to "representative" defaults (AIM-9 / Falcon 9 /
 * Iskander silhouettes). Those defaults are perfect for an empty
 * wizard (operator hasn't entered any rocket data yet), but the
 * moment the wizard draft has frame geometry the defaults become a
 * scale catastrophe — a 5 m rocket sitting in a 1 m `tube_length_m`
 * default reads as a giant rocket balanced on a tiny disc, with the
 * launcher mesh visually collapsed to a point. The 2026-05-24
 * "تصميم تافه" incident on Page 2.3 was the canonical instance.
 *
 * The fix is metadata-driven (Rule #24 OCP): every archetype has a
 * documented mapping from rocket dimensions → its config fields, so
 * `LaunchPlatformPreviewRail` (or any future caller) can ask
 * `deriveLauncherConfigForRocket(archetype, rocketSpec)` and get
 * sensible config without baking per-archetype heuristics into the
 * preview component.
 *
 * Mapping rules
 * -------------
 * The mapping for each archetype follows the physical constraint
 * that the rocket has to actually fit (or sit) on the launcher:
 *
 *   - `rail`        — `rail_length_m = max(rocket_length × 0.95, 0.3)`
 *                     (rocket lies along the beam; rail typically
 *                     spans most but not all of the rocket length).
 *   - `tube`        — `tube_length_m = rocket_length × 1.05` so the
 *                     rocket fits with a small clearance.
 *                     `tube_inner_diameter_m = rocket_diameter × 1.08`.
 *   - `soft_tube`   — same scaling as `tube`.
 *   - `canister_vls`— `canister_length_m = rocket_length × 1.1`,
 *                     `canister_inner_diameter_m = rocket_diameter × 1.15`.
 *   - `silo`        — `silo_depth_m = rocket_length × 1.5` (rocket
 *                     fully recessed below the apron until ignition).
 *                     `silo_inner_diameter_m = rocket_diameter × 1.8`.
 *   - `tel`         — `rail_length_m = rocket_length × 0.95`.
 *   - `tower`       — `tower_height_m = max(rocket_length × 1.6, 30)`
 *                     so the lattice extends above the rocket nose
 *                     for the service arms.
 *   - `aircraft_*`  — `carrier_length_m = rocket_length × 6.5` (the
 *                     carrier is typically much larger than the
 *                     payload it carries).
 *   - `free_body`   — no scaling needed (no launcher geometry).
 *
 * All scaling factors are clamped to `PHYSICAL_ENVELOPE.yaml`-style
 * bounds inside `buildLauncher`'s individual `clamp()` calls, so a
 * pathologically tiny rocket (e.g. 5 cm) does not produce a
 * sub-spec launcher. The clamp lower bounds become the floor.
 *
 * Composability
 * -------------
 * Callers can pass an `explicitConfig` to override or extend the
 * auto-derived values. Explicit fields win — the helper only fills
 * in the *missing* derived fields. This keeps the future
 * schema-driven form generator (J-R7.21.16+) layered cleanly on top.
 *
 * @req SR-LAUNCH-3D-001 SR-LAUNCH-UI-001
 */
import type { LauncherConfig } from '@/composers/buildLauncher'
import type { LauncherArchetype, RocketSpec } from '@/types/rocket'

/**
 * Stable inspection dimensions used when no physically compatible vehicle can
 * drive the preview. These are visual reference profiles, never simulation
 * inputs. Keeping them here prevents the builder's broad backend defaults
 * (notably the 9.5 m rail) from leaking into an incompatible/reference scene.
 */
const REFERENCE_CONFIG_BY_ARCHETYPE: Readonly<
  Record<LauncherArchetype, Readonly<LauncherConfig>>
> = Object.freeze({
  free_body: Object.freeze({}),
  rail: Object.freeze({
    rail_length_m: 1.6,
    rail_effective_length_m: 0.82,
    rail_elevation_deg: 8,
  }),
  tube: Object.freeze({
    tube_length_m: 1.5,
    tube_inner_diameter_m: 0.07,
  }),
  soft_tube: Object.freeze({
    tube_length_m: 1.1,
    tube_inner_diameter_m: 0.127,
  }),
  canister_vls: Object.freeze({
    canister_length_m: 6.8,
    canister_inner_diameter_m: 0.64,
    cells_per_row: 2,
    rows: 4,
  }),
  silo: Object.freeze({
    silo_depth_m: 16,
    silo_inner_diameter_m: 2.4,
    apron_radius_m: 4.5,
  }),
  tel: Object.freeze({
    truck_length_m: 8.5,
    truck_width_m: 2.5,
    rail_length_m: 7.2,
    rail_effective_length_m: 3.68,
    target_erection_angle_deg: 72,
  }),
  tower: Object.freeze({ tower_height_m: 70, tower_width_m: 7 }),
  aircraft_pylon: Object.freeze({
    carrier_length_m: 15,
    carrier_wingspan_m: 10,
    pylon_drop_m: 0.55,
  }),
  aircraft_rail: Object.freeze({
    carrier_length_m: 15,
    carrier_wingspan_m: 10,
    rail_length_m: 1.8,
    rail_offset_m: 0.28,
  }),
})

/**
 * Return a deterministic, explicitly reference-only launcher profile.
 * Operator-authored fields still win so inspecting an invalid pairing does
 * not erase their work, while absent fields cannot fall through to a generic
 * backend default that visually implies a different hardware family.
 */
export function representativeLauncherConfig(
  archetype: LauncherArchetype,
  explicitConfig: LauncherConfig = {},
): LauncherConfig {
  const out: LauncherConfig = { ...REFERENCE_CONFIG_BY_ARCHETYPE[archetype] }
  for (const [key, value] of Object.entries(explicitConfig)) {
    if (value !== undefined) out[key] = value
  }
  return reconcileLauncherConfigInvariants(out)
}

/**
 * Per-archetype scaling factor table. The table is the single source
 * of truth for "how the launcher dimensions follow the rocket". Each
 * row documents the physical motivation in a comment above so the
 * factors are not magic numbers (Rule #25 — no literal numbers in
 * algorithmic code without a named constant + rationale).
 */
/**
 * CG-to-tip / physical-rail ratio used by C++ `RailLauncher::Config`
 * defaults (4.85 / 9.5). When the preview scales only `rail_length_m`
 * down to a short rocket and leaves the C++ default effective length,
 * `validate_config` asserts `effective ≤ length` and Emscripten aborts
 * with `Aborted(undefined)` (J-GAP14 founding failure).
 */
const RAIL_EFFECTIVE_TO_LENGTH = 4.85 / 9.5

const SCALE_FACTORS = {
  // Rail: beam spans most of the rocket length so the rocket lies
  // along the beam with the nose just clearing the front mounting
  // shoe. AIM-9 on a LAU-7 launcher is the reference geometry.
  rail_length_to_rocket: 0.95,

  // Tube: closed barrel with a small clearance so the rocket can
  // slide out. 1.05× = 5 cm clearance per metre of rocket.
  tube_length_to_rocket: 1.05,
  bore_diameter_to_rocket: 1.08,

  // Canister VLS: cell height matches rocket length + 10 % above
  // for the launch-tube reinforcement bands. Diameter slightly
  // larger than the rocket so the umbilicals + ablation liner fit.
  canister_height_to_rocket: 1.1,
  canister_diameter_to_rocket: 1.15,

  // Silo: rocket fully recessed below the apron, so silo depth is
  // 1.5× the rocket length (gives clearance for the ejector + the
  // ablation liner + the umbilical raceway). Bore diameter much
  // wider than the rocket for the cold-gas plenum and the
  // service catwalk.
  silo_depth_to_rocket: 1.5,
  silo_diameter_to_rocket: 1.8,

  // TEL: erector arm matches the rocket length so the rocket rests
  // along the arm from cradle to tip. Iskander 9P78-1 reference.
  erector_length_to_rocket: 0.95,

  // Tower: lattice height is 1.6× the rocket length so the service
  // arms extend above the rocket nose. Falcon 9 + Saturn V both
  // follow this 1.5–1.7× ratio. Floor at 30 m so a tiny rocket
  // still gets a recognisable tower (Falcon 9-class min).
  tower_height_to_rocket: 1.6,
  tower_height_floor_m: 30.0,

  // Aircraft carrier: fighter/bomber is typically 5–8× the missile
  // length (F-15 = 19 m carries AIM-120 = 3.7 m → 5.1× ratio;
  // B-52 = 49 m carries AGM-86 = 6.4 m → 7.7× ratio). 6.5× lands
  // in the middle. Same factor for both pylon + rail archetypes.
  carrier_length_to_rocket: 6.5,
} as const

/**
 * Public entry — derive a launcher config from the rocket spec.
 * `explicitConfig` (when provided) wins per-field; the helper only
 * fills in the *missing* derived fields. Returns `{}` when the
 * rocket spec is unavailable or the archetype doesn't benefit from
 * auto-scaling (`free_body`).
 *
 * Defensive: a NaN / non-finite rocket length or diameter falls
 * back to `{}` so the launcher renders at its archetype default
 * rather than poisoning the geometry buffer.
 */
export function deriveLauncherConfigForRocket(
  archetype: LauncherArchetype,
  rocketSpec: RocketSpec | null,
  explicitConfig: LauncherConfig = {},
): LauncherConfig {
  // Free body has no launcher geometry to scale.
  if (archetype === 'free_body') return { ...explicitConfig }

  // No rocket spec → no scaling possible, return the explicit
  // config as-is (typically `{}` → archetype defaults).
  if (rocketSpec === null) return { ...explicitConfig }

  // Compute total rocket length + diameter from the spec.
  const rocketLen_m = rocketSpec.body.length_m + rocketSpec.nose.length_m
  const rocketDiam_m = rocketSpec.ref_diameter_m

  // Defensive (Rule #12) — non-finite / non-positive dimensions
  // fall through to the explicit config. `buildLauncher` then
  // uses its archetype defaults.
  if (
    !Number.isFinite(rocketLen_m) ||
    !Number.isFinite(rocketDiam_m) ||
    rocketLen_m <= 0 ||
    rocketDiam_m <= 0
  ) {
    return { ...explicitConfig }
  }

  const derived = buildDerivedConfig(archetype, rocketLen_m, rocketDiam_m)

  // Merge: explicit wins. Iterate over `derived` keys and only
  // copy ones the explicit config hasn't already set. We don't
  // use `Object.assign({}, derived, explicitConfig)` because
  // `explicitConfig` may contain `undefined` placeholders from
  // a partially-filled form, and `undefined` should NOT win
  // over a derived value.
  const out: LauncherConfig = { ...derived }
  for (const [k, v] of Object.entries(explicitConfig)) {
    if (v !== undefined) (out as Record<string, unknown>)[k] = v
  }
  return reconcileLauncherConfigInvariants(out)
}

/**
 * Keep launcher config fields mutually consistent for the C++ WASM
 * `RailLauncher::validate_config` asserts (Rule #32). Safe to call on
 * any config bag before `attachLauncher`.
 *
 * Founding failure (J-GAP14): scaled `rail_length_m` alone left the C++
 * default `rail_effective_length_m=4.85` in place → assert → Aborted(undefined).
 */
export function reconcileLauncherConfigInvariants(
  cfg: LauncherConfig,
): LauncherConfig {
  const out: LauncherConfig = { ...cfg }

  if (typeof out.rail_length_m === 'number' && Number.isFinite(out.rail_length_m)) {
    const length_m = Math.min(50, Math.max(0.1, out.rail_length_m))
    out.rail_length_m = length_m
    const rawEff =
      typeof out.rail_effective_length_m === 'number' &&
      Number.isFinite(out.rail_effective_length_m)
        ? out.rail_effective_length_m
        : length_m * RAIL_EFFECTIVE_TO_LENGTH
    // effective ∈ (0, length] — matches RailLauncher::validate_config.
    out.rail_effective_length_m = Math.min(length_m, Math.max(1e-3, rawEff))
  }

  return out
}

/**
 * Internal — compute the archetype-specific derived config from the
 * rocket dimensions. Pure function. Kept separate from
 * `deriveLauncherConfigForRocket` so the merge / defensive logic
 * lives in one place and this function focuses on the physical
 * scaling math.
 */
function buildDerivedConfig(
  archetype: LauncherArchetype,
  rocketLen_m: number,
  rocketDiam_m: number,
): LauncherConfig {
  switch (archetype) {
    case 'free_body':
      return {}

    case 'rail': {
      const rail_length_m =
        rocketLen_m * SCALE_FACTORS.rail_length_to_rocket
      return {
        rail_length_m,
        rail_effective_length_m: rail_length_m * RAIL_EFFECTIVE_TO_LENGTH,
      }
    }

    case 'tube':
      return {
        tube_length_m: rocketLen_m * SCALE_FACTORS.tube_length_to_rocket,
        tube_inner_diameter_m:
          rocketDiam_m * SCALE_FACTORS.bore_diameter_to_rocket,
      }

    case 'soft_tube':
      return {
        tube_length_m: rocketLen_m * SCALE_FACTORS.tube_length_to_rocket,
        tube_inner_diameter_m:
          rocketDiam_m * SCALE_FACTORS.bore_diameter_to_rocket,
      }

    case 'canister_vls':
      return {
        canister_length_m:
          rocketLen_m * SCALE_FACTORS.canister_height_to_rocket,
        canister_inner_diameter_m:
          rocketDiam_m * SCALE_FACTORS.canister_diameter_to_rocket,
      }

    case 'silo':
      return {
        silo_depth_m: rocketLen_m * SCALE_FACTORS.silo_depth_to_rocket,
        silo_inner_diameter_m:
          rocketDiam_m * SCALE_FACTORS.silo_diameter_to_rocket,
      }

    case 'tel': {
      const rail_length_m =
        rocketLen_m * SCALE_FACTORS.erector_length_to_rocket
      return {
        rail_length_m,
        rail_effective_length_m: rail_length_m * RAIL_EFFECTIVE_TO_LENGTH,
      }
    }

    case 'tower':
      return {
        tower_height_m: Math.max(
          rocketLen_m * SCALE_FACTORS.tower_height_to_rocket,
          SCALE_FACTORS.tower_height_floor_m,
        ),
      }

    case 'aircraft_pylon':
      return {
        carrier_length_m:
          rocketLen_m * SCALE_FACTORS.carrier_length_to_rocket,
      }

    case 'aircraft_rail':
      return {
        carrier_length_m:
          rocketLen_m * SCALE_FACTORS.carrier_length_to_rocket,
      }
  }
}
