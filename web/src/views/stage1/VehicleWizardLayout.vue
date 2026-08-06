<script setup lang="ts">
/**
 * Stage 1 — Vehicle wizard shell (DESIGN_VISION §3.5.2).
 *
 * Layout (post J-WIZARD-HORIZONTAL-NAV, 2026-06-07 — operator-requested
 * de-cramping, Rule #94 operator-decision-support):
 *
 *   • Top strip (sticky, full-width) — wizard sub-step nav as a row of
 *     pills (icon + number + shortLabel). Scrolls horizontally on
 *     narrow viewports.
 *   • Below: 2-column 12-col grid
 *       - Centre (col-span-7 lg) — current page form, lazy-loaded via
 *         <router-view />.
 *       - Right  (col-span-5 lg) — live CesiumJS authored-vehicle preview
 *         + constraint badges.
 *
 * Pre-J-WIZARD-HORIZONTAL-NAV the rail lived as a left aside
 * (col-span-3) and the preview was col-span-4. The operator reported
 * the form + preview both felt cramped while the rail consumed a
 * third of the row. Moving the rail to a top strip + reflowing the
 * remaining 12 columns as 7+5 gives the preview ~27% more width and
 * the form ~40% more, without losing the sub-step landmarks (still
 * sticky at the top edge).
 *
 * On mobile the strip stays at the top (already scrollable) and the
 * form + preview stack as col-span-12 — same behaviour as before.
 */
import { computed, onMounted, provide, ref, watch, watchEffect } from "vue";
import type {
  AerodynamicsSpec,
  VehicleAuthoringPageSlug,
} from "@/types/vehicle";
import { VEHICLE_AUTHORING_PAGE_SLUGS } from "@/types/vehicle";
import { useRoute } from "vue-router";
import { storeToRefs } from "pinia";
import ConstraintBadgeOverlay from "@/components/composer/ConstraintBadgeOverlay.vue";
import CesiumVehiclePreview from "@/components/preview/CesiumVehiclePreview.vue";
import WizardRouteOutlet from "@/components/wizard/WizardRouteOutlet.vue";
import WizardNav from "@/components/wizard/WizardNav.vue";
import SaveScenarioDialog from "@/components/wizard/SaveScenarioDialog.vue";
import SaveVehicleVariantDialog from "@/components/wizard/SaveVehicleVariantDialog.vue";
import SaveStatusBanner from "@/components/wizard/SaveStatusBanner.vue";
import ScenarioModeBanner from "@/components/wizard/ScenarioModeBanner.vue";
import { STAGE_ICONS } from "@/lib/stage-icons";
import { GitFork, Library, Save } from "lucide-vue-next";
import { t } from "@/i18n/useI18n";
import { useDependenciesStore } from "@/stores/useDependenciesStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useRocketStore } from "@/stores/useRocketStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import {
  useDesignFeedback,
  designFeedbackKey,
} from "@/lib/wasm/useDesignFeedback";
import { useCpCgMarkers } from "@/composables/useCpCgMarkers";
import { vehicleDraftToDesignSpec } from "@/composers/draftToDesignSpec";
import { DATA_ONLY_DESIGN_LAUNCH_ANGLE_DEG } from "@/composers/familyDesignProfile";
import {
  resolveStaticStabilityAuthority,
  staticStabilityAuthorityKey,
} from "@/composers/staticStabilityAuthority";
import type { RocketProperties } from "@/api/rockets";
import { vehicleDraftToSpec } from "@/composers/draftToSpec";

const route = useRoute();
const deps = useDependenciesStore();
const vehicle = useVehicleStore();
const rocketStore = useRocketStore();
const scenarioStore = useScenarioStore();

const { baseline } = storeToRefs(vehicle);

const isCatalogReferenceLocked = computed(
  () =>
    scenarioStore.currentScenarioMode === "catalog-reference" ||
    scenarioStore.currentScenarioMeta?.locked === true,
);
const hasCatalogScenarioPointer = computed(
  () =>
    scenarioStore.currentScenarioMode === "catalog-reference" ||
    scenarioStore.currentScenarioMode === "catalog-customized" ||
    scenarioStore.currentScenarioMeta?.locked === true ||
    scenarioStore.currentScenarioMeta?.sourceRocketId !== null,
);
const titleText = computed(() => {
  return vehicle.draft.name || t("wizardChrome.untitledVehicle");
});

// ── Sandbox Mode (J-R7.34.8) — Save scenario + Library actions ──────
//
// Two new header buttons (right of the existing Diff button) wire into
// `useScenarioStore` so the operator can persist the current draft as
// a named scenario without leaving the wizard. The "Library" link is a
// plain `<router-link>` to `/scenarios`.
//
// The dialog itself is shared with `ScenarioLibraryView.vue` (Rule
// #23) — one component, two callers — so any future UX tweak (name
// max length, helper text, autofocus) lands in one place.
//
// @req SR-DSN-SCENARIO-UI-007 Rule #23
const saveScenarioOpen = ref(false);
function openSaveScenario(): void {
  saveScenarioOpen.value = true;
}
function closeSaveScenario(): void {
  saveScenarioOpen.value = false;
}

const saveVehicleVariantOpen = ref(false);
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — "Save as vehicle variant"
// is the operator's way of preserving a CATALOG clone with their edits
// on top. It only makes sense when the draft actually descends from a
// catalog rocket (library-clone arm) — saving a family-default draft as
// a variant would record it as a "variant of Qabthah1" when the
// operator never clicked Qabthah1; pre-plan that was the §54 leak this
// plan structurally closes. We gate the cloneSource fallback on the
// explicit kind check rather than relying on the validator's guarantee
// (cloneSource=null on family-default) — self-documenting + survives a
// future refactor that loosens the validator.
const isLibraryClone = computed(
  () => vehicle.draft.physicsLineage?.kind === "library-clone",
);
const vehicleVariantSourceRocketId = computed(() =>
  vehicle.signedAt !== null && vehicle.serverId !== null
    ? null
    : (scenarioStore.currentScenarioMeta?.sourceRocketId ??
      // J-CLONESOURCE-OPT-OUT: library-clone arm only (gated by isLibraryClone)
      (isLibraryClone.value ? (vehicle.draft.cloneSource ?? null) : null)),
);
const vehicleVariantSourceVehicleId = computed(() =>
  vehicle.signedAt !== null && vehicle.serverId !== null
    ? vehicle.serverId
    : (scenarioStore.currentScenarioMeta?.sourceVehicleId ?? null),
);
const canSaveVehicleVariant = computed(
  () =>
    vehicleVariantSourceRocketId.value !== null ||
    vehicleVariantSourceVehicleId.value !== null,
);
const vehicleVariantDefaultName = computed(() => {
  // Same guard: only borrow the catalog id as the default name suffix
  // when the draft is genuinely a library clone; otherwise fall back to
  // the operator-typed name and the suffix-only "variant" affix when
  // the name is also blank.
  // J-CLONESOURCE-OPT-OUT: library-clone arm only (gated by isLibraryClone)
  const fallback = isLibraryClone.value
    ? (vehicle.draft.cloneSource ?? "")
    : "";
  const base = (vehicle.draft.name || fallback).trim();
  return base ? `${base} variant` : "";
});
const vehicleVariantActionLabel = computed(() => {
  if (vehicle.signedAt !== null) return t("wizardChrome.cloneToEdit");
  return isCatalogReferenceLocked.value
    ? t("wizardChrome.forkVehicle")
    : t("wizardChrome.saveAsVehicleVariant");
});
const vehicleVariantActionAria = computed(() => {
  if (vehicle.signedAt !== null || isCatalogReferenceLocked.value) {
    return t("wizardChrome.forkVehicleAria");
  }
  return t("wizardChrome.saveAsVehicleVariantAria");
});
function openSaveVehicleVariant(): void {
  saveVehicleVariantOpen.value = true;
}
function closeSaveVehicleVariant(): void {
  saveVehicleVariantOpen.value = false;
}

// Mark Stage 1 as "active" the moment the wizard mounts.
watchEffect(() => {
  deps.setActive("vehicle");
});

// Signed-draft guard — exposed to all child pages via provide/inject
// so every wizard page can disable inputs without duplicating the check.
const isSigned = computed(() => vehicle.hasVerifiedSignature);
const isWizardLocked = computed(
  () =>
    isSigned.value ||
    vehicle.signatureVerificationPending ||
    isCatalogReferenceLocked.value,
);
provide("wizardLocked", isWizardLocked);
// Backward-compatible bridge while the older page components still consume
// `wizardSigned` as their generic read-only guard.
provide("wizardSigned", isWizardLocked);
// J-GAP6 — Server-divergence gate (Rule #13 fail-loud + Rule #3 backend
// = source of truth). The debounced autosave can reject the last write
// while the local draft still looks complete; expose that rejected
// state so the shared WizardFooter blocks Continue until it clears,
// preventing a silent UI↔server divergence (the operator advancing over
// unsaved, server-rejected edits).
const serverRejected = computed(() => vehicle.serverState === "error");
provide("wizardServerRejected", serverRejected);
provide(
  "wizardServerRejectedReason",
  computed(() => vehicle.lastError),
);

// J-CAT-DETACH-LEGACY — if a fork/signed VehicleRecord is restored from
// localStorage or reached from Mission, the scenario pointer must stop driving
// catalog-reference UI state. Legacy sessions may only have `serverId`
// persisted; in that case rehydrate the record once to recover
// parentVehicleId/variantOfRocketId before deciding.
let vehicleRecordModeRefreshInFlight = false;
async function detachCatalogPointerIfRecordOwnsWorkspace(): Promise<void> {
  if (!vehicle.serverId) return;
  // J-CAT-FORK-SOLE-GATE — a fork is the SOLE unlock gate. `signedAt !== null`
  // must NOT detach the catalog pointer on its own: a pure catalog-reference
  // vehicle can be signed in place (or arrive pre-signed) without any fork, and
  // detaching there silently unlocked the whole chain (user rule: no fork ⇒
  // locked). Only the backend-owned lineage markers (`parentVehicleId` /
  // `variantOfRocketId`, both set exclusively by `POST /api/vehicles/fork`)
  // prove an explicit fork.
  const isForkRecord = vehicle.isForkWorkspace;
  if (isForkRecord) {
    scenarioStore.detachCatalogPointerForVehicleRecord();
    return;
  }
  if (!hasCatalogScenarioPointer.value || vehicleRecordModeRefreshInFlight) {
    return;
  }
  vehicleRecordModeRefreshInFlight = true;
  try {
    const ok = await vehicle.rehydrateServerRecord();
    if (
      ok &&
      (vehicle.parentVehicleId !== null || vehicle.variantOfRocketId !== null)
    ) {
      scenarioStore.detachCatalogPointerForVehicleRecord();
    }
  } finally {
    vehicleRecordModeRefreshInFlight = false;
  }
}

watch(
  [
    () => vehicle.signedAt,
    () => vehicle.serverId,
    () => vehicle.parentVehicleId,
    () => vehicle.variantOfRocketId,
    hasCatalogScenarioPointer,
  ],
  () => void detachCatalogPointerIfRecordOwnsWorkspace(),
  { immediate: true },
);

// Reference rocket fallback while the draft has no frame yet. The id is
// pulled from the fleet catalog so we never assume a single canonical rocket.
let catalogRecoveryInFlight = false;

function requestCatalogCloneRecovery(): void {
  if (catalogRecoveryInFlight) return;
  catalogRecoveryInFlight = true;
  void vehicle.rehydrateCatalogPropulsion().finally(() => {
    catalogRecoveryInFlight = false;
  });
}

function propulsionRecoveryKey(propulsion: unknown): string {
  const p = propulsion as
    | {
        thrust_curve_ref?: string | null;
        kind?: string | null;
        type?: string | null;
      }
    | null
    | undefined;
  return p?.thrust_curve_ref ?? p?.kind ?? p?.type ?? "missing";
}

watch(
  isCatalogReferenceLocked,
  (locked) => {
    if (!locked) void vehicle.ensureCreated();
  },
  { immediate: true },
);

// Catalog clone recovery must not depend on opening the Aero/TPS pages.
// Older snapshots can already be sitting on Page 1.0 with frame/stages/mass
// populated but aerodynamics/thermal/propulsion still null; the nav checkmarks
// read those draft fields directly, so Page17/Page18-local rescue is too late.
watch(
  () => ({
    source: vehicle.draft.source,
    cloneSource: vehicle.draft.cloneSource,
    lineageKind: vehicle.draft.physicsLineage?.kind,
    lineageRep: vehicle.draft.physicsLineage?.representativeId,
    stageCount: vehicle.draft.stages.length,
    propulsionShape: vehicle.draft.stages
      .map((s) => propulsionRecoveryKey(s.propulsion))
      .join("|"),
    hasAero: vehicle.draft.aerodynamics !== null,
    hasThermal: vehicle.draft.thermal !== null,
  }),
  () => {
    requestCatalogCloneRecovery();
  },
  { immediate: true },
);

onMounted(() => {
  void (async () => {
    // Every Stage-1 entry path verifies the server-owned identity before the
    // page may edit or record review coverage. A persisted browser envelope
    // is only a provisional lock and never a signed verdict.
    const verified = await vehicle.rehydrateServerRecord();
    if (verified) {
      await recordCurrentVehiclePageVisit(
        route.meta?.wizardSlug as string | undefined,
      );
    }
  })();
  // J-R7.7.5.13 — Stale-localStorage / direct-URL recovery.
  //
  // When the wizard is reached without going through a backend-backed
  // Library/Product catalog-mode handler (browser bookmark,
  // page reload, or a draft cached from before catalog hydration
  // shipped in J-R7.7.5.9), `draft.stages[i].propulsion` can hold the
  // literal `SOLID_DEFAULTS` placeholder. The design-feedback overlay
  // then renders `T/W = 40` / `Burn = 0.8 s` for any catalog-cloned
  // rocket — confusing operators and surfaced by the page-1.1 audit.
  //
  // The store action is a no-op when `cloneSource` is null or all
  // stages are already authored, so this is safe to fire on every
  // wizard mount. Failures degrade silently (see store docstring).
  //
  // @req SR-DSN-CATALOG-PROP-002
  requestCatalogCloneRecovery();
});

/**
 * Live 3D spec — derived only from the current draft as soon as Page 1.2
 * (Frame) commits geometry. A blank draft intentionally stays empty: showing
 * a fleet-default body here would misrepresent another vehicle as authored.
 */
const previewSpec = computed(() => vehicleDraftToSpec(vehicle.draft));

const currentTitle = computed(
  () =>
    (route.meta?.title as string | undefined) ??
    t("pipeline.stages.vehicle.title"),
);
const VehicleIcon = STAGE_ICONS.vehicle;

// ── J-R7.RULE82.WIDER-SWEEP — Rule #82 (Completion-Ratio Transparency) ──
//
// Report every authoring-page route open through the dedicated server
// evidence endpoint. The returned server-owned projection is the only value
// shown in `draft.visitedPages`; authored fields never imply a visit. The
// `review` slug is intentionally NOT in VEHICLE_AUTHORING_PAGE_SLUGS —
// visiting it IS the sign action, so counting it would be tautological.
const _VEHICLE_AUTHORING_SET = new Set<string>(VEHICLE_AUTHORING_PAGE_SLUGS);

async function recordCurrentVehiclePageVisit(
  slug: string | undefined,
): Promise<void> {
  if (!slug || !_VEHICLE_AUTHORING_SET.has(slug)) return;
  // A locked catalog reference is an immutable server-owned source, not a
  // VehicleRecord authoring workspace.  Do not let a read-only page visit
  // call recordVisit() -> ensureCreated() and manufacture a draft record (or
  // surface a false "vehicle record is unavailable" save error).  After the
  // operator forks, the catalog lock clears and serverId becomes available;
  // the watcher below then records the current page against that real record.
  if (isCatalogReferenceLocked.value && !vehicle.serverId) return;
  await vehicle.recordVisit(slug as VehicleAuthoringPageSlug);
}

watch(
  () =>
    [
      route.meta?.wizardSlug as string | undefined,
      vehicle.serverId,
      isCatalogReferenceLocked.value,
    ] as const,
  ([slug]) => {
    void recordCurrentVehiclePageVisit(slug);
  },
  { immediate: true },
);

// ── Design-time physics feedback (N3 constraint badges) ──────────────
//
// `feedback.update(spec, launchAngleDeg)` is called whenever authored
// rocket data changes. The design-panel launch angle is data-only:
// prefer the catalog mission-envelope optimal loft when present, else
// use a neutral 45°. Page 1.0 class labels must not change the bottom
// warning badges.
const feedback = useDesignFeedback();
// F3 closure (Rule #23 / #20 / #31) — share THIS single instance with the
// child wizard pages. `Page19Review` injects it (via `designFeedbackKey`)
// instead of spawning a second `useDesignFeedback()` that would race its
// own WASM load + recompute the same Barrowman / ballistic numbers, letting
// its stability card desync from the 3D overlay + constraint badges below.
provide(designFeedbackKey, feedback);
const designSpec = computed(() => vehicleDraftToDesignSpec(vehicle.draft));
const finenessRatio = computed(
  () => vehicle.draft.frame?.finenessRatio ?? null,
);

// Motor burn duration for the Burn-time badge (J-R7.7.5.11). Sourced
// from `DesignSpec.burn_time_s` — the motor's burn time, NOT the
// total flight time. The two diverge by 100x for short-burn ATGMs
// where the motor depletes in <1s but the missile glides for 100+s.
const burnTimeS = computed(() => designSpec.value?.burn_time_s ?? null);

// F-5 closure (J-F5.ESTIMATE-VS-ENVELOPE, 2026-06-05) — cached 6-DoF
// mission envelope from `RocketProperties.mission_envelope`. Flows
// into ConstraintBadgeOverlay so each per-metric badge (T/W + Range
// today) can disclose the higher-fidelity envelope value in its
// tooltip alongside the design-time estimate. Two cases:
//
//   • Cloned from catalog: pull `propertiesById[cloneSource]
//     .mission_envelope` (the cached truth produced by
//     `tools/compute_rocket_mission_envelope.py`). For Qabthah1 this
//     surfaces T/W ≈ 8.05 (peak) vs design-time 6.6 (nominal) +
//     Range ≈ 4.5 km (optimal-loft 55°) vs design-time 2.9 km (ATGM
//     @ 5°). Both numbers are correct under their own assumptions;
//     the operator now SEES both rather than discovering the gap
//     across two screens.
//
//   • Built from scratch: cloneSource is null → no envelope → the
//     badges keep their pre-F-5 single-estimate UI (Rule #34 honest
//     verdict: we can't disclose a truth we don't have).
//
// The lookup is reactive on the cloneSource id, so switching the
// clone in Stage 1 immediately swaps the envelope tooltips.
const missionEnvelope = computed(() => {
  // J-CLONESOURCE-OPT-OUT: library-clone arm only — saveDialogDefaultName fallback
  const cloneId = vehicle.draft.cloneSource;
  if (!cloneId) return null;
  return rocketStore.propertiesById[cloneId]?.mission_envelope ?? null;
});

function envelopeOptimalLoftDeg(
  env: RocketProperties["mission_envelope"] | null,
): number | null {
  const angle = (env as { optimal_range_loft_deg?: number | null } | null)
    ?.optimal_range_loft_deg;
  return typeof angle === "number" && Number.isFinite(angle) ? angle : null;
}

const launchAngleDeg = computed(
  () =>
    envelopeOptimalLoftDeg(missionEnvelope.value) ??
    DATA_ONLY_DESIGN_LAUNCH_ANGLE_DEG,
);

// Kick a per-rocket properties fetch when the cloneSource changes
// (and on mount). The store's propertiesFor() is idempotent +
// cached, so repeated invocations are cheap. We don't await — the
// computed above is reactive on `propertiesById` and will fill in
// the envelope when the fetch resolves. Errors are swallowed
// because this is an enrichment-only path: a failed fetch leaves
// `missionEnvelope` as null and the badges fall back to the
// pre-F-5 single-estimate UI (Rule #34 honest verdict).
watch(
  // J-CLONESOURCE-OPT-OUT: library-clone arm only — useBaseline cloneSource watcher
  () => vehicle.draft.cloneSource,
  (cloneId) => {
    if (cloneId) {
      void rocketStore.propertiesFor(cloneId).catch(() => {
        /* enrichment-only — F-5 badges degrade silently when the
           catalog properties endpoint fails. The estimate-only UI
           is still safe to use. */
      });
    }
  },
  { immediate: true },
);

// Catalog clones carry a higher-fidelity static-stability envelope derived
// from their authored CN/CM tables. Resolve the number + its source once and
// share the same atomic result with Page 1.9, the 3-D markers, and the
// constraint badge. A stability-relevant fork edit invalidates catalog
// authority and returns all three consumers to live WASM together.
const catalogStability = computed(() => {
  const cloneId = vehicle.draft.cloneSource;
  if (!cloneId) return null;
  return rocketStore.propertiesById[cloneId]?.stability ?? null;
});
const resolvedStaticStability = computed(() =>
  resolveStaticStabilityAuthority({
    draft: vehicle.draft,
    baseline: baseline.value,
    catalogStability: catalogStability.value,
    liveFull: feedback.staticMarginFull.value,
    liveDry: feedback.staticMarginDry.value,
  }),
);
provide(staticStabilityAuthorityKey, { result: resolvedStaticStability });
const resolvedStaticMarginFull = computed(
  () => resolvedStaticStability.value.full,
);
const resolvedStaticMarginDry = computed(
  () => resolvedStaticStability.value.dry,
);

// F12-A closure (Rule #31 / Rule #16) — Page 1.7 CA multiplier.
//
// The badges (Pressure, Range, Max-g) are driven by the WASM 3-DoF
// ballistic estimator, which computes Cd from geometry. When the
// operator adjusts the CA multiplier knob on Page 1.7 the badges
// must reflect the scaled drag. Without this wiring, the badges
// were frozen at the geometric Cd regardless of the knob — the
// operator saw the same Range/Max-g/Pressure before and after a 3×
// drag change, while the sim used the correct value (F12-A gap).
const aeroCdMultiplier = computed(
  () =>
    (vehicle.draft.aerodynamics as AerodynamicsSpec | null)?.caMultiplier ??
    1.0,
);

watch(
  [designSpec, launchAngleDeg, aeroCdMultiplier],
  ([spec, angle, cdMult]) => {
    if (spec) {
      feedback.update(spec, angle, cdMult);
    } else {
      feedback.clear?.();
    }
  },
  { immediate: true, deep: true },
);

// ── CP/CG marker overlay (J-R7.21-CPCG ROCKET_3D_PLAN F20) ───────────
//
// Layers source-backed engineering callouts over the visible CesiumJS canvas.
// The Cesium preview consumes the same worst-case wet/dry payload as Page 1.9
// and positions CP/CG by x-from-nose / authored length. Three.js remains
// offscreen only while the authored procedural geometry is exported to GLB.
//
// Reactive pipeline:
//   useDesignFeedback.update(designSpec) — already wired above —
//     populates `feedback.staticMarginFull` + `staticMarginDry`,
//   useCpCgMarkers(designSpec, …) computes world-space Y coords,
//   <CesiumVehiclePreview> rebuilds the Cesium Model + DOM labels on every
//   authored spec / marker payload change.
//
// Pure visualisation, DAL D (design_only). No flight-binary dependency.
//
// @req SR-DSN-CPCG-MARKER-001 SR-DSN-CPCG-MARKER-002
//      SR-DSN-CPCG-MARKER-003 SR-DSN-CPCG-MARKER-004
const { markers: cpCgMarkers } = useCpCgMarkers(
  designSpec,
  resolvedStaticMarginFull,
  resolvedStaticMarginDry,
);
</script>

<template>
  <div class="min-w-0 max-w-full space-y-4 overflow-x-hidden">
    <!-- ════════════════════════════════════════════════════════════════
         WIZARD HEADER — Layered record chrome (J-WIZARD-COMPACT-HEADER)

         Pre-fix (J-R7.31.18 / earlier): the header was a 3-block
         vertical stack — breadcrumb + giant title row (h-14 icon +
         clamp(2rem,4.5vw,3rem) h1) + max-w-2xl description — separated
         by `space-y-6`, total ~265px of vertical space before the
         wizard content began. The operator opened the wizard and saw
         a "Qabthah1" headline that took 30% of the viewport before
         any authoring surface appeared. Triggered by user observation
         (2026-06-08): «انظر الى صفحات الواجهة كم تأخذ من مساحة لشيء
         يمكن ان يكون في سطر واحد».

         Post-fix evolved again after the operator's 2026-06-20 visual
         review: the record chrome is split into layers instead of
         forcing name, provenance chips, actions, and nav into one dense
         row. A small metadata line establishes "1 / 8 · Vehicle"; the
         record name owns the next line; provenance chips sit beneath the
         name; secondary actions stay in their own right-side cluster.
         The "Wizard pages" label above the nav row remains removed (the
         existing `aria-label` on the `<nav>` element already announces
         "Wizard sub-step nav" to screen readers — Rule #23 single source).

         Rule #94 condition #1 (reasonable starting point) +
         condition #4 (cognitive load — the operator's eye lands on
         the authoring surface, not the page chrome) reinforced.
         Rule #38 verdict honesty: the description text is preserved
         (a11y + tooltip), not deleted; the breadcrumb + title +
         actions all stay (just on one line); the nav label moves
         from visible chrome to ARIA-only.
         ════════════════════════════════════════════════════════════ -->
    <header class="wizard-record-header border-b border-line/80 pb-4">
      <div
        class="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between"
      >
        <div class="min-w-0">
          <div
            class="wizard-record-meta flex min-w-0 flex-wrap items-center gap-2 font-mono text-3xs text-text-muted"
          >
            <span
              class="rounded border border-line bg-graphite-surface/70 px-2 py-0.5 text-text-secondary"
              >stage 01</span
            >
            <!-- This is the Stage-1 page position, not an approval count.
                 Using nav.pipelineCounter here rendered the false claim
                 "1/8 approved" even for an unsigned catalog reference. -->
            <span data-testid="wizard-page-position">1 / 8</span>
            <span class="text-text-muted/45">·</span>
            <span class="text-accent">{{
              t("pipeline.stages.vehicle.title")
            }}</span>
          </div>

          <div class="mt-3 flex min-w-0 items-center gap-3">
            <span
              class="wizard-record-icon grid h-10 w-10 shrink-0 place-items-center rounded-md bg-graphite-surface text-accent ring-1 ring-white/8"
              :title="t('pipeline.stages.vehicle.description')"
              aria-hidden="true"
            >
              <component :is="VehicleIcon" :size="19" :stroke-width="1.7" />
            </span>

            <div class="min-w-0 flex-1">
              <!--
                J-R7.31.18 Rule #31 audit closure — split title bar
                preserves truncating name sibling + shrink-0 modified chip.
                The status chips now sit below the name, so the title remains
                the dominant record identifier instead of competing with
                provenance badges and action buttons.
              -->
              <h1
                class="wizard-record-title flex min-w-0 items-baseline gap-2 font-display text-2xl font-semibold leading-tight text-text-primary"
                :title="titleText"
                data-testid="wizard-title"
              >
                <span
                  class="min-w-0 truncate"
                  data-testid="wizard-title-name"
                  >{{
                    vehicle.draft.name || t("wizardChrome.untitledVehicle")
                  }}</span
                >
              </h1>

              <div class="mt-2 flex min-w-0 flex-wrap items-center gap-2">
                <ScenarioModeBanner inline />
              </div>
            </div>
          </div>
        </div>

        <!-- Action cluster — secondary actions stay out of the title flow -->
        <div
          class="wizard-action-cluster flex w-full shrink-0 flex-wrap items-center gap-2 lg:w-auto lg:justify-end lg:pt-3"
        >
          <button
            v-if="canSaveVehicleVariant"
            type="button"
            class="wizard-action-button inline-flex items-center gap-2 rounded-md border border-line bg-graphite-deeper px-3 py-2 text-2xs font-medium text-text-secondary transition-colors hover:border-accent/50 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-50"
            data-testid="wizard-save-vehicle-variant-button"
            :disabled="scenarioStore.savingVehicleVariant"
            :aria-label="vehicleVariantActionAria"
            @click="openSaveVehicleVariant"
          >
            <GitFork :size="14" :stroke-width="1.7" aria-hidden="true" />
            <span>{{ vehicleVariantActionLabel }}</span>
          </button>
          <button
            v-if="!isCatalogReferenceLocked"
            type="button"
            class="wizard-action-button inline-flex items-center gap-2 rounded-md border border-line bg-graphite-deeper px-3 py-2 text-2xs font-medium text-text-secondary transition-colors hover:border-accent/50 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            data-testid="wizard-save-scenario-button"
            :aria-label="t('wizardChrome.saveAsScenarioAria')"
            @click="openSaveScenario"
          >
            <Save :size="14" :stroke-width="1.7" aria-hidden="true" />
            <span>{{ t("wizardChrome.saveAsScenario") }}</span>
          </button>
          <router-link
            :to="{ name: 'scenarios.library' }"
            class="wizard-action-button inline-flex items-center gap-2 rounded-md border border-line bg-graphite-deeper px-3 py-2 text-2xs font-medium text-text-secondary transition-colors hover:border-accent/50 hover:text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            data-testid="wizard-scenario-library-link"
          >
            <Library :size="14" :stroke-width="1.7" aria-hidden="true" />
            <span>{{ t("nav.library") }}</span>
          </router-link>
        </div>
      </div>

      <!-- Screen-reader-only description; sighted users get it via icon tooltip -->
      <span class="sr-only">{{
        t("pipeline.stages.vehicle.description")
      }}</span>
    </header>

    <!-- Signed-draft banner — visible on every page when the record is frozen -->
    <div
      v-if="isSigned"
      class="flex items-center gap-3 rounded-lg border border-warning/30 bg-warning/[0.04] px-4 py-3 text-2xs text-warning"
    >
      {{ t("wizardChrome.signedFrozen") }} —
      {{ t("wizardChrome.cloneToEdit") }}.
    </div>

    <!--
      J-R7.PAGE10.GAP2 (2026-06-03) — Persistent save-status banner.
      Renders only when `serverState ∈ {offline, error}`; the `synced`
      happy path stays visually clean. Toast handles "you can act now"
      (auto-dismiss 8s); this banner is the persistent at-a-glance
      signal + retry affordance for operators who missed the toast.
      Same component will mount in Mission + GNC wizards in their
      respective GAP2 follow-ups (Rule #23 reuse).
    -->
    <SaveStatusBanner
      :server-state="vehicle.serverState"
      :last-error="vehicle.lastError"
      :on-retry="() => vehicle.retry()"
    />

    <!-- J-R7.7.5.13-HONESTY (2026-06-17) — catalog propulsion rehydrate failed.
         The draft needed a catalog refresh (direct-URL / stale localStorage) but
         the fetch/parse failed, so the design overlay is showing STORED /
         placeholder propulsion (e.g. SOLID_DEFAULTS T/W ≈ 40, Burn ≈ 0.8 s), NOT
         catalog truth. Pre-fix this failure was swallowed silently. Re-opening
         from the library re-fires the rehydrate. -->
    <div
      v-if="vehicle.catalogRehydrateError"
      class="flex items-start gap-2 rounded border border-warning/45 bg-warning/[0.06] px-3 py-2 text-2xs leading-relaxed text-warning"
      role="status"
      data-testid="catalog-rehydrate-warning"
    >
      <span aria-hidden="true">⚠</span>
      <span>{{ t("wizardChrome.catalogRehydrateFailed") }}</span>
    </div>

    <!-- ════════════════════════════════════════════════════════════════
         TOP STRIP — wizard sub-step nav (horizontal row)
         (J-WIZARD-HORIZONTAL-NAV 2026-06-07)

         Sticky to the viewport top so the operator never loses the
         sub-step landmarks while scrolling through long forms. The
         row scrolls horizontally on its own when the viewport is too
         narrow for all 8 pills.
         ════════════════════════════════════════════════════════════ -->
    <!--
      Sticky horizontal sub-step nav (J-WIZARD-HORIZONTAL-NAV 2026-06-07).
      Operator never loses sub-step landmarks while scrolling long forms.
      The row scrolls horizontally on its own when the viewport is too
      narrow for all 8 pills.

      J-WIZARD-COMPACT-HEADER (2026-06-08): the visible "Wizard pages"
      label above the row was removed — the existing `aria-label` on
      this `<nav>` element already announces the role to screen readers
      (Rule #23 single source). Pre-fix the visible label cost ~28px
      of vertical space (label + mb-2) that the operator gained no
      information from (the pills below visibly enumerate every page).
    -->
    <nav
      class="sticky top-16 z-20 -mx-4 min-w-0 max-w-[calc(100%+2rem)] overflow-x-hidden !mt-2 border-b border-line bg-graphite-deeper/95 px-4 py-2 backdrop-blur supports-[backdrop-filter]:bg-graphite-deeper/80"
      :aria-label="
        t('wizardChrome.navAriaLabel', {
          stageTitle: t('pipeline.stages.vehicle.title'),
          pageTitle: currentTitle,
        })
      "
    >
      <WizardNav orientation="horizontal" />
    </nav>

    <!-- ════════════════════════════════════════════════════════════════
         12-COL GRID — Form (7) · 3D Preview (5)
         ════════════════════════════════════════════════════════════ -->
    <div class="grid min-w-0 max-w-full grid-cols-12 gap-x-6 gap-y-10 !mt-2">
      <!-- Centre — current page form -->
      <main
        class="col-span-12 min-w-0 max-w-full min-h-[60vh] overflow-x-hidden lg:col-span-7"
      >
        <WizardRouteOutlet />
      </main>

      <!-- Right — live 3D viewer -->
      <aside
        class="col-span-12 min-w-0 max-w-full lg:col-span-5 lg:pr-4 xl:pr-6"
      >
        <div class="lg:sticky lg:top-20">
          <div
            class="relative aspect-square w-full overflow-hidden px-4 sm:px-5 lg:px-6 xl:px-7"
            data-testid="wizard-right-canvas"
            data-variant="bare"
          >
            <div class="relative h-full w-full">
              <!--
                Subtle depth glow — a soft cyan bloom centred behind the
                rocket that fades fully into the page background. Adds the
                sense of "the rocket is lit in space" depth the operator
                asked for (flat → dimensional) WITHOUT a frame: no border,
                no edge, no separate panel — just light that dissolves into
                the page. Pointer-events-none so it never blocks the canvas.
              -->
              <div
                class="pointer-events-none absolute inset-0"
                style="
                  background: radial-gradient(
                    ellipse 55% 50% at 50% 42%,
                    rgba(79, 184, 214, 0.1),
                    rgba(79, 184, 214, 0.03) 45%,
                    transparent 72%
                  );
                "
                aria-hidden="true"
              />
              <CesiumVehiclePreview
                :spec="previewSpec"
                :markers="cpCgMarkers"
              />
            </div>
          </div>

          <!-- ── Constraint badges (N3) ──
               The "Design constraints" header + the Rule #34 estimate marker
               now live INSIDE ConstraintBadgeOverlay (Finding 2 closure) so the
               red/green verdict surface and its design-time label travel
               together (Rule #23 + #34).

               The square preview canvas has usable empty space below the
               rocket on wide screens, so the tiles lift into that zone rather
               than waiting below the full canvas. -->
          <div
            v-if="designSpec"
            class="relative z-10 -mt-16 px-4 sm:px-5 lg:px-6 xl:px-7"
          >
            <ConstraintBadgeOverlay
              :feedback="feedback"
              :static-margin-full="resolvedStaticMarginFull"
              :fineness-ratio="finenessRatio"
              :burn-time-s="burnTimeS"
              :mission-envelope="missionEnvelope"
              :stage-count="vehicle.draft.stages.length"
            />
          </div>
        </div>
      </aside>
    </div>

    <!-- ════════════════════════════════════════════════════════════════
         Sandbox Mode — Save scenario dialog (J-R7.34.8).
         Same component as the library "Save current" CTA, mounted here
         so the wizard header button can open it without a route change.
         Closes on cancel; on save we close + leave the operator in the
         wizard (no auto-navigation — they can hop to /scenarios from
         the Library link whenever they want).
         ════════════════════════════════════════════════════════════ -->
    <SaveScenarioDialog
      :open="saveScenarioOpen"
      @close="closeSaveScenario"
      @saved="closeSaveScenario"
    />
    <SaveVehicleVariantDialog
      :open="saveVehicleVariantOpen"
      :default-name="vehicleVariantDefaultName"
      @close="closeSaveVehicleVariant"
      @saved="closeSaveVehicleVariant"
    />
  </div>
</template>

<style scoped>
.wizard-record-header,
.wizard-record-meta,
.wizard-record-title,
.wizard-action-button {
  letter-spacing: 0;
}

.wizard-record-meta {
  text-transform: uppercase;
}

.wizard-record-icon,
.wizard-action-button {
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04);
}

.wizard-record-title {
  font-variation-settings: "opsz" 28;
  overflow-wrap: anywhere;
}

.wizard-action-button {
  min-height: 2.25rem;
  max-width: 100%;
}

.wizard-action-button span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
