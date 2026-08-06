/**
 * Stage 1 wizard state — `VehicleDraft` builder + backend-sync layer.
 *
 * Phase 10.5 J-10.5.3: the store now owns BOTH the local content and a
 * server record id. localStorage stays as an optimistic cache so the
 * wizard never blocks on a network roundtrip; mutations are debounced
 * + PATCHed against ``/api/vehicles/{id}/draft``. The first
 * `ensureCreated()` call in an authenticated session POSTs a record so
 * subsequent saves have something to attach to.
 *
 * Offline tolerance: if the network or auth is unavailable, every
 * backend hop is allowed to fail silently — ``serverState`` reflects
 * the cause and the wizard keeps working from localStorage. The user
 * can always retry by triggering a mutation (next watcher fires →
 * `flush()` re-attempts).
 *
 * Sign-off: `signDraftServer()` short-circuits any pending debounced
 * PATCH, then calls ``POST /api/vehicles/{id}/sign`` so the artifact
 * hash committed to the audit chain is the *server's* canonical hash,
 * not a frontend-computed one.
 */
import { defineStore } from "pinia";
import { computed, onScopeDispose, ref, toRef, watch } from "vue";
import type {
  MissionClass,
  StageSpec,
  VehicleDraft,
  VehicleAuthoringPageSlug,
} from "@/types/vehicle";
import {
  CLASS_META,
  freshVehicleDraft,
  makeFreshStage,
  VEHICLE_AUTHORING_PAGE_SLUGS,
} from "@/types/vehicle";
import * as vehiclesApi from "@/api/vehicles";
import { formatSignError } from "@/lib/signResult";
import { isStagePropulsionDefault } from "@/composers/loadCatalogPropulsion";
import {
  isCompleteMassProperties,
  isStageMassComplete,
  isStageUnpowered,
} from "@/composers/stageMassReadiness";
import { vehicleRecordToDraft } from "@/composers/vehicleRecordToDraft";
import { useToastStore } from "@/stores/useToastStore";
import { deepFreeze, useBaseline } from "@/composables/useBaseline";
// J-R7.RULE77.1 — Cross-Tab Coherence (Rule #77). Publish on every
// state change that another wizard's reactive layer depends on so a
// concurrent edit in a sibling tab cannot silently drift the
// downstream baseline (D-MIS-7 closure). The current cross-store
// dependencies that listen for `store: 'vehicle'` notifications:
//   * useMissionBaseline + the
//     MissionWizardLayout's `cloneSource` ref → 'clone-source-changed'
//   * useGncStore.upstreamSignedAt → 'signed' / 'unsigned'
// See `docs/system/CROSS_TAB_STATE.yaml` for the registry.
import { publishVehicleChange, subscribeWizardChanges } from "@/lib/cross-tab";

// J-R11.8.4-FOLLOWUP / J-ARCH-SEEKER-MOVE — `freshVehicleDraft()` (imported
// above) initialises the LEGACY seeker fallback slot as `draft.seekerConfig =
// null`. Seeker authoring moved to Stage 3.3b (`Page33bSeeker.vue` →
// `gnc.draft.seeker`); `useSimStore.startMockRun()` prefers that GNC source and
// falls back to this field, forwarding it as `RunRequest.seeker_override` and
// closing the Rule #9 cross-store edge to Stage 4. The factory is the
// single source of truth — loadDraft()'s spread (below) preserves a
// `null` default for any locally-cached draft that pre-dates this
// session (bit-exact backward compatibility).
//
// @req SR-SEE-WIRE-001 SR-R11.8.4-FOLLOWUP-001

// Storage key bumped to v2 in J-R7.7.5.6 (Rule #14 closure) — three
// FrameSpec / StageSpec / (historical) ThermalLimit fields were renamed
// from "half-camelCase" to full camelCase (wallThickness_mm →
// wallThicknessMm and maxTemp_C →
// maxTempC) to match the Pydantic alias generator. ThermalLimit itself
// was later deleted in J-R7.31.36 (silent vaporware removal), but the
// v2 key bump stays because FrameSpec still owns the rename.
//
// J-R7.8.4 — Bumped to v3 because `CanardGeomSpec.sweepDeg` was
// renamed to `sweep_deg` to eliminate the lone camelCase outlier in
// an otherwise all-snake struct, letting the Rule #14 parity gate
// register the pair. `loadDraft()` below performs an in-place
// migration on read so operators authoring under v2 keep their
// canard dimensions across the upgrade — the migration is the
// converse of the rename (camel → snake on every stage's canardGeom).
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — Bumped to v4. The v4 shape
// adds the `physicsLineage` field that splits operator-intent
// (`cloneSource`) from physics-origin (`physicsLineage`). The v3→v4
// migrator in `loadDraft()` rewrites POISONED v3 drafts (the §54 leak
// shape: `cloneSource` non-null + `aerodynamics` null, produced by the
// pre-plan `IdentityFamilyPicker → Reset physics to family defaults`
// path) into a clean family-default lineage so operators are not
// stranded with mismatched `cloneSource` after the deploy. Clean v3
// drafts with real catalog data migrate to `library-clone` lineage.
const STORAGE_KEY = "jihad.vehicle.draft.v4";
const LEGACY_STORAGE_KEY_V3 = "jihad.vehicle.draft.v3";
const LEGACY_STORAGE_KEY_V2 = "jihad.vehicle.draft.v2";
const SERVER_ID_KEY = "jihad.vehicle.serverId.v2";
const RECORD_LINEAGE_KEY = "jihad.vehicle.recordLineage.v1";

/**
 * localStorage key for a non-authoritative signed-record cache envelope.
 *
 * J-CAT-SIGN-PERSIST (2026-07-05) — closes an asymmetry that made a signed
 * fork silently "enter catalog mode" after a reload. The catalog-reference /
 * catalog-customized lock survives a refresh (`useScenarioStore`'s
 * `jihad.scenario.current.v1` — J-CAT-LOCK-PERSIST) and the backing record id
 * survives (`SERVER_ID_KEY`), but the sibling SIGNED lock lived only in memory.
 * So `isWizardLocked = isSigned || isCatalogReferenceLocked` had one durable
 * half and one volatile half: reload a signed catalog-customized fork and
 * `signedAt` reset to null, flipping the frozen record back to an EDITABLE
 * "CATALOG CUSTOMIZED" surface (Rule #89 identity continuity + Rule #103
 * mode-invariance violation — the signed-artifact-status domain fact drifted).
 *
 * The envelope binds record/version/time/hash so mixed legacy values are
 * detectable, but it never restores `signedAt` or `signedHash`. The persisted
 * `serverId` alone creates a provisional read-only lock; Stage 1 and every
 * execution entry re-fetch the server record before treating the vehicle as
 * signed or unsigned. Bump the suffix if the shape changes.
 */
const SIGNED_STATE_KEY = "jihad.vehicle.signed.v2";
const LEGACY_SIGNED_STATE_KEY = "jihad.vehicle.signed.v1";
const FLUSH_DEBOUNCE_MS = 400;

/**
 * J-R7.RULE81.VEHICLES — Rule #81 (Debounced-Flush Drainage) drain cap.
 *
 * Mirror of :data:`useSimulationScenarioStore.MAX_FLUSH_DRAIN_DEPTH` — bounds the
 * recursive drain inside :func:`flush` so a pathological typer can't
 * deadlock the Sign workflow. 8 iterations × (in-flight + debounce)
 * is more than enough for any realistic operator pace while keeping
 * the worst-case `signDraftServer` latency bounded (Rule #13 + #70).
 */
const MAX_FLUSH_DRAIN_DEPTH = 8;

/**
 * Lifecycle states for the backend sync.
 *
 *   * ``idle``      — no server interaction yet (pre-`ensureCreated`)
 *   * ``creating``  — POST in flight
 *   * ``syncing``   — PATCH in flight
 *   * ``synced``    — local + remote in agreement
 *   * ``offline``   — backend unreachable; localStorage is canonical
 *   * ``error``     — backend rejected the payload (4xx/5xx); user
 *                     must edit + retry, or `reset()` and start over
 *   * ``signed``    — record is frozen on the server; PATCH is locked
 */
export type VehicleServerState =
  | "idle"
  | "creating"
  | "syncing"
  | "synced"
  | "offline"
  | "error"
  | "signed";

export const useVehicleStore = defineStore("vehicle", () => {
  const draft = ref<VehicleDraft>(loadDraft());
  // `visitedPages` is a server-owned projection. A browser-restored value is
  // neither authority nor evidence, so never expose it even transiently while
  // a new/existing record is being resolved.
  draft.value.visitedPages = [];
  persistDraft();
  const serverId = ref<string | null>(loadServerId());
  // J-CAT-SIGN-PERSIST — seed the signed identity from localStorage so a
  // signed fork stays frozen (locked) across a refresh, coherent with the
  // persisted `serverId` + the persisted scenario lock. Without this the
  // in-memory-only `signedAt` reset to null on reload and the frozen record
  // reverted to an editable "CATALOG CUSTOMIZED" surface (see SIGNED_STATE_KEY).
  // Validate/retire any persisted signature envelope now. Whether it exists
  // or not, a persisted server id remains unknown authority until GET proves
  // the current record is unsigned or installs its complete signed tuple.
  loadSignedState(serverId.value);
  // Browser persistence may keep the UI locked while authority is checked,
  // but it may never manufacture `signedAt` / `signedHash`. Those two refs are
  // populated only by a complete VehicleRecord returned by the server.
  const signedAt = ref<string | null>(null);
  const signedHash = ref<string | null>(null);
  const signatureVerificationPending = ref(serverId.value !== null);
  const _initialRecordLineage = loadRecordLineage();
  const parentVehicleId = ref<string | null>(
    _initialRecordLineage.parentVehicleId,
  );
  const variantOfRocketId = ref<string | null>(
    _initialRecordLineage.variantOfRocketId,
  );
  // J-CAT-FORK-SOLE-GATE — the single, authoritative "did the operator fork?"
  // signal. A fork is the ONLY thing that detaches the workspace from a locked
  // catalog reference and makes the Vehicle → Mission → GNC chain editable
  // (user rule: "اذا لم اعمل فورك فيجب ان تكون مغلقة" — no fork ⇒ locked).
  // Both lineage markers are backend-owned (`POST /api/vehicles/fork`) and
  // persisted to localStorage (RECORD_LINEAGE_KEY): `variantOfRocketId` for a
  // catalog-rocket fork, `parentVehicleId` for a signed-vehicle fork. Signing a
  // draft does NOT set either, so `signedAt` alone must never be treated as a
  // fork/unlock trigger (that was the F103 mode-drift bug this getter closes).
  const isForkWorkspace = computed(
    () => parentVehicleId.value !== null || variantOfRocketId.value !== null,
  );
  const serverState = ref<VehicleServerState>(
    signatureVerificationPending.value
      ? "syncing"
      : serverId.value
        ? "synced"
        : "idle",
  );
  const serverVersion = ref<number | null>(null);
  const lastSyncedAt = ref<string | null>(null);
  const lastError = ref<string | null>(null);
  // J-R7.7.5.13-HONESTY (2026-06-17) — `rehydrateCatalogPropulsion` previously
  // swallowed a catalog fetch/parse failure SILENTLY, so a direct-URL / stale-
  // localStorage entry kept showing the `SOLID_DEFAULTS` placeholder (T/W ≈ 40,
  // Burn ≈ 0.8 s) the function exists to repair — with no signal that the
  // displayed propulsion is stale, not catalog truth. This reactive flag
  // surfaces that failure to the operator (warning banner in the wizard) so a
  // green-looking design overlay can't be mistaken for the real catalog values.
  // `null` ⇒ no failure (fresh mount / successful rehydrate).
  const catalogRehydrateError = ref<string | null>(null);

  // Debounce + reentrancy guards. Module-level state is not per-store
  // instance because Pinia stores are singletons within a Pinia
  // installation; tests reset the singleton via `setActivePinia`.
  let flushTimer: ReturnType<typeof setTimeout> | null = null;
  // J-R7.RULE81.VEHICLES — Rule #81 (Debounced-Flush Drainage). See
  // `useSimulationScenarioStore` for the founding rationale (D-MIS-3): tracking
  // the in-flight PATCH as a Promise lets `flush()` callers actually
  // `await` it instead of getting a synchronous `true` that hides a
  // round-trip in progress. `inFlightPromise === null` means "idle,
  // no PATCH in the air."
  let inFlightPromise: Promise<boolean> | null = null;
  let pendingFlush = false;
  let suppressNextDraftWatch = false;
  // Monotonic identity generation. Any async create response may commit only
  // if no reset/fork/rehydration changed the active VehicleRecord while the
  // POST was in flight (Rule #89 identity continuity).
  let identityRevision = 0;
  let ensureCreatedPromise: Promise<void> | null = null;
  const rehydrateRequests = new Map<string, Promise<boolean>>();
  const pageVisitRequests = new Map<
    VehicleAuthoringPageSlug,
    Promise<boolean>
  >();
  const failedPageVisits = new Set<VehicleAuthoringPageSlug>();
  const confirmedPageVisits = ref<VehicleAuthoringPageSlug[]>([]);
  const hasVerifiedSignature = computed(
    () =>
      !signatureVerificationPending.value &&
      serverId.value !== null &&
      serverVersion.value !== null &&
      signedAt.value !== null &&
      signedHash.value !== null,
  );
  const signatureLocked = computed(
    () => signedAt.value !== null || signatureVerificationPending.value,
  );

  // Rule #13 fail-loud + Rule #14 schema-parity follow-up:
  // surface server-side rejects (4xx/5xx) to the operator via toast so
  // a silent 422 — the original sin behind 18 schema-drift bugs — can
  // never recur unnoticed inside the wizard. De-duped via
  // `lastToastedError` so the 400 ms debounced PATCH watcher does not
  // re-fire the same message on every keystroke. Network-only failures
  // stay silent (transient + recoverable; the wizard keeps working
  // from localStorage and re-tries automatically).
  //
  // Finding P-1 closure (2026-05-23): the original reportError treated
  // 422/409/500/400 identically — one generic toast with the axios
  // default message. Now the status code drives both the title and
  // the body so the operator can tell:
  //   422 = schema mismatch (edit the draft to fix)
  //   409 = signed / frozen (create a new draft)
  //   500 = server crash (restart backend / report bug)
  //   4xx = client error (check the payload)
  //
  // Finding P-4 closure: clearErrorMemo is called on every successful
  // flush/create/sign so a stale toast from a previous error does not
  // persist forever after the backend recovers.
  let lastToastedError: string | null = null;

  function reportError(scope: string, e: unknown): void {
    if (isNetworkError(e)) return;
    const status = httpStatus(e);
    const detail = formatSignError(e);
    const dedupeKey = `${status}:${detail}`;
    if (dedupeKey === lastToastedError) return;
    lastToastedError = dedupeKey;
    try {
      const t = useToastStore();
      if (status === 422) {
        t.error(
          `Vehicle draft · ${scope} — schema mismatch`,
          detail ||
            "A field in the draft does not match the server schema. Check recent edits on Pages 1.0–1.8.",
        );
      } else if (status === 409) {
        const code = vehicleConflictCode(e);
        if (code === "version_conflict") {
          t.error(
            `Vehicle draft · ${scope} — concurrent update`,
            detail ||
              "Another session changed this draft. Reload, review the latest state, then re-apply your edit.",
          );
        } else if (code === "record_frozen" || code === "already_signed") {
          t.error(
            `Vehicle draft · ${scope} — draft is frozen`,
            detail ||
              "This vehicle record is signed and locked. Create a new draft to make changes.",
          );
        } else {
          t.error(
            `Vehicle draft · ${scope} — conflict`,
            detail || "The requested change conflicts with the server state.",
          );
        }
      } else if (status >= 500) {
        t.error(
          `Vehicle draft · ${scope} — server error (${status})`,
          detail ||
            "The backend encountered an internal error. Check that the server is running.",
        );
      } else {
        t.error(
          `Vehicle draft · ${scope} rejected (${status})`,
          detail || errorMessage(e),
        );
      }
    } catch {
      /* Pinia not active in this context (e.g. unit test setup) */
    }
  }

  function clearErrorMemo(): void {
    lastToastedError = null;
  }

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

  function persistRecordLineage(): void {
    try {
      if (parentVehicleId.value === null && variantOfRocketId.value === null) {
        localStorage.removeItem(RECORD_LINEAGE_KEY);
        return;
      }
      localStorage.setItem(
        RECORD_LINEAGE_KEY,
        JSON.stringify({
          parentVehicleId: parentVehicleId.value,
          variantOfRocketId: variantOfRocketId.value,
        }),
      );
    } catch {
      /* ignore */
    }
  }

  // J-CAT-SIGN-PERSIST — mirror every `signedAt`/`signedHash` mutation to
  // localStorage. A watch (not manual calls at each site) so ALL paths are
  // covered by construction — `signDraftServer`, `loadFromServer`, `reset`,
  // `recreateAfterOrphan`, the stale-version recovery, and the cross-tab
  // subscriber all flow through it (Rule #23 single writer, Rule #15 no
  // per-site drift). `flush: "sync"` matches the scenario-pointer persistence
  // so the cached lock is coherent the instant the sign lands.
  watch(
    [
      serverId,
      serverVersion,
      signedAt,
      signedHash,
      signatureVerificationPending,
    ],
    ([id, version, at, hash, pending]) => {
      try {
        if (pending) return;
        if (id === null || version === null || at === null || hash === null) {
          localStorage.removeItem(SIGNED_STATE_KEY);
        } else {
          localStorage.setItem(
            SIGNED_STATE_KEY,
            JSON.stringify({
              recordId: id,
              recordVersion: version,
              signedAt: at,
              signedHash: hash,
            }),
          );
        }
      } catch {
        /* localStorage unavailable — degrade to in-memory only (Rule #13:
           no throw on a best-effort cache write). */
      }
    },
    { flush: "sync" },
  );

  watch([parentVehicleId, variantOfRocketId], persistRecordLineage, {
    flush: "sync",
  });

  // Auto-persist on any deep change. Tag `lastEditedAt` so signed artifacts
  // know when their content drifted.
  watch(
    draft,
    (next) => {
      if (suppressNextDraftWatch) {
        suppressNextDraftWatch = false;
        persistDraft();
        return;
      }
      if (signatureLocked.value) {
        persistDraft();
        return;
      }
      next.lastEditedAt = new Date().toISOString();
      persistDraft();
      scheduleFlush();
    },
    { deep: true },
  );

  function scheduleFlush() {
    if (signatureLocked.value) {
      pendingFlush = false;
      if (flushTimer) {
        clearTimeout(flushTimer);
        flushTimer = null;
      }
      return;
    }
    pendingFlush = true;
    if (flushTimer) clearTimeout(flushTimer);
    flushTimer = setTimeout(() => {
      flushTimer = null;
      void flush();
    }, FLUSH_DEBOUNCE_MS);
  }

  /**
   * PATCH the current draft to the backend if a record exists.
   *
   * No-op when:
   *   * No `serverId` yet (call `ensureCreated()` first).
   *   * Already in flight (the `pendingFlush` flag re-schedules).
   *   * Record is signed (`/draft` PATCH would 409 anyway).
   *
   * Errors are stored on `lastError` and surface via `serverState`;
   * this method never throws.
   */
  /**
   * Drain the pending PATCH.
   *
   * Returns ``true`` when the server is at parity with the local draft
   * (PATCH succeeded, or there was nothing to flush, or the orphan
   * recovery re-created a fresh record from the live draft). Returns
   * ``false`` when the flush failed in a way that left the server
   * BEHIND the local draft (validation 422, network drop, 500). The
   * debounced fire-and-forget path (`void flush()` in `scheduleFlush`)
   * ignores the boolean; the sign path uses it as the Rule #70 gate
   * (workflow atomicity — refuse to sign stale bytes when the in-flight
   * save failed).
   *
   * Rule #70 (Workflow Atomicity Discipline) — SG-6 closure: prior to
   * J-R7.RULE70.1 `flush()` returned `void`, the failure surfaced only
   * via a toast, and `signDraftServer` proceeded to call `signOnce()`
   * regardless. The result was a valid Ed25519 signature that pinned a
   * SERVER state the operator never saw (the local draft had unsaved
   * mutations on top). The return boolean is the explicit
   * "did-the-precondition-hold?" signal the sign workflow now checks.
   */
  async function flush(_depth: number = 0): Promise<boolean> {
    // Pre-condition fast paths — no work needed in any of these.
    // `signedAt` shorts before everything else: a signed vehicle is
    // server-frozen, no PATCH would land anyway.
    if (!serverId.value || signatureLocked.value) {
      pendingFlush = false;
      return true;
    }

    // J-R7.RULE81.VEHICLES — Rule #81 idle short-circuit. If the
    // operator hasn't queued any edits (no pendingFlush) AND there
    // is no PATCH on the wire (no inFlightPromise), there is nothing
    // to drain — the call is a no-op success. This preserves the
    // pre-Rule-81 invariant that `signDraftServer` calling `flush()`
    // on an idle store doesn't spuriously fire a PATCH, while still
    // covering the D-MIS-3 racing shape via the two guarded branches
    // below.
    if (!pendingFlush && inFlightPromise === null) {
      return true;
    }

    // J-R7.RULE81.VEHICLES — Rule #81 part 1 (in-flight wait): if a
    // PATCH is already on the wire, await its completion FIRST.
    // Pre-fix returned `true` immediately here, dropping the queued
    // typing (the D-MIS-3 race on vehicles).
    if (inFlightPromise !== null) {
      const inFlightOk = await inFlightPromise;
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

    // No in-flight PATCH — we're the next writer.
    pendingFlush = false;
    serverState.value = "syncing";

    // IIFE so we can expose the promise on `inFlightPromise` for any
    // concurrent caller while we await our own result.
    const currentFlight: Promise<boolean> = (async () => {
      // Rule #15 — set when the PATCH 404s because the backend lost
      // the record (in-memory store reset). Runs AFTER the slot
      // releases so the recreate's own catch-up flush isn't suppressed.
      let orphaned = false;
      // Rule #71 (Mutation Concurrency Discipline) — SG-7 closure
      // (J-R7.RULE71.1). Set on stale `If-Match` 409. Same
      // post-release rationale as `orphaned`.
      let stale = false;
      let signedFrozen = false;
      let succeeded = false;
      try {
        const r = await vehiclesApi.patchVehicleDraft(
          serverId.value!,
          draft.value,
          serverVersion.value ?? undefined,
        );
        serverVersion.value = r.version;
        lastSyncedAt.value = new Date().toISOString();
        lastError.value = null;
        serverState.value = "synced";
        clearErrorMemo();
        succeeded = true;
      } catch (e) {
        if (isOrphanedRecord(e)) {
          orphaned = true;
        } else if (isStaleVersion(e)) {
          stale = true;
        } else if (isSignedFrozenConflict(e)) {
          signedFrozen = true;
        } else {
          serverState.value = isNetworkError(e) ? "offline" : "error";
          lastError.value = errorMessage(e);
          reportError("save", e);
        }
      }
      if (orphaned) {
        return await recreateAfterOrphan();
      }
      if (stale) {
        return await refetchAfterStaleVersion();
      }
      if (signedFrozen) {
        return await refetchAfterSignedFrozen();
      }
      return succeeded;
    })();

    inFlightPromise = currentFlight;
    let ok: boolean;
    try {
      ok = await currentFlight;
    } finally {
      // Release the slot IMMEDIATELY after the IIFE settles so the
      // recursive drain below doesn't re-await its OWN resolved
      // promise — that would burn a depth counter on a no-op wait
      // and risk hitting MAX_FLUSH_DRAIN_DEPTH on innocent races
      // (e.g. Rule #71's refetch reassigning draft and triggering
      // the watcher).
      inFlightPromise = null;
    }
    // J-R7.RULE81.VEHICLES — Rule #81 part 2 (recursive drain): a
    // `pendingFlush` that landed mid-flight means the operator typed
    // during the round-trip. Chain another flush so the LATEST edit
    // also reaches the server before this call returns.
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
   * Initialize `createdAt` (first wizard mount) AND, if authenticated +
   * online, allocate a backend record so subsequent edits sync.
   *
   * Returns a promise but callers may ignore it — the wizard mounts
   * synchronously and the backend POST happens in the background. If
   * the POST fails, `serverState` reflects it and localStorage stays
   * canonical.
   */
  async function ensureCreated(): Promise<void> {
    if (!draft.value.createdAt) {
      draft.value.createdAt = new Date().toISOString();
      persistDraft();
    }
    if (serverId.value) return;
    if (ensureCreatedPromise !== null) return await ensureCreatedPromise;
    const run = (async () => {
      const requestedAtRevision = identityRevision;
      serverState.value = "creating";
      try {
        const r = await vehiclesApi.createVehicle(draft.value);
        if (
          identityRevision !== requestedAtRevision ||
          serverId.value !== null
        ) {
          return;
        }
        identityRevision += 1;
        serverId.value = r.id;
        persistServerId(r.id);
        parentVehicleId.value = r.parentVehicleId;
        variantOfRocketId.value = r.variantOfRocketId;
        serverVersion.value = r.version;
        lastSyncedAt.value = new Date().toISOString();
        lastError.value = null;
        serverState.value = "synced";
        clearErrorMemo();
        // Catch-up: if the user edited during POST those changes
        // short-circuited their flush() call. Schedule one now so the
        // server lands on the latest snapshot.
        scheduleFlush();
      } catch (e) {
        if (
          identityRevision !== requestedAtRevision ||
          serverId.value !== null
        ) {
          return;
        }
        serverState.value = isNetworkError(e) ? "offline" : "error";
        lastError.value = errorMessage(e);
        reportError("create", e);
      }
    })();
    ensureCreatedPromise = run;
    try {
      await run;
    } finally {
      if (ensureCreatedPromise === run) ensureCreatedPromise = null;
    }
  }

  /**
   * Canonical server-record rehydration path.
   *
   * Vehicle records come back from FastAPI with nested Pydantic aliases
   * (`diameterM`, `massKg`, `lengthM`, ...), while Stage 1's local draft
   * still reads several physics fields in snake_case. Assigning
   * `record.draft` directly creates phantom Sandbox diffs and can resend a
   * mixed-casing payload on the next PATCH. Route every GET/reload through
   * the adapter before touching the Pinia ref.
   */
  function loadFromServer(record: vehiclesApi.VehicleRecord): void {
    identityRevision += 1;
    // Keep the workspace frozen while the whole authority tuple is replaced;
    // synchronous persistence must never observe A's hash beside B's id.
    signatureVerificationPending.value = true;
    signedAt.value = null;
    signedHash.value = null;
    suppressNextDraftWatch = true;
    const nextDraft = vehicleRecordToDraft(record);
    pageVisitRequests.clear();
    failedPageVisits.clear();
    confirmedPageVisits.value = (record.draft.visitedPages ?? [])
      .filter((slug): slug is VehicleAuthoringPageSlug =>
        _VEHICLE_AUTHORING_SET.has(slug),
      )
      .sort();
    nextDraft.visitedPages = confirmedPageVisits.value.slice();
    draft.value = nextDraft;
    persistDraft();
    serverId.value = record.id;
    persistServerId(record.id);
    parentVehicleId.value = record.parentVehicleId;
    variantOfRocketId.value = record.variantOfRocketId;
    serverVersion.value = record.version;
    lastSyncedAt.value = new Date().toISOString();
    signedAt.value = record.signedAt;
    signedHash.value = record.signedHash;
    signatureVerificationPending.value = false;
    lastError.value = null;
    serverState.value = record.signedAt !== null ? "signed" : "synced";
    clearErrorMemo();
  }

  /**
   * Foreground server rehydration for pages that depend on the server-side
   * identity/signature state immediately after a browser refresh. `serverId`
   * + the signed identity (`signedAt`/`signedHash`) are persisted so the
   * read-only lock is coherent on reload (J-CAT-SIGN-PERSIST), but
   * `serverVersion` is not; a direct Stage-3 mount must therefore GET the
   * record to obtain the fresh optimistic-concurrency version before building
   * a run source, and to confirm the cached signature against server truth.
   */
  async function rehydrateServerRecord(): Promise<boolean> {
    const id = serverId.value;
    if (!id) {
      signatureVerificationPending.value = false;
      return true;
    }
    const existing = rehydrateRequests.get(id);
    if (existing !== undefined) return await existing;
    signatureVerificationPending.value = true;
    const run = (async (): Promise<boolean> => {
      try {
        const r = await vehiclesApi.getVehicle(id);
        // An identity switch while the GET was in flight invalidates the
        // response. Never install one record over another workspace.
        if (serverId.value !== id) return false;
        loadFromServer(r);
        return true;
      } catch (e) {
        // A different workspace became active while this request was in
        // flight. Its own request owns the visible error/lock state.
        if (serverId.value !== id) return false;
        // Rule #15 orphan recovery — the persisted `serverId` points at a
        // vehicle the backend no longer has (its in-memory store was reset /
        // redeployed, so `GET /vehicles/{id}` 404s). Reuse the SAME orphan
        // recovery the PATCH/sign 404 paths already use.
        if (isOrphanedRecord(e) && serverId.value === id) {
          return await recreateAfterOrphan();
        }
        serverState.value = isNetworkError(e) ? "offline" : "error";
        lastError.value = `Could not verify vehicle identity with the server: ${errorMessage(e)}`;
        reportError("rehydrate", e);
        // Keep the provisional lock. Failure to verify is not evidence that
        // the cached record is unsigned or safe to edit.
        signatureVerificationPending.value = true;
        return false;
      }
    })();
    rehydrateRequests.set(id, run);
    try {
      return await run;
    } finally {
      if (rehydrateRequests.get(id) === run) rehydrateRequests.delete(id);
    }
  }

  /**
   * Recovery for a stale `serverId` (Rule #15) — the backend returned
   * 404 for the id held in localStorage because its in-memory store
   * (`vehicles.py::_STORE`) was reset (server restart / redeploy). Drops
   * the dead id and POSTs a fresh record carrying the current draft so
   * subsequent edits — and the eventual sign — land on a record that
   * exists.
   *
   * Shared by `flush` (PATCH 404) and `signDraftServer` (sign 404) so the
   * orphan-recovery path lives in one place (Rule #23). Returns `true`
   * when a new id was minted; `false` when the re-create POST itself
   * failed (`ensureCreated` already parked the cause on `serverState` +
   * `lastError`).
   *
   * @req SR-DSN-VEHICLE-ORPHAN-RECOVERY-001 Rule #13 + Rule #15 + Rule #23
   */
  async function recreateAfterOrphan(): Promise<boolean> {
    identityRevision += 1;
    serverId.value = null;
    persistServerId(null);
    parentVehicleId.value = null;
    variantOfRocketId.value = null;
    // The fresh record is unsigned — clear any stale sign state so the
    // `update()` guard + `flush()` do not skip the re-created draft.
    signedAt.value = null;
    signedHash.value = null;
    signatureVerificationPending.value = false;
    pageVisitRequests.clear();
    failedPageVisits.clear();
    confirmedPageVisits.value = [];
    serverState.value = "idle";
    await ensureCreated();
    return serverId.value != null;
  }

  /**
   * Rule #71 stale-version recovery — SG-7 closure (J-R7.RULE71.1).
   *
   * The `PATCH /draft` returned 409 with the Rule #71 envelope because
   * another tab/session bumped the server version while the local
   * `flush()` was in flight. The local draft mutations did NOT land
   * (the server rejected the write atomically — there is no half-applied
   * state to roll back).
   *
   * Recovery contract:
   *   1. GET the server's canonical draft + version.
   *   2. Replace the local draft with the server's (the operator's
   *      in-flight edits are LOST — they were never persisted, so
   *      "lost" here means "removed from the local screen", not
   *      "removed from the server"; the server never saw them).
   *   3. Update `serverVersion` so the NEXT PATCH/sign carries the
   *      fresh `If-Match`.
   *   4. Surface a workflow-level warning toast naming the cause so
   *      the operator (a) knows their edits didn't save, (b) sees the
   *      other tab's changes on screen now, and (c) can re-apply if
   *      they want.
   *
   * Returns `false` because the local mutations that triggered the
   * flush did NOT land — the sign path (Rule #70) MUST refuse if the
   * operator clicks Sign before re-editing. Both rules compose: #71
   * detects + recovers from concurrent edits at the mutation layer;
   * #70 detects stale state at the sign layer; together they make
   * lost-update + stale-sign impossible.
   *
   * @req SR-DSN-VEHICLE-CONCURRENCY-001 Rule #15 + Rule #23 + Rule #71
   */
  async function refetchAfterStaleVersion(): Promise<boolean> {
    if (!serverId.value) return false;
    try {
      const r = await vehiclesApi.getVehicle(serverId.value);
      loadFromServer(r);
      // The pre-existing lastError from the 409 is misleading now — we
      // recovered. Surface the recovery as the operator-facing message
      // so the next sign attempt's error chain (`lastError` prefix) is
      // accurate.
      lastError.value =
        "Another tab modified this draft. Your screen was refreshed with the latest state; please re-apply any unsaved edits before signing.";
      reportError("save", new Error(lastError.value));
      clearErrorMemo();
      return false; // local edits were NOT saved — caller must know
    } catch (e) {
      // The refetch itself failed — leave the store in `error` state
      // with a comprehensive message so the operator understands BOTH
      // that there was a concurrent edit AND that we couldn't recover.
      serverState.value = isNetworkError(e) ? "offline" : "error";
      lastError.value = `Concurrent edit detected (another tab raced ahead), but the refresh failed: ${errorMessage(e)}. Reload the page.`;
      reportError("save", e);
      return false;
    }
  }

  async function refetchAfterSignedFrozen(): Promise<boolean> {
    if (!serverId.value) return false;
    try {
      const r = await vehiclesApi.getVehicle(serverId.value);
      loadFromServer(r);
      pendingFlush = false;
      if (flushTimer) {
        clearTimeout(flushTimer);
        flushTimer = null;
      }
      clearErrorMemo();
      if (r.signedAt !== null && r.signedHash !== null) {
        publishVehicleChange("signed", {
          recordId: r.id,
          recordVersion: r.version,
          signedAt: r.signedAt,
          signedHash: r.signedHash,
        });
      }
      return true;
    } catch (e) {
      serverState.value = isNetworkError(e) ? "offline" : "error";
      lastError.value = `Signed/frozen state detected, but refresh failed: ${errorMessage(e)}. Reload the page.`;
      reportError("save", e);
      return false;
    }
  }

  function update(patch: Partial<VehicleDraft>) {
    if (signatureLocked.value) {
      if (import.meta.env.DEV) {
        console.warn(
          signatureVerificationPending.value
            ? "[useVehicleStore] update() rejected — server authority verification is pending"
            : "[useVehicleStore] update() rejected — draft is signed at",
          signatureVerificationPending.value ? "" : signedAt.value,
          "| patch keys:",
          Object.keys(patch),
        );
      }
      return;
    }
    // J-R7.RULE77.1 — capture the pre-patch cloneSource so we can
    // detect a transition AFTER the assign. Reading `patch.cloneSource`
    // alone is insufficient because a `patch` carrying many keys may
    // include cloneSource: undefined (no-op) or the same value as
    // before (already-applied apply-recommended path).
    const previousCloneSource = draft.value.cloneSource ?? null;
    // J-CLONESOURCE-SEMANTIC-SPLIT — same capture for the lineage
    // transition. We snapshot a structured (kind, representativeId)
    // pair so the listeners can distinguish "scratch → family-default"
    // (a Page 1.0 reset) from "scratch → library-clone" (a library
    // open), and from "family-default → library-clone" (a family seed
    // followed by a library open).
    const previousLineageKind = draft.value.physicsLineage?.kind ?? null;
    const previousLineageRepId =
      draft.value.physicsLineage?.representativeId ?? null;

    // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — legacy-call backfill.
    //
    // Pre-plan callers (and tests + scripts that survived the migration)
    // write `update({ cloneSource: 'X' })` WITHOUT a paired
    // `physicsLineage` write. Post-plan that leaves the draft in an
    // inconsistent shape (`source='clone' + cloneSource set +
    // physicsLineage.kind='scratch'`) that the Pydantic 3-arm validator
    // rejects on the next debounced PATCH.
    //
    // The mode='before' backfill on `m13_py.server.vehicles.VehicleDraft`
    // already rescues legacy WIRE payloads. This mirror rescues legacy
    // STORE writes so the inconsistent intermediate state never reaches
    // the wire and downstream consumers (`resolveLineagePresetId`,
    // baseline composables) see the honest shape immediately.
    //
    // Heuristic: if the patch sets `cloneSource` to a non-null value
    // and does NOT also set `physicsLineage`, infer `library-clone`.
    // The family-default arm is NEVER inferred here: persisted family-default
    // drafts carry cloneSource=null. A cloneSource-bearing patch without
    // lineage therefore unambiguously means a legacy library-clone call site.
    // See [[schema-split-needs-mode-before-backfill]].
    if (
      patch.cloneSource &&
      patch.physicsLineage === undefined &&
      draft.value.physicsLineage?.kind !== "library-clone"
    ) {
      (patch as Partial<VehicleDraft>).physicsLineage = {
        kind: "library-clone",
        representativeId: patch.cloneSource,
        recordedAt: new Date().toISOString(),
      };
      if (patch.source === undefined) {
        (patch as Partial<VehicleDraft>).source = "clone";
      }
    }
    // Symmetric "Back to scratch" rescue: setting source='new' +
    // cloneSource=null without an explicit physicsLineage write on a
    // library-clone draft would leave the lineage stranded on
    // library-clone, failing the validator's 3-arm invariant. Mirror
    // the rescue toward scratch.
    if (
      patch.source === "new" &&
      patch.cloneSource === null &&
      patch.physicsLineage === undefined &&
      draft.value.physicsLineage?.kind !== "scratch"
    ) {
      (patch as Partial<VehicleDraft>).physicsLineage = {
        kind: "scratch",
        representativeId: null,
        recordedAt: new Date().toISOString(),
      };
    }
    Object.assign(draft.value, patch);
    // J-R7.RULE77.1 — Cross-Tab Coherence (Rule #77). A cloneSource
    // change in THIS tab needs to reach EVERY other tab whose
    // baseline/diff badges / gain table key off it. Publish the
    // transition (from → to) so the mission/gnc baselines can
    // invalidate their cache + the layout listeners can surface an
    // honest toast ("Vehicle changed: Qabthah1 → BrahMos"). The
    // helper handles self-echo suppression so this tab's listeners
    // do NOT fire on its own publish. Skip the publish when nothing
    // actually changed (apply-recommended idempotent reapply) so the
    // wire stays quiet on no-ops.
    const nextCloneSource = draft.value.cloneSource ?? null;
    if (nextCloneSource !== previousCloneSource) {
      publishVehicleChange("clone-source-changed", {
        fromValue: previousCloneSource,
        toValue: nextCloneSource,
      });
    }
    // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — Cross-Tab Coherence
    // (Rule #77) for the new `physicsLineage` channel. Fires in
    // parallel with `clone-source-changed` on the library-clone path
    // (both fields atomically updated), and ALONE on the
    // family-default path (cloneSource stays null, only lineage
    // changes). The downstream baseline composables + Page 1.0 / 1.5
    // banners + Stage 2 mode chips listen on this event to re-resolve.
    const nextLineageKind = draft.value.physicsLineage?.kind ?? null;
    const nextLineageRepId =
      draft.value.physicsLineage?.representativeId ?? null;
    if (
      nextLineageKind !== previousLineageKind ||
      nextLineageRepId !== previousLineageRepId
    ) {
      publishVehicleChange("physics-lineage-changed", {
        fromValue: {
          kind: previousLineageKind,
          representativeId: previousLineageRepId,
        },
        toValue: { kind: nextLineageKind, representativeId: nextLineageRepId },
      });
    }
    // Mark the store dirty SYNCHRONOUSLY. The deep `watch(draft)` above
    // also calls `scheduleFlush()`, but Vue runs watchers on the next
    // microtask — too late for a programmatic `update()` immediately
    // followed (same tick) by `signDraftServer()` / `lockVehicle()`,
    // both of which drain pending edits before sealing. Without this
    // the watcher hasn't fired yet, so `flush()` sees `pendingFlush=false`
    // and short-circuits (Rule #81 idle no-op), the PATCH never carries
    // the edit, and the server seals a stale draft. Mirrors the mission
    // store's `update()` (the Rule #75 vehicle-pin fix). Idempotent with
    // the watcher (both just (re)arm the debounce timer + set
    // `pendingFlush`), so no extra PATCH fires.
    scheduleFlush();
  }

  /**
   * J-R7.RULE82.WIDER-SWEEP — Rule #82 (Completion-Ratio Transparency).
   * Send one page-open event to the server and install its receipt.
   *
   * Called from the VehicleWizardLayout route watcher so the signed manifest
   * records only explicit route opens accepted for this exact VehicleRecord.
   * The endpoint is idempotent (sorted-uniq); this client also rejects slugs
   * outside the canonical set before sending them.
   */
  const _VEHICLE_AUTHORING_SET = new Set<string>(VEHICLE_AUTHORING_PAGE_SLUGS);
  function recordVisit(slug: VehicleAuthoringPageSlug): Promise<boolean> {
    if (!_VEHICLE_AUTHORING_SET.has(slug)) {
      if (import.meta.env.DEV) {
        console.warn(
          "[useVehicleStore] recordVisit() ignored — unknown slug:",
          slug,
        );
      }
      return Promise.resolve(false);
    }
    if (signatureLocked.value) return Promise.resolve(false);
    if (confirmedPageVisits.value.includes(slug)) {
      return Promise.resolve(true);
    }
    const existing = pageVisitRequests.get(slug);
    if (existing) return existing;

    const request = (async (): Promise<boolean> => {
      if (!serverId.value) await ensureCreated();
      const requestedVehicleId = serverId.value;
      if (!requestedVehicleId) {
        failedPageVisits.add(slug);
        lastError.value = `Page visit '${slug}' was not recorded because the vehicle record is unavailable.`;
        return false;
      }
      try {
        const receipt = await vehiclesApi.recordVehiclePageVisit(
          requestedVehicleId,
          slug,
        );
        if (
          serverId.value !== requestedVehicleId ||
          receipt.vehicleId !== requestedVehicleId
        ) {
          return false;
        }
        // Concurrent page-open requests may complete out of network order.
        // Server evidence is additive, so merge receipts monotonically rather
        // than letting an older response erase a newer page from the UI.
        confirmedPageVisits.value = Array.from(
          new Set([
            ...confirmedPageVisits.value,
            ...receipt.visitedPages.filter((candidate) =>
              _VEHICLE_AUTHORING_SET.has(candidate),
            ),
          ]),
        ).sort() as VehicleAuthoringPageSlug[];
        draft.value.visitedPages = confirmedPageVisits.value.slice();
        failedPageVisits.delete(slug);
        persistDraft();
        return true;
      } catch (e) {
        if (serverId.value !== requestedVehicleId) return false;
        failedPageVisits.add(slug);
        serverState.value = isNetworkError(e) ? "offline" : "error";
        lastError.value = `Could not record review visit '${slug}': ${errorMessage(e)}`;
        reportError("page-visit", e);
        return false;
      }
    })();
    pageVisitRequests.set(slug, request);
    void request.finally(() => {
      if (pageVisitRequests.get(slug) === request) {
        pageVisitRequests.delete(slug);
      }
    });
    return request;
  }

  async function drainPageVisits(): Promise<boolean> {
    const inFlight = Array.from(pageVisitRequests.values());
    if (inFlight.length > 0) await Promise.all(inFlight);
    return failedPageVisits.size === 0;
  }

  /**
   * J-R7.RULE82.WIDER-SWEEP — derived projection for UI consumers.
   * Mirrors `useSimulationScenarioStore.completionRatio`.
   */
  const completionRatio = computed(() => {
    const visitedSet = new Set(
      confirmedPageVisits.value.filter((s) => _VEHICLE_AUTHORING_SET.has(s)),
    );
    const total = VEHICLE_AUTHORING_PAGE_SLUGS.length;
    const visitedArr = Array.from(
      visitedSet,
    ).sort() as VehicleAuthoringPageSlug[];
    const skippedArr = VEHICLE_AUTHORING_PAGE_SLUGS.filter(
      (s) => !visitedSet.has(s),
    ).slice() as VehicleAuthoringPageSlug[];
    return {
      visitedPages: visitedArr,
      totalPages: total,
      skippedPages: skippedArr,
      ratio: total > 0 ? visitedSet.size / total : 1,
    };
  });

  /**
   * J-R7.31.22 — Atomically restore `missionClass + stages` from a
   * pre-captured snapshot (used by `Page11MissionClass.vue::pick()`'s
   * "↺ Undo" toast action to roll back a destructive stage-count
   * downgrade).
   *
   * Why a dedicated action (not just `update({missionClass, stages})`):
   *
   *   * The J-R7.7.5.14 contract (locked by
   *     `page11_mission_class.spec.ts::pick handler`) FORBIDS the
   *     shape `vehicle.update({missionClass: ..., ...})` because it
   *     bypasses the atomic stages-length reconciliation that
   *     `setMissionClass` performs. The forbidden pattern is the
   *     hazard the legacy `pick()` had pre-J-R7.7.5.14 (writing
   *     `missionClass` alone, leaving `stages.length` out of sync).
   *
   *   * The Undo path is a LEGITIMATE atomic write of both fields
   *     because the snapshot was captured at a moment when
   *     `missionClass.numStages === stages.length` was already
   *     satisfied — restoring both together preserves the invariant
   *     by construction. The dedicated action makes the intent
   *     explicit ("restore a verified snapshot, NOT a free-form
   *     missionClass write") and lets the spec contract for `pick()`
   *     stay strict (no `update({missionClass: ...})` allowed there).
   *
   *   * Rule #13 fail-loud — the Rule #13 invariant guard from
   *     `setMissionClass` is replicated here so a malformed snapshot
   *     (e.g. caller hand-crafted `{missionClass: 'two-stage',
   *     stages: [single]}`) surfaces immediately in dev/test rather
   *     than silently corrupting the draft. Production builds skip
   *     the guard cost.
   *
   *   * The signed-draft guard from `update()` is honoured so a draft
   *     signed between the destructive pick and the Undo click stays
   *     locked (defence in depth — impossible via the UI today
   *     because `pick()` early-returns on `isSigned`, but cheap to
   *     keep so a future code path can't bypass it).
   *
   * @req SR-DSN-TAXONOMY-002 Rule #13 + Rule #20 + Rule #34
   */
  function restoreFromSnapshot(snapshot: {
    missionClass: MissionClass | null;
    stages: StageSpec[];
  }): void {
    if (signatureLocked.value) {
      if (import.meta.env.DEV) {
        console.warn(
          "[useVehicleStore.restoreFromSnapshot] rejected — draft is signed at",
          signedAt.value,
        );
      }
      return;
    }
    // Atomic write — `missionClass` and `stages` MUST land in the
    // same tick so no Pinia watcher sees an inconsistent
    // (mc='multi-stage', stages.length=1) intermediate state.
    draft.value.missionClass = snapshot.missionClass;
    draft.value.stages = snapshot.stages;

    // Rule #13 fail-loud invariant — mirror of the guard in
    // `setMissionClass`. Validates that the restored shape still
    // satisfies the canonical staging invariant.
    if (
      typeof process !== "undefined" &&
      process.env?.NODE_ENV !== "production" &&
      snapshot.missionClass !== null
    ) {
      const target = CLASS_META[snapshot.missionClass].numStages;
      const n = snapshot.stages.length;
      const ok =
        snapshot.missionClass === "multi-stage" ? n >= target : n === target;
      if (!ok) {
        // eslint-disable-next-line no-console
        console.error(
          `[useVehicleStore.restoreFromSnapshot] invariant violated: ` +
            `missionClass="${snapshot.missionClass}" but stages.length=${n} ` +
            `(expected ${
              snapshot.missionClass === "multi-stage"
                ? `>= ${target}`
                : `=== ${target}`
            })`,
        );
      }
    }
  }

  /**
   * Atomically set the mission class **and** keep `draft.stages.length`
   * aligned with the canonical staging structure declared in
   * `vehicle_taxonomy.yaml` (J-R7.7.5.14).
   *
   * Background
   * ----------
   * Until this session, `Page11MissionClass.vue::pick()` wrote *only*
   * `draft.missionClass`, leaving `draft.stages` untouched. The
   * canonical taxonomy declares `mission_classes[].num_stages` as a
   * structural invariant, but no code enforced it — the operator
   * could pick "Two-stage" and the rest of the wizard kept rendering
   * a single stage. The user surfaced this on Qabthah1 (single-stage
   * catalog) after picking "Two-stage" on Page 1.1: the Stages page,
   * the live-preview footer, and the mass page all stayed at one
   * stage.
   *
   * Reconciliation rules
   * --------------------
   *
   *   * `single-stage` → exactly 1 stage
   *   * `two-stage`    → exactly 2 stages
   *   * `multi-stage`  → at least 3 stages (matches the YAML's
   *                      `num_stages: 3 # minimum`)
   *
   * Growth path: append fresh stages via `makeFreshStage` so a brand
   * new "Sustainer" / "Stage N" arrives with sensible defaults
   * (4× X tail fins, 5 s separation, no propulsion authored yet).
   *
   * Shrink path: truncate `stages` to the target count. Stages dropped
   * from the tail lose their authoring; this is the documented
   * trade-off (the operator made an explicit downgrade choice).
   *
   * Idempotent: if `value` already matches `draft.missionClass` and
   * `stages.length` already satisfies the invariant, this is a no-op.
   *
   * Fail-loud guard (Rule #13): in non-production builds, asserts the
   * invariant after reconciliation so any future regression here
   * surfaces in the dev console rather than silently misbehaving.
   *
   * @req SR-DSN-TAXONOMY-002 SR-DSN-CATALOG-PROP-002
   */
  function setMissionClass(value: MissionClass): void {
    draft.value.missionClass = value;
    const target = CLASS_META[value].numStages;
    const stages = draft.value.stages;

    if (value === "multi-stage") {
      // "3 or more" — only grow toward the minimum, never shrink.
      while (draft.value.stages.length < target) {
        draft.value.stages.push(makeFreshStage(draft.value.stages.length + 1));
      }
    } else {
      // Single / two-stage — exact count.
      if (stages.length < target) {
        while (draft.value.stages.length < target) {
          draft.value.stages.push(
            makeFreshStage(draft.value.stages.length + 1),
          );
        }
      } else if (stages.length > target) {
        draft.value.stages.splice(target);
      }
    }

    // Rule #13 — fail-loud invariant guard at the action boundary.
    // Production builds skip the cost; dev / vitest see immediate
    // regressions if a future refactor breaks the contract.
    if (
      typeof process !== "undefined" &&
      process.env?.NODE_ENV !== "production"
    ) {
      const n = draft.value.stages.length;
      const ok =
        value === "multi-stage"
          ? n >= CLASS_META[value].numStages
          : n === CLASS_META[value].numStages;
      if (!ok) {
        // eslint-disable-next-line no-console
        console.error(
          `[useVehicleStore.setMissionClass] invariant violated: ` +
            `missionClass="${value}" but stages.length=${n} ` +
            `(expected ${
              value === "multi-stage"
                ? `>= ${CLASS_META[value].numStages}`
                : `=== ${CLASS_META[value].numStages}`
            })`,
        );
      }
    }
  }

  function reset() {
    // J-R7.RULE77.1 — capture pre-reset signedAt + cloneSource so the
    // cross-tab publish honestly names what changed (the operator in
    // another tab needs to know whether the upstream signature was
    // cleared, the clone source flipped, or the whole draft swapped).
    const wasSigned = hasVerifiedSignature.value;
    const previousServerId = serverId.value;
    const previousServerVersion = serverVersion.value;
    const previousCloneSource = draft.value.cloneSource ?? null;
    // J-CLONESOURCE-SEMANTIC-SPLIT — capture pre-reset lineage so the
    // cross-tab publish names the lineage transition as honestly as
    // the cloneSource transition.
    const previousLineageKind = draft.value.physicsLineage?.kind ?? null;
    const previousLineageRepId =
      draft.value.physicsLineage?.representativeId ?? null;
    identityRevision += 1;
    draft.value = freshVehicleDraft();
    draft.value.createdAt = new Date().toISOString();
    serverId.value = null;
    persistServerId(null);
    parentVehicleId.value = null;
    variantOfRocketId.value = null;
    serverVersion.value = null;
    lastSyncedAt.value = null;
    signedAt.value = null;
    signedHash.value = null;
    signatureVerificationPending.value = false;
    pageVisitRequests.clear();
    failedPageVisits.clear();
    confirmedPageVisits.value = [];
    lastError.value = null;
    serverState.value = "idle";
    clearErrorMemo();
    persistDraft();
    // J-R7.RULE77.1 — Cross-Tab Coherence (Rule #77). A reset wipes
    // the cloneSource (fresh draft has none) AND clears the signed
    // state. Publish both transitions so the mission/GNC baselines
    // re-resolve against a scratch draft + the upstream-signed
    // banner clears in sibling tabs.
    if (
      wasSigned &&
      previousServerId !== null &&
      previousServerVersion !== null
    ) {
      publishVehicleChange("unsigned", {
        fromValue: "was-signed",
        recordId: previousServerId,
        recordVersion: previousServerVersion,
      });
    }
    if (previousCloneSource !== null) {
      publishVehicleChange("clone-source-changed", {
        fromValue: previousCloneSource,
        toValue: null,
      });
    } else {
      // No cloneSource transition — still publish a draft-replaced so
      // any tab caching the previous serverId can refetch / reset.
      publishVehicleChange("draft-replaced");
    }
    // J-CLONESOURCE-SEMANTIC-SPLIT — independently publish the lineage
    // transition. A reset always lands at `scratch`; we only publish if
    // the prior lineage was different (avoids no-op chatter on a
    // scratch-to-scratch reset / hot-reload).
    if (previousLineageKind !== "scratch" || previousLineageRepId !== null) {
      publishVehicleChange("physics-lineage-changed", {
        fromValue: {
          kind: previousLineageKind,
          representativeId: previousLineageRepId,
        },
        toValue: { kind: "scratch", representativeId: null },
      });
    }
  }

  /**
   * Start a genuinely blank vehicle draft.
   *
   * Canonical entry point for every "Start blank" / "Start design" /
   * "New rocket" CTA. Unlike `reset()` (which is also used for orphan
   * recovery + cross-tab sync paths), `startBlankDraft()` is
   * operator-intent-explicit: the operator clicked a CTA that promises
   * an empty wizard.
   *
   * Founding context — 2026-06-07 (J-R7.RULE94.BLANK)
   * ──────────────────────────────────────────────────
   * Pre-fix, "Start blank" CTAs such as the HomeView action navigated
   * to `/stage/vehicle` WITHOUT resetting the store.
   *
   * Operators landing on the wizard saw a fully-populated draft from a
   * previous session — typically a clone of a library rocket (Qabthah1,
   * AIM-9 Lite, …) whose state was bake-cached in `localStorage[v3]`.
   * The "Start blank" CTA lied about its effect; the operator's words
   * for the bug: «شَكل صاروخ مِن المَكتَبَة + لَه توليفَة».
   *
   * The bug shape also crashed the Python cross-validator
   * (`vehicles.py:467-468` — `source='new' + cloneSource='X'` raises
   * `ValueError("cloneSource may only be set when source='clone'")`)
   * whenever a partial source-only update left cloneSource intact. The
   * 422 surfaced as a generic "schema mismatch" toast with no
   * actionable remediation.
   *
   * Behaviour
   * ─────────
   * Equivalent to `reset()` today (the operator-intent semantics differ
   * but the state transition is identical). The wrapper exists so:
   *
   *   * Rule #23 (Reusability) — a single named function captures the
   *     "operator chose blank" use case across every live entry point; the
   *     CI gate (`tools/check_start_blank_coverage.py`) greps for this
   *     symbol specifically.
   *   * Rule #61 (Universal Scope) — future CTAs that promise blank
   *     wizards (e.g. a "Reset wizard" Top-Nav button) call THIS helper
   *     instead of `reset()`, so the scope coverage stays at 100% for
   *     the operator-intent-explicit case.
   *   * Rule #94 (Operator Decision-Support) — condition #1 says the
   *     wizard MUST start from a reasonable point. The operator who
   *     clicked "Start blank" is asking for literally blank — no
   *     defaults seeded, no clone retained. This helper guarantees that
   *     contract at the store boundary; the `watchEffect` bootstraps in
   *     Page 1.2/1.3/1.6/1.7/1.8 are the matching gap on the Vue side
   *     (J-R7.RULE94.BLANK Phase C).
   *
   * No confirm modal — the operator's intent is explicit by virtue of
   * having clicked a CTA literally labelled "Start blank". Adding a
   * confirm dialog here would violate Rule #94 condition #4 (managed
   * cognitive load) and would contradict the operator's stated
   * preference ("لا اريد ان تظهر اي بيانات افتراضية نهائيا" — no
   * defaults whatsoever).
   *
   * Cross-tab parity (Rule #77) — `reset()` already publishes the
   * `draft-replaced` + `clone-source-changed` + `unsigned` events as
   * appropriate; calling it from here preserves that behaviour without
   * duplication (Rule #23).
   *
   * @req SR-DSN-VEHICLE-BLANK-001 Rule #14 + Rule #23 + Rule #61 + Rule #77 + Rule #94
   */
  function startBlankDraft(): void {
    reset();
  }

  /**
   * J-R7.PAGE10.GAP2 (2026-06-03) — Operator-initiated retry after a
   * failed save (Rule #13 fail-loud + Rule #15 root-cause).
   *
   * Background
   * ----------
   * `flush()` runs every 400 ms after a draft mutation. When the backend
   * is unreachable (`serverState='offline'`) OR rejected the payload
   * (`serverState='error'`), the `reportError` toast surfaces 4xx/5xx
   * to the operator but **network errors stay silent by design** (a 5-second
   * wifi drop should not spam 10 toasts). The store re-tries automatically
   * on the next edit — but if the operator stopped editing because they
   * noticed the offline banner, there is no automatic recovery path.
   * Pre-fix the only escape was a full reload + lose any unsaved edits.
   *
   * `retry()` lets the `<SaveStatusBanner>` re-arm the sync without
   * waiting for the next debounced mutation: it clears `lastError`,
   * resets the dedup memo so a recurring failure re-fires the toast,
   * and immediately schedules a flush. The dedup memo reset matters
   * because the operator's intent is "I want to see the error again
   * if it persists" — a stale dedup would swallow the message.
   *
   * Idempotent: when there is nothing to retry (no `serverId` yet, or
   * the record is signed), the call early-returns silently. The banner
   * never renders the retry button in those states (see
   * `SaveStatusBanner.vue::canRetry`).
   *
   * @req SR-DSN-VEHICLE-FAIL-LOUD-002 Rule #13 + Rule #15
   */
  function retry(): void {
    if (!serverId.value || signatureLocked.value) return;
    lastError.value = null;
    clearErrorMemo();
    // J-R7.RULE81.VEHICLES — Rule #81 (Debounced-Flush Drainage). The
    // post-refactor `flush()` already handles the in-flight case
    // (recursive drain picks up the new pendingFlush). Setting the
    // flag here is the same intent as the pre-fix path — let the
    // current PATCH finish, then chain a fresh one.
    if (inFlightPromise !== null) {
      pendingFlush = true;
      return;
    }
    scheduleFlush();
  }

  /**
   * Drain any pending PATCH then call ``POST /vehicles/{id}/sign``.
   *
   * Returns the server `VehicleRecord` on success (with `signedHash`
   * canonical), or `null` if the sign couldn't proceed (network down,
   * or the backend rejected the request — see `lastError`).
   *
   * Page 1.9 calls this *before* showing ApprovalGate so the gate
   * commits the server's hash, not a re-computed local one.
   */
  async function signDraftServer(
    summary: string = "",
    acknowledgePartial: boolean = false,
  ): Promise<vehiclesApi.VehicleRecord | null> {
    if (
      signatureVerificationPending.value &&
      !(await rehydrateServerRecord())
    ) {
      return null;
    }
    if (!serverId.value) {
      await ensureCreated();
      if (!serverId.value) return null;
    }
    if (!(await drainPageVisits())) {
      lastError.value = `Sign blocked: ${failedPageVisits.size} authoring page visit(s) were not recorded by the server. Re-open those pages while online before signing.`;
      serverState.value = "error";
      return null;
    }
    // Drain any pending debounced PATCH so the server has the latest
    // bytes before signing.
    if (flushTimer) {
      clearTimeout(flushTimer);
      flushTimer = null;
      // J-R7.RULE81.VEHICLES — promote the cancelled debounce. Without
      // this, a click-Sign-during-debounce would drop the typed but
      // never-flushed edit (mirror of the Rule #81 mission fix).
      pendingFlush = true;
    }
    // J-R7.RULE81.VEHICLES — Rule #81 (Debounced-Flush Drainage):
    // ALWAYS drain (not "only if pending/inflight"). The Rule #81
    // `flush()` itself fast-paths the truly-idle case so this is a
    // no-op when there is nothing to do; but in the D-MIS-3 racing
    // shape (debounced typing + in-flight PATCH + freshly-arrived
    // edit) the recursive drain inside `flush()` chains every
    // pendingFlush that lands mid-await, so by the time we return
    // here ALL queued writes are on the server.
    //
    // Rule #70 (Workflow Atomicity) — SG-6 closure. The boolean
    // return is what makes the sign refusal explicit on flush
    // failure; the wrapped error names the SIGN as the blocked
    // action, not just the save.
    const flushOk = await flush();
    if (!flushOk) {
      const detail = lastError.value || "unknown error";
      lastError.value = `Sign blocked: pending changes failed to save (${detail}). Reload the page to retry.`;
      serverState.value = "error";
      // No reportError here — `flush()` already reported the
      // underlying cause; we'd just double-log the same toast.
      return null;
    }
    // `signOnce` reads `serverId.value` fresh on each call so the retry
    // after `recreateAfterOrphan` signs the NEW id, not the dead one.
    // `serverVersion.value` is the optimistic-concurrency guard: the
    // server rejects with HTTP 409 if its stored version diverged from
    // ours since the last sync (concurrent edit from another tab /
    // session). Rule #70 defense-in-depth — even if the frontend's
    // `flushOk` check above were bypassed somehow, the server would
    // still refuse to sign a stale snapshot.
    const signOnce = async (): Promise<vehiclesApi.VehicleRecord> => {
      const r = await vehiclesApi.signVehicle(
        serverId.value as string,
        summary,
        serverVersion.value ?? undefined,
        acknowledgePartial,
      );
      signedAt.value = r.signedAt;
      signedHash.value = r.signedHash;
      serverVersion.value = r.version;
      signatureVerificationPending.value = false;
      serverState.value = "signed";
      lastError.value = null;
      clearErrorMemo();
      // J-R7.RULE77.1 — Cross-Tab Coherence (Rule #77). A successful
      // sign here means the GNC wizard in any sibling tab now reads
      // `useVehicleStore().signedAt !== null` and should surface its
      // upstream-signed banner (the `upstreamSignedAt` computed in
      // useGncStore folds vehicle + mission signedAt together). The
      // publish lets that tab refresh its UI without waiting for a
      // navigation event.
      if (r.signedAt !== null && r.signedHash !== null) {
        publishVehicleChange("signed", {
          recordId: r.id,
          recordVersion: r.version,
          signedAt: r.signedAt,
          signedHash: r.signedHash,
        });
      }
      return r;
    };
    // Prefer the backend's structured reason ("vehicle draft is
    // incomplete — missing: …", a 409 string, a 422 envelope) over
    // axios's opaque "Request failed with status code 400". This is what
    // `signVehicleOnServer` forwards to the ApprovalGate, so the operator
    // sees the real cause, not a blanket connectivity message (Rule #13 +
    // Rule #15). `formatSignError` returns '' for a pure network drop,
    // where `errorMessage` ("Network Error") is correct.
    const surfaceSignError = (e: unknown): null => {
      serverState.value = isNetworkError(e) ? "offline" : "error";
      lastError.value = formatSignError(e) || errorMessage(e);
      reportError("sign", e);
      return null;
    };
    try {
      return await signOnce();
    } catch (e) {
      // Rule #15 recovery — a 404 means the backend lost the record (its
      // in-memory store was reset on restart while localStorage kept the
      // id). Re-create from the current draft once, then retry the sign on
      // the fresh id. The re-create POST carries the full draft so the new
      // record is already complete; cancel the catch-up debounce so the
      // retry signs a settled record. This closes the "vehicle '…' not
      // found" dead-end at the sign gate.
      if (isOrphanedRecord(e)) {
        const recreated = await recreateAfterOrphan();
        if (!recreated) {
          // The re-create POST itself failed — `ensureCreated` already
          // set `serverState` + `lastError`; surface that, not the stale
          // 404.
          return null;
        }
        if (flushTimer) {
          clearTimeout(flushTimer);
          flushTimer = null;
        }
        try {
          return await signOnce();
        } catch (e2) {
          return surfaceSignError(e2);
        }
      }
      return surfaceSignError(e);
    }
  }

  /**
   * Refresh per-stage propulsion from the catalog `thrust_curve.csv`
   * for the rocket the draft was cloned from.
   *
   * This closes the J-R7.7.5.13 stale-localStorage / direct-URL /
   * silent-CSV-fail path that left `vehicle.draft.stages[i].propulsion`
   * holding the literal `SOLID_DEFAULTS` (5000 N / 240 s / 30 s)
   * placeholder even when the catalog had a real thrust curve. The
   * design-feedback overlay then computed `T/W = 40` and `Burn = 0.8 s`
   * on Qabthah1 (a real ATGM with peak 1005 N / burn 4.77 s).
   *
   * Behaviour:
   *
   *   * No-op when `draft.cloneSource == null` (a "New" draft has
   *     nothing to rehydrate from).
   *   * No-op when every stage already carries operator-authored
   *     propulsion (`!isStagePropulsionDefault(stage.propulsion)`) AND
   *     the clone metadata shape is complete. Operator edits are sacred
   *     — a single ULP off `SOLID_DEFAULTS` counts as authoring and is
   *     preserved, while stale snapshots that are missing catalog-level
   *     aero/thermal or per-stage null/default slots are repaired from
   *     the exact server-owned draft seed used to create catalog forks.
   *   * On CSV fetch failure / spec fetch failure / parse failure,
   *     resolves silently — the badges will keep showing whatever the
   *     draft holds (the existing `null`-coalescing in
   *     `draftToDesignSpec.ts` handles the `T/W = 3.0` legacy fallback
   *     gracefully).
   *
   * Callers (today):
   *
   *   * `VehicleWizardLayout.onMounted` — after `ensureCreated()`,
   *     covers the "user pasted /stage/vehicle/mission-class into the
   *     browser bar" path that bypasses `Library::openRocket`.
   *
   * @req SR-DSN-CATALOG-PROP-002
   */
  async function rehydrateCatalogPropulsion(): Promise<void> {
    const cloneSource =
      draft.value.cloneSource ??
      draft.value.physicsLineage?.representativeId ??
      null;
    if (!cloneSource) return;
    // Repair legacy records whose durable lineage says "library clone" but
    // whose pre-lineage scalar fields still say source=new/cloneSource=null.
    // The catalog rehydrate below must operate on one coherent identity.
    if (draft.value.physicsLineage?.kind === "library-clone") {
      draft.value.source = "clone";
      draft.value.cloneSource = cloneSource;
    }
    if (draft.value.stages.length === 0) return;
    const needsDefault = draft.value.stages.some((s) =>
      isStagePropulsionDefault(s.propulsion),
    );
    const needsCurveRef = draft.value.stages.some(
      (s) =>
        s.propulsion?.kind !== "coast" &&
        s.propulsion != null &&
        !s.propulsion.thrust_curve_ref,
    );
    // Existing server-side variants created before the configuration-
    // snapshot fix carry `massProperties: null` on each stage. Re-fetch the
    // catalog once for multi-stage clones so stage 1 receives the intact
    // vehicle anchors and stage 2 receives its post-separation anchors.
    const needsCatalogMassSnapshots =
      draft.value.stages.length >= 2 &&
      draft.value.stages.some((s) => s.massProperties == null);
    const needsCatalogDefaults =
      draft.value.aerodynamics == null ||
      draft.value.thermal == null ||
      needsCatalogMassSnapshots ||
      draft.value.stages.some(hasCatalogCloneShapeGap);
    if (!needsDefault && !needsCurveRef && !needsCatalogDefaults) return;
    // Fresh attempt clears any prior failure flag.
    catalogRehydrateError.value = null;
    try {
      const catalogDraft =
        await vehiclesApi.getCatalogVehicleDraftSeed(cloneSource);
      if (needsCatalogDefaults) {
        applyCatalogCloneDefaults(catalogDraft);
      }
      draft.value.stages.forEach((stage, index) => {
        const catalogPropulsion = catalogDraft.stages[index]?.propulsion;
        const missingCurveRef =
          stage.propulsion?.kind !== "coast" &&
          stage.propulsion != null &&
          !stage.propulsion.thrust_curve_ref;
        if (
          catalogPropulsion != null &&
          (isStagePropulsionDefault(stage.propulsion) || missingCurveRef)
        ) {
          stage.propulsion = catalogPropulsion;
        }
      });
      // The reactive `watch(draft, …)` deep watcher above will pick
      // up the mutated `stages[i].propulsion` and trigger persist +
      // debounced flush automatically — no explicit nudge needed.
    } catch (e) {
      // J-R7.7.5.13-HONESTY — Network / server projection / 404. The draft
      // STILL needed a
      // rehydrate (we passed the `needsDefault/needsCurveRef/needsCatalogDefaults`
      // gate), so it is holding placeholder / stale-localStorage propulsion that
      // we just failed to repair. Surface the failure (Rule #13 fail-loud)
      // instead of degrading silently: the wizard renders a warning so the
      // operator knows the design overlay shows STORED values, not catalog truth,
      // and can re-open from the library to retry.
      catalogRehydrateError.value = errorMessage(e);
    }
  }

  function hasCatalogCloneShapeGap(stage: StageSpec): boolean {
    const requiresCanardGeometry =
      stage.finLocation === "canard" || stage.finLocation === "both";
    return (
      stage.canardGeom === undefined ||
      (requiresCanardGeometry && stage.canardGeom === null) ||
      stage.finSetId === undefined ||
      stage.length_m === undefined ||
      stage.massProperties === undefined ||
      stage.aerodynamics === undefined ||
      stage.thermal === undefined
    );
  }

  function applyCatalogCloneDefaults(catalogDraft: VehicleDraft): void {
    if (draft.value.aerodynamics == null && catalogDraft.aerodynamics != null) {
      draft.value.aerodynamics = catalogDraft.aerodynamics;
    }
    if (draft.value.thermal == null && catalogDraft.thermal != null) {
      draft.value.thermal = catalogDraft.thermal;
    }
    draft.value.stages.forEach((stage, index) => {
      const catalogStage = catalogDraft.stages[index];
      if (!catalogStage) return;
      // Legacy catalog variants predate per-configuration fin geometry and
      // therefore copied the root canard classification into every row. An
      // absent finSetId is the migration sentinel: repair location/count/
      // clocking atomically with the continuity identity from catalog truth.
      if (stage.finSetId === undefined) {
        stage.finSetId = catalogStage.finSetId ?? null;
        stage.finLocation = catalogStage.finLocation;
        stage.finConfig = catalogStage.finConfig;
        stage.finCount = catalogStage.finCount;
      }
      if (
        stage.canardGeom == null &&
        catalogStage.canardGeom != null &&
        (stage.finLocation === "canard" || stage.finLocation === "both")
      ) {
        stage.canardGeom = catalogStage.canardGeom;
      }
      if (stage.length_m === undefined && catalogStage.length_m !== undefined) {
        stage.length_m = catalogStage.length_m;
      }
      if (stage.role == null && catalogStage.role != null) {
        stage.role = catalogStage.role;
      }
      if (stage.separationMode == null && catalogStage.separationMode != null) {
        stage.separationMode = catalogStage.separationMode;
      }
      if (stage.massProperties == null && catalogStage.massProperties != null) {
        stage.massProperties = catalogStage.massProperties;
      }
      if (
        stage.aerodynamics === undefined &&
        catalogStage.aerodynamics !== undefined
      ) {
        stage.aerodynamics = catalogStage.aerodynamics;
      }
      if (stage.thermal === undefined && catalogStage.thermal !== undefined) {
        stage.thermal = catalogStage.thermal;
      }
    });
  }

  // ── Derived completeness flags (drives wizard nav unlocking) ──────────────
  const hasIdentity = computed(
    () => draft.value.name.trim().length > 0 && draft.value.family !== null,
  );
  const hasMissionClass = computed(() => draft.value.missionClass !== null);
  const hasFrame = computed(() => draft.value.frame !== null);
  const hasStages = computed(() => draft.value.stages.length > 0);

  /**
   * J-R7.11.0 — Per-stage authoring completeness check.
   *
   * Pre-fix, `WizardNav.isCompleted('stages')` returned true as soon as
   * `stages.length > 0`, so `setMissionClass('two-stage')` reconciled
   * the count to 2 → checkmark lit → operator could skip past Page 1.3
   * with an EMPTY sustainer (propulsion null / DEFAULT placeholder),
   * and the run pipeline silently fell back to the `T/W = 3.0`
   * heuristic for stage 2.  Honest checkmark requires every stage to
   * carry an authored propulsion sub-spec (not null, not the literal
   * `SOLID_DEFAULTS` sentinel).
   *
   * For `mission_class === 'single-stage'` (or null, pre-Page 1.1),
   * keep the lenient `hasStages` semantics so a brand-new draft does
   * not block on missing propulsion before the operator reaches
   * Page 1.3.  Multi-stage drafts (`two-stage` / `multi-stage`) demand
   * authored propulsion on EVERY stage.
   *
   * @req SR-DSN-MULTISTAGE-WIRE-002 SR-PROP-WIRE-001
   */
  const hasAuthoredStages = computed(() => {
    const stages = draft.value.stages;
    if (stages.length === 0) return false;
    const mc = draft.value.missionClass;
    // Single-stage (or undeclared) keeps legacy lenient behaviour.
    if (mc === null || mc === "single-stage") return stages.length > 0;
    // Multi-stage: every stage must carry authored propulsion that is
    // not the literal SOLID_DEFAULTS sentinel.
    return stages.every(
      (s) => isStageUnpowered(s) || !isStagePropulsionDefault(s.propulsion),
    );
  });

  /**
   * J-R7.11.4 Phase E — per-stage mass authoring completeness.
   *
   *   - Single-stage rockets: lenient — the legacy rocket-level
   *     `draft.massProperties` is the source of truth (bit-exact
   *     with pre-Phase-E).
   *   - Multi-stage rockets: every stage must carry a non-degenerate
   *     mass source. Operator-authored stages use `stage.massProperties`;
   *     catalog clones may satisfy readiness from hydrated per-stage
   *     propulsion masses while leaving `massProperties` null so the run
   *     payload does not gain synthetic CG / inertia overrides.
   *     Used by the Page 1.6 footer and `WizardNav` to gate the green
   *     checkmark.
   *
   * @req SR-DSN-MULTISTAGE-MASS-001
   */
  const hasAuthoredMassPerStage = computed(() => {
    const stages = draft.value.stages;
    if (stages.length < 2) {
      const mp = draft.value.massProperties;
      return isCompleteMassProperties(
        mp,
        stages[0] != null && isStageUnpowered(stages[0]),
      );
    }
    return stages.every((s) =>
      isStageMassComplete(s, draft.value.cloneSource != null),
    );
  });

  // ──────────────────────────────────────────────────────────────────
  // Sandbox baseline (J-R7.34.1, SR-DSN-SANDBOX-BASELINE-001)
  //
  // The baseline is the frozen `VehicleDraft` derived from the current
  // `cloneSource` — the immutable reference that per-field diff badges
  // (J-R7.34.2) and the Page Diff Panel (J-R7.34.4) compare against.
  // `useBaseline()` owns the cache + fetch lifecycle; this store just
  // re-exports the reactive handles so cross-store consumers
  // (`useDraftDiff`, `<ModifiedBadge>`) read the same single instance
  // instead of re-instantiating + re-fetching.
  //
  // Reactive plumbing: `toRef(() => draft.value.cloneSource)` lets
  // `useBaseline` watch the cloneSource field through changes to
  // `vehicle.update({ cloneSource: ... })` or full `reset()` swaps.
  //
  // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — the baseline source id
  // is now gated on `physicsLineage.kind === 'library-clone'`. Pre-plan
  // a family-default draft silently set cloneSource to the rep id, so
  // the baseline fetch fired and the per-field diff panel flagged
  // every operator-typed value as "modified from Qabthah1 baseline" —
  // even though the operator never clicked Qabthah1. Now the baseline
  // is null on the family-default + scratch arms (matching the existing
  // null-handling: empty modifiedPaths set, all Sandbox surfaces hidden).
  //
  // @req SR-DSN-SANDBOX-BASELINE-001
  // ──────────────────────────────────────────────────────────────────
  const _cloneSourceRef = toRef(() =>
    draft.value.physicsLineage?.kind === "library-clone"
      ? draft.value.cloneSource
      : null,
  );
  const _baselineHandle = useBaseline(_cloneSourceRef);
  const baseline = computed(() => _baselineHandle.baseline.value);
  const baselineLoading = computed(() => _baselineHandle.loading.value);
  const baselineError = computed(() => _baselineHandle.error.value);

  /**
   * J-R7.34.MASS-FIXTURE (2026-05-25) — Test-only baseline injection seam.
   *
   * The production `useBaseline` composable derives the baseline from the
   * server-owned catalog draft seed. For Gap A wire-level integration tests
   * we still need to inject a deliberately altered per-stage mass baseline.
   *
   * This helper bypasses `useBaseline` for that scenario only:
   * the new frozen draft is installed as the baseline ref, deep
   * frozen via `deepFreeze` so the diff machinery's read-only
   * contract still holds.
   *
   * **Forbidden in production code** — any non-test caller is a
   * Rule #11 violation (baseline drift) + Rule #14 violation
   * (bypasses the canonical converter). The helper is intentionally
   * named with the `ForTesting` suffix so a code-review grep flags
   * unintended use. Only `web/src/views/stage1/__tests__/page16_diff_integration.spec.ts`
   * is permitted to call this today (J-R7.34.MASS-FIXTURE closure of
   * `MOCK_DEBT::page16-diff-panel-multistage-fixture-deferred`).
   *
   * @req SR-DSN-SANDBOX-BASELINE-001 Rule #11 + Rule #14 + Rule #29 #4
   */
  function setBaselineForTesting(value: VehicleDraft | null): void {
    if (value === null) {
      _baselineHandle.baseline.value = null;
      return;
    }
    _baselineHandle.baseline.value = deepFreeze(value);
  }

  // ──────────────────────────────────────────────────────────────────
  // J-R7.RULE77.1 — Cross-Tab Coherence (Rule #77) subscriber.
  //
  // The publisher half (on `update()`, `signDraftServer.signOnce`,
  // `reset()`) is what tells OTHER tabs about local changes. This
  // subscriber half is what lets THIS tab react to changes published
  // by other tabs on the same origin. Together they close D-MIS-7
  // (the cross-tab silent drift).
  //
  // The handler is intentionally narrow: it never re-publishes (so
  // there is no feedback loop with the publisher), it only reads from
  // the network when the kind needs the full record back (`clone-
  // source-changed` / `draft-replaced`), and lightweight projections
  // (`signed` / `unsigned`) just update the Pinia refs directly.
  //
  // We subscribe ONCE at store init (singleton lifetime) instead of
  // per-layout because the GNC store's `upstreamSignedAt` computed
  // reads `useVehicleStore().signedAt` from any Stage — a GNC-page
  // operator MUST see Stage 1's cross-tab sign even when not on a
  // Stage 1 route.
  // ──────────────────────────────────────────────────────────────────
  // The subscription itself lives at module level inside cross-tab.ts
  // (an in-process Set). Pinia setup stores run inside Vue's
  // `effectScope`, so the `onScopeDispose` hook fires when Pinia
  // disposes the store (i.e. `setActivePinia(createPinia())` between
  // tests). Without the unsubscribe, listeners from prior test stores
  // would accumulate on the module-level Set and fire stale handlers
  // (touching disposed Pinia refs) on every cross-tab event.
  const unsubscribeCrossTab = subscribeWizardChanges((msg) => {
    if (msg.store !== "vehicle") return;
    if (msg.kind === "clone-source-changed" || msg.kind === "draft-replaced") {
      void rehydrateServerRecord();
    } else if (msg.kind === "signed" || msg.kind === "unsigned") {
      // The browser wire is an invalidation notice, never signing authority.
      // A notice for another VehicleRecord must not alter this workspace; an
      // exact-id notice freezes the UI provisionally until the authoritative
      // GET installs the complete draft/version/signature tuple.
      if (msg.recordId !== serverId.value) return;
      signatureVerificationPending.value = true;
      void rehydrateServerRecord();
    }
  });
  onScopeDispose(() => {
    unsubscribeCrossTab();
  });

  return {
    draft,
    serverId,
    parentVehicleId,
    variantOfRocketId,
    isForkWorkspace,
    serverState,
    serverVersion,
    lastSyncedAt,
    signedAt,
    signedHash,
    hasVerifiedSignature,
    signatureVerificationPending,
    lastError,
    catalogRehydrateError,
    update,
    setMissionClass,
    restoreFromSnapshot,
    reset,
    // J-R7.RULE94.BLANK — operator-intent-explicit alias of reset()
    // for "Start blank" / "Start design" / "New rocket" CTAs. See the
    // founding docblock above the function definition (Rule #14 + #23
    // + #61 + #77 + #94).
    startBlankDraft,
    ensureCreated,
    rehydrateServerRecord,
    loadFromServer,
    flush,
    retry,
    signDraftServer,
    recordVisit,
    completionRatio,
    rehydrateCatalogPropulsion,
    hasIdentity,
    hasMissionClass,
    hasFrame,
    hasStages,
    hasAuthoredStages,
    hasAuthoredMassPerStage,
    baseline,
    baselineLoading,
    baselineError,
    setBaselineForTesting,
  };
});

/**
 * J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — v3 → v4 localStorage
 * migrator. The plan splits `cloneSource` (operator intent) from
 * `physicsLineage` (physics origin). Pre-plan v3 drafts have only
 * `cloneSource`; v4 adds `physicsLineage` and tightens `cloneSource`
 * to "library-clone only."
 *
 * Migration heuristic
 * -------------------
 *
 *   * Already-v4 (`physicsLineage` present) → pass through unchanged
 *     (idempotent — safe to run multiple times on the same payload).
 *
 *   * Poisoned v3 (`cloneSource` non-null AND `aerodynamics` null) →
 *     this is the §54 leak shape. The pre-plan `IdentityFamilyPicker
 *     → Reset physics to family defaults` path wrote
 *     `cloneSource: representativeId` AND nulled `aerodynamics`
 *     (alongside thermal/seeker/components/pyrotechnics/payload).
 *     Rewrite to `cloneSource: null + source:'new' +
 *     physicsLineage:{kind:'family-default', representativeId:<old>}`
 *     so the operator does not stay stranded with a fake "Cloned
 *     from X" banner + 12 silent consumers attesting to X they
 *     never chose.
 *
 *   * Clean v3 (`cloneSource` non-null AND `aerodynamics` non-null) →
 *     this looks like a real catalog clone (aero/thermal/seeker were
 *     populated by `vehicleDraftFromSpec`). Migrate to
 *     `physicsLineage:{kind:'library-clone', representativeId:<old>}`
 *     and keep `cloneSource` + `source='clone'` intact so the
 *     library-clone arm of the cross-validator passes.
 *
 *   * Scratch v3 (`cloneSource` null) → `physicsLineage` is the
 *     scratch shape; no other fields touched.
 *
 *   * Corrupt v3 (`physicsLineage` already present but malformed) is
 *     handled downstream by `vehicleRecordToDraft.physicsLineageFromRecord`,
 *     which rejects an unknown `kind` string back to scratch.
 *
 * Pure function — no side effects on the input object. Called from
 * `loadDraft()` after the canard migration so the lineage rescue runs
 * on the canonical-snake shape.
 */
function _migrateV3ToV4PhysicsLineage(
  parsed: Partial<VehicleDraft>,
): Partial<VehicleDraft> {
  // Already-v4 — leave alone (idempotent).
  if (
    parsed &&
    typeof parsed === "object" &&
    "physicsLineage" in parsed &&
    (parsed as Record<string, unknown>).physicsLineage &&
    typeof (parsed as Record<string, unknown>).physicsLineage === "object"
  ) {
    return parsed;
  }
  const cloneSource = parsed.cloneSource ?? null;
  const aerodynamics = parsed.aerodynamics ?? null;
  const recordedAt = new Date().toISOString();
  if (cloneSource === null) {
    // Scratch v3 — fresh lineage shape.
    return {
      ...parsed,
      physicsLineage: {
        kind: "scratch",
        representativeId: null,
        recordedAt,
      },
    };
  }
  // cloneSource is set. If aerodynamics is null, the draft was poisoned
  // by the pre-plan family-defaults reset — rescue to family-default.
  // Otherwise, treat as a real library clone.
  if (aerodynamics === null) {
    return {
      ...parsed,
      source: "new",
      cloneSource: null,
      physicsLineage: {
        kind: "family-default",
        representativeId: cloneSource,
        recordedAt,
      },
    };
  }
  return {
    ...parsed,
    physicsLineage: {
      kind: "library-clone",
      representativeId: cloneSource,
      recordedAt,
    },
  };
}

/**
 * J-R7.8.4 — Migrate every `canardGeom` block on a parsed draft from
 * the legacy camelCase `sweepDeg` to canonical `sweep_deg`.
 *
 * Idempotent: when `sweep_deg` is already present (v3 draft saved
 * after the rename) we leave it alone. When `sweepDeg` is present
 * (v2 draft loaded after upgrade) we copy the value, drop the legacy
 * key, and continue. When both are present (theoretically impossible
 * but defensive) `sweep_deg` wins.
 *
 * Pure function — no side effects on the input object, returns a new
 * draft with migrated canard geometry. Called from `loadDraft()`.
 */
function _migrateCanardGeomSweepKey(
  parsed: Partial<VehicleDraft>,
): Partial<VehicleDraft> {
  const stages = parsed.stages;
  if (!Array.isArray(stages) || stages.length === 0) return parsed;
  const migrated = stages.map((s) => {
    if (!s || typeof s !== "object") return s;
    const cg = (s as { canardGeom?: Record<string, unknown> | null })
      .canardGeom;
    if (!cg || typeof cg !== "object") return s;
    // Legacy key present and canonical key absent ⇒ migrate.
    if ("sweepDeg" in cg && !("sweep_deg" in cg)) {
      const { sweepDeg, ...rest } = cg as Record<string, unknown> & {
        sweepDeg: unknown;
      };
      return { ...s, canardGeom: { ...rest, sweep_deg: sweepDeg } };
    }
    // Both keys present (defensive — canonical wins): drop legacy.
    if ("sweepDeg" in cg && "sweep_deg" in cg) {
      const { sweepDeg: _drop, ...rest } = cg as Record<string, unknown> & {
        sweepDeg: unknown;
      };
      return { ...s, canardGeom: rest };
    }
    return s;
  });
  return { ...parsed, stages: migrated as VehicleDraft["stages"] };
}

/**
 * J-R7.10.5-FOLLOWUP-2 — Drop implausible cached solid `nominal_thrust_N`
 * values so the next page mount re-hydrates from the live catalog parser.
 *
 * Background
 * ----------
 * An older code path (since fixed) computed an "effective constant thrust"
 * from `total_impulse / realized_burn` for catalog solid motors, yielding
 * `nominal_thrust_N` ≈ 5x the true peak. Operators who used the wizard
 * before the catalog parser shipped (J-R7.7.5.9) have those poisoned
 * values pinned in `localStorage` keyed v3, e.g. Qabthah1 with
 * `{nominal_thrust_N: 5089, isp_s: 248, burn_time_s: 39}` when the true
 * catalog `thrust_curve.csv` integrates to ~820 N mean over 4.77 s.
 *
 * Detection rule
 * --------------
 * For each catalog-clone draft (`source === 'clone'` AND `cloneSource`
 * set), reset `stages[i].propulsion` to `null` when the cached
 * `nominal_thrust_N` exceeds a generous physical upper bound: 50 kN per
 * 10 kg of dry mass + propellant (T/W ≈ 50 at liftoff is already double
 * the documented Spike LR / Javelin boost regime).
 *
 * Resetting to `null` triggers the standard server-seed recovery on the next
 * mount so the operator sees the
 * canonical catalog values without losing other authoring (frame, mass,
 * canard geometry, payload mass, seeker config).
 *
 * Idempotent: runs on every `loadDraft()`; once the stale value is gone
 * the threshold test passes and the migration is a no-op.
 *
 * Operator-authored values that genuinely live above the bound (very
 * high-thrust experimental motors) trip the migration once on upgrade
 * and the operator re-types — the trade-off is preferred over silently
 * preserving poisoned catalog hydrations indefinitely.
 *
 * @req SR-DSN-CATALOG-PROP-002 SR-RULE-15-ROOT-CAUSE-001
 */
function _migrateImplausibleSolidThrust(
  parsed: Partial<VehicleDraft>,
): Partial<VehicleDraft> {
  const stages = parsed.stages;
  if (!Array.isArray(stages) || stages.length === 0) return parsed;
  // Only purge implausible thrust on catalog clones — a hand-authored
  // "new" draft is the operator's own work and stays untouched.
  if (parsed.source !== "clone") return parsed;

  const G0 = 9.80665;

  const migrated = stages.map((s) => {
    if (!s || typeof s !== "object") return s;
    const stage = s as {
      propulsion?: Record<string, unknown> | null;
    };
    const prop = stage.propulsion;
    if (!prop || prop.kind !== "solid") return s;
    const solid = prop.solid as Record<string, unknown> | undefined;
    if (!solid) return s;
    const thrust = Number(solid.nominal_thrust_N ?? NaN);
    const ispS = Number(solid.isp_s ?? NaN);
    const burnS = Number(solid.burn_time_s ?? NaN);
    const propMass = Number(prop.propellant_mass_kg ?? 0);
    if (!Number.isFinite(thrust) || thrust <= 0) return s;

    // Test #1 — implausible per-mass T/W (very high effective thrust
    // relative to total stage mass).
    const dryMass = Number(prop.dry_mass_kg ?? 0);
    const stageMass = Math.max(dryMass + propMass, 1.0);
    const tooMuchPerKg = thrust > 50_000 * (stageMass / 10.0);

    // Test #2 — operator's triple impulse vastly exceeds the
    // propellant budget. Catalog "effective constant thrust" hydrations
    // (T = total_impulse / realized_burn) produce
    //   thrust × burn_time = total_impulse
    // BUT the operator-facing `burn_time_s` field carries the unclipped
    // catalog burn (the field is still 39 s in the Qabthah1 case),
    // which inflates the implied impulse by ~5×. Detection:
    //   thrust × burn > 5 × (m_prop × Isp × g₀)   ⇒ poisoned.
    let impulseOver = false;
    if (
      Number.isFinite(ispS) &&
      Number.isFinite(burnS) &&
      ispS > 0 &&
      burnS > 0 &&
      propMass > 0
    ) {
      const impulseClaimed = thrust * burnS;
      const budgetNs = propMass * ispS * G0;
      if (impulseClaimed > 5 * budgetNs) impulseOver = true;
    }

    if (!tooMuchPerKg && !impulseOver) return s;
    // Drop the propulsion sub-spec so catalog re-hydration kicks in.
    return { ...stage, propulsion: null };
  });
  return { ...parsed, stages: migrated as VehicleDraft["stages"] };
}

/**
 * J-FIX-WIZARD-PATCH-CORRUPTION (2026-06-05) — Rule #15 root-cause
 * closure migration.
 *
 * Repairs `stages[i]` entries whose Pydantic-required scalars
 * (`index`, `name`, `finCount`) were silently stripped by the pre-fix
 * `PageDiffPanel::dispatchPatch` hazard. Without this migration, any
 * operator who reverted a `stages.0.<field>` from the diff panel
 * before the fix landed would be stuck in a 422 loop forever — the
 * server keeps rejecting the malformed PATCH, the wizard keeps
 * re-sending it, and the operator can neither edit nor reset their
 * way out (every revert re-poisons the local state).
 *
 * Strategy: for each stage in the parsed payload, fill any missing
 * required field from `makeFreshStage(idx)` defaults WITHOUT
 * overwriting any operator-authored value. Defensive against a
 * `stages` array that is entirely empty or null (returns parsed
 * verbatim — `freshVehicleDraft()` later seeds an empty array).
 *
 * Pure + idempotent (Rule #20): re-running on an already-repaired
 * draft is a no-op. Runs unconditionally on every `loadDraft()` so
 * a future regression that re-introduces the corruption gets
 * silently healed at the next mount — defense-in-depth on top of
 * the upstream `PageDiffPanel` fix.
 *
 * Rule #15 honesty: this is a REPAIR migration, not a feature. The
 * upstream `PageDiffPanel::dispatchPatch` fix is what STOPS the
 * corruption from happening. This migration cleans up the data
 * already on operators' disks so they don't have to manually clear
 * localStorage. Both layers are necessary.
 */
function _repairMalformedStages(
  parsed: Partial<VehicleDraft>,
): Partial<VehicleDraft> {
  const stages = parsed.stages;
  if (!Array.isArray(stages) || stages.length === 0) return parsed;
  let touched = false;
  const repaired = stages.map((s, i) => {
    const idx = i + 1;
    if (!s || typeof s !== "object") {
      // Stage slot is null / undefined / non-object — rebuild from
      // scratch so the array stays dense and the indices line up
      // with the operator's expected ordering (`Booster`, `Sustainer`,
      // `Stage 3`, ...).
      touched = true;
      return makeFreshStage(idx);
    }
    const stage = s as Partial<StageSpec>;
    // Check EVERY TS-required field, not only the Pydantic-required
    // scalars. The Pydantic boundary tolerates a stage missing
    // `finConfig` / `finLocation` (those have server-side defaults),
    // but the TS interface declares them as required and dozens of
    // Vue components read them WITHOUT optional chaining. A draft
    // missing them therefore crashes the renderer (cannot read
    // properties of undefined) long before the next flush() even
    // gets a chance to PATCH. So the repair is "fill ANY missing
    // contract field from `makeFreshStage(idx)` defaults" — wider
    // than the pure Pydantic 422 scope by design.
    const needsIndex = typeof stage.index !== "number";
    const needsName = typeof stage.name !== "string" || stage.name.length === 0;
    const needsFinCount = typeof stage.finCount !== "number";
    const needsFinConfig = typeof stage.finConfig !== "string";
    const needsFinLocation = typeof stage.finLocation !== "string";
    if (
      !needsIndex &&
      !needsName &&
      !needsFinCount &&
      !needsFinConfig &&
      !needsFinLocation
    ) {
      return stage as StageSpec;
    }
    touched = true;
    // Build the defaults ONCE per repair so the heuristic stays in
    // exactly one place (Rule #23). Spread defaults FIRST so any
    // operator-authored field in `stage` overrides them — we only
    // backfill what is missing, never clobber.
    const defaults = makeFreshStage(idx);
    return {
      ...defaults,
      ...stage,
      index: stage.index ?? defaults.index,
      name:
        typeof stage.name === "string" && stage.name.length > 0
          ? stage.name
          : defaults.name,
      finCount: stage.finCount ?? defaults.finCount,
      finConfig: stage.finConfig ?? defaults.finConfig,
      finLocation: stage.finLocation ?? defaults.finLocation,
    } as StageSpec;
  });
  if (!touched) return parsed;
  return { ...parsed, stages: repaired as VehicleDraft["stages"] };
}

function loadDraft(): VehicleDraft {
  try {
    // J-R7.8.4 + J-CLONESOURCE-SEMANTIC-SPLIT — Storage key cascade
    // v4 → v3 → v2. All migrations (canard, thrust, lineage, stages
    // repair) run through ONE pipeline regardless of which slot the
    // payload came from, so ordering invariants stay honest in every
    // path. The legacy slot detection is purely a source-selection
    // concern; once raw bytes are in hand the migration pipeline
    // below treats them uniformly. After the pipeline runs, if the
    // payload came from a legacy slot we persist the migrated form
    // to v4 + delete the legacy key so the upgrade fires at most once.
    let raw = localStorage.getItem(STORAGE_KEY);
    let foundLegacy: string | null = null;
    if (!raw) {
      raw = localStorage.getItem(LEGACY_STORAGE_KEY_V3);
      if (raw) foundLegacy = LEGACY_STORAGE_KEY_V3;
    }
    if (!raw) {
      raw = localStorage.getItem(LEGACY_STORAGE_KEY_V2);
      if (raw) foundLegacy = LEGACY_STORAGE_KEY_V2;
    }
    if (!raw) return freshVehicleDraft();
    const parsed = JSON.parse(raw) as Partial<VehicleDraft>;
    // Run the migration on the v3 payload too: defensive against a
    // draft that picked up `sweepDeg` from a non-Pinia path (e.g. an
    // older RocketComposer save).
    const migrated = _migrateCanardGeomSweepKey(parsed);
    // J-R7.10.5-FOLLOWUP-2 — Drop stale `nominal_thrust_N` values poisoned
    // by the pre-J-R7.7.5.9 effective-thrust code path so the next mount
    // re-hydrates from the live catalog parser.
    //
    // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) ORDERING NOTE — the thrust
    // migrator MUST run BEFORE the v3→v4 lineage migrator because the
    // thrust guard early-returns on `parsed.source !== "clone"` and the
    // lineage rescue may flip `source: 'clone' → 'new'` for poisoned
    // family-default shapes. Running thrust first preserves the
    // pre-plan rescue path on legitimately-cloned Qabthah1 drafts.
    const thrustClean = _migrateImplausibleSolidThrust(migrated);
    // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — defensive v3→v4 hop
    // for any payload that landed in the v4 STORAGE_KEY slot without
    // a `physicsLineage` field (e.g. a sibling tab on an older binary
    // wrote the v4 key) AND the §54-leak rescue for poisoned v3 drafts
    // (cloneSource set + aerodynamics null → flip to family-default
    // lineage). Idempotent — already-migrated drafts pass through.
    const lineageMigrated = _migrateV3ToV4PhysicsLineage(thrustClean);
    // J-FIX-WIZARD-PATCH-CORRUPTION (2026-06-05) — Repair stages stripped
    // of Pydantic-required scalars by the pre-fix PageDiffPanel revert
    // hazard. Idempotent: a healthy draft passes through verbatim.
    // See the `_repairMalformedStages` docblock for the full Rule #15
    // root-cause story.
    const stagesRepaired = _repairMalformedStages(lineageMigrated);

    // J-VEH-LOAD-WHITELIST (2026-06-08) — defensive whitelist of the
    // CURRENT `VehicleDraft` top-level keys. Pre-fix this was a
    // permissive spread merge (`{ ...freshVehicleDraft(), ...stagesRepaired }`)
    // which preserved any key the stored payload carried — including
    // stale fields from older wizard versions the operator persisted
    // before the schema shrank.
    //
    // Founding context: same anti-pattern that bit the Mission wizard
    // on 2026-06-08 (J-MIS-LOAD-WHITELIST) and the GNC wizard the same
    // day (J-GNC-LOAD-WHITELIST). The Mission case shipped HTTP 422 on
    // every Stage 2.10 approval gate because legacy `missionClass` +
    // `regime` top-level keys from an older wizard version tripped
    // `SimulationScenarioDraft._AliasModel` (`extra="forbid"`).
    //
    // The Vehicle wizard has the IDENTICAL wire shape: every
    // `flush()` call (line ~317) issues
    // `vehiclesApi.patchVehicleDraft(serverId, draft.value, …)` which
    // POSTs the WHOLE draft to `PATCH /api/vehicles/{id}/draft`. The
    // server's `VehicleDraft(_AliasModel)` (`vehicles.py:387` —
    // `_AliasModel` is `CamelAliasModel` with `extra="forbid"`)
    // rejects any extra top-level key with HTTP 422 "Extra inputs are
    // not permitted". Any stale top-level field a previous wizard
    // version persisted (e.g. removed-fields, typo'd-once-then-fixed
    // fields, fields renamed across schema bumps) would jam every
    // single save the next time that operator opened Stage 1.
    //
    // The pre-J-VEH-LOAD-WHITELIST code path masked this by relying on
    // the `Partial<VehicleDraft>` TypeScript cast to discipline
    // operators — but TypeScript cannot police data that has already
    // been written to localStorage by an older binary. The whitelist
    // is the prevention.
    //
    // Rule #13: unknown keys are silently dropped because the server
    // validator does exactly that anyway — surfacing them as a UI
    // warning would only restate a pre-existing rejection.
    //
    // Rule #15 root-cause: the previous fix would have been per-key
    // migrators. That doesn't scale across arbitrary stored payloads.
    // The whitelist scales by construction.
    //
    // Rule #23 reuse: mirrors `useSimulationScenarioStore.loadDraft()` (J-MIS-
    // LOAD-WHITELIST) and `useGncStore.load()` (J-GNC-LOAD-WHITELIST)
    // shipped 2026-06-08. All three wizards now share the same
    // defensive-load contract — any future store with a localStorage
    // round-trip should mirror this shape.
    //
    // Rule #61 universal scope: the wider sweep on 2026-06-08
    // identified `useVehicleStore` as the LAST catastrophic carrier
    // of this anti-pattern (Burn + Hardware + Sim stores carry the
    // same pattern but their wire builds an explicit shape, so they
    // are mild). This commit closes the catastrophic carrier.
    // J-VEHICLE-RECORD-REHYDRATION-HOTFIX — localStorage can already
    // contain the same alias-poisoned shape if a prior GET/cross-tab
    // rehydrate assigned `VehicleRecord.draft` directly. Run the final
    // payload through the same canonical adapter used for server records:
    // it drops unknown top-level keys (the whitelist contract above) AND
    // rewrites nested aliases (`diameterM`, `massKg`, `lengthM`, ...)
    // back to the TS draft keys the wizard actually reads.
    const finalDraft = vehicleRecordToDraft(stagesRepaired);
    // J-CLONESOURCE-SEMANTIC-SPLIT + J-R7.8.4 — when loading from a
    // legacy slot, persist the migrated form to v4 + delete the legacy
    // key so this branch fires at most once per browser.
    if (foundLegacy !== null) {
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(finalDraft));
        localStorage.removeItem(foundLegacy);
      } catch {
        /* localStorage quota exhausted — the migrated draft is still
         * returned; next save attempt re-tries persistence. */
      }
    }
    return finalDraft;
  } catch {
    return freshVehicleDraft();
  }
}

function loadServerId(): string | null {
  try {
    return localStorage.getItem(SERVER_ID_KEY);
  } catch {
    return null;
  }
}

function loadRecordLineage(): {
  parentVehicleId: string | null;
  variantOfRocketId: string | null;
} {
  try {
    const raw = localStorage.getItem(RECORD_LINEAGE_KEY);
    if (!raw) return { parentVehicleId: null, variantOfRocketId: null };
    const parsed = JSON.parse(raw) as {
      parentVehicleId?: unknown;
      variantOfRocketId?: unknown;
    };
    return {
      parentVehicleId:
        typeof parsed.parentVehicleId === "string"
          ? parsed.parentVehicleId
          : null,
      variantOfRocketId:
        typeof parsed.variantOfRocketId === "string"
          ? parsed.variantOfRocketId
          : null,
    };
  } catch {
    return { parentVehicleId: null, variantOfRocketId: null };
  }
}

/**
 * Validate the optional cache envelope on store initialization. This function
 * deliberately does not install signing state: a valid cache is only a
 * consistency hint and a missing/corrupt cache cannot prove the record is
 * unsigned. The independently persisted server id keeps the UI provisionally
 * locked until an authoritative GET completes. Never throws (Rule #13).
 */
interface PersistedSignedVehicleIdentity {
  recordId: string;
  recordVersion: number;
  signedAt: string;
  signedHash: string;
}

function loadSignedState(
  currentServerId: string | null,
): PersistedSignedVehicleIdentity | null {
  try {
    // v1 stored two unrelated strings and cannot prove which record/version
    // they describe. Fail closed instead of migrating ambiguous authority.
    localStorage.removeItem(LEGACY_SIGNED_STATE_KEY);
    const raw = localStorage.getItem(SIGNED_STATE_KEY);
    if (!raw || currentServerId === null) return null;
    const parsed = JSON.parse(raw) as {
      recordId?: unknown;
      recordVersion?: unknown;
      signedAt?: unknown;
      signedHash?: unknown;
    };
    if (
      parsed.recordId !== currentServerId ||
      !Number.isInteger(parsed.recordVersion) ||
      (parsed.recordVersion as number) < 1 ||
      typeof parsed.signedAt !== "string" ||
      parsed.signedAt.length === 0 ||
      typeof parsed.signedHash !== "string" ||
      parsed.signedHash.length === 0
    ) {
      localStorage.removeItem(SIGNED_STATE_KEY);
      return null;
    }
    return {
      recordId: parsed.recordId,
      recordVersion: parsed.recordVersion as number,
      signedAt: parsed.signedAt,
      signedHash: parsed.signedHash,
    };
  } catch {
    try {
      localStorage.removeItem(SIGNED_STATE_KEY);
    } catch {
      // localStorage is unavailable; there is no cached authority to accept.
    }
    return null;
  }
}

/**
 * A network error is anything axios surfaces *without* a `response.status`
 * — i.e. the request never reached the server. We treat those as
 * `offline` (recoverable on retry); 4xx/5xx with a status are `error`.
 */
function isNetworkError(e: unknown): boolean {
  if (!e || typeof e !== "object") return true;
  const r = (e as { response?: { status?: number } }).response;
  return !r || typeof r.status !== "number";
}

/**
 * Surface backend rejection messages so the operator sees WHAT was wrong,
 * not just "Request failed with status code 422".
 *
 * 2026-06-04 incident: Rule #74 (Cross-Field Invariant Discipline, founded
 * today) caught a user PATCH where the local draft violated `cg_within_frame`
 * (operator typed a shorter `frame.length_m` than the stored `cg_x_m`). The
 * server returned the actionable Pydantic detail in `response.data.detail`,
 * but this store dropped it on the floor — the banner said "status code 422"
 * with zero hint about which field, which rule, or how to fix it.
 *
 * Mirrors the helper already present in `useScenarioStore`,
 * and `useSimulationScenarioStore` (Rule #23 — these 4 copies are a follow-up to
 * extract into `web/src/lib/apiError.ts`; for now the surgical fix closes
 * the vehicle-store gap that the operator hit).
 *
 * Handles both:
 *   * `detail: "string"` — FastAPI HTTPException(detail="...")
 *   * `detail: [{loc, msg, type}, ...]` — Pydantic 422 array (Rule #74
 *     cross-field violations show up here as `{loc: [], msg: "Value error,
 *     Rule #74 cg_within_frame: ..."}`)
 *   * `detail: {message, reason, rule, ...}` — Rule #70 / #71 envelope
 *     (sign blocked, mutation concurrency 409, catalog tampered 422, etc.)
 */
function errorMessage(e: unknown): string {
  if (!e) return "unknown error";
  if (typeof e === "object" && e !== null) {
    const ax = e as {
      response?: { data?: { detail?: unknown } };
      message?: unknown;
    };
    const detail = ax.response?.data?.detail;
    if (typeof detail === "string" && detail.length > 0) return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      // FastAPI Pydantic-validation envelope — surface every field error so
      // multi-violation Rule #74 patches (e.g. "wet cg outside body" AND
      // "dry cg outside body") show both reasons in a single banner.
      const parts: string[] = [];
      for (const err of detail) {
        if (typeof err !== "object" || err === null) continue;
        const e2 = err as { loc?: unknown[]; msg?: string };
        const loc = Array.isArray(e2.loc)
          ? e2.loc.filter((x) => x !== "body" && x !== "__root__").join(".")
          : "";
        const msg = typeof e2.msg === "string" ? e2.msg : "";
        if (!msg) continue;
        parts.push(loc ? `${loc}: ${msg}` : msg);
      }
      if (parts.length > 0) return parts.join("; ");
    }
    if (detail !== null && typeof detail === "object") {
      // Rule #70 / #71 / #67 / #68 envelope: `{message, reason, rule, ...}`.
      // Stringify the most operator-relevant fields in priority order.
      const env = detail as {
        message?: unknown;
        reason?: unknown;
        rule?: unknown;
      };
      const parts: string[] = [];
      if (typeof env.message === "string") parts.push(env.message);
      if (typeof env.reason === "string") parts.push(env.reason);
      if (typeof env.rule === "string") parts.push(`(${env.rule})`);
      if (parts.length > 0) return parts.join(" — ");
    }
    if (typeof ax.message === "string") return ax.message;
  }
  return String(e);
}

/**
 * Finding P-1 closure (2026-05-23) — extract the HTTP status code from
 * an axios error so `reportError` can differentiate 422 / 409 / 500.
 * Returns 0 when the error shape is unrecognised (caller falls back to
 * the generic branch).
 */
function httpStatus(e: unknown): number {
  if (!e || typeof e !== "object") return 0;
  const r = (e as { response?: { status?: number } }).response;
  return typeof r?.status === "number" ? r.status : 0;
}

/**
 * An "orphaned record" error: the backend returns 404 for a `serverId`
 * held in localStorage because its in-memory `_STORE`
 * (`vehicles.py::_STORE`) was reset — server restart / redeploy — while
 * localStorage kept the id across the browser session.
 *
 * Distinct from a network drop (no `response.status`) and from
 * validation / conflict (422 / 409). Triggers the re-create-from-draft
 * recovery in `flush` + `signDraftServer` (Rule #15 root-cause fix for
 * the "vehicle '…' not found" dead-end at the Page 1.9 sign gate).
 */
function isOrphanedRecord(e: unknown): boolean {
  return httpStatus(e) === 404;
}

/**
 * Rule #71 — stale-version 409 vs already-signed 409 discriminator.
 *
 * The backend uses HTTP 409 for two structurally different conflicts on
 * `PATCH /draft`:
 *   * `409 "vehicle is signed and frozen"` — caller tried to mutate a
 *     sealed record. The recovery path is "create a new draft", same
 *     as a normal sign-time conflict; the store does NOT auto-refetch.
 *   * `409 {message, reason, rule: "Rule #71 …", stored_version,
 *     expected_version}` — OCC fired: another tab raced ahead. The
 *     store SHOULD refetch + warn the operator + abandon the local
 *     in-flight mutations.
 *
 * This helper tells them apart by sniffing the structured `detail`
 * envelope (a string detail = old "signed and frozen" path; an object
 * detail with `rule: "Rule #71 …"` = the OCC path).
 */
function isStaleVersion(e: unknown): boolean {
  if (vehicleConflictCode(e) === "version_conflict") return true;
  if (httpStatus(e) !== 409) return false;
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response
    ?.data?.detail;
  if (!detail || typeof detail !== "object") return false;
  const rule = (detail as { rule?: unknown }).rule;
  return typeof rule === "string" && rule.includes("Rule #71");
}

function isSignedFrozenConflict(e: unknown): boolean {
  const code = vehicleConflictCode(e);
  if (code === "record_frozen" || code === "already_signed") return true;
  if (httpStatus(e) !== 409) return false;
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response
    ?.data?.detail;
  return (
    typeof detail === "string" &&
    detail.toLowerCase().includes("signed") &&
    detail.toLowerCase().includes("frozen")
  );
}

type VehicleConflictCode =
  | "record_frozen"
  | "already_signed"
  | "version_conflict";

function vehicleConflictCode(e: unknown): VehicleConflictCode | null {
  if (httpStatus(e) !== 409) return null;
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response
    ?.data?.detail;
  if (!detail || typeof detail !== "object" || Array.isArray(detail)) {
    return null;
  }
  const code = (detail as { code?: unknown }).code;
  return code === "record_frozen" ||
    code === "already_signed" ||
    code === "version_conflict"
    ? code
    : null;
}

// `extractDetail` moved to the shared `@/lib/signResult::formatSignError`
// (Rule #23) — the mission store + the ApprovalGate sign contract now
// reuse the same parser instead of each re-deriving the FastAPI error
// envelope. `reportError` above calls `formatSignError` directly.
