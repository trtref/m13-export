// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncMonteCarloPanel.spec.ts
//
// J-GNC-LIVE-LAB.TUNING-B — Monte Carlo dispersion panel mount tests.
//
// Pins the 4-state machine (idle / running / completed / error) +
// the wire contract through `runMonteCarlo`. The panel takes the
// current RunRequest via a `buildRequest` prop (Rule #23 — same
// SSOT the live-comparison watcher uses) and asks `runMonteCarlo`
// to wrap it with n_runs + base_seed + dispersions.

import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import GncMonteCarloPanel from "../GncMonteCarloPanel.vue";
import type {
  MonteCarloRequest,
  MonteCarloResponse,
  RunRequest,
} from "@/api/sim";

// ── runMonteCarlo stub ──────────────────────────────────────────────

const runMonteCarlo =
  vi.fn<(...args: unknown[]) => Promise<MonteCarloResponse>>();

vi.mock("@/api/sim", async () => {
  const actual = await vi.importActual<typeof import("@/api/sim")>("@/api/sim");
  return {
    ...actual,
    runMonteCarlo: (...args: unknown[]) => runMonteCarlo(...args),
  };
});

beforeEach(() => {
  setActivePinia(createPinia());
  if (typeof localStorage !== "undefined") localStorage.clear();
  runMonteCarlo.mockReset();
});

function _stubRequest(): RunRequest {
  return {
    preset: "qabthah1",
    dt: 0.005,
    duration: 30,
  } as unknown as RunRequest;
}

function _fakeMcResult(
  overrides: Partial<MonteCarloResponse> = {},
): MonteCarloResponse {
  return {
    n_runs: 20,
    n_valid: 20,
    n_unreliable: 0,
    base_seed: 42,
    noise_sources_configured: ["navigation_sensors"],
    miss_mean_m: 5.4,
    miss_std_m: 2.1,
    miss_cep_m: 4.8, // legacy alias
    miss_radial_p50_m: 4.8, // honest name (D3-D)
    miss_radial_p50_ci_low_m: 3.2,
    miss_radial_p50_ci_high_m: 6.5,
    miss_cep_bivariate_m: 3.9, // Schultz parametric (Rule #54)
    impact_xy_m: [],
    miss_min_m: 1.1,
    miss_max_m: 12.3,
    per_run_miss_m: [],
    per_run_reliable: [],
    intercept_rate: 0.95,
    noise_configured: true,
    note: null,
    sampling_advisory: null,
    dispersions_applied: ["wind", "mass"],
    warnings: [],
    ...overrides,
  };
}

describe("GncMonteCarloPanel — idle state", () => {
  it("mounts with the testid + Rule #94 surface tag", () => {
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    expect(w.find('[data-testid="gnc-monte-carlo-panel"]').exists()).toBe(true);
    expect(w.find('[data-rule94-surface="gnc-monte-carlo"]').exists()).toBe(
      true,
    );
  });

  it("opens by default because Monte Carlo is operational analysis, not catalog authoring", () => {
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    expect(
      w.find('details[data-state="root"]').attributes("open"),
    ).toBeDefined();
    expect(w.find('[data-action="start"]').exists()).toBe(true);
  });

  it("keeps catalog-locked analysis controls visible and runnable", async () => {
    runMonteCarlo.mockResolvedValue(_fakeMcResult());
    const w = mount(GncMonteCarloPanel, {
      props: {
        buildRequest: () => _stubRequest(),
        catalogReferenceLocked: true,
      },
    });
    expect(w.find('[data-state="catalog-analysis-note"]').text()).toContain(
      "transient Monte-Carlo run",
    );
    expect(
      w.find('[data-action="start"]').attributes("disabled"),
    ).toBeUndefined();
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    expect(runMonteCarlo).toHaveBeenCalledTimes(1);
  });

  it("exposes the 2 batch knobs (n_runs + base_seed) + the 6 dispersion sigmas", () => {
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    expect(w.find('[data-field="n-runs"]').exists()).toBe(true);
    expect(w.find('[data-field="base-seed"]').exists()).toBe(true);
    expect(w.find('[data-field="wind-sigma"]').exists()).toBe(true);
    expect(w.find('[data-field="pitch-sigma"]').exists()).toBe(true);
    expect(w.find('[data-field="heading-sigma"]').exists()).toBe(true);
    expect(w.find('[data-field="mass-sigma"]').exists()).toBe(true);
    expect(w.find('[data-field="cg-sigma"]').exists()).toBe(true);
    expect(w.find('[data-field="drag-sigma"]').exists()).toBe(true);
  });

  it("disables the start button when n_runs < 2", async () => {
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-field="n-runs"]').setValue(1);
    expect(
      w.find('[data-action="start"]').attributes("disabled"),
    ).toBeDefined();
  });
});

describe("GncMonteCarloPanel — happy path: idle → running → completed", () => {
  it("forwards the prop-built RunRequest + omits zero sigmas (deterministic-batch wire)", async () => {
    runMonteCarlo.mockResolvedValue(_fakeMcResult());
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    // Operator leaves sigmas at 0 — the wire should ship dispersions=null
    // (deterministic batch — Rule #20 bit-exact when nothing authored).
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    expect(runMonteCarlo).toHaveBeenCalledTimes(1);
    const call = runMonteCarlo.mock.calls[0]![0] as {
      run: RunRequest;
      n_runs: number;
      base_seed: number;
      dispersions: unknown;
    };
    expect(call.run.preset).toBe("qabthah1");
    expect(call.n_runs).toBe(20); // default
    expect(call.base_seed).toBe(42); // default
    expect(call.dispersions).toBeNull();
  });

  it("forwards ONLY the sigmas the operator authored (> 0)", async () => {
    runMonteCarlo.mockResolvedValue(_fakeMcResult());
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-field="wind-sigma"]').setValue(3);
    await w.find('[data-field="mass-sigma"]').setValue(2.5);
    // pitch / heading / cg / drag left at 0 — they MUST NOT reach the wire
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    const call = runMonteCarlo.mock.calls[0]![0] as {
      dispersions: {
        wind_sigma_mps?: number;
        mass_sigma_pct?: number;
        launch_pitch_sigma_deg?: number;
      };
    };
    expect(call.dispersions.wind_sigma_mps).toBe(3);
    expect(call.dispersions.mass_sigma_pct).toBe(2.5);
    expect(call.dispersions.launch_pitch_sigma_deg).toBeUndefined();
  });

  it("renders the 4 honest KPIs + CI bound + intercept rate on completion (Rule #36 + Rule #54)", async () => {
    runMonteCarlo.mockResolvedValue(_fakeMcResult());
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-state="completed"]').exists()).toBe(true);
    expect(w.find('[data-kpi="radial-p50"]').text()).toContain("4.8 m");
    expect(w.find('[data-kpi="bivariate-cep"]').text()).toContain("3.9 m");
    expect(w.find('[data-kpi="intercept"]').text()).toContain("95.0 %");
    expect(w.find('[data-kpi="min-max"]').text()).toContain("1.1");
    expect(w.find('[data-kpi="min-max"]').text()).toContain("12.3");
    // 95% CI bracket rendered honestly with both bounds.
    expect(w.find('[data-state="ci"]').text()).toContain("[3.2");
    expect(w.find('[data-state="ci"]').text()).toContain("6.5");
    expect(w.find('[data-state="noise-sources"]').text()).toContain(
      "navigation sensors",
    );
  });

  it('renders "—" sentinels for null KPIs (Rule #36 — no fabricated values)', async () => {
    // Server returns p50 etc. as null (e.g. n_valid == 0).
    runMonteCarlo.mockResolvedValue(
      _fakeMcResult({
        n_valid: 0,
        miss_radial_p50_m: null,
        miss_radial_p50_ci_low_m: null,
        miss_radial_p50_ci_high_m: null,
        miss_cep_bivariate_m: null,
        miss_min_m: null,
        miss_max_m: null,
        intercept_rate: null,
      }),
    );
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-kpi="radial-p50"]').text()).toBe("—");
    expect(w.find('[data-kpi="bivariate-cep"]').text()).toBe("—");
    expect(w.find('[data-kpi="intercept"]').text()).toBe("—");
    expect(w.find('[data-state="ci"]').text()).toContain("—");
  });

  it('shows the "n_valid of n_runs" badge when some trials were filtered out (Rule #38)', async () => {
    runMonteCarlo.mockResolvedValue(
      _fakeMcResult({
        n_runs: 20,
        n_valid: 17,
      }),
    );
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-state="n-valid"]').exists()).toBe(true);
    expect(w.find('[data-state="n-valid"]').text()).toContain("17");
    expect(w.find('[data-state="n-valid"]').text()).toContain("20");
  });

  it("renders the sampling advisory when the server warns about small-N (Rule #94 visible)", async () => {
    runMonteCarlo.mockResolvedValue(
      _fakeMcResult({
        sampling_advisory:
          "n=20 is below the recommended 100 for CEP-bivariate stability.",
      }),
    );
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-state="advisory"]').exists()).toBe(true);
    expect(w.find('[data-state="advisory"]').text()).toContain("100");
  });
});

describe("GncMonteCarloPanel — fail-loud (Rule #13)", () => {
  it("renders the error message + retry CTA when the API rejects", async () => {
    runMonteCarlo.mockRejectedValue({
      response: {
        data: { detail: "422 validation: dispersions out of bounds" },
      },
    });
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-state="error"]').exists()).toBe(true);
    expect(w.find('[data-state="error"]').text()).toContain("422");
    expect(w.find('[data-action="retry"]').exists()).toBe(true);
  });

  it('renders the "no run" error when buildRequest returns null (Rule #13 honest)', async () => {
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => null },
    });
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-state="error"]').exists()).toBe(true);
    expect(w.find('[data-state="error"]').text()).toContain(
      "Live Lab has no current run",
    );
    expect(runMonteCarlo).not.toHaveBeenCalled();
  });

  it("retry button resets to idle so the operator can re-run", async () => {
    runMonteCarlo.mockRejectedValue(new Error("network"));
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-state="error"]').exists()).toBe(true);
    await w.find('[data-action="retry"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-state="error"]').exists()).toBe(false);
    expect(w.find('[data-state="idle"]').exists()).toBe(true);
  });
});

describe("GncMonteCarloPanel — i18n", () => {
  it('every key resolves to a real string (no raw "gncMc.X" leaks)', () => {
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    expect(w.text()).not.toMatch(/gncMc\.\w+/);
    expect(w.text()).toContain("Monte Carlo robustness");
  });
});

// ══════════════════════════════════════════════════════════════════════════
// J-MC.15-PHASE17-LN + J-MC.15-PHASE16-K — new dispersion sigmas reach
// MonteCarloRequest.dispersions through the start() pipeline.
// ══════════════════════════════════════════════════════════════════════════
describe("GncMonteCarloPanel — Phase 17 LN + Phase 16 K dispersions", () => {
  it("exposes 6 new sigma inputs (cg Y/Z + thrust pitch/yaw + cn/cm)", () => {
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    expect(w.find('[data-field="cg-offset-lateral-sigma"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-field="cg-offset-vertical-sigma"]').exists()).toBe(
      true,
    );
    expect(
      w.find('[data-field="thrust-misalignment-pitch-sigma"]').exists(),
    ).toBe(true);
    expect(
      w.find('[data-field="thrust-misalignment-yaw-sigma"]').exists(),
    ).toBe(true);
    expect(w.find('[data-field="cn-alpha-sigma"]').exists()).toBe(true);
    expect(w.find('[data-field="cm-q-sigma"]').exists()).toBe(true);
  });

  it("forwards Phase 17 LN + 16 K sigmas through MonteCarloRequest.dispersions", async () => {
    runMonteCarlo.mockResolvedValue(_fakeMcResult());
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-field="cg-offset-lateral-sigma"]').setValue(0.02);
    await w.find('[data-field="cg-offset-vertical-sigma"]').setValue(0.02);
    await w
      .find('[data-field="thrust-misalignment-pitch-sigma"]')
      .setValue(0.3);
    await w.find('[data-field="thrust-misalignment-yaw-sigma"]').setValue(0.3);
    await w.find('[data-field="cn-alpha-sigma"]').setValue(15);
    await w.find('[data-field="cm-q-sigma"]').setValue(10);
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    const call = runMonteCarlo.mock.calls.at(-1)?.[0] as
      MonteCarloRequest | undefined;
    expect(call).toBeDefined();
    expect(call!.dispersions!.cg_offset_lateral_sigma_m).toBe(0.02);
    expect(call!.dispersions!.cg_offset_vertical_sigma_m).toBe(0.02);
    expect(call!.dispersions!.thrust_misalignment_pitch_sigma_deg).toBe(0.3);
    expect(call!.dispersions!.thrust_misalignment_yaw_sigma_deg).toBe(0.3);
    expect(call!.dispersions!.cn_alpha_sigma_pct).toBe(15);
    expect(call!.dispersions!.cm_q_sigma_pct).toBe(10);
  });
});

describe("GncMonteCarloPanel — propulsion-full + aero Tier-2 dispersions", () => {
  const values: Record<string, number> = {
    "isp-sigma": 3,
    "burn-duration-sigma": 5,
    "cy-beta-sigma": 12,
    "cl-p-sigma": 13,
    "cn-r-sigma": 14,
    "cn-delta-sigma": 15,
    "cm-delta-sigma": 16,
    "cp-shift-sigma": 0.02,
    "magnus-sigma": 17,
    "base-drag-sigma": 18,
    "compressibility-sigma": 19,
    "fin-effectiveness-sigma": 20,
  };

  it("exposes all 12 inputs in the propulsion and aero Tier-2 groups with server bounds", () => {
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    const thrust = w.find('[data-section="dispersions-thrust"]');
    const aeroTier2 = w.find('[data-section="dispersions-aero-tier2"]');
    expect(thrust.find('[data-field="isp-sigma"]').attributes("max")).toBe(
      "20",
    );
    expect(
      thrust.find('[data-field="burn-duration-sigma"]').attributes("max"),
    ).toBe("15");

    for (const name of Object.keys(values).slice(2)) {
      const input = aeroTier2.find(`[data-field="${name}"]`);
      expect(input.exists(), `missing Monte Carlo field ${name}`).toBe(true);
      expect(input.attributes("max")).toBe(
        name === "cp-shift-sigma" ? "0.5" : "50",
      );
    }
  });

  it("forwards all 12 authored sigmas through MonteCarloRequest.dispersions", async () => {
    runMonteCarlo.mockResolvedValue(_fakeMcResult());
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    for (const [name, value] of Object.entries(values)) {
      await w.find(`[data-field="${name}"]`).setValue(value);
    }
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();

    const call = runMonteCarlo.mock.calls.at(-1)?.[0] as
      MonteCarloRequest | undefined;
    expect(call?.dispersions).toMatchObject({
      isp_sigma_pct: 3,
      burn_duration_sigma_pct: 5,
      cy_beta_sigma_pct: 12,
      cl_p_sigma_pct: 13,
      cn_r_sigma_pct: 14,
      cn_delta_sigma_pct: 15,
      cm_delta_sigma_pct: 16,
      cp_shift_sigma_m: 0.02,
      magnus_sigma_pct: 17,
      base_drag_sigma_pct: 18,
      compressibility_sigma_pct: 19,
      fin_effectiveness_sigma_pct: 20,
    });
  });
});

// ──────────────────────────────────────────────────────────────────────
// J-MC.15-PHASE18 (2026-06-07) — Phase 18 atmospheric Tier-1 dispersions
// 7 new sigmas. The 4 always-apply (wind_direction + wind_vertical +
// headwind_bias + launch_latitude) reach the wire unconditionally; the
// 3 wind_profile-dependent (magnitude + direction + shear) reach the
// wire when the operator authors them (the server's apply block then
// honestly skips when no wind_profile is present — covered by the
// pytest suite, not the UI mount tests).
// ──────────────────────────────────────────────────────────────────────
describe("GncMonteCarloPanel — Phase 18 atmospheric Tier-1 dispersions", () => {
  it("exposes 7 new atmospheric sigma inputs (direction + vertical + headwind + profile mag/dir/shear + latitude)", () => {
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    expect(w.find('[data-field="wind-direction-sigma"]').exists()).toBe(true);
    expect(w.find('[data-field="wind-vertical-sigma"]').exists()).toBe(true);
    expect(w.find('[data-field="headwind-bias-sigma"]').exists()).toBe(true);
    expect(w.find('[data-field="wind-profile-magnitude-sigma"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-field="wind-profile-direction-sigma"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-field="wind-shear-sigma"]').exists()).toBe(true);
    expect(w.find('[data-field="launch-latitude-sigma"]').exists()).toBe(true);
  });

  it("hosts the 7 inputs inside the dispersions-atmosphere-extra group (Group 6)", () => {
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    const group = w.find('[data-section="dispersions-atmosphere-extra"]');
    expect(group.exists()).toBe(true);
    // All 7 Phase 18 sigma inputs live INSIDE Group 6 (not scattered
    // across the existing 5 groups).
    expect(group.find('[data-field="wind-direction-sigma"]').exists()).toBe(
      true,
    );
    expect(group.find('[data-field="wind-vertical-sigma"]').exists()).toBe(
      true,
    );
    expect(group.find('[data-field="headwind-bias-sigma"]').exists()).toBe(
      true,
    );
    expect(
      group.find('[data-field="wind-profile-magnitude-sigma"]').exists(),
    ).toBe(true);
    expect(
      group.find('[data-field="wind-profile-direction-sigma"]').exists(),
    ).toBe(true);
    expect(group.find('[data-field="wind-shear-sigma"]').exists()).toBe(true);
    expect(group.find('[data-field="launch-latitude-sigma"]').exists()).toBe(
      true,
    );
  });

  it("forwards the 7 Phase 18 sigmas through MonteCarloRequest.dispersions", async () => {
    runMonteCarlo.mockResolvedValue(_fakeMcResult());
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-field="wind-direction-sigma"]').setValue(5);
    await w.find('[data-field="wind-vertical-sigma"]').setValue(2);
    await w.find('[data-field="headwind-bias-sigma"]').setValue(1.5);
    await w.find('[data-field="wind-profile-magnitude-sigma"]').setValue(10);
    await w.find('[data-field="wind-profile-direction-sigma"]').setValue(5);
    await w.find('[data-field="wind-shear-sigma"]').setValue(20);
    await w.find('[data-field="launch-latitude-sigma"]').setValue(0.5);
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    const call = runMonteCarlo.mock.calls.at(-1)?.[0] as
      MonteCarloRequest | undefined;
    expect(call).toBeDefined();
    expect(call!.dispersions!.wind_direction_sigma_deg).toBe(5);
    expect(call!.dispersions!.wind_vertical_sigma_mps).toBe(2);
    expect(call!.dispersions!.headwind_bias_sigma_mps).toBe(1.5);
    expect(call!.dispersions!.wind_profile_magnitude_sigma_pct).toBe(10);
    expect(call!.dispersions!.wind_profile_direction_sigma_deg).toBe(5);
    expect(call!.dispersions!.wind_shear_sigma_pct).toBe(20);
    expect(call!.dispersions!.launch_latitude_sigma_deg).toBe(0.5);
  });

  it("omits unauthored Phase 18 sigmas from the dispersions payload (Rule #20 zero-bit-exact)", async () => {
    runMonteCarlo.mockResolvedValue(_fakeMcResult());
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    // Author ONE of the 7 — the other 6 must NOT appear in the payload
    await w.find('[data-field="wind-direction-sigma"]').setValue(5);
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    const call = runMonteCarlo.mock.calls.at(-1)?.[0] as
      MonteCarloRequest | undefined;
    expect(call!.dispersions!.wind_direction_sigma_deg).toBe(5);
    // The other 6 are absent (undefined) ⇒ server defaults them to 0 ⇒
    // the corresponding sub-RNGs never fire ⇒ Rule #20 bit-exact baseline.
    expect(call!.dispersions!.wind_vertical_sigma_mps).toBeUndefined();
    expect(call!.dispersions!.headwind_bias_sigma_mps).toBeUndefined();
    expect(call!.dispersions!.wind_profile_magnitude_sigma_pct).toBeUndefined();
    expect(call!.dispersions!.wind_profile_direction_sigma_deg).toBeUndefined();
    expect(call!.dispersions!.wind_shear_sigma_pct).toBeUndefined();
    expect(call!.dispersions!.launch_latitude_sigma_deg).toBeUndefined();
  });

  it("idle note advertises the complete 38-dimension catalog", () => {
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    // The operator sees the complete server catalog count immediately
    // on mount (Rule #94 honest scope).
    const idleSection = w.find('[data-state="idle"]');
    expect(idleSection.text()).toMatch(/38/);
  });
});

// ── J-CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE-UI — Phase 5 closure ────
//
// `MonteCarloResponse.warnings` is the new field the backend ships
// when the measured CEP drifts > 1.5× the catalog `validation.
// reference_cep_m`. The Rule #88 disclosure proximity contract says
// the advisory MUST render inside the same visual region as the
// CEP KPI it qualifies — not in a separate page-level banner. The
// tests below pin:
//
//   1. The banner is HIDDEN when `warnings` is empty / absent
//      (no visual clutter on a healthy MC run).
//   2. The banner is VISIBLE + sibling to the KPI grid when the
//      response carries warnings (Rule #88 inline disclosure).
//   3. The banner renders the rule + severity + message fields the
//      backend emits (Rule #98 + #19 + #34 chain — the catalog
//      reference source citation reaches the operator).
//   4. The reset button still renders BELOW the banner so the
//      operator's path to "run again" stays clear (Rule #94).
//
// The shared `<RunWarningsBanner>` (Rule #23 reuse) is the same
// component `SimWizardLayout.vue` mounts for `RunResponse.warnings`
// — the unit tests for that component (RunWarningsBanner.spec.ts)
// cover the per-row expansion + severity styling + docs-link
// rendering. Here we only pin the wire (panel → component).

describe("GncMonteCarloPanel — Rule #88 + #98 catalog CEP drift warnings", () => {
  it("hides the warnings banner when `warnings` is empty", async () => {
    runMonteCarlo.mockResolvedValueOnce(_fakeMcResult({ warnings: [] }));
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    // Completed section is up + KPIs visible, but the banner is NOT
    // mounted (the panel's `v-if="result.warnings && result.warnings.length > 0"`
    // short-circuits).
    expect(w.find('[data-state="completed"]').exists()).toBe(true);
    expect(w.find('[data-testid="gnc-mc-warnings"]').exists()).toBe(false);
  });

  it("hides the warnings banner when `warnings` is absent (legacy MC response)", async () => {
    // Pre-Phase 5 backends shipped MonteCarloResponse without the
    // `warnings` field. The panel's v-if must guard against that
    // (typed undefined) so legacy responses still render cleanly.
    const legacy = _fakeMcResult({});
    // @ts-expect-error simulating legacy backend without the new field
    delete legacy.warnings;
    runMonteCarlo.mockResolvedValueOnce(legacy);
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-state="completed"]').exists()).toBe(true);
    expect(w.find('[data-testid="gnc-mc-warnings"]').exists()).toBe(false);
  });

  it("renders the banner with the catalog CEP drift advisory when present", async () => {
    runMonteCarlo.mockResolvedValueOnce(
      _fakeMcResult({
        warnings: [
          {
            rule: "rule-98-validation-cep-drift",
            severity: "warn",
            message:
              "Measured CEP 8.4m drifts 1.75× above catalog reference 4.8m for 'aim9_lite' (source: AIM-9X spec).",
            details: {
              measured_cep_m: 8.4,
              reference_cep_m: 4.8,
              drift_ratio: 1.75,
              reference_source: "AIM-9X spec sheet (public, 2021)",
              rocket_id: "aim9_lite",
            },
          },
        ],
      }),
    );
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    // The banner is mounted AND carries the testid we wired (Rule #16
    // runtime-reach — the banner is reachable in the DOM, not just
    // imported into the script).
    const banner = w.find('[data-testid="gnc-mc-warnings"]');
    expect(banner.exists()).toBe(true);
    // The shared <RunWarningsBanner> stamps `data-rule="..."` on the
    // <li> for each warning entry — pin one rule + the message text
    // (Rule #36 — the operator sees the reference citation verbatim
    // from the backend, not a paraphrased copy).
    expect(
      banner.find('[data-rule="rule-98-validation-cep-drift"]').exists(),
    ).toBe(true);
    expect(banner.text()).toMatch(/1\.75/);
    expect(banner.text()).toMatch(/AIM-9X/);
  });

  it("keeps the reset button visible below the warnings banner (Rule #94 path)", async () => {
    runMonteCarlo.mockResolvedValueOnce(
      _fakeMcResult({
        warnings: [
          {
            rule: "rule-98-validation-cep-drift",
            severity: "error",
            message: "Catalog drift critical.",
            details: { drift_ratio: 3.1 },
          },
        ],
      }),
    );
    const w = mount(GncMonteCarloPanel, {
      props: { buildRequest: () => _stubRequest() },
    });
    await w.find('[data-action="start"]').trigger("click");
    await flushPromises();
    // The completed section contains BOTH the banner AND the reset
    // button — banner does not steal the action affordance from the
    // operator (Rule #94 path-back-to-idle preserved).
    expect(w.find('[data-testid="gnc-mc-warnings"]').exists()).toBe(true);
    expect(w.find('[data-action="reset"]').exists()).toBe(true);
  });
});
