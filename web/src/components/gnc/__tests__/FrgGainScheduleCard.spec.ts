// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/FrgGainScheduleCard.spec.ts
//
// J-FRG-UI.3 — UI completeness for the Fused Reserve gain-schedule card:
//   1. Generation-status indicator — surfaces the PROVENANCE of the two
//      authored FRG tables (control gains + boost guidance reference) with the
//      SAME precedence the run pipeline applies (fused_reserve_loader):
//        gains : operator inline > catalog frg_gain_schedule > empty
//        boost : operator inline (both time+pitch) > mission-generated
//                reference (readyForGuidanceReplay) > none (gravity-turn)
//   2. Boost guidance reference override editor — an optional manual override
//      of the boost pitch/bearing program (the generated reference otherwise
//      flows automatically via guidance_params), gated to editor mode.

import { mount, flushPromises, type VueWrapper } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import FrgGainScheduleCard from "../FrgGainScheduleCard.vue";
import { buildFrgCatalogBaseline } from "@/composers/frgCatalogBaseline";
import { useGncStore } from "@/stores/useGncStore";
import { useVehicleStore } from "@/stores/useVehicleStore";

const fetchRocketProperties = vi.fn();
const scrollIntoView = vi.fn();
vi.mock("@/api/rockets", () => ({
  fetchRocketProperties: (...args: unknown[]) => fetchRocketProperties(...args),
}));
// The GNC store auto-validates edits after a debounce. Keep this component
// spec deterministic and offline; validation itself has dedicated store tests.
vi.mock("@/api/gnc", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/gnc")>();
  return {
    ...actual,
    validateGncConfig: vi.fn().mockResolvedValue(null),
  };
});
vi.mock("@/composers/lineage", async () => {
  const actual = await vi.importActual<typeof import("@/composers/lineage")>(
    "@/composers/lineage",
  );
  return { ...actual, resolveLineagePresetId: () => "raj-under-test" };
});

beforeEach(() => {
  if (typeof localStorage !== "undefined") localStorage.clear();
  scrollIntoView.mockReset();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
    configurable: true,
    value: scrollIntoView,
  });
  setActivePinia(createPinia());
  fetchRocketProperties.mockReset();
  // Default: preset with no catalog schedule → the empty/none arms.
  fetchRocketProperties.mockResolvedValue({ frg_gain_schedule: null });
});

function mountFused(readOnly = false, stageCount = 2) {
  const vehicle = useVehicleStore();
  vehicle.draft.stages = Array.from({ length: stageCount }, (_, index) => ({
    index,
  })) as unknown as typeof vehicle.draft.stages;
  const gnc = useGncStore();
  gnc.update({ gncMode: "fused-reserve" });
  const w = mount(FrgGainScheduleCard, { props: { readOnly } });
  return { gnc, w };
}

function inlineStyle(wrapper: VueWrapper, selector: string): string {
  return wrapper.get(selector).attributes("style") ?? "";
}

const CATALOG_SCHEDULE = {
  frg_gain_schedule: {
    authored_by: "test",
    notes: null,
    phases: {
      terminal: {
        form: "q_rational",
        k_att: { num: [0.008], den: [0.007, 1] },
        k_rate: null,
        k_int: null,
        k_roll: null,
        q_floor_pa: 1,
      },
    },
  },
  frg_saturation: {
    phases: {
      terminal: {
        cmd_pitch_bias_rad: 0,
        cmd_pitch_slope_rad_per_pa: 2e-4,
        cmd_yaw_bias_rad: 0,
        cmd_yaw_slope_rad_per_pa: 2e-4,
        cmd_lowq_qbar_pa: 0,
        cmd_lowq_pitch_mult: 1,
        integ_pitch_lowq_limit: 0,
        roll_sat_bias_rad: 0.4188,
        roll_sat_slope_rad_per_pa: 1.0497e-5,
        roll_sat_cap_rad: 1.9896,
        integ_pitch_limit: 0.35,
        integ_yaw_limit: 0.0835,
        integ_reset: "free",
      },
    },
    departure_roll_rate_rad_s: 1.5708,
    departure_roll_fin_rad: 0.2443,
  },
};

const COMPLETE_CATALOG = {
  ...CATALOG_SCHEDULE,
  frg_terminal_guidance: {
    N: 4.5,
    impact_angle_deg: -65,
    tau_pn_s: 2,
    accel_limit_g: 35,
    yaw_law: "los_rate",
    yaw_los_rate_gain: 0.1091034,
    yaw_command_sign: -1,
    yaw_accel_limit_g: 15,
    pitch_axis: "launch_to_target_axis",
    pitch_gate: "target_ahead_and_not_above",
    yaw_gate: "positive_target_axis_velocity",
    gravity_compensation: "body_attitude_projection",
  },
  frg_control_profile: {
    schema_version: 1,
    enabled: true,
    launch_gate: {
      distance_metric: "firing_frame_longitudinal",
      blend_gains_from_neutral_on_release: false,
      max_hold_time_s: 0.5,
      max_hold_downrange_m: 20,
    },
    pressure_tracking: {
      coordinate_semantics: "physical_dynamic_pressure",
      q_floor_pa: 10,
      boost1_q_floor_pa: 300,
      boost_low_q_threshold_pa: 160000,
      boost_falling_confirm_samples: 6,
      terminal_falling_confirm_samples: 4,
    },
    phases: {},
    regime_gains: {
      terminal: {
        terminal_rising_q: [
          {
            form: "q_rational",
            q_floor_pa: 10,
            q_min_pa: 0,
            q_max_pa: 400000,
            transition_blend_s: 1,
            transition_blend_max_fraction: { k_rate: 0.5 },
          },
        ],
      },
    },
  },
};

describe("FrgGainScheduleCard — control-gains source badge", () => {
  it("reads EMPTY when no draft gains and no catalog schedule", async () => {
    const { w } = mountFused();
    await flushPromises();
    expect(w.find('[data-testid="frg-status-gains-empty"]').exists()).toBe(
      true,
    );
  });

  it("reads CATALOG when the vehicle has an authored frg_gain_schedule", async () => {
    fetchRocketProperties.mockResolvedValue(CATALOG_SCHEDULE);
    const { w } = mountFused();
    await flushPromises();
    expect(w.find('[data-testid="frg-status-gains-catalog"]').exists()).toBe(
      true,
    );
  });

  it("shows the effective Raj terminal pitch/yaw qbar clamps from the catalog", async () => {
    fetchRocketProperties.mockResolvedValue(CATALOG_SCHEDULE);
    const { w } = mountFused();
    await flushPromises();

    const panel = w.get('[data-testid="frg-catalog-phase-panel"]');
    expect(panel.attributes("data-phase")).toBe("terminal");
    const limits = w.get('[data-testid="frg-saturation-catalog"]');
    expect(limits.text()).toContain("Terminal");
    expect(limits.text()).toContain("0.0002·q̄ rad");
    expect(panel.get('[data-source="catalog"]').text()).toContain("Catalog");
  });

  it("reads OPERATOR when inline frgParams gains are authored (overrides catalog)", async () => {
    fetchRocketProperties.mockResolvedValue(CATALOG_SCHEDULE);
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();
    // Operator inline wins over the catalog schedule (run-pipeline precedence).
    expect(w.find('[data-testid="frg-status-gains-operator"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-testid="frg-status-gains-catalog"]').exists()).toBe(
      false,
    );
  });
});

describe("FrgGainScheduleCard — catalog fork baseline", () => {
  it("offers the baseline action only in an editable catalog-backed fork", async () => {
    fetchRocketProperties.mockResolvedValue(COMPLETE_CATALOG);
    const editable = mountFused();
    await flushPromises();
    expect(
      editable.w
        .get('[data-testid="frg-use-catalog-baseline"]')
        .attributes("disabled"),
    ).toBeUndefined();
    expect(editable.w.text()).toContain("Editable catalog-backed fork");
    editable.w.unmount();

    const locked = mountFused(true);
    await flushPromises();
    expect(
      locked.w.find('[data-testid="frg-use-catalog-baseline"]').exists(),
    ).toBe(false);
    expect(locked.w.text()).toContain("Locked catalog reference");
  });

  it("clones the active causal policy without publishing inactive legacy gains", async () => {
    fetchRocketProperties.mockResolvedValue(COMPLETE_CATALOG);
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: {
        boost_pitch_schedule_s: [0, 2, 5],
        boost_pitch_schedule_deg: [89, 80, 65],
        boost_lateral_schedule_s: [0, 2, 5],
        boost_lateral_position_m: [0, 1, 2],
        boost_burnout_reference_speed_mps: 2316.75,
      },
    });
    await flushPromises();

    await w.get('[data-testid="frg-use-catalog-baseline"]').trigger("click");
    await flushPromises();

    const draft = gnc.draft.frgParams;
    expect(draft?.phases).toBeUndefined();
    expect(draft?.rate_filter).toBeUndefined();
    expect(draft?.roll_loop).toBeUndefined();
    expect(draft?.accel_feedback).toBeUndefined();
    expect(draft?.control_profile?.schema_version).toBe(1);
    expect(
      draft?.control_profile?.regime_gains.terminal?.terminal_rising_q?.[0]
        ?.transition_blend_max_fraction?.k_rate,
    ).toBe(0.5);
    expect(draft?.terminal?.yaw_law).toBe("los_rate");
    expect(draft?.saturation?.phases?.terminal?.integ_pitch_limit).toBe(0.35);
    expect(draft?.boost_pitch_schedule_s).toEqual([0, 2, 5]);
    expect(draft?.boost_lateral_position_m).toEqual([0, 1, 2]);
    expect(draft?.boost_burnout_reference_speed_mps).toBe(2316.75);
    expect(w.find('[data-testid="frg-status-gains-operator"]').exists()).toBe(
      true,
    );
  });

  it("removes stale global control fallbacks from a causal catalog baseline", () => {
    const baseline = buildFrgCatalogBaseline(
      COMPLETE_CATALOG as never,
      {
        rate_filter: {
          alpha_roll: 0.1,
          alpha_pitch: 0.2,
          alpha_yaw: 0.3,
        },
        roll_loop: {
          kp_qnorm: 99,
          ki_qnorm: 98,
          angle_sat_pos_rad: 1,
          angle_sat_neg_rad: 1,
          integ_limit: 1,
        },
        accel_feedback: { alpha: 0.4, gain: 97 },
      } as never,
    );

    expect(baseline.rate_filter).toBeUndefined();
    expect(baseline.roll_loop).toBeUndefined();
    expect(baseline.accel_feedback).toBeUndefined();
  });

  it("forks a complete causal catalog without requiring a legacy gain table", async () => {
    const causalOnly = structuredClone(COMPLETE_CATALOG);
    causalOnly.frg_gain_schedule = null as never;
    fetchRocketProperties.mockResolvedValue(causalOnly);
    const { gnc, w } = mountFused();
    await flushPromises();

    const action = w.get('[data-testid="frg-use-catalog-baseline"]');
    expect(action.attributes("disabled")).toBeUndefined();
    await action.trigger("click");

    expect(gnc.draft.frgParams?.phases).toBeUndefined();
    expect(
      gnc.draft.frgParams?.control_profile?.regime_gains.terminal
        ?.terminal_rising_q?.[0]?.q_floor_pa,
    ).toBe(10);
  });

  it("deep-copies catalog arrays and rejects an incomplete baseline without publishing a draft", async () => {
    const source = structuredClone(COMPLETE_CATALOG);
    fetchRocketProperties.mockResolvedValue(source);
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-use-catalog-baseline"]').trigger("click");
    const activeBand =
      gnc.draft.frgParams?.control_profile?.regime_gains.terminal
        ?.terminal_rising_q?.[0];
    if (activeBand?.transition_blend_max_fraction) {
      activeBand.transition_blend_max_fraction.k_rate = 99;
    }
    if (gnc.draft.frgParams?.terminal) {
      gnc.draft.frgParams.terminal.impact_angle_deg = -10;
    }
    expect(
      source.frg_control_profile.regime_gains.terminal.terminal_rising_q[0]
        .transition_blend_max_fraction.k_rate,
    ).toBe(0.5);
    expect(source.frg_terminal_guidance.impact_angle_deg).toBe(-65);
    w.unmount();
    gnc.update({ frgParams: null });

    fetchRocketProperties.mockResolvedValue(CATALOG_SCHEDULE);
    const incomplete = mountFused();
    await flushPromises();
    const action = incomplete.w.get('[data-testid="frg-use-catalog-baseline"]');
    expect(action.attributes("disabled")).toBeDefined();
    expect(
      incomplete.w
        .find('[data-testid="frg-catalog-baseline-incomplete"]')
        .exists(),
    ).toBe(true);
    expect(incomplete.gnc.draft.frgParams).toBeNull();
  });

  it("shows Boost 2 on the phase rail only for a multi-stage vehicle", async () => {
    fetchRocketProperties.mockResolvedValue(COMPLETE_CATALOG);
    const single = mountFused(false, 1);
    await flushPromises();
    expect(
      single.w.find('.frg-phase-rail__stop[data-phase="boost_2"]').exists(),
    ).toBe(false);
    single.w.unmount();

    const multi = mountFused(false, 2);
    await flushPromises();
    expect(
      multi.w.find('.frg-phase-rail__stop[data-phase="boost_2"]').exists(),
    ).toBe(true);
  });

  it("fails loud on a malformed rational and leaves mission-owned state untouched", async () => {
    const malformed = structuredClone(COMPLETE_CATALOG);
    malformed.frg_control_profile.enabled = false;
    malformed.frg_gain_schedule.phases.terminal.k_att.den = [];
    fetchRocketProperties.mockResolvedValue(malformed);
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: {
        boost_pitch_schedule_s: [0, 1],
        boost_pitch_schedule_deg: [89, 80],
      },
    });
    await flushPromises();

    await w.get('[data-testid="frg-use-catalog-baseline"]').trigger("click");

    expect(
      w.get('[data-testid="frg-catalog-baseline-error"]').text(),
    ).toContain("terminal.k_att.den");
    expect(gnc.draft.frgParams?.phases).toBeUndefined();
    expect(gnc.draft.frgParams?.boost_pitch_schedule_s).toEqual([0, 1]);
  });
});

describe("FrgGainScheduleCard — phase-owned operator layout", () => {
  it("uses one Global control context for causal, compatibility, and safety controls", async () => {
    fetchRocketProperties.mockResolvedValue(COMPLETE_CATALOG);
    const { w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-use-catalog-baseline"]').trigger("click");
    await flushPromises();

    const globalContexts = w.findAll("details.frg-global-context");
    expect(globalContexts).toHaveLength(1);
    const global = w.get('[data-testid="frg-causal-profile-editor"]');
    expect(global.get("summary").text()).toBe("Global control context");
    expect(
      global.find('[data-testid="frg-pressure-coordinate"]').exists(),
    ).toBe(true);
    // The gain-surface Mach axis is a MEANING contract, not a unit: the axis
    // numbers read identically as physical Mach or as Vm/330, so choosing the
    // wrong one silently selects a different table cell. It is listed in
    // FRG_PROFILE_META_KEYS, which asserts it has a dedicated control -- this
    // is the assertion that keeps that claim honest (Rule #47 / #59).
    expect(
      global.find('[data-testid="frg-surface-mach-coordinate"]').exists(),
    ).toBe(true);
    expect(
      global.find('[data-testid="frg-stage-machine-editor"]').exists(),
    ).toBe(true);
    expect(
      global.find('[data-testid="frg-departure-guard-editor"]').exists(),
    ).toBe(true);
    expect(w.find('[data-testid="frg-global-advanced-context"]').exists()).toBe(
      false,
    );
  });

  it("shows locked catalog departure thresholds with adjacent catalog provenance in Global context", async () => {
    fetchRocketProperties.mockResolvedValue(COMPLETE_CATALOG);
    const { w } = mountFused(true);
    await flushPromises();

    const global = w.get('[data-testid="frg-causal-profile-catalog"]');
    const departure = global.get('[data-testid="frg-departure-guard-catalog"]');
    expect(departure.text()).toContain("Roll rate 1.5708 rad/s");
    expect(departure.text()).toContain("roll fin 0.2443 rad");
    expect(
      departure
        .get('[data-testid="frg-departure-guard-catalog-source"]')
        .text(),
    ).toBe("Catalog");
    expect(w.find('[data-testid="frg-use-catalog-baseline"]').exists()).toBe(
      false,
    );
  });

  it("co-locates the selected phase policy and keeps global safety controls out of saturation", async () => {
    fetchRocketProperties.mockResolvedValue(COMPLETE_CATALOG);
    const { w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-use-catalog-baseline"]').trigger("click");
    await flushPromises();

    expect(w.get('[data-testid="frg-phase-rail-current"]').text()).toBe(
      "Terminal",
    );
    expect(
      w.get('[data-testid="frg-sched-editor"]').attributes("data-phase"),
    ).toBe("terminal");

    const visibleSource = w
      .findAll('[data-testid="frg-operator-phase-source"]')
      .filter((badge) => badge.isVisible());
    expect(visibleSource).toHaveLength(1);
    expect(visibleSource[0]!.text()).toBe("Operator");
    expect(
      w
        .get('[data-testid="frg-operator-phase-panel"][data-phase="terminal"]')
        .text(),
    ).toContain("Catalog-origin baseline");

    expect(
      inlineStyle(w, '[data-testid="frg-terminal-guidance-editor"]'),
    ).not.toContain("display: none");
    expect(
      inlineStyle(w, '[data-testid="frg-glide-cruise-editor"]'),
    ).not.toContain("display: none");
    expect(
      inlineStyle(w, '[data-testid="frg-velocity-trim-editor"]'),
    ).toContain("display: none");
    expect(inlineStyle(w, '[data-testid="frg-gama-editor"]')).toContain(
      "display: none",
    );
    expect(
      inlineStyle(w, '[data-testid="frg-saturation-editor"]'),
    ).not.toContain("display: none");

    const global = w.get('[data-testid="frg-global-advanced"]');
    expect(
      global.find('[data-testid="frg-stage-machine-editor"]').exists(),
    ).toBe(true);
    expect(global.find('[data-testid="frg-rate-filter-editor"]').exists()).toBe(
      false,
    );
    expect(global.find('[data-testid="frg-roll-loop-editor"]').exists()).toBe(
      false,
    );
    expect(
      global.find('[data-testid="frg-accel-feedback-editor"]').exists(),
    ).toBe(false);
    expect(
      w.get('[data-testid="frg-profile-control-authority"]').text(),
    ).toContain("selected phase page owns");
    expect(
      global.find('[data-testid="frg-departure-guard-editor"]').exists(),
    ).toBe(true);
    expect(
      w
        .get('[data-testid="frg-saturation-editor"]')
        .find('[data-testid="frg-sat-departure-rate"]')
        .exists(),
    ).toBe(false);
  });

  it("shows only guidance modules owned by the phase selected on the rail", async () => {
    fetchRocketProperties.mockResolvedValue(COMPLETE_CATALOG);
    const { w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-use-catalog-baseline"]').trigger("click");
    await flushPromises();

    await w.get('.frg-phase-rail__stop[data-phase="boost_2"]').trigger("click");
    await flushPromises();
    expect(w.get('[data-testid="frg-phase-rail-current"]').text()).toBe(
      "Boost 2",
    );
    expect(
      inlineStyle(w, '[data-testid="frg-terminal-guidance-editor"]'),
    ).toContain("display: none");
    expect(inlineStyle(w, '[data-testid="frg-glide-cruise-editor"]')).toContain(
      "display: none",
    );
    expect(
      inlineStyle(w, '[data-testid="frg-velocity-trim-editor"]'),
    ).not.toContain("display: none");
    expect(inlineStyle(w, '[data-testid="frg-gama-editor"]')).toContain(
      "display: none",
    );
    expect(
      inlineStyle(w, '[data-testid="frg-saturation-editor"]'),
    ).not.toContain("display: none");

    await w
      .get('.frg-phase-rail__stop[data-phase="midcourse_asc"]')
      .trigger("click");
    await flushPromises();
    expect(w.get('[data-testid="frg-phase-rail-current"]').text()).toBe(
      "Midcourse ↑",
    );
    expect(
      inlineStyle(w, '[data-testid="frg-velocity-trim-editor"]'),
    ).toContain("display: none");
    expect(inlineStyle(w, '[data-testid="frg-gama-editor"]')).not.toContain(
      "display: none",
    );
    expect(
      inlineStyle(w, '[data-testid="frg-terminal-guidance-editor"]'),
    ).toContain("display: none");
  });

  it("keeps the default Terminal selection explicit and centers rail changes", async () => {
    fetchRocketProperties.mockResolvedValue(COMPLETE_CATALOG);
    const { w } = mountFused();
    await flushPromises();

    const terminal = w.get(
      '.frg-phase-rail__stop[data-phase="terminal"][aria-current="step"]',
    );
    expect(terminal.attributes("aria-current")).toBe("step");
    expect(w.get('[data-testid="frg-phase-rail-current"]').text()).toBe(
      "Terminal",
    );

    scrollIntoView.mockReset();
    await w.get('.frg-phase-rail__stop[data-phase="boost_1"]').trigger("click");
    await flushPromises();
    expect(scrollIntoView).toHaveBeenCalledWith({
      behavior: "smooth",
      block: "nearest",
      inline: "center",
    });
    expect(w.get('[data-testid="frg-phase-rail-current"]').text()).toBe(
      "Boost 1",
    );
  });
});

describe("FrgGainScheduleCard — mission-reference source badges", () => {
  it("reads NONE when no generated reference package is adopted", async () => {
    const { w } = mountFused();
    await flushPromises();
    expect(w.find('[data-testid="frg-status-attitude-none"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-testid="frg-status-lateral-none"]').exists()).toBe(
      true,
    );
  });

  it("reads ACTIVE IN GNC for both components of a replay-ready package", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      guidanceReferencePackage: {
        schema: "jih-m13-guidance-reference-package-binding.v1",
        rocketId: "raj-under-test",
        caseId: "case-1",
        artifactSha256: "a".repeat(64),
        sourceArtifactSha256: "b".repeat(64),
        missionSolveRequestSha256: "c".repeat(64),
        readyForGuidanceReplay: true,
        readyForControlTuningReference: true,
        appliedComponents: ["attitude_schedule", "lateral_reference"],
        missingComponents: [],
      },
    });
    await flushPromises();
    expect(
      w.find('[data-testid="frg-status-attitude-generated"]').text(),
    ).toContain("Active in GNC");
    expect(
      w.find('[data-testid="frg-status-lateral-generated"]').text(),
    ).toContain("Active in GNC");
  });

  it("shows the mission burnout reference as read-only", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      guidanceReferencePackage: {
        schema: "jih-m13-guidance-reference-package-binding.v1",
        rocketId: "raj-under-test",
        caseId: "case-1",
        artifactSha256: "a".repeat(64),
        sourceArtifactSha256: "b".repeat(64),
        missionSolveRequestSha256: "c".repeat(64),
        readyForGuidanceReplay: true,
        readyForControlTuningReference: true,
        appliedComponents: [
          "attitude_schedule",
          "lateral_reference",
          "burnout_reference",
        ],
        missingComponents: [],
      },
      frgParams: {
        phases: { terminal: { form: "none", q_floor_pa: 1 } },
        boost_burnout_reference_speed_mps: 2316.754036,
      },
    });
    await flushPromises();

    const input = w.get<HTMLInputElement>('[data-testid="frg-vtrim-vburnout"]');
    expect(input.element.disabled).toBe(true);
    expect(Number(input.element.value)).toBeCloseTo(2316.754036, 6);
    expect(
      w.get('[data-testid="frg-vtrim-vburnout-mission-source"]').text(),
    ).toContain("Mission artifact");
  });

  it("does not let loose inline arrays override package authority", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: {
        phases: { terminal: { form: "none", q_floor_pa: 1 } },
        boost_pitch_schedule_s: [0, 2, 5],
        boost_pitch_schedule_deg: [89, 80, 65],
      },
    });
    await flushPromises();
    expect(w.find('[data-testid="frg-status-attitude-none"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-testid="frg-status-lateral-none"]').exists()).toBe(
      true,
    );
  });

  it("stays NONE when only ONE of time/pitch is filled (matches loader's both-non-empty gate)", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: {
        phases: { terminal: { form: "none", q_floor_pa: 1 } },
        boost_pitch_schedule_s: [0, 2, 5],
        // pitch intentionally omitted → the loader would NOT set a boost ref.
      },
    });
    await flushPromises();
    expect(w.find('[data-testid="frg-status-attitude-none"]').exists()).toBe(
      true,
    );
  });
});

describe("FrgGainScheduleCard — generated mission-reference authority", () => {
  it("never exposes a second hand-authored boost-table editor", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    expect(w.find('[data-testid="frg-boost-editor"]').exists()).toBe(false);
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();
    expect(w.find('[data-testid="frg-boost-editor"]').exists()).toBe(false);
  });

  it("reports attitude and lateral activation independently from the adopted package", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      guidanceReferencePackage: {
        schema: "jih-m13-guidance-reference-package-binding.v1",
        rocketId: "raj_v4_bl5t1",
        caseId: "nominal",
        artifactSha256: "a".repeat(64),
        sourceArtifactSha256: "b".repeat(64),
        missionSolveRequestSha256: "c".repeat(64),
        readyForGuidanceReplay: true,
        readyForControlTuningReference: false,
        appliedComponents: ["attitude_schedule", "lateral_reference"],
        missingComponents: [],
      },
    });
    await flushPromises();

    expect(
      w.find('[data-testid="frg-status-attitude-generated"]').text(),
    ).toContain("Active in GNC");
    expect(
      w.find('[data-testid="frg-status-lateral-generated"]').text(),
    ).toContain("Active in GNC");
  });

  it("does not call loose arrays active without an adopted package", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: {
        phases: { terminal: { form: "none", q_floor_pa: 1 } },
        boost_pitch_schedule_s: [0, 1],
        boost_pitch_schedule_deg: [80, 70],
        boost_bearing_schedule_deg: [10, 10],
      },
    });
    await flushPromises();

    expect(w.find('[data-testid="frg-status-attitude-none"]').exists()).toBe(
      true,
    );
  });
});

describe("FrgGainScheduleCard — midcourse γ-correction editor", () => {
  it("is absent until the operator authors a draft (editor mode gate)", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    expect(w.find('[data-testid="frg-gama-editor"]').exists()).toBe(false);
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();
    expect(w.find('[data-testid="frg-gama-editor"]').exists()).toBe(true);
  });

  it("round-trips the γ-correction gains + reference into frgParams", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();

    const lyInput = w.find('[data-testid="frg-gama-ly"]');
    const lgamaInput = w.find('[data-testid="frg-gama-lgama"]');
    (lyInput.element as HTMLInputElement).value = "0.5";
    await lyInput.trigger("change");
    (lgamaInput.element as HTMLInputElement).value = "10";
    await lgamaInput.trigger("change");

    const refTime = w.find('[data-testid="frg-gama-ref-time"]');
    const refAlt = w.find('[data-testid="frg-gama-ref-altitude"]');
    (refTime.element as HTMLInputElement).value = "0, 20, 40, 60";
    await refTime.trigger("change");
    (refAlt.element as HTMLInputElement).value = "0, 500, 800, 1000";
    await refAlt.trigger("change");

    expect(gnc.draft.frgParams?.gama_correction?.L_y).toBe(0.5);
    expect(gnc.draft.frgParams?.gama_correction?.L_gama).toBe(10);
    expect(gnc.draft.frgParams?.gama_correction?.reference?.time_s).toEqual([
      0, 20, 40, 60,
    ]);
    expect(gnc.draft.frgParams?.gama_correction?.reference?.altitude_m).toEqual(
      [0, 500, 800, 1000],
    );
  });
});

describe("FrgGainScheduleCard — body-rate filter editor", () => {
  it("is absent until the operator authors a draft (editor mode gate)", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    expect(w.find('[data-testid="frg-rate-filter-editor"]').exists()).toBe(
      false,
    );
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();
    expect(w.find('[data-testid="frg-rate-filter-editor"]').exists()).toBe(
      true,
    );
  });

  it("round-trips the EMA alpha weights into frgParams", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();

    const roll = w.find('[data-testid="frg-rate-filter-roll"]');
    const pitch = w.find('[data-testid="frg-rate-filter-pitch"]');
    const yaw = w.find('[data-testid="frg-rate-filter-yaw"]');
    (roll.element as HTMLInputElement).value = "0.1";
    await roll.trigger("change");
    (pitch.element as HTMLInputElement).value = "0.047619";
    await pitch.trigger("change");
    (yaw.element as HTMLInputElement).value = "0.047619";
    await yaw.trigger("change");

    expect(gnc.draft.frgParams?.rate_filter?.alpha_roll).toBe(0.1);
    expect(gnc.draft.frgParams?.rate_filter?.alpha_pitch).toBeCloseTo(
      0.047619,
      6,
    );
    expect(gnc.draft.frgParams?.rate_filter?.alpha_yaw).toBeCloseTo(
      0.047619,
      6,
    );
  });
});

describe("FrgGainScheduleCard — roll-angle PI loop editor", () => {
  it("round-trips the roll-angle PI gains + angle clamp into frgParams", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();

    const kp = w.find('[data-testid="frg-roll-loop-kp"]');
    const ki = w.find('[data-testid="frg-roll-loop-ki"]');
    const cap = w.find('[data-testid="frg-roll-loop-sat-cap"]');
    const integ = w.find('[data-testid="frg-roll-loop-integ-limit"]');
    (kp.element as HTMLInputElement).value = "0.031";
    await kp.trigger("change");
    (ki.element as HTMLInputElement).value = "0.0195";
    await ki.trigger("change");
    (cap.element as HTMLInputElement).value = "1.9896";
    await cap.trigger("change");
    (integ.element as HTMLInputElement).value = "0.02";
    await integ.trigger("change");

    expect(gnc.draft.frgParams?.roll_loop?.k_p_qinv).toBeCloseTo(0.031, 6);
    expect(gnc.draft.frgParams?.roll_loop?.k_i_qinv).toBeCloseTo(0.0195, 6);
    expect(gnc.draft.frgParams?.roll_loop?.angle_sat_cap_rad).toBeCloseTo(
      1.9896,
      6,
    );
    expect(gnc.draft.frgParams?.roll_loop?.integ_limit_rad).toBeCloseTo(
      0.02,
      6,
    );
  });

  it("seeds the v4 Roll_sat clamp defaults when the loop is first authored", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();

    // Authoring only the P gain must carry the v4-faithful angle-clamp seed
    // (bias 0.4188, cap 1.9896) so the clamp governs the ANGLE error, not the fin.
    const kp = w.find('[data-testid="frg-roll-loop-kp"]');
    (kp.element as HTMLInputElement).value = "0.031";
    await kp.trigger("change");

    expect(gnc.draft.frgParams?.roll_loop?.k_p_qinv).toBeCloseTo(0.031, 6);
    expect(gnc.draft.frgParams?.roll_loop?.angle_sat_bias_rad).toBeCloseTo(
      0.4188,
      6,
    );
    expect(gnc.draft.frgParams?.roll_loop?.angle_sat_cap_rad).toBeCloseTo(
      1.9896,
      6,
    );
  });
});

describe("FrgGainScheduleCard — accelerometer feedback editor", () => {
  it("is absent until the operator authors a draft (editor mode gate)", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    expect(w.find('[data-testid="frg-accel-feedback-editor"]').exists()).toBe(
      false,
    );
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();
    expect(w.find('[data-testid="frg-accel-feedback-editor"]').exists()).toBe(
      true,
    );
  });

  it("round-trips the alpha + gain into frgParams", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();

    const alpha = w.find('[data-testid="frg-accel-feedback-alpha"]');
    const gain = w.find('[data-testid="frg-accel-feedback-gain"]');
    (alpha.element as HTMLInputElement).value = "0.25";
    await alpha.trigger("change");
    (gain.element as HTMLInputElement).value = "1";
    await gain.trigger("change");

    expect(gnc.draft.frgParams?.accel_feedback?.alpha).toBe(0.25);
    expect(gnc.draft.frgParams?.accel_feedback?.gain).toBe(1);
  });
});

describe("FrgGainScheduleCard — terminal glide-cruise editor", () => {
  it("is absent until the operator authors a draft (editor mode gate)", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    expect(w.find('[data-testid="frg-glide-cruise-editor"]').exists()).toBe(
      false,
    );
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();
    expect(w.find('[data-testid="frg-glide-cruise-editor"]').exists()).toBe(
      true,
    );
  });

  it("round-trips the cruise altitude + hand-off range into frgParams", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();

    const alt = w.find('[data-testid="frg-glide-cruise-alt"]');
    const range = w.find('[data-testid="frg-glide-cruise-range"]');
    (alt.element as HTMLInputElement).value = "10000";
    await alt.trigger("change");
    (range.element as HTMLInputElement).value = "2000";
    await range.trigger("change");

    expect(gnc.draft.frgParams?.glide_cruise?.cruise_altitude_m).toBe(10000);
    expect(gnc.draft.frgParams?.glide_cruise?.homing_range_m).toBe(2000);
  });
});

describe("FrgGainScheduleCard — saturation + anti-windup editor", () => {
  it("is absent until the operator authors a draft (editor mode gate)", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    expect(w.find('[data-testid="frg-saturation-editor"]').exists()).toBe(
      false,
    );
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();
    expect(w.find('[data-testid="frg-saturation-editor"]').exists()).toBe(true);
  });

  it("round-trips limits into only the rail-selected phase and preserves phase divergence", async () => {
    const { gnc, w } = mountFused();
    gnc.update({
      frgParams: { phases: { terminal: { form: "none", q_floor_pa: 1 } } },
    });
    await flushPromises();

    const bias = w.find('[data-testid="frg-sat-cmd-pitch-bias"]');
    const integ = w.find('[data-testid="frg-sat-integ-pitch"]');
    const reset = w.find('[data-testid="frg-sat-reset-mode"]');
    const departure = w.find('[data-testid="frg-sat-departure-rate"]');
    (bias.element as HTMLInputElement).value = "0.12";
    await bias.trigger("change");
    (integ.element as HTMLInputElement).value = "0.15";
    await integ.trigger("change");
    (reset.element as HTMLSelectElement).value = "hold_zero";
    await reset.trigger("change");
    (departure.element as HTMLInputElement).value = "1.5708";
    await departure.trigger("change");

    // Terminal is selected by default. Editing it must not flatten every phase
    // into one uniform page.
    const sat = gnc.draft.frgParams?.saturation;
    expect(sat?.phases?.terminal?.cmd_pitch_bias_rad).toBe(0.12);
    expect(sat?.phases?.terminal?.integ_pitch_limit).toBe(0.15);
    expect(sat?.phases?.terminal?.integ_reset).toBe("hold_zero");
    expect(sat?.phases?.boost_1).toBeUndefined();
    expect(sat?.departure_roll_rate_rad_s).toBe(1.5708);
  });
});

describe("FrgGainScheduleCard — terminal law vertical reach", () => {
  it("shows the catalog Raj yaw law and q-history envelope beside their source", async () => {
    fetchRocketProperties.mockResolvedValue({
      frg_gain_schedule: null,
      frg_terminal_guidance: {
        N: 4.5,
        impact_angle_deg: -65,
        tau_pn_s: 10,
        accel_limit_g: 35,
        yaw_law: "los_rate",
        yaw_los_rate_gain: 0.1091034,
        yaw_command_sign: -1,
        yaw_accel_limit_g: 15,
        vertical_range_floor_m: 500,
        horizontal_range_floor_m: 100,
        pitch_axis: "launch_to_target_axis",
        pitch_gate: "target_ahead_and_not_above",
        yaw_gate: "positive_target_axis_velocity",
        gravity_compensation: "body_attitude_projection",
        engagement_ramp_s: 3,
        command_envelope: {
          q_floor_pa: 10,
          rising_q: [
            {
              q_min_pa: 0,
              q_max_pa: 0,
              bias_limit_g: { num: [0, 0.00009326545], den: [1] },
              pitch_limit_g: { num: [0, 0.0001165818125], den: [1] },
              yaw_limit_g: { num: [0, 0.00002857142857], den: [1] },
            },
          ],
          falling_q: [
            {
              q_min_pa: 0,
              q_max_pa: 0,
              bias_limit_g: { num: [0, 0.00009326545], den: [1] },
              pitch_limit_g: { num: [0, 0.00009326545], den: [1] },
              yaw_limit_g: { num: [0, 0.00002857142857], den: [1] },
            },
          ],
        },
      },
    });
    const { w } = mountFused();
    await flushPromises();

    expect(
      w.get('[data-testid="frg-status-terminal-catalog"]').text(),
    ).toContain("Catalog");
    const summary = w.get('[data-testid="frg-terminal-catalog"]').text();
    expect(summary).toContain("Independent LOS-rate yaw");
    expect(summary).toContain("sign -1");
    expect(summary).toContain("Pitch axis launch_to_target_axis");
    expect(summary).toContain("pitch gate target_ahead_and_not_above");
    expect(summary).toContain("yaw gate positive_target_axis_velocity");
    expect(summary).toContain("gravity body_attitude_projection");
    expect(summary).toContain("1 rising / 1 falling bands");
    expect(summary).toContain("floor 10 Pa");
  });

  it("authors a typed yaw law and complete rising/falling pressure envelope", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();

    await w.get('[data-testid="frg-terminal-yaw-law"]').setValue("los_rate");
    await w.get('[data-testid="frg-terminal-yaw-gain"]').setValue("0.1091034");
    await w
      .get('[data-testid="frg-terminal-pitch-axis"]')
      .setValue("launch_to_target_axis");
    await w
      .get('[data-testid="frg-terminal-pitch-gate"]')
      .setValue("target_ahead_and_not_above");
    await w
      .get('[data-testid="frg-terminal-yaw-gate"]')
      .setValue("positive_target_axis_velocity");
    await w
      .get('[data-testid="frg-terminal-gravity-compensation"]')
      .setValue("body_attitude_projection");
    const envelope = w.get('[data-testid="frg-terminal-command-envelope"]');
    const enable = envelope
      .findAll("button")
      .find((button) => button.text().includes("Enable typed"));
    expect(enable).toBeDefined();
    await enable!.trigger("click");

    const terminal = gnc.draft.frgParams?.terminal;
    expect(terminal?.yaw_law).toBe("los_rate");
    expect(terminal?.pitch_axis).toBe("launch_to_target_axis");
    expect(terminal?.pitch_gate).toBe("target_ahead_and_not_above");
    expect(terminal?.yaw_gate).toBe("positive_target_axis_velocity");
    expect(terminal?.gravity_compensation).toBe("body_attitude_projection");
    expect(terminal?.yaw_los_rate_gain).toBeCloseTo(0.1091034);
    expect(terminal?.command_envelope?.rising_q).toHaveLength(1);
    expect(terminal?.command_envelope?.falling_q).toHaveLength(1);
    expect(terminal?.command_envelope?.rising_q[0]?.q_min_pa).toBe(0);
    expect(terminal?.command_envelope?.rising_q[0]?.q_max_pa).toBe(0);
  });
});

describe("FrgGainScheduleCard — generic causal profile editor", () => {
  it("shows catalog gain limits beside phase, regime, value, and source", async () => {
    fetchRocketProperties.mockResolvedValue({
      frg_gain_schedule: null,
      frg_control_profile: {
        schema_version: 1,
        enabled: true,
        launch_gate: {
          distance_metric: "firing_frame_longitudinal",
          blend_gains_from_neutral_on_release: false,
          max_hold_time_s: 0.5,
          max_hold_downrange_m: 20,
        },
        pressure_tracking: {
          coordinate_semantics: "physical_dynamic_pressure",
          q_floor_pa: 10,
          boost1_q_floor_pa: 300,
          boost_low_q_threshold_pa: 160000,
          boost_falling_confirm_samples: 6,
          terminal_falling_confirm_samples: 4,
        },
        actuator_model: {
          kind: "second_order_delay",
          natural_frequency_rad_s: 70,
          damping_ratio: 0.6617,
          rate_max_dps: 75,
          hard_stop_max_deg: 90,
          hard_stop_min_deg: -90,
          hard_stop_enabled: false,
          delay_steps: 3,
          terminal_delay_steps: 5,
          delay_buffer_size: 12,
          rate_limit_mode: "position_derivative",
          integration_mode: "legacy_gill_output_phase_fifo",
        },
        output_allocation: {
          channel_budget_deg: 24,
          minimum_yaw_deg: 6,
          minimum_pitch_deg: 9,
          minimum_roll_deg: 9,
          fin_limit_deg: 25,
          terminal_fin_limit_deg: 20,
          terminal_fin_limit_qbar_pa: 600000,
          zero_pitch_yaw_in_ballistic: true,
          boost_alpha_roll_guard_enabled: true,
          boost_alpha_guard_start_s: 1,
          boost_alpha_guard_qbar_pa: 100000,
          boost_alpha_trip_deg: 7,
          boost_alpha_roll_limit_deg: 4,
        },
        phases: {},
        regime_gains: {
          boost_1: {
            pre_peak_high_q: [
              {
                form: "q_rational",
                q_floor_pa: 300,
                q_min_pa: 0,
                q_max_pa: 400000,
                regime_entry_latched_scale: { k_att: 0.32320089 },
              },
              {
                form: "q_rational",
                q_floor_pa: 300,
                q_min_pa: 400000,
                q_max_pa: 488000,
              },
              {
                form: "q_rational",
                q_floor_pa: 300,
                q_min_pa: 488000,
                q_max_pa: 500000,
              },
              {
                form: "q_rational",
                q_floor_pa: 300,
                q_min_pa: 500000,
                q_max_pa: 550000,
              },
              {
                form: "q_rational",
                q_floor_pa: 300,
                q_min_pa: 550000,
                q_max_pa: 0,
                gain_max_abs: { k_rate_yaw: 99 },
              },
            ],
            post_peak: [
              {
                form: "q_rational",
                q_floor_pa: 300,
                transition_blend_s: 3,
                transition_time_origin: "previous_sample_boundary",
                transition_blend_max_fraction: {
                  k_rate_yaw: 0.08,
                  k_int_yaw: 0.08,
                },
                transition_from_previous_edge_source: {
                  k_rate_yaw: {
                    source_channel: "k_rate_yaw",
                    scale: 1.2,
                  },
                },
                regime_entry_latched_from: {
                  k_inner_pitch: {
                    source_channel: "k_att",
                    scale: 0.0774,
                  },
                },
              },
            ],
          },
          descent_low_q: {
            nominal: [
              {
                form: "q_rational",
                q_floor_pa: 10,
                gain_max_abs: { k_rate: 20, k_rate_yaw: 20 },
              },
            ],
          },
        },
      },
    });
    const { w } = mountFused();
    await flushPromises();

    await w.get('.frg-phase-rail__stop[data-phase="boost_1"]').trigger("click");
    const boostPanel = w.get('[data-testid="frg-catalog-phase-panel"]');
    expect(boostPanel.attributes("data-phase")).toBe("boost_1");
    const boostTransitions = boostPanel.get(
      '[data-testid="frg-catalog-phase-transitions"]',
    );
    expect(boostTransitions.text()).toContain("pre_peak_high_q · 5 bands");
    expect(boostTransitions.text()).toContain("post_peak · 1 band");
    expect(boostTransitions.text()).toContain("5 causal policies");
    expect(boostTransitions.text()).not.toContain("remains capped");
    expect(w.find('[data-testid="frg-catalog-gain-limits"]').exists()).toBe(
      false,
    );

    await w
      .get('.frg-phase-rail__stop[data-phase="descent_low_q"]')
      .trigger("click");
    const descentPanel = w.get('[data-testid="frg-catalog-phase-panel"]');
    expect(descentPanel.attributes("data-phase")).toBe("descent_low_q");
    expect(
      descentPanel.get('[data-testid="frg-catalog-phase-transitions"]').text(),
    ).toContain("nominal · 1 band");
    expect(descentPanel.text()).not.toContain("pre_peak_high_q");

    const causal = w.get('[data-testid="frg-causal-profile-catalog"]');
    expect(causal.text()).toContain("physical_dynamic_pressure");
    expect(causal.text()).toContain("second_order_delay");
    expect(causal.text()).toContain("Output budget 24°");
    expect(causal.text()).toContain("fin cap 25°");
  });

  it("initializes a vehicle-neutral six-phase profile without mission tables", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();

    const profile = gnc.draft.frgParams?.control_profile;
    expect(gnc.draft.frgParams?.phases).toBeUndefined();
    expect(
      w.get('[data-testid="frg-causal-gains-authority"]').text(),
    ).toContain("Active runtime authority");
    expect(
      w.get('[data-testid="frg-causal-phase-editor"]').attributes("open"),
    ).toBeDefined();
    expect(profile?.schema_version).toBe(1);
    expect(profile?.launch_gate.blend_gains_from_neutral_on_release).toBe(
      false,
    );
    expect(profile?.pressure_tracking.coordinate_semantics).toBe(
      "physical_dynamic_pressure",
    );
    await w
      .get('[data-testid="frg-pressure-coordinate"]')
      .setValue("recovered_v4_controller_coordinate");
    expect(
      gnc.draft.frgParams?.control_profile?.pressure_tracking
        .coordinate_semantics,
    ).toBe("recovered_v4_controller_coordinate");
    expect(Object.keys(profile?.phases ?? {})).toEqual([
      "boost_1",
      "boost_2",
      "midcourse_asc",
      "ballistic",
      "descent_low_q",
      "terminal",
    ]);
    expect(profile?.phases.boost_1?.rate_filter.initial_state).toBe(
      "first_sample",
    );
    const initialStateSelectors = w.findAll(
      '[data-testid="frg-rate-filter-initial-state"]',
    );
    // The editor renders the selected phase only; the other five typed pages
    // remain in the draft and appear when their phase tab is selected.
    expect(initialStateSelectors).toHaveLength(1);
    await initialStateSelectors[0]!.setValue("zero_state");
    expect(
      gnc.draft.frgParams?.control_profile?.phases.terminal?.rate_filter
        .initial_state,
    ).toBe("zero_state");
    expect(Object.keys(profile?.regime_gains ?? {}).sort()).toEqual([
      "ballistic",
      "boost_1",
      "boost_2",
      "descent_low_q",
      "midcourse_asc",
      "terminal",
    ]);
    expect(Object.keys(profile?.regime_gains.boost_1 ?? {}).sort()).toEqual([
      "post_peak",
      "pre_peak_high_q",
      "pre_peak_low_q",
    ]);
    expect(profile?.regime_gains.boost_1?.pre_peak_low_q?.[0]).toEqual({
      form: "q_rational",
      q_floor_pa: 300,
      q_min_pa: 0,
      q_max_pa: 0,
    });
    expect(profile?.regime_gains.terminal?.terminal_falling_q?.[0]).toEqual({
      form: "q_rational",
      q_floor_pa: 10,
      q_min_pa: 0,
      q_max_pa: 0,
    });
    expect(profile?.phases.boost_1?.frame.rate_axis_convention).toBe(
      "body_y_pitch_body_z_yaw",
    );
    expect(profile?.phases.boost_1?.frame.yaw_command_axis_convention).toBe(
      "canonical_frd_positive_yaw_right",
    );
    expect(profile?.phases.boost_1?.frame.angular_rate_reference).toBe(
      "launch_fixed_local",
    );
    expect(profile?.phases.boost_1?.frame.roll_attitude_reference).toBe(
      "launch_fixed_local",
    );
    expect(profile?.phases.boost_1?.frame.pitch_rate_feedback).toBe(
      "body_rate",
    );
    expect(profile?.actuator_model?.kind).toBe("first_order");
    expect(profile?.output_allocation?.fin_limit_deg).toBe(15);
    expect(gnc.draft.frgParams?.boost_velocity_trim?.reference_pitch_deg).toBe(
      0,
    );
    expect(gnc.draft.frgParams?.boost_velocity_trim?.pitch_ramp_s).toBe(5.5);
    expect(gnc.draft.frgParams?.boost_velocity_trim?.shaping_model).toBe(
      "simple_linear",
    );
    expect(
      w.find('[data-testid="frg-stage-midcourse-command-ramp"]').exists(),
    ).toBe(true);
    expect(
      gnc.draft.frgParams?.stage_machine?.midcourse_entry_command_ramp_s,
    ).toBe(0);
    expect(gnc.draft.frgParams?.boost_pitch_schedule_s).toBeUndefined();
    expect(w.find('[data-testid="frg-causal-profile-editor"]').exists()).toBe(
      true,
    );
    expect(
      w.find('[data-testid="frg-output-allocation-editor"]').exists(),
    ).toBe(true);

    await w.get('[data-testid="frg-launch-release-blend"]').setValue(true);
    expect(
      gnc.draft.frgParams?.control_profile?.launch_gate
        .blend_gains_from_neutral_on_release,
    ).toBe(true);

    await w
      .get('[data-testid="frg-vtrim-reference-pitch"]')
      .setValue("65.2252625");
    await w.get('[data-testid="frg-vtrim-ramp"]').setValue("0.5");
    await w.get('[data-testid="frg-vtrim-shaping"]').setValue("legacy_raj_v4");
    await w.get('[data-testid="frg-vtrim-guided"]').setValue(true);
    await w
      .get('[data-testid="frg-stage-midcourse-command-ramp"]')
      .setValue("2");
    expect(gnc.draft.frgParams?.boost_velocity_trim).toMatchObject({
      reference_pitch_deg: 65.2252625,
      pitch_ramp_s: 0.5,
      shaping_model: "legacy_raj_v4",
      guided_mode: true,
    });
    expect(
      gnc.draft.frgParams?.stage_machine?.midcourse_entry_command_ramp_s,
    ).toBe(2);
    expect(w.find('[data-testid="frg-stage-pressure-boundary"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-testid="frg-stage-actuator-boundary"]').exists()).toBe(
      true,
    );
    await w
      .get('[data-testid="frg-stage-pressure-boundary"]')
      .setValue("previous_scheduler_tick");
    await w
      .get('[data-testid="frg-stage-actuator-boundary"]')
      .setValue("previous_controller_tick");
    expect(gnc.draft.frgParams?.stage_machine).toMatchObject({
      pressure_sample_boundary: "previous_scheduler_tick",
      actuator_phase_boundary: "previous_controller_tick",
    });
  });

  it("authors the FRG actuator and output policy without touching primary fields", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();

    await w
      .get('[data-testid="frg-actuator-kind"]')
      .setValue("second_order_delay");
    await w.get('[data-testid="frg-output-channel-budget"]').setValue("24");
    await w.get('[data-testid="frg-output-fin-limit"]').setValue("25");

    const profile = gnc.draft.frgParams?.control_profile;
    expect(profile?.actuator_model?.kind).toBe("second_order_delay");
    expect(profile?.output_allocation?.channel_budget_deg).toBe(24);
    expect(profile?.output_allocation?.fin_limit_deg).toBe(25);
  });

  it("P4.11 — FRG lead rate filter reaches terminal profile A→B→A", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();

    const fieldToken = "frg_control_profile.phases.*.rate_filter.lead_*";
    expect(fieldToken).toBe("frg_control_profile.phases.*.rate_filter.lead_*");

    const readLead = () => {
      const filter =
        gnc.draft.frgParams?.control_profile?.phases.terminal?.rate_filter;
      return {
        kind: filter?.kind,
        lead_state_feedback: filter?.lead_state_feedback,
        lead_output_prev: filter?.lead_output_prev,
        lead_output_raw: filter?.lead_output_raw,
      };
    };

    const observedLeadFilters: ReturnType<typeof readLead>[] = [];
    observedLeadFilters.push(readLead());

    const terminalRateFilterKind = w
      .findAll('select[data-phase="terminal"]')
      .find((select) =>
        select.find('option[value="lead_second_order"]').exists(),
      );
    expect(terminalRateFilterKind).toBeTruthy();
    await terminalRateFilterKind!.setValue("lead_second_order");
    await w
      .get(
        '[data-testid="frg-rate-filter-lead_state_feedback"][data-phase="terminal"]',
      )
      .setValue("0.5864");
    await w
      .get(
        '[data-testid="frg-rate-filter-lead_output_prev"][data-phase="terminal"]',
      )
      .setValue("-0.17969");
    await w
      .get(
        '[data-testid="frg-rate-filter-lead_output_raw"][data-phase="terminal"]',
      )
      .setValue("1.22");
    observedLeadFilters.push(readLead());

    await w
      .get(
        '[data-testid="frg-rate-filter-lead_state_feedback"][data-phase="terminal"]',
      )
      .setValue("0");
    await w
      .get(
        '[data-testid="frg-rate-filter-lead_output_prev"][data-phase="terminal"]',
      )
      .setValue("0");
    await w
      .get(
        '[data-testid="frg-rate-filter-lead_output_raw"][data-phase="terminal"]',
      )
      .setValue("1");
    observedLeadFilters.push(readLead());

    expect(observedLeadFilters).toEqual([
      {
        kind: "passthrough",
        lead_state_feedback: 0,
        lead_output_prev: 0,
        lead_output_raw: 1,
      },
      {
        kind: "lead_second_order",
        lead_state_feedback: 0.5864,
        lead_output_prev: -0.17969,
        lead_output_raw: 1.22,
      },
      {
        kind: "lead_second_order",
        lead_state_feedback: 0,
        lead_output_prev: 0,
        lead_output_raw: 1,
      },
    ]);
  });

  it("authors the explicit legacy replay convention without changing other axes", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();

    const legacyFrame =
      gnc.draft.frgParams?.control_profile?.phases.boost_1?.frame;
    expect(legacyFrame).toBeDefined();
    delete (legacyFrame as { roll_attitude_reference?: unknown })
      .roll_attitude_reference;

    await w
      .get('.frg-edit-phase[data-phase="boost_1"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();
    const select = w.get(
      '[data-testid="frg-rate-axis-convention"][data-phase="boost_1"]',
    );
    await select.setValue("legacy_wz_pitch_wy_yaw");

    expect(
      gnc.draft.frgParams?.control_profile?.phases.boost_1?.frame
        .rate_axis_convention,
    ).toBe("legacy_wz_pitch_wy_yaw");
    expect(
      gnc.draft.frgParams?.control_profile?.phases.boost_1?.frame
        .rotate_rates_by_bank,
    ).toBe(false);
  });

  it("authors the inner-rate integrator pitch and yaw axes independently", async () => {
    // v4 gates the two inner-rate loops with DIFFERENT conditions: the yaw
    // loop runs in boost (PILOT.CPP:929) while the pitch loop is terminal-only
    // (PILOT.CPP:1016, zeroed for s_s 3 and 5). A single `enabled` flag cannot
    // express that, so the operator needs a per-axis control -- and this is
    // the assertion that keeps the control from being dropped again
    // (Rule #47 / #49 / #59).
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();
    await w
      .get('.frg-edit-phase[data-phase="boost_1"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();

    // The per-axis gates only exist once the integrator itself is on.
    await w
      .get('[data-testid="frg-inner-rate-enabled"][data-phase="boost_1"]')
      .setValue(true);
    await flushPromises();

    const pitch = w.get(
      '[data-testid="frg-inner-rate-pitch-enabled"][data-phase="boost_1"]',
    );
    // `get` already throws when absent, so reaching here proves the yaw
    // control is rendered; assert its STATE rather than its existence.
    const yaw = w.get(
      '[data-testid="frg-inner-rate-yaw-enabled"][data-phase="boost_1"]',
    );
    expect((yaw.element as HTMLInputElement).checked).toBe(true);
    await pitch.setValue(false);

    const inner =
      gnc.draft.frgParams?.control_profile?.phases.boost_1
        ?.inner_rate_integrator;
    expect(inner?.pitch_enabled).toBe(false);
    // Turning the pitch axis off must NOT take the yaw axis with it: that
    // coupling is the defect this control exists to remove.
    expect(inner?.yaw_enabled).not.toBe(false);
    expect((yaw.element as HTMLInputElement).checked).toBe(true);
  });

  it("authors the legacy yaw-law frame on the phase frame page only", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();

    await w
      .get('.frg-edit-phase[data-phase="boost_1"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();
    const select = w.get(
      '[data-testid="frg-yaw-command-axis-convention"][data-phase="boost_1"]',
    );
    await select.setValue("legacy_fur_positive_yaw_left");

    expect(
      gnc.draft.frgParams?.control_profile?.phases.boost_1?.frame
        .yaw_command_axis_convention,
    ).toBe("legacy_fur_positive_yaw_left");
    expect(
      gnc.draft.frgParams?.control_profile?.phases.boost_1?.accel_feedback.gain,
    ).toBe(0);
    expect(
      gnc.draft.frgParams?.control_profile?.phases.terminal?.frame
        .yaw_command_axis_convention,
    ).toBe("canonical_frd_positive_yaw_right");
  });

  it("authors acceleration-feedback boundary timing per reserve phase", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();

    await w
      .get('.frg-edit-phase[data-phase="boost_1"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();
    await w
      .get(
        '[data-testid="frg-accel-feedback-output-semantics"][data-phase="boost_1"]',
      )
      .setValue("latched_previous_plant_boundary");

    expect(
      gnc.draft.frgParams?.control_profile?.phases.boost_1?.accel_feedback
        .output_semantics,
    ).toBe("latched_previous_plant_boundary");
    expect(
      gnc.draft.frgParams?.control_profile?.phases.terminal?.accel_feedback
        .output_semantics,
    ).toBe("current_boundary");
    expect(w.text()).toContain("plant[n−1] → latched sensor[n]");
  });

  it("authors the specific-force gravity divisor per reserve phase", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();

    await w
      .get('.frg-edit-phase[data-phase="boost_1"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();
    await w
      .get(
        '[data-testid="frg-accel-normalization-gravity"][data-phase="boost_1"]',
      )
      .setValue("9.81");

    expect(
      gnc.draft.frgParams?.control_profile?.phases.boost_1?.accel_feedback
        .normalization_gravity_mps2,
    ).toBe(9.81);
    expect(
      gnc.draft.frgParams?.control_profile?.phases.terminal?.accel_feedback
        .normalization_gravity_mps2,
    ).toBe(9.80665);
  });

  it("authors gravity-compensated alpha-dot pitch feedback per phase", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();

    await w
      .get('.frg-edit-phase[data-phase="descent_low_q"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();
    const select = w.get(
      '[data-testid="frg-pitch-rate-feedback"][data-phase="descent_low_q"]',
    );
    await select.setValue("alpha_dot_gravity_compensated");

    expect(
      gnc.draft.frgParams?.control_profile?.phases.descent_low_q?.frame
        .pitch_rate_feedback,
    ).toBe("alpha_dot_gravity_compensated");
    expect(
      gnc.draft.frgParams?.control_profile?.phases.boost_1?.frame
        .pitch_rate_feedback,
    ).toBe("body_rate");
  });

  it("authors an inertial body-rate reference on only the selected reserve phase", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();

    await w
      .get('.frg-edit-phase[data-phase="boost_1"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();
    await w
      .get('[data-testid="frg-angular-rate-reference"][data-phase="boost_1"]')
      .setValue("body_relative_inertial");

    expect(
      gnc.draft.frgParams?.control_profile?.phases.boost_1?.frame
        .angular_rate_reference,
    ).toBe("body_relative_inertial");
    expect(
      gnc.draft.frgParams?.control_profile?.phases.terminal?.frame
        .angular_rate_reference,
    ).toBe("launch_fixed_local");
  });

  it("renders the local roll-angle default and authors launch-inertial on only the selected reserve phase", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();

    await w
      .get('.frg-edit-phase[data-phase="boost_1"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();
    const select = w.get(
      '[data-testid="frg-roll-attitude-reference"][data-phase="boost_1"]',
    );
    expect((select.element as HTMLSelectElement).value).toBe(
      "launch_fixed_local",
    );

    const frameBeforeUpdate =
      gnc.draft.frgParams?.control_profile?.phases.boost_1?.frame;
    await select.setValue("launch_inertial");

    expect(
      gnc.draft.frgParams?.control_profile?.phases.boost_1?.frame,
    ).not.toBe(frameBeforeUpdate);
    expect(
      gnc.draft.frgParams?.control_profile?.phases.boost_1?.frame
        .roll_attitude_reference,
    ).toBe("launch_inertial");
    expect(
      gnc.draft.frgParams?.control_profile?.phases.terminal?.frame
        .roll_attitude_reference,
    ).toBe("launch_fixed_local");
  });

  it("authors a terminal q-regime page and a Mach-altitude gain table", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();

    const terminalRising = w.get('[data-regime="terminal_rising_q"]');
    await terminalRising.get("button.frg-sched__action").trigger("click");
    await flushPromises();
    const tableButton = w
      .get('[data-regime="terminal_rising_q"]')
      .findAll("button.frg-sched__action")
      .find((button) => button.text().includes("2D table"));
    expect(tableButton).toBeDefined();
    await tableButton!.trigger("click");

    const band =
      gnc.draft.frgParams?.control_profile?.regime_gains.terminal
        ?.terminal_rising_q?.[0];
    expect(band?.form).toBe("q_rational");
    expect(band?.gain_surfaces?.k_att?.mach_axis).toEqual([0, 1]);
    expect(band?.gain_surfaces?.k_att?.values).toHaveLength(4);
    expect(band?.gain_surfaces?.k_att?.output_scale).toBe(1);
    expect(
      (
        w.get(
          "[data-testid='frg-gain-rational-num-terminal-terminal_rising_q-0-k_att']",
        ).element as HTMLInputElement
      ).disabled,
    ).toBe(true);
    expect(
      w
        .get(
          "[data-testid='frg-gain-surface-authority-terminal-terminal_rising_q-0-k_att']",
        )
        .text(),
    ).toContain("2D table is the runtime source");

    const scale = w.get(
      "[data-testid='frg-gain-surface-scale-terminal-terminal_rising_q-0-k_att']",
    );
    await scale.setValue("1.15");
    expect(
      gnc.draft.frgParams?.control_profile?.regime_gains.terminal
        ?.terminal_rising_q?.[0]?.gain_surfaces?.k_att?.output_scale,
    ).toBe(1.15);
  });

  it("makes every draft control physically read-only when the artifact is locked", async () => {
    const { gnc, w } = mountFused(true);
    gnc.update({
      frgParams: {
        control_profile: structuredClone(COMPLETE_CATALOG.frg_control_profile),
        terminal: structuredClone(COMPLETE_CATALOG.frg_terminal_guidance),
        saturation: structuredClone(COMPLETE_CATALOG.frg_saturation),
      } as never,
    });
    await flushPromises();

    const fieldset = w.get('[data-testid="frg-draft-editor-fieldset"]');
    expect((fieldset.element as HTMLFieldSetElement).disabled).toBe(true);
    expect(w.get('[data-testid="frg-draft-signed-lock"]').text()).toContain(
      "immutable",
    );
    const lockedInput = fieldset.get("input");
    expect(lockedInput.element.matches(":disabled")).toBe(true);
  });

  it("authors and clears a per-channel post-evaluation gain limit", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();
    await w
      .get('.frg-edit-phase[data-phase="descent_low_q"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();

    const input = w.get(
      '[data-testid="frg-gain-limit-descent_low_q-nominal-0-k_rate"]',
    );
    await input.setValue("20");
    expect(
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0]?.gain_max_abs?.k_rate,
    ).toBe(20);

    await input.setValue("");
    expect(
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0]?.gain_max_abs,
    ).toBeUndefined();
  });

  it("authors and clears a selective per-channel transition entry gain", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();
    await w
      .get('.frg-edit-phase[data-phase="descent_low_q"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();

    const input = w.get(
      '[data-testid="frg-transition-from-descent_low_q-nominal-0-k_rate"]',
    );
    await input.setValue("0.014376824876317343");
    expect(
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0]?.transition_from_explicit?.k_rate,
    ).toBeCloseTo(0.014376824876317343, 15);

    await input.setValue("");
    expect(
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0]?.transition_from_explicit,
    ).toBeUndefined();
  });

  it("authors a regime-entry gain latch and atomically replaces a ramp seed", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();
    await w
      .get('.frg-edit-phase[data-phase="descent_low_q"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();

    const transition = w.get(
      '[data-testid="frg-transition-from-descent_low_q-nominal-0-k_rate"]',
    );
    await transition.setValue("0.25");
    const latch = w.get(
      '[data-testid="frg-entry-latched-scale-descent_low_q-nominal-0-k_rate"]',
    );
    await latch.setValue("2.999945685");
    const band =
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0];
    expect(band?.regime_entry_latched_scale?.k_rate).toBeCloseTo(
      2.999945685,
      12,
    );
    expect(band?.transition_from_explicit).toBeUndefined();

    await latch.setValue("");
    expect(
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0]?.regime_entry_latched_scale,
    ).toBeUndefined();
  });

  it("authors a partial channel ramp and atomically replaces a latch", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();
    await w
      .get('.frg-edit-phase[data-phase="descent_low_q"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();

    const latch = w.get(
      '[data-testid="frg-entry-latched-scale-descent_low_q-nominal-0-k_rate"]',
    );
    await latch.setValue("2");
    const fraction = w.get(
      '[data-testid="frg-transition-max-fraction-descent_low_q-nominal-0-k_rate"]',
    );
    await fraction.setValue("0.08");
    const band =
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0];
    expect(band?.transition_blend_max_fraction?.k_rate).toBe(0.08);
    expect(band?.regime_entry_latched_scale).toBeUndefined();

    await fraction.setValue("");
    expect(
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0]?.transition_blend_max_fraction,
    ).toBeUndefined();
  });

  it("authors the causal transition clock on the selected regime band", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();
    await w
      .get('.frg-edit-phase[data-phase="descent_low_q"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();

    await w
      .get('[data-testid="frg-transition-time-origin-descent_low_q-nominal-0"]')
      .setValue("previous_sample_boundary");
    expect(
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0]?.transition_time_origin,
    ).toBe("previous_sample_boundary");
  });

  it("authors a preceding-edge transition source with an explicit scale", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();
    await w
      .get('.frg-edit-phase[data-phase="descent_low_q"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();

    const explicit = w.get(
      '[data-testid="frg-transition-from-descent_low_q-nominal-0-k_rate"]',
    );
    await explicit.setValue("0.25");
    const source = w.get(
      '[data-testid="frg-transition-prior-edge-source-descent_low_q-nominal-0-k_rate"]',
    );
    await source.setValue("k_rate");
    const scale = w.get(
      '[data-testid="frg-transition-prior-edge-scale-descent_low_q-nominal-0-k_rate"]',
    );
    await scale.setValue("0.156");

    const band =
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0];
    expect(band?.transition_from_previous_edge_source?.k_rate).toEqual({
      source_channel: "k_rate",
      scale: 0.156,
    });
    expect(band?.transition_from_explicit).toBeUndefined();

    await source.setValue("");
    expect(
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0]?.transition_from_previous_edge_source,
    ).toBeUndefined();
  });

  it("authors a cross-channel regime-entry latch with an explicit scale", async () => {
    const { gnc, w } = mountFused();
    await flushPromises();
    await w.get('[data-testid="frg-sched-init"]').trigger("click");
    await flushPromises();
    await w
      .get('.frg-edit-phase[data-phase="descent_low_q"] .frg-edit-phase__head')
      .trigger("click");
    await flushPromises();

    const source = w.get(
      '[data-testid="frg-entry-latched-source-descent_low_q-nominal-0-k_inner_pitch"]',
    );
    await source.setValue("k_att");
    const scale = w.get(
      '[data-testid="frg-entry-latched-source-scale-descent_low_q-nominal-0-k_inner_pitch"]',
    );
    await scale.setValue("0.0774");
    expect(
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0]?.regime_entry_latched_from?.k_inner_pitch,
    ).toEqual({ source_channel: "k_att", scale: 0.0774 });

    await source.setValue("");
    expect(
      gnc.draft.frgParams?.control_profile?.regime_gains.descent_low_q
        ?.nominal?.[0]?.regime_entry_latched_from,
    ).toBeUndefined();
  });
});
