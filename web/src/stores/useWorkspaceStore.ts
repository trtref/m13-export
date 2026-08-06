/**
 * Workspace lifecycle — explicit save / discard model (J-WORKSPACE-LIFECYCLE).
 *
 * The wizard drafts (`useVehicleStore` / `useSimulationScenarioStore` / `useGncStore` /
 * `useSimStore`) persist to localStorage so a page refresh never loses work.
 * That safety net previously had a cost the operator flagged: opening the app
 * silently rehydrated a PRIOR session — signatures and all — with no way to
 * tell the system "I want to start fresh." There was also no save-or-discard
 * prompt when returning to the library, so authored-but-unsaved work was
 * neither persisted to the database nor cleared.
 *
 * This store adds the missing lifecycle WITHOUT removing the crash-safety net
 * (the operator chose "session safety net" over "pure ephemeral"):
 *
 *   * `isDirty` — a content fingerprint compares the live drafts against the
 *     last SAVED baseline (the database scenario, or blank). No per-mutation
 *     instrumentation: it diffs the serialized authoring content, so it is
 *     correct no matter how a draft changed (and an edit-then-undo is clean).
 *   * `captureBaseline()` — re-anchors "clean" after a save / open / discard.
 *     The baseline is persisted so the dirty verdict survives a refresh.
 *   * `discardWorkspace()` — resets every wizard store + clears the persisted
 *     drafts, so the NEXT entry starts genuinely fresh.
 *   * leave-guard state (`promptOpen` / `pendingRoute`) — the router guard in
 *     `router/index.ts` fills these when the operator navigates back to the
 *     library with unsaved work; `WorkspaceLeaveDialog.vue` renders the
 *     Save / Discard / Keep-editing choice.
 *
 * The actual database write lives in `useScenarioStore.saveCurrent()` (one
 * marshalling path, Rule #15); this store only owns the dirty signal + the
 * navigation lifecycle so the concern stays single (Rule #22).
 *
 * @req SR-DSN-SCENARIO-UI-007 Rule #13 Rule #15 Rule #22 Rule #36
 */
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import type { RouteLocationRaw } from "vue-router";

import { densifySensorSpec, type SensorSelectionSpec } from "@/types/gnc";

import { useVehicleStore } from "./useVehicleStore";
import { useSimulationScenarioStore } from "./useSimulationScenarioStore";
import { useGncStore } from "./useGncStore";
import { useSimStore } from "./useSimStore";
import { useScenarioStore } from "./useScenarioStore";

/** Persisted baseline fingerprint — survives refresh so the dirty verdict is
 *  coherent across reloads (mirrors the per-store draft persistence).
 *
 *  J-WORKSPACE-BASELINE-MIGRATION-AWARE (v3) — v2 stored ONLY the fingerprint.
 *  When draft loaders later canonicalised localStorage payloads (notably
 *  J-GNC-SENSOR-DENSIFY on 2026-07-01), the live drafts changed shape while the
 *  saved baseline stayed in the pre-migration shape. The library guard then
 *  read a system-authored migration as operator-authored work.
 *
 *  v3 stores a small envelope with a normalisation version. Legacy v2
 *  fingerprints are migrated through the same canonicalisation before compare,
 *  so automatic data repair reads clean while real operator edits still differ.
 */
const BASELINE_KEY = "jihad.workspace.baseline.v3";
const LEGACY_BASELINE_KEYS = ["jihad.workspace.baseline.v2"] as const;
const BASELINE_SCHEMA_VERSION = 3;
const BASELINE_NORMALIZATION_VERSION = "2026-07-01.gnc-sensor-densify";

interface WorkspaceBaselineEnvelope {
  schemaVersion: typeof BASELINE_SCHEMA_VERSION;
  normalizationVersion: string;
  fingerprint: string;
}

/** Auxiliary wizard-store persistence keys NOT owned by the 4 core drafts.
 *  `discardWorkspace()` clears these directly so a later reload of stage 5–8
 *  starts blank too (the core 4 are cleared by their `reset()`). */
const AUX_DRAFT_KEYS = [
  "jihad.validate.draft.v1",
  "jihad.verify.draft.v1",
  "jihad.burn.draft.v1",
  "jihad.deps.v1",
  "jihad.deps.v2",
] as const;

/** Keys excluded from the content fingerprint: audit timestamps mutate without
 *  a semantic edit, so including them would report spurious "unsaved". */
const VOLATILE_KEYS = new Set(["createdAt", "lastEditedAt", "updatedAt"]);

/**
 * Deterministic, key-sorted serialization with volatile keys stripped. Two
 * structurally-equal drafts hash identically regardless of key insertion order
 * (Object.assign on the scenario-open path can reorder keys).
 */
function stableStringify(value: unknown): string {
  if (value === null || typeof value !== "object") {
    return JSON.stringify(value) ?? "null";
  }
  if (Array.isArray(value)) {
    return "[" + value.map(stableStringify).join(",") + "]";
  }
  const obj = value as Record<string, unknown>;
  const keys = Object.keys(obj)
    .filter((k) => !VOLATILE_KEYS.has(k))
    .sort();
  return (
    "{" +
    keys
      .map((k) => JSON.stringify(k) + ":" + stableStringify(obj[k]))
      .join(",") +
    "}"
  );
}

/**
 * Fingerprint of the authored content across the 4 wizard stores. The sim
 * draft contributes ONLY `config` + `runOverrides` (the re-runnable spec);
 * `verdict` / `charts` / `map` / `cinema` are run OUTPUT or view state, so a
 * run or a camera move must not read as an unsaved authoring change (Rule #36).
 */
function workspaceFingerprint(): string {
  const sim = useSimStore().draft as {
    config?: unknown;
    runOverrides?: unknown;
  };
  return stableStringify({
    vehicle: useVehicleStore().draft,
    mission: useSimulationScenarioStore().draft,
    gnc: useGncStore().draft,
    sim: { config: sim.config ?? null, runOverrides: sim.runOverrides ?? null },
  });
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function isBaselineEnvelope(
  value: unknown,
): value is WorkspaceBaselineEnvelope {
  return (
    isRecord(value) &&
    value.schemaVersion === BASELINE_SCHEMA_VERSION &&
    typeof value.normalizationVersion === "string" &&
    typeof value.fingerprint === "string"
  );
}

function normalizeLegacySensorBaseline(
  sensors: Record<string, unknown>,
): SensorSelectionSpec {
  const next = { ...sensors } as SensorSelectionSpec & Record<string, unknown>;
  const mode = next.mode as unknown;
  if (mode !== "ideal" && mode !== "library" && mode !== "custom") {
    next.mode = mode === "realistic" ? "library" : "ideal";
  }
  return densifySensorSpec(next);
}

function normalizeLegacyBaselinePayload(value: unknown): unknown {
  if (!isRecord(value)) return value;
  const workspace = { ...value };
  if (isRecord(workspace.gnc)) {
    const gnc = { ...workspace.gnc };
    if (isRecord(gnc.sensors)) {
      gnc.sensors = normalizeLegacySensorBaseline(gnc.sensors);
    }
    workspace.gnc = gnc;
  }
  return workspace;
}

function migrateBaselineFingerprint(fingerprint: string): string | null {
  try {
    return stableStringify(
      normalizeLegacyBaselinePayload(JSON.parse(fingerprint)),
    );
  } catch {
    return null;
  }
}

function removeLegacyBaselines(): void {
  for (const key of LEGACY_BASELINE_KEYS) {
    try {
      localStorage.removeItem(key);
    } catch {
      /* best-effort cleanup */
    }
  }
}

function loadBaseline(): string {
  try {
    const raw = localStorage.getItem(BASELINE_KEY);
    if (raw !== null) {
      const parsed = JSON.parse(raw) as unknown;
      if (isBaselineEnvelope(parsed)) {
        if (parsed.normalizationVersion === BASELINE_NORMALIZATION_VERSION) {
          return parsed.fingerprint;
        }
        const migrated = migrateBaselineFingerprint(parsed.fingerprint);
        if (migrated !== null) {
          persistBaseline(migrated);
          return migrated;
        }
      }
    }
    for (const key of LEGACY_BASELINE_KEYS) {
      const legacyRaw = localStorage.getItem(key);
      if (legacyRaw === null) continue;
      const migrated = migrateBaselineFingerprint(legacyRaw);
      if (migrated !== null) {
        persistBaseline(migrated);
        return migrated;
      }
    }
  } catch {
    /* localStorage unavailable (private mode / SSR) — seed below. */
  }
  return ""; // sentinel: unseeded (a real fingerprint always starts with '{').
}

function persistBaseline(fingerprint: string): void {
  try {
    const envelope: WorkspaceBaselineEnvelope = {
      schemaVersion: BASELINE_SCHEMA_VERSION,
      normalizationVersion: BASELINE_NORMALIZATION_VERSION,
      fingerprint,
    };
    localStorage.setItem(BASELINE_KEY, JSON.stringify(envelope));
    removeLegacyBaselines();
  } catch {
    /* best-effort cache write — degrade to in-memory only (Rule #13). */
  }
}

export const useWorkspaceStore = defineStore("workspace", () => {
  // ── Dirty signal ──────────────────────────────────────────────────
  const _baseline = ref<string>(loadBaseline());
  const liveFingerprint = computed(() => workspaceFingerprint());

  // First-ever run: anchor the baseline to the current state so a fresh/empty
  // (or just-rehydrated) workspace reads clean; subsequent edits flip dirty.
  if (_baseline.value === "") {
    _baseline.value = liveFingerprint.value;
    persistBaseline(_baseline.value);
  }

  /** True when the live authoring content differs from the last saved point. */
  const isDirty = computed(() => _baseline.value !== liveFingerprint.value);

  /** Re-anchor "clean" — call after a successful save, open, or discard. */
  function captureBaseline(): void {
    _baseline.value = liveFingerprint.value;
    persistBaseline(_baseline.value);
  }

  // ── Discard ───────────────────────────────────────────────────────
  /** Reset every wizard store + clear the persisted drafts → genuine fresh
   *  start on the next entry. The scenario pointer is cleared too so the new
   *  session is not still associated with the prior saved record. */
  function discardWorkspace(): void {
    useVehicleStore().reset();
    useSimulationScenarioStore().reset();
    useGncStore().reset();
    useSimStore().reset();
    useScenarioStore().clearCurrentScenario();
    for (const k of AUX_DRAFT_KEYS) {
      try {
        localStorage.removeItem(k);
      } catch {
        /* ignore — best-effort clear */
      }
    }
    captureBaseline(); // now anchored to the blank state.
  }

  // ── Leave guard (filled by the router guard, read by the dialog) ──
  const promptOpen = ref(false);
  const pendingRoute = ref<RouteLocationRaw | null>(null);
  const _bypassOnce = ref(false);

  /** Router guard: there is unsaved work and the operator is heading to the
   *  library — stash the destination and open the prompt instead. */
  function requestLeave(to: RouteLocationRaw): void {
    pendingRoute.value = to;
    promptOpen.value = true;
  }

  /** "Keep editing" — dismiss without navigating. */
  function cancelLeave(): void {
    promptOpen.value = false;
    pendingRoute.value = null;
  }

  /** Pop the stashed destination and close the prompt (the dialog then
   *  navigates to it after a save/discard). */
  function takePendingRoute(): RouteLocationRaw | null {
    const to = pendingRoute.value;
    promptOpen.value = false;
    pendingRoute.value = null;
    return to;
  }

  /** Arm a one-shot bypass so the re-issued navigation (post save/discard)
   *  is not re-intercepted by the guard. */
  function bypassNextLeave(): void {
    _bypassOnce.value = true;
  }

  /** Guard reads + consumes the one-shot bypass. */
  function consumeBypass(): boolean {
    if (_bypassOnce.value) {
      _bypassOnce.value = false;
      return true;
    }
    return false;
  }

  return {
    // dirty
    isDirty,
    captureBaseline,
    // discard
    discardWorkspace,
    // leave guard
    promptOpen,
    pendingRoute,
    requestLeave,
    cancelLeave,
    takePendingRoute,
    bypassNextLeave,
    consumeBypass,
  };
});
