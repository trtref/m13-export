// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-AERO-UI-VISIBILITY (2026-06-03) — Mount tests for the new Page 1.7
// catalog aero data pre-flight panel that closes the Rule #36 + Rule #16
// gap (operators on freshly-cloned catalogs had no UI affordance for
// "the catalog CSV is loaded and ready" before pressing Run).
//
// 4 reactive scenarios — one per overall verdict:
//   1. `catalog_ready`  — Qabthah1 (all 7 files loaded; emerald banner)
//   2. `partial`        — aim120_amraam_lite (ca_3d_* missing; amber)
//   3. `synthetic_only` — local mocked response (malformed; red banner)
//   4. `scratch`        — null cloneSource (no fetch; neutral banner)
//
// The panel is reactive: it re-fetches on cloneSource changes. Test 5
// drives the cloneSource prop through 4 transitions to lock that contract.
//
// @req SR-AERO-UI-VISIBILITY-001 Rule #16 + Rule #36 + Rule #14
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, flushPromises, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

import CatalogDataStatusPanel from "@/views/stage1/CatalogDataStatusPanel.vue";
import type {
  AeroRuntimeCapability,
  AeroStatus,
  CatalogCsvStatus,
} from "@/api/rockets";
import { useI18n } from "@/i18n/useI18n";

// ---------------------------------------------------------------------------
// Mock vue-router so the panel's "Browse library catalog" button can be
// tested without mounting the full router. Returns a spy `push` we can
// inspect for navigation assertions.
// ---------------------------------------------------------------------------
const routerPushMock = vi.fn();
vi.mock("vue-router", () => ({
  useRouter: () => ({ push: routerPushMock }),
}));

// ---------------------------------------------------------------------------
// Mock the fetchAeroStatus API client. Each test installs its own resolver
// so the panel sees deterministic fixtures (no network, no server).
// ---------------------------------------------------------------------------
const fetchAeroStatusMock =
  vi.fn<
    (rocketId: string, stageIndex?: number) => Promise<AeroStatus | null>
  >();

vi.mock("@/api/rockets", async () => {
  const actual =
    await vi.importActual<typeof import("@/api/rockets")>("@/api/rockets");
  return {
    ...actual,
    fetchAeroStatus: (rocketId: string, stageIndex?: number) =>
      fetchAeroStatusMock(rocketId, stageIndex),
  };
});

// ---------------------------------------------------------------------------
// Fixtures — mirror the server's 3 reference verdicts.
// ---------------------------------------------------------------------------
function row(
  kind: CatalogCsvStatus["kind"],
  status: CatalogCsvStatus["status"],
  extra: Partial<CatalogCsvStatus> = {},
): CatalogCsvStatus {
  return {
    kind,
    status,
    filename: extra.filename ?? null,
    rows: extra.rows ?? null,
    grid_dims: extra.grid_dims ?? null,
    peak_label: extra.peak_label ?? null,
    error_detail: extra.error_detail ?? null,
    coefficient_rate_units:
      "coefficient_rate_units" in extra
        ? (extra.coefficient_rate_units ?? null)
        : kind === "damping_coeffs" && status === "loaded"
          ? "per_radian"
          : null,
    coefficient_rate_units_source:
      "coefficient_rate_units_source" in extra
        ? (extra.coefficient_rate_units_source ?? null)
        : kind === "damping_coeffs" && status === "loaded"
          ? "default"
          : null,
  };
}

function capabilities(
  hingeState: AeroRuntimeCapability["state"] = "runtime_live",
): AeroRuntimeCapability[] {
  return [
    {
      kind: "fin_control",
      state: "runtime_live",
      source_kind: "fin_deflection",
      filename: "fin_deflection_coeffs.csv",
      reason: "fin control live",
    },
    {
      kind: "fin_drag",
      state: "runtime_live",
      source_kind: "fin_deflection_drag",
      filename: "fin_deflection_drag.csv",
      reason: "CAD live",
    },
    {
      kind: "hinge_moment",
      state: hingeState,
      source_kind: "fin_deflection",
      filename: "fin_deflection_coeffs.csv",
      reason: "hinge state",
    },
    {
      kind: "bending_load",
      state: "unsupported",
      source_kind: null,
      filename: null,
      reason: "no structural consumer",
    },
  ];
}

function aeroSemantics(
  overrides: Partial<
    Pick<
      AeroStatus,
      | "moment_reference_point_m"
      | "moment_reference_point_source"
      | "moment_reference_semantics"
      | "moment_reference_semantics_source"
      | "reference_diameter_m"
      | "reference_diameter_source"
      | "reference_area_m2"
      | "reference_area_source"
      | "geometry_diameter_m"
      | "static_alpha_policy"
      | "static_alpha_policy_source"
      | "sideslip_angle_policy"
      | "sideslip_angle_policy_source"
      | "force_application_policy"
      | "force_application_policy_source"
      | "low_mach_policy"
      | "low_mach_policy_source"
      | "ca_reynolds_coordinate"
      | "ca_reynolds_coordinate_source"
      | "damping_rate_reference"
      | "damping_rate_reference_source"
      | "inertia_interpolation"
      | "inertia_interpolation_source"
      | "use_inertia_derivative"
      | "use_inertia_derivative_source"
    >
  > = {},
): Pick<
  AeroStatus,
  | "moment_reference_point_m"
  | "moment_reference_point_source"
  | "moment_reference_semantics"
  | "moment_reference_semantics_source"
  | "reference_diameter_m"
  | "reference_diameter_source"
  | "reference_area_m2"
  | "reference_area_source"
  | "geometry_diameter_m"
  | "static_alpha_policy"
  | "static_alpha_policy_source"
  | "sideslip_angle_policy"
  | "sideslip_angle_policy_source"
  | "force_application_policy"
  | "force_application_policy_source"
  | "low_mach_policy"
  | "low_mach_policy_source"
  | "ca_reynolds_coordinate"
  | "ca_reynolds_coordinate_source"
  | "damping_rate_reference"
  | "damping_rate_reference_source"
  | "inertia_interpolation"
  | "inertia_interpolation_source"
  | "use_inertia_derivative"
  | "use_inertia_derivative_source"
> {
  return {
    moment_reference_point_m: null,
    moment_reference_point_source: "default",
    moment_reference_semantics: "fixed_reference_station",
    moment_reference_semantics_source: "default",
    reference_diameter_m: 0.397,
    reference_diameter_source: "default",
    reference_area_m2: 0.12378581913490842,
    reference_area_source: "catalog",
    geometry_diameter_m: 0.397,
    low_mach_policy: "hold_lowest_slice",
    low_mach_policy_source: "default",
    static_alpha_policy: "hold_authored_envelope",
    static_alpha_policy_source: "default",
    sideslip_angle_policy: "three_dimensional_velocity",
    sideslip_angle_policy_source: "default",
    force_application_policy: "crossflow_energy_guard",
    force_application_policy_source: "default",
    ca_reynolds_coordinate: "dimensionless",
    ca_reynolds_coordinate_source: "default",
    damping_rate_reference: "coordinate_relative",
    damping_rate_reference_source: "default",
    inertia_interpolation: "cholesky_spd",
    inertia_interpolation_source: "default",
    use_inertia_derivative: true,
    use_inertia_derivative_source: "default",
    ...overrides,
  };
}

function statusCatalogReady(rocketId = "Qabthah1"): AeroStatus {
  return {
    rocket_id: rocketId,
    stage_id: "main",
    stage_index: 0,
    overall: "catalog_ready",
    ...aeroSemantics(),
    advisory:
      "All 7 catalog data files loaded successfully. The runtime will consume the on-disk values verbatim — no synthetic fall-back.",
    files: [
      row("aero_coeffs", "loaded", {
        filename: "aero_coeffs.csv",
        grid_dims: "10 Mach × 11 α = 110 cells",
        peak_label: "Mach 0.1–1.0 · α 0–20°",
      }),
      row("damping_coeffs", "loaded", {
        filename: "damping_coeffs.csv",
        grid_dims: "110 samples",
      }),
      row("roll_aero", "loaded", {
        filename: "roll_aero_coeffs.csv",
        grid_dims: "1,210 samples",
      }),
      row("ca_3d_motor_on", "loaded", {
        filename: "ca_3d_coeffs_motor_on.csv",
        grid_dims: "1,100 samples",
      }),
      row("ca_3d_motor_off", "loaded", {
        filename: "ca_3d_coeffs_motor_off.csv",
        grid_dims: "1,100 samples",
      }),
      row("fin_deflection", "loaded", {
        filename: "fin_deflection_coeffs.csv",
        grid_dims: "10 Mach × 11 δ = 110 cells",
      }),
      row("fin_deflection_drag", "loaded", {
        filename: "fin_deflection_drag.csv",
        grid_dims: "10 Mach × 11 δ = 110 cells",
      }),
      row("launcher_support_caa", "missing"),
      row("thrust_curve", "loaded", {
        filename: "thrust_curve.csv",
        grid_dims: "5,719 samples",
        peak_label: "Peak: 1,005 N · burn 4.34 s · impulse 3,593 N·s",
      }),
    ],
    capabilities: capabilities(),
  };
}

function statusPartial(rocketId = "aim120_amraam_lite"): AeroStatus {
  return {
    rocket_id: rocketId,
    stage_id: "main",
    stage_index: 0,
    overall: "partial",
    ...aeroSemantics(),
    advisory:
      "Catalog aero_coeffs.csv loaded. Some optional tables (damping, roll, CA-3D, fin) are not in the manifest — the runtime will use built-in defaults for those terms.",
    files: [
      row("aero_coeffs", "loaded", {
        filename: "aero_coeffs.csv",
        grid_dims: "8 Mach × 11 α = 88 cells",
      }),
      row("damping_coeffs", "loaded", { filename: "damping_coeffs.csv" }),
      row("roll_aero", "loaded", { filename: "roll_aero_coeffs.csv" }),
      row("ca_3d_motor_on", "missing"),
      row("ca_3d_motor_off", "missing"),
      row("fin_deflection", "loaded", {
        filename: "fin_deflection_coeffs.csv",
      }),
      row("fin_deflection_drag", "missing"),
      row("launcher_support_caa", "missing"),
      row("thrust_curve", "loaded", {
        filename: "thrust_curve.csv",
        peak_label: "Peak: 11,011 N · burn 5.94 s",
      }),
    ],
    capabilities: capabilities("not_provided"),
  };
}

function statusSyntheticOnly(
  rocketId = "synthetic-malformed-fixture",
): AeroStatus {
  return {
    rocket_id: rocketId,
    stage_id: "main",
    stage_index: 0,
    overall: "synthetic_only",
    ...aeroSemantics(),
    advisory:
      "No catalog aero_coeffs.csv available — the simulator will use the analytical synthetic fall-back (~30 cells, ±25% estimate). Clone from a library rocket to get real aerodynamic data.",
    files: [
      row("aero_coeffs", "malformed", {
        filename: "aero_coeffs.csv",
        error_detail:
          "grid not rectangular (got 51 points, expected 60 = 10 × 6)",
      }),
      row("damping_coeffs", "loaded", { filename: "damping_coeffs.csv" }),
      row("roll_aero", "loaded", { filename: "roll_aero_coeffs.csv" }),
      row("ca_3d_motor_on", "loaded", {
        filename: "ca_3d_coeffs_motor_on.csv",
      }),
      row("ca_3d_motor_off", "loaded", {
        filename: "ca_3d_coeffs_motor_off.csv",
      }),
      row("fin_deflection", "malformed", {
        filename: "fin_deflection_coeffs.csv",
        error_detail:
          "incomplete grid (after alpha-mean collapse) — 91 pts for a 10×10 table",
      }),
      row("fin_deflection_drag", "missing"),
      row("launcher_support_caa", "missing"),
      row("thrust_curve", "loaded", {
        filename: "thrust_curve.csv",
        peak_label: "Peak: 180,126 N · burn 37.05 s",
      }),
    ],
    capabilities: capabilities("not_provided"),
  };
}

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------
let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  useI18n().setLocale("en");
  fetchAeroStatusMock.mockReset();
  routerPushMock.mockReset();
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  useI18n().setLocale("en");
});

// ---------------------------------------------------------------------------
// Test 1 — catalog_ready (Qabthah1): emerald banner + all 7 loaded rows.
// ---------------------------------------------------------------------------
describe("CatalogDataStatusPanel — catalog_ready", () => {
  it("renders emerald banner + 8 loaded rows when the catalog is clean", async () => {
    fetchAeroStatusMock.mockResolvedValue(statusCatalogReady());
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: "Qabthah1" },
    });
    await flushPromises();

    const title = wrapper.find('[data-testid="catalog-data-status-title"]');
    expect(title.text()).toContain("Catalog data ready");
    expect(title.attributes("class")).toContain("text-emerald-500");

    // Per-file rows
    const summary = wrapper.find('[data-testid="catalog-data-summary-loaded"]');
    expect(summary.text()).toContain("8 loaded");
    expect(
      wrapper.find('[data-testid="catalog-data-status-rows"]').exists(),
    ).toBe(false);

    await wrapper
      .find('[data-testid="catalog-data-details-toggle"]')
      .trigger("click");
    const rows = wrapper.findAll('[data-testid^="catalog-data-row-"]');
    expect(rows).toHaveLength(9);
    expect(
      wrapper
        .get('[data-testid="catalog-data-row-launcher_support_caa"]')
        .attributes("data-status"),
    ).toBe("missing");
    expect(
      rows
        .filter(
          (entry) =>
            entry.attributes("data-testid") !==
            "catalog-data-row-launcher_support_caa",
        )
        .every((entry) => entry.attributes("data-status") === "loaded"),
    ).toBe(true);

    // Advisory mentions verbatim consumption
    const advisory = wrapper.find(
      '[data-testid="catalog-data-status-advisory"]',
    );
    expect(advisory.text()).toMatch(/files parsed successfully/i);
    expect(advisory.text()).toMatch(/runtime-connected.*unsupported/i);

    expect(fetchAeroStatusMock).toHaveBeenCalledTimes(1);
    expect(fetchAeroStatusMock).toHaveBeenCalledWith("Qabthah1", 0);
  });

  it("shows per_degree catalog provenance in the folded summary and damping row", async () => {
    const ready = statusCatalogReady("rocket_canard_warhead_raj");
    ready.files = ready.files.map((entry) =>
      entry.kind === "damping_coeffs"
        ? {
            ...entry,
            coefficient_rate_units: "per_degree",
            coefficient_rate_units_source: "catalog",
          }
        : entry,
    );
    fetchAeroStatusMock.mockResolvedValue(ready);
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: "rocket_canard_warhead_raj" },
      global: { plugins: [createPinia()] },
    });
    await flushPromises();

    expect(
      wrapper
        .get('[data-testid="catalog-data-damping-semantics-summary"]')
        .text(),
    ).toContain("per_degree · catalog");
    await wrapper
      .get('[data-testid="catalog-data-details-toggle"]')
      .trigger("click");
    expect(
      wrapper.get('[data-testid="catalog-data-damping-semantics-row"]').text(),
    ).toContain("per_degree · catalog");
  });

  it("surfaces catalog moment-reference + low-Mach policy provenance beside the aero deck", async () => {
    const ready = statusCatalogReady("rocket_canard_warhead_raj");
    ready.moment_reference_point_m = null;
    ready.moment_reference_point_source = "default";
    ready.moment_reference_semantics = "coefficient_about_live_cg";
    ready.moment_reference_semantics_source = "catalog";
    ready.reference_diameter_m = 0.1;
    ready.reference_diameter_source = "catalog";
    ready.low_mach_policy = "linear_extrapolate_first_interval";
    ready.low_mach_policy_source = "catalog";
    ready.static_alpha_policy = "linear_extrapolate_boundary_intervals";
    ready.static_alpha_policy_source = "catalog";
    ready.sideslip_angle_policy = "axial_yaw_plane";
    ready.sideslip_angle_policy_source = "catalog";
    ready.force_application_policy = "direct_body_coefficients";
    ready.force_application_policy_source = "catalog";
    ready.ca_reynolds_coordinate = "rho_velocity_over_mu_per_m";
    ready.ca_reynolds_coordinate_source = "catalog";
    ready.damping_rate_reference = "inertial";
    ready.damping_rate_reference_source = "catalog";
    ready.inertia_interpolation = "linear_tensor";
    ready.inertia_interpolation_source = "catalog";
    ready.use_inertia_derivative = false;
    ready.use_inertia_derivative_source = "catalog";
    fetchAeroStatusMock.mockResolvedValue(ready);
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: "rocket_canard_warhead_raj" },
      global: { plugins: [createPinia()] },
    });
    await flushPromises();

    const moment = wrapper.get(
      '[data-testid="catalog-data-moment-reference-summary"]',
    );
    expect(moment.text()).toContain("live CG");
    expect(moment.text()).toContain("catalog");
    expect(
      wrapper.find('[data-testid="aero-reference-dimensions-card"]').exists(),
    ).toBe(false);

    const lowMach = wrapper.get(
      '[data-testid="catalog-data-low-mach-policy-summary"]',
    );
    expect(lowMach.text()).toContain("catalog");
    const staticAlpha = wrapper.get(
      '[data-testid="catalog-data-static-alpha-policy-summary"]',
    );
    expect(staticAlpha.text()).toContain("boundary intervals");
    expect(staticAlpha.text()).toContain("catalog");
    const sideslip = wrapper.get(
      '[data-testid="catalog-data-sideslip-angle-policy-summary"]',
    );
    expect(sideslip.text()).toContain("axial/yaw plane");
    expect(sideslip.text()).toContain("catalog");
    const forceApplication = wrapper.get(
      '[data-testid="catalog-data-force-application-policy-summary"]',
    );
    expect(forceApplication.text()).toContain("direct body coefficients");
    expect(forceApplication.text()).toContain("catalog");
    const reynolds = wrapper.get(
      '[data-testid="catalog-data-ca-reynolds-coordinate-summary"]',
    );
    expect(reynolds.text()).toContain("rho·V/mu");
    expect(reynolds.text()).toContain("catalog");

    const dampingRate = wrapper.get(
      '[data-testid="catalog-data-damping-rate-reference-summary"]',
    );
    expect(dampingRate.text()).toContain("catalog");
    const inertiaInterp = wrapper.get(
      '[data-testid="catalog-data-inertia-interpolation-summary"]',
    );
    expect(inertiaInterp.text()).toContain("catalog");
    const inertiaDeriv = wrapper.get(
      '[data-testid="catalog-data-inertia-derivative-summary"]',
    );
    expect(inertiaDeriv.text()).toContain("catalog");
  });

  it("publishes the authoritative status without rendering reference dimensions as file metadata", async () => {
    const ready = statusCatalogReady("rocket_canard_warhead_raj");
    ready.reference_diameter_m = 0.1;
    ready.reference_diameter_source = "catalog";
    fetchAeroStatusMock.mockResolvedValue(ready);
    wrapper = mount(CatalogDataStatusPanel, {
      props: {
        cloneSource: "rocket_canard_warhead_raj",
        editable: true,
      },
      global: { plugins: [createPinia()] },
    });
    await flushPromises();

    expect(
      wrapper.find('[data-testid="aero-reference-dimensions-card"]').exists(),
    ).toBe(false);
    const states = wrapper.emitted("status-state");
    expect(states).toBeTruthy();
    expect(states!.at(-1)?.[0]).toMatchObject({
      status: ready,
      loading: false,
      error: null,
    });
  });

  it("publishes a visible loading state before the catalog response resolves", async () => {
    let resolveStatus!: (status: AeroStatus) => void;
    fetchAeroStatusMock.mockImplementation(
      () =>
        new Promise<AeroStatus>((resolve) => {
          resolveStatus = resolve;
        }),
    );
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: "rocket_canard_warhead_raj" },
      global: { plugins: [createPinia()] },
    });
    await wrapper.vm.$nextTick();

    expect(wrapper.emitted("status-state")!.at(-1)?.[0]).toMatchObject({
      status: null,
      loading: true,
      error: null,
    });

    resolveStatus(statusCatalogReady("rocket_canard_warhead_raj"));
    await flushPromises();
  });

  it("discloses the wet-CG + hold-lowest-slice defaults when the catalog omits aero semantics", async () => {
    // aeroSemantics() defaults: moment_reference_point_source='default',
    // low_mach_policy_source='default'. Rule #113 clause 4 — the effective
    // default must be visible, never a silent implicit interpretation.
    const ready = statusCatalogReady("Qabthah1");
    fetchAeroStatusMock.mockResolvedValue(ready);
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: "Qabthah1" },
      global: { plugins: [createPinia()] },
    });
    await flushPromises();

    expect(
      wrapper
        .get('[data-testid="catalog-data-moment-reference-summary"]')
        .text(),
    ).toMatch(/wet CG|default/i);
    expect(
      wrapper
        .get('[data-testid="catalog-data-low-mach-policy-summary"]')
        .text(),
    ).toMatch(/default/i);
    expect(
      wrapper
        .get('[data-testid="catalog-data-static-alpha-policy-summary"]')
        .text(),
    ).toMatch(/default/i);

    // The 3 parser-reach fields with no catalog author must still disclose
    // their effective default + source (Rule #113 clause 4).
    expect(
      wrapper
        .get('[data-testid="catalog-data-damping-rate-reference-summary"]')
        .text(),
    ).toMatch(/default/i);
    expect(
      wrapper
        .get('[data-testid="catalog-data-inertia-interpolation-summary"]')
        .text(),
    ).toMatch(/default/i);
    expect(
      wrapper
        .get('[data-testid="catalog-data-inertia-derivative-summary"]')
        .text(),
    ).toMatch(/default/i);
  });

  it("blocks the emerald ready claim when loaded damping semantics are missing", async () => {
    const invalid = statusCatalogReady("rocket_canard_warhead_raj");
    invalid.files = invalid.files.map((entry) =>
      entry.kind === "damping_coeffs"
        ? {
            ...entry,
            coefficient_rate_units: null,
            coefficient_rate_units_source: null,
          }
        : entry,
    );
    fetchAeroStatusMock.mockResolvedValue(invalid);
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: "rocket_canard_warhead_raj" },
      global: { plugins: [createPinia()] },
    });
    await flushPromises();

    expect(
      wrapper.get('[data-testid="catalog-data-status-title"]').text(),
    ).toContain("partial");
    expect(
      wrapper
        .get('[data-testid="catalog-data-row-damping_coeffs"]')
        .attributes("data-status"),
    ).toBe("malformed");
    expect(
      wrapper
        .get('[data-testid="catalog-data-damping-semantics-summary"]')
        .text(),
    ).toContain("unit metadata missing");
  });

  it("exposes per-row dimensional context (Mach range / peak thrust)", async () => {
    fetchAeroStatusMock.mockResolvedValue(statusCatalogReady());
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: "Qabthah1" },
    });
    await flushPromises();
    await wrapper
      .find('[data-testid="catalog-data-details-toggle"]')
      .trigger("click");

    const aeroRow = wrapper.find(
      '[data-testid="catalog-data-row-aero_coeffs"]',
    );
    expect(aeroRow.text()).toContain("Mach");

    const thrustRow = wrapper.find(
      '[data-testid="catalog-data-row-thrust_curve"]',
    );
    expect(thrustRow.text()).toContain("Peak");
  });

  it("localizes the catalog status panel in Arabic instead of leaking English row labels", async () => {
    useI18n().setLocale("ar");
    fetchAeroStatusMock.mockResolvedValue(statusCatalogReady());
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: "Qabthah1" },
    });
    await flushPromises();

    const title = wrapper.find('[data-testid="catalog-data-status-title"]');
    expect(title.text()).toContain("بيانات الفهرس جاهزة");

    const advisory = wrapper.find(
      '[data-testid="catalog-data-status-advisory"]',
    );
    expect(advisory.text()).toContain("تم تحليل 8 ملفات ضمن نطاق الصفحة");
    expect(advisory.text()).toContain("غير المدعومة");
    expect(advisory.text()).not.toContain("runtime will consume");

    const summary = wrapper.find('[data-testid="catalog-data-summary-loaded"]');
    expect(summary.text()).toContain("8 محمَّل");

    await wrapper
      .find('[data-testid="catalog-data-details-toggle"]')
      .trigger("click");

    const aeroRow = wrapper.find(
      '[data-testid="catalog-data-row-aero_coeffs"]',
    );
    expect(aeroRow.text()).toContain("معاملات الإيرو");
    expect(aeroRow.text()).toContain("محمَّل");
    expect(aeroRow.text()).not.toContain("Aero coefficients");

    const thrustRow = wrapper.find(
      '[data-testid="catalog-data-row-thrust_curve"]',
    );
    expect(thrustRow.text()).toContain("منحنى الدفع");
    expect(thrustRow.text()).toContain("ذروة");
    expect(thrustRow.text()).toContain("احتراق");
  });
});

describe("CatalogDataStatusPanel — stage-locked runtime truth", () => {
  it("refetches on stage change without changing file counters into capability counters", async () => {
    fetchAeroStatusMock.mockImplementation(async (_rocketId, stageIndex) => ({
      ...statusCatalogReady("rocket_canard_warhead_raj"),
      stage_id: stageIndex === 1 ? "warhead" : "booster",
      stage_index: stageIndex ?? 0,
      capabilities: capabilities(
        stageIndex === 1 ? "runtime_live" : "not_provided",
      ),
    }));
    wrapper = mount(CatalogDataStatusPanel, {
      props: {
        cloneSource: "rocket_canard_warhead_raj",
        stageIndex: 0,
        kinds: [
          "aero_coeffs",
          "damping_coeffs",
          "roll_aero",
          "ca_3d_motor_on",
          "ca_3d_motor_off",
          "fin_deflection",
          "fin_deflection_drag",
          "launcher_support_caa",
        ],
      },
    });
    await flushPromises();
    expect(
      wrapper.get('[data-testid="catalog-data-active-stage"]').text(),
    ).toContain("booster");
    expect(
      wrapper.get('[data-testid="catalog-data-summary-loaded"]').text(),
    ).toContain("7 loaded");
    expect(
      wrapper
        .get('[data-testid="catalog-runtime-hinge_moment"]')
        .attributes("data-state"),
    ).toBe("not_provided");
    expect(
      wrapper
        .get('[data-testid="catalog-runtime-bending_load"]')
        .attributes("data-state"),
    ).toBe("unsupported");

    await wrapper.setProps({ stageIndex: 1 });
    await flushPromises();
    expect(fetchAeroStatusMock).toHaveBeenLastCalledWith(
      "rocket_canard_warhead_raj",
      1,
    );
    expect(
      wrapper.get('[data-testid="catalog-data-active-stage"]').text(),
    ).toContain("warhead");
    expect(
      wrapper.get('[data-testid="catalog-data-summary-loaded"]').text(),
    ).toContain("7 loaded");
    expect(
      wrapper
        .get('[data-testid="catalog-runtime-hinge_moment"]')
        .attributes("data-state"),
    ).toBe("runtime_live");
  });
});

// ---------------------------------------------------------------------------
// Test 2 — partial (aim120_amraam_lite): amber banner + missing ca_3d rows.
// ---------------------------------------------------------------------------
describe("CatalogDataStatusPanel — partial", () => {
  it("renders amber banner when optional files are missing", async () => {
    fetchAeroStatusMock.mockResolvedValue(statusPartial());
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: "aim120_amraam_lite" },
    });
    await flushPromises();

    const title = wrapper.find('[data-testid="catalog-data-status-title"]');
    expect(title.text()).toContain("Catalog data partial");
    expect(title.attributes("class")).toContain("text-amber-500");

    // ca_3d rows are missing; the rest loaded
    const caOnRow = wrapper.find(
      '[data-testid="catalog-data-row-ca_3d_motor_on"]',
    );
    expect(caOnRow.attributes("data-status")).toBe("missing");

    const aeroRow = wrapper.find(
      '[data-testid="catalog-data-row-aero_coeffs"]',
    );
    expect(aeroRow.attributes("data-status")).toBe("loaded");
  });
});

// ---------------------------------------------------------------------------
// Test 3 — synthetic_only: red banner + malformed loud error.
// ---------------------------------------------------------------------------
describe("CatalogDataStatusPanel — synthetic_only", () => {
  it("renders red banner + parser diagnostic on malformed catalog CSVs", async () => {
    fetchAeroStatusMock.mockResolvedValue(statusSyntheticOnly());
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: "synthetic-malformed-fixture" },
    });
    await flushPromises();

    const title = wrapper.find('[data-testid="catalog-data-status-title"]');
    expect(title.text()).toMatch(/No catalog data|synthetic fall-back/i);
    expect(title.attributes("class")).toContain("text-red-500");

    // Malformed aero row surfaces the parser diagnostic LOUDLY (Rule #13)
    const aeroRow = wrapper.find(
      '[data-testid="catalog-data-row-aero_coeffs"]',
    );
    expect(aeroRow.attributes("data-status")).toBe("malformed");
    expect(aeroRow.text()).toMatch(/Parser failed|grid not rectangular/i);

    // Advisory mentions synthetic fall-back so the operator knows what
    // the simulator will actually use.
    const advisory = wrapper.find(
      '[data-testid="catalog-data-status-advisory"]',
    );
    expect(advisory.text()).toMatch(/synthetic/i);
  });
});

// ---------------------------------------------------------------------------
// Test 4 — scratch (no cloneSource): neutral banner, no fetch fired.
// ---------------------------------------------------------------------------
describe("CatalogDataStatusPanel — scratch authoring", () => {
  it("renders neutral banner without fetching when cloneSource is null", async () => {
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: null },
    });
    await flushPromises();

    const title = wrapper.find('[data-testid="catalog-data-status-title"]');
    expect(title.text()).toMatch(/Scratch authoring/i);
    expect(title.attributes("class")).toContain("text-text-secondary");

    const advisory = wrapper.find(
      '[data-testid="catalog-data-status-advisory"]',
    );
    expect(advisory.text()).toMatch(/synthetic|catalog data/i);

    // No per-file rows when there's no clone source.
    const rows = wrapper.findAll('[data-testid^="catalog-data-row-"]');
    expect(rows).toHaveLength(0);

    // Fetch was NOT triggered.
    expect(fetchAeroStatusMock).not.toHaveBeenCalled();
  });

  // -----------------------------------------------------------------------
  // J-AERO-UI-VISIBILITY-FOCUS (2026-06-03) — action buttons in scratch
  // state close the UX gap between "the panel says scratch" and "I know
  // what to click to get real data". Two flows:
  //   - "Browse library catalog" → router.push('/library')
  //   - "Upload custom CSV"      → emit('focus-override') so parent page
  //                                  switches to custom-csv override
  //                                  + scrolls the CSV editor into view.
  // -----------------------------------------------------------------------
  it('exposes "Browse library catalog" button that navigates to /library', async () => {
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: null },
    });
    await flushPromises();

    const browseBtn = wrapper.find(
      '[data-testid="catalog-data-action-browse-catalog"]',
    );
    expect(browseBtn.exists()).toBe(true);
    expect(browseBtn.text()).toMatch(/Browse library catalog/i);

    await browseBtn.trigger("click");
    expect(routerPushMock).toHaveBeenCalledTimes(1);
    expect(routerPushMock).toHaveBeenCalledWith({ name: "rocket-library" });
  });

  it('exposes "Upload custom CSV" button that emits focus-override', async () => {
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: null },
    });
    await flushPromises();

    const uploadBtn = wrapper.find(
      '[data-testid="catalog-data-action-upload-csv"]',
    );
    expect(uploadBtn.exists()).toBe(true);
    expect(uploadBtn.text()).toMatch(/Upload custom CSV/i);

    await uploadBtn.trigger("click");
    expect(wrapper.emitted("focus-override")).toBeTruthy();
    expect(wrapper.emitted("focus-override")).toHaveLength(1);
    // No router navigation for the upload flow — that's the parent page's job.
    expect(routerPushMock).not.toHaveBeenCalled();
  });

  it("hides action buttons when not in scratch state (catalog_ready)", async () => {
    fetchAeroStatusMock.mockResolvedValue(statusCatalogReady());
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: "Qabthah1" },
    });
    await flushPromises();

    // Action buttons are scratch-only — they would only confuse operators
    // who've already cloned a rocket.
    expect(
      wrapper
        .find('[data-testid="catalog-data-action-browse-catalog"]')
        .exists(),
    ).toBe(false);
    expect(
      wrapper.find('[data-testid="catalog-data-action-upload-csv"]').exists(),
    ).toBe(false);
  });

  it("renders the helpful tip explaining catalog cloning trade-off", async () => {
    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: null },
    });
    await flushPromises();

    const hint = wrapper.find('[data-testid="catalog-data-status-hint"]');
    expect(hint.exists()).toBe(true);
    expect(hint.text()).toMatch(/35 rockets|verified aerodynamic tables/i);
  });
});

// ---------------------------------------------------------------------------
// Test 5 — reactive re-fetch on cloneSource change (Rule #14 + #16 contract).
// ---------------------------------------------------------------------------
describe("CatalogDataStatusPanel — reactive cloneSource", () => {
  it("re-fetches when cloneSource transitions across 4 different rockets", async () => {
    fetchAeroStatusMock.mockImplementation(async (rocketId: string) => {
      if (rocketId === "Qabthah1") return statusCatalogReady("Qabthah1");
      if (rocketId === "aim120_amraam_lite")
        return statusPartial("aim120_amraam_lite");
      if (rocketId === "synthetic-malformed-fixture")
        return statusSyntheticOnly("synthetic-malformed-fixture");
      return null;
    });

    wrapper = mount(CatalogDataStatusPanel, {
      props: { cloneSource: "Qabthah1" },
    });
    await flushPromises();
    expect(
      wrapper.find('[data-testid="catalog-data-status-title"]').text(),
    ).toMatch(/Catalog data ready/i);

    // Clone a different rocket — banner flips to partial
    await wrapper.setProps({ cloneSource: "aim120_amraam_lite" });
    await flushPromises();
    expect(
      wrapper.find('[data-testid="catalog-data-status-title"]').text(),
    ).toMatch(/partial/i);

    // Clone a known-bad rocket — banner flips to synthetic_only
    await wrapper.setProps({ cloneSource: "synthetic-malformed-fixture" });
    await flushPromises();
    expect(
      wrapper.find('[data-testid="catalog-data-status-title"]').text(),
    ).toMatch(/synthetic fall-back/i);

    // Clear cloneSource — banner flips to scratch (no further fetch fired)
    const callsBefore = fetchAeroStatusMock.mock.calls.length;
    await wrapper.setProps({ cloneSource: null });
    await flushPromises();
    expect(
      wrapper.find('[data-testid="catalog-data-status-title"]').text(),
    ).toMatch(/Scratch authoring/i);
    expect(fetchAeroStatusMock.mock.calls.length).toBe(callsBefore);
  });
});

// ──────────────────────────────────────────────────────────────────────
// J-CAT-DOMAIN-SPLIT (2026-06-21) — kinds prop filters rows + aggregate
// ──────────────────────────────────────────────────────────────────────
//
// Pre-J-CAT-DOMAIN-SPLIT the panel always showed all 7 catalog CSVs.
// `thrust_curve` is a propulsion artifact and was relocated to Page 1.3
// (Stages); Page 1.5 (Aerodynamics) restricts the panel to the 6 aero
// kinds via the new `kinds` prop. Three contracts pinned:
//
//   1. Rows filtered to the subset (thrust_curve hidden on aero mount).
//   2. Aggregate banner recomputed over the subset (a thrust-only gap
//      no longer turns the aero banner amber).
//   3. Aggregate banner reads honestly for the propulsion-only mount
//      (a missing aero_coeffs no longer turns the thrust banner amber).
describe("CatalogDataStatusPanel — kinds prop (domain split)", () => {
  const AERO_KINDS: ReadonlyArray<CatalogCsvStatus["kind"]> = [
    "aero_coeffs",
    "damping_coeffs",
    "roll_aero",
    "ca_3d_motor_on",
    "ca_3d_motor_off",
    "fin_deflection",
    "fin_deflection_drag",
    "launcher_support_caa",
  ];
  const PROPULSION_KINDS: ReadonlyArray<CatalogCsvStatus["kind"]> = [
    "thrust_curve",
  ];

  function mountWithKinds(
    cloneSource: string,
    kinds: ReadonlyArray<CatalogCsvStatus["kind"]>,
  ): VueWrapper {
    return mount(CatalogDataStatusPanel, {
      props: { cloneSource, kinds },
    });
  }

  it("aero mount hides the thrust_curve row entirely", async () => {
    fetchAeroStatusMock.mockResolvedValue(statusCatalogReady());
    wrapper = mountWithKinds("Qabthah1", AERO_KINDS);
    await flushPromises();
    // Expand the per-row details so the row list renders.
    await wrapper
      .find('[data-testid="catalog-data-details-toggle"]')
      .trigger("click");
    await flushPromises();
    expect(
      wrapper.find('[data-testid="catalog-data-row-thrust_curve"]').exists(),
    ).toBe(false);
    // The 6 aero rows ARE rendered.
    expect(
      wrapper.find('[data-testid="catalog-data-row-aero_coeffs"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="catalog-data-row-fin_deflection"]').exists(),
    ).toBe(true);
  });

  it("shows the optional launcher-support CAA deck when Raj declares it", async () => {
    const base = statusCatalogReady("rocket_canard_warhead_raj");
    fetchAeroStatusMock.mockResolvedValue({
      ...base,
      files: base.files.map((entry) =>
        entry.kind === "launcher_support_caa"
          ? row("launcher_support_caa", "loaded", {
              filename: "launcher_support_caa.csv",
              rows: 50,
              grid_dims: "10 Mach × 5 Re/m = 50 cells",
              peak_label:
                "AerodynamicsModel launcher-support channel connected",
            })
          : entry,
      ),
    });
    wrapper = mountWithKinds(
      "rocket_canard_warhead_raj",
      AERO_KINDS,
    );
    await flushPromises();
    await wrapper
      .find('[data-testid="catalog-data-details-toggle"]')
      .trigger("click");
    await flushPromises();

    const supportRow = wrapper.get(
      '[data-testid="catalog-data-row-launcher_support_caa"]',
    );
    expect(supportRow.text()).toMatch(/launcher|الإطلاق/i);
    expect(supportRow.text()).toContain("10 Mach × 5 Re/m");
    expect(supportRow.text()).toContain("launcher_support_caa.csv");
  });

  it("propulsion mount shows ONLY the thrust_curve row", async () => {
    fetchAeroStatusMock.mockResolvedValue(statusCatalogReady());
    wrapper = mountWithKinds("Qabthah1", PROPULSION_KINDS);
    await flushPromises();
    await wrapper
      .find('[data-testid="catalog-data-details-toggle"]')
      .trigger("click");
    await flushPromises();
    expect(
      wrapper.find('[data-testid="catalog-data-row-thrust_curve"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="catalog-data-row-aero_coeffs"]').exists(),
    ).toBe(false);
    expect(
      wrapper.find('[data-testid="catalog-data-row-damping_coeffs"]').exists(),
    ).toBe(false);
  });

  it("aero banner stays green when thrust_curve is missing — propulsion gap does not turn aero amber", async () => {
    // Hand-craft a status where every aero row is loaded but
    // thrust_curve is missing. Pre-fix this would have flipped the aero
    // banner amber (overall='synthetic_only' because thrust_curve is a
    // required kind globally); post-fix the aero panel narrows the
    // required set to {aero_coeffs} and aggregates over the subset.
    const status: AeroStatus = {
      rocket_id: "Qabthah1",
      stage_id: "main",
      stage_index: 0,
      overall: "synthetic_only", // server still says synthetic — we ignore it
      ...aeroSemantics(),
      advisory: "thrust_curve missing",
      files: [
        row("aero_coeffs", "loaded", { filename: "aero_coeffs.csv" }),
        row("damping_coeffs", "loaded", { filename: "damping_coeffs.csv" }),
        row("roll_aero", "loaded", { filename: "roll_aero.csv" }),
        row("ca_3d_motor_on", "loaded", { filename: "ca_3d_on.csv" }),
        row("ca_3d_motor_off", "loaded", { filename: "ca_3d_off.csv" }),
        row("fin_deflection", "loaded", { filename: "fin_deflection.csv" }),
        row("fin_deflection_drag", "loaded", { filename: "fin_drag.csv" }),
        row("thrust_curve", "missing"),
      ],
      capabilities: capabilities(),
    };
    fetchAeroStatusMock.mockResolvedValue(status);
    wrapper = mountWithKinds("Qabthah1", AERO_KINDS);
    await flushPromises();
    // Banner reads "Catalog ready" because the FILTERED aero subset is
    // 100% loaded; the propulsion gap is irrelevant to this page.
    expect(
      wrapper.find('[data-testid="catalog-data-status-title"]').text(),
    ).toMatch(/loaded|ready/i);
  });

  it("propulsion banner turns red when thrust_curve is missing (required-in-scope)", async () => {
    const status: AeroStatus = {
      rocket_id: "Qabthah1",
      stage_id: "main",
      stage_index: 0,
      overall: "catalog_ready", // server says ready (aero loaded) — irrelevant
      ...aeroSemantics(),
      advisory: "aero loaded",
      files: [
        row("aero_coeffs", "loaded", { filename: "aero_coeffs.csv" }),
        row("damping_coeffs", "loaded", { filename: "damping_coeffs.csv" }),
        row("roll_aero", "loaded", { filename: "roll_aero.csv" }),
        row("ca_3d_motor_on", "loaded", { filename: "ca_3d_on.csv" }),
        row("ca_3d_motor_off", "loaded", { filename: "ca_3d_off.csv" }),
        row("fin_deflection", "loaded", { filename: "fin_deflection.csv" }),
        row("fin_deflection_drag", "loaded", { filename: "fin_drag.csv" }),
        row("thrust_curve", "missing"),
      ],
      capabilities: capabilities(),
    };
    fetchAeroStatusMock.mockResolvedValue(status);
    wrapper = mountWithKinds("Qabthah1", PROPULSION_KINDS);
    await flushPromises();
    // Banner reads the synthetic-fall-back warning because
    // thrust_curve is required AND missing within the propulsion scope.
    expect(
      wrapper.find('[data-testid="catalog-data-status-title"]').text(),
    ).toMatch(/synthetic|fall-back/i);
  });
});
