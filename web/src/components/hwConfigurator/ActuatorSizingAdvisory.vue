<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch, watchEffect } from "vue";
import { Activity, AlertTriangle, Gauge, Loader2 } from "lucide-vue-next";

import EstimateBadge from "@/components/composer/EstimateBadge.vue";
import {
  evaluateControlAuthorityForDraftSync,
  warmUpControlAuthority,
} from "@/composers/controlAuthority";
import { vehicleDraftToDesignSpec } from "@/composers/draftToDesignSpec";
import { getDefaultLaunchAngleDeg } from "@/composers/familyDesignProfile";
import {
  evaluateActuatorSizing,
  prepareActuatorSizingInput,
  verdictLabel,
  verdictTone,
} from "@/composers/actuatorSizing";
import type {
  ActuatorSizingFactIssue,
  ActuatorSizingResult,
  ReadyActuatorSizingInput,
} from "@/composers/actuatorSizing";
import { useI18n } from "@/i18n/useI18n";
import { useDesignFeedback } from "@/lib/wasm/useDesignFeedback";
import { useVehicleStore } from "@/stores/useVehicleStore";
import type { HardwareComponentV2 } from "@/types/hardwareConfiguration";
import type { AerodynamicsSpec } from "@/types/vehicle";

const props = defineProps<{
  component: HardwareComponentV2 | null;
  /** Explicit test/embedding input; omitted in Stage 6 to derive from vehicle. */
  hingeMomentNm?: number | null;
  upstreamMatches?: boolean;
  instanceId: string;
  catalogSnapshotSha256: string | null;
}>();

type AdvisoryState =
  | { status: "unavailable"; issues: ActuatorSizingFactIssue[] }
  | { status: "loading" }
  | {
      status: "ready";
      input: ReadyActuatorSizingInput;
      result: ActuatorSizingResult;
    }
  | { status: "error"; message: string };

const { t } = useI18n();
const derivedHingeMomentNm = ref<number | null>(null);

// Stage 6 invokes the C++ vehicle-demand path lazily only after a fin actuator
// is selected and this advisory is mounted. This keeps unrelated hardware
// workspaces from loading the design WASM module. An explicit hingeMomentNm
// bypasses the derivation for narrow embeddings and deterministic unit tests.
if (props.hingeMomentNm === undefined) {
  const vehicle = useVehicleStore();
  const designFeedback = useDesignFeedback();
  const controlAuthorityReady = ref(false);
  void warmUpControlAuthority().then(
    () => {
      controlAuthorityReady.value = true;
    },
    () => {
      controlAuthorityReady.value = false;
    },
  );

  watchEffect(() => {
    const spec = vehicleDraftToDesignSpec(vehicle.draft);
    if (!spec) {
      designFeedback.clear?.();
      derivedHingeMomentNm.value = null;
      return;
    }
    const launchAngle = getDefaultLaunchAngleDeg(vehicle.draft.family);
    const dragMultiplier =
      (vehicle.draft.aerodynamics as AerodynamicsSpec | null)?.caMultiplier ??
      1.0;
    designFeedback.update(spec, launchAngle, dragMultiplier);
  });

  watchEffect(() => {
    void controlAuthorityReady.value;
    if (props.upstreamMatches === false) {
      derivedHingeMomentNm.value = null;
      return;
    }
    const wetMass = vehicle.draft.massProperties?.wet.mass_kg ?? 0;
    const authority = evaluateControlAuthorityForDraftSync(
      vehicle.draft,
      designFeedback.ballistic.value?.max_q_pa ?? null,
      wetMass > 0 ? { mass_kg_override: wetMass } : {},
    );
    if (!authority) {
      derivedHingeMomentNm.value = null;
      return;
    }
    const magnitude = Math.abs(authority.hinge_moment_Nm);
    derivedHingeMomentNm.value =
      Number.isFinite(magnitude) && magnitude > 0 ? magnitude : null;
  });
}

const effectiveHingeMomentNm = computed(() =>
  props.hingeMomentNm === undefined
    ? derivedHingeMomentNm.value
    : props.hingeMomentNm,
);
const prepared = computed(() =>
  prepareActuatorSizingInput(props.component, {
    hinge_moment_Nm: effectiveHingeMomentNm.value,
  }),
);
const state = ref<AdvisoryState>({ status: "loading" });
let evaluationGeneration = 0;

watch(
  prepared,
  async (input) => {
    const generation = ++evaluationGeneration;
    if (input.status === "unavailable") {
      state.value = { status: "unavailable", issues: input.issues };
      return;
    }

    state.value = { status: "loading" };
    try {
      const result = await evaluateActuatorSizing(
        input.capability,
        input.options,
      );
      if (generation !== evaluationGeneration) return;
      state.value = result
        ? { status: "ready", input, result }
        : {
            status: "error",
            message: t("hardwareWorkspace.actuatorSizing.incompleteDispatch"),
          };
    } catch (error) {
      if (generation !== evaluationGeneration) return;
      state.value = {
        status: "error",
        message:
          error instanceof Error
            ? error.message
            : t("hardwareWorkspace.actuatorSizing.engineFailure"),
      };
    }
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  evaluationGeneration += 1;
});

const shortSnapshot = computed(() => {
  const hash = props.catalogSnapshotSha256?.trim();
  if (!hash) return t("hardwareWorkspace.actuatorSizing.notAvailable");
  if (hash.length <= 18) return hash;
  return `${hash.slice(0, 10)}…${hash.slice(-6)}`;
});

const sourcePath = computed(
  () =>
    props.component?.source_path ??
    t("hardwareWorkspace.actuatorSizing.notAvailable"),
);

const overallTone = computed(() => {
  if (state.value.status !== "ready") return "muted";
  return verdictTone(state.value.result.overall_verdict);
});

const overallLabel = computed(() => {
  if (state.value.status !== "ready") return "";
  const label = verdictLabel(state.value.result.overall_verdict);
  return t(`hardwareWorkspace.actuatorSizing.verdict.${label}`);
});

function formatScalar(value: number, decimals = 2): string {
  return Number.isFinite(value) ? value.toFixed(decimals) : "—";
}

function formatHeadroom(value: number): string {
  if (!Number.isFinite(value)) return "—";
  const percent = value * 100;
  return `${percent > 0 ? "+" : ""}${percent.toFixed(1)}%`;
}

function issueLabel(issue: ActuatorSizingFactIssue): string {
  return `${issue.fact} · ${t(`hardwareWorkspace.actuatorSizing.issue.${issue.reason}`)}`;
}
</script>

<template>
  <section
    class="sizing-advisory"
    :data-state="state.status"
    data-testid="actuator-sizing-advisory"
    :aria-labelledby="`actuator-sizing-title-${instanceId}`"
  >
    <header class="advisory-header">
      <div class="advisory-title-group">
        <span class="instrument-mark" aria-hidden="true">
          <Gauge :size="14" :stroke-width="1.7" />
        </span>
        <div>
          <p class="advisory-kicker">
            {{ t("hardwareWorkspace.actuatorSizing.kicker") }}
          </p>
          <h3 :id="`actuator-sizing-title-${instanceId}`">
            {{ t("hardwareWorkspace.actuatorSizing.title") }}
          </h3>
        </div>
      </div>
      <EstimateBadge
        :label="t('hardwareWorkspace.actuatorSizing.estimateLabel')"
        :budget-pct="25"
        :truth-source="
          t('hardwareWorkspace.actuatorSizing.estimateTruthSource')
        "
        :localized-title="t('hardwareWorkspace.actuatorSizing.estimateTitle')"
        :localized-aria-label="
          t('hardwareWorkspace.actuatorSizing.estimateAria')
        "
      />
    </header>

    <div class="provenance-strip" data-testid="actuator-sizing-provenance">
      <span>
        <b>{{ t("hardwareWorkspace.actuatorSizing.source") }}</b>
        <code :title="sourcePath">{{ sourcePath }}</code>
      </span>
      <span>
        <b>{{ t("hardwareWorkspace.actuatorSizing.snapshot") }}</b>
        <code :title="catalogSnapshotSha256 ?? undefined">{{
          shortSnapshot
        }}</code>
      </span>
      <span>
        <b>{{ t("hardwareWorkspace.actuatorSizing.validation") }}</b>
        <code>{{ component?.physical_validation_level ?? "—" }}</code>
      </span>
      <span>
        <b>{{ t("hardwareWorkspace.actuatorSizing.demand") }}</b>
        <code v-if="effectiveHingeMomentNm != null">
          {{ formatScalar(Math.abs(effectiveHingeMomentNm)) }} N·m ·
          {{ t("hardwareWorkspace.actuatorSizing.demandSource") }}
        </code>
        <code v-else>{{
          t("hardwareWorkspace.actuatorSizing.notAvailable")
        }}</code>
      </span>
      <span>
        <b>{{ t("hardwareWorkspace.actuatorSizing.policy") }}</b>
        <code>{{ t("hardwareWorkspace.actuatorSizing.policySource") }}</code>
      </span>
    </div>

    <div
      v-if="state.status === 'unavailable'"
      class="state-panel state-unavailable"
      data-testid="actuator-sizing-unavailable"
    >
      <AlertTriangle :size="15" :stroke-width="1.8" aria-hidden="true" />
      <div>
        <strong>{{ t("hardwareWorkspace.actuatorSizing.unavailable") }}</strong>
        <p>{{ t("hardwareWorkspace.actuatorSizing.unavailableBody") }}</p>
        <ul
          :aria-label="t('hardwareWorkspace.actuatorSizing.missingFactsAria')"
        >
          <li
            v-for="issue in state.issues"
            :key="`${issue.fact}-${issue.reason}`"
          >
            <code>{{ issueLabel(issue) }}</code>
          </li>
        </ul>
      </div>
    </div>

    <div
      v-else-if="state.status === 'loading'"
      class="state-panel state-loading"
      data-testid="actuator-sizing-loading"
      aria-live="polite"
    >
      <Loader2 :size="15" :stroke-width="1.8" aria-hidden="true" />
      <span>{{ t("hardwareWorkspace.actuatorSizing.loading") }}</span>
    </div>

    <div
      v-else-if="state.status === 'error'"
      class="state-panel state-error"
      data-testid="actuator-sizing-error"
      role="alert"
    >
      <AlertTriangle :size="15" :stroke-width="1.8" aria-hidden="true" />
      <div>
        <strong>{{
          t("hardwareWorkspace.actuatorSizing.engineUnavailable")
        }}</strong>
        <p>{{ state.message }}</p>
      </div>
    </div>

    <div v-else class="result-panel" data-testid="actuator-sizing-result">
      <div class="verdict-line" :class="`tone-${overallTone}`">
        <span class="verdict-signal" aria-hidden="true" />
        <div>
          <small>{{ t("hardwareWorkspace.actuatorSizing.overall") }}</small>
          <strong data-testid="actuator-sizing-verdict">{{
            overallLabel
          }}</strong>
        </div>
        <Activity :size="16" :stroke-width="1.6" aria-hidden="true" />
      </div>

      <dl class="metric-ledger">
        <div>
          <dt>{{ t("hardwareWorkspace.actuatorSizing.torque") }}</dt>
          <dd>
            <span
              >{{
                formatScalar(state.input.capability.torque_max_Nm)
              }}
              N·m</span
            >
            <small
              >{{ t("hardwareWorkspace.actuatorSizing.required") }}
              {{ formatScalar(state.result.required_torque_Nm) }} ·
              {{ t("hardwareWorkspace.actuatorSizing.margin") }}
              {{ formatHeadroom(state.result.torque_margin) }}</small
            >
          </dd>
        </div>
        <div>
          <dt>{{ t("hardwareWorkspace.actuatorSizing.rate") }}</dt>
          <dd>
            <span
              >{{
                formatScalar(state.input.capability.rate_max_dps, 1)
              }}
              °/s</span
            >
            <small
              >{{ t("hardwareWorkspace.actuatorSizing.required") }}
              {{ formatScalar(state.result.required_rate_dps, 1) }} ·
              {{ t("hardwareWorkspace.actuatorSizing.margin") }}
              {{ formatHeadroom(state.result.rate_margin) }}</small
            >
          </dd>
        </div>
        <div>
          <dt>{{ t("hardwareWorkspace.actuatorSizing.bandwidth") }}</dt>
          <dd>
            <span
              >{{ formatScalar(state.result.actuator_bandwidth_hz) }} Hz</span
            >
            <small
              >{{ t("hardwareWorkspace.actuatorSizing.required") }}
              {{ formatScalar(state.result.required_bandwidth_hz) }} ·
              {{ t("hardwareWorkspace.actuatorSizing.margin") }}
              {{ formatHeadroom(state.result.bandwidth_margin) }}</small
            >
          </dd>
        </div>
      </dl>
    </div>

    <p class="advisory-disclosure">
      {{ t("hardwareWorkspace.actuatorSizing.advisory") }}
    </p>
  </section>
</template>

<style scoped>
.sizing-advisory {
  --sizing-amber: var(--bench-amber, #e6af57);
  --sizing-cyan: var(--bench-cyan, #6ecad6);
  --sizing-green: var(--bench-green, #6fc99a);
  --sizing-red: var(--bench-red, #ec7171);
  margin-block: 0.9rem;
  min-width: 0;
  max-width: 100%;
  border: 1px solid var(--bench-line, #26313a);
  border-inline-start: 3px solid var(--sizing-amber);
  background: #080d11;
  box-shadow: inset 0 1px rgb(255 255 255 / 0.025);
}

.advisory-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.6rem;
  padding: 0.7rem;
}

.advisory-title-group {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 0.55rem;
}

.instrument-mark {
  display: grid;
  width: 1.75rem;
  height: 1.75rem;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid color-mix(in srgb, var(--sizing-amber) 45%, transparent);
  color: var(--sizing-amber);
  background: color-mix(in srgb, var(--sizing-amber) 7%, transparent);
}

.advisory-kicker {
  margin: 0 0 0.16rem;
  color: var(--sizing-amber);
  font:
    600 0.49rem/1.15 "JetBrains Mono",
    ui-monospace,
    monospace;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.advisory-header h3 {
  margin: 0;
  color: var(--color-text-primary, #edf2f4);
  font-size: 0.69rem;
  letter-spacing: 0.015em;
  text-transform: none;
}

.provenance-strip {
  display: grid;
  gap: 1px;
  border-block: 1px solid var(--bench-line, #26313a);
  background: var(--bench-line, #26313a);
}

.provenance-strip > span {
  display: grid;
  grid-template-columns: 4.3rem minmax(0, 1fr);
  gap: 0.4rem;
  min-width: 0;
  padding: 0.37rem 0.55rem;
  background: #0a1116;
  font-size: 0.52rem;
}

.provenance-strip b {
  color: var(--color-text-muted, #8f98a6);
  font-weight: 500;
  text-transform: uppercase;
}

.provenance-strip code {
  overflow: hidden;
  color: var(--sizing-cyan);
  font-size: 0.51rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.state-panel {
  display: flex;
  align-items: flex-start;
  gap: 0.55rem;
  margin: 0.65rem;
  padding: 0.65rem;
  border: 1px solid currentColor;
  font-size: 0.59rem;
  line-height: 1.45;
}

.state-panel strong {
  display: block;
  margin-bottom: 0.2rem;
  font:
    650 0.62rem/1.2 "JetBrains Mono",
    ui-monospace,
    monospace;
  text-transform: uppercase;
}

.state-panel p {
  margin: 0;
  color: var(--color-text-secondary, #b9c1c9);
}

.state-panel ul {
  display: flex;
  flex-wrap: wrap;
  gap: 0.28rem;
  margin: 0.52rem 0 0;
  padding: 0;
  list-style: none;
}

.state-panel li {
  padding: 0.2rem 0.32rem;
  border: 1px solid color-mix(in srgb, currentColor 30%, transparent);
  background: color-mix(in srgb, currentColor 5%, transparent);
}

.state-panel code {
  color: inherit;
  font-size: 0.49rem;
}

.state-unavailable {
  color: var(--sizing-amber);
}

.state-error {
  color: var(--sizing-red);
}

.state-loading {
  align-items: center;
  color: var(--sizing-cyan);
}

.state-loading svg {
  animation: sizing-spin 1s linear infinite;
}

.result-panel {
  padding: 0.65rem;
}

.verdict-line {
  display: grid;
  grid-template-columns: auto 1fr auto;
  align-items: center;
  gap: 0.5rem;
  padding: 0.52rem 0.58rem;
  border: 1px solid currentColor;
  background: color-mix(in srgb, currentColor 5%, transparent);
}

.verdict-line small,
.verdict-line strong {
  display: block;
}

.verdict-line > div {
  min-width: 0;
}

.verdict-line small {
  margin-bottom: 0.1rem;
  color: var(--color-text-muted, #8f98a6);
  font:
    500 0.48rem/1.1 "JetBrains Mono",
    ui-monospace,
    monospace;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.verdict-line strong {
  font:
    700 0.72rem/1 "JetBrains Mono",
    ui-monospace,
    monospace;
  letter-spacing: 0.11em;
  text-transform: uppercase;
  overflow-wrap: anywhere;
}

.verdict-signal {
  width: 0.46rem;
  height: 0.46rem;
  background: currentColor;
  box-shadow: 0 0 0 3px color-mix(in srgb, currentColor 14%, transparent);
}

.tone-success {
  color: var(--sizing-green);
}
.tone-warning {
  color: var(--sizing-amber);
}
.tone-danger {
  color: var(--sizing-red);
}
.tone-muted {
  color: var(--color-text-muted, #8f98a6);
}

.metric-ledger {
  margin: 0;
  border-inline: 1px solid var(--bench-line, #26313a);
}

.metric-ledger > div {
  display: grid;
  grid-template-columns: 4.3rem minmax(0, 1fr);
  align-items: center;
  min-height: 2.55rem;
  border-bottom: 1px solid var(--bench-line, #26313a);
}

.metric-ledger dt {
  padding-inline: 0.55rem;
  color: var(--color-text-muted, #8f98a6);
  font:
    600 0.5rem/1.2 "JetBrains Mono",
    ui-monospace,
    monospace;
  letter-spacing: 0.07em;
  text-transform: uppercase;
}

.metric-ledger dd {
  min-width: 0;
  margin: 0;
  padding: 0.38rem 0.5rem;
  border-inline-start: 1px solid var(--bench-line, #26313a);
}

.metric-ledger dd span,
.metric-ledger dd small {
  display: block;
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-variant-numeric: tabular-nums;
}

.metric-ledger dd span {
  color: var(--color-text-primary, #edf2f4);
  font-size: 0.61rem;
}

.metric-ledger dd small {
  overflow: hidden;
  margin-top: 0.14rem;
  color: var(--color-text-muted, #8f98a6);
  font-size: 0.47rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.advisory-disclosure {
  margin: 0;
  padding: 0.55rem 0.65rem;
  border-top: 1px solid var(--bench-line, #26313a);
  color: var(--color-text-muted, #8f98a6);
  font-size: 0.52rem;
  line-height: 1.5;
}

@keyframes sizing-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .state-loading svg {
    animation: none;
  }
}
</style>
