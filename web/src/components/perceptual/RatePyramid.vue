<script setup lang="ts">
/**
 * RatePyramid — body-axis rotation rates (Perceptual Plan §3.2).
 *
 * Driver: `omegaBody[3]` in deg/s — pitch (q), roll (p), yaw (r).
 *
 * The plan asks for a tetrahedron rotated by p/q/r. We render the
 * orthographic projection of a fixed tetrahedron via SVG with a
 * cumulative rotation matrix — no Three.js context needed, so this
 * counts as zero against the §15.3 WebGL budget.
 *
 * Face shading is a function of the rate magnitude: cool when the
 * vehicle is calm, hot when it's spinning hard. Operators read this
 * as "is the airframe still ours?" before they read the numbers.
 */
import { computed } from 'vue'

const props = defineProps<{
  omegaBody: [number, number, number]      // deg/s, [p, q, r]
}>()

// Convert rates to radians for the rotation matrix. Times a small
// integration step so the pyramid drifts visually proportional to
// rate — exactly what the spec calls for.
const RATE_GAIN_DEG = 0.06   // visual scale factor

const rotated = computed(() => {
  const [p, q, r] = props.omegaBody
  const a = (q || 0) * RATE_GAIN_DEG * (Math.PI / 180)  // pitch
  const b = (p || 0) * RATE_GAIN_DEG * (Math.PI / 180)  // roll
  const c = (r || 0) * RATE_GAIN_DEG * (Math.PI / 180)  // yaw

  // Tetrahedron vertices in body frame, side ~1 unit.
  const verts: Array<[number, number, number]> = [
    [ 0.0,  0.0,  0.7],
    [ 0.6, -0.4, -0.3],
    [-0.6, -0.4, -0.3],
    [ 0.0,  0.7, -0.3],
  ]
  // Z–Y–X intrinsic rotation. Same convention as PX4 body frame.
  const sa = Math.sin(a), ca = Math.cos(a)
  const sb = Math.sin(b), cb = Math.cos(b)
  const sc = Math.sin(c), cc = Math.cos(c)
  const m = [
    [cc * cb,                cc * sb * sa - sc * ca,  cc * sb * ca + sc * sa],
    [sc * cb,                sc * sb * sa + cc * ca,  sc * sb * ca - cc * sa],
    [-sb,                    cb * sa,                 cb * ca],
  ]
  const out = verts.map(([x, y, z]) => {
    const rx = m[0][0]*x + m[0][1]*y + m[0][2]*z
    const ry = m[1][0]*x + m[1][1]*y + m[1][2]*z
    const rz = m[2][0]*x + m[2][1]*y + m[2][2]*z
    return [rx, ry, rz] as [number, number, number]
  })
  return out
})

// Orthographic projection drops `z`. We scale + flip Y to match SVG
// conventions (positive Y = down in screen space).
function project(v: [number, number, number]): [number, number] {
  const scale = 32
  return [v[0] * scale, -v[1] * scale]
}

// Sorted by depth so the back faces draw first. Painter's algorithm.
const facesSorted = computed(() => {
  const v = rotated.value
  // Tetrahedron faces (opposite vertices to faces).
  const faces: Array<[number, number, number]> = [
    [0, 1, 2],
    [0, 2, 3],
    [0, 3, 1],
    [1, 2, 3],
  ]
  const annotated = faces.map((tri) => {
    const z = (v[tri[0]][2] + v[tri[1]][2] + v[tri[2]][2]) / 3
    return { tri, z }
  })
  annotated.sort((a, b) => a.z - b.z)
  return annotated.map(({ tri, z }) => {
    const points = tri
      .map((i) => project(v[i]))
      .map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`)
      .join(' ')
    return { points, z }
  })
})

const magnitude = computed(() => {
  const [p, q, r] = props.omegaBody.map((x) => x || 0)
  return Math.sqrt(p * p + q * q + r * r)
})

const heat = computed(() => {
  // Heat scale: 0 deg/s → 0, 90 deg/s → 1
  return Math.min(1, magnitude.value / 90)
})

function faceFill(z: number): string {
  // Front faces lighter; back faces darker. Add heat tint by
  // mixing toward danger when magnitude is high.
  const base = Math.round(40 + (z + 0.7) * 80) // 40..152
  const heatBoost = Math.round(heat.value * 60)
  const r = base + heatBoost
  const g = base
  const b = base - Math.round(heat.value * 40)
  return `rgb(${r}, ${g}, ${b})`
}
</script>

<template>
  <div
    class="grid place-items-center rounded-md border border-line bg-graphite-deeper/40 p-2"
    role="img"
    :aria-label="`Body rates: p=${props.omegaBody[0].toFixed(0)}, q=${props.omegaBody[1].toFixed(0)}, r=${props.omegaBody[2].toFixed(0)} deg/s`"
    data-sr="SR-UX-010"
  >
    <svg viewBox="-40 -40 80 80" class="h-16 w-16">
      <polygon
        v-for="(f, i) in facesSorted"
        :key="i"
        :points="f.points"
        :fill="faceFill(f.z)"
        stroke="currentColor"
        stroke-width="0.4"
        stroke-opacity="0.4"
      />
    </svg>
    <div class="mt-1 font-mono text-[9px] tracking-widest text-text-muted">
      |ω| {{ magnitude.toFixed(0) }}°/s
    </div>
  </div>
</template>
