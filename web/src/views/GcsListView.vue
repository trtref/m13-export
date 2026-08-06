<script setup lang="ts">
/**
 * GcsListView — entry hub for live + recent flights.
 *
 *  • One row per flight (rocket / mission / status / phase / created)
 *  • Filter by status pills
 *  • Phase 0B: operational creation is contained; historical flights remain readable
 *  • Click → /gcs/:id/live
 */
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import {
  LockKeyhole,
  Rocket,
  RefreshCw,
  Loader2,
  ChevronRight,
  GitCompareArrows,
  X,
  Upload,
  FileUp,
  Stethoscope,
  ShieldCheck,
} from "lucide-vue-next";
import type { FlightStatus } from "@/api/gcs";
import { t } from "@/i18n/useI18n";
import { useFlightStore } from "@/stores/useFlightStore";
import { useRocketStore } from "@/stores/useRocketStore";
import { useToastStore } from "@/stores/useToastStore";

const router = useRouter();
const flight = useFlightStore();
const rocketStore = useRocketStore();
const toasts = useToastStore();

const filter = ref<FlightStatus | "all">("all");
const loading = ref(false);

async function refresh() {
  loading.value = true;
  await Promise.all([flight.refreshList(), rocketStore.ensureLoaded()]);
  loading.value = false;
  // Pre-fill the rocket pickers from the catalog default when the operator
  // hasn't picked one yet. We avoid clobbering an explicit choice.
  const def = rocketStore.defaultRocketId;
  if (def && !uploadRocket.value) uploadRocket.value = def;
}
onMounted(refresh);

function rowDestination(status: string): {
  name: string;
  params: Record<string, string>;
} {
  // Map a flight's status → the most useful view for the operator.
  if (status === "created" || status === "ready")
    return { name: "gcs.preflight", params: {} };
  if (
    status === "recovered" ||
    status === "recovering" ||
    status === "archived"
  ) {
    return { name: "gcs.post", params: {} };
  }
  return { name: "gcs.live", params: {} };
}

const filtered = computed(() => {
  if (filter.value === "all") return flight.flights;
  return flight.flights.filter((f) => f.status === filter.value);
});

function statusColor(s: FlightStatus): string {
  switch (s) {
    case "flying":
      return "bg-success text-success";
    case "armed":
      return "bg-warning text-warning";
    case "ready":
      return "bg-accent text-accent";
    case "recovered":
    case "recovering":
      return "bg-text-muted text-text-secondary";
    default:
      return "bg-line text-text-muted";
  }
}

const STATUS_FILTERS: (FlightStatus | "all")[] = [
  "all",
  "created",
  "ready",
  "armed",
  "flying",
  "recovered",
];

// ── Multi-select for the Compare action ─────────────────────────────────
// Compare needs >= 2 IDs and supports up to 6 columns.
const selected = ref<Set<string>>(new Set());
const selectedList = computed(() => Array.from(selected.value));
const canCompare = computed(() => selected.value.size >= 2);

function toggleSelect(id: string) {
  if (selected.value.has(id)) {
    selected.value.delete(id);
  } else {
    if (selected.value.size >= 6) {
      toasts.warning(t("gcs.toastUpTo6"), t("gcs.toastDeselectOne"));
      return;
    }
    selected.value.add(id);
  }
  // Force reactivity since Set mutations are not deeply tracked.
  selected.value = new Set(selected.value);
}

function clearSelection() {
  selected.value = new Set();
}

function openCompare() {
  if (!canCompare.value) return;
  router.push({
    name: "gcs.compare",
    query: { ids: selectedList.value.join(",") },
  });
}

// ── Real-flight CSV upload ──────────────────────────────────────────────
const uploading = ref(false);
const uploadFile = ref<File | null>(null);
const uploadName = ref("");
// Hydrated by ``refresh()`` from the fleet catalog default; the operator
// can pick any other registered rocket via the dropdown.
const uploadRocket = ref<string>("");
const fileInputEl = ref<HTMLInputElement | null>(null);

function pickFile() {
  fileInputEl.value?.click();
}

function onFileChosen(ev: Event) {
  const input = ev.target as HTMLInputElement;
  const f = input.files?.[0];
  if (!f) return;
  uploadFile.value = f;
  if (!uploadName.value) {
    // Auto-derive a mission name from the filename.
    uploadName.value = f.name.replace(/\.csv$/i, "").replace(/_/g, " ");
  }
}

async function uploadFlight() {
  if (!uploadFile.value) {
    toasts.warning(t("gcs.toastPickCsv"));
    return;
  }
  if (!uploadName.value.trim()) {
    toasts.warning(t("gcs.toastMissionNameRequired"));
    return;
  }
  if (!uploadRocket.value) {
    toasts.warning(t("gcs.toastPickRocket"), t("gcs.toastNoFleet"));
    return;
  }
  uploading.value = true;
  try {
    const out = await import("@/api/gcs").then((m) =>
      m.uploadRealFlight({
        file: uploadFile.value!,
        rocketId: uploadRocket.value,
        missionName: uploadName.value,
      }),
    );
    toasts.success(
      t("gcs.toastFlightUploaded"),
      t("gcs.toastUploadSamples", {
        n: out.uploadSamples,
        name: out.missionName,
      }),
    );
    await flight.refreshList();
    // Send the operator straight to diagnose — that's the whole point.
    router.push({ name: "gcs.diagnose", params: { flightId: out.flightId } });
  } catch (e: unknown) {
    const msg = e as {
      response?: { data?: { detail?: string } };
      message?: string;
    };
    const detail =
      msg?.response?.data?.detail ?? msg?.message ?? t("gcs.toastUnknownError");
    toasts.error(t("gcs.toastUploadFailed"), String(detail));
  } finally {
    uploading.value = false;
    uploadFile.value = null;
    if (fileInputEl.value) fileInputEl.value.value = "";
  }
}
</script>

<template>
  <div class="mx-auto max-w-screen-2xl space-y-10 px-6 pb-24 pt-24">
    <header
      class="flex flex-wrap items-end justify-between gap-6 border-b border-line pb-8"
    >
      <div>
        <div class="text-2xs text-text-muted">
          {{ t("gcs.groundControl") }}
        </div>
        <h1
          class="mt-3 font-display font-light tracking-tighter text-text-primary"
          style="
            font-size: clamp(1.8rem, 3.5vw, 2.5rem);
            letter-spacing: -0.025em;
          "
        >
          {{ t("gcs.flights") }}
        </h1>
        <p
          class="mt-2 max-w-md text-sm font-light leading-relaxed text-text-secondary"
        >
          {{ t("gcs.flightsSubtitle") }}
        </p>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <button
          class="inline-flex items-center gap-2 rounded-full border border-warning/40 bg-warning/[0.07] px-3 py-1.5 text-2xs text-warning transition-colors hover:bg-warning/[0.12]"
          data-testid="gcs-operational-missions-link"
          @click="router.push({ name: 'gcs.operational-missions' })"
        >
          <ShieldCheck :size="12" :stroke-width="1.6" />
          {{ t("gcs.containment.operationalHistory") }}
        </button>
        <button
          class="inline-flex items-center gap-2 rounded-full border border-line bg-graphite-surface/40 px-3 py-1.5 text-2xs text-text-secondary transition-colors hover:text-text-primary"
          :disabled="loading"
          @click="refresh"
        >
          <Loader2
            v-if="loading"
            :size="11"
            :stroke-width="1.6"
            class="animate-spin"
          />
          <RefreshCw v-else :size="11" :stroke-width="1.6" />
          <span>{{ t("gcs.refresh") }}</span>
        </button>
      </div>
    </header>

    <!-- Real-flight upload (CSV) -->
    <section class="rounded-lg border border-success/30 bg-success/[0.05] p-5">
      <div class="flex flex-wrap items-start gap-4">
        <div
          class="grid h-10 w-10 place-items-center rounded-full bg-success/15 text-success"
        >
          <FileUp :size="18" :stroke-width="1.6" />
        </div>
        <div class="min-w-0 flex-1">
          <div class="flex items-center gap-2">
            <span class="text-2xs text-success">
              {{ t("gcs.uploadRealFlight") }}
            </span>
            <span
              class="rounded-full border border-line bg-graphite-deeper/60 px-2 py-0.5 text-2xs text-text-muted"
            >
              {{ t("gcs.csvRequired") }}
            </span>
          </div>
          <h3 class="mt-1 font-display text-md text-text-primary">
            {{ t("gcs.ingestTitle") }}
          </h3>
          <p class="mt-1 max-w-xl text-2xs leading-relaxed text-text-secondary">
            {{ t("gcs.ingestBody") }}
          </p>
        </div>
      </div>

      <div class="mt-4 grid grid-cols-12 gap-3">
        <div class="col-span-12 sm:col-span-5">
          <input
            ref="fileInputEl"
            data-testid="gcs-upload-file-input"
            type="file"
            accept=".csv,text/csv"
            class="hidden"
            @change="onFileChosen"
          />
          <button
            class="flex w-full items-center justify-between gap-3 rounded-md border border-dashed border-line bg-graphite-deeper/40 px-3 py-2 text-left transition-colors hover:border-success/50 hover:bg-success/[0.04]"
            @click="pickFile"
          >
            <div class="flex min-w-0 items-center gap-2">
              <Upload :size="13" :stroke-width="1.6" class="text-text-muted" />
              <span class="truncate font-mono text-2xs">
                <span v-if="uploadFile" class="text-text-primary">{{
                  uploadFile.name
                }}</span>
                <span v-else class="text-text-muted">{{
                  t("gcs.chooseCsv")
                }}</span>
              </span>
            </div>
            <span
              v-if="uploadFile"
              class="font-mono text-3xs tabular-nums text-text-muted"
            >
              {{ (uploadFile.size / 1024).toFixed(1) }} kB
            </span>
          </button>
        </div>
        <input
          v-model="uploadName"
          :placeholder="t('gcs.missionNameExample')"
          class="col-span-12 border-0 border-b border-line bg-transparent px-0 py-1.5 font-display text-base text-text-primary focus:border-success focus:outline-none focus:ring-0 sm:col-span-3"
        />
        <select
          v-model="uploadRocket"
          :aria-label="t('gcs.rocketIdAria')"
          data-testid="upload-rocket-select"
          class="col-span-12 border-0 border-b border-line bg-transparent px-0 py-1.5 font-mono text-2xs text-text-secondary focus:border-success focus:outline-none focus:ring-0 sm:col-span-2"
        >
          <option v-if="rocketStore.rockets.length === 0" value="" disabled>
            {{ t("gcs.catalogLoading") }}
          </option>
          <option v-for="r in rocketStore.rockets" :key="r.id" :value="r.id">
            {{ r.display_name }}
          </option>
        </select>
        <button
          class="col-span-12 inline-flex items-center justify-center gap-2 rounded-full bg-success px-4 py-2 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_4px_22px_rgba(93,211,158,0.30)] disabled:cursor-not-allowed disabled:opacity-30 sm:col-span-2"
          :disabled="uploading || !uploadFile"
          data-testid="gcs-upload-submit"
          @click="uploadFlight"
        >
          <Loader2
            v-if="uploading"
            :size="11"
            :stroke-width="1.6"
            class="animate-spin"
          />
          <Stethoscope v-else :size="11" :stroke-width="1.6" />
          <span>{{
            uploading ? t("gcs.uploading") : t("gcs.uploadDiagnose")
          }}</span>
        </button>
      </div>

    </section>

    <!-- Phase 0B: operational forward lifecycle is explicitly contained. -->
    <section
      class="border border-warning/35 bg-warning/[0.045] p-5"
      role="status"
      data-testid="gcs-forward-contained"
    >
      <div class="flex items-start gap-3">
        <span class="grid h-9 w-9 shrink-0 place-items-center border border-warning/40 text-warning">
          <LockKeyhole :size="16" />
        </span>
        <div>
          <div class="font-mono text-3xs uppercase tracking-[0.15em] text-warning">
            flight_execution_v2_contained
          </div>
          <h2 class="mt-2 text-sm font-medium text-text-primary">
            {{ t("gcs.containment.creationTitle") }}
          </h2>
          <p class="mt-1 max-w-3xl text-xs leading-relaxed text-text-secondary">
            {{ t("gcs.containment.creationHint") }}
          </p>
        </div>
      </div>
    </section>

    <!-- Status filter -->
    <section class="flex flex-wrap items-center gap-2">
      <span class="mr-2 text-2xs text-text-muted">{{ t("gcs.filter") }}</span>
      <button
        v-for="s in STATUS_FILTERS"
        :key="s"
        class="rounded-full border px-3 py-1 text-2xs transition-all"
        :class="
          filter === s
            ? 'border-accent bg-accent/[0.10] text-accent'
            : 'border-line text-text-muted hover:text-text-primary'
        "
        @click="filter = s"
      >
        {{ s }}
      </button>
    </section>

    <!-- Compare floating bar -->
    <Transition
      enter-active-class="transition duration-200 ease-out"
      enter-from-class="opacity-0 translate-y-2"
      enter-to-class="opacity-100 translate-y-0"
      leave-active-class="transition duration-150 ease-in"
      leave-from-class="opacity-100 translate-y-0"
      leave-to-class="opacity-0 translate-y-2"
    >
      <div
        v-if="selected.size > 0"
        class="fixed inset-x-0 bottom-6 z-40 flex justify-center px-6"
      >
        <div
          class="flex items-center gap-4 rounded-full border border-line bg-graphite-deeper/95 px-5 py-3 shadow-[0_18px_60px_rgba(0,0,0,0.45)] backdrop-blur"
        >
          <span class="text-2xs text-text-secondary">
            {{ t("gcs.selectedCount", { n: selected.size }) }}
          </span>
          <button
            class="inline-flex items-center gap-2 rounded-full bg-accent px-4 py-1.5 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_8px_36px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-30"
            :disabled="!canCompare"
            @click="openCompare"
          >
            <GitCompareArrows :size="12" :stroke-width="1.6" />
            <span>{{ t("gcs.compare") }}</span>
          </button>
          <button
            class="inline-flex items-center gap-1 text-2xs text-text-muted transition-colors hover:text-text-primary"
            @click="clearSelection"
          >
            <X :size="11" :stroke-width="1.6" />
            <span>{{ t("gcs.clear") }}</span>
          </button>
        </div>
      </div>
    </Transition>

    <!-- Flights table -->
    <section
      class="overflow-hidden rounded-lg border border-line bg-graphite-surface/30"
    >
      <div
        v-if="filtered.length === 0"
        class="grid place-items-center py-16 text-center text-2xs text-text-muted"
      >
        {{ t("gcs.noFlights") }}
      </div>
      <ul v-else class="divide-y divide-line/40">
        <li
          v-for="f in filtered"
          :key="f.flightId"
          class="group grid grid-cols-12 items-center gap-4 px-5 py-4 transition-colors hover:bg-white/[0.02] cursor-pointer"
          @click="
            router.push({
              ...rowDestination(f.status),
              params: { flightId: f.flightId },
            })
          "
        >
          <div
            class="col-span-12 sm:col-span-1 flex items-center gap-2 text-text-muted"
          >
            <button
              class="grid h-5 w-5 place-items-center rounded border transition-colors"
              :class="
                selected.has(f.flightId)
                  ? 'border-accent bg-accent text-graphite-deeper'
                  : 'border-line text-transparent hover:border-text-muted'
              "
              :aria-label="
                selected.has(f.flightId)
                  ? t('gcs.deselectFlight')
                  : t('gcs.selectFlight')
              "
              @click.stop="toggleSelect(f.flightId)"
            >
              <svg
                viewBox="0 0 12 12"
                class="h-3 w-3"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
              >
                <polyline points="2.5,6.5 5,9 9.5,3.5" />
              </svg>
            </button>
            <Rocket :size="14" :stroke-width="1.5" />
          </div>
          <div class="col-span-12 sm:col-span-4 space-y-0.5">
            <div class="font-display text-md text-text-primary">
              {{ f.missionName }}
            </div>
            <div class="text-2xs text-text-muted">
              {{ f.rocketId }} · {{ f.flightId.slice(0, 8) }}
            </div>
          </div>
          <div class="col-span-6 sm:col-span-2">
            <span
              class="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-2xs"
              :class="[
                'bg-' + statusColor(f.status).split(' ')[0].slice(3) + '/10',
                statusColor(f.status).split(' ')[1],
              ]"
            >
              <span
                class="h-1.5 w-1.5 rounded-full"
                :class="statusColor(f.status).split(' ')[0]"
              />
              {{ f.status }}
            </span>
          </div>
          <div class="col-span-3 sm:col-span-2 text-2xs text-text-secondary">
            {{ f.phase.replace("_", " ") }}
          </div>
          <div
            class="col-span-3 sm:col-span-2 font-mono text-3xs tabular-nums text-text-muted"
          >
            {{ new Date(f.createdAt).toLocaleString() }}
          </div>
          <div class="col-span-12 sm:col-span-1 flex justify-end">
            <ChevronRight
              :size="14"
              :stroke-width="1.6"
              class="text-text-muted transition-transform group-hover:translate-x-1 group-hover:text-text-primary"
            />
          </div>
        </li>
      </ul>
    </section>
  </div>
</template>
