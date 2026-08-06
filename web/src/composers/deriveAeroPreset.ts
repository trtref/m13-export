import type { CanonicalFamily } from '@/types/vehicle_taxonomy.generated'
import type { AeroPreset, FinLocation } from '@/types/vehicle'

/**
 * Derive the aerodynamic coefficient preset from family + fin location.
 * Eliminates the manual 6-card picker on Page 1.7 (Rule #15 root-cause:
 * the preset name encoded family + finLocation, both already captured).
 */
export function deriveAeroPreset(
  family: CanonicalFamily | null,
  finLocation: FinLocation | null,
): AeroPreset {
  if (family === 'hypersonic_glide_vehicle') return 'glide'

  if (finLocation === 'canard' || finLocation === 'both') return 'tactical-canard'
  return 'tactical-tail'
}
