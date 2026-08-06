<script setup lang="ts">
/**
 * Stage 3 — GNC Live Lab — Fault Injection panel.
 *
 * Implements `J-GNC-LIVE-LAB.FAULT` (Path A per FAULT_INJECTION_MASTER_PLAN
 * v1.2 §0.5 UI Consumer Map). Closes `MOCK_DEBT::sensors-faults-wizard-
 * editor-pending` — the 4 sensor faults whose backend shipped in
 * J-SENSOR-FAULT-INJECTION (2026-06-04) but whose wizard editor had no
 * operator surface.
 *
 * Pattern: mirrors `GncMonteCarloPanel` (semi-hidden, dashed amber border,
 * open-by-default operational surface). UNLIKE the MC panel, this one does
 * NOT take a `buildRequest` prop — it mutates the current Live Lab GNC draft
 * fault holders directly. `GncFlowView::buildCurrentRequest` forwards those
 * holders into the run request ⇒ no new wire, Rule #20 bit-exact when no
 * fault is authored (faults stays null).
 *
 * Faults vs Dispersions split (§0.5 master plan):
 *   * Faults  (this panel)  — discrete event (yes/no) — injected in ONE
 *     run, viewed against the baseline reference in the same Live Lab
 *     comparison chart
 *   * Dispersions (MC panel) — continuous sigma — sampled over 1000+
 *     runs to compute CEP / robustness statistics
 *
 * The original 4 sensor sub-faults (Path A) remain:
 *   1. Gyro stuck       — axis x/y/z freezes from t_start_s onward
 *   2. GPS dropout      — between t_start_s and t_end_s, fix rejected
 *   3. Mag anomaly      — heading bias magnitude_deg from t_start_s
 *   4. IMU saturate     — between t_start_s and t_end_s, accel + gyro clip
 *
 * Later phases add actuator, engine, separation, FCS, communications, power,
 * and environment injections; all remain operational test inputs, not source
 * catalog edits.
 *
 * Each sub-fault has its own `<details>` block + an enable checkbox. When
 * disabled, the sub-fault is written as `null` into the draft (Rule #20 —
 * disabled state = bit-exact with pre-fix draft). The header badge counts
 * how many sub-faults are currently armed.
 *
 * Rule #94 — progressive disclosure: the operational shell is visible by
 * default, while each row reveals its fields only after the operator arms it.
 * Rule #36 — every value tracks to the draft (or `null` for unauthored);
 * no fabricated defaults; defaults are sensible-but-visibly-derived
 * (`t_start_s = 1.0`, `t_end_s = 3.0`, etc).
 * Rule #13 — invalid window (t_end ≤ t_start) surfaces 422 from the
 * server-side validator (`_FaultGpsDropout._window_valid`,
 * `_FaultImuSaturate._window_valid`); the panel shows a per-row error
 * note as a hint but does not gate the wire (the server is the truth).
 *
 * @req Rule #1 Rule #12 Rule #13 Rule #14 Rule #20 Rule #23 Rule #36
 *      Rule #47 Rule #94
 */
import { computed, ref } from 'vue'
import { Bug } from 'lucide-vue-next'

import { t } from '@/i18n/useI18n'
import { deepClone } from '@/lib/deepClone'
import { useGncStore } from '@/stores/useGncStore'
import type {
  SensorSelectionSpec,
  SensorFaultInjection,
  AllocationSpec,
  ActuatorFaultInjection,
  PogoFault,
  RecontactTrackingFault,
  PlumeImpingementFault,
  SeparationFault,
  AsymmetricSeparationFault,
  BoltFailureFault,
  FairingFailureFault,
  DropTankFailureFault,
} from '@/types/gnc'
import { defaultAllocationSpec } from '@/types/gnc'
import {
  DEFAULT_SENSOR_NOISE_MULTIPLIERS,
  DEFAULT_SENSOR_PER_PHASE,
} from '@/types/gnc'

const gnc = useGncStore()

const props = withDefaults(
  defineProps<{
    catalogReferenceLocked?: boolean
  }>(),
  {
    catalogReferenceLocked: false,
  },
)

// ── Draft access ─────────────────────────────────────────────────────

// Mirror of GncSensorsCard.DEFAULT_SENSORS minimal seed — populated only
// the first time the operator enables any fault. Rule #94: never write
// a partial-author shape into the store. Built from the SHARED canonical
// constants (Rule #23) so this panel can never re-introduce a stale mask
// or a removed kind (the pre-2026-07-01 inline literal still carried the
// removed `pitot`, which 422'd `SensorsConfig` the moment a fault was
// enabled before the Sensors card was touched).
const DEFAULT_SENSORS: SensorSelectionSpec = {
  mode: 'ideal',
  perPhase: {
    boost: { ...DEFAULT_SENSOR_PER_PHASE.boost },
    coast: { ...DEFAULT_SENSOR_PER_PHASE.coast },
    terminal: { ...DEFAULT_SENSOR_PER_PHASE.terminal },
  } as SensorSelectionSpec['perPhase'],
  noiseMultipliers: { ...DEFAULT_SENSOR_NOISE_MULTIPLIERS } as SensorSelectionSpec['noiseMultipliers'],
  imu: null,
  baro: null,
  mag: null,
  gps: null,
  faults: null,
}

function ensureSeed(): SensorSelectionSpec {
  if (gnc.draft.sensors === null || gnc.draft.sensors === undefined) {
    gnc.update({ sensors: deepClone(DEFAULT_SENSORS) })
  }
  return gnc.draft.sensors as SensorSelectionSpec
}

function ensureFaultsHolder(): NonNullable<SensorFaultInjection> {
  const seeded = ensureSeed()
  if (seeded.faults === null || seeded.faults === undefined) {
    seeded.faults = {}
  }
  return seeded.faults
}

const faults = computed<SensorFaultInjection>(
  () => gnc.draft.sensors?.faults ?? {},
)

// ── Actuator fault access (J-FAULT.2.1, Phase 2 taxonomy B) ──────────
//
// Actuator faults live on `gnc.draft.allocation.faults` (NOT sensors) —
// they target the ActuatorModel the allocator drives. Mirror of the
// sensor holder pattern but on the allocation config. Rule #94: only
// seed a default allocation the first time the operator enables a fault.

function ensureAllocationSeed(): AllocationSpec {
  if (gnc.draft.allocation === null || gnc.draft.allocation === undefined) {
    gnc.update({ allocation: deepClone(defaultAllocationSpec()) })
  }
  return gnc.draft.allocation as AllocationSpec
}

function ensureActuatorFaultsHolder(): NonNullable<ActuatorFaultInjection> {
  const seeded = ensureAllocationSeed()
  if (seeded.faults === null || seeded.faults === undefined) {
    seeded.faults = {}
  }
  return seeded.faults
}

const actuatorFaults = computed<ActuatorFaultInjection>(
  () => gnc.draft.allocation?.faults ?? {},
)

// ── Enable flags (reactive mirrors of "is the sub-fault non-null?") ──

const gyroStuckEnabled = computed<boolean>(() => faults.value.gyroStuck != null)
const gpsDropoutEnabled = computed<boolean>(() => faults.value.gpsDropout != null)
const magAnomalyEnabled = computed<boolean>(() => faults.value.magAnomaly != null)
const imuSaturateEnabled = computed<boolean>(() => faults.value.imuSaturate != null)
// J-FAULT.1.5 — taxonomy A.5.
const imuBiasWalkEnabled = computed<boolean>(() => faults.value.imuBiasWalk != null)
// J-FAULT.1.6 — taxonomy A.6.
const gpsPositionJumpEnabled = computed<boolean>(() => faults.value.gpsPositionJump != null)
// J-FAULT.1.7 — taxonomy A.7.
const baroDriftEnabled = computed<boolean>(() => faults.value.baroDrift != null)
// J-FAULT.1.8 — taxonomy A.8.
const pitotBlockedEnabled = computed<boolean>(() => faults.value.pitotBlocked != null)
// No live Pitot/airspeed measurement consumer exists yet.  Persisted drafts
// may still contain the old block, so keep an armed checkbox enabled only long
// enough for the operator to disarm it; never allow a new dead configuration.
const pitotBlockedAvailable = false
// J-FAULT.2.1 — taxonomy B.1 (actuator servo stuck).
const servoStuckEnabled = computed<boolean>(() => actuatorFaults.value.servoStuck != null)
// J-FAULT.2.1B — taxonomy B.2 (actuator servo runaway).
const servoRunawayEnabled = computed<boolean>(() => actuatorFaults.value.servoRunaway != null)
// J-FAULT.2.1C — taxonomy B.3 (actuator servo rate limited).
const servoRateLimitedEnabled = computed<boolean>(
  () => actuatorFaults.value.servoRateLimited != null,
)
// J-FAULT.2.2 — taxonomy B.4 (TVC nozzle stuck at 2-axis target).
const tvcStuckEnabled = computed<boolean>(() => actuatorFaults.value.tvcStuck != null)
const tvcStuckAvailable = false
// J-FAULT.2.4 — taxonomy B.6 (RCS thruster valve stuck open, bleeding gas).
const rcsStuckOpenEnabled = computed<boolean>(
  () => actuatorFaults.value.rcsStuckOpen != null,
)
// J-FAULT.2.4 — taxonomy B.7 (RCS thruster valve failed off / driver blown).
const rcsFailedOffEnabled = computed<boolean>(
  () => actuatorFaults.value.rcsFailedOff != null,
)

// J-FAULT.2.3 — taxonomy B.5 (PERMANENT fin loss — flight_essential physics).
const finLossEnabled = computed<boolean>(
  () => actuatorFaults.value.finLoss != null,
)

// J-FAULT.3.4 — taxonomy C.6 (PERMANENT Pogo oscillation — flight_essential
// physics). SIBLING of fin_loss (B.5): also routes through a SEPARATE wire
// (`Simulator.set_pogo_event` via `pogo_resolver.apply_pogo_to_simulator`),
// NOT through `ActuatorFaultConfig` or any `EngineFaultConfig`. UNLIKE
// fin_loss (which lives on `allocation.faults` for UX grouping with the
// actuator faults), Pogo lives on `gnc.draft.pogoFault` directly because
// the C++ destination is the per-tick THRUST path, not the actuator path
// — it's engine-adjacent rather than actuator-adjacent. useSimStore maps
// `gnc.draft.pogoFault` → `runReq.pogoFault` (Rule #14 mirror of Pydantic
// `RunRequest.pogo_fault`).
const pogoFault = computed<PogoFault | null>(() => gnc.draft.pogoFault)
const pogoEnabled = computed<boolean>(() => gnc.draft.pogoFault != null)

// J-FAULT.4.1 — taxonomy D.1 (PERMANENT recontact tracking — flight_essential
// post-separation physics). SIBLING of fin_loss (B.5) + Pogo (C.6): also routes
// through a SEPARATE wire (`Simulator.set_recontact_tracking_event` via
// `recontact_resolver.apply_recontact_to_simulator`), NOT through
// `ActuatorFaultConfig` or `EngineFaultConfig`. Lives on `gnc.draft.recontactFault`
// directly (no SeparationFaultInjection holder yet — deferred to J-FAULT.5.x).
// The C++ destination is the per-tick STEP body, not the actuator or thrust
// path — it's separation-adjacent (a permanent physics class that tracks the
// separated lower stage's ballistic trajectory + computes CPA vs the upper
// stage). useSimStore maps `gnc.draft.recontactFault` → `runReq.recontactFault`
// (Rule #14 mirror of Pydantic `RunRequest.recontact_fault`).
const recontactFault = computed<RecontactTrackingFault | null>(
  () => gnc.draft.recontactFault,
)
const recontactEnabled = computed<boolean>(() => gnc.draft.recontactFault != null)

// J-FAULT.4.2 — taxonomy D.2 (PERMANENT plume impingement — flight_essential
// physics). SIBLING of D.1 recontact tracking (D.2 needs D.1's
// separated-body position to evaluate the cone). Routes through a SEPARATE
// wire (`Simulator.set_plume_impingement_event` via
// `plume_resolver.apply_plume_to_simulator`), NOT through ActuatorFaultConfig
// or EngineFaultConfig. Lives on `gnc.draft.plumeImpingementFault` directly
// (NOT under any holder — same reason as recontactFault: no
// SeparationFaultInjection holder framework exists yet; will land in
// J-FAULT.5.x for D.4-D.7 transient injectors).
//
// D.1 dependency: when D.1 is NOT armed, the Simulator passes a sentinel
// non-finite separated-body position and the plume model short-circuits
// (Rule #12 NaN-safe) — the model captures intent but produces no flux
// until D.1 is also armed. The UI surfaces this via a per-fault info
// badge below.
//
// useSimStore maps `gnc.draft.plumeImpingementFault` →
// `runReq.plumeImpingementFault` (Rule #14 mirror of Pydantic
// `RunRequest.plume_impingement_fault`).
const plumeFault = computed<PlumeImpingementFault | null>(
  () => gnc.draft.plumeImpingementFault,
)
const plumeEnabled = computed<boolean>(
  () => gnc.draft.plumeImpingementFault != null,
)

// J-FAULT.4.3 — taxonomy D.3 (PERMANENT tumble dynamics — flight_essential
// post-separation rigid-body angular dynamics, NOT a transient injector).
// Routes through Simulator.set_tumble_event via tumble_resolver.apply_
// tumble_to_simulator (sibling pattern of D.1 recontact + D.2 plume).
// useSimStore maps gnc.draft.tumbleFault → runReq.tumble_fault
// (Rule #14 mirror of Pydantic _FaultTumble). Rule #41 quantity handoff:
// separation event → tumble onset + initial angular rate (operator authors
// based on residual gimbal/RCS torque before stage cutoff).
const tumbleEnabled = computed<boolean>(() => gnc.draft.tumbleFault != null)

// J-FAULT.5 — Phase 5 (taxonomy D.4-D.7, 2026-06-07) separation fault
// injection. Bundles 4 independent Optional sub-faults — operator can
// arm any subset on the same run. useSimStore maps
// gnc.draft.separationFault → runReq.separation_fault (Rule #14 mirror
// of Pydantic _FaultSeparation). The 4 sub-faults are transient
// design-only injectors (NOT permanent physics like D.1-D.3); they
// hook the existing mass_model_->execute_separation event chain at
// two points (BEFORE for D.5/D.6/D.7 suppression, AFTER for D.4 kick).
const separationFault = computed<SeparationFault | null>(
  () => gnc.draft.separationFault,
)
const asymmetricSeparationEnabled = computed<boolean>(
  () => gnc.draft.separationFault?.asymmetric != null,
)
const boltFailureEnabled = computed<boolean>(
  () => gnc.draft.separationFault?.boltFailure != null,
)
const fairingFailureEnabled = computed<boolean>(
  () => gnc.draft.separationFault?.fairingFailure != null,
)
const dropTankFailureEnabled = computed<boolean>(
  () => gnc.draft.separationFault?.dropTankFailure != null,
)

// J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.5 — Phase 3 engine faults (Category C).
// Holder is `gnc.draft.engineFaults` (sibling of `gnc.draft.allocation.faults`
// for the actuator holder; sibling of `gnc.draft.pogoFault` for the permanent
// Pogo physics). useSimStore maps `gnc.draft.engineFaults` → `runReq.engine_
// faults` → Pydantic `EngineFaultInjection` (Rule #14). Sub-faults:
//   * C.1 flameout (Pattern A — direct engine cutoff via set_burn_terminator_s)
//   * C.7 combustion_instability (Pattern B — scalar multiplier accumulator)
const engineFaults = computed<NonNullable<typeof gnc.draft.engineFaults>>(() => {
  return (
    gnc.draft.engineFaults ?? {
      flameout: null,
      combustionInstability: null,
      thrustScale: null,
      thrustAsymmetry: null,
    }
  )
})
const flameoutEnabled = computed<boolean>(
  () => engineFaults.value.flameout != null,
)
const combustionInstabilityEnabled = computed<boolean>(
  () => engineFaults.value.combustionInstability != null,
)
// J-FAULT.3.2 — Engine C.2/C.3 thrust_scale + C.4 thrust_asymmetry.
const thrustScaleEnabled = computed<boolean>(
  () => engineFaults.value.thrustScale != null,
)
const thrustAsymmetryEnabled = computed<boolean>(
  () => engineFaults.value.thrustAsymmetry != null,
)
// J-FAULT.3.3 — Engine C.5 nozzle_burn_through (progressive thrust
// loss via Isp degradation; Pattern A — direct engine mutation).
const nozzleBurnThroughEnabled = computed<boolean>(
  () => engineFaults.value.nozzleBurnThrough != null,
)

// J-FAULT.9 — Phase 9 FCS computer faults (Category H.1-H.4). Holder
// is `gnc.draft.fcsFault` (sibling of `gnc.draft.engineFaults` +
// `gnc.draft.separationFault`). useSimStore maps `gnc.draft.fcsFault`
// → `runReq.fcs_fault` → Pydantic `_FaultFcs` (Rule #14). 4 armable
// sub-faults; memory ECC error was removed permanently 2026-06-19 (host
// sim cannot model STM32H7 ECC). The Simulator owns the FcsFaultManager + queries it
// at 3 hook points per tick (pre-tick state actions + snapshot
// corruption + perturbed dt).
const fcsFault = computed<NonNullable<typeof gnc.draft.fcsFault>>(() => {
  return (
    gnc.draft.fcsFault ?? {
      watchdogTimeout: null,
      mathNan: null,
      stackOverflow: null,
      wcetViolation: null,
    }
  )
})
const watchdogTimeoutEnabled = computed<boolean>(
  () => fcsFault.value.watchdogTimeout != null,
)
const mathNanEnabled = computed<boolean>(
  () => fcsFault.value.mathNan != null,
)
const stackOverflowEnabled = computed<boolean>(
  () => fcsFault.value.stackOverflow != null,
)
const wcetViolationEnabled = computed<boolean>(
  () => fcsFault.value.wcetViolation != null,
)

// J-FAULT.7 — Phase 7 Communications faults (F.1-F.5). Holder is
// `gnc.draft.commsFault` (sibling of `gnc.draft.fcsFault` +
// `gnc.draft.engineFaults` + `gnc.draft.separationFault`). useSimStore
// maps `gnc.draft.commsFault` → `runReq.comms_fault` → Pydantic
// `_FaultComms` (Rule #14). HONEST SCOPE (Rule #36): callsite wiring
// deferred (MOCK_DEBT::comms-can-bus-drop-callsite-wiring-pending +
// comms-uart-corruption-frame-mangle-pending + comms-telemetry-loss-
// ws-rest-gate-pending + comms-gps-spoofing-nav-backend-wire-pending +
// comms-gps-jamming-ekf-skip-pending). Today the manager exposes flags
// + counters only.
const commsFault = computed<NonNullable<typeof gnc.draft.commsFault>>(() => {
  return (
    gnc.draft.commsFault ?? {
      canBusDrop: null,
      uartCorruption: null,
      telemetryLoss: null,
      gpsSpoofing: null,
      gpsJamming: null,
    }
  )
})
const canBusDropEnabled = computed<boolean>(
  () => commsFault.value.canBusDrop != null,
)
const uartCorruptionEnabled = computed<boolean>(
  () => commsFault.value.uartCorruption != null,
)
const uartCorruptionAvailable = false
const telemetryLossEnabled = computed<boolean>(
  () => commsFault.value.telemetryLoss != null,
)
const gpsSpoofingEnabled = computed<boolean>(
  () => commsFault.value.gpsSpoofing != null,
)
const gpsSpoofingAvailable = false
const gpsJammingEnabled = computed<boolean>(
  () => commsFault.value.gpsJamming != null,
)
const gpsJammingAvailable = false

// J-FAULT.8 — Phase 8 Power faults (G.1-G.3). Holder is
// `gnc.draft.powerFault`. useSimStore maps `gnc.draft.powerFault` →
// `runReq.power_fault` → Pydantic `_FaultPower` (Rule #14). HONEST
// SCOPE (Rule #36): the SimInaSource HAL hook that feeds the FCS
// brownout monitor is deferred (MOCK_DEBT::power-fault-fcs-brownout-
// wire-pending). Today the perturbed voltage is observable via the
// PowerFaultManager's `bus_voltage_V()` + `is_brownout()` accessors
// only. Zero RNG by design (G.1 linear, G.2 step, G.3 fixed pulse).
const powerFault = computed<NonNullable<typeof gnc.draft.powerFault>>(() => {
  return (
    gnc.draft.powerFault ?? {
      batterySag: null,
      busUndervoltage: null,
      powerSurge: null,
    }
  )
})
const batterySagEnabled = computed<boolean>(
  () => powerFault.value.batterySag != null,
)
const busUndervoltageEnabled = computed<boolean>(
  () => powerFault.value.busUndervoltage != null,
)
const powerSurgeEnabled = computed<boolean>(
  () => powerFault.value.powerSurge != null,
)

// J-FAULT.10 — Phase 10 Environment faults (I.1-I.4). Holder is
// `gnc.draft.environmentFault`. useSimStore maps `gnc.draft.
// environmentFault` to `RunRequest.environment_fault` → Pydantic
// `_FaultEnvironment` (Rule #14). HONEST SCOPE (Rule #36): the
// AerodynamicsModel wind input + AtmosphereModel density lookup +
// sensor noise pipelines + GPS skip + mag noise + ECC rate hooks are
// all deferred (MOCK_DEBT::env-fault-* — 6 entries). Today the
// perturbations are observable via the EnvironmentFaultManager's
// `wind_perturbation_ned()` + `density_multiplier()` +
// `is_sensor_jammed()` + `solar_severity()` accessors only. Zero RNG
// by design (all 4 are deterministic atmospheric perturbations).
const environmentFault = computed<NonNullable<typeof gnc.draft.environmentFault>>(() => {
  return (
    gnc.draft.environmentFault ?? {
      windGust: null,
      thermalLayer: null,
      emiInterference: null,
      solarFlare: null,
    }
  )
})
const windGustEnabled = computed<boolean>(
  () => environmentFault.value.windGust != null,
)
const thermalLayerEnabled = computed<boolean>(
  () => environmentFault.value.thermalLayer != null,
)
const emiInterferenceEnabled = computed<boolean>(
  () => environmentFault.value.emiInterference != null,
)
const solarFlareEnabled = computed<boolean>(
  () => environmentFault.value.solarFlare != null,
)

const activeCount = computed<number>(() => {
  let n = 0
  if (gyroStuckEnabled.value) n += 1
  if (gpsDropoutEnabled.value) n += 1
  if (magAnomalyEnabled.value) n += 1
  if (imuSaturateEnabled.value) n += 1
  if (imuBiasWalkEnabled.value) n += 1
  if (gpsPositionJumpEnabled.value) n += 1
  if (baroDriftEnabled.value) n += 1
  if (pitotBlockedEnabled.value) n += 1
  if (servoStuckEnabled.value) n += 1
  if (servoRunawayEnabled.value) n += 1
  if (servoRateLimitedEnabled.value) n += 1
  if (tvcStuckEnabled.value) n += 1
  if (rcsStuckOpenEnabled.value) n += 1
  if (rcsFailedOffEnabled.value) n += 1
  if (finLossEnabled.value) n += 1
  if (pogoEnabled.value) n += 1
  // J-FAULT.4.1 — recontact tracking permanent post-separation physics
  // (Phase 4 D.1, parallel to Agents 2 + 4 working on D.2 + D.3).
  if (recontactEnabled.value) n += 1
  // J-FAULT.4.2 — plume impingement permanent post-separation physics
  // (Phase 4 D.2, sibling of D.1). D.1 dependency: model captures
  // intent + counts toward activeCount even when D.1 is unarmed, but
  // produces no flux until D.1 is also armed (the wizard surfaces
  // the dependency via an info badge in the plume sub-section).
  if (plumeEnabled.value) n += 1
  // J-FAULT.4.3 — tumble dynamics permanent post-separation physics
  // (sibling of D.1 + D.2). +1 when armed.
  if (tumbleEnabled.value) n += 1
  // J-FAULT.5 — Phase 5 separation faults (D.4-D.7). +1 per armed
  // sub-fault. The 4 are independent.
  if (asymmetricSeparationEnabled.value) n += 1
  if (boltFailureEnabled.value) n += 1
  if (fairingFailureEnabled.value) n += 1
  if (dropTankFailureEnabled.value) n += 1
  if (flameoutEnabled.value) n += 1
  if (combustionInstabilityEnabled.value) n += 1
  if (thrustScaleEnabled.value) n += 1
  if (thrustAsymmetryEnabled.value) n += 1
  if (nozzleBurnThroughEnabled.value) n += 1
  // J-FAULT.9 — Phase 9 FCS computer faults. +1 per armed sub-fault.
  if (watchdogTimeoutEnabled.value) n += 1
  if (mathNanEnabled.value) n += 1
  if (stackOverflowEnabled.value) n += 1
  if (wcetViolationEnabled.value) n += 1
  // J-FAULT.7 — Phase 7 Communications faults. +1 per armed sub-fault.
  if (canBusDropEnabled.value) n += 1
  if (uartCorruptionEnabled.value) n += 1
  if (telemetryLossEnabled.value) n += 1
  if (gpsSpoofingEnabled.value) n += 1
  if (gpsJammingEnabled.value) n += 1
  // J-FAULT.8 — Phase 8 Power faults. +1 per armed sub-fault.
  if (batterySagEnabled.value) n += 1
  if (busUndervoltageEnabled.value) n += 1
  if (powerSurgeEnabled.value) n += 1
  // J-FAULT.10 — Phase 10 Environment faults. +1 per armed sub-fault.
  if (windGustEnabled.value) n += 1
  if (thermalLayerEnabled.value) n += 1
  if (emiInterferenceEnabled.value) n += 1
  if (solarFlareEnabled.value) n += 1
  return n
})

// ── Toggle handlers — write/clear the sub-fault block ────────────────

function toggleGyroStuck(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureFaultsHolder()
  if (checked) {
    holder.gyroStuck = { tStartS: 1.0, axis: 'x' }
  } else {
    holder.gyroStuck = null
  }
}

function toggleGpsDropout(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureFaultsHolder()
  if (checked) {
    holder.gpsDropout = { tStartS: 1.0, tEndS: 3.0 }
  } else {
    holder.gpsDropout = null
  }
}

function toggleMagAnomaly(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureFaultsHolder()
  if (checked) {
    holder.magAnomaly = { tStartS: 1.0, magnitudeDeg: 10 }
  } else {
    holder.magAnomaly = null
  }
}

function toggleImuSaturate(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureFaultsHolder()
  if (checked) {
    holder.imuSaturate = { tStartS: 1.0, tEndS: 3.0 }
  } else {
    holder.imuSaturate = null
  }
}

function toggleGpsPositionJump(event: Event): void {
  // J-FAULT.1.6 — taxonomy A.6 (GPS multipath / urban-canyon).
  // Default seed picks a SINGLE non-zero axis (delta_n_m = 50 m,
  // typical urban-canyon multipath magnitude) to satisfy the
  // server-side _at_least_one_axis_nonzero validator on enable.
  // The operator then edits up to 3 NED axes.
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureFaultsHolder()
  if (checked) {
    holder.gpsPositionJump = {
      tStartS: 1.0,
      deltaNM: 50.0,
      deltaEM: 0.0,
      deltaDM: 0.0,
    }
  } else {
    holder.gpsPositionJump = null
  }
}

function toggleBaroDrift(event: Event): void {
  // J-FAULT.1.7 — taxonomy A.7 (barometer linear drift). Default
  // seed picks pressure_drift = 10 Pa/s (≈5 m altitude error after
  // 60s — the realistic chip-degradation case the taxonomy A.7
  // description targets) with altitude_drift = 0 so the operator
  // satisfies the _at_least_one_rate_nonzero validator on enable.
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureFaultsHolder()
  if (checked) {
    holder.baroDrift = {
      tStartS: 1.0,
      pressureDriftPaPerS: 10.0,
      altitudeDriftMPerS: 0.0,
    }
  } else {
    holder.baroDrift = null
  }
}

function togglePitotBlocked(event: Event): void {
  // J-FAULT.1.8 — taxonomy A.8 (pitot static-line blockage). Default
  // seed picks blocked_pressure_pa = 0 (total blockage — the
  // canonical operator scenario, simulates a frozen/iced static
  // port). UNLIKE the other 5 sensor faults, 0 is VALID here so
  // no _at_least_one_*_nonzero validator on the Pydantic boundary.
  const checked = (event.target as HTMLInputElement).checked
  if (checked && !pitotBlockedAvailable) return
  const holder = ensureFaultsHolder()
  if (checked) {
    holder.pitotBlocked = {
      tStartS: 1.0,
      blockedPressurePa: 0.0,
    }
  } else {
    holder.pitotBlocked = null
  }
}

function toggleImuBiasWalk(event: Event): void {
  // J-FAULT.1.5 — taxonomy A.5 (linear drift). Default seed picks a
  // single non-zero axis (accel X = 0.05 m/s²/s) so the server-side
  // _FaultImuBiasWalk._at_least_one_axis_drifts validator does NOT
  // 422 immediately on enable. The operator then edits up to 6 axes.
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureFaultsHolder()
  if (checked) {
    holder.imuBiasWalk = {
      tStartS: 1.0,
      accelDriftXMS2PerS: 0.05,
      accelDriftYMS2PerS: 0,
      accelDriftZMS2PerS: 0,
      gyroDriftXRadSPerS: 0,
      gyroDriftYRadSPerS: 0,
      gyroDriftZRadSPerS: 0,
    }
  } else {
    holder.imuBiasWalk = null
  }
}

function toggleServoStuck(event: Event): void {
  // J-FAULT.2.1 — taxonomy B.1 (actuator servo stuck). Default seed
  // jams fin 0 at +5.7° (0.1 rad) from t = 1.0 s — a single-fin lock
  // that exercises the allocator's cross-axis compensation + Rule #18
  // controller robustness to actuator loss. finIdx is 0-based [0, 3].
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureActuatorFaultsHolder()
  if (checked) {
    holder.servoStuck = {
      tStartS: 1.0,
      finIdx: firstAvailableServoFin('servoStuck', 0),
      jamAngleRad: 0.1,
    }
  } else {
    holder.servoStuck = null
  }
}

function toggleServoRunaway(event: Event): void {
  // J-FAULT.2.1B — taxonomy B.2 (actuator servo runaway). Default seed
  // drives fin 1 to +delta_max (direction=+1) from t = 1.0 s — picks a
  // DIFFERENT fin than the servoStuck default (fin 0) so the operator
  // can arm BOTH faults simultaneously to test the allocator's worst-
  // case cross-axis compensation against TWO simultaneously-lost fins
  // (Rule #18). The magnitude is the model's delta_max — not editable
  // (per AIAA-G-077 §5.4 servo runaway IS the mechanical-stop drive).
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureActuatorFaultsHolder()
  if (checked) {
    holder.servoRunaway = {
      tStartS: 1.0,
      finIdx: firstAvailableServoFin('servoRunaway', 1),
      direction: 1,
    }
  } else {
    holder.servoRunaway = null
  }
}

function toggleServoRateLimited(event: Event): void {
  // J-FAULT.2.1C — taxonomy B.3 (actuator servo rate limited). Default
  // seed throttles fin 2 to 0.5 rad/s (~28.6°/s) from t = 1.5 s — picks
  // a DIFFERENT fin than servoStuck (fin 0) + servoRunaway (fin 1) so
  // the operator can arm all THREE faults simultaneously to test the
  // worst-case scenario (3 of 4 fins degraded, allocator must
  // compensate from a single healthy fin — Rule #18). The 0.5 rad/s cap
  // is well below the typical 300°/s ≈ 5.24 rad/s tactical missile
  // nominal so it unambiguously degrades bandwidth without freezing the
  // fin (≥ 28°/s is still useful slew).
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureActuatorFaultsHolder()
  if (checked) {
    holder.servoRateLimited = {
      tStartS: 1.5,
      finIdx: firstAvailableServoFin('servoRateLimited', 2),
      rateMaxRadS: 0.5,
    }
  } else {
    holder.servoRateLimited = null
  }
}

function toggleTvcStuck(event: Event): void {
  // J-FAULT.2.2 — taxonomy B.4 (TVC nozzle stuck at 2-axis target).
  // Default seed jams the gimbal at pitch=+0.05 rad (~2.9°) + yaw=0
  // from t = 2.0 s — a mild but unambiguously-perturbing scenario.
  // Pitch is the dominant axis on most ascent profiles + a non-zero
  // pitch jam at t=2s exercises the controller's response after the
  // initial gravity-turn pitch program has set the bus angle. yaw=0
  // is the default because most operator scenarios want to perturb
  // one axis first (the operator can edit either field to test
  // 2-axis simultaneous loss). t_start=2.0 s is LATER than the
  // servo defaults (1.0-1.5 s) so the operator can chain B.1-B.4
  // and watch them activate in distinct time windows.
  const checked = (event.target as HTMLInputElement).checked
  if (checked && !tvcStuckAvailable) return
  const holder = ensureActuatorFaultsHolder()
  if (checked) {
    holder.tvcStuck = {
      tStartS: 2.0,
      jamAnglePitchRad: 0.05,
      jamAngleYawRad: 0.0,
    }
  } else {
    holder.tvcStuck = null
  }
}

function togglePogo(event: Event): void {
  // J-FAULT.3.4 — taxonomy C.6 (PERMANENT Pogo longitudinal
  // oscillation — structural-propulsion feedback physics).
  // SIBLING of B.5 fin_loss: PERMANENT for the rest of the run (NO
  // Monte Carlo release like the transient injectors B.1-B.4 + B.6-
  // B.7). The UI surfaces this with the same "Permanent physics"
  // amber banner as fin_loss. Default seed picks:
  //   * tOnsetS = 4.0 s (LATER than fin_loss's 3.0 s so the operator
  //     can chain both permanent physics events in distinct time
  //     windows)
  //   * frequencyHz = 15 Hz (typical tactical-missile-class Pogo;
  //     Saturn V S-II was 5-7 Hz, Falcon 9 is 10-15 Hz, small
  //     tactical rockets sit at 15-25 Hz — 15 Hz is the safe-middle
  //     for a 38/38 fin-only catalog)
  //   * amplitudeFraction = 0.05 (5% modulation — typical S-II onset
  //     signature per Apollo TM-X-1419 §III)
  //   * dampingRatio = 0.05 (lightly damped structural mode).
  // Writes directly to gnc.draft.pogoFault (NOT under any holder).
  const checked = (event.target as HTMLInputElement).checked
  if (checked) {
    gnc.update({
      pogoFault: {
        tOnsetS: 4.0,
        frequencyHz: 15.0,
        amplitudeFraction: 0.05,
        dampingRatio: 0.05,
      },
    })
  } else {
    gnc.update({ pogoFault: null })
  }
}

// ── Field setters — typed proxies for v-model on optional sub-faults ─

function setGyroStartS(value: number): void {
  const f = faults.value.gyroStuck
  if (f) f.tStartS = Math.max(0, value)
}
function setGyroAxis(value: 'x' | 'y' | 'z'): void {
  const f = faults.value.gyroStuck
  if (f) f.axis = value
}

function setGpsStartS(value: number): void {
  const f = faults.value.gpsDropout
  if (f) f.tStartS = Math.max(0, value)
}
function setGpsEndS(value: number): void {
  const f = faults.value.gpsDropout
  if (f) f.tEndS = Math.max(0, value)
}

function setMagStartS(value: number): void {
  const f = faults.value.magAnomaly
  if (f) f.tStartS = Math.max(0, value)
}
function setMagMagnitudeDeg(value: number): void {
  const f = faults.value.magAnomaly
  if (f) f.magnitudeDeg = value
}

function setImuStartS(value: number): void {
  const f = faults.value.imuSaturate
  if (f) f.tStartS = Math.max(0, value)
}
function setImuEndS(value: number): void {
  const f = faults.value.imuSaturate
  if (f) f.tEndS = Math.max(0, value)
}

// J-FAULT.1.7 — baro drift setters. Drift rates accept any sign;
// the per-Pydantic clamp catches gross unit-confusion (±1e4 Pa/s
// or m/s). No client-side envelope clamp — the server is authority.
function setBaroDriftStartS(value: number): void {
  const f = faults.value.baroDrift
  if (f) f.tStartS = Math.max(0, value)
}
type BaroDriftRateField = 'pressureDriftPaPerS' | 'altitudeDriftMPerS'
function setBaroDriftRate(field: BaroDriftRateField, value: number): void {
  const f = faults.value.baroDrift
  if (f) f[field] = value
}

// J-FAULT.1.8 — pitot blocked setters. blocked_pressure_pa accepts
// 0 as VALID (canonical total blockage); no _at_least_one_*_nonzero
// validator unlike the other 5 sensor faults.
function setPitotBlockedStartS(value: number): void {
  const f = faults.value.pitotBlocked
  if (f) f.tStartS = Math.max(0, value)
}
function setPitotBlockedPressure(value: number): void {
  const f = faults.value.pitotBlocked
  if (f) f.blockedPressurePa = value
}

// J-FAULT.1.6 — GPS position-jump setters. tStartS is clamped to
// ≥0 like the other faults; NED offsets accept any sign (positive
// or negative jump). No client-side envelope clamp — the Pydantic
// boundary is the authority (Rule #32 envelope is enforced server-
// side at ±1e6 m, with the wizard's per-slider step suggesting the
// reasonable range to the operator).
function setGpsJumpStartS(value: number): void {
  const f = faults.value.gpsPositionJump
  if (f) f.tStartS = Math.max(0, value)
}
type GpsJumpAxisField = 'deltaNM' | 'deltaEM' | 'deltaDM'
function setGpsJumpDelta(field: GpsJumpAxisField, value: number): void {
  const f = faults.value.gpsPositionJump
  if (f) f[field] = value
}

// J-FAULT.1.5 — bias-walk setters. tStartS is clamped to ≥0 like the
// other faults; drift rates accept any sign (positive or negative
// drift) but no envelope clamp client-side — the server-side
// _FaultImuBiasWalk envelope is the authority (Rule #32).
function setBiasWalkStartS(value: number): void {
  const f = faults.value.imuBiasWalk
  if (f) f.tStartS = Math.max(0, value)
}
type BiasWalkAxisField =
  | 'accelDriftXMS2PerS'
  | 'accelDriftYMS2PerS'
  | 'accelDriftZMS2PerS'
  | 'gyroDriftXRadSPerS'
  | 'gyroDriftYRadSPerS'
  | 'gyroDriftZRadSPerS'
function setBiasWalkRate(field: BiasWalkAxisField, value: number): void {
  const f = faults.value.imuBiasWalk
  if (f && Number.isFinite(value)) {
    f[field] = Math.min(0.5, Math.max(-0.5, value))
  }
}

// ── Window-validity hints (mirror server `_window_valid` validator) ──

const gpsWindowError = computed<string | null>(() => {
  const f = faults.value.gpsDropout
  if (!f) return null
  if (f.tEndS <= f.tStartS) return t('gncFault.errWindow')
  return null
})

const imuWindowError = computed<string | null>(() => {
  const f = faults.value.imuSaturate
  if (!f) return null
  if (f.tEndS <= f.tStartS) return t('gncFault.errWindow')
  return null
})

// H8 (Rule #13 + #94): aria-invalid bindings for window-error inputs.
const gpsDropoutEndInvalid = computed(() => gpsWindowError.value !== null)
const imuSaturateEndInvalid = computed(() => imuWindowError.value !== null)

// ── Reset all — clear every fault back to null (= no faults) ──────────

// J-FAULT.2.1 — servo_stuck (B.1) field setters.
type ServoFaultKey = 'servoStuck' | 'servoRunaway' | 'servoRateLimited'
function servoFinUsedByOther(owner: ServoFaultKey, finIdx: number): boolean {
  const holder = actuatorFaults.value
  return (['servoStuck', 'servoRunaway', 'servoRateLimited'] as const)
    .some((key) => key !== owner && holder[key]?.finIdx === finIdx)
}
function firstAvailableServoFin(owner: ServoFaultKey, preferred: number): number {
  if (!servoFinUsedByOther(owner, preferred)) return preferred
  return [0, 1, 2, 3].find((idx) => !servoFinUsedByOther(owner, idx)) ?? preferred
}
function setServoStuckStartS(value: number): void {
  const f = actuatorFaults.value.servoStuck
  if (f) f.tStartS = Math.max(0, value)
}
function setServoStuckFinIdx(value: number): void {
  const f = actuatorFaults.value.servoStuck
  // Clamp to the 4-fin actuator range [0, 3] (matches the Pydantic
  // `_FaultServoStuck.fin_idx` ge=0/le=3 boundary).
  const finIdx = Math.min(3, Math.max(0, Math.round(value)))
  if (f && !servoFinUsedByOther('servoStuck', finIdx)) f.finIdx = finIdx
}
function setServoStuckJamAngle(value: number): void {
  const f = actuatorFaults.value.servoStuck
  // Sanity-clamp to ±90° (±1.5708 rad) to mirror the Pydantic bound;
  // the C++ ActuatorModel further clamps to its own delta_max/min.
  if (f) f.jamAngleRad = Math.min(1.5708, Math.max(-1.5708, value))
}

// ── J-FAULT.2.1B — servo_runaway setters ────────────────────────────
// `tStartS` + `finIdx` mirror servo_stuck (same constraints). The
// `direction` is the only new field — restricted to ±1 at the
// Pydantic boundary (a 0 direction would be a no-op runaway, rejected).
// The UI offers +1/-1 via a select; the setter coerces any other
// numeric input (defensive) to +1 to avoid sending a no-op to the
// server (Rule #13 mirror — refuse no-op faults at the boundary).
function setServoRunawayStartS(value: number): void {
  const f = actuatorFaults.value.servoRunaway
  if (f) f.tStartS = Math.max(0, value)
}
function setServoRunawayFinIdx(value: number): void {
  const f = actuatorFaults.value.servoRunaway
  const finIdx = Math.min(3, Math.max(0, Math.round(value)))
  if (f && !servoFinUsedByOther('servoRunaway', finIdx)) f.finIdx = finIdx
}
function setServoRunawayDirection(value: number): void {
  const f = actuatorFaults.value.servoRunaway
  // Pydantic rejects 0; coerce to +1 if the operator types anything
  // other than -1 or +1 (defensive client-side filter).
  if (f) f.direction = value === -1 ? -1 : 1
}

// ── J-FAULT.2.1C — servo_rate_limited setters ───────────────────────
// `tStartS` + `finIdx` mirror servo_stuck (same constraints). The
// `rateMaxRadS` is the only new field — restricted to `> 0` at the
// Pydantic boundary (`gt=0` + `@model_validator` rejects NaN/Inf).
// The setter clamps to a tiny epsilon (1e-6) to avoid sending a
// silent-jam-via-rate-zero to the server (Rule #13 mirror — refuse
// no-op faults at the boundary).
function setServoRateLimitedStartS(value: number): void {
  const f = actuatorFaults.value.servoRateLimited
  if (f) f.tStartS = Math.max(0, value)
}
function setServoRateLimitedFinIdx(value: number): void {
  const f = actuatorFaults.value.servoRateLimited
  const finIdx = Math.min(3, Math.max(0, Math.round(value)))
  if (f && !servoFinUsedByOther('servoRateLimited', finIdx)) f.finIdx = finIdx
}
function setServoRateLimitedRateMax(value: number): void {
  const f = actuatorFaults.value.servoRateLimited
  // Defensive: keep rate strictly > 0. NaN/Inf would be sent verbatim
  // and rejected at Pydantic; clamp to a tiny epsilon for UX so the
  // operator's typo (e.g. typing "0") doesn't surface as a 422.
  const sanitized = Number.isFinite(value) && value > 0 ? value : 1e-6
  if (f) f.rateMaxRadS = sanitized
}

// ── J-FAULT.2.2 — tvc_stuck setters ─────────────────────────────────
// `tStartS` is clamped to ≥0 like every other fault. Both jam angles
// are sanity-clamped to ±π/4 ≈ ±0.7854 rad (±45°) to mirror the
// Pydantic boundary; typical TVC gimbal envelopes are ±10°-±20°, the
// ±45° upper bound covers thrust-vectoring warheads (Sutton &
// Biblarz §16.4). The Vue UI exposes the values in RADIANS for
// parity with the existing servo_stuck jamAngleRad input (the
// operator who sees both knows the convention is rad here, not
// degrees — the i18n label includes the unit).
function setTvcStuckStartS(value: number): void {
  const f = actuatorFaults.value.tvcStuck
  if (f) f.tStartS = Math.max(0, value)
}
function setTvcStuckJamAnglePitch(value: number): void {
  const f = actuatorFaults.value.tvcStuck
  if (f) f.jamAnglePitchRad = Math.min(0.7854, Math.max(-0.7854, value))
}
function setTvcStuckJamAngleYaw(value: number): void {
  const f = actuatorFaults.value.tvcStuck
  if (f) f.jamAngleYawRad = Math.min(0.7854, Math.max(-0.7854, value))
}

// J-FAULT.3.4 — Pogo oscillation setters. All clamps mirror the
// Pydantic `_FaultPogo` envelope (Rule #14 — same bounds, same
// physics rationale). The Pydantic boundary is the authority —
// these client-side clamps are operator-UX comfort (avoid sliders
// going wildly past the valid range) + match the slider min/max
// attributes in the template.
//
// Reads/writes pogoFault directly on gnc.draft (NOT inside an
// actuator-faults holder). The pogoFault computed above is
// readonly; we mutate by writing the full block back to the
// store so the reactive watcher sees the change.
function setPogoTOnsetS(value: number): void {
  const f = gnc.draft.pogoFault
  if (f) f.tOnsetS = Math.max(0, value)
}
function setPogoFrequencyHz(value: number): void {
  const f = gnc.draft.pogoFault
  // Clamp to [0.1, 100] — mirrors Pydantic ge=0.1, le=100.
  if (f) f.frequencyHz = Math.min(100, Math.max(0.1, value))
}
function setPogoAmplitudeFraction(value: number): void {
  const f = gnc.draft.pogoFault
  // Clamp to [0, 0.5] — mirrors Pydantic ge=0, le=0.5.
  if (f) f.amplitudeFraction = Math.min(0.5, Math.max(0, value))
}
function setPogoDampingRatio(value: number): void {
  const f = gnc.draft.pogoFault
  // Clamp to [0, 1] — mirrors the canonical Pydantic/C++ contract.
  if (f) f.dampingRatio = Math.min(1, Math.max(0, value))
}

// J-FAULT.3.1 — Engine flameout (C.1, Pattern A — direct engine cutoff
// via IPropulsionSource::set_burn_terminator_s). Default seed picks
// tStartS = 5.0 s (mid-boost on a tactical missile — catastrophic moment
// for the autopilot's trim-out logic; the controller must redirect
// authority through fins/TVC/RCS as the thrust drops to zero).
function toggleFlameout(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = gnc.draft.engineFaults ?? {
    flameout: null,
    combustionInstability: null,
    thrustScale: null,
    thrustAsymmetry: null,
  }
  if (checked) {
    holder.flameout = { tStartS: 5.0 }
  } else {
    holder.flameout = null
  }
  gnc.update({ engineFaults: holder })
}
function setFlameoutTStartS(value: number): void {
  const holder = gnc.draft.engineFaults
  if (holder?.flameout) {
    holder.flameout.tStartS = Math.max(0, value)
  }
}

// J-FAULT.3.5 — Combustion instability (C.7, Pattern B — scalar
// multiplier accumulator + deterministic RNG seeded from tStartS).
// Default seed picks a representative tactical-engine longitudinal mode
// (500 Hz acoustic mode at 10% amplitude with 2% broadband noise, active
// from t=1 s to t=3 s — a 2-second burst that lets the operator feel
// both the onset transient + the recovery after t_end).
function toggleCombustionInstability(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = gnc.draft.engineFaults ?? {
    flameout: null,
    combustionInstability: null,
    thrustScale: null,
    thrustAsymmetry: null,
  }
  if (checked) {
    holder.combustionInstability = {
      tStartS: 1.0,
      tEndS: 3.0,
      frequencyHz: 500.0,
      amplitudePct: 0.10,
      noiseSigmaPct: 0.02,
    }
  } else {
    holder.combustionInstability = null
  }
  gnc.update({ engineFaults: holder })
}

// J-FAULT.3.2 — Engine thrust_scale (C.2 + C.3 combined, Pattern A —
// direct engine mutation via IPropulsionSource::set_thrust_scale_
// override). Default seed picks scale=0.7 (C.2 under-performance ~30%
// drop — a catastrophic-but-survivable shortfall the autopilot must
// trim out via trajectory shaping) from t=2 s onward (persistent).
// The operator can flip to scale=1.3 for C.3 over-performance scenario.
function toggleThrustScale(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = gnc.draft.engineFaults ?? {
    flameout: null,
    combustionInstability: null,
    thrustScale: null,
    thrustAsymmetry: null,
  }
  if (checked) {
    holder.thrustScale = {
      tStartS: 2.0,
      tEndS: 0.0,
      scale: 0.7,
    }
  } else {
    holder.thrustScale = null
  }
  gnc.update({ engineFaults: holder })
}
function setThrustScaleTStartS(value: number): void {
  const f = gnc.draft.engineFaults?.thrustScale
  if (f) f.tStartS = Math.max(0, value)
}
function setThrustScaleTEndS(value: number): void {
  const f = gnc.draft.engineFaults?.thrustScale
  if (f) f.tEndS = Math.max(0, value)
}
function setThrustScaleScale(value: number): void {
  const f = gnc.draft.engineFaults?.thrustScale
  // Clamp to (0, 5] — mirrors Pydantic gt=0, le=5.
  if (f) f.scale = Math.min(5, Math.max(0.0001, value))
}

// J-FAULT.3.2 — Engine thrust_asymmetry (C.4, Pattern C — body-frame
// side-force accumulator via apply_side_force). Default seed picks a
// modest ±100 N lateral side force on body-Y (representative of a
// small multi-nozzle differential on a tactical motor) from t=2 s
// onward (persistent). Z-axis defaults to 0 so the operator can edit
// one axis at a time.
//
// NOTE: Simulator-side body-force consumption is OPEN (tracked in
// MOCK_DEBT::thrust-asymmetry-simulator-wire-pending). The wire is
// fully functional end-to-end (Pydantic → resolver → pybind →
// EngineFaultManager::side_force_body_N() accumulator); only the
// final Simulator step() body-force addition is deferred to keep
// parallel-agent scope clean for the J-FAULT.3.2 sub-session.
function toggleThrustAsymmetry(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = gnc.draft.engineFaults ?? {
    flameout: null,
    combustionInstability: null,
    thrustScale: null,
    thrustAsymmetry: null,
  }
  if (checked) {
    holder.thrustAsymmetry = {
      tStartS: 2.0,
      tEndS: 0.0,
      sideForceBodyYN: 100.0,
      sideForceBodyZN: 0.0,
    }
  } else {
    holder.thrustAsymmetry = null
  }
  gnc.update({ engineFaults: holder })
}
function setThrustAsymmetryTStartS(value: number): void {
  const f = gnc.draft.engineFaults?.thrustAsymmetry
  if (f) f.tStartS = Math.max(0, value)
}
function setThrustAsymmetryTEndS(value: number): void {
  const f = gnc.draft.engineFaults?.thrustAsymmetry
  if (f) f.tEndS = Math.max(0, value)
}
function setThrustAsymmetrySideForceBodyYN(value: number): void {
  const f = gnc.draft.engineFaults?.thrustAsymmetry
  // Clamp to ±1e6 N — mirrors Pydantic ge=-1e6, le=1e6.
  if (f) f.sideForceBodyYN = Math.min(1e6, Math.max(-1e6, value))
}
function setThrustAsymmetrySideForceBodyZN(value: number): void {
  const f = gnc.draft.engineFaults?.thrustAsymmetry
  if (f) f.sideForceBodyZN = Math.min(1e6, Math.max(-1e6, value))
}
function setCombustionInstabilityTStartS(value: number): void {
  const f = gnc.draft.engineFaults?.combustionInstability
  if (f) f.tStartS = Math.max(0, value)
}
function setCombustionInstabilityTEndS(value: number): void {
  const f = gnc.draft.engineFaults?.combustionInstability
  if (f) f.tEndS = Math.max(0, value)
}
function setCombustionInstabilityFrequencyHz(value: number): void {
  const f = gnc.draft.engineFaults?.combustionInstability
  // Clamp to (0, 5000] — mirrors Pydantic gt=0, le=5000.
  if (f) f.frequencyHz = Math.min(5000, Math.max(0.01, value))
}
function setCombustionInstabilityAmplitudePct(value: number): void {
  const f = gnc.draft.engineFaults?.combustionInstability
  if (f) f.amplitudePct = Math.min(0.5, Math.max(0, value))
}
function setCombustionInstabilityNoiseSigmaPct(value: number): void {
  const f = gnc.draft.engineFaults?.combustionInstability
  if (f) f.noiseSigmaPct = Math.min(0.5, Math.max(0, value))
}

// J-FAULT.3.3 — Nozzle burn-through (C.5, Pattern A — Isp degradation
// via IPropulsionSource::set_isp_degradation_rate). Default seed picks
// tStartS = 3.0 s (mid-boost on a tactical missile — early enough for
// the operator to feel both the onset transient + the cumulative
// thrust shortfall on apogee/downrange metrics) and ratePerS = 0.05
// (5% loss per second = half-thrust by t=13s, 99% cap reached at
// t=22.8s). The 5% rate matches a realistic graphite-throat erosion
// signature; the operator can dial it down to 0.01 (slow erosion) or
// up to 0.20 (catastrophic burn-through) to test the full envelope.
// DISTINCT from C.1 flameout (instantaneous cutoff) — C.5 is the
// "engine still firing but degrading" case.
function toggleNozzleBurnThrough(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = gnc.draft.engineFaults ?? {
    flameout: null,
    combustionInstability: null,
    thrustScale: null,
    thrustAsymmetry: null,
    nozzleBurnThrough: null,
  }
  if (checked) {
    holder.nozzleBurnThrough = { tStartS: 3.0, ratePerS: 0.05 }
  } else {
    holder.nozzleBurnThrough = null
  }
  gnc.update({ engineFaults: holder })
}
function setNozzleBurnThroughTStartS(value: number): void {
  const f = gnc.draft.engineFaults?.nozzleBurnThrough
  if (f) f.tStartS = Math.max(0, value)
}
function setNozzleBurnThroughRatePerS(value: number): void {
  const f = gnc.draft.engineFaults?.nozzleBurnThrough
  // Clamp to (0, 1.0] — mirrors Pydantic gt=0, le=1.0. The C++
  // side floors a zero/negative input via std::isfinite + > 0
  // (defensive); the client-side floor avoids the 422 round-trip
  // for the operator's typo (e.g. typing "0" or "0.000").
  const sanitized = Number.isFinite(value) && value > 0
    ? Math.min(1.0, value)
    : 1e-6
  if (f) f.ratePerS = sanitized
}

function toggleRecontact(event: Event): void {
  // J-FAULT.4.1 — taxonomy D.1 (PERMANENT recontact tracking — flight_essential
  // post-separation physics). SIBLING of B.5 fin_loss + C.6 Pogo: PERMANENT for
  // the rest of the run (NO Monte Carlo release like the transient injectors
  // B.1-B.4 + B.6-B.7 + C.1 + C.7). The UI surfaces this with the same
  // "Permanent physics" amber banner as fin_loss + Pogo. Default seed picks a
  // plausible tactical 2-stage recontact signature:
  //   * tSeparationS = 5.0 s (LATER than fin_loss's 3.0 s + Pogo's 4.0 s so
  //     the operator can chain the three permanent physics events in distinct
  //     time windows + observe them independently)
  //   * initialDeltaV = (-1.0, 0, 0) m/s (booster pushed -X backward by the
  //     spring + pyro charge; canonical cold-staging signature — Falcon 9
  //     uses ~2 m/s, tactical typically 0.5-1 m/s, AIM-9 spring is ~1 m/s)
  //   * massKg = 100 (typical tactical lower-stage mass; AIM-9 sustainer
  //     stage is ~50 kg, BrahMos sustainer ~700 kg — 100 kg is mid-range)
  //   * cdAM2 = 0.5 (typical booster CD·A — depends on cross-section + fin
  //     spread; 0.3-0.8 for tactical)
  //   * recontactThresholdM = 5.0 (typical tactical safety margin; space
  //     launchers use 50 m as the Falcon 9 grasshopper analysis margin)
  //   * maxTrackDurationS = 60.0 (1 minute — by then the bodies are typically
  //     several hundred metres apart, recontact impossible)
  // Writes directly to gnc.draft.recontactFault (NOT under any holder).
  const checked = (event.target as HTMLInputElement).checked
  if (checked) {
    gnc.update({
      recontactFault: {
        tSeparationS: 5.0,
        initialDeltaVBodyXMS: -1.0,
        initialDeltaVBodyYMS: 0.0,
        initialDeltaVBodyZMS: 0.0,
        massKg: 100.0,
        cdAM2: 0.5,
        recontactThresholdM: 5.0,
        maxTrackDurationS: 60.0,
      },
    })
  } else {
    gnc.update({ recontactFault: null })
  }
}

// J-FAULT.4.1 — recontact tracking field setters. All clamps mirror the
// Pydantic `_FaultRecontactTracking` envelope (Rule #14 — same bounds, same
// behavior cross-language). The Pydantic boundary is the loud refusal path
// (Rule #13); these client-side clamps avoid the 422 round-trip for the
// operator's typo + give the slider a sensible upper bound feel.

function setRecontactTSeparationS(value: number): void {
  const f = gnc.draft.recontactFault
  if (f) f.tSeparationS = Math.max(0, value)
}
function setRecontactDeltaVX(value: number): void {
  const f = gnc.draft.recontactFault
  // Bounded ±20 m/s — physically meaningful Δv for chemical spring +
  // pyro separation (typical 0.5-2 m/s).
  if (f) f.initialDeltaVBodyXMS = Math.min(20, Math.max(-20, value))
}
function setRecontactDeltaVY(value: number): void {
  const f = gnc.draft.recontactFault
  if (f) f.initialDeltaVBodyYMS = Math.min(20, Math.max(-20, value))
}
function setRecontactDeltaVZ(value: number): void {
  const f = gnc.draft.recontactFault
  if (f) f.initialDeltaVBodyZMS = Math.min(20, Math.max(-20, value))
}
function setRecontactMassKg(value: number): void {
  const f = gnc.draft.recontactFault
  // Bounded (0, 1e6] — 0.1 kg is the smallest sane mass, 1e6 is well
  // above any plausible separated body. We clamp to 0.1 minimum
  // because Math.max(0, value) would admit zero which produces
  // division-by-zero in the C++ integration (the C++ side guards
  // defensively but the wizard should not even send it).
  const sanitized = Number.isFinite(value) && value > 0
    ? Math.min(1_000_000, value)
    : 0.1
  if (f) f.massKg = sanitized
}
function setRecontactCdAM2(value: number): void {
  const f = gnc.draft.recontactFault
  // Bounded [0, 100] — 0 = vacuum free-fall (no drag), 100 is way
  // above any plausible separated body.
  if (f) f.cdAM2 = Math.min(100, Math.max(0, value))
}
function setRecontactThresholdM(value: number): void {
  const f = gnc.draft.recontactFault
  // Bounded (0, 10000] — same rationale as massKg clamp.
  const sanitized = Number.isFinite(value) && value > 0
    ? Math.min(10_000, value)
    : 0.1
  if (f) f.recontactThresholdM = sanitized
}
function setRecontactMaxTrackDurationS(value: number): void {
  const f = gnc.draft.recontactFault
  // Bounded (0, 600] s.
  const sanitized = Number.isFinite(value) && value > 0
    ? Math.min(600, value)
    : 0.1
  if (f) f.maxTrackDurationS = sanitized
}

// ── J-FAULT.4.2 (taxonomy D.2) — Plume impingement toggle + setters ──
//
// PERMANENT structural physics. SIBLING of fin_loss (B.5) + Pogo (C.6) +
// recontact (D.1) in lifecycle: persists for the rest of the run, no
// Monte Carlo release like the transient injectors.
//
// D.1 dependency: when D.1 (recontact tracking) is NOT armed, the
// Simulator passes a sentinel non-finite separated-body position and
// the plume model short-circuits (Rule #12 NaN-safe) — the model
// captures intent + counts toward activeCount but produces no flux.
// The UI surfaces this via an info badge in the plume sub-section
// template (see "Requires D.1 recontact tracking active to compute
// impingement").
//
// Default seed picks a tactical 2-stage upper-stage ignition signature:
//   * tIgnitionS = 5.5 s (LATER than recontact default 5.0 s so the
//     plume fires after the separation event begins)
//   * tEndS = 0.0 (persistent — typical case for a staging event;
//     the operator can author a bounded window for limited burns)
//   * plumeHalfAngleDeg = 15.0 (typical liquid rocket vacuum plume)
//   * plumeOriginOffsetM = 0.5 (tactical missile nozzle offset)
//   * thermalFluxAt1mWM2 = 100000 (100 kW/m² — Saturn V S-II class)
//   * dynamicPressureAt1mPa = 500 (typical tactical)
//   * boosterExposedAreaM2 = 0.1 (tactical booster forebody)
//   * boosterThermalLimitWM2 = 500000 (500 kW/m² — carbon-carbon)
// Writes directly to gnc.draft.plumeImpingementFault (NOT under any
// holder, mirror of recontactFault + pogoFault).
function togglePlume(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  if (checked) {
    gnc.update({
      plumeImpingementFault: {
        tIgnitionS: 5.5,
        tEndS: 0.0,
        plumeHalfAngleDeg: 15.0,
        plumeOriginOffsetM: 0.5,
        thermalFluxAt1mWM2: 100000.0,
        dynamicPressureAt1mPa: 500.0,
        boosterExposedAreaM2: 0.1,
        boosterThermalLimitWM2: 500000.0,
      },
    })
  } else {
    gnc.update({ plumeImpingementFault: null })
  }
}

// J-FAULT.4.2 — plume impingement field setters. All clamps mirror the
// Pydantic `_FaultPlumeImpingement` envelope (Rule #14 — same bounds).
// The Pydantic boundary is the loud refusal (Rule #13); these clamps
// avoid the 422 round-trip for the operator's typo + give sliders a
// sensible upper bound feel.
function setPlumeTIgnitionS(value: number): void {
  const f = gnc.draft.plumeImpingementFault
  if (f) f.tIgnitionS = Math.max(0, value)
}
function setPlumeTEndS(value: number): void {
  const f = gnc.draft.plumeImpingementFault
  if (f) f.tEndS = Math.max(0, value)
}
function setPlumeHalfAngleDeg(value: number): void {
  const f = gnc.draft.plumeImpingementFault
  // Pydantic: gt=0, lt=90. Client clamp avoids the 422 round-trip.
  // Floor at 0.1 because Math.max(0, value) admits zero (silent
  // no-plume) and ceil at 89.9 because 90 would be hemisphere.
  const sanitized = Number.isFinite(value) && value > 0
    ? Math.min(89.9, value)
    : 0.1
  if (f) f.plumeHalfAngleDeg = sanitized
}
function setPlumeOriginOffsetM(value: number): void {
  const f = gnc.draft.plumeImpingementFault
  if (f) f.plumeOriginOffsetM = Math.min(50, Math.max(0, value))
}
function setPlumeThermalFluxAt1mWM2(value: number): void {
  const f = gnc.draft.plumeImpingementFault
  // Pydantic: gt=0, le=1e7. Floor at 1e-3 because Math.max(0, value)
  // admits zero (silent no-flux) which would Pydantic-422.
  const sanitized = Number.isFinite(value) && value > 0
    ? Math.min(1.0e7, value)
    : 1.0e-3
  if (f) f.thermalFluxAt1mWM2 = sanitized
}
function setPlumeDynamicPressureAt1mPa(value: number): void {
  const f = gnc.draft.plumeImpingementFault
  // Pydantic: gt=0, le=1e6. Same floor rationale as flux.
  const sanitized = Number.isFinite(value) && value > 0
    ? Math.min(1.0e6, value)
    : 1.0e-3
  if (f) f.dynamicPressureAt1mPa = sanitized
}
function setPlumeBoosterExposedAreaM2(value: number): void {
  const f = gnc.draft.plumeImpingementFault
  // Pydantic: gt=0, le=100. Same floor rationale.
  const sanitized = Number.isFinite(value) && value > 0
    ? Math.min(100, value)
    : 1.0e-6
  if (f) f.boosterExposedAreaM2 = sanitized
}
function setPlumeBoosterThermalLimitWM2(value: number): void {
  const f = gnc.draft.plumeImpingementFault
  // Pydantic: gt=0, le=1e8. Same floor rationale.
  const sanitized = Number.isFinite(value) && value > 0
    ? Math.min(1.0e8, value)
    : 1.0e-3
  if (f) f.boosterThermalLimitWM2 = sanitized
}

// J-FAULT.5 — Phase 5 separation fault toggles + setters. The 4
// sub-faults are independent. The holder `gnc.draft.separationFault`
// is created lazily on the first toggle + collapsed back to null
// when all 4 sub-fields end up null (keeps the wire surface bit-exact
// to the no-fault baseline — Rule #20).
function ensureSeparationHolder(): SeparationFault {
  if (!gnc.draft.separationFault) {
    gnc.update({
      separationFault: {
        asymmetric: null,
        boltFailure: null,
        fairingFailure: null,
        dropTankFailure: null,
      },
    })
  }
  return gnc.draft.separationFault as SeparationFault
}

function maybeCollapseSeparationHolder(): void {
  const h = gnc.draft.separationFault
  if (!h) return
  if (
    h.asymmetric == null &&
    h.boltFailure == null &&
    h.fairingFailure == null &&
    h.dropTankFailure == null
  ) {
    gnc.update({ separationFault: null })
  }
}

// D.4 asymmetric_separation
function toggleAsymmetricSeparation(): void {
  if (!asymmetricSeparationEnabled.value) {
    const h = ensureSeparationHolder()
    h.asymmetric = {
      tStartS: 5.0,
      deltaOmegaBodyXRadS: 0.05,
      deltaOmegaBodyYRadS: 0.0,
      deltaOmegaBodyZRadS: 0.0,
    } as AsymmetricSeparationFault
  } else {
    const h = gnc.draft.separationFault
    if (h) h.asymmetric = null
    maybeCollapseSeparationHolder()
  }
}

function setAsymmetricTStartS(value: number): void {
  const a = gnc.draft.separationFault?.asymmetric
  if (a) a.tStartS = Math.max(0, value)
}
function setAsymmetricDeltaOmegaX(value: number): void {
  const a = gnc.draft.separationFault?.asymmetric
  if (a) a.deltaOmegaBodyXRadS = Math.min(0.5, Math.max(-0.5, value))
}
function setAsymmetricDeltaOmegaY(value: number): void {
  const a = gnc.draft.separationFault?.asymmetric
  if (a) a.deltaOmegaBodyYRadS = Math.min(0.5, Math.max(-0.5, value))
}
function setAsymmetricDeltaOmegaZ(value: number): void {
  const a = gnc.draft.separationFault?.asymmetric
  if (a) a.deltaOmegaBodyZRadS = Math.min(0.5, Math.max(-0.5, value))
}

// D.5 bolt_failure
function toggleBoltFailure(): void {
  if (!boltFailureEnabled.value) {
    const h = ensureSeparationHolder()
    h.boltFailure = { tStartS: 5.0 } as BoltFailureFault
  } else {
    const h = gnc.draft.separationFault
    if (h) h.boltFailure = null
    maybeCollapseSeparationHolder()
  }
}
function setBoltFailureTStartS(value: number): void {
  const f = gnc.draft.separationFault?.boltFailure
  if (f) f.tStartS = Math.max(0, value)
}

// D.6 fairing_failure
function toggleFairingFailure(): void {
  if (!fairingFailureEnabled.value) {
    const h = ensureSeparationHolder()
    h.fairingFailure = { tStartS: 100.0 } as FairingFailureFault
  } else {
    const h = gnc.draft.separationFault
    if (h) h.fairingFailure = null
    maybeCollapseSeparationHolder()
  }
}
function setFairingFailureTStartS(value: number): void {
  const f = gnc.draft.separationFault?.fairingFailure
  if (f) f.tStartS = Math.max(0, value)
}

// D.7 drop_tank_failure
function toggleDropTankFailure(): void {
  if (!dropTankFailureEnabled.value) {
    const h = ensureSeparationHolder()
    h.dropTankFailure = {
      tStartS: 60.0,
      geometryOverride: null,
    } as DropTankFailureFault
  } else {
    const h = gnc.draft.separationFault
    if (h) h.dropTankFailure = null
    maybeCollapseSeparationHolder()
  }
}
function setDropTankFailureTStartS(value: number): void {
  const f = gnc.draft.separationFault?.dropTankFailure
  if (f) f.tStartS = Math.max(0, value)
}

// J-FAULT.5.WIDER-SWEEP (2026-06-08) — D.7 lateral CG asymmetry
// (operator-armed, Rule #34 advisory_only).
const dropTankLateralCgEnabled = computed<boolean>(
  () => gnc.draft.separationFault?.dropTankFailure?.geometryOverride != null,
)
function toggleDropTankLateralCg(): void {
  const f = gnc.draft.separationFault?.dropTankFailure
  if (!f) return
  if (f.geometryOverride == null) {
    // Default to 0.3 m on the right side — middle of the tactical
    // envelope (AIM-7 class). Operator can override or zero out.
    f.geometryOverride = { cgOffsetYM: 0.3, cgOffsetZM: 0 }
  } else {
    f.geometryOverride = null
  }
}
function setDropTankCgOffsetYM(value: number): void {
  const f = gnc.draft.separationFault?.dropTankFailure
  if (f && f.geometryOverride) {
    f.geometryOverride.cgOffsetYM = Math.max(-2, Math.min(2, value))
  }
}
function setDropTankCgOffsetZM(value: number): void {
  const f = gnc.draft.separationFault?.dropTankFailure
  if (f && f.geometryOverride) {
    f.geometryOverride.cgOffsetZM = Math.max(-2, Math.min(2, value))
  }
}

// ── J-FAULT.9 (Phase 9, 2026-06-07) — FCS computer fault handlers ──
// 4 sub-faults, same shape as the engine-fault toggles above
// (single-source-of-truth `ensureFcsHolder` keeps Rule #23 reuse).

function ensureFcsHolder(): NonNullable<typeof gnc.draft.fcsFault> {
  return (
    gnc.draft.fcsFault ?? {
      watchdogTimeout: null,
      mathNan: null,
      stackOverflow: null,
      wcetViolation: null,
    }
  )
}

// H.1 — forced FCS watchdog reset. Default seed: tStartS = 5.0 s
// (mid-boost; a real STM32H7 IWDG-induced reset mid-flight); 0.1 s
// recovery delay (typical IWDG reset + RTOS boot + EKF warm-up window).
function toggleWatchdogTimeout(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureFcsHolder()
  holder.watchdogTimeout = checked
    ? { tStartS: 5.0, recoveryDelayS: 0.1 }
    : null
  gnc.update({ fcsFault: holder })
}
function setWatchdogTStartS(value: number): void {
  const f = gnc.draft.fcsFault?.watchdogTimeout
  if (f) f.tStartS = Math.max(0, value)
}
function setWatchdogRecoveryDelayS(value: number): void {
  const f = gnc.draft.fcsFault?.watchdogTimeout
  if (f) f.recoveryDelayS = Math.min(5.0, Math.max(0.01, value))
}

// H.2 — math NaN injection. Default seed: tStartS = 5.0 s, target =
// 'velocity' (most common Rule #12 sanitisation barrier path: EKF
// velocity gate). Operator can target attitude (most catastrophic —
// the quaternion norm check should catch it immediately).
function toggleMathNan(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureFcsHolder()
  holder.mathNan = checked ? { tStartS: 5.0, target: 'velocity' } : null
  gnc.update({ fcsFault: holder })
}
function setMathNanTStartS(value: number): void {
  const f = gnc.draft.fcsFault?.mathNan
  if (f) f.tStartS = Math.max(0, value)
}
function setMathNanTarget(target: 'position' | 'velocity' | 'attitude' | 'angularRate'): void {
  const f = gnc.draft.fcsFault?.mathNan
  if (f) f.target = target
}

// H.3 — RTOS stack overflow + task kill. Default: tStartS = 5.0 s,
// target = 'control' (zeroes autopilot output for `recoveryTicks` ticks
// — open-loop free flight during recovery; the most observable failure
// mode). recoveryTicks = 10 (~10 ms at 1 kHz — realistic RTOS kill +
// re-init duration).
function toggleStackOverflow(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureFcsHolder()
  holder.stackOverflow = checked
    ? { tStartS: 5.0, target: 'control', recoveryTicks: 10 }
    : null
  gnc.update({ fcsFault: holder })
}
function setStackOverflowTStartS(value: number): void {
  const f = gnc.draft.fcsFault?.stackOverflow
  if (f) f.tStartS = Math.max(0, value)
}
function setStackOverflowTarget(target: 'navigation' | 'guidance' | 'control' | 'allocator'): void {
  const f = gnc.draft.fcsFault?.stackOverflow
  if (f) f.target = target
}
function setStackRecoveryTicks(value: number): void {
  const f = gnc.draft.fcsFault?.stackOverflow
  if (f) f.recoveryTicks = Math.min(1000, Math.max(1, Math.round(value)))
}

// H.4 — WCET violation (tick exceeds budget). Default: tStartS = 5.0
// s, delayFactor = 2.0 (typical RTOS overrun: 2× nominal dt), 1
// affected tick (single-glitch — the most common case), mode =
// 'stretch' (tests EKF dt-robustness without zeroing the controller).
function toggleWcetViolation(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureFcsHolder()
  holder.wcetViolation = checked
    ? { tStartS: 5.0, delayFactor: 2.0, affectedTicks: 1, mode: 'stretch' }
    : null
  gnc.update({ fcsFault: holder })
}
function setWcetTStartS(value: number): void {
  const f = gnc.draft.fcsFault?.wcetViolation
  if (f) f.tStartS = Math.max(0, value)
}
function setWcetDelayFactor(value: number): void {
  const f = gnc.draft.fcsFault?.wcetViolation
  if (f) f.delayFactor = Math.min(10.0, Math.max(1.1, value))
}
function setWcetAffectedTicks(value: number): void {
  const f = gnc.draft.fcsFault?.wcetViolation
  if (f) f.affectedTicks = Math.min(100, Math.max(1, Math.round(value)))
}
function setWcetMode(mode: 'stretch' | 'skip'): void {
  const f = gnc.draft.fcsFault?.wcetViolation
  if (f) f.mode = mode
}

// ── J-FAULT.7 (Phase 7, 2026-06-07) — Communications fault handlers ──
//
// 5 sub-faults, same shape as the engine/FCS toggles above (single-
// source-of-truth `ensureCommsHolder` keeps Rule #23 reuse). The
// holder collapses back to null on resetAll() — the wire surface
// stays bit-exact to the no-fault baseline (Rule #20).
//
// Pydantic envelopes (mirrors of `_FaultCanBusDrop` etc. in
// `gnc_config.py`):
//   * canBusDrop:     tStartS≥0, tEndS≥0, busId∈[0,4] int
//   * uartCorruption: tStartS≥0, tEndS≥0, uartId∈[0,8] int, corruptionProb∈[0,1]
//   * telemetryLoss:  tStartS≥0, tEndS≥0, channel∈{rest,ws,both}
//   * gpsSpoofing:    tStartS≥0, tEndS≥0, deltaLatDeg∈[-5,5], deltaLonDeg∈[-5,5], deltaAltM∈[-5000,5000]
//   * gpsJamming:     tStartS≥0, tEndS≥0, jammingStrength∈[0,1]
//
// Rule #12 finite/clamp pattern matches the FCS setters
// (Number.isFinite guards + Math.min/Math.max clamps to the Pydantic
// envelope). The Pydantic boundary is the loud refusal (Rule #13);
// these clamps avoid the 422 round-trip for the operator's typo.

function ensureCommsHolder(): NonNullable<typeof gnc.draft.commsFault> {
  return (
    gnc.draft.commsFault ?? {
      canBusDrop: null,
      uartCorruption: null,
      telemetryLoss: null,
      gpsSpoofing: null,
      gpsJamming: null,
    }
  )
}

// F.1 can_bus_drop — packet loss for [tStartS, tEndS] on a chosen
// FDCAN peripheral. Default seed: tStartS=1.0, tEndS=5.0, busId=0
// (FDCAN1, the most common slot).
function toggleCanBusDrop(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureCommsHolder()
  holder.canBusDrop = checked
    ? { tStartS: 1.0, tEndS: 5.0, busId: 0 }
    : null
  gnc.update({ commsFault: holder })
}
function setCanBusDropTStartS(value: number): void {
  const f = gnc.draft.commsFault?.canBusDrop
  if (f && Number.isFinite(value)) f.tStartS = Math.max(0, value)
}
function setCanBusDropTEndS(value: number): void {
  const f = gnc.draft.commsFault?.canBusDrop
  if (f && Number.isFinite(value)) f.tEndS = Math.max(0, value)
}
function setCanBusDropBusId(value: number): void {
  const f = gnc.draft.commsFault?.canBusDrop
  if (f && Number.isFinite(value)) {
    f.busId = Math.min(4, Math.max(0, Math.round(value)))
  }
}

// F.2 uart_corruption — probabilistic UART bit-flip events. Default
// seed: tStartS=1.0, tEndS=5.0, uartId=0, corruptionProb=0.01
// (1% per-tick, conservative — operator can dial up).
function toggleUartCorruption(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  if (checked && !uartCorruptionAvailable) return
  const holder = ensureCommsHolder()
  holder.uartCorruption = checked
    ? { tStartS: 1.0, tEndS: 5.0, uartId: 0, corruptionProb: 0.01 }
    : null
  gnc.update({ commsFault: holder })
}
function setUartCorruptionTStartS(value: number): void {
  const f = gnc.draft.commsFault?.uartCorruption
  if (f && Number.isFinite(value)) f.tStartS = Math.max(0, value)
}
function setUartCorruptionTEndS(value: number): void {
  const f = gnc.draft.commsFault?.uartCorruption
  if (f && Number.isFinite(value)) f.tEndS = Math.max(0, value)
}
function setUartCorruptionUartId(value: number): void {
  const f = gnc.draft.commsFault?.uartCorruption
  if (f && Number.isFinite(value)) {
    f.uartId = Math.min(8, Math.max(0, Math.round(value)))
  }
}
function setUartCorruptionProb(value: number): void {
  const f = gnc.draft.commsFault?.uartCorruption
  if (f && Number.isFinite(value)) {
    f.corruptionProb = Math.min(1.0, Math.max(0.0, value))
  }
}

// F.3 telemetry_loss — downlink packet loss on a chosen channel
// (rest/ws/both). Default seed: tStartS=1.0, tEndS=5.0, channel='both'
// (both = worst-case ground-link blackout).
function toggleTelemetryLoss(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureCommsHolder()
  holder.telemetryLoss = checked
    ? { tStartS: 1.0, tEndS: 5.0, channel: 'both' }
    : null
  gnc.update({ commsFault: holder })
}
function setTelemetryLossTStartS(value: number): void {
  const f = gnc.draft.commsFault?.telemetryLoss
  if (f && Number.isFinite(value)) f.tStartS = Math.max(0, value)
}
function setTelemetryLossTEndS(value: number): void {
  const f = gnc.draft.commsFault?.telemetryLoss
  if (f && Number.isFinite(value)) f.tEndS = Math.max(0, value)
}
function setTelemetryLossChannel(channel: 'rest' | 'ws' | 'both'): void {
  const f = gnc.draft.commsFault?.telemetryLoss
  if (f) f.channel = channel
}

// F.4 gps_spoofing — perturb GPS by lat/lon/alt deltas. Default seed:
// tStartS=1.0, tEndS=10.0, deltaLatDeg=0.0001 (~11 m N — small
// realistic spoof), deltaLonDeg=0, deltaAltM=0. Operator can crank
// up to ±5 deg lat/lon (catastrophic ~500 km) per Pydantic envelope.
function toggleGpsSpoofing(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  if (checked && !gpsSpoofingAvailable) return
  const holder = ensureCommsHolder()
  holder.gpsSpoofing = checked
    ? {
        tStartS: 1.0,
        tEndS: 10.0,
        deltaLatDeg: 0.0001,
        deltaLonDeg: 0.0,
        deltaAltM: 0.0,
      }
    : null
  gnc.update({ commsFault: holder })
}
function setGpsSpoofingTStartS(value: number): void {
  const f = gnc.draft.commsFault?.gpsSpoofing
  if (f && Number.isFinite(value)) f.tStartS = Math.max(0, value)
}
function setGpsSpoofingTEndS(value: number): void {
  const f = gnc.draft.commsFault?.gpsSpoofing
  if (f && Number.isFinite(value)) f.tEndS = Math.max(0, value)
}
function setGpsSpoofingDeltaLatDeg(value: number): void {
  const f = gnc.draft.commsFault?.gpsSpoofing
  if (f && Number.isFinite(value)) {
    f.deltaLatDeg = Math.min(5.0, Math.max(-5.0, value))
  }
}
function setGpsSpoofingDeltaLonDeg(value: number): void {
  const f = gnc.draft.commsFault?.gpsSpoofing
  if (f && Number.isFinite(value)) {
    f.deltaLonDeg = Math.min(5.0, Math.max(-5.0, value))
  }
}
function setGpsSpoofingDeltaAltM(value: number): void {
  const f = gnc.draft.commsFault?.gpsSpoofing
  if (f && Number.isFinite(value)) {
    f.deltaAltM = Math.min(5000.0, Math.max(-5000.0, value))
  }
}

// F.5 gps_jamming — binary GPS signal blocking. Default seed:
// tStartS=1.0, tEndS=5.0, jammingStrength=1.0 (full jamming —
// strength >= 0.5 trips the binary jammed flag).
function toggleGpsJamming(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  if (checked && !gpsJammingAvailable) return
  const holder = ensureCommsHolder()
  holder.gpsJamming = checked
    ? { tStartS: 1.0, tEndS: 5.0, jammingStrength: 1.0 }
    : null
  gnc.update({ commsFault: holder })
}
function setGpsJammingTStartS(value: number): void {
  const f = gnc.draft.commsFault?.gpsJamming
  if (f && Number.isFinite(value)) f.tStartS = Math.max(0, value)
}
function setGpsJammingTEndS(value: number): void {
  const f = gnc.draft.commsFault?.gpsJamming
  if (f && Number.isFinite(value)) f.tEndS = Math.max(0, value)
}
function setGpsJammingStrength(value: number): void {
  const f = gnc.draft.commsFault?.gpsJamming
  if (f && Number.isFinite(value)) {
    f.jammingStrength = Math.min(1.0, Math.max(0.0, value))
  }
}

// ── J-FAULT.8 (Phase 8, 2026-06-07) — Power fault handlers ───────────
//
// 3 sub-faults, sibling pattern of the comms handlers above. Holder
// collapses back to null on resetAll() — wire surface stays bit-exact
// to the no-fault baseline (Rule #20). Pydantic envelopes:
//   * batterySag:      tStartS≥0, tEndS≥0, vStartV∈[6,28], vEndV∈[4,28] (≤vStartV), cellsFailed∈[0,4] int
//   * busUndervoltage: tStartS≥0, tEndS>tStartS (server-side validator), vBrownoutV∈[0,12]
//   * powerSurge:      tStartS≥0, durationS∈[0.001,1.0], surgeMagnitudeV∈[0,20]

function ensurePowerHolder(): NonNullable<typeof gnc.draft.powerFault> {
  return (
    gnc.draft.powerFault ?? {
      batterySag: null,
      busUndervoltage: null,
      powerSurge: null,
    }
  )
}

// G.1 battery_sag — linear LiPo discharge from vStartV to vEndV over
// [tStartS, tEndS]. Default seed: tStartS=0.0 (full mission), tEndS=10.0,
// vStartV=12.6 (4S LiPo full), vEndV=9.6 (4S LiPo at safe cutoff),
// cellsFailed=0 (per-cell failures subsume the original G.2 scenario).
function toggleBatterySag(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensurePowerHolder()
  holder.batterySag = checked
    ? {
        tStartS: 0.0,
        tEndS: 10.0,
        vStartV: 12.6,
        vEndV: 9.6,
        cellsFailed: 0,
      }
    : null
  gnc.update({ powerFault: holder })
}
function setBatterySagTStartS(value: number): void {
  const f = gnc.draft.powerFault?.batterySag
  if (f && Number.isFinite(value)) f.tStartS = Math.max(0, value)
}
function setBatterySagTEndS(value: number): void {
  const f = gnc.draft.powerFault?.batterySag
  if (f && Number.isFinite(value)) f.tEndS = Math.max(0, value)
}
function setBatterySagVStartV(value: number): void {
  const f = gnc.draft.powerFault?.batterySag
  if (f && Number.isFinite(value)) {
    f.vStartV = Math.min(28.0, Math.max(6.0, value))
  }
}
function setBatterySagVEndV(value: number): void {
  const f = gnc.draft.powerFault?.batterySag
  if (f && Number.isFinite(value)) {
    // Pydantic also enforces vEnd <= vStart (server-side validator).
    // We don't clamp to vStart client-side — the operator may be
    // editing the pair in either order; the Pydantic 422 surfaces
    // clearly if they end inverted.
    f.vEndV = Math.min(28.0, Math.max(4.0, value))
  }
}
function setBatterySagCellsFailed(value: number): void {
  const f = gnc.draft.powerFault?.batterySag
  if (f && Number.isFinite(value)) {
    f.cellsFailed = Math.min(4, Math.max(0, Math.round(value)))
  }
}

// G.2 bus_undervoltage — power bus forced to vBrownoutV for the window.
// Default seed: tStartS=1.0, tEndS=5.0, vBrownoutV=8.0 (typical FCS
// brownout threshold sits ~7-9 V on a 12 V bus). Pydantic validator
// enforces tEndS > tStartS (no zero-length brownouts).
function toggleBusUndervoltage(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensurePowerHolder()
  holder.busUndervoltage = checked
    ? { tStartS: 1.0, tEndS: 5.0, vBrownoutV: 8.0 }
    : null
  gnc.update({ powerFault: holder })
}
function setBusUndervoltageTStartS(value: number): void {
  const f = gnc.draft.powerFault?.busUndervoltage
  if (f && Number.isFinite(value)) f.tStartS = Math.max(0, value)
}
function setBusUndervoltageTEndS(value: number): void {
  const f = gnc.draft.powerFault?.busUndervoltage
  if (f && Number.isFinite(value)) f.tEndS = Math.max(0, value)
}
function setBusUndervoltageVBrownoutV(value: number): void {
  const f = gnc.draft.powerFault?.busUndervoltage
  if (f && Number.isFinite(value)) {
    f.vBrownoutV = Math.min(12.0, Math.max(0.0, value))
  }
}

// G.3 power_surge — transient over-voltage spike. Default seed:
// tStartS=1.0, durationS=0.01 (10 ms — realistic capacitive discharge),
// surgeMagnitudeV=4.0 (4 V on a 12 V bus = stress test).
function togglePowerSurge(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensurePowerHolder()
  holder.powerSurge = checked
    ? { tStartS: 1.0, durationS: 0.01, surgeMagnitudeV: 4.0 }
    : null
  gnc.update({ powerFault: holder })
}
function setPowerSurgeTStartS(value: number): void {
  const f = gnc.draft.powerFault?.powerSurge
  if (f && Number.isFinite(value)) f.tStartS = Math.max(0, value)
}
function setPowerSurgeDurationS(value: number): void {
  const f = gnc.draft.powerFault?.powerSurge
  if (f && Number.isFinite(value)) {
    // Pydantic: ge=0.001, le=1.0. Defensive floor avoids the 422
    // round-trip for the operator's typo (e.g. typing "0").
    f.durationS = Math.min(1.0, Math.max(0.001, value))
  }
}
function setPowerSurgeMagnitudeV(value: number): void {
  const f = gnc.draft.powerFault?.powerSurge
  if (f && Number.isFinite(value)) {
    f.surgeMagnitudeV = Math.min(20.0, Math.max(0.0, value))
  }
}

// ── J-FAULT.10 (Phase 10, 2026-06-07) — Environment fault handlers ───
//
// 4 sub-faults (I.1-I.4), sibling pattern of the comms + power
// handlers above. Holder collapses back to null on resetAll() — wire
// surface stays bit-exact to the no-fault baseline (Rule #20).
// Pydantic envelopes:
//   * windGust:         tStartS≥0, durationS∈[0.1, 60], |gust_*_mps|≤100
//   * thermalLayer:     tStartS≥0, durationS∈[0.1, 600],
//                       transitionAltitudeM∈[0, 100000],
//                       densityMultiplier∈[0.5, 2.0]
//   * emiInterference:  tStartS≥0, tEndS≥0, noiseFloorDB∈[0, 120],
//                       channel∈{imu,gps,mag,baro,pitot,all}
//   * solarFlare:       tStartS≥0, durationS∈[1, 7200], severity∈[0, 1]

function ensureEnvironmentHolder(): NonNullable<typeof gnc.draft.environmentFault> {
  return (
    gnc.draft.environmentFault ?? {
      windGust: null,
      thermalLayer: null,
      emiInterference: null,
      solarFlare: null,
    }
  )
}

// I.1 wind_gust — additive NED-frame wind step at tStartS for
// durationS. Default seed: 10 s onset (mid-boost / max-Q region),
// 5 s duration (~typical wind gust event), 15 m/s northward
// (representative of mountain-wave/jet-stream encounter), zero
// east/down. Operator tunes magnitudes per scenario.
function toggleWindGust(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureEnvironmentHolder()
  holder.windGust = checked
    ? {
        tStartS: 10.0,
        durationS: 5.0,
        gustNorthMps: 15.0,
        gustEastMps: 0.0,
        gustDownMps: 0.0,
      }
    : null
  gnc.update({ environmentFault: holder })
}
function setWindGustTStartS(value: number): void {
  const f = gnc.draft.environmentFault?.windGust
  if (f && Number.isFinite(value)) f.tStartS = Math.max(0, value)
}
function setWindGustDurationS(value: number): void {
  const f = gnc.draft.environmentFault?.windGust
  if (f && Number.isFinite(value)) {
    f.durationS = Math.min(60.0, Math.max(0.1, value))
  }
}
function setWindGustGustNorthMps(value: number): void {
  const f = gnc.draft.environmentFault?.windGust
  if (f && Number.isFinite(value)) {
    f.gustNorthMps = Math.min(100.0, Math.max(-100.0, value))
  }
}
function setWindGustGustEastMps(value: number): void {
  const f = gnc.draft.environmentFault?.windGust
  if (f && Number.isFinite(value)) {
    f.gustEastMps = Math.min(100.0, Math.max(-100.0, value))
  }
}
function setWindGustGustDownMps(value: number): void {
  const f = gnc.draft.environmentFault?.windGust
  if (f && Number.isFinite(value)) {
    f.gustDownMps = Math.min(100.0, Math.max(-100.0, value))
  }
}

// I.2 thermal_layer — density step above transitionAltitudeM during
// [tStartS, tStartS + durationS]. Default seed: 0 s onset (full
// mission), 30 s window (typical transit through layer), 8 km
// transition altitude (above the troposphere shoulder), 0.85
// multiplier (15% density drop — typical inversion).
function toggleThermalLayer(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureEnvironmentHolder()
  holder.thermalLayer = checked
    ? {
        tStartS: 0.0,
        durationS: 30.0,
        transitionAltitudeM: 8000.0,
        densityMultiplier: 0.85,
      }
    : null
  gnc.update({ environmentFault: holder })
}
function setThermalLayerTStartS(value: number): void {
  const f = gnc.draft.environmentFault?.thermalLayer
  if (f && Number.isFinite(value)) f.tStartS = Math.max(0, value)
}
function setThermalLayerDurationS(value: number): void {
  const f = gnc.draft.environmentFault?.thermalLayer
  if (f && Number.isFinite(value)) {
    f.durationS = Math.min(600.0, Math.max(0.1, value))
  }
}
function setThermalLayerTransitionAltitudeM(value: number): void {
  const f = gnc.draft.environmentFault?.thermalLayer
  if (f && Number.isFinite(value)) {
    f.transitionAltitudeM = Math.min(100000.0, Math.max(0.0, value))
  }
}
function setThermalLayerDensityMultiplier(value: number): void {
  const f = gnc.draft.environmentFault?.thermalLayer
  if (f && Number.isFinite(value)) {
    f.densityMultiplier = Math.min(2.0, Math.max(0.5, value))
  }
}

// I.3 emi_interference — broadband noise floor on a chosen sensor
// channel for [tStartS, tEndS]. Default seed: 5 s onset, 15 s end
// (10 s jam window — representative of pop-up EW threat), "all"
// channel (worst case — every sensor degraded), 40 dB noise floor
// (typical Soviet-era ground-based jammer noise floor).
function toggleEmiInterference(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureEnvironmentHolder()
  holder.emiInterference = checked
    ? {
        tStartS: 5.0,
        tEndS: 15.0,
        channel: 'all',
        noiseFloorDB: 40.0,
      }
    : null
  gnc.update({ environmentFault: holder })
}
function setEmiInterferenceTStartS(value: number): void {
  const f = gnc.draft.environmentFault?.emiInterference
  if (f && Number.isFinite(value)) f.tStartS = Math.max(0, value)
}
function setEmiInterferenceTEndS(value: number): void {
  const f = gnc.draft.environmentFault?.emiInterference
  if (f && Number.isFinite(value)) f.tEndS = Math.max(0, value)
}
function setEmiInterferenceChannel(
  value: 'imu' | 'gps' | 'mag' | 'baro' | 'pitot' | 'all',
): void {
  const f = gnc.draft.environmentFault?.emiInterference
  if (f) f.channel = value
}
function setEmiInterferenceNoiseFloorDB(value: number): void {
  const f = gnc.draft.environmentFault?.emiInterference
  if (f && Number.isFinite(value)) {
    f.noiseFloorDB = Math.min(120.0, Math.max(0.0, value))
  }
}

// I.4 solar_flare — sustained X-class storm event. Default seed:
// 0 s onset (mission-wide background), 120 s duration (2 min — far
// shorter than a real X-class flare; chosen as a sub-mission scale
// stress test), 0.5 severity (mid-X-class, GPS-skip non-trivial but
// recoverable).
function toggleSolarFlare(event: Event): void {
  const checked = (event.target as HTMLInputElement).checked
  const holder = ensureEnvironmentHolder()
  holder.solarFlare = checked
    ? {
        tStartS: 0.0,
        durationS: 120.0,
        severity: 0.5,
      }
    : null
  gnc.update({ environmentFault: holder })
}
function setSolarFlareTStartS(value: number): void {
  const f = gnc.draft.environmentFault?.solarFlare
  if (f && Number.isFinite(value)) f.tStartS = Math.max(0, value)
}
function setSolarFlareDurationS(value: number): void {
  const f = gnc.draft.environmentFault?.solarFlare
  if (f && Number.isFinite(value)) {
    f.durationS = Math.min(7200.0, Math.max(1.0, value))
  }
}
function setSolarFlareSeverity(value: number): void {
  const f = gnc.draft.environmentFault?.solarFlare
  if (f && Number.isFinite(value)) {
    f.severity = Math.min(1.0, Math.max(0.0, value))
  }
}

function resetAll(): void {
  if (gnc.draft.sensors) {
    gnc.draft.sensors.faults = null
  }
  // J-FAULT.2.1 — also clear actuator faults (they live on allocation).
  if (gnc.draft.allocation) {
    gnc.draft.allocation.faults = null
  }
  // J-FAULT.3.4 — also clear the Pogo permanent-physics event (lives
  // on gnc.draft directly, not under any holder). Sibling of fin_loss
  // disarm — the operator's intent always round-trips through the
  // wire so disarming clears every fault surface simultaneously.
  if (gnc.draft.pogoFault) {
    gnc.update({ pogoFault: null })
  }
  // J-FAULT.4.1 — also clear the recontact tracking permanent-physics
  // event (sibling of pogoFault disarm — both live on gnc.draft
  // directly without a holder framework).
  if (gnc.draft.recontactFault) {
    gnc.update({ recontactFault: null })
  }
  // J-FAULT.4.2 — also clear the plume impingement permanent-physics
  // event (sibling of recontactFault disarm — both live on
  // gnc.draft directly without a holder framework).
  if (gnc.draft.plumeImpingementFault) {
    gnc.update({ plumeImpingementFault: null })
  }
  // J-FAULT.4.3 — also clear the tumble dynamics permanent-physics
  // event (sibling of recontactFault + plumeImpingementFault disarm).
  if (gnc.draft.tumbleFault) {
    gnc.update({ tumbleFault: null })
  }
  // J-FAULT.5 — also clear the Phase 5 separation fault holder
  // (4 sub-faults D.4-D.7). Mirrors the engine-faults disarm above.
  if (gnc.draft.separationFault) {
    gnc.update({ separationFault: null })
  }
  // J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.5 — also clear Engine faults
  // (Category C transient injectors — flameout + combustion_instability).
  if (gnc.draft.engineFaults) {
    gnc.update({ engineFaults: null })
  }
  // J-FAULT.9 — also clear FCS computer faults (Category H.1-H.4
  // — watchdog + math_nan + stack + wcet). Sibling pattern to
  // engineFaults disarm.
  if (gnc.draft.fcsFault) {
    gnc.update({ fcsFault: null })
  }
  // J-FAULT.7 — also clear Communications faults (Category F.1-F.5
  // — can_bus_drop + uart_corruption + telemetry_loss + gps_spoofing
  // + gps_jamming). Sibling pattern to fcsFault + engineFaults disarm.
  if (gnc.draft.commsFault) {
    gnc.update({ commsFault: null })
  }
  // J-FAULT.8 — also clear Power faults (Category G.1-G.3 —
  // battery_sag + bus_undervoltage + power_surge). Sibling pattern.
  if (gnc.draft.powerFault) {
    gnc.update({ powerFault: null })
  }
  // J-FAULT.10 — also clear Environment faults (Category I.1-I.4 —
  // wind_gust + thermal_layer + emi_interference + solar_flare).
  // Sibling pattern. Collapses the holder back to null so the
  // run-wire (RunRequest.environment_fault) reverts to baseline
  // bit-exact (Rule #20).
  if (gnc.draft.environmentFault) {
    gnc.update({ environmentFault: null })
  }
}

// ── Collapse state (per Rule #94 — operational surface visible) ───────

const isOpen = ref<boolean>(true)
function onToggle(event: Event): void {
  isOpen.value = (event.target as HTMLDetailsElement).open
}
</script>

<template>
  <section
    class="fault-panel"
    data-rule94-surface="gnc-fault-injection"
    data-testid="gnc-fault-injection-panel"
  >
    <details
      :open="isOpen"
      @toggle="onToggle"
      data-state="root"
      class="fault-root"
    >
      <!-- ── Header (collapsed: title + active-count badge) ───────── -->
      <summary
        class="fault-summary"
        data-state="header"
      >
        <span class="fault-summary-icon">
          <Bug
            :size="14"
            aria-hidden="true"
          />
        </span>
        <span class="fault-summary-copy">
          <h4>{{ t('gncFault.title') }}</h4>
          <span>{{ t('gncFault.summary') }}</span>
        </span>
        <span
          v-if="activeCount > 0"
          class="fault-active-badge"
          data-testid="active-count-badge"
        >
          {{ t('gncFault.activeCount', { n: activeCount }) }}
        </span>
        <span class="fault-collapse">
          {{ isOpen ? t('gncFault.collapse') : t('gncFault.expand') }}
        </span>
      </summary>

      <!-- ── Body ─────────────────────────────────────────────────── -->
      <div class="fault-body" data-state="body">
        <p class="fault-intro">
          {{ t('gncFault.intro') }}
        </p>
        <p
          v-if="props.catalogReferenceLocked"
          class="fault-catalog-note"
          data-state="catalog-operational-note"
        >
          {{ t('gncFault.catalogReferenceOperationalNote') }}
        </p>

        <!-- ── Gyro stuck ──────────────────────────────────────── -->
        <div
          class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
          data-fault="gyro-stuck"
        >
          <label class="flex items-center gap-2 text-3xs">
            <input
              type="checkbox"
              :checked="gyroStuckEnabled"
              @change="toggleGyroStuck"
              data-field="gyro-stuck-enable"
              class="h-3 w-3 rounded border border-line"
            />
            <span class="font-medium text-text-secondary">{{ t('gncFault.gyroStuckTitle') }}</span>
            <span class="text-text-muted">{{ t('gncFault.gyroStuckHint') }}</span>
          </label>
          <div
            v-if="gyroStuckEnabled && faults.gyroStuck"
            class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
            data-state="gyro-stuck-fields"
          >
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="faults.gyroStuck.tStartS"
                @input="setGyroStartS(Number(($event.target as HTMLInputElement).value))"
                data-field="gyro-stuck-t-start"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.axis') }}</span>
              <select
                :value="faults.gyroStuck.axis"
                @change="setGyroAxis(($event.target as HTMLSelectElement).value as 'x' | 'y' | 'z')"
                data-field="gyro-stuck-axis"
                class="rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              >
                <option value="x">x</option>
                <option value="y">y</option>
                <option value="z">z</option>
              </select>
            </label>
          </div>
        </div>

        <!-- ── GPS dropout ─────────────────────────────────────── -->
        <div
          class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
          data-fault="gps-dropout"
        >
          <label class="flex items-center gap-2 text-3xs">
            <input
              type="checkbox"
              :checked="gpsDropoutEnabled"
              @change="toggleGpsDropout"
              data-field="gps-dropout-enable"
              class="h-3 w-3 rounded border border-line"
            />
            <span class="font-medium text-text-secondary">{{ t('gncFault.gpsDropoutTitle') }}</span>
            <span class="text-text-muted">{{ t('gncFault.gpsDropoutHint') }}</span>
          </label>
          <div
            v-if="gpsDropoutEnabled && faults.gpsDropout"
            class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
            data-state="gps-dropout-fields"
          >
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="faults.gpsDropout.tStartS"
                @input="setGpsStartS(Number(($event.target as HTMLInputElement).value))"
                data-field="gps-dropout-t-start"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="faults.gpsDropout.tEndS"
                @input="setGpsEndS(Number(($event.target as HTMLInputElement).value))"
                data-field="gps-dropout-t-end"
                :aria-invalid="gpsDropoutEndInvalid ? true : undefined"
                :aria-errormessage="gpsWindowError ? 'gps-dropout-error' : undefined"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
          <p
            v-if="gpsWindowError"
            class="pl-5 text-3xs text-red-600"
            data-state="gps-dropout-error"
            role="alert"
          >
            {{ gpsWindowError }}
          </p>
        </div>

        <!-- ── GPS position jump (J-FAULT.1.6, taxonomy A.6) ──── -->
        <div
          class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
          data-fault="gps-position-jump"
        >
          <label class="flex items-center gap-2 text-3xs">
            <input
              type="checkbox"
              :checked="gpsPositionJumpEnabled"
              @change="toggleGpsPositionJump"
              data-field="gps-position-jump-enable"
              class="h-3 w-3 rounded border border-line"
            />
            <span class="font-medium text-text-secondary">{{ t('gncFault.gpsPositionJumpTitle') }}</span>
            <span class="text-text-muted">{{ t('gncFault.gpsPositionJumpHint') }}</span>
          </label>
          <div
            v-if="gpsPositionJumpEnabled && faults.gpsPositionJump"
            class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
            data-state="gps-position-jump-fields"
          >
            <label class="flex items-center justify-between gap-1.5 col-span-2">
              <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="faults.gpsPositionJump.tStartS"
                @input="setGpsJumpStartS(Number(($event.target as HTMLInputElement).value))"
                data-field="gps-position-jump-t-start"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>

            <!-- NED offsets (m) -->
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.deltaN') }}</span>
              <input
                type="number"
                step="1"
                :value="faults.gpsPositionJump.deltaNM"
                @input="setGpsJumpDelta('deltaNM', Number(($event.target as HTMLInputElement).value))"
                data-field="gps-position-jump-delta-n"
                class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.deltaE') }}</span>
              <input
                type="number"
                step="1"
                :value="faults.gpsPositionJump.deltaEM"
                @input="setGpsJumpDelta('deltaEM', Number(($event.target as HTMLInputElement).value))"
                data-field="gps-position-jump-delta-e"
                class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5 col-span-2">
              <span class="text-text-muted">{{ t('gncFault.deltaD') }}</span>
              <input
                type="number"
                step="1"
                :value="faults.gpsPositionJump.deltaDM"
                @input="setGpsJumpDelta('deltaDM', Number(($event.target as HTMLInputElement).value))"
                data-field="gps-position-jump-delta-d"
                class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
        </div>

        <!-- ── Baro drift (J-FAULT.1.7, taxonomy A.7) ──────────── -->
        <div
          class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
          data-fault="baro-drift"
        >
          <label class="flex items-center gap-2 text-3xs">
            <input
              type="checkbox"
              :checked="baroDriftEnabled"
              @change="toggleBaroDrift"
              data-field="baro-drift-enable"
              class="h-3 w-3 rounded border border-line"
            />
            <span class="font-medium text-text-secondary">{{ t('gncFault.baroDriftTitle') }}</span>
            <span class="text-text-muted">{{ t('gncFault.baroDriftHint') }}</span>
          </label>
          <div
            v-if="baroDriftEnabled && faults.baroDrift"
            class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
            data-state="baro-drift-fields"
          >
            <label class="flex items-center justify-between gap-1.5 col-span-2">
              <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="faults.baroDrift.tStartS"
                @input="setBaroDriftStartS(Number(($event.target as HTMLInputElement).value))"
                data-field="baro-drift-t-start"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.pressureDrift') }}</span>
              <input
                type="number"
                step="0.5"
                :value="faults.baroDrift.pressureDriftPaPerS"
                @input="setBaroDriftRate('pressureDriftPaPerS', Number(($event.target as HTMLInputElement).value))"
                data-field="baro-drift-pressure-rate"
                class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.altitudeDrift') }}</span>
              <input
                type="number"
                step="0.05"
                :value="faults.baroDrift.altitudeDriftMPerS"
                @input="setBaroDriftRate('altitudeDriftMPerS', Number(($event.target as HTMLInputElement).value))"
                data-field="baro-drift-altitude-rate"
                class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
        </div>

        <!-- ── Pitot blocked (J-FAULT.1.8, taxonomy A.8) ───────── -->
        <div
          class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
          data-fault="pitot-blocked"
        >
          <label class="flex items-center gap-2 text-3xs">
            <input
              type="checkbox"
              :checked="pitotBlockedEnabled"
              :disabled="!pitotBlockedAvailable && !pitotBlockedEnabled"
              @change="togglePitotBlocked"
              data-field="pitot-blocked-enable"
              class="h-3 w-3 rounded border border-line"
            />
            <span class="font-medium text-text-secondary">{{ t('gncFault.pitotBlockedTitle') }}</span>
            <span class="text-text-muted">{{ t('gncFault.pitotBlockedHint') }}</span>
            <span class="rounded bg-warning/15 px-1 text-warning">{{ t('gncFault.unavailableNoRuntimeConsumer') }}</span>
          </label>
          <div
            v-if="pitotBlockedEnabled && faults.pitotBlocked"
            class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
            data-state="pitot-blocked-fields"
          >
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="faults.pitotBlocked.tStartS"
                @input="setPitotBlockedStartS(Number(($event.target as HTMLInputElement).value))"
                data-field="pitot-blocked-t-start"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.blockedPressure') }}</span>
              <input
                type="number"
                step="50"
                :value="faults.pitotBlocked.blockedPressurePa"
                @input="setPitotBlockedPressure(Number(($event.target as HTMLInputElement).value))"
                data-field="pitot-blocked-pressure"
                class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
        </div>

        <!-- ── Mag anomaly ─────────────────────────────────────── -->
        <div
          class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
          data-fault="mag-anomaly"
        >
          <label class="flex items-center gap-2 text-3xs">
            <input
              type="checkbox"
              :checked="magAnomalyEnabled"
              @change="toggleMagAnomaly"
              data-field="mag-anomaly-enable"
              class="h-3 w-3 rounded border border-line"
            />
            <span class="font-medium text-text-secondary">{{ t('gncFault.magAnomalyTitle') }}</span>
            <span class="text-text-muted">{{ t('gncFault.magAnomalyHint') }}</span>
          </label>
          <div
            v-if="magAnomalyEnabled && faults.magAnomaly"
            class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
            data-state="mag-anomaly-fields"
          >
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="faults.magAnomaly.tStartS"
                @input="setMagStartS(Number(($event.target as HTMLInputElement).value))"
                data-field="mag-anomaly-t-start"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.magnitudeDeg') }}</span>
              <input
                type="number"
                step="0.5"
                :value="faults.magAnomaly.magnitudeDeg"
                @input="setMagMagnitudeDeg(Number(($event.target as HTMLInputElement).value))"
                data-field="mag-anomaly-magnitude-deg"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
        </div>

        <!-- ── IMU saturate ────────────────────────────────────── -->
        <div
          class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
          data-fault="imu-saturate"
        >
          <label class="flex items-center gap-2 text-3xs">
            <input
              type="checkbox"
              :checked="imuSaturateEnabled"
              @change="toggleImuSaturate"
              data-field="imu-saturate-enable"
              class="h-3 w-3 rounded border border-line"
            />
            <span class="font-medium text-text-secondary">{{ t('gncFault.imuSaturateTitle') }}</span>
            <span class="text-text-muted">{{ t('gncFault.imuSaturateHint') }}</span>
          </label>
          <div
            v-if="imuSaturateEnabled && faults.imuSaturate"
            class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
            data-state="imu-saturate-fields"
          >
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="faults.imuSaturate.tStartS"
                @input="setImuStartS(Number(($event.target as HTMLInputElement).value))"
                data-field="imu-saturate-t-start"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="faults.imuSaturate.tEndS"
                @input="setImuEndS(Number(($event.target as HTMLInputElement).value))"
                data-field="imu-saturate-t-end"
                :aria-invalid="imuSaturateEndInvalid ? true : undefined"
                :aria-errormessage="imuWindowError ? 'imu-saturate-error' : undefined"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
          <p
            v-if="imuWindowError"
            class="pl-5 text-3xs text-red-600"
            data-state="imu-saturate-error"
            role="alert"
          >
            {{ imuWindowError }}
          </p>
        </div>

        <!-- ── IMU bias walk (J-FAULT.1.5, taxonomy A.5) ───────── -->
        <div
          class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
          data-fault="imu-bias-walk"
        >
          <label class="flex items-center gap-2 text-3xs">
            <input
              type="checkbox"
              :checked="imuBiasWalkEnabled"
              @change="toggleImuBiasWalk"
              data-field="imu-bias-walk-enable"
              class="h-3 w-3 rounded border border-line"
            />
            <span class="font-medium text-text-secondary">{{ t('gncFault.imuBiasWalkTitle') }}</span>
            <span class="text-text-muted">{{ t('gncFault.imuBiasWalkHint') }}</span>
          </label>
          <div
            v-if="imuBiasWalkEnabled && faults.imuBiasWalk"
            class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
            data-state="imu-bias-walk-fields"
          >
            <label class="flex items-center justify-between gap-1.5 col-span-2">
              <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
              <input
                type="number"
                step="0.1"
                min="0"
                :value="faults.imuBiasWalk.tStartS"
                @input="setBiasWalkStartS(Number(($event.target as HTMLInputElement).value))"
                data-field="imu-bias-walk-t-start"
                class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>

            <!-- Accel drift rates (m/s²/s) -->
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.accelDriftX') }}</span>
              <input
                type="number"
                step="0.01"
                min="-0.5"
                max="0.5"
                :value="faults.imuBiasWalk.accelDriftXMS2PerS"
                @input="setBiasWalkRate('accelDriftXMS2PerS', Number(($event.target as HTMLInputElement).value))"
                data-field="imu-bias-walk-accel-x"
                class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.accelDriftY') }}</span>
              <input
                type="number"
                step="0.01"
                min="-0.5"
                max="0.5"
                :value="faults.imuBiasWalk.accelDriftYMS2PerS"
                @input="setBiasWalkRate('accelDriftYMS2PerS', Number(($event.target as HTMLInputElement).value))"
                data-field="imu-bias-walk-accel-y"
                class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.accelDriftZ') }}</span>
              <input
                type="number"
                step="0.01"
                min="-0.5"
                max="0.5"
                :value="faults.imuBiasWalk.accelDriftZMS2PerS"
                @input="setBiasWalkRate('accelDriftZMS2PerS', Number(($event.target as HTMLInputElement).value))"
                data-field="imu-bias-walk-accel-z"
                class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>

            <!-- Gyro drift rates (rad/s/s) -->
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.gyroDriftX') }}</span>
              <input
                type="number"
                step="0.0001"
                min="-0.5"
                max="0.5"
                :value="faults.imuBiasWalk.gyroDriftXRadSPerS"
                @input="setBiasWalkRate('gyroDriftXRadSPerS', Number(($event.target as HTMLInputElement).value))"
                data-field="imu-bias-walk-gyro-x"
                class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.gyroDriftY') }}</span>
              <input
                type="number"
                step="0.0001"
                min="-0.5"
                max="0.5"
                :value="faults.imuBiasWalk.gyroDriftYRadSPerS"
                @input="setBiasWalkRate('gyroDriftYRadSPerS', Number(($event.target as HTMLInputElement).value))"
                data-field="imu-bias-walk-gyro-y"
                class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
            <label class="flex items-center justify-between gap-1.5">
              <span class="text-text-muted">{{ t('gncFault.gyroDriftZ') }}</span>
              <input
                type="number"
                step="0.0001"
                min="-0.5"
                max="0.5"
                :value="faults.imuBiasWalk.gyroDriftZRadSPerS"
                @input="setBiasWalkRate('gyroDriftZRadSPerS', Number(($event.target as HTMLInputElement).value))"
                data-field="imu-bias-walk-gyro-z"
                class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
              />
            </label>
          </div>
        </div>

        <!-- ── Actuators group header (J-FAULT.2.1, taxonomy B) ─── -->
        <!--
          Visual separator + group label so the operator sees that
          actuator faults live on a DIFFERENT draft path (allocation.
          faults) than the sensor faults above (sensors.faults).
          Rule #94 progressive disclosure: same panel, two semantic
          groups, single Reset button at the bottom clears both.
        -->
        <div class="mt-3 border-t border-line/40 pt-3" data-group="actuator-faults">
          <p class="mb-2 text-3xs font-semibold uppercase tracking-wide text-text-muted">
            {{ t('gncFault.actuatorsGroup') }}
          </p>

          <!-- ── Servo stuck (J-FAULT.2.1, taxonomy B.1) ───────── -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="servo-stuck"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="servoStuckEnabled"
                @change="toggleServoStuck"
                data-field="servo-stuck-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.servoStuckTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.servoStuckHint') }}</span>
            </label>
            <div
              v-if="servoStuckEnabled && actuatorFaults.servoStuck"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="servo-stuck-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="actuatorFaults.servoStuck.tStartS"
                  @input="setServoStuckStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="servo-stuck-t-start"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.finIdx') }}</span>
                <input
                  type="number"
                  step="1"
                  min="0"
                  max="3"
                  :value="actuatorFaults.servoStuck.finIdx"
                  @input="setServoStuckFinIdx(Number(($event.target as HTMLInputElement).value))"
                  data-field="servo-stuck-fin-idx"
                  class="w-12 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.jamAngleRad') }}</span>
                <input
                  type="number"
                  step="0.01"
                  :value="actuatorFaults.servoStuck.jamAngleRad"
                  @input="setServoStuckJamAngle(Number(($event.target as HTMLInputElement).value))"
                  data-field="servo-stuck-jam-angle"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>

          <!-- ── Servo runaway (J-FAULT.2.1B, taxonomy B.2) ───── -->
          <!--
            Worst-case control authority drain: the fin drives to its
            mechanical stop (±delta_max) ignoring commands. UNLIKE
            servo_stuck (3 fields: tStart + finIdx + jamAngle), the
            runaway fault has only 3 fields too BUT the magnitude is
            the model's delta_max, not operator-chosen — only the
            DIRECTION (±1) is operator-chosen. The select picks
            +1 (positive stop) or -1 (negative stop) so the operator
            can test the allocator's response to opposite-saturation
            asymmetries.
          -->
          <div
            class="mt-2 space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="servo-runaway"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="servoRunawayEnabled"
                @change="toggleServoRunaway"
                data-field="servo-runaway-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.servoRunawayTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.servoRunawayHint') }}</span>
            </label>
            <div
              v-if="servoRunawayEnabled && actuatorFaults.servoRunaway"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="servo-runaway-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="actuatorFaults.servoRunaway.tStartS"
                  @input="setServoRunawayStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="servo-runaway-t-start"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.finIdx') }}</span>
                <input
                  type="number"
                  step="1"
                  min="0"
                  max="3"
                  :value="actuatorFaults.servoRunaway.finIdx"
                  @input="setServoRunawayFinIdx(Number(($event.target as HTMLInputElement).value))"
                  data-field="servo-runaway-fin-idx"
                  class="w-12 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.runawayDirection') }}</span>
                <select
                  :value="actuatorFaults.servoRunaway.direction"
                  @change="setServoRunawayDirection(Number(($event.target as HTMLSelectElement).value))"
                  data-field="servo-runaway-direction"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                >
                  <option :value="1">+δmax</option>
                  <option :value="-1">−δmax</option>
                </select>
              </label>
            </div>
          </div>

          <!-- ── Servo rate-limited (J-FAULT.2.1C, taxonomy B.3) ─ -->
          <!--
            Degraded actuator bandwidth: the fin still follows commands,
            just slower. The operator sets a new rate ceiling (rad/s)
            that REPLACES the model's nominal rate_max for the named
            fin only. UNLIKE servo_stuck (B.1) + servo_runaway (B.2)
            which reuse the jam_fin mechanism, B.3 uses a NEW per-fin
            rate cap on ActuatorModel — distinct dynamics primitive.
            Default seed picks fin 2 (DIFFERENT from servoStuck's fin 0
            + servoRunaway's fin 1) so all three faults can be armed
            simultaneously on different fins.
          -->
          <div
            class="mt-2 space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="servo-rate-limited"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="servoRateLimitedEnabled"
                @change="toggleServoRateLimited"
                data-field="servo-rate-limited-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.servoRateLimitedTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.servoRateLimitedHint') }}</span>
            </label>
            <div
              v-if="servoRateLimitedEnabled && actuatorFaults.servoRateLimited"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="servo-rate-limited-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="actuatorFaults.servoRateLimited.tStartS"
                  @input="setServoRateLimitedStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="servo-rate-limited-t-start"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.finIdx') }}</span>
                <input
                  type="number"
                  step="1"
                  min="0"
                  max="3"
                  :value="actuatorFaults.servoRateLimited.finIdx"
                  @input="setServoRateLimitedFinIdx(Number(($event.target as HTMLInputElement).value))"
                  data-field="servo-rate-limited-fin-idx"
                  class="w-12 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.rateMaxRadS') }}</span>
                <input
                  type="number"
                  step="0.05"
                  min="0.000001"
                  :value="actuatorFaults.servoRateLimited.rateMaxRadS"
                  @input="setServoRateLimitedRateMax(Number(($event.target as HTMLInputElement).value))"
                  data-field="servo-rate-limited-rate-max"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>

          <!-- ── TVC stuck (J-FAULT.2.2, taxonomy B.4) ──────────── -->
          <!--
            Thrust-Vector Control nozzle locks at a 2-axis (pitch + yaw)
            target. DIFFERENT target model from B.1-B.3 (TvcModel stub
            vs fin ActuatorModel). The runtime dispatch is a silent
            no-op when the host vehicle has no TVC archetype — today's
            JIHAD catalog is 38/38 fin-only per AGENTS.md §6.3, so the
            operator's intent reaches the audit log + the Pydantic
            envelope but the live model is unchanged. Full Simulator
            integration deferred to J-FAULT.2.2.WIDER-SWEEP. Default
            seed picks t=2.0s (LATER than the servo defaults so all
            four B faults can be chained without overlap) + pitch=+0.05
            rad (~2.9°) + yaw=0 (single-axis perturbation first).
          -->
          <div
            class="mt-2 space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="tvc-stuck"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="tvcStuckEnabled"
                :disabled="!tvcStuckAvailable && !tvcStuckEnabled"
                @change="toggleTvcStuck"
                data-field="tvc-stuck-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.tvcStuckTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.tvcStuckHint') }}</span>
              <span class="rounded bg-warning/15 px-1 text-warning">{{ t('gncFault.unavailableNoRuntimeConsumer') }}</span>
            </label>
            <div
              v-if="tvcStuckEnabled && actuatorFaults.tvcStuck"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="tvc-stuck-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="actuatorFaults.tvcStuck.tStartS"
                  @input="setTvcStuckStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="tvc-stuck-t-start"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.jamAnglePitchRad') }}</span>
                <input
                  type="number"
                  step="0.01"
                  min="-0.7854"
                  max="0.7854"
                  :value="actuatorFaults.tvcStuck.jamAnglePitchRad"
                  @input="setTvcStuckJamAnglePitch(Number(($event.target as HTMLInputElement).value))"
                  data-field="tvc-stuck-jam-angle-pitch"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.jamAngleYawRad') }}</span>
                <input
                  type="number"
                  step="0.01"
                  min="-0.7854"
                  max="0.7854"
                  :value="actuatorFaults.tvcStuck.jamAngleYawRad"
                  @input="setTvcStuckJamAngleYaw(Number(($event.target as HTMLInputElement).value))"
                  data-field="tvc-stuck-jam-angle-yaw"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>
        </div>

        <!-- ── J-FAULT.3.4 (taxonomy C.6) — Pogo Physics group ─── -->
        <!--
          PERMANENT structural-propulsion physics. SIBLING of fin_loss
          (B.5) in lifecycle (no Monte Carlo release; persists for the
          rest of the run) but ENGINE-ADJACENT, not actuator-adjacent —
          so it lives in its own panel group (not inside Actuators).
          The amber "Permanent physics" banner mirrors the fin_loss
          UX so the operator sees the irrevocability cue twice when
          arming both.
          
          The default seed is the UNSTABLE GROWING case (dampingRatio
          = -0.05 1/s — matches Apollo 13 S-II S-IIo observation
          per NASA TM-X-1419 §III) so the operator immediately feels
          the controller's notch-filter / accumulator response. To
          test SUPPRESSION HARDWARE, flip dampingRatio to +0.1 (decay
          envelope ⇒ Pogo bursts then dies).
        -->
        <!-- ── Engine faults (Phase 3 transient injectors C.1 + C.7) ─── -->
        <!--
          J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.5 — Engine fault group.
          Sibling of the Sensor + Actuator groups. Two transient injectors:
            * C.1 flameout (Pattern A — direct IPropulsionSource cutoff)
            * C.7 combustion_instability (Pattern B — scalar multiplier
              accumulator + deterministic RNG)
          C.6 Pogo lives in its own group below (PERMANENT physics, NOT
          a transient injector — see separation rationale in the comment
          above the togglePogo function).
        -->
        <div
          class="space-y-2 rounded-md border border-line/40 bg-graphite-panel/40 px-3 py-2"
          data-fault-group="engine"
        >
          <h5 class="flex items-center gap-2 text-3xs font-semibold uppercase tracking-wide text-text-secondary">
            {{ t('gncFault.engineGroup') }}
          </h5>
          <!-- C.1 flameout ──────────────────────────────────────────── -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="flameout"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="flameoutEnabled"
                @change="toggleFlameout"
                data-field="flameout-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.flameoutTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.flameoutHint') }}</span>
            </label>
            <div
              v-if="flameoutEnabled && engineFaults.flameout"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="flameout-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="engineFaults.flameout.tStartS"
                  @input="setFlameoutTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="flameout-t-start"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>
          <!-- C.7 combustion_instability ───────────────────────────── -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="combustion-instability"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="combustionInstabilityEnabled"
                @change="toggleCombustionInstability"
                data-field="combustion-instability-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.combustionInstabilityTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.combustionInstabilityHint') }}</span>
            </label>
            <div
              v-if="combustionInstabilityEnabled && engineFaults.combustionInstability"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="combustion-instability-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="engineFaults.combustionInstability.tStartS"
                  @input="setCombustionInstabilityTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="combustion-instability-t-start"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
                <input
                  type="number"
                  step="0.5"
                  min="0"
                  :value="engineFaults.combustionInstability.tEndS"
                  @input="setCombustionInstabilityTEndS(Number(($event.target as HTMLInputElement).value))"
                  data-field="combustion-instability-t-end"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.frequencyHz') }}</span>
                <input
                  type="number"
                  step="10"
                  min="0.01"
                  max="5000"
                  :value="engineFaults.combustionInstability.frequencyHz"
                  @input="setCombustionInstabilityFrequencyHz(Number(($event.target as HTMLInputElement).value))"
                  data-field="combustion-instability-frequency"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.amplitudePct') }}</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="0.5"
                  :value="engineFaults.combustionInstability.amplitudePct"
                  @input="setCombustionInstabilityAmplitudePct(Number(($event.target as HTMLInputElement).value))"
                  data-field="combustion-instability-amplitude"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.noiseSigmaPct') }}</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="0.5"
                  :value="engineFaults.combustionInstability.noiseSigmaPct"
                  @input="setCombustionInstabilityNoiseSigmaPct(Number(($event.target as HTMLInputElement).value))"
                  data-field="combustion-instability-noise"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>
          <!-- C.2/C.3 thrust_scale (combined under/over performance) ── -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="thrust-scale"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="thrustScaleEnabled"
                @change="toggleThrustScale"
                data-field="thrust-scale-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.thrustScaleTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.thrustScaleHint') }}</span>
            </label>
            <div
              v-if="thrustScaleEnabled && engineFaults.thrustScale"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="thrust-scale-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="engineFaults.thrustScale.tStartS"
                  @input="setThrustScaleTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="thrust-scale-t-start"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
                <input
                  type="number"
                  step="0.5"
                  min="0"
                  :value="engineFaults.thrustScale.tEndS"
                  @input="setThrustScaleTEndS(Number(($event.target as HTMLInputElement).value))"
                  data-field="thrust-scale-t-end"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.thrustScaleScale') }}</span>
                <input
                  type="number"
                  step="0.05"
                  min="0.0001"
                  max="5"
                  :value="engineFaults.thrustScale.scale"
                  @input="setThrustScaleScale(Number(($event.target as HTMLInputElement).value))"
                  data-field="thrust-scale-scale"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>
          <!-- C.4 thrust_asymmetry (multi-nozzle differential) ──────── -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="thrust-asymmetry"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="thrustAsymmetryEnabled"
                @change="toggleThrustAsymmetry"
                data-field="thrust-asymmetry-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.thrustAsymmetryTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.thrustAsymmetryHint') }}</span>
            </label>
            <div
              v-if="thrustAsymmetryEnabled && engineFaults.thrustAsymmetry"
              class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="thrust-asymmetry-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="engineFaults.thrustAsymmetry.tStartS"
                  @input="setThrustAsymmetryTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="thrust-asymmetry-t-start"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
                <input
                  type="number"
                  step="0.5"
                  min="0"
                  :value="engineFaults.thrustAsymmetry.tEndS"
                  @input="setThrustAsymmetryTEndS(Number(($event.target as HTMLInputElement).value))"
                  data-field="thrust-asymmetry-t-end"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.sideForceBodyYN') }}</span>
                <input
                  type="number"
                  step="10"
                  min="-1000000"
                  max="1000000"
                  :value="engineFaults.thrustAsymmetry.sideForceBodyYN"
                  @input="setThrustAsymmetrySideForceBodyYN(Number(($event.target as HTMLInputElement).value))"
                  data-field="thrust-asymmetry-fy"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.sideForceBodyZN') }}</span>
                <input
                  type="number"
                  step="10"
                  min="-1000000"
                  max="1000000"
                  :value="engineFaults.thrustAsymmetry.sideForceBodyZN"
                  @input="setThrustAsymmetrySideForceBodyZN(Number(($event.target as HTMLInputElement).value))"
                  data-field="thrust-asymmetry-fz"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>
          <!-- C.5 nozzle_burn_through (progressive Isp degradation) ─── -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="nozzle-burn-through"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="nozzleBurnThroughEnabled"
                @change="toggleNozzleBurnThrough"
                data-field="nozzle-burn-through-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.nozzleBurnThroughTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.nozzleBurnThroughHint') }}</span>
            </label>
            <div
              v-if="nozzleBurnThroughEnabled && engineFaults.nozzleBurnThrough"
              class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="nozzle-burn-through-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="engineFaults.nozzleBurnThrough.tStartS"
                  @input="setNozzleBurnThroughTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="nozzle-burn-through-t-start"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.ratePerS') }}</span>
                <input
                  type="number"
                  step="0.01"
                  min="0.001"
                  max="1.0"
                  :value="engineFaults.nozzleBurnThrough.ratePerS"
                  @input="setNozzleBurnThroughRatePerS(Number(($event.target as HTMLInputElement).value))"
                  data-field="nozzle-burn-through-rate"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>
        </div>

        <div
          class="space-y-2 rounded-md border border-dashed border-amber-500/40 bg-amber-500/10 px-3 py-2"
          data-fault-group="pogo-physics"
        >
          <h5 class="flex items-center gap-2 text-3xs font-semibold uppercase tracking-wide text-amber-600">
            {{ t('gncFault.pogoGroup') }}
          </h5>
          <p class="text-3xs leading-relaxed text-text-tertiary">
            {{ t('gncFault.pogoBanner') }}
          </p>
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="pogo"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="pogoEnabled"
                @change="togglePogo"
                data-field="pogo-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.pogoTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.pogoHint') }}</span>
            </label>
            <div
              v-if="pogoEnabled && pogoFault"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="pogo-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="pogoFault.tOnsetS"
                  @input="setPogoTOnsetS(Number(($event.target as HTMLInputElement).value))"
                  data-field="pogo-t-start"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.frequencyHz') }}</span>
                <input
                  type="number"
                  step="0.5"
                  min="0.1"
                  max="100"
                  :value="pogoFault.frequencyHz"
                  @input="setPogoFrequencyHz(Number(($event.target as HTMLInputElement).value))"
                  data-field="pogo-frequency"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.amplitudePct') }}</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="0.5"
                  :value="pogoFault.amplitudeFraction"
                  @input="setPogoAmplitudeFraction(Number(($event.target as HTMLInputElement).value))"
                  data-field="pogo-amplitude"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.dampingRatio') }}</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="1"
                  :value="pogoFault.dampingRatio"
                  @input="setPogoDampingRatio(Number(($event.target as HTMLInputElement).value))"
                  data-field="pogo-damping"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>
        </div>

        <!-- ── J-FAULT.4.1 (taxonomy D.1) — Separation Physics group ─── -->
        <!--
          PERMANENT post-separation physics. SIBLING of fin_loss (B.5) +
          Pogo (C.6): NO Monte Carlo release; persists for the rest of
          the run.

          This group is shared with parallel agents working on D.2 plume
          impingement + D.3 tumble dynamics. The D.1 recontact tracking
          sub-section ships first (J-FAULT.4.1); the other 2 sub-sections
          land into this same group as they close. The group label
          ("Separation Physics") covers the 3 sibling sub-sections + the
          group banner explains why all 3 are permanent post-separation
          physics (not transient injectors).

          The amber "Permanent physics" banner mirrors the fin_loss + Pogo
          UX so the operator sees the irrevocability cue consistently
          across all 3 permanent-physics groups (Allocation + Pogo Physics
          + Separation Physics).

          Default seed: tactical 2-stage signature (booster mass ~100 kg,
          spring Δv -1 m/s, 5 m safety threshold, 60 s tracking horizon).
          To explore the catastrophic recontact case, increase
          recontactThresholdM (e.g. 50 m for space-launcher-class margin)
          and/or reduce |initialDeltaVBodyXMS| toward 0.1 m/s (weak
          separation spring) — the CPA will drop below the threshold +
          recontactWarning will flip true.
        -->
        <div
          class="space-y-2 rounded-md border border-dashed border-amber-500/40 bg-amber-500/10 px-3 py-2"
          data-fault-group="separation-physics"
        >
          <h5 class="flex items-center gap-2 text-3xs font-semibold uppercase tracking-wide text-amber-600">
            {{ t('gncFault.separationGroup') }}
          </h5>
          <p class="text-3xs leading-relaxed text-text-tertiary">
            {{ t('gncFault.separationBanner') }}
          </p>
          <!-- D.1 recontact tracking ─────────────────────────────── -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="recontact-tracking"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="recontactEnabled"
                @change="toggleRecontact"
                data-field="recontact-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.recontactTrackingTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.recontactTrackingHint') }}</span>
            </label>
            <div
              v-if="recontactEnabled && recontactFault"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="recontact-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tSeparationS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="recontactFault.tSeparationS"
                  @input="setRecontactTSeparationS(Number(($event.target as HTMLInputElement).value))"
                  data-field="recontact-t-separation"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.initialDeltaVX') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="-20"
                  max="20"
                  :value="recontactFault.initialDeltaVBodyXMS"
                  @input="setRecontactDeltaVX(Number(($event.target as HTMLInputElement).value))"
                  data-field="recontact-delta-v-x"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.initialDeltaVY') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="-20"
                  max="20"
                  :value="recontactFault.initialDeltaVBodyYMS"
                  @input="setRecontactDeltaVY(Number(($event.target as HTMLInputElement).value))"
                  data-field="recontact-delta-v-y"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.initialDeltaVZ') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="-20"
                  max="20"
                  :value="recontactFault.initialDeltaVBodyZMS"
                  @input="setRecontactDeltaVZ(Number(($event.target as HTMLInputElement).value))"
                  data-field="recontact-delta-v-z"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.recontactMassKg') }}</span>
                <input
                  type="number"
                  step="10"
                  min="0.1"
                  max="1000000"
                  :value="recontactFault.massKg"
                  @input="setRecontactMassKg(Number(($event.target as HTMLInputElement).value))"
                  data-field="recontact-mass"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.recontactCdAM2') }}</span>
                <input
                  type="number"
                  step="0.05"
                  min="0"
                  max="100"
                  :value="recontactFault.cdAM2"
                  @input="setRecontactCdAM2(Number(($event.target as HTMLInputElement).value))"
                  data-field="recontact-cd-a"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.recontactThresholdM') }}</span>
                <input
                  type="number"
                  step="1"
                  min="0.1"
                  max="10000"
                  :value="recontactFault.recontactThresholdM"
                  @input="setRecontactThresholdM(Number(($event.target as HTMLInputElement).value))"
                  data-field="recontact-threshold"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.recontactMaxTrackS') }}</span>
                <input
                  type="number"
                  step="5"
                  min="0.1"
                  max="600"
                  :value="recontactFault.maxTrackDurationS"
                  @input="setRecontactMaxTrackDurationS(Number(($event.target as HTMLInputElement).value))"
                  data-field="recontact-max-track"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>
          <!-- D.2 plume impingement ─────────────────────────────── -->
          <div
            class="mt-2 space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="plume-impingement"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="plumeEnabled"
                @change="togglePlume"
                data-field="plume-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.plumeImpingementTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.plumeImpingementHint') }}</span>
            </label>
            <!-- D.1 dependency info badge. Surfaces the cross-fault
                 requirement that the operator needs to also arm
                 recontact tracking for the plume to compute flux. -->
            <p
              v-if="plumeEnabled"
              class="rounded bg-amber-500/10 border border-amber-500/30 px-2 py-1 text-3xs text-amber-700 pl-5"
              data-state="plume-d1-dependency-badge"
            >
              {{ t('gncFault.plumeD1DependencyBadge') }}
            </p>
            <div
              v-if="plumeEnabled && plumeFault"
              class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="plume-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.plumeTIgnitionS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="plumeFault.tIgnitionS"
                  @input="setPlumeTIgnitionS(Number(($event.target as HTMLInputElement).value))"
                  data-field="plume-t-ignition"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.plumeTEndS') }}</span>
                <input
                  type="number"
                  step="0.5"
                  min="0"
                  :value="plumeFault.tEndS"
                  @input="setPlumeTEndS(Number(($event.target as HTMLInputElement).value))"
                  data-field="plume-t-end"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.plumeHalfAngleDeg') }}</span>
                <input
                  type="number"
                  step="0.5"
                  min="0.1"
                  max="89.9"
                  :value="plumeFault.plumeHalfAngleDeg"
                  @input="setPlumeHalfAngleDeg(Number(($event.target as HTMLInputElement).value))"
                  data-field="plume-half-angle"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.plumeOriginOffsetM') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  max="50"
                  :value="plumeFault.plumeOriginOffsetM"
                  @input="setPlumeOriginOffsetM(Number(($event.target as HTMLInputElement).value))"
                  data-field="plume-origin-offset"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5 col-span-2">
                <span class="text-text-muted">{{ t('gncFault.plumeThermalFluxAt1m') }}</span>
                <input
                  type="number"
                  step="1000"
                  min="0.001"
                  max="1e7"
                  :value="plumeFault.thermalFluxAt1mWM2"
                  @input="setPlumeThermalFluxAt1mWM2(Number(($event.target as HTMLInputElement).value))"
                  data-field="plume-thermal-flux-1m"
                  class="w-24 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5 col-span-2">
                <span class="text-text-muted">{{ t('gncFault.plumeDynamicPressureAt1m') }}</span>
                <input
                  type="number"
                  step="10"
                  min="0.001"
                  max="1e6"
                  :value="plumeFault.dynamicPressureAt1mPa"
                  @input="setPlumeDynamicPressureAt1mPa(Number(($event.target as HTMLInputElement).value))"
                  data-field="plume-dynamic-pressure-1m"
                  class="w-24 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.plumeBoosterExposedAreaM2') }}</span>
                <input
                  type="number"
                  step="0.01"
                  min="0.000001"
                  max="100"
                  :value="plumeFault.boosterExposedAreaM2"
                  @input="setPlumeBoosterExposedAreaM2(Number(($event.target as HTMLInputElement).value))"
                  data-field="plume-booster-area"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.plumeBoosterThermalLimit') }}</span>
                <input
                  type="number"
                  step="10000"
                  min="0.001"
                  max="1e8"
                  :value="plumeFault.boosterThermalLimitWM2"
                  @input="setPlumeBoosterThermalLimitWM2(Number(($event.target as HTMLInputElement).value))"
                  data-field="plume-booster-thermal-limit"
                  class="w-24 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>
          <!--
            D.3 tumble dynamics inserts here as the third sibling
            sub-section of the Separation Physics group. Agent 2 owns
            that sub-section.
          -->
        </div>

        <!-- ── J-FAULT.5 (taxonomy D.4-D.7) — Separation Faults group ─── -->
        <!--
          Phase 5 founding (2026-06-07). Distinct from the "Separation
          Physics" group above (D.1-D.3 permanent physics): D.4-D.7
          are TRANSIENT design-only injectors that pathologise the
          existing mass_model_->execute_separation event chain. They
          live in jihad::sim::fault_injection::separation_faults::
          (NOT in dynamics:: like the Phase 4 trio). The 4 sub-faults
          are independent — operator can arm any subset.

          Sub-sections:
            D.4 asymmetric_separation — angular kick at separation
            D.5 bolt_failure          — Cold/Hot/MIRV/Parallel suppress
            D.6 fairing_failure       — Fairing event suppress
            D.7 drop_tank_failure     — DropTank event suppress
        -->
        <div class="space-y-2 border-t border-line/40 pt-2">
          <div class="text-3xs uppercase tracking-wider text-text-muted">
            Separation Faults (D.4-D.7)
          </div>

          <!-- D.4 asymmetric_separation -->
          <div class="rounded border border-line/30 bg-graphite-panel/40 px-2 py-1.5">
            <label class="flex items-center gap-2 text-2xs text-text-secondary">
              <input
                type="checkbox"
                :checked="asymmetricSeparationEnabled"
                @change="toggleAsymmetricSeparation"
                data-action="toggle-asymmetric-separation"
                class="h-3 w-3"
              />
              <span class="font-medium">D.4 asymmetric_separation</span>
              <span class="text-3xs text-text-muted">(angular kick at separation)</span>
            </label>
            <div v-if="asymmetricSeparationEnabled && separationFault?.asymmetric" class="mt-1 grid grid-cols-4 gap-2 pl-5 text-3xs">
              <label class="flex flex-col">
                <span class="text-text-muted">t_start (s)</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="separationFault.asymmetric.tStartS"
                  @input="setAsymmetricTStartS(Number(($event.target as HTMLInputElement).value))"
                  class="rounded border border-line/40 bg-graphite-panel/60 px-1 py-0.5"
                />
              </label>
              <label class="flex flex-col">
                <span class="text-text-muted">Δωx (rad/s)</span>
                <input
                  type="number"
                  step="0.01"
                  min="-0.5"
                  max="0.5"
                  :value="separationFault.asymmetric.deltaOmegaBodyXRadS"
                  @input="setAsymmetricDeltaOmegaX(Number(($event.target as HTMLInputElement).value))"
                  class="rounded border border-line/40 bg-graphite-panel/60 px-1 py-0.5"
                />
              </label>
              <label class="flex flex-col">
                <span class="text-text-muted">Δωy (rad/s)</span>
                <input
                  type="number"
                  step="0.01"
                  min="-0.5"
                  max="0.5"
                  :value="separationFault.asymmetric.deltaOmegaBodyYRadS"
                  @input="setAsymmetricDeltaOmegaY(Number(($event.target as HTMLInputElement).value))"
                  class="rounded border border-line/40 bg-graphite-panel/60 px-1 py-0.5"
                />
              </label>
              <label class="flex flex-col">
                <span class="text-text-muted">Δωz (rad/s)</span>
                <input
                  type="number"
                  step="0.01"
                  min="-0.5"
                  max="0.5"
                  :value="separationFault.asymmetric.deltaOmegaBodyZRadS"
                  @input="setAsymmetricDeltaOmegaZ(Number(($event.target as HTMLInputElement).value))"
                  class="rounded border border-line/40 bg-graphite-panel/60 px-1 py-0.5"
                />
              </label>
            </div>
          </div>

          <!-- D.5 bolt_failure -->
          <div class="rounded border border-line/30 bg-graphite-panel/40 px-2 py-1.5">
            <label class="flex items-center gap-2 text-2xs text-text-secondary">
              <input
                type="checkbox"
                :checked="boltFailureEnabled"
                @change="toggleBoltFailure"
                data-action="toggle-bolt-failure"
                class="h-3 w-3"
              />
              <span class="font-medium">D.5 bolt_failure</span>
              <span class="text-3xs text-text-muted">(hung-stage — Cold/Hot/MIRV/Parallel)</span>
            </label>
            <div v-if="boltFailureEnabled && separationFault?.boltFailure" class="mt-1 grid grid-cols-4 gap-2 pl-5 text-3xs">
              <label class="flex flex-col">
                <span class="text-text-muted">t_start (s)</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="separationFault.boltFailure.tStartS"
                  @input="setBoltFailureTStartS(Number(($event.target as HTMLInputElement).value))"
                  class="rounded border border-line/40 bg-graphite-panel/60 px-1 py-0.5"
                />
              </label>
            </div>
          </div>

          <!-- D.6 fairing_failure -->
          <div class="rounded border border-line/30 bg-graphite-panel/40 px-2 py-1.5">
            <label class="flex items-center gap-2 text-2xs text-text-secondary">
              <input
                type="checkbox"
                :checked="fairingFailureEnabled"
                @change="toggleFairingFailure"
                data-action="toggle-fairing-failure"
                class="h-3 w-3"
              />
              <span class="font-medium">D.6 fairing_failure</span>
              <span class="text-3xs text-text-muted">(Fairing event suppress)</span>
            </label>
            <div v-if="fairingFailureEnabled && separationFault?.fairingFailure" class="mt-1 grid grid-cols-4 gap-2 pl-5 text-3xs">
              <label class="flex flex-col">
                <span class="text-text-muted">t_start (s)</span>
                <input
                  type="number"
                  step="1"
                  min="0"
                  :value="separationFault.fairingFailure.tStartS"
                  @input="setFairingFailureTStartS(Number(($event.target as HTMLInputElement).value))"
                  class="rounded border border-line/40 bg-graphite-panel/60 px-1 py-0.5"
                />
              </label>
            </div>
          </div>

          <!-- D.7 drop_tank_failure -->
          <div class="rounded border border-line/30 bg-graphite-panel/40 px-2 py-1.5">
            <label class="flex items-center gap-2 text-2xs text-text-secondary">
              <input
                type="checkbox"
                :checked="dropTankFailureEnabled"
                @change="toggleDropTankFailure"
                data-action="toggle-drop-tank-failure"
                class="h-3 w-3"
              />
              <span class="font-medium">D.7 drop_tank_failure</span>
              <span class="text-3xs text-text-muted">(DropTank event suppress)</span>
            </label>
            <div v-if="dropTankFailureEnabled && separationFault?.dropTankFailure" class="mt-1 grid grid-cols-4 gap-2 pl-5 text-3xs">
              <label class="flex flex-col">
                <span class="text-text-muted">t_start (s)</span>
                <input
                  type="number"
                  step="1"
                  min="0"
                  :value="separationFault.dropTankFailure.tStartS"
                  @input="setDropTankFailureTStartS(Number(($event.target as HTMLInputElement).value))"
                  class="rounded border border-line/40 bg-graphite-panel/60 px-1 py-0.5"
                />
              </label>
            </div>
            <!--
              J-FAULT.5.WIDER-SWEEP (2026-06-08) — lateral CG asymmetry
              sub-toggle. Defaults to off (mass-only suppression). When
              armed, the operator authors the (Y, Z) body-frame offset
              the failed-release tank introduces; the C++ injector
              applies a ONE-SHOT MassPropertiesModel::shift_cg on the
              first suppression event. Rule #34 advisory_only — the
              canonical catalog source is
              `stages[i].propulsion.drop_tank_geometry` (wider sweep).
            -->
            <div
              v-if="dropTankFailureEnabled && separationFault?.dropTankFailure"
              class="mt-2 rounded border border-line/20 bg-graphite-panel/30 px-2 py-1.5"
            >
              <label class="flex items-center gap-2 text-2xs text-text-secondary">
                <input
                  type="checkbox"
                  :checked="dropTankLateralCgEnabled"
                  @change="toggleDropTankLateralCg"
                  data-action="toggle-drop-tank-lateral-cg"
                  class="h-3 w-3"
                />
                <span class="font-medium">Lateral CG asymmetry</span>
                <span class="text-3xs text-text-muted">
                  (failed-release tank shifts CG off-axis ⇒ constant rolling moment)
                </span>
              </label>
              <div
                v-if="dropTankLateralCgEnabled && separationFault.dropTankFailure.geometryOverride"
                class="mt-1 grid grid-cols-4 gap-2 pl-5 text-3xs"
              >
                <label class="flex flex-col">
                  <span class="text-text-muted">CG offset Y (m)</span>
                  <input
                    type="number"
                    step="0.05"
                    min="-2"
                    max="2"
                    :value="separationFault.dropTankFailure.geometryOverride.cgOffsetYM"
                    @input="setDropTankCgOffsetYM(Number(($event.target as HTMLInputElement).value))"
                    data-field="drop-tank-cg-y"
                    class="rounded border border-line/40 bg-graphite-panel/60 px-1 py-0.5"
                  />
                  <span class="text-3xs text-text-muted">+Y = right side</span>
                </label>
                <label class="flex flex-col">
                  <span class="text-text-muted">CG offset Z (m)</span>
                  <input
                    type="number"
                    step="0.05"
                    min="-2"
                    max="2"
                    :value="separationFault.dropTankFailure.geometryOverride.cgOffsetZM"
                    @input="setDropTankCgOffsetZM(Number(($event.target as HTMLInputElement).value))"
                    data-field="drop-tank-cg-z"
                    class="rounded border border-line/40 bg-graphite-panel/60 px-1 py-0.5"
                  />
                  <span class="text-3xs text-text-muted">+Z = down</span>
                </label>
                <div class="col-span-2 text-3xs text-text-muted/80">
                  Envelope ±2 m. Tactical: 0.1-0.5 m · Cruise pods: 0.5-1.0 m ·
                  Strategic outboard: up to 1.5 m. One-shot — first suppression
                  event mutates <code class="text-text-secondary">MassPropertiesModel::shift_cg</code>;
                  the FCS sees a constant rolling moment until end-of-flight.
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- ── J-FAULT.9 — Phase 9 FCS computer faults (H.1-H.4) ────
             Memory ECC error was removed permanently 2026-06-19 (host
             simulator cannot meaningfully simulate a hardware STM32H7
             ECC fault); it is no longer a planned fault. ────────── -->
        <div
          class="space-y-2 rounded-md border border-dashed border-cyan-500/40 bg-cyan-500/10 px-3 py-2"
          data-fault-group="fcs"
        >
          <h5 class="flex items-center gap-2 text-3xs font-semibold uppercase tracking-wide text-cyan-600">
            {{ t('gncFault.fcsGroup') }}
          </h5>
          <p class="text-3xs leading-relaxed text-text-tertiary">
            {{ t('gncFault.fcsBanner') }}
          </p>

          <!-- H.1 watchdog_timeout — forced FCS reset + recovery window -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="watchdog-timeout"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="watchdogTimeoutEnabled"
                @change="toggleWatchdogTimeout"
                data-field="watchdog-timeout-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.watchdogTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.watchdogHint') }}</span>
            </label>
            <div
              v-if="watchdogTimeoutEnabled && fcsFault.watchdogTimeout"
              class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="watchdog-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="fcsFault.watchdogTimeout.tStartS"
                  @input="setWatchdogTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="watchdog-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.watchdogRecovery') }}</span>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  max="5.0"
                  :value="fcsFault.watchdogTimeout.recoveryDelayS"
                  @input="setWatchdogRecoveryDelayS(Number(($event.target as HTMLInputElement).value))"
                  data-field="watchdog-recovery-delay-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>

          <!-- H.2 math_nan — NaN poisoning of a SimSnapshot field -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="math-nan"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="mathNanEnabled"
                @change="toggleMathNan"
                data-field="math-nan-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.mathNanTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.mathNanHint') }}</span>
            </label>
            <div
              v-if="mathNanEnabled && fcsFault.mathNan"
              class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="math-nan-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="fcsFault.mathNan.tStartS"
                  @input="setMathNanTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="math-nan-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.target') }}</span>
                <select
                  :value="fcsFault.mathNan.target"
                  @change="setMathNanTarget(($event.target as HTMLSelectElement).value as 'position' | 'velocity' | 'attitude' | 'angularRate')"
                  data-field="math-nan-target"
                  class="rounded border border-line bg-graphite-panel px-1.5 py-0.5 font-mono text-text-primary"
                >
                  <option value="position">{{ t('gncFault.targetPosition') }}</option>
                  <option value="velocity">{{ t('gncFault.targetVelocity') }}</option>
                  <option value="attitude">{{ t('gncFault.targetAttitude') }}</option>
                  <option value="angularRate">{{ t('gncFault.targetAngularRate') }}</option>
                </select>
              </label>
            </div>
          </div>

          <!-- H.3 stack_overflow — RTOS task kill + freeze window -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="stack-overflow"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="stackOverflowEnabled"
                @change="toggleStackOverflow"
                data-field="stack-overflow-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.stackTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.stackHint') }}</span>
            </label>
            <div
              v-if="stackOverflowEnabled && fcsFault.stackOverflow"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="stack-overflow-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="fcsFault.stackOverflow.tStartS"
                  @input="setStackOverflowTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="stack-overflow-t-start-s"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.target') }}</span>
                <select
                  :value="fcsFault.stackOverflow.target"
                  @change="setStackOverflowTarget(($event.target as HTMLSelectElement).value as 'navigation' | 'guidance' | 'control' | 'allocator')"
                  data-field="stack-overflow-target"
                  class="rounded border border-line bg-graphite-panel px-1.5 py-0.5 font-mono text-text-primary"
                >
                  <option value="navigation">{{ t('gncFault.targetNav') }}</option>
                  <option value="guidance">{{ t('gncFault.targetGuidance') }}</option>
                  <option value="control">{{ t('gncFault.targetControl') }}</option>
                  <option value="allocator">{{ t('gncFault.targetAllocator') }}</option>
                </select>
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.stackRecoveryTicks') }}</span>
                <input
                  type="number"
                  step="1"
                  min="1"
                  max="1000"
                  :value="fcsFault.stackOverflow.recoveryTicks"
                  @input="setStackRecoveryTicks(Number(($event.target as HTMLInputElement).value))"
                  data-field="stack-recovery-ticks"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>

          <!-- H.4 wcet_violation — tick exceeds budget -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="wcet-violation"
          >
            <label class="flex items-center gap-2 text-3xs">
              <input
                type="checkbox"
                :checked="wcetViolationEnabled"
                @change="toggleWcetViolation"
                data-field="wcet-violation-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.wcetTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.wcetHint') }}</span>
            </label>
            <div
              v-if="wcetViolationEnabled && fcsFault.wcetViolation"
              class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="wcet-violation-fields"
            >
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  :value="fcsFault.wcetViolation.tStartS"
                  @input="setWcetTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="wcet-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.wcetDelayFactor') }}</span>
                <input
                  type="number"
                  step="0.1"
                  min="1.1"
                  max="10.0"
                  :value="fcsFault.wcetViolation.delayFactor"
                  @input="setWcetDelayFactor(Number(($event.target as HTMLInputElement).value))"
                  data-field="wcet-delay-factor"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.wcetAffectedTicks') }}</span>
                <input
                  type="number"
                  step="1"
                  min="1"
                  max="100"
                  :value="fcsFault.wcetViolation.affectedTicks"
                  @input="setWcetAffectedTicks(Number(($event.target as HTMLInputElement).value))"
                  data-field="wcet-affected-ticks"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5">
                <span class="text-text-muted">{{ t('gncFault.wcetMode') }}</span>
                <select
                  :value="fcsFault.wcetViolation.mode"
                  @change="setWcetMode(($event.target as HTMLSelectElement).value as 'stretch' | 'skip')"
                  data-field="wcet-mode"
                  class="rounded border border-line bg-graphite-panel px-1.5 py-0.5 font-mono text-text-primary"
                >
                  <option value="stretch">{{ t('gncFault.wcetModeStretch') }}</option>
                  <option value="skip">{{ t('gncFault.wcetModeSkip') }}</option>
                </select>
              </label>
            </div>
          </div>
        </div>

        <!-- ── J-FAULT.7 — Phase 7 Communications faults (F.1-F.5) ──
             HONEST SCOPE (Rule #36): callsite wiring is wider sweep
             (MOCK_DEBT::comms-* entries). Today the manager exposes
             flags + counters only. ──────────────────────────────── -->
        <div
          class="space-y-2 rounded-md border border-dashed border-pink-500/40 bg-pink-500/10 px-3 py-2"
          data-fault-group="comms"
        >
          <h5
            :id="'gnc-fault-comms-heading'"
            class="flex items-center gap-2 text-3xs font-semibold uppercase tracking-wide text-pink-600"
          >
            {{ t('gncFault.commsGroup') }}
          </h5>
          <p class="text-3xs leading-relaxed text-text-tertiary">
            {{ t('gncFault.commsBanner') }}
          </p>
          <!-- F.1 can_bus_drop — packet loss on a chosen FDCAN peripheral -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="can-bus-drop"
          >
            <label class="flex items-center gap-2 text-3xs" for="can-bus-drop-enable">
              <input
                id="can-bus-drop-enable"
                type="checkbox"
                :checked="canBusDropEnabled"
                @change="toggleCanBusDrop"
                data-field="can-bus-drop-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.canBusDropTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.canBusDropHint') }}</span>
            </label>
            <div
              v-if="canBusDropEnabled && commsFault.canBusDrop"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="can-bus-drop-fields"
            >
              <label class="flex items-center justify-between gap-1.5" for="can-bus-drop-t-start-s">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  id="can-bus-drop-t-start-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="commsFault.canBusDrop.tStartS"
                  @input="setCanBusDropTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="can-bus-drop-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="can-bus-drop-t-end-s">
                <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
                <input
                  id="can-bus-drop-t-end-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="commsFault.canBusDrop.tEndS"
                  @input="setCanBusDropTEndS(Number(($event.target as HTMLInputElement).value))"
                  data-field="can-bus-drop-t-end-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="can-bus-drop-bus-id">
                <span class="text-text-muted">{{ t('gncFault.busId') }}</span>
                <input
                  id="can-bus-drop-bus-id"
                  type="number"
                  step="1"
                  min="0"
                  max="4"
                  :value="commsFault.canBusDrop.busId"
                  @input="setCanBusDropBusId(Number(($event.target as HTMLInputElement).value))"
                  data-field="can-bus-drop-bus-id"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>

          <!-- F.2 uart_corruption — probabilistic UART bit-flips -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="uart-corruption"
          >
            <label class="flex items-center gap-2 text-3xs" for="uart-corruption-enable">
              <input
                id="uart-corruption-enable"
                type="checkbox"
                :checked="uartCorruptionEnabled"
                :disabled="!uartCorruptionAvailable && !uartCorruptionEnabled"
                @change="toggleUartCorruption"
                data-field="uart-corruption-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.uartCorruptionTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.uartCorruptionHint') }}</span>
              <span class="rounded bg-warning/15 px-1 text-warning">{{ t('gncFault.unavailableNoRuntimeConsumer') }}</span>
            </label>
            <div
              v-if="uartCorruptionEnabled && commsFault.uartCorruption"
              class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="uart-corruption-fields"
            >
              <label class="flex items-center justify-between gap-1.5" for="uart-corruption-t-start-s">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  id="uart-corruption-t-start-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="commsFault.uartCorruption.tStartS"
                  @input="setUartCorruptionTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="uart-corruption-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="uart-corruption-t-end-s">
                <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
                <input
                  id="uart-corruption-t-end-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="commsFault.uartCorruption.tEndS"
                  @input="setUartCorruptionTEndS(Number(($event.target as HTMLInputElement).value))"
                  data-field="uart-corruption-t-end-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="uart-corruption-uart-id">
                <span class="text-text-muted">{{ t('gncFault.uartId') }}</span>
                <input
                  id="uart-corruption-uart-id"
                  type="number"
                  step="1"
                  min="0"
                  max="8"
                  :value="commsFault.uartCorruption.uartId"
                  @input="setUartCorruptionUartId(Number(($event.target as HTMLInputElement).value))"
                  data-field="uart-corruption-uart-id"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="uart-corruption-prob">
                <span class="text-text-muted">{{ t('gncFault.corruptionProb') }}</span>
                <input
                  id="uart-corruption-prob"
                  type="number"
                  step="0.001"
                  min="0"
                  max="1"
                  :value="commsFault.uartCorruption.corruptionProb"
                  @input="setUartCorruptionProb(Number(($event.target as HTMLInputElement).value))"
                  data-field="uart-corruption-prob"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>

          <!-- F.3 telemetry_loss — downlink packet loss on a channel -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="telemetry-loss"
          >
            <label class="flex items-center gap-2 text-3xs" for="telemetry-loss-enable">
              <input
                id="telemetry-loss-enable"
                type="checkbox"
                :checked="telemetryLossEnabled"
                @change="toggleTelemetryLoss"
                data-field="telemetry-loss-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.telemetryLossTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.telemetryLossHint') }}</span>
            </label>
            <div
              v-if="telemetryLossEnabled && commsFault.telemetryLoss"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="telemetry-loss-fields"
            >
              <label class="flex items-center justify-between gap-1.5" for="telemetry-loss-t-start-s">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  id="telemetry-loss-t-start-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="commsFault.telemetryLoss.tStartS"
                  @input="setTelemetryLossTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="telemetry-loss-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="telemetry-loss-t-end-s">
                <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
                <input
                  id="telemetry-loss-t-end-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="commsFault.telemetryLoss.tEndS"
                  @input="setTelemetryLossTEndS(Number(($event.target as HTMLInputElement).value))"
                  data-field="telemetry-loss-t-end-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="telemetry-loss-channel">
                <span class="text-text-muted">{{ t('gncFault.channel') }}</span>
                <select
                  id="telemetry-loss-channel"
                  :value="commsFault.telemetryLoss.channel"
                  @change="setTelemetryLossChannel(($event.target as HTMLSelectElement).value as 'rest' | 'ws' | 'both')"
                  data-field="telemetry-loss-channel"
                  class="rounded border border-line bg-graphite-panel px-1.5 py-0.5 font-mono text-text-primary"
                >
                  <option value="rest">{{ t('gncFault.channelRest') }}</option>
                  <option value="ws">{{ t('gncFault.channelWs') }}</option>
                  <option value="both">{{ t('gncFault.channelBoth') }}</option>
                </select>
              </label>
            </div>
          </div>

          <!-- F.4 gps_spoofing — perturb GPS by lat/lon/alt deltas -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="gps-spoofing"
          >
            <label class="flex items-center gap-2 text-3xs" for="gps-spoofing-enable">
              <input
                id="gps-spoofing-enable"
                type="checkbox"
                :checked="gpsSpoofingEnabled"
                :disabled="!gpsSpoofingAvailable && !gpsSpoofingEnabled"
                @change="toggleGpsSpoofing"
                data-field="gps-spoofing-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.gpsSpoofingTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.gpsSpoofingHint') }}</span>
              <span v-if="!gpsSpoofingAvailable" class="rounded bg-warning/15 px-1 text-warning">{{ t('gncFault.unavailableNoRuntimeConsumer') }}</span>
            </label>
            <div
              v-if="gpsSpoofingEnabled && commsFault.gpsSpoofing"
              class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="gps-spoofing-fields"
            >
              <label class="flex items-center justify-between gap-1.5" for="gps-spoofing-t-start-s">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  id="gps-spoofing-t-start-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="commsFault.gpsSpoofing.tStartS"
                  @input="setGpsSpoofingTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="gps-spoofing-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="gps-spoofing-t-end-s">
                <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
                <input
                  id="gps-spoofing-t-end-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="commsFault.gpsSpoofing.tEndS"
                  @input="setGpsSpoofingTEndS(Number(($event.target as HTMLInputElement).value))"
                  data-field="gps-spoofing-t-end-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="gps-spoofing-delta-lat-deg">
                <span class="text-text-muted">{{ t('gncFault.deltaLatDeg') }}</span>
                <input
                  id="gps-spoofing-delta-lat-deg"
                  type="number"
                  step="0.001"
                  min="-5"
                  max="5"
                  :value="commsFault.gpsSpoofing.deltaLatDeg"
                  @input="setGpsSpoofingDeltaLatDeg(Number(($event.target as HTMLInputElement).value))"
                  data-field="gps-spoofing-delta-lat-deg"
                  class="w-24 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="gps-spoofing-delta-lon-deg">
                <span class="text-text-muted">{{ t('gncFault.deltaLonDeg') }}</span>
                <input
                  id="gps-spoofing-delta-lon-deg"
                  type="number"
                  step="0.001"
                  min="-5"
                  max="5"
                  :value="commsFault.gpsSpoofing.deltaLonDeg"
                  @input="setGpsSpoofingDeltaLonDeg(Number(($event.target as HTMLInputElement).value))"
                  data-field="gps-spoofing-delta-lon-deg"
                  class="w-24 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5 col-span-2" for="gps-spoofing-delta-alt-m">
                <span class="text-text-muted">{{ t('gncFault.deltaAltM') }}</span>
                <input
                  id="gps-spoofing-delta-alt-m"
                  type="number"
                  step="1"
                  min="-5000"
                  max="5000"
                  :value="commsFault.gpsSpoofing.deltaAltM"
                  @input="setGpsSpoofingDeltaAltM(Number(($event.target as HTMLInputElement).value))"
                  data-field="gps-spoofing-delta-alt-m"
                  class="w-24 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>

          <!-- F.5 gps_jamming — binary GPS signal blocking -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="gps-jamming"
          >
            <label class="flex items-center gap-2 text-3xs" for="gps-jamming-enable">
              <input
                id="gps-jamming-enable"
                type="checkbox"
                :checked="gpsJammingEnabled"
                :disabled="!gpsJammingAvailable && !gpsJammingEnabled"
                @change="toggleGpsJamming"
                data-field="gps-jamming-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.gpsJammingTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.gpsJammingHint') }}</span>
              <span v-if="!gpsJammingAvailable" class="rounded bg-warning/15 px-1 text-warning">{{ t('gncFault.unavailableNoRuntimeConsumer') }}</span>
            </label>
            <div
              v-if="gpsJammingEnabled && commsFault.gpsJamming"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="gps-jamming-fields"
            >
              <label class="flex items-center justify-between gap-1.5" for="gps-jamming-t-start-s">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  id="gps-jamming-t-start-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="commsFault.gpsJamming.tStartS"
                  @input="setGpsJammingTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="gps-jamming-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="gps-jamming-t-end-s">
                <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
                <input
                  id="gps-jamming-t-end-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="commsFault.gpsJamming.tEndS"
                  @input="setGpsJammingTEndS(Number(($event.target as HTMLInputElement).value))"
                  data-field="gps-jamming-t-end-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="gps-jamming-strength">
                <span class="text-text-muted">{{ t('gncFault.jammingStrength') }}</span>
                <input
                  id="gps-jamming-strength"
                  type="number"
                  step="0.01"
                  min="0"
                  max="1"
                  :value="commsFault.gpsJamming.jammingStrength"
                  @input="setGpsJammingStrength(Number(($event.target as HTMLInputElement).value))"
                  data-field="gps-jamming-strength"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>
        </div>

        <!-- ── J-FAULT.8 — Phase 8 Power faults (G.1-G.3) ───────────
             HONEST SCOPE (Rule #36): the SimInaSource HAL hook that
             feeds the FCS brownout monitor is deferred (MOCK_DEBT::
             power-fault-fcs-brownout-wire-pending). Today the
             perturbed voltage is observable via the manager's
             `bus_voltage_V()` + `is_brownout()` accessors only.
             Zero RNG by design. ────────────────────────────────── -->
        <div
          class="space-y-2 rounded-md border border-dashed border-yellow-500/40 bg-yellow-500/10 px-3 py-2"
          data-fault-group="power"
        >
          <h5
            :id="'gnc-fault-power-heading'"
            class="flex items-center gap-2 text-3xs font-semibold uppercase tracking-wide text-yellow-600"
          >
            {{ t('gncFault.powerGroup') }}
          </h5>
          <p class="text-3xs leading-relaxed text-text-tertiary">
            {{ t('gncFault.powerBanner') }}
          </p>
          <!-- G.1 battery_sag — linear LiPo discharge -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="battery-sag"
          >
            <label class="flex items-center gap-2 text-3xs" for="battery-sag-enable">
              <input
                id="battery-sag-enable"
                type="checkbox"
                :checked="batterySagEnabled"
                @change="toggleBatterySag"
                data-field="battery-sag-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.batterySagTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.batterySagHint') }}</span>
            </label>
            <div
              v-if="batterySagEnabled && powerFault.batterySag"
              class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="battery-sag-fields"
            >
              <label class="flex items-center justify-between gap-1.5" for="battery-sag-t-start-s">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  id="battery-sag-t-start-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="powerFault.batterySag.tStartS"
                  @input="setBatterySagTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="battery-sag-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="battery-sag-t-end-s">
                <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
                <input
                  id="battery-sag-t-end-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="powerFault.batterySag.tEndS"
                  @input="setBatterySagTEndS(Number(($event.target as HTMLInputElement).value))"
                  data-field="battery-sag-t-end-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="battery-sag-v-start-v">
                <span class="text-text-muted">{{ t('gncFault.vStartV') }}</span>
                <input
                  id="battery-sag-v-start-v"
                  type="number"
                  step="0.1"
                  min="6"
                  max="28"
                  :value="powerFault.batterySag.vStartV"
                  @input="setBatterySagVStartV(Number(($event.target as HTMLInputElement).value))"
                  data-field="battery-sag-v-start-v"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="battery-sag-v-end-v">
                <span class="text-text-muted">{{ t('gncFault.vEndV') }}</span>
                <input
                  id="battery-sag-v-end-v"
                  type="number"
                  step="0.1"
                  min="4"
                  max="28"
                  :value="powerFault.batterySag.vEndV"
                  @input="setBatterySagVEndV(Number(($event.target as HTMLInputElement).value))"
                  data-field="battery-sag-v-end-v"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5 col-span-2" for="battery-sag-cells-failed">
                <span class="text-text-muted">{{ t('gncFault.cellsFailed') }}</span>
                <input
                  id="battery-sag-cells-failed"
                  type="number"
                  step="1"
                  min="0"
                  max="4"
                  :value="powerFault.batterySag.cellsFailed"
                  @input="setBatterySagCellsFailed(Number(($event.target as HTMLInputElement).value))"
                  data-field="battery-sag-cells-failed"
                  class="w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>

          <!-- G.2 bus_undervoltage — bus forced to vBrownoutV -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="bus-undervoltage"
          >
            <label class="flex items-center gap-2 text-3xs" for="bus-undervoltage-enable">
              <input
                id="bus-undervoltage-enable"
                type="checkbox"
                :checked="busUndervoltageEnabled"
                @change="toggleBusUndervoltage"
                data-field="bus-undervoltage-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.busUndervoltageTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.busUndervoltageHint') }}</span>
            </label>
            <div
              v-if="busUndervoltageEnabled && powerFault.busUndervoltage"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="bus-undervoltage-fields"
            >
              <label class="flex items-center justify-between gap-1.5" for="bus-undervoltage-t-start-s">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  id="bus-undervoltage-t-start-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="powerFault.busUndervoltage.tStartS"
                  @input="setBusUndervoltageTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="bus-undervoltage-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="bus-undervoltage-t-end-s">
                <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
                <input
                  id="bus-undervoltage-t-end-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="powerFault.busUndervoltage.tEndS"
                  @input="setBusUndervoltageTEndS(Number(($event.target as HTMLInputElement).value))"
                  data-field="bus-undervoltage-t-end-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="bus-undervoltage-v-brownout-v">
                <span class="text-text-muted">{{ t('gncFault.vBrownoutV') }}</span>
                <input
                  id="bus-undervoltage-v-brownout-v"
                  type="number"
                  step="0.1"
                  min="0"
                  max="12"
                  :value="powerFault.busUndervoltage.vBrownoutV"
                  @input="setBusUndervoltageVBrownoutV(Number(($event.target as HTMLInputElement).value))"
                  data-field="bus-undervoltage-v-brownout-v"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>

          <!-- G.3 power_surge — transient over-voltage spike -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="power-surge"
          >
            <label class="flex items-center gap-2 text-3xs" for="power-surge-enable">
              <input
                id="power-surge-enable"
                type="checkbox"
                :checked="powerSurgeEnabled"
                @change="togglePowerSurge"
                data-field="power-surge-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.powerSurgeTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.powerSurgeHint') }}</span>
            </label>
            <div
              v-if="powerSurgeEnabled && powerFault.powerSurge"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="power-surge-fields"
            >
              <label class="flex items-center justify-between gap-1.5" for="power-surge-t-start-s">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  id="power-surge-t-start-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="powerFault.powerSurge.tStartS"
                  @input="setPowerSurgeTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="power-surge-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="power-surge-duration-s">
                <span class="text-text-muted">{{ t('gncFault.durationS') }}</span>
                <input
                  id="power-surge-duration-s"
                  type="number"
                  step="0.001"
                  min="0.001"
                  max="1"
                  :value="powerFault.powerSurge.durationS"
                  @input="setPowerSurgeDurationS(Number(($event.target as HTMLInputElement).value))"
                  data-field="power-surge-duration-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="power-surge-magnitude-v">
                <span class="text-text-muted">{{ t('gncFault.surgeMagnitudeV') }}</span>
                <input
                  id="power-surge-magnitude-v"
                  type="number"
                  step="0.1"
                  min="0"
                  max="20"
                  :value="powerFault.powerSurge.surgeMagnitudeV"
                  @input="setPowerSurgeMagnitudeV(Number(($event.target as HTMLInputElement).value))"
                  data-field="power-surge-magnitude-v"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>
        </div>

        <!-- ── J-FAULT.10 — Phase 10 Environment faults (I.1-I.4) ───
             HONEST SCOPE (Rule #36): aero + atmo + sensor noise wire
             deferred (MOCK_DEBT::env-fault-* — 6 entries). Manager
             accessors `wind_perturbation_ned()` + `density_multiplier()`
             + `is_sensor_jammed()` + `solar_severity()` only today.
             Zero RNG by design. ────────────────────────────────── -->
        <div
          class="space-y-2 rounded-md border border-dashed border-green-500/40 bg-green-500/10 px-3 py-2"
          data-fault-group="environment"
        >
          <h5
            :id="'gnc-fault-environment-heading'"
            class="flex items-center gap-2 text-3xs font-semibold uppercase tracking-wide text-green-600"
          >
            {{ t('gncFault.environmentGroup') }}
          </h5>
          <p class="text-3xs leading-relaxed text-text-tertiary">
            {{ t('gncFault.environmentBanner') }}
          </p>
          <!-- I.1 wind_gust — additive NED-frame wind step at max-Q -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="wind-gust"
          >
            <label class="flex items-center gap-2 text-3xs" for="wind-gust-enable">
              <input
                id="wind-gust-enable"
                type="checkbox"
                :checked="windGustEnabled"
                @change="toggleWindGust"
                data-field="wind-gust-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.windGustTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.windGustHint') }}</span>
            </label>
            <div
              v-if="windGustEnabled && environmentFault.windGust"
              class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="wind-gust-fields"
            >
              <label class="flex items-center justify-between gap-1.5" for="wind-gust-t-start-s">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  id="wind-gust-t-start-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="environmentFault.windGust.tStartS"
                  @input="setWindGustTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="wind-gust-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="wind-gust-duration-s">
                <span class="text-text-muted">{{ t('gncFault.durationS') }}</span>
                <input
                  id="wind-gust-duration-s"
                  type="number"
                  step="0.1"
                  min="0.1"
                  max="60"
                  :value="environmentFault.windGust.durationS"
                  @input="setWindGustDurationS(Number(($event.target as HTMLInputElement).value))"
                  data-field="wind-gust-duration-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="wind-gust-gust-north-mps">
                <span class="text-text-muted">{{ t('gncFault.gustNorthMps') }}</span>
                <input
                  id="wind-gust-gust-north-mps"
                  type="number"
                  step="0.5"
                  min="-100"
                  max="100"
                  :value="environmentFault.windGust.gustNorthMps"
                  @input="setWindGustGustNorthMps(Number(($event.target as HTMLInputElement).value))"
                  data-field="wind-gust-gust-north-mps"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="wind-gust-gust-east-mps">
                <span class="text-text-muted">{{ t('gncFault.gustEastMps') }}</span>
                <input
                  id="wind-gust-gust-east-mps"
                  type="number"
                  step="0.5"
                  min="-100"
                  max="100"
                  :value="environmentFault.windGust.gustEastMps"
                  @input="setWindGustGustEastMps(Number(($event.target as HTMLInputElement).value))"
                  data-field="wind-gust-gust-east-mps"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5 col-span-2" for="wind-gust-gust-down-mps">
                <span class="text-text-muted">{{ t('gncFault.gustDownMps') }}</span>
                <input
                  id="wind-gust-gust-down-mps"
                  type="number"
                  step="0.5"
                  min="-100"
                  max="100"
                  :value="environmentFault.windGust.gustDownMps"
                  @input="setWindGustGustDownMps(Number(($event.target as HTMLInputElement).value))"
                  data-field="wind-gust-gust-down-mps"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>

          <!-- I.2 thermal_layer — density step above transitionAltitudeM -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="thermal-layer"
          >
            <label class="flex items-center gap-2 text-3xs" for="thermal-layer-enable">
              <input
                id="thermal-layer-enable"
                type="checkbox"
                :checked="thermalLayerEnabled"
                @change="toggleThermalLayer"
                data-field="thermal-layer-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.thermalLayerTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.thermalLayerHint') }}</span>
            </label>
            <div
              v-if="thermalLayerEnabled && environmentFault.thermalLayer"
              class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="thermal-layer-fields"
            >
              <label class="flex items-center justify-between gap-1.5" for="thermal-layer-t-start-s">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  id="thermal-layer-t-start-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="environmentFault.thermalLayer.tStartS"
                  @input="setThermalLayerTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="thermal-layer-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="thermal-layer-duration-s">
                <span class="text-text-muted">{{ t('gncFault.durationS') }}</span>
                <input
                  id="thermal-layer-duration-s"
                  type="number"
                  step="0.5"
                  min="0.1"
                  max="600"
                  :value="environmentFault.thermalLayer.durationS"
                  @input="setThermalLayerDurationS(Number(($event.target as HTMLInputElement).value))"
                  data-field="thermal-layer-duration-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="thermal-layer-transition-altitude-m">
                <span class="text-text-muted">{{ t('gncFault.transitionAltitudeM') }}</span>
                <input
                  id="thermal-layer-transition-altitude-m"
                  type="number"
                  step="500"
                  min="0"
                  max="100000"
                  :value="environmentFault.thermalLayer.transitionAltitudeM"
                  @input="setThermalLayerTransitionAltitudeM(Number(($event.target as HTMLInputElement).value))"
                  data-field="thermal-layer-transition-altitude-m"
                  class="w-24 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="thermal-layer-density-multiplier">
                <span class="text-text-muted">{{ t('gncFault.densityMultiplier') }}</span>
                <input
                  id="thermal-layer-density-multiplier"
                  type="number"
                  step="0.01"
                  min="0.5"
                  max="2"
                  :value="environmentFault.thermalLayer.densityMultiplier"
                  @input="setThermalLayerDensityMultiplier(Number(($event.target as HTMLInputElement).value))"
                  data-field="thermal-layer-density-multiplier"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>

          <!-- I.3 emi_interference — broadband noise floor on a sensor channel -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="emi-interference"
          >
            <label class="flex items-center gap-2 text-3xs" for="emi-interference-enable">
              <input
                id="emi-interference-enable"
                type="checkbox"
                :checked="emiInterferenceEnabled"
                @change="toggleEmiInterference"
                data-field="emi-interference-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.emiInterferenceTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.emiInterferenceHint') }}</span>
            </label>
            <div
              v-if="emiInterferenceEnabled && environmentFault.emiInterference"
              class="grid grid-cols-2 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="emi-interference-fields"
            >
              <label class="flex items-center justify-between gap-1.5" for="emi-interference-t-start-s">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  id="emi-interference-t-start-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="environmentFault.emiInterference.tStartS"
                  @input="setEmiInterferenceTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="emi-interference-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="emi-interference-t-end-s">
                <span class="text-text-muted">{{ t('gncFault.tEndS') }}</span>
                <input
                  id="emi-interference-t-end-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="environmentFault.emiInterference.tEndS"
                  @input="setEmiInterferenceTEndS(Number(($event.target as HTMLInputElement).value))"
                  data-field="emi-interference-t-end-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="emi-interference-channel">
                <span class="text-text-muted">{{ t('gncFault.emiChannel') }}</span>
                <select
                  id="emi-interference-channel"
                  :value="environmentFault.emiInterference.channel"
                  @change="setEmiInterferenceChannel((($event.target as HTMLSelectElement).value) as 'imu' | 'gps' | 'mag' | 'baro' | 'pitot' | 'all')"
                  data-field="emi-interference-channel"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                >
                  <option value="imu">imu</option>
                  <option value="gps">gps</option>
                  <option value="mag">mag</option>
                  <option value="baro">baro</option>
                  <option value="pitot">pitot</option>
                  <option value="all">all</option>
                </select>
              </label>
              <label class="flex items-center justify-between gap-1.5" for="emi-interference-noise-floor-db">
                <span class="text-text-muted">{{ t('gncFault.noiseFloorDB') }}</span>
                <input
                  id="emi-interference-noise-floor-db"
                  type="number"
                  step="1"
                  min="0"
                  max="120"
                  :value="environmentFault.emiInterference.noiseFloorDB"
                  @input="setEmiInterferenceNoiseFloorDB(Number(($event.target as HTMLInputElement).value))"
                  data-field="emi-interference-noise-floor-db"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>

          <!-- I.4 solar_flare — sustained X-class storm event -->
          <div
            class="space-y-2 rounded border border-line/40 bg-graphite-panel/40 px-3 py-2"
            data-fault="solar-flare"
          >
            <label class="flex items-center gap-2 text-3xs" for="solar-flare-enable">
              <input
                id="solar-flare-enable"
                type="checkbox"
                :checked="solarFlareEnabled"
                @change="toggleSolarFlare"
                data-field="solar-flare-enable"
                class="h-3 w-3 rounded border border-line"
              />
              <span class="font-medium text-text-secondary">{{ t('gncFault.solarFlareTitle') }}</span>
              <span class="text-text-muted">{{ t('gncFault.solarFlareHint') }}</span>
            </label>
            <div
              v-if="solarFlareEnabled && environmentFault.solarFlare"
              class="grid grid-cols-3 gap-x-3 gap-y-1.5 pl-5 text-3xs"
              data-state="solar-flare-fields"
            >
              <label class="flex items-center justify-between gap-1.5" for="solar-flare-t-start-s">
                <span class="text-text-muted">{{ t('gncFault.tStartS') }}</span>
                <input
                  id="solar-flare-t-start-s"
                  type="number"
                  step="0.1"
                  min="0"
                  :value="environmentFault.solarFlare.tStartS"
                  @input="setSolarFlareTStartS(Number(($event.target as HTMLInputElement).value))"
                  data-field="solar-flare-t-start-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="solar-flare-duration-s">
                <span class="text-text-muted">{{ t('gncFault.durationS') }}</span>
                <input
                  id="solar-flare-duration-s"
                  type="number"
                  step="1"
                  min="1"
                  max="7200"
                  :value="environmentFault.solarFlare.durationS"
                  @input="setSolarFlareDurationS(Number(($event.target as HTMLInputElement).value))"
                  data-field="solar-flare-duration-s"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
              <label class="flex items-center justify-between gap-1.5" for="solar-flare-severity">
                <span class="text-text-muted">{{ t('gncFault.solarSeverity') }}</span>
                <input
                  id="solar-flare-severity"
                  type="number"
                  step="0.05"
                  min="0"
                  max="1"
                  :value="environmentFault.solarFlare.severity"
                  @input="setSolarFlareSeverity(Number(($event.target as HTMLInputElement).value))"
                  data-field="solar-flare-severity"
                  class="w-20 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                />
              </label>
            </div>
          </div>
        </div>

        <!-- ── Footer ──────────────────────────────────────────── -->
        <div class="fault-footer">
          <button
            type="button"
            :disabled="activeCount === 0"
            @click="resetAll"
            data-action="reset-all"
            class="fault-reset-button"
          >
            {{ t('gncFault.resetAll') }}
          </button>
          <span>{{ t('gncFault.liveRerunNote') }}</span>
        </div>
      </div>
    </details>
  </section>
</template>

<style scoped>
.fault-panel {
  container-type: inline-size;
  width: min(100%, 46rem);
  margin-inline: auto;
}

:global([data-section="faults"] [data-testid="gnc-inspector-readonly-notice"]) {
  margin-bottom: 0.72rem !important;
  border-color: rgb(245 199 69 / 0.42) !important;
  border-left: 2px solid rgb(245 199 69) !important;
  border-radius: 0 7px 7px 0 !important;
  background: rgb(245 199 69 / 0.075) !important;
  padding: 0.58rem 0.72rem !important;
  box-shadow: none !important;
}

:global([data-section="faults"] [data-testid="gnc-inspector-readonly-notice"] svg) {
  width: 0.8rem;
  height: 0.8rem;
}

:global([data-section="faults"] [data-testid="gnc-inspector-readonly-notice"] p) {
  margin-top: 0.15rem !important;
  line-height: 1.4 !important;
}

.fault-root {
  display: block;
  overflow: hidden;
  border: 1px solid rgb(245 199 69 / 0.24);
  border-radius: 8px;
  background:
    linear-gradient(180deg, rgb(245 199 69 / 0.035), transparent 7rem),
    rgb(11 12 14 / 0.94);
}

.fault-summary {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto auto;
  align-items: center;
  min-height: 3.75rem;
  gap: 0.68rem;
  padding: 0.75rem 0.9rem;
  cursor: pointer;
  list-style: none;
  border-bottom: 1px solid rgb(255 255 255 / 0.06);
}

.fault-summary::-webkit-details-marker {
  display: none;
}

.fault-summary-icon {
  display: grid;
  width: 1.78rem;
  height: 1.78rem;
  place-items: center;
  border: 1px solid rgb(245 199 69 / 0.34);
  border-radius: 7px;
  color: rgb(249 211 99);
  background: rgb(245 199 69 / 0.09);
}

.fault-summary-copy {
  min-width: 0;
}

.fault-summary-copy h4 {
  margin: 0;
  color: rgb(239 244 248);
  font-size: 0.82rem;
  font-weight: 650;
  line-height: 1.2;
  letter-spacing: 0;
}

.fault-summary-copy span {
  display: block;
  margin-top: 0.15rem;
  overflow: hidden;
  color: rgb(154 164 178);
  font-size: 0.68rem;
  line-height: 1.35;
  letter-spacing: 0;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fault-active-badge {
  display: inline-flex;
  align-items: center;
  min-height: 1.45rem;
  padding: 0 0.48rem;
  border: 1px solid rgb(245 199 69 / 0.42);
  border-radius: 999px;
  color: rgb(251 215 101);
  background: rgb(245 199 69 / 0.1);
  font-size: 0.66rem;
  font-weight: 650;
  letter-spacing: 0;
  white-space: nowrap;
}

.fault-collapse {
  color: rgb(128 139 153);
  font-size: 0.68rem;
  letter-spacing: 0;
  white-space: nowrap;
}

.fault-body {
  display: grid;
  gap: 0.62rem;
  padding: 0.85rem 0.9rem 0.95rem;
}

.fault-intro,
.fault-catalog-note {
  margin: 0;
  font-size: 0.69rem;
  line-height: 1.52;
  letter-spacing: 0;
}

.fault-intro {
  color: rgb(160 171 185);
}

.fault-catalog-note {
  border-left: 2px solid rgb(245 199 69);
  border-radius: 0 7px 7px 0;
  background: rgb(245 199 69 / 0.075);
  color: rgb(239 220 162);
  padding: 0.58rem 0.72rem;
}

.fault-body :is([data-fault], [data-fault-group]) {
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 0.08) !important;
  border-radius: 7px !important;
  background: rgb(255 255 255 / 0.024) !important;
  padding: 0.58rem 0.68rem !important;
}

.fault-body [data-fault] + [data-fault],
.fault-body [data-fault-group] + [data-fault-group],
.fault-body [data-fault] + [data-fault-group],
.fault-body [data-fault-group] + [data-fault] {
  margin-top: 0.16rem;
}

.fault-body [data-fault-group] {
  margin-top: 0.42rem;
}

.fault-body [data-fault-group] > h5,
.fault-body [data-fault-group] > .text-text-secondary,
.fault-body [data-fault-group] > :is(h4, h5, h6) {
  color: rgb(226 233 240) !important;
}

.fault-body [data-fault] label:first-child,
.fault-body [data-fault-group] [data-fault] label:first-child {
  display: grid !important;
  grid-template-columns: auto minmax(8rem, max-content) minmax(0, 1fr);
  align-items: center;
  min-height: 1.5rem;
  gap: 0.5rem;
  font-size: 0.69rem;
  line-height: 1.35;
  letter-spacing: 0;
}

.fault-body [data-fault] label:first-child input[type="checkbox"] {
  width: 0.82rem !important;
  height: 0.82rem !important;
  accent-color: rgb(245 199 69);
}

.fault-body [data-fault] label:first-child span:first-of-type {
  color: rgb(219 228 236) !important;
  font-weight: 650 !important;
  white-space: nowrap;
}

.fault-body [data-fault] label:first-child span:last-of-type {
  min-width: 0;
  overflow: hidden;
  color: rgb(145 157 171) !important;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fault-body :is([data-fault], [data-fault-group]) :is(span, p).text-text-muted {
  display: block;
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  color: rgb(145 157 171) !important;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fault-body :is(input[type="number"], select) {
  min-width: 0;
  height: 1.78rem;
  border: 1px solid rgb(255 255 255 / 0.1) !important;
  border-radius: 6px !important;
  background: rgb(3 5 7 / 0.75) !important;
  color: rgb(242 247 250) !important;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  font-size: 0.72rem;
  letter-spacing: 0;
}

.fault-body :is(input[type="number"], select):focus {
  outline: none;
  border-color: rgb(245 199 69 / 0.72) !important;
  box-shadow: 0 0 0 1px rgb(245 199 69 / 0.16);
}

.fault-body :is([data-state$="-fields"], [class*="grid"]) label {
  min-width: 0;
  font-size: 0.67rem;
  letter-spacing: 0;
}

.fault-body :is([data-state$="-fields"], [class*="grid"]) label > span {
  min-width: 0;
  overflow: hidden;
  color: rgb(148 160 174) !important;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fault-body [role="alert"] {
  margin: 0.28rem 0 0;
  color: rgb(255 138 138) !important;
  font-size: 0.68rem;
  line-height: 1.45;
}

.fault-body :is(.border-t, [class*="border-t"]) {
  border-color: rgb(255 255 255 / 0.07) !important;
}

.fault-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  padding-top: 0.55rem;
  border-top: 1px solid rgb(255 255 255 / 0.07);
}

.fault-reset-button {
  min-height: 1.85rem;
  border: 1px solid rgb(255 255 255 / 0.1);
  border-radius: 7px;
  background: rgb(255 255 255 / 0.025);
  color: rgb(184 196 208);
  padding: 0 0.68rem;
  font-size: 0.7rem;
  letter-spacing: 0;
  transition: border-color 140ms ease, background 140ms ease, color 140ms ease;
}

.fault-reset-button:hover:enabled {
  border-color: rgb(245 199 69 / 0.45);
  color: rgb(248 214 113);
  background: rgb(245 199 69 / 0.08);
}

.fault-reset-button:disabled {
  cursor: not-allowed;
  opacity: 0.42;
}

.fault-footer span {
  color: rgb(137 149 164);
  font-size: 0.68rem;
  letter-spacing: 0;
}

@container (max-width: 38rem) {
  .fault-summary {
    grid-template-columns: auto minmax(0, 1fr) auto;
  }

  .fault-active-badge {
    display: none;
  }

  .fault-body [data-fault] label:first-child,
  .fault-body [data-fault-group] [data-fault] label:first-child {
    grid-template-columns: auto minmax(0, 1fr);
  }

  .fault-body [data-fault] label:first-child span:last-of-type {
    grid-column: 2 / -1;
  }

  .fault-footer {
    align-items: flex-start;
    flex-direction: column;
  }
}

@container (max-width: 28rem) {
  .fault-summary {
    gap: 0.5rem;
    padding-inline: 0.72rem;
  }

  .fault-collapse {
    display: none;
  }

  .fault-body {
    padding-inline: 0.72rem;
  }
}
</style>
