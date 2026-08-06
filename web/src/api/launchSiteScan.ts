/**
 * /api/design/launch-site-scan client — intelligent launch-emplacement
 * selection over an operator-scanned area.
 *
 * The server first hard-rejects candidate footprints intersecting mapped OSM
 * water, buildings, agriculture, settlements, protected/restricted land,
 * vegetation, or infrastructure. Only mapped-clear candidates reach the
 * authoritative offline SRTM/EGM96 terrain ranking (slope, local relief,
 * downrange crest clearance) plus mapped motor-road access. The result is
 * decision support, not a field survey or hidden "international standard"
 * number (Rule #34 / #36). Every
 * field here mirrors the Pydantic models in
 * `py_glue/m13_py/server/launch_site_scan.py` 1:1 (Rule #14 schema parity).
 */
import { api, RUN_TIMEOUT_MS } from './client'

export interface SitingCriteria {
  max_slope_deg: number
  ideal_slope_deg: number
  max_relief_m: number
  max_mask_deg: number
  mask_range_m: number
  probe_spacing_m: number
  footprint_radius_m: number
  max_road_distance_m: number
  weight_slope: number
  weight_relief: number
  weight_mask: number
  weight_road_access: number
}

export interface LaunchSiteCandidate {
  lat_deg: number
  lon_deg: number
  elevation_m: number | null
  slope_deg: number | null
  relief_m: number | null
  /** null ⇒ firing azimuth not supplied ⇒ crest clearance not evaluated. */
  azimuth_mask_deg: number | null
  suitability: number | null
  compliant: boolean
  terrain_available: boolean
  terrain_evaluated: boolean
  excluded: boolean
  exclusion_categories: string[]
  nearest_exclusion_distance_m: number | null
  nearest_road_distance_m: number | null
  road_accessible: boolean
  reasons: string[]
}

export interface LaunchSiteScanRequest {
  center_lat_deg: number
  center_lon_deg: number
  radius_m?: number
  samples_per_axis?: number
  azimuth_deg?: number | null
  max_candidates?: number
  max_slope_deg?: number
  ideal_slope_deg?: number
  max_relief_m?: number
  max_mask_deg?: number
  mask_range_m?: number
  probe_spacing_m?: number
  footprint_radius_m?: number
  max_road_distance_m?: number
}

export interface LaunchSiteScanResponse {
  criteria: SitingCriteria
  candidates: LaunchSiteCandidate[]
  evaluated_count: number
  compliant_count: number
  excluded_count: number
  eligible_count: number
  terrain_unavailable_count: number
  terrain_source: string
  exclusion_source: string
  exclusion_source_mode: string
  exclusion_source_sha256: string
  exclusion_fetched_at: string
  exclusion_feature_count: number
  advisory: boolean
}

/**
 * Scan a circular area and rank candidate launch emplacements.
 * Rejects (throws) on invalid input (422) or unavailable terrain (503); the
 * caller must surface that state and must not fabricate a fallback ranking.
 */
export async function scanLaunchSites(
  req: LaunchSiteScanRequest,
): Promise<LaunchSiteScanResponse> {
  const res = await api.post<LaunchSiteScanResponse>(
    '/design/launch-site-scan',
    req,
    { timeout: RUN_TIMEOUT_MS },
  )
  return res.data
}
