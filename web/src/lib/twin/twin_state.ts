/**
 * Twin state helpers (J-R5.0.10).
 *
 * Mirror types are exported from `@/api/bench`; this module only adds
 * thin presentation helpers (status → colour mapping, axis sanity).
 */
import type {
  ComponentKind,
  ComponentStatus,
  TwinComponent,
  TwinState,
} from '@/api/bench'

export type { ComponentKind, ComponentStatus, TwinComponent, TwinState }

const PALETTE: Record<ComponentStatus, number> = {
  pending: 0x475569, // slate-600
  running: 0xfbbf24, // amber-400
  pass:    0x10b981, // emerald-500
  fail:    0xef4444, // red-500
  unknown: 0x334155, // slate-700
}

export function statusColor(status: ComponentStatus): number {
  return PALETTE[status] ?? PALETTE.unknown
}

// `fts` label entry REMOVED 2026-05-12 — fire-and-forget tactical scope,
// no RF uplink (HARDWARE_MASTER_PLAN.md v1.15). Mirror of the
// ComponentKind union in `@/api/bench`.
const KIND_LABEL: Record<ComponentKind, string> = {
  fc:       'Flight Computer',
  imu:      'IMU',
  gps:      'GPS',
  baro:     'Baro',
  mag:      'Mag',
  pitot:    'Pitot',
  servo:    'Servo',
  pyro:     'Pyro',
  power:    'Power Monitor',
  battery:  'Battery / BMS',
  storage:  'Storage',
  comms:    'Telemetry',
  bus:      'Bus',
  unknown:  'Component',
}

export function kindLabel(kind: ComponentKind): string {
  return KIND_LABEL[kind] ?? KIND_LABEL.unknown
}

/**
 * Cheap signature used to detect TwinState change between polls so the
 * 3D view can skip a full re-layout when nothing meaningful moved.
 */
export function twinSignature(t: TwinState): string {
  return [
    t.board_id,
    t.active_bench ?? '_',
    t.components.length,
    ...t.components.map((c) => `${c.id}:${c.status}`),
    ...t.buses.map((b) => `${b.id}:${b.active ? 1 : 0}`),
  ].join('|')
}

export function isFinComponent(c: TwinComponent): boolean {
  return c.kind === 'servo' && c.id.startsWith('servo_')
}

/**
 * Map a servo id ("servo_0".."servo_3") to its commanded fin angle in
 * radians. R5.0 returns a deterministic placeholder pattern (slow sine
 * sweep) so the 3D view animates even before /direct exists. R5.1 will
 * replace this with `metrics.json` encoder feedback.
 */
export function placeholderFinAngle(servoId: string, tSeconds: number): number {
  const idx = Number(servoId.split('_')[1] ?? '0')
  const phase = (idx * Math.PI) / 2
  // 0.087 rad ≈ 5° — within the manifest deflection_max_deg.
  return 0.087 * Math.sin((tSeconds * 2 * Math.PI) / 4 + phase)
}
