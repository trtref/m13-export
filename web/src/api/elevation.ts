/**
 * /api/elevation client — offline DEM lookup.
 *
 * Both the map click handler and manual lat/lon inputs call this to resolve a
 * real NASA SRTM sample plus EGM96/WGS84 datum provenance. The server may
 * explicitly cache a missing public tile; it never substitutes synthetic
 * terrain or the browser globe's rendered height.
 */
import { api } from './client'
import type { ElevationProvenance } from '@/types/simulationScenario'

export interface ElevationResponse {
  lat: number
  lon: number
  alt_m: number
  alt_hae_m: number
  datum: 'egm96_msl'
  source: string
  source_tile: string
  source_uri: string
  source_sha256: string
  resolution_arcsec: number
  resolution_m: number
  authoritative: boolean
  geoid_undulation_m: number
  geoid_source: string
  geoid_resolution_arcmin: number
  geoid_source_sha256: string
}

export function elevationProvenance(
  sample: ElevationResponse,
): ElevationProvenance {
  return {
    source: sample.source,
    sourceTile: sample.source_tile,
    sourceSha256: sample.source_sha256,
    datum: 'msl',
    resolutionArcsec: sample.resolution_arcsec,
    resolutionM: sample.resolution_m,
    authoritative: sample.authoritative,
    sampledLatDeg: sample.lat,
    sampledLonDeg: sample.lon,
    sampledHeightM: sample.alt_m,
    geoidUndulationM: sample.geoid_undulation_m,
    geoidSource: sample.geoid_source,
  }
}

/**
 * Fetch an authoritative ground sample with datum + source provenance.
 * Returns `null` when real terrain is unavailable; callers must surface that
 * state and must not persist a fallback as terrain truth.
 */
export async function fetchElevation(
  lat: number,
  lon: number,
): Promise<ElevationResponse | null> {
  try {
    const res = await api.get<ElevationResponse>('/elevation', {
      params: { lat, lon },
    })
    return res.data
  } catch {
    return null
  }
}
