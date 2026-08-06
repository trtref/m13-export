// =============================================================================
// AUTO-GENERATED FILE — DO NOT EDIT BY HAND
// Source: shared/schemas/enums/hardware.yaml
// Generator: tools/enum_codegen.py
// =============================================================================
// To regenerate: `python3 tools/enum_codegen.py`
// CI enforces: `python3 tools/enum_codegen.py --check` (exits 1 on drift)
// =============================================================================


/** Aggregate health status reported by the hardware twin per component. */
export const COMPONENT_HEALTHS = [
  'online',
  'offline',
  'degraded',
  'unknown',
] as const
export type ComponentHealth = typeof COMPONENT_HEALTHS[number]

export const COMPONENTHEALTH_META: Readonly<Record<ComponentHealth, { id: ComponentHealth; description: string }>> = {
  online: { id: 'online', description: 'Component is responding and within nominal range.' },
  offline: { id: 'offline', description: 'Component is not responding — connection lost.' },
  degraded: { id: 'degraded', description: 'Component responding but with elevated errors / out-of-range readings.' },
  unknown: { id: 'unknown', description: 'Status not yet determined (pre-init / between probes).' },
}

/** Calibration freshness state per sensor. */
export const CALIBRATION_STATUSES = [
  'fresh',
  'stale',
  'missing',
] as const
export type CalibrationStatus = typeof CALIBRATION_STATUSES[number]

export const CALIBRATIONSTATUS_META: Readonly<Record<CalibrationStatus, { id: CalibrationStatus; description: string }>> = {
  fresh: { id: 'fresh', description: 'Calibrated within the validity window.' },
  stale: { id: 'stale', description: 'Calibration is past validity but still usable for warning-level use.' },
  missing: { id: 'missing', description: 'No calibration on file — sensor must not be used.' },
}

/** Wiring bus used to drive an actuator. */
export const ACTUATOR_INTERFACES = [
  'CAN',
  'PWM',
  'UART',
  'RS-485',
] as const
export type ActuatorInterface = typeof ACTUATOR_INTERFACES[number]

export const ACTUATORINTERFACE_META: Readonly<Record<ActuatorInterface, { id: ActuatorInterface; description: string }>> = {
  CAN: { id: 'CAN', description: 'CAN/FDCAN bus — high-bandwidth deterministic.' },
  PWM: { id: 'PWM', description: 'PWM signal — legacy hobby-grade servos.' },
  UART: { id: 'UART', description: 'UART serial command — mid-tier digital servos.' },
  'RS-485': { id: 'RS-485', description: 'RS-485 multi-drop — industrial actuator bus.' },
}
