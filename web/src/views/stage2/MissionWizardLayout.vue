<script setup lang="ts">
/**
 * Stage 2 — Mission wizard shell. Mirrors VehicleWizardLayout (form +
 * per-page right rail that reacts to the current `SimulationScenarioDraft` + the
 * latest solver output) but with the mission-specific nav.
 *
 * Layout (post J-WIZARD-HORIZONTAL-NAV, 2026-06-07 — operator-requested
 * de-cramping mirroring the Vehicle wizard, Rule #94 operator
 * decision-support):
 *
 *   • Top strip (sticky, full-width) — `MissionWizardNav` as a row of
 *     pills (icon + number + shortLabel). Scrolls horizontally on
 *     narrow viewports.
 *   • Below: 12-col grid
 *       - Centre — `lg:col-span-12` when the right rail is hidden,
 *         `lg:col-span-7` otherwise. (Pre-J-WIZARD-HORIZONTAL-NAV the
 *         hidden-rail span was `col-span-9` to compensate for the
 *         3-col left rail; now there is no left rail so the centre
 *         takes the whole row.)
 *       - Right rail (globe / launcher3d) — `lg:col-span-5`.
 *         (Pre-J-WIZARD-HORIZONTAL-NAV `col-span-4`; the +1 column
 *         re-uses the freed space so the Cesium globe + launcher 3D
 *         viewer feel less squeezed.)
 *
 * Phase 3.5.10 — introduced a live Cesium globe in the right rail.
 * J-R7.21.22 — split the right rail into a per-page dispatcher driven
 * by `route.meta.rightRail`:
 *
 *   * `'globe'` (default) — the original Cesium `MissionMap`. Useful
 *     for pages that handle geographic primitives: 2.2 launch site,
 *     2.5 target details, 2.9 trajectory, 2.10 review (and 2.4 / 2.6
 *     / 2.8 keep it as continuity even though they don't strictly
 *     need lat/lon — the operator likes seeing the launch pin).
 *   * `'launcher3d'` — the `LaunchPlatformPreviewRail` (3D viewer +
 *     hotspot overlay + lifecycle scrubber + hotspot info panel).
 *     Used on Page 2.3 where the operator picks a launcher *type*;
 *     lat/lon is locked from Page 2.2 and the globe is irrelevant.
 *   * `'none'` — hide the right rail entirely; the centre column
 *     expands to `lg:col-span-12` so abstract pages (2.1 mission type,
 *     2.7 constraints) use the whole row.
 *
 * Routes set `meta.rightRail` in `router/index.ts`. Pages with no
 * `meta.rightRail` default to `'globe'` for backward compatibility.
 *
 * @req SR-LAUNCH-UI-001
 */
import {
  computed,
  onMounted,
  onUnmounted,
  provide,
  ref,
  watch,
  watchEffect,
} from "vue";
import { storeToRefs } from "pinia";
import { useRoute } from "vue-router";
import { Copy, LibraryBig } from "lucide-vue-next";

import MissionMap from "@/components/cesium/MissionMap.vue";
import MissionWizardNav from "@/components/wizard/MissionWizardNav.vue";
import WizardRouteOutlet from "@/components/wizard/WizardRouteOutlet.vue";
import LaunchPlatformPreviewRail from "@/components/wizard/launchers/LaunchPlatformPreviewRail.vue";
import ScenarioModeBanner from "@/components/wizard/ScenarioModeBanner.vue";
import { STAGE_ICONS } from "@/lib/stage-icons";
import { computeMissionTargetView } from "@/lib/missionTargetPreview";
import {
  D2R,
  R2D,
  greatCircleRangeM,
  initialBearingRad,
} from "@/lib/cesium-projection";
import { useDependenciesStore } from "@/stores/useDependenciesStore";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useMissionVehicleBindingStore } from "@/stores/useMissionVehicleBindingStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useToastStore } from "@/stores/useToastStore";
import { useMissionBaseline } from "@/composables/useMissionBaseline";
import { useDraftDiff } from "@/composables/useDraftDiff";
// J-R7.RULE77.1 — Cross-Tab Coherence (Rule #77). The mission layout
// is the operator-visible surface that surfaces "a sibling tab changed
// the vehicle / its sign state". The vehicle Pinia store rehydrates
// automatically on the cross-tab event (subscriber in
// `useVehicleStore`), the baseline composable re-resolves via its
// `watch(cloneSource)` reactive plumbing — this layout's job is the
// honest TOAST so the operator's confusion ("why did the badges just
// move?") is answered before they reach for support. D-MIS-7 closure.
import {
  subscribeWizardChanges,
  type WizardStateMessage,
} from "@/lib/cross-tab";
import type {
  SimulationScenarioAuthoringPageSlug,
  SimulationScenarioDraft,
  MissionType,
} from "@/types/simulationScenario";
import { SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS } from "@/types/simulationScenario";
import { elevationProvenance, fetchElevation } from "@/api/elevation";
import { t } from "@/i18n/useI18n";
import { WIND_LAYER_SELECTION_KEY } from "@/lib/windProfileSelection";
import { buildMissionConstraintMapOverlay } from "@/lib/missionConstraintPreview";

const route = useRoute();
const deps = useDependenciesStore();
const mission = useSimulationScenarioStore();
const missionVehicleBinding = useMissionVehicleBindingStore();
const scenarioStore = useScenarioStore();
const vehicle = useVehicleStore();

// Page 2.6's form, precise SVG instrument, and Cesium wind column share one
// transient selection. It deliberately lives in the layout (their nearest
// common owner) and never enters the mission draft.
const selectedWindLayerIndex = ref(0);
provide(WIND_LAYER_SELECTION_KEY, selectedWindLayerIndex);

// J-GAP18 — Rule #75 pin must exist during pages 2.1–2.6 (envelope /
// solver / feasibility), not only on Page 2.10 at sign time. Also loads
// the pinned VehicleRecord when the operator picks a different signed
// vehicle than the live Stage-1 store.
let stopMissionVehicleBinding: (() => void) | null = null;

// ── Sandbox Mode (J-MIS.4.2) — Mission diff + baseline (mirrors GNC + Vehicle) ──
//
// Per Rule #23 the diff between the live SimulationScenarioDraft and the frozen per-rocket
// baseline is computed ONCE here and shared with every Stage 2 descendant via
// inject('draftDiff'); `<ModifiedBadge>` (one per modifiable input) +
// `<PageDiffPanel>` (one per page) both read this handle instead of spawning
// their own. The baseline keys off the VEHICLE draft's `cloneSource` — a mission
// is authored against the chosen airframe, so `useMissionBaseline` resolves that
// rocket's verified `recommended_mission` as the baseline (or a fresh scratch
// draft when the rocket has no verified mission / is hand-authored).
//
// `applyRevert` is the decoupled per-field revert applier (J-GNC.3.3): the
// shared `<ModifiedBadge>`/`<PageDiffPanel>` call this injected applier instead
// of importing the mission store, so one component pair serves Vehicle + GNC +
// Mission with zero store coupling (Rule #23 reuse-without-coupling, Rule #24
// extend-by-injection). The vehicle store is accessed lazily inside the
// `cloneSource` getter so Pinia init order stays safe. Additive: the existing
// `provide('wizardSigned')` guard below is untouched.
//
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — mission baseline now keys
// off `physicsLineage.kind === 'library-clone'`, not the raw cloneSource.
// Pre-plan a family-default draft silently set cloneSource so the
// Stage-2 wizard's mission baseline fetched the rep's recommended_mission
// and every operator-typed launch site / target / waypoint flagged as
// "modified from Qabthah1 baseline" — false §54-class diffs. Now the
// baseline is null on family-default + scratch (the composable already
// handles null as "scratch baseline = empty modifiedPaths").
//
// @req SR-DSN-SANDBOX-BASELINE-001 Rule #16 Rule #23
const cloneSource = computed(() => {
  const draft = vehicle.draft;
  return draft.physicsLineage?.kind === "library-clone"
    ? // J-CLONESOURCE-OPT-OUT: library-clone arm only (gated by lineage check above)
      (draft.cloneSource ?? null)
    : null;
});
const { baseline } = useMissionBaseline(cloneSource);
const { draft } = storeToRefs(mission);
// Share the immutable catalog mission with launcher editors so catalog-authored
// values are not mislabeled as manual edits and reset restores the catalog.
provide("missionBaseline", baseline);

// J-MIS.RULE36.TRAJECTORY-DIFF (2026-06-05) — F30 closure for Pages
// 2.6 / 2.7 / 2.8 / 2.9.
//
// The catalog's `recommended_mission` block explicitly does NOT carry
// Stage 2.6-2.9 detail (environment / constraints / success /
// trajectory — see `composers/missionSpecToDraft.ts` line 16-17,
// the SSOT for "what the recommendation actually supplies"). So the
// mission baseline carries `null` for those four sections.
//
// Without this `ignorePrefixes` declaration the diff engine compares
// `current.trajectory = {activeGncReferenceHash: '…', ...}` against
// `baseline.trajectory = null`, fails the "both plain objects" early
// path, and reports the WHOLE subtree as a single modified path. The
// per-page `<PageDiffPanel page-prefix="trajectory">` then shows
// "(1) Modified" forever because the catalog baseline has no generated
// reference identity.
// That is a fabricated "modified from baseline" disclosure (F30,
// Rule #36 output provenance): the diff implies divergence from a
// recommendation that does not exist.
//
// Declaring these four sections as `ignorePrefixes` tells the diff
// engine "no baseline opinion here — do not fabricate one". The
// per-field `<ModifiedBadge>`s under these prefixes stop firing, and
// `<PageDiffPanel>` self-hides (Rule #88 disclosure proximity: an
// empty panel that always says "(0)" is noise, not honesty).
//
// Pages 2.1-2.5 (mission type, launch site, launch setup, target
// type, target details) keep diffing normally — the recommendation
// DOES cover those.
//
// Rule cross-reference: Rule #15 root-cause (engine fix not per-page
// band-aid), Rule #36 output provenance (no fabricated comparison),
// Rule #38 consistency ≠ completeness (the diff was internally
// consistent but completeness-blind), Rule #88 disclosure proximity
// (the panel disappears at the place the disclosure would have
// lied).
const draftDiff = useDraftDiff(draft, baseline, {
  ignorePrefixes: ["trajectory", "environment", "constraints", "success"],
});
provide("draftDiff", draftDiff);
// J-FIX-WIZARD-PATCH-CORRUPTION-X-WIZARDS (2026-06-05) — Rule #15 + Rule #23
// closure for the cross-wizard generalisation gap left open by the original
// J-FIX-WIZARD-PATCH-CORRUPTION (2026-06-05 vehicle-only fix). The 3 shared
// revert consumers (`ModifiedBadge`, `PageDiffPanel`)
// deep-merge the sparse revert patch against THIS wizard's live draft before
// dispatch — without this `provide`, they fall back to `useVehicleStore().draft`
// which DOES NOT contain mission fields like `launchSetup.attitude_deg`. The
// merge then strips every sibling field from the patch (mission draft's
// `launchSetup.{azimuth_deg, window_start, window_end}` all reset to undefined),
// the next `mission.update()` shallow-assign replaces the whole `launchSetup`
// with a one-key stub, and the diff panel renders the stripped siblings as
// `<unset>` (F-WIZ-PATCH on the mission store, reproduced as the user's Stage 2.3
// screenshot showing `b_take_eu` + `b_window_start` → `<unset>`). The injection
// gives the consumers THIS wizard's draft so `mergeRevertPatch` preserves every
// sibling. Mirrors the `applyRevert` injection pattern (J-GNC.3.3 Rule #23
// reuse-without-coupling, Rule #24 extend-by-injection) so a fourth wizard
// (e.g. burn) only needs the 3 provides + zero component edits.
provide("liveDraft", draft);
provide("applyRevert", (patch: Record<string, unknown>) =>
  mission.update(patch as Partial<SimulationScenarioDraft>),
);

// ── Signed-draft guard — exposed to all child pages via provide/inject ──
//
// Mirrors VehicleWizardLayout (Rule #23). A signed mission is frozen: the
// store's `update()` guard (J-R7.53, GAP F) already rejects edits, but
// without a visible signal + disabled inputs the operator types into fields
// that silently ignore them (Rule #31 category 6 — "input looks alive but is
// read-only"). Child pages inject `wizardSigned`, bind `:disabled="isSigned"`,
// and bail their mutation handlers. The banner below gives the global signal
// on every Stage 2 page.
const isSigned = computed(() => mission.signedAt !== null);
const isCatalogReferenceLocked = computed(
  () =>
    scenarioStore.currentScenarioMode === "catalog-reference" ||
    scenarioStore.currentScenarioMeta?.locked === true,
);
const isWizardLocked = computed(
  () => isSigned.value || isCatalogReferenceLocked.value,
);
provide("wizardLocked", isWizardLocked);
// Backward-compatible bridge while older Stage-2 pages still consume
// `wizardSigned` as their generic read-only guard.
provide("wizardSigned", isWizardLocked);
// J-GAP6 — Server-divergence gate (Rule #13 + Rule #3). Block Continue
// in the shared WizardFooter while the mission store's last debounced
// save was rejected, so the operator can't advance over unsaved,
// server-rejected edits (silent UI↔server divergence).
const missionServerRejected = computed(() => mission.serverState === "error");
provide("wizardServerRejected", missionServerRejected);
provide(
  "wizardServerRejectedReason",
  computed(() => mission.lastError),
);
// inputs), exactly like `useVehicleStore` which has NO store-level catalog
// lock. This unblocks the sign WORKFLOW (`ensureCreated` + the vehicle pin)
// in catalog-reference so the operator can sign the catalog as-is → their own
// signed instance, without being forced to fork. Forking remains the gate for
// EDITING data, not for signing. (Pre-fix `setAuthoringLocked(isWizardLocked)`
// froze the store in catalog-reference too → `ensureCreated` no-op'd →
// `signDraftServer` returned null with no error → the misleading
// "Server-side seal failed — reconnect and retry".)
watchEffect(() => {
  mission.setAuthoringLocked(isSigned.value);
});
// J-CAT-SCEN.FORK-NO-DIFF — the wizard now supports exactly two modes
// (locked catalog reference + editable fork); neither shows the yellow
// "modified from baseline" surfaces. Suppress diff for every Stage-2
// child (`<ModifiedBadge>` + `<PageDiffPanel>`) while keeping inputs
// editable in fork mode.
provide(
  "wizardDiffSuppressed",
  computed(() => true),
);

// J-CAT-SIGNED-BINDING — Stage 2 is the first page after a vehicle sign.
// Rebind the active workspace pointer here too, so a refresh/direct return
// from Mission cannot keep treating the signed fork as catalog-reference
// provenance.
//
// J-CAT-FORK-SOLE-GATE — a fork is the SOLE unlock gate. Signing a vehicle
// does NOT imply a fork: a pure catalog-reference vehicle can carry a
// `signedAt`/`serverId` (pre-signed catalog artifact, or an in-place sign)
// without the operator ever forking. Rebinding on `signedAt` alone silently
// detached the catalog lock and opened Mission for editing (F103 mode drift).
// Gate the rebind on `vehicle.isForkWorkspace` so no-fork ⇒ stays locked.
watch(
  [
    () => vehicle.signedAt,
    () => vehicle.serverId,
    () => vehicle.isForkWorkspace,
  ],
  ([signedAt, serverId, isFork]) => {
    if (signedAt !== null && serverId && isFork) {
      scenarioStore.bindCurrentScenarioToSignedVehicle(serverId);
    }
  },
  { immediate: true },
);

watchEffect(() => {
  deps.setActive("mission");
});

onMounted(() => {
  stopMissionVehicleBinding = missionVehicleBinding.startWatching();
  void (async () => {
    if (isWizardLocked.value) return;
    if (mission.serverId) {
      await mission.rehydrateServerRecord();
      return;
    }
    await mission.ensureCreated();
  })();
});

// ── J-R7.RULE77.1 — Cross-Tab Coherence (Rule #77) — operator toast ───
//
// The vehicle / mission stores already rehydrate themselves on every
// cross-tab event (subscriber inside each `defineStore` setup). What
// the operator NEEDS in addition to the silent rehydration is a
// VISIBLE signal — D-MIS-7's scenario opens with the operator looking
// at their mission diff badges and watching them shift without
// touching anything; pre-fix the only way to learn why was to inspect
// the Vue devtools or guess.
//
// We subscribe at mount + unsubscribe at unmount so the toast fires
// only while the mission wizard is visible (a closed wizard tab
// doesn't need a toast about a vehicle change in some OTHER tab).
//
// Ordinary draft-transition details remain advisory. Signing transitions are
// different: browser traffic is only an invalidation hint. We re-fetch the
// exact VehicleRecord and announce a signed/unsigned state only after the
// server confirms it, so a forged storage event cannot create an operator-
// facing signing claim.
const toasts = useToastStore();
let crossTabSubscriberActive = true;

async function surfaceVerifiedVehicleAuthorityChange(
  msg: WizardStateMessage,
): Promise<void> {
  if (msg.recordId !== vehicle.serverId) return;
  const verified = await vehicle.rehydrateServerRecord();
  if (
    !crossTabSubscriberActive ||
    !verified ||
    vehicle.serverId !== msg.recordId
  ) {
    return;
  }
  if (msg.kind === "signed" && vehicle.hasVerifiedSignature) {
    toasts.warning(
      "Vehicle signed in another tab",
      "The server confirmed that this mission's vehicle is signed. The upstream GNC indicator now reflects that verified record.",
    );
    return;
  }
  if (msg.kind === "unsigned" && vehicle.signedAt === null) {
    toasts.info(
      "Vehicle is unsigned",
      "The server confirmed that this mission's vehicle is unsigned. The upstream GNC indicator has been refreshed.",
    );
  }
}

const unsubscribeCrossTab = subscribeWizardChanges((msg) => {
  if (msg.store === "vehicle" && msg.kind === "clone-source-changed") {
    const fromLabel = msg.fromValue ?? "(scratch)";
    const toLabel = msg.toValue ?? "(scratch)";
    toasts.warning(
      "Vehicle changed in another tab",
      `Vehicle: ${fromLabel} → ${toLabel}. Your mission baseline has been refreshed; re-check any unsaved edits.`,
    );
    return;
  }
  if (msg.store === "vehicle" && msg.kind === "signed") {
    void surfaceVerifiedVehicleAuthorityChange(msg);
    return;
  }
  if (msg.store === "vehicle" && msg.kind === "unsigned") {
    void surfaceVerifiedVehicleAuthorityChange(msg);
    return;
  }
});

onUnmounted(() => {
  crossTabSubscriberActive = false;
  unsubscribeCrossTab();
  stopMissionVehicleBinding?.();
  stopMissionVehicleBinding = null;
});

// ── J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency) ────
//
// Auto-stamp every authoring-page visit into the draft's
// `visitedPages` set. We watch the route slug (rather than wiring 9
// `onMounted` hooks across 9 page files — Rule #23 single-helper
// instead of per-page copy-paste) so a future page addition only
// needs to extend `SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS` + the Python
// `MISSION_AUTHORING_PAGES` to be picked up here.
//
// The `review` slug is intentionally NOT in
// `SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS` — visiting it IS the sign action
// (operator opens Page 2.10 ⇒ clicks Sign), so counting it would be
// tautological + would make every signed mission's ratio
// trivially 1.0 even without any other page visits. The store's
// `recordVisit` validator rejects unknown slugs so this filter is
// belt-and-braces.
const AUTHORING_SLUG_SET = new Set<string>(SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS);

watch(
  () => route.meta?.wizardSlug as string | undefined,
  (slug) => {
    if (!slug || !AUTHORING_SLUG_SET.has(slug)) return;
    mission.recordVisit(slug as SimulationScenarioAuthoringPageSlug);
  },
  { immediate: true },
);

const currentTitle = computed(
  () => (route.meta?.title as string | undefined) ?? "Mission",
);
const MissionIcon = STAGE_ICONS.mission;
const MISSION_TYPE_TITLE_KEYS: Record<MissionType, string> = {
  ballistic: "missionTypeBody.ballisticTitle",
  glide: "missionTypeBody.glideTitle",
  cruise: "missionTypeBody.cruiseTitle",
  intercept: "missionTypeBody.interceptTitle",
  "data-collection": "missionTypeBody.dataTitle",
};
const missionDisplayTitle = computed(() => {
  const missionType = mission.draft.missionType;
  if (!missionType) return t("wizardChrome.untitledMission");
  const titleKey = MISSION_TYPE_TITLE_KEYS[missionType];
  return titleKey ? t(titleKey) : missionType;
});

// ── Right-rail mode (J-R7.21.22) ─────────────────────────────────────────
//
// Routes declare their right-rail mode via `meta.rightRail`. We default
// to `'globe'` so pre-existing pages without the meta keep their old
// behaviour. The centre column widens when the rail is hidden so
// abstract pages (mission type, constraints) get the full canvas.
type RightRailMode = "globe" | "launcher3d" | "none";

const rightRailMode = computed<RightRailMode>(() => {
  const meta = route.meta?.rightRail as RightRailMode | undefined;
  return meta ?? "globe";
});

const isEnvironmentPage = computed(
  () => (route.meta?.wizardSlug as string | undefined) === "environment",
);

const hasLauncherType = computed(
  () => mission.draft.launchMode?.launcher_type != null,
);

const launcher3dActionStatus = computed(() => {
  return hasLauncherType.value
    ? t("launchSetupBody.actionStatusReady")
    : t("launchSetupBody.actionStatusPick");
});

const launcher3dActionStatusGlyph = computed<"●" | "○">(() => {
  return hasLauncherType.value ? "●" : "○";
});

// J-WIZARD-HORIZONTAL-NAV (2026-06-07) — the left rail is gone, so the
// centre takes the WHOLE row when no right rail is present (was
// `lg:col-span-9` pre-fix because the 3-col left rail consumed the
// remainder). When a right rail is present, centre + rail share the
// row 7+5 (was 5+4 pre-fix; the +1 each comes from the freed left
// rail cols). Mirrors the Vehicle wizard reflow ratio.
const centreColSpan = computed(() =>
  rightRailMode.value === "none" || isEnvironmentPage.value
    ? "lg:col-span-12"
    : "lg:col-span-7",
);

const rightRailClass = computed(() =>
  rightRailMode.value === "launcher3d"
    ? "hidden lg:block lg:col-span-5"
    : "col-span-12 lg:col-span-5",
);

// ── Derived props for MissionMap ──────────────────────────────────────────

const launchForMap = computed(() => {
  const ls = mission.draft.launchSite;
  if (!ls) return null;
  const geoidUndulationM = ls.elevationProvenance?.geoidUndulationM;
  return {
    lat: ls.lat_deg,
    lon: ls.lon_deg,
    alt: ls.alt_m,
    heightMode: ls.altitudeMode ?? "absolute",
    altHae:
      ls.altitudeMode === "ground" && geoidUndulationM != null
        ? ls.alt_m + geoidUndulationM
        : undefined,
  };
});

// ── J-MIS.TARGET-PREVIEW.1 — kind-aware globe target marker ──────────────
//
// Pre-fix the right rail's MissionMap got a simple `{lat, lon, alt}` target
// computed from `mission.draft.target`. On Page 2.4 ("Target type"), that
// field is `null` until the operator types coordinates on Page 2.5 → the
// map showed nothing for any type pick, even though picking "moving" vs
// "stationary" vs "area" is a categorically different decision. The
// operator's complaint that founded this work: "if I pick a moving
// target, I want to understand that visually — likewise aerial / ship /
// ground / missile too."
//
// `computeMissionTargetView` (pure, unit-tested in
// `lib/__tests__/missionTargetPreview.spec.ts`) closes the loop by
// returning a richer `MissionTargetView` the map renders with a distinct
// icon family per kind + per sub-kind:
//
//   * authored  → real coords on Page 2.5 → solid marker + proper icon.
//   * schematic → type picked + no coords yet → dashed marker placed
//                 30 km downrange of the launch site, in the launch
//                 azimuth direction, with a "(preview)" label suffix
//                 so the operator cannot mistake it for an authored
//                 aim point (Rule #36 honesty contract).
//
// The launch site comes from `mission.draft.launchSite`; the schematic
// azimuth comes from `mission.draft.launchSetup.azimuth_deg` (Page 2.3),
// falling back to due-north when nothing is set yet.
const targetViewForMap = computed(() =>
  computeMissionTargetView(
    mission.draft.targetType,
    mission.draft.target,
    mission.draft.launchSite,
    mission.draft.launchSetup,
  ),
);

const mapPathSummary = computed(() => {
  const launch = launchForMap.value;
  const target = targetViewForMap.value;
  if (!launch || !target) return null;
  const launchLatRad = launch.lat * D2R;
  const launchLonRad = launch.lon * D2R;
  const targetLatRad = target.lat_deg * D2R;
  const targetLonRad = target.lon_deg * D2R;
  return {
    rangeKm:
      greatCircleRangeM(
        launchLatRad,
        launchLonRad,
        targetLatRad,
        targetLonRad,
      ) / 1000,
    bearingDeg:
      initialBearingRad(
        launchLatRad,
        launchLonRad,
        targetLatRad,
        targetLonRad,
      ) * R2D,
  };
});

// ── Click-to-pick on the globe (J-MIS.MAP-PICK) ───────────────────────────
//
// On Page 2.2 (launch-site) and Page 2.5 (target-details), a map click
// writes the picked lat/lon into the mission draft AND fetches the
// ground elevation from the backend's offline DEM so alt_m is auto-
// filled. Other pages render the globe read-only. The handler respects
// `isWizardLocked` so a signed or catalog-locked mission is never
// mutated by a click.
const pickEnabled = computed(() => {
  if (isWizardLocked.value) return false;
  const slug = route.meta?.wizardSlug as string | undefined;
  return slug === "launch-site" || slug === "target-details";
});

// Page 2.5 links to the durable public-landmark catalogue. The catalogue is a
// sourced reference surface with source provenance; opening it never mutates
// the mission target.
const showPublicLandmarkCatalogue = computed(
  () => (route.meta?.wizardSlug as string | undefined) === "target-details",
);

// Page 2.5 is the only context where authored stationary radius/CEP controls
// belong. MissionMap remains router/store-agnostic and receives this explicit
// context flag plus the pure target view model.
const targetAccuracyMode = computed(
  () => (route.meta?.wizardSlug as string | undefined) === "target-details",
);

const isConstraintsPage = computed(
  () => (route.meta?.wizardSlug as string | undefined) === "constraints",
);

// Page 2.7 passes only authored qualification-limit geometry into the shared map. The
// target range is used solely as a visible corridor extent when max range is
// disabled; it never becomes a configured limit.
const constraintOverlayForMap = computed(() => {
  if (!isConstraintsPage.value) return null;
  return buildMissionConstraintMapOverlay(
    mission.draft.constraints,
    mission.draft.launchSetup?.azimuth_deg,
    mapPathSummary.value ? mapPathSummary.value.rangeKm * 1000 : 0,
  );
});

// Launch-site area scan is offered only on the launch-site page. It never
// mutates the draft by itself — it only ranks candidate emplacements; the
// operator selects one (which then flows through onMapPick, respecting
// isWizardLocked). So it stays available even on a locked mission as a
// read-only siting advisory.
const allowSiteScan = computed(
  () => (route.meta?.wizardSlug as string | undefined) === "launch-site",
);

// Firing azimuth fed to the launch-site scan for downrange crest clearance.
// Comes from Page 2.3 launch setup; null when unset (crest criterion skipped).
const launchScanAzimuthDeg = computed<number | null>(() => {
  const az = mission.draft.launchSetup?.azimuth_deg;
  return typeof az === "number" && Number.isFinite(az) ? az : null;
});

const pickHintKey = computed(() => {
  const slug = route.meta?.wizardSlug as string | undefined;
  if (slug === "launch-site") return "missionMap.clickToSetLaunch";
  if (slug === "target-details") return "missionMap.clickToSetTarget";
  return null;
});

async function onMapPick({
  lat,
  lon,
  alt,
}: {
  lat: number;
  lon: number;
  alt: number;
}) {
  if (isWizardLocked.value) return;
  const slug = route.meta?.wizardSlug as string | undefined;

  void alt;
  const pickedTarget = slug === "target-details" ? mission.draft.target : null;

  // Air/missile targets keep their explicitly authored absolute altitude; a
  // horizontal map pick changes only lat/lon. Requiring terrain here would
  // incorrectly turn an airborne target into a ground target (or block the
  // pick when an unrelated terrain tile is unavailable).
  if (
    pickedTarget?.type === "moving" &&
    pickedTarget.vehicle !== "ground" &&
    pickedTarget.vehicle !== "ship"
  ) {
    mission.update({
      target: {
        ...pickedTarget,
        initial_lat_deg: lat,
        initial_lon_deg: lon,
        altitudeMode: "absolute",
        elevationProvenance: null,
      },
    });
    return;
  }

  const requiresTerrain =
    slug === "launch-site" ||
    pickedTarget?.type === "stationary" ||
    (pickedTarget?.type === "moving" &&
      (pickedTarget.vehicle === "ground" || pickedTarget.vehicle === "ship")) ||
    (pickedTarget?.type === "area" && pickedTarget.shape === "circle");
  if (!requiresTerrain) return;

  const terrain = await fetchElevation(lat, lon);
  if (terrain === null || !terrain.authoritative) {
    toasts.warning(
      "تعذّر تثبيت ارتفاع أرض موثوق",
      "لم يُحفظ اختيار الخريطة لأن مصدر SRTM أو مرجع الارتفاع غير متاح. أعد المحاولة أو أدخل ارتفاعاً مطلقاً يدوياً.",
    );
    return;
  }
  const elevM = terrain.alt_m;
  const provenance = elevationProvenance(terrain);

  if (slug === "launch-site") {
    const ls = mission.draft.launchSite;
    mission.update({
      launchSite: ls
        ? {
            ...ls,
            lat_deg: lat,
            lon_deg: lon,
            alt_m: elevM,
            altitudeMode: "ground",
            elevationProvenance: provenance,
          }
        : {
            siteName: "Custom",
            country: null,
            lat_deg: lat,
            lon_deg: lon,
            alt_m: elevM,
            altitudeMode: "ground",
            elevationProvenance: provenance,
          },
    });
    return;
  }
  if (slug === "target-details") {
    const tgt = pickedTarget;
    if (!tgt) return;
    if (tgt.type === "stationary") {
      mission.update({
        target: {
          ...tgt,
          lat_deg: lat,
          lon_deg: lon,
          alt_m: elevM,
          altitudeMode: "ground",
          elevationProvenance: provenance,
        },
      });
    } else if (tgt.type === "moving") {
      mission.update({
        target: {
          ...tgt,
          initial_lat_deg: lat,
          initial_lon_deg: lon,
          initial_alt_m: elevM,
          altitudeMode: "ground" as const,
          elevationProvenance: provenance,
        },
      });
    } else if (tgt.type === "area" && tgt.shape === "circle") {
      const geom = [...tgt.geometry];
      geom[0] = lat;
      geom[1] = lon;
      mission.update({
        target: {
          ...tgt,
          geometry: geom,
          centerAltM: elevM,
          altitudeMode: "ground",
          elevationProvenance: provenance,
        },
      });
    }
  }
}
</script>

<template>
  <div class="space-y-4">
    <!--
      Header — single-line compact layout (J-WIZARD-COMPACT-HEADER
      2026-06-08, mirrors VehicleWizardLayout). Breadcrumb · icon ·
      title on one baseline; description in icon tooltip + sr-only.
      Pre-fix ~225px vertical chrome → ~50px post-fix.
    -->
    <header
      class="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line pb-3"
    >
      <div class="flex items-center gap-2 text-2xs text-text-muted">
        <span>{{ t("nav.pipelineCounter", { done: 2, total: 8 }) }}</span>
        <span class="opacity-40">·</span>
        <span class="text-accent">{{
          t("pipeline.stages.mission.title")
        }}</span>
      </div>
      <span
        class="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-graphite-surface text-accent ring-1 ring-white/5"
        :title="t('pipeline.stages.mission.description')"
        aria-hidden="true"
      >
        <component :is="MissionIcon" :size="18" :stroke-width="1.5" />
      </span>
      <h1
        class="min-w-0 font-display text-xl font-light leading-[1.35] text-text-primary"
        data-testid="mission-wizard-title"
      >
        <span class="block min-w-0 truncate pb-0.5">{{
          missionDisplayTitle
        }}</span>
      </h1>
      <ScenarioModeBanner inline />
      <span class="sr-only">{{
        t("pipeline.stages.mission.description")
      }}</span>
    </header>

    <!-- Signed-draft banner — visible on every page when the record is frozen -->
    <div
      v-if="isSigned"
      class="flex items-center gap-3 rounded-lg border border-warning/30 bg-warning/[0.04] px-4 py-3 text-2xs text-warning"
      data-testid="mission-signed-banner"
    >
      <span>{{ t("wizardChrome.signedFrozen") }}</span>
      <button
        type="button"
        class="inline-flex items-center gap-1.5 rounded-md border border-warning/40 bg-warning/[0.10] px-3 py-1.5 font-medium text-warning transition-colors hover:bg-warning/[0.18]"
        data-testid="mission-clone-to-edit-button"
        :aria-label="t('wizardChrome.cloneToEdit')"
        @click="mission.cloneToEdit()"
      >
        <Copy class="h-3.5 w-3.5" />
        <span>{{ t("wizardChrome.cloneToEdit") }}</span>
      </button>
    </div>

    <!-- ════════════════════════════════════════════════════════════════
         TOP STRIP — wizard sub-step nav (horizontal row)
         (J-WIZARD-HORIZONTAL-NAV 2026-06-07)

         Sticky to the viewport top so the operator never loses the
         sub-step landmarks while scrolling through long forms. The
         row scrolls horizontally on its own when the viewport is too
         narrow for all 10 pills. Mirrors the Vehicle wizard pattern.
         ════════════════════════════════════════════════════════════ -->
    <!--
      J-WIZARD-COMPACT-HEADER (2026-06-08) — the visible "Wizard pages"
      label above this row was removed. The existing `aria-label` on
      this `<nav>` element already announces the role to screen readers
      (Rule #23 single source). Mirrors VehicleWizardLayout closure.
    -->
    <nav
      class="sticky top-16 z-20 -mx-4 !mt-2 border-b border-line bg-graphite-deeper/95 px-4 py-2 backdrop-blur supports-[backdrop-filter]:bg-graphite-deeper/80"
      :aria-label="
        t('wizardChrome.navAriaLabel', {
          stageTitle: t('pipeline.stages.mission.title'),
          pageTitle: currentTitle,
        })
      "
    >
      <MissionWizardNav orientation="horizontal" />
    </nav>

    <!-- ── Grid ──────────────────────────────────────────────── -->
    <div class="grid grid-cols-12 gap-x-6 gap-y-10">
      <!-- Centre — current page form. Width adapts to whether the
           right rail is rendered (col-span-12 when none, col-span-7
           when globe / launcher3d). -->
      <main
        class="col-span-12 min-h-[60vh]"
        :class="centreColSpan"
        :data-rail-mode="rightRailMode"
      >
        <WizardRouteOutlet />
      </main>

      <!-- Right rail — per-page dispatcher (J-R7.21.22).
           Hidden entirely when `meta.rightRail === 'none'`. -->
      <aside
        v-if="rightRailMode !== 'none' && !isEnvironmentPage"
        :class="rightRailClass"
        :data-testid="`mission-right-rail-${rightRailMode}`"
      >
        <div class="lg:sticky lg:top-20">
          <!-- ── 'globe' mode — live Cesium globe (Phase 3.5.10) ── -->
          <template v-if="rightRailMode === 'globe'">
            <div class="mb-4 flex items-center justify-between">
              <div class="text-2xs text-text-muted">Globe</div>
              <div class="text-2xs text-accent">
                <span
                  v-if="
                    launchForMap && targetViewForMap?.variant === 'authored'
                  "
                >
                  ● live
                </span>
                <span
                  v-else-if="
                    launchForMap && targetViewForMap?.variant === 'schematic'
                  "
                >
                  ◐ preview
                </span>
                <span v-else-if="launchForMap">◐ launch only</span>
                <span v-else>○ waiting</span>
              </div>
            </div>
            <p
              v-if="pickHintKey"
              class="mb-2 text-2xs text-accent"
              data-testid="map-pick-hint"
            >
              {{ t(pickHintKey) }}
            </p>
            <div class="relative">
              <MissionMap
                :launch="launchForMap"
                :target-view="targetViewForMap"
                :target-accuracy-mode="targetAccuracyMode"
                :constraint-overlay="constraintOverlayForMap"
                :show-trajectory="true"
                :pick-enabled="pickEnabled"
                :allow-site-scan="allowSiteScan"
                :launch-azimuth-deg="launchScanAzimuthDeg"
                height="380px"
                @pick="onMapPick"
              />
              <RouterLink
                v-if="showPublicLandmarkCatalogue"
                :to="{ name: 'landmarks.catalog' }"
                class="absolute start-2 z-10 inline-flex items-center gap-1.5 rounded-md bg-black/70 px-2.5 py-1.5 text-2xs font-medium text-accent shadow-lg ring-1 ring-accent/30 transition hover:bg-black/85 focus:outline-none focus:ring-2 focus:ring-accent"
                :class="targetAccuracyMode ? 'bottom-2' : 'top-2'"
                data-testid="open-public-landmarks-catalogue"
              >
                <LibraryBig :size="14" :stroke-width="1.75" />
                {{ t("landmarks.openFromMission") }}
              </RouterLink>
            </div>
            <p class="mt-3 text-2xs leading-relaxed text-text-muted">
              <template v-if="mission.draft.launchSite">
                Launch:
                <span class="font-mono text-text-secondary">
                  {{ mission.draft.launchSite.lat_deg.toFixed(4) }}°,
                  {{ mission.draft.launchSite.lon_deg.toFixed(4) }}°,
                  {{ mission.draft.launchSite.alt_m.toFixed(0) }} m
                </span>
              </template>
              <template v-else>
                Pick a launch site to see the geometry.
              </template>
              <template v-if="targetViewForMap">
                <br />
                Target:
                <span class="font-mono text-text-secondary">
                  {{ targetViewForMap.lat_deg.toFixed(4) }}°,
                  {{ targetViewForMap.lon_deg.toFixed(4) }}°,
                  {{ targetViewForMap.alt_m.toFixed(0) }} m
                </span>
                <span
                  v-if="targetViewForMap.variant === 'schematic'"
                  class="ml-1 text-warning"
                >
                  (preview)
                </span>
              </template>
              <template v-if="mapPathSummary">
                <br />
                <span
                  data-testid="map-path-estimate-label"
                  :title="
                    isCatalogReferenceLocked
                      ? 'Display-only spherical-Earth estimate; the sealed catalog firing-frame reference remains authoritative.'
                      : 'Display-only spherical-Earth estimate from the authored map coordinates.'
                  "
                >
                  Map estimate (spherical Earth<span
                    v-if="isCatalogReferenceLocked"
                    >; not the sealed firing-frame reference</span
                  >):
                </span>
                <span class="font-mono text-text-secondary">
                  {{ mapPathSummary.rangeKm.toFixed(3) }} km,
                  {{ mapPathSummary.bearingDeg.toFixed(3) }}° initial true
                  bearing
                </span>
              </template>
              <!-- J-MIS.TARGET-PREVIEW.1 — explain the schematic preview
                   inline (Rule #88 disclosure proximity) so the operator
                   reads "preview" next to the marker it describes, not
                   in some banner above. -->
              <template v-if="targetViewForMap?.variant === 'schematic'">
                <br />
                <span class="text-text-muted">
                  Target preview ({{
                    targetViewForMap.subKind ?? targetViewForMap.kind
                  }}) — placed at the default downrange offset. Enter
                  coordinates on Page 2.5 to pin the real aim point.
                </span>
              </template>
            </p>
          </template>

          <!-- ── 'launcher3d' mode — launcher viewer (J-R7.21.22) ── -->
          <template v-else-if="rightRailMode === 'launcher3d'">
            <div class="mb-4 flex items-center justify-between">
              <div class="text-2xs text-text-muted">
                {{ t("launchSetupBody.launcherPreview") }}
              </div>
              <div class="text-2xs text-accent">
                <span
                  >{{ launcher3dActionStatusGlyph }}
                  {{ launcher3dActionStatus }}</span
                >
              </div>
            </div>
            <LaunchPlatformPreviewRail />
          </template>
        </div>
      </aside>
    </div>
  </div>
</template>
