// SPDX-License-Identifier: Apache-2.0
// web/src/lib/windProfile.ts
//
// Pure variable-wind mapper, extracted from `useSimStore.ts` (Rule #23
// single-source-of-truth) so the shared run-context composer
// (`buildSharedRunContext`) can consume it WITHOUT importing the Stage-4
// store module. `useSimStore` re-exports both symbols for back-compat
// with existing callers; the only behaviour-bearing definition lives here.
//
// @req SR-AER-WIND-001 Rule #14 Rule #20 Rule #23

import type { WindProfileNode } from "@/api/sim";
import { wrapAzimuthDeg } from "@/lib/launchElevation";

/**
 * One authored wind layer from the Stage 2.4 environment page (altitude /
 * speed / heading tuple, meteorological "blowing FROM" convention).
 */
export interface MissionWindLayer {
  altitude_m: number;
  speed_mps: number;
  heading_deg: number;
}

export type WindProfileLayerValue = MissionWindLayer

export interface WindProfileProjectionLayer extends WindProfileLayerValue {
  originalIndex: number
  from_deg: number
  toward_deg: number
  from_cardinal: string
  toward_cardinal: string
}

export function windCardinalDirection(headingDeg: number): string {
  const directions = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'] as const
  return directions[Math.round(wrapAzimuthDeg(headingDeg) / 45) % 8]
}

export function windTowardDeg(fromDeg: number): number {
  return wrapAzimuthDeg(fromDeg + 180)
}

export function projectWindLayers(
  layers: readonly WindProfileLayerValue[],
): WindProfileProjectionLayer[] {
  return layers
    .map((layer, originalIndex) => {
      const altitude_m = Number.isFinite(layer.altitude_m)
        ? Math.max(0, layer.altitude_m)
        : 0
      const speed_mps = Number.isFinite(layer.speed_mps)
        ? Math.max(0, layer.speed_mps)
        : 0
      const from_deg = wrapAzimuthDeg(layer.heading_deg)
      const toward_deg = windTowardDeg(from_deg)
      return {
        originalIndex,
        altitude_m,
        speed_mps,
        heading_deg: from_deg,
        from_deg,
        toward_deg,
        from_cardinal: windCardinalDirection(from_deg),
        toward_cardinal: windCardinalDirection(toward_deg),
      }
    })
    .sort(
      (a, b) =>
        a.altitude_m - b.altitude_m || a.originalIndex - b.originalIndex,
    )
}

export function selectAtmosphericLayerSubset(
  layers: readonly WindProfileProjectionLayer[],
  selectedIndex: number,
  limit = 12,
): WindProfileProjectionLayer[] {
  if (layers.length <= limit) return [...layers]
  const required = new Set<number>([
    layers[0]!.originalIndex,
    layers[layers.length - 1]!.originalIndex,
  ])
  if (layers.some((layer) => layer.originalIndex === selectedIndex)) {
    required.add(selectedIndex)
  }
  const remaining = Math.max(0, limit - required.size)
  for (let slot = 1; slot <= remaining; slot += 1) {
    const position = Math.round((slot * (layers.length - 1)) / (remaining + 1))
    required.add(layers[position]!.originalIndex)
  }
  if (required.size < limit) {
    for (const layer of layers) {
      required.add(layer.originalIndex)
      if (required.size === limit) break
    }
  }
  return layers.filter((layer) => required.has(layer.originalIndex))
}

/**
 * Convert the Page27Environment wind layers (altitude / speed / heading
 * tuples) into the RunRequest.wind_profile format the server consumes
 * (altitude / N / E / D components).
 *
 * The wizard authors `heading_deg` as "the compass direction the wind is
 * blowing FROM" (meteorological convention). The simulator wants a NED
 * vector pointing in the direction the wind is moving TOWARDS. Hence
 *   N component = -speed * cos(heading)
 *   E component = -speed * sin(heading)
 * (a 0° / north wind blows southward → NED vector points -N).
 *
 * Pure + deterministic (Rule #20): same layers → same nodes, no store /
 * time / I/O coupling.
 *
 * @req SR-AER-WIND-001
 */
export function windLayersToProfile(
  layers: MissionWindLayer[] | undefined | null,
): WindProfileNode[] {
  if (!layers || layers.length === 0) return [];
  const D2R = Math.PI / 180;
  return layers
    .filter((l) => Number.isFinite(l.altitude_m))
    .map((l) => {
      const speed = Number.isFinite(l.speed_mps) ? l.speed_mps : 0;
      const heading = (l.heading_deg ?? 0) * D2R;
      return {
        altitude_m: Math.max(0, l.altitude_m),
        north_m_s: -speed * Math.cos(heading),
        east_m_s: -speed * Math.sin(heading),
        down_m_s: 0.0,
      };
    });
}
