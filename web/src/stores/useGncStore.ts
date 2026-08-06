import { defineStore } from "pinia";
import { computed, onScopeDispose, ref, watch } from "vue";
import type {
  GncDraft,
  GncAuthoringPageSlug,
  ControlSpec,
  NavigationSpec,
  RecommendedGnc,
  SensorSelectionSpec,
} from "@/types/gnc";
import {
  defaultControlSpec,
  defaultNavigationSpec,
  densifySensorSpec,
  freshGncDraft,
  GNC_AUTHORING_PAGE_SLUGS,
} from "@/types/gnc";
import { applyControlTuning, gncSpecToDraft } from "@/composers/gncSpecToDraft";
import {
  migrateMissingGuidanceGuardValues,
  migrateZeroDurationPitchProgram,
} from "@/composers/guidanceProgram";
import {
  validateGncConfig,
  createGncDraft,
  getGncDraft,
  patchGncDraft,
  signGncDraft,
  type GncValidationContext,
  type ValidateResult,
} from "@/api/gnc";
import { formatSignError, type ServerSignResult } from "@/lib/signResult";
// J-R7.RULE77.2 — Cross-Tab Coherence (Rule #77). The GNC store is the
// leaf of the vehicle → mission → gnc dependency chain, so unlike the
// upstream stores it has no cross-store CONSUMER today. It still
// PUBLISHES its own signed / reset / template transitions AND
// self-subscribes so that a second tab holding the SAME GNC wizard sees
// the sign banner flip / draft swap instead of silently drifting
// (server-side OCC — Rule #71 — protects the data; this closes the UI
// half). Same shared helper as vehicle/mission (Rule #23 — one channel).
import { publishGncChange, subscribeWizardChanges } from "@/lib/cross-tab";
import { useSimulationScenarioStore } from "./useSimulationScenarioStore";
import { useVehicleStore } from "./useVehicleStore";
// Plan §E.2 (J-MARGINS-MIGRATE) — the sign flow forwards the vehicle's
// catalog lineage so the server can run the Jackson §VII margin gate
// (Rule #76 server-side; Rule #80 run-source provenance).
import { resolveLineagePresetId } from "@/composers/lineage";
import { reconcileNavigationSelection } from "@/composers/navigationTuning";
import { initializeGncDiscreteCommands } from "@/composers/gncDiscreteCommands";

// J-ARCH-SEEKER-MOVE — v2 → v3 schema bump: GncDraft gained `seeker`
// (SeekerSpec | null) after the seeker designer moved from Stage 1.5b
// (Vehicle) to Stage 3.3b (GNC). Legacy v2 drafts lack `seeker` and
// are reset via the `freshGncDraft()` spread in `load()`.
const STORAGE_KEY = "jihad.gnc.draft.v3";

/**
 * Debounce window between a draft mutation and the auto-validate POST.
 * 600 ms is short enough that the user sees inline errors before they
 * navigate to the next page, and long enough that holding down a slider
 * doesn't fire one request per frame.
 */
const AUTO_VALIDATE_DEBOUNCE_MS = 600;

/**
 * Debounce window between a draft mutation and the auto-flush PATCH.
 * Mirrors `FLUSH_DEBOUNCE_MS` in `useVehicleStore.ts`.
 */
const FLUSH_DEBOUNCE_MS = 800;

/**
 * Maximum recursion depth for draining pending flushes after an in-flight
 * PATCH completes. Mirrors `useVehicleStore.ts`.
 */
const MAX_FLUSH_DRAIN_DEPTH = 8;

const GNC_SERVER_ID_KEY = "jihad.gnc.serverId.v1";

export type GncForkResult =
  | { ok: true; id: string }
  | { ok: false; reason: string };

function loadServerId(): string | null {
  try {
    return localStorage.getItem(GNC_SERVER_ID_KEY);
  } catch {
    return null;
  }
}

function saveServerId(id: string): void {
  try {
    localStorage.setItem(GNC_SERVER_ID_KEY, id);
  } catch {
    /* ignore */
  }
}

function _httpStatus(e: unknown): number {
  if (!e || typeof e !== "object") return 0;
  const r = (e as { response?: { status?: number } }).response;
  return typeof r?.status === "number" ? r.status : 0;
}

function _isNetworkError(e: unknown): boolean {
  if (!e || typeof e !== "object") return true;
  const r = (e as { response?: { status?: number } }).response;
  return !r || typeof r.status !== "number";
}

function _isOrphanedRecord(e: unknown): boolean {
  return _httpStatus(e) === 404;
}

function _isStaleVersion(e: unknown): boolean {
  if (_httpStatus(e) !== 409) return false;
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response
    ?.data?.detail;
  const rule =
    typeof detail === "object" && detail !== null
      ? (detail as { rule?: string }).rule
      : undefined;
  return typeof rule === "string" && rule.includes("Rule #71");
}

function _errorMessage(e: unknown): string {
  if (!e) return "unknown error";
  if (typeof e === "object" && e !== null) {
    const ax = e as {
      response?: { data?: { detail?: unknown }; status?: number };
      message?: string;
    };
    const d = ax.response?.data?.detail;
    if (typeof d === "string" && d.length > 0) return d;
    if (typeof d === "object" && d !== null) {
      const msg = (d as { message?: string }).message;
      if (typeof msg === "string" && msg.length > 0) return msg;
    }
    if (typeof ax.message === "string" && ax.message.length > 0)
      return ax.message;
  }
  return String(e);
}

// J-R7.RULE82.GNC — pre-computed Set for O(1) membership checks in
// `recordVisit` and `completionRatio`. Mirrors `_VEHICLE_AUTHORING_SET`
// in `useVehicleStore.ts`.
const _GNC_AUTHORING_SET = new Set<string>(GNC_AUTHORING_PAGE_SLUGS);

function _isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function _normalizeGncAuthoringSlug(
  value: unknown,
): GncAuthoringPageSlug | null {
  if (typeof value !== "string") return null;
  if (_GNC_AUTHORING_SET.has(value)) return value as GncAuthoringPageSlug;
  return null;
}

function _normalizeGncVisitedPages(value: unknown): GncAuthoringPageSlug[] {
  if (!Array.isArray(value)) return [];
  return Array.from(
    new Set(
      value
        .map((slug) => _normalizeGncAuthoringSlug(slug))
        .filter((slug): slug is GncAuthoringPageSlug => slug !== null),
    ),
  ).sort() as GncAuthoringPageSlug[];
}

function _sameStringArray(left: unknown, right: readonly string[]): boolean {
  return (
    Array.isArray(left) &&
    left.length === right.length &&
    left.every((value, index) => value === right[index])
  );
}

function _finiteArrayWithLength(
  value: unknown,
  length: number,
): value is number[] {
  return (
    Array.isArray(value) &&
    value.length === length &&
    value.every((x) => typeof x === "number" && Number.isFinite(x))
  );
}

function _ekf22NavigationSeed(): Pick<NavigationSpec, "q" | "r"> {
  const seed = defaultNavigationSpec();
  return {
    q: [
      ...seed.q,
      ...Array.from({ length: 7 }, () => seed.q[seed.q.length - 1] ?? 1e-12),
    ],
    r: [
      ...seed.r,
      ...Array.from({ length: 4 }, () => seed.r[seed.r.length - 1] ?? 0.1),
    ],
  };
}

function _normalizePersistNavigation(draft: GncDraft): void {
  let nav = draft.navigation as
    | (NavigationSpec & Record<string, unknown>)
    | null;
  if (nav == null) return;
  nav = reconcileNavigationSelection(nav) as NavigationSpec &
    Record<string, unknown>;
  draft.navigation = nav;
  const backend = nav.backend;
  if (backend === "ekf22") {
    const seed = _ekf22NavigationSeed();
    if (!_finiteArrayWithLength(nav.q, 22)) nav.q = seed.q;
    if (!_finiteArrayWithLength(nav.r, 10)) nav.r = seed.r;
    return;
  }
  const seed = defaultNavigationSpec();
  if (!_finiteArrayWithLength(nav.q, seed.q.length)) nav.q = [...seed.q];
  if (!_finiteArrayWithLength(nav.r, seed.r.length)) nav.r = [...seed.r];
}

function _normalizePersistControl(draft: GncDraft): void {
  const control = draft.control as
    | (ControlSpec & Record<string, unknown>)
    | null;
  if (control == null) return;
  // J-CAT-FORK-CONTROL-PARITY — `/scenarios/from-catalog` stores the
  // catalog's wire-format `recommended_gnc.control_tuning` on the flat
  // `control.params` bag, while `/recommended-gnc` is projected through
  // `gncSpecToDraft` into the structured fields rendered by GncControlCard.
  // Normalize both ingress paths through the SAME converter. Existing
  // structured values win so a returning operator's explicit edits are never
  // overwritten by the catalog base (Rule #15 root-cause + Rule #31 L0).
  const params = (control as { params?: unknown }).params;
  if (_isRecord(params)) {
    applyControlTuning(control, params, { preferExisting: true });
  }
  const gains = control.gains;
  const hasGains =
    _isRecord(gains) &&
    (["kp", "ki", "kd"] as const).every((k) => {
      const value = gains[k];
      return typeof value === "number" && Number.isFinite(value);
    });
  if (!hasGains) {
    control.gains = {
      ...(defaultControlSpec().gains ?? { kp: 1.5, ki: 0.05, kd: 0.4 }),
    };
  }
}

/**
 * Convert persisted/scenario GNC JSON into the strict current draft shape.
 *
 * Catalog reference scenarios and older localStorage payloads can carry a
 * partial stack (backend only) or legacy metadata. The store keeps the
 * operator-facing run-wire fields, but fills the persist-schema fields needed
 * by Review/sign so a locked catalog remains inspectable without false
 * "backend missing" warnings.
 */
export function normalizeGncDraftForStore(input: unknown): GncDraft {
  const parsed = _isRecord(input) ? input : {};
  const fresh = freshGncDraft() as unknown as Record<string, unknown>;
  const allowedKeys = new Set(Object.keys(fresh));
  const sanitized: Record<string, unknown> = { ...fresh };
  for (const key of Object.keys(parsed)) {
    if (allowedKeys.has(key)) sanitized[key] = parsed[key];
  }
  const out = sanitized as unknown as GncDraft;
  migrateLegacySensorMode(out);
  migrateLegacySensorKinds(out);
  _normalizePersistNavigation(out);
  _normalizePersistControl(out);
  migrateZeroDurationPitchProgram(out);
  migrateMissingGuidanceGuardValues(out);
  out.visitedPages = _normalizeGncVisitedPages(out.visitedPages);
  return out;
}

export const useGncStore = defineStore("gnc", () => {
  const draft = ref<GncDraft>(load());

  // Server-side validation state — populated by ``validate()`` and the
  // debounced auto-validate watcher.
  const lastValidation = ref<ValidateResult | null>(null);
  const validating = ref(false);
  const validationError = ref<string | null>(null);
  const validationContext = ref<GncValidationContext | null>(null);

  // Server-side draft sync state — mirrors useVehicleStore.
  const serverId = ref<string | null>(loadServerId());
  const serverVersion = ref<number | null>(null);
  const serverState = ref<
    "idle" | "syncing" | "synced" | "signed" | "error" | "offline"
  >(serverId.value ? "synced" : "idle");
  const lastSyncedAt = ref<string | null>(null);
  const lastError = ref<string | null>(null);
  const signedAt = ref<string | null>(null);
  const signedHash = ref<string | null>(null);
  const authoringLocked = ref(false);

  let debounceTimer: ReturnType<typeof setTimeout> | null = null;
  // Monotonic identity for validation requests. A response started before a
  // later edit must never re-authorize Run for the newer draft (Rule #73/#84).
  let validationEpoch = 0;
  let flushTimer: ReturnType<typeof setTimeout> | null = null;
  let pendingFlush = false;
  let inFlightPromise: Promise<boolean> | null = null;

  // J-CAT-ATMOSPHERE-MATCH root fix (Rule #15/#70) — suppress server PATCH
  // during PROGRAMMATIC draft writes (hydration / seeding / template apply /
  // reset). Only USER-INITIATED changes (via `update()` or explicit
  // `markDirty()`) should ever persist to the server. Pre-fix: the deep
  // watcher on `draft` called `scheduleFlush()` on EVERY change — including
  // system hydration — so merely OPENING the Live Lab after signing would
  // PATCH the draft with whatever the UI held (which could be stale defaults,
  // not catalog values). The operator did NOT edit, yet the server draft
  // diverged from the catalog. This flag breaks that loop: programmatic
  // writes set `_suppressFlush = true` before mutating, then restore it
  // after. The watcher checks it and skips `scheduleFlush` when true.
  let _suppressFlush = false;
  let _stampingLastEditedAt = false;

  function persist() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(draft.value));
    } catch {
      /* ignore */
    }
  }

  watch(
    draft,
    (next) => {
      // This watcher observes the whole draft, including lastEditedAt. Writing
      // that field without a re-entry guard made the watcher trigger itself;
      // a large guidance schedule could span successive milliseconds and hit
      // Vue's recursive-update limit. A synchronous nested invocation returns
      // immediately, while the outer invocation performs persistence once.
      if (_stampingLastEditedAt) return;
      _stampingLastEditedAt = true;
      next.lastEditedAt = new Date().toISOString();
      _stampingLastEditedAt = false;
      persist();
      scheduleValidate();
      // J-CAT-ATMOSPHERE-MATCH root fix — only flush to server when the
      // change was user-initiated (not programmatic hydration/seed/reset).
      if (!_suppressFlush) {
        scheduleFlush();
      }
    },
    { deep: true, flush: "sync" },
  );

  // Upstream-signed INDICATOR (not a hard guard). The GNC stack is bundled
  // into the mission and designed against the vehicle airframe, so when
  // either upstream artifact is signed the wizard surfaces a banner warning
  // that GNC edits here apply to sandbox runs only and won't change the
  // signed bundle (Page 3.7: "Editing ... after signing invalidates
  // downstream stages"). It is deliberately NOT a lock: per Rule #34 the
  // only frozen drafts are those carrying their OWN `signed_at`, and the GNC
  // draft has none — it must stay editable for sandbox experimentation
  // ("كُلّ شَيء editable دائماً — لا أَقفال"). Unlike the vehicle/mission
  // J-R7.53 GAP F guard (which freezes the *signed* draft itself), this only
  // informs. Lazy store access in the getter keeps Pinia init order safe —
  // mission/vehicle never import this store, so there is no cycle.
  const upstreamSignedAt = computed<string | null>(
    () => useSimulationScenarioStore().signedAt ?? useVehicleStore().signedAt ?? null,
  );
  const isUpstreamSigned = computed(() => upstreamSignedAt.value !== null);

  // Authoring lock SSOT. Upstream signatures are deliberately excluded:
  // they warn that edits are sandbox-only, but do not freeze this GNC draft.
  // Only the GNC record's own signature or an explicit catalog/reference lock
  // makes authoring controls read-only.
  const isAuthoringLocked = computed(
    () => signedAt.value !== null || authoringLocked.value,
  );

  function update(patch: Partial<GncDraft>) {
    if (isAuthoringLocked.value) {
      if (import.meta.env.DEV) {
        console.warn(
          "[useGncStore] update() rejected — draft is locked",
          signedAt.value ?? "catalog-reference",
          "| patch keys:",
          Object.keys(patch),
        );
      }
      return;
    }
    const normalizedPatch = { ...patch };
    if (
      normalizedPatch.sensors !== undefined &&
      normalizedPatch.sensors !== null
    ) {
      normalizedPatch.sensors = densifySensorSpec(
        normalizedPatch.sensors as SensorSelectionSpec,
      );
    }
    Object.assign(draft.value, normalizedPatch);
  }

  function setAuthoringLocked(locked: boolean): void {
    const enteringCatalogReference = locked && !authoringLocked.value;
    authoringLocked.value = locked;
    if (locked) {
      pendingFlush = false;
      if (flushTimer) {
        clearTimeout(flushTimer);
        flushTimer = null;
      }
      if (enteringCatalogReference) {
        // A catalog reference is a different immutable authority source, not
        // another view of the last editable GNC record. Drop that binding so
        // it cannot rehydrate unrelated bytes; signDraftServer will create a
        // fresh durable snapshot of the exact hydrated reference.
        serverId.value = null;
        serverVersion.value = null;
        serverState.value = "idle";
        lastSyncedAt.value = null;
        lastError.value = null;
        signedAt.value = null;
        signedHash.value = null;
        try {
          localStorage.removeItem(GNC_SERVER_ID_KEY);
        } catch {
          /* ignore */
        }
      }
    }
  }

  // J-R7.RULE82.GNC — Rule #82 (Completion-Ratio Transparency).
  // Mirrors `useVehicleStore.recordVisit` + `completionRatio`.
  function recordVisit(slug: GncAuthoringPageSlug): void {
    const canonical = _normalizeGncAuthoringSlug(slug);
    if (canonical === null) {
      if (import.meta.env.DEV) {
        console.warn(
          "[useGncStore] recordVisit() ignored — unknown slug:",
          slug,
        );
      }
      return;
    }
    const current = _normalizeGncVisitedPages(draft.value.visitedPages);
    if (current.includes(canonical)) {
      if (!_sameStringArray(draft.value.visitedPages, current)) {
        update({ visitedPages: current });
      }
      return;
    }
    const next = Array.from(
      new Set([...current, canonical]),
    ).sort() as GncAuthoringPageSlug[];
    update({ visitedPages: next });
  }

  const completionRatio = computed(() => {
    const visited = _normalizeGncVisitedPages(draft.value.visitedPages);
    const visitedSet = new Set(visited);
    const total = GNC_AUTHORING_PAGE_SLUGS.length;
    const visitedArr = Array.from(visitedSet).sort() as GncAuthoringPageSlug[];
    const skippedArr = GNC_AUTHORING_PAGE_SLUGS.filter(
      (s) => !visitedSet.has(s),
    ).slice() as GncAuthoringPageSlug[];
    return {
      visitedPages: visitedArr,
      totalPages: total,
      skippedPages: skippedArr,
      ratio: total > 0 ? visitedSet.size / total : 1,
    };
  });

  /**
   * J-R7.RULE82.GNC — parity helper for Rule #82 wire forwarding.
   *
   * The review-card CTA currently signs through `ApprovalGate`, but this
   * helper keeps the complete approval payload shape in one place so the
   * GNC wizard can adopt the same store-level `serverSign` path as
   * vehicle/mission in a follow-up sweep without changing behavior
   * today.
   *
   * The key rule requirement is that `acknowledgePartial` is forwarded
   * exactly as the operator checkbox state when completion is partial.
   */
  async function signDraftServer(
    summary: string = "",
    _acknowledgePartial: boolean = false,
  ): Promise<ServerSignResult> {
    try {
      // Rule #70 (Workflow Atomicity) — drain pending PATCHes before
      // signing so the server state matches what the operator reviewed.
      const flushOk = await flush();
      if (!flushOk) {
        return {
          ok: false,
          reason:
            "Cannot sign: the latest GNC draft changes could not be saved " +
            "to the server. Check your connection and try again.",
        };
      }

      // An upstream mission/vehicle edit invalidates the *approval chain*, not
      // the immutable GNC artifact bytes. ApprovalGate must then submit a new
      // approval that pins the new upstream hashes while reusing this existing
      // server seal. Calling POST /sign again is both semantically wrong and
      // rejected by the server (409 "already signed"). Keep inconsistent
      // partial seal state loud instead of guessing which field is authoritative.
      if (signedAt.value !== null || signedHash.value !== null) {
        if (signedAt.value === null || signedHash.value === null) {
          return {
            ok: false,
            reason:
              "Cannot re-approve GNC: the local server-seal state is incomplete. " +
              "Reload the signed GNC record before continuing.",
          };
        }
        return { ok: true, hash: signedHash.value };
      }

      // A locked catalog reference correctly bypasses ensureCreated(): it is
      // not an editable draft. Signing still needs a durable server snapshot,
      // so create that immutable snapshot here from the exact hydrated bytes
      // the operator reviewed. This also fails loud if any other fresh flow
      // reaches signing without first creating its server record.
      if (serverId.value === null) {
        const rec = await createGncDraft(draft.value);
        serverId.value = rec.id;
        serverVersion.value = rec.version;
        serverState.value = "synced";
        lastSyncedAt.value = new Date().toISOString();
        lastError.value = null;
        saveServerId(rec.id);
      }

      // J-R7.RULE70.GNC — call the dedicated sign endpoint which does
      // the OCC check + freezes the draft + returns the canonical hash.
      // ApprovalGate then calls submitApproval separately for the audit
      // row. This mirrors the vehicle/mission sign flow exactly.
      //
      // Plan §E.2 (J-MARGINS-MIGRATE) — forward the vehicle catalog
      // lineage so the server runs the Jackson §VII margin gate on the
      // draft's controller (Rule #76). `null` lineage (scratch vehicle)
      // ⇒ the server records an explicit no-lineage waiver.
      const vehicleDraft = useVehicleStore().draft;
      const vehicleStageCount = vehicleDraft.stages.length;
      if (vehicleStageCount < 1) {
        return {
          ok: false,
          reason:
            "Cannot sign GNC discrete commands before Vehicle defines at " +
            "least one physical stage.",
        };
      }
      const vehiclePresetId = resolveLineagePresetId(vehicleDraft);
      const rec = await signGncDraft(
        serverId.value!,
        summary,
        serverVersion.value ?? undefined,
        vehiclePresetId ?? undefined,
        vehicleStageCount,
      );
      if (!rec.signedAt || !rec.signedHash) {
        return {
          ok: false,
          reason: "GNC sign endpoint did not return a complete signed identity.",
        };
      }
      serverVersion.value = rec.version;
      signedAt.value = rec.signedAt;
      signedHash.value = rec.signedHash;
      serverState.value = "signed";
      lastError.value = null;
      // J-R7.RULE77.2 — flip the sign banner in any sibling tab that has
      // the same GNC wizard open. The wire carries the server-returned
      // `signedAt` so the subscriber lands the exact timestamp (Rule #36).
      publishGncChange("signed", {
        recordId: rec.id,
        recordVersion: rec.version,
        signedAt: rec.signedAt,
        signedHash: rec.signedHash,
      });
      return { ok: true, hash: rec.signedHash };
    } catch (e) {
      return {
        ok: false,
        reason: formatSignError(e) || "GNC sign request failed.",
      };
    }
  }

  /**
   * J-GNC.2.3 — load the rocket's verified GNC combo into the draft.
   *
   * Shallow-merges the catalog-owned Stage 3 sections (navigation / control /
   * allocation / guidance, plus actuators only when `recommended_gnc`
   * explicitly carries `actuator_model`) through the shared `gncSpecToDraft`
   * converter (Rule #23 — the canonical recommendation mapping, so applying
   * the verified combo remains deterministic). Untouched sections (sensors, seeker,
   * actuators when absent from the catalog, Flight Params ParameterStore
   * values, authoring metadata) are left alone by the shallow merge.
   *
   * Exposed for a future "Load verified combo" button / the Stage 3 layout to
   * call. Deliberately NOT auto-invoked on mount: exposing it changes no
   * behaviour until a caller opts in (J-GNC.2.3 surface only).
   */
  function applyRecommended(rec: RecommendedGnc): void {
    update(gncSpecToDraft(rec));
  }

  /**
   * F-FE-1/2 (J-GNC-STRUCT.1, Rule #94 #1 — sensible starting point).
   *
   * True iff the operator has NOT started authoring the GNC stack: all four
   * stack sections (navigation / control / allocation / guidance) are still
   * null. A fresh `freshGncDraft()` is stack-fresh; once ANY section is set
   * (by hand, by applyRecommended, by applyTemplate, or restored from
   * localStorage) it is not.
   *
   * Used by the Stage-3 view to decide whether to seed the verified combo as
   * the starting point — seeding only happens when there is nothing to
   * overwrite, so it never clobbers operator edits (Rule #34 sandbox).
   */
  const isStackFresh = computed<boolean>(
    () =>
      draft.value.navigation === null &&
      draft.value.control === null &&
      draft.value.allocation === null &&
      draft.value.guidance === null,
  );

  /**
   * F-FE-1/2 (J-GNC-STRUCT.1, Rule #94 #1) — seed the verified per-rocket
   * combo as the STARTING POINT, but ONLY on a fresh stack.
   *
   * The Rule #94 founding failure: a from-scratch operator opened Stage 3
   * with every backend null (no sensible default — Rule #94 #1). The verified
   * `recommended_gnc` combo existed + `applyRecommended` was implemented and
   * tested, but it was reachable ONLY via a button buried in the last Review
   * section — so the operator had to find it before they had any starting
   * point at all.
   *
   * This action lets the view auto-apply it as the default. The freshness
   * guard makes it sandbox-safe (Rule #34): if the operator has touched ANY
   * stack section it returns false and changes nothing — re-mounts, returning
   * sessions, and edited drafts are never clobbered. Because applyRecommended
   * uses the canonical gncSpecToDraft mapping, the seeded draft shows ZERO
   * phantom diffs —
   * the operator sees the verified combo pre-filled with no spurious
   * ModifiedBadges, and can change any field (Rule #34).
   *
   * @returns true iff it seeded (the caller can avoid a redundant fetch /
   *   log / re-run when it returns false).
   */
  function seedFromRecommendedIfFresh(rec: RecommendedGnc): boolean {
    if (!isStackFresh.value) return false;
    // J-CAT-ATMOSPHERE-MATCH root fix — seeding is a system action, not a
    // user edit. Suppress flush so merely OPENING the Live Lab after signing
    // (which unlocks authoring for sandbox exploration) does not PATCH the
    // server draft with the seed values. The operator must explicitly touch
    // a knob for the server to learn about it.
    _suppressFlush = true;
    applyRecommended(rec);
    _suppressFlush = false;
    return true;
  }

  /**
   * J-QABTHAH1-LOCKED-SEED (Rule #99/#101 + Rule #89/#103) — hydrate the
   * read-only run source of a LOCKED catalog reference from the catalog's
   * `recommended_gnc`.
   *
   * Unlike `update()`/`applyRecommended` (which the lock rejects so operator
   * EDITS stay blocked), this is HYDRATION of the run source, not an edit: a
   * locked catalog reference's draft MUST mirror the catalog's verified stack
   * so `buildCurrentRequest` carries the SAME guidance params the catalog's
   * acceptance verdict was measured with. Without it the Live-Lab "YOUR
   * DESIGN" run flew with EMPTY guidance (draft never seeded when locked →
   * `update()` rejected), so the catalog's own hit (e.g. Qabthah1 boost-alt-
   * hold PID → 2.7 m) was unreproducible until the operator forked (unlocks →
   * `seedFromRecommendedIfFresh`) or visited the guidance page
   * (`RecommendedGncCard.applyRecommended`). This mirrors the backend's
   * `hydrate_catalog_reference()` so both run paths converge (Rule #99/#101).
   *
   * Safe while locked: `scheduleFlush`/`flush` both bail on `authoringLocked`,
   * so this never PATCHes the signed/locked server record. It lands the draft
   * EXACTLY on the canonical `gncSpecToDraft` mapping → zero phantom diffs,
   * and the read-only GNC cards
   * now show the real verified stack instead of empty defaults. Force-applied
   * (no `isStackFresh` guard) so a stale/empty persisted draft from a prior
   * session is overwritten with the current catalog stack.
   */
  function hydrateLockedRunSource(rec: RecommendedGnc): void {
    const normalizedPatch: Partial<GncDraft> = { ...gncSpecToDraft(rec) };
    if (
      normalizedPatch.sensors !== undefined &&
      normalizedPatch.sensors !== null
    ) {
      normalizedPatch.sensors = densifySensorSpec(
        normalizedPatch.sensors as SensorSelectionSpec,
      );
    }
    normalizedPatch.discreteCommands = initializeGncDiscreteCommands(
      draft.value.discreteCommands,
      useVehicleStore().draft,
    );
    _suppressFlush = true;
    Object.assign(draft.value, normalizedPatch);
    _suppressFlush = false;
    persist();
  }

  /**
   * Apply a Mission-authoritative generated reference to a locked catalog GNC
   * run source. This is hydration, not operator authoring: the caller has
   * already verified the generated artifact identity, mission-input identity,
   * runtime acceptance, and package completeness before constructing `patch`.
   * Restrict the writable surface to the three reference-owned fields so a
   * catalog lock can never become a general-purpose edit bypass.
   */
  function hydrateLockedMissionReference(patch: Partial<GncDraft>): void {
    if (!authoringLocked.value) {
      throw new Error(
        "Locked Mission-reference hydration requires a locked GNC run source",
      );
    }
    if (
      patch.guidanceReferencePackage == null ||
      patch.guidance == null ||
      patch.frgParams == null
    ) {
      throw new Error(
        "Locked Mission-reference hydration requires the complete guidance, FRG, and package projection",
      );
    }
    _suppressFlush = true;
    Object.assign(draft.value, {
      guidanceReferencePackage: patch.guidanceReferencePackage,
      guidance: patch.guidance,
      frgParams: patch.frgParams,
    });
    _suppressFlush = false;
    persist();
  }

  /**
   * J-GNC.G3 (Rule #49) — load a vetted starting-point template.
   *
   * Closes the `ui-orphan-gnc-fetchGncTemplates` debt: the backend has
   * published `GET /api/gnc-config/templates` (single-stage tactical +
   * boost-glide) since J-12.6.3 with a TS client + tests, but no Vue
   * caller — the operator opened Stage 3 blank with no "load a vetted
   * starting point" path. The GncFlowView command-strip "Load template"
   * picker calls this.
   *
   * Per the backend contract (`server/gnc.py::_build_templates` —
   * "the wizard's Load template action overwrites the entire draft"),
   * the template `config` is a fully-populated, releasable `GncConfig`
   * (`is_ready() == True` server-side). We merge it onto a FRESH draft so
   * the run-wire-only fields the templates never carry (autothrottle, the
   * 10 fault holders, `visitedPages`) reset to clean defaults — the
   * operator is starting over from a vetted baseline, not patching the
   * current draft. `lastValidation` is cleared so the debounced
   * auto-validate watcher re-confirms the loaded template (and, in the
   * Live Lab, re-runs the trajectory via the `gnc.draft` watcher).
   */
  function applyTemplate(config: GncDraft): void {
    if (signedAt.value !== null || authoringLocked.value) return;
    const next = freshGncDraft();
    Object.assign(next, config);
    next.discreteCommands = initializeGncDiscreteCommands(
      next.discreteCommands,
      useVehicleStore().draft,
    );
    next.createdAt = new Date().toISOString();
    draft.value = next;
    lastValidation.value = null;
    validationError.value = null;
    persist();
    // J-R7.RULE77.2 — the whole draft was swapped for a vetted template;
    // any sibling tab must re-hydrate rather than keep the stale stack.
    publishGncChange("draft-replaced");
  }

  function reset() {
    // Capture BEFORE the clear so the cross-tab `unsigned` event only
    // fires when a signature was actually present (Rule #36 honesty).
    const wasSigned = signedAt.value !== null;
    const previousServerId = serverId.value;
    const previousServerVersion = serverVersion.value;
    _suppressFlush = true;
    draft.value = freshGncDraft();
    draft.value.createdAt = new Date().toISOString();
    _suppressFlush = false;
    lastValidation.value = null;
    validationError.value = null;
    serverId.value = null;
    serverVersion.value = null;
    serverState.value = "idle";
    lastSyncedAt.value = null;
    lastError.value = null;
    signedAt.value = null;
    signedHash.value = null;
    authoringLocked.value = false;
    pendingFlush = false;
    try {
      localStorage.removeItem(GNC_SERVER_ID_KEY);
    } catch {
      /* ignore */
    }
    persist();
    // J-R7.RULE77.2 — a reset returns the wizard to a fresh state; a
    // sibling tab must clear its sign banner (unsigned) + re-hydrate the
    // now-blank stack (draft-replaced). Mirrors the mission store reset.
    if (
      wasSigned &&
      previousServerId !== null &&
      previousServerVersion !== null
    ) {
      publishGncChange("unsigned", {
        fromValue: "was-signed",
        recordId: previousServerId,
        recordVersion: previousServerVersion,
      });
    }
    publishGncChange("draft-replaced");
  }

  /**
   * Fork an immutable signed GNC artifact into a new editable server record.
   *
   * The signed parent is never PATCHed or unsealed. The backend first creates
   * a distinct unsigned record from the exact current engineering values; only
   * after that succeeds does this tab switch its local identity to the child.
   * This makes "Fork to edit" atomic from the operator's perspective and keeps
   * the signed evidence durable (Rules #66/#70/#71).
   */
  async function forkSignedDraftForEditing(): Promise<GncForkResult> {
    if (authoringLocked.value) {
      return {
        ok: false,
        reason:
          "This catalog reference is locked. Fork the catalog workspace before editing its GNC.",
      };
    }
    if (
      serverId.value === null ||
      signedAt.value === null ||
      signedHash.value === null
    ) {
      return {
        ok: false,
        reason:
          "A complete signed GNC server record is required before it can be forked.",
      };
    }

    const now = new Date().toISOString();
    const forkDraft = normalizeGncDraftForStore(
      JSON.parse(JSON.stringify(draft.value)) as GncDraft,
    );
    forkDraft.discreteCommands = initializeGncDiscreteCommands(
      forkDraft.discreteCommands,
      useVehicleStore().draft,
    );
    forkDraft.createdAt = now;
    forkDraft.lastEditedAt = now;

    try {
      const rec = await createGncDraft(forkDraft);
      if (rec.signedAt !== null || rec.signedHash !== null) {
        return {
          ok: false,
          reason:
            "The GNC fork endpoint returned a signed child record; editing was not enabled.",
        };
      }

      if (debounceTimer !== null) {
        clearTimeout(debounceTimer);
        debounceTimer = null;
      }
      if (flushTimer !== null) {
        clearTimeout(flushTimer);
        flushTimer = null;
      }
      pendingFlush = false;
      validationEpoch += 1;
      lastValidation.value = null;
      validationError.value = null;

      _suppressFlush = true;
      draft.value = normalizeGncDraftForStore(rec.draft);
      _suppressFlush = false;
      serverId.value = rec.id;
      serverVersion.value = rec.version;
      serverState.value = "synced";
      lastSyncedAt.value = now;
      lastError.value = null;
      signedAt.value = null;
      signedHash.value = null;
      saveServerId(rec.id);
      persist();
      publishGncChange("draft-replaced");
      return { ok: true, id: rec.id };
    } catch (e) {
      serverState.value = _isNetworkError(e) ? "offline" : "error";
      lastError.value = _errorMessage(e);
      return {
        ok: false,
        reason: `Could not create an editable GNC fork: ${lastError.value}`,
      };
    }
  }

  /**
   * Ensure a server-side GNC draft record exists.
   *
   * If we already have a `serverId`, this is a no-op. Otherwise, create
   * a fresh record on the backend and stash the id + version.
   *
   * Called on GNC wizard mount so the draft is server-backed before
   * the operator starts editing.
   */
  async function ensureCreated(): Promise<void> {
    if (authoringLocked.value) return;
    if (!draft.value.createdAt) {
      draft.value.createdAt = new Date().toISOString();
      persist();
    }
    if (serverId.value) return;
    try {
      const rec = await createGncDraft(draft.value);
      serverId.value = rec.id;
      serverVersion.value = rec.version;
      serverState.value = "synced";
      lastSyncedAt.value = new Date().toISOString();
      saveServerId(rec.id);
    } catch (e) {
      if (_isNetworkError(e)) {
        serverState.value = "offline";
      } else {
        serverState.value = "error";
        lastError.value = _errorMessage(e);
      }
    }
  }

  function loadServerRecord(
    rec: Awaited<ReturnType<typeof getGncDraft>>,
  ): void {
    // `rec.draft` is the opaque TS-cased draft the UI itself PUT to the
    // server (`server/gnc.py` stores the payload dict verbatim — no
    // Pydantic alias transform), so it round-trips through the SAME
    // normaliser the localStorage load path uses. This is NOT a raw
    // record assignment: it goes through the adapter first, so the
    // F-MIS-4 raw-record gate stays satisfied.
    const sourceGuidance = _isRecord(rec.draft.guidance)
      ? rec.draft.guidance
      : null;
    const sourceProgram = JSON.stringify(sourceGuidance?.program ?? null);
    const normalized = normalizeGncDraftForStore(rec.draft);
    const repairedLegacyPitchProgram =
      sourceProgram !== JSON.stringify(normalized.guidance?.program ?? null);
    draft.value = normalized;
    serverVersion.value = rec.version;
    signedAt.value = rec.signedAt;
    signedHash.value = rec.signedHash;
    serverState.value = rec.signedAt !== null ? "signed" : "synced";
    lastSyncedAt.value = new Date().toISOString();
    lastError.value = null;
    if (repairedLegacyPitchProgram && rec.signedAt === null) {
      // Persist the deterministic data migration so reference generation,
      // which reads the server record, sees the same repaired program as UI.
      scheduleFlush();
    }
  }

  async function rehydrateServerRecord(): Promise<boolean> {
    const id = serverId.value;
    if (!id) return true;
    try {
      const rec = await getGncDraft(id);
      loadServerRecord(rec);
      return true;
    } catch (e) {
      // Rule #15 orphan recovery — the persisted `serverId` points at a GNC
      // record the backend no longer has (its store was reset / redeployed, so
      // `GET` 404s). Mirror the flush() orphan branch: drop the dead id and
      // mint a fresh record from the current draft instead of parking a
      // permanent `error`. A locked catalog-pinned reference is exempt — it
      // deliberately bypasses `ensureCreated()` and must not be re-created.
      if (_isOrphanedRecord(e) && !authoringLocked.value) {
        serverId.value = null;
        try {
          localStorage.removeItem(GNC_SERVER_ID_KEY);
        } catch {
          /* ignore */
        }
        serverVersion.value = null;
        signedAt.value = null;
        serverState.value = "idle";
        lastError.value = null;
        await ensureCreated();
        return serverId.value != null;
      }
      if (_isNetworkError(e)) {
        serverState.value = "offline";
      } else {
        serverState.value = "error";
        lastError.value = `Could not refresh GNC record before building run source: ${_errorMessage(e)}`;
      }
      return false;
    }
  }

  function scheduleFlush(): void {
    if (signedAt.value || authoringLocked.value) {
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
   * Mirrors `useVehicleStore.flush` — returns `true` when the server is
   * at parity with the local draft, `false` when the flush failed.
   * Used as the Rule #70 gate in `signDraftServer`.
   */
  async function flush(_depth: number = 0): Promise<boolean> {
    if (!serverId.value || signedAt.value || authoringLocked.value) {
      pendingFlush = false;
      return true;
    }
    if (!pendingFlush && inFlightPromise === null) {
      return true;
    }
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

    pendingFlush = false;
    serverState.value = "syncing";

    const currentFlight: Promise<boolean> = (async () => {
      let orphaned = false;
      let stale = false;
      let succeeded = false;
      try {
        const r = await patchGncDraft(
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
        if (_isOrphanedRecord(e)) {
          orphaned = true;
        } else if (_isStaleVersion(e)) {
          stale = true;
        } else {
          serverState.value = _isNetworkError(e) ? "offline" : "error";
          lastError.value = _errorMessage(e);
        }
      }
      if (orphaned) {
        // Recreate the record after a server reset.
        try {
          const rec = await createGncDraft(draft.value);
          serverId.value = rec.id;
          serverVersion.value = rec.version;
          serverState.value = "synced";
          lastSyncedAt.value = new Date().toISOString();
          lastError.value = null;
          saveServerId(rec.id);
          return true;
        } catch (e2) {
          serverState.value = _isNetworkError(e2) ? "offline" : "error";
          lastError.value = _errorMessage(e2);
          return false;
        }
      }
      if (stale) {
        // Refetch the latest version and return false so the caller
        // knows the server was ahead.
        try {
          const rec = await getGncDraft(serverId.value!);
          serverVersion.value = rec.version;
          serverState.value = "synced";
          lastError.value = null;
        } catch (e2) {
          serverState.value = _isNetworkError(e2) ? "offline" : "error";
          lastError.value = _errorMessage(e2);
        }
        return false;
      }
      return succeeded;
    })();

    inFlightPromise = currentFlight;
    let ok: boolean;
    try {
      ok = await currentFlight;
    } finally {
      inFlightPromise = null;
    }
    return ok;
  }

  /**
   * Hit ``POST /api/gnc-config/validate`` and stash the result.
   *
   * Network failures are caught and surfaced via ``validationError`` so
   * the wizard falls back to the local null-check readiness without
   * blocking the user (e.g. offline / dev-server-down).
   */
  async function validate(): Promise<ValidateResult | null> {
    if (debounceTimer !== null) {
      clearTimeout(debounceTimer);
      debounceTimer = null;
    }
    const epoch = ++validationEpoch;
    lastValidation.value = null;
    validating.value = true;
    validationError.value = null;
    try {
      const result = await validateGncConfig(
        draft.value,
        validationContext.value,
      );
      if (epoch === validationEpoch) lastValidation.value = result;
      return result;
    } catch (err) {
      if (epoch === validationEpoch) {
        validationError.value =
          err instanceof Error ? err.message : String(err);
      }
      return null;
    } finally {
      if (epoch === validationEpoch) validating.value = false;
    }
  }

  function scheduleValidate() {
    // Invalidate both the previous verdict and any in-flight response in the
    // same edit stack. GncFlowView reads this value synchronously, so an
    // incompatible draft cannot be run during the debounce window.
    validationEpoch += 1;
    lastValidation.value = null;
    validationError.value = null;
    validating.value = false;
    if (debounceTimer !== null) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      void validate();
    }, AUTO_VALIDATE_DEBOUNCE_MS);
  }

  function setValidationContext(context: GncValidationContext | null): void {
    const current = validationContext.value;
    if (
      current?.expectedFlightEndS === context?.expectedFlightEndS &&
      current?.expectedFlightEndSource === context?.expectedFlightEndSource &&
      current?.expectedFlightEndBasis === context?.expectedFlightEndBasis
    ) {
      return;
    }
    validationContext.value = context;
    scheduleValidate();
  }

  // F-FE-6/7 (Rule #49 / Rule #44) — the 7 per-section probes
  // (hasSensors/Navigation/Guidance/Seeker/Control/Allocation + seekerEnabled)
  // were removed: they served the legacy Page31/32/35/37 cards, which the GNC
  // Live Lab (GncFlowView) replaced. A grep proved zero consumers across
  // views/components/composables/composers/lib/stores + every test. Readiness
  // now flows through the single `GNC_READINESS_SECTIONS` + `isReady` SSOT
  // below (consumed by GncReviewCard), so the standalone booleans were dead
  // exports. Re-add a probe only when a real consumer needs it (YAGNI).

  // ── J-STAGE3-CONSISTENCY.G8 — Canonical readiness-section list ──────
  //
  // Founded 2026-06-04 to close the F36-family drift where Page 3.7's
  // SECTION_LABELS was hand-maintained alongside `is_ready` + `readiness_gaps`
  // + the server's `gnc_config.py::is_ready/readiness_gaps`, and the 5
  // places drifted independently — seeker (J-ARCH-SEEKER-MOVE) and
  // autothrottle (J-ATH) shipped without joining the checklist, so an
  // operator could sign with `seeker.enabled=true && seeker.config=null`
  // and the run would 422 at the boundary.
  //
  // Each section is one of:
  //   * unconditional       — always required (the original 5).
  //   * conditional-server  — required ONLY when `predicate(draft)` is true,
  //                           AND the server agrees (i.e. the persist-side
  //                           `gnc_config.py::_GNC_READINESS_SECTIONS` knows
  //                           the field). The persist-side parity gate
  //                           `tools/check_gnc_readiness_parity.py` enforces
  //                           that both lists name the same sections.
  //   * conditional-ui-only — required ONLY when `predicate(draft)` is true,
  //                           but the server NEVER sees this field (because
  //                           `stripNavigationRunWireFields` deletes it on
  //                           the validate POST — autothrottle is the only
  //                           current example). UI-only sections are NOT
  //                           part of the parity gate; they live entirely
  //                           in the client's local fallback.
  //
  // The `gap(draft)` callback returns `true` iff the section is required +
  // not yet satisfied. The display label is rendered by Page 3.7 from
  // `label` so SECTION_LABELS is derived, not hand-maintained.
  //
  // Cross-language parity: every `kind: server` entry below MUST also exist
  // in `py_glue/m13_py/server/gnc_config.py::_GNC_READINESS_SECTIONS` with
  // the same `key`. Enforced by `tools/check_gnc_readiness_parity.py`.
  type SectionKind = "server" | "ui-only";
  interface ReadinessSection {
    key: string;
    label: string;
    kind: SectionKind;
    /** Is the section required given the current draft state? */
    required: (d: typeof draft.value) => boolean;
    /** Is the section a gap (required but unsatisfied)? */
    gap: (d: typeof draft.value) => boolean;
  }

  const GNC_READINESS_SECTIONS: readonly ReadinessSection[] = Object.freeze([
    // The original 5 — always required, server-side parity.
    {
      key: "sensors",
      label: "Sensors",
      kind: "server",
      required: () => true,
      gap: (d) => d.sensors === null,
    },
    {
      key: "navigation",
      label: "Navigation config",
      kind: "server",
      required: () => true,
      gap: (d) => d.navigation === null,
    },
    {
      key: "guidance",
      label: "Guidance per-phase",
      kind: "server",
      required: (d) => d.gncMode !== "fused-reserve",
      gap: (d) => d.gncMode !== "fused-reserve" && d.guidance === null,
    },
    {
      key: "control",
      label: "Control config",
      kind: "server",
      required: (d) => d.gncMode !== "fused-reserve",
      gap: (d) => d.gncMode !== "fused-reserve" && d.control === null,
    },
    {
      key: "allocation",
      label: "Allocation backend",
      kind: "server",
      required: (d) => d.gncMode !== "fused-reserve",
      gap: (d) => d.gncMode !== "fused-reserve" && d.allocation === null,
    },
    {
      key: "discrete_commands",
      label: "Discrete commands",
      kind: "server",
      required: () => true,
      gap: (d) => d.discreteCommands === null,
    },
    // J-ARCH-SEEKER-MOVE — seeker became a Stage 3.3b section. Conditional:
    // disabled (or absent) ⇒ no requirement; enabled ⇒ config MUST be set
    // or the /api/runs validator rejects the combo at submit time.
    {
      key: "seeker",
      label: "Seeker (terminal homing)",
      kind: "server",
      required: (d) => d.seeker?.enabled === true,
      gap: (d) => d.seeker?.enabled === true && d.seeker.config == null,
    },
    // J-ATH — speed-hold autothrottle. UI-ONLY: `autothrottle` is stripped
    // from the validate POST body (`stripNavigationRunWireFields` in
    // `api/gnc.ts`) because the server's `GncConfig` has no autothrottle
    // field; it is consumed only at the run-wire boundary. So this section
    // is NOT mirrored on the Python side — the checklist still surfaces it
    // honestly to the operator (an enabled autothrottle with missing
    // targetMach is a UI configuration gap even though the persist-side
    // validator never sees it).
    {
      key: "autothrottle",
      label: "Autothrottle (cruise Mach-hold)",
      kind: "ui-only",
      required: (d) => d.autothrottle?.enabled === true,
      gap: (d) =>
        d.autothrottle?.enabled === true &&
        !Number.isFinite(d.autothrottle.targetMach),
    },
  ]);

  // ── Server-aware readiness ───────────────────────────────────────────
  // Defensive helper: treat both `null` and `undefined` (e.g. when a mocked
  // `validateGncConfig` resolves with undefined after `vi.restoreAllMocks`)
  // as "no server verdict yet" so the computed falls through to the local
  // section list — never crashes with `Cannot read property 'readiness' of
  // undefined`. Rule #13 / #15 — root-cause fix: the original `v !== null`
  // assumed `lastValidation` was the only writer, but a test fixture can
  // override that contract; the tighter `v != null` is robust against both
  // and matches the type signature `ValidateResult | null`.
  function _hasServerVerdict(v: ValidateResult | null): v is ValidateResult {
    return v != null && typeof v === "object" && v.readiness != null;
  }

  /**
   * Authoritative readiness flag — server's ``is_ready`` if a validation
   * has landed AND every UI-only section is also satisfied; otherwise the
   * local checklist over GNC_READINESS_SECTIONS. Always falls towards
   * "not ready" so a stale local view can never silently unlock a sign-off.
   */
  const isReady = computed(() => {
    const d = draft.value;
    // UI-only sections never appear in the server response, so they are
    // checked locally regardless of which path computed the server verdict.
    const uiOnlyOk = GNC_READINESS_SECTIONS.filter(
      (s) => s.kind === "ui-only",
    ).every((s) => !s.gap(d));
    const v = lastValidation.value;
    if (_hasServerVerdict(v)) return v.valid && v.readiness.isReady && uiOnlyOk;
    // Local fallback — every server + ui-only section must be satisfied.
    return GNC_READINESS_SECTIONS.every((s) => !s.gap(d));
  });

  /** Section names still missing — server's view if available, fused with
   * UI-only sections the server cannot see. */
  const readinessGaps = computed<string[]>(() => {
    const d = draft.value;
    const v = lastValidation.value;
    // UI-only gaps are always computed locally (server never sees them).
    const uiOnly = GNC_READINESS_SECTIONS.filter(
      (s) => s.kind === "ui-only" && s.gap(d),
    ).map((s) => s.key);
    if (_hasServerVerdict(v)) {
      // Server-side gaps from the validation response, plus the ui-only
      // gaps the server cannot evaluate. Avoid duplicates.
      const merged = new Set<string>([...v.readiness.gaps, ...uiOnly]);
      return Array.from(merged);
    }
    // No server response yet → local-only.
    return GNC_READINESS_SECTIONS.filter((s) => s.gap(d)).map((s) => s.key);
  });

  // F-FE-6/7 (Rule #49) — `errorsForSection(section)` removed: a grep proved
  // zero consumers (the per-section error scoping was a Page31/32/35/37
  // affordance; GncReviewCard reads `lastValidation` directly). Re-add when a
  // real caller needs section-scoped errors.

  // ── J-R7.RULE77.2 — Cross-Tab Coherence (Rule #77) self-subscriber ──
  //
  // The GNC store is the LEAF of the vehicle → mission → gnc chain, so no
  // OTHER store reads its state cross-tab today (the registry documents a
  // future "Stage 4 verify reads useGncStore.draft.control.gains" as the
  // event that would add a downstream consumer). The concrete gap this
  // closes is SELF-coherence: two tabs both holding the GNC wizard. When
  // tab B signs / resets / loads a template, tab A must reflect it instead
  // of showing a stale sign banner or a stale stack. Server-side OCC
  // (Rule #71) already protects the DATA — this closes the UI half so the
  // operator is not misled. Mirrors the `useVehicleStore` / `useSimulationScenarioStore`
  // self-subscribers exactly (Rule #23 — same helper, same shape).
  async function _rehydrateFromServer(): Promise<void> {
    const id = serverId.value;
    if (!id) return;
    try {
      const rec = await getGncDraft(id);
      loadServerRecord(rec);
    } catch {
      // Best-effort sync — a network blip leaves the local state alone;
      // the operator's next action (or the next event) retries. Rule #13
      // fail-loud does not apply: the operator is not awaiting this call.
    }
  }

  async function _rehydrateReplacement(): Promise<void> {
    const replacementId = loadServerId();
    if (replacementId === null) {
      _suppressFlush = true;
      draft.value = load();
      _suppressFlush = false;
      serverId.value = null;
      serverVersion.value = null;
      serverState.value = "idle";
      lastSyncedAt.value = null;
      lastError.value = null;
      signedAt.value = null;
      signedHash.value = null;
      return;
    }
    if (replacementId !== serverId.value) {
      serverId.value = replacementId;
      serverVersion.value = null;
      serverState.value = "synced";
      lastSyncedAt.value = null;
      lastError.value = null;
      signedAt.value = null;
      signedHash.value = null;
    }
    await _rehydrateFromServer();
  }

  const unsubscribeCrossTab = subscribeWizardChanges((msg) => {
    // Only react to our OWN store's events (`store: 'gnc'`) from other
    // tabs — vehicle / mission events are handled by their own layouts.
    if (msg.store !== "gnc") return;
    if (msg.kind === "draft-replaced") {
      void _rehydrateReplacement();
    } else if (msg.kind === "signed" || msg.kind === "unsigned") {
      if (msg.recordId !== serverId.value) return;
      void _rehydrateFromServer();
    }
  });
  // Pinia setup stores run inside Vue's `effectScope`; `onScopeDispose`
  // fires when Pinia disposes the store (e.g. `setActivePinia(createPinia())`
  // between tests) so the module-level listener Set does not accumulate
  // stale handlers that touch disposed refs. Same rationale as the sibling
  // stores.
  onScopeDispose(() => {
    unsubscribeCrossTab();
    if (debounceTimer !== null) {
      clearTimeout(debounceTimer);
      debounceTimer = null;
    }
    if (flushTimer !== null) {
      clearTimeout(flushTimer);
      flushTimer = null;
    }
    pendingFlush = false;
    validationEpoch += 1;
  });

  return {
    draft,
    update,
    recordVisit,
    completionRatio,
    signDraftServer,
    applyRecommended,
    isStackFresh,
    seedFromRecommendedIfFresh,
    hydrateLockedRunSource,
    hydrateLockedMissionReference,
    applyTemplate,
    reset,
    forkSignedDraftForEditing,
    ensureCreated,
    rehydrateServerRecord,
    flush,
    serverId,
    serverVersion,
    serverState,
    lastSyncedAt,
    lastError,
    signedAt,
    signedHash,
    authoringLocked,
    setAuthoringLocked,
    isAuthoringLocked,
    isUpstreamSigned,
    upstreamSignedAt,
    validate,
    setValidationContext,
    lastValidation,
    validating,
    validationError,
    isReady,
    readinessGaps,
    // J-STAGE3-CONSISTENCY.G8 — canonical readiness section list. Page 3.7
    // derives SECTION_LABELS from this; a new draft field that needs a
    // checklist row registers itself here, NOT in Page37Review.vue.
    GNC_READINESS_SECTIONS,
  };
});

function load(): GncDraft {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return freshGncDraft();
    return normalizeGncDraftForStore(JSON.parse(raw));
  } catch {
    return freshGncDraft();
  }
}

/**
 * J-SENSOR-PITOT-REMOVAL-MIGRATION (2026-06-03) + J-GNC-SENSOR-DENSIFY
 * (2026-07-01) — normalise a legacy / partial persisted `sensors` spec into
 * the COMPLETE shape the server demands.
 *
 * The GNC `SensorKind` enum at `shared/schemas/enums/gnc.yaml` is the
 * single source of truth (regenerated into TS/Python via
 * `tools/enum_codegen.py`). `pitot` was removed entirely on 2026-05-31
 * (J-SENSOR-PITOT-REMOVAL — see `MOCK_DEBT.yaml`) at the operator's
 * request ("pitot لا اريده نهائيا"). The HARDWARE pitot subsystem
 * (Stage 1.4 components + Stage 6.x calibration + driver/FDIR) is a
 * separate taxonomy and stays untouched.
 *
 * Two failure shapes reach the server-side `SensorsConfig` validator on
 * Page 3.7's auto-validate POST (Rule #14 cross-language schema parity —
 * F10 drift):
 *
 *   EXTRA keys (a pre-shrink draft still carrying `pitot`):
 *     1. `sensors.perPhase[phase]['pitot']`   → "must list every sensor"
 *     2. `sensors.noiseMultipliers['pitot']`  → "must list every sensor"
 *     3. `sensors.pitot` chip slot            → "Extra inputs are not permitted"
 *   MISSING keys (a partial catalog / scenario draft — e.g. Qabthah1's
 *   `noise_multipliers: { imu: 1.0 }`):
 *     4. `noise_multipliers must list every sensor ...; got ['imu']`
 *     5. `per_phase['boost'] must list every sensor ...`
 *
 * `densifySensorSpec` (the single normaliser, Rule #23) fills every missing
 * canonical kind/phase AND drops every non-canonical key, so BOTH shapes
 * self-heal on load. Idempotent — a clean draft round-trips value-identical
 * (Rule #20). Navigation Q/R and control gains are normalised by the sibling
 * persist-wire helpers in `normalizeGncDraftForStore`.
 */
function migrateLegacySensorKinds(draft: GncDraft): void {
  const sensors = draft.sensors as SensorSelectionSpec | null;
  if (sensors === null || sensors === undefined) return;
  draft.sensors = densifySensorSpec(sensors);
}

// J-GNC-SENSOR-MODE-NORMALIZE (2026-06-12) — coerce an unrecognized
// `sensors.mode` on a legacy/stale persisted draft back to a valid
// SensorMode so the Stage-3 realism picker always shows a selection AND
// the run never 422s on `SensorsConfig` (server accepts ideal|library|
// custom only).
//
// Founding incident: an operator's `jihad.gnc.draft.v3` carried
// `mode: "realistic"` — the catalog author's ORIGINAL (invalid) intent
// for Qabthah1's reference suite, since corrected to `library` in the
// YAML. The persisted draft still held the legacy string, so the
// `GncSensorsCard` mode picker highlighted NONE of its three chips
// (`sensors.mode === mode` matched neither), looking broken.
//
// Mapping: the datasheet-backed realism mode is `library` (the catalog
// comment names this explicitly), so legacy `realistic` → `library`
// (preserves the operator's intent + any projected chipRefs). Any OTHER
// unknown string → `ideal` (the safe zero-config default; no chip refs
// required). A valid mode is left untouched (idempotent — a clean draft
// is a byte-identical no-op, Rule #20).
function migrateLegacySensorMode(draft: GncDraft): void {
  const sensors = draft.sensors as
    | (SensorSelectionSpec & Record<string, unknown>)
    | null;
  if (sensors === null) return;
  const mode = sensors.mode as unknown;
  if (mode === "ideal" || mode === "library" || mode === "custom") return;
  sensors.mode = mode === "realistic" ? "library" : "ideal";
}
