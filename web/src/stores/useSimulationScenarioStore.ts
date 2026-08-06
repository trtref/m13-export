/**
 * Stage 2 wizard state — `SimulationScenarioDraft` builder + backend-sync layer.
 *
 * Phase 10.5 J-10.5.4 — sibling of :file:`useVehicleStore.ts`. Same
 * lifecycle, same offline tolerance, same hybrid (localStorage cache +
 * debounced PATCH + server-side sign) model. See that file for the
 * design rationale; this one is a near-copy with the type swapped to
 * ``SimulationScenarioDraft`` and the canonical design API namespace
 * ``/api/design/simulation-scenarios``.
 */
import { defineStore } from "pinia";
import { computed, onScopeDispose, ref, watch } from "vue";
import type {
  LaunchModeSpec,
  SimulationScenarioAuthoringPageSlug,
  SimulationScenarioDraft,
  SimulationScenarioDraftPatch,
  RecommendedMission,
} from "@/types/simulationScenario";
import {
  SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS,
  freshSimulationScenarioDraft,
  reconcileTargetSelection,
  reconcileSimulationScenarioDraft,
  targetTypeChangePatch,
} from "@/types/simulationScenario";
import { missionSpecToDraft } from "@/composers/missionSpecToDraft";
import { missionRecordToDraft } from "@/composers/missionRecordToDraft";
import { reconcileLauncherSelection } from "@/composers/launcherTypeTransition";
import * as simulationScenariosApi from "@/api/simulationScenarios";
import { formatSignError } from "@/lib/signResult";
import { formatRunErrorMessage } from "@/lib/runErrorMessage";
import { useVehicleStore } from "./useVehicleStore";
import { useWorkspaceStore } from "./useWorkspaceStore";
// J-R7.RULE77.1 — Cross-Tab Coherence (Rule #77). The mission wizard
// is a CONSUMER of vehicle changes (the mission baseline keys off
// `useVehicleStore().draft.cloneSource`) AND a PUBLISHER of its own
// changes (the GNC store reads `useSimulationScenarioStore().signedAt` to gate
// its upstream-signed banner). Both sides go through the shared
// cross-tab helper so D-MIS-7 (the silent baseline-drift on
// cross-tab cloneSource change) closes end-to-end.
import { publishMissionChange, subscribeWizardChanges } from "@/lib/cross-tab";

const AUTHORING_PAGE_SET: ReadonlySet<SimulationScenarioAuthoringPageSlug> = new Set(
  SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS,
);

const STORAGE_KEY = "jihad.simulationScenario.draft.v1";
const SERVER_ID_KEY = "jihad.simulationScenario.serverId.v1";
const FLUSH_DEBOUNCE_MS = 400;

/**
 * J-R7.RULE81.MISSIONS — Rule #81 (Debounced-Flush Drainage) drain cap.
 *
 * The recursive drain in :func:`flush` keeps iterating while a new
 * `pendingFlush` appears mid-await — but if the operator types faster
 * than the network round-trip (or the network never completes), the
 * loop would spin forever and deadlock the Sign workflow. The cap
 * bounds the worst-case re-entry depth: 8 iterations × (in-flight
 * round-trip + debounce) gives the operator plenty of headroom while
 * keeping the Sign path bounded.
 *
 * When the cap is exceeded, ``flush()`` returns ``false`` with a
 * workflow-level ``lastError`` message ("too many in-flight edits …")
 * so ``signDraftServer`` refuses the sign — same fail-loud contract as
 * a 422/network-drop (Rule #13 + Rule #70).
 */
const MAX_FLUSH_DRAIN_DEPTH = 8;

export type SimulationScenarioServerState =
  | "idle"
  | "creating"
  | "syncing"
  | "synced"
  | "offline"
  | "error"
  | "signed";

export const useSimulationScenarioStore = defineStore("simulation-scenario", () => {
  const draft = ref<SimulationScenarioDraft>(loadDraft());
  const serverId = ref<string | null>(loadServerId());
  const serverState = ref<SimulationScenarioServerState>(
    serverId.value ? "synced" : "idle",
  );
  const serverVersion = ref<number | null>(null);
  const lastSyncedAt = ref<string | null>(null);
  const signedAt = ref<string | null>(null);
  const signedHash = ref<string | null>(null);
  const lastError = ref<string | null>(null);
  const authoringLocked = ref(false);

  let flushTimer: ReturnType<typeof setTimeout> | null = null;
  // J-R7.RULE81.MISSIONS — Rule #81 (Debounced-Flush Drainage).
  //
  // Pre-fix (D-MIS-3): `inFlight: boolean` meant `flush()` returning
  // `true` immediately when an earlier PATCH was still in flight,
  // dropping the pending typing on the floor. Rule #70 couldn't see
  // it because the helper *did* return a boolean — it just returned
  // the wrong one (truthy success on a no-op).
  //
  // Post-fix: track the in-flight PATCH as a Promise so callers can
  // `await` its completion + chain-react to any `pendingFlush` that
  // appeared mid-flight. `inFlightPromise === null` means "idle, no
  // PATCH in the air". The existing `pendingFlush: boolean` keeps
  // its meaning: "an edit landed while we were busy / debouncing,
  // schedule one more flush after the current one settles."
  let inFlightPromise: Promise<boolean> | null = null;
  let pendingFlush = false;
  // Server hydration/recovery and reset are snapshot replacements, not
  // operator edits. They must update the local cache without arming a PATCH
  // back to the record they were just read from.
  let suppressDraftWatch = false;

  function persistDraft() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(draft.value));
    } catch {
      /* ignore */
    }
  }

  function persistServerId(id: string | null) {
    try {
      if (id) localStorage.setItem(SERVER_ID_KEY, id);
      else localStorage.removeItem(SERVER_ID_KEY);
    } catch {
      /* ignore */
    }
  }

  // The watcher stamps the draft it is observing, so it MUST run
  // synchronously behind a re-entry guard. With Vue's default async flush,
  // assigning `lastEditedAt` queued a second watcher turn. During Sign that
  // second turn could land after `flush()` had drained, arm a fresh PATCH,
  // increment the server version, and race the immediately-following
  // `/sign` request into a deterministic Rule #71 HTTP 409. Running the
  // nested notification synchronously lets the guard consume it inside the
  // original turn; exactly one debounce is armed for one semantic edit.
  let stampingLastEditedAt = false;
  watch(
    draft,
    (next) => {
      if (suppressDraftWatch) {
        persistDraft();
        return;
      }
      if (stampingLastEditedAt) return;
      stampingLastEditedAt = true;
      try {
        next.lastEditedAt = new Date().toISOString();
        persistDraft();
        scheduleFlush();
      } finally {
        stampingLastEditedAt = false;
      }
    },
    { deep: true, flush: "sync" },
  );

  function replaceDraftWithoutFlush(next: SimulationScenarioDraft): void {
    const reconciled = reconcileSimulationScenarioDraftSnapshot(next);
    suppressDraftWatch = true;
    try {
      draft.value = reconciled;
    } finally {
      suppressDraftWatch = false;
    }
    persistDraft();
  }

  /**
   * The only supported boundary for an already-TS-shaped draft snapshot
   * (scenario passthrough, import, or future workspace restore).
   *
   * Unlike ``loadFromServer`` this does not translate wire aliases or attach a
   * server identity. It does, however, apply every mutable discriminator /
   * payload invariant before the snapshot becomes observable. Keeping this
   * inside the owning store means a new hydration caller cannot bypass Rule
   * #115 by using ``Object.assign(mission.draft, snapshot)``.
   */
  function hydrateDraft(snapshot: SimulationScenarioDraftPatch): void {
    replaceDraftWithoutFlush(reconcileSimulationScenarioDraft({
      ...draft.value,
      ...snapshot,
    }));
  }

  function scheduleFlush() {
    pendingFlush = true;
    if (flushTimer) clearTimeout(flushTimer);
    flushTimer = setTimeout(() => {
      flushTimer = null;
      void flush();
    }, FLUSH_DEBOUNCE_MS);
  }

  /**
   * Debounced PATCH of the current draft to ``/api/simulationScenarios/{id}/draft``.
   *
   * Returns ``Promise<boolean>`` — ``true`` on success (or no-op when
   * there is nothing to flush), ``false`` on a failed PATCH (network
   * drop, 4xx, 5xx, OR a stale-version 409 that triggered the Rule #71
   * recovery refetch).
   *
   * **J-R7.RULE81.MISSIONS — Rule #81 (Debounced-Flush Drainage)**:
   * the caller-facing contract now bears the queue-draining semantics
   * that Rule #70 alone couldn't express. Three layers:
   *
   *   1. **In-flight wait** (D-MIS-3 closure): when an earlier PATCH
   *      is still on the wire (`inFlightPromise !== null`), callers
   *      `await` that promise instead of getting a synchronous `true`
   *      — pre-fix the immediate `true` made `signDraftServer` think
   *      the queue was drained while bytes were still in flight.
   *   2. **Recursive drain**: if `pendingFlush` flips on while the
   *      caller is awaiting (e.g. the operator typed during the
   *      in-flight wait), the implementation chains another flush so
   *      the LATEST edit also lands before returning. Capped at
   *      :data:`MAX_FLUSH_DRAIN_DEPTH` to avoid livelock when the
   *      operator types faster than the network round-trip.
   *   3. **Boolean reduction**: the final return is the AND of every
   *      iteration's success — a failure anywhere in the chain
   *      shorts to `false` so the Sign workflow (Rule #70) sees the
   *      drain didn't complete.
   *
   * Composition with prior rules:
   *
   *   * Rule #70 (J-R7.RULE70.MISSIONS, F-MIS-1 closure) — the boolean
   *     return lets ``signDraftServer`` refuse to seal stale bytes
   *     when a PATCH silently fails.
   *   * Rule #71 (J-R7.RULE71.MISSIONS, F-MIS-2 closure) — the request
   *     carries ``If-Match: serverVersion`` so the server detects a
   *     lost-update race (another tab raced ahead) and returns HTTP
   *     409 with the structured ``Rule #71 …`` envelope.
   *   * Rule #81 (J-R7.RULE81.MISSIONS+VEHICLES, D-MIS-3 closure) —
   *     this Promise-tracking + recursive drain pattern.
   */
  async function flush(_depth: number = 0): Promise<boolean> {
    // Pre-condition fast paths — no work needed in any of these states.
    // `signedAt` short-circuits before everything else: a signed
    // mission is server-frozen, no PATCH would land anyway.
    if (!serverId.value || signedAt.value || authoringLocked.value) {
      // Clear any debounced pending so we don't loop on a no-op.
      pendingFlush = false;
      return true;
    }

    // J-R7.RULE81.MISSIONS — Rule #81 idle short-circuit. If the
    // operator hasn't queued any edits (no pendingFlush) AND there
    // is no PATCH on the wire (no inFlightPromise), there is nothing
    // to drain — the call is a no-op success. This preserves the
    // pre-Rule-81 invariant that `signDraftServer`
    // calling `flush()` on an idle store doesn't spuriously fire a
    // PATCH; the D-MIS-3 racing shape is still covered by the two
    // guarded branches below.
    if (!pendingFlush && inFlightPromise === null) {
      return true;
    }

    // J-R7.RULE81.MISSIONS — Rule #81 part 1 (in-flight wait): if a
    // PATCH is already on the wire, await its completion FIRST. The
    // pre-fix path returned `true` immediately here — that was the
    // D-MIS-3 race window. Pinning to the same promise means every
    // caller observes the SAME success/failure outcome, no fan-out
    // race.
    if (inFlightPromise !== null) {
      const inFlightOk = await inFlightPromise;
      // Re-enter to drain anything that landed while we were waiting
      // (the recursive drain). Cap at MAX_FLUSH_DRAIN_DEPTH so a
      // pathologically fast typer can't deadlock the Sign workflow.
      if (pendingFlush) {
        if (_depth >= MAX_FLUSH_DRAIN_DEPTH) {
          lastError.value =
            "Too many in-flight edits — slow down. The latest changes " +
            "cannot be saved before the previous ones finish.";
          serverState.value = "error";
          return false;
        }
        const drainOk = await flush(_depth + 1);
        return inFlightOk && drainOk;
      }
      return inFlightOk;
    }

    // No in-flight PATCH — we're the next writer. Start one and
    // expose the promise so concurrent callers can await it.
    pendingFlush = false;
    serverState.value = "syncing";

    // Run the PATCH inside an IIFE so we can both (a) await it
    // ourselves at the bottom of this function AND (b) expose it via
    // `inFlightPromise` for any concurrent caller that lands during
    // the network round-trip. The promise resolves to `boolean` so
    // the awaiting caller gets the same outcome we do.
    const currentFlight: Promise<boolean> = (async () => {
      let stale = false;
      let succeeded = false;
      try {
        const r = await simulationScenariosApi.patchSimulationScenarioDraft(
          serverId.value!,
          draft.value,
          serverVersion.value ?? undefined,
        );
        serverVersion.value = r.version;
        lastSyncedAt.value = new Date().toISOString();
        lastError.value = null;
        serverState.value = "synced";
        succeeded = true;
      } catch (e) {
        if (isStaleVersion(e)) {
          stale = true;
        } else {
          serverState.value = isNetworkError(e) ? "offline" : "error";
          lastError.value = errorMessage(e);
        }
      }
      if (stale) {
        // Rule #71 stale-version recovery runs outside the in-flight
        // window so a re-entrant flush after the refetch sees a fresh
        // baseline.
        return await refetchAfterStaleVersion();
      }
      return succeeded;
    })();

    inFlightPromise = currentFlight;
    let ok: boolean;
    try {
      ok = await currentFlight;
    } finally {
      // Release the slot IMMEDIATELY after the IIFE settles so the
      // recursive drain below (Rule #81 part 2) doesn't re-await its
      // OWN resolved promise — that would burn a depth counter on a
      // no-op wait and risk hitting MAX_FLUSH_DRAIN_DEPTH on innocent
      // race patterns (e.g. Rule #71's refetch reassigning draft and
      // triggering the watcher).
      inFlightPromise = null;
    }
    // J-R7.RULE81.MISSIONS — Rule #81 part 2 (recursive drain): a
    // pendingFlush bit that landed while we were on the wire means
    // the operator typed during the round-trip — chain another
    // flush so the LATEST edit also reaches the server before this
    // call returns. The slot is released above so the recursive
    // call starts a fresh PATCH rather than awaiting our finished
    // promise.
    if (pendingFlush) {
      if (_depth >= MAX_FLUSH_DRAIN_DEPTH) {
        lastError.value =
          "Too many in-flight edits — slow down. The latest changes " +
          "cannot be saved before the previous ones finish.";
        serverState.value = "error";
        return false;
      }
      const drainOk = await flush(_depth + 1);
      return ok && drainOk;
    }
    return ok;
  }

  /**
   * Explicitly re-submit the current reconciled draft after a rejected save.
   *
   * ``flush()`` intentionally no-ops while idle. After a 422, however, the
   * operator may repair/reconcile the local draft without producing another
   * reactive edit (the Page 2.3 "Revalidate launcher" path is the founding
   * case). This action arms the existing Rule #70/#71 flush machinery so the
   * clean current snapshot is validated by the authoritative server and a
   * successful response clears the stale error state.
   */
  async function retrySave(): Promise<boolean> {
    if (signedAt.value || authoringLocked.value) return false;
    if (!serverId.value) {
      await ensureCreated();
      return serverId.value !== null && serverState.value === "synced";
    }
    pendingFlush = true;
    return await flush();
  }

  /**
   * Rule #71 (Mutation Concurrency Discipline) — F-MIS-2 stale-version
   * recovery (J-R7.RULE71.MISSIONS, sibling of the vehicles recovery
   * in J-R7.RULE71.1).
   *
   * The store's PATCH layer hit an OCC 409. The server's draft is
   * canonical — it has writes from a concurrent tab the operator's
   * local copy never saw. This helper:
   *
   *   1. Refetches the canonical record via ``GET /api/simulationScenarios/{id}``.
   *   2. Replaces the local ``draft`` + ``serverVersion`` + persistence
   *      cache so the screen shows the latest server state on the
   *      next tick.
   *   3. Sets a workflow-level ``lastError`` message naming the
   *      concurrent-edit recovery (NOT a "save failed" generic) so the
   *      operator (a) knows their in-flight edits didn't save, (b)
   *      sees the other tab's changes on screen now, and (c) can
   *      re-apply if they want.
   *
   * Returns ``false`` because the local mutations that triggered the
   * flush did NOT land — the sign path (Rule #70 / J-R7.RULE70.MISSIONS)
   * MUST refuse if the operator clicks Sign before re-editing. Both
   * rules compose: #71 detects + recovers from concurrent edits at the
   * mutation layer; #70 detects stale state at the sign layer; together
   * they make lost-update + stale-sign impossible.
   */
  async function refetchAfterStaleVersion(): Promise<boolean> {
    if (!serverId.value) return false;
    try {
      const r = await simulationScenariosApi.getSimulationScenario(serverId.value);
      // Replace local draft with server's canonical state. We bypass
      // `update()` because we're NOT applying user-driven field diffs
      // — we're snapshot-replacing on a recovery path.
      replaceDraftWithoutFlush(missionRecordToDraft(r));
      serverVersion.value = r.version;
      lastSyncedAt.value = new Date().toISOString();
      serverState.value = "synced";
      // The pre-existing lastError from the 409 is misleading now — we
      // recovered. Surface the recovery as the operator-facing message
      // so the next sign attempt's error chain (`lastError` prefix) is
      // accurate.
      lastError.value =
        "Another tab modified this mission. Your screen was refreshed with the latest state; please re-apply any unsaved edits before signing.";
      return false; // local edits were NOT saved — caller must know
    } catch (e) {
      // The refetch itself failed — leave the store in `error` state
      // with a comprehensive message so the operator understands BOTH
      // that there was a concurrent edit AND that we couldn't recover.
      serverState.value = isNetworkError(e) ? "offline" : "error";
      lastError.value = `Concurrent edit detected (another tab raced ahead), but the refresh failed: ${errorMessage(e)}. Reload the page.`;
      return false;
    }
  }

  async function ensureCreated(): Promise<void> {
    if (authoringLocked.value) return;
    if (!draft.value.createdAt) {
      draft.value.createdAt = new Date().toISOString();
      persistDraft();
    }
    if (serverId.value) return;
    serverState.value = "creating";
    try {
      const r = await simulationScenariosApi.createSimulationScenario(draft.value);
      serverId.value = r.id;
      persistServerId(r.id);
      serverVersion.value = r.version;
      lastSyncedAt.value = new Date().toISOString();
      lastError.value = null;
      serverState.value = "synced";
      scheduleFlush();
    } catch (e) {
      serverState.value = isNetworkError(e) ? "offline" : "error";
      // Rule #13 (fail-loud) + Rule #23 (shared parser) — surface the
      // backend's structured reason via `formatSignError` (the SAME
      // helper the sign path uses) instead of axios's opaque "Request
      // failed with status code 422". The create endpoint validates the
      // whole `SimulationScenarioDraft`, so a stale cached draft (e.g. an inner
      // an obsolete nested key Rule #79 now
      // forbids) returns a Pydantic 422 whose `detail` array names the
      // offending field — pre-fix `errorMessage` only unwrapped a STRING
      // `detail`, so that array fell through to the raw axios message and
      // the operator (and we) never saw WHICH field was rejected. This
      // was the F-MIS create-path mirror of the J-R7 sign-path gap.
      // `formatSignError` returns '' for a pure network drop, where
      // `errorMessage` ("Network Error") is the correct fallback.
      lastError.value = formatSignError(e) || errorMessage(e);
    }
  }

  function update(patch: SimulationScenarioDraftPatch) {
    // J-R7.53 (GAP F) — signed-draft guard. A signed mission is frozen on the
    // server (`flush()` already skips when `signedAt` is set, and a server
    // PATCH would 409), but without this guard a local `update()` still mutated
    // the cached draft silently — diverging the local copy from the signed
    // record. Mirrors `useVehicleStore.update()` (J-R7.31.5, Rule #23) so both
    // wizards freeze edits the same way (Rule #34 sandbox: signed drafts are
    // the one explicitly-frozen exception). Auto-reconcile calls from Page 2.1
    // / 2.4 (GAP D/E) route through here too, so they cannot mutate a signed
    // mission either.
    if (signedAt.value || authoringLocked.value) {
      if (import.meta.env.DEV) {
        console.warn(
          "[useSimulationScenarioStore] update() rejected — draft is locked",
          signedAt.value ?? "catalog-reference",
          "| patch keys:",
          Object.keys(patch),
        );
      }
      return;
    }
    // Rule #115 — enforce the target discriminator/payload transition at the
    // store boundary as well as in the two picker pages. This catches future
    // callers that update `targetType` directly and would otherwise retain a
    // stale `target` until the backend rejects the autosave with HTTP 422.
    let guardedPatch = patch;
    if (
      Object.prototype.hasOwnProperty.call(patch, "launchMode") &&
      patch.launchMode !== null &&
      patch.launchMode !== undefined
    ) {
      const reconciledLaunchMode = reconcileLauncherSelection(patch.launchMode);
      if (reconciledLaunchMode !== patch.launchMode) {
        lastError.value =
          "Launcher transition rejected: launcher_type and launcher_config " +
          "belong to different launcher archetypes.";
        serverState.value = "error";
        return;
      }
    }
    if (Object.prototype.hasOwnProperty.call(patch, "targetType")) {
      const nextTargetType = patch.targetType ?? null;
      const suppliesTarget = Object.prototype.hasOwnProperty.call(
        patch,
        "target",
      );
      const candidateTarget = suppliesTarget
        ? (patch.target ?? null)
        : draft.value.target;
      if (
        suppliesTarget &&
        candidateTarget !== null &&
        nextTargetType !== null &&
        candidateTarget.type !== nextTargetType
      ) {
        // An explicitly supplied mixed pair is a programming error. Do not
        // guess which half the operator intended; reject it before mutation.
        lastError.value =
          `Target transition rejected: target.type='${candidateTarget.type}' ` +
          `does not match targetType='${nextTargetType}'.`;
        serverState.value = "error";
        return;
      }
      guardedPatch = suppliesTarget
        ? patch
        : {
            ...patch,
            ...targetTypeChangePatch(nextTargetType, draft.value.target),
          };
    } else if (
      Object.prototype.hasOwnProperty.call(patch, "target") &&
      patch.target !== null &&
      patch.target !== undefined &&
      draft.value.targetType !== null &&
      patch.target.type !== draft.value.targetType
    ) {
      lastError.value =
        `Target update rejected: target.type='${patch.target.type}' does not ` +
        `match targetType='${draft.value.targetType}'.`;
      serverState.value = "error";
      return;
    }
    // Rule #117 copy-on-write handoff: a catalog fork keeps the catalog's
    // exact NED targetPose until the operator actually edits the target. At
    // that first edit, clear the inherited execution authority atomically so
    // the authored geographic target becomes the sole runtime source.
    if (
      (Object.prototype.hasOwnProperty.call(guardedPatch, "target") ||
        Object.prototype.hasOwnProperty.call(guardedPatch, "targetType")) &&
      !Object.prototype.hasOwnProperty.call(guardedPatch, "targetPose")
    ) {
      guardedPatch = { ...guardedPatch, targetPose: null };
    }
    Object.assign(draft.value, guardedPatch);
    // J-MIS-RULE75-PIN — mark the store dirty SYNCHRONOUSLY. The deep
    // `watch(draft)` below also calls `scheduleFlush()`, but Vue runs
    // watchers on the next microtask — too late for a programmatic
    // `update()` immediately followed (same tick) by `signDraftServer()`
    // which drains pending edits before sealing. That race is exactly the
    // Stage-2 vehicle pin in
    // `Page210Review.signMissionOnServer`: it sets `draft.vehicleId`
    // then signs in the same handler. Without this call the watcher
    // hadn't fired yet, so `flush()` saw `pendingFlush=false` and
    // short-circuited (Rule #81 idle no-op), the PATCH never carried the
    // pin, and the server rejected the sign with the Rule #75 422
    // ("vehicle dependency not provided") on the FIRST attempt — only a
    // retry (after the watcher had flushed) succeeded. Scheduling here
    // makes the pin reach the server before the seal, every time. It is
    // idempotent with the watcher (both just (re)arm the debounce timer
    // + set `pendingFlush`), so no extra PATCH fires.
    scheduleFlush();
    // Note: missions don't currently expose a cross-tab dependency on
    // any of their `update()`-mutable fields (the GNC store's
    // upstream-signed banner only reads `signedAt`, never the draft
    // body). Publishing on every keystroke would generate cross-tab
    // noise without a consumer. If a future cross-store dep arises
    // (e.g. GNC reading mission.target), add a publish branch here
    // mirroring `useVehicleStore.update()`'s cloneSource transition
    // pattern + register the dependency in CROSS_TAB_STATE.yaml.
  }

  function setAuthoringLocked(locked: boolean): void {
    authoringLocked.value = locked;
    if (locked) {
      pendingFlush = false;
      if (flushTimer) {
        clearTimeout(flushTimer);
        flushTimer = null;
      }
    }
  }

  /**
   * J-MIS.4.2 — load a rocket's verified mission recommendation into the draft.
   *
   * Shallow-merges the five Stage 2 sections the recommendation addresses
   * (missionType / launchSetup / launchMode / targetType / target) through the
   * shared `missionSpecToDraft` converter (Rule #23 — the SAME mapping
   * `useMissionBaseline` uses to build the baseline, so "apply the verified
   * mission" lands the draft EXACTLY on its baseline → zero phantom diffs).
   * Untouched sections (launchSite, trajectory, environment, constraints,
   * success criteria and authoring metadata) are left alone by the shallow merge —
   * same discipline as `useGncStore.applyRecommended`.
   *
   * Routes through `update()`, so the signed-draft guard (GAP F) applies: a
   * signed mission is frozen and this becomes a no-op. Exposed for a future
   * "Load verified mission" button / the Stage 2 layout to call. Deliberately
   * NOT auto-invoked on mount: exposing it changes no behaviour until a caller
   * opts in (J-MIS.4.2 surface only).
   */
  function applyRecommended(rec: RecommendedMission): void {
    update(missionSpecToDraft(rec));
  }

  /**
   * J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency) —
   * D-MIS-5 closure. Stamp a page-visit into the draft.
   *
   * Called from every Stage-2 authoring page's `onMounted` so the
   * signed manifest records exactly which pages the operator opened
   * before clicking Sign. Pre-Rule-82 the operator could sign a
   * 3-mandatory-fields-only mission while the readiness checklist
   * showed all-green — Rule #82 + this stamp + the server-side gate
   * make a partial sign require an explicit `acknowledgePartial=true`,
   * AND the audit trail captures which exact pages were skipped.
   *
   * Idempotent (sorted-uniq) so a re-mount of the same page does not
   * duplicate the slug. Rejects slugs not in the canonical set
   * (typos / future-page slugs) loudly via console.warn — the
   * server-side validator (`SimulationScenarioDraft._validate_visited_pages`)
   * is the load-bearing gate, this is the client-side trip wire.
   *
   * J-CAT-VISIT-LOCK (Rule #15 root-cause + Rule #23 vehicle-parity) —
   * a page visit is an operator-AWARENESS signal, not a draft-body
   * edit, so it is gated ONLY by `signedAt` (a signed mission's
   * `visitedPages` is frozen into the manifest — mutating it would
   * diverge from `signed_hash`, GAP F). It is deliberately NOT routed
   * through `update()`, whose `authoringLocked` arm also blocks
   * catalog-reference (unsigned) edits: pre-fix, an operator who
   * browsed all nine pages while the mission was catalog-reference
   * locked, then forked/unlocked, saw 0/9 at Review (Rule #82 sign
   * block) because every `recordVisit` silently no-op'd on the lock.
   * `useVehicleStore.update()` gates only on `signedAt`, so the vehicle
   * wizard never had this bug; this aligns the mission visit path with
   * it. The deep `watch(draft)` persists the new array locally + arms a
   * flush; `flush()` itself no-ops while `authoringLocked`/unsaved, so a
   * visit recorded under a catalog-reference lock stays local until the
   * operator forks (the fork carries the draft, visits included).
   */
  function recordVisit(slug: SimulationScenarioAuthoringPageSlug): void {
    if (!AUTHORING_PAGE_SET.has(slug)) {
      if (import.meta.env.DEV) {
        console.warn(
          "[useSimulationScenarioStore] recordVisit() ignored — unknown slug:",
          slug,
          "| allowed:",
          Array.from(AUTHORING_PAGE_SET),
        );
      }
      return;
    }
    // A SIGNED mission freezes its manifest projection — do not mutate.
    // A catalog-reference `authoringLocked` must NOT suppress visits.
    if (signedAt.value) return;
    const current = (draft.value.visitedPages ??
      []) as SimulationScenarioAuthoringPageSlug[];
    if (current.includes(slug)) return; // idempotent
    // Sorted-uniq matches the server's canonical projection so the
    // local cache and the next PATCH body agree bit-for-bit.
    const next = Array.from(
      new Set([...current, slug]),
    ).sort() as SimulationScenarioAuthoringPageSlug[];
    // Direct assign (not `update()`) to bypass the `authoringLocked`
    // arm; the deep `watch(draft)` handles persist + debounced flush.
    draft.value.visitedPages = next;
  }

  /**
   * J-CAT-PAGE26-UNLOCK-RESTORE (Rule #15 root-cause + Rule #23 parity) —
   * persist a solved/selected trajectory shape (Page 2.9).
   *
   * Page 2.9 (Trajectory) is a DESIGN/COMPUTE surface, not catalog data:
   * solving the fan and picking a shape writes a DERIVED mission-draft
   * estimate (the picked solution + its solver hash + inputs
   * fingerprint), not a catalog artifact. The original "Finding D" design
   * therefore froze this page ONLY on `signedAt` and left it live while
   * exploring a read-only catalog reference. The interim
   * `setAuthoringLocked(isWizardLocked)` binding (mission store now blocks
   * every `update()` under a catalog-reference lock) silently broke that
   * write path — the operator could open Page 2.9 but selecting a shape
   * no-op'd. Like `recordVisit`, a trajectory estimate is a design write,
   * so it is gated ONLY by `signedAt` (a signed mission freezes it into
   * the manifest) and deliberately NOT routed through `update()`. The deep
   * `watch(draft)` persists it locally + arms a flush; `flush()` no-ops
   * while `authoringLocked`/unsaved, so a shape picked under a catalog
   * reference stays local until the operator forks.
   */
  function updateTrajectory(trajectory: Record<string, unknown> | null): void {
    // A SIGNED mission freezes its manifest projection — do not mutate.
    // A catalog-reference `authoringLocked` must NOT suppress design
    // compute output (Rule #15 — the interim over-lock regression).
    if (signedAt.value) return;
    draft.value.trajectory = trajectory;
  }

  /**
   * J-R7.RULE82.MISSIONS — derived projection for UI consumers.
   *
   * Pure function over the current draft + the canonical authoring-
   * page set. Mirrors the Python `_build_completion_ratio` shape so a
   * pre-sign preview matches the post-sign manifest projection
   * bit-for-bit (Rule #20 deterministic). Page 2.10's CompletionMeter
   * reads this to decide:
   *   * whether to show the partial-sign warning banner
   *   * whether to show the `acknowledge_partial` checkbox
   *   * whether `signDraftServer()` should be allowed to fire without
   *     the operator's explicit acknowledgement
   */
  const completionRatio = computed(() => {
    const visited = (draft.value.visitedPages ??
      []) as SimulationScenarioAuthoringPageSlug[];
    const visitedSet = new Set(
      visited.filter((s) => AUTHORING_PAGE_SET.has(s)),
    );
    const total = SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS.length;
    const visitedArr = Array.from(visitedSet).sort();
    const skippedArr = SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS.filter(
      (s) => !visitedSet.has(s),
    ).slice();
    return {
      visitedPages: visitedArr as SimulationScenarioAuthoringPageSlug[],
      totalPages: total,
      skippedPages: skippedArr as SimulationScenarioAuthoringPageSlug[],
      ratio: total > 0 ? visitedSet.size / total : 1,
    };
  });

  /**
   * J-R7.RULE23.MISSION-REHYDRATION — load a server `SimulationScenarioRecord` into
   * the wizard store SAFELY.
   *
   * F-MIS-4 closure (latent-bomb trap defused). The server's
   * ``SimulationScenarioRecord.draft`` is wire-cased — its nested unit fields are
   * camelCase (``latDeg``, ``attitudeDeg``, …) while the TypeScript
   * sub-specs read snake_case (``lat_deg``, ``attitude_deg``, …). A
   * direct ``mission.draft = response.draft`` (or
   * ``Object.assign(mission.draft, response.draft)``) would silently
   * leave every nested field undefined — the wizard forms would show
   * empty inputs with no error toast.
   *
   * This method is the ONLY supported rehydration path: it routes the
   * server payload through :func:`missionRecordToDraft` (the
   * camelCase→snake_case adapter), restores authoring metadata, and
   * captures the server-side identity fields (``version``, ``signedAt``,
   * ``signedBy``, ``signedHash``, ``serverId``) so the
   * resulting state is a faithful local mirror of the server record.
   *
   * After loading, future flush calls (Rule #71 OCC) and sign calls
   * (Rule #70 atomicity) work normally — the captured ``version``
   * becomes the ``If-Match`` baseline + the ``expectedVersion``
   * baseline.
   *
   * Side effects (mirror what `ensureCreated` would establish for a
   * fresh record):
   *   * replaces ``draft`` with the snake-cased copy of ``record.draft``;
   *   * persists it to localStorage (so a refresh after a
   *     `loadFromServer` survives the cache layer too);
   *   * sets ``serverId`` + persists it (so subsequent edits PATCH the
   *     loaded record, not a new one);
   *   * captures the signed state so the wizard correctly shows the
   *     frozen UI for a sealed record.
   *
   * Callers (currently absent — Rule #16 forward-compat reach) MUST
   * use this helper; the CI gate
   * ``tools/check_no_raw_record_assign.py`` (Rule #59 tested + #60
   * deadlined) rejects any new ``draft.value = something.draft`` or
   * ``Object.assign(draft.value, response.draft)`` write outside this
   * function + the existing ``loadDraft`` localStorage path.
   */
  function loadFromServer(record: simulationScenariosApi.SimulationScenarioRecord): void {
    // Replace the local draft with a CONVERTED copy (camelCase nested
    // keys snake-cased through `missionRecordToDraft`). Bypasses
    // `update()` because we're snapshot-replacing on a rehydration
    // path — there is no per-field operator intent to diff here.
    replaceDraftWithoutFlush(missionRecordToDraft(record));
    // Identity + auth fields land verbatim (camelCase on both sides).
    serverId.value = record.id;
    persistServerId(record.id);
    serverVersion.value = record.version;
    lastSyncedAt.value = new Date().toISOString();
    lastError.value = null;
    // Signed state — `signed` overrides `synced` to surface the frozen
    // UI immediately + suppress the per-tick debounce (`flush()` skips
    // when `signedAt !== null`).
    signedAt.value = record.signedAt;
    signedHash.value = record.signedHash;
    serverState.value = record.signedAt !== null ? "signed" : "synced";
  }

  /**
   * Foreground server rehydration for downstream run builders. The persisted
   * id alone is not enough after a hard refresh because signed/version
   * metadata lives only in memory until the record is fetched again.
   */
  async function rehydrateServerRecord(): Promise<boolean> {
    const id = serverId.value;
    if (!id) return true;
    try {
      const r = await simulationScenariosApi.getSimulationScenario(id);
      loadFromServer(r);
      return true;
    } catch (e) {
      // Rule #15 orphan recovery — the persisted `serverId` points at a
      // mission the backend no longer has (its in-memory store was reset /
      // redeployed, so `GET /design/simulation-scenarios/{id}` 404s). This is NOT a hard error:
      // parking `serverState='error'` here left the wizard stuck, spammed the
      // console with a repeating 404, and silently blocked signing. Instead
      // drop the dead id and mint a fresh record from the preserved local
      // draft. A locked/frozen record is exempt — it must not be re-created
      // behind the operator's back.
      if (isOrphanedRecord(e) && !authoringLocked.value) {
        return await recreateAfterOrphan();
      }
      serverState.value = isNetworkError(e) ? "offline" : "error";
      lastError.value = `Could not refresh mission record before building run source: ${errorMessage(e)}`;
      return false;
    }
  }

  /**
   * Rule #15 orphan recovery — mirrors `useVehicleStore::recreateAfterOrphan`
   * and the GNC flush orphan branch (Rule #23 — one 404-recovery contract on
   * every wizard surface). Discards ONLY the dangling server binding + stale
   * sign metadata and POSTs a fresh record carrying the CURRENT local draft,
   * so downstream run building and the eventual sign land on a record that
   * exists. The local `draft` is preserved (unlike `reset()`). Returns `true`
   * when a new id was minted; `false` when the re-create POST itself failed
   * (`ensureCreated` already parked the cause on `serverState`/`lastError`).
   */
  async function recreateAfterOrphan(): Promise<boolean> {
    serverId.value = null;
    persistServerId(null);
    serverVersion.value = null;
    lastSyncedAt.value = null;
    signedAt.value = null;
    signedHash.value = null;
    lastError.value = null;
    serverState.value = "idle";
    await ensureCreated();
    return serverId.value !== null;
  }

  function reset() {
    // J-R7.RULE77.1 — capture pre-reset signedAt so the publish
    // honestly says whether the signature was actually cleared.
    const wasSigned = signedAt.value !== null;
    const previousServerId = serverId.value;
    const previousServerVersion = serverVersion.value;
    const fresh = freshSimulationScenarioDraft();
    fresh.createdAt = new Date().toISOString();
    replaceDraftWithoutFlush(fresh);
    serverId.value = null;
    persistServerId(null);
    serverVersion.value = null;
    lastSyncedAt.value = null;
    signedAt.value = null;
    signedHash.value = null;
    authoringLocked.value = false;
    lastError.value = null;
    serverState.value = "idle";    persistDraft();
    // J-R7.RULE77.1 — Cross-Tab Coherence (Rule #77). Publish so the
    // GNC store's upstream-signed banner clears in any tab that had
    // the GNC page open against the now-reset mission.
    if (
      wasSigned &&
      previousServerId !== null &&
      previousServerVersion !== null
    ) {
      publishMissionChange("unsigned", {
        fromValue: "was-signed",
        recordId: previousServerId,
        recordVersion: previousServerVersion,
      });
    }
    publishMissionChange("draft-replaced");
  }

  function cloneToEdit() {
    const vehicleStore = useVehicleStore();
    const workspaceStore = useWorkspaceStore();
    const wasSigned = signedAt.value !== null;
    const previousServerId = serverId.value;
    const previousServerVersion = serverVersion.value;
    const reboundVehicleId =
      vehicleStore.signedAt !== null && vehicleStore.serverId !== null
        ? vehicleStore.serverId
        : null;

    signedAt.value = null;
    signedHash.value = null;
    serverId.value = null;
    serverVersion.value = null;
    lastSyncedAt.value = null;
    authoringLocked.value = false;
    lastError.value = null;
    serverState.value = "idle";
    if (reboundVehicleId !== null) {
      draft.value.vehicleId = reboundVehicleId;
    }
    persistDraft();
    persistServerId(null);
    workspaceStore.captureBaseline();
    if (
      wasSigned &&
      previousServerId !== null &&
      previousServerVersion !== null
    ) {
      publishMissionChange("unsigned", {
        fromValue: "was-signed",
        recordId: previousServerId,
        recordVersion: previousServerVersion,
      });
    }
    publishMissionChange("draft-replaced");
  }

  /**
   * Drain any pending PATCH then call ``POST /design/simulation-scenarios/{id}/sign``.
   * Returns the server `SimulationScenarioRecord` on success or `null` if the
   * sign couldn't proceed (offline / 4xx — see `lastError`).
   *
   * Rule #70 (Workflow Atomicity Discipline) — SG-6 / F-MIS-1 closure
   * (J-R7.RULE70.MISSIONS). Three-part contract that mirrors
   * `useVehicleStore.signDraftServer` (J-R7.RULE70.1):
   *
   *   1. ``flush()`` now returns ``Promise<boolean>``; if a pending /
   *      inflight PATCH fails (422 validation, 5xx, network drop) the
   *      sign is refused with a workflow-level error message — pre-fix
   *      the silent ``Promise<void>`` let the sign proceed and seal
   *      bytes the operator never saw.
   *   2. ``serverVersion.value`` (the optimistic-concurrency guard) is
   *      forwarded as ``expectedVersion`` so the server's defense-in-
   *      depth check fires when a concurrent PATCH from another tab
   *      raced ahead.
   *   3. A 409 from the backend (stale version detected server-side)
   *      lands in ``lastError`` via ``formatSignError`` so the
   *      ApprovalGate renders the actionable "reload, review, re-sign"
   *      diagnostic instead of "check connectivity".
   */
  async function signDraftServer(
    summary: string = "",
    acknowledgePartial: boolean = false,
  ): Promise<simulationScenariosApi.SimulationScenarioRecord | null> {
    if (!serverId.value) {
      await ensureCreated();
      if (!serverId.value) return null;
    }
    if (flushTimer) {
      clearTimeout(flushTimer);
      flushTimer = null;
      // Mark the cancelled debounce as still-pending so the drain
      // below picks it up. Without this, a click-Sign-during-debounce
      // would drop the typed but never-flushed edit (the J-R7.RULE81
      // mirror of the original Rule #70 sign-time gap on the debounce
      // side of the queue).
      pendingFlush = true;
    }
    // J-R7.RULE81.MISSIONS — Rule #81 (Debounced-Flush Drainage):
    // ALWAYS drain (not "only if pending/inflight") so the contract
    // is uniform — `flush()` itself fast-paths the no-op case so
    // this is a no-op when truly idle but bounds the worst case when
    // the operator clicked Sign on top of a queue (debounced typing
    // + in-flight PATCH + freshly-arrived edit, the D-MIS-3 racing
    // shape). The recursive drain inside `flush()` chains any
    // pendingFlush that lands mid-await, so by the time we return
    // here ALL queued writes are on the server.
    //
    // Rule #70 part 1 — boolean return means failure surfaces, not
    // gets swallowed silently.
    const flushOk = await flush();
    if (!flushOk) {
      const detail = lastError.value || "unknown error";
      lastError.value = `Sign blocked: pending changes failed to save (${detail}). Reload the page to retry.`;
      serverState.value = "error";
      return null;
    }
    try {
      // Rule #70 part 2 — forward `serverVersion` as the OCC guard.
      // `serverVersion.value` is `number | null`; coerce `null` to
      // `undefined` so the API helper omits the field on the wire
      // (pre-`ensureCreated` calls or a never-synced draft fall back
      // to the legacy unguarded path; the server treats `None` as
      // "no concurrency check" for backward compat).
      //
      // J-R7.RULE82.MISSIONS — Rule #82: forward `acknowledgePartial`
      // so the operator's explicit decision to seal a partial mission
      // (or not) is the AUDIT-VISIBLE thing the server reasons over,
      // not an implicit default. Default is `false` — Page 2.10 only
      // flips it to `true` when the operator ticks the
      // "I acknowledge defaults" checkbox on a partial draft.
      const r = await simulationScenariosApi.signSimulationScenario(
        serverId.value,
        summary,
        serverVersion.value ?? undefined,
        acknowledgePartial,
      );
      signedAt.value = r.signedAt;
      signedHash.value = r.signedHash;
      serverVersion.value = r.version;
      serverState.value = "signed";
      lastError.value = null;
      // J-R7.RULE77.1 — Cross-Tab Coherence (Rule #77). Mirror the
      // publish vehicle store does on sign. The GNC wizard's
      // upstream-signed banner reads `useSimulationScenarioStore().signedAt`,
      // so a sign here must reach sibling tabs that have the GNC
      // page open. The wire carries the complete identity tuple only
      // so the receiving tab can invalidate the matching record and
      // refetch it; browser traffic is never signing authority.
      if (r.signedAt !== null && r.signedHash !== null) {
        publishMissionChange("signed", {
          recordId: r.id,
          recordVersion: r.version,
          signedAt: r.signedAt,
          signedHash: r.signedHash,
        });
      }
      return r;
    } catch (e) {
      serverState.value = isNetworkError(e) ? "offline" : "error";
      // Rule #70 part 3 — prefer the backend's structured reason over
      // axios's opaque status string. `formatSignError` handles three
      // FastAPI envelopes:
      //   * string detail ("already signed")
      //   * Pydantic 422 array
      //   * object {message, gaps[]} (incomplete) or
      //     {message, reason, rule, stored_version, expected_version}
      //     (Rule #70 409) — the latter surfaces the "version
      //     mismatch" semantic the ApprovalGate renders verbatim.
      lastError.value = formatSignError(e) || errorMessage(e);
      return null;
    }
  }

  // ── Derived flags drive wizard nav unlocking ─────────────────────────────
  const hasMissionType = computed(() => draft.value.missionType !== null);
  const hasLaunchSite = computed(() => draft.value.launchSite !== null);
  const hasLaunchSetup = computed(() => draft.value.launchSetup !== null);
  const hasTargetType = computed(() => draft.value.targetType !== null);
  const hasTarget = computed(() => draft.value.target !== null);

  // ──────────────────────────────────────────────────────────────────
  // J-R7.RULE77.1 — Cross-Tab Coherence (Rule #77) subscriber.
  //
  // The mission store rehydrates itself from the server when ANY of:
  //   * its own `mission:draft-replaced` event fires (another tab
  //     reset the mission, possibly re-creating it)
  //   * its own `mission:signed` / `mission:unsigned` fires (mirror
  //     of useVehicleStore — pre-fix only the publisher knew)
  //
  // Notice we do NOT rehydrate on vehicle:clone-source-changed — the
  // mission DRAFT itself doesn't depend on the vehicle's cloneSource
  // (the baseline does, and the baseline's `watch(cloneSource)`
  // composable re-resolves automatically once the VEHICLE store
  // re-hydrates its own clonseSource). The layout-level subscriber
  // (MissionWizardLayout) is what surfaces the toast — the store
  // itself stays quiet so unit tests don't double-fire.
  // ──────────────────────────────────────────────────────────────────
  async function _rehydrateFromServer(): Promise<void> {
    const id = serverId.value;
    if (!id) return;
    try {
      const r = await simulationScenariosApi.getSimulationScenario(id);
      loadFromServer(r);
      lastError.value = null;
    } catch {
      // Best-effort sync; next event or operator action retries.
    }
  }

  // See useVehicleStore for the onScopeDispose rationale (Pinia
  // dispose ⇒ unsubscribe ⇒ no stale listeners leaking across tests
  // or across Pinia instances).
  const unsubscribeCrossTab = subscribeWizardChanges((msg) => {
    if (msg.store !== "mission") return;
    if (msg.kind === "draft-replaced") {
      void _rehydrateFromServer();
    } else if (msg.kind === "signed" || msg.kind === "unsigned") {
      if (msg.recordId !== serverId.value) return;
      void _rehydrateFromServer();
    }
  });
  onScopeDispose(() => {
    unsubscribeCrossTab();
  });

  return {
    draft,
    serverId,
    serverState,
    serverVersion,
    lastSyncedAt,
    signedAt,
    signedHash,
    lastError,
    authoringLocked,
    setAuthoringLocked,
    update,
    updateTrajectory,
    applyRecommended,
    recordVisit,
    completionRatio,
    hydrateDraft,
    loadFromServer,
    reset,
    cloneToEdit,
    ensureCreated,
    rehydrateServerRecord,
    flush,
    retrySave,
    signDraftServer,
    hasMissionType,
    hasLaunchSite,
    hasLaunchSetup,
    hasTargetType,
    hasTarget,
  };
});

/**
 * Reconcile every discriminator-dependent payload in a whole SimulationScenarioDraft
 * snapshot before the owning ref is replaced. This is intentionally the
 * single invariant boundary used by local reset, server-record hydration,
 * stale-version recovery, and scenario/workspace hydration.
 */
function reconcileSimulationScenarioDraftSnapshot(next: SimulationScenarioDraft): SimulationScenarioDraft {
  const launchMode =
    next.launchMode !== null && typeof next.launchMode === "object"
      ? reconcileLauncherSelection(next.launchMode)
      : next.launchMode;
  const targetSelection = reconcileTargetSelection({
    targetType: next.targetType,
    target: next.target,
  });
  if (
    launchMode === next.launchMode &&
    targetSelection.targetType === next.targetType &&
    targetSelection.target === next.target
  ) {
    return next;
  }
  return {
    ...next,
    launchMode,
    ...targetSelection,
  } as SimulationScenarioDraft;
}

/**
 * Load the draft from localStorage ONLY (never from a server response).
 *
 * J-R7.21.21-F7 — this is a load-bearing invariant, not an accident. The
 * cached draft preserves the TS snake_case casing the wizard wrote, whereas a
 * `SimulationScenarioRecord` server response is camelCase-aliased on its nested unit
 * fields (`launchSetup.attitudeDeg`) — see `simulationScenariosApi.SimulationScenarioRecord.draft`.
 * `flush()`/`ensureCreated()` deliberately keep only the response METADATA
 * (serverId, version, signedAt) and never write `r.draft` back, so the
 * camel/snake round-trip mismatch can never bite. A future "load mission from
 * server" flow MUST convert (adapter or scenarios passthrough-Dict), not
 * Object.assign the raw response draft.
 */
function loadDraft(): SimulationScenarioDraft {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return freshSimulationScenarioDraft();
    const parsed = JSON.parse(raw) as SimulationScenarioDraftPatch;
    const cachedLaunchMode = parsed.launchMode;
    const reconciledLaunchMode =
      cachedLaunchMode !== null && typeof cachedLaunchMode === "object"
        ? reconcileLauncherSelection(cachedLaunchMode as LaunchModeSpec)
        : cachedLaunchMode;
    const launcherSelectionMigrated = reconciledLaunchMode !== cachedLaunchMode;
    parsed.launchMode = reconciledLaunchMode;
    const cachedTargetType = parsed.targetType;
    const cachedTarget = parsed.target;
    const reconciledTarget = reconcileTargetSelection({
      targetType: cachedTargetType,
      target: cachedTarget,
    });
    const targetSelectionMigrated =
      reconciledTarget.targetType !== cachedTargetType ||
      reconciledTarget.target !== cachedTarget;
    Object.assign(parsed, reconciledTarget);
    const fresh = freshSimulationScenarioDraft();
    const knownKeys = new Set(Object.keys(fresh));
    const filtered = Object.fromEntries(
      Object.entries(parsed).filter(([key]) => knownKeys.has(key)),
    ) as SimulationScenarioDraftPatch;
    const loaded = reconcileSimulationScenarioDraft({ ...fresh, ...filtered });
    if (
      launcherSelectionMigrated ||
      targetSelectionMigrated
    ) {
      // Rule #115 persists a repaired discriminator/payload pair here so
      // a stale local draft cannot reproduce the same 422 after the next reload.
      localStorage.setItem(STORAGE_KEY, JSON.stringify(loaded));
    }
    return loaded;
  } catch {
    return freshSimulationScenarioDraft();
  }
}

function loadServerId(): string | null {
  try {
    return localStorage.getItem(SERVER_ID_KEY);
  } catch {
    return null;
  }
}

function isNetworkError(e: unknown): boolean {
  if (!e || typeof e !== "object") return true;
  const r = (e as { response?: { status?: number } }).response;
  return !r || typeof r.status !== "number";
}

/**
 * Rule #15 — an "orphaned" record is one the backend answers `404` for: the
 * id we hold in localStorage no longer resolves because the server's store was
 * reset / redeployed. Distinct from a network drop (no `response.status`, →
 * `offline`) and from any other 4xx/5xx (→ `error`).
 */
function isOrphanedRecord(e: unknown): boolean {
  const r = (e as { response?: { status?: number } })?.response;
  return r?.status === 404;
}

/**
 * Rule #71 — stale-version 409 vs already-signed 409 discriminator.
 *
 * The backend uses HTTP 409 for two structurally different conflicts on
 * ``PATCH /draft``:
 *
 *   * ``409 "mission is signed and frozen; create a new draft instead"``
 *     — caller tried to mutate a sealed record. The recovery path is
 *     "create a new mission", not auto-refetch.
 *   * ``409 {message, reason, rule: "Rule #71 …", stored_version,
 *     expected_version}`` — OCC fired: another tab raced ahead. The
 *     store SHOULD refetch + warn the operator + abandon the local
 *     in-flight mutations.
 *
 * Mirrors :func:`useVehicleStore::isStaleVersion` (Rule #23 — same
 * envelope discrimination on both wizard surfaces). Sniffs the
 * structured ``detail`` envelope: a string detail = legacy
 * "signed and frozen" path; an object detail with ``rule: "Rule #71 …"``
 * = the OCC path.
 */
function isStaleVersion(e: unknown): boolean {
  if (!e || typeof e !== "object") return false;
  const status = (e as { response?: { status?: number } }).response?.status;
  if (status !== 409) return false;
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response
    ?.data?.detail;
  if (!detail || typeof detail !== "object") return false;
  const rule = (detail as { rule?: unknown }).rule;
  return typeof rule === "string" && rule.includes("Rule #71");
}

function errorMessage(e: unknown): string {
  // Mission PATCH failures include both HTTPException string details and
  // Pydantic arrays such as `target.alt_m <= 20000`. The previous local
  // parser handled only the string form, so WizardFooter displayed Axios's
  // opaque status line and hid the actual rejected field. The shared parser
  // covers every FastAPI envelope and preserves network-error messages.
  return formatRunErrorMessage(e);
}
