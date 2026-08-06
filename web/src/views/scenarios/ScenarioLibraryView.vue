<script setup lang="ts">
/**
 * Sandbox Mode — Scenario Library view (J-R7.34.8, Wave B, SR-DSN-
 * SCENARIO-UI-007).
 *
 * Lists every saved scenario as a card with per-card actions. The
 * primary entry point for the sandbox compare workflow:
 *
 *   1. Operator authors a vehicle / mission / GNC draft via the wizard
 *      (Stage 1/2/3).
 *   2. Operator clicks "Save as scenario" in the wizard header → the
 *      `<SaveScenarioDialog>` modal opens → name + notes → save.
 *   3. Operator visits `/scenarios` to see the saved card.
 *   4. Operator clicks "Open" → drafts re-hydrate → wizard resumes.
 *   5. (J-R7.34.9) Operator clicks "Compare" → side-by-side overlay.
 *
 * Wire contract: every list entry comes straight from `GET /api/
 * scenarios`. The store's optimistic post-save append preserves the
 * server's "newest-first" ordering so the operator sees the just-saved
 * card without waiting for a `refresh()` round-trip.
 *
 * Empty / loading / error states are all explicit — no silent spinner
 * outliving its loading flag (Rule #13 fail-loud at the UI surface).
 *
 * Rule compliance:
 *
 *   * Rule #16 — every store action (refresh, open, duplicate, remove,
 *     save) wires through the `/api/scenarios/*` consumer surface.
 *   * Rule #22 — < 300 LOC including template, single concern.
 *   * Rule #23 — re-uses `<SaveScenarioDialog>` (same component used
 *     by the wizard header) and `formatRelative` (could later move to
 *     `web/src/lib/time.ts` if a third caller appears).
 *   * Rule #25 — `formatRelative` uses named constants for the time
 *     window thresholds; no magic numbers.
 *
 * @req SR-DSN-SCENARIO-UI-007 Rule #16 Rule #22 Rule #23
 */
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import {
  AlertTriangle,
  Copy,
  FolderOpen,
  Play,
  Plus,
  Trash2,
  XCircle,
} from "lucide-vue-next";

import { t } from "@/i18n/useI18n";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useToastStore } from "@/stores/useToastStore";
import SaveScenarioDialog from "@/components/wizard/SaveScenarioDialog.vue";

const router = useRouter();
const store = useScenarioStore();
const toast = useToastStore();

// ── UI state ──────────────────────────────────────────────────────
const saveDialogOpen = ref(false);
/** When non-null, the delete-confirm modal is open for this id. */
const deleteConfirmId = ref<string | null>(null);
/** Bulk-delete confirmation state. */
const deleteAllConfirmOpen = ref(false);
/** Tracks in-flight per-card actions so buttons disable themselves
 *  while the API roundtrip is in progress (prevents double-click
 *  duplicates / cascading deletes). */
const busyId = ref<string | null>(null);
const deletingAll = ref(false);

// ── Initial fetch ─────────────────────────────────────────────────
onMounted(async () => {
  try {
    await store.refresh();
  } catch {
    // store.error is populated; the inline banner surfaces it. The
    // mount path swallows here so a 500 does not abort the route.
  }
});

// ── Sorted projection ────────────────────────────────────────────
//
// The server returns newest-first (sort key = updated_at desc), so a
// local sort is technically redundant. It nonetheless makes the
// optimistic post-save append deterministic when the server clock and
// the client clock disagree on tie-breaking — the local sort guarantees
// the just-saved card lands at the top.
const sorted = computed(() =>
  [...store.list].sort(
    (a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt),
  ),
);

// ── Time formatter ──────────────────────────────────────────────────
//
// Rule #25 — named constants instead of magic numbers in the
// threshold ladder. Reads as: "1 minute → just now; 1 hour → minutes;
// 1 day → hours; 1 week → days; older → date".
const MS_PER_MINUTE = 60_000;
const MS_PER_HOUR = MS_PER_MINUTE * 60;
const MS_PER_DAY = MS_PER_HOUR * 24;
const MS_PER_WEEK = MS_PER_DAY * 7;

function formatRelative(iso: string): string {
  const then = Date.parse(iso);
  if (!Number.isFinite(then)) return "—";
  const diff = Date.now() - then;
  if (diff < MS_PER_MINUTE) return t("scenarioLibrary.justNow");
  if (diff < MS_PER_HOUR)
    return t("scenarioLibrary.minAgo", { n: Math.round(diff / MS_PER_MINUTE) });
  if (diff < MS_PER_DAY)
    return t("scenarioLibrary.hrAgo", { n: Math.round(diff / MS_PER_HOUR) });
  if (diff < MS_PER_WEEK)
    return t("scenarioLibrary.dayAgo", { n: Math.round(diff / MS_PER_DAY) });
  return new Date(then).toLocaleDateString();
}

// ── Per-card actions ───────────────────────────────────────────────

/**
 * Load the scenario's three drafts into the wizard stores and route
 * the operator to Stage 1. Errors surface via the toast store (the
 * library banner stays focused on list-level failures).
 */
async function openOne(id: string): Promise<void> {
  busyId.value = id;
  try {
    const scenario = await store.open(id);
    toast.success(
      t("scenarioLibrary.toastLoaded"),
      t("scenarioLibrary.toastOpened", {
        name: scenario.name || t("scenarioLibrary.scenarioFallback"),
      }),
    );
    router.push({ name: "stage.vehicle.entry" });
  } catch (err) {
    toast.error(
      t("scenarioLibrary.toastFailedOpen"),
      err instanceof Error ? err.message : String(err),
    );
  } finally {
    busyId.value = null;
  }
}

/**
 * Dispatch the scenario through backend scenario replay.
 *
 * The current backend returns `runId` on success; the deferred branches stay
 * here only for backward-compatible records / older dev servers so a stale
 * response remains visible instead of becoming a silent no-op.
 */
async function runOne(id: string): Promise<void> {
  busyId.value = id;
  try {
    const r = await store.run(id);
    if (r.runId) {
      toast.success(
        t("scenarioLibrary.toastRunDispatched"),
        t("scenarioLibrary.toastRunId", { id: r.runId }),
      );
    } else if (r.deferredTo) {
      toast.info(
        t("scenarioLibrary.toastRunDeferred"),
        t("scenarioLibrary.toastRunDeferredMsg", {
          to: r.deferredTo,
          status: r.status,
        }),
      );
    } else {
      toast.info(
        t("scenarioLibrary.toastRunAccepted"),
        t("scenarioLibrary.toastRunAcceptedMsg", { status: r.status }),
      );
    }
  } catch (err) {
    toast.error(
      t("scenarioLibrary.toastFailedRun"),
      err instanceof Error ? err.message : String(err),
    );
  } finally {
    busyId.value = null;
  }
}

async function duplicateOne(id: string): Promise<void> {
  busyId.value = id;
  try {
    const copy = await store.duplicate(id);
    toast.success(t("scenarioLibrary.toastDuplicated"), copy.name);
  } catch (err) {
    toast.error(
      t("scenarioLibrary.toastFailedDuplicate"),
      err instanceof Error ? err.message : String(err),
    );
  } finally {
    busyId.value = null;
  }
}

async function confirmDelete(): Promise<void> {
  const id = deleteConfirmId.value;
  if (id === null) return;
  busyId.value = id;
  try {
    await store.remove(id);
    toast.success(t("scenarioLibrary.toastDeleted"));
  } catch (err) {
    toast.error(
      t("scenarioLibrary.toastFailedDelete"),
      err instanceof Error ? err.message : String(err),
    );
  } finally {
    busyId.value = null;
    deleteConfirmId.value = null;
  }
}

async function confirmDeleteAll(): Promise<void> {
  deletingAll.value = true;
  try {
    const deleted = await store.removeAll();
    toast.success(
      t("scenarioLibrary.toastDeletedAll"),
      t("scenarioLibrary.toastDeletedAllMsg", { n: String(deleted) }),
    );
    deleteAllConfirmOpen.value = false;
  } catch (err) {
    toast.error(
      t("scenarioLibrary.toastFailedDeleteAll"),
      err instanceof Error ? err.message : String(err),
    );
  } finally {
    deletingAll.value = false;
  }
}
</script>

<template>
  <main
    class="mx-auto max-w-screen-xl space-y-6 px-6 py-10"
    data-testid="scenario-library-view"
  >
    <!-- ── Header ─────────────────────────────────────────────────── -->
    <header class="flex items-start justify-between gap-4">
      <div class="space-y-1">
        <h1 class="font-display text-xl font-medium text-text-primary">
          {{ t("scenarioLibrary.title") }}
        </h1>
        <p class="max-w-2xl text-2xs leading-relaxed text-text-muted">
          {{ t("scenarioLibrary.subtitle") }}
        </p>
      </div>
      <div class="flex flex-wrap justify-end gap-2">
        <button
          v-if="store.count > 0"
          type="button"
          class="inline-flex items-center gap-2 rounded-md border border-danger/50 bg-danger/10 px-3 py-1.5 text-2xs font-medium text-danger transition-colors hover:bg-danger/15 focus:outline-none focus-visible:ring-1 focus-visible:ring-danger disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="deletingAll || busyId !== null"
          data-testid="scenario-library-delete-all"
          @click="deleteAllConfirmOpen = true"
        >
          <XCircle
            :size="14"
            :stroke-width="1.6"
          />
          {{ t("scenarioLibrary.deleteAll") }}
        </button>
        <button
          type="button"
          class="inline-flex items-center gap-2 rounded-md border border-accent bg-accent/10 px-3 py-1.5 text-2xs font-medium text-accent transition-colors hover:bg-accent/20 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
          data-testid="scenario-library-save-current"
          @click="saveDialogOpen = true"
        >
          <Plus
            :size="14"
            :stroke-width="1.6"
          />
          {{ t("scenarioLibrary.saveCurrent") }}
        </button>
      </div>
    </header>

    <!-- ── Error banner ──────────────────────────────────────────── -->
    <div
      v-if="store.error"
      class="rounded border border-danger/40 bg-danger/10 px-3 py-2 text-2xs text-danger"
      role="alert"
      data-testid="scenario-library-error"
    >
      {{ store.error }}
    </div>

    <!-- ── Loading / empty / grid states ─────────────────────────── -->
    <div
      v-if="store.loading"
      class="grid min-h-[12rem] place-items-center text-2xs text-text-muted"
      data-testid="scenario-library-loading"
    >
      {{ t("scenarioLibrary.loading") }}
    </div>

    <div
      v-else-if="store.count === 0"
      class="grid min-h-[12rem] place-items-center rounded-lg border border-line bg-graphite-surface p-8 text-center text-text-muted"
      data-testid="scenario-library-empty"
    >
      <div class="space-y-2">
        <p class="text-sm text-text-secondary">
          {{ t("scenarioLibrary.empty") }}
        </p>
        <p class="text-2xs">
          {{ t("scenarioLibrary.emptyHintPre")
          }}<span class="text-text-primary">{{
            t("scenarioLibrary.emptyHintBold")
          }}</span
          >{{ t("scenarioLibrary.emptyHintPost") }}
        </p>
      </div>
    </div>

    <ul
      v-else
      class="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3"
      data-testid="scenario-library-grid"
    >
      <li
        v-for="s in sorted"
        :key="s.id"
        class="flex flex-col gap-2 rounded-lg border border-line bg-graphite-surface p-4 transition-colors hover:border-line/80"
        :data-testid="`scenario-card-${s.id}`"
      >
        <header class="flex items-start justify-between gap-2">
          <h2
            class="min-w-0 truncate font-display text-sm font-medium text-text-primary"
            :title="s.name"
          >
            {{ s.name || t("scenarioLibrary.unnamed") }}
          </h2>
          <span
            v-if="s.family"
            class="shrink-0 rounded bg-line/30 px-2 py-0.5 font-mono text-[9px] uppercase tracking-widest text-text-muted"
          >
            {{ s.family }}
          </span>
        </header>

        <p
          v-if="s.notes"
          class="line-clamp-2 text-2xs text-text-muted"
          :title="s.notes"
        >
          {{ s.notes }}
        </p>

        <dl
          class="grid grid-cols-[max-content_1fr] gap-x-2 gap-y-1 text-2xs"
          :data-testid="`scenario-card-${s.id}-meta`"
        >
          <dt class="text-text-muted">{{ t("scenarioLibrary.vehicle") }}</dt>
          <dd class="truncate text-text-secondary">{{ s.vehicleName }}</dd>
          <dt class="text-text-muted">{{ t("scenarioLibrary.mission") }}</dt>
          <dd class="truncate text-text-secondary">
            {{ s.missionClass ?? "—" }}
          </dd>
          <dt class="text-text-muted">{{ t("scenarioLibrary.lastRun") }}</dt>
          <dd class="text-text-secondary">
            {{
              s.lastRunId
                ? formatRelative(s.updatedAt)
                : t("scenarioLibrary.never")
            }}
          </dd>
        </dl>

        <footer class="mt-auto flex flex-wrap gap-2 pt-2">
          <button
            type="button"
            class="inline-flex items-center gap-1 rounded border border-line bg-graphite-deeper px-2 py-1 text-2xs text-text-secondary transition-colors hover:bg-line/30 hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="busyId === s.id"
            :data-testid="`scenario-card-${s.id}-open`"
            @click="openOne(s.id)"
          >
            <FolderOpen :size="12" :stroke-width="1.6" />
            {{ t("scenarioLibrary.open") }}
          </button>
          <button
            type="button"
            class="inline-flex items-center gap-1 rounded border border-line bg-graphite-deeper px-2 py-1 text-2xs text-text-secondary transition-colors hover:bg-line/30 hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="busyId === s.id"
            :data-testid="`scenario-card-${s.id}-run`"
            @click="runOne(s.id)"
          >
            <Play :size="12" :stroke-width="1.6" />
            {{ t("scenarioLibrary.run") }}
          </button>
          <button
            type="button"
            class="inline-flex items-center gap-1 rounded border border-line bg-graphite-deeper px-2 py-1 text-2xs text-text-secondary transition-colors hover:bg-line/30 hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="busyId === s.id"
            :data-testid="`scenario-card-${s.id}-duplicate`"
            @click="duplicateOne(s.id)"
          >
            <Copy :size="12" :stroke-width="1.6" />
            {{ t("scenarioLibrary.duplicate") }}
          </button>
          <button
            type="button"
            class="inline-flex items-center gap-1 rounded border border-danger/40 bg-graphite-deeper px-2 py-1 text-2xs text-danger transition-colors hover:bg-danger/10 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="busyId === s.id"
            :data-testid="`scenario-card-${s.id}-delete`"
            @click="deleteConfirmId = s.id"
          >
            <Trash2 :size="12" :stroke-width="1.6" />
            {{ t("scenarioLibrary.delete") }}
          </button>
        </footer>
      </li>
    </ul>

    <!-- ── Save modal (shared with wizard header) ────────────────── -->
    <SaveScenarioDialog
      :open="saveDialogOpen"
      @close="saveDialogOpen = false"
      @saved="
        async () => {
          saveDialogOpen = false;
          await store.refresh();
        }
      "
    />

    <!-- ── Delete confirm modal ──────────────────────────────────── -->
    <Transition
      enter-active-class="transition duration-150 ease-out"
      enter-from-class="opacity-0"
      leave-active-class="transition duration-100 ease-in"
      leave-to-class="opacity-0"
    >
      <div
        v-if="deleteConfirmId !== null"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 px-4"
        role="dialog"
        aria-modal="true"
        aria-labelledby="scenario-delete-title"
        data-testid="scenario-delete-confirm"
      >
        <div
          class="w-full max-w-md rounded-lg border border-line bg-graphite-surface p-4 shadow-elevated"
        >
          <header class="mb-2 flex items-center gap-2 text-warning">
            <AlertTriangle
              :size="18"
              :stroke-width="1.6"
            />
            <h3
              id="scenario-delete-title"
              class="font-display text-sm font-medium"
            >
              {{ t("scenarioLibrary.deleteTitle") }}
            </h3>
          </header>
          <p class="text-2xs text-text-muted">
            {{ t("scenarioLibrary.deleteBody") }}
          </p>
          <footer class="mt-4 flex justify-end gap-2">
            <button
              type="button"
              class="rounded border border-line bg-graphite-deeper px-3 py-1.5 text-2xs text-text-secondary hover:bg-line/30 hover:text-text-primary"
              data-testid="scenario-delete-cancel"
              @click="deleteConfirmId = null"
            >
              {{ t("scenarioLibrary.cancel") }}
            </button>
            <button
              type="button"
              class="rounded border border-danger bg-danger/10 px-3 py-1.5 text-2xs font-medium text-danger hover:bg-danger/20 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="busyId !== null"
              data-testid="scenario-delete-confirm-button"
              @click="confirmDelete"
            >
              {{ t("scenarioLibrary.delete") }}
            </button>
          </footer>
        </div>
      </div>
    </Transition>

    <!-- ── Delete all confirm modal ──────────────────────────────── -->
    <Transition
      enter-active-class="transition duration-150 ease-out"
      enter-from-class="opacity-0"
      leave-active-class="transition duration-100 ease-in"
      leave-to-class="opacity-0"
    >
      <div
        v-if="deleteAllConfirmOpen"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 px-4"
        role="dialog"
        aria-modal="true"
        aria-labelledby="scenario-delete-all-title"
        data-testid="scenario-delete-all-confirm"
      >
        <div
          class="w-full max-w-md rounded-lg border border-danger/40 bg-graphite-surface p-4 shadow-elevated"
        >
          <header class="mb-2 flex items-center gap-2 text-danger">
            <AlertTriangle
              :size="18"
              :stroke-width="1.6"
            />
            <h3
              id="scenario-delete-all-title"
              class="font-display text-sm font-medium"
            >
              {{ t("scenarioLibrary.deleteAllTitle") }}
            </h3>
          </header>
          <p class="text-2xs leading-relaxed text-text-muted">
            {{ t("scenarioLibrary.deleteAllBody", { n: String(store.count) }) }}
          </p>
          <footer class="mt-4 flex justify-end gap-2">
            <button
              type="button"
              class="rounded border border-line bg-graphite-deeper px-3 py-1.5 text-2xs text-text-secondary hover:bg-line/30 hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="deletingAll"
              data-testid="scenario-delete-all-cancel"
              @click="deleteAllConfirmOpen = false"
            >
              {{ t("scenarioLibrary.cancel") }}
            </button>
            <button
              type="button"
              class="rounded border border-danger bg-danger/10 px-3 py-1.5 text-2xs font-medium text-danger hover:bg-danger/20 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="deletingAll"
              data-testid="scenario-delete-all-confirm-button"
              @click="confirmDeleteAll"
            >
              {{ t("scenarioLibrary.deleteAllConfirm") }}
            </button>
          </footer>
        </div>
      </div>
    </Transition>
  </main>
</template>
