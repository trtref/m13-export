<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { isAxiosError } from "axios";
import {
  AlertTriangle,
  ArrowDown,
  ArrowRight,
  CheckCircle2,
  CircuitBoard,
  Cpu,
  Database,
  Gauge,
  GitBranch,
  LoaderCircle,
  PackageCheck,
  RefreshCw,
  ShieldCheck,
} from "lucide-vue-next";

import {
  compileFlightGncPackage,
  listFlightGncPackages,
  signFlightGncPackage,
  type CompileFlightGncRequest,
  type FlightGncPackageRecord,
} from "@/api/flightPackages";
import { useI18n } from "@/i18n/useI18n";
import { useGncStore } from "@/stores/useGncStore";

const emit = defineEmits<{
  usePackage: [packageId: string];
}>();

const gnc = useGncStore();
const { t, isRtl } = useI18n();

const compiling = ref(false);
const signingId = ref<string | null>(null);
const loading = ref(true);
const sourceRefreshing = ref(true);
const compileError = ref<string | null>(null);
const sourceRefreshError = ref<string | null>(null);
const listError = ref<string | null>(null);
const signError = ref<string | null>(null);
const history = ref<FlightGncPackageRecord[]>([]);
const selectedId = ref<string | null>(null);
const boundPackageId = ref<string | null>(null);

const currentGncHash = computed(() =>
  sourceReady.value ? gnc.signedHash : null,
);

const currentHistory = computed(() => {
  const hash = currentGncHash.value;
  if (!hash) return [];
  return history.value.filter((record) => record.package.gnc_design_hash === hash);
});

const archivedMismatchCount = computed(() => {
  const hash = currentGncHash.value;
  if (!hash) return 0;
  return history.value.filter((record) => record.package.gnc_design_hash !== hash)
    .length;
});

const selected = computed(
  () =>
    currentHistory.value.find(
      (record) => record.package.package_id === selectedId.value,
    ) ?? null,
);

type RuntimeDomain =
  | "navigation"
  | "guidance"
  | "control"
  | "allocation"
  | "actuators"
  | "other";

interface RuntimeParameterView {
  path: string;
  leaf: string;
  value: number;
  unit: string;
  source: string;
}

interface RuntimeParameterGroup {
  domain: RuntimeDomain;
  label: string;
  description: string;
  parameters: RuntimeParameterView[];
}

const runtimeDomainOrder: RuntimeDomain[] = [
  "navigation",
  "guidance",
  "control",
  "allocation",
  "actuators",
  "other",
];

const runtimeDomainLabels: Record<RuntimeDomain, string> = {
  navigation: "Navigation",
  guidance: "Guidance",
  control: "Control",
  allocation: "Allocation",
  actuators: "Actuators",
  other: "Other",
};

const runtimeDomainDescriptions: Record<RuntimeDomain, string> = {
  navigation:
    "Estimator thresholds, covariance floors, and reacquire behavior carried into the flight runtime.",
  guidance:
    "Guidance-law constants and phase logic produced by the signed GNC configuration.",
  control:
    "Loop gains, authority limits, and controller schedules consumed by the onboard controller.",
  allocation:
    "Actuator mixing and fin realization values that bind controller output to hardware commands.",
  actuators:
    "Fin-servo dynamics and hard-stop limits used by the signed GNC design and carried into runtime authority.",
  other: "Typed runtime values that do not belong to the standard GNC domains.",
};

function runtimeDomain(path: string): RuntimeDomain {
  const [domain] = path.split(".", 1);
  return runtimeDomainOrder.includes(domain as RuntimeDomain)
    ? (domain as RuntimeDomain)
    : "other";
}

function runtimeLeaf(path: string): string {
  const dot = path.indexOf(".");
  return dot === -1 ? path : path.slice(dot + 1);
}

function formatRuntimeValue(value: number): string {
  if (Number.isInteger(value)) return String(value);
  return Number(value.toPrecision(6)).toString();
}

const runtimeGroups = computed<RuntimeParameterGroup[]>(() => {
  const rows = selected.value?.package.runtime_parameters ?? [];
  const byDomain = new Map<RuntimeDomain, RuntimeParameterView[]>(
    runtimeDomainOrder.map((domain) => [domain, []]),
  );
  for (const parameter of rows) {
    const domain = runtimeDomain(parameter.path);
    byDomain.get(domain)?.push({
      path: parameter.path,
      leaf: runtimeLeaf(parameter.path),
      value: parameter.value,
      unit: parameter.unit,
      source: parameter.source,
    });
  }
  return runtimeDomainOrder
    .map((domain) => ({
      domain,
      label: runtimeDomainLabels[domain],
      description: runtimeDomainDescriptions[domain],
      parameters: byDomain.get(domain) ?? [],
    }))
    .filter((group) => group.domain !== "other" || group.parameters.length > 0);
});

const runtimeDomainCounts = computed(() =>
  runtimeGroups.value.map((group) => ({
    domain: group.domain,
    label: group.label,
    count: group.parameters.length,
  })),
);

const sourceReady = computed(
  () =>
    gnc.serverId !== null && gnc.signedAt !== null && gnc.signedHash !== null,
);

const canCompile = computed(
  () => sourceReady.value && !sourceRefreshing.value && !compiling.value,
);

function requestBody(): CompileFlightGncRequest {
  if (!gnc.serverId) {
    throw new Error(t("flightGnc.source.missing"));
  }
  return {
    gnc_design_id: gnc.serverId,
  };
}

function errorMessage(error: unknown): string {
  if (isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === "string") return detail;
    if (detail && typeof detail === "object") {
      const typed = detail as {
        reason?: unknown;
        fields?: unknown;
        issues?: unknown;
        message?: unknown;
      };
      const reason = typed.reason;
      if (reason === "signed_gnc_qualification_missing") {
        return t("flightGnc.errors.qualificationMissing");
      }
      if (reason === "signed_gnc_qualification_invalid") {
        return t("flightGnc.errors.qualificationInvalid");
      }
      if (
        reason === "flight_gnc_fields_not_typed" &&
        Array.isArray(typed.fields)
      ) {
        return [
          typeof typed.message === "string"
            ? typed.message
            : "Flight GNC package cannot yet execute these signed fields.",
          typed.fields.map(String).join(", "),
        ].join(" ");
      }
      if (
        reason === "signed_gnc_schema_mismatch" &&
        Array.isArray(typed.issues)
      ) {
        const issueText = typed.issues
          .map((issue) => {
            if (!issue || typeof issue !== "object") return String(issue);
            const item = issue as { loc?: unknown; msg?: unknown };
            const loc = Array.isArray(item.loc)
              ? item.loc.map(String).join(".")
              : "signed GNC";
            return `${loc}: ${String(item.msg ?? "invalid")}`;
          })
          .join("; ");
        return [
          typeof typed.message === "string"
            ? typed.message
            : "Signed GNC schema mismatch.",
          issueText,
        ].join(" ");
      }
      if (typeof reason === "string") return reason.replaceAll("_", " ");
    }
    return error.message;
  }
  return error instanceof Error ? error.message : t("flightGnc.errors.unknown");
}

function replaceRecord(record: FlightGncPackageRecord): void {
  const index = history.value.findIndex(
    (row) => row.package.package_id === record.package.package_id,
  );
  if (index === -1) history.value.unshift(record);
  else history.value.splice(index, 1, record);
  selectedId.value = record.package.package_id;
}

function selectCurrentPackage(): void {
  if (
    selectedId.value &&
    currentHistory.value.some(
      (record) => record.package.package_id === selectedId.value,
    )
  ) {
    return;
  }
  selectedId.value = currentHistory.value[0]?.package.package_id ?? null;
  signError.value = null;
}

async function refreshSource(): Promise<boolean> {
  sourceRefreshing.value = true;
  sourceRefreshError.value = null;
  try {
    if (!gnc.serverId) return false;
    const refreshed = await gnc.rehydrateServerRecord();
    if (!refreshed) {
      sourceRefreshError.value =
        gnc.lastError ?? t("flightGnc.source.refreshFailed");
      return false;
    }
    return sourceReady.value;
  } catch (error) {
    sourceRefreshError.value = errorMessage(error);
    return false;
  } finally {
    sourceRefreshing.value = false;
  }
}

async function loadHistory(): Promise<void> {
  loading.value = true;
  listError.value = null;
  try {
    history.value = await listFlightGncPackages();
    selectCurrentPackage();
  } catch (error) {
    listError.value = errorMessage(error);
  } finally {
    loading.value = false;
  }
}

async function compilePackage(): Promise<void> {
  if (compiling.value || sourceRefreshing.value) return;
  compileError.value = null;
  signError.value = null;
  if (!(await refreshSource())) return;

  compiling.value = true;
  try {
    replaceRecord(await compileFlightGncPackage(requestBody()));
    await loadHistory();
  } catch (error) {
    compileError.value = errorMessage(error);
  } finally {
    compiling.value = false;
  }
}

async function signPackage(record: FlightGncPackageRecord): Promise<void> {
  if (record.status !== "compiled" || signingId.value) return;
  signingId.value = record.package.package_id;
  signError.value = null;
  try {
    replaceRecord(await signFlightGncPackage(record.package.package_id));
  } catch (error) {
    signError.value = errorMessage(error);
  } finally {
    signingId.value = null;
  }
}

function useInExecution(record: FlightGncPackageRecord): void {
  if (record.status !== "signed") return;
  boundPackageId.value = record.package.package_id;
  emit("usePackage", record.package.package_id);
}

function shortHash(value: string): string {
  if (value.length <= 22) return value;
  return `${value.slice(0, 10)}…${value.slice(-8)}`;
}

onMounted(() => {
  void refreshSource();
  void loadHistory();
});

watch(currentGncHash, () => {
  selectCurrentPackage();
});
</script>

<template>
  <section
    class="gnc-workflow"
    :dir="isRtl ? 'rtl' : 'ltr'"
    aria-labelledby="flight-gnc-title"
  >
    <header class="gnc-workflow-heading">
      <div>
        <p class="eyebrow text-accent">
          {{ t("flightGnc.kicker") }}
        </p>
        <h2 id="flight-gnc-title">
          {{ t("flightGnc.title") }}
        </h2>
        <p>{{ t("flightGnc.subtitle") }}</p>
      </div>
      <div class="authority-token">
        <ShieldCheck :size="15" />
        {{ t("flightGnc.independentSign") }}
      </div>
    </header>

    <div class="gnc-authoring-grid">
      <form
        class="gnc-compiler"
        data-testid="gnc-compiler"
        @submit.prevent="compilePackage"
      >
        <section
          class="inherited-source"
          data-testid="inherited-gnc-source"
          aria-labelledby="inherited-gnc-title"
        >
          <div class="source-heading">
            <div class="source-title">
              <span class="source-icon"><ShieldCheck :size="18" /></span>
              <div>
                <p class="eyebrow text-accent">
                  {{ t("flightGnc.source.kicker") }}
                </p>
                <h3 id="inherited-gnc-title">
                  {{ t("flightGnc.source.title") }}
                </h3>
              </div>
            </div>
            <div class="source-actions">
              <span
                class="source-status"
                :class="sourceReady ? 'ready' : 'blocked'"
                data-testid="inherited-gnc-status"
              >
                <LoaderCircle
                  v-if="sourceRefreshing"
                  :size="12"
                  class="animate-spin"
                />
                <CheckCircle2
                  v-else-if="sourceReady"
                  :size="12"
                />
                <AlertTriangle
                  v-else
                  :size="12"
                />
                {{
                  sourceRefreshing
                    ? t("flightGnc.source.refreshing")
                    : sourceReady
                      ? t("flightGnc.source.signedReady")
                      : t("flightGnc.source.notReady")
                }}
              </span>
              <button
                class="icon-action"
                type="button"
                :aria-label="t('flightGnc.source.refresh')"
                :disabled="sourceRefreshing"
                @click="refreshSource"
              >
                <RefreshCw
                  :size="14"
                  :class="sourceRefreshing ? 'animate-spin' : ''"
                />
              </button>
            </div>
          </div>

          <p class="source-provenance">
            {{ t("flightGnc.source.inherited") }}
          </p>

          <dl
            v-if="sourceReady"
            class="source-facts"
          >
            <div>
              <dt>{{ t("flightGnc.source.signedAt") }}</dt>
              <dd>{{ gnc.signedAt }}</dd>
            </div>
            <div>
              <dt>{{ t("flightGnc.source.signedHash") }}</dt>
              <dd>
                <code>{{ shortHash(gnc.signedHash ?? "") }}</code>
              </dd>
            </div>
            <div>
              <dt>{{ t("flightGnc.source.identity") }}</dt>
              <dd>{{ t("flightGnc.source.identityValue") }}</dd>
            </div>
          </dl>

          <div
            v-else-if="!sourceRefreshing"
            class="source-blocker"
            data-testid="gnc-source-blocker"
            role="alert"
          >
            <AlertTriangle :size="16" />
            <div>
              <strong>{{ t("flightGnc.source.blockedTitle") }}</strong>
              <p>{{ sourceRefreshError ?? t("flightGnc.source.missing") }}</p>
            </div>
          </div>
        </section>

        <section
          class="authority-rail"
          aria-label="GNC authority transformation"
        >
          <article class="rail-node inherited-node">
            <ShieldCheck :size="17" />
            <span>
              <small>01</small>
              <strong>{{ t("flightGnc.rail.signedDesign") }}</strong>
              <em>{{ t("flightGnc.rail.noReentry") }}</em>
            </span>
          </article>
          <div class="rail-connector">
            <ArrowRight
              class="wide-arrow"
              :size="17"
            />
            <ArrowDown
              class="narrow-arrow"
              :size="17"
            />
          </div>
          <article class="rail-node compiler-node">
            <Cpu :size="17" />
            <span>
              <small>02</small>
              <strong>{{ t("flightGnc.rail.serverCompiler") }}</strong>
              <em>{{ t("flightGnc.rail.derives") }}</em>
            </span>
          </article>
          <div class="rail-connector">
            <ArrowRight
              class="wide-arrow"
              :size="17"
            />
            <ArrowDown
              class="narrow-arrow"
              :size="17"
            />
          </div>
          <article class="rail-node package-node">
            <PackageCheck :size="17" />
            <span>
              <small>03</small>
              <strong>FlightGncPackage</strong>
              <em>{{ t("flightGnc.rail.durableRecord") }}</em>
            </span>
          </article>
        </section>

        <div class="derivation-strip">
          <span><GitBranch :size="13" />{{
            t("flightGnc.derives.algorithms")
          }}</span>
          <span><Gauge :size="13" />{{ t("flightGnc.derives.gains") }}</span>
          <span>{{ t("flightGnc.derives.guidance") }}</span>
          <span>{{ t("flightGnc.derives.sensors") }}</span>
          <span>{{ t("flightGnc.derives.runtime") }}</span>
        </div>

        <div class="later-stage-lane">
          <CircuitBoard :size="18" />
          <div>
            <strong>{{ t("flightGnc.later.title") }}</strong>
            <p>{{ t("flightGnc.later.body") }}</p>
          </div>
          <span>{{ t("flightGnc.later.badge") }}</span>
        </div>

        <div class="compile-strip">
          <div>
            <p class="eyebrow text-accent">
              {{ t("flightGnc.compile.kicker") }}
            </p>
            <p v-if="sourceRefreshing">
              {{ t("flightGnc.source.refreshingBody") }}
            </p>
            <p v-else-if="!sourceReady">
              {{ t("flightGnc.compile.blocked") }}
            </p>
            <p v-else>
              {{ t("flightGnc.compile.ready") }}
            </p>
          </div>
          <button
            class="primary-action"
            data-testid="compile-gnc-package"
            type="submit"
            :disabled="!canCompile"
          >
            <LoaderCircle
              v-if="compiling"
              :size="15"
              class="animate-spin"
            />
            <Cpu
              v-else
              :size="15"
            />
            {{
              compiling
                ? t("flightGnc.compile.compiling")
                : t("flightGnc.compile.action")
            }}
          </button>
        </div>
        <div
          v-if="compileError"
          class="error-banner"
          role="alert"
        >
          <AlertTriangle :size="15" />{{ compileError }}
        </div>
      </form>

      <aside
        class="gnc-register"
        :aria-label="t('flightGnc.register.aria')"
      >
        <div class="subheading">
          <div>
            <p class="eyebrow">
              {{ t("flightGnc.register.kicker") }}
            </p>
            <h3>{{ t("flightGnc.register.title") }}</h3>
          </div>
          <button
            class="secondary-action"
            type="button"
            :disabled="loading"
            @click="loadHistory"
          >
            <RefreshCw
              :size="13"
              :class="loading ? 'animate-spin' : ''"
            />
            {{ t("flightGnc.register.refresh") }}
          </button>
        </div>
        <div
          v-if="loading"
          class="empty-state"
        >
          <LoaderCircle
            :size="17"
            class="animate-spin"
          />
          {{ t("flightGnc.register.loading") }}
        </div>
        <div
          v-else-if="listError"
          class="empty-state text-danger"
          role="alert"
        >
          <AlertTriangle :size="17" />{{ listError }}
        </div>
        <div
          v-else-if="currentHistory.length === 0"
          class="empty-state"
          data-testid="gnc-register-current-empty"
        >
          <Database :size="17" />
          <span>
            {{
              sourceReady
                ? t("flightGnc.register.emptyForCurrent")
                : t("flightGnc.register.empty")
            }}
          </span>
          <small v-if="archivedMismatchCount > 0">
            {{
              t("flightGnc.register.archivedCount", {
                count: archivedMismatchCount,
              })
            }}
          </small>
        </div>
        <ul
          v-else
          class="gnc-history"
        >
          <li
            v-for="record in currentHistory"
            :key="record.package.package_id"
          >
            <button
              type="button"
              class="gnc-history-row"
              :class="{ selected: selectedId === record.package.package_id }"
              @click="
                selectedId = record.package.package_id;
                signError = null;
              "
            >
              <span
                class="status-chip"
                :class="`status-${record.status}`"
              >
                {{ t(`flightGnc.status.${record.status}`) }}
              </span>
              <span class="history-id">{{ record.package.package_id }}</span>
              <code>{{ shortHash(record.payload_sha256) }}</code>
            </button>
          </li>
        </ul>

        <div
          v-if="selected"
          class="selected-lifecycle"
          data-testid="selected-gnc-lifecycle"
        >
          <div class="selected-identity">
            <span>{{
              t("flightGnc.register.selected", { version: selected.version })
            }}</span>
            <strong>{{ selected.package.package_id }}</strong>
            <code>{{ selected.payload_sha256 }}</code>
            <small>{{
              t("flightGnc.register.compiledBy", {
                actor: selected.compiled_by,
              })
            }}</small>
            <small v-if="selected.status === 'signed'">
              {{
                t("flightGnc.register.signedBy", {
                  actor: selected.signed_by ?? "—",
                  role: selected.signer_role ?? "—",
                  time: selected.signed_at ?? "—",
                })
              }}
            </small>
            <small v-if="selected.status === 'revoked'">
              {{
                t("flightGnc.register.revokedBy", {
                  actor: selected.revoked_by ?? "—",
                  reason: selected.revocation_reason ?? "—",
                  time: selected.revoked_at ?? "—",
                })
              }}
            </small>
          </div>
          <div
            v-if="signError"
            class="error-banner"
            role="alert"
          >
            <AlertTriangle :size="15" />{{ signError }}
          </div>
          <div class="lifecycle-actions">
            <button
              v-if="selected.status === 'compiled'"
              class="sign-action"
              data-testid="sign-gnc-package"
              type="button"
              :disabled="signingId !== null"
              @click="signPackage(selected)"
            >
              <LoaderCircle
                v-if="signingId === selected.package.package_id"
                :size="14"
                class="animate-spin"
              />
              <ShieldCheck
                v-else
                :size="14"
              />
              <span>{{ t("flightGnc.register.sign") }}</span>
              <small>{{ t("flightGnc.register.signRole") }}</small>
            </button>
            <button
              v-if="selected.status === 'signed'"
              class="use-action"
              data-testid="use-gnc-package"
              type="button"
              @click="useInExecution(selected)"
            >
              <CheckCircle2 :size="14" />{{ t("flightGnc.register.use") }}
            </button>
            <p
              v-if="boundPackageId === selected.package.package_id"
              class="bound-notice"
            >
              <CheckCircle2 :size="13" />{{ t("flightGnc.register.bound") }}
            </p>
          </div>
        </div>
      </aside>
    </div>

    <section
      v-if="selected"
      class="package-facts"
      data-testid="gnc-package-facts"
    >
      <div class="facts-heading">
        <div>
          <p class="eyebrow">
            {{ t("flightGnc.facts.kicker") }}
          </p>
          <h3>{{ t("flightGnc.facts.title") }}</h3>
          <p>{{ t("flightGnc.facts.subtitle") }}</p>
        </div>
        <span
          class="status-chip"
          :class="`status-${selected.status}`"
        >
          {{ t(`flightGnc.status.${selected.status}`) }}
        </span>
      </div>

      <dl class="identity-facts">
        <div>
          <dt>{{ t("flightGnc.facts.packageId") }}</dt>
          <dd>{{ selected.package.package_id }}</dd>
        </div>
        <div>
          <dt>{{ t("flightGnc.facts.schema") }}</dt>
          <dd>{{ selected.package.schema_version }}</dd>
        </div>
        <div>
          <dt>{{ t("flightGnc.facts.createdAt") }}</dt>
          <dd>{{ selected.package.created_at }}</dd>
        </div>
        <div>
          <dt>{{ t("flightGnc.facts.compiler") }}</dt>
          <dd>{{ selected.package.compiler_version }}</dd>
        </div>
        <div>
          <dt>{{ t("flightGnc.facts.navigation") }}</dt>
          <dd>{{ selected.package.navigation_id }}</dd>
        </div>
        <div>
          <dt>{{ t("flightGnc.facts.control") }}</dt>
          <dd>{{ selected.package.control_id }}</dd>
        </div>
        <div>
          <dt>{{ t("flightGnc.facts.allocation") }}</dt>
          <dd>{{ selected.package.allocation_id }}</dd>
        </div>
        <div>
          <dt>{{ t("flightGnc.facts.topology") }}</dt>
          <dd>{{ selected.package.execution_topology }}</dd>
        </div>
      </dl>

      <div class="output-grid">
        <article class="output-block">
          <h4>
            {{
              t("flightGnc.facts.guidance", {
                count: selected.package.guidance_program.length,
              })
            }}
          </h4>
          <div
            v-if="selected.package.guidance_program.length"
            class="returned-rows"
          >
            <div
              v-for="(segment, index) in selected.package.guidance_program"
              :key="`${segment.law_id}-${index}`"
            >
              <strong>{{ segment.law_id }}</strong>
              <code>guard {{ segment.guard }} =
                {{
                  segment.guard_value === null ? "null" : segment.guard_value
                }}</code>
              <span>{{ segment.reference_epoch }} ·
                {{ segment.preactivation_policy }} ·
                {{ segment.reset_policy }}</span>
            </div>
          </div>
          <p
            v-else
            class="empty-inline"
          >
            {{ t("flightGnc.facts.noGuidance") }}
          </p>
        </article>

        <article class="output-block">
          <div class="runtime-heading">
            <div>
              <h4>
                {{
                  t("flightGnc.facts.parameters", {
                    count: selected.package.runtime_parameters.length,
                  })
                }}
              </h4>
              <p>{{ t("flightGnc.facts.runtimeSubtitle") }}</p>
            </div>
            <span class="runtime-source-chip">{{
              t("flightGnc.facts.runtimeSource")
            }}</span>
          </div>
          <div
            v-if="selected.package.runtime_parameters.length"
            class="runtime-console"
          >
            <div class="runtime-summary">
              <span
                v-for="group in runtimeDomainCounts"
                :key="group.domain"
                class="runtime-summary-chip"
                :class="`runtime-${group.domain}`"
              >
                <strong>{{ group.count }}</strong>{{ group.label }}
              </span>
            </div>

            <section
              v-for="group in runtimeGroups"
              :key="group.domain"
              class="runtime-group"
              :class="`runtime-${group.domain}`"
            >
              <header>
                <div>
                  <strong>{{ group.label }}</strong>
                  <p>{{ group.description }}</p>
                  <code
                    v-if="group.domain === 'allocation'"
                    class="runtime-backend-chip"
                  >
                    backend · {{ selected.package.allocation_id }}
                  </code>
                </div>
                <span>{{ group.parameters.length }}</span>
              </header>
              <div class="runtime-parameter-grid">
                <article
                  v-for="parameter in group.parameters"
                  :key="parameter.path"
                  class="runtime-parameter-card"
                >
                  <div>
                    <code>{{ parameter.leaf }}</code>
                    <small>{{ parameter.path }}</small>
                  </div>
                  <strong>
                    {{ formatRuntimeValue(parameter.value) }}
                    <small>{{ parameter.unit }}</small>
                  </strong>
                </article>
              </div>
              <p
                v-if="group.parameters.length === 0"
                class="runtime-group-empty"
              >
                {{ t("flightGnc.facts.noDomainParameters") }}
              </p>
            </section>
          </div>
          <p
            v-else
            class="empty-inline"
          >
            {{ t("flightGnc.facts.noParameters") }}
          </p>
        </article>

        <article class="output-block">
          <h4>
            {{
              t("flightGnc.facts.sensors", {
                count: selected.package.sensor_acceptance_matrix.length,
              })
            }}
          </h4>
          <div
            v-if="selected.package.sensor_acceptance_matrix.length"
            class="sensor-grid"
          >
            <span
              v-for="row in selected.package.sensor_acceptance_matrix"
              :key="`${row.phase}-${row.sensor}`"
              :class="row.accepted ? 'accepted' : 'rejected'"
            >{{ row.phase }} / {{ row.sensor }} ·
              {{
                row.accepted
                  ? t("flightGnc.facts.accepted")
                  : t("flightGnc.facts.rejected")
              }}</span>
          </div>
          <p
            v-else
            class="empty-inline"
          >
            {{ t("flightGnc.facts.noSensors") }}
          </p>
        </article>

        <article class="output-block">
          <h4>{{ t("flightGnc.facts.qualification") }}</h4>
          <dl class="compact-truth">
            <div>
              <dt>{{ t("flightGnc.facts.rates") }}</dt>
              <dd>
                nav {{ selected.package.scheduler_rates.nav_hz }} · guidance
                {{ selected.package.scheduler_rates.guidance_hz }} · control
                {{ selected.package.scheduler_rates.control_hz }} · allocation
                {{ selected.package.scheduler_rates.allocation_hz }} Hz
              </dd>
            </div>
            <div>
              <dt>{{ t("flightGnc.facts.envelope") }}</dt>
              <dd>
                alt {{ selected.package.qualified_envelope.altitude_m_min }}…{{
                  selected.package.qualified_envelope.altitude_m_max
                }}
                m · Mach {{ selected.package.qualified_envelope.mach_min }}…{{
                  selected.package.qualified_envelope.mach_max
                }}
                ·
                {{
                  selected.package.qualified_envelope.allowed_launch_modes.join(
                    ", ",
                  )
                }}
              </dd>
            </div>
            <div>
              <dt>{{ t("flightGnc.facts.models") }}</dt>
              <dd>{{ selected.package.derived_runtime_models.length }}</dd>
            </div>
          </dl>
        </article>
      </div>

      <dl class="hash-facts">
        <div>
          <dt>{{ t("flightGnc.facts.designHash") }}</dt>
          <dd>{{ selected.package.gnc_design_hash }}</dd>
        </div>
        <div>
          <dt>{{ t("flightGnc.facts.payloadHash") }}</dt>
          <dd>{{ selected.payload_sha256 }}</dd>
        </div>
      </dl>
    </section>
  </section>
</template>

<style scoped>
.gnc-workflow {
  @apply mt-6 overflow-hidden border border-white/[0.09] bg-white/[0.012];
}
.gnc-workflow-heading {
  @apply flex flex-col gap-3 border-b border-white/[0.08] bg-gradient-to-r from-accent/[0.055] via-transparent to-warning/[0.025] px-4 py-4 sm:flex-row sm:items-center sm:justify-between;
}
.gnc-workflow-heading h2 {
  @apply mt-1 font-display text-lg font-semibold text-text-primary sm:text-xl;
}
.gnc-workflow-heading p:not(.eyebrow) {
  @apply mt-1 max-w-3xl text-xs leading-5 text-text-secondary;
}
.authority-token {
  @apply inline-flex w-fit shrink-0 items-center gap-2 border border-warning/35 bg-warning/[0.06] px-3 py-2 font-sans text-[11px] font-semibold text-warning;
}
.eyebrow {
  @apply font-mono text-[9px] font-semibold uppercase tracking-[0.12em] text-text-muted;
}
.gnc-authoring-grid {
  @apply grid gap-px bg-white/[0.07];
}
.gnc-compiler,
.gnc-register {
  @apply min-w-0 bg-graphite;
}
.inherited-source {
  @apply border-b border-accent/20 bg-accent/[0.025] p-4;
}
.source-heading,
.source-title,
.source-actions,
.subheading,
.facts-heading {
  @apply flex items-center;
}
.source-heading,
.subheading,
.facts-heading {
  @apply justify-between gap-3;
}
.source-title {
  @apply min-w-0 gap-3;
}
.source-icon {
  @apply flex h-9 w-9 shrink-0 items-center justify-center border border-accent/30 bg-accent/[0.07] text-accent;
}
.source-title h3,
.subheading h3,
.facts-heading h3 {
  @apply mt-0.5 font-display text-sm font-semibold text-text-primary;
}
.source-actions {
  @apply shrink-0 gap-2;
}
.source-status {
  @apply inline-flex min-h-8 items-center gap-1.5 border px-2.5 font-mono text-[9px] font-semibold;
}
.source-status.ready {
  @apply border-success/35 bg-success/[0.06] text-success;
}
.source-status.blocked {
  @apply border-danger/35 bg-danger/[0.06] text-danger;
}
.icon-action {
  @apply flex h-8 w-8 items-center justify-center border border-white/[0.1] text-text-secondary transition-colors hover:border-accent/40 hover:text-accent focus:outline-none focus:ring-2 focus:ring-accent/35 disabled:cursor-not-allowed disabled:opacity-40;
}
.source-provenance {
  @apply mt-3 border-s-2 border-accent/50 ps-3 text-xs leading-5 text-text-secondary;
}
.source-facts {
  @apply mt-4 grid gap-px bg-white/[0.07] sm:grid-cols-3;
}
.source-facts > div {
  @apply min-w-0 bg-graphite/95 px-3 py-2.5;
}
.source-facts dt,
.identity-facts dt,
.compact-truth dt,
.hash-facts dt {
  @apply font-sans text-[9px] text-text-muted;
}
.source-facts dd {
  @apply mt-1 break-words font-sans text-[11px] text-text-primary;
}
.source-facts code {
  @apply font-mono text-accent;
}
.source-blocker {
  @apply mt-4 flex items-start gap-2 border border-danger/35 bg-danger/[0.07] px-3 py-3 text-danger;
}
.source-blocker svg {
  @apply mt-0.5 shrink-0;
}
.source-blocker strong {
  @apply font-display text-xs;
}
.source-blocker p {
  @apply mt-0.5 text-xs leading-5;
}
.authority-rail {
  @apply grid border-b border-white/[0.07] bg-black/15 p-4;
}
.rail-node {
  @apply flex min-w-0 items-start gap-3 border px-3 py-3;
}
.rail-node > svg {
  @apply mt-0.5 shrink-0;
}
.rail-node span {
  @apply grid min-w-0;
}
.rail-node small {
  @apply font-mono text-[8px] font-semibold;
}
.rail-node strong {
  @apply mt-0.5 font-display text-xs font-semibold text-text-primary;
}
.rail-node em {
  @apply mt-1 font-sans text-[9px] not-italic leading-4 text-text-muted;
}
.inherited-node,
.compiler-node {
  @apply border-accent/30 bg-accent/[0.035] text-accent;
}
.package-node {
  @apply border-success/25 bg-success/[0.025] text-success;
}
.rail-connector {
  @apply flex h-8 items-center justify-center text-accent;
}
.wide-arrow {
  @apply hidden;
}
.narrow-arrow {
  @apply block;
}
.derivation-strip {
  @apply flex flex-wrap gap-px border-b border-white/[0.07] bg-white/[0.055];
}
.derivation-strip span {
  @apply inline-flex flex-1 basis-36 items-center justify-center gap-1.5 bg-graphite px-3 py-2 font-sans text-[9px] text-text-secondary;
}
.later-stage-lane {
  @apply grid grid-cols-[auto_minmax(0,1fr)] items-center gap-3 border-b border-warning/20 bg-warning/[0.025] px-4 py-3 text-warning sm:grid-cols-[auto_minmax(0,1fr)_auto];
}
.later-stage-lane > svg {
  @apply shrink-0;
}
.later-stage-lane strong {
  @apply font-display text-xs;
}
.later-stage-lane p {
  @apply mt-0.5 text-[10px] leading-4 text-text-secondary;
}
.later-stage-lane > span {
  @apply col-start-2 w-fit border border-warning/30 px-2 py-1 font-mono text-[8px] font-semibold sm:col-auto;
}
.compile-strip {
  @apply flex flex-col gap-4 border-t border-accent/25 bg-accent/[0.035] p-4 sm:flex-row sm:items-center sm:justify-between;
}
.compile-strip p:not(.eyebrow) {
  @apply mt-1 max-w-3xl text-xs leading-5 text-text-secondary;
}
.secondary-action,
.primary-action,
.sign-action,
.use-action {
  @apply inline-flex min-h-9 items-center justify-center gap-2 border px-3 font-display text-xs font-semibold transition-colors focus:outline-none focus:ring-2 focus:ring-accent/35 disabled:cursor-not-allowed disabled:opacity-40;
}
.secondary-action {
  @apply border-white/[0.1] text-text-secondary hover:border-accent/40 hover:text-accent;
}
.primary-action {
  @apply shrink-0 border-accent bg-accent/15 text-accent hover:bg-accent/25;
}
.subheading {
  @apply border-b border-white/[0.07] px-4 py-3;
}
.empty-state {
  @apply flex items-center justify-center gap-2 px-4 py-10 text-center font-sans text-xs text-text-muted;
}
.gnc-history {
  @apply max-h-64 divide-y divide-white/[0.06] overflow-y-auto;
}
.gnc-history-row {
  @apply grid w-full grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-1.5 px-4 py-3 text-start transition-colors hover:bg-white/[0.025] sm:grid-cols-[auto_minmax(0,1fr)_auto];
}
.gnc-history-row.selected {
  @apply border-s-2 border-accent bg-accent/[0.05];
}
.history-id {
  @apply truncate font-mono text-[11px] text-text-primary;
}
.gnc-history-row code {
  @apply col-start-2 font-mono text-[9px] text-text-muted sm:col-auto;
}
.selected-lifecycle {
  @apply border-t border-white/[0.08];
}
.selected-identity {
  @apply grid gap-1 px-4 py-3;
}
.selected-identity span {
  @apply font-mono text-[9px] text-text-muted;
}
.selected-identity strong {
  @apply break-all font-mono text-[11px] text-text-primary;
}
.selected-identity code {
  @apply break-all font-mono text-[9px] text-text-muted;
}
.selected-identity small {
  @apply break-all font-sans text-[9px] leading-4 text-text-muted;
}
.lifecycle-actions {
  @apply grid gap-2 border-t border-white/[0.06] p-4;
}
.sign-action {
  @apply w-full flex-wrap justify-start border-warning/45 bg-warning/[0.07] text-warning hover:bg-warning/[0.12];
}
.sign-action small {
  @apply ms-auto font-sans text-[9px] font-normal text-text-secondary;
}
.use-action {
  @apply w-full border-success/45 bg-success/[0.07] text-success hover:bg-success/[0.12];
}
.bound-notice {
  @apply flex items-center gap-2 border-s-2 border-success/50 px-3 py-2 font-sans text-[10px] text-success;
}
.error-banner {
  @apply flex items-start gap-2 border border-danger/35 bg-danger/[0.08] px-4 py-3 font-sans text-xs leading-5 text-danger;
}
.error-banner svg {
  @apply mt-0.5 shrink-0;
}
.status-chip {
  @apply inline-flex w-fit items-center border px-2 py-1 font-mono text-[9px] font-semibold uppercase tracking-wider;
}
.status-compiled {
  @apply border-warning/30 bg-warning/[0.07] text-warning;
}
.status-signed {
  @apply border-success/30 bg-success/[0.07] text-success;
}
.status-revoked {
  @apply border-danger/30 bg-danger/[0.07] text-danger;
}
.package-facts {
  @apply border-t border-white/[0.09] bg-black/10;
}
.facts-heading {
  @apply px-4 py-4;
}
.facts-heading > div > p:not(.eyebrow) {
  @apply mt-1 text-[10px] leading-4 text-text-muted;
}
.identity-facts {
  @apply grid gap-px border-y border-white/[0.07] bg-white/[0.06] sm:grid-cols-2 lg:grid-cols-4;
}
.identity-facts > div {
  @apply min-w-0 bg-graphite px-4 py-3;
}
.identity-facts dd {
  @apply mt-1 break-all font-mono text-[10px] text-accent;
}
.output-grid {
  @apply grid gap-px bg-white/[0.06] lg:grid-cols-2;
}
.output-block {
  @apply min-w-0 bg-graphite px-4 py-4;
}
.output-block h4 {
  @apply font-display text-xs font-semibold text-text-secondary;
}
.runtime-heading {
  @apply flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between;
}
.runtime-heading p {
  @apply mt-1 max-w-xl text-[10px] leading-4 text-text-muted;
}
.runtime-source-chip {
  @apply inline-flex w-fit shrink-0 border border-accent/30 bg-accent/[0.06] px-2.5 py-1 font-sans text-[10px] text-accent;
}
.runtime-console {
  @apply mt-3 grid gap-3;
}
.runtime-summary {
  @apply flex flex-wrap gap-1.5;
}
.runtime-summary-chip {
  @apply inline-flex items-center gap-1.5 border bg-white/[0.025] px-2.5 py-1.5 font-sans text-[10px] text-text-secondary;
}
.runtime-summary-chip strong {
  @apply font-mono text-[11px] text-text-primary;
}
.runtime-group {
  @apply overflow-hidden border bg-black/10;
}
.runtime-group > header {
  @apply flex items-start justify-between gap-3 border-b px-3 py-3;
}
.runtime-group > header strong {
  @apply font-display text-xs font-semibold text-text-primary;
}
.runtime-group > header p {
  @apply mt-1 max-w-2xl text-[10px] leading-4 text-text-muted;
}
.runtime-backend-chip {
  @apply mt-2 inline-flex w-fit border border-white/[0.1] bg-black/20 px-2 py-1 font-mono text-[9px] text-text-secondary;
}
.runtime-group > header > span {
  @apply shrink-0 rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold;
}
.runtime-parameter-grid {
  @apply grid gap-px bg-white/[0.055] sm:grid-cols-2 xl:grid-cols-3;
}
.runtime-parameter-card {
  @apply flex min-w-0 items-start justify-between gap-3 bg-graphite/95 px-3 py-2.5 transition-colors hover:bg-white/[0.03];
}
.runtime-parameter-card > div {
  @apply min-w-0;
}
.runtime-parameter-card code {
  @apply block truncate font-mono text-[10px] text-text-primary;
}
.runtime-parameter-card small {
  @apply mt-1 block truncate font-mono text-[8px] text-text-muted;
}
.runtime-parameter-card > strong {
  @apply inline-flex max-w-[45%] shrink-0 items-baseline gap-1 rounded-full border border-white/[0.08] bg-black/25 px-2 py-1 text-end font-mono text-[10px] font-semibold text-text-primary;
}
.runtime-parameter-card > strong small {
  @apply mt-0 text-[8px] text-text-muted;
}
.runtime-group-empty {
  @apply border-t border-white/[0.055] bg-black/10 px-3 py-3 text-[10px] leading-4 text-text-muted;
}
.runtime-navigation {
  @apply border-accent/25;
}
.runtime-navigation > header,
.runtime-summary-chip.runtime-navigation {
  @apply border-accent/25 bg-accent/[0.035] text-accent;
}
.runtime-guidance {
  @apply border-success/25;
}
.runtime-guidance > header,
.runtime-summary-chip.runtime-guidance {
  @apply border-success/25 bg-success/[0.035] text-success;
}
.runtime-control {
  @apply border-warning/25;
}
.runtime-control > header,
.runtime-summary-chip.runtime-control {
  @apply border-warning/25 bg-warning/[0.035] text-warning;
}
.runtime-allocation,
.runtime-other {
  @apply border-white/[0.12];
}
.runtime-allocation > header,
.runtime-other > header,
.runtime-summary-chip.runtime-allocation,
.runtime-summary-chip.runtime-other {
  @apply border-white/[0.12] bg-white/[0.035] text-text-secondary;
}
.returned-rows,
.parameter-grid,
.compact-truth {
  @apply mt-3 divide-y divide-white/[0.055] border border-white/[0.06];
}
.returned-rows > div,
.parameter-grid > div,
.compact-truth > div {
  @apply grid gap-1 px-3 py-2;
}
.returned-rows strong,
.parameter-grid strong {
  @apply font-mono text-[10px] font-semibold text-text-primary;
}
.returned-rows code,
.parameter-grid code {
  @apply break-all font-mono text-[9px] text-accent;
}
.returned-rows span,
.parameter-grid span,
.empty-inline {
  @apply font-sans text-[9px] leading-4 text-text-muted;
}
.empty-inline {
  @apply mt-3;
}
.sensor-grid {
  @apply mt-3 flex flex-wrap gap-1.5;
}
.sensor-grid span {
  @apply border px-2 py-1 font-mono text-[8px];
}
.sensor-grid .accepted {
  @apply border-success/25 text-success;
}
.sensor-grid .rejected {
  @apply border-danger/25 text-danger;
}
.compact-truth dd {
  @apply mt-0.5 font-mono text-[9px] leading-4 text-text-primary;
}
.hash-facts {
  @apply grid gap-px border-t border-white/[0.07] bg-white/[0.06] md:grid-cols-2;
}
.hash-facts > div {
  @apply min-w-0 bg-graphite px-4 py-3;
}
.hash-facts dd {
  @apply mt-1 break-all font-mono text-[9px] text-accent;
}
.gnc-workflow[dir="rtl"] .eyebrow,
.gnc-workflow[dir="rtl"] .status-chip {
  letter-spacing: normal;
  text-transform: none;
}
.gnc-workflow[dir="rtl"] .wide-arrow {
  transform: rotate(180deg);
}

@media (min-width: 768px) {
  .authority-rail {
    grid-template-columns: minmax(0, 1fr) 42px minmax(0, 1fr) 42px minmax(
        0,
        1fr
      );
  }
  .rail-connector {
    height: auto;
  }
  .wide-arrow {
    display: block;
  }
  .narrow-arrow {
    display: none;
  }
}

@media (min-width: 1280px) {
  .gnc-authoring-grid {
    grid-template-columns: minmax(0, 1.7fr) minmax(320px, 0.8fr);
  }
}

@media (max-width: 639px) {
  .source-heading {
    @apply items-start;
  }
  .source-actions {
    @apply flex-col items-end;
  }
  .secondary-action,
  .primary-action,
  .sign-action,
  .use-action,
  .gnc-history-row {
    min-height: 44px;
  }
  .sign-action small {
    @apply w-full text-start;
  }
}
</style>
