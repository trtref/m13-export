import {
  createRouter,
  createWebHistory,
  type RouteRecordRaw,
} from "vue-router";
import { watch } from "vue";
import { WIZARD_PAGES } from "@/types/vehicle";
import { SIMULATION_SCENARIO_PAGES } from "@/types/simulationScenario";
import { wizardOrderingGuard } from "@/router/wizardOrderingGuard";
import { crossStageGuard } from "@/router/crossStageGuard";
// SIM_PAGES no longer needed in the router post-J-STAGE4-LIVE.PHASE-2 —
// the single Cinema route is mounted explicitly + the 5 legacy redirects
// are generated from a literal array (see `simLegacyRedirects` below).
// SIM_PAGES still exists in `@/types/sim` (as a 1-entry SSOT for the
// Cinema WizardFooter + SimWizardNav).
import { VERIFY_PAGES } from "@/types/verify";
import { VALIDATE_PAGES } from "@/types/validate";
import { BURN_PAGES } from "@/types/burn";
import {
  captureWizardScrollSnapshot,
  wizardScrollBehavior,
} from "@/router/scrollBehavior";
import { localizedDocumentTitle } from "@/router/documentTitle";
import { useLocale } from "@/i18n/useI18n";

/**
 * Every stage now owns a complete wizard. The `pageComponentFor` helpers
 * are exhaustive over the slug union, so the `default` arm is unreachable
 * in practice; we throw there to surface any future drift loudly instead
 * of silently routing to a placeholder.
 */
const vehicleWizardChildren: RouteRecordRaw[] = WIZARD_PAGES.map((p) => ({
  path: p.slug,
  name: p.routeName,
  component: () => import(`@/views/stage1/${pageComponentFor(p.slug)}.vue`),
  meta: {
    stageId: "vehicle",
    wizardSlug: p.slug,
    title: `Vehicle · ${p.title}`,
    titleKey: p.titleKey,
    titlePrefixKey: "stage1.sidebarTitle",
  },
}));

function pageComponentFor(slug: string): string {
  switch (slug) {
    case "entry":
      return "Page10Entry";
    case "mission-class":
      return "Page11MissionClass";
    case "frame":
      return "Page12Frame";
    case "stages":
      return "Page13Stages";
    // J-ARCH-PYRO-MOVE — Page 1.5 removed from wizard nav.
    // Pyro hardware → Stage 6.5; staging events → Page 1.3.
    case "mass":
      return "Page16Mass";
    case "aerodynamics":
      return "Page17Aerodynamics";
    case "thermal":
      return "Page18Thermal";
    case "review":
      return "Page19Review";
    default:
      throw new Error(`vehicle wizard: unknown slug '${slug}'`);
  }
}

const vehicleRoute: RouteRecordRaw = {
  path: "/stage/vehicle",
  component: () => import("@/views/stage1/VehicleWizardLayout.vue"),
  meta: { stageId: "vehicle", title: "Vehicle" },
  children: [
    {
      path: "",
      name: "stage.vehicle",
      redirect: { name: "stage.vehicle.entry" },
    },
    ...vehicleWizardChildren,
  ],
};

// ── Stage 2 — Mission wizard ────────────────────────────────────────────────
//
// J-R7.21.22 — `meta.rightRail` declares the per-page content for the
// `MissionWizardLayout` right rail. The shell reads this and renders:
//
//   * `'globe'`      → live Cesium MissionMap (default for legacy pages)
//   * `'launcher3d'` → LaunchPlatformPreviewRail (Page 2.3 launcher viewer)
//   * `'none'`       → no rail; centre column widens to col-span-9
//
// Rationale per page:
//   * 2.1 mission-type   → abstract picker, no geometry → 'none'
//   * 2.2 launch-site    → operator picks lat/lon → 'globe'
//   * 2.3 launch-setup   → operator picks launcher type, lat/lon locked
//                          from 2.2 → 'launcher3d' (3D launcher preview)
//   * 2.4 target-type    → type picker; globe shows context → 'globe'
//   * 2.5 target-details → operator picks target lat/lon → 'globe'
//   * 2.6 environment    → wind/atmo at site; globe shows context → 'globe'
//   * 2.7 constraints    → authored geofence geometry → 'globe'
//   * 2.8 success        → recovery zone context → 'globe'
//   * 2.9 trajectory     → generated trajectory drawn on globe → 'globe'
//   * 2.10 review        → final overview → 'globe'
type MissionRightRail = "globe" | "launcher3d" | "none";

const MISSION_RIGHT_RAIL: Readonly<Record<string, MissionRightRail>> =
  Object.freeze({
    "mission-type": "none",
    "launch-site": "globe",
    "launch-setup": "launcher3d",
    "target-type": "globe",
    "target-details": "globe",
    trajectory: "globe",
    environment: "globe",
    constraints: "globe",
    success: "globe",
    review: "globe",
  });

const missionWizardChildren: RouteRecordRaw[] = SIMULATION_SCENARIO_PAGES.map((p) => ({
  path: p.slug,
  name: p.routeName,
  component: () =>
    import(`@/views/stage2/${missionPageComponentFor(p.slug)}.vue`),
  meta: {
    stageId: "mission",
    wizardSlug: p.slug,
    title: `Simulation Scenario · ${p.title}`,
    rightRail: MISSION_RIGHT_RAIL[p.slug] ?? "globe",
  },
}));

function missionPageComponentFor(slug: string): string {
  switch (slug) {
    case "mission-type":
      return "Page21MissionType";
    case "launch-site":
      return "Page22LaunchSite";
    case "launch-setup":
      return "Page23LaunchSetup";
    case "target-type":
      return "Page24TargetType";
    case "target-details":
      return "Page25TargetDetails";
    case "trajectory":
      return "Page26Trajectory";
    case "environment":
      return "Page27Environment";
    case "constraints":
      return "Page28Constraints";
    case "success":
      return "Page29Success";
    case "review":
      return "Page210Review";
    default:
      throw new Error(`mission wizard: unknown slug '${slug}'`);
  }
}

const missionRoute: RouteRecordRaw = {
  path: "/stage/mission",
  component: () => import("@/views/stage2/MissionWizardLayout.vue"),
  meta: { stageId: "mission", title: "Simulation Scenario" },
  children: [
    {
      path: "",
      name: "stage.mission",
      redirect: { name: "stage.mission.mission-type" },
    },
    ...missionWizardChildren,
  ],
};

// J-GNC-LIVE-LAB.HARD-DELETE.PHASE-2 (2026-06-06) — Files deleted, tests
// migrated. The 7 legacy Vue files (Page31/32/33/33b/34/35/37) +
// `GncWizardLayout.vue` + `LegacyGncBanner.vue` are gone. Every feature
// they hosted lives inside the Live Lab cards (`GncSensorsCard`,
// `GncNavigationCard`, `GncSeekerCard`, `GncGuidanceCard`, `GncControlCard`,
// `GncAllocationCard`, `GncReviewCard`). The router keeps the retired
// slug NAMES so every existing `router-link :to="{ name: 'stage.gnc.<slug>' }"`
// callsite in cross-stage breadcrumbs
// resolves bit-exact (Rule #20 deep-link parity) — only the destination
// changed.
//
// J-GNC-LIVE-LAB.FLIGHT-PARAMS (2026-06-16) — `tuning` JOINS the retired set.
// Page36Tuning was the last orphan: its route had no nav entry (operator
// could only reach it by typing the URL). Its UNIQUE capabilities — the
// scheduler-rate editor + the signed ParameterStore commits/history/rollback
// (SR-PARAM-*) — moved into `GncFlightParamsCard` inside the Live Lab
// ("Flight Params" inspector section). Its DUPLICATE gain sliders
// (PN/APN/PID/LQR/EKF) were dropped — those are authored on the dedicated
// Live Lab cards (Rule #23). So `stage.gnc.tuning` now redirects to the
// Live Lab like the other six, and `Page36Tuning.vue` is deleted.
const RETIRED_GNC_SLUGS = [
  "sensors",
  "navigation",
  "guidance",
  "seeker",
  "control",
  "allocation",
  "tuning",
  "review",
] as const;

const gncLegacyRedirects: RouteRecordRaw[] = RETIRED_GNC_SLUGS.map((slug) => ({
  path: slug,
  name: `stage.gnc.${slug}`,
  redirect: { name: "stage.gnc.live-lab" },
  meta: {
    stageId: "gnc",
    wizardSlug: slug,
    title: `GNC · ${slug}`,
    // J-GNC-LIVE-LAB.HARD-DELETE.PHASE-1 marker — pinned by
    // `web/src/router/__tests__/gnc_legacy_redirects.spec.ts` so the
    // retirement contract stays explicit at the router boundary.
    gncLegacyRetired: true,
  },
}));

const gncRoute: RouteRecordRaw = {
  path: "/stage/gnc",
  // No parent layout — the deleted `GncWizardLayout.vue` only existed to
  // wrap the legacy pages. The surviving route (Live Lab) is self-contained:
  // it provides its own cross-tab toasts + diff infrastructure inline, and
  // hosts every GNC surface (Sensors → Allocation, Gains, Monte Carlo,
  // Faults, Flight Params, Review) as inspector cards.
  meta: { stageId: "gnc", title: "GNC" },
  children: [
    // J-GNC-LIVE-LAB.ROUTING (2026-06-06) — `/stage/gnc` (no path)
    // lands on the Live Lab single-page surface.
    { path: "", name: "stage.gnc", redirect: { name: "stage.gnc.live-lab" } },
    ...gncLegacyRedirects,
  ],
};

// J-GNC-LIVE-LAB — single-page Live Comparison Lab (DESIGN_VISION §5).
// Hosts the 7 GNC cards (Sensors → Nav → Seeker → Guidance → Control →
// Allocation → Review) in one scrollable column WITH a sticky live
// comparison panel that re-runs the simulator on every tuning change
// — the operator sees the trajectory move under their hand instead of
// guessing across 8 disclosure-hidden pages. Mounted as a standalone
// route (no shared layout) because the Live Lab is its own shell — no
// right rail, no per-page nav. Post-J-GNC-LIVE-LAB.HARD-DELETE.PHASE-2
// this is the ONLY GNC component-mount route besides Tuning.
const gncLiveLabRoute: RouteRecordRaw = {
  // J-GNC-NAV-COLLAPSE — the work mode is the page's primary axis, so it
  // belongs in the URL: the stage stepper and the mode tabs then read as ONE
  // location (`GNC › Diagnose`) instead of two independent position indicators,
  // and a diagnosis is shareable by link. The segment is optional so every
  // existing `{ name: "stage.gnc.live-lab" }` callsite resolves unchanged.
  path: "/stage/gnc/live-lab/:mode(readiness|compare|diagnose|evidence)?",
  name: "stage.gnc.live-lab",
  component: () => import("@/views/stage3/GncFlowView.vue"),
  meta: { stageId: "gnc", title: "GNC · Live Lab" },
};

// ── Stage 4 — Simulate (Cinema only) ────────────────────────────────────────

const executionRoute: RouteRecordRaw = {
  path: "/stage/execution",
  name: "stage.execution",
  component: () => import("@/views/execution/FlightExecutionView.vue"),
  meta: { stageId: "execution", title: "Flight Execution" },
};

// J-STAGE4-LIVE.PHASE-2 (2026-06-06) — Files deleted, tests migrated.
// The 5 legacy Vue files (Page41Run/Page42Charts/Page43Map/Page45Review/
// Page46Compare) + their 11 report panels (Acceptance/Aero/Envelope/
// GLoad/Launcher/Propulsion/Rcs/Seeker/Spin/Wind/Ablation) are gone.
// Cinema is the canonical Stage 4 surface. The 5 retired slugs keep
// their route NAMES so every existing `router-link :to="{ name:
// 'stage.simulate.<slug>' }"` callsite resolves bit-exact (Rule #20
// deep-link parity) — only the destination changed.
//
// The features the legacy pages offered now live in:
//   * Run/Charts/Map/Compare — inside the GNC Live Lab live comparison
//     panel (single physics engine — Rule #85 / #51 closure).
//   * Heavy report panels — Stage 5 Verify owns the strict
//     certification gate (Rule #75 + #87 certification chain, Stage 5
//     is its hard loop).
//   * Strict sign-off — Stage 5 Verify (J-PIPELINE.G6 closure moved
//     the Lock there too; Stage 4 is now a soft gate only — Rule #50/#61).
// J-GNC-LIVE-LAB.SENSITIVITY (2026-06-16) — `sensitivity` JOINS the
// retired set. Page 4.8 was an orphan (its route had NO nav entry —
// reachable only by typing the URL). Its UNIQUE capability — the
// first-order variance Tornado ranking (POST /api/runs/sensitivity) —
// moved into `GncSensitivityCard` inside the GNC Live Lab, mounted as
// the sibling of the Monte Carlo panel (MC measures the TOTAL dispersion;
// Sensitivity DECOMPOSES it). Both now share the live `buildCurrentRequest`
// so the sweep analyses the ACTUAL GNC stack instead of the old hardcoded
// preset roster. So `stage.simulate.sensitivity` now redirects to Cinema
// like the other five, and `Page48Sensitivity.vue` is deleted.
const RETIRED_STAGE4_SLUGS = [
  "run",
  "charts",
  "map",
  "review",
  "compare",
  "sensitivity",
] as const;

const simLegacyRedirects: RouteRecordRaw[] = RETIRED_STAGE4_SLUGS.map(
  (slug) => ({
    path: slug,
    name: `stage.simulate.${slug}`,
    redirect: { name: "stage.simulate.cinema" },
    meta: {
      stageId: "simulate",
      wizardSlug: slug,
      title: `Simulate · ${slug}`,
      // J-STAGE4-LIVE.3 marker — pinned by
      // `web/src/router/__tests__/stage4_legacy_redirects.spec.ts` so the
      // retirement contract stays explicit at the router boundary.
      stage4LegacyRetired: true,
    },
  }),
);

const simCinemaRoute: RouteRecordRaw = {
  path: "cinema",
  name: "stage.simulate.cinema",
  component: () => import("@/views/stage4/Page44Cinema.vue"),
  meta: {
    stageId: "simulate",
    wizardSlug: "cinema",
    title: "Simulate · Cinema",
  },
};

const simRoute: RouteRecordRaw = {
  path: "/stage/simulate",
  // SimWizardLayout stays — it provides cross-cutting Stage 4 chrome
  // (RunWarningsBanner integration, layout watchers). Cinema mounts as
  // a child so the layout wraps it consistently with how other stages
  // wrap their hero pages.
  component: () => import("@/views/stage4/SimWizardLayout.vue"),
  meta: { stageId: "simulate", title: "Simulate" },
  children: [
    // J-STAGE4-LIVE.3 — Cinema is the hero page now (was `run`).
    {
      path: "",
      name: "stage.simulate",
      redirect: { name: "stage.simulate.cinema" },
    },
    simCinemaRoute,
    ...simLegacyRedirects,
  ],
};

// ── Stage 5 — Verify wizard ─────────────────────────────────────────────────

const verifyWizardChildren: RouteRecordRaw[] = VERIFY_PAGES.map((p) => ({
  path: p.slug,
  name: p.routeName,
  // Dedicated pages are used for the prerequisite and signed review:
//   fleet  → Page 5.0 (durable prerequisite)
//   review → Page 5.5 (decision summary + cryptographic sign)
//   *      → SuiteRunnerPage (the 4 suite-specific pages)
  component: () => {
    if (p.slug === "review") return import("@/views/stage5/Page55Review.vue");
    if (p.slug === "fleet")
      return import("@/views/stage5/FleetAcceptancePage.vue");
    return import("@/views/stage5/SuiteRunnerPage.vue");
  },
  meta: { stageId: "verify", wizardSlug: p.slug, title: `Verify · ${p.title}` },
}));

const verifyRoute: RouteRecordRaw = {
  path: "/stage/verify",
  component: () => import("@/views/stage5/VerifyWizardLayout.vue"),
  meta: { stageId: "verify", title: "Verify" },
  children: [
    {
      path: "",
      name: "stage.verify",
      redirect: { name: "stage.verify.fleet" },
    },
    ...verifyWizardChildren,
  ],
};

// ── Stage 6 — single canonical Hardware Configurator ───────────────────────

const hardwareRoute: RouteRecordRaw = {
  path: "/stage/hardware",
  component: () => import("@/views/stage6/HardwareWizardLayout.vue"),
  meta: { stageId: "hardware", title: "Hardware" },
  children: [
    {
      path: "",
      name: "stage.hardware",
      redirect: { name: "stage.hardware.configurator" },
    },
    {
      path: "configurator",
      name: "stage.hardware.configurator",
      component: () => import("@/views/stage6/HardwareConfiguratorView.vue"),
      meta: {
        stageId: "hardware",
        wizardSlug: "configurator",
        title: "Hardware · Configurator",
      },
    },
  ],
};

// ── Stage 7 — Validate wizard ───────────────────────────────────────────────

const validateWizardChildren: RouteRecordRaw[] = VALIDATE_PAGES.map((p) => ({
  path: p.slug,
  name: p.routeName,
  component: () =>
    p.slug === "review"
      ? import("@/views/stage7/Page75Review.vue")
      : import("@/views/stage7/HwSuiteRunnerPage.vue"),
  meta: {
    stageId: "validate",
    wizardSlug: p.slug,
    title: `Validate · ${p.title}`,
  },
}));

const validateRoute: RouteRecordRaw = {
  path: "/stage/validate",
  component: () => import("@/views/stage7/ValidateWizardLayout.vue"),
  meta: { stageId: "validate", title: "Validate" },
  children: [
    {
      path: "",
      name: "stage.validate",
      redirect: { name: "stage.validate.sensor-calibration" },
    },
    ...validateWizardChildren,
  ],
};

// ── Stage 8 — Burn wizard ───────────────────────────────────────────────────

const burnWizardChildren: RouteRecordRaw[] = BURN_PAGES.map((p) => ({
  path: p.slug,
  name: p.routeName,
  component: () => import(`@/views/stage8/${burnPageComponentFor(p.slug)}.vue`),
  meta: { stageId: "burn", wizardSlug: p.slug, title: `Burn · ${p.title}` },
}));

function burnPageComponentFor(slug: string): string {
  switch (slug) {
    case "target":
      return "Page81Target";
    case "build":
      return "Page82Build";
    case "sign":
      return "Page83Sign";
    case "upload":
      return "Page84Upload";
    case "cert":
      return "Page85Cert";
    default:
      return "Page81Target";
  }
}

const burnRoute: RouteRecordRaw = {
  path: "/stage/burn",
  component: () => import("@/views/stage8/BurnWizardLayout.vue"),
  meta: { stageId: "burn", title: "Burn" },
  children: [
    { path: "", name: "stage.burn", redirect: { name: "stage.burn.target" } },
    ...burnWizardChildren,
  ],
};

// ── Stage 9 — Calibration push ─────────────────────────────────────────────
//
// J-PIPELINE.E2E.CAL-K5-PUSH-UI — post-flash calibration is intentionally
// outside the Burn wizard (Axiom 3b): different key, different CAL partition,
// different audit row. The page consumes /api/calibration/start + /finish.
const calibrationRoute: RouteRecordRaw = {
  path: "/stage/calibration",
  name: "stage.calibration",
  component: () => import("@/views/stage9/Page91Calibration.vue"),
  meta: {
    stageId: "calibration",
    wizardSlug: "push",
    title: "Calibration · Push",
  },
};

// All 9 stages own a real route. Placeholder fallbacks were removed
// because each pageComponentFor() is now exhaustive over its slug union.

const routes: RouteRecordRaw[] = [
  {
    path: "/",
    name: "home",
    component: () => import("@/views/HomeView.vue"),
    meta: { title: "Mission Control" },
  },
  {
    path: "/library",
    name: "rocket-library",
    component: () => import("@/views/RocketLibraryView.vue"),
    meta: { title: "Rocket Library" },
  },
  // J-R7.34.8 — Sandbox Mode scenario library (saved
  // {vehicle, mission, gnc} triplets). Backed by /api/scenarios CRUD
  // (J-R7.34.7). The Compare tab in Stage 4 (J-R7.34.9) consumes the
  // same store to overlay 2–4 scenarios side-by-side.
  {
    path: "/scenarios",
    name: "scenarios.library",
    component: () => import("@/views/scenarios/ScenarioLibraryView.vue"),
    meta: { title: "Scenario Library" },
  },
  {
    path: "/landmarks",
    name: "landmarks.catalog",
    component: () => import("@/views/landmarks/PublicLandmarksCatalogView.vue"),
    meta: { title: "Sourced Reference Landmarks" },
  },
  // J-R12.1.4 — per-rocket product page (Roketsan-style).
  // Closes the R12 vertical slice: 3D viewer + hotspots + tech specs
  // + downloadable PDF datasheet (`/api/rockets/{id}/datasheet.pdf`)
  // + "Open in Wizard" wiring via `vehicleDraftFromSpec` (Rule #9).
  {
    path: "/library/:rocketId",
    name: "library.product",
    component: () => import("@/views/RocketProductPageView.vue"),
    meta: { title: "Rocket — Product Page" },
  },
  {
    path: "/compare",
    name: "compare.rockets",
    component: () => import("@/views/CompareRocketsView.vue"),
    meta: { title: "Compare Rockets" },
  },
  vehicleRoute,
  missionRoute,
  gncRoute,
  gncLiveLabRoute,
  executionRoute,
  simRoute,
  verifyRoute,
  hardwareRoute,
  validateRoute,
  burnRoute,
  calibrationRoute,
  {
    path: "/login",
    name: "login",
    component: () => import("@/views/LoginView.vue"),
    meta: { title: "Sign in", public: true },
  },
  {
    path: "/audit",
    name: "audit",
    component: () => import("@/views/AuditView.vue"),
    meta: { title: "Audit log" },
  },
  // J-R3.10.6 — Compliance Dashboard (AIAA G-077 V&V evidence heatmap).
  // Consumes /api/compliance/aiaa_g077/summary. Backend-First: server
  // classifies every block; UI only renders.
  {
    path: "/compliance",
    name: "compliance.dashboard",
    component: () => import("@/views/ComplianceDashboardView.vue"),
    meta: { title: "Compliance Dashboard" },
  },
  // J-R2.8.7 — Manufacturing Traveler grid + per-unit drawer. Read-only
  // over /api/manufacturing/*. Use the dock console or tools/atp_runner.py
  // to add events.
  {
    path: "/manufacturing/travelers",
    name: "manufacturing.travelers",
    component: () => import("@/views/manufacturing/TravelerView.vue"),
    meta: { title: "Manufacturing Traveler" },
  },
  // R3.12 — Certification Pack Export (`/cert-pack`).
  // Bundles every traceable artifact into a single ZIP for DER review.
  {
    path: "/cert-pack",
    name: "cert.pack",
    component: () => import("@/views/CertPackView.vue"),
    meta: { title: "Certification Pack" },
  },
  {
    path: "/gcs",
    name: "gcs.list",
    component: () => import("@/views/GcsListView.vue"),
    meta: { title: "Flights" },
  },
  {
    path: "/gcs/operational-missions",
    name: "gcs.operational-missions",
    component: () => import("@/views/gcs/OperationalMissionsView.vue"),
    meta: { title: "Operational Mission History · Contained" },
  },
  {
    path: "/gcs/:flightId/preflight",
    name: "gcs.preflight",
    component: () => import("@/views/GcsPreflightView.vue"),
    meta: { title: "Pre-flight" },
  },
  {
    path: "/gcs/:flightId/live",
    name: "gcs.live",
    component: () => import("@/views/GcsLiveView.vue"),
    meta: { title: "Live flight" },
  },
  {
    path: "/gcs/:flightId/range",
    name: "gcs.range",
    component: () => import("@/views/GcsRangeView.vue"),
    meta: { title: "Range Officer" },
  },
  {
    path: "/gcs/:flightId/post",
    name: "gcs.post",
    component: () => import("@/views/GcsPostFlightView.vue"),
    meta: { title: "Post-flight" },
  },
  {
    // J-RAG Phase 4 (2026-06-27) — mandatory risk assessment view.
    path: "/gcs/:flightId/risk",
    name: "gcs.risk",
    component: () => import("@/views/RiskAggregatorView.vue"),
    meta: { title: "Risk Assessment" },
  },
  {
    // J-HIL Phase 3 (2026-06-27) — rehearsal control.
    path: "/rehearsal",
    name: "rehearsal.control",
    component: () => import("@/views/RehearsalControlView.vue"),
    meta: { title: "Rehearsal" },
  },
  {
    path: "/gcs/:flightId/analysis",
    name: "gcs.analysis",
    component: () => import("@/views/GcsAnalysisView.vue"),
    meta: { title: "Flight analysis" },
  },
  {
    path: "/gcs/compare",
    name: "gcs.compare",
    component: () => import("@/views/GcsCompareView.vue"),
    meta: { title: "Compare flights" },
  },
  {
    path: "/gcs/:flightId/diagnose",
    name: "gcs.diagnose",
    component: () => import("@/views/GcsDiagnosticView.vue"),
    meta: { title: "Diagnose & retune" },
  },
  {
    path: "/gcs/:flightId/tuner",
    name: "gcs.tuner",
    component: () => import("@/views/TunerStudioView.vue"),
    meta: { title: "Tuner Studio" },
  },
  // R5 — bench dashboards (J-R5.0.8/11). Hardware Twin is the
  // entry point; per-bench deep-dives arrive in R5.1+.
  {
    path: "/bench",
    name: "bench.home",
    redirect: { name: "bench.twin" },
  },
  {
    path: "/bench/twin",
    name: "bench.twin",
    component: () => import("@/views/bench/HardwareTwinView.vue"),
    meta: { title: "Hardware Digital Twin" },
  },
  // R3.15.9 — MDB Browser (first UI consumer of the Mission Database).
  // Read-only catalog of parameters, commands, and algorithms sourced
  // from `/api/mdb/*`. Backend-First: no client-side mocks.
  {
    path: "/mdb",
    name: "mdb.browser",
    component: () => import("@/views/MdbBrowserView.vue"),
    meta: { title: "Mission Database" },
  },
  // ── R3.2 — UniversalSpec v2 rocket designer ──────────────────────────────
  {
    path: "/designer",
    name: "rocket.designer",
    component: () => import("@/views/RocketWizardView.vue"),
    meta: { title: "Rocket Designer" },
  },
  // Phase 0B — read-only command-verifier history; no issuance/transitions.
  {
    path: "/gcs/commands",
    name: "gcs.commands",
    component: () => import("@/views/GcsCommandView.vue"),
    meta: { title: "Command History · Contained" },
  },
  // ── R5.14 — Mission awareness cockpit (recommendations + impact map) ─────
  {
    path: "/gcs/cockpit",
    name: "gcs.cockpit",
    component: () => import("@/views/GcsCockpitView.vue"),
    meta: { title: "Mission Awareness Cockpit" },
  },
  // ── R5.13 — Mission replay (post-mortem MCAP archive viewer) ─────────────
  {
    path: "/replay",
    name: "mission.replay",
    component: () => import("@/views/ReplayView.vue"),
    meta: { title: "Mission Replay" },
  },
  // ── J-R7.5.3 — Design Reviewer Studio (Stevens.G* tools) ─────────────────
  // Consumer surface for the six Stevens design endpoints under
  // /api/design/* (H∞, LTR, eigenstructure, word-length, balanced
  // truncation, ARX). Backend wired in J-R7.5.1/2; this UI closes the
  // Rule #10 consumer-reach loop for the reviewer workflow.
  {
    path: "/design-studio",
    name: "design.studio",
    component: () => import("@/views/DesignReviewerStudioView.vue"),
    meta: { title: "Design Reviewer Studio" },
  },
  {
    path: "/:pathMatch(.*)*",
    name: "not-found",
    component: () => import("@/views/NotFoundView.vue"),
    meta: { title: "Not Found", public: true },
  },
];

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: wizardScrollBehavior,
});

router.beforeEach((_to, from) => {
  captureWizardScrollSnapshot(from);
  return true;
});

// ── Auth gate ───────────────────────────────────────────────────────────────
//
// Routes flagged with `meta.public` (login + not-found) skip the auth check.
// Everything else redirects to /login when there's no token in storage.
// On the first protected navigation with a cached token, we validate it
// against /api/auth/me so stale tokens redirect immediately instead of
// briefly flashing the target page.
import { getAuthToken, api, authGuardState } from "@/api/client";

let _tokenChecked = false;

router.beforeEach(async (to) => {
  if (to.meta.public) return true;
  const token = getAuthToken();
  if (!token) return { name: "login", query: { redirect: to.fullPath } };

  // First protected navigation — validate cached token against server.
  if (!_tokenChecked) {
    _tokenChecked = true;
    authGuardState.validating = true;
    try {
      await api.get("/auth/me");
    } catch {
      // 401 or network error — token invalid, redirect to login.
      return { name: "login", query: { redirect: to.fullPath } };
    } finally {
      authGuardState.validating = false;
    }
  }
  return true;
});

// ── Wizard page-ordering guard (J-R7-GUARD-GAP) ───────────────────────────
//
// WizardNav enforces ordering via button disabling, but a direct URL
// (`/stage/vehicle/frame` or `/stage/mission/launch-setup` typed into the
// address bar) bypasses the nav entirely. This guard mirrors each nav's
// `isAccessible` policy at the ROUTER level so the URL door is closed too.
//
// Previously this lived inline here as a VEHICLE-ONLY guard; Mission carried
// the same BASICS-first policy in `MissionWizardNav` but only at the button
// level, leaving `/stage/mission/<page>` reachable out of sequence by URL
// (GUARD-GAP). The shared algorithm + per-stage policy table now live in
// `wizardOrderingGuard.ts` (Rule #15 root-cause, Rule #23 reuse) — Vehicle +
// Mission are both registered there; a future stage appends one policy entry.
router.beforeEach(wizardOrderingGuard);

// ── Cross-stage dependency guard (GAP 29/46 closure) ──────────────────────
//
// Blocks direct-URL access to any downstream stage (GNC → Simulate →
// Verify → Hardware → Validate → Burn → Calibration) when its upstream
// dependencies haven't been approved. Pre-fix these stages opened freely
// via address bar — the gate existed only at the ApprovalGate button level.
// This closes the URL door so the operator MUST complete the prerequisite
// stages before the system lets them enter a downstream stage.
router.beforeEach(crossStageGuard);

// ── Unsaved-work leave guard (J-WORKSPACE-LIFECYCLE) ──────────────────────────
//
// When the operator navigates BACK TO THE LIBRARY with unsaved authoring work,
// `WorkspaceLeaveDialog` offers Save / Discard / Keep-editing instead of
// silently abandoning (or silently keeping) the draft. The predicate lives in
// `workspaceLeaveGuard.ts` so it is unit-testable without the full route table.
import { libraryLeaveGuard } from "@/router/workspaceLeaveGuard";

router.beforeEach(libraryLeaveGuard);

function syncDocumentTitle(): void {
  document.title = localizedDocumentTitle(router.currentRoute.value.meta);
}

router.afterEach(syncDocumentTitle);

// The route itself does not change when the operator flips EN ⇄ AR, so keep
// the browser/window title subscribed to the same locale source as the page.
watch(useLocale(), syncDocumentTitle);

export default router;
