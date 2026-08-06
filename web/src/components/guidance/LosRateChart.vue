<script setup lang="ts">
/**
 * R3.4.8 — Line-of-sight rate chart.
 *
 * Plots λ̇(t) over the engagement.  In classical PN the LOS rate
 * remains bounded for a perfect intercept (zero heading error) and
 * blows up otherwise — the chart makes that intuition tangible so the
 * operator sees whether the chosen N + initial geometry produces a
 * stable closing solution.
 *
 * The curve is sampled analytically (`λ̇(t) = λ̇_0 / (1 - t/t_go)^(N-1)`)
 * from Zarchan 6th ed. §2.5 (constant-velocity engagement under PN).
 * No JavaScript-side dynamics — the same formula lives in the unit test
 * that pins this behaviour.
 *
 * @req SR-UX-GUI-DASHBOARD-001
 */
import { computed } from 'vue'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

const props = withDefaults(
  defineProps<{
    /** Initial LOS rate at t=0 (rad/s). */
    losRate0: number
    /** Time-to-go (s). */
    tGoS: number
    /** PN navigation constant. */
    N: number
    /** Per-axis envelope ceiling (rad/s) used to size the y-axis. */
    envelopeRadS?: number
    height?: number
    /**
     * GUIDANCE_ANALYSIS_COLOCATION_PLAN Phase D/F.7 — optional real
     * sim-trace overlay. `t` is seconds RELATIVE to the segment start
     * (same time base as the analytical curve). When present the
     * analytical curve stays and the trace paints on top in cyan with a
     * legend distinguishing "analytical (constant-V)" from
     * "sim trace (6-DOF)" (Rule #34 approximation tags).
     */
    tracePoints?: { t: number; losRate: number }[]
  }>(),
  {
    envelopeRadS: 1.5,
    height: 180,
    tracePoints: undefined,
  },
)

const W = 320
const PAD_X = 36
const PAD_Y = 16

const trajectory = computed(() => {
  const H = props.height
  const samples: Array<{ x: number; y: number; lambda_dot: number; t: number }> = []
  const NSamples = 60
  for (let i = 0; i <= NSamples; i += 1) {
    const t = (i / NSamples) * props.tGoS * 0.97 // avoid singularity at t=t_go
    const remaining = Math.max(0.01, 1 - t / props.tGoS)
    const lambda_dot = props.losRate0 / Math.pow(remaining, Math.max(0, props.N - 1))
    const x = PAD_X + ((W - 2 * PAD_X) * i) / NSamples
    const yClamped = Math.max(
      -props.envelopeRadS,
      Math.min(props.envelopeRadS, lambda_dot),
    )
    const y =
      H / 2 - (yClamped / props.envelopeRadS) * ((H - 2 * PAD_Y) / 2)
    samples.push({ x, y, lambda_dot, t })
  }
  return samples
})

const pathD = computed(() => {
  const pts = trajectory.value
  if (pts.length === 0) return ''
  return (
    `M ${pts[0].x.toFixed(2)},${pts[0].y.toFixed(2)} ` +
    pts.slice(1).map((p) => `L ${p.x.toFixed(2)},${p.y.toFixed(2)}`).join(' ')
  )
})

const maxLambdaDot = computed(() => {
  return trajectory.value.reduce(
    (acc, p) => Math.max(acc, Math.abs(p.lambda_dot)),
    0,
  )
})

const divergent = computed(() => maxLambdaDot.value >= props.envelopeRadS)

// ── Sim-trace overlay (Rule #34 — the trace is truth, the curve is a
//    constant-V approximation; both are labelled) ────────────────────
const hasTrace = computed(
  () => Array.isArray(props.tracePoints) && props.tracePoints.length >= 2,
)

const tracePathD = computed(() => {
  if (!hasTrace.value) return ''
  const H = props.height
  const span = Math.max(props.tGoS * 0.97, 1e-6)
  const pts: string[] = []
  for (const p of props.tracePoints!) {
    if (!Number.isFinite(p.t) || !Number.isFinite(p.losRate)) continue
    const tClamped = Math.max(0, Math.min(span, p.t))
    const x = PAD_X + ((W - 2 * PAD_X) * tClamped) / span
    const yClamped = Math.max(
      -props.envelopeRadS,
      Math.min(props.envelopeRadS, p.losRate),
    )
    const y = H / 2 - (yClamped / props.envelopeRadS) * ((H - 2 * PAD_Y) / 2)
    pts.push(`${x.toFixed(2)},${y.toFixed(2)}`)
  }
  if (pts.length < 2) return ''
  return `M ${pts[0]} ` + pts.slice(1).map((p) => `L ${p}`).join(' ')
})
</script>

<template>
  <section
    class="rounded-md border border-slate-700 bg-slate-900/40 p-4"
    data-testid="los-rate-chart"
  >
    <header class="mb-3 flex items-center justify-between">
      <h3 class="text-sm font-semibold tracking-wide text-slate-200">
        {{ t('losRate.title') }} λ̇(t)
      </h3>
      <span
        class="rounded px-2 py-0.5 text-xs"
        :class="
          divergent
            ? 'bg-rose-600/30 text-rose-200'
            : 'bg-emerald-600/30 text-emerald-200'
        "
        data-testid="los-rate-status"
      >
        {{ divergent ? t('losRate.diverging') : t('losRate.bounded') }}
      </span>
    </header>

    <svg
      :width="W"
      :height="props.height"
      :viewBox="`0 0 ${W} ${props.height}`"
      class="mx-auto block"
      role="img"
      :aria-label="t('losRate.svgAria')"
      data-testid="los-rate-svg"
    >
      <rect
        :x="PAD_X"
        :y="PAD_Y"
        :width="W - 2 * PAD_X"
        :height="props.height - 2 * PAD_Y"
        fill="rgba(15,23,42,0.5)"
        stroke="rgba(148,163,184,0.3)"
      />
      <line
        :x1="PAD_X"
        :x2="W - PAD_X"
        :y1="props.height / 2"
        :y2="props.height / 2"
        stroke="rgba(148,163,184,0.4)"
        stroke-dasharray="3 3"
      />
      <path
        :d="pathD"
        fill="none"
        :stroke="hasTrace ? 'rgb(217,168,58)' : divergent ? 'rgb(244,63,94)' : 'rgb(56,189,248)'"
        stroke-width="2"
      />
      <path
        v-if="tracePathD"
        :d="tracePathD"
        fill="none"
        stroke="rgb(34,211,238)"
        stroke-width="2"
        data-testid="los-rate-trace-path"
      />
      <text
        :x="PAD_X - 2"
        :y="PAD_Y - 4"
        class="fill-slate-500 text-[9px]"
      >
        λ̇ (rad/s)
      </text>
      <text
        :x="W - PAD_X - 12"
        :y="props.height - 2"
        class="fill-slate-500 text-[9px]"
      >
        t (s)
      </text>
    </svg>

    <div
      v-if="hasTrace"
      class="mt-2 flex items-center gap-3 text-[10px]"
      data-testid="los-rate-legend"
    >
      <span class="inline-flex items-center gap-1 rounded bg-amber-600/20 px-1.5 py-0.5 text-amber-200">
        <span class="inline-block h-0.5 w-4 bg-amber-400" aria-hidden="true" />
        {{ t('losRate.legendAnalytical') }}
      </span>
      <span class="inline-flex items-center gap-1 rounded bg-cyan-600/20 px-1.5 py-0.5 text-cyan-200">
        <span class="inline-block h-0.5 w-4 bg-cyan-400" aria-hidden="true" />
        {{ t('losRate.legendSimTrace') }}
      </span>
    </div>

    <div class="mt-2 grid grid-cols-3 gap-2 text-xs">
      <div>
        <div class="text-slate-500">λ̇₀</div>
        <div class="font-mono text-slate-200" data-testid="los-rate-initial">
          {{ losRate0.toFixed(3) }} rad/s
        </div>
      </div>
      <div>
        <div class="text-slate-500">{{ t('losRate.peakPrefix') }} |λ̇|</div>
        <div class="font-mono text-slate-200" data-testid="los-rate-peak">
          {{ maxLambdaDot.toFixed(3) }} rad/s
        </div>
      </div>
      <div>
        <div class="text-slate-500">N · t<sub>go</sub></div>
        <div class="font-mono text-slate-200">
          {{ (N * tGoS).toFixed(2) }}
        </div>
      </div>
    </div>
  </section>
</template>
