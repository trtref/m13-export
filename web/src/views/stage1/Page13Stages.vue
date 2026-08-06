<script setup lang="ts">
/**
 * Stage 1.3 — Stages (DESIGN_VISION §3.1).
 *
 * One card per propulsion stage. Each card captures propulsion, geometry,
 * physical topology and optional separation hardware. Logical timing is GNC.
 *
 * The first stage is the booster; further stages are sustainers. The list is
 * driven by `useVehicleStore.draft.stages` and persisted automatically.
 */
import { computed, inject, type Ref } from "vue";
import { Plus, Trash2, ArrowUp, ArrowDown, Info, Lock } from "lucide-vue-next";
import WizardPageHeader from "@/components/wizard/WizardPageHeader.vue";
import { t } from "@/i18n/useI18n";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import PropulsionComposerPane from "@/components/wizard/PropulsionComposerPane.vue";
import CatalogDataStatusPanel from "@/views/stage1/CatalogDataStatusPanel.vue";
import type { CatalogCsvStatus } from "@/api/rockets";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useToastStore } from "@/stores/useToastStore";
import { deepClone } from "@/lib/deepClone";
import type {
  CanardGeomSpec,
  FinConfig,
  FinLocation,
  StabilizationMode,
  StageRole,
  StageSeparationMode,
  SeparationDeviceSpec,
  StageSpec,
} from "@/types/vehicle";
// J-R7.7.5.14 — Shared canonical fresh-stage factory. Removes the
// page-local duplicate so the "+ Add stage" path and the
// `setMissionClass` reconciliation path are bit-identical.
import { makeFreshStage, WIZARD_PAGES } from "@/types/vehicle";

// Vehicle owns physical stage topology. Logical separation predicates,
// sequencing, and next-stage ignition offsets are authored in GNC.
//
// @req SR-DSN-MULTISTAGE-UI-V3-001
// J-R7.31.25 (2026-05-25) — Role hint copy updated for honesty.
//
// Pre-fix the dropdown showed 8 enum values with hints that implied
// each role had a distinct physics regime in the simulator. The
// Page 1.3 Rule #31 deep-inspection audit (Finding G2) found that
// none of the 8 actually branched the C++ physics — the field
// dead-ended at `StagePreset.role` (Python dataclass string) and
// never reached the C++ runtime at all.
//
// J-R7.31.25 wired the role to C++ as storage-only metadata (it
// surfaces in telemetry + audit + post-flight analysis), and added
// two server-side warnings in `_warnings.py::collect_stage_role_warnings`:
//   (a) `rule-16-g2-coherence` — role=coast/spacer with propellant>0
//   (b) `rule-16-g2-payload-bus` — payload_bus RCS regime not implemented
// Both fire as `warn` severity and surface in the Stage 4 banner.
//
// The hint copy below reflects the honest scope: declarative metadata
// today, with explicit footnotes on the cases where the operator's
// declared intent cannot yet be honoured by the runtime physics.
const STAGE_ROLES = computed<
  ReadonlyArray<{
    value: StageRole;
    label: string;
    hint: string;
  }>
>(() => [
  {
    value: "boost",
    label: t("stagesBody.roleBoost"),
    hint: t("stagesBody.roleBoostHint"),
  },
  {
    value: "sustain",
    label: t("stagesBody.roleSustain"),
    hint: t("stagesBody.roleSustainHint"),
  },
  {
    value: "cruise",
    label: t("stagesBody.roleCruise"),
    hint: t("stagesBody.roleCruiseHint"),
  },
  {
    value: "terminal",
    label: t("stagesBody.roleTerminal"),
    hint: t("stagesBody.roleTerminalHint"),
  },
  {
    value: "coast",
    label: t("stagesBody.roleCoast"),
    hint: t("stagesBody.roleCoastHint"),
  },
  {
    value: "payload_bus",
    label: t("stagesBody.rolePayloadBus"),
    hint: t("stagesBody.rolePayloadBusHint"),
  },
  {
    value: "spacer",
    label: t("stagesBody.roleSpacer"),
    hint: t("stagesBody.roleSpacerHint"),
  },
  {
    value: "kick_motor",
    label: t("stagesBody.roleKick"),
    hint: t("stagesBody.roleKickHint"),
  },
]);

const SEPARATION_MODES = computed<
  ReadonlyArray<{
    value: StageSeparationMode;
    label: string;
    hint: string;
    mock_debt: string | null;
  }>
>(() => [
  {
    value: "cold",
    label: t("stagesBody.sepCold"),
    hint: t("stagesBody.sepColdHint"),
    mock_debt: null,
  },
  {
    value: "hot",
    label: t("stagesBody.sepHot"),
    hint: t("stagesBody.sepHotHint"),
    mock_debt: null,
  },
  {
    value: "fairing",
    label: t("stagesBody.sepFairing"),
    hint: t("stagesBody.sepFairingHint"),
    mock_debt: "fairing-mass-only-event",
  },
  {
    value: "mirv",
    label: t("stagesBody.sepMirv"),
    hint: t("stagesBody.sepMirvHint"),
    mock_debt: "mirv-payload-bus-runtime",
  },
  {
    value: "parallel",
    label: t("stagesBody.sepParallel"),
    hint: t("stagesBody.sepParallelHint"),
    mock_debt: "strap-on-parallel-separation",
  },
]);

// GAPS §5.1 — Default canard dimensions seeded the first time the
// operator picks `canard` / `both` on a stage. Mirrors the legacy
// 40-60 % heuristic from `draftToSpec.ts` so the initial form values
// match what the wizard used to produce silently.
function freshCanardGeom(
  diameterM: number,
  bodyLengthM: number,
): CanardGeomSpec {
  const refD = diameterM > 0 ? diameterM : 0.155;
  const refL = bodyLengthM > 0 ? bodyLengthM : 1.5;
  const rootChord = Math.min(refL * 0.1, refD * 2.0);
  return {
    root_chord_m: rootChord,
    tip_chord_m: rootChord * 0.6,
    span_m: refD * 0.6,
    sweep_deg: 25,
    thickness_m: refD * 0.025,
    position_from_tail_m: refL * 0.85,
  };
}

const vehicle = useVehicleStore();
const toast = useToastStore();
const isSigned = inject<Ref<boolean>>(
  "wizardSigned",
  computed(() => false),
);
const readOnlyCopyPrefix = computed(() =>
  vehicle.signedAt !== null ? "signedReadOnly" : "readOnly",
);

// J-R7.RULE94.BLANK Phase C (2026-06-07) — Operator-explicit stage
// creation, NOT silent default seeding.
//
// Pre-fix a `watchEffect` silently inserted `[makeFreshStage(1)]`
// the first time the page mounted on a blank wizard. That violated
// the operator's literal request ("لا اريد ان تظهر اي بيانات
// افتراضية نهائيا") because `makeFreshStage(1)` carries motor +
// fin defaults (HTPB / 4 fins / tail location / …) the operator
// never authored. New contract:
//   * `stages.length === 0` ⇒ template renders the empty state
//     (see the `<div v-else>` at the bottom of <template>).
//   * The empty state offers an explicit "Add first stage" button
//     that calls `addFirstStage()` below — same factory the
//     existing `addStage()` uses (Rule #23) but explicit operator
//     intent.
//   * `canContinue` already required `stages.length > 0` so the
//     wizard-footer Continue button stays blocked in the empty
//     state with no extra logic.
function addFirstStage(): void {
  if (isSigned.value) return;
  if (vehicle.draft.stages.length > 0) return; // idempotent
  vehicle.update({ stages: [makeFreshStage(1)] });
}

const stages = computed(() => vehicle.draft.stages);
const canContinue = computed(() => stages.value.length > 0);

interface SharedFinSetSummary {
  id: string;
  configurations: Array<{ name: string; location: FinLocation }>;
}

// A repeated id means continuity of one physical hardware set across flight
// configurations. The location is intentionally allowed to change because it
// is relative to the active vehicle reference after separation.
const sharedFinSets = computed<SharedFinSetSummary[]>(() => {
  const groups = new Map<
    string,
    Array<{ name: string; location: FinLocation }>
  >();
  for (const stage of stages.value) {
    const id = stage.finSetId?.trim();
    if (!id) continue;
    const entries = groups.get(id) ?? [];
    entries.push({ name: stage.name, location: stage.finLocation });
    groups.set(id, entries);
  }
  return [...groups.entries()]
    .filter(([, configurations]) => configurations.length >= 2)
    .map(([id, configurations]) => ({ id, configurations }));
});

// True when a shared fin set flies DIFFERENT locations across configurations
// (e.g. Canard on the booster → Tail on the warhead). The UI surfaces that
// transition because each configuration must carry its own signed Cnd/Cmd
// table; location itself never performs an extra control-sign transform.
const hasFinLocationTransition = computed<boolean>(() =>
  sharedFinSets.value.some(
    (group) => new Set(group.configurations.map((c) => c.location)).size >= 2,
  ),
);

function finLocationDisplay(location: FinLocation): string {
  if (location === "canard") return t("stagesBody.finLocCanard");
  if (location === "both") return t("stagesBody.finLocBoth");
  return t("stagesBody.finLocTail");
}

function setFinSetId(idx: number, rawValue: string): void {
  const normalized = rawValue
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/^[^a-z]+/, "")
    .slice(0, 64);
  patchStage(idx, { finSetId: normalized || null });
}
// J-R7.11.14 Phase F.14 — Advanced staging UI block is gated on
// multi-stage drafts so single-stage rockets render bit-exact.
const multistage = computed(() => stages.value.length >= 2);

function reindex(list: StageSpec[]): StageSpec[] {
  return list.map((s, i) => ({ ...s, index: i + 1 }));
}

// J-R7.7.5.21 + J-R7.7.5.22 — Rule #16 (Runtime Reachability) closure.
//
// **Catalog path (J-R7.7.5.21, 2026-05-21 day):** when the operator
// clones a multi-stage rocket from the Library (`cloneSource` set),
// the server resolves the preset id → `RocketPreset.stages` list
// → `_mass_properties` (iterates every stage) → `_build_propulsion`
// (concatenates per-stage thrust curves with cumulative offsets)
// → `Simulator::step` (advances `current_stage_idx` via the
// `MassPropertiesModel::check_separation` hook). Separation timing and
// logical conditions are intentionally absent from Vehicle authoring;
// the signed GNC discrete-command policy is the sole authority.
//
// **Wizard path (J-R7.7.5.22, 2026-05-21 evening):** when the
// operator builds a 2+ stage rocket on a BLANK draft (no
// `cloneSource`), `useSimStore.buildStagesOverride()` serialises
// the Page 1.3 composer authoring into
// `RunRequest.stages_override`. The server's
// `_apply_stage_overrides` rebuilds `preset.stages` from that
// payload (heuristics fill inertia + CG), and the rest of the
// pipeline above runs unchanged. `test_run_endpoint_stages_override
// _wizard_multi_stage` locks the wire-level path.
//
// `MULTI_STAGE_ORPHAN` is kept (now `false`) so the next contributor
// adding a UI feature ahead of its backend can re-arm the guard with
// a single edit instead of re-deriving the F12 fault class from
// scratch. See `docs/system/UI_RUNTIME_REACH.yaml` for the registry.
//
// @req SR-DSN-TAXONOMY-002 SR-DSN-MULTISTAGE-WIRE-002
// Rule #16 inaugural closure + wizard closure
const MULTI_STAGE_ORPHAN = false;
const canAddStage = computed(
  () => !MULTI_STAGE_ORPHAN && vehicle.draft.missionClass === "multi-stage",
);
// J-R7.31.30 (2026-05-25) — Honest scope for canRemoveStage.
//
// The disable rule is "you cannot remove if the stage count would
// drop below the mission class minimum". The minimums:
//
//   single-stage → 1 stage (cannot remove; the only stage is required)
//   two-stage    → 2 stages (cannot remove; both stages are required)
//   multi-stage  → 3 stages ("multi-stage" means 3+ per the canonical
//                  vehicle_taxonomy.yaml; Page 1.1 surfaces this)
//
// Pre-fix the computed returned `false` for two-stage UNCONDITIONALLY,
// even when the operator had transiently created 3 stages (by
// switching to multi-stage, adding, then switching back to two-stage
// without removing — J-R7.31.22 toast-undo keeps the count at 3 in
// that flow). The Trash button was permanently disabled in two-stage
// regardless of stage count — operator had to navigate to Page 1.1,
// confirm a destructive drop, then come back. The new logic allows
// removal when `stages.length > target_count` for ANY mission class:
// the floor is the canonical minimum, not the mission-class label.
//
// `removeStageDisabledReason(idx)` provides the per-button tooltip
// explaining the floor. The two arguments are needed because the
// idx-0 booster has a SECOND constraint: it cannot be removed even
// when above the floor (booster is the launch stage by definition).
const MISSION_CLASS_STAGE_FLOOR: Record<string, number> = {
  "single-stage": 1,
  "two-stage": 2,
  "multi-stage": 3,
};

const canRemoveStage = computed(() => {
  const mc = vehicle.draft.missionClass;
  if (!mc) return false;
  const floor = MISSION_CLASS_STAGE_FLOOR[mc] ?? 1;
  return stages.value.length > floor;
});

function removeStageDisabledReason(_idx: number): string | undefined {
  if (canRemoveStage.value) return undefined;
  const mc = vehicle.draft.missionClass;
  if (!mc) {
    return t("stagesBody.removeNoMissionClass");
  }
  const floor = MISSION_CLASS_STAGE_FLOOR[mc] ?? 1;
  const floorLabel =
    floor === 1
      ? t("stagesBody.floorOne")
      : t("stagesBody.floorN", { n: floor });
  return t("stagesBody.removeFloor", {
    mc,
    floor: floorLabel,
    count: stages.value.length,
  });
}

// J-R7.31.28 — Honest title attribute for the Add stage button.
//
// The tooltip surfaces the actual reason the button is disabled,
// mirroring the banner copy below the button. Pre-fix the title said
// "Backend wiring WIP" regardless of the actual gate (mission class).
// The two-branch logic mirrors the v-if/v-else in the banner so the
// title + banner stay in lockstep.
const addStageDisabledReason = computed<string | undefined>(() => {
  if (canAddStage.value) return undefined;
  if (MULTI_STAGE_ORPHAN) {
    return t("stagesBody.addOrphan");
  }
  return t("stagesBody.addNeedsMultistage");
});

function addStage() {
  if (isSigned.value) return;
  if (!canAddStage.value) {
    // eslint-disable-next-line no-console
    console.warn(
      `[Page13Stages] addStage blocked by Rule #16 — backend wiring ` +
        `not yet in place. See MOCK_DEBT.yaml + UI_RUNTIME_REACH.yaml.`,
    );
    return;
  }
  const next = stages.value.length + 1;
  vehicle.update({ stages: [...stages.value, makeFreshStage(next)] });
}

function removeStage(idx: number) {
  if (isSigned.value) return;
  if (stages.value.length <= 1) return;
  const list = [...stages.value];
  list.splice(idx, 1);
  vehicle.update({ stages: reindex(list) });
}

function moveStage(idx: number, dir: -1 | 1) {
  if (isSigned.value) return;
  const target = idx + dir;
  if (target < 0 || target >= stages.value.length) return;
  const list = [...stages.value];
  [list[idx], list[target]] = [list[target], list[idx]];
  vehicle.update({ stages: reindex(list) });
}

function patchStage(idx: number, patch: Partial<StageSpec>) {
  if (isSigned.value) return;
  const list = stages.value.map((s, i) => (i === idx ? { ...s, ...patch } : s));
  vehicle.update({ stages: list });
}

function defaultSeparationDevice(stage: StageSpec): SeparationDeviceSpec {
  return {
    enabled: true,
    thrusterCount: 4,
    forcePerThrusterN: 2500,
    durationS: 0.04,
    axialCantDeg: 0,
    ringStationFromNoseM: stage.length_m ?? vehicle.draft.frame?.length_m ?? 1,
    ringRadiusM: (vehicle.draft.frame?.diameter_m ?? 0.2) / 2,
    clockingOffsetDeg: 45,
  };
}

function toggleSeparationDevice(idx: number, enabled: boolean): void {
  const stage = stages.value[idx];
  if (!stage) return;
  patchStage(idx, {
    separationDevice: stage.separationDevice
      ? { ...stage.separationDevice, enabled }
      : { ...defaultSeparationDevice(stage), enabled },
  });
}

function setSeparationDeviceNumber(
  idx: number,
  key: keyof Omit<SeparationDeviceSpec, "enabled">,
  event: Event,
): void {
  const stage = stages.value[idx];
  if (!stage) return;
  const value = Number((event.target as HTMLInputElement).value);
  if (!Number.isFinite(value)) return;
  patchStage(idx, {
    separationDevice: {
      ...(stage.separationDevice ?? defaultSeparationDevice(stage)),
      [key]: value,
    },
  });
}

function separationThrusterMarkers(device: SeparationDeviceSpec) {
  return Array.from(
    { length: Math.min(32, Math.max(1, device.thrusterCount)) },
    (_, i) => {
      const angle =
        ((device.clockingOffsetDeg + (360 * i) / device.thrusterCount) *
          Math.PI) /
        180;
      return { x: 50 + 34 * Math.cos(angle), y: 50 + 34 * Math.sin(angle) };
    },
  );
}

function separationRingX(stage: StageSpec): number {
  const device = stage.separationDevice;
  if (!device) return 205;
  const lengthM =
    stage.length_m ??
    vehicle.draft.frame?.length_m ??
    device.ringStationFromNoseM;
  const fraction = Math.min(
    1,
    Math.max(0, device.ringStationFromNoseM / Math.max(lengthM, 1e-6)),
  );
  return 22 + fraction * 183;
}

function separationDeviceSource(idx: number): "catalog" | "custom" | "default" {
  const current = stages.value[idx]?.separationDevice ?? null;
  const baseline = vehicle.baseline?.stages?.[idx]?.separationDevice ?? null;
  if (vehicle.draft.physicsLineage?.kind === "library-clone") {
    return JSON.stringify(current) === JSON.stringify(baseline)
      ? "catalog"
      : "custom";
  }
  return current == null ? "default" : "custom";
}

// J-R7.31.30 (2026-05-25) — setRole side-effect surfacing.
//
// Pre-fix, picking role=coast or role=spacer silently REWROTE the
// stage's propulsion blob (kind→'coast', propellant_mass_kg→0,
// dropping the operator's authored thrust curve / Isp / burn time).
// The side-effect happened on a different "tab" of the page (the
// dropdown in Advanced staging mutated data the PropulsionComposerPane
// owns visually) with no confirmation and no toast — the operator's
// authored solid/liquid/hybrid spec vanished and they had to re-enter
// every field if they changed their mind.
//
// J-R7.31.30 mirrors the J-R7.31.22 pattern (Page 1.1 mission-class
// drop): snapshot the pre-mutation propulsion, apply the change
// IMMEDIATELY (no block — Rule #34 §1 forbids confirm dialogs), then
// push a 12 s warning toast carrying an "↺ Undo" action. The Undo
// restores both fields (role + propulsion) atomically via a
// structuredClone of the snapshot so future mutations can't leak.
//
// The toast fires ONLY when the side-effect actually mutates data
// — picking role=coast on a stage already at kind='coast' is a
// no-op + no toast. Same for spacer. Picking a non-coast/spacer
// role (boost/sustain/etc.) is a metadata-only mutation with no
// propulsion rewrite — no toast either.
//
// @req SR-DSN-MULTISTAGE-ROLE-001 Rule #34 §3 (in-flow Undo) +
//      Rule #15 (root-cause: silent side-effect → visible+reversible)
function setRole(idx: number, role: StageRole | null) {
  const stage = stages.value[idx];
  if (!stage) return;
  const patch: Partial<StageSpec> = { role };
  const wantsCoastPropulsion = role === "coast" || role === "spacer";
  const currentPropulsion = stage.propulsion ?? null;
  const currentIsAlreadyCoast = currentPropulsion?.kind === "coast";
  const willMutatePropulsion = wantsCoastPropulsion && !currentIsAlreadyCoast;
  // Snapshot the propulsion BEFORE the patch when we know we will
  // rewrite it. structuredClone so the snapshot is decoupled from the
  // live stages array (future patches can't leak into the snapshot).
  const propulsionSnapshot =
    willMutatePropulsion && currentPropulsion
      ? deepClone(currentPropulsion)
      : null;
  if (wantsCoastPropulsion) {
    patch.propulsion = {
      name: stage.propulsion?.name ?? stage.name,
      kind: "coast",
      dry_mass_kg: stage.propulsion?.dry_mass_kg ?? 20,
      propellant_mass_kg: 0,
    };
  }
  patchStage(idx, patch);
  // Surface the side-effect via toast only when it actually fired.
  // The check is duplicated (willMutatePropulsion + propulsionSnapshot
  // non-null) so a future refactor that drops the snapshot branch
  // can't accidentally start firing toasts on no-op transitions.
  if (willMutatePropulsion && propulsionSnapshot !== null) {
    const stageName = stage.name || t("stagesBody.stageN", { n: idx + 1 });
    const droppedKind = propulsionSnapshot.kind;
    toast.push({
      kind: "warning",
      title: t("stagesBody.roleClearedTitle", {
        stage: stageName,
        kind: droppedKind,
      }),
      detail: t("stagesBody.roleClearedDetail", { role: String(role) }),
      duration: 12_000,
      action: {
        label: t("stagesBody.undo"),
        onClick: () => {
          // Re-clone on apply so a future toast keeping the same
          // snapshot reference cannot leak into the new draft state.
          // The `patchStage` path enforces the signed-draft guard +
          // the J-R7.7.5.14 fresh-stage invariant (no direct stages
          // array mutation), so Undo is honoured only while the
          // draft remains unsigned — defence in depth.
          patchStage(idx, {
            role: stage.role ?? null,
            propulsion: deepClone(propulsionSnapshot),
          });
          toast.success(
            t("stagesBody.propRestored"),
            t("stagesBody.propRestoredDetail", {
              stage: stageName,
              kind: droppedKind,
            }),
          );
        },
      },
    });
  }
}

// GAPS §5.1 — Fin-location switch handler.
// On any transition into a canard-bearing layout (`canard` / `both`),
// auto-seed `canardGeom` with the frame-derived defaults so the new
// form fields start with sane numbers instead of zeros. Existing
// `canardGeom` is preserved if the user toggles back to `tail` and
// then back — they don't lose their dimensions.
function setFinLocation(idx: number, loc: FinLocation) {
  const stage = stages.value[idx];
  if (!stage) return;
  const wantsCanard = loc === "canard" || loc === "both";
  if (wantsCanard && !stage.canardGeom) {
    const frameD = vehicle.draft.frame?.diameter_m ?? 0;
    const frameL = vehicle.draft.frame?.length_m ?? 0;
    patchStage(idx, {
      finLocation: loc,
      canardGeom: freshCanardGeom(frameD, frameL),
    });
    return;
  }
  patchStage(idx, { finLocation: loc });
}

// GAPS §5.1 — Patch one numeric field on the active stage's canard
// geometry. Called from each `<input>` on the canard panel.
function patchCanardField(
  idx: number,
  field: keyof CanardGeomSpec,
  value: number,
) {
  const stage = stages.value[idx];
  if (!stage) return;
  const frameD = vehicle.draft.frame?.diameter_m ?? 0;
  const frameL = vehicle.draft.frame?.length_m ?? 0;
  const cur = stage.canardGeom ?? freshCanardGeom(frameD, frameL);
  const next: CanardGeomSpec = { ...cur, [field]: value };
  patchStage(idx, { canardGeom: next });
}

// J-R7.11.0 — `PropulsionComposerPane` integration (store-driven).
//
// Pre-fix the composer kept a local `reactive` copy of `initialStages`
// (passed as a prop), syncing one-way at mount and emitting patches
// via `update:stages` / `update:payloadMassKg`.  When the operator
// added a stage via Page 1.3 cards (`addStage()`), the composer pane
// stayed stuck at its old length because props only fire on remount.
// The two surfaces (cards + composer) wrote to different lists with
// broken bidirectional sync — composer "+ Add Stage" never grew the
// cards, cards "+ Add stage" never grew the composer.
//
// After J-R7.11.0 the composer reads directly from
// `useVehicleStore().draft.stages[].propulsion` (store-driven via a
// computed) and writes through `vehicle.update()`.  The composer's
// own "+ Add Stage" and per-stage trash were removed; stage count is
// owned exclusively by the Page 1.3 cards above (`addStage()` and
// `removeStage()` here).  The composer is now purely a presentation +
// edit layer for the propulsion sub-spec.
//
// `composerInitialStages` + `onComposerStagesUpdate` +
// `onComposerPayloadUpdate` are obsolete (removed).  The template
// embeds `<PropulsionComposerPane />` with no props or listeners.
//
// @req SR-PROP-WIRE-001 SR-PROP-WIRE-002 SR-DSN-MULTISTAGE-WIRE-002

const stabilizationMode = computed<StabilizationMode>(
  () =>
    ((vehicle.draft.aerodynamics as Record<string, unknown> | null)
      ?.stabilizationMode as StabilizationMode) ?? "fin",
);

const FIN_STABILIZATION_BANNERS = computed<
  Record<Exclude<StabilizationMode, "fin">, string>
>(() => ({
  spin: t("stagesBody.finStabSpin"),
  tvc: t("stagesBody.finStabTvc"),
  rcs: t("stagesBody.finStabRcs"),
}));

const FIN_CONFIGS = computed<
  { value: FinConfig; label: string; hint: string }[]
>(() => [
  { value: "X", label: "X", hint: t("stagesBody.finCfgXHint") },
  { value: "+", label: "+", hint: t("stagesBody.finCfgPlusHint") },
]);

const FIN_LOCATIONS = computed<
  { value: FinLocation; label: string; hint: string }[]
>(() => [
  {
    value: "tail",
    label: t("stagesBody.finLocTail"),
    hint: t("stagesBody.finLocTailHint"),
  },
  {
    value: "canard",
    label: t("stagesBody.finLocCanard"),
    hint: t("stagesBody.finLocCanardHint"),
  },
  {
    value: "both",
    label: t("stagesBody.finLocBoth"),
    hint: t("stagesBody.finLocBothHint"),
  },
]);

/**
 * J-CAT-DOMAIN-SPLIT (2026-06-21) — Page 1.3 owns the PROPULSION catalog
 * artifact: the thrust-curve CSV (`thrust_curve.csv`). Pre-fix this row
 * lived under Page 1.5 (Aerodynamics) alongside the 6 aero CSVs — a UX
 * taxonomy error that made operators second-guess whether thrust_curve
 * was an aero coefficient. Now Page 1.5 sees only the 6 aero kinds, and
 * Page 1.3 reads the thrust catalog state right where the operator
 * authors thrust + Isp.
 */
const PROPULSION_CATALOG_KINDS: ReadonlyArray<CatalogCsvStatus["kind"]> = [
  "thrust_curve",
];
// Rule #103 (Mode-Invariant Domain Surface) — the propulsion catalog readiness
// (thrust-curve load state + source) is a domain FACT, not a
// catalog-reference-only view. Surface it in every mode whenever a real catalog
// origin exists (library-clone), mirroring the `:clone-source` condition below.
// Gating on `catalog-reference` alone hid it after fork.
const showCatalogDataPanel = computed(
  () => vehicle.draft.physicsLineage?.kind === "library-clone",
);

function focusPropulsionComposer() {
  document
    .querySelector('[data-testid="page13-propulsion-composer-section"]')
    ?.scrollIntoView({ behavior: "smooth", block: "start" });
  const tableButton = document.querySelector<HTMLButtonElement>(
    '[data-testid="propulsion-stage-0-mode-table"]',
  );
  tableButton?.focus();
}
</script>

<template>
  <div class="min-w-0 max-w-full space-y-12 overflow-x-hidden">
    <WizardPageHeader page="1.3" :title="t('stage1.page13.title')">
      {{ t("stage1.page13.subtitleLong") }}
    </WizardPageHeader>

    <!--
      J-CAT-DOMAIN-SPLIT — propulsion catalog pre-flight panel. Surfaces
      the thrust_curve CSV load state from the cloned catalog rocket so
      the operator confirms the simulator will consume the real thrust
      trace BEFORE authoring per-stage propulsion overrides. Hidden when
      cloneSource is null (scratch authoring — no catalog to query).

      J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — gated on
      `physicsLineage.kind === 'library-clone'` so a family-default
      draft (which silently set cloneSource pre-plan) no longer shows
      a propulsion-catalog readiness banner pointing at a rocket the
      operator didn't clone. Family-default + scratch both render the
      neutral synthetic-mode notice.
    -->
    <!-- J-CLONESOURCE-OPT-OUT: gated inline on physicsLineage.kind === 'library-clone' -->
    <CatalogDataStatusPanel
      v-if="showCatalogDataPanel"
      :clone-source="
        vehicle.draft.physicsLineage?.kind === 'library-clone'
          ? vehicle.draft.cloneSource
          : null
      "
      :kinds="PROPULSION_CATALOG_KINDS"
      data-testid="page13-propulsion-catalog-panel"
      @focus-override="focusPropulsionComposer"
    />

    <div
      v-if="isSigned"
      class="flex items-start gap-2 rounded border border-warning/40 bg-warning/[0.07] px-3 py-2 text-2xs leading-relaxed text-warning"
      data-testid="page13-readonly-notice"
    >
      <Lock :size="13" :stroke-width="1.8" class="mt-0.5 shrink-0" />
      <div class="min-w-0">
        <div class="font-medium">
          {{ t(`stagesBody.${readOnlyCopyPrefix}Title`) }}
        </div>
        <p class="mt-0.5 text-warning/85">
          {{ t(`stagesBody.${readOnlyCopyPrefix}Body`) }}
        </p>
      </div>
    </div>

    <fieldset
      :disabled="isSigned"
      class="m-0 min-w-0 max-w-full space-y-12 overflow-x-hidden border-0 p-0"
      :class="{
        'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35':
          isSigned,
      }"
      data-testid="page13-stages-edit-fieldset"
    >
      <!--
      J-R7.RULE94.BLANK Phase C (2026-06-07) — Empty state for a blank
      draft. Pre-fix a watchEffect silently inserted
      `[makeFreshStage(1)]` (HTPB / 4 fins / tail / …) the first
      time this page mounted; the operator's literal request
      ("لا اريد ان تظهر اي بيانات افتراضية نهائيا") forbids that.
      The button calls `addFirstStage()` which shares the same factory
      `makeFreshStage(1)` (Rule #23) but EXPLICIT operator intent.
      Rule #88 disclosure proximity — the rationale + action live in
      the same card.
    -->
      <div
        v-if="stages.length === 0"
        class="rounded-lg border border-line bg-graphite-elevated/30 px-6 py-10 text-center"
        data-testid="stages-empty-state"
      >
        <p class="text-sm text-text-secondary">
          {{ t("stagesBody.emptyStateTitle") }}
        </p>
        <p
          class="mx-auto mt-2 max-w-md text-xs leading-relaxed text-text-muted"
        >
          {{ t("stagesBody.emptyStateBody") }}
        </p>
        <button
          type="button"
          class="mt-6 rounded-full bg-accent px-6 py-2.5 text-sm font-medium text-graphite-deeper shadow-[0_4px_24px_rgba(79,184,214,0.18)] transition-shadow duration-300 hover:shadow-[0_8px_36px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="isSigned"
          data-testid="stages-add-first-button"
          @click="addFirstStage"
        >
          {{ t("stagesBody.emptyStateCta") }}
        </button>
      </div>

      <div
        v-if="sharedFinSets.length > 0"
        class="rounded-lg border border-accent/35 bg-accent/[0.06] px-4 py-3"
        data-testid="shared-fin-set-summary"
      >
        <div class="flex items-start gap-2.5">
          <Info
            :size="14"
            :stroke-width="1.7"
            class="mt-0.5 shrink-0 text-accent"
          />
          <div class="min-w-0">
            <p class="text-xs font-medium text-text-primary">
              {{ t("stagesBody.sharedFinSetTitle") }}
            </p>
            <p class="mt-1 text-2xs leading-relaxed text-text-muted">
              {{ t("stagesBody.sharedFinSetBody") }}
            </p>
            <div class="mt-2 space-y-1.5">
              <div
                v-for="group in sharedFinSets"
                :key="group.id"
                class="flex flex-wrap items-center gap-1.5 font-mono text-2xs"
                :data-testid="`shared-fin-set-${group.id}`"
              >
                <span
                  class="rounded bg-graphite-deeper/50 px-1.5 py-0.5 text-accent"
                >
                  {{ group.id }}
                </span>
                <template
                  v-for="(
                    configuration, configurationIdx
                  ) in group.configurations"
                  :key="`${group.id}-${configurationIdx}`"
                >
                  <span v-if="configurationIdx > 0" class="text-text-muted"
                    >→</span
                  >
                  <span class="text-text-secondary">
                    {{ configuration.name }} ·
                    {{ finLocationDisplay(configuration.location) }}
                  </span>
                </template>
                <span class="text-accent/80">
                  · {{ t("stagesBody.onePhysicalSet") }}
                </span>
              </div>
            </div>
            <p
              v-if="hasFinLocationTransition"
              class="mt-2 text-2xs leading-relaxed text-accent/80"
              data-testid="fin-location-signed-coeff-note"
            >
              {{ t("stagesBody.finLocSignedCoeffNote") }}
            </p>
          </div>
        </div>
      </div>

      <!-- ── Stage cards ────────────────────────────────────────── -->
      <ol v-if="stages.length > 0" class="space-y-4">
        <li
          v-for="(s, idx) in stages"
          :key="s.index"
          class="rounded-lg border border-line bg-graphite-surface/30 p-5"
        >
          <!-- Card header -->
          <div class="flex items-baseline justify-between gap-3">
            <div class="flex items-baseline gap-3">
              <span class="text-2xs tabular-nums text-accent">
                ST {{ String(s.index).padStart(2, "0") }}
              </span>

                <input
                  :value="s.name"
                  type="text"
                  class="border-0 border-b border-transparent bg-transparent px-0 py-0.5 font-display text-base font-medium tracking-tight text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                  @input="
                    patchStage(idx, {
                      name: ($event.target as HTMLInputElement).value,
                    })
                  "
                />

            </div>
            <div class="flex items-center gap-1">
              <button
                class="grid h-7 w-7 place-items-center rounded text-text-muted transition-colors hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-30"
                :disabled="idx === 0"
                :aria-label="t('stagesBody.moveUp', { name: s.name })"
                @click="moveStage(idx, -1)"
              >
                <ArrowUp :size="13" :stroke-width="1.6" />
              </button>
              <button
                class="grid h-7 w-7 place-items-center rounded text-text-muted transition-colors hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-30"
                :disabled="idx === stages.length - 1"
                :aria-label="t('stagesBody.moveDown', { name: s.name })"
                @click="moveStage(idx, 1)"
              >
                <ArrowDown :size="13" :stroke-width="1.6" />
              </button>
              <button
                class="grid h-7 w-7 place-items-center rounded text-text-muted transition-colors hover:text-danger disabled:cursor-not-allowed disabled:opacity-30"
                :disabled="!canRemoveStage"
                :aria-label="t('stagesBody.remove', { name: s.name })"
                :title="
                  removeStageDisabledReason(idx) ??
                  t('stagesBody.remove', { name: s.name })
                "
                :data-testid="`stage-${idx}-remove-button`"
                @click="removeStage(idx)"
              >
                <Trash2 :size="13" :stroke-width="1.6" />
              </button>
            </div>
          </div>

          <!-- Card body — 2-column grid -->
          <!--
          J-R7.31.24 (2026-05-25) — Removed the "Motor" text-input field.
          It was vaporware: the value reached the signed YAML + Page 1.9
          review label but NO consumer in the run pipeline (POST body,
          Pydantic StageOverrideSpec, presets.py, C++) read it. The
          `PropulsionComposerPane` below this section is the real motor
          source of truth (full thrust curve + Isp + burn time per kind),
          and catalog rockets ship `thrust_curve.csv`. The placeholder
          "Picker arrives in 5b.4" promise had no backing plan in
          `PENDING_PLAN.md`. Rule #1 + Rule #15 + Rule #16 closure.
        -->
          <div class="mt-5 grid grid-cols-2 gap-x-6 gap-y-4">
            <!-- Stabilization-mode banner (Page 1.7 cross-reference) -->
            <div
              v-if="stabilizationMode !== 'fin'"
              class="col-span-2 flex items-start gap-2.5 rounded-md border border-accent/30 bg-accent/[0.05] px-3 py-2.5 text-2xs text-text-secondary"
              data-testid="fin-stabilization-banner"
            >
              <Info
                :size="13"
                :stroke-width="1.6"
                class="mt-0.5 shrink-0 text-accent"
              />
              <span>{{ FIN_STABILIZATION_BANNERS[stabilizationMode] }}</span>
            </div>

            <!-- Fin config -->
            <div
              class="space-y-1.5"
              :class="{ 'opacity-50': stabilizationMode === 'spin' }"
            >
              <div class="text-2xs text-text-muted">
                {{ t("stagesBody.finConfig") }}
              </div>
              <div class="flex gap-2">
                <button
                  v-for="cfg in FIN_CONFIGS"
                  :key="cfg.value"
                  class="flex-1 rounded-md border px-3 py-2 text-left shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.30)] transition-all duration-200"
                  :class="
                    s.finConfig === cfg.value
                      ? 'border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.45),0_0_28px_rgba(79,184,214,0.22)]'
                      : 'border-line bg-gradient-to-b from-graphite-elevated/60 to-graphite-surface/20 hover:border-text-muted/60 hover:from-graphite-elevated/80 hover:to-graphite-surface/40'
                  "
                  :title="cfg.hint"
                  @click="patchStage(idx, { finConfig: cfg.value })"
                >
                  <span
                    class="font-display text-base font-semibold"
                    :class="
                      s.finConfig === cfg.value
                        ? 'text-accent'
                        : 'text-text-primary'
                    "
                    >{{ cfg.label }}</span
                  >
                </button>
              </div>
            </div>

            <!-- Fin count -->
            <!--
            J-R7.31.27 (2026-05-25) — Honest scope for fin_count != 4.
            The C++ Simulator is hard-coded on a 4-fin command vector
            (simulator.cpp:240) + ActuatorModel throws on cmd.size()
            mismatch (actuator.cpp:103). `fin_count` reaches the aero
            as a SCALING parameter only: `fin_scale = n_fins/4` in
            aerodynamics.cpp:452. Non-4 selections are equivalent to
            "4 fins each fc/4 area", NOT true N-fin physics (Y-tail,
            6-fin clocking, 8-fin star). The Stage 4 banner surfaces a
            `rule-16-g4-fin-count-scaling-only` warning on every run
            with fin_count != 4 so the operator can interpret the
            trajectory correctly. Variable-fin Simulator tracked as
            MOCK_DEBT::variable-fin-count-simulator.
          -->
            <div
              class="space-y-1.5"
              :class="{ 'opacity-50': stabilizationMode === 'spin' }"
            >
              <label
                class="text-2xs text-text-muted"
                :for="`stage-${idx}-fincount`"
                >{{ t("stagesBody.finCount") }}</label
              >
              <select
                :id="`stage-${idx}-fincount`"
                :value="s.finCount"
                class="w-full rounded-md border border-line bg-graphite-surface/40 px-3 py-2 font-mono text-sm text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                @change="
                  patchStage(idx, {
                    finCount: parseInt(
                      ($event.target as HTMLSelectElement).value,
                      10,
                    ),
                  })
                "
              >
                <option :value="3">{{ t("stagesBody.finCount3") }}</option>
                <option :value="4">{{ t("stagesBody.finCount4") }}</option>
                <option :value="6">{{ t("stagesBody.finCount6") }}</option>
                <option :value="8">{{ t("stagesBody.finCount8") }}</option>
              </select>
              <p v-if="s.finCount !== 4" class="text-3xs text-yellow-300/90">
                {{
                  t("stagesBody.finCountWarn", {
                    ratio: (s.finCount / 4).toFixed(2),
                  })
                }}
              </p>
            </div>

            <!-- Fin location (Sprint 1, GAPS §1.2) -->
            <div
              class="col-span-2 space-y-1.5"
              :class="{ 'opacity-50': stabilizationMode === 'spin' }"
            >
              <div class="text-2xs text-text-muted">
                {{ t("stagesBody.finLocation") }}
                <span class="ml-1 text-text-muted/70">{{
                  t("stagesBody.finLocationHint")
                }}</span>
              </div>
              <div class="flex gap-2">
                <button
                  v-for="loc in FIN_LOCATIONS"
                  :key="loc.value"
                  :data-testid="`stage-${idx}-fin-location-${loc.value}`"
                  class="flex-1 rounded-md border px-3 py-2.5 text-left shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.30)] transition-all duration-200"
                  :class="
                    s.finLocation === loc.value
                      ? 'border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.45),0_0_28px_rgba(79,184,214,0.22)]'
                      : 'border-line bg-gradient-to-b from-graphite-elevated/60 to-graphite-surface/20 hover:border-text-muted/60 hover:from-graphite-elevated/80 hover:to-graphite-surface/40'
                  "
                  :title="loc.hint"
                  @click="setFinLocation(idx, loc.value)"
                >
                  <span
                    class="font-display text-sm font-medium"
                    :class="
                      s.finLocation === loc.value
                        ? 'text-accent'
                        : 'text-text-primary'
                    "
                    >{{ loc.label }}</span
                  >
                  <span
                    class="mt-0.5 block text-2xs leading-snug text-text-muted"
                    >{{ loc.hint }}</span
                  >
                </button>
              </div>
            </div>

            <!-- Physical fin-set continuity identity. Reuse the same id on
                 sequential configurations when the hardware stays attached
                 but its relative classification changes after separation. -->
            <div class="col-span-2 space-y-1.5">
              <label
                class="text-2xs text-text-muted"
                :for="`stage-${idx}-fin-set-id`"
              >
                {{ t("stagesBody.finSetId") }}
                <span class="ml-1 text-text-muted/70">
                  {{ t("stagesBody.finSetIdHint") }}
                </span>
              </label>
              <input
                :id="`stage-${idx}-fin-set-id`"
                :data-testid="`stage-${idx}-fin-set-id`"
                type="text"
                inputmode="text"
                maxlength="64"
                pattern="[a-z][a-z0-9_-]*"
                :placeholder="t('stagesBody.finSetIdPlaceholder')"
                :value="s.finSetId ?? ''"
                class="w-full rounded-md border border-line bg-graphite-surface/40 px-3 py-2 font-mono text-sm text-text-primary placeholder:text-text-muted/45 focus:border-accent focus:outline-none focus:ring-0"
                @change="
                  setFinSetId(idx, ($event.target as HTMLInputElement).value)
                "
              />
              <p class="text-3xs leading-relaxed text-text-muted">
                {{ t("stagesBody.finSetIdHelp") }}
              </p>
            </div>

            <!-- Canard geometry panel (GAPS §5.1) — visible only when
               finLocation includes a forward control surface. -->
            <div
              v-if="
                (s.finLocation === 'canard' || s.finLocation === 'both') &&
                s.canardGeom
              "
              class="col-span-2 space-y-3 rounded-md border border-line bg-graphite-surface/20 p-3.5"
              :data-testid="`stage-${idx}-canard-panel`"
            >
              <div class="flex items-baseline justify-between">
                <div class="text-2xs text-text-muted">
                  {{ t("stagesBody.canardGeometry") }}
                  <span class="ml-1 text-text-muted/70">{{
                    t("stagesBody.canardGeometryHint")
                  }}</span>
                </div>
                <span class="font-mono text-3xs text-text-muted">
                  {{ t("stagesBody.operatorDefined") }}
                </span>
              </div>
              <!--
              J-R7.31.30 (2026-05-25) — Explicit "design-time only" badge.

              Pre-fix the scope-limitation was buried in the 6-line
              help text below the inputs ("Full C++ aero CN/CM
              increment from the panel dimensions is the final missing
              consumer — tracked as MOCK_DEBT canard-aero-cpp-
              coefficient-grid"). Operators on the panel scanned the
              numeric inputs first and rarely reached the dense
              footnote — they then assumed the panel drove live
              trajectory aero. The new badge surfaces the scope HERE
              (above the inputs, amber, font-mono, with the MOCK_DEBT
              id) so the design-time-vs-flight distinction is the
              first thing the operator reads about the panel.

              The badge stays on the design-time message until the
              `canard-aero-cpp-coefficient-grid` MOCK_DEBT entry is
              closed (J-R7.7.5.25 — true C++ canard aero increment).
            -->
              <div
                data-testid="`stage-${idx}-canard-scope-badge`"
                class="flex items-start gap-2 rounded-md border border-warning/30 bg-warning/[0.06] px-2.5 py-2 text-3xs leading-relaxed text-warning/90"
              >
                <Info :size="11" :stroke-width="1.6" class="mt-0.5 shrink-0" />
                <span>
                  <strong class="font-mono">{{
                    t("stagesBody.designTimeOnly")
                  }}</strong>
                  {{ t("stagesBody.canardScopeBody") }}
                  <code
                    class="rounded bg-graphite-deeper/40 px-1 font-mono text-3xs"
                    >fin_location</code
                  >
                  {{ t("stagesBody.canardScopeBody2") }}
                  <code
                    class="rounded bg-graphite-deeper/40 px-1 font-mono text-3xs"
                    >canard-aero-cpp-coefficient-grid</code
                  >
                  (J-R7.7.5.25).
                </span>
              </div>
              <div class="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3">
                <!-- Root chord -->
                <div class="space-y-1">
                  <label
                    :for="`stage-${idx}-canard-root`"
                    class="text-2xs text-text-muted"
                    >{{ t("stagesBody.rootChord") }}</label
                  >
                  <div class="flex items-baseline gap-1.5">
                    <input
                      :id="`stage-${idx}-canard-root`"
                      :data-testid="`stage-${idx}-canard-root_chord`"
                      type="number"
                      step="0.005"
                      min="0"
                      :value="s.canardGeom.root_chord_m"
                      class="w-full border-0 border-b border-line bg-transparent px-0 py-1 font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                      @input="
                        patchCanardField(
                          idx,
                          'root_chord_m',
                          parseFloat(($event.target as HTMLInputElement).value),
                        )
                      "
                    />
                    <span class="text-3xs text-text-muted">m</span>
                  </div>
                </div>
                <!-- Tip chord -->
                <div class="space-y-1">
                  <label
                    :for="`stage-${idx}-canard-tip`"
                    class="text-2xs text-text-muted"
                    >{{ t("stagesBody.tipChord") }}</label
                  >
                  <div class="flex items-baseline gap-1.5">
                    <input
                      :id="`stage-${idx}-canard-tip`"
                      :data-testid="`stage-${idx}-canard-tip_chord`"
                      type="number"
                      step="0.005"
                      min="0"
                      :value="s.canardGeom.tip_chord_m"
                      class="w-full border-0 border-b border-line bg-transparent px-0 py-1 font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                      @input="
                        patchCanardField(
                          idx,
                          'tip_chord_m',
                          parseFloat(($event.target as HTMLInputElement).value),
                        )
                      "
                    />
                    <span class="text-3xs text-text-muted">m</span>
                  </div>
                </div>
                <!-- Span -->
                <div class="space-y-1">
                  <label
                    :for="`stage-${idx}-canard-span`"
                    class="text-2xs text-text-muted"
                    >{{ t("stagesBody.spanOnePanel") }}</label
                  >
                  <div class="flex items-baseline gap-1.5">
                    <input
                      :id="`stage-${idx}-canard-span`"
                      :data-testid="`stage-${idx}-canard-span`"
                      type="number"
                      step="0.005"
                      min="0"
                      :value="s.canardGeom.span_m"
                      class="w-full border-0 border-b border-line bg-transparent px-0 py-1 font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                      @input="
                        patchCanardField(
                          idx,
                          'span_m',
                          parseFloat(($event.target as HTMLInputElement).value),
                        )
                      "
                    />
                    <span class="text-3xs text-text-muted">m</span>
                  </div>
                </div>
                <!-- Sweep -->
                <div class="space-y-1">
                  <label
                    :for="`stage-${idx}-canard-sweep`"
                    class="text-2xs text-text-muted"
                    >{{ t("stagesBody.sweep") }}</label
                  >
                  <div class="flex items-baseline gap-1.5">
                    <input
                      :id="`stage-${idx}-canard-sweep`"
                      :data-testid="`stage-${idx}-canard-sweep`"
                      type="number"
                      step="1"
                      min="0"
                      max="80"
                      :value="s.canardGeom.sweep_deg"
                      class="w-full border-0 border-b border-line bg-transparent px-0 py-1 font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                      @input="
                        patchCanardField(
                          idx,
                          'sweep_deg',
                          parseFloat(($event.target as HTMLInputElement).value),
                        )
                      "
                    />
                    <span class="text-3xs text-text-muted">°</span>
                  </div>
                </div>
                <!-- Thickness -->
                <div class="space-y-1">
                  <label
                    :for="`stage-${idx}-canard-thickness`"
                    class="text-2xs text-text-muted"
                    >{{ t("stagesBody.thickness") }}</label
                  >
                  <div class="flex items-baseline gap-1.5">
                    <input
                      :id="`stage-${idx}-canard-thickness`"
                      :data-testid="`stage-${idx}-canard-thickness`"
                      type="number"
                      step="0.0005"
                      min="0"
                      :value="s.canardGeom.thickness_m"
                      class="w-full border-0 border-b border-line bg-transparent px-0 py-1 font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                      @input="
                        patchCanardField(
                          idx,
                          'thickness_m',
                          parseFloat(($event.target as HTMLInputElement).value),
                        )
                      "
                    />
                    <span class="text-3xs text-text-muted">m</span>
                  </div>
                </div>
                <!-- Position from tail -->
                <div class="space-y-1">
                  <label
                    :for="`stage-${idx}-canard-pos`"
                    class="text-2xs text-text-muted"
                    >{{ t("stagesBody.positionFromTail") }}</label
                  >
                  <div class="flex items-baseline gap-1.5">
                    <input
                      :id="`stage-${idx}-canard-pos`"
                      :data-testid="`stage-${idx}-canard-position`"
                      type="number"
                      step="0.01"
                      min="0"
                      :value="s.canardGeom.position_from_tail_m"
                      class="w-full border-0 border-b border-line bg-transparent px-0 py-1 font-mono text-sm tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                      @input="
                        patchCanardField(
                          idx,
                          'position_from_tail_m',
                          parseFloat(($event.target as HTMLInputElement).value),
                        )
                      "
                    />
                    <span class="text-3xs text-text-muted">m</span>
                  </div>
                </div>
              </div>
              <!--
              J-R7.31.30 — The design-time scope badge above the
              inputs now carries the MOCK_DEBT pointer + the
              consumers list. This footer keeps the dev-facing
              wire-chain pointer (draftToSpec.ts + stages_override
              .canard_geom) for engineers reading the source — the
              operator-facing scope info has been promoted to the
              amber badge so it isn't buried below the inputs.
            -->
              <p class="text-2xs leading-relaxed text-text-muted">
                {{ t("stagesBody.canardFooter") }}
                <code
                  class="rounded bg-graphite-deeper/40 px-1 font-mono text-3xs text-text-secondary"
                  >draftToSpec.ts</code
                >
                →
                <code
                  class="rounded bg-graphite-deeper/40 px-1 font-mono text-3xs text-text-secondary"
                  >stages_override.canard_geom</code
                >
                {{ t("stagesBody.canardFooterTail") }}
              </p>
            </div>

            <!-- Separation cues exist only for stages that physically drop. -->
            <section
              v-if="idx < stages.length - 1"
              class="col-span-2 rounded-lg border border-cyan-300/30 bg-cyan-300/[0.035] p-3"
              :data-testid="`stage-${idx}-separation-summary`"
            >
              <div class="mb-3 flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 class="text-sm font-semibold text-text-primary">
                    {{ t("stagesBody.separationSimpleTitle") }}
                  </h3>
                  <p class="mt-1 text-3xs leading-relaxed text-text-muted">
                    {{ t("stagesBody.separationSimpleHint") }}
                  </p>
                </div>
                <span
                  class="rounded border border-cyan-300/35 bg-cyan-300/10 px-2 py-1 text-3xs font-medium uppercase tracking-wide text-cyan-200"
                >
                  {{ t("stagesBody.vehicleConfigurable") }}
                </span>
              </div>

              <div class="grid gap-3">
                <div class="space-y-1.5">
                  <label
                    class="text-2xs text-text-muted"
                    :for="`stage-${idx}-sepmode`"
                  >
                    {{ t("stagesBody.separationMode") }}
                  </label>
                  <select
                    :id="`stage-${idx}-sepmode`"
                    :value="s.separationMode ?? ''"
                    :data-testid="`stage-${idx}-separation-mode`"
                    class="w-full rounded-md border border-line bg-graphite-surface/40 px-3 py-2 font-mono text-xs text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                    @change="
                      patchStage(idx, {
                        separationMode: (($event.target as HTMLSelectElement)
                          .value || null) as StageSeparationMode | null,
                      })
                    "
                  >
                    <option value="">{{ t("stagesBody.sepModeDefault") }}</option>
                    <option
                      v-for="m in SEPARATION_MODES"
                      :key="m.value"
                      :value="m.value"
                      :title="m.hint"
                    >
                      {{ m.label }}
                    </option>
                  </select>
                </div>
              </div>

              <p class="mt-3 text-3xs leading-relaxed text-text-muted">
                {{ t("stagesBody.separationTopologyHint") }}
              </p>
              <p
                v-if="
                  s.separationMode &&
                  SEPARATION_MODES.find((m) => m.value === s.separationMode)
                    ?.mock_debt
                "
                class="mt-2 text-3xs text-yellow-300/90"
                :data-testid="`stage-${idx}-separation-mode-warning`"
              >
                {{
                  t("stagesBody.sepModeWarn", {
                    debt:
                      SEPARATION_MODES.find(
                        (m) => m.value === s.separationMode,
                      )?.mock_debt ?? "",
                  })
                }}
              </p>
            </section>

            <!-- FRG-COMP-007 — primary stage-boundary surface.
                 This is intentionally OUTSIDE Advanced staging: a physical
                 separation device is part of the vehicle architecture, not
                 an expert-only tuning detail. It exists only where a real
                 following stage can be separated. -->
            <section
              v-if="idx < stages.length - 1"
              :data-testid="`stage-${idx}-separation-device`"
              class="relative col-span-2 overflow-hidden border-y border-cyan-300/25 bg-[radial-gradient(circle_at_20%_30%,rgba(34,211,238,0.10),transparent_36%),linear-gradient(115deg,rgba(8,17,23,0.96),rgba(13,24,30,0.82))]"
            >
              <div
                class="pointer-events-none absolute inset-0 opacity-20"
                style="
                  background-image:
                    linear-gradient(
                      rgba(103, 232, 249, 0.14) 1px,
                      transparent 1px
                    ),
                    linear-gradient(
                      90deg,
                      rgba(103, 232, 249, 0.14) 1px,
                      transparent 1px
                    );
                  background-size: 28px 28px;
                "
              />

              <header
                class="relative flex flex-wrap items-start justify-between gap-3 border-b border-cyan-300/15 px-4 py-3"
              >
                <div class="flex items-start gap-3">
                  <div
                    class="mt-0.5 grid size-9 place-items-center border border-cyan-300/35 bg-cyan-300/10 font-mono text-[9px] font-semibold text-cyan-200"
                  >
                    SEP<br />SYS
                  </div>
                  <div>
                    <div class="flex flex-wrap items-center gap-2">
                      <h4
                        class="font-display text-sm font-medium tracking-wide text-text-primary"
                      >
                        {{ t("stagesBody.separationDevice") }}
                      </h4>
                      <span
                        :data-testid="`stage-${idx}-separation-device-source`"
                        class="border border-line/80 bg-black/25 px-1.5 py-0.5 font-mono text-3xs uppercase tracking-[0.14em] text-text-muted"
                      >
                        {{ separationDeviceSource(idx) }}
                      </span>
                      <span
                        class="font-mono text-3xs uppercase tracking-[0.12em]"
                        :class="
                          s.separationDevice?.enabled
                            ? 'text-emerald-300'
                            : 'text-text-muted'
                        "
                      >
                        ●
                        {{
                          s.separationDevice?.enabled
                            ? t("stagesBody.deviceArmed")
                            : t("stagesBody.deviceDisabled")
                        }}
                      </span>
                    </div>
                    <p
                      class="mt-1 max-w-3xl text-3xs leading-relaxed text-text-muted"
                    >
                      {{ t("stagesBody.separationDeviceHint") }}
                    </p>
                  </div>
                </div>
                <label
                  class="inline-flex items-center gap-2 border border-line/70 bg-black/20 px-3 py-1.5 text-2xs text-text-secondary"
                >
                  <input
                    type="checkbox"
                    :data-testid="`stage-${idx}-separation-device-enabled`"
                    :checked="s.separationDevice?.enabled ?? false"
                    @change="
                      toggleSeparationDevice(
                        idx,
                        ($event.target as HTMLInputElement).checked,
                      )
                    "
                  />
                  {{ t("stagesBody.enabled") }}
                </label>
              </header>

              <div
                v-if="s.separationDevice"
                class="relative grid min-h-[25rem] xl:grid-cols-[minmax(34rem,1.45fr)_minmax(25rem,1fr)]"
              >
                <!-- Live system map: axial cutaway + isometric ring + pulse trace. -->
                <div
                  class="relative min-w-0 border-b border-cyan-300/15 p-4 xl:border-b-0 xl:border-e"
                  :aria-label="t('stagesBody.separationDeviceVisual')"
                >
                  <div
                    class="mb-3 flex items-center justify-between font-mono text-[9px] uppercase tracking-[0.16em] text-text-muted"
                  >
                    <span>{{ t("stagesBody.liveSystemMap") }}</span>
                    <span class="text-cyan-300/80"
                      >{{ s.name }} → {{ stages[idx + 1]?.name }}</span
                    >
                  </div>

                  <svg viewBox="0 0 620 270" class="block w-full" role="img">
                    <defs>
                      <linearGradient :id="`sep-body-${idx}`" x1="0" x2="1">
                        <stop offset="0" stop-color="#101a20" />
                        <stop offset="0.48" stop-color="#344752" />
                        <stop offset="0.72" stop-color="#1d2a31" />
                        <stop offset="1" stop-color="#0d151a" />
                      </linearGradient>
                      <linearGradient :id="`sep-plume-${idx}`" x1="0" x2="1">
                        <stop
                          offset="0"
                          stop-color="#67e8f9"
                          stop-opacity="0.95"
                        />
                        <stop
                          offset="0.45"
                          stop-color="#22d3ee"
                          stop-opacity="0.45"
                        />
                        <stop
                          offset="1"
                          stop-color="#22d3ee"
                          stop-opacity="0"
                        />
                      </linearGradient>
                      <filter
                        :id="`sep-glow-${idx}`"
                        x="-100%"
                        y="-100%"
                        width="300%"
                        height="300%"
                      >
                        <feGaussianBlur stdDeviation="3" result="blur" />
                        <feMerge>
                          <feMergeNode in="blur" />
                          <feMergeNode in="SourceGraphic" />
                        </feMerge>
                      </filter>
                    </defs>

                    <!-- Axial cutaway. -->
                    <g transform="translate(8 10)">
                      <text
                        x="0"
                        y="13"
                        fill="#74838d"
                        font-size="8"
                        letter-spacing="1.4"
                      >
                        AXIAL CUTAWAY · STATION FROM NOSE
                      </text>
                      <path
                        d="M4 82 Q20 51 48 45 H330 L354 58 V106 L330 119 H48 Q20 113 4 82 Z"
                        :fill="`url(#sep-body-${idx})`"
                        stroke="#526773"
                      />
                      <path
                        d="M354 58 L420 66 V98 L354 106 Z"
                        fill="#111c22"
                        stroke="#526773"
                      />
                      <line
                        x1="354"
                        x2="354"
                        y1="38"
                        y2="126"
                        stroke="#f59e0b"
                        stroke-dasharray="4 4"
                      />
                      <text x="336" y="137" fill="#fbbf24" font-size="8">
                        STAGE INTERFACE
                      </text>

                      <!-- Authored ring station projected onto the stage. -->
                      <g
                        :transform="`translate(${separationRingX(s) * 1.55 - 28} 0)`"
                      >
                        <line
                          x1="0"
                          x2="0"
                          y1="32"
                          y2="130"
                          stroke="#67e8f9"
                          stroke-width="2.5"
                        />
                        <ellipse
                          cx="0"
                          cy="82"
                          rx="7"
                          ry="38"
                          fill="none"
                          stroke="#67e8f9"
                          stroke-width="2"
                        />
                        <circle
                          cx="0"
                          cy="50"
                          r="4"
                          fill="#a5f3fc"
                          :filter="`url(#sep-glow-${idx})`"
                        />
                        <circle
                          cx="0"
                          cy="114"
                          r="4"
                          fill="#a5f3fc"
                          :filter="`url(#sep-glow-${idx})`"
                        />
                        <path
                          d="M7 50 C32 50 48 45 72 39"
                          fill="none"
                          :stroke="`url(#sep-plume-${idx})`"
                          stroke-width="7"
                        />
                        <path
                          d="M7 114 C32 114 48 119 72 125"
                          fill="none"
                          :stroke="`url(#sep-plume-${idx})`"
                          stroke-width="7"
                        />
                        <text x="-29" y="25" fill="#67e8f9" font-size="8">
                          X={{
                            s.separationDevice.ringStationFromNoseM.toFixed(3)
                          }}
                          m
                        </text>
                      </g>

                      <line
                        x1="4"
                        x2="354"
                        y1="151"
                        y2="151"
                        stroke="#33454f"
                      />
                      <line x1="4" x2="4" y1="146" y2="156" stroke="#60747f" />
                      <line
                        x1="354"
                        x2="354"
                        y1="146"
                        y2="156"
                        stroke="#60747f"
                      />
                      <text x="2" y="167" fill="#74838d" font-size="8">
                        0 m
                      </text>
                      <text x="324" y="167" fill="#74838d" font-size="8">
                        {{
                          (
                            s.length_m ??
                            vehicle.draft.frame?.length_m ??
                            0
                          ).toFixed(3)
                        }}
                        m
                      </text>
                    </g>

                    <!-- Isometric aft ring; marker count and clocking are live. -->
                    <g transform="translate(489 91) skewY(-8)">
                      <ellipse
                        rx="63"
                        ry="49"
                        fill="#0c151a"
                        stroke="#526773"
                        stroke-width="2"
                      />
                      <ellipse
                        rx="47"
                        ry="36"
                        fill="none"
                        stroke="#253841"
                        stroke-width="10"
                      />
                      <ellipse
                        rx="27"
                        ry="20"
                        fill="#152128"
                        stroke="#3b505b"
                      />
                      <g
                        v-for="(marker, markerIdx) in separationThrusterMarkers(
                          s.separationDevice,
                        )"
                        :key="markerIdx"
                        :transform="`translate(${(marker.x - 50) * 1.28} ${(marker.y - 50) * 0.96})`"
                      >
                        <circle
                          r="7"
                          fill="#071014"
                          stroke="#67e8f9"
                          stroke-width="2"
                        />
                        <circle
                          r="2.5"
                          fill="#cffafe"
                          :filter="`url(#sep-glow-${idx})`"
                        />
                        <path
                          d="M8 0 L24 0"
                          stroke="#22d3ee"
                          stroke-width="3"
                          opacity="0.72"
                        />
                      </g>
                      <line
                        x1="0"
                        y1="0"
                        x2="52"
                        y2="0"
                        stroke="#f59e0b"
                        stroke-dasharray="3 3"
                      />
                    </g>
                    <text
                      x="437"
                      y="166"
                      fill="#74838d"
                      font-size="8"
                      letter-spacing="1.3"
                    >
                      AFT RING / {{ s.separationDevice.thrusterCount }} NODES
                    </text>
                    <text x="457" y="180" fill="#67e8f9" font-size="8">
                      CLOCK
                      {{ s.separationDevice.clockingOffsetDeg.toFixed(1) }}°
                    </text>

                    <!-- Event-relative pulse signature. -->
                    <g transform="translate(16 207)">
                      <text
                        x="0"
                        y="-11"
                        fill="#74838d"
                        font-size="8"
                        letter-spacing="1.4"
                      >
                        EVENT PULSE · GNC PUSH COMMAND
                      </text>
                      <line x1="0" x2="585" y1="35" y2="35" stroke="#33454f" />
                      <path
                        d="M0 35 H210 L221 8 H390 L401 35 H585"
                        fill="none"
                        stroke="#22d3ee"
                        stroke-width="2"
                      />
                      <path
                        d="M210 35 L221 8 H390 L401 35 Z"
                        fill="#22d3ee"
                        opacity="0.10"
                      />
                      <line
                        x1="221"
                        x2="221"
                        y1="3"
                        y2="43"
                        stroke="#67e8f9"
                        stroke-dasharray="2 2"
                      />
                      <line
                        x1="390"
                        x2="390"
                        y1="3"
                        y2="43"
                        stroke="#67e8f9"
                        stroke-dasharray="2 2"
                      />
                      <text x="194" y="55" fill="#9aa7af" font-size="8">
                        GNC EVENT
                      </text>
                      <text x="347" y="55" fill="#9aa7af" font-size="8">
                        Δ{{ s.separationDevice.durationS.toFixed(3) }} s
                      </text>
                      <text x="462" y="17" fill="#67e8f9" font-size="9">
                        ΣF={{
                          (
                            s.separationDevice.thrusterCount *
                            s.separationDevice.forcePerThrusterN
                          ).toFixed(0)
                        }}
                        N
                      </text>
                    </g>
                  </svg>

                  <div
                    class="mt-2 grid grid-cols-2 border border-cyan-300/15 bg-black/20 sm:grid-cols-4"
                  >
                    <div class="p-2.5">
                      <div
                        class="font-mono text-[9px] uppercase tracking-wider text-text-muted"
                      >
                        {{ t("stagesBody.thrusterCount") }}
                      </div>
                      <div class="mt-1 font-mono text-base text-text-primary">
                        {{ s.separationDevice.thrusterCount }}
                      </div>
                    </div>
                    <div class="border-s border-cyan-300/15 p-2.5">
                      <div
                        class="font-mono text-[9px] uppercase tracking-wider text-text-muted"
                      >
                        {{ t("stagesBody.totalForce") }}
                      </div>
                      <div class="mt-1 font-mono text-base text-cyan-200">
                        {{
                          (
                            s.separationDevice.thrusterCount *
                            s.separationDevice.forcePerThrusterN
                          ).toFixed(0)
                        }}
                        <span class="text-3xs text-text-muted">N</span>
                      </div>
                    </div>
                    <div class="border-s border-cyan-300/15 p-2.5">
                      <div
                        class="font-mono text-[9px] uppercase tracking-wider text-text-muted"
                      >
                        {{ t("stagesBody.totalImpulse") }}
                      </div>
                      <div class="mt-1 font-mono text-base text-text-primary">
                        {{
                          (
                            s.separationDevice.thrusterCount *
                            s.separationDevice.forcePerThrusterN *
                            s.separationDevice.durationS
                          ).toFixed(1)
                        }}
                        <span class="text-3xs text-text-muted">N·s</span>
                      </div>
                    </div>
                    <div class="border-s border-cyan-300/15 p-2.5">
                      <div
                        class="font-mono text-[9px] uppercase tracking-wider text-text-muted"
                      >
                        {{ t("stagesBody.axialCant") }}
                      </div>
                      <div class="mt-1 font-mono text-base text-text-primary">
                        {{ s.separationDevice.axialCantDeg.toFixed(1) }}
                        <span class="text-3xs text-text-muted">deg</span>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- Authoring matrix stays co-located with its visual effects. -->
                <div class="min-w-0 p-4">
                  <div
                    class="mb-4 flex items-center justify-between font-mono text-[9px] uppercase tracking-[0.16em] text-text-muted"
                  >
                    <span>{{ t("stagesBody.deviceParameters") }}</span>
                    <span>FRG-COMP-007</span>
                  </div>
                  <div class="grid grid-cols-2 gap-x-5 gap-y-4">
                    <label class="space-y-1 text-3xs text-text-muted">
                      <span>{{ t("stagesBody.thrusterCount") }}</span>
                      <input
                        type="number"
                        min="1"
                        max="32"
                        step="1"
                        :data-testid="`stage-${idx}-separation-thruster-count`"
                        :value="s.separationDevice.thrusterCount"
                        class="w-full border-0 border-b border-cyan-300/25 bg-transparent py-1.5 font-mono text-sm text-text-primary focus:border-cyan-300 focus:outline-none"
                        @input="
                          setSeparationDeviceNumber(
                            idx,
                            'thrusterCount',
                            $event,
                          )
                        "
                      />
                    </label>
                    <label class="space-y-1 text-3xs text-text-muted">
                      <span>{{ t("stagesBody.forcePerThruster") }} (N)</span>
                      <input
                        type="number"
                        min="0.001"
                        max="1000000"
                        step="1"
                        :data-testid="`stage-${idx}-separation-force`"
                        :value="s.separationDevice.forcePerThrusterN"
                        class="w-full border-0 border-b border-cyan-300/25 bg-transparent py-1.5 font-mono text-sm text-text-primary focus:border-cyan-300 focus:outline-none"
                        @input="
                          setSeparationDeviceNumber(
                            idx,
                            'forcePerThrusterN',
                            $event,
                          )
                        "
                      />
                    </label>
                    <label class="space-y-1 text-3xs text-text-muted">
                      <span>{{ t("stagesBody.deviceDuration") }} (s)</span>
                      <input
                        type="number"
                        min="0.000001"
                        max="1"
                        step="0.01"
                        :value="s.separationDevice.durationS"
                        class="w-full border-0 border-b border-cyan-300/25 bg-transparent py-1.5 font-mono text-sm text-text-primary focus:border-cyan-300 focus:outline-none"
                        @input="
                          setSeparationDeviceNumber(idx, 'durationS', $event)
                        "
                      />
                    </label>
                    <label class="space-y-1 text-3xs text-text-muted">
                      <span>{{ t("stagesBody.axialCant") }} (°)</span>
                      <input
                        type="number"
                        min="0"
                        max="45"
                        step="0.1"
                        :value="s.separationDevice.axialCantDeg"
                        class="w-full border-0 border-b border-cyan-300/25 bg-transparent py-1.5 font-mono text-sm text-text-primary focus:border-cyan-300 focus:outline-none"
                        @input="
                          setSeparationDeviceNumber(idx, 'axialCantDeg', $event)
                        "
                      />
                    </label>
                    <label class="space-y-1 text-3xs text-text-muted">
                      <span>{{ t("stagesBody.ringStation") }} (m)</span>
                      <input
                        type="number"
                        min="0"
                        max="50"
                        step="0.001"
                        :value="s.separationDevice.ringStationFromNoseM"
                        class="w-full border-0 border-b border-cyan-300/25 bg-transparent py-1.5 font-mono text-sm text-text-primary focus:border-cyan-300 focus:outline-none"
                        @input="
                          setSeparationDeviceNumber(
                            idx,
                            'ringStationFromNoseM',
                            $event,
                          )
                        "
                      />
                    </label>
                    <label class="space-y-1 text-3xs text-text-muted">
                      <span>{{ t("stagesBody.ringRadius") }} (m)</span>
                      <input
                        type="number"
                        min="0.000001"
                        max="5"
                        step="0.001"
                        :value="s.separationDevice.ringRadiusM"
                        class="w-full border-0 border-b border-cyan-300/25 bg-transparent py-1.5 font-mono text-sm text-text-primary focus:border-cyan-300 focus:outline-none"
                        @input="
                          setSeparationDeviceNumber(idx, 'ringRadiusM', $event)
                        "
                      />
                    </label>
                    <label class="space-y-1 text-3xs text-text-muted">
                      <span>{{ t("stagesBody.clockingOffset") }} (°)</span>
                      <input
                        type="number"
                        min="-360"
                        max="360"
                        step="1"
                        :value="s.separationDevice.clockingOffsetDeg"
                        class="w-full border-0 border-b border-cyan-300/25 bg-transparent py-1.5 font-mono text-sm text-text-primary focus:border-cyan-300 focus:outline-none"
                        @input="
                          setSeparationDeviceNumber(
                            idx,
                            'clockingOffsetDeg',
                            $event,
                          )
                        "
                      />
                    </label>
                  </div>

                  <div
                    class="mt-5 border-s-2 border-cyan-300/35 bg-cyan-300/[0.035] p-3 font-mono text-[9px] leading-relaxed text-text-muted"
                  >
                    <div class="text-cyan-200">
                      F⃗<sub>sep</sub> = Σ R(θᵢ, α) · [{{
                        s.separationDevice.forcePerThrusterN.toFixed(0)
                      }}, 0, 0] N
                    </div>
                    <div class="mt-1">
                      M⃗<sub>sep</sub> = Σ r⃗ᵢ × F⃗ᵢ · active for Δ{{
                        s.separationDevice.durationS.toFixed(3)
                      }} s after the signed GNC Push command
                    </div>
                  </div>
                </div>
              </div>
            </section>

            <!-- ── J-R7.11.14 Phase F.14 — Advanced staging (v3 schema) ── -->
            <!--
            Physical role remains Vehicle authority. Event predicates,
            command sequencing, and ignition timing are authored in GNC.
          -->
            <details
              v-if="multistage"
              class="col-span-2 space-y-3 rounded border border-line bg-graphite-surface/20 px-3 py-2"
              :data-testid="`stage-${idx}-advanced`"
            >
              <summary
                class="cursor-pointer text-2xs font-medium uppercase tracking-wide text-text-muted hover:text-text-secondary"
              >
                {{ t("stagesBody.advancedStaging") }}
              </summary>

              <!-- Role -->
              <div class="space-y-1.5">
                <label
                  class="text-2xs text-text-muted"
                  :for="`stage-${idx}-role`"
                >
                  {{ t("stagesBody.role") }}
                </label>
                <select
                  :id="`stage-${idx}-role`"
                  :value="s.role ?? ''"
                  :data-testid="`stage-${idx}-role`"
                  class="w-full rounded-md border border-line bg-graphite-surface/40 px-3 py-2 font-mono text-xs text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                  @change="
                    setRole(
                      idx,
                      (($event.target as HTMLSelectElement).value ||
                        null) as StageRole | null,
                    )
                  "
                >
                  <option value="">{{ t("stagesBody.roleImplicit") }}</option>
                  <option
                    v-for="r in STAGE_ROLES"
                    :key="r.value"
                    :value="r.value"
                    :title="r.hint"
                  >
                    {{ r.label }} — {{ r.hint }}
                  </option>
                </select>
              </div>

            </details>
          </div>
        </li>
      </ol>

      <!-- ── Add button — visible ONLY in multi-stage (or orphan re-arm) ── -->
      <!--
      J-R7.31.31 (2026-05-25) — Hide the entire button + banner block
      when the mission class is single-stage / two-stage.

      Lifecycle:
        J-R7.7.5.14: button + banner introduced when MULTI_STAGE_ORPHAN
          was true (WIP backend message).
        J-R7.7.5.21+22: wiring closed; MULTI_STAGE_ORPHAN=false. Button
          stayed disabled for single/two-stage; banner stayed stale.
        J-R7.31.28: banner copy rewritten to "Adding stages requires
          multi-stage mission class..." — HONEST but still NOISY.
          Single-stage operators (the COMMON case — most catalog rockets
          are single-stage like Qabthah1) saw the disabled button + the
          banner on EVERY visit to Page 1.3 even though they can't
          (and shouldn't) add stages to a single-stage rocket. The
          banner was honest but redundant: the disabled state was UI
          noise that didn't help anyone — the floor decision lives on
          Page 1.1, not here.
        J-R7.31.31 (this): wrap the entire block in `v-if`. The button
          + banner appear ONLY when (a) the rocket is multi-stage,
          OR (b) MULTI_STAGE_ORPHAN is true (so a future re-arming
          of the orphan branch still surfaces the WIP message). For
          single-stage / two-stage the block is completely absent —
          no disabled button, no banner, no visual noise.

      Why not show the button enabled + auto-upgrade mission class on
      click (alternative Rule #34 path)? Because mission-class change
      is a destructive cross-page concern (Page 1.1 owns it, with its
      own toast-undo flow from J-R7.31.22). Forcing an implicit
      upgrade from Page 1.3 would split the mission-class authoring
      across two pages with different UX semantics — operator
      confusion. The cleaner contract: stages live on Page 1.3, count
      lives on Page 1.1, the two pages don't fight each other.

      For operators who DO need more stages, the path is unchanged:
      Page 1.1 → pick "Multi-stage" → return to Page 1.3 → button
      visible + enabled. Two clicks instead of one, but with a clear
      mental model + no surprise data loss.
    -->
      <div v-if="canAddStage || MULTI_STAGE_ORPHAN" class="space-y-2">
        <button
          class="inline-flex items-center gap-2 rounded-full border border-dashed px-5 py-2.5 text-sm font-medium transition-all"
          :class="
            canAddStage
              ? 'border-line text-text-secondary hover:border-accent hover:text-accent'
              : 'cursor-not-allowed border-line/50 text-text-muted opacity-60'
          "
          :disabled="!canAddStage"
          :aria-disabled="!canAddStage"
          :title="addStageDisabledReason"
          data-testid="add-stage-button"
          @click="addStage"
        >
          <Plus :size="14" :stroke-width="1.6" />
          <span>{{ t("stagesBody.addStage") }}</span>
        </button>
        <p
          v-if="!canAddStage && MULTI_STAGE_ORPHAN"
          class="font-mono text-2xs text-warning"
          data-testid="add-stage-disabled-banner"
        >
          {{ t("stagesBody.addStageBannerWip") }}
          <code class="text-warning/80"
            >MOCK_DEBT.yaml + UI_RUNTIME_REACH.yaml</code
          >
          (Rule #16).
        </p>
      </div>

      <!-- ── R3.7.5 Propulsion ΔV Composer (live preview) ─────────── -->
      <section
        class="min-w-0 max-w-full space-y-3 overflow-x-hidden"
        data-testid="page13-propulsion-composer-section"
      >
        <header class="space-y-1">
          <h3 class="text-sm font-semibold text-text-primary">
            {{ t("stagesBody.composerTitle") }}
          </h3>
          <p class="text-xs text-text-secondary">
            {{ t("stagesBody.composerBody") }}
          </p>
        </header>
        <!--
        J-R7.31.30 (2026-05-25) — Explicit data-testid on the bridge
        instance so e2e tests can find the composer via a single
        selector instead of brittle child-chain queries.
      -->
        <PropulsionComposerPane
          data-testid="page13-propulsion-composer"
        />
      </section>
    </fieldset>

    <!-- ── Footer ─────────────────────────────────────────────── -->
    <WizardFooter :pages="WIZARD_PAGES" :can-continue="canContinue" />
  </div>
</template>
