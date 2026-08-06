// SPDX-License-Identifier: Apache-2.0
//
// Canvas-drawn icons for the mission-target globe markers (companion to
// `lib/missionTargetPreview.ts`). Each moving-target sub-kind gets its own
// glyph so the operator's pick on Page 2.5 is visually distinguishable on
// the globe (the founding request: "if user picks moving target, they
// understand it visually — likewise aerial and others").
//
// Why canvas + Cesium billboard vs Cesium's built-in point?
//   * `point` is one solid circle — fine for stationary, useless for
//     differentiating aircraft / missile / ship / ground / area variants.
//   * `billboard.image` accepts an HTMLCanvasElement; Cesium auto-uploads
//     it to a GPU texture and supports per-billboard rotation
//     (`billboard.rotation`, radians, counter-clockwise from north). So a
//     canvas-drawn chevron can rotate to match the target's heading on
//     every redraw without re-encoding the bitmap.
//
// Each icon family draws a recognizable silhouette tuned for the dark map:
//   * aircraft  → swept delta wing (chevron) — points "up" (north) by
//                 default; the billboard rotates per heading_deg.
//   * missile   → narrow elongated triangle (a more pointed chevron).
//   * ship      → trapezoidal hull viewed from above; static (no heading
//                 rotation makes visual sense for a top-down hull glyph).
//   * ground    → squat rectangle with crosshair (vehicle silhouette).
//   * stationary→ concentric ring + dot (target reticle); not used for
//                 the simple stationary marker (we keep the Cesium `point`
//                 + label for that — it reads cleaner at small zooms).
//   * area-circle→ ring outline; used as a fallback for area schematic
//                  previews when no real radius is authored yet.
//
// Honesty (Rule #34 + #36): the `schematic` variant draws every icon with
// a 4-on / 2-off dashed outline + reduced opacity so the operator never
// mistakes a preview placeholder for an authored aim point. The label on
// the parent billboard carries a "(preview)" suffix as a second cue.
//
// Caching: each (kind, subKind, variant) tuple is drawn once and cached
// at module scope. The canvases survive page navigation; on hot reload
// the cache resets with the module (acceptable — these are 32×32 textures).
//
// @req Rule #20 Rule #23 Rule #25 Rule #34 Rule #36

/** Canonical icon dimension, pixels. 32 is a sweet spot for billboard. */
const ICON_PX = 32

/** Cache key derived from the kind/subKind/variant tuple. */
type IconKey = string

const _iconCache = new Map<IconKey, HTMLCanvasElement>()

/** Test/HMR escape hatch — clear the canvas cache. */
export function _resetMissionTargetIconCache(): void {
  _iconCache.clear()
}

// ── Style palette (Rule #25 named bounds) ────────────────────────────────────

const FILL_AUTHORED = '#E68080'
const STROKE_AUTHORED = '#1F0F0F'

const FILL_SCHEMATIC = 'rgba(230,128,128,0.45)'
const STROKE_SCHEMATIC = 'rgba(31,15,15,0.55)'

/** Dashed-outline pattern for the schematic variant (canvas units = px). */
const SCHEMATIC_DASH: readonly [number, number] = [4, 2]

interface IconStyle {
  fill: string
  stroke: string
  lineWidth: number
  setDash(ctx: CanvasRenderingContext2D): void
}

function _stylesFor(variant: 'authored' | 'schematic'): IconStyle {
  if (variant === 'schematic') {
    return {
      fill: FILL_SCHEMATIC,
      stroke: STROKE_SCHEMATIC,
      lineWidth: 1.5,
      setDash: (ctx) => ctx.setLineDash([...SCHEMATIC_DASH]),
    }
  }
  return {
    fill: FILL_AUTHORED,
    stroke: STROKE_AUTHORED,
    lineWidth: 2,
    setDash: (ctx) => ctx.setLineDash([]),
  }
}

// ── Glyph drawers (one per icon family) ──────────────────────────────────────
//
// Convention: every glyph is drawn pointing "up" (toward y=0 on the canvas);
// Cesium's `billboard.rotation` then orients the bitmap to the target heading
// at render time. The icons are sized to ~80% of the 32×32 canvas so dashing
// + outlines stay inside the bitmap bounds.

function _drawAircraft(ctx: CanvasRenderingContext2D, s: IconStyle): void {
  // Swept delta wing — narrow nose, wide tail, central notch.
  ctx.beginPath()
  ctx.moveTo(16, 3) // nose (up)
  ctx.lineTo(29, 27) // tail right
  ctx.lineTo(16, 22) // central notch
  ctx.lineTo(3, 27) // tail left
  ctx.closePath()
  ctx.fillStyle = s.fill
  ctx.fill()
  ctx.strokeStyle = s.stroke
  ctx.lineWidth = s.lineWidth
  s.setDash(ctx)
  ctx.stroke()
}

function _drawMissile(ctx: CanvasRenderingContext2D, s: IconStyle): void {
  // Narrow elongated triangle — more pointed than the aircraft chevron.
  ctx.beginPath()
  ctx.moveTo(16, 2) // sharp nose
  ctx.lineTo(23, 30) // tail right
  ctx.lineTo(16, 26) // tail notch
  ctx.lineTo(9, 30) // tail left
  ctx.closePath()
  ctx.fillStyle = s.fill
  ctx.fill()
  ctx.strokeStyle = s.stroke
  ctx.lineWidth = s.lineWidth
  s.setDash(ctx)
  ctx.stroke()
  // Two small fin marks for distinctness.
  ctx.beginPath()
  ctx.moveTo(13, 14)
  ctx.lineTo(19, 14)
  ctx.stroke()
}

function _drawShip(ctx: CanvasRenderingContext2D, s: IconStyle): void {
  // Trapezoidal hull viewed top-down.
  ctx.beginPath()
  ctx.moveTo(16, 4) // bow (narrow)
  ctx.lineTo(24, 11) // bow-right shoulder
  ctx.lineTo(26, 28) // stern right
  ctx.lineTo(6, 28) // stern left
  ctx.lineTo(8, 11) // bow-left shoulder
  ctx.closePath()
  ctx.fillStyle = s.fill
  ctx.fill()
  ctx.strokeStyle = s.stroke
  ctx.lineWidth = s.lineWidth
  s.setDash(ctx)
  ctx.stroke()
  // Mast tick (centre).
  ctx.beginPath()
  ctx.moveTo(16, 14)
  ctx.lineTo(16, 22)
  ctx.stroke()
}

function _drawGround(ctx: CanvasRenderingContext2D, s: IconStyle): void {
  // Squat rectangle with crosshair — vehicle silhouette.
  ctx.beginPath()
  ctx.rect(7, 9, 18, 14)
  ctx.fillStyle = s.fill
  ctx.fill()
  ctx.strokeStyle = s.stroke
  ctx.lineWidth = s.lineWidth
  s.setDash(ctx)
  ctx.stroke()
  // Crosshair.
  ctx.beginPath()
  ctx.moveTo(16, 9)
  ctx.lineTo(16, 23)
  ctx.moveTo(7, 16)
  ctx.lineTo(25, 16)
  ctx.stroke()
}

function _drawAreaRing(ctx: CanvasRenderingContext2D, s: IconStyle): void {
  // Concentric ring + centre dot — used as fallback for schematic area
  // previews (when no real radius is authored yet, the Cesium ellipse
  // primitive can't render — this billboard reads as "area target here").
  ctx.beginPath()
  ctx.arc(16, 16, 12, 0, Math.PI * 2)
  ctx.strokeStyle = s.stroke
  ctx.lineWidth = s.lineWidth
  s.setDash(ctx)
  ctx.stroke()
  // Centre dot.
  ctx.beginPath()
  ctx.arc(16, 16, 3, 0, Math.PI * 2)
  ctx.fillStyle = s.fill
  ctx.fill()
}

// ── Public dispatch ──────────────────────────────────────────────────────────

/** Icon families the dispatcher understands. */
export type IconKind =
  | 'moving-aircraft'
  | 'moving-missile'
  | 'moving-ship'
  | 'moving-ground'
  | 'area-ring'

/**
 * Return a cached canvas for the requested icon. Each (kind, variant) tuple
 * is drawn once per session; subsequent calls return the same canvas
 * reference (Cesium can upload it as a texture without re-encoding).
 *
 * Returns `null` in non-browser environments (no `document`) — safe for
 * the JSDOM-stubbed unit tests that mock MissionMap and never reach this
 * code path.
 */
export function getMissionTargetIcon(
  kind: IconKind,
  variant: 'authored' | 'schematic',
): HTMLCanvasElement | null {
  if (typeof document === 'undefined') return null
  const key: IconKey = `${kind}:${variant}`
  const cached = _iconCache.get(key)
  if (cached !== undefined) return cached
  const canvas = document.createElement('canvas')
  canvas.width = ICON_PX
  canvas.height = ICON_PX
  const ctx = canvas.getContext('2d')
  if (ctx === null) return null
  const style = _stylesFor(variant)
  switch (kind) {
    case 'moving-aircraft':
      _drawAircraft(ctx, style)
      break
    case 'moving-missile':
      _drawMissile(ctx, style)
      break
    case 'moving-ship':
      _drawShip(ctx, style)
      break
    case 'moving-ground':
      _drawGround(ctx, style)
      break
    case 'area-ring':
      _drawAreaRing(ctx, style)
      break
  }
  _iconCache.set(key, canvas)
  return canvas
}

/** Map a `MissionTargetView` moving sub-kind to an icon key. */
export function movingIconKindFor(
  vehicle: 'aircraft' | 'missile' | 'ship' | 'ground',
): IconKind {
  switch (vehicle) {
    case 'aircraft':
      return 'moving-aircraft'
    case 'missile':
      return 'moving-missile'
    case 'ship':
      return 'moving-ship'
    case 'ground':
      return 'moving-ground'
  }
}
