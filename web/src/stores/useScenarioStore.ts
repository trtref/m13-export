/**
 * Sandbox Mode — Scenario library store (J-R7.34.8, Wave B).
 *
 * Wraps the ``/api/scenarios`` REST client (`@/api/scenarios`) and owns
 * the in-memory list + lifecycle flags consumed by:
 *
 *   * `ScenarioLibraryView.vue` — grid of cards (one per saved scenario).
 *   * `SaveScenarioDialog.vue`  — name + notes modal launched from the
 *     wizard header and the library "Save current" CTA.
 *   * `VehicleWizardLayout.vue` — header buttons that open the dialog
 *     or jump to the library.
 *
 * Wire contract (Rule #14): every field on `Scenario`, `ScenarioCreate`
 * and `ScenarioUpdate` matches the Python `_AliasModel` camelCase aliases
 * 1:1 — the `@/types/scenario` interfaces were shipped alongside the
 * Python schemas in J-R7.34.7 and a `tools/check_sandbox_schema_parity.py`
 * gate (J-R7.34.10) will keep them aligned. This store therefore performs
 * no field-name translation — it forwards the canonical TS shapes.
 *
 * Nested-draft fidelity (J-R7.59.9, Rule #31 scenario-open path): the
 * server types `vehicle_draft` / `mission_draft` / `gnc_draft` as
 * passthrough `Dict[str, Any]`, so the wizard's exact mixed-case sub-spec
 * fields (`launchSite.lat_deg`, `launchMode.carrier_altitude_m`,
 * `frame.length_m`, …) round-trip verbatim through save → `open()`. Before
 * the fix a strict `_AliasModel` re-cased them to camelCase on GET and the
 * `Object.assign` below silently dropped the operator's pad coordinates
 * (F10 / Rule #14). Do NOT re-introduce a key transform here.
 *
 * Rule #16 (Runtime Reachability): every action below has a confirmed
 * consumer in the UI surface listed above. The `run()` action is a
 * convenience pass-through to the J-R7.34.7 deferred-dispatch endpoint;
 * the full marshall-into-RunRequest path lands with J-R7.34.9 (Compare
 * view). Until then, calling `run()` returns a `deferredTo` marker —
 * the UI surfaces this as an informational toast, never as a silent
 * no-op.
 *
 * Rehydrate model (D7 of SANDBOX_MODE_PLAN.md §4): `open(id)` mutates
 * the existing `useVehicleStore` / `useSimulationScenarioStore` / `useGncStore`
 * drafts in place rather than swapping the Pinia singletons. We
 *
 *   1. call `reset()` on each store so any `signedAt` lock + the
 *      `serverId` cache clear (a scenario load is a fresh wizard run,
 *      not a continuation), then
 *   2. `Object.assign` the persisted draft onto the freshly-reset
 *      `ref<...Draft>` value. Every top-level key in the scenario
 *      payload replaces the matching `freshXDraft()` key wholesale —
 *      this matches the existing `RocketLibraryView::openRocket`
 *      idiom byte-for-byte (`core_cpp` rocket library reuse).
 *
 * Why not `setDraft()`? Each downstream store exposes `update()` only;
 * adding a wholesale `setDraft()` action would mean three sibling PRs
 * before J-R7.34.8 can ship. The `reset()` + `Object.assign` idiom
 * already covers every existing rehydrate site (rocket library, draft
 * import, schema migration) and gives identical reactivity semantics —
 * Vue's deep watchers fire once for the bulk assignment.
 *
 * @req SR-DSN-SCENARIO-UI-007 Rule #14 Rule #16 Rule #22 Rule #23
 */
import { defineStore } from "pinia";
import { computed, ref, watch } from "vue";

import {
  createScenario as apiCreate,
  createScenarioFromCatalog as apiCreateFromCatalog,
  listScenarios as apiList,
  getScenario as apiGet,
  updateScenario as apiUpdate,
  deleteScenario as apiDelete,
  runScenario as apiRun,
  type CancellableRunTransportOptions,
  loadTemplate as apiLoadTemplate,
} from "@/api/scenarios";
import {
  forkVehicle as apiForkVehicle,
  getVehicle as apiGetVehicle,
  type VehicleForkRequest,
  type VehicleRecord,
} from "@/api/vehicles";
import { getSimulationScenario as apiGetMission } from "@/api/simulationScenarios";
import type {
  Scenario,
  ScenarioListEntry,
  ScenarioCreate,
  ScenarioUpdate,
  ScenarioRunResponse,
  ScenarioRunOptions,
  ScenarioKind,
  ScenarioMeta,
  CatalogScenarioMode,
} from "@/types/scenario";

import { useVehicleStore } from "./useVehicleStore";
import { useSimulationScenarioStore } from "./useSimulationScenarioStore";
import { normalizeGncDraftForStore, useGncStore } from "./useGncStore";
import { useSimStore } from "./useSimStore";
import { useWorkspaceStore } from "./useWorkspaceStore";
import { useDependenciesStore } from "./useDependenciesStore";
import { migrateGuidancePerPhaseToProgram } from "@/composers/guidanceProgram";
import { vehicleRecordToDraft } from "@/composers/vehicleRecordToDraft";
import { densifySensorSpec } from "@/types/gnc";
import { DEFAULT_INTEGRATION_FRAME, type SimulationScenarioDraft } from "@/types/simulationScenario";

/**
 * Pinia store id — used in devtools + `setActivePinia` test harness.
 * Bumping the id would orphan in-memory state across HMR reloads.
 */
const STORE_ID = "scenario";

/**
 * localStorage key for the ACTIVE scenario pointer (id + mode + meta).
 *
 * J-CAT-LOCK-PERSIST (2026-06-11) — the wizard drafts persist in their own
 * stores, but the scenario *mode* lived only in memory, so a page refresh
 * reset `currentScenarioMode`/`currentScenarioMeta` to null. That flipped
 * `isWizardLocked` to false and a LOCKED catalog reference's fields wrongly
 * became editable after reload. Persisting the pointer alongside the drafts
 * keeps the read-only lock coherent across refresh (mirrors the per-store
 * draft persistence; bump the version suffix if the shape changes).
 */
const CURRENT_KEY = "jihad.scenario.current.v1";

interface PersistedCurrentScenario {
  id: string | null;
  mode: ScenarioKind | null;
  meta: ScenarioMeta | null;
}

function _loadCurrentScenario(): PersistedCurrentScenario {
  try {
    const raw = localStorage.getItem(CURRENT_KEY);
    if (!raw) return { id: null, mode: null, meta: null };
    const parsed = JSON.parse(raw) as Partial<PersistedCurrentScenario>;
    return {
      id: parsed.id ?? null,
      mode: parsed.mode ?? null,
      meta: parsed.meta ?? null,
    };
  } catch {
    // Corrupt JSON / localStorage unavailable (private mode, SSR) — start fresh.
    return { id: null, mode: null, meta: null };
  }
}

function _persistCurrentScenario(s: PersistedCurrentScenario): void {
  try {
    if (s.id === null && s.mode === null && s.meta === null) {
      localStorage.removeItem(CURRENT_KEY);
    } else {
      localStorage.setItem(CURRENT_KEY, JSON.stringify(s));
    }
  } catch {
    // localStorage unavailable — degrade to in-memory only (Rule #13: no throw
    // on a best-effort cache write).
  }
}

export const useScenarioStore = defineStore(STORE_ID, () => {
  // ── Reactive state ────────────────────────────────────────────────
  /** Latest server-projected list (newest-first, see backend sort). */
  const list = ref<ScenarioListEntry[]>([]);
  /** True while `refresh()` is mid-flight. UI surfaces a spinner. */
  const loading = ref(false);
  /** True while `save()` is mid-flight. UI disables the Save button. */
  const saving = ref(false);
  /** True while the Stage-1 vehicle-variant fork/save is mid-flight. */
  const savingVehicleVariant = ref(false);
  /** True while a catalog mode decision is waiting on the backend. */
  const creatingFromCatalog = ref(false);
  /** Last error message — surfaced by the library banner + dialog. */
  const error = ref<string | null>(null);
  // J-CAT-LOCK-PERSIST — seed from localStorage so a catalog-reference lock
  // (and any active scenario pointer) survives a page refresh, coherent with
  // the wizard drafts that already persist in their sibling stores.
  const _initialCurrent = _loadCurrentScenario();
  /** Active scenario id loaded into the wizard, if any. */
  const currentScenarioId = ref<string | null>(_initialCurrent.id);
  /** Active scenario mode loaded into the wizard, if any. */
  const currentScenarioMode = ref<ScenarioKind | null>(_initialCurrent.mode);
  /** Server-stamped active scenario metadata. */
  const currentScenarioMeta = ref<ScenarioMeta | null>(_initialCurrent.meta);

  // J-CAT-LOCK-PERSIST — mirror every pointer mutation to localStorage. A watch
  // (not manual calls) so ALL paths are covered: rememberScenario, clear, and
  // any direct ref assignment a consumer might do.
  watch(
    [currentScenarioId, currentScenarioMode, currentScenarioMeta],
    ([id, mode, meta]) => {
      _persistCurrentScenario({ id, mode, meta });
    },
    { deep: true, flush: "sync" },
  );

  /** Total scenario count — drives empty-state vs grid rendering. */
  const count = computed(() => list.value.length);

  // ── Actions ───────────────────────────────────────────────────────

  function rememberScenario(scenario: Scenario): void {
    currentScenarioId.value = scenario.id;
    currentScenarioMode.value = scenario.kind ?? "user-saved";
    currentScenarioMeta.value = _toScenarioMeta(scenario);
  }

  function clearCurrentScenario(): void {
    currentScenarioId.value = null;
    currentScenarioMode.value = null;
    currentScenarioMeta.value = null;
  }

  /**
   * J-CAT-DETACH-FORK (2026-07-05) — once a catalog-derived fork becomes a
   * durable VehicleRecord, the catalog is provenance only, not workspace mode.
   * Keep any backend catalog lineage inside the vehicle record/draft, but stop
   * feeding catalog-reference decisions, banners, and locks from the active
   * scenario pointer.
   *
   * This is intentionally local-pointer state: it survives refresh through
   * CURRENT_KEY, avoids inventing a new Scenario.kind outside the registry,
   * and keeps clone-to-edit / banner / stage-return flows anchored on the
   * signed vehicle id instead of the original catalog rocket.
   */
  function bindCurrentScenarioToSignedVehicle(vehicleId: string): void {
    const id = vehicleId.trim();
    if (!id) return;
    if (currentScenarioMeta.value === null) {
      clearCurrentScenario();
      return;
    }

    currentScenarioMode.value = "user-saved";
    currentScenarioMeta.value = {
      ...currentScenarioMeta.value,
      kind: "user-saved",
      sourceRocketId: null,
      sourceVehicleId: id,
      locked: false,
      catalogCompleteness: null,
    };
  }

  /**
   * J-CAT-DETACH-LEGACY (2026-07-05) — old sessions can keep a persisted
   * `catalog-reference` / `catalog-customized` pointer even after the active
   * workspace has become a durable VehicleRecord fork. Once a VehicleRecord
   * owns the workspace, catalog is backend provenance only. Clear the UI mode
   * pointer so banners, locks, and page-level catalog panels cannot reappear
   * from stale localStorage.
   */
  function detachCatalogPointerForVehicleRecord(): boolean {
    const mode = currentScenarioMode.value;
    const meta = currentScenarioMeta.value;
    const pointsAtCatalog =
      mode === "catalog-reference" ||
      mode === "catalog-customized" ||
      meta?.locked === true ||
      meta?.sourceRocketId !== null;
    if (!pointsAtCatalog) return false;
    clearCurrentScenario();
    return true;
  }

  /**
   * J-CAT-RETURN-SIGNED (2026-07-05) — the library/product "Simulate catalog"
   * affordance is also where operators naturally return to a rocket they just
   * forked and signed. If the active signed VehicleRecord is already the
   * durable fork of this catalog rocket, do not create a fresh locked
   * catalog-reference scenario on top of it; re-open the signed vehicle
   * workspace instead.
   */
  function returnToActiveSignedVehicleForCatalog(rocketId: string): boolean {
    const id = rocketId.trim();
    if (!id) return false;
    const vehicle = useVehicleStore();
    // J-CAT-FORK-SOLE-GATE — only re-open the workspace unlocked when the
    // active signed vehicle is an explicit fork of this catalog rocket. A
    // signed-but-not-forked vehicle must fall through to a fresh locked
    // catalog-reference scenario (user rule: no fork ⇒ locked).
    if (
      vehicle.signedAt === null ||
      !vehicle.serverId ||
      !vehicle.isForkWorkspace
    ) {
      return false;
    }

    const candidateRocketIds = new Set(
      [
        currentScenarioMeta.value?.sourceRocketId ?? null,
        vehicle.draft.cloneSource ?? null,
        vehicle.draft.physicsLineage?.kind === "library-clone"
          ? (vehicle.draft.physicsLineage.representativeId ?? null)
          : null,
      ].filter((value): value is string => Boolean(value)),
    );
    if (!candidateRocketIds.has(id)) return false;

    bindCurrentScenarioToSignedVehicle(vehicle.serverId);
    return true;
  }

  async function applyScenarioToWizard(scenario: Scenario): Promise<void> {
    const vehicle = useVehicleStore();
    const mission = useSimulationScenarioStore();
    const gnc = useGncStore();
    const sim = useSimStore();
    // Resolve the signed dependencies before mutating any live store. A 404 or
    // network error must leave the current workspace intact, not half-reset
    // with only one side of the authority chain loaded.
    const [sourceVehicle, sourceMission] = await Promise.all([
      scenario.sourceVehicleId
        ? apiGetVehicle(scenario.sourceVehicleId)
        : Promise.resolve(null),
      scenario.sourceMissionId
        ? apiGetMission(scenario.sourceMissionId)
        : Promise.resolve(null),
    ]);
    if (
      sourceVehicle &&
      (sourceVehicle.signedAt === null || sourceVehicle.signedHash === null)
    ) {
      throw new Error(
        `Scenario source vehicle ${sourceVehicle.id} is no longer signed`,
      );
    }
    if (
      sourceMission &&
      (sourceMission.signedAt === null || sourceMission.signedHash === null)
    ) {
      throw new Error(
        `Scenario source mission ${sourceMission.id} is no longer signed`,
      );
    }
    if (
      sourceMission &&
      sourceVehicle &&
      sourceMission.draft.vehicleId !== sourceVehicle.id
    ) {
      throw new Error(
        `Scenario source mission ${sourceMission.id} is pinned to ${sourceMission.draft.vehicleId ?? "no vehicle"}, not ${sourceVehicle.id}`,
      );
    }
    // Reset siblings first so any prior signed/locked state clears.
    vehicle.reset();
    mission.reset();
    gnc.reset();
    // Rehydrate in place: Vehicle uses the canonical record adapter so legacy
    // catalog-reference payloads recover `physicsLineage`; Mission/GNC stay
    // raw to preserve nested mixed-case scenario fields.
    //
    // J-CAT-SIGN-422 (2026-06-11) — the backend stamps `catalogScenarioMode`
    // onto a catalog scenario's vehicleDraft as a UI-only marker
    // (`catalog_scenarios.py::_vehicle_draft`). It is NOT a `VehicleDraft`
    // field, so leaking it into `vehicle.draft` makes the sign-gate
    // `POST /api/vehicles` reject with 422 ("catalogScenarioMode: Extra inputs
    // are not permitted") — the operator could open the catalog vehicle but
    // never sign it. Drop the marker before merging (the scenario context is
    // tracked separately via `rememberScenario` below).
    const vehicleDraft = vehicleRecordToDraft(
      scenario.vehicleDraft as unknown as Record<string, unknown>,
    ) as unknown as Record<string, unknown>;
    delete vehicleDraft.catalogScenarioMode;
    if (sourceVehicle) {
      // A scenario carrying a signed identity must restore the canonical
      // record, including signedAt/serverId/version. Restoring only its draft
      // copy made the dependency chain look unsigned after reopen and caused
      // later runs to lose run_snapshot.vehicle_id.
      vehicle.loadFromServer(sourceVehicle);
    } else {
      Object.assign(vehicle.draft, vehicleDraft);
    }
    // J-CAT-SIGN-422 (2026-06-11) — same class for the MISSION draft. The
    // catalog projection (`catalog_scenarios.py::_mission_draft`) stamps several
    // NON-SimulationScenarioDraft markers (sourceRocketId / catalogScenarioMode /
    // catalogCompleteness / recommendedMissionStatus / missionArchetype /
    // recommendedMissionAcceptance / targetRelative). SimulationScenarioDraft is
    // `extra="forbid"`, so leaking them makes `POST /api/simulationScenarios` 422 the
    // moment the operator enters Stage 2. None is read from `mission.draft` by
    // a wizard component (targetRelative is consumed only by the backend run
    // builder reading the SCENARIO record; the rest are scenario-level or
    // unused) — so stripping here is display-safe.
    const missionDraft = {
      ...(scenario.missionDraft as unknown as Record<string, unknown>),
    };
    // J-CAT-GEODETIC-SEED-DATUM — the catalog projection carries a
    // display-only geodetic point derived from the legacy relative NED triple.
    // At long range, converting that NED point onto WGS84 includes Earth
    // curvature, so its geodetic altitude can be greater than the authored
    // target altitude (BL5T1: ~28.7 km tangent-plane altitude while the target
    // is 1.767 km BELOW a 1.807 km-MSL launch site, i.e. 40 m MSL).
    // `StationaryTargetSpec.alt_m` is an operator MSL field with a 20 km
    // envelope; feeding the display seed's curvature-derived value into that
    // typed draft caused the mission PATCH/solve boundary to reject with 422.
    // Preserve the seed's lat/lon for the map, but convert the authored
    // launch-relative altitude into operator MSL altitude. The stored scenario
    // still retains `targetRelative` and the backend run builder remains the
    // runtime authority, so this is a datum/provenance correction—not a clamp
    // and not a relaxed validation bound.
    const relativeTarget = (
      scenario.missionDraft as unknown as Record<string, unknown>
    ).targetRelative as Record<string, unknown> | undefined;
    const seedTarget = missionDraft.target as
      | Record<string, unknown>
      | undefined;
    const relativeAltitude = Number(
      relativeTarget?.altitude_m ?? relativeTarget?.altitudeM,
    );
    const seedAltitude = Number(seedTarget?.alt_m ?? seedTarget?.altM);
    const launchSite = missionDraft.launchSite as
      | Record<string, unknown>
      | undefined;
    const launchAltitudeMsl = Number(launchSite?.alt_m ?? launchSite?.altM);
    const targetAltitudeMsl = launchAltitudeMsl + relativeAltitude;
    if (
      seedTarget?.type === "stationary" &&
      Number.isFinite(seedAltitude) &&
      seedAltitude > 20_000 &&
      Number.isFinite(relativeAltitude) &&
      Number.isFinite(launchAltitudeMsl) &&
      targetAltitudeMsl >= -500 &&
      targetAltitudeMsl <= 20_000
    ) {
      missionDraft.target = {
        ...seedTarget,
        alt_m: targetAltitudeMsl,
      };
    }
    for (const k of [
      "sourceRocketId",
      "catalogScenarioMode",
      "catalogCompleteness",
      "recommendedMissionStatus",
      "missionArchetype",
      "recommendedMissionAcceptance",
      "targetRelative",
    ]) {
      delete missionDraft[k];
    }
    // Scenario payloads intentionally do not derive this policy from rocket
    // catalog data. A missing/null editable snapshot receives the system ECEF
    // default here, so opening it cannot inherit flat_ned from the previously
    // active mission store.
    missionDraft.integrationFrame =
      (missionDraft.integrationFrame as SimulationScenarioDraft["integrationFrame"]) ??
      DEFAULT_INTEGRATION_FRAME;
    if (sourceMission) {
      mission.loadFromServer(sourceMission);
    } else {
      // Rule #115 — scenario payloads are server-persisted draft snapshots,
      // so they are a hydration boundary even though their nested casing is
      // already the TypeScript store shape. Route through the owning store:
      // it preserves passthrough casing while reconciling every
      // discriminator-dependent payload before the snapshot is observable.
      mission.hydrateDraft(missionDraft as Partial<SimulationScenarioDraft>);
    }
    // Rehydrate the cross-stage authority DAG from the same canonical signed
    // records. Store identity alone is insufficient: the router and stage
    // cards consult this DAG, so leaving it stale redirected a reopened signed
    // scenario back to Stage 1 even while both pages showed “Signed”.
    const deps = useDependenciesStore();
    if (sourceVehicle?.signedHash) {
      deps.commitArtifact("vehicle", sourceVehicle.signedHash);
      deps.signArtifact(
        "vehicle",
        sourceVehicle.signedBy ?? "server-signed-record",
        sourceVehicle.signedHash,
      );
    }
    if (sourceMission?.signedHash) {
      deps.commitArtifact("mission", sourceMission.signedHash);
      deps.signArtifact(
        "mission",
        sourceMission.signedBy ?? "server-signed-record",
        sourceMission.signedHash,
      );
    }
    Object.assign(gnc.draft, normalizeGncDraftForStore(scenario.gncDraft));
    // J-GNC-SENSOR-DENSIFY (2026-07-01) — a catalog `reference_scenario.sensors`
    // (or a Scenario saved before this fix) can carry a PARTIAL sensor spec —
    // e.g. Qabthah1 authored only `noise_multipliers: { imu: 1.0 }`. Unlike
    // `useGncStore.load()`, this loader never ran the sensor migration, so the
    // partial reached `gnc.draft.sensors` and every Live-Lab run POST 422'd
    // ("noise_multipliers must list every sensor ...; got ['imu']"). Funnel it
    // through the same densifier the persisted-draft path uses (Rule #23) so
    // the store never holds a partial spec and the wire is complete by
    // construction (Rule #15). Idempotent on an already-complete spec.
    if (gnc.draft.sensors) {
      gnc.draft.sensors = densifySensorSpec(gnc.draft.sensors);
    }
    // J-GNC-FP §13.1 — a saved scenario's gncDraft may still carry the legacy
    // boost/coast/terminal `guidance.perPhase`. The buckets are no longer a
    // run path (the server 422s `guidance_per_phase`), so migrate them
    // EXPLICITLY into an authored `guidance.program` and drop the stale field
    // — never silently loaded, never silently dropped (plan §13.1 / acceptance
    // #14). An already-authored program wins; the buckets are then discarded.
    migrateGuidancePerPhaseToProgram(gnc.draft);
    if (scenario.simDraft) {
      sim.update(_simDraftRestoreShape(scenario.simDraft));
    }
    rememberScenario(scenario);
    // J-WORKSPACE-LIFECYCLE FIX — re-anchor the dirty baseline to the
    // just-loaded content. Loading a scenario / template / catalog reference
    // is a NEW clean starting point, not unsaved authoring work: without this,
    // `useWorkspaceStore.isDirty` stayed true the instant the drafts were
    // filled (baseline still pointed at the blank workspace), so merely
    // OPENING a rocket and returning to the library popped the "Unsaved
    // changes" guard — and it survived a refresh because the drafts persist to
    // localStorage while the baseline did not. Mirrors the save/discard
    // re-anchor the `captureBaseline` docblock already promised for "open".
    useWorkspaceStore().captureBaseline();
  }

  /**
   * Refresh the list from `GET /api/scenarios`. Idempotent — call on
   * mount + after every mutation so the UI reflects the server SoT.
   *
   * Errors populate `error` and re-throw so the caller (typically a
   * library mount handler) can decide between toast vs inline banner.
   */
  async function refresh(): Promise<void> {
    loading.value = true;
    error.value = null;
    try {
      list.value = await apiList();
    } catch (err) {
      error.value = errorMessage(err);
      throw err;
    } finally {
      loading.value = false;
    }
  }

  /**
   * Save the current Stage 1/2/3 drafts as a named scenario.
   *
   * Reads the three sibling Pinia stores INSIDE the action (not at
   * setup time) so the call resolves with whatever the operator has
   * authored at click time — even if the wizard mutated the drafts
   * between mount and submit.
   *
   * `notes` defaults to an empty string when the caller omits it; the
   * server `_AliasModel` rejects `null` but accepts `""` so we forward
   * the trimmed value verbatim.
   */
  async function save(name: string, notes: string = ""): Promise<Scenario> {
    saving.value = true;
    error.value = null;
    try {
      const vehicle = useVehicleStore();
      const mission = useSimulationScenarioStore();
      const gnc = useGncStore();
      const sim = useSimStore();
      const body: ScenarioCreate = {
        name: name.trim(),
        notes: notes.trim(),
        sourceVehicleId: vehicle.signedAt !== null ? vehicle.serverId : null,
        sourceMissionId: mission.signedAt !== null ? mission.serverId : null,
        vehicleDraft: vehicle.draft,
        missionDraft: mission.draft,
        gncDraft: gnc.draft,
        // J-R7.34.SIM-DRAFT-PERSIST — Stage 4 authoring round-trip
        // ("Finding #4" closure, Rule #41 quantity handoff). Snapshot
        // the simDraft via _snapshotSimDraft so verdict (run-specific)
        // does not bleed into the saved scenario. The Compare /
        // Replay consumer reads `config` + `runOverrides` and
        // ignores `verdict` / `charts` / `map` / `cinema`.
        simDraft: _snapshotSimDraft(sim.draft),
      };
      const created = await apiCreate(body);
      // Optimistic local append — the next `refresh()` overwrites with
      // the server-sorted projection. Newest-first preserved by spread.
      list.value = [_toListEntry(created), ...list.value];
      rememberScenario(created);
      return created;
    } catch (err) {
      error.value = errorMessage(err);
      throw err;
    } finally {
      saving.value = false;
    }
  }

  /**
   * J-WORKSPACE-LIFECYCLE — "Save current workspace" used by the leave-guard
   * dialog. Update-or-create in ONE place so the marshalling (incl. the
   * `_snapshotSimDraft` Rule #36 projection) is not duplicated:
   *
   *   * Bound to an EDITABLE existing scenario (`currentScenarioId`, not a
   *     locked catalog reference) → PUT-update that record in place, so
   *     re-saving an opened scenario does not spawn a duplicate library card.
   *   * Otherwise (fresh authoring, or a locked/catalog source that must not be
   *     mutated) → create a NEW named scenario via `save()`; the caller passes
   *     the operator-entered name.
   */
  async function saveCurrent(name?: string): Promise<Scenario> {
    const editableExisting =
      currentScenarioId.value !== null &&
      currentScenarioMode.value !== "catalog-reference" &&
      currentScenarioMeta.value?.locked !== true;

    if (editableExisting) {
      saving.value = true;
      error.value = null;
      try {
        const vehicle = useVehicleStore();
        const mission = useSimulationScenarioStore();
        const gnc = useGncStore();
        const sim = useSimStore();
        const trimmed = name?.trim();
        const patch: ScenarioUpdate = {
          ...(trimmed ? { name: trimmed } : {}),
          sourceVehicleId: vehicle.signedAt !== null ? vehicle.serverId : null,
          sourceMissionId: mission.signedAt !== null ? mission.serverId : null,
          vehicleDraft: vehicle.draft,
          missionDraft: mission.draft,
          gncDraft: gnc.draft,
          simDraft: _snapshotSimDraft(sim.draft),
        };
        const updated = await apiUpdate(
          currentScenarioId.value as string,
          patch,
        );
        const idx = list.value.findIndex((s) => s.id === updated.id);
        const entry = _toListEntry(updated);
        if (idx >= 0) {
          const next = [...list.value];
          next[idx] = entry;
          list.value = next;
        } else {
          list.value = [entry, ...list.value];
        }
        rememberScenario(updated);
        return updated;
      } catch (err) {
        error.value = errorMessage(err);
        throw err;
      } finally {
        saving.value = false;
      }
    }

    return await save((name?.trim() || _defaultScenarioName()).slice(0, 128));
  }

  /**
   * J-CAT-SCEN.9 — Save physical Stage-1 edits as a VehicleRecord variant.
   *
   * Scenario save and vehicle-variant save are intentionally different
   * endpoints. A catalog-customized scenario is a run setup; a changed
   * frame/mass/stage/aero/etc. is a new vehicle artifact with lineage.
   * This action sends the live vehicle draft through `/api/vehicles/fork`
   * and strips provenance fields from `draftPatch` so the backend remains
   * the single source of truth for `source` / `cloneSource` / timestamps.
   *
   * J-CAT-FORK-COMMIT (2026-07-03) — Catalog-committed editable fork.
   * Forking OUT of a LOCKED catalog reference must not depend on whatever
   * happens to sit in the mission / GNC stores (pre-fix that retention was
   * an accident of store lifetime, untested and path-dependent — a fork
   * reached from the library card carried a PREVIOUS rocket's mission/GNC
   * drafts). The locked-reference path now re-seeds ALL THREE drafts from
   * the server catalog projection via the existing `customize` scenario
   * mode (`POST /api/scenarios/from-catalog` → editable projection),
   * THEN forks the VehicleRecord for lineage. After the VehicleRecord exists,
   * the active scenario pointer is cleared: the operator is editing an
   * independent vehicle, not a catalog mode. Already-editable drafts
   * (catalog-customized / library-clone / signed-vehicle sources) keep the
   * operator's edits — no re-seed.
   *
   * J-CAT-SIGNED-LINEAGE (2026-07-05) — once the fork itself is signed,
   * clone-to-edit must fork from the signed VehicleRecord, not from the
   * original catalog rocket. A signed draft may still carry
   * `currentScenarioMeta.sourceRocketId` for provenance, but lineage source
   * priority is now `signed vehicle > scenario sourceVehicleId > catalog
   * rocket`. Otherwise the operator returns from Mission to a frozen vehicle
   * that still behaves like a catalog-mode source (Rule #89/#103).
   */
  async function saveVehicleVariant(name: string): Promise<VehicleRecord> {
    const trimmed = name.trim();
    if (trimmed.length === 0) {
      throw new Error("Vehicle variant name is required");
    }

    savingVehicleVariant.value = true;
    error.value = null;
    try {
      const vehicle = useVehicleStore();
      const signedVehicleId =
        vehicle.signedAt !== null && vehicle.serverId ? vehicle.serverId : null;
      const sourceVehicleId =
        signedVehicleId ?? currentScenarioMeta.value?.sourceVehicleId ?? null;
      const sourceRocketId =
        signedVehicleId !== null
          ? null
          : (currentScenarioMeta.value?.sourceRocketId ??
            // J-CLONESOURCE-OPT-OUT: scenario provenance fallback — pre-existing semantics preserved
            vehicle.draft.cloneSource ??
            null);

      // J-CAT-FORK-COMMIT — locked catalog reference → catalog-committed
      // editable fork: the mission + GNC + sim drafts are re-seeded from
      // the SERVER catalog projection (recommended_mission /
      // recommended_gnc), by contract instead of by store-retention luck.
      const isLockedCatalogReference =
        signedVehicleId === null &&
        (currentScenarioMode.value === "catalog-reference" ||
          currentScenarioMeta.value?.locked === true);
      let customizedForFork: Scenario | null = null;
      let forkDraft = vehicle.draft;
      if (isLockedCatalogReference && sourceRocketId) {
        const customized = await apiCreateFromCatalog(
          sourceRocketId,
          "customize",
          trimmed,
        );
        customizedForFork = customized;
        forkDraft = vehicleRecordToDraft(
          customized.vehicleDraft as unknown as Record<string, unknown>,
        );
        list.value = [_toListEntry(customized), ...list.value];
      }

      let request: VehicleForkRequest;
      if (sourceRocketId) {
        request = {
          sourceType: "catalog-rocket",
          rocketId: sourceRocketId,
          name: trimmed,
          // A locked catalog reference cannot contain operator vehicle edits:
          // its server projection is display state, not an authoring patch.
          // Sending that full projection used to make two independent
          // catalog adapters (scenario projection and vehicle seed) compete,
          // so harmless preview/default differences became physical
          // overrides after signing. Let /api/vehicles/fork own the catalog
          // seed; editable paths below still send the operator's real patch.
          draftPatch: customizedForFork ? {} : _vehicleVariantPatch(forkDraft),
        };
      } else if (sourceVehicleId) {
        request = {
          sourceType: "signed-vehicle",
          vehicleId: sourceVehicleId,
          name: trimmed,
          draftPatch: _vehicleVariantPatch(vehicle.draft),
        };
      } else {
        throw new Error(
          "Vehicle variant save requires a catalog rocket or signed vehicle source",
        );
      }

      const record = await apiForkVehicle(request);
      // Apply the catalog-committed sibling drafts only AFTER the fork exists,
      // then load the fork identity in the same synchronous turn.  Pre-fix we
      // applied the unlocked `customize` scenario before awaiting /fork; the
      // VehicleWizardLayout watcher saw `serverId=null` and launched a normal
      // create concurrently.  Its late response could overwrite the fork id,
      // causing Review/Sign to seal the wrong VehicleRecord (Rule #89).
      if (customizedForFork) await applyScenarioToWizard(customizedForFork);
      vehicle.loadFromServer(record);
      // J-CAT-DETACH-FORK — after a successful fork, catalog provenance lives
      // in the VehicleRecord (`variantOfRocketId` / `cloneSource`) only. The
      // active workspace is no longer a catalog scenario, so no catalog banner,
      // gap list, or read-only lock may survive the fork.
      clearCurrentScenario();
      // J-WORKSPACE-LIFECYCLE FIX — the freshly-forked vehicle is the new
      // clean starting point; re-anchor so a later return-to-library does not
      // mis-fire the "Unsaved changes" guard on un-edited fork content.
      useWorkspaceStore().captureBaseline();
      return record;
    } catch (err) {
      const message = errorMessage(err);
      error.value = message;
      throw new Error(message);
    } finally {
      savingVehicleVariant.value = false;
    }
  }

  /**
   * Open a scenario into the wizard: reset every Stage store, then
   * bulk-assign the scenario's drafts onto the fresh refs.
   *
   * Behaviour rationale (see module docstring):
   *
   *   * `reset()` clears the signed-draft lock + the server id so the
   *     incoming scenario starts a fresh backend record on the next
   *     `ensureCreated()`. Without this, a signed vehicle blocks the
   *     `Object.assign` patch silently (Rule #13).
   *   * `Object.assign(store.draft, scenario.xxxDraft)` replaces every
   *     top-level key with the scenario's payload. Vue's deep watcher
   *     fires once, debounces a flush, and persists to localStorage —
   *     bit-exact with `RocketLibraryView.openRocket`.
   *
   * Returns the full scenario in case the caller needs the meta
   * (e.g. to update the page title with `scenario.name`).
   */
  async function open(id: string): Promise<Scenario> {
    error.value = null;
    try {
      const scenario = await apiGet(id);
      await applyScenarioToWizard(scenario);
      return scenario;
    } catch (err) {
      error.value = errorMessage(err);
      throw err;
    }
  }

  /**
   * J-NCS.B2 (2026-06-05) — load a pre-built template into the wizard.
   *
   * Template entry points call this to instantiate the J-NCS.B1
   * scenario in one click instead of authoring ~30 wizard pages by
   * hand. Same rehydrate idiom as
   * `open()` (reset every Stage store + Object.assign the drafts) but:
   *
   *   * Calls `POST /api/scenarios/templates/{id}` (factory endpoint)
   *     instead of `GET /api/scenarios/{id}` (lookup endpoint).
   *   * The returned Scenario carries `kind: "template"` so the
   *     certification reviewer sees explicitly that the operator
   *     accepted a vetted baseline (Rule #82 spirit preservation —
   *     `visitedPages` stays empty, the eventual sign call will need
   *     `acknowledgePartial=true` + the audit row will carry
   *     `auto_visited_via=<template_id>` once B3 lands).
   *   * The instantiated scenario is added to `list` so it appears in
   *     the Scenario Library immediately (operator can re-open / edit
   *     / duplicate it like any other saved scenario).
   *
   * Rule #70 workflow atomicity NOTE: the underlying `useVehicleStore`
   * / `useSimulationScenarioStore` / `useGncStore` `reset()` calls clear any
   * pending PATCH state before the Object.assign. Callers should gate
   * this action while another save/load flow is in flight.
   *
   * Rule #13 fail-loud — unknown template id propagates the underlying
   * 404 (with the available list in the error envelope) so the wizard
   * can render an actionable toast.
   *
   * Returns the full scenario so the caller can update the page title
   * or navigate to the next stage.
   */
  async function loadTemplate(templateId: string): Promise<Scenario> {
    error.value = null;
    try {
      const scenario = await apiLoadTemplate(templateId);
      await applyScenarioToWizard(scenario);
      // Append to the list so the new instance is browseable in the
      // Scenario Library. The B1 template factory already POSTed the
      // instance to `_SCENARIOS` server-side, but our local cache needs
      // to mirror that (otherwise the next `refresh()` would be the only
      // way to see it).
      list.value = [_toListEntry(scenario), ...list.value];
      return scenario;
    } catch (err) {
      error.value = errorMessage(err);
      throw err;
    }
  }

  /**
   * J-CAT-SCEN.7 — enter catalog scenario mode through the backend.
   *
   * The UI chooses only `{rocketId, mode, optional name}`. The backend
   * builds/stamps the Scenario (`kind`, `sourceRocketId`, `locked`,
   * `catalogCompleteness`, drafts), persists it, and returns the record.
   * We rehydrate the wizard only after that response lands; no component
   * is allowed to manufacture catalog mode locally.
   */
  async function createFromCatalog(
    rocketId: string,
    mode: CatalogScenarioMode,
    name?: string,
  ): Promise<Scenario> {
    creatingFromCatalog.value = true;
    error.value = null;
    try {
      const scenario = await apiCreateFromCatalog(rocketId, mode, name);
      await applyScenarioToWizard(scenario);
      list.value = [_toListEntry(scenario), ...list.value];
      return scenario;
    } catch (err) {
      error.value = errorMessage(err);
      throw err;
    } finally {
      creatingFromCatalog.value = false;
    }
  }

  /**
   * Duplicate an existing scenario. The server stamps a new UUID; we
   * append `" (copy)"` to the name so the operator can distinguish
   * the new card immediately. The three drafts are deep-copied via
   * `JSON.parse(JSON.stringify(...))` so a later edit on the copy
   * never bleeds back to the source.
   */
  async function duplicate(id: string): Promise<Scenario> {
    error.value = null;
    try {
      const src = await apiGet(id);
      const body: ScenarioCreate = {
        name: `${src.name} (copy)`.trim(),
        notes: src.notes,
        sourceVehicleId: src.sourceVehicleId ?? null,
        sourceMissionId: src.sourceMissionId ?? null,
        // Defensive deep-copy: scenarios held in-memory on the server
        // are shared references in some test fixtures — cloning here
        // prevents any aliasing surprise on the duplicate path.
        vehicleDraft: _deepClone(src.vehicleDraft),
        missionDraft: _deepClone(src.missionDraft),
        gncDraft: _deepClone(src.gncDraft),
        // J-R7.34.SIM-DRAFT-PERSIST — deep-clone the optional Stage-4
        // draft on duplicate so the copy holds an independent object
        // tree (mirrors the pattern for the other 3 drafts above). A
        // missing / null simDraft round-trips as null verbatim.
        simDraft: src.simDraft ? _deepClone(src.simDraft) : src.simDraft,
      };
      const copy = await apiCreate(body);
      list.value = [_toListEntry(copy), ...list.value];
      return copy;
    } catch (err) {
      error.value = errorMessage(err);
      throw err;
    }
  }

  /**
   * Hard-delete a scenario. UI calls this only after an explicit
   * confirm prompt — there is no undo (`MOCK_DEBT::scenario-storage-
   * in-memory` notes a future trash-bin enhancement).
   */
  async function remove(id: string): Promise<void> {
    error.value = null;
    try {
      await apiDelete(id);
      list.value = list.value.filter((s) => s.id !== id);
      if (currentScenarioId.value === id) clearCurrentScenario();
    } catch (err) {
      error.value = errorMessage(err);
      throw err;
    }
  }

  /**
   * Hard-delete every scenario currently present in the local list.
   *
   * The backend only exposes per-scenario DELETE, so this action snapshots the
   * visible ids and fans out those deletes as one operator-level action. It
   * removes successfully-deleted ids from the local list even if one request
   * fails, then throws a compact error so the UI can toast the partial failure.
   */
  async function removeAll(): Promise<number> {
    error.value = null;
    const ids = list.value.map((s) => s.id);
    if (ids.length === 0) return 0;

    const results = await Promise.allSettled(ids.map((id) => apiDelete(id)));
    const deletedIds = ids.filter(
      (_, idx) => results[idx].status === "fulfilled",
    );
    if (deletedIds.length > 0) {
      const deleted = new Set(deletedIds);
      list.value = list.value.filter((s) => !deleted.has(s.id));
      if (currentScenarioId.value && deleted.has(currentScenarioId.value)) {
        clearCurrentScenario();
      }
    }

    const failed = results.length - deletedIds.length;
    if (failed > 0) {
      const message = `Failed to delete ${failed} of ${ids.length} scenarios`;
      error.value = message;
      throw new Error(message);
    }
    return deletedIds.length;
  }

  /**
   * Patch any subset of `{name, notes, vehicleDraft, missionDraft,
   * gncDraft}` server-side and refresh the local list entry.
   *
   * Empty `patch` is intentionally accepted as a "touch" (bumps
   * `updatedAt` on the server without changing semantic content) so
   * the library list can be re-ordered by activity. See backend
   * `update_scenario` docstring.
   */
  async function update(id: string, patch: ScenarioUpdate): Promise<Scenario> {
    error.value = null;
    try {
      const updated = await apiUpdate(id, patch);
      const idx = list.value.findIndex((s) => s.id === id);
      const entry = _toListEntry(updated);
      if (idx >= 0) {
        const next = [...list.value];
        next[idx] = entry;
        list.value = next;
      } else {
        list.value = [entry, ...list.value];
      }
      return updated;
    } catch (err) {
      error.value = errorMessage(err);
      throw err;
    }
  }

  /**
   * Dispatch a saved scenario through backend scenario replay.
   *
   * The backend owns Scenario → RunRequest composition, calls the same
   * run service used by `/api/runs`, and returns `runId` plus the full
   * `runResponse` for Compare/Replay consumers. Callers should still
   * treat transport failures as fail-loud errors (Rule #13).
   */
  async function run(
    id: string,
    options: ScenarioRunOptions = {},
    transport?: CancellableRunTransportOptions,
  ): Promise<ScenarioRunResponse> {
    error.value = null;
    try {
      return transport === undefined
        ? await apiRun(id, options)
        : await apiRun(id, options, transport);
    } catch (err) {
      error.value = errorMessage(err);
      throw err;
    }
  }

  return {
    // state
    list,
    loading,
    saving,
    savingVehicleVariant,
    creatingFromCatalog,
    error,
    currentScenarioId,
    currentScenarioMode,
    currentScenarioMeta,
    // computed
    count,
    // actions
    refresh,
    save,
    saveCurrent, // J-WORKSPACE-LIFECYCLE — update-or-create for the leave guard
    saveVehicleVariant,
    bindCurrentScenarioToSignedVehicle,
    detachCatalogPointerForVehicleRecord,
    open,
    loadTemplate, // J-NCS.B2 — pre-built template entry point
    createFromCatalog,
    clearCurrentScenario,
    duplicate,
    remove,
    removeAll,
    update,
    run,
    returnToActiveSignedVehicleForCatalog,
  };
});

// ─────────────────────────────────────────────────────────────────────
// Helpers (module-private, file-local)
// ─────────────────────────────────────────────────────────────────────

/**
 * Project a full `Scenario` into the lighter `ScenarioListEntry` shape
 * that the library cards consume. Mirrors the server's `_to_list_entry`
 * in `py_glue/m13_py/server/scenarios.py` byte-for-byte so the
 * optimistic local append after `save()` / `duplicate()` looks
 * identical to the next `refresh()` reload.
 *
 * Fallback chain for `vehicleName`:
 *   cloneSource → name → '<scratch>'
 *
 * `family` and `missionClass` round-trip the canonical taxonomy values
 * if present; the server treats them as best-effort strings so any
 * downstream filter is robust to nulls.
 */
/**
 * J-WORKSPACE-LIFECYCLE — default name for a never-saved workspace when the
 * operator saves via the leave guard without typing one. Prefers the authored
 * vehicle name, then its catalog clone source, then a neutral fallback — never
 * fabricates a misleading label (Rule #36).
 */
function _defaultScenarioName(): string {
  try {
    const v = useVehicleStore().draft as {
      name?: string | null;
      cloneSource?: string | null;
    };
    // J-CLONESOURCE-OPT-OUT: scenario default-name composer — operator's library pick is part of the display name
    const base = (v.name ?? v.cloneSource ?? "").trim();
    return base || "Untitled workspace";
  } catch {
    return "Untitled workspace";
  }
}

function _toListEntry(s: Scenario): ScenarioListEntry {
  const v = s.vehicleDraft as { cloneSource?: string | null; name?: string };
  const m = s.missionDraft as { missionType?: string | null };
  // J-CLONESOURCE-OPT-OUT: scenario default-name composer — operator's library pick is part of the display name
  const cloneSource = (v.cloneSource ?? "").trim();
  const draftName = (v.name ?? "").trim();
  const vehicleName = cloneSource || draftName || "<scratch>";
  return {
    ..._toScenarioMeta(s),
    vehicleName,
    family: (v as { family?: string | null }).family ?? null,
    missionClass: m.missionType ?? null,
  };
}

function _toScenarioMeta(s: Scenario): ScenarioMeta {
  return {
    id: s.id,
    name: s.name,
    notes: s.notes,
    createdAt: s.createdAt,
    updatedAt: s.updatedAt,
    lastRunId: s.lastRunId,
    kind: s.kind,
    sourceRocketId: s.sourceRocketId ?? null,
    sourceVehicleId: s.sourceVehicleId ?? null,
    sourceMissionId: s.sourceMissionId ?? null,
    parentScenarioId: s.parentScenarioId ?? null,
    locked: s.locked,
    catalogCompleteness: s.catalogCompleteness ?? null,
  };
}

/**
 * Structured deep-clone. Used on the duplicate path so the copy holds
 * an independent object tree — later edits on the copy must not bleed
 * back to the source via shared references.
 *
 * `structuredClone` would be slightly faster but `JSON.parse(JSON.
 * stringify(...))` is portable across every TS target the project
 * compiles for (jsdom in vitest, the Vite browser bundle, Node 18+).
 * The drafts are pure data (no functions, no Dates, no `undefined` in
 * required slots) so the JSON round-trip is lossless.
 */
function _deepClone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

/**
 * J-CAT-SCEN.9 — physical variant payload sanitizer.
 *
 * `/api/vehicles/fork` accepts physical draft fields as `draftPatch`, but
 * rejects lineage/server-owned fields. Strip them in the UI as a first
 * guard; the backend still enforces the same rule, so this is not a trust
 * boundary. The request carries `rocketId` / `vehicleId` separately.
 */
function _vehicleVariantPatch(
  live: import("@/types/vehicle").VehicleDraft,
): Partial<import("@/types/vehicle").VehicleDraft> {
  const patch = _deepClone(live) as unknown as Record<string, unknown>;
  delete patch.source;
  // J-CLONESOURCE-OPT-OUT: WRITE: deletes the field from a patch — write path, not a read
  delete patch.cloneSource;
  delete patch.physicsLineage;
  delete patch.createdAt;
  delete patch.lastEditedAt;
  return patch as Partial<import("@/types/vehicle").VehicleDraft>;
}

/**
 * J-R7.34.SIM-DRAFT-PERSIST — Snapshot the simDraft for scenario save.
 *
 * The full simDraft carries 3 categories of state:
 *   (1) RE-RUNNABLE SPEC — `config` (preset / integrator / dt_s /
 *       end_time_s / monteCarloCount / seed / injectNoise /
 *       mcDispersions) + `runOverrides` (gLoadMax / successRadiusM /
 *       successTofS / strictPhysicsCheck). These DEFINE the next run
 *       and MUST round-trip into the saved scenario so Replay / Compare
 *       produce the same trajectory the operator authored.
 *   (2) PAST-RUN STATE — `verdict` (KPIs + status + sidecars from the
 *       LAST run). This is OUTPUT of the run, not input — saving it
 *       would create a Rule #36 output-provenance lie (the moment the
 *       operator re-runs the scenario, the saved verdict would no
 *       longer correspond to the live KPIs).
 *   (3) VISUAL-MODE STATE — `charts` / `map` / `cinema`. These are UI
 *       view state (current scrubber time, camera target, etc.), local
 *       to the operator's current navigation. They have no operational
 *       meaning when a different operator opens the scenario tomorrow.
 *   (4) AUDIT TIMESTAMPS — `createdAt` / `lastEditedAt`. These belong
 *       to the live draft lifecycle, NOT the scenario record (the
 *       scenario has its own server-stamped createdAt / updatedAt).
 *
 * This snapshot keeps category (1) verbatim + drops (2)/(3)/(4) so the
 * saved scenario is an honest re-runnable spec, not a snapshot of one
 * operator's screen state. Deep-clones so a later edit on the live
 * draft does not retroactively mutate the saved scenario via shared
 * references.
 *
 * @req SR-DSN-SCENARIO-PERSIST-006 Rule #36 Rule #41 Rule #20
 */
function _snapshotSimDraft(
  live: import("@/types/sim").SimDraft,
): import("@/types/sim").SimDraft {
  return {
    config: live.config ? _deepClone(live.config) : null,
    runOverrides: live.runOverrides ? _deepClone(live.runOverrides) : null,
    // Always cleared on save (Rule #36 + Rule #41 — see helper docstring).
    verdict: null,
    charts: null,
    map: null,
    cinema: null,
    // Timestamps belong to the live draft, NOT the saved scenario.
    createdAt: null,
    lastEditedAt: null,
  };
}

/**
 * J-R7.34.SIM-DRAFT-PERSIST — Shape the simDraft for scenario open.
 *
 * Mirror of `_snapshotSimDraft` on the inbound path: when restoring a
 * scenario into the wizard, we apply the saved `config` + `runOverrides`
 * but EXPLICITLY clear `verdict` / `charts` / `map` / `cinema` so the
 * re-opened wizard does not lie that "this scenario produced these
 * KPIs" before the operator hits Run again.
 *
 * Deep-cloned so a later edit in the wizard does not retroactively
 * mutate the saved scenario (the in-memory store could otherwise
 * alias).
 *
 * @req SR-DSN-SCENARIO-PERSIST-006 Rule #36 Rule #41 Rule #20
 */
function _simDraftRestoreShape(
  saved: import("@/types/sim").SimDraft,
): Partial<import("@/types/sim").SimDraft> {
  return {
    config: saved.config ? _deepClone(saved.config) : null,
    runOverrides: saved.runOverrides ? _deepClone(saved.runOverrides) : null,
    verdict: null,
    charts: null,
    map: null,
    cinema: null,
    lastEditedAt: new Date().toISOString(),
  };
}

/**
 * Extract a human-readable message from an axios error / generic
 * Error / unknown thrown value. Mirrors the helper in
 * `useSimulationScenarioStore.ts` so the library's banner copy matches the
 * wizard-side toast copy whenever the same backend rejection fires.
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
      // FastAPI 422 envelope — surface the first field error.
      const first = detail[0] as { loc?: unknown[]; msg?: string };
      const loc = Array.isArray(first.loc)
        ? first.loc.filter((x) => x !== "body" && x !== "__root__").join(".")
        : "";
      const msg = typeof first.msg === "string" ? first.msg : "";
      return loc ? `${loc}: ${msg}` : msg || "request failed";
    }
    if (detail && typeof detail === "object") {
      const structured = detail as {
        message?: unknown;
        reason?: unknown;
        id?: unknown;
      };
      const message =
        typeof structured.message === "string" ? structured.message : "";
      const reason =
        typeof structured.reason === "string" ? structured.reason : "";
      const id = typeof structured.id === "string" ? structured.id : "";
      if (message && reason) return `${message}: ${reason}`;
      if (message) return message;
      if (reason && id) return `${reason}: ${id}`;
      if (reason) return reason;
    }
    if (typeof ax.message === "string") return ax.message;
  }
  return String(e);
}
