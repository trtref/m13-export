<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from "vue";
import { FileJson, FolderOpen, RefreshCw, Upload, X } from "lucide-vue-next";

import * as mcapApi from "@/api/mcap";
import * as simApi from "@/api/sim";
import { fetchRocketSpec } from "@/api/rockets";
import { vehicleDraftFromSpec } from "@/composers/specToDraft";
import { t } from "@/i18n/useI18n";
import { deepClone } from "@/lib/deepClone";
import type { TelemetryDataset } from "@/lib/mock-telemetry";
import type { ReplayAxisConvention } from "@/lib/replayAxisConvention";
import { mcapToTelemetryDataset } from "@/lib/mcap-to-telemetry";
import {
  rebasePlaceholderExternalReplay,
  type AuthoredLaunchSite,
} from "@/lib/cesium/replayLaunchSite";
import {
  assertExternalTelemetryDataset,
  runHasRecordedGeodeticHistory,
  useSimStore,
  type ExternalReplayVisualSelection,
} from "@/stores/useSimStore";
import { useRocketStore } from "@/stores/useRocketStore";
import { useVehicleStore } from "@/stores/useVehicleStore";

type ValidatedCandidate =
  | {
      kind: "run-response";
      label: string;
      run: simApi.RunResponse;
      importedVehicleId: string | null;
      geodeticOrigin: "recorded" | "mission-rebased";
    }
  | {
      kind: "telemetry-archive";
      label: string;
      dataset: TelemetryDataset;
      importedVehicleId: null;
      geodeticOrigin: "recorded" | "mission-rebased";
    };

const props = defineProps<{
  launchSite: AuthoredLaunchSite | null;
}>();

const sim = useSimStore();
const rocketStore = useRocketStore();
const vehicle = useVehicleStore();
const open = ref(false);
const opener = ref<HTMLButtonElement | null>(null);
const closeButton = ref<HTMLButtonElement | null>(null);
const responseInput = ref<HTMLInputElement | null>(null);
const archiveInput = ref<HTMLInputElement | null>(null);
const archives = ref<mcapApi.ArchiveSummary[]>([]);
const selectedArchiveId = ref("");
const listLoading = ref(false);
const busy = ref<"response" | "upload" | "archive" | null>(null);
const errorMessage = ref("");
const candidate = ref<ValidatedCandidate | null>(null);
const selectedVisualKey = ref("");
const selectedAxisConvention = ref<ReplayAxisConvention>("ned-frd");
let operationGeneration = 0;

const currentVehicleLabel = computed(() =>
  vehicle.draft.name.trim() || t("cinemaBody.externalCurrentVehicle"),
);

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function operationIsCurrent(generation: number): boolean {
  return open.value && generation === operationGeneration;
}

function requireLaunchSite(): AuthoredLaunchSite {
  if (!props.launchSite) {
    throw new TypeError(
      "Mission launch site is required before importing external telemetry",
    );
  }
  return props.launchSite;
}

async function refreshArchives(): Promise<void> {
  const generation = ++operationGeneration;
  listLoading.value = true;
  errorMessage.value = "";
  try {
    const response = await mcapApi.listArchives();
    if (!operationIsCurrent(generation)) return;
    archives.value = response.archives;
    if (!response.archives.some((archive) => archive.archive_id === selectedArchiveId.value)) {
      selectedArchiveId.value = response.archives[0]?.archive_id ?? "";
    }
  } catch (error) {
    if (operationIsCurrent(generation)) errorMessage.value = errorText(error);
  } finally {
    if (operationIsCurrent(generation)) listLoading.value = false;
  }
}

async function showImporter(): Promise<void> {
  open.value = true;
  errorMessage.value = "";
  candidate.value = null;
  selectedVisualKey.value = "";
  selectedAxisConvention.value = "ned-frd";
  await nextTick();
  closeButton.value?.focus();
  try {
    await rocketStore.ensureLoaded();
  } catch (error) {
    errorMessage.value = errorText(error);
  }
  void refreshArchives();
}

function closeImporter(): void {
  operationGeneration += 1;
  open.value = false;
  busy.value = null;
  listLoading.value = false;
  errorMessage.value = "";
  candidate.value = null;
  selectedVisualKey.value = "";
  selectedAxisConvention.value = "ned-frd";
  if (responseInput.value) responseInput.value.value = "";
  if (archiveInput.value) archiveInput.value.value = "";
  void nextTick(() => opener.value?.focus());
}

function onDialogKeydown(event: KeyboardEvent): void {
  if (event.key !== "Escape") return;
  event.preventDefault();
  closeImporter();
}

async function importRunResponse(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  const generation = ++operationGeneration;
  busy.value = "response";
  errorMessage.value = "";
  try {
    const parsed = JSON.parse(await file.text()) as simApi.RunResponse;
    if (!operationIsCurrent(generation)) return;
    const launchSite = requireLaunchSite();
    const dataset = simApi.mapRunResponse(parsed, {
      lat: launchSite.lat_deg,
      lon: launchSite.lon_deg,
      alt: launchSite.alt_m,
    });
    assertExternalTelemetryDataset(dataset);
    const importedVehicleId = parsed.run_snapshot?.vehicle_id ?? null;
    candidate.value = {
      kind: "run-response",
      label: file.name,
      run: parsed,
      importedVehicleId,
      geodeticOrigin: runHasRecordedGeodeticHistory(parsed)
        ? "recorded"
        : "mission-rebased",
    };
    if (importedVehicleId && vehicle.signedAt && vehicle.serverId === importedVehicleId) {
      selectedVisualKey.value = "current";
    } else if (importedVehicleId && rocketStore.rockets.some((rocket) => rocket.id === importedVehicleId)) {
      selectedVisualKey.value = `catalog:${importedVehicleId}`;
    } else {
      selectedVisualKey.value = "";
    }
  } catch (error) {
    if (operationIsCurrent(generation)) errorMessage.value = errorText(error);
  } finally {
    if (operationIsCurrent(generation)) busy.value = null;
    input.value = "";
  }
}

async function uploadArchive(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  const generation = ++operationGeneration;
  busy.value = "upload";
  errorMessage.value = "";
  try {
    const uploaded = await mcapApi.uploadFile(file, file.name);
    if (!operationIsCurrent(generation)) return;
    const response = await mcapApi.listArchives();
    if (!operationIsCurrent(generation)) return;
    archives.value = response.archives;
    selectedArchiveId.value = uploaded.archive_id;
  } catch (error) {
    if (operationIsCurrent(generation)) errorMessage.value = errorText(error);
  } finally {
    if (operationIsCurrent(generation)) busy.value = null;
    input.value = "";
  }
}

async function loadSelectedArchive(): Promise<void> {
  if (!selectedArchiveId.value) return;
  const generation = ++operationGeneration;
  busy.value = "archive";
  errorMessage.value = "";
  try {
    const [summary, records] = await Promise.all([
      mcapApi.getArchive(selectedArchiveId.value),
      mcapApi.fetchAllRecords(selectedArchiveId.value),
    ]);
    const converted = mcapToTelemetryDataset(records, summary);
    const rebased = rebasePlaceholderExternalReplay(
      converted.dataset,
      requireLaunchSite(),
    );
    if (!operationIsCurrent(generation)) return;
    assertExternalTelemetryDataset(rebased.dataset);
    candidate.value = {
      kind: "telemetry-archive",
      label: converted.label,
      dataset: rebased.dataset,
      importedVehicleId: null,
      geodeticOrigin: rebased.geodeticOrigin,
    };
    selectedVisualKey.value = "";
  } catch (error) {
    if (operationIsCurrent(generation)) errorMessage.value = errorText(error);
  } finally {
    if (operationIsCurrent(generation)) busy.value = null;
  }
}

async function viewFlight(): Promise<void> {
  const pending = candidate.value;
  const visualKey = selectedVisualKey.value;
  if (!pending || !visualKey) return;
  const generation = ++operationGeneration;
  busy.value = "archive";
  errorMessage.value = "";
  try {
    let visualSelection: ExternalReplayVisualSelection;
    if (visualKey === "current") {
      visualSelection = {
        source: "current",
        id: vehicle.serverId,
        label: currentVehicleLabel.value,
        identityMatch: Boolean(
          pending.importedVehicleId &&
          vehicle.signedAt &&
          pending.importedVehicleId === vehicle.serverId,
        ),
        axisConvention: selectedAxisConvention.value,
        draft: deepClone(vehicle.draft),
      };
    } else {
      const catalogId = visualKey.replace(/^catalog:/u, "");
      const rocket = rocketStore.rockets.find((item) => item.id === catalogId);
      if (!rocket) throw new TypeError(`Unknown catalog vehicle: ${catalogId}`);
      const spec = await fetchRocketSpec(catalogId, rocket.display_name);
      if (!operationIsCurrent(generation)) return;
      visualSelection = {
        source: "catalog",
        id: catalogId,
        label: rocket.display_name,
        identityMatch: pending.importedVehicleId === catalogId,
        axisConvention: selectedAxisConvention.value,
        draft: vehicleDraftFromSpec(spec),
      };
    }
    if (pending.kind === "run-response") {
      sim.loadFromResponseFile(
        pending.run,
        pending.label,
        requireLaunchSite(),
        visualSelection,
      );
    } else {
      sim.loadExternalTelemetryDataset(
        pending.dataset,
        pending.label,
        pending.geodeticOrigin,
        visualSelection,
      );
    }
    closeImporter();
  } catch (error) {
    if (operationIsCurrent(generation)) errorMessage.value = errorText(error);
  } finally {
    if (operationIsCurrent(generation)) busy.value = null;
  }
}

onBeforeUnmount(() => {
  operationGeneration += 1;
});
</script>

<template>
  <button
    ref="opener"
    type="button"
    class="pointer-events-auto inline-flex h-8 items-center gap-1.5 rounded-md border border-accent/35 bg-graphite/90 px-3 font-mono text-2xs text-accent backdrop-blur-md transition-colors hover:border-accent/70 hover:bg-accent/[0.08] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70"
    data-testid="cinema-external-flight-action"
    aria-haspopup="dialog"
    :aria-expanded="open"
    @click="showImporter"
  >
    <FolderOpen
      :size="12"
      :stroke-width="1.6"
      aria-hidden="true"
    />
    <span>{{ t("cinemaBody.externalFlight") }}</span>
  </button>

  <Teleport to="body">
    <div
      v-if="open"
      class="fixed inset-0 z-[160] grid place-items-center bg-black/65 p-3"
      data-testid="external-flight-dialog-backdrop"
      @keydown="onDialogKeydown"
    >
      <section
        class="flex max-h-[min(640px,92vh)] w-[min(620px,96vw)] flex-col overflow-hidden rounded-lg border border-white/10 bg-graphite-deeper shadow-2xl"
        role="dialog"
        aria-modal="true"
        :aria-busy="busy !== null || listLoading"
        aria-labelledby="external-flight-dialog-title"
        aria-describedby="external-flight-dialog-description"
        data-testid="external-flight-dialog"
      >
        <header class="flex items-start justify-between gap-4 border-b border-white/10 px-4 py-3">
          <div class="min-w-0">
            <h2
              id="external-flight-dialog-title"
              class="font-display text-base text-text-primary"
            >
              {{ t("cinemaBody.externalFlightTitle") }}
            </h2>
            <p
              id="external-flight-dialog-description"
              class="mt-1 text-2xs leading-relaxed text-text-secondary"
            >
              {{ t("cinemaBody.externalFlightSubtitle") }}
            </p>
          </div>
          <button
            ref="closeButton"
            type="button"
            class="grid h-8 w-8 shrink-0 place-items-center rounded-md border border-white/10 text-text-secondary hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70"
            :aria-label="t('cinemaBody.externalClose')"
            @click="closeImporter"
          >
            <X
              :size="14"
              aria-hidden="true"
            />
          </button>
        </header>

        <div class="space-y-4 overflow-y-auto p-4">
          <p
            v-if="errorMessage"
            class="rounded-md border border-danger/35 bg-danger/[0.08] px-3 py-2 font-mono text-2xs text-danger"
            role="alert"
            data-testid="external-flight-error"
          >
            {{ errorMessage }}
          </p>

          <section
            class="rounded-md border border-white/10 bg-white/[0.025] p-3"
            aria-labelledby="external-response-title"
          >
            <div class="flex items-start justify-between gap-4">
              <div>
                <h3
                  id="external-response-title"
                  class="flex items-center gap-2 text-xs font-medium text-text-primary"
                >
                  <FileJson
                    :size="14"
                    class="text-accent"
                    aria-hidden="true"
                  />
                  {{ t("cinemaBody.externalRunResponse") }}
                </h3>
                <p class="mt-1 text-3xs text-text-muted">
                  {{ t("cinemaBody.externalRunResponseHint") }}
                </p>
              </div>
              <button
                type="button"
                class="h-8 shrink-0 rounded-md border border-white/10 px-3 font-mono text-2xs text-text-secondary hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70 disabled:cursor-wait disabled:opacity-50"
                :disabled="busy !== null"
                @click="responseInput?.click()"
              >
                {{ busy === "response" ? t("cinemaBody.externalLoading") : t("cinemaBody.externalChooseJson") }}
              </button>
              <input
                ref="responseInput"
                type="file"
                accept=".json,application/json"
                class="sr-only"
                data-testid="external-flight-run-response-input"
                @change="importRunResponse"
              >
            </div>
          </section>

          <section
            class="rounded-md border border-white/10 bg-white/[0.025] p-3"
            aria-labelledby="external-archive-title"
          >
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="min-w-0 flex-1">
                <h3
                  id="external-archive-title"
                  class="flex items-center gap-2 text-xs font-medium text-text-primary"
                >
                  <Upload
                    :size="14"
                    class="text-accent"
                    aria-hidden="true"
                  />
                  {{ t("cinemaBody.externalServerArchives") }}
                </h3>
                <p class="mt-1 text-3xs leading-relaxed text-text-muted">
                  {{ t("cinemaBody.externalArchiveHint") }}
                </p>
              </div>
              <div class="flex gap-2">
                <button
                  type="button"
                  class="grid h-8 w-8 place-items-center rounded-md border border-white/10 text-text-secondary hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70 disabled:opacity-50"
                  :disabled="busy !== null || listLoading"
                  :aria-label="t('cinemaBody.externalRefresh')"
                  :title="t('cinemaBody.externalRefresh')"
                  @click="refreshArchives"
                >
                  <RefreshCw
                    :size="13"
                    :class="listLoading ? 'animate-spin' : ''"
                    aria-hidden="true"
                  />
                </button>
                <button
                  type="button"
                  class="h-8 rounded-md border border-white/10 px-3 font-mono text-2xs text-text-secondary hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70 disabled:cursor-wait disabled:opacity-50"
                  :disabled="busy !== null"
                  @click="archiveInput?.click()"
                >
                  {{ busy === "upload" ? t("cinemaBody.externalUploading") : t("cinemaBody.externalUpload") }}
                </button>
                <input
                  ref="archiveInput"
                  type="file"
                  accept=".csv,.jsonl,text/csv,application/x-ndjson"
                  class="sr-only"
                  data-testid="external-flight-archive-upload-input"
                  @change="uploadArchive"
                >
              </div>
            </div>

            <div
              class="mt-3 max-h-52 overflow-y-auto rounded-md border border-white/10"
              data-testid="external-flight-archive-list"
            >
              <p
                v-if="listLoading"
                class="px-3 py-4 text-center font-mono text-2xs text-text-muted"
              >
                {{ t("cinemaBody.externalLoading") }}
              </p>
              <p
                v-else-if="archives.length === 0"
                class="px-3 py-4 text-center font-mono text-2xs text-text-muted"
              >
                {{ t("cinemaBody.externalNoArchives") }}
              </p>
              <label
                v-for="archive in archives"
                v-else
                :key="archive.archive_id"
                class="flex cursor-pointer items-center gap-3 border-b border-white/5 px-3 py-2 last:border-b-0 hover:bg-white/[0.035]"
              >
                <input
                  v-model="selectedArchiveId"
                  type="radio"
                  name="external-flight-archive"
                  :value="archive.archive_id"
                >
                <span class="min-w-0 flex-1">
                  <span class="block truncate text-2xs text-text-primary">{{ archive.label || archive.archive_id }}</span>
                  <span class="block truncate font-mono text-3xs text-text-muted">{{ archive.profile }} · {{ archive.message_count }} messages</span>
                </span>
              </label>
            </div>

            <button
              type="button"
              class="mt-3 h-8 w-full rounded-md border border-accent/35 bg-accent/[0.06] font-mono text-2xs text-accent hover:border-accent/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70 disabled:cursor-not-allowed disabled:opacity-45"
              :disabled="!selectedArchiveId || busy !== null || listLoading"
              data-testid="external-flight-load-archive"
              @click="loadSelectedArchive"
            >
              {{ busy === "archive" ? t("cinemaBody.externalLoading") : t("cinemaBody.externalLoadArchive") }}
            </button>
          </section>

          <section
            v-if="candidate"
            class="rounded-md border border-accent/30 bg-accent/[0.035] p-3"
            aria-labelledby="external-visual-title"
            data-testid="external-flight-visual-step"
          >
            <p class="font-mono text-3xs uppercase tracking-wider text-success">
              {{ t("cinemaBody.externalValidated") }} · {{ candidate.label }}
            </p>
            <h3
              id="external-visual-title"
              class="mt-2 text-xs font-medium text-text-primary"
            >
              {{ t("cinemaBody.externalChooseVehicle") }}
            </h3>
            <p class="mt-1 text-3xs leading-relaxed text-text-muted">
              {{ t("cinemaBody.externalChooseVehicleHint") }}
            </p>

            <div class="mt-3 space-y-2">
              <label class="flex cursor-pointer items-start gap-3 rounded-md border border-white/10 p-2.5 hover:bg-white/[0.035]">
                <input
                  v-model="selectedVisualKey"
                  type="radio"
                  name="external-flight-visual"
                  value="current"
                  data-testid="external-flight-visual-current"
                >
                <span class="min-w-0">
                  <span class="block text-2xs text-text-primary">{{ t("cinemaBody.externalCurrentVehicle") }} · {{ currentVehicleLabel }}</span>
                  <span class="block font-mono text-3xs text-text-muted">{{ vehicle.serverId || "—" }}</span>
                </span>
              </label>

              <div class="max-h-36 overflow-y-auto rounded-md border border-white/10">
                <label
                  v-for="rocket in rocketStore.rockets"
                  :key="rocket.id"
                  class="flex cursor-pointer items-center gap-3 border-b border-white/5 px-3 py-2 last:border-b-0 hover:bg-white/[0.035]"
                >
                  <input
                    v-model="selectedVisualKey"
                    type="radio"
                    name="external-flight-visual"
                    :value="`catalog:${rocket.id}`"
                    :data-testid="`external-flight-visual-catalog-${rocket.id}`"
                  >
                  <span class="min-w-0 flex-1">
                    <span class="block truncate text-2xs text-text-primary">{{ rocket.display_name }}</span>
                    <span class="block truncate font-mono text-3xs text-text-muted">{{ rocket.id }}</span>
                  </span>
                </label>
              </div>
            </div>

            <fieldset class="mt-3 border-t border-white/10 pt-3">
              <legend class="text-2xs font-medium text-text-primary">
                {{ t("cinemaBody.externalAxisConvention") }}
              </legend>
              <div class="mt-2 grid gap-2 sm:grid-cols-2">
                <label class="flex cursor-pointer gap-2 rounded-md border border-white/10 p-2 text-3xs text-text-secondary hover:bg-white/[0.035]">
                  <input
                    v-model="selectedAxisConvention"
                    type="radio"
                    name="external-flight-axis"
                    value="ned-frd"
                    data-testid="external-flight-axis-ned-frd"
                  >
                  <span>{{ t("cinemaBody.externalAxisNedFrd") }}</span>
                </label>
                <label class="flex cursor-pointer gap-2 rounded-md border border-white/10 p-2 text-3xs text-text-secondary hover:bg-white/[0.035]">
                  <input
                    v-model="selectedAxisConvention"
                    type="radio"
                    name="external-flight-axis"
                    value="ned-frd-reverse-longitudinal"
                    data-testid="external-flight-axis-reverse"
                  >
                  <span>{{ t("cinemaBody.externalAxisReverse") }}</span>
                </label>
              </div>
            </fieldset>
          </section>
        </div>

        <footer class="flex justify-end gap-2 border-t border-white/10 px-4 py-3">
          <button
            type="button"
            class="h-8 rounded-md px-3 font-mono text-2xs text-text-secondary hover:bg-white/5 hover:text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70"
            data-testid="external-flight-cancel"
            @click="closeImporter"
          >
            {{ t("cinemaBody.externalCancel") }}
          </button>
          <button
            type="button"
            class="h-8 rounded-md border border-accent/40 bg-accent/[0.08] px-4 font-mono text-2xs text-accent hover:border-accent/75 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70 disabled:cursor-not-allowed disabled:opacity-40"
            :disabled="!candidate || !selectedVisualKey || busy !== null"
            data-testid="external-flight-view"
            @click="viewFlight"
          >
            {{ t("cinemaBody.externalViewFlight") }}
          </button>
        </footer>
      </section>
    </div>
  </Teleport>
</template>
