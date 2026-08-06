<script setup lang="ts">
/**
 * Stage 1.8 — Thermal Protection (TPS).
 *
 * R3.8.8 — TPS ablation toggle. When enabled, the simulator attaches an
 * AblationModel (R3.8.2) that integrates mass loss + nose recession +
 * CG shift each tick. The toggle is end-to-end tested in
 * `test_ablation_toggle_e2e.py` so what the operator sees here genuinely
 * reaches the integrator.
 *
 * J-R7.11.13c (2026-05-25) — Per-stage TPS wire closure. Closes
 * `MOCK_DEBT::wire-per-stage-tps-ui-followup`. The Page 1.8 per-stage
 * tabs (`usePerStageAuthoring<ThermalSpec>('thermal')`) now reach the
 * simulator end-to-end via `StageOverrideRequest.thermal` →
 * `StageOverrideSpec.thermal` → `StagePreset.thermal` → distinct
 * `AblationModel` per stage swapped by
 * `Simulator::set_per_stage_ablation_models` (the C++ infrastructure
 * shipped in J-R7.11.13b Phase F.13b and waited for the wire).
 *
 * The booster can now run cork while the warhead runs carbon-carbon —
 * the heat-of-ablation differs by 5× so the recession curves diverge,
 * proven by `test_per_stage_thermal_distinct_materials_per_stage` in
 * `py_glue/tests/test_run_endpoint_perstage_thermal_swap.py`.
 *
 * J-R7.31.36 — `enableSoakModel` + per-component `limits[]` deleted as
 * silent vaporware (Rule #16 / #13 closure). The C++ ThermalModel
 * lumped-mass network exists (`core_cpp/src/dynamics/thermal_model.cpp`)
 * but was never wired through `RunRequest`, so the toggle + table on
 * this page lied to the operator. Rather than build the 6-layer wire
 * for a feature that does not change trajectory for ~80% of the fleet
 * (tactical short-duration), the orphan controls were removed.
 * Component thermal envelope check is tracked as a deferred feature
 * (`thermal-envelope-check-deferred`); the existing AblationModel still
 * covers the high-priority thermal physics for hypersonic / re-entry.
 */
import { computed, inject, watch, type Ref } from 'vue'
import { Lock } from 'lucide-vue-next'
import WizardPageHeader from '@/components/wizard/WizardPageHeader.vue'
import { t as tt } from '@/i18n/useI18n'
import WizardFooter from '@/components/wizard/WizardFooter.vue'
import StageTabPicker from '@/components/wizard/StageTabPicker.vue'
// J-R7.11.13c — PerStageWipBanner removed (per-stage TPS wire closed).
import EstimateBadge from '@/components/composer/EstimateBadge.vue'
import TpsNoseSectionVisualizer from '@/components/vehicle/TpsNoseSectionVisualizer.vue'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { usePerStageAuthoring } from '@/composables/usePerStageAuthoring'
import { WIZARD_PAGES, buildDefaultThermal } from '@/types/vehicle'
import type { AblationMaterial, ThermalSpec } from '@/types/vehicle'

const vehicle = useVehicleStore()

// J-R7.11.14 Finding #4 — Signed-draft guard (mirrors Page 1.6 / 1.7).
// `signedAt` is a top-level store ref (not a draft property), so we
// read it via `vehicle.signedAt` rather than `vehicle.draft.signedAt`.
// Each input + button honours this via `:disabled="isSigned"`; the
// bootstrap watchEffect also bails when `isSigned` (Rule #15 intent-
// at-source, two-layer defense-in-depth with the store-layer
// `vehicle.update()` rejection from J-R7.31.5).
// J-CAT-LIVE §3.5 — honour the central wizard lock (catalog-reference
// mode locks every page); fall back to the legacy signed-draft guard when
// no provider is present. Keeps the `isSigned` name the template binds to.
const injectedWizardLocked = inject<Ref<boolean> | null>('wizardLocked', null)
const isSigned = computed(
  () => injectedWizardLocked?.value ?? vehicle.signedAt != null,
)
const readOnlyCopyPrefix = computed(() =>
  vehicle.signedAt !== null ? 'signedReadOnly' : 'readOnly',
)

const {
  activeStageIdx,
  active: thermalBase,
  stageAuthored,
  patch: patchThermalShared,
} = usePerStageAuthoring<ThermalSpec>('thermal')

/**
 * J-R7.11.4 Phase E — Per-stage thermal authoring.
 *
 * @req SR-DSN-MULTISTAGE-THERMAL-001
 */

// R3.8.8 — Material picker options (mirror of the server's Literal).
// Keep the labels operator-friendly; each backs the same string the
// `ablationMaterial` field carries through to `RunRequest`.
const ABLATION_KEYS: ReadonlyArray<AblationMaterial> = [
  'carbon-carbon',
  'pica',
  'silica-phenolic',
  'cork',
]

const ABLATION_MATERIALS = computed(() =>
  ABLATION_KEYS.map((key) => ({
    key,
    label: tt(`thermalBody.matLabel.${key}`),
    hint: tt(`thermalBody.matHint.${key}`),
  })),
)

// J-R7.RULE94.BLANK Phase C (2026-06-07) — Operator-explicit thermal
// initialisation (Rule #94 condition #1). Pre-fix this was a
// watchEffect that silently wrote `buildDefaultThermal()` whenever
// the operator landed on the page with `thermal === null`. The
// operator's request ("لا اريد ان تظهر اي بيانات افتراضية نهائيا")
// rules that out. Empty-state button below ⇒ explicit click ⇒
// initialise.
function initializeThermal(): void {
  // J-R7.11.14 Finding #4 — signed-draft defense-in-depth (Rule #15).
  // Pre-fix, a signed draft's null thermal would trigger the bootstrap
  // and silently overwrite it with heuristic defaults — the store-
  // layer `vehicle.update()` guard (J-R7.31.5) would reject, but only
  // in DEV (console.warn). This explicit bail is the Vue-side layer.
  if (isSigned.value) return
  if (vehicle.draft.thermal !== null) return // idempotent
  // Rule #23 single source of truth — `buildDefaultThermal` (vehicle.ts)
  // builds the SAME spec `vehicleDraftFromSpec` (catalog clone) +
  // `useBaseline` (Sandbox baseline) seed, so the baseline matches the
  // live draft (no phantom thermal "modification" on an untouched clone
  // — Rule #34 / #36).
  vehicle.update({ thermal: buildDefaultThermal() })
}

function hasCatalogCloneLineage(): boolean {
  return (
    vehicle.draft.cloneSource != null ||
    vehicle.draft.physicsLineage?.kind === 'library-clone'
  )
}

function rescueMissingCatalogCloneThermal(): void {
  if (isSigned.value) return
  if (vehicle.draft.thermal !== null) return
  if (!hasCatalogCloneLineage()) return
  vehicle.update({ thermal: buildDefaultThermal() })
}

watch(
  () => [
    isSigned.value,
    vehicle.draft.thermal,
    vehicle.draft.cloneSource,
    vehicle.draft.physicsLineage?.kind,
  ],
  () => rescueMissingCatalogCloneThermal(),
  { immediate: true },
)

const t = thermalBase

const activeStageName = computed(() =>
  vehicle.draft.stages[activeStageIdx.value]?.name
  ?? tt('thermalBody.preview.stageFallback', {
    number: activeStageIdx.value + 1,
  }),
)
const activeThermalSource = computed<'rocket' | 'authored' | 'inherited'>(() => {
  if (vehicle.draft.stages.length < 2) return 'rocket'
  return stageAuthored.value[activeStageIdx.value] ? 'authored' : 'inherited'
})

const stageThermalSubLabels = computed(() =>
  vehicle.draft.stages.map((s) => {
    const sth = s.thermal as ThermalSpec | null | undefined
    if (!sth) return 'inherits rocket-level'
    return sth.enableAblation ? `${sth.ablationMaterial} · ${sth.tpsThicknessMm.toFixed(1)} mm` : 'no TPS'
  }),
)

// R3.8.8 — bounds enforcement that matches the server-side Pydantic
// constraints, so invalid values can't reach the wire (no cryptic 422).
function clampThickness(v: number): number {
  if (!Number.isFinite(v)) return 5.0
  return Math.min(50.0, Math.max(1.0, v))
}

// J-R7.11.14 — Rule #32 + Rule #14 bound-parity closure (Finding #2
// of the 2026-05-25 Page 1.8 deep inspection). Pre-fix the clamp
// admitted v=0.0005 which the tightened Pydantic `ge=0.001` now
// rejects. Both sides now enforce [0.001, 1.0].
function clampNoseRadius(v: number): number {
  if (!Number.isFinite(v) || v < 0.001) return 0.05
  return Math.min(1.0, Math.max(0.001, v))
}

function patch(p: Partial<ThermalSpec>): void {
  if (isSigned.value) return
  patchThermalShared(p)
}

const canContinue = computed(() => t.value !== null)
</script>

<template>
  <div v-if="t" class="space-y-12">
    <WizardPageHeader page="1.6" :title="tt('stage1.page18.title')">
      {{ tt('stage1.page18.subtitleLong') }}
      <!-- Rule #34: the soak/thermal preview is a design-time Forward-Euler
           estimate (APPROXIMATION_REGISTRY::thermal_preview, ±15%); the
           Stage-4 6-DOF coupled-thermal tick is authoritative. -->
      <EstimateBadge :label="tt('thermalBody.designTime')" :budget-pct="15" />
    </WizardPageHeader>

    <div
      v-if="isSigned"
      class="flex items-start gap-3 rounded-md border border-warning/35 bg-warning/[0.045] px-4 py-3 text-sm text-text-secondary"
      data-testid="thermal-readonly-notice"
      role="status"
      aria-live="polite"
    >
      <Lock :size="16" :stroke-width="1.8" class="mt-0.5 shrink-0 text-warning" />
      <div class="space-y-1">
        <div class="font-display text-sm font-medium text-text-primary">
          {{ tt(`thermalBody.${readOnlyCopyPrefix}Title`) }}
        </div>
        <p class="text-xs leading-relaxed text-text-muted">
          {{ tt(`thermalBody.${readOnlyCopyPrefix}Body`) }}
        </p>
      </div>
    </div>

    <StageTabPicker
      v-model="activeStageIdx"
      :stages="vehicle.draft.stages"
      :authored-flags="stageAuthored"
      :sub-labels="stageThermalSubLabels"
    />

    <!--
      J-R7.11.13c (2026-05-25) — Per-stage TPS WIP banner removed.
      Per-stage authoring (booster cork vs warhead carbon-carbon) now
      reaches the simulator end-to-end: StageOverrideSpec.thermal →
      StagePreset.thermal → distinct AblationModel per stage →
      Simulator::set_per_stage_ablation_models swap on separation.
      Closes MOCK_DEBT::wire-per-stage-tps-ui-followup. The
      StageTabPicker above signals multi-stage state on its own.

      Minor remaining caveat: per-stage `nose_radius_m` is carried on
      the wire + StagePreset.thermal dict but the C++ Sutton-Graves
      still consumes the rocket-level Simulator.nose_radius_m. Material
      + thickness ARE swapped per-stage (heat_of_ablation differs by
      ~5× between cork and carbon-carbon, dominant physics).
    -->

    <!--
      ── R3.8.8 — TPS Ablation toggle ────────────────────────
      End-to-end wired: this toggle reaches `RunRequest.enable_ablation`,
      which builds an `AblationModel` and attaches it to the simulator.
      The simulator integrates Sutton-Graves stagnation flux × dt into
      mass loss + nose recession + body-X CG shift each tick (proven by
      `test_ablation_toggle_e2e.py` + `SimulatorAblation.*` GTests).
    -->
    <section
      class="space-y-4"
      :class="isSigned ? 'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35' : ''"
      data-testid="thermal-readonly-surface"
    >
      <div class="flex items-baseline justify-between">
        <div class="text-2xs text-text-muted">{{ tt('thermalBody.sectionTitle') }}</div>
        <span
          v-if="t.enableAblation"
          class="text-2xs font-medium text-accent"
        >
          {{ tt('thermalBody.on') }}
        </span>
      </div>

      <label class="flex cursor-pointer items-start gap-3 text-sm">

          <input
            type="checkbox"
            data-testid="ablation-toggle"
            :checked="t.enableAblation"
            :disabled="isSigned"
            :aria-label="tt('thermalBody.ablationAria')"
            class="mt-0.5 h-3.5 w-3.5 cursor-pointer accent-accent disabled:cursor-not-allowed disabled:ring-1 disabled:ring-warning/50"
            @change="patch({ enableAblation: ($event.target as HTMLInputElement).checked })"
          />

        <span>
          <span class="font-display font-medium text-text-primary">
            {{ tt('thermalBody.enableTitle') }}
          </span>
          <span class="mt-0.5 block text-2xs leading-relaxed text-text-muted">
            <code class="font-mono text-2xs">AblationModel</code>
            {{ tt('thermalBody.enableDesc') }}
          </span>
        </span>
      </label>

      <div
        class="grid min-w-0 gap-4"
        :class="
          t.enableAblation
            ? 'lg:grid-cols-[minmax(0,1.35fr)_minmax(20rem,0.85fr)]'
            : 'grid-cols-1'
        "
        data-testid="tps-authoring-workbench"
      >
        <TpsNoseSectionVisualizer
          :thermal="t"
          :stage-name="activeStageName"
          :stage-number="activeStageIdx + 1"
          :source-kind="activeThermalSource"
          :frame-diameter-m="vehicle.draft.frame?.diameter_m ?? null"
        />

        <!-- Material + geometry picker (only when toggle is on) -->
        <div
          v-if="t.enableAblation"
          data-testid="ablation-config"
          class="space-y-4 rounded-md border border-line bg-graphite-surface/30 px-4 py-4"
        >
        <!--
          Material picker (A18 follow-up, Rule #31 cat 7 / WCAG 2.1 SC 4.1.2 —
          2026-06-02). Pre-fix, the native `<input type="radio" name="ablation-
          material">` elements formed an IMPLICIT radio group by sharing `name`
          but the container had no `role="radiogroup"` / `aria-labelledby` and
          the visible "TPS material" muted text was not programmatically linked
          to the group — assistive tech announced four independent radios
          without group context. Post-fix, the label carries an id, the
          container carries `role="radiogroup"` + `aria-labelledby` (mirrors
          the canonical Page11MissionClass / Page33Guidance / GraphicsSettings-
          Panel pattern, Rule #23 reuse).
        -->
        <div class="space-y-2">
          <div
            id="tps-material-label"
            class="text-2xs text-text-muted"
          >{{ tt('thermalBody.tpsMaterial') }}</div>
          <div
            class="grid grid-cols-1 gap-2 md:grid-cols-2"
            role="radiogroup"
            aria-labelledby="tps-material-label"
            data-testid="tps-material-radiogroup"
          >
            <label
              v-for="m in ABLATION_MATERIALS"
              :key="m.key"
              :data-testid="`material-${m.key}`"
              class="flex cursor-pointer items-start gap-2 rounded-md border px-3 py-2 text-sm shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.30)] transition-all duration-200"
              :class="
                t.ablationMaterial === m.key
                  ? 'border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.45),0_0_28px_rgba(79,184,214,0.22)]'
                  : 'border-line bg-gradient-to-b from-graphite-elevated/60 to-graphite-surface/20 hover:border-text-muted/60 hover:from-graphite-elevated/80 hover:to-graphite-surface/40'
              "
            >
              <input
                type="radio"
                :checked="t.ablationMaterial === m.key"
                :name="'ablation-material'"
                :disabled="isSigned"
                :aria-label="tt('thermalBody.materialAria', { label: m.label })"
                class="mt-1 h-3 w-3 cursor-pointer accent-accent disabled:cursor-not-allowed disabled:ring-1 disabled:ring-warning/50"
                @change="patch({ ablationMaterial: m.key })"
              />
              <span>
                <span class="font-display font-medium text-text-primary">
                  {{ m.label }}
                </span>
                <span class="mt-0.5 block text-2xs leading-relaxed text-text-muted">
                  {{ m.hint }}
                </span>
              </span>
            </label>
          </div>
        </div>

        <!-- TPS thickness + nose radius -->
        <div class="grid grid-cols-1 gap-6 xl:grid-cols-2">
          <div class="space-y-1.5">
            <label class="text-2xs text-text-muted" for="tps-thickness">
              {{ tt('thermalBody.thicknessLabel') }}
            </label>

              <div class="flex items-baseline gap-2">
                <input
                  id="tps-thickness"
                  data-testid="tps-thickness"
                  type="number"
                  min="1"
                  max="50"
                  step="0.5"
                  :value="t.tpsThicknessMm"
                  :disabled="isSigned"
                  :aria-label="tt('thermalBody.thicknessAria')"
                  class="w-full border-0 border-b border-line bg-transparent px-0 py-1 font-display text-base font-light tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
                  @input="
                    patch({
                      tpsThicknessMm: clampThickness(
                        parseFloat(($event.target as HTMLInputElement).value),
                      ),
                    })
                  "
                />
                <span class="text-2xs text-text-muted">mm</span>
              </div>

            <span class="block text-2xs leading-relaxed text-text-muted">
              {{ tt('thermalBody.thicknessHint') }}
            </span>
          </div>

          <div class="space-y-1.5">
            <label class="text-2xs text-text-muted" for="nose-radius">
              {{ tt('thermalBody.noseLabel') }}
            </label>

              <div class="flex items-baseline gap-2">
                <input
                  id="nose-radius"
                  data-testid="nose-radius"
                  type="number"
                  min="0.001"
                  max="1.0"
                  step="0.005"
                  :value="t.noseRadiusM"
                  :disabled="isSigned"
                  :aria-label="tt('thermalBody.noseAria')"
                  class="w-full border-0 border-b border-line bg-transparent px-0 py-1 font-display text-base font-light tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025]"
                  @input="
                    patch({
                      noseRadiusM: clampNoseRadius(
                        parseFloat(($event.target as HTMLInputElement).value),
                      ),
                    })
                  "
                />
                <span class="text-2xs text-text-muted">m</span>
              </div>

            <span class="block text-2xs leading-relaxed text-text-muted">
              {{ tt('thermalBody.noseHint') }}
            </span>
          </div>
        </div>
        </div>
      </div>
    </section>

    <WizardFooter :pages="WIZARD_PAGES" :can-continue="canContinue" />
  </div>

  <!--
    J-R7.RULE94.BLANK Phase C (2026-06-07) — Empty state for a blank
    draft. Pre-fix a watchEffect silently wrote `buildDefaultThermal()`
    (TPS material + thickness + nose geometry heuristics). The button
    below calls `initializeThermal()` which shares the same factory
    `buildDefaultThermal` (Rule #23) but EXPLICIT operator intent.
  -->
  <div v-else class="space-y-8" data-testid="thermal-empty-state">
    <WizardPageHeader page="1.6" :title="tt('stage1.page18.title')">
      {{ tt('stage1.page18.subtitle') }}
    </WizardPageHeader>
    <div
      class="rounded-lg border border-line bg-graphite-elevated/30 px-6 py-10 text-center"
    >
      <p class="text-sm text-text-secondary">
        {{ tt('thermalBody.emptyStateTitle') }}
      </p>
      <p class="mx-auto mt-2 max-w-md text-xs leading-relaxed text-text-muted">
        {{ tt('thermalBody.emptyStateBody') }}
      </p>
      <button
        type="button"
        class="mt-6 rounded-full bg-accent px-6 py-2.5 text-sm font-medium text-graphite-deeper shadow-[0_4px_24px_rgba(79,184,214,0.18)] transition-shadow duration-300 hover:shadow-[0_8px_36px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="isSigned"
        data-testid="thermal-init-button"
        @click="initializeThermal"
      >
        {{ tt('thermalBody.emptyStateCta') }}
      </button>
    </div>
    <WizardFooter :pages="WIZARD_PAGES" :can-continue="false" />
  </div>
</template>
