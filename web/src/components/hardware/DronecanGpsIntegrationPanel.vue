<script setup lang="ts">
import { computed } from "vue";
import {
  AlertTriangle,
  Ban,
  Cable,
  CheckCircle2,
  Cpu,
  Navigation,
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
  HardwareProtocolV2,
  StatValue,
} from "@/types/hardwareConfiguration";

const DRONECAN_GPS_CATALOG_ID = "component/gps-dronecan-fix2";

const props = defineProps<{
  component: HardwareComponentV2;
  endpoint: HardwareEndpointV2 | null;
  driver: HardwareDriverV2 | null;
  protocol: HardwareProtocolV2 | null;
  assignment: HardwareAssignment | null;
  sensorEvidence?: HardwareEvidenceRecord | null;
}>();

const { t } = useI18n();
const isDronecanGps = computed(
  () => props.component.id === DRONECAN_GPS_CATALOG_ID,
);

function stat(key: string): StatValue | null {
  const value = props.component.stats[key];
  return value === undefined || value === "" ? null : value;
}

function fact(key: string): string {
  const value = stat(key);
  return value === null ? "—" : String(value);
}

function endpointFact(value: string | number | null | undefined): string {
  return value === null || value === undefined || value === ""
    ? "—"
    : String(value);
}

const pins = computed(() =>
  props.endpoint?.pin_aliases.length
    ? props.endpoint.pin_aliases.join(" · ")
    : "—",
);

const catalogLayersAvailable = computed(
  () =>
    props.component.runtime_status === "available" &&
    props.endpoint?.runtime_status === "available" &&
    props.driver?.runtime_status === "available" &&
    props.protocol?.runtime_status === "available",
);

const assignmentMatchesTuple = computed(() => {
  const assignment = props.assignment;
  const expectedNode = stat("expected_source_node_id");
  const endpoint = props.endpoint;
  if (
    !assignment ||
    !endpoint ||
    !props.driver ||
    !props.protocol ||
    expectedNode === null
  ) {
    return false;
  }
  const pinsMatch =
    assignment.pin_aliases.length === endpoint.pin_aliases.length &&
    assignment.pin_aliases.every(
      (pin, index) => pin === endpoint.pin_aliases[index],
    );
  return (
    assignment.board_endpoint_id === endpoint.id &&
    assignment.driver_id === props.driver.id &&
    assignment.application_protocol_id === props.protocol.id &&
    assignment.transport.toLowerCase() === "can" &&
    assignment.bus_instance === "FDCAN1" &&
    assignment.address_or_node === String(expectedNode) &&
    pinsMatch
  );
});

const softwareState = computed<"ready" | "configuration" | "blocked">(() => {
  if (!catalogLayersAvailable.value) return "blocked";
  return assignmentMatchesTuple.value ? "ready" : "configuration";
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
    key: "protocol",
    id: props.protocol?.id ?? "—",
    status: props.protocol?.runtime_status ?? "unavailable",
  },
  {
    key: "assignment",
    id: props.assignment
      ? [
          props.assignment.board_endpoint_id,
          props.assignment.driver_id,
          props.assignment.application_protocol_id ?? "—",
        ].join(" · ")
      : "—",
    status: assignmentMatchesTuple.value ? "matched" : "required",
  },
]);

const receiveChecks = computed(() => [
  {
    key: "fifo",
    value: fact("rx_fifo_depth"),
    unit: t("hardwareWorkspace.dronecanGps.unit.frames"),
  },
  {
    key: "drain",
    value: fact("max_frames_per_read"),
    unit: t("hardwareWorkspace.dronecanGps.unit.framesPerRead"),
  },
  {
    key: "payload",
    value: fact("max_payload_bytes"),
    unit: t("hardwareWorkspace.dronecanGps.unit.bytes"),
  },
  {
    key: "stale",
    value: fact("stale_timeout_ms"),
    unit: t("hardwareWorkspace.dronecanGps.unit.milliseconds"),
  },
]);

const prohibitedActions = ["promotion", "simEvidence", "rawCan"] as const;

function layerStatusLabel(status: string): string {
  return t(`hardwareWorkspace.dronecanGps.layerStatus.${status}`);
}
</script>

<template>
  <section
    v-if="isDronecanGps"
    class="dronecan-gps"
    :data-software-state="softwareState"
    data-testid="dronecan-gps-integration-panel"
    aria-labelledby="dronecan-gps-title"
  >
    <header class="dronecan-gps__header">
      <div class="dronecan-gps__heading">
        <span
          class="dronecan-gps__mark"
          aria-hidden="true"
        >
          <Navigation
            :size="16"
            :stroke-width="1.7"
          />
        </span>
        <div>
          <p>{{ t("hardwareWorkspace.dronecanGps.kicker") }}</p>
          <h3 id="dronecan-gps-title">
            {{ t("hardwareWorkspace.dronecanGps.title") }}
          </h3>
        </div>
      </div>
      <div
        class="dronecan-gps__state"
        :class="`dronecan-gps__state--${softwareState}`"
        data-testid="dronecan-gps-software-state"
        role="status"
        aria-live="polite"
      >
        <component
          :is="softwareIcon"
          :size="14"
          aria-hidden="true"
        />
        <span>{{
          t(`hardwareWorkspace.dronecanGps.softwareState.${softwareState}`)
        }}</span>
      </div>
    </header>

    <div
      class="dronecan-gps__layer-strip"
      data-testid="dronecan-gps-layer-readiness"
    >
      <div
        v-for="layer in layerFacts"
        :key="layer.key"
        class="dronecan-gps__layer"
        :data-layer-status="layer.status"
      >
        <span>{{ t(`hardwareWorkspace.dronecanGps.layer.${layer.key}`) }}</span>
        <strong>{{ layerStatusLabel(layer.status) }}</strong>
        <code
          class="dronecan-gps__identifier"
          dir="ltr"
          :title="layer.id === '—' ? undefined : layer.id"
        >{{ layer.id }}</code>
      </div>
    </div>

    <p
      v-if="softwareState === 'configuration'"
      class="dronecan-gps__state-detail"
      data-testid="dronecan-gps-configuration-required"
    >
      {{ t("hardwareWorkspace.dronecanGps.configurationBody") }}
    </p>
    <p
      v-else-if="softwareState === 'blocked'"
      class="dronecan-gps__state-detail dronecan-gps__state-detail--blocked"
      data-testid="dronecan-gps-blocked"
    >
      {{
        component.unavailable_reason ??
          endpoint?.unavailable_reason ??
          driver?.unavailable_reason ??
          protocol?.unavailable_reason ??
          t("hardwareWorkspace.dronecanGps.catalogTupleMissing")
      }}
    </p>

    <div class="dronecan-gps__contracts">
      <section>
        <h4>
          <RadioTower
            :size="14"
            aria-hidden="true"
          />
          {{ t("hardwareWorkspace.dronecanGps.busContract") }}
        </h4>
        <dl class="dronecan-gps__facts">
          <div>
            <dt>{{ t("hardwareWorkspace.dronecanGps.bus") }}</dt>
            <dd>
              <code
                class="dronecan-gps__identifier"
                dir="ltr"
                :title="endpoint?.bus_instance"
              >{{ endpointFact(endpoint?.bus_instance) }}</code>
              <small>
                {{ fact("bitrate_bps") }}
                {{ t("hardwareWorkspace.dronecanGps.unit.bitsPerSecond") }}
                · <bdi dir="ltr">{{ fact("can_frame_format") }}</bdi>
              </small>
            </dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.dronecanGps.pins") }}</dt>
            <dd>
              <code
                class="dronecan-gps__identifier"
                dir="ltr"
                :title="pins === '—' ? undefined : pins"
              >{{ pins }}</code>
            </dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.dronecanGps.sourceNode") }}</dt>
            <dd>
              <code
                class="dronecan-gps__identifier"
                dir="ltr"
              >{{
                fact("expected_source_node_id")
              }}</code>
              <small>
                {{ t("hardwareWorkspace.dronecanGps.authoredNode") }}:
                <bdi dir="ltr">{{ assignment?.address_or_node ?? "—" }}</bdi>
              </small>
            </dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.dronecanGps.nominalRate") }}</dt>
            <dd>
              <bdi dir="ltr">{{ fact("nominal_rate_hz") }}</bdi>
              {{ t("hardwareWorkspace.dronecanGps.unit.hertz") }}
            </dd>
          </div>
        </dl>
      </section>

      <section>
        <h4>
          <Cpu
            :size="14"
            aria-hidden="true"
          />
          {{ t("hardwareWorkspace.dronecanGps.fix2Contract") }}
        </h4>
        <dl class="dronecan-gps__facts">
          <div>
            <dt>{{ t("hardwareWorkspace.dronecanGps.protocol") }}</dt>
            <dd>
              <code
                class="dronecan-gps__identifier"
                dir="ltr"
                :title="fact('protocol_name')"
              >{{ fact("protocol_name") }}</code>
              <small>{{ protocol?.display_name ?? "—" }}</small>
            </dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.dronecanGps.dataType") }}</dt>
            <dd>
              <code
                class="dronecan-gps__identifier"
                dir="ltr"
              >{{ fact("data_type_name") }}</code>
              <small>{{ t("hardwareWorkspace.dronecanGps.dtid") }}
                <bdi dir="ltr">{{ fact("subject_dtid") }}</bdi></small>
            </dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.dronecanGps.signature") }}</dt>
            <dd>
              <code
                class="dronecan-gps__identifier"
                dir="ltr"
                :title="fact('data_type_signature')"
              >{{ fact("data_type_signature") }}</code>
            </dd>
          </div>
          <div>
            <dt>{{ t("hardwareWorkspace.dronecanGps.crc") }}</dt>
            <dd>
              <code
                class="dronecan-gps__identifier"
                dir="ltr"
                :title="fact('crc')"
              >{{ fact("crc") }}</code>
            </dd>
          </div>
        </dl>
      </section>
    </div>

    <section class="dronecan-gps__receive">
      <h4>
        <ShieldCheck
          :size="14"
          aria-hidden="true"
        />
        {{ t("hardwareWorkspace.dronecanGps.receiveBoundary") }}
      </h4>
      <div class="dronecan-gps__receive-grid">
        <div
          v-for="check in receiveChecks"
          :key="check.key"
        >
          <span>{{
            t(`hardwareWorkspace.dronecanGps.receive.${check.key}`)
          }}</span>
          <strong dir="ltr">{{ check.value }}</strong>
          <small>{{ check.unit }}</small>
        </div>
      </div>
    </section>

    <aside
      class="dronecan-gps__policy"
      data-testid="dronecan-gps-nav-policy"
    >
      <Navigation
        :size="16"
        aria-hidden="true"
      />
      <div>
        <strong>{{ t("hardwareWorkspace.dronecanGps.policyTitle") }}</strong>
        <p>{{ t("hardwareWorkspace.dronecanGps.policyBody") }}</p>
        <code
          class="dronecan-gps__identifier"
          dir="ltr"
          :title="fact('navigation_policy')"
        >{{ fact("navigation_policy") }}</code>
      </div>
    </aside>

    <section class="dronecan-gps__prohibited">
      <h4>
        <Ban
          :size="14"
          aria-hidden="true"
        />
        {{ t("hardwareWorkspace.dronecanGps.prohibited") }}
      </h4>
      <ul>
        <li
          v-for="action in prohibitedActions"
          :key="action"
        >
          <Ban
            :size="12"
            aria-hidden="true"
          />
          {{ t(`hardwareWorkspace.dronecanGps.action.${action}`) }}
        </li>
      </ul>
    </section>

    <aside
      class="dronecan-gps__physical"
      data-evidence-state="not-captured"
      data-testid="dronecan-gps-physical-evidence"
    >
      <AlertTriangle
        :size="16"
        aria-hidden="true"
      />
      <div>
        <strong>{{
          t("hardwareWorkspace.dronecanGps.physical.notCaptured")
        }}</strong>
        <p>{{ t("hardwareWorkspace.dronecanGps.physical.boundary") }}</p>
        <code
          v-if="sensorEvidence"
          class="dronecan-gps__identifier"
          dir="ltr"
          :title="sensorEvidence.evidence_id"
        >{{ sensorEvidence.evidence_id }}</code>
      </div>
    </aside>

    <footer class="dronecan-gps__provenance">
      <span>{{ t("hardwareWorkspace.dronecanGps.driverPath") }}</span>
      <code
        class="dronecan-gps__identifier"
        dir="ltr"
        :title="driver?.implementation_paths.join(' · ')"
      >{{
        driver?.implementation_paths.length
          ? driver.implementation_paths.join(" · ")
          : "—"
      }}</code>
      <span>{{ t("hardwareWorkspace.dronecanGps.m13Validation") }}</span>
      <code
        class="dronecan-gps__identifier"
        dir="ltr"
        :title="component.physical_validation_level"
      >{{ component.physical_validation_level }}</code>
      <span>{{ t("hardwareWorkspace.dronecanGps.donorValidation") }}</span>
      <code
        class="dronecan-gps__identifier"
        dir="ltr"
        :title="fact('donor_validation_level')"
      >{{ fact("donor_validation_level") }}</code>
      <span>{{ t("hardwareWorkspace.dronecanGps.donorEvidence") }}</span>
      <code
        class="dronecan-gps__identifier"
        dir="ltr"
        :title="fact('donor_evidence_ref')"
      >{{ fact("donor_evidence_ref") }}</code>
    </footer>
  </section>
</template>

<style scoped>
.dronecan-gps {
  container-name: dronecan-gps;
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

.dronecan-gps[data-software-state="ready"] {
  border-inline-start-color: var(--bench-green, #62c791);
}

.dronecan-gps[data-software-state="blocked"] {
  border-inline-start-color: var(--bench-red, #ec7171);
}

.dronecan-gps__header,
.dronecan-gps__heading,
.dronecan-gps__state,
.dronecan-gps h4,
.dronecan-gps__policy,
.dronecan-gps__physical,
.dronecan-gps__prohibited li {
  display: flex;
  align-items: center;
}

.dronecan-gps__header {
  justify-content: space-between;
  gap: 0.75rem;
}

.dronecan-gps__heading {
  gap: 0.55rem;
  min-width: 0;
}

.dronecan-gps__heading p {
  margin: 0 0 0.08rem;
  color: var(--color-text-muted, #8f98a6);
  font: 600 0.62rem/1.3 var(--font-ui-sans);
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.dronecan-gps__heading h3 {
  margin: 0;
  font: 700 0.92rem/1.25 var(--font-ui-sans);
}

.dronecan-gps__mark {
  display: grid;
  flex: 0 0 2rem;
  width: 2rem;
  height: 2rem;
  place-items: center;
  border: 1px solid var(--bench-line, rgb(142 158 174 / 0.28));
  color: var(--bench-amber, #d6a54f);
}

.dronecan-gps__state {
  flex: 0 0 auto;
  gap: 0.35rem;
  padding: 0.35rem 0.5rem;
  border: 1px solid currentColor;
  color: var(--bench-amber, #d6a54f);
  font: 700 0.62rem/1.2 var(--font-ui-sans);
  letter-spacing: 0.035em;
}

.dronecan-gps__state--ready {
  color: var(--bench-green, #62c791);
}

.dronecan-gps__state--blocked {
  color: var(--bench-red, #ec7171);
}

.dronecan-gps__layer-strip {
  display: grid;
  grid-template-columns: 1fr;
  gap: 1px;
  border: 1px solid var(--bench-line, rgb(142 158 174 / 0.28));
  background: var(--bench-line, rgb(142 158 174 / 0.28));
}

.dronecan-gps__layer {
  display: grid;
  min-width: 0;
  padding: 0.48rem;
  background: #0e161b;
}

.dronecan-gps__layer span,
.dronecan-gps__facts dt,
.dronecan-gps__receive-grid span,
.dronecan-gps__provenance span {
  color: var(--color-text-muted, #8f98a6);
  font: 600 0.59rem/1.3 var(--font-ui-sans);
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

.dronecan-gps__layer strong {
  margin-block: 0.18rem;
  color: var(--color-text-secondary, #c2c9d8);
  font: 700 0.62rem/1.3 var(--font-ui-sans);
  text-transform: uppercase;
}

.dronecan-gps__layer[data-layer-status="available"] strong,
.dronecan-gps__layer[data-layer-status="matched"] strong {
  color: var(--bench-green, #62c791);
}

.dronecan-gps__layer[data-layer-status="unavailable"] strong,
.dronecan-gps__layer[data-layer-status="disabled"] strong {
  color: var(--bench-red, #ec7171);
}

.dronecan-gps__identifier {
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

.dronecan-gps__state-detail {
  margin: 0;
  padding: 0.48rem 0.58rem;
  border-inline-start: 2px solid var(--bench-amber, #d6a54f);
  background: rgb(214 165 79 / 0.08);
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.68rem/1.45 var(--font-ui-sans);
}

.dronecan-gps__state-detail--blocked {
  border-inline-start-color: var(--bench-red, #ec7171);
  background: rgb(236 113 113 / 0.08);
}

.dronecan-gps__contracts {
  display: grid;
  grid-template-columns: 1fr;
  gap: 0.6rem;
}

.dronecan-gps__contracts > section,
.dronecan-gps__receive,
.dronecan-gps__prohibited {
  min-width: 0;
  border: 1px solid var(--bench-line, rgb(142 158 174 / 0.28));
  background: #0d1419;
}

.dronecan-gps h4 {
  gap: 0.38rem;
  margin: 0;
  padding: 0.5rem 0.58rem;
  border-bottom: 1px solid var(--bench-line, rgb(142 158 174 / 0.28));
  color: var(--color-text-secondary, #c2c9d8);
  font: 700 0.68rem/1.3 var(--font-ui-sans);
}

.dronecan-gps__facts {
  display: grid;
  grid-template-columns: 1fr;
  margin: 0;
}

.dronecan-gps__facts > div {
  min-width: 0;
  padding: 0.5rem 0.58rem;
  border-bottom: 1px solid rgb(142 158 174 / 0.13);
}

.dronecan-gps__facts dd {
  display: grid;
  gap: 0.12rem;
  min-width: 0;
  margin: 0.22rem 0 0;
  color: var(--color-text-primary, #edf1f7);
  font: 0.7rem/1.35 var(--font-ui-sans);
}

.dronecan-gps__facts small {
  color: var(--color-text-muted, #8f98a6);
  font-size: 0.61rem;
}

.dronecan-gps__receive-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.dronecan-gps__receive-grid > div {
  display: grid;
  gap: 0.12rem;
  min-width: 0;
  padding: 0.5rem 0.58rem;
  border-inline-end: 1px solid rgb(142 158 174 / 0.13);
  border-bottom: 1px solid rgb(142 158 174 / 0.13);
}

.dronecan-gps__receive-grid strong {
  color: var(--color-text-primary, #edf1f7);
  font:
    700 0.82rem/1.25 "JetBrains Mono",
    ui-monospace,
    monospace;
}

.dronecan-gps__receive-grid small {
  color: var(--color-text-muted, #8f98a6);
  font: 0.58rem/1.3 var(--font-ui-sans);
}

.dronecan-gps__policy,
.dronecan-gps__physical {
  gap: 0.52rem;
  padding: 0.58rem;
  border: 1px solid rgb(214 165 79 / 0.35);
  background: rgb(214 165 79 / 0.07);
  color: var(--bench-amber, #d6a54f);
}

.dronecan-gps__policy > div,
.dronecan-gps__physical > div {
  display: grid;
  gap: 0.14rem;
  min-width: 0;
}

.dronecan-gps__policy strong,
.dronecan-gps__physical strong {
  font: 700 0.67rem/1.3 var(--font-ui-sans);
}

.dronecan-gps__policy p,
.dronecan-gps__physical p {
  margin: 0;
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.63rem/1.4 var(--font-ui-sans);
}

.dronecan-gps__prohibited ul {
  display: grid;
  margin: 0;
  padding: 0;
  list-style: none;
}

.dronecan-gps__prohibited li {
  gap: 0.42rem;
  padding: 0.42rem 0.58rem;
  border-bottom: 1px solid rgb(142 158 174 / 0.13);
  color: var(--color-text-secondary, #c2c9d8);
  font: 0.65rem/1.4 var(--font-ui-sans);
}

.dronecan-gps__prohibited li svg {
  flex: 0 0 auto;
  color: var(--bench-red, #ec7171);
}

.dronecan-gps__provenance {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 0.28rem 0.55rem;
  align-items: baseline;
  padding-top: 0.2rem;
}

@container dronecan-gps (min-width: 42rem) {
  .dronecan-gps__layer-strip {
    grid-template-columns: repeat(5, minmax(0, 1fr));
  }

  .dronecan-gps__contracts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .dronecan-gps__facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .dronecan-gps__receive-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (max-width: 420px) {
  .dronecan-gps {
    padding: 0.65rem;
  }

  .dronecan-gps__header {
    align-items: flex-start;
    flex-direction: column;
  }

  .dronecan-gps__state {
    width: 100%;
  }

  .dronecan-gps__layer-strip,
  .dronecan-gps__contracts,
  .dronecan-gps__facts,
  .dronecan-gps__receive-grid {
    grid-template-columns: 1fr;
  }

  .dronecan-gps__provenance {
    grid-template-columns: 1fr;
  }
}
</style>
