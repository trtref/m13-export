<script setup lang="ts">
/**
 * Stage 3 — logical discrete-command design.
 *
 * Vehicle Design contributes stage topology only. GNC owns the separation
 * condition bank, its deterministic one-shot sequence, and the following
 * ignition offset exercised by the design simulation. Physical output binding
 * remains downstream and is intentionally absent from this surface.
 *
 * @req Rule #9 Rule #16 Rule #36 Rule #82 Rule #88 Rule #94 Rule #99 Rule #120
 */
import { computed, watch } from "vue";
import {
  ArrowRight,
  Clock3,
  GitBranch,
  RefreshCcw,
  ShieldCheck,
} from "lucide-vue-next";

import {
  deriveGncDiscreteCommands,
  gncDiscreteCommandsAreUninitialized,
  initializeGncDiscreteCommands,
} from "@/composers/gncDiscreteCommands";
import { t } from "@/i18n/useI18n";
import { useGncStore } from "@/stores/useGncStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import type {
  GncDiscreteSeparationTrigger,
  GncSeparationCommandSequence,
  GncSeparationConditionSet,
  GncStageTransitionCommand,
} from "@/types/gnc";

const props = withDefaults(
  defineProps<{
    active?: boolean;
    readOnly?: boolean;
  }>(),
  { active: false, readOnly: false },
);

type NumericConditionKey =
  | "dynamicPressureBelowPa"
  | "elapsedTimeAtLeastS"
  | "verticalVelocityBelowMS";
type SequenceKey = keyof GncSeparationCommandSequence;

const triggerOptions: readonly GncDiscreteSeparationTrigger[] = [
  "condition_set",
  "burnout",
  "manual",
];
const numericConditionKeys: readonly NumericConditionKey[] = [
  "dynamicPressureBelowPa",
  "elapsedTimeAtLeastS",
  "verticalVelocityBelowMS",
];
const sequenceKeys: readonly SequenceKey[] = [
  "stopControlToBeltS",
  "beltToPushS",
  "pushToSeparationS",
];

const gnc = useGncStore();
const vehicle = useVehicleStore();
const isReadOnly = computed<boolean>(
  () => props.readOnly || gnc.isAuthoringLocked,
);
const commands = computed(() => gnc.draft.discreteCommands);
const expectedCommands = computed(() =>
  deriveGncDiscreteCommands(vehicle.draft),
);
const stageCount = computed(() => vehicle.draft.stages.length);

const topologyDrift = computed<boolean>(() => {
  const current = commands.value;
  const expected = expectedCommands.value;
  if (current === null) return false;
  if (current.schemaVersion !== expected.schemaVersion) return true;
  if (!Array.isArray(current.transitions)) return true;
  if (current.transitions.length !== expected.transitions.length) return true;
  return current.transitions.some(
    (transition, index) => transition.stageNumber !== index + 1,
  );
});

const transitionCountLabel = computed<string>(() =>
  t("gncDiscreteCommandsCard.boundaryCount", {
    count: commands.value?.transitions.length ?? 0,
  }),
);

function initializeFromTopology(): void {
  if (
    isReadOnly.value ||
    !gncDiscreteCommandsAreUninitialized(
      gnc.draft.discreteCommands,
      vehicle.draft,
    )
  ) {
    return;
  }
  gnc.update({
    discreteCommands: initializeGncDiscreteCommands(
      gnc.draft.discreteCommands,
      vehicle.draft,
    ),
  });
}

watch(
  () => [props.active, isReadOnly.value] as const,
  ([active, readOnly]) => {
    if (active && !readOnly) initializeFromTopology();
  },
  { immediate: true },
);

function resyncFromVehicleTopology(): void {
  if (isReadOnly.value) return;
  gnc.update({
    discreteCommands: deriveGncDiscreteCommands(vehicle.draft),
  });
}

function defaultTransition(index: number): GncStageTransitionCommand | null {
  return expectedCommands.value.transitions[index] ?? null;
}

function updateTransition(
  index: number,
  patch: Partial<GncStageTransitionCommand>,
): void {
  if (isReadOnly.value) return;
  const current = commands.value;
  if (current === null || !current.transitions[index]) return;
  gnc.update({
    discreteCommands: {
      ...current,
      transitions: current.transitions.map((transition, transitionIndex) =>
        transitionIndex === index
          ? { ...transition, ...patch }
          : { ...transition },
      ),
    },
  });
}

function selectTrigger(
  index: number,
  trigger: GncDiscreteSeparationTrigger,
): void {
  if (isReadOnly.value) return;
  const current = commands.value?.transitions[index];
  const defaults = defaultTransition(index);
  if (!current || !defaults) return;

  if (trigger === "manual") {
    updateTransition(index, {
      separationTrigger: trigger,
      conditions: null,
      sequence: null,
    });
    return;
  }

  updateTransition(index, {
    separationTrigger: trigger,
    conditions:
      trigger === "condition_set"
        ? current.conditions ?? defaults.conditions
        : null,
    sequence: current.sequence ?? defaults.sequence,
  });
}

function patchConditions(
  index: number,
  patch: Partial<GncSeparationConditionSet>,
): void {
  if (isReadOnly.value) return;
  const current = commands.value?.transitions[index];
  if (!current?.conditions) return;
  updateTransition(index, {
    conditions: { ...current.conditions, ...patch },
  });
}

function patchSequence(
  index: number,
  patch: Partial<GncSeparationCommandSequence>,
): void {
  if (isReadOnly.value) return;
  const current = commands.value?.transitions[index];
  if (!current?.sequence) return;
  updateTransition(index, {
    sequence: { ...current.sequence, ...patch },
  });
}

function finiteInputValue(event: Event): number | null {
  const input = event.currentTarget as HTMLInputElement;
  return Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : null;
}

function updateMinimumElapsed(index: number, event: Event): void {
  const value = finiteInputValue(event);
  if (value === null) return;
  patchConditions(index, { minimumStageElapsedS: value });
}

function updateConditionValue(
  index: number,
  key: NumericConditionKey,
  event: Event,
): void {
  const value = finiteInputValue(event);
  if (value === null) return;
  patchConditions(index, { [key]: value });
}

function toggleNumericCondition(index: number, key: NumericConditionKey): void {
  if (isReadOnly.value) return;
  const current = commands.value?.transitions[index];
  const defaults = defaultTransition(index)?.conditions;
  if (!current?.conditions || !defaults) return;
  patchConditions(index, {
    [key]: current.conditions[key] === null ? defaults[key] : null,
  });
}

function toggleBurnoutCondition(index: number): void {
  if (isReadOnly.value) return;
  const current = commands.value?.transitions[index]?.conditions;
  if (!current) return;
  patchConditions(index, { burnoutEnabled: !current.burnoutEnabled });
}

function updateSequenceDelay(
  index: number,
  key: SequenceKey,
  event: Event,
): void {
  const value = finiteInputValue(event);
  if (value === null) return;
  patchSequence(index, { [key]: value });
}

function updateIgnitionDelay(index: number, event: Event): void {
  if (isReadOnly.value) return;
  const value = finiteInputValue(event);
  if (value === null) return;
  updateTransition(index, { ignitionDelayS: value });
}

function stageName(stageNumber: number): string {
  const name = vehicle.draft.stages[stageNumber - 1]?.name?.trim();
  return name || t("gncDiscreteCommandsCard.stageFallback", { stageNumber });
}

function triggerLabel(trigger: GncDiscreteSeparationTrigger): string {
  return t(`gncDiscreteCommandsCard.trigger.${trigger}`);
}

function enabledConditionCount(
  conditions: GncSeparationConditionSet | null,
): number {
  if (!conditions) return 0;
  return (
    numericConditionKeys.filter((key) => conditions[key] !== null).length +
    (conditions.burnoutEnabled ? 1 : 0)
  );
}

function triggerSummary(command: GncStageTransitionCommand): string {
  if (command.separationTrigger === "condition_set") {
    return t("gncDiscreteCommandsCard.conditionSummary", {
      count: enabledConditionCount(command.conditions),
    });
  }
  return triggerLabel(command.separationTrigger);
}

function ignitionSemantic(delayS: number): string {
  if (delayS < 0) return t("gncDiscreteCommandsCard.delayOverlap");
  if (delayS > 0) return t("gncDiscreteCommandsCard.delayCoast");
  return t("gncDiscreteCommandsCard.delayImmediate");
}

function conditionLabel(key: NumericConditionKey): string {
  return t(`gncDiscreteCommandsCard.condition.${key}.label`);
}

function conditionUnit(key: NumericConditionKey): string {
  return t(`gncDiscreteCommandsCard.condition.${key}.unit`);
}

function conditionOperator(key: NumericConditionKey): string {
  return key === "elapsedTimeAtLeastS" ? "≥" : "<";
}

function conditionMin(key: NumericConditionKey): number {
  if (key === "elapsedTimeAtLeastS") return 0.000001;
  if (key === "verticalVelocityBelowMS") return -20_000;
  return 0;
}

function conditionMax(key: NumericConditionKey): number {
  if (key === "elapsedTimeAtLeastS") return 86_400;
  if (key === "verticalVelocityBelowMS") return 20_000;
  return 10_000_000;
}

function minimumElapsedInvalid(conditions: GncSeparationConditionSet): boolean {
  return (
    !Number.isFinite(conditions.minimumStageElapsedS) ||
    conditions.minimumStageElapsedS < 0 ||
    conditions.minimumStageElapsedS > 600
  );
}

function noEnabledCondition(conditions: GncSeparationConditionSet): boolean {
  return enabledConditionCount(conditions) === 0;
}

function conditionValueInvalid(
  key: NumericConditionKey,
  value: number | null,
): boolean {
  if (value === null) return false;
  if (!Number.isFinite(value)) return true;
  if (key === "dynamicPressureBelowPa") return value < 0 || value > 10_000_000;
  if (key === "elapsedTimeAtLeastS") return value <= 0 || value > 86_400;
  return value < -20_000 || value > 20_000;
}

function sequenceDelayInvalid(value: number): boolean {
  return !Number.isFinite(value) || value < 0 || value > 60;
}

function hasInvalidConditionValues(
  conditions: GncSeparationConditionSet,
): boolean {
  return numericConditionKeys.some((key) =>
    conditionValueInvalid(key, conditions[key]),
  );
}

function hasInvalidSequence(
  sequence: GncSeparationCommandSequence,
): boolean {
  return sequenceKeys.some((key) => sequenceDelayInvalid(sequence[key]));
}

function ignitionDelayInvalid(command: GncStageTransitionCommand): boolean {
  return (
    !Number.isFinite(command.ignitionDelayS) ||
    command.ignitionDelayS < -30 ||
    command.ignitionDelayS > 600
  );
}
</script>

<template>
  <section
    class="discrete-card relative py-4"
    :class="props.active ? 'ps-3' : 'ps-0'"
    data-section="discrete-commands"
    data-rule94-surface="gnc-discrete-commands"
  >
    <span
      v-if="props.active"
      class="absolute bottom-4 start-0 top-4 w-px bg-accent"
      aria-hidden="true"
    />

    <header class="flex items-start justify-between gap-4">
      <div>
        <p class="technical-eyebrow text-accent">
          {{ t("gncDiscreteCommandsCard.eyebrow") }}
        </p>
        <h3 class="mt-1 font-display text-sm font-medium text-text-primary">
          {{ t("gncDiscreteCommandsCard.title") }}
        </h3>
        <p class="mt-1 max-w-xl text-2xs leading-relaxed text-text-tertiary">
          {{ t("gncDiscreteCommandsCard.lead") }}
        </p>
      </div>
      <div class="shrink-0 text-end">
        <span class="font-mono text-xs text-text-secondary">
          {{ transitionCountLabel }}
        </span>
        <p class="mt-1 text-3xs text-success">
          {{ t("gncDiscreteCommandsCard.simulationConsumer") }}
        </p>
      </div>
    </header>

    <div class="authority-strip mt-4" role="note">
      <div class="authority-step">
        <span class="authority-index">01</span>
        <div>
          <strong>{{ t("gncDiscreteCommandsCard.authorityVehicleTitle") }}</strong>
          <p>{{ t("gncDiscreteCommandsCard.authorityVehicleBody") }}</p>
        </div>
      </div>
      <ArrowRight class="authority-arrow" :size="14" aria-hidden="true" />
      <div class="authority-step authority-step--active">
        <span class="authority-index">02</span>
        <div>
          <strong>{{ t("gncDiscreteCommandsCard.authorityGncTitle") }}</strong>
          <p>{{ t("gncDiscreteCommandsCard.authorityGncBody") }}</p>
        </div>
      </div>
      <ArrowRight class="authority-arrow" :size="14" aria-hidden="true" />
      <div class="authority-step">
        <span class="authority-index">03</span>
        <div>
          <strong>{{ t("gncDiscreteCommandsCard.authorityReleaseTitle") }}</strong>
          <p>{{ t("gncDiscreteCommandsCard.authorityReleaseBody") }}</p>
        </div>
      </div>
    </div>

    <div class="mt-4 flex items-center justify-between gap-3 border-y border-line/70 py-2.5">
      <div class="flex min-w-0 items-center gap-2">
        <ShieldCheck :size="14" class="shrink-0 text-success" aria-hidden="true" />
        <p class="truncate text-3xs text-text-secondary">
          {{ t("gncDiscreteCommandsCard.vehicleTopology", { count: stageCount }) }}
        </p>
      </div>
      <button
        type="button"
        class="inline-flex shrink-0 items-center gap-1.5 border border-line px-2.5 py-1.5 text-3xs text-text-secondary transition-colors enabled:hover:border-accent enabled:hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="isReadOnly"
        :title="
          isReadOnly
            ? t('gncDiscreteCommandsCard.readOnly')
            : t('gncDiscreteCommandsCard.resyncHelp')
        "
        data-action="resync-discrete-commands"
        @click="resyncFromVehicleTopology"
      >
        <RefreshCcw :size="12" aria-hidden="true" />
        {{ t("gncDiscreteCommandsCard.resync") }}
      </button>
    </div>

    <div
      v-if="topologyDrift"
      class="mt-3 border-s-2 border-warning bg-warning/[0.06] px-3 py-2.5"
      role="alert"
      data-state="topology-drift"
    >
      <p class="text-xs font-medium text-warning">
        {{ t("gncDiscreteCommandsCard.topologyDriftTitle") }}
      </p>
      <p class="mt-1 text-3xs leading-relaxed text-text-secondary">
        {{ t("gncDiscreteCommandsCard.topologyDriftBody") }}
      </p>
    </div>

    <div
      v-if="commands === null"
      class="mt-5 border-y border-line/70 py-8 text-center"
      data-state="not-configured"
    >
      <GitBranch :size="22" class="mx-auto text-text-muted" aria-hidden="true" />
      <p class="mt-3 text-xs font-medium text-text-primary">
        {{ t("gncDiscreteCommandsCard.notConfiguredTitle") }}
      </p>
      <p class="mx-auto mt-1 max-w-sm text-2xs leading-relaxed text-text-tertiary">
        {{ t("gncDiscreteCommandsCard.notConfiguredBody") }}
      </p>
    </div>

    <div
      v-else-if="commands.transitions.length === 0"
      class="mt-5 border-y border-line/70 py-8 text-center"
      data-state="single-stage"
    >
      <GitBranch :size="22" class="mx-auto text-success" aria-hidden="true" />
      <p class="mt-3 text-xs font-medium text-text-primary">
        {{ t("gncDiscreteCommandsCard.singleStageTitle") }}
      </p>
      <p class="mx-auto mt-1 max-w-sm text-2xs leading-relaxed text-text-tertiary">
        {{ t("gncDiscreteCommandsCard.singleStageBody") }}
      </p>
    </div>

    <div v-else class="mt-4 divide-y divide-line/70">
      <article
        v-for="(command, index) in commands.transitions"
        :key="command.stageNumber"
        class="boundary-editor py-4"
        :data-boundary="command.stageNumber"
      >
        <header class="flex items-center justify-between gap-3">
          <div>
            <p class="technical-eyebrow text-accent">
              {{ t("gncDiscreteCommandsCard.boundary", { number: command.stageNumber }) }}
            </p>
            <h4 class="mt-1 text-xs font-medium text-text-primary">
              {{ stageName(command.stageNumber) }}
              <span class="mx-1 text-text-muted">→</span>
              {{ stageName(command.stageNumber + 1) }}
            </h4>
          </div>
          <span class="font-mono text-3xs text-text-tertiary">
            {{ triggerSummary(command) }}
          </span>
        </header>

        <div
          class="causal-pipeline mt-3"
          :aria-label="t('gncDiscreteCommandsCard.flowAria', { number: command.stageNumber })"
        >
          <div class="pipeline-node pipeline-node--gate">
            <span class="pipeline-kicker">
              {{
                command.separationTrigger === "condition_set"
                  ? t("gncDiscreteCommandsCard.pipeline.inhibit")
                  : t("gncDiscreteCommandsCard.pipeline.trigger")
              }}
            </span>
            <strong v-if="command.separationTrigger === 'condition_set'">
              t ≥ {{ command.conditions?.minimumStageElapsedS ?? "—" }} s
            </strong>
            <strong v-else>{{ triggerLabel(command.separationTrigger) }}</strong>
          </div>
          <ArrowRight class="pipeline-arrow" :size="14" aria-hidden="true" />

          <div class="pipeline-node pipeline-node--logic">
            <span class="pipeline-kicker">
              {{ t("gncDiscreteCommandsCard.pipeline.logic") }}
            </span>
            <strong v-if="command.separationTrigger === 'condition_set'">
              {{
                t("gncDiscreteCommandsCard.pipeline.anyActive", {
                  count: enabledConditionCount(command.conditions),
                })
              }}
            </strong>
            <strong v-else-if="command.separationTrigger === 'burnout'">
              {{ t("gncDiscreteCommandsCard.pipeline.burnoutFact") }}
            </strong>
            <strong v-else>{{ t("gncDiscreteCommandsCard.pipeline.operatorFact") }}</strong>
          </div>
          <ArrowRight class="pipeline-arrow" :size="14" aria-hidden="true" />

          <div class="pipeline-node pipeline-node--sequence">
            <span class="pipeline-kicker">
              {{ t("gncDiscreteCommandsCard.pipeline.sequence") }}
            </span>
            <div v-if="command.sequence" class="sequence-trace">
              <span>{{ t("gncDiscreteCommandsCard.sequence.stopControl") }}</span>
              <b>+{{ command.sequence.stopControlToBeltS }}s</b>
              <span>{{ t("gncDiscreteCommandsCard.sequence.belt") }}</span>
              <b>+{{ command.sequence.beltToPushS }}s</b>
              <span>{{ t("gncDiscreteCommandsCard.sequence.push") }}</span>
              <b>+{{ command.sequence.pushToSeparationS }}s</b>
              <span>{{ t("gncDiscreteCommandsCard.sequence.separate") }}</span>
            </div>
            <strong v-else>{{ t("gncDiscreteCommandsCard.pipeline.noAutomaticSequence") }}</strong>
          </div>
          <ArrowRight class="pipeline-arrow" :size="14" aria-hidden="true" />

          <div class="pipeline-node pipeline-node--ignition">
            <span class="pipeline-kicker">
              {{ t("gncDiscreteCommandsCard.pipeline.nextIgnition") }}
            </span>
            <strong>{{ command.ignitionDelayS >= 0 ? "+" : "" }}{{ command.ignitionDelayS }} s</strong>
          </div>
        </div>

        <fieldset class="mt-4">
          <legend class="technical-label">
            {{ t("gncDiscreteCommandsCard.triggerLabel") }}
          </legend>
          <div class="mt-2 grid grid-cols-3 border border-line" role="radiogroup">
            <button
              v-for="trigger in triggerOptions"
              :key="trigger"
              type="button"
              class="trigger-option border-e border-line px-2 py-2 text-3xs text-text-secondary transition-colors last:border-e-0 enabled:hover:text-accent"
              :class="command.separationTrigger === trigger ? 'trigger-option--selected' : ''"
              :disabled="isReadOnly"
              role="radio"
              :aria-checked="command.separationTrigger === trigger"
              @click="selectTrigger(index, trigger)"
            >
              {{ triggerLabel(trigger) }}
            </button>
          </div>
        </fieldset>

        <section
          v-if="command.separationTrigger === 'condition_set'"
          class="logic-editor mt-4"
          :aria-label="t('gncDiscreteCommandsCard.conditionsTitle')"
        >
          <header class="flex items-start justify-between gap-3">
            <div>
              <h5 class="text-xs font-medium text-text-primary">
                {{ t("gncDiscreteCommandsCard.conditionsTitle") }}
              </h5>
              <p class="mt-1 text-3xs leading-relaxed text-text-tertiary">
                {{ t("gncDiscreteCommandsCard.conditionsHelp") }}
              </p>
            </div>
            <span class="logic-badge">ANY / OR</span>
          </header>

          <div v-if="command.conditions" class="mt-3">
            <label class="inhibit-row">
              <span>
                <strong>{{ t("gncDiscreteCommandsCard.minimumElapsed") }}</strong>
                <small>{{ t("gncDiscreteCommandsCard.minimumElapsedHelp") }}</small>
              </span>
              <div class="number-field number-field--compact">
                <input
                  type="number"
                  :value="command.conditions.minimumStageElapsedS"
                  min="0"
                  max="600"
                  step="0.01"
                  inputmode="decimal"
                  :readonly="isReadOnly"
                  :aria-invalid="minimumElapsedInvalid(command.conditions)"
                  @input="updateMinimumElapsed(index, $event)"
                />
                <span>s</span>
              </div>
            </label>
            <p
              v-if="minimumElapsedInvalid(command.conditions)"
              class="mt-1 text-3xs text-danger"
            >
              {{ t("gncDiscreteCommandsCard.minimumElapsedInvalid") }}
            </p>

            <div class="or-divider" aria-hidden="true">
              <span>OR</span>
            </div>

            <div class="condition-bank">
              <div
                v-for="key in numericConditionKeys"
                :key="key"
                class="condition-row"
                :class="command.conditions[key] !== null ? 'condition-row--enabled' : ''"
              >
                <button
                  type="button"
                  class="condition-toggle"
                  :class="command.conditions[key] !== null ? 'condition-toggle--enabled' : ''"
                  :disabled="isReadOnly"
                  role="checkbox"
                  :aria-checked="command.conditions[key] !== null"
                  :aria-label="conditionLabel(key)"
                  @click="toggleNumericCondition(index, key)"
                >
                  <span aria-hidden="true" />
                </button>
                <div class="min-w-0">
                  <p class="text-2xs text-text-secondary">{{ conditionLabel(key) }}</p>
                  <p class="mt-0.5 text-3xs text-text-muted">
                    {{
                      command.conditions[key] === null
                        ? t("gncDiscreteCommandsCard.disabled")
                        : t("gncDiscreteCommandsCard.enabledInOr")
                    }}
                  </p>
                </div>
                <span class="condition-operator">{{ conditionOperator(key) }}</span>
                <div
                  v-if="command.conditions[key] !== null"
                  class="number-field number-field--condition"
                >
                  <input
                    type="number"
                    :value="command.conditions[key]"
                    :min="conditionMin(key)"
                    :max="conditionMax(key)"
                    :step="key === 'verticalVelocityBelowMS' ? 0.1 : 1"
                    inputmode="decimal"
                    :readonly="isReadOnly"
                    :aria-invalid="conditionValueInvalid(key, command.conditions[key])"
                    @input="updateConditionValue(index, key, $event)"
                  />
                  <span>{{ conditionUnit(key) }}</span>
                </div>
                <span v-else class="condition-off">—</span>
              </div>

              <div
                class="condition-row"
                :class="command.conditions.burnoutEnabled ? 'condition-row--enabled' : ''"
              >
                <button
                  type="button"
                  class="condition-toggle"
                  :class="command.conditions.burnoutEnabled ? 'condition-toggle--enabled' : ''"
                  :disabled="isReadOnly"
                  role="checkbox"
                  :aria-checked="command.conditions.burnoutEnabled"
                  :aria-label="t('gncDiscreteCommandsCard.condition.burnout.label')"
                  @click="toggleBurnoutCondition(index)"
                >
                  <span aria-hidden="true" />
                </button>
                <div class="min-w-0">
                  <p class="text-2xs text-text-secondary">
                    {{ t("gncDiscreteCommandsCard.condition.burnout.label") }}
                  </p>
                  <p class="mt-0.5 text-3xs text-text-muted">
                    {{
                      command.conditions.burnoutEnabled
                        ? t("gncDiscreteCommandsCard.enabledInOr")
                        : t("gncDiscreteCommandsCard.disabled")
                    }}
                  </p>
                </div>
                <span class="condition-operator">=</span>
                <span class="condition-fact">
                  {{ t("gncDiscreteCommandsCard.condition.burnout.value") }}
                </span>
              </div>
            </div>

            <p
              v-if="noEnabledCondition(command.conditions)"
              class="mt-2 border-s-2 border-danger bg-danger/[0.05] px-2 py-1.5 text-3xs text-danger"
              role="alert"
            >
              {{ t("gncDiscreteCommandsCard.noEnabledCondition") }}
            </p>
            <p
              v-if="hasInvalidConditionValues(command.conditions)"
              class="mt-2 text-3xs text-danger"
              role="alert"
            >
              {{ t("gncDiscreteCommandsCard.conditionValueInvalid") }}
            </p>
          </div>
          <p v-else class="mt-3 text-3xs text-danger" role="alert">
            {{ t("gncDiscreteCommandsCard.conditionsMissing") }}
          </p>
        </section>

        <section
          v-if="command.separationTrigger !== 'manual'"
          class="sequence-editor mt-4"
          :aria-label="t('gncDiscreteCommandsCard.sequenceTitle')"
        >
          <header>
            <h5 class="text-xs font-medium text-text-primary">
              {{ t("gncDiscreteCommandsCard.sequenceTitle") }}
            </h5>
            <p class="mt-1 text-3xs leading-relaxed text-text-tertiary">
              {{ t("gncDiscreteCommandsCard.sequenceHelp") }}
            </p>
          </header>

          <div v-if="command.sequence" class="sequence-inputs mt-3">
            <template v-for="(key, sequenceIndex) in sequenceKeys" :key="key">
              <label class="sequence-delay">
                <span>{{ t(`gncDiscreteCommandsCard.sequence.${key}`) }}</span>
                <div class="number-field number-field--compact">
                  <input
                    type="number"
                    :value="command.sequence[key]"
                    min="0"
                    max="60"
                    step="0.001"
                    inputmode="decimal"
                    :readonly="isReadOnly"
                    :aria-invalid="sequenceDelayInvalid(command.sequence[key])"
                    @input="updateSequenceDelay(index, key, $event)"
                  />
                  <span>s</span>
                </div>
              </label>
              <ArrowRight
                v-if="sequenceIndex < sequenceKeys.length - 1"
                class="sequence-arrow"
                :size="14"
                aria-hidden="true"
              />
            </template>
          </div>
          <p v-else class="mt-3 text-3xs text-danger" role="alert">
            {{ t("gncDiscreteCommandsCard.sequenceMissing") }}
          </p>
          <p
            v-if="command.sequence && hasInvalidSequence(command.sequence)"
            class="mt-2 text-3xs text-danger"
            role="alert"
          >
            {{ t("gncDiscreteCommandsCard.sequenceInvalid") }}
          </p>
        </section>

        <section class="ignition-editor mt-4">
          <label>
            <span class="technical-label">
              {{ t("gncDiscreteCommandsCard.ignitionDelay") }}
            </span>
            <div class="number-field mt-2 max-w-[13rem]">
              <input
                type="number"
                :value="command.ignitionDelayS"
                min="-30"
                max="600"
                step="0.001"
                inputmode="decimal"
                :readonly="isReadOnly"
                :aria-invalid="ignitionDelayInvalid(command)"
                @input="updateIgnitionDelay(index, $event)"
              />
              <span>s</span>
            </div>
          </label>
          <div class="ignition-meaning">
            <Clock3 :size="13" aria-hidden="true" />
            <p :class="ignitionDelayInvalid(command) ? 'text-danger' : 'text-text-secondary'">
              {{
                ignitionDelayInvalid(command)
                  ? t("gncDiscreteCommandsCard.ignitionDelayInvalid")
                  : ignitionSemantic(command.ignitionDelayS)
              }}
            </p>
            <span>{{ t("gncDiscreteCommandsCard.delayLegend") }}</span>
          </div>
        </section>
      </article>
    </div>
  </section>
</template>

<style scoped>
.discrete-card {
  container-type: inline-size;
}

.technical-eyebrow,
.technical-label,
.pipeline-kicker {
  font-size: 0.6875rem;
  line-height: 1rem;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.technical-label {
  color: var(--color-text-tertiary);
  font-weight: 600;
  letter-spacing: 0.07em;
}

.authority-strip {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1.15fr) auto minmax(0, 1fr);
  align-items: stretch;
  border-block: 1px solid var(--color-border-primary);
  background: rgba(15, 16, 17, 0.45);
}

.authority-step {
  display: flex;
  min-width: 0;
  gap: 0.55rem;
  padding: 0.7rem 0.55rem;
}

.authority-step--active {
  background: rgba(79, 184, 214, 0.055);
}

.authority-index {
  color: var(--color-text-quaternary);
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.58rem;
}

.authority-step strong {
  display: block;
  color: var(--color-text-primary);
  font-size: 0.68rem;
  font-weight: 600;
}

.authority-step p {
  margin-top: 0.2rem;
  color: var(--color-text-tertiary);
  font-size: 0.6rem;
  line-height: 1.45;
}

.authority-arrow,
.pipeline-arrow,
.sequence-arrow {
  align-self: center;
  color: var(--color-text-quaternary);
}

.causal-pipeline {
  display: grid;
  grid-template-columns: minmax(6rem, 0.8fr) auto minmax(6rem, 0.9fr) auto minmax(13rem, 1.7fr) auto minmax(6rem, 0.8fr);
  align-items: stretch;
  border-block: 1px solid var(--color-border-primary);
  background: rgba(8, 9, 10, 0.44);
}

.pipeline-node {
  min-width: 0;
  padding: 0.6rem 0.65rem;
}

.pipeline-node strong {
  display: block;
  margin-top: 0.28rem;
  color: var(--color-text-primary);
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.66rem;
  font-weight: 500;
}

.pipeline-kicker {
  color: var(--color-text-quaternary);
  font-size: 0.56rem;
  letter-spacing: 0.08em;
}

.pipeline-node--logic {
  background: rgba(79, 184, 214, 0.055);
}

.pipeline-node--sequence {
  background: rgba(240, 191, 0, 0.035);
}

.pipeline-node--ignition strong {
  color: #f0bf00;
}

.sequence-trace {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.18rem 0.3rem;
  margin-top: 0.28rem;
  font-size: 0.58rem;
  line-height: 1.2;
}

.sequence-trace span {
  color: var(--color-text-secondary);
}

.sequence-trace b {
  color: #f0bf00;
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-weight: 500;
}

.trigger-option--selected {
  background: rgba(79, 184, 214, 0.09);
  color: var(--color-accent);
  box-shadow: inset 0 -2px 0 var(--color-accent);
}

.logic-editor,
.sequence-editor,
.ignition-editor {
  border-block-start: 1px solid var(--color-border-primary);
  padding-block-start: 0.9rem;
}

.logic-badge {
  flex: none;
  border: 1px solid rgba(79, 184, 214, 0.38);
  padding: 0.2rem 0.45rem;
  color: var(--color-accent);
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.58rem;
}

.inhibit-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(7rem, 10rem);
  align-items: center;
  gap: 0.75rem;
  border-inline-start: 2px solid rgba(240, 191, 0, 0.7);
  padding: 0.55rem 0.65rem;
  background: rgba(240, 191, 0, 0.035);
}

.inhibit-row strong,
.inhibit-row small {
  display: block;
}

.inhibit-row strong {
  color: var(--color-text-secondary);
  font-size: 0.72rem;
  font-weight: 600;
}

.inhibit-row small {
  margin-top: 0.15rem;
  color: var(--color-text-quaternary);
  font-size: 0.62rem;
}

.or-divider {
  position: relative;
  display: grid;
  place-items: center;
  min-height: 1.75rem;
}

.or-divider::before {
  position: absolute;
  inset-inline: 0;
  top: 50%;
  height: 1px;
  background: var(--color-border-primary);
  content: "";
}

.or-divider span {
  position: relative;
  background: var(--color-bg-primary);
  padding-inline: 0.55rem;
  color: var(--color-accent);
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.58rem;
}

.condition-bank {
  border-block: 1px solid var(--color-border-primary);
}

.condition-row {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto minmax(8rem, 11rem);
  align-items: center;
  gap: 0.65rem;
  min-height: 3.3rem;
  border-block-end: 1px solid var(--color-border-primary);
  padding: 0.45rem 0.6rem;
  opacity: 0.62;
}

.condition-row:last-child {
  border-block-end: 0;
}

.condition-row--enabled {
  background: rgba(79, 184, 214, 0.035);
  opacity: 1;
}

.condition-toggle {
  display: grid;
  width: 1.1rem;
  height: 1.1rem;
  place-items: center;
  border: 1px solid var(--color-border-secondary);
}

.condition-toggle span {
  width: 0.42rem;
  height: 0.42rem;
  background: transparent;
}

.condition-toggle--enabled {
  border-color: var(--color-accent);
}

.condition-toggle--enabled span {
  background: var(--color-accent);
  box-shadow: 0 0 8px rgba(79, 184, 214, 0.36);
}

.condition-toggle:disabled {
  cursor: not-allowed;
}

.condition-operator {
  color: var(--color-accent);
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.72rem;
}

.condition-off {
  color: var(--color-text-quaternary);
  font-family: "JetBrains Mono", ui-monospace, monospace;
  text-align: center;
}

.condition-fact {
  color: var(--color-text-secondary);
  font-size: 0.68rem;
}

.number-field {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  border: 1px solid var(--color-border-primary);
  background: rgba(15, 16, 17, 0.55);
}

.number-field:focus-within {
  border-color: var(--color-accent);
}

.number-field input {
  min-width: 0;
  border: 0;
  background: transparent;
  padding: 0.5rem 0.6rem;
  color: var(--color-text-primary);
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.7rem;
  outline: none;
}

.number-field input[aria-invalid="true"] {
  color: #eb5757;
}

.number-field input:read-only {
  cursor: not-allowed;
  color: var(--color-text-secondary);
}

.number-field span {
  align-self: center;
  border-inline-start: 1px solid var(--color-border-primary);
  padding: 0.3rem 0.5rem;
  color: var(--color-text-tertiary);
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.6rem;
}

.number-field--compact input {
  padding-block: 0.38rem;
}

.number-field--condition {
  width: 100%;
}

.sequence-inputs {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: end;
  gap: 0.45rem;
}

.sequence-delay > span {
  display: block;
  min-height: 2rem;
  color: var(--color-text-secondary);
  font-size: 0.64rem;
  line-height: 1rem;
}

.sequence-arrow {
  margin-block-end: 0.65rem;
}

.ignition-editor {
  display: grid;
  grid-template-columns: minmax(11rem, 0.6fr) minmax(0, 1.4fr);
  align-items: end;
  gap: 1rem;
}

.ignition-meaning {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: 0.25rem 0.5rem;
  border-inline-start: 1px solid rgba(240, 191, 0, 0.5);
  padding-inline-start: 0.65rem;
  font-size: 0.66rem;
}

.ignition-meaning svg {
  color: #f0bf00;
}

.ignition-meaning span {
  grid-column: 2;
  color: var(--color-text-quaternary);
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 0.58rem;
}

@container (max-width: 760px) {
  .causal-pipeline,
  .authority-strip {
    grid-template-columns: 1fr;
  }

  .authority-arrow {
    display: none;
  }

  .pipeline-arrow {
    margin: 0.05rem auto;
    transform: rotate(90deg);
  }

  .condition-row {
    grid-template-columns: auto minmax(0, 1fr) auto minmax(7.5rem, 9rem);
  }
}

@container (max-width: 500px) {
  .condition-row {
    grid-template-columns: auto minmax(0, 1fr) auto;
  }

  .condition-row .number-field,
  .condition-fact,
  .condition-off {
    grid-column: 2 / -1;
    width: 100%;
  }

  .sequence-inputs,
  .ignition-editor {
    grid-template-columns: 1fr;
  }

  .sequence-arrow {
    margin: 0 auto;
    transform: rotate(90deg);
  }
}

:global(html[dir="rtl"]) .technical-eyebrow,
:global(html[dir="rtl"]) .technical-label,
:global(html[dir="rtl"]) .pipeline-kicker {
  letter-spacing: 0;
  text-transform: none;
}

:global(html[dir="rtl"]) .authority-arrow,
:global(html[dir="rtl"]) .pipeline-arrow,
:global(html[dir="rtl"]) .sequence-arrow {
  transform: rotate(180deg);
}

@container (max-width: 760px) {
  :global(html[dir="rtl"]) .pipeline-arrow {
    transform: rotate(-90deg);
  }
}

@container (max-width: 500px) {
  :global(html[dir="rtl"]) .sequence-arrow {
    transform: rotate(-90deg);
  }
}
</style>
