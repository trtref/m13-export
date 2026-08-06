// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
//
// J-GNC-FP (plan §5.5/§6.5) — the effective-guidance-program panel renders the
// REAL flight phase SEPARATELY from the active guidance step, so the operator
// never conflates "where the rocket is" with "which authored step drives".

import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import GuidanceProgramEffectivePanel from "../GuidanceProgramEffectivePanel.vue";
import type {
  GncTraceSample,
  GuidanceProgramEffective,
} from "@/lib/mock-telemetry";

const AUTHORED: GuidanceProgramEffective = {
  source: "authored",
  segments: [
    {
      index: 0,
      law_id: "pitch-program",
      guard: "burnout",
      guard_value: null,
      activated_at_s: 0.0,
      activated_at_flight_phase: 3,
      exited_at_s: 2.0,
      exited_at_flight_phase: 6,
    },
    {
      index: 1,
      law_id: "passthrough",
      guard: "flight_phase_reached",
      guard_value: 8,
      activated_at_s: 2.0,
      activated_at_flight_phase: 6,
      exited_at_s: 3.0,
      exited_at_flight_phase: 8,
    },
    {
      index: 2,
      law_id: "apn",
      guard: "manual",
      guard_value: null,
      activated_at_s: 3.0,
      activated_at_flight_phase: 8,
      exited_at_s: null,
      exited_at_flight_phase: null,
    },
  ],
};

describe("GuidanceProgramEffectivePanel", () => {
  it("renders one segment per authored step with the law id", () => {
    const wrapper = mount(GuidanceProgramEffectivePanel, {
      props: { effective: AUTHORED },
    });
    const segs = wrapper.findAll('[data-testid="gnc-eff-program-segment"]');
    expect(segs).toHaveLength(3);
    const laws = wrapper.findAll('[data-testid="gnc-eff-program-step-law"]');
    expect(laws[0]!.text()).toContain("pitch-program");
    expect(laws[1]!.text()).toContain("passthrough");
    expect(laws[2]!.text()).toContain("apn");
    // Steps are 1-based for the operator.
    expect(laws[0]!.text()).toContain("Step 1");
  });

  it("shows the real flight phase distinctly from the guidance step (ExoatmCoast)", () => {
    const wrapper = mount(GuidanceProgramEffectivePanel, {
      props: { effective: AUTHORED },
    });
    const phases = wrapper.findAll(
      '[data-testid="gnc-eff-program-step-phase"]',
    );
    // Segment 2 (index 1) exited at ExoatmCoast(8) — the name + id render
    // proves the flight phase line is kept separate from the step law line.
    expect(phases[1]!.text()).toContain("Exoatmospheric coast (8)");
    // The final segment ran to end-of-flight (no fabricated exit).
    expect(phases[2]!.text().toLowerCase()).toContain("end of flight");
  });

  it("renders the source badge", () => {
    const wrapper = mount(GuidanceProgramEffectivePanel, {
      props: { effective: AUTHORED },
    });
    expect(
      wrapper.find('[data-testid="gnc-eff-program-source"]').text(),
    ).toContain("Authored");
  });

  it("shows an honest empty state when no program ran", () => {
    const wrapper = mount(GuidanceProgramEffectivePanel, {
      props: { effective: null },
    });
    expect(wrapper.find('[data-testid="gnc-eff-program-empty"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.findAll('[data-testid="gnc-eff-program-segment"]'),
    ).toHaveLength(0);
  });

  it("flags a never-activated (frozen) mid-segment instead of fabricating an exit", () => {
    const frozen: GuidanceProgramEffective = {
      source: "authored",
      segments: [
        {
          index: 0,
          law_id: "pitch-program",
          guard: "flight_phase_reached",
          guard_value: 8,
          activated_at_s: 0.0,
          activated_at_flight_phase: 3,
          exited_at_s: null,
          exited_at_flight_phase: null,
        },
        {
          index: 1,
          law_id: "apn",
          guard: "manual",
          guard_value: null,
          activated_at_s: null,
          activated_at_flight_phase: null,
          exited_at_s: null,
          exited_at_flight_phase: null,
        },
      ],
    };
    const wrapper = mount(GuidanceProgramEffectivePanel, {
      props: { effective: frozen },
    });
    const phases = wrapper.findAll(
      '[data-testid="gnc-eff-program-step-phase"]',
    );
    expect(phases[1]!.text().toLowerCase()).toContain("never activated");
  });

  it("shows calculating laws separately from command authority and handoff state", () => {
    const trace = [
      {
        t: 4.25,
        guidance: {
          has_program: true,
          program_segment_count: 3,
          program_calculating_mask: 0b110,
          program_authority_index: 1,
          controller_selected_output_domains: ["acceleration_ned"],
          program_reference_epoch: 2,
          program_preactivation_policy: 3,
          program_blending: true,
          program_blend_from_index: 1,
          program_blend_to_index: 2,
          program_blend_alpha: 0.4,
          program_transition_blocked: true,
        },
      },
    ] as unknown as GncTraceSample[];
    const wrapper = mount(GuidanceProgramEffectivePanel, {
      props: { effective: AUTHORED, trace, compact: true },
    });

    expect(
      wrapper.get('[data-testid="gnc-guidance-calculating"]').text(),
    ).toContain("passthrough (#2) + apn (#3)");
    expect(
      wrapper.get('[data-testid="gnc-guidance-authority"]').text(),
    ).toContain("passthrough (#2)");
    expect(
      wrapper.get('[data-testid="gnc-controller-selected-input"]').text(),
    ).toBe("acceleration_ned");
    expect(wrapper.get('[data-testid="gnc-guidance-reference"]').text()).toBe(
      "launch",
    );
    expect(
      wrapper.get('[data-testid="gnc-guidance-preactivation"]').text(),
    ).toBe("full state evolution");
    expect(wrapper.get('[data-testid="gnc-guidance-blend"]').text()).toContain(
      "passthrough (#2) → apn (#3) · 40%",
    );
    expect(
      wrapper.find('[data-testid="gnc-guidance-transition-blocked"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="gnc-eff-program-list"]').exists()).toBe(
      false,
    );
  });

  it("distinguishes a current no-channel sample from unavailable legacy telemetry", () => {
    const currentTrace = [
      {
        t: 1,
        guidance: {
          has_program: true,
          program_segment_count: 3,
          program_calculating_mask: 1,
          program_authority_index: 0,
          controller_selected_output_domains: [],
        },
      },
    ] as unknown as GncTraceSample[];
    const current = mount(GuidanceProgramEffectivePanel, {
      props: { effective: AUTHORED, trace: currentTrace, compact: true },
    });
    expect(
      current.get('[data-testid="gnc-controller-selected-input"]').text(),
    ).toBe("No controller channel");

    const legacyTrace = [
      {
        t: 1,
        guidance: {
          has_program: true,
          program_segment_count: 3,
          program_calculating_mask: 1,
          program_authority_index: 0,
        },
      },
    ] as unknown as GncTraceSample[];
    const legacy = mount(GuidanceProgramEffectivePanel, {
      props: { effective: AUTHORED, trace: legacyTrace, compact: true },
    });
    expect(
      legacy.get('[data-testid="gnc-controller-selected-input"]').text(),
    ).toBe("Unavailable (legacy trace)");
  });

  // J-GNC-UI-04 — the panel is a synchronized consumer of the shared linked
  // cursor: when a time is pinned, the lifecycle row and the active-segment
  // highlight track the runtime sample nearest that time (mode transitions as
  // time-linked evidence), not just the run's last program sample.
  const MULTI_SEGMENT_TRACE = [
    {
      t: 1.0,
      guidance: {
        has_program: true,
        program_segment_count: 3,
        program_calculating_mask: 0b001,
        program_authority_index: 0,
        controller_selected_output_domains: ["pitch"],
      },
    },
    {
      t: 2.5,
      guidance: {
        has_program: true,
        program_segment_count: 3,
        program_calculating_mask: 0b010,
        program_authority_index: 1,
        controller_selected_output_domains: ["acceleration_ned"],
      },
    },
    {
      t: 4.0,
      guidance: {
        has_program: true,
        program_segment_count: 3,
        program_calculating_mask: 0b100,
        program_authority_index: 2,
        controller_selected_output_domains: ["acceleration_ned"],
      },
    },
  ] as unknown as GncTraceSample[];

  it("without a cursor, tracks the last program sample and labels it as such", () => {
    const wrapper = mount(GuidanceProgramEffectivePanel, {
      props: { effective: AUTHORED, trace: MULTI_SEGMENT_TRACE },
    });
    // Last sample (t=4.0) drives authority index 2 → third segment.
    expect(
      wrapper.get('[data-testid="gnc-guidance-authority"]').text(),
    ).toContain("apn (#3)");
    expect(
      wrapper.get('[data-testid="gnc-guidance-lifecycle-time"]').text(),
    ).toContain("last runtime state at t=4.000 s");
    const active = wrapper.findAll("[data-active-segment]");
    expect(active).toHaveLength(1);
    expect(
      active[0]!.get('[data-testid="gnc-eff-program-step-law"]').text(),
    ).toContain("apn");
  });

  it("with a pinned cursor, tracks the nearest runtime sample and highlights its segment", () => {
    const wrapper = mount(GuidanceProgramEffectivePanel, {
      props: {
        effective: AUTHORED,
        trace: MULTI_SEGMENT_TRACE,
        cursorTimeS: 1.1,
      },
    });
    // Cursor at 1.1 s is nearest the t=1.0 sample → authority index 0.
    expect(
      wrapper.get('[data-testid="gnc-guidance-authority"]').text(),
    ).toContain("pitch-program (#1)");
    expect(
      wrapper.get('[data-testid="gnc-guidance-lifecycle-time"]').text(),
    ).toContain("runtime state at cursor t=1.000 s");
    const active = wrapper.findAll("[data-active-segment]");
    expect(active).toHaveLength(1);
    expect(
      active[0]!.get('[data-testid="gnc-eff-program-step-law"]').text(),
    ).toContain("pitch-program");
    expect(
      wrapper.find('[data-testid="gnc-eff-program-active-badge"]').text(),
    ).toBe("active at cursor");
  });

  it("moving the cursor moves the highlighted segment to the new sample", async () => {
    const wrapper = mount(GuidanceProgramEffectivePanel, {
      props: {
        effective: AUTHORED,
        trace: MULTI_SEGMENT_TRACE,
        cursorTimeS: 1.0,
      },
    });
    expect(
      wrapper.get('[data-testid="gnc-guidance-authority"]').text(),
    ).toContain("pitch-program (#1)");
    await wrapper.setProps({ cursorTimeS: 2.6 });
    // Cursor now nearest the t=2.5 sample → authority index 1.
    expect(
      wrapper.get('[data-testid="gnc-guidance-authority"]').text(),
    ).toContain("passthrough (#2)");
    const active = wrapper.findAll("[data-active-segment]");
    expect(active).toHaveLength(1);
    expect(
      active[0]!.get('[data-testid="gnc-eff-program-step-law"]').text(),
    ).toContain("passthrough");
  });

  it("a non-finite / null cursor falls back to the last program sample", () => {
    const wrapper = mount(GuidanceProgramEffectivePanel, {
      props: {
        effective: AUTHORED,
        trace: MULTI_SEGMENT_TRACE,
        cursorTimeS: null,
      },
    });
    expect(
      wrapper.get('[data-testid="gnc-guidance-lifecycle-time"]').text(),
    ).toContain("last runtime state at t=4.000 s");
  });

  // The lifecycle facts used to occupy a 5-column grid in which `Handoff`
  // spanned four columns for a two-word value — three tall rows of mostly empty
  // space directly above the trajectory chart, whose height it consumed.
  describe("lifecycle density", () => {
    it("defines a true 52px compact strip without constraining full mode", () => {
      const compact = mount(GuidanceProgramEffectivePanel, {
        props: {
          effective: AUTHORED,
          trace: MULTI_SEGMENT_TRACE,
          compact: true,
        },
      });
      const compactPanel = compact.get('[data-testid="gnc-eff-program"]');
      expect(compactPanel.attributes("data-density")).toBe("compact");
      expect(compactPanel.classes()).toContain("h-[3.25rem]");
      expect(compactPanel.classes()).toContain("min-h-[3.25rem]");
      expect(compactPanel.classes()).toContain("overflow-hidden");
      expect(compactPanel.classes()).toContain("py-2");
      expect(compactPanel.get(":scope > div").classes()).toContain(
        "flex-nowrap",
      );
      expect(
        compact.get('[data-testid="gnc-guidance-lifecycle"]').classes(),
      ).not.toContain("border-accent/25");
      expect(
        compact.get('[data-testid="gnc-eff-program-source"]').classes(),
      ).toContain("hidden");

      const full = mount(GuidanceProgramEffectivePanel, {
        props: {
          effective: AUTHORED,
          trace: MULTI_SEGMENT_TRACE,
          compact: false,
        },
      });
      const fullPanel = full.get('[data-testid="gnc-eff-program"]');
      expect(fullPanel.attributes("data-density")).toBe("full");
      expect(fullPanel.classes()).not.toContain("min-h-[3.25rem]");
      expect(full.find('[data-testid="gnc-eff-program-list"]').exists()).toBe(
        true,
      );
    });

    it("keeps title, provenance, authority, and runtime time visible in the compact rail", () => {
      const wrapper = mount(GuidanceProgramEffectivePanel, {
        props: {
          effective: AUTHORED,
          trace: MULTI_SEGMENT_TRACE,
          compact: true,
        },
      });
      const panel = wrapper.get('[data-testid="gnc-eff-program"]');
      expect(panel.get("h4").text()).toContain("Guidance program");
      expect(panel.get('[data-testid="gnc-eff-program-source"]').text()).toBe(
        "Authored program",
      );
      expect(
        panel.get('[data-testid="gnc-guidance-authority"]').text(),
      ).toContain("apn (#3)");
      expect(
        panel.get('[data-testid="gnc-guidance-lifecycle-time"]').text(),
      ).toContain("t=4.000 s");
    });

    it("hosts a compact operational action without changing full-document chrome", () => {
      const compact = mount(GuidanceProgramEffectivePanel, {
        props: {
          effective: AUTHORED,
          trace: MULTI_SEGMENT_TRACE,
          compact: true,
        },
        slots: {
          actions: '<button data-testid="rail-action">Alerts 4</button>',
        },
      });
      expect(
        compact.get('[data-testid="gnc-eff-program-actions"]').text(),
      ).toBe("Alerts 4");

      const full = mount(GuidanceProgramEffectivePanel, {
        props: {
          effective: AUTHORED,
          trace: MULTI_SEGMENT_TRACE,
          compact: false,
        },
        slots: {
          actions: '<button data-testid="rail-action">Alerts 4</button>',
        },
      });
      expect(
        full.find('[data-testid="gnc-eff-program-actions"]').exists(),
      ).toBe(false);
    });

    it("keeps authority and the runtime instant in the always-visible summary", () => {
      const wrapper = mount(GuidanceProgramEffectivePanel, {
        props: {
          effective: AUTHORED,
          trace: MULTI_SEGMENT_TRACE,
          compact: true,
        },
      });
      const summary = wrapper.get(
        '[data-testid="gnc-guidance-lifecycle-summary"]',
      );
      expect(summary.element.tagName).toBe("SUMMARY");
      expect(
        summary.find('[data-testid="gnc-guidance-authority"]').exists(),
      ).toBe(true);
      expect(
        summary.find('[data-testid="gnc-guidance-lifecycle-time"]').exists(),
      ).toBe(true);
    });

    it("collapses the remaining facts in the cockpit shell and opens them in full chrome", () => {
      const compact = mount(GuidanceProgramEffectivePanel, {
        props: {
          effective: AUTHORED,
          trace: MULTI_SEGMENT_TRACE,
          compact: true,
        },
      });
      const details = compact.get(
        '[data-testid="gnc-guidance-lifecycle-details"]',
      ).element as HTMLDetailsElement;
      expect(details.open).toBe(false);

      const full = mount(GuidanceProgramEffectivePanel, {
        props: {
          effective: AUTHORED,
          trace: MULTI_SEGMENT_TRACE,
          compact: false,
        },
      });
      expect(
        (
          full.get('[data-testid="gnc-guidance-lifecycle-details"]')
            .element as HTMLDetailsElement
        ).open,
      ).toBe(true);
    });

    it("hides nothing — every collapsed fact is still rendered and labelled", () => {
      const wrapper = mount(GuidanceProgramEffectivePanel, {
        props: {
          effective: AUTHORED,
          trace: MULTI_SEGMENT_TRACE,
          compact: true,
        },
      });
      const facts = wrapper.get('[data-testid="gnc-guidance-lifecycle-facts"]');
      for (const testId of [
        "gnc-guidance-calculating",
        "gnc-controller-selected-input",
        "gnc-guidance-reference",
        "gnc-guidance-preactivation",
        "gnc-guidance-blend",
      ]) {
        expect(facts.find(`[data-testid="${testId}"]`).exists()).toBe(true);
      }
      // No fixed column grid: the values have wildly different widths, so a
      // grid reserved the widest column for each and paid in vertical space.
      expect(facts.classes()).toContain("flex-wrap");
      expect(facts.classes().some((klass) => klass.includes("grid-cols"))).toBe(
        false,
      );
    });

    it("keeps a blocked transition outside the disclosure", () => {
      const trace = [
        {
          t: 4.25,
          guidance: {
            has_program: true,
            program_segment_count: 3,
            program_calculating_mask: 0b110,
            program_authority_index: 1,
            controller_selected_output_domains: ["acceleration_ned"],
            program_reference_epoch: 2,
            program_preactivation_policy: 3,
            program_blending: false,
            program_transition_blocked: true,
          },
        },
      ] as unknown as GncTraceSample[];
      const wrapper = mount(GuidanceProgramEffectivePanel, {
        props: { effective: AUTHORED, trace, compact: true },
      });
      const blocked = wrapper.get(
        '[data-testid="gnc-guidance-transition-blocked"]',
      );
      // A finding the operator must expand something to see is a finding that
      // does not exist.
      expect(blocked.element.closest("details")).toBeNull();
    });
  });
});
