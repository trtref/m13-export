<script setup lang="ts">
import { computed } from "vue";
import { AlertTriangle, CheckCircle2, CircleDashed } from "lucide-vue-next";

import { t, useLocale } from "@/i18n/useI18n";
import type {
  NavigationMeasurementFreshnessLite,
  NavigationSubsystemNodeHealthLite,
} from "@/lib/mock-telemetry";

const props = defineProps<{
  node: NavigationSubsystemNodeHealthLite | null;
}>();
const locale = useLocale();

type Verdict = "valid" | "invalid" | "unavailable";
type Sensor = NavigationMeasurementFreshnessLite["sensor"];

const SENSOR_ORDER: readonly Sensor[] = ["gps", "imu", "baro", "mag"];

const verdict = computed<Verdict>(() => {
  if (props.node?.navigation_usable == null) return "unavailable";
  return props.node.navigation_usable ? "valid" : "invalid";
});

const evidenceBySensor = computed(
  () =>
    new Map(
      (props.node?.measurement_freshness ?? []).map((row) => [row.sensor, row]),
    ),
);

function evidence(sensor: Sensor): NavigationMeasurementFreshnessLite | null {
  return evidenceBySensor.value.get(sensor) ?? null;
}

function hasTime(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

function formatTime(value: number | null | undefined): string {
  return hasTime(value) ? value.toFixed(3) : "";
}

function sensorLabel(sensor: Sensor): string {
  return t(`gncLiveLab.subsystemHealth.sensor.${sensor}`);
}

function stateValidLabel(): string {
  if (props.node?.navigation_state_valid == null) {
    return t("gncLiveLab.subsystemHealth.navigationEvidence.unavailableValue");
  }
  return props.node.navigation_state_valid
    ? t("gncLiveLab.subsystemHealth.booleanTrue")
    : t("gncLiveLab.subsystemHealth.booleanFalse");
}

function reasonNameParts(name: string): string[] {
  return name.split("_");
}

function hasMoreReasonParts(name: string, index: number): boolean {
  return index < reasonNameParts(name).length - 1;
}
</script>

<template>
  <section
    class="mx-1 mt-1 shrink-0 overflow-hidden border bg-graphite-deeper/70"
    :class="{
      'border-red-500/70 shadow-[inset_3px_0_0_0_rgb(239_68_68)]':
        verdict === 'invalid',
      'border-emerald-500/45 shadow-[inset_3px_0_0_0_rgb(16_185_129)]':
        verdict === 'valid',
      'border-line/60 shadow-[inset_3px_0_0_0_rgb(107_114_128)]':
        verdict === 'unavailable',
    }"
    :role="verdict === 'invalid' ? 'alert' : 'status'"
    :aria-label="
      t('gncLiveLab.subsystemHealth.navigationEvidence.ariaLabel', {
        verdict: t(`gncLiveLab.subsystemHealth.navigationEvidence.${verdict}`),
      })
    "
    data-testid="gnc-navigation-validity-evidence"
    :data-verdict="verdict"
  >
    <div
      class="grid gap-x-3 gap-y-2 border-b border-line/45 px-3 py-2 sm:grid-cols-[minmax(9rem,0.8fr)_minmax(0,1.8fr)]"
    >
      <div class="flex min-w-0 items-center gap-2">
        <AlertTriangle
          v-if="verdict === 'invalid'"
          class="h-4 w-4 shrink-0 text-red-400"
          aria-hidden="true"
        />
        <CheckCircle2
          v-else-if="verdict === 'valid'"
          class="h-4 w-4 shrink-0 text-emerald-400"
          aria-hidden="true"
        />
        <CircleDashed
          v-else
          class="h-4 w-4 shrink-0 text-text-tertiary"
          aria-hidden="true"
        />
        <div class="min-w-0">
          <p
            class="text-[10px] text-text-tertiary"
            :class="locale === 'en' ? 'uppercase tracking-[0.12em]' : ''"
          >
            {{ t("gncLiveLab.subsystemHealth.navigationEvidence.title") }}
          </p>
          <p
            class="font-mono text-sm font-semibold tabular-nums"
            :class="{
              'text-red-300': verdict === 'invalid',
              'text-emerald-300': verdict === 'valid',
              'text-text-secondary': verdict === 'unavailable',
            }"
            data-testid="gnc-nav-validity-verdict"
          >
            {{ t(`gncLiveLab.subsystemHealth.navigationEvidence.${verdict}`) }}
          </p>
        </div>
      </div>

      <dl
        class="grid min-w-0 grid-cols-2 gap-x-3 gap-y-1 text-[11px] lg:grid-cols-4"
      >
        <div class="min-w-0">
          <dt class="text-text-tertiary">
            {{ t("gncLiveLab.subsystemHealth.navigationEvidence.stateValid") }}
          </dt>
          <dd
            class="font-mono tabular-nums text-text-secondary"
            data-testid="gnc-nav-state-valid"
          >
            {{ stateValidLabel() }}
          </dd>
        </div>
        <div class="min-w-0">
          <dt class="text-text-tertiary">
            {{
              t("gncLiveLab.subsystemHealth.navigationEvidence.failureReason")
            }}
          </dt>
          <dd
            class="flex min-w-0 flex-wrap items-baseline gap-x-1 font-mono tabular-nums text-text-secondary"
            data-testid="gnc-nav-failure-reason"
          >
            <template v-if="props.node?.navigation_failure_reason != null">
              <bdi>{{ props.node.navigation_failure_reason }}</bdi>
              <span aria-hidden="true">·</span>
              <bdi
                class="min-w-0 text-text-tertiary"
                :data-reason-token="props.node.navigation_failure_reason_name"
              >
                <template
                  v-for="(part, index) in reasonNameParts(
                    props.node.navigation_failure_reason_name,
                  )"
                  :key="`${part}-${index}`"
                >
                  {{ part
                  }}<template
                    v-if="
                      hasMoreReasonParts(
                        props.node.navigation_failure_reason_name,
                        index,
                      )
                    "
                    >_<wbr />
                  </template>
                </template>
              </bdi>
            </template>
            <span v-else>
              {{
                t(
                  "gncLiveLab.subsystemHealth.navigationEvidence.unavailableValue",
                )
              }}
            </span>
          </dd>
        </div>
        <div class="min-w-0">
          <dt class="text-text-tertiary">
            {{
              t("gncLiveLab.subsystemHealth.navigationEvidence.invalidSince")
            }}
          </dt>
          <dd
            class="font-mono tabular-nums text-text-secondary"
            data-testid="gnc-nav-invalid-since"
          >
            <bdi v-if="hasTime(props.node?.first_invalid_time_s)">
              t={{ formatTime(props.node?.first_invalid_time_s) }} s
            </bdi>
            <span v-else>
              {{
                t(
                  "gncLiveLab.subsystemHealth.navigationEvidence.unavailableValue",
                )
              }}
            </span>
          </dd>
        </div>
        <div class="min-w-0">
          <dt class="text-text-tertiary">
            {{ t("gncLiveLab.subsystemHealth.navigationEvidence.lastValid") }}
          </dt>
          <dd
            class="font-mono tabular-nums text-text-secondary"
            data-testid="gnc-nav-last-valid"
          >
            <bdi v-if="hasTime(props.node?.last_valid_time_s)">
              t={{ formatTime(props.node?.last_valid_time_s) }} s
            </bdi>
            <span v-else>
              {{
                t(
                  "gncLiveLab.subsystemHealth.navigationEvidence.unavailableValue",
                )
              }}
            </span>
          </dd>
        </div>
      </dl>
    </div>

    <div class="px-3 py-2">
      <div
        class="mb-2 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 text-[10px]"
      >
        <p
          class="text-text-tertiary"
          :class="locale === 'en' ? 'uppercase tracking-[0.1em]' : ''"
        >
          {{
            t("gncLiveLab.subsystemHealth.navigationEvidence.sensorEvidence")
          }}
        </p>
        <p class="text-text-tertiary">
          {{
            t(
              "gncLiveLab.subsystemHealth.navigationEvidence.measurementReference",
            )
          }}
          <bdi
            v-if="hasTime(props.node?.measurement_time_reference_s)"
            class="font-mono tabular-nums text-text-secondary"
            data-testid="gnc-nav-measurement-reference"
          >
            t={{ formatTime(props.node?.measurement_time_reference_s) }} s
          </bdi>
          <span v-else class="font-mono text-text-secondary">
            {{
              t(
                "gncLiveLab.subsystemHealth.navigationEvidence.unavailableValue",
              )
            }}
          </span>
        </p>
      </div>

      <ul
        class="flex snap-x snap-mandatory gap-px overflow-x-auto overflow-y-hidden border border-line/40 bg-line/40 [scrollbar-color:rgba(79,184,214,0.45)_transparent] [scrollbar-width:thin]"
        role="region"
        :aria-label="
          t('gncLiveLab.subsystemHealth.navigationEvidence.sensorEvidence')
        "
        tabindex="0"
        data-layout-contract="horizontal-sensor-evidence"
      >
        <li
          v-for="sensor in SENSOR_ORDER"
          :key="sensor"
          class="w-[11.5rem] min-w-[11.5rem] shrink-0 snap-start bg-graphite-deeper px-2.5 py-2 xl:min-w-0 xl:flex-1"
          :data-sensor="sensor"
        >
          <div class="mb-1 flex items-center justify-between gap-2">
            <span class="text-[11px] font-semibold text-text-secondary">
              {{ sensorLabel(sensor) }}
            </span>
            <span
              v-if="!evidence(sensor)"
              class="text-[10px] text-text-tertiary"
            >
              {{
                t("gncLiveLab.subsystemHealth.navigationEvidence.unavailable")
              }}
            </span>
            <span
              v-else-if="!evidence(sensor)!.supported"
              class="text-[10px] text-amber-300"
              data-sensor-state="unsupported"
            >
              {{
                t("gncLiveLab.subsystemHealth.navigationEvidence.unsupported")
              }}
            </span>
            <span
              v-else-if="evidence(sensor)!.last_accepted_time_s == null"
              class="text-[10px] text-text-tertiary"
              data-sensor-state="never-accepted"
            >
              {{
                t("gncLiveLab.subsystemHealth.navigationEvidence.neverAccepted")
              }}
            </span>
            <span v-else class="text-[10px] text-emerald-300">
              {{ t("gncLiveLab.subsystemHealth.navigationEvidence.accepted") }}
            </span>
          </div>
          <dl
            class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 gap-y-0.5 text-[10px]"
          >
            <dt class="text-text-tertiary">
              {{
                t("gncLiveLab.subsystemHealth.navigationEvidence.lastAccepted")
              }}
            </dt>
            <dd
              class="truncate text-end font-mono tabular-nums text-text-secondary"
            >
              <bdi v-if="hasTime(evidence(sensor)?.last_accepted_time_s)">
                t={{ formatTime(evidence(sensor)?.last_accepted_time_s) }} s
              </bdi>
              <span v-else>
                {{
                  t(
                    "gncLiveLab.subsystemHealth.navigationEvidence.unavailableValue",
                  )
                }}
              </span>
            </dd>
            <dt class="text-text-tertiary">
              {{ t("gncLiveLab.subsystemHealth.navigationEvidence.age") }}
            </dt>
            <dd
              class="truncate text-end font-mono tabular-nums text-text-secondary"
            >
              <bdi v-if="hasTime(evidence(sensor)?.age_s)">
                {{ formatTime(evidence(sensor)?.age_s) }} s
              </bdi>
              <span v-else>
                {{
                  t(
                    "gncLiveLab.subsystemHealth.navigationEvidence.unavailableValue",
                  )
                }}
              </span>
            </dd>
            <dt class="text-text-tertiary">
              {{
                t("gncLiveLab.subsystemHealth.navigationEvidence.statusCode")
              }}
            </dt>
            <dd class="text-end font-mono tabular-nums text-text-secondary">
              <bdi>{{ evidence(sensor)?.last_status ?? "—" }}</bdi>
            </dd>
          </dl>
        </li>
      </ul>
    </div>
  </section>
</template>
