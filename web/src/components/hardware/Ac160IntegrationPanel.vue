<script setup lang="ts">
import { computed } from "vue";
import {
  AlertTriangle,
  Ban,
  Cable,
  CheckCircle2,
  Cpu,
  RadioTower,
  ShieldCheck,
} from "lucide-vue-next";

import { useI18n } from "@/i18n/useI18n";
import type {
  HardwareAssignment,
  HardwareComponentV2,
  HardwareDriverV2,
  HardwareEndpointV2,
  HardwareEvidenceRecord,
  StatValue,
} from "@/types/hardwareConfiguration";

const AC160_CATALOG_ID = "component/fin-actuator-ac160";

const props = defineProps<{
  component: HardwareComponentV2;
  endpoint: HardwareEndpointV2 | null;
  driver: HardwareDriverV2 | null;
  assignment: HardwareAssignment | null;
  actuatorEvidence: HardwareEvidenceRecord | null;
}>();

const { t } = useI18n();
const isAc160 = computed(() => props.component.id === AC160_CATALOG_ID);

function stat(key: string): StatValue | null {
  const value = props.component.stats[key];
  return value === undefined || value === "" ? null : value;
}

function fact(key: string): string {
  return stat(key) === null ? "—" : String(stat(key));
}

function busLabel(bus: string): string {
  return bus === "USART3_UART7" ? "USART3 + UART7" : bus;
}

const catalogLayersAvailable = computed(
  () =>
    props.component.runtime_status === "available" &&
    props.endpoint?.runtime_status === "available" &&
    props.driver?.runtime_status === "available",
);

const assignmentMatchesTuple = computed(
  () =>
    Boolean(
      props.assignment &&
        props.endpoint &&
        props.driver &&
        props.assignment.board_endpoint_id === props.endpoint.id &&
        props.assignment.driver_id === props.driver.id,
    ),
);

const softwareState = computed<"ready" | "configuration" | "blocked">(() => {
  if (!catalogLayersAvailable.value) return "blocked";
  return assignmentMatchesTuple.value ? "ready" : "configuration";
});

const realActuatorEvidence = computed(() => {
  const evidence = props.actuatorEvidence;
  return evidence?.kind === "actuator" &&
    evidence.source === "hardware" &&
    evidence.payload.kind === "actuator"
    ? evidence
    : null;
});

const feedbackBuses = computed(() => {
  const raw = stat("feedback_buses");
  if (raw === null) return [];
  return String(raw)
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean);
});

const softwareIcon = computed(() => {
  if (softwareState.value === "ready") return CheckCircle2;
  if (softwareState.value === "configuration") return Cable;
  return AlertTriangle;
});

const layerFacts = computed(() => [
  {
    key: "component",
    id: props.component.id,
    status: props.component.runtime_status,
  },
  {
    key: "endpoint",
    id: props.endpoint?.id ?? "—",
    status: props.endpoint?.runtime_status ?? "unavailable",
  },
  {
    key: "driver",
    id: props.driver?.id ?? "—",
    status: props.driver?.runtime_status ?? "unavailable",
  },
  {
    key: "assignment",
    id: props.assignment
      ? `${props.assignment.board_endpoint_id} · ${props.assignment.driver_id}`
      : "—",
    status: assignmentMatchesTuple.value ? "matched" : "required",
  },
]);

const safeCapabilities = computed(() => [
  {
    key: "bounded",
    detail: `${fact("min_angle_deg")}° … ${fact("max_angle_deg")}°`,
  },
  {
    key: "framing",
    detail: `${fact("protocol")} · ${fact("request_frame_bytes")} / ${fact("response_frame_bytes")} B`,
  },
  {
    key: "routedFeedback",
    detail: `${fact("servo_ids")} · ${fact("feedback_buses")}`,
  },
  {
    key: "feedbackTimeout",
    detail: `${fact("feedback_timeout_ms")} ms`,
  },
  {
    key: "centerFailure",
    detail: fact("failsafe"),
  },
]);

const prohibitedActions = [
  "rawFrames",
  "setId",
  "zeroCalibration",
  "singleFin",
] as const;

function layerStatusLabel(status: string): string {
  return t(`hardwareWorkspace.ac160.layerStatus.${status}`);
}
</script>

<template>
  <section
    v-if="isAc160"
    class="ac160-panel"
    :data-software-state="softwareState"
    data-testid="ac160-integration-panel"
    aria-labelledby="ac160-integration-title"
  >
    <header class="ac160-header">
      <div class="ac160-heading">
        <span class="ac160-mark" aria-hidden="true">
          <Cpu :size="16" :stroke-width="1.7" />
        </span>
        <div>
          <p>{{ t("hardwareWorkspace.ac160.kicker") }}</p>
          <h3 id="ac160-integration-title">
            {{ t("hardwareWorkspace.ac160.title") }}
          </h3>
        </div>
      </div>
      <div
        class="ac160-state"
        :class="`ac160-state--${softwareState}`"
        data-testid="ac160-software-state"
        role="status"
      >
        <component :is="softwareIcon" :size="14" aria-hidden="true" />
        <span>{{
          t(`hardwareWorkspace.ac160.softwareState.${softwareState}`)
        }}</span>
      </div>
    </header>

    <div class="ac160-layer-strip" data-testid="ac160-layer-readiness">
      <div
        v-for="layer in layerFacts"
        :key="layer.key"
        class="ac160-layer"
        :data-layer-status="layer.status"
      >
        <span>{{ t(`hardwareWorkspace.ac160.layer.${layer.key}`) }}</span>
        <strong>{{ layerStatusLabel(layer.status) }}</strong>
        <code
          class="ac160-identifier"
          dir="ltr"
          :title="layer.id === '—' ? undefined : layer.id"
        >{{ layer.id }}</code>
      </div>
    </div>

    <p
      v-if="softwareState === 'configuration'"
      class="ac160-state-detail"
      data-testid="ac160-configuration-required"
    >
      {{ t("hardwareWorkspace.ac160.configurationBody") }}
    </p>
    <p
      v-else-if="softwareState === 'blocked'"
      class="ac160-state-detail ac160-state-detail--blocked"
      data-testid="ac160-blocked"
    >
      {{
        component.unavailable_reason ??
        endpoint?.unavailable_reason ??
        driver?.unavailable_reason ??
        t("hardwareWorkspace.ac160.catalogTupleMissing")
      }}
    </p>

    <div class="ac160-fact-sections">
      <section>
        <h4>
          <RadioTower :size="14" aria-hidden="true" />
          {{ t("hardwareWorkspace.ac160.serialContract") }}
        </h4>
        <dl class="ac160-facts">
          <div>
            <dt>{{ t("hardwareWorkspace.ac160.command") }}</dt>
            <dd>
              <code class="ac160-identifier" dir="ltr" :title="fact('command_bus')">{{
                fact("command_bus")
              }}</code>
              <small>{{ fact("baud") }} baud · {{ fact("serial_format") }}</small>
            </dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.ac160.protocol") }}</dt>
            <dd>
              <code class="ac160-identifier" dir="ltr" :title="fact('protocol')">{{
                fact("protocol")
              }}</code>
              <small
                >{{ fact("request_frame_bytes") }} B →
                {{ fact("response_frame_bytes") }} B</small
              >
            </dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.ac160.feedback") }}</dt>
            <dd>
              <span class="ac160-bus-list">
                <code
                  v-for="bus in feedbackBuses"
                  :key="bus"
                  class="ac160-identifier"
                  dir="ltr"
                  :title="bus"
                >{{ busLabel(bus) }}</code>
                <code v-if="feedbackBuses.length === 0">—</code>
              </span>
              <small
                >{{ fact("feedback_ports_wired") }} /
                {{ fact("feedback_ports_total") }}
                {{ t("hardwareWorkspace.ac160.portsWired") }}</small
              >
            </dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.ac160.fourthReturn") }}</dt>
            <dd>
              <code
                class="ac160-identifier"
                dir="ltr"
                :title="fact('fourth_feedback_port')"
              >{{ fact("fourth_feedback_port") }}</code>
            </dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.ac160.authoredBus") }}</dt>
            <dd>
              <code
                class="ac160-identifier"
                dir="ltr"
                :title="assignment?.bus_instance ?? endpoint?.bus_instance"
              >{{
                busLabel(
                  assignment?.bus_instance ?? endpoint?.bus_instance ?? "—",
                )
              }}</code>
            </dd>
          </div>
        </dl>
      </section>

      <section>
        <h4>
          <Cable :size="14" aria-hidden="true" />
          {{ t("hardwareWorkspace.ac160.actuatorMap") }}
        </h4>
        <dl class="ac160-facts">
          <div>
            <dt>{{ t("hardwareWorkspace.ac160.servoIds") }}</dt>
            <dd>
              <code class="ac160-identifier" dir="ltr" :title="fact('servo_ids')">{{
                fact("servo_ids")
              }}</code>
            </dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.ac160.center") }}</dt>
            <dd>{{ fact("center_count") }} count</dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.ac160.scale") }}</dt>
            <dd>{{ fact("counts_per_degree") }} count/°</dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.ac160.envelope") }}</dt>
            <dd>
              {{ fact("min_angle_deg") }}° … {{ fact("max_angle_deg") }}°
            </dd>
          </div>
        </dl>
      </section>
    </div>

    <div class="ac160-capability-ledger">
      <section>
        <h4>
          <ShieldCheck :size="14" aria-hidden="true" />
          {{ t("hardwareWorkspace.ac160.safeCapabilities") }}
        </h4>
        <ul>
          <li v-for="capability in safeCapabilities" :key="capability.key">
            <CheckCircle2 :size="13" aria-hidden="true" />
            <span>{{
              t(`hardwareWorkspace.ac160.capability.${capability.key}`)
            }}</span>
            <code
              class="ac160-identifier"
              dir="ltr"
              :title="capability.detail"
            >{{ capability.detail }}</code>
          </li>
        </ul>
      </section>
      <section class="ac160-prohibited">
        <h4>
          <Ban :size="14" aria-hidden="true" />
          {{ t("hardwareWorkspace.ac160.prohibited") }}
        </h4>
        <ul>
          <li v-for="action in prohibitedActions" :key="action">
            <Ban :size="12" aria-hidden="true" />
            {{ t(`hardwareWorkspace.ac160.action.${action}`) }}
          </li>
        </ul>
      </section>
    </div>

    <aside
      class="ac160-physical"
      :data-evidence-state="
        realActuatorEvidence
          ? realActuatorEvidence.passed
            ? 'captured-pass'
            : 'captured-fail'
          : 'not-captured'
      "
      data-testid="ac160-physical-evidence"
    >
      <AlertTriangle
        v-if="!realActuatorEvidence || !realActuatorEvidence.passed"
        :size="15"
        aria-hidden="true"
      />
      <CheckCircle2 v-else :size="15" aria-hidden="true" />
      <div>
        <strong v-if="!realActuatorEvidence">{{
          t("hardwareWorkspace.ac160.physical.notCaptured")
        }}</strong>
        <strong v-else-if="realActuatorEvidence.passed">{{
          t("hardwareWorkspace.ac160.physical.capturedPass")
        }}</strong>
        <strong v-else>{{
          t("hardwareWorkspace.ac160.physical.capturedFail")
        }}</strong>
        <p>{{ t("hardwareWorkspace.ac160.physical.boundary") }}</p>
        <code
          v-if="realActuatorEvidence"
          class="ac160-identifier"
          dir="ltr"
          :title="realActuatorEvidence.evidence_id"
        >{{ realActuatorEvidence.evidence_id }}</code>
      </div>
    </aside>

    <footer class="ac160-provenance">
      <span>{{ t("hardwareWorkspace.ac160.driverPath") }}</span>
      <code
        class="ac160-identifier"
        dir="ltr"
        :title="fact('driver_path')"
      >{{ fact("driver_path") }}</code>
      <span>{{ t("hardwareWorkspace.ac160.catalogValidation") }}</span>
      <code
        class="ac160-identifier"
        dir="ltr"
        :title="fact('physical_validation_level')"
      >{{ fact("physical_validation_level") }}</code>
      <span>{{ t("hardwareWorkspace.ac160.donorEvidence") }}</span>
      <code
        class="ac160-identifier"
        dir="ltr"
        :title="fact('donor_evidence_ref')"
      >{{ fact("donor_evidence_ref") }}</code>
    </footer>
  </section>
</template>

<style scoped>
.ac160-panel {
  container-name: ac160;
  container-type: inline-size;
  display: grid;
  gap: 0.7rem;
  margin-block: 0.75rem;
  padding: 0.85rem;
  border: 1px solid var(--bench-line, rgb(142 158 174 / 0.28));
  border-inline-start: 3px solid var(--bench-amber, #d6a54f);
  background: #0b1115;
  color: var(--color-text-primary, #edf1f7);
}

.ac160-panel[data-software-state="ready"] {
  border-inline-start-color: var(--bench-green, #62c791);
}

.ac160-panel[data-software-state="blocked"] {
  border-inline-start-color: var(--bench-red, #ec7171);
}

.ac160-header,
.ac160-heading,
.ac160-state,
.ac160-fact-sections h4,
.ac160-capability-ledger h4,
.ac160-capability-ledger li,
.ac160-physical {
  display: flex;
  align-items: center;
}

.ac160-header {
  justify-content: space-between;
  gap: 0.75rem;
}

.ac160-heading {
  gap: 0.55rem;
  min-width: 0;
}

.ac160-heading p {
  margin: 0 0 0.08rem;
  color: var(--color-text-muted, #8f98a6);
  font: 600 0.62rem/1.3 var(--font-ui-sans);
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.ac160-heading h3 {
  margin: 0;
  font: 700 0.92rem/1.25 var(--font-ui-sans);
}

.ac160-mark {
  display: grid;
  flex: 0 0 2rem;
  width: 2rem;
  height: 2rem;
  place-items: center;
  border: 1px solid var(--bench-line, rgb(142 158 174 / 0.28));
  color: var(--bench-amber, #d6a54f);
}

.ac160-state {
  flex: 0 0 auto;
  gap: 0.35rem;
  padding: 0.35rem 0.5rem;
  border: 1px solid currentColor;
  color: var(--bench-amber, #d6a54f);
  font: 700 0.62rem/1.2 var(--font-ui-sans);
  letter-spacing: 0.035em;
}

.ac160-state--ready {
  color: var(--bench-green, #62c791);
}

.ac160-state--blocked {
  color: var(--bench-red, #ec7171);
}

.ac160-layer-strip {
  display: grid;
  grid-template-columns: 1fr;
  gap: 1px;
  border: 1px solid var(--bench-line, rgb(142 158 174 / 0.28));
  background: var(--bench-line, rgb(142 158 174 / 0.28));
}

.ac160-layer {
  display: grid;
  min-width: 0;
  padding: 0.48rem;
  background: #0e161b;
}

.ac160-layer span,
.ac160-facts dt,
.ac160-provenance span {
  color: var(--color-text-muted, #8f98a6);
  font: 600 0.59rem/1.3 var(--font-ui-sans);
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

.ac160-layer strong {
  margin-block: 0.18rem;
  color: var(--color-text-secondary, #c2c9d8);
  font: 700 0.62rem/1.3 var(--font-ui-sans);
  text-transform: uppercase;
}

.ac160-layer[data-layer-status="available"] strong,
.ac160-layer[data-layer-status="matched"] strong {
  color: var(--bench-green, #62c791);
}

.ac160-layer[data-layer-status="unavailable"] strong {
  color: var(--bench-red, #ec7171);
}

.ac160-identifier {
  min-width: 0;
  overflow: hidden;
  color: inherit;
  font:
    0.63rem/1.35 "JetBrains Mono",
    ui-monospace,
    monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
  direction: ltr;
  unicode-bidi: isolate;
  text-align: start;
}

.ac160-state-detail {
  margin: 0;
  padding: 0.48rem 0.58rem;
  border-inline-start: 2px solid var(--bench-amber, #d6a54f);
  background: rgb(214 165 79 / 0.08);
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.68rem/1.45 var(--font-ui-sans);
}

.ac160-state-detail--blocked {
  border-inline-start-color: var(--bench-red, #ec7171);
  background: rgb(236 113 113 / 0.08);
}

.ac160-fact-sections,
.ac160-capability-ledger {
  display: grid;
  grid-template-columns: 1fr;
  gap: 0.6rem;
}

.ac160-fact-sections > section,
.ac160-capability-ledger > section {
  min-width: 0;
  border: 1px solid var(--bench-line, rgb(142 158 174 / 0.28));
  background: #0d1419;
}

.ac160-fact-sections h4,
.ac160-capability-ledger h4 {
  gap: 0.38rem;
  margin: 0;
  padding: 0.5rem 0.58rem;
  border-bottom: 1px solid var(--bench-line, rgb(142 158 174 / 0.28));
  color: var(--color-text-secondary, #c2c9d8);
  font: 700 0.68rem/1.3 var(--font-ui-sans);
}

.ac160-facts {
  display: grid;
  grid-template-columns: 1fr;
  margin: 0;
}

.ac160-facts > div {
  min-width: 0;
  padding: 0.5rem 0.58rem;
  border-bottom: 1px solid rgb(142 158 174 / 0.13);
}

.ac160-facts dd {
  display: grid;
  gap: 0.12rem;
  min-width: 0;
  margin: 0.22rem 0 0;
  color: var(--color-text-primary, #edf1f7);
  font: 0.7rem/1.35 var(--font-ui-sans);
}

.ac160-facts small {
  color: var(--color-text-muted, #8f98a6);
  font-size: 0.61rem;
}

.ac160-bus-list {
  display: flex;
  flex-wrap: wrap;
  gap: 0.22rem;
}

.ac160-bus-list code {
  padding: 0.08rem 0.26rem;
  border: 1px solid rgb(142 158 174 / 0.2);
}

.ac160-capability-ledger ul {
  display: grid;
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}

.ac160-capability-ledger li {
  display: grid;
  grid-template-columns: auto minmax(7rem, 0.9fr) minmax(0, 1fr);
  gap: 0.42rem;
  min-width: 0;
  padding: 0.42rem 0.58rem;
  border-bottom: 1px solid rgb(142 158 174 / 0.13);
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.65rem/1.4 var(--font-ui-sans);
}

.ac160-capability-ledger li svg {
  color: var(--bench-green, #62c791);
}

.ac160-prohibited li {
  grid-template-columns: auto 1fr;
}

.ac160-prohibited li svg {
  color: var(--bench-red, #ec7171);
}

.ac160-physical {
  gap: 0.52rem;
  padding: 0.58rem;
  border: 1px solid rgb(214 165 79 / 0.35);
  background: rgb(214 165 79 / 0.07);
  color: var(--bench-amber, #d6a54f);
}

.ac160-physical[data-evidence-state="captured-pass"] {
  border-color: rgb(98 199 145 / 0.35);
  background: rgb(98 199 145 / 0.07);
  color: var(--bench-green, #62c791);
}

.ac160-physical[data-evidence-state="captured-fail"] {
  border-color: rgb(236 113 113 / 0.35);
  background: rgb(236 113 113 / 0.07);
  color: var(--bench-red, #ec7171);
}

.ac160-physical div {
  display: grid;
  gap: 0.14rem;
  min-width: 0;
}

.ac160-physical strong {
  font: 700 0.67rem/1.3 var(--font-ui-sans);
}

.ac160-physical p {
  margin: 0;
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.63rem/1.4 var(--font-ui-sans);
}

.ac160-provenance {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 0.28rem 0.55rem;
  align-items: baseline;
  padding-top: 0.2rem;
}

@container ac160 (min-width: 38rem) {
  .ac160-layer-strip {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }

  .ac160-fact-sections,
  .ac160-capability-ledger {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .ac160-facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 420px) {
  .ac160-panel {
    padding: 0.65rem;
  }

  .ac160-header {
    align-items: flex-start;
    flex-direction: column;
  }

  .ac160-layer-strip,
  .ac160-fact-sections,
  .ac160-capability-ledger,
  .ac160-facts {
    grid-template-columns: 1fr;
  }

  .ac160-state {
    width: 100%;
  }

  .ac160-capability-ledger li {
    grid-template-columns: auto minmax(0, 1fr);
  }

  .ac160-capability-ledger li .ac160-identifier {
    grid-column: 2;
  }

  .ac160-provenance {
    grid-template-columns: 1fr;
  }
}
</style>
