import type { FinSet } from '@/types/rocket'
import type { WingSetSpec } from '@/types/vehicle'

export function wingSetToMidBodyFins(
  wing: WingSetSpec | null | undefined,
  refLengthM: number,
  bodyLengthM: number,
  bodyRadiusM: number,
  config: 'X' | '+',
): FinSet | null {
  if (!wing || wing.count <= 0 || wing.span_m <= 0 || wing.root_chord_m <= 0) {
    return null
  }

  return {
    count: Math.max(1, Math.round(wing.count)),
    root_chord_m: Math.max(0.001, wing.root_chord_m),
    tip_chord_m: Math.max(0, wing.tip_chord_m),
    // WingSet stores the full pair span; FinSet/rendering stores one
    // panel's outward span from the body.
    span_m: Math.max(0.001, wing.span_m / 2),
    sweep_deg: wing.sweep_deg,
    thickness_m: Math.max(0.001, bodyRadiusM * 2 * 0.035),
    position_from_tail_m: Math.max(
      0,
      Math.min(bodyLengthM, refLengthM - wing.position_from_nose_m),
    ),
    roll_phase_rad: config === 'X' && wing.count !== 2 ? Math.PI / 4 : 0,
  }
}
