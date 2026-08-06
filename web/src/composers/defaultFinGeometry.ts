import type { FinSet } from '@/types/rocket'

export interface DefaultCanardFinSetInput {
  diameter_m: number
  body_length_m: number
  position_from_tail_m: number
  count?: number
  config_type?: 'X' | '+'
}

/**
 * Canonical fallback for a canard whose catalog/draft has no authored
 * planform. The dimensions intentionally stay compact: a canard is a control
 * surface, not the much larger tail-fin approximation used by the legacy
 * catalog renderer.
 */
export function defaultCanardFinSet({
  diameter_m,
  body_length_m,
  position_from_tail_m,
  count = 4,
  config_type = 'X',
}: DefaultCanardFinSetInput): FinSet {
  const root_chord_m = Math.min(body_length_m * 0.1, diameter_m * 2)
  return {
    count,
    root_chord_m,
    tip_chord_m: root_chord_m * 0.6,
    span_m: diameter_m * 0.6,
    sweep_deg: 25,
    thickness_m: diameter_m * 0.025,
    position_from_tail_m,
    roll_phase_rad: config_type === 'X' ? Math.PI / 4 : 0,
  }
}
