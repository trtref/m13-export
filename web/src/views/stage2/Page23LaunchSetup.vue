<script setup lang="ts">
/**
 * Stage 2.3 — Launch Platform (DESIGN_VISION §4 + LAUNCH_PLATFORM_PLAN).
 *
 * **J-R7.21.15** widened this page from "Launch setup" (tower attitude
 * + window) to "Launch platform". The page hosts the canonical
 * 10-archetype `LauncherTypePicker` + the per-archetype
 * `BaseLauncherForm`. The tower-geometry fields (attitude / azimuth /
 * launch window) live at the bottom and supply the ground-launch
 * initial condition.
 *
 * **J-R7.21.21-F2** wired attitude / azimuth into the Stage 4 Verify
 * quick-run (`useSimStore` → `/api/runs`), closing an F12 partial
 * runtime-reach gap: previously only a separate compiler path consumed
 * them, while the Verify run derived its launch
 * angle from the Stage 2.9 trajectory shape or the family default —
 * silently ignoring the displayed attitude. Precedence is now
 * `Stage 2.9 engagement solution > Page 2.3 attitude/azimuth > family
 * default`; the page's default elevation is family-aware
 * (getDefaultLaunchAngleDeg) so an untouched visit reproduces the
 * family default bit-exactly. Mapping: launch_pitch_deg = elevation_deg,
 * launch_heading_deg = azimuth (mirrors the backend launch-angle conversion).
 *
 * **J-LAUNCH-ELEVATION-UNIFY (2026-06-12)** — supersedes the 2026-06-05
 * page-local conversion. There is now ONE convention end-to-end:
 * `elevation_deg` = ° from HORIZONTAL (90 = straight up), the standard
 * artillery + missile quadrant angle (also matches the PX4 Euler
 * convention where pitch = 0 is horizontal). The field is named
 * `elevation_deg` everywhere — the 38 catalog YAMLs, Python
 * `LaunchSetupSpec.elevation_deg`, the scenario compiler, the
 * C++ `launch_elevation_deg` struct, and the
 * `launch_pitch_deg = elevation_deg` wire mapping all agree (Rule #14 schema
 * parity, no frame conversion anywhere). This page reads/writes
 * `elevation_deg` DIRECTLY, clamped to the [1, 90] elevation envelope
 * (1° = near-horizontal, 90° = perfectly vertical).
 *
 * **J-R7.21.21-F1** — launch-window honesty (Rule #16 / #36, Finding #1 of
 * the Page 2.3 Rule #31 deep inspection). The window (`window_start` /
 * `window_end`) is operations-layer metadata (Rule #4 layer 8): it is recorded
 * in `mission.yaml` and surfaced in the Stage 2.10 review, but it has NO
 * physics consumer — the 6-DOF run always launches at t = 0. The old copy
 * ("the engine treats the launch as immediate-on-command") implied a runtime
 * behaviour that does not exist. The copy now states the truth, an
 * operator-visible `windowInvalid` warning mirrors the backend `_window_order`
 * validators (on `missions.LaunchSetupSpec`), and
 * the reach is documented in `UI_RUNTIME_REACH.yaml::mission-launch-window`.
 *
 * **J-R7.21.22** moved the 3D launcher preview (composer + hotspot
 * overlay + lifecycle scrubber + hotspot info panel) out of this page
 * and into `LaunchPlatformPreviewRail.vue`, which the
 * `MissionWizardLayout` shell now mounts on the right rail when
 * `route.meta.rightRail === 'launcher3d'`. Two reasons:
 *
 *   1. The shell previously hard-coded a Cesium globe in the right
 *      rail for every Stage 2 page. The globe is irrelevant on Page
 *      2.3 because lat/lon is locked from Page 2.2 — the operator is
 *      picking a launcher *type* here. The rail now delegates to the
 *      launcher viewer instead, freeing the operator from a 33%-of-
 *      screen passive map.
 *   2. The viewer was crammed inside the form column at
 *      `max-w-5xl + lg:grid-cols-[1fr_18rem]`, leaving ~448 px of
 *      width on a 1080p screen. Hosting it on the rail (sticky 4/12
 *      columns) gives it ~33% of the viewport with the operator's
 *      eye-line, a sticky-on-scroll surface, and direct adjacency to
 *      the picker.
 *
 * Page 2.3 now owns only its form responsibilities: archetype picker,
 * launch-mode compatibility gate, Rule #18 catalog recommendation,
 * per-archetype config form, attitude / azimuth / launch-window. The viewer
 * surface is independent.
 *
 * **J-R7.21.21-F4** — signed/frozen affordance (Rule #31 category 6).
 * `MissionWizardLayout` provides `wizardSigned`; when the mission is signed
 * every input here is `:disabled` and the launcher picker is fully frozen
 * (all archetypes disabled + a "signed" tooltip), and the mutation handlers
 * (`patch` / `selectLauncherType`) + the default-materialising `watchEffect`
 * bail. The store's `update()` guard (J-R7.53) is the backstop; this is the
 * operator-visible signal so frozen fields don't look editable. Mirrors
 * Page 1.2 / Page 1.7 (Rule #23).
 *
 * The wizard slug stays `launch-setup` (URL stability across releases).
 *
 * @req SR-LAUNCH-UI-001 SR-LAUNCH-TAX-001
 */
import { computed, inject, onMounted, ref, watch, watchEffect } from "vue";
import type { Ref } from "vue";
import {
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  Compass,
  Crosshair,
  Loader2,
  Lock,
  Navigation,
  RefreshCw,
  ShieldCheck,
} from "lucide-vue-next";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import ModifiedBadge from "@/components/wizard/ModifiedBadge.vue";
import PageDiffPanel from "@/components/wizard/PageDiffPanel.vue";
import CompassHeadingDial from "@/components/wizard/CompassHeadingDial.vue";
import { t } from "@/i18n/useI18n";
import LauncherTypePicker from "@/components/wizard/launchers/LauncherTypePicker.vue";
import BaseLauncherForm from "@/components/wizard/launchers/BaseLauncherForm.vue";
import LaunchPlatformPreviewRail from "@/components/wizard/launchers/LaunchPlatformPreviewRail.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useMissionVehicleBindingStore } from "@/stores/useMissionVehicleBindingStore";
import { useRocketStore } from "@/stores/useRocketStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { freshLaunchModeSpec, SIMULATION_SCENARIO_PAGES } from "@/types/simulationScenario";
import type { LaunchModeSpec, LaunchSetupSpec } from "@/types/simulationScenario";
import { LAUNCHER_ARCHETYPES, type LauncherArchetype } from "@/types/rocket";
import { getDefaultLaunchAngleDeg } from "@/composers/familyDesignProfile";
import {
  isMissionOwnedLauncherConfigReady,
  reconcileLauncherConfig,
  switchLauncherArchetype,
} from "@/composers/launcherTypeTransition";
// J-LAUNCH-ELEVATION-UNIFY (2026-06-12) — the whole system now stores
// launch elevation (° from HORIZONTAL) natively, so this page no longer
// converts frames. It only clamps the operator's input to the [1, 90]
// envelope and formats the badge (Rule #23 single source of truth).
import {
  clampElevationDeg,
  formatElevationDeg,
  wrapAzimuthDeg,
} from "@/lib/launchElevation";
import {
  physicalLaunchHeadingDeg,
  resolveLaunchAzimuth,
} from "@/lib/launchAzimuth";
import { fetchLauncherList, type LauncherEntry } from "@/api/launchers";

const mission = useSimulationScenarioStore();
const physics = useMissionVehicleBindingStore();
const rocketStore = useRocketStore();
const scenarioStore = useScenarioStore();

// J-R7.21.21-F4 — signed/frozen read-only state, provided by
// MissionWizardLayout (Rule #23, mirrors VehicleWizardLayout/Page 1.2). When
// the mission is signed the store's update() guard already rejects edits; this
// makes the inputs visibly read-only (`:disabled`) + bails the local mutation
// handlers so the operator gets an honest signal instead of typing into fields
// that silently ignore them (Rule #31 category 6).
const isSigned = inject<Ref<boolean>>(
  "wizardSigned",
  computed(() => false),
);
const isCatalogReferenceReadOnly = computed(
  () => isSigned.value && mission.signedAt === null,
);

// J-LAUNCH-CATALOG-SEED-LOUD (2026-06-30) — closes a blank-page defect
// in the LOCKED CATALOG REFERENCE path. Pre-fix:
//   1. `onMounted` called `propertiesFor(sourceRocketId)` with NO `.catch`
//      (unlike every other call site, e.g. line ~391 + GncControlCard +
//      Page 2.1/2.2 — Rule #13 silent swallow). A 404 / network blip /
//      deleted-rocket rejection vanished with no trace.
//   2. The `watchEffect` seed branch treated "properties not yet cached"
//      as "defer forever" (`return;`) but never distinguished LOADING
//      from FAILED — so a failed fetch left `launchSetup === null`
//      permanently, and the page (`<div v-if="setup">` with no v-else)
//      rendered NOTHING, forever, with no error surfaced.
//
// Root-cause fix (Rule #15 — not a band-aid): the catalog seed is now a
// tri-state machine. We track the fetch outcome in `catalogLoadState`
// (idle | loading | loaded | failed) and the watchEffect decides per
// state instead of on a null-cache probe. A bounded timeout
// (`CATALOG_SEED_TIMEOUT_MS`) is the last-resort escape so a hung
// network can never freeze the page either. On FAILED or timeout the
// watchEffect seeds the family default EXPLICITLY (no shadow), and the
// template renders an honest amber banner naming the failure — the
// page is never blank (Rule #13 DAL C/D: fallbacks allowed when VISIBLE).
type CatalogLoadState = "idle" | "loading" | "loaded" | "failed";
const catalogLoadState = ref<CatalogLoadState>("idle");
// J-MIS-CATALOG-SEED-DEDUP — a one-shot guard so the fallback-to-default
// seed fires at most once per mount. Without it, a slow-then-failed fetch
// could race the timeout and write twice. The store's signed guard is the
// authoritative backstop; this keeps the local seed idempotent.
const catalogSeedAttemptedFor = ref<string | null>(null);

// Bounded escape hatch. Catalog properties are tiny JSON; anything beyond
// this is a hung connection, and the operator deserves the page back with a
// visible warning rather than a perpetual spinner. Generous enough to never
// trip on a cold backend, tight enough that a human never waits "forever".
const CATALOG_SEED_TIMEOUT_MS = 8000;

onMounted(() => {
  const sourceRocketId = scenarioStore.currentScenarioMeta?.sourceRocketId;
  if (sourceRocketId && !rocketStore.propertiesById[sourceRocketId]) {
    catalogLoadState.value = "loading";
    catalogSeedAttemptedFor.value = sourceRocketId;
    // Capture the fetch outcome — this was the silent-swallow root cause.
    // Rule #13: a rejected fetch must surface, not vanish. We record it in
    // `catalogLoadState` so the watchEffect + the template both react.
    rocketStore
      .propertiesFor(sourceRocketId)
      .then((props) => {
        catalogLoadState.value =
          props != null && rocketStore.propertiesById[sourceRocketId] != null
            ? "loaded"
            : "failed";
      })
      .catch(() => {
        catalogLoadState.value = "failed";
      });
    // Bounded escape: a hung connection must not freeze the page forever.
    // After the window we flip to "failed" so the seed + banner fire.
    window.setTimeout(() => {
      if (catalogLoadState.value === "loading") {
        catalogLoadState.value = "failed";
      }
    }, CATALOG_SEED_TIMEOUT_MS);
  }
  void loadLauncherValidation(false);
});

watchEffect(() => {
  // Gate the seed on the CANONICAL signed state (`mission.signedAt`),
  // NOT on the broader injected `wizardSigned` flag. `wizardSigned` is
  // also true for a LOCKED CATALOG REFERENCE (a read-only view of a
  // `recommended_mission` projection), where bailing here would leave
  // the form blank (`<div v-if="setup">` hides everything) when the
  // projection didn't pre-populate launchSetup. Seeding catalog or
  // family defaults keeps the page useful: inputs stay visibly disabled
  // via `isSigned` (Rule #34), and the store's signed-draft guard
  // (`useSimulationScenarioStore.update()` → no-op when `signedAt !== null`) still
  // prevents any seed write on a TRULY signed mission.
  if (mission.draft.launchSetup !== null) return;
  if (mission.signedAt !== null) return;

  // Prefer the rocket's catalog `recommended_mission.launch` when this
  // is a catalog reference — those are the rocket's VERIFIED loft +
  // azimuth (Rule #18 catalog source-of-truth). Family defaults are a
  // fallback only when the rocket has no `recommended_mission` block
  // (legacy or in-progress catalog) or when no rocket is bound.
  const sourceRocketId = scenarioStore.currentScenarioMeta?.sourceRocketId;
  const cachedProps = sourceRocketId
    ? rocketStore.propertiesById[sourceRocketId]
    : undefined;
  const catalogLaunch = cachedProps?.recommended_mission?.launch;

  let elevationDeg: number;
  let azimuthDeg: number;
  let aimingOffsetDeg = 0;
  let azimuthMode: "target" | "manual";
  if (
    catalogLaunch &&
    typeof catalogLaunch.elevation_deg === "number" &&
    typeof catalogLaunch.azimuth_deg === "number"
  ) {
    // The catalog may carry a physically valid level air release (0°), while
    // persisted LaunchSetupSpec is the ground-setup companion constrained to
    // [1, 90]. The air attitude remains on launchMode.carrier_pitch_deg; clamp
    // only this persistence projection so catalog references never self-seed
    // a 422-invalid mission draft (AGM-88 regression).
    elevationDeg = clampElevationDeg(catalogLaunch.elevation_deg);
    azimuthDeg = catalogLaunch.azimuth_deg;
    aimingOffsetDeg =
      typeof catalogLaunch.aiming_azimuth_offset_deg === "number" &&
      Number.isFinite(catalogLaunch.aiming_azimuth_offset_deg)
        ? catalogLaunch.aiming_azimuth_offset_deg
        : 0;
    azimuthMode = "manual";
  } else if (
    sourceRocketId &&
    !cachedProps &&
    catalogLoadState.value !== "failed"
  ) {
    // Catalog reference whose properties aren't cached yet AND the fetch
    // has not failed — defer so we don't shadow catalog values with family
    // defaults the operator would then see as "modified". This covers BOTH
    // `idle` (watchEffect fires during mount, before onMounted kicks off the
    // fetch) and `loading` (fetch in flight). The bounded timeout above
    // guarantees we never wait here forever; once the fetch resolves OR
    // times out, `catalogLoadState` flips to `loaded`/`failed` and this
    // watchEffect re-runs (loaded → catalog arm, failed → family-default arm).
    return;
  } else {
    // J-R7.21.21-F2 — family-aware default when the rocket has no
    // `recommended_mission` (or no rocket is bound, OR the catalog
    // fetch FAILED / timed out — see J-LAUNCH-CATALOG-SEED-LOUD).
    // `getDefaultLaunchAngleDeg` returns elevation (° from HORIZONTAL:
    // 90 vertical for TBM/HGV, 60 SAM, 45 artillery, 5 ATGM, 90 for
    // null). Azimuth stays 90 (payload heading default — not family-
    // dependent). Seeding here keeps the page usable on a failed fetch:
    // the amber `catalogSeedFailed` banner below the elevation field
    // surfaces the failure honestly instead of a blank page (Rule #13).
    elevationDeg = getDefaultLaunchAngleDeg(
      physics.binding.vehicleDraft?.family ?? null,
    );
    azimuthDeg = 90;
    azimuthMode = "target";
  }

  const defaults: LaunchSetupSpec = {
    elevation_deg: elevationDeg,
    azimuth_mode: azimuthMode,
    azimuth_deg: azimuthDeg,
    aiming_azimuth_offset_deg: aimingOffsetDeg,
    window_start: null,
    window_end: null,
  };
  mission.update({ launchSetup: defaults });
});

// Operator-visible flag: TRUE only when we are a catalog reference whose
// fetch FAILED (or timed out) and we fell back to the family default.
// Drives the honest amber banner so the operator understands why the
// shown elevation is a family default and not the catalog's verified loft.
const catalogSeedFailed = computed<boolean>(() => {
  if (catalogLoadState.value !== "failed") return false;
  const sourceRocketId = scenarioStore.currentScenarioMeta?.sourceRocketId;
  if (!sourceRocketId) return false;
  // Only surface when the catalog truly is the intended source (it would
  // have been preferred over the family default had it arrived).
  return rocketStore.propertiesById[sourceRocketId] == null;
});

// TRUE only in the window before the first seed writes (catalog reference
// + fetch not yet failed + launchSetup still null). Covers `idle` (the
// watchEffect fires during mount before onMounted starts the fetch) AND
// `loading`. Drives the `v-else` loading placeholder so the page is never
// blank for even one frame during the bounded wait. Once the fetch settles
// — loaded (catalog arm seeds) or failed (family-default arm seeds) —
// launchSetup becomes non-null and this flips false.
const setupLoading = computed<boolean>(
  () =>
    mission.draft.launchSetup === null &&
    mission.signedAt === null &&
    (catalogLoadState.value === "idle" || catalogLoadState.value === "loading"),
);

const setup = computed<LaunchSetupSpec>(
  () => mission.draft.launchSetup as LaunchSetupSpec,
);

function patch(p: Partial<LaunchSetupSpec>) {
  if (isSigned.value) return;
  mission.update({ launchSetup: { ...setup.value, ...p } });
}

// ── Launch-pose numeric input handlers (J-LAUNCH-POSE-INPUT-HONESTY) ──
//
// Both handlers share one discipline that closes two UX-surprise defects:
//
//   (#5 clear-field) A raw EMPTY string (the operator selected-all +
//       deleted, mid-edit) must NOT be coerced to a number and written
//       back — the old `parseFloat(value) || 0` turned "" into 0, then
//       clamp/wrap silently forced the field to 1 (elevation) or 0
//       (azimuth) on the very first keystroke of a clear. We now bail on
//       an empty / non-finite raw value, leaving the stored value (and
//       the in-progress empty input) untouched so the operator can finish
//       typing. A genuine "0" is non-empty + finite, so the documented
//       "type 0 → clamp to 1" behaviour is preserved.
//
//   (#3 azimuth wrap) The azimuth handler routes through the shared
//       `wrapAzimuthDeg` (Rule #23) instead of an inline modulo, so the
//       compass wrap is correct for every input (incl. < −360) and identical
//       everywhere. The template drops the conflicting native `min/max`
//       (a compass has no hard bound — see the azimuth input comment) so
//       there is ONE validity model: the wrap. Elevation keeps its
//       `min=1/max=90` because elevation CLAMPS (matching native bounds), it
//       does not wrap.
function onElevationInput(raw: string): void {
  if (raw.trim() === "") return; // clearing mid-edit — no silent reset (#5)
  const parsed = parseFloat(raw);
  if (!Number.isFinite(parsed)) return;
  patch({ elevation_deg: clampElevationDeg(parsed) });
}

function onAzimuthInput(raw: string): void {
  if (raw.trim() === "") return; // clearing mid-edit — no silent reset (#5)
  const parsed = parseFloat(raw);
  if (!Number.isFinite(parsed)) return;
  patch({ azimuth_deg: wrapAzimuthDeg(parsed) }); // shared wrap (#3, Rule #23)
}

function onAimingOffsetInput(raw: string): void {
  if (raw.trim() === "") return;
  const parsed = parseFloat(raw);
  if (!Number.isFinite(parsed)) return;
  patch({
    aiming_azimuth_offset_deg: Math.max(-180, Math.min(180, parsed)),
  });
}

// ── Launcher archetype (J-R7.21.15) ────────────────────────────────────
//
// Reads / writes `mission.draft.launchMode.launcher_type`. The launchMode
// object is materialised lazily so a missing block doesn't block the
// picker render; once the user clicks a card, we patch through
// `mission.update` and the store's debounced flush ships the change to
// the FastAPI server (Pydantic `LaunchModeSpec.launcher_type` Literal
// validates the value — J-R7.21.14 wiring).
const launchMode = computed<LaunchModeSpec>(
  () => mission.draft.launchMode ?? freshLaunchModeSpec(),
);

const launcherType = computed<LauncherArchetype | null>(
  () =>
    (launchMode.value.launcher_type as LauncherArchetype | undefined) ?? null,
);

// J-LAUNCH-PREVIEW-ATTITUDE (Rule #41 closure) — vertical-only
// archetypes ignore the form attitude in the 3D preview by physical
// design (VLS / silo / tower hardware is vertical regardless of the
// rocket's intended exit vector). The advisory banner below the
// attitude field surfaces this explicitly so the operator does not
// perceive the preview as "broken" when the value they type doesn't
// rotate the launcher mesh. The form attitude still reaches the
// simulator via `launch-attitude-to-boost-guidance`; it manifests
// as a pitch-over maneuver after vertical launch.
const VERTICAL_ONLY_LAUNCHER_ARCHETYPES: ReadonlySet<LauncherArchetype> =
  new Set(["canister_vls", "silo", "tower"]);

const isVerticalOnlyLauncher = computed<boolean>(() => {
  const t = launcherType.value;
  return t !== null && VERTICAL_ONLY_LAUNCHER_ARCHETYPES.has(t);
});

function selectLauncherType(value: LauncherArchetype) {
  if (isSigned.value) return;
  mission.update({
    launchMode: switchLauncherArchetype(launchMode.value, value),
  });
}

// ── Launch-mode disabled-set wiring (J-SANDBOX-LAUNCH-MODE-GATE) ──────
//
// The picker is an operator sandbox surface first: Page 2.2 chooses WHERE the
// rocket starts (ground / air / ship), and Page 2.3 should therefore enable
// the launcher archetypes that can physically exist in that previous launch
// mode. The rocket catalog remains visible below as a Rule #18 recommendation
// and the backend still emits sandbox warnings for family-incompatible picks,
// but the catalog no longer hard-locks the cards. This lets an operator test
// a rocket under non-catalog conditions while preserving backend honesty.
// J-LAUNCH-MODE-SSOT — launcher registry (GET /api/launchers), the SINGLE
// SOURCE OF TRUTH for which archetypes each launch mode allows. Fetched on
// mount (onMounted → loadLauncherValidation) + reused by the validation panel
// below. Declared here (above its first use) so the mode-applicability derive
// can read it.
const launcherRegistry = ref<readonly LauncherEntry[]>([]);

// J-LAUNCH-MODE-SSOT — the per-mode applicable-archetype set is DERIVED from the
// registry's per-archetype `applicableLaunchModes` (set in
// launcher_registrations.cpp), NOT a hand-maintained map. The old
// LAUNCH_MODE_ALLOWED_ARCHETYPES const that lived here duplicated that physical
// compatibility and would silently drift the moment an archetype was added or
// renamed in the C++ registry. Until the fetch resolves (or if it errors) the
// registry is empty → fall back to the permissive full set so the picker never
// collapses to an empty/locked grid (Rule #13 — degrade visibly, not into a
// dead UI).
const modeApplicableArchetypes = computed<readonly LauncherArchetype[]>(() => {
  const mode = launchMode.value.mode ?? "ground";
  const fromRegistry = launcherRegistry.value
    .filter((e) => e.applicableLaunchModes.includes(mode))
    .map((e) => e.id);
  return fromRegistry.length > 0 ? fromRegistry : LAUNCHER_ARCHETYPES;
});

const disabledArchetypes = computed<Set<LauncherArchetype>>(
  () =>
    new Set<LauncherArchetype>(
      LAUNCHER_ARCHETYPES.filter(
        (a) => !modeApplicableArchetypes.value.includes(a),
      ),
    ),
);

watch(
  [() => launchMode.value.mode, launcherType, modeApplicableArchetypes],
  () => {
    if (isSigned.value) return;
    const selected = launcherType.value;
    if (selected == null) return;
    if (modeApplicableArchetypes.value.includes(selected)) return;
    mission.update({
      launchMode: switchLauncherArchetype(launchMode.value, "free_body"),
    });
  },
);

// ── Rule #18 catalog recommendation wiring (J-R7.21.19) ───────────────
//
// Resolve the rocket id the mission is being built for (same precedence as
// `useSimStore.startMockRun`: cloneSource → rocketStore.selectedId). Then
// fetch the rocket's `applicable_launcher_types` lazily. This no longer drives
// the disabled Set; it is an operator-visible catalog recommendation only.
//
// Permissive fallback: when no rocket is selected OR the rocket lacks
// the declaration (legacy / pre-migration), the recommendation line hides.
// Runtime enforcement is sandbox-first: `/api/runs` proceeds with a warning
// and only `strict_physics_check=true` escalates Rule #18 to 422.
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — feed the lineage-aware
// resolver so a family-default draft sees the rep's
// `applicable_launcher_types` recommendation (Stage-2 advisory) without
// re-reading raw cloneSource (null on that arm).
// J-GAP18 — launcher applicability + envelope from the Rule #75 bound vehicle.
const resolvedRocketId = computed<string | null>(
  () => physics.binding.rocketModelId,
);

watch(
  resolvedRocketId,
  (id) => {
    if (!id) return;
    // J-FIX-FAMILY-AS-ID (2026-06-04) — add `.catch()` so a failed fetch
    // (404 for a missing rocket, network blip, etc.) becomes a graceful
    // null-applicable-archetypes computed value, never an unhandled
    // axios rejection (Rule #13 — silent backdoor closure).
    void rocketStore.propertiesFor(id).catch(() => {});
  },
  { immediate: true },
);

const applicableArchetypes = computed<LauncherArchetype[]>(() => {
  const id = resolvedRocketId.value;
  if (!id) return [];
  const props = rocketStore.propertiesById[id];
  if (!props) return [];
  const apps = props.applicable_launcher_types;
  if (!Array.isArray(apps)) return [];
  return apps as LauncherArchetype[];
});

const recommendedArchetypes = computed<Set<LauncherArchetype>>(
  () => new Set(applicableArchetypes.value),
);

// ── Backend registry validation surface ───────────────────────────────
//
// Page 2.3 does not currently have a single `/validate-launcher`
// endpoint. The honest backend-first surface available here is the
// launcher registry endpoint (`GET /api/launchers`), which is also the
// source of truth used by the schema-driven config form below. The
// "Validate launcher" CTA re-checks that registry and reports what is
// actually known: selected archetype registered, selected mode allowed,
// catalog recommendation, and schema safety bounds loaded. It deliberately
// avoids claiming a full run validation; Stage 2.10 and `/api/runs` remain
// the authoritative mission/run validators.
const launcherRegistryLoading = ref(false);
const launcherRegistryError = ref<string | null>(null);
const launcherValidationRequested = ref(false);
const launcherValidatedAt = ref<Date | null>(null);

async function loadLauncherValidation(force: boolean): Promise<void> {
  launcherValidationRequested.value = true;
  launcherRegistryLoading.value = true;
  try {
    const response = await fetchLauncherList({ force });
    launcherRegistry.value = response.archetypes;
    const selected = launcherType.value;
    const selectedEntry = response.archetypes.find(
      (entry) => entry.id === selected,
    );
    if (
      selectedEntry !== undefined &&
      !isSigned.value &&
      !isCatalogReferenceReadOnly.value
    ) {
      const reconciled = reconcileLauncherConfig(
        launchMode.value,
        Object.keys(selectedEntry.paramSchema.properties ?? {}),
      );
      if (reconciled !== launchMode.value) {
        mission.update({ launchMode: reconciled });
      }
    }
    // "Revalidate" is an explicit recovery action, not only a registry
    // refresh. A prior 422 leaves flush() idle after the local pair has been
    // reconciled; force the clean snapshot back through the authoritative
    // PATCH boundary so a successful response clears the stale footer error.
    if (force && !isSigned.value && !isCatalogReferenceReadOnly.value) {
      const saved = await mission.retrySave();
      if (!saved && mission.serverState !== "synced") {
        throw new Error(
          mission.lastError ??
            "launcher revalidation could not persist the current draft",
        );
      }
    }
    launcherRegistryError.value = null;
    launcherValidatedAt.value = new Date();
  } catch (err) {
    launcherRegistryError.value =
      err instanceof Error ? err.message : "failed to load launcher registry";
  } finally {
    launcherRegistryLoading.value = false;
  }
}

const launcherRegistryEntry = computed<LauncherEntry | null>(() => {
  const selected = launcherType.value;
  if (selected === null) return null;
  return launcherRegistry.value.find((entry) => entry.id === selected) ?? null;
});

const selectedLauncherName = computed(() => {
  const entry = launcherRegistryEntry.value;
  if (entry !== null) return entry.displayName;
  const selected = launcherType.value;
  if (selected === null) return t("launchSetupBody.noneSelected");
  return selected.replace(/_/g, " ");
});

const selectedLauncherDal = computed(() => {
  const dal = launcherRegistryEntry.value?.dal;
  return dal ? `DAL-${dal}` : null;
});

const selectedLauncherDescription = computed(() => {
  const entry = launcherRegistryEntry.value;
  if (entry?.description) return entry.description;
  const selected = launcherType.value;
  if (selected === null) return t("launchSetupBody.selectLauncherPrompt");
  return t("launchSetupBody.registryPending");
});

const selectedModeCompatible = computed<boolean>(() => {
  const selected = launcherType.value;
  return selected !== null && modeApplicableArchetypes.value.includes(selected);
});

const launcherConfigOperational = computed<boolean>(() =>
  isMissionOwnedLauncherConfigReady(mission.draft.launchMode),
);

const selectedCatalogRecommended = computed<boolean | null>(() => {
  const selected = launcherType.value;
  if (selected === null || applicableArchetypes.value.length === 0) return null;
  return applicableArchetypes.value.includes(selected);
});

const selectedSafetyFieldCount = computed<number>(() => {
  const props = launcherRegistryEntry.value?.paramSchema?.properties ?? {};
  return Object.keys(props).length;
});

const launcherValidationRows = computed(() => [
  {
    key: "registry",
    ok: launcherRegistryEntry.value !== null,
    pending: launcherRegistryLoading.value,
    label: t("launchSetupBody.validationRegistry"),
    detail:
      launcherRegistryEntry.value !== null
        ? t("launchSetupBody.validationRegistryOk", {
            dal: selectedLauncherDal.value ?? "DAL-?",
          })
        : (launcherRegistryError.value ??
          t("launchSetupBody.validationRegistryPending")),
  },
  {
    key: "mode",
    ok: selectedModeCompatible.value,
    pending: launcherType.value === null,
    label: t("launchSetupBody.validationMode"),
    detail:
      launcherType.value === null
        ? t("launchSetupBody.validationModePick")
        : selectedModeCompatible.value
          ? t("launchSetupBody.validationModeOk", {
              mode: launchMode.value.mode,
            })
          : t("launchSetupBody.validationModeBad", {
              mode: launchMode.value.mode,
            }),
  },
  {
    key: "bounds",
    ok: launcherRegistryEntry.value !== null,
    pending: launcherRegistryLoading.value || launcherType.value === null,
    label: t("launchSetupBody.validationBounds"),
    detail:
      selectedSafetyFieldCount.value > 0
        ? t("launchSetupBody.validationBoundsOk", {
            count: selectedSafetyFieldCount.value,
          })
        : launcherRegistryEntry.value !== null
          ? t("launchSetupBody.validationBoundsNone")
          : t("launchSetupBody.validationBoundsPending"),
  },
  {
    key: "config",
    ok: launcherConfigOperational.value,
    pending: launcherType.value === null,
    label: t("launchSetupBody.validationConfig"),
    detail:
      launcherType.value === null
        ? t("launchSetupBody.validationConfigPending")
        : launcherConfigOperational.value
          ? t("launchSetupBody.validationConfigOk")
          : t("launchSetupBody.validationConfigMissing"),
  },
  {
    key: "catalog",
    ok: selectedCatalogRecommended.value !== false,
    pending: selectedCatalogRecommended.value === null,
    label: t("launchSetupBody.validationCatalog"),
    detail:
      selectedCatalogRecommended.value === true
        ? t("launchSetupBody.validationCatalogOk")
        : selectedCatalogRecommended.value === false
          ? t("launchSetupBody.validationCatalogWarn", {
              list: applicableArchetypes.value.join(", "),
            })
          : t("launchSetupBody.validationCatalogPending"),
  },
]);

// J-R7.21.21-F4 — when the mission is signed, the whole picker is frozen:
// every archetype is disabled with a "signed" tooltip. Otherwise the Page 2.2
// launch-mode gate drives the per-card disable.
const pickerDisabled = computed<Set<LauncherArchetype>>(() =>
  isSigned.value
    ? new Set<LauncherArchetype>(LAUNCHER_ARCHETYPES)
    : disabledArchetypes.value,
);
const pickerDisabledTooltip = computed<string | undefined>(() =>
  isCatalogReferenceReadOnly.value
    ? t("launchSetupBody.readOnlyTooltip")
    : isSigned.value
      ? t("launchSetupBody.pickerSignedTooltip")
      : t("launchSetupBody.modeDisabledTooltip"),
);

// J-R7.21.22 — The 3D launcher viewer + hotspot overlay + lifecycle
// scrubber + hotspot info panel previously declared here all migrated
// to `LaunchPlatformPreviewRail.vue`. The wizard shell
// (`MissionWizardLayout.vue`) mounts that component on the right rail
// because `route.meta.rightRail === 'launcher3d'` for this page.
// Page 2.3 keeps only the form responsibilities (picker + per-archetype
// config + attitude / azimuth / launch window).

const effectiveAzimuth = computed(() =>
  resolveLaunchAzimuth(
    setup.value,
    mission.draft.launchSite,
    mission.draft.target,
  ),
);
const currentAzimuthDeg = computed(
  () => effectiveAzimuth.value.azimuthDeg ?? setup.value?.azimuth_deg ?? 0,
);
const currentAimingOffsetDeg = computed(
  () => setup.value?.aiming_azimuth_offset_deg ?? 0,
);
const currentBodyHeadingDeg = computed(() =>
  physicalLaunchHeadingDeg(
    currentAzimuthDeg.value,
    currentAimingOffsetDeg.value,
  ),
);
const azimuthUnavailableLabel = computed(() => {
  switch (effectiveAzimuth.value.reason) {
    case "launch-site-missing":
      return t("launchSetupBody.azimuthUnavailableLaunchSiteMissing");
    case "launch-site-invalid":
      return t("launchSetupBody.azimuthUnavailableLaunchSiteInvalid");
    case "target-missing":
      return t("launchSetupBody.azimuthUnavailableTargetMissing");
    case "target-invalid":
      return t("launchSetupBody.azimuthUnavailableTargetInvalid");
    case "same-point":
      return t("launchSetupBody.azimuthUnavailableSamePoint");
    default:
      return t("launchSetupBody.azimuthUnavailableGeneric");
  }
});

const compassLabel = computed(() => {
  const a = currentBodyHeadingDeg.value;
  if (a < 22.5 || a >= 337.5) return "N";
  if (a < 67.5) return "NE";
  if (a < 112.5) return "E";
  if (a < 157.5) return "SE";
  if (a < 202.5) return "S";
  if (a < 247.5) return "SW";
  if (a < 292.5) return "W";
  return "NW";
});

// Page 2.3 elevation_deg = ° from HORIZONTAL — the canonical persisted field
// and what the operator sees. No frame conversion anywhere
// (J-LAUNCH-ELEVATION-UNIFY).
const currentElevationDeg = computed(() => setup.value?.elevation_deg ?? 90);

// J-R7.21.21-F1 — launch-window ordering check (operator-visible mirror of the
// backend `_window_order` validator on LaunchSetupSpec).
// The window is operations-layer metadata (no physics consumer — see the note in
// the template + UI_RUNTIME_REACH::mission-launch-window), but an end-before-start
// interval is logically impossible, so we warn immediately rather than wait for the
// Stage 2.10 review / sign gate to 422. Only fires when BOTH bounds parse and
// close < open; a one-sided (open-ended) window is valid.
const windowInvalid = computed(() => {
  const s = setup.value.window_start;
  const e = setup.value.window_end;
  if (!s || !e) return false;
  const start = Date.parse(s);
  const end = Date.parse(e);
  if (Number.isNaN(start) || Number.isNaN(end)) return false;
  return end < start;
});

const launcherValidationPassed = computed<boolean>(() =>
  launcherValidationRows.value.every((row) => row.ok && !row.pending),
);

type LauncherActionStatusKey =
  | "actionStatusPick"
  | "actionStatusBlocked"
  | "actionStatusConfig"
  | "actionStatusValidating"
  | "actionStatusReady"
  | "actionStatusReview"
  | "actionStatusValidate";

const launcherActionStatusKey = computed<LauncherActionStatusKey>(() => {
  if (launcherType.value === null) {
    return "actionStatusPick";
  }
  if (!selectedModeCompatible.value) {
    return "actionStatusBlocked";
  }
  if (!launcherConfigOperational.value) {
    return "actionStatusConfig";
  }
  if (launcherRegistryLoading.value) {
    return "actionStatusValidating";
  }
  if (launcherValidationPassed.value) {
    return "actionStatusReady";
  }
  if (launcherValidationRequested.value) {
    return "actionStatusReview";
  }
  return "actionStatusValidate";
});

const launcherActionStatus = computed<string>(() => {
  return t(`launchSetupBody.${launcherActionStatusKey.value}`);
});

const launcherActionStatusGlyph = computed<"●" | "○">(() => {
  return launcherActionStatusKey.value === "actionStatusPick" ? "○" : "●";
});

const canContinue = computed(
  () =>
    setup.value !== null &&
    effectiveAzimuth.value.available &&
    launcherType.value !== null &&
    selectedModeCompatible.value &&
    launcherConfigOperational.value,
);

const fieldShellClass =
  "flex min-h-14 items-center gap-3 rounded-lg border border-line/80 bg-graphite-deeper/70 px-3 py-2.5 shadow-[inset_0_1px_0_rgba(255,255,255,0.03)] transition-all duration-200 focus-within:border-accent focus-within:ring-2 focus-within:ring-accent/35";
const numericInputClass =
  "w-full border-0 bg-transparent p-0 font-display text-2xl font-light tabular-nums text-text-primary [appearance:textfield] placeholder:text-text-muted/55 focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:opacity-100 disabled:text-text-primary disabled:[-webkit-text-fill-color:var(--color-text-primary)] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none";
const windowInputClass =
  "h-11 w-full rounded-lg border border-line/80 bg-graphite-deeper/70 px-3 font-mono text-xs text-text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.03)] transition-all duration-200 [color-scheme:dark] focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/35 disabled:cursor-not-allowed disabled:border-warning/35 disabled:bg-warning/[0.025] disabled:opacity-100 disabled:text-text-primary disabled:[-webkit-text-fill-color:var(--color-text-primary)]";
</script>

<template>
  <div
    v-if="setup"
    class="space-y-6"
    :class="
      isCatalogReferenceReadOnly
        ? 'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35'
        : ''
    "
    data-testid="launch-setup-readonly-surface"
  >
    <header
      class="rounded-md border border-line/70 bg-graphite-surface/25 px-4 py-3"
    >
      <div class="mb-1.5 flex flex-wrap items-center gap-2">
        <span
          class="rounded border border-line/80 bg-graphite-deeper/40 px-2 py-1 font-mono text-3xs uppercase tracking-wide text-text-muted"
        >
          {{ t("wizardChrome.pageLabel", { page: "2.3" }) }}
        </span>
        <span class="font-mono text-3xs text-accent">
          {{ t("launchSetupBody.decisionSurface") }}
        </span>
      </div>
      <h2
        class="font-display text-2xl font-light leading-tight text-text-primary"
      >
        {{ t("stage2.page23.title") }}
      </h2>
      <p class="mt-1.5 max-w-2xl text-xs leading-relaxed text-text-secondary">
        {{ t("stage2.page23.subtitle") }}
      </p>
    </header>

    <div
      v-if="isCatalogReferenceReadOnly"
      class="flex max-w-3xl items-start gap-3 rounded-md border border-warning/35 bg-warning/[0.035] px-4 py-3 text-sm text-text-secondary shadow-[0_0_0_1px_rgba(255,255,255,0.02)]"
      data-testid="launch-setup-readonly-notice"
      role="status"
      aria-live="polite"
    >
      <Lock
        class="mt-0.5 h-4 w-4 shrink-0 text-warning"
        :stroke-width="1.8"
        aria-hidden="true"
      />
      <div class="space-y-1">
        <div class="font-medium text-warning">
          {{ t("launchSetupBody.readOnlyTitle") }}
        </div>
        <p class="leading-relaxed">
          {{ t("launchSetupBody.readOnlyBody") }}
        </p>
      </div>
    </div>

    <!-- ── Launcher archetype (J-R7.21.15) ──────────────────────────── -->
    <section class="space-y-5" data-testid="launcher-section">
      <div class="space-y-4">
        <div class="space-y-3">
          <div class="flex items-end justify-between gap-4">
            <div>
              <div class="text-2xs text-text-muted">
                {{ t("launchSetupBody.archetype") }}
              </div>
              <p
                class="mt-1 max-w-2xl text-xs leading-relaxed text-text-secondary"
              >
                {{ t("launchSetupBody.archetypeBlurbPre") }}
                <code class="font-mono">ILauncherModel</code>
                {{ t("launchSetupBody.archetypeBlurbPost") }}
              </p>
            </div>
          </div>

          <LauncherTypePicker
            :selected="launcherType"
            :disabled="pickerDisabled"
            :recommended="recommendedArchetypes"
            :disabled-tooltip="pickerDisabledTooltip"
            :read-only-disabled="isCatalogReferenceReadOnly"
            @select="selectLauncherType"
          />
        </div>

        <aside
          class="grid grid-cols-1 gap-4 rounded-md border border-line/80 bg-graphite-surface/30 p-4 lg:grid-cols-[minmax(0,1fr)_minmax(18rem,22rem)]"
          data-testid="launcher-validation-panel"
        >
          <div class="flex items-start gap-3">
            <span
              class="grid h-9 w-9 shrink-0 place-items-center rounded-md bg-graphite-deeper text-accent ring-1 ring-accent/30"
            >
              <ShieldCheck :size="17" :stroke-width="1.7" />
            </span>
            <div class="min-w-0 flex-1">
              <div class="text-2xs uppercase tracking-wide text-text-muted">
                {{ t("launchSetupBody.selectedLauncher") }}
              </div>
              <div
                class="mt-1 truncate font-display text-base font-medium text-text-primary"
              >
                {{ selectedLauncherName }}
              </div>
              <p
                class="mt-1 line-clamp-3 text-2xs leading-relaxed text-text-secondary"
              >
                {{ selectedLauncherDescription }}
              </p>
              <div class="mt-3 flex flex-wrap gap-1.5">
                <span
                  v-if="selectedLauncherDal"
                  class="rounded border border-line/80 bg-graphite-deeper/45 px-1.5 py-0.5 font-mono text-3xs text-text-secondary"
                >
                  {{ selectedLauncherDal }}
                </span>
                <span
                  class="rounded border border-line/80 bg-graphite-deeper/45 px-1.5 py-0.5 font-mono text-3xs text-text-secondary"
                >
                  {{ t("launchSetupBody.modeHintPre") }}:
                  {{ launchMode.mode }}
                </span>
              </div>
            </div>
          </div>

          <div
            class="space-y-3 border-t border-line/70 pt-3 lg:border-l lg:border-t-0 lg:pl-4 lg:pt-0"
          >
            <div class="flex items-center justify-between gap-3">
              <div class="text-2xs uppercase tracking-wide text-text-muted">
                {{ t("launchSetupBody.backendValidation") }}
              </div>
              <button
                type="button"
                class="inline-flex items-center gap-1.5 rounded-md border border-line/80 bg-graphite-deeper/35 px-2 py-1 font-mono text-3xs text-text-secondary transition-colors hover:border-accent/50 hover:text-accent disabled:cursor-wait disabled:opacity-60"
                :disabled="launcherRegistryLoading"
                data-testid="launcher-validate-button-inline"
                @click="loadLauncherValidation(true)"
              >
                <Loader2
                  v-if="launcherRegistryLoading"
                  :size="11"
                  :stroke-width="1.8"
                  class="animate-spin"
                />
                <RefreshCw v-else :size="11" :stroke-width="1.8" />
                <span>{{ t("launchSetupBody.validateLauncher") }}</span>
              </button>
            </div>

            <div
              class="rounded-md border border-line/70 bg-graphite-deeper/35 p-2.5"
              data-testid="launcher-action-path"
            >
              <div
                class="flex flex-wrap items-center gap-1.5 font-mono text-3xs"
              >
                <span
                  class="rounded border px-1.5 py-0.5"
                  :class="
                    launcherType !== null
                      ? 'border-accent/40 bg-accent/[0.08] text-accent'
                      : 'border-line/80 text-text-secondary'
                  "
                >
                  {{ t("launchSetupBody.actionPick") }}
                </span>
                <span class="text-text-muted">→</span>
                <span
                  class="rounded border px-1.5 py-0.5"
                  :class="
                    launcherValidationPassed
                      ? 'border-success/40 bg-success/[0.08] text-success'
                      : 'border-line/80 text-text-secondary'
                  "
                >
                  {{ t("launchSetupBody.actionValidate") }}
                </span>
                <span class="text-text-muted">→</span>
                <span
                  class="rounded border px-1.5 py-0.5"
                  :class="
                    canContinue
                      ? 'border-text-primary/30 bg-text-primary/[0.08] text-text-primary'
                      : 'border-line/80 text-text-secondary'
                  "
                >
                  {{ t("launchSetupBody.actionContinue") }}
                </span>
              </div>
              <p class="mt-2 text-2xs leading-relaxed text-text-secondary">
                {{ launcherActionStatus }}
              </p>
            </div>

            <ul class="space-y-2" role="list">
              <li
                v-for="row in launcherValidationRows"
                :key="row.key"
                class="flex items-start gap-2 text-2xs"
                :data-testid="`launcher-validation-${row.key}`"
              >
                <Loader2
                  v-if="row.pending"
                  :size="13"
                  :stroke-width="1.8"
                  class="mt-0.5 shrink-0 animate-spin text-text-muted"
                />
                <CheckCircle2
                  v-else-if="row.ok"
                  :size="13"
                  :stroke-width="1.8"
                  class="mt-0.5 shrink-0 text-success"
                />
                <AlertTriangle
                  v-else
                  :size="13"
                  :stroke-width="1.8"
                  class="mt-0.5 shrink-0 text-warning"
                />
                <span class="min-w-0">
                  <span class="font-medium text-text-secondary">
                    {{ row.label }}:
                  </span>
                  <span class="text-text-secondary">{{ row.detail }}</span>
                </span>
              </li>
            </ul>

            <p
              v-if="launcherValidationRequested && launcherValidatedAt"
              class="font-mono text-3xs text-text-muted"
            >
              {{ t("launchSetupBody.validationChecked") }}
              {{ launcherValidatedAt.toLocaleTimeString() }}
            </p>
          </div>
        </aside>
      </div>

      <div
        class="grid grid-cols-1 gap-2 rounded-md border border-line/70 bg-graphite-deeper/25 px-3 py-2 text-2xs text-text-muted md:grid-cols-2"
      >
        <p data-testid="launch-mode-archetype-hint">
          {{ t("launchSetupBody.modeHintPre") }}
          <span class="font-mono text-text-secondary">
            {{ launchMode.mode }}
          </span>
          {{ t("launchSetupBody.modeHintMid") }}
          <span class="font-mono text-text-secondary">
            {{ modeApplicableArchetypes.join(", ") }}
          </span>
          {{ t("launchSetupBody.modeHintPost") }}
        </p>
        <p
          v-if="applicableArchetypes.length > 0"
          data-testid="applicable-launcher-hint"
        >
          {{ t("launchSetupBody.applicableHintPre") }}
          <span class="font-mono text-text-secondary">
            {{ applicableArchetypes.join(", ") }}
          </span>
          {{ t("launchSetupBody.applicableHintPost") }}
        </p>
      </div>

      <section
        class="space-y-2 lg:hidden"
        data-testid="launcher-mobile-preview"
      >
        <div class="flex items-center justify-between">
          <div class="text-2xs text-text-muted">
            {{ t("launchSetupBody.launcherPreview") }}
          </div>
          <div class="text-2xs text-accent">
            <span
              >{{ launcherActionStatusGlyph }} {{ launcherActionStatus }}</span
            >
          </div>
        </div>
        <LaunchPlatformPreviewRail compact />
      </section>

      <BaseLauncherForm :archetype="launcherType" />

      <!-- J-R7.21.22 — The 3D viewer + hotspot overlay + lifecycle
           scrubber + hotspot info panel that used to live here moved
           to `LaunchPlatformPreviewRail.vue`. The wizard shell mounts
           that component on the right rail (sticky, 4/12 columns)
           because `route.meta.rightRail === 'launcher3d'` for this
           page — see `router/index.ts::MISSION_RIGHT_RAIL`. The
           operator now sees the picker, the Rule #18 hint, and the
           per-archetype config in the centre form column with a
           large 3D preview adjacent on the right. -->
    </section>

    <!-- ── Elevation / Azimuth ────────────────────────────────────────
         J-LAUNCH-ELEVATION-UNIFY (2026-06-12): the input + label + the
         persisted + wire field are ALL elevation (° from HORIZONTAL) —
         the artillery quadrant convention; matches PX4 Euler pitch
         (0 = horizontal). There is no frame conversion anywhere: the
         input reads/writes `elevation_deg` directly, clamped to the
         [1, 90] envelope (1° = nearly horizontal launch; 90° = straight
         up). The `<ModifiedBadge>` formatter renders the same value
         (Rule #88 disclosure proximity). -->
    <section
      class="rounded-lg border border-line bg-gradient-to-b from-graphite-elevated/45 to-graphite-surface/15 p-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_12px_rgba(0,0,0,0.26)]"
      data-testid="launch-pose-card"
    >
      <header class="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div class="flex min-w-0 items-start gap-3">
          <span
            class="grid h-10 w-10 shrink-0 place-items-center rounded-md bg-graphite-deeper text-accent ring-1 ring-accent/35"
            aria-hidden="true"
          >
            <Navigation :size="18" :stroke-width="1.7" />
          </span>
          <div class="min-w-0">
            <div class="font-display text-sm font-medium text-text-primary">
              {{ t("launchSetupBody.launchPose") }}
            </div>
            <p class="mt-1 max-w-2xl text-2xs leading-relaxed text-text-muted">
              {{ t("launchSetupBody.launchPoseDesc") }}
            </p>
          </div>
        </div>
        <div
          class="min-w-48 rounded-md border border-accent/35 bg-accent/[0.07] px-3 py-2 shadow-[inset_0_1px_0_rgba(79,184,214,0.08)]"
          data-testid="azimuth-source-summary"
          role="status"
          aria-live="polite"
        >
          <div
            class="flex items-center justify-between gap-3 font-mono text-3xs uppercase tracking-[0.12em]"
          >
            <span class="text-text-muted">{{
              t("launchSetupBody.azimuthSource")
            }}</span>
            <span class="text-accent">
              {{
                setup.azimuth_mode === "target"
                  ? t("launchSetupBody.azimuthModeAutoTarget")
                  : t("launchSetupBody.azimuthModeManual")
              }}
            </span>
          </div>
          <div class="mt-1 flex items-baseline justify-between gap-3">
            <span
              class="font-display text-lg font-light tabular-nums text-text-primary"
            >
              {{
                effectiveAzimuth.available
                  ? currentBodyHeadingDeg.toFixed(2)
                  : "—"
              }}°
            </span>
            <span
              class="max-w-56 text-end font-mono text-[9px] leading-tight text-accent/80"
            >
              {{
                setup.azimuth_mode === "target"
                  ? effectiveAzimuth.available
                    ? t("launchSetupBody.azimuthTargetLive")
                    : t("launchSetupBody.azimuthTargetUnavailable")
                  : t("launchSetupBody.azimuthModeManual")
              }}
            </span>
          </div>
        </div>
      </header>

      <div class="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
        <div
          class="rounded-lg border border-line/70 bg-gradient-to-b from-graphite-surface/45 to-graphite-deeper/45 p-3.5 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.22)]"
          data-testid="launch-pose-elevation-card"
        >
          <label
            class="flex items-center justify-between gap-3 text-2xs text-text-muted"
            for="setup-attitude"
          >
            <span class="inline-flex items-center gap-2">
              <Crosshair
                :size="14"
                :stroke-width="1.7"
                class="text-accent"
                aria-hidden="true"
              />
              <span>{{ t("launchSetupBody.elevation") }}</span>
            </span>
            <span
              class="rounded border border-accent/35 bg-accent/[0.08] px-1.5 py-0.5 font-mono text-3xs text-accent"
            >
              {{ t("launchSetupBody.degFromHorizontal") }}
            </span>
          </label>
          <div class="mt-3" :class="fieldShellClass">
            <ModifiedBadge
              style="display: block"
              class="flex-1"
              field-path="launchSetup.elevation_deg"
              :label="t('launchSetupBody.elevation')"
              :formatter="formatElevationDeg"
            >
              <input
                id="setup-attitude"
                type="number"
                step="0.1"
                min="1"
                max="90"
                :value="currentElevationDeg"
                :disabled="isSigned"
                :class="numericInputClass"
                data-testid="launch-setup-elevation-input"
                @input="
                  onElevationInput(($event.target as HTMLInputElement).value)
                "
              />
            </ModifiedBadge>
            <span
              class="grid h-9 min-w-10 place-items-center rounded-md border border-line/70 bg-graphite-surface/45 px-2 font-mono text-xs text-text-secondary"
            >
              °
            </span>
          </div>
        </div>

        <div
          class="rounded-lg border border-line/70 bg-gradient-to-b from-graphite-surface/45 to-graphite-deeper/45 p-3.5 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.22)]"
          data-testid="launch-pose-azimuth-card"
        >
          <label
            class="flex items-center justify-between gap-3 text-2xs text-text-muted"
            for="setup-azimuth"
          >
            <span class="inline-flex items-center gap-2">
              <Compass
                :size="14"
                :stroke-width="1.7"
                class="text-accent"
                aria-hidden="true"
              />
              <span>{{ t("launchSetupBody.azimuth") }}</span>
            </span>
            <span class="inline-flex items-center gap-2">
              <span
                class="inline-flex rounded-md border border-line/70 bg-graphite-deeper/80 p-0.5"
                data-testid="azimuth-mode-selector"
              >
                <button
                  type="button"
                  class="rounded px-2 py-1 font-mono text-3xs transition-colors"
                  :class="
                    setup.azimuth_mode === 'target'
                      ? 'bg-accent/20 text-accent'
                      : 'text-text-muted'
                  "
                  :disabled="isSigned"
                  data-testid="azimuth-mode-target"
                  @click="patch({ azimuth_mode: 'target' })"
                >
                  {{ t("launchSetupBody.azimuthModeAutoTarget") }}
                </button>
                <button
                  type="button"
                  class="rounded px-2 py-1 font-mono text-3xs transition-colors"
                  :class="
                    setup.azimuth_mode === 'manual'
                      ? 'bg-accent/20 text-accent'
                      : 'text-text-muted'
                  "
                  :disabled="isSigned"
                  data-testid="azimuth-mode-manual"
                  @click="patch({ azimuth_mode: 'manual' })"
                >
                  {{ t("launchSetupBody.azimuthModeManual") }}
                </button>
              </span>
              <span
                class="rounded border border-line/70 bg-graphite-surface/45 px-1.5 py-0.5 font-mono text-3xs text-text-secondary"
              >
                {{ compassLabel }}
              </span>
            </span>
          </label>
          <div
            class="mt-3 flex flex-col items-stretch gap-3 min-[420px]:flex-row min-[420px]:items-center"
            data-testid="launch-azimuth-control-row"
          >
            <div class="min-w-0 flex-1" :class="fieldShellClass">
              <ModifiedBadge
                style="display: block"
                class="min-w-0 flex-1"
                field-path="launchSetup.azimuth_deg"
                :label="t('launchSetupBody.azimuth')"
              >
                <!--
                  Azimuth is a COMPASS heading: it wraps on the circle
                  (360 ≡ 0 ≡ North, 450 ≡ 90 ≡ East). Deliberately NO native
                  `min`/`max` here — a hard bound would mark a wrapped value
                  like 450 as `:invalid` (red) while `onAzimuthInput` silently
                  folds it to 90, two contradictory validity signals
                  (J-LAUNCH-POSE-INPUT-HONESTY #3). The shared `wrapAzimuthDeg`
                  is the SINGLE validity model: every value folds into [0, 360)
                  and the displayed `:value` shows the folded result.
                -->
                <input
                  v-if="setup.azimuth_mode === 'manual'"
                  id="setup-azimuth"
                  type="number"
                  step="0.5"
                  :value="setup.azimuth_deg"
                  :disabled="isSigned"
                  :class="numericInputClass"
                  @input="
                    onAzimuthInput(($event.target as HTMLInputElement).value)
                  "
                />
                <div
                  v-else
                  id="setup-azimuth"
                  class="min-w-0 flex-1"
                  data-testid="target-derived-azimuth"
                >
                  <div
                    v-if="effectiveAzimuth.available"
                    class="font-display text-2xl font-light tabular-nums text-text-primary"
                  >
                    {{ effectiveAzimuth.azimuthDeg?.toFixed(2) }}
                  </div>
                  <div v-else class="text-xs leading-snug text-warning">
                    {{ azimuthUnavailableLabel }}
                  </div>
                  <div class="mt-0.5 font-mono text-3xs text-accent/80">
                    {{
                      effectiveAzimuth.available
                        ? t("launchSetupBody.azimuthTargetLive")
                        : t("launchSetupBody.azimuthTargetUnavailable")
                    }}
                  </div>
                </div>
              </ModifiedBadge>
              <span
                class="grid h-9 min-w-10 place-items-center rounded-md border border-line/70 bg-graphite-surface/45 px-2 font-mono text-xs text-text-secondary"
              >
                °
              </span>
            </div>

            <CompassHeadingDial
              class="self-center"
              :heading-deg="currentBodyHeadingDeg"
              :label="t('launchSetupBody.compass')"
            />
          </div>
        </div>

        <div
          class="rounded-lg border border-line/70 bg-gradient-to-b from-graphite-surface/45 to-graphite-deeper/45 p-3.5 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.22)]"
          data-testid="launch-aiming-offset-card"
        >
          <label
            class="flex items-center justify-between gap-3 text-2xs text-text-muted"
            for="setup-aiming-offset"
          >
            <span class="inline-flex items-center gap-2">
              <Crosshair
                :size="14"
                :stroke-width="1.7"
                class="text-accent"
                aria-hidden="true"
              />
              <span>{{ t("launchSetupBody.aimingOffset") }}</span>
            </span>
            <span class="font-mono text-3xs text-accent">
              {{ t("launchSetupBody.aimingOffsetSign") }}
            </span>
          </label>
          <div class="mt-3" :class="fieldShellClass">
            <ModifiedBadge
              style="display: block"
              class="flex-1"
              field-path="launchSetup.aiming_azimuth_offset_deg"
              :label="t('launchSetupBody.aimingOffset')"
            >
              <input
                id="setup-aiming-offset"
                type="number"
                step="0.001"
                min="-180"
                max="180"
                :value="currentAimingOffsetDeg"
                :disabled="isSigned"
                :class="numericInputClass"
                data-testid="launch-aiming-offset-input"
                @input="
                  onAimingOffsetInput(($event.target as HTMLInputElement).value)
                "
              />
            </ModifiedBadge>
            <span
              class="grid h-9 min-w-10 place-items-center rounded-md border border-line/70 bg-graphite-surface/45 px-2 font-mono text-xs text-text-secondary"
            >
              °
            </span>
          </div>
          <div
            class="mt-3 rounded-md border border-accent/25 bg-accent/[0.05] px-3 py-2 font-mono text-[10px] leading-relaxed text-text-secondary"
            data-testid="launch-heading-equation"
          >
            {{ currentAzimuthDeg.toFixed(6) }}° −
            {{ currentAimingOffsetDeg.toFixed(6) }}° =
            <span class="text-accent"
              >{{ currentBodyHeadingDeg.toFixed(6) }}°</span
            >
            <div class="mt-1 text-text-muted">
              {{ t("launchSetupBody.aimingOffsetHelp") }}
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- ── Vertical-only archetype advisory (Rule #41 closure) ─────────
         When the operator picks a vertical-by-design launcher
         (canister_vls / silo / tower) AND types a non-zero attitude,
         the 3D preview cannot rotate the launcher mesh (real-world
         hardware is vertical by design — Mk 41 VLS cell, ICBM silo,
         Saturn-V gantry). The form value still reaches the simulator
         via `RunRequest.launch_pitch_deg` (the
         `launch-attitude-to-boost-guidance` handoff handles that),
         but it manifests as a pitch-over maneuver AFTER vertical
         launch, not as a tilted launcher.
         
         Without this banner, the operator sees: form says "40°",
         preview shows vertical, no explanation — exactly the
         3-numbers-3-positions confusion the J-LAUNCH-PREVIEW-
         ATTITUDE session closed for the tiltable archetypes.
         This banner closes the same confusion for the vertical-only
         set by NAMING the reason. -->
    <section
      v-if="isVerticalOnlyLauncher && currentElevationDeg < 90"
      class="mt-2 rounded border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-900 dark:text-amber-300"
      data-testid="vertical-only-attitude-advisory"
      data-rule-41-advisory
      role="status"
      aria-live="polite"
    >
      <div class="flex items-start gap-2">
        <span aria-hidden="true" class="font-mono">⚠</span>
        <div class="space-y-1">
          <div class="font-medium">
            {{ t("launchSetupBody.verticalTitle") }}
          </div>
          <div class="text-amber-800 dark:text-amber-400">
            {{ t("launchSetupBody.verticalBodyPre") }}
            <span class="font-mono">{{ launcherType }}</span>
            {{ t("launchSetupBody.verticalBodyMid") }}
            <span class="font-mono">{{ currentElevationDeg.toFixed(1) }}°</span>
            {{ t("launchSetupBody.verticalBodyPost") }}
          </div>
        </div>
      </div>
    </section>

    <!-- ── Launch window ────────────────────────────────────────────── -->
    <section
      class="rounded-lg border border-line bg-gradient-to-b from-graphite-elevated/45 to-graphite-surface/15 p-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_12px_rgba(0,0,0,0.26)]"
      data-testid="launch-window-card"
    >
      <header class="mb-4 flex items-start gap-3">
        <span
          class="grid h-10 w-10 shrink-0 place-items-center rounded-md bg-graphite-deeper text-accent ring-1 ring-accent/35"
          aria-hidden="true"
        >
          <CalendarClock :size="18" :stroke-width="1.7" />
        </span>
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-display text-sm font-medium text-text-primary">
              {{ t("launchSetupBody.launchWindow") }}
            </span>
            <span
              class="rounded border border-line/70 bg-graphite-surface/45 px-1.5 py-0.5 font-mono text-3xs text-text-secondary"
            >
              {{ t("launchSetupBody.windowMetadata") }}
            </span>
          </div>
          <p class="mt-1 max-w-2xl text-2xs leading-relaxed text-text-muted">
            {{ t("launchSetupBody.launchWindowDesc") }}
          </p>
        </div>
      </header>

      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div
          class="rounded-lg border border-line/70 bg-gradient-to-b from-graphite-surface/45 to-graphite-deeper/45 p-3"
        >
          <label class="text-2xs text-text-muted" for="window-start">
            {{ t("launchSetupBody.open") }}
          </label>
          <input
            id="window-start"
            type="datetime-local"
            :value="setup.window_start ?? ''"
            :disabled="isSigned"
            :class="windowInputClass"
            @input="
              patch({
                window_start: ($event.target as HTMLInputElement).value || null,
              })
            "
          />
        </div>
        <div
          class="rounded-lg border border-line/70 bg-gradient-to-b from-graphite-surface/45 to-graphite-deeper/45 p-3"
        >
          <label class="text-2xs text-text-muted" for="window-end">
            {{ t("launchSetupBody.close") }}
          </label>
          <input
            id="window-end"
            type="datetime-local"
            :value="setup.window_end ?? ''"
            :disabled="isSigned"
            :class="windowInputClass"
            @input="
              patch({
                window_end: ($event.target as HTMLInputElement).value || null,
              })
            "
          />
        </div>
      </div>
      <p
        class="mt-3 rounded-lg border border-line/60 bg-graphite-deeper/45 px-3 py-2 text-2xs leading-relaxed text-text-muted"
      >
        {{ t("launchSetupBody.windowNotePre") }}
        <code class="font-mono">mission.yaml</code>
        {{ t("launchSetupBody.windowNoteMid") }}
        <strong class="text-text-primary">{{
          t("launchSetupBody.windowNoteNot")
        }}</strong>
        {{ t("launchSetupBody.windowNotePost") }}
      </p>
      <p
        v-if="windowInvalid"
        class="mt-3 rounded-lg border border-warning/45 bg-warning/10 px-3 py-2 text-2xs text-warning"
        data-testid="window-order-warning"
        role="status"
        aria-live="polite"
      >
        {{ t("launchSetupBody.windowOrderWarning") }}
      </p>
    </section>

    <!-- J-MIS.4.3 — per-page diff panels (Rule #23 reuse of the Page12Frame /
         Page32Navigation pattern). This page authors the tower geometry
         (`launchSetup`) AND the launcher archetype (`launchMode.launcher_type`),
         so it rolls up both prefixes. Each panel self-hides when no baseline /
         no diff is present, so safe to add unconditionally. -->
    <PageDiffPanel page-prefix="launchSetup" />
    <PageDiffPanel
      page-prefix="launchMode"
      :title="t('launchSetupBody.diffLauncherTitle')"
    />

    <WizardFooter
      :pages="SIMULATION_SCENARIO_PAGES"
      :can-continue="canContinue"
      :continue-label="t('launchSetupBody.continueToTarget')"
    >
      <template #secondary>
        <button
          type="button"
          class="inline-flex items-center gap-2 rounded-full border border-accent/35 bg-accent/[0.08] px-5 py-2 font-display text-sm font-medium text-text-primary transition-colors hover:bg-accent/[0.14] focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-wait disabled:opacity-60"
          :disabled="launcherRegistryLoading"
          data-testid="launcher-validate-button-footer"
          @click="loadLauncherValidation(true)"
        >
          <Loader2
            v-if="launcherRegistryLoading"
            :size="14"
            :stroke-width="1.8"
            class="animate-spin"
          />
          <RefreshCw v-else :size="14" :stroke-width="1.8" />
          <span>{{
            launcherValidatedAt
              ? t("launchSetupBody.revalidateLauncher")
              : t("launchSetupBody.validateLauncher")
          }}</span>
        </button>
      </template>
    </WizardFooter>

    <!-- J-LAUNCH-CATALOG-SEED-LOUD — honest amber banner: the catalog
         fetch failed (or timed out) and we fell back to a family default.
         Rule #13 (DAL C/D scope: fallbacks allowed WHEN VISIBLE). The
         operator must understand the shown elevation is NOT the rocket's
         verified loft. The seed already wrote a family-aware default so
         the inputs below are populated, not blank. -->
    <section
      v-if="catalogSeedFailed"
      class="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-900 dark:text-amber-300"
      data-testid="launch-catalog-seed-failed-banner"
      role="alert"
      aria-live="assertive"
    >
      <div class="flex items-start gap-2">
        <AlertTriangle
          :size="14"
          :stroke-width="1.8"
          class="mt-0.5 shrink-0"
          aria-hidden="true"
        />
        <span>{{ t("launchSetupBody.catalogSeedFailed") }}</span>
      </div>
    </section>
  </div>

  <!-- J-LAUNCH-CATALOG-SEED-LOUD — `v-else` for the narrow window before
       the first seed writes (catalog reference + fetch in flight +
       launchSetup still null). Before this fix a null `setup` rendered
       NOTHING (no v-else), so a slow/hung backend produced a permanently
       blank page. Now the operator sees a bounded loading placeholder
       while the fetch races the timeout. This branch self-vanishes the
       moment the seed writes (setupLoading flips false). -->
  <div
    v-else-if="setupLoading"
    class="rounded-lg border border-line/70 bg-graphite-surface/25 p-8"
    data-testid="launch-catalog-seed-loading"
    role="status"
    aria-live="polite"
  >
    <div class="flex items-center gap-3 text-text-secondary">
      <Loader2
        :size="18"
        :stroke-width="1.8"
        class="animate-spin text-accent"
        aria-hidden="true"
      />
      <span class="text-sm">{{ t("launchSetupBody.catalogSeedLoading") }}</span>
    </div>
  </div>
</template>
