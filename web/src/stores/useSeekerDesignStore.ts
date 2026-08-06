/**
 * J-R11.8.1 — Seeker Designer Pinia store (Stage 1.5).
 *
 * SSOT for `SeekerDesignerPane.vue`. Decoupled from `useVehicleStore`
 * so the pane can be authored / tested standalone before the Stage 1.5
 * routing session lands (J-R11.8-FOLLOWUP) — wiring into the vehicle
 * draft is a deliberate separate session per `AGENTS.md` Rule #9
 * (cross-store wiring needs its own test, which the follow-up owns).
 *
 * Backend contract (Rule #1):
 *   `seekerOverrideRequest` is the exact payload `useSimStore` already
 *   forwards to `/api/runs` as `seeker_override`. The pane therefore
 *   authors only what the backend already consumes — there is no UI
 *   field that claims to drive an unexposed endpoint.
 *
 * Local-only fields (not on the wire this session):
 *   * `target_preset` + `rcs_m2` + `thermal_K` + `visual_albedo` — the
 *     target signature library. Backend wiring is tracked as
 *     J-R11.8.4-FOLLOWUP (Rule #1 not violated: no field claims a
 *     server endpoint here; the dropdown selectively populates RCS /
 *     thermal / albedo entries that will round-trip once the followup
 *     extends `SeekerOverrideRequest`).
 *   * `max_slew_rate_deg_s` + `damping_ratio` — the gimbal CONTROL
 *     dynamics (slew telemetry) remain local-only; the per-tick gimbal
 *     stepping is a planned follow-up.
 *
 * J-R7.CH8.4/.5 — `is_gimballed` + `gimbal_az_limit_deg`/`gimbal_el_limit_deg`
 *   (the gimbal TRAVEL ENVELOPE) AND `smoke_screens` + `low_transmittance_
 *   threshold` are now ON THE WIRE: `seekerOverrideRequest` emits them
 *   (conditionally), Page33bSeeker forwards them to `gnc.draft.seeker.config`
 *   → `/api/runs`, and the live ClosedLoopRunner gates the intercept on the
 *   gimbal envelope + smoke obscuration (proven wire-level in
 *   py_glue/tests/test_seeker_los_warning.py).
 *
 * @req SR-UX-SEE-DESIGNER-001
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import type {
  SeekerKindRequest,
  SeekerOverrideRequest,
  SmokeScreenSpec,
} from '@/api/sim'

// ───────────────────────────────────────────────────────────────────────
// Constants — mirrors of `seeker_factory.build_seeker_spec` defaults
// (py_glue/m13_py/server/seeker_factory.py L91-L106). These are the
// numbers `default values match build_seeker_spec defaults` asserts.
// ───────────────────────────────────────────────────────────────────────
const DEG2RAD = Math.PI / 180
const RAD2DEG = 180 / Math.PI

/**
 * Canonical defaults — every action that resets state references these
 * so behaviour stays consistent between `resetToDefaults()` and the
 * initial setup. The fov default (5°) round-trips through DEG2RAD to
 * ~0.0873 rad, within the C++ "±5° default" comment's tolerance.
 */
export const SEEKER_DESIGN_DEFAULTS = {
  kind: 'IR' as SeekerKindRequest,
  fov_deg: 5.0,
  boresight_az_deg: 0.0,
  boresight_el_deg: 0.0,
  min_range_m: 50.0,
  max_range_m: 30_000.0,
  snr_threshold_db: 8.0,
  snr_saturation_db: 25.0,
  reference_range_m: 1_000.0,
  nominal_snr_db: 20.0,
  range_snr_exponent: 4 as 2 | 3 | 4,
  target_preset: 'Fighter Aircraft',
  rcs_m2: 5.0,
  thermal_K: 320,
  visual_albedo: 0.3,
  is_gimballed: false,
  max_slew_rate_deg_s: 90.0,
  damping_ratio: 0.4,
  // J-R7.CH8.4 — gimbal travel envelope (the GATE; distinct from the control
  // dynamics above). When is_gimballed the FOV cone is superseded by these.
  gimbal_az_limit_deg: 180.0,
  gimbal_el_limit_deg: 90.0,
  // J-R7.CH8.5 — smoke obscuration lock threshold (LOS transmittance floor).
  low_transmittance_threshold: 0.05,
  // J-OOSC (2026-06-23) — detection-environment + LOS-noise advanced fields.
  // Mirror schemas.py::SeekerOverride canonical defaults so an untouched pane
  // stays bit-identical on the wire (Rule #20): ARW 5e-4 rad, bias 1e-3 rad,
  // daylight zenith gate 90° (= π/2 rad, Optical/Multispectral), illuminator
  // ON (RFSemiActive), countermeasure OFF.
  arw_sigma_rad: 5.0e-4,
  bias_sigma_rad: 1.0e-3,
  daylight_zenith_max_deg: 90.0,
  illuminator_on: true,
  countermeasure: false,
} as const

// ───────────────────────────────────────────────────────────────────────
// Target signature library
// ───────────────────────────────────────────────────────────────────────
export interface TargetPreset {
  name: string
  rcs_m2: number
  thermal_K: number
  visual_albedo: number
  hint: string
}

/**
 * The catalogue rendered by the preset dropdown. `Custom` keeps the
 * current rcs / thermal / albedo intact so the operator can hand-tune
 * after picking a starting point — every named preset overwrites the
 * three signature fields.
 */
export const TARGET_PRESETS: TargetPreset[] = [
  {
    name: 'Fighter Aircraft',
    rcs_m2: 5.0,
    thermal_K: 320,
    visual_albedo: 0.3,
    hint: 'Generic 4th-gen fighter, head-on aspect',
  },
  {
    name: 'Helicopter',
    rcs_m2: 10.0,
    thermal_K: 350,
    visual_albedo: 0.35,
    hint: 'Medium utility rotorcraft, side aspect',
  },
  {
    name: 'Tank (top)',
    rcs_m2: 3.0,
    thermal_K: 310,
    visual_albedo: 0.2,
    hint: 'MBT, top-attack profile, hot engine deck',
  },
  {
    name: 'Light Vehicle',
    rcs_m2: 1.5,
    thermal_K: 305,
    visual_albedo: 0.25,
    hint: 'Pickup / technical class, lukewarm thermal',
  },
  {
    name: 'Cruise Missile',
    rcs_m2: 0.5,
    thermal_K: 380,
    visual_albedo: 0.4,
    hint: 'Subsonic cruise missile, hot exhaust',
  },
  {
    name: 'Sea Vessel (frigate)',
    rcs_m2: 4_500,
    thermal_K: 295,
    visual_albedo: 0.5,
    hint: 'Mid-sized warship, broad RCS, cool deck',
  },
  {
    name: 'Custom',
    rcs_m2: 5.0,
    thermal_K: 320,
    visual_albedo: 0.3,
    hint: 'Hand-tuned — preset fields left untouched',
  },
]

export const TARGET_PRESET_NAMES = TARGET_PRESETS.map((p) => p.name)

export const SEEKER_KINDS: ReadonlyArray<SeekerKindRequest> = [
  'IR',
  'RFActive',
  'RFSemiActive',
  'Optical',
  'Multispectral',
] as const

// ───────────────────────────────────────────────────────────────────────
// Store
// ───────────────────────────────────────────────────────────────────────
export const useSeekerDesignStore = defineStore('seekerDesign', () => {
  // ── State ───────────────────────────────────────────────────────────
  const kind = ref<SeekerKindRequest>(SEEKER_DESIGN_DEFAULTS.kind)
  const fov_deg = ref<number>(SEEKER_DESIGN_DEFAULTS.fov_deg)
  const boresight_az_deg = ref<number>(SEEKER_DESIGN_DEFAULTS.boresight_az_deg)
  const boresight_el_deg = ref<number>(SEEKER_DESIGN_DEFAULTS.boresight_el_deg)
  const min_range_m = ref<number>(SEEKER_DESIGN_DEFAULTS.min_range_m)
  const max_range_m = ref<number>(SEEKER_DESIGN_DEFAULTS.max_range_m)
  const snr_threshold_db = ref<number>(SEEKER_DESIGN_DEFAULTS.snr_threshold_db)
  const snr_saturation_db = ref<number>(SEEKER_DESIGN_DEFAULTS.snr_saturation_db)
  const reference_range_m = ref<number>(SEEKER_DESIGN_DEFAULTS.reference_range_m)
  const nominal_snr_db = ref<number>(SEEKER_DESIGN_DEFAULTS.nominal_snr_db)
  const range_snr_exponent = ref<number>(SEEKER_DESIGN_DEFAULTS.range_snr_exponent)

  // Target signature — LOCAL only this session (see file header).
  const target_preset = ref<string>(SEEKER_DESIGN_DEFAULTS.target_preset)
  const rcs_m2 = ref<number>(SEEKER_DESIGN_DEFAULTS.rcs_m2)
  const thermal_K = ref<number>(SEEKER_DESIGN_DEFAULTS.thermal_K)
  const visual_albedo = ref<number>(SEEKER_DESIGN_DEFAULTS.visual_albedo)

  // Gimbal control dynamics — LOCAL only (telemetry; future per-tick stepping).
  const is_gimballed = ref<boolean>(SEEKER_DESIGN_DEFAULTS.is_gimballed)
  const max_slew_rate_deg_s = ref<number>(SEEKER_DESIGN_DEFAULTS.max_slew_rate_deg_s)
  const damping_ratio = ref<number>(SEEKER_DESIGN_DEFAULTS.damping_ratio)
  // J-R7.CH8.4 — gimbal TRAVEL ENVELOPE (wired to the live gate).
  const gimbal_az_limit_deg = ref<number>(SEEKER_DESIGN_DEFAULTS.gimbal_az_limit_deg)
  const gimbal_el_limit_deg = ref<number>(SEEKER_DESIGN_DEFAULTS.gimbal_el_limit_deg)

  // J-R7.CH8.5 — deployed smoke-screen countermeasures (wired to the live gate).
  const smoke_screens = ref<SmokeScreenSpec[]>([])
  const low_transmittance_threshold = ref<number>(
    SEEKER_DESIGN_DEFAULTS.low_transmittance_threshold,
  )

  // J-OOSC (2026-06-23) — detection-environment + LOS-noise advanced fields.
  // All four are real SeekerOverride wire fields (the closed-loop runner /
  // post-run analyser consume them); each is emitted by `seekerOverrideRequest`
  // ONLY when it differs from the server default so an untouched pane stays
  // byte-identical on the wire (Rule #20).
  const arw_sigma_rad = ref<number>(SEEKER_DESIGN_DEFAULTS.arw_sigma_rad)
  const bias_sigma_rad = ref<number>(SEEKER_DESIGN_DEFAULTS.bias_sigma_rad)
  const daylight_zenith_max_deg = ref<number>(
    SEEKER_DESIGN_DEFAULTS.daylight_zenith_max_deg,
  )
  const illuminator_on = ref<boolean>(SEEKER_DESIGN_DEFAULTS.illuminator_on)
  const countermeasure = ref<boolean>(SEEKER_DESIGN_DEFAULTS.countermeasure)

  // ── Getters ─────────────────────────────────────────────────────────
  /**
   * The exact payload `useSimStore` already accepts as `seeker_override`.
   * The gimbal envelope, smoke screens, and (J-OOSC) the detection-
   * environment + LOS-noise fields (arw_sigma_rad, bias_sigma_rad,
   * daylight_zenith_max_rad, illuminator_on, countermeasure) are emitted
   * ONLY when they differ from the canonical `SeekerOverride` server
   * default, so an untouched pane stays byte-identical on the wire
   * (Rule #20) — see `SeekerOverrideRequest` in `@/api/sim`.
   */
  const seekerOverrideRequest = computed<SeekerOverrideRequest>(() => ({
    kind: kind.value,
    fov_half_angle_rad: fov_deg.value * DEG2RAD,
    boresight_az_rad: boresight_az_deg.value * DEG2RAD,
    boresight_el_rad: boresight_el_deg.value * DEG2RAD,
    min_range_m: min_range_m.value,
    max_range_m: max_range_m.value,
    snr_threshold_db: snr_threshold_db.value,
    snr_saturation_db: snr_saturation_db.value,
    reference_range_m: reference_range_m.value,
    nominal_snr_db: nominal_snr_db.value,
    range_snr_exponent: range_snr_exponent.value,
    // J-R7.CH8.4 — emit the gimbal travel envelope only when gimballed (an
    // unset default keeps the request bit-identical to the strap-down path).
    ...(is_gimballed.value
      ? {
          is_gimballed: true,
          gimbal_az_limit_rad: gimbal_az_limit_deg.value * DEG2RAD,
          gimbal_el_limit_rad: gimbal_el_limit_deg.value * DEG2RAD,
        }
      : {}),
    // J-R7.CH8.5 — emit smoke screens only when the operator deployed any.
    ...(smoke_screens.value.length > 0
      ? {
          smoke_screens: smoke_screens.value.map((s) => ({ ...s })),
          low_transmittance_threshold: low_transmittance_threshold.value,
        }
      : {}),
    // J-OOSC — detection-environment + LOS-noise. Each field is emitted ONLY
    // when it differs from the SeekerOverride server default, so an untouched
    // pane stays byte-identical on the wire (Rule #20).
    ...(arw_sigma_rad.value !== SEEKER_DESIGN_DEFAULTS.arw_sigma_rad
      ? { arw_sigma_rad: arw_sigma_rad.value }
      : {}),
    ...(bias_sigma_rad.value !== SEEKER_DESIGN_DEFAULTS.bias_sigma_rad
      ? { bias_sigma_rad: bias_sigma_rad.value }
      : {}),
    ...(daylight_zenith_max_deg.value !==
    SEEKER_DESIGN_DEFAULTS.daylight_zenith_max_deg
      ? { daylight_zenith_max_rad: daylight_zenith_max_deg.value * DEG2RAD }
      : {}),
    ...(illuminator_on.value !== SEEKER_DESIGN_DEFAULTS.illuminator_on
      ? { illuminator_on: illuminator_on.value }
      : {}),
    ...(countermeasure.value !== SEEKER_DESIGN_DEFAULTS.countermeasure
      ? { countermeasure: countermeasure.value }
      : {}),
  }))

  /**
   * Human-readable invariants surfaced in the acceptance banner. Each
   * rule mirrors a server-side 422 the backend would emit later, so
   * the operator never has to round-trip to discover an obvious
   * violation. Empty list ⇒ spec is internally consistent.
   */
  const validationErrors = computed<string[]>(() => {
    const errs: string[] = []
    if (!(max_range_m.value > min_range_m.value)) {
      errs.push('max_range_m must exceed min_range_m')
    }
    if (!(snr_saturation_db.value > snr_threshold_db.value)) {
      errs.push('snr_saturation_db must exceed snr_threshold_db')
    }
    const fov_rad = fov_deg.value * DEG2RAD
    if (!(fov_rad > 0 && fov_rad < Math.PI / 2)) {
      errs.push('fov_half_angle must be in (0, π/2)')
    }
    if (
      nominal_snr_db.value < snr_threshold_db.value ||
      nominal_snr_db.value > snr_saturation_db.value
    ) {
      errs.push('nominal_snr_db must lie within [snr_threshold_db, snr_saturation_db]')
    }
    if (![2, 3, 4].includes(range_snr_exponent.value)) {
      errs.push('range_snr_exponent must be 2, 3, or 4')
    }
    if (min_range_m.value < 0) {
      errs.push('min_range_m must be ≥ 0')
    }
    if (reference_range_m.value <= 0) {
      errs.push('reference_range_m must be > 0')
    }
    if (is_gimballed.value) {
      if (!(max_slew_rate_deg_s.value > 0)) {
        errs.push('max_slew_rate_deg_s must be > 0 when gimbal is enabled')
      }
      if (!(damping_ratio.value >= 0)) {
        errs.push('damping_ratio must be ≥ 0 when gimbal is enabled')
      }
    }
    return errs
  })

  const isValid = computed<boolean>(() => validationErrors.value.length === 0)

  // ── Actions ─────────────────────────────────────────────────────────
  function setKind(k: SeekerKindRequest): void {
    kind.value = k
  }

  /**
   * Overwrite the target signature fields from the named preset.
   * `Custom` is a no-op on rcs / thermal / albedo — the operator
   * keeps whatever they had — so flipping into Custom is non-destructive.
   */
  function applyPreset(name: string): void {
    const preset = TARGET_PRESETS.find((p) => p.name === name)
    if (!preset) return
    target_preset.value = name
    if (name === 'Custom') return
    rcs_m2.value = preset.rcs_m2
    thermal_K.value = preset.thermal_K
    visual_albedo.value = preset.visual_albedo
  }

  function resetToDefaults(): void {
    kind.value = SEEKER_DESIGN_DEFAULTS.kind
    fov_deg.value = SEEKER_DESIGN_DEFAULTS.fov_deg
    boresight_az_deg.value = SEEKER_DESIGN_DEFAULTS.boresight_az_deg
    boresight_el_deg.value = SEEKER_DESIGN_DEFAULTS.boresight_el_deg
    min_range_m.value = SEEKER_DESIGN_DEFAULTS.min_range_m
    max_range_m.value = SEEKER_DESIGN_DEFAULTS.max_range_m
    snr_threshold_db.value = SEEKER_DESIGN_DEFAULTS.snr_threshold_db
    snr_saturation_db.value = SEEKER_DESIGN_DEFAULTS.snr_saturation_db
    reference_range_m.value = SEEKER_DESIGN_DEFAULTS.reference_range_m
    nominal_snr_db.value = SEEKER_DESIGN_DEFAULTS.nominal_snr_db
    range_snr_exponent.value = SEEKER_DESIGN_DEFAULTS.range_snr_exponent
    target_preset.value = SEEKER_DESIGN_DEFAULTS.target_preset
    rcs_m2.value = SEEKER_DESIGN_DEFAULTS.rcs_m2
    thermal_K.value = SEEKER_DESIGN_DEFAULTS.thermal_K
    visual_albedo.value = SEEKER_DESIGN_DEFAULTS.visual_albedo
    is_gimballed.value = SEEKER_DESIGN_DEFAULTS.is_gimballed
    max_slew_rate_deg_s.value = SEEKER_DESIGN_DEFAULTS.max_slew_rate_deg_s
    damping_ratio.value = SEEKER_DESIGN_DEFAULTS.damping_ratio
    gimbal_az_limit_deg.value = SEEKER_DESIGN_DEFAULTS.gimbal_az_limit_deg
    gimbal_el_limit_deg.value = SEEKER_DESIGN_DEFAULTS.gimbal_el_limit_deg
    smoke_screens.value = []
    low_transmittance_threshold.value =
      SEEKER_DESIGN_DEFAULTS.low_transmittance_threshold
    arw_sigma_rad.value = SEEKER_DESIGN_DEFAULTS.arw_sigma_rad
    bias_sigma_rad.value = SEEKER_DESIGN_DEFAULTS.bias_sigma_rad
    daylight_zenith_max_deg.value =
      SEEKER_DESIGN_DEFAULTS.daylight_zenith_max_deg
    illuminator_on.value = SEEKER_DESIGN_DEFAULTS.illuminator_on
    countermeasure.value = SEEKER_DESIGN_DEFAULTS.countermeasure
  }

  // J-R7.CH8.5 — smoke-screen list editing.
  function addSmokeScreen(): void {
    smoke_screens.value = [
      ...smoke_screens.value,
      {
        kind: 'WhitePhosphorus',
        deploy_position_ned: [1000.0, 0.0, 0.0],
        deploy_time_s: 0.0,
        initial_density_kg_m3: 0.5,
        expansion_rate_m_s: 1.5,
        max_radius_m: 30.0,
        density_decay_tau_s: 60.0,
      },
    ]
  }

  function removeSmokeScreen(index: number): void {
    if (index < 0 || index >= smoke_screens.value.length) return
    smoke_screens.value = smoke_screens.value.filter((_, i) => i !== index)
  }

  /**
   * Inverse of `seekerOverrideRequest`. Used when the wizard
   * re-hydrates from a saved mission. A `null` / `undefined` argument
   * resets to defaults so a "clear" action collapses to a single call.
   *
   * Undefined optional fields leave the corresponding state untouched
   * (so partial payloads keep operator overrides — this matches the
   * server's Pydantic merge semantics).
   */
  function loadFromOverride(req: SeekerOverrideRequest | null | undefined): void {
    if (req === null || req === undefined) {
      resetToDefaults()
      return
    }
    kind.value = req.kind
    if (req.fov_half_angle_rad !== undefined) {
      fov_deg.value = req.fov_half_angle_rad * RAD2DEG
    }
    if (req.boresight_az_rad !== undefined) {
      boresight_az_deg.value = req.boresight_az_rad * RAD2DEG
    }
    if (req.boresight_el_rad !== undefined) {
      boresight_el_deg.value = req.boresight_el_rad * RAD2DEG
    }
    if (req.min_range_m !== undefined) min_range_m.value = req.min_range_m
    if (req.max_range_m !== undefined) max_range_m.value = req.max_range_m
    if (req.snr_threshold_db !== undefined) snr_threshold_db.value = req.snr_threshold_db
    if (req.snr_saturation_db !== undefined) snr_saturation_db.value = req.snr_saturation_db
    if (req.reference_range_m !== undefined) reference_range_m.value = req.reference_range_m
    if (req.nominal_snr_db !== undefined) nominal_snr_db.value = req.nominal_snr_db
    if (req.range_snr_exponent !== undefined) {
      range_snr_exponent.value = req.range_snr_exponent
    }
    // J-R7.CH8.4/.5 — gimbal envelope + smoke screens.
    if (req.is_gimballed !== undefined) is_gimballed.value = req.is_gimballed
    if (req.gimbal_az_limit_rad !== undefined) {
      gimbal_az_limit_deg.value = req.gimbal_az_limit_rad * RAD2DEG
    }
    if (req.gimbal_el_limit_rad !== undefined) {
      gimbal_el_limit_deg.value = req.gimbal_el_limit_rad * RAD2DEG
    }
    if (req.smoke_screens !== undefined) {
      smoke_screens.value = req.smoke_screens.map((s) => ({ ...s }))
    }
    if (req.low_transmittance_threshold !== undefined) {
      low_transmittance_threshold.value = req.low_transmittance_threshold
    }
    // J-OOSC — detection-environment + LOS-noise.
    if (req.arw_sigma_rad !== undefined) arw_sigma_rad.value = req.arw_sigma_rad
    if (req.bias_sigma_rad !== undefined) {
      bias_sigma_rad.value = req.bias_sigma_rad
    }
    if (req.daylight_zenith_max_rad !== undefined) {
      daylight_zenith_max_deg.value = req.daylight_zenith_max_rad * RAD2DEG
    }
    if (req.illuminator_on !== undefined) {
      illuminator_on.value = req.illuminator_on
    }
    if (req.countermeasure !== undefined) {
      countermeasure.value = req.countermeasure
    }
  }

  return {
    // State
    kind,
    fov_deg,
    boresight_az_deg,
    boresight_el_deg,
    min_range_m,
    max_range_m,
    snr_threshold_db,
    snr_saturation_db,
    reference_range_m,
    nominal_snr_db,
    range_snr_exponent,
    target_preset,
    rcs_m2,
    thermal_K,
    visual_albedo,
    is_gimballed,
    max_slew_rate_deg_s,
    damping_ratio,
    gimbal_az_limit_deg,
    gimbal_el_limit_deg,
    smoke_screens,
    low_transmittance_threshold,
    arw_sigma_rad,
    bias_sigma_rad,
    daylight_zenith_max_deg,
    illuminator_on,
    countermeasure,
    // Getters
    seekerOverrideRequest,
    validationErrors,
    isValid,
    // Actions
    setKind,
    applyPreset,
    resetToDefaults,
    loadFromOverride,
    addSmokeScreen,
    removeSmokeScreen,
  }
})
