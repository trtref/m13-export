// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncGuidanceCard.spec.ts
//
// J-GNC-FP §6.1 — the Guidance card's ONLY authoring surface is the guidance
// PROGRAM (the legacy boost/coast/terminal per-phase pickers are removed). The
// advanced family reveals + pnGain essential + header summary all derive from
// the program's segment law ids.

import { flushPromises, mount } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { ref as _vueRef } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

import GncGuidanceCard from "../GncGuidanceCard.vue";
import { useGncStore } from "@/stores/useGncStore";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useVehicleStore } from "@/stores/useVehicleStore";

const referenceApiMocks = vi.hoisted(() => ({
  fetchGeneratedReference: vi.fn(),
}));

vi.mock("@/api/referenceTrajectory", () => ({
  fetchGeneratedReferenceTrajectory: referenceApiMocks.fetchGeneratedReference,
}));

vi.mock("@/composables/useAlgorithmRegistry", async () => {
  const actual = await vi.importActual<
    typeof import("@/composables/useAlgorithmRegistry")
  >("@/composables/useAlgorithmRegistry");
  return {
    ...actual,
    useAlgorithmRegistry: () => ({
      algorithms: {
        get value() {
          return [
            // `applicable_phases` = wizard-bucket {boost,coast,terminal}
            // (GUIDANCE_PHASE_COMPAT); `design_phases` = design-regime
            // {boost,midcourse,terminal} (LAW_APPLICABLE_PHASES) — the field the
            // misapplied-guidance advisory consumes. Both mirror the real endpoint.
            {
              id: "passthrough",
              display_name: "Passthrough",
              availability: "available",
              applicable_phases: ["boost", "coast", "terminal"],
              design_phases: ["boost", "midcourse", "terminal"],
              guidance_default_output_domains: [],
              guidance_default_output_composition: "none",
            },
            {
              id: "ballistic",
              display_name: "Ballistic",
              availability: "available",
              applicable_phases: [],
              design_phases: ["boost", "midcourse", "terminal"],
            },
            {
              id: "pitch-program",
              display_name: "Pitch program",
              availability: "available",
              applicable_phases: ["boost"],
              design_phases: ["boost"],
            },
            {
              id: "boost-alt-hold",
              display_name: "Boost altitude hold",
              availability: "available",
              applicable_phases: ["boost"],
              design_phases: ["boost"],
              guidance_default_output_domains: [
                "acceleration_ned",
                "attitude_quaternion",
                "altitude_setpoint",
              ],
              guidance_default_output_composition: "alternatives",
            },
            {
              id: "waypoint-3d",
              display_name: "Waypoint 3D",
              availability: "available",
              applicable_phases: ["coast", "terminal"],
              design_phases: ["boost", "midcourse"],
            },
            {
              id: "glide",
              display_name: "Glide",
              availability: "available",
              applicable_phases: [],
              design_phases: ["midcourse", "terminal"],
            },
            {
              id: "cruise",
              display_name: "Cruise",
              availability: "available",
              applicable_phases: [],
              design_phases: ["midcourse"],
            },
            {
              id: "pn",
              display_name: "PN",
              availability: "available",
              applicable_phases: ["terminal"],
              design_phases: ["midcourse", "terminal"],
              guidance_default_output_domains: ["acceleration_ned"],
              guidance_default_output_composition: "single",
            },
            {
              id: "apn",
              display_name: "APN",
              availability: "available",
              applicable_phases: ["terminal"],
              design_phases: ["midcourse", "terminal"],
              guidance_default_output_domains: ["acceleration_ned"],
              guidance_default_output_composition: "single",
            },
            {
              id: "pn-biased",
              display_name: "Biased PN",
              availability: "available",
              applicable_phases: ["boost", "coast", "terminal"],
              design_phases: ["boost", "midcourse", "terminal"],
              guidance_default_output_domains: [
                "acceleration_ned",
                "attitude_quaternion",
              ],
              guidance_default_output_composition: "alternatives",
              guidance_reference_epoch: "segment_entry",
              guidance_preactivation_policy: "none",
              guidance_reset_policy: "segment_entry",
            },
            {
              id: "optimal-pn",
              display_name: "Optimal PN",
              availability: "available",
              applicable_phases: ["terminal"],
              design_phases: ["terminal"],
            },
            {
              id: "pure-pursuit",
              display_name: "Pure pursuit",
              availability: "available",
              applicable_phases: ["coast", "terminal"],
              design_phases: ["midcourse", "terminal"],
            },
            {
              id: "lead-collision",
              display_name: "Lead collision",
              availability: "available",
              applicable_phases: ["coast", "terminal"],
              design_phases: ["midcourse", "terminal"],
            },
            {
              id: "clos",
              display_name: "CLOS",
              availability: "available",
              applicable_phases: ["coast", "terminal"],
              design_phases: ["midcourse", "terminal"],
            },
            {
              id: "igc",
              display_name: "IGC",
              availability: "available",
              applicable_phases: ["terminal"],
              design_phases: ["terminal"],
            },
            {
              id: "bang-bang",
              display_name: "Bang-bang",
              availability: "available",
              applicable_phases: ["coast", "terminal"],
              design_phases: ["terminal"],
            },
            {
              id: "sliding-mode-guidance",
              display_name: "Sliding mode",
              availability: "available",
              applicable_phases: ["terminal"],
              design_phases: ["midcourse", "terminal"],
            },
            {
              id: "impact-angle",
              display_name: "Impact angle",
              availability: "available",
              applicable_phases: ["terminal"],
              design_phases: ["terminal"],
            },
          ];
        },
      },
      boardIncompatibilityReason: () => null,
      actuatorIncompatibilityReason: () => null,
      // J-LGB — launcher↔guidance compatibility (default: compatible in tests).
      launcherIncompatibilityReason: () => null,
    }),
  };
});

const _isAirBreathingRef = _vueRef<boolean>(false);
vi.mock("@/composables/useIsAirBreathing", () => ({
  useIsAirBreathing: () => _isAirBreathingRef,
}));

vi.mock("@/composables/usePnSaturationHint", () => ({
  usePnSaturationHint: () => ({
    result: { value: { miss_class: "high" as const } },
    loading: { value: false },
    error: { value: null },
    refresh: () => Promise.resolve(),
  }),
}));

beforeEach(() => {
  if (typeof localStorage !== "undefined") localStorage.clear();
  setActivePinia(createPinia());
  _isAirBreathingRef.value = false;
  referenceApiMocks.fetchGeneratedReference.mockReset();
});

function seedLaws(
  gnc: ReturnType<typeof useGncStore>,
  ids: readonly string[],
): void {
  const program = ids.map((lawId, i) => ({
    lawId: lawId as never,
    guard: (i === ids.length - 1 ? "manual" : "burnout") as never,
    guardValue: null,
  }));
  gnc.update({ guidance: { program, pnGain: 4 } as never });
}

describe("GncGuidanceCard — guidance program is the only authoring surface (J-GNC-FP §6.1)", () => {
  it("renders the guidance-program section and NOT the legacy per-phase pickers", () => {
    const w = mount(GncGuidanceCard);
    expect(w.find('[data-state="guidance-program"]').exists()).toBe(true);
    expect(w.find('[data-state="guidance-program-open"]').exists()).toBe(true);
    expect(w.find('[data-state="per-phase-pickers"]').exists()).toBe(false);
    expect(w.find('[data-phase="boost"]').exists()).toBe(false);
  });

  it("keeps the professional card split into Program / Tuning / Diagnostics tabs", async () => {
    const w = mount(GncGuidanceCard);
    expect(w.find('[data-section="guidance-tabs"]').exists()).toBe(true);
    expect(w.find('[data-tab-panel="program"]').exists()).toBe(true);

    await w.find('[data-tab="tuning"]').trigger("click");
    expect(w.find('[data-tab-panel="tuning"]').exists()).toBe(true);
    expect(w.find('[data-state="advanced-open"]').exists()).toBe(true);

    await w.find('[data-tab="diagnostics"]').trigger("click");
    expect(w.find('[data-tab-panel="diagnostics"]').exists()).toBe(true);
  });

  it("keeps catalog guidance inspectable while read-only blocks authoring", async () => {
    const gnc = useGncStore();
    gnc.update({
      guidance: {
        pnGain: 4,
        accelCmdMax: 200,
        losRateFilterCutoffHz: 5,
        program: [
          {
            lawId: "ballistic" as never,
            guard: "time_since_start" as never,
            guardValue: 10,
          },
          {
            lawId: "pn" as never,
            guard: "immediate" as never,
            guardValue: null,
          },
        ],
      } as never,
    });
    const before = JSON.parse(JSON.stringify(gnc.draft.guidance));

    const w = mount(GncGuidanceCard, { props: { readOnly: true } });
    const programSurface = w.get('[data-readonly-surface="guidance-program"]');
    expect((programSurface.element as HTMLFieldSetElement).disabled).toBe(true);
    expect(w.get('[data-rule88-source="guidance-program"]').text()).toContain(
      "recommended_gnc.guidance.program",
    );
    expect(
      w
        .get('[data-rule88-source="guidance-program"]')
        .attributes("data-source"),
    ).toBe("catalog.recommended_gnc.guidance.program");
    expect(w.get('[data-state="phase-summary"]').text()).toContain("Ballistic");
    expect(w.get('[data-state="phase-summary"]').text()).toContain("PN");
    expect(
      w
        .get('[data-rule88-source="guidance-pn-gain"]')
        .attributes("data-source"),
    ).toBe("catalog.recommended_gnc.guidance_tuning.pn_gain");

    await w.find('[data-action="add-segment"]').trigger("click");
    await w.find('[data-segment-value="0"]').setValue("20");
    await w.find('[data-segment-law="1"]').setValue("apn");
    await w.find('[data-field="pn-gain"]').setValue("5.5");
    expect(gnc.draft.guidance).toEqual(before);

    await w.find('[data-tab="tuning"]').trigger("click");
    expect(w.find('[data-tab-panel="tuning"]').exists()).toBe(true);
    expect(
      (
        w.get('[data-readonly-surface="guidance-tuning"]')
          .element as HTMLFieldSetElement
      ).disabled,
    ).toBe(true);
    expect(w.get('[data-rule88-source="guidance-tuning"]').text()).toContain(
      "recommended_gnc.guidance_tuning",
    );
    expect(
      w.get('[data-rule88-source="guidance-tuning"]').attributes("data-source"),
    ).toBe("catalog.recommended_gnc.guidance_tuning");
    await w.find('[data-tab="diagnostics"]').trigger("click");
    expect(w.find('[data-tab-panel="diagnostics"]').exists()).toBe(true);
  });

  it("adds + removes program segments through the store", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="add-segment"]').trigger("click");
    expect(gnc.draft.guidance?.program?.length).toBe(1);
    const lawSelect = w.find('[data-segment-law="0"]');
    expect(lawSelect.exists()).toBe(true);
    const values = lawSelect
      .findAll("option")
      .map((o) => o.attributes("value"));
    expect(values).toContain("pn");
    expect(values).toContain("pitch-program");
    await w.find('[data-action="remove-segment"]').trigger("click");
    expect(gnc.draft.guidance?.program?.length).toBe(0);
  });

  it("turns a former terminal pitch-program into a burnout transition", async () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["pitch-program"]);
    const w = mount(GncGuidanceCard);

    await w.find('[data-action="add-segment"]').trigger("click");

    expect(gnc.draft.guidance?.program).toHaveLength(2);
    expect(gnc.draft.guidance?.program?.[0]).toMatchObject({
      lawId: "pitch-program",
      guard: "burnout",
      guardValue: null,
    });
    expect(gnc.draft.guidance?.program?.[1].guard).toBe("immediate");
  });

  it("turns a non-pitch terminal segment into a valid zero-time transition", async () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["ballistic"]);
    const w = mount(GncGuidanceCard);

    await w.find('[data-action="add-segment"]').trigger("click");

    expect(gnc.draft.guidance?.program?.[0]).toMatchObject({
      lawId: "ballistic",
      guard: "time_since_start",
      guardValue: 0,
    });
  });

  it("seeds zero when selecting a threshold guard from a terminal guard", async () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["ballistic", "pn"]);
    const w = mount(GncGuidanceCard);

    await w.find('[data-segment-guard="0"]').setValue("time_since_start");

    expect(gnc.draft.guidance?.program?.[0].guardValue).toBe(0);
  });

  it("marks a terminal sentinel in a middle segment as invalid", () => {
    const gnc = useGncStore();
    gnc.update({
      guidance: {
        pnGain: 4,
        program: [
          {
            lawId: "pitch-program" as never,
            guard: "immediate" as never,
            guardValue: null,
          },
          { lawId: "pn" as never, guard: "manual" as never, guardValue: null },
        ],
      },
    });
    const w = mount(GncGuidanceCard);
    expect(w.find('[data-state="program-middle-guard-warning"]').exists()).toBe(
      true,
    );
  });

  it("setting a segment law writes through to the program", async () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["passthrough"]);
    const w = mount(GncGuidanceCard);
    await w.find('[data-segment-law="0"]').setValue("pn");
    expect(gnc.draft.guidance?.program?.[0].lawId).toBe("pn");
  });
});

describe("GncGuidanceCard — handoff contract parity", () => {
  function crossfadeOption(w: ReturnType<typeof mount>) {
    return w.find('[data-segment-handoff="1"] option[value="crossfade"]');
  }

  it("disables crossfade for boost-alt-hold → pn-biased exactly as /api/runs does", () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["boost-alt-hold", "pn-biased"]);
    const w = mount(GncGuidanceCard);

    expect(crossfadeOption(w).attributes("disabled")).toBeDefined();
  });

  it("keeps crossfade available for identical single-domain PN → APN", () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["pn", "apn"]);
    const w = mount(GncGuidanceCard);

    expect(crossfadeOption(w).attributes("disabled")).toBeUndefined();
  });

  it("fails closed when either law has no output-contract metadata", () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["ballistic", "pn"]);
    const w = mount(GncGuidanceCard);

    expect(crossfadeOption(w).attributes("disabled")).toBeDefined();
  });
});

describe("GncGuidanceCard — pnGain essential (PN-family broadcast)", () => {
  it("hides the pnGain slider when no program segment uses a PN-family law", () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["pure-pursuit"]);
    const w = mount(GncGuidanceCard);
    expect(w.find('[data-field="pn-gain"]').exists()).toBe(false);
  });

  it.each(["pn", "apn", "optimal-pn", "pn-biased"])(
    "shows the pnGain slider when a segment uses PN-family law %s",
    (law) => {
      const gnc = useGncStore();
      seedLaws(gnc, [law]);
      const w = mount(GncGuidanceCard);
      expect(w.find('[data-field="pn-gain"]').exists()).toBe(true);
      expect(
        (w.find('[data-field="pn-gain"]').element as HTMLInputElement).value,
      ).toBe("4");
    },
  );

  it("typing into the pnGain slider writes through to gnc.draft.guidance.pnGain", async () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["apn"]);
    const w = mount(GncGuidanceCard);
    await w.find('[data-field="pn-gain"]').setValue("5.5");
    expect(gnc.draft.guidance?.pnGain).toBe(5.5);
  });

  it("keeps visible N'=2 in the draft so run preflight can reject those exact bytes", async () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["pn-biased"]);
    const w = mount(GncGuidanceCard);

    await w.find('[data-field="pn-gain"]').setValue("2");

    expect(gnc.draft.guidance?.pnGain).toBe(2);
    expect(w.find('[data-field="pn-gain"]').attributes("aria-invalid")).toBe(
      "true",
    );
    expect(w.find('[data-state="pn-gain-error"]').text()).toContain(
      "greater than 2",
    );
  });

  it("disables lifecycle values that contradict the PN-biased executable contract", () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["pn-biased"]);
    const w = mount(GncGuidanceCard);
    expect(
      w
        .get('[data-segment-reference-epoch="0"] option[value="mission_start"]')
        .attributes("disabled"),
    ).toBeDefined();
    expect(
      w
        .get(
          '[data-segment-preactivation="0"] option[value="full_state_evolution"]',
        )
        .attributes("disabled"),
    ).toBeDefined();
    expect(
      w
        .get('[data-segment-reset-policy="0"] option[value="mission_start"]')
        .attributes("disabled"),
    ).toBeDefined();
  });

  it("retains and rejects a negative time guard instead of silently replacing it", async () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["ballistic", "pn"]);
    const w = mount(GncGuidanceCard);
    await w.get('[data-segment-guard="0"]').setValue("time_since_start");
    await w.get('[data-segment-value="0"]').setValue("-1");

    expect(gnc.draft.guidance?.program?.[0]?.guardValue).toBe(-1);
    expect(w.get('[data-segment-value="0"]').attributes("aria-invalid")).toBe(
      "true",
    );
    expect(w.get('[data-segment-value-error="0"]').text()).toContain(
      "cannot be negative",
    );
  });

  it("marks a no-command segment as an intentional coast, not active steering", () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["passthrough"]);
    const w = mount(GncGuidanceCard);
    expect(w.get('[data-segment-no-command-authority="0"]').text()).toContain(
      "no controller-facing command",
    );
  });

  it("persists a cleared expert override as null so the C++ default is restored", async () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["pn-biased"]);
    const w = mount(GncGuidanceCard);
    await w.get('[data-tab="tuning"]').trigger("click");
    const input = w.get('[data-field="pn-biased-att-bias-limit"]');

    await input.setValue("0.5");
    expect(gnc.draft.guidance?.pnBiasedAttBiasLimitRad).toBe(0.5);
    await input.setValue("");

    expect(gnc.draft.guidance?.pnBiasedAttBiasLimitRad).toBeNull();
    expect((input.element as HTMLInputElement).value).toBe("");
  });

  it("commits the first valid value above the exclusive bound", async () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["pn-biased"]);
    const w = mount(GncGuidanceCard);

    await w.find('[data-field="pn-gain"]').setValue("2.01");

    expect(gnc.draft.guidance?.pnGain).toBe(2.01);
    expect(w.find('[data-state="pn-gain-error"]').exists()).toBe(false);
  });
});

describe("GncGuidanceCard — summary label (Rule #36 honest)", () => {
  it("reflects the program's law sequence in the header summary", () => {
    const gnc = useGncStore();
    seedLaws(gnc, ["pitch-program", "pn"]);
    const w = mount(GncGuidanceCard);
    const summary = w.find('[data-state="phase-summary"]').text();
    expect(summary).toContain("Pitch program");
    expect(summary).toContain("PN");
  });

  it('renders "—" when no program is authored (Rule #36 honest empty)', () => {
    const w = mount(GncGuidanceCard);
    expect(w.find('[data-state="phase-summary"]').text()).toBe("—");
  });
});

describe("GncGuidanceCard — advanced + active", () => {
  it("advanced toggle surfaces the universal knobs in-card (accel cap + LOS filter)", async () => {
    const w = mount(GncGuidanceCard);
    expect(w.find('[data-state="advanced-open"]').exists()).toBe(false);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-state="advanced-open"]').exists()).toBe(true);
    expect(w.find('[data-state="advanced-open"]').text()).not.toContain(
      "Page 3.3",
    );
    expect(w.find('[data-field="accel-cmd-max"]').exists()).toBe(true);
    expect(w.find('[data-field="los-rate-filter-cutoff-hz"]').exists()).toBe(
      true,
    );
  });

  it("per-family knobs surface only when the matching law is in the program", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-advanced-group="cruise"]').exists()).toBe(false);
    expect(w.find('[data-advanced-group="glide"]').exists()).toBe(false);
    expect(w.find('[data-advanced-group="optimal-pn"]').exists()).toBe(false);
    seedLaws(gnc, ["cruise"]);
    await w.vm.$nextTick();
    expect(w.find('[data-advanced-group="cruise"]').exists()).toBe(true);
    expect(w.find('[data-field="cruise-altitude-m"]').exists()).toBe(true);
    expect(w.find('[data-field="sea-skim-altitude-m"]').exists()).toBe(true);
    seedLaws(gnc, ["cruise", "glide"]);
    await w.vm.$nextTick();
    expect(w.find('[data-advanced-group="glide"]').exists()).toBe(true);
    expect(w.find('[data-field="lift-drag-ratio"]').exists()).toBe(true);
    seedLaws(gnc, ["optimal-pn"]);
    await w.vm.$nextTick();
    expect(w.find('[data-advanced-group="optimal-pn"]').exists()).toBe(true);
    expect(w.find('[data-field="optimal-pn-n-prime"]').exists()).toBe(true);
  });

  it("active prop paints the cyan left-edge accent", () => {
    const w = mount(GncGuidanceCard, { props: { active: true } });
    expect(w.find('[data-active-edge="true"]').exists()).toBe(true);
  });

  it("bang-bang family surfaces 3 knobs only when bang-bang is in the program", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-advanced-group="bang-bang"]').exists()).toBe(false);
    seedLaws(gnc, ["bang-bang"]);
    await w.vm.$nextTick();
    expect(w.find('[data-advanced-group="bang-bang"]').exists()).toBe(true);
    expect(w.find('[data-field="bang-bang-lambda"]').exists()).toBe(true);
    expect(w.find('[data-field="bang-bang-u-max"]').exists()).toBe(true);
    expect(w.find('[data-field="bang-bang-epsilon"]').exists()).toBe(true);
  });

  it("CLOS family surfaces Kp + Kd only when CLOS is in the program", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-advanced-group="clos"]').exists()).toBe(false);
    seedLaws(gnc, ["clos"]);
    await w.vm.$nextTick();
    expect(w.find('[data-field="clos-kp"]').exists()).toBe(true);
    expect(w.find('[data-field="clos-kd"]').exists()).toBe(true);
  });

  it("IGC family surfaces N + max only when IGC is in the program", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-advanced-group="igc"]').exists()).toBe(false);
    seedLaws(gnc, ["igc"]);
    await w.vm.$nextTick();
    expect(w.find('[data-field="igc-n"]').exists()).toBe(true);
    expect(w.find('[data-field="igc-angular-accel-max"]').exists()).toBe(true);
  });

  it("impact-angle family surfaces N1 + N2 + gamma only when impact-angle is in the program", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-advanced-group="impact-angle"]').exists()).toBe(false);
    seedLaws(gnc, ["impact-angle"]);
    await w.vm.$nextTick();
    expect(w.find('[data-field="impact-angle-n1"]').exists()).toBe(true);
    expect(w.find('[data-field="impact-angle-n2"]').exists()).toBe(true);
    expect(w.find('[data-field="impact-angle-gamma"]').exists()).toBe(true);
  });

  it("SMC guidance family surfaces K + Phi only when sliding-mode-guidance is in the program", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-advanced-group="smc-guidance"]').exists()).toBe(false);
    seedLaws(gnc, ["sliding-mode-guidance"]);
    await w.vm.$nextTick();
    expect(w.find('[data-field="smc-guidance-k"]').exists()).toBe(true);
    expect(w.find('[data-field="smc-guidance-phi"]').exists()).toBe(true);
  });

  it("pure-pursuit family shares the K input across pure-pursuit + lead-collision", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-advanced-group="pure-pursuit"]').exists()).toBe(false);
    seedLaws(gnc, ["pure-pursuit"]);
    await w.vm.$nextTick();
    expect(w.find('[data-field="pure-pursuit-k"]').exists()).toBe(true);
    seedLaws(gnc, ["lead-collision"]);
    await w.vm.$nextTick();
    expect(w.find('[data-field="pure-pursuit-k"]').exists()).toBe(true);
  });

  it("pitch-program family surfaces mode (enum) + burnout pitch only when pitch-program is in the program", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-advanced-group="pitch-program"]').exists()).toBe(
      false,
    );
    seedLaws(gnc, ["pitch-program"]);
    await w.vm.$nextTick();
    expect(w.find('[data-field="pitch-program-mode"]').exists()).toBe(true);
    expect(w.find('[data-field="pitch-program-burnout-pitch"]').exists()).toBe(
      true,
    );
    const opts = w.findAll('[data-field="pitch-program-mode"] option');
    expect(opts.map((o) => o.attributes("value"))).toContain("gravity-turn");
    expect(opts.map((o) => o.attributes("value"))).toContain("programmed");
  });

  it("pitch-program tabulated mode reveals the θ(t) schedule editor + CSV import (J-GNC-PITCHTAB)", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    seedLaws(gnc, ["pitch-program"]);
    await w.vm.$nextTick();
    // 'tabulated' is an offered mode.
    const opts = w.findAll('[data-field="pitch-program-mode"] option');
    expect(opts.map((o) => o.attributes("value"))).toContain("tabulated");
    // Schedule editor is hidden until tabulated is selected.
    expect(w.find('[data-field="pitch-program-schedule"]').exists()).toBe(
      false,
    );
    await w.find('[data-field="pitch-program-mode"]').setValue("tabulated");
    await w.vm.$nextTick();
    expect(w.find('[data-field="pitch-program-schedule"]').exists()).toBe(true);
    expect(w.find('[data-field="pitch-schedule-csv"]').exists()).toBe(true);
    // Adding two knots writes them onto the draft.
    await w.find('[data-action="pitch-schedule-add"]').trigger("click");
    await w.vm.$nextTick();
    await w.find('[data-action="pitch-schedule-add"]').trigger("click");
    await w.vm.$nextTick();
    const rows = w.findAll("[data-pitch-schedule-row]");
    expect(rows.length).toBe(2);
    const sched = (gnc.draft.guidance as { pitchSchedule?: unknown[] })
      .pitchSchedule;
    expect(Array.isArray(sched)).toBe(true);
    expect((sched as unknown[]).length).toBe(2);
  });

  it("keeps a long generated schedule complete while folding and paginating its editor", async () => {
    const generatedRows = Array.from({ length: 132 }, (_, index) => ({
      timeS: index * 0.6,
      pitchDeg: 64 - index * 0.2,
      bearingDeg: 67.2 + index * 0.001,
    }));
    const gnc = useGncStore();
    gnc.update({
      guidance: {
        program: [
          {
            lawId: "pitch-program",
            guard: "manual",
            guardValue: null,
          },
        ],
        pnGain: 4,
        pitchProgramMode: "tabulated",
        pitchSchedule: generatedRows,
      } as never,
    });

    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");

    expect(w.find('[data-state="pitch-schedule-summary"]').text()).toContain(
      "132",
    );
    expect(w.find('[data-state="pitch-schedule-table"]').exists()).toBe(false);
    expect(w.findAll("[data-pitch-schedule-row]")).toHaveLength(0);

    await w.find('[data-action="pitch-schedule-toggle"]').trigger("click");
    expect(w.findAll("[data-pitch-schedule-row]")).toHaveLength(20);
    expect(w.find('[data-state="pitch-schedule-pagination"]').text()).toContain(
      "1–20 of 132",
    );

    await w.find('[data-action="pitch-schedule-next"]').trigger("click");
    const firstSecondPage = w.find('[data-pitch-schedule-index="20"]');
    expect(firstSecondPage.exists()).toBe(true);
    expect(
      (
        firstSecondPage.find('[data-field="pitch-schedule-time"]')
          .element as HTMLInputElement
      ).value,
    ).toBe(String(generatedRows[20]?.timeS));
    await firstSecondPage
      .find('[data-field="pitch-schedule-bearing"]')
      .setValue("68.75");

    expect(gnc.draft.guidance?.pitchSchedule).toHaveLength(132);
    expect(gnc.draft.guidance?.pitchSchedule?.[20]?.bearingDeg).toBe(68.75);
    expect(gnc.draft.guidance?.pitchSchedule?.[131]).toEqual(
      generatedRows[131],
    );
  });

  it("binds a Page 2.9 package and projects its full pitch/bearing law into Guidance", async () => {
    const rocketId = "rocket_canard_warhead_raj";
    const caseId = "raj_v4_bl5t1";
    const artifactSha256 = "e".repeat(64);
    const generationSha256 = "f".repeat(64);
    referenceApiMocks.fetchGeneratedReference.mockResolvedValue({
      schema: "jih-m13-reference-trajectory.v1",
      rocket_id: rocketId,
      case_id: caseId,
      legacy_case: "BL5T1",
      artifact_sha256: artifactSha256,
      guidance_params: {
        pitch_program_mode: "tabulated",
        pitch_program_schedule_s: [0, 1, 2],
        pitch_program_schedule_deg: [64, 63.5, 63],
        pitch_program_bearing_schedule_deg: [67.2, 67.3, 67.4],
      },
      reference_package: {
        schema: "jih-m13-reference-package.v1",
        attitude_schedule: {
          status: "available",
          source: "generation.guidance_params.pitch_program_schedule",
          samples: 3,
          consumer: "guidance.pitch_bearing_reference",
          note: "mission-generated pitch and bearing table",
        },
        lateral_reference: {
          status: "available",
          source: "generation.generated_reference.lateral_samples",
          samples: 3,
          consumer: "guidance.yaw_lateral_reference",
          note: "mission-generated zm table",
          samples_data: [
            {
              time_s: 0,
              lateral_position_m: 0,
              lateral_velocity_m_s: 0,
            },
            {
              time_s: 1,
              lateral_position_m: -0.5,
              lateral_velocity_m_s: -1,
            },
            {
              // JSON-decoded schedules can differ by one binary floating-point
              // ulp while representing the same authored time grid.
              time_s: 2.0000000000000004,
              lateral_position_m: -2,
              lateral_velocity_m_s: -2,
            },
          ],
          k_vz: 20,
          firing_azimuth_deg: 67.2,
          cross_track_sign: 1,
        },
        burnout_reference: {
          status: "not_generated_yet",
          source: "generation.generated_reference.burnout",
          samples: 0,
          consumer: "guidance.velocity_correction_trigger",
          note: "not available in this fixture",
        },
        completeness: {
          ready_for_guidance_replay: true,
          ready_for_control_tuning_reference: true,
          available: [
            "attitude_schedule",
            "lateral_reference",
            "reference_path",
            "guidance_correction",
            "burnout_reference",
          ],
          partial: [],
          missing: [],
        },
      },
      generation: {
        generation_artifact_sha256: generationSha256,
        source_artifact_sha256: artifactSha256,
        mode: "operational_mission_generation",
        status: "mission_reference_ready",
        mission_solve_request_sha256: "b".repeat(64),
        guidance_reference_runtime_acceptance: {
          schema: "jih-m13-guidance-reference-runtime-acceptance.v1",
          runtimeStatus: "accepted",
          verificationScope: "software_sil",
          hardwareValidationStatus: "hil_deferred",
        },
        acceptance: {
          status: "accepted",
          overall_pass: true,
          display_tone: "green",
          policy: "all_limits_must_pass_no_green_on_partial_match",
          checks: [],
        },
      },
    } as never);

    const vehicle = useVehicleStore();
    vehicle.update({
      cloneSource: rocketId,
      physicsLineage: {
        kind: "library-clone",
        representativeId: rocketId,
        recordedAt: "2026-07-16T00:00:00.000Z",
      },
    });
    const gnc = useGncStore();
    const mission = useSimulationScenarioStore();
    mission.updateTrajectory({
      referenceTrajectoryCaseId: caseId,
      activeGncReferenceHash: generationSha256,
      activeGncReferenceMissionSha256: "b".repeat(64),
    });
    seedLaws(gnc, ["pn"]);

    // Fused-reserve renders this card read-only because its controls are
    // inert, but the adopted Mission package must still hydrate the unsigned
    // GNC draft before the first runtime request.
    const w = mount(GncGuidanceCard, { props: { readOnly: true } });
    await flushPromises();
    expect(referenceApiMocks.fetchGeneratedReference).toHaveBeenCalledWith(
      generationSha256,
    );

    expect(gnc.draft.guidanceReferencePackage).toEqual({
      schema: "jih-m13-guidance-reference-package-binding.v1",
      rocketId,
      caseId,
      artifactSha256: generationSha256,
      sourceArtifactSha256: artifactSha256,
      missionSolveRequestSha256: "b".repeat(64),
      runtimeAcceptance: {
        schema: "jih-m13-guidance-reference-runtime-acceptance.v1",
        runtimeStatus: "accepted",
        verificationScope: "software_sil",
        hardwareValidationStatus: "hil_deferred",
      },
      readyForGuidanceReplay: true,
      readyForControlTuningReference: true,
      appliedComponents: ["attitude_schedule", "lateral_reference"],
      missingComponents: [],
    });
    expect(gnc.draft.frgParams).toMatchObject({
      boost_pitch_schedule_s: [0, 1, 2],
      boost_pitch_schedule_deg: [64, 63.5, 63],
      boost_bearing_schedule_deg: [67.2, 67.3, 67.4],
      boost_lateral_schedule_s: [0, 1, 2.0000000000000004],
      boost_lateral_position_m: [0, -0.5, -2],
      boost_lateral_velocity_m_s: [0, -1, -2],
      boost_lateral_k_vz: 20,
      boost_lateral_firing_azimuth_deg: 67.2,
      boost_lateral_cross_track_sign: 1,
    });
    // The adopted reference supplies the table without replacing/prepending
    // the operator's selected guidance program.
    expect(gnc.draft.guidance?.program?.[0].lawId).toBe("pn");
    expect(gnc.draft.guidance?.pitchProgramMode).toBe("tabulated");
    expect(gnc.draft.guidance?.pitchSchedule).toEqual([
      { timeS: 0, pitchDeg: 64, bearingDeg: 67.2 },
      { timeS: 1, pitchDeg: 63.5, bearingDeg: 67.3 },
      { timeS: 2, pitchDeg: 63, bearingDeg: 67.4 },
    ]);
    expect(w.find('[data-state="reference-package-bound"]').text()).toBe(
      generationSha256.slice(0, 12),
    );
    expect(
      w.find('[data-testid="gnc-reference-attitude-points"]').text(),
    ).toContain("3");
    expect(
      w.find('[data-testid="gnc-reference-lateral-points"]').text(),
    ).toContain("3");
    expect(
      w
        .find('[data-testid="gnc-reference-open-mission-link"]')
        .attributes("href"),
    ).toBe("/stage/mission/trajectory#mission-guidance-reference");

    await w.find('[data-tab="tuning"]').trigger("click");
    expect(w.findAll('[data-field="pitch-schedule-bearing"]')).toHaveLength(0);
    gnc.update({
      guidance: {
        ...gnc.draft.guidance!,
        program: [
          {
            lawId: "pitch-program",
            guard: "manual",
            guardValue: null,
          },
        ],
      },
    });
    await w.vm.$nextTick();
    expect(w.findAll('[data-field="pitch-schedule-bearing"]')).toHaveLength(3);
  });

  it("does not present a package retained from another rocket as the active binding", async () => {
    const currentRocketId = "rocket_canard_warhead_raj";
    const vehicle = useVehicleStore();
    vehicle.update({
      cloneSource: currentRocketId,
      physicsLineage: {
        kind: "library-clone",
        representativeId: currentRocketId,
        recordedAt: "2026-07-16T00:00:00.000Z",
      },
    });
    const gnc = useGncStore();
    gnc.update({
      guidanceReferencePackage: {
        schema: "jih-m13-guidance-reference-package-binding.v1",
        rocketId: "Qabthah1",
        caseId: "mission_generated_min_energy_e76db64cafdc",
        artifactSha256: "a".repeat(64),
        readyForGuidanceReplay: true,
        readyForControlTuningReference: false,
        appliedComponents: ["attitude_schedule"],
        missingComponents: ["guidance_correction"],
      },
    });
    seedLaws(gnc, ["pn"]);

    const w = mount(GncGuidanceCard);
    await flushPromises();

    const mismatch = w.find(
      '[data-state="reference-package-identity-mismatch"]',
    );
    expect(mismatch.exists()).toBe(true);
    expect(mismatch.text()).toContain("Qabthah1");
    expect(mismatch.text()).toContain(currentRocketId);
    expect(w.find('[data-state="reference-package-bound"]').exists()).toBe(
      false,
    );
    expect(w.find('[data-state="reference-package-details"]').exists()).toBe(
      false,
    );
    expect(w.find('[data-state="reference-package-empty"]').exists()).toBe(
      true,
    );
  });

  it("auto-designer button seeds the schedule from a gravity turn (SR-GUI-PITCHPROG-003)", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    seedLaws(gnc, ["pitch-program"]);
    await w.vm.$nextTick();
    await w.find('[data-field="pitch-program-mode"]').setValue("tabulated");
    await w.vm.$nextTick();
    // The designer panel is present in tabulated mode.
    expect(w.find('[data-field="pitch-schedule-designer"]').exists()).toBe(
      true,
    );
    // Author a 5-knot horizon and click Design.
    await w.find('[data-field="pitch-design-knots"]').setValue(5);
    await w.find('[data-field="pitch-design-gamma0"]').setValue(85);
    await w.find('[data-field="pitch-design-tend"]').setValue(12);
    await w.find('[data-action="pitch-schedule-design"]').trigger("click");
    await w.vm.$nextTick();
    const sched = (
      gnc.draft.guidance as {
        pitchSchedule?: { timeS: number; pitchDeg: number }[];
      }
    ).pitchSchedule;
    expect(Array.isArray(sched)).toBe(true);
    expect(sched?.length).toBe(5);
    // First knot is the launch angle; times strictly increase; envelope holds.
    expect(sched?.[0].pitchDeg).toBeCloseTo(85, 4);
    for (let i = 1; i < (sched?.length ?? 0); i += 1) {
      expect(sched![i].timeS).toBeGreaterThan(sched![i - 1].timeS);
      expect(sched![i].pitchDeg).toBeGreaterThanOrEqual(-90);
      expect(sched![i].pitchDeg).toBeLessThanOrEqual(90);
    }
    // The rendered editor now shows the 5 designed rows.
    expect(w.findAll("[data-pitch-schedule-row]").length).toBe(5);
  });
});

describe("GncGuidanceCard — guidance program flight_phase_reached (J-GNC-FP §6.3)", () => {
  function seedProgram(): ReturnType<typeof useGncStore> {
    const gnc = useGncStore();
    gnc.update({
      guidance: {
        pnGain: 4,
        program: [
          {
            lawId: "passthrough" as never,
            guard: "flight_phase_reached",
            guardValue: 8,
          },
          { lawId: "pn" as never, guard: "manual", guardValue: null },
        ],
      } as never,
    });
    return gnc;
  }

  it("renders a closed phase-name dropdown (NOT a raw number input) for flight_phase_reached", () => {
    seedProgram();
    const w = mount(GncGuidanceCard);
    const phaseSelect = w.find('[data-segment-phase="0"]');
    expect(phaseSelect.exists()).toBe(true);
    expect(w.find('[data-segment-value="0"]').exists()).toBe(false);
    const optionText = phaseSelect
      .findAll("option")
      .map((o) => o.text())
      .join(" | ");
    expect(optionText).toContain("Exoatmospheric coast (8)");
    expect(optionText).toContain("Terminal (11)");
    expect(optionText).not.toContain("(254)");
    expect(optionText).not.toContain("(255)");
  });

  it("selecting a phase writes the official id to the segment guardValue", async () => {
    const gnc = seedProgram();
    const w = mount(GncGuidanceCard);
    await w.find('[data-segment-phase="0"]').setValue("11");
    expect(gnc.draft.guidance?.program?.[0].guardValue).toBe(11);
  });

  it("discloses the runtime >= semantics for ExoatmCoast", () => {
    seedProgram();
    const w = mount(GncGuidanceCard);
    const note = w.find('[data-segment-phase-semantics="0"]');
    expect(note.exists()).toBe(true);
    expect(note.text()).toContain("current phase ≥ selected phase");
  });

  it("uses the same >= semantics disclosure for Terminal", () => {
    const gnc = useGncStore();
    gnc.update({
      guidance: {
        pnGain: 4,
        program: [
          {
            lawId: "passthrough" as never,
            guard: "flight_phase_reached",
            guardValue: 11,
          },
          { lawId: "pn" as never, guard: "manual", guardValue: null },
        ],
      } as never,
    });
    const w = mount(GncGuidanceCard);
    expect(w.find('[data-segment-phase-semantics="0"]').exists()).toBe(true);
  });
});

describe("GncGuidanceCard — predicted phase reachability", () => {
  it("marks PN-biased when its 15 s entry is beyond a 13.73 s flight", () => {
    const gnc = useGncStore();
    gnc.update({
      guidance: {
        pnGain: 4,
        program: [
          {
            lawId: "boost-alt-hold" as never,
            guard: "time_since_start",
            guardValue: 15,
          },
          {
            lawId: "pn-biased" as never,
            guard: "manual",
            guardValue: null,
          },
        ],
      } as never,
    });
    gnc.lastValidation = {
      valid: true,
      config: gnc.draft,
      errors: [],
      warnings: [
        {
          loc: ["guidance", "program", "1"],
          type: "reachability.guidance_phase_predicted_unreachable",
          msg: "Guidance stage 2 (pn-biased) is predicted unreachable: its earliest transition is 15.00 s, but the latest current-run result ends at 13.73 s.",
        },
      ],
      readiness: { isReady: true, gaps: [] },
    };

    const wrapper = mount(GncGuidanceCard);
    const warning = wrapper.get('[data-segment-reachability-warning="1"]');
    expect(warning.text()).toContain("stage 2 (pn-biased)");
    expect(warning.text()).toContain("15.00 s");
    expect(warning.text()).toContain("13.73 s");
    expect(wrapper.get('[data-segment-index="1"] section').classes()).toContain(
      "border-warning/70",
    );
  });
});

describe("GncGuidanceCard — J-GNC-LIVE-LAB.GUIDANCE-EXPERT", () => {
  it("(2/4) cruise advanced group shows the isAirBreathing warning when propulsion is rocket", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    seedLaws(gnc, ["cruise"]);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.vm.$nextTick();
    expect(w.find('[data-state="cruise-air-breathing-warning"]').exists()).toBe(
      true,
    );
    expect(
      w.find('[data-field="cruise-altitude-m"]').attributes("disabled"),
    ).toBeDefined();
  });

  it("(2/4) cruise advanced group hides the warning + enables the input when air-breathing", async () => {
    _isAirBreathingRef.value = true;
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    seedLaws(gnc, ["cruise"]);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.vm.$nextTick();
    expect(w.find('[data-state="cruise-air-breathing-warning"]').exists()).toBe(
      false,
    );
    expect(
      w.find('[data-field="cruise-altitude-m"]').attributes("disabled"),
    ).toBeUndefined();
  });

  it("(3/4) PN saturation badge surfaces when a PN-family law is in the program", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    expect(w.find('[data-state="pn-saturation-badge"]').exists()).toBe(false);
    seedLaws(gnc, ["pn"]);
    await w.vm.$nextTick();
    expect(w.find('[data-state="pn-saturation-badge"]').exists()).toBe(true);
    expect(w.find('[data-state="pn-saturation-badge"]').text()).toContain(
      "PN saturation expected",
    );
  });

  it("(4/4) autothrottle panel surfaces in advanced + disables knobs on rocket", async () => {
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-advanced-group="autothrottle"]').exists()).toBe(true);
    expect(
      w.find('[data-state="autothrottle-air-breathing-warning"]').exists(),
    ).toBe(true);
    expect(
      w.find('[data-field="autothrottle-enabled"]').attributes("disabled"),
    ).toBeDefined();
  });

  it("(4/4) autothrottle toggle + knobs wire through to gnc.draft.autothrottle when air-breathing", async () => {
    _isAirBreathingRef.value = true;
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.vm.$nextTick();
    expect(
      w.find('[data-state="autothrottle-air-breathing-warning"]').exists(),
    ).toBe(false);
    await w.find('[data-field="autothrottle-enabled"]').setValue(true);
    expect(gnc.draft.autothrottle?.enabled).toBe(true);
    expect(gnc.draft.autothrottle?.targetMach).toBe(0.8);
    await w.vm.$nextTick();
    await w.find('[data-field="autothrottle-target-mach"]').setValue(1.2);
    expect(gnc.draft.autothrottle?.targetMach).toBeCloseTo(1.2);
  });

  it("(1/4) glide family default L/D surfaces the family-default helper (Rule #37)", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-advanced-group="glide"]').exists()).toBe(false);
    seedLaws(gnc, ["glide"]);
    await w.vm.$nextTick();
    expect(w.find('[data-state="glide-family-default"]').exists()).toBe(true);
  });
});
