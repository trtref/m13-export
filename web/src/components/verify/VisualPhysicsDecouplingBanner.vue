<script setup lang="ts">
// SPDX-License-Identifier: Apache-2.0
// web/src/components/verify/VisualPhysicsDecouplingBanner.vue
/**
 * Rule #85 (Visual-Physics Identity Coupling) — F-EXPERT-1 mitigation
 * (J-R7.RULE85.INFRA.1, 2026-06-05). Extended for J-CINEMA.1.1-AERO-C
 * (Option C closure, 2026-06-05) with a `variant` prop so the banner
 * can disambiguate between three coupling states:
 *
 *   * `decoupled` (legacy default)  — neither spec nor aero reaches the
 *     in-browser Simulator. The 3D mesh and the physics belong to
 *     entirely different vehicles (the catastrophic F-EXPERT-1 case
 *     before J-CINEMA.1.2 spec_in_constructor wire).
 *
 *   * `scalars_only` (AERO-C path)  — the user's DesignSpec scalars
 *     (mass + thrust + burn) reach the Simulator via
 *     `createSimulatorFromSpec` (Rule #85 spec_in_constructor) but the
 *     aero grid + reference areas + inertia tensor stay Qabthah1-
 *     synthetic. Cinema Live KPIs are CLOSE to /api/runs for apogee +
 *     burnout time but the transonic-Q + rotational-dynamics + drag
 *     curve are approximations. Tracked in
 *     `MOCK_DEBT::cinema-live-aero-from-default-factory-synthetic`.
 *     Save the vehicle to enable catalog aero (Option C).
 *
 *   * `aero_fetch_failed` (network / 404 / 422 / 503)  — the operator
 *     selected a saved vehicle but the catalog aero fetch failed (e.g.
 *     server down, malformed aero_coeffs.csv, Rule #92 tampering
 *     detected). Banner explains the fallback to scalar-only physics
 *     so the operator knows the cause + the fix.
 *
 * The banner is the OPERATOR-VISIBLE half of the Rule #85 contract:
 * the structural fix (extending `useSimLoop` with `spec` + adding a
 * `createSimulatorFromSpec` WASM binding) is tracked in
 * `MOCK_DEBT::cinema-live-default-factory-physics` and was scheduled in
 * `CINEMA_LIVE_MODE_PLAN.md` Phase 1.2; AERO-C extends that to the aero
 * tensor. The CI gate `tools/check_visual_physics_identity.py` enforces
 * the `data-rule-85-banner` attribute presence by greppable contract.
 *
 * Reactivity contract (Rule #20 deterministic readers):
 *   * Mounts unconditionally; renders nothing when `active === false`.
 *   * `active` is a prop driven by the parent (e.g. Page 4.4 passes
 *     `cinemaMode === 'live' && bannerVariant !== 'none'`).
 *
 * AGENTS.md §Rule #85 §Pattern 3 requirements:
 *   * Mounted BEFORE the HUD/KPI section in the parent's template.
 *   * Carries `data-rule-85-banner` attribute so the CI gate can
 *     verify the mount with a simple regex.
 *   * Names the mesh source AND the physics source AND the remediation.
 *
 * @req SR-RULE85-001 Rule #85 — Visual-Physics Identity Coupling
 * @req SR-CINEMA-AERO-001 Cross-source KPI parity for saved vehicles
 * @req Rule #13 fail-loud at DAL D + Rule #34 sandbox philosophy
 */
import { computed } from 'vue'
import { AlertTriangle, AlertCircle } from 'lucide-vue-next'
import { t } from '@/i18n/useI18n'

/**
 * Banner variant selector. Driven by the Cinema's
 * `(specReachesSim, aeroReachesSim, aeroFetchFailed)` triple.
 */
export type DecouplingVariant = 'decoupled' | 'scalars_only' | 'aero_fetch_failed'

interface Props {
  /**
   * When false the banner self-hides (no markup rendered). Drivers
   * typically pass `cinemaMode === 'live' && bannerVariant !== 'none'`
   * so Replay mode + fully-coupled paths never see the banner.
   */
  active: boolean
  /**
   * Which decoupling case the banner describes. Default `decoupled`
   * preserves the J-R7.RULE85.INFRA.1 founding behaviour (single-
   * variant banner) for callers that haven't migrated to the
   * variant-aware API yet.
   */
  variant?: DecouplingVariant
  /**
   * One-sentence human-readable summary of where the 3D mesh comes
   * from. Defaults to the J-R7.RULE85.INFRA.1 canonical copy.
   */
  meshSource?: string
  /**
   * One-sentence human-readable summary of where the simulator
   * physics come from. Defaults depend on `variant` (see
   * `defaultPhysicsSourceFor` below).
   */
  physicsSource?: string
  /**
   * One-sentence operator action — what to do to get the canonical
   * (fully-coupled) physics. Defaults depend on `variant`.
   */
  remediation?: string
  /**
   * MOCK_DEBT id tracking the structural gap. Defaults depend on
   * `variant` so the operator (or auditor) can grep the registry
   * for the closure session of the specific gap they're seeing.
   */
  trackerId?: string
}

const props = withDefaults(defineProps<Props>(), {
  variant: 'decoupled',
  meshSource: undefined,
  physicsSource: undefined,
  remediation: undefined,
  trackerId: undefined,
})

/** Default physics-source copy per variant. */
function defaultPhysicsSourceFor(v: DecouplingVariant): string {
  switch (v) {
    case 'scalars_only':
      return t('visualPhysics.physicsScalars')
    case 'aero_fetch_failed':
      return t('visualPhysics.physicsAeroFail')
    case 'decoupled':
    default:
      return t('visualPhysics.physicsDecoupled')
  }
}

/** Default remediation copy per variant. */
function defaultRemediationFor(v: DecouplingVariant): string {
  switch (v) {
    case 'scalars_only':
      return t('visualPhysics.remediationScalars')
    case 'aero_fetch_failed':
      return t('visualPhysics.remediationAeroFail')
    case 'decoupled':
    default:
      return t('visualPhysics.remediationDecoupled')
  }
}

/** Default tracker id per variant. */
function defaultTrackerIdFor(v: DecouplingVariant): string {
  switch (v) {
    case 'scalars_only':
      return 'cinema-live-aero-from-default-factory-synthetic'
    case 'aero_fetch_failed':
      return 'cinema-live-aero-from-default-factory-synthetic'
    case 'decoupled':
    default:
      return 'cinema-live-default-factory-physics'
  }
}

/** Severity tag rendered in the badge row. */
const severityTag = computed(() => {
  switch (props.variant) {
    case 'aero_fetch_failed':
      return 'WARNING'
    case 'scalars_only':
      return 'ADVISORY'
    case 'decoupled':
    default:
      return 'ADVISORY'
  }
})

/** Headline rendered in the strong-tag intro. */
const headline = computed(() => {
  switch (props.variant) {
    case 'scalars_only':
      return t('visualPhysics.headlineScalars')
    case 'aero_fetch_failed':
      return t('visualPhysics.headlineAeroFail')
    case 'decoupled':
    default:
      return t('visualPhysics.headlineDecoupled')
  }
})

/** Headline body sentence (after the strong tag). */
const headlineBody = computed(() => {
  switch (props.variant) {
    case 'scalars_only':
      return t('visualPhysics.bodyScalars')
    case 'aero_fetch_failed':
      return t('visualPhysics.bodyAeroFail')
    case 'decoupled':
    default:
      return t('visualPhysics.bodyDecoupled')
  }
})

const effectiveMeshSource = computed(
  () => props.meshSource ?? t('visualPhysics.meshDefault'),
)
const effectivePhysicsSource = computed(
  () => props.physicsSource ?? defaultPhysicsSourceFor(props.variant),
)
const effectiveRemediation = computed(
  () => props.remediation ?? defaultRemediationFor(props.variant),
)
const effectiveTrackerId = computed(
  () => props.trackerId ?? defaultTrackerIdFor(props.variant),
)

/** Icon component per variant — visual hierarchy in the operator's eye. */
const IconComponent = computed(() =>
  props.variant === 'aero_fetch_failed' ? AlertCircle : AlertTriangle,
)
</script>

<template>
  <section
    v-if="active"
    role="region"
    :aria-label="t('visualPhysics.aria')"
    class="rounded-md border border-amber-700/40 bg-amber-900/[0.08] px-3 py-2 text-2xs text-amber-200"
    data-rule-85-banner
    data-testid="visual-physics-decoupling-banner"
    :data-variant="variant"
  >
    <div class="flex items-start gap-2">
      <component
        :is="IconComponent"
        :size="14"
        :stroke-width="1.6"
        class="mt-0.5 shrink-0"
        aria-hidden="true"
      />
      <div class="min-w-0 flex-1 space-y-1.5">
        <div class="flex items-center gap-1.5">
          <span class="font-mono text-[10px] uppercase tracking-wide opacity-80">rule-85</span>
          <span class="opacity-50" aria-hidden="true">·</span>
          <span
            class="text-[10px] uppercase tracking-wide opacity-80"
            data-testid="visual-physics-decoupling-severity"
          >{{ severityTag }}</span>
        </div>
        <p
          class="leading-snug"
          data-testid="visual-physics-decoupling-message"
        >
          <strong>{{ headline }}</strong>
          {{ headlineBody }}
        </p>
        <dl class="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-0.5 text-[10px] leading-snug">
          <dt class="font-mono opacity-70">{{ t('visualPhysics.meshLabel') }}</dt>
          <dd data-testid="visual-physics-decoupling-mesh">{{ effectiveMeshSource }}</dd>
          <dt class="font-mono opacity-70">{{ t('visualPhysics.physicsLabel') }}</dt>
          <dd data-testid="visual-physics-decoupling-physics">{{ effectivePhysicsSource }}</dd>
        </dl>
        <p
          class="text-[11px] leading-snug opacity-90"
          data-testid="visual-physics-decoupling-remediation"
        >
          {{ effectiveRemediation }}
        </p>
        <p class="text-[10px] leading-snug opacity-60">
          {{ t('visualPhysics.trackedAt') }}
          <code class="font-mono">MOCK_DEBT::{{ effectiveTrackerId }}</code>
          {{ t('visualPhysics.trackedSuffix') }}
        </p>
      </div>
    </div>
  </section>
</template>
