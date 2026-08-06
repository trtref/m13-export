// SPDX-License-Identifier: Apache-2.0
// web/src/lib/runEnvelopeCurves.ts
//
// J-GNC-SURFACE Work D (part 1, zero-backend) — pure NON-TIME
// aggregations of `RunResponse.history[]` into the standard engineering
// envelope diagrams the review never drew: drag polar (CN vs CA), V-n
// diagram (load factor vs velocity), and the Q-α structural envelope
// (dynamic pressure vs angle of attack). No new backend: every input is
// already on the wire (`TelemetrySample.{CA,CN,alpha,q,g,speed,mach}`).
//
// Pure (samples in → scatter points out); the adversarial suite
// (Rule #57) drives NaN / empty / partial-sample cases. These are
// design-time / verification views (AIAA G-077 V-n reporting), not
// hot-path flight code (Rule #6 design_only — no C++, no flight binary).
//
// @req Rule #16 Rule #23 Rule #36 Rule #57
import type { TelemetrySample } from "@/lib/mock-telemetry";

const RAD_TO_DEG = 180 / Math.PI;

export interface ScatterPoints {
  x: number[];
  y: number[];
}

/**
 * Drag polar — normal-force coefficient CN (y) vs axial-force coefficient
 * CA (x) over the flight. A run traces its own operating polar; the
 * spread shows the aero regime the vehicle actually visited. Only ticks
 * carrying both coefficients contribute (Rule #36).
 */
export function dragPolarPoints(
  samples: readonly TelemetrySample[],
): ScatterPoints {
  const x: number[] = [];
  const y: number[] = [];
  for (const s of samples) {
    if (typeof s.CA !== "number" || typeof s.CN !== "number") continue;
    if (!Number.isFinite(s.CA) || !Number.isFinite(s.CN)) continue;
    x.push(s.CA);
    y.push(s.CN);
  }
  return { x, y };
}

/**
 * V-n diagram — load factor n = g (y) vs true airspeed (x, m/s). The
 * structural manoeuvre envelope the flight swept (AIAA G-077). Uses the
 * per-sample `g` (already |Δv⃗/Δt|/g_earth from `mapRunResponse`) and the
 * scalar speed magnitude.
 */
export function vnDiagramPoints(
  samples: readonly TelemetrySample[],
): ScatterPoints {
  const x: number[] = [];
  const y: number[] = [];
  for (const s of samples) {
    if (!Number.isFinite(s.speed) || !Number.isFinite(s.g)) continue;
    x.push(s.speed);
    y.push(s.g);
  }
  return { x, y };
}

/**
 * Q-α envelope — dynamic pressure Q (y, Pa) vs angle of attack α (x, deg).
 * The classic structural-limit envelope: the upper-right corner (high Q
 * AND high α) is where aeroelastic loads peak. Only ticks with α
 * contribute (Rule #36); α is converted rad→deg (Rule #25).
 */
export function qAlphaEnvelopePoints(
  samples: readonly TelemetrySample[],
): ScatterPoints {
  const x: number[] = [];
  const y: number[] = [];
  for (const s of samples) {
    if (typeof s.alpha !== "number" || !Number.isFinite(s.alpha)) continue;
    if (!Number.isFinite(s.q)) continue;
    x.push(s.alpha * RAD_TO_DEG);
    y.push(s.q);
  }
  return { x, y };
}
