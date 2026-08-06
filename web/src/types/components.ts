/**
 * Component library types — Stage 1.4 (DESIGN_VISION §3.4).
 *
 * The generated source lives at ``data/components/index.generated.json``.
 * Hardware authoring projects it through ``HardwareCatalogV2``; these
 * design-stage shapes remain for vehicle component placement only.
 */

export type ComponentCategory =
  | 'motor'
  | 'fc' // flight computer
  | 'imu'
  | 'gps'
  | 'baro' // barometer
  | 'mag' // magnetometer
  | 'pitot'
  | 'seeker'
  | 'battery'
  | 'bms'
  | 'power-monitor'
  | 'radio'
  | 'tvc' // thrust vector control
  | 'rcs' // reaction control system
  | 'fin-actuator' // servo

/** Categories authored as one nullable catalog id in ComponentsConfig. */
export type SingleComponentCategory = Exclude<
  ComponentCategory,
  'motor' | 'tvc' | 'rcs' | 'fin-actuator' | 'bms' | 'power-monitor'
>

export interface ComponentSpec {
  id: string
  category: ComponentCategory
  name: string
  manufacturer?: string
  /** Dry mass, grams. */
  mass_g: number
  /** [length, width, height] mm — optional. */
  dimensions_mm?: [number, number, number]
  /** Category-specific spec key/value (e.g. `noise_density`, `total_impulse`). */
  stats: Record<string, string | number>
  /** Free-form notes — appears under the picker card. */
  notes?: string
}

export interface ComponentCatalog {
  version: number
  components: ComponentSpec[]
}

/**
 * Historical selection slots persisted in `vehicle.draft.components`.
 *
 * - Single-pick slots hold a component id or null.
 * - Multi-pick slots (`motors`, `finActuators`) hold arrays sized by the
 *   stage / fin count.
 *
 * This shape is retained for old-record round trips only. Physics run
 * assembly must not read seeker, target, or RCS authority from it.
 */
/**
 * J-R3.6.6 — Historical tactical-seeker physics class.
 *
 * Mirror of the C++ ``SeekerKind`` enum (``core_cpp/include/jihad/
 * gnc/seeker_model.hpp``). The wizard's catalog picker (`seeker`)
 * names an instance (e.g. "Mk-V IR seeker"). This enum survives only so
 * historical component records remain readable; the official signed GNC
 * seeker configuration owns all current execution behaviour.
 *
 * @req SR-SEE-WIRE-001 SR-SEE-WIRE-002
 */
export type SeekerKindUi =
  | 'IR'
  | 'RFActive'
  | 'RFSemiActive'
  | 'Optical'
  | 'Multispectral'

export const SEEKER_KIND_OPTIONS: ReadonlyArray<{
  value: SeekerKindUi
  label: string
  hint: string
}> = Object.freeze([
  {
    value: 'IR',
    label: 'IR (passive)',
    hint: 'Angle-only, narrow FOV, no range.',
  },
  {
    value: 'RFActive',
    label: 'RF active',
    hint: 'Onboard radar — angle + range.',
  },
  {
    value: 'RFSemiActive',
    label: 'RF semi-active',
    hint: 'Illuminator-cued — angle + range, jam-prone.',
  },
  {
    value: 'Optical',
    label: 'Optical (visible)',
    hint: 'Daylight gated, angle-only.',
  },
  {
    value: 'Multispectral',
    label: 'Multispectral',
    hint: 'IR + visible fused, angle-only.',
  },
])

export interface ComponentsConfig {
  fc: string | null
  imu: string | null
  gps: string | null
  baro: string | null
  mag: string | null
  pitot: string | null
  seeker: string | null
  battery: string | null
  radio: string | null
  motors: (string | null)[]
  finActuators: (string | null)[]
  hasTVC: boolean
  hasRCS: boolean
  /**
   * Historical only. Never forwarded to a run; use the signed GNC seeker.
   */
  seekerKind: SeekerKindUi | null
  /**
   * Historical only. Never forwarded to a run; Mission owns the target.
   */
  targetPositionNed: [number, number, number] | null
  /**
   * Historical only. Mission target pose/motion is the sole run authority.
   */
  targetVelocityNed: [number, number, number] | null
  targetAccelerationNed: [number, number, number] | null
  /**
   * Historical only. Never forwarded to a run; signed GNC actuators own RCS.
   *
   * @req SR-RCS-WIRE-001 SR-RCS-WIRE-002
   */
  rcsConfig: RcsConfigUi | null
}

/**
 * J-R3.6.7 — Cold-gas RCS per-thruster spec (UI shape).
 *
 * Mirror of `RcsThrusterSpecRequest` in `@/api/sim.ts`. The wizard
 * captures direction + position + thrust + Isp + minimum pulse
 * width. `direction_body` is normalised server-side, so any non-zero
 * vector is acceptable.
 */
export interface RcsThrusterUi {
  name: string
  direction_body: [number, number, number]
  position_body: [number, number, number]
  nominal_thrust_N: number
  specific_impulse_s: number
  min_pulse_width_s: number
}

/**
 * J-R3.6.7 — Cold-gas RCS full config (UI shape).
 *
 * Mirror of `RcsOverrideRequest` (wire shape).
 */
export interface RcsConfigUi {
  thrusters: RcsThrusterUi[]
  /** Tank gas charge / regulator state. */
  tank_volume_m3: number
  regulator_pressure_Pa: number
  shutoff_pressure_Pa: number
  /** Tank temperature (K) — usually ambient 293.15. */
  tank_temperature_K: number
  /** 1.0 = isothermal, 1.4 = adiabatic N2. */
  gamma_adiabatic: number
  initial_propellant_mass_kg: number
}

/**
 * Canonical six-thruster RCS array: one ± pair for roll, pitch, and yaw.
 * The order matches the native RCSAllocator pulse vector exactly:
 * [roll+, roll−, pitch+, pitch−, yaw+, yaw−].
 */
export function freshRcsConfig(): RcsConfigUi {
  const armBack: [number, number, number] = [-0.5, 0, 0]
  const armSide: [number, number, number] = [0, 0.5, 0]
  return {
    thrusters: [
      {
        name: 'roll-positive',
        direction_body: [0, 0, +1],
        position_body: armSide,
        nominal_thrust_N: 10,
        specific_impulse_s: 70,
        min_pulse_width_s: 0.005,
      },
      {
        name: 'roll-negative',
        direction_body: [0, 0, -1],
        position_body: armSide,
        nominal_thrust_N: 10,
        specific_impulse_s: 70,
        min_pulse_width_s: 0.005,
      },
      {
        name: 'pitch-positive',
        direction_body: [0, 0, +1],
        position_body: armBack,
        nominal_thrust_N: 10,
        specific_impulse_s: 70,
        min_pulse_width_s: 0.005,
      },
      {
        name: 'pitch-negative',
        direction_body: [0, 0, -1],
        position_body: armBack,
        nominal_thrust_N: 10,
        specific_impulse_s: 70,
        min_pulse_width_s: 0.005,
      },
      {
        name: 'yaw-positive',
        direction_body: [0, -1, 0],
        position_body: armBack,
        nominal_thrust_N: 10,
        specific_impulse_s: 70,
        min_pulse_width_s: 0.005,
      },
      {
        name: 'yaw-negative',
        direction_body: [0, +1, 0],
        position_body: armBack,
        nominal_thrust_N: 10,
        specific_impulse_s: 70,
        min_pulse_width_s: 0.005,
      },
    ],
    tank_volume_m3: 0.003,
    regulator_pressure_Pa: 2.0e6,
    shutoff_pressure_Pa: 0.5e6,
    tank_temperature_K: 293.15,
    gamma_adiabatic: 1.0,
    initial_propellant_mass_kg: 0.5,
  }
}

export function freshComponentsConfig(): ComponentsConfig {
  return {
    fc: null,
    imu: null,
    gps: null,
    baro: null,
    mag: null,
    pitot: null,
    seeker: null,
    battery: null,
    radio: null,
    motors: [],
    finActuators: [],
    hasTVC: false,
    hasRCS: false,
    seekerKind: null,
    targetPositionNed: null,
    targetVelocityNed: null,
    targetAccelerationNed: null,
    rcsConfig: null,
  }
}

/** UI metadata for a slot — labels, hints, icons. */
export interface ComponentSlotMeta {
  category: SingleComponentCategory
  label: string
  hint: string
  /** True when the field is required for a complete artifact. */
  required: boolean
}

export const COMPONENT_SLOTS: readonly ComponentSlotMeta[] = Object.freeze([
  { category: 'fc', label: 'Flight computer', hint: 'Main MCU running the GNC stack.', required: true },
  { category: 'imu', label: 'IMU', hint: 'Inertial measurement — accel + gyro.', required: true },
  { category: 'gps', label: 'GPS', hint: 'Position fix; mostly ground-station fallback.', required: false },
  { category: 'baro', label: 'Barometer', hint: 'Altitude via pressure.', required: false },
  { category: 'mag', label: 'Magnetometer', hint: 'Heading aid for low-dynamic phases.', required: false },
  { category: 'pitot', label: 'Pitot', hint: 'Airspeed sensor.', required: false },
  { category: 'seeker', label: 'Seeker', hint: 'Terminal-phase target tracker (IIR/ARH/SAL).', required: false },
  { category: 'battery', label: 'Battery', hint: 'Avionics power source.', required: true },
  { category: 'radio', label: 'Radio', hint: 'Telemetry / command link.', required: false },
])
