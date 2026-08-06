// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { readFileSync } from "fs";
import { resolve } from "path";
import { afterEach, describe, expect, it } from "vitest";

import GncOperatorStatusBar from "@/components/gnc/GncOperatorStatusBar.vue";
import { useI18n } from "@/i18n/useI18n";
import type { GncOperatorViewModel } from "@/types/gncOperatorInterface";

afterEach(() => useI18n().setLocale("en"));

function model(
  validity: GncOperatorViewModel["decision"]["terminal"]["validity"] = "valid",
): GncOperatorViewModel {
  const identityFact = {
    value: "non-default",
    detail: "bound",
    state: "current" as const,
  };
  return {
    dataState: "current",
    executionContext: "design_run",
    timeBasis: "simulation_elapsed",
    connection: {
      state: "connected",
      displayState: "current",
      label: "Connected",
      reason: "vehicle:synced · mission:signed · gnc:synced",
    },
    identity: {
      vehicle: identityFact,
      mission: identityFact,
      result: {
        ...identityFact,
        value: "mcap-ui0…play",
        rawValue: "mcap-ui07-replay",
      },
      source: { ...identityFact, value: "Design run" },
      context: { ...identityFact, value: "Design run" },
      timeBasis: { ...identityFact, value: "Simulation elapsed" },
      phase: { ...identityFact, value: "Terminal" },
      elapsed: { ...identityFact, value: "44.00 s" },
      freshness: { ...identityFact, value: "Current" },
    },
    decision: {
      verdict: {
        kind: "accuracy-pass",
        label: "Accuracy pass",
        detail: "Inside the authored radius.",
        status: "positive",
      },
      firstCause: "Inside the authored radius.",
      terminal: {
        validity,
        terminationKind: validity === "valid" ? "target_intercept" : "horizon",
        reason:
          validity === "valid"
            ? "Terminal reached"
            : "Terminal condition not reached",
        terminalTimeS: 44,
        recoveryAction:
          validity === "valid"
            ? null
            : "Raise the simulation horizon, then re-run.",
      },
    },
    axes: [
      {
        id: "outcome",
        label: "Outcome",
        value: validity === "valid" ? "12.5 m" : "Unavailable",
        reason: "Terminal result",
        unit: validity === "valid" ? "m" : null,
        status: validity === "valid" ? "positive" : "caution",
      },
      {
        id: "integrity",
        label: "Integrity",
        value: "Current",
        reason: "Bound",
        unit: null,
        status: "positive",
      },
      {
        id: "authority",
        label: "Authority",
        value: "Unavailable",
        reason: "Not wired",
        unit: null,
        status: "unavailable",
      },
      {
        id: "timing",
        label: "Timing",
        value: "Current",
        reason: "Accepted",
        unit: null,
        status: "positive",
      },
    ],
    workModes: [],
    defaultWorkMode: "readiness",
    trajectories: [],
    semanticRoles: [],
    fingerprint: {
      resultSha256: "a".repeat(64),
      shortLabel: "aaaaaaaa…aaaa",
      status: "accepted",
      reason: "Accepted",
    },
  };
}

describe("GncOperatorStatusBar", () => {
  it("shows the compact vehicle → mission chain with freshness and keeps full context in Details", () => {
    useI18n().setLocale("en");
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: model(),
        missLabel: "Miss",
        missText: "12.5 m",
        apogeeText: "4.50 km",
      },
      slots: {
        scenario: '<span data-testid="scenario-slot">Scenario</span>',
        disclosures: '<span data-testid="disclosure-slot">Provenance</span>',
        "primary-actions":
          '<button data-testid="action-slot">Run current</button>',
      },
    });

    expect(
      wrapper.get('[data-testid="gnc-command-identity"]').text(),
    ).toContain("GNC Live Lab");
    expect(wrapper.get('[data-testid="gnc-operator-subtitle"]').text()).toBe(
      "Stage 3 · Operator decisions",
    );
    expect(
      wrapper.get('[data-identity="result"]').attributes("data-raw-identity"),
    ).toBe("mcap-ui07-replay");
    const identitySummary = wrapper.get(
      '[data-testid="gnc-operator-identity-summary"]',
    );
    expect(
      identitySummary
        .findAll("[data-summary-identity]")
        .map((item) => item.attributes("data-summary-identity")),
    ).toEqual(["vehicle", "mission", "freshness"]);
    expect(
      identitySummary.find('[data-summary-identity="result"]').exists(),
    ).toBe(false);
    expect(
      wrapper.get('[data-testid="gnc-operator-identity-spine"]').text(),
    ).not.toContain("Design run");
    expect(wrapper.get('[data-testid="gnc-freshness-badge"]').text()).toBe(
      "Current",
    );
    const identityDisclosure = wrapper.get(
      '[data-testid="gnc-identity-disclosure"]',
    );
    expect((identityDisclosure.element as HTMLDetailsElement).open).toBe(false);
    expect(
      wrapper
        .get('[data-testid="gnc-identity-disclosure-toggle"]')
        .attributes("aria-label"),
    ).toContain("run context");
    expect(
      wrapper.get('[data-testid="gnc-identity-disclosure-toggle"]').element
        .tagName,
    ).toBe("SUMMARY");
    expect(
      wrapper.get('[data-testid="gnc-identity-disclosure-toggle"]').text(),
    ).toContain("Footprint pass");
    expect(
      wrapper
        .get('[data-testid="gnc-operator-identity-details"]')
        .findAll("[data-detail-identity]")
        .map((item) => item.attributes("data-detail-identity")),
    ).toEqual([
      "vehicle",
      "mission",
      "result",
      "source",
      "context",
      "time-basis",
      "phase",
      "elapsed",
      "freshness",
      "connection",
    ]);
    expect(wrapper.get('[data-full-identity="result"]').text()).toBe(
      "mcap-ui07-replay",
    );
    for (const item of wrapper.findAll("[data-detail-identity]")) {
      expect(
        Array.from(item.element.children).map((child) => child.tagName),
      ).toEqual(expect.arrayContaining(["DT", "DD"]));
      expect(
        Array.from(item.element.children).every((child) =>
          ["DT", "DD"].includes(child.tagName),
        ),
      ).toBe(true);
    }
    expect(wrapper.get('[data-testid="gnc-live-verdict"]').text()).toContain(
      "Accuracy pass",
    );
    expect(wrapper.findAll("[data-axis]")).toHaveLength(4);
    expect(
      wrapper
        .get('[data-testid="gnc-command-kpis"]')
        .element.closest("details"),
    ).toBe(identityDisclosure.element);
    expect(wrapper.find('[data-testid="scenario-slot"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="disclosure-slot"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="action-slot"]').exists()).toBe(true);
    expect(
      wrapper.get('[data-testid="gnc-operator-identity-spine"]').classes(),
    ).toEqual(
      expect.arrayContaining([
        "grid",
        "grid-cols-2",
        "min-w-0",
        "overflow-hidden",
      ]),
    );
    expect(
      wrapper.get('[data-testid="gnc-operator-identity-spine"]').classes(),
    ).not.toContain("overflow-x-auto");
    expect(wrapper.get('[data-testid="gnc-live-verdict"]').classes()).toEqual(
      expect.arrayContaining(["min-w-0", "bg-graphite-deeper"]),
    );
    expect(wrapper.get('[data-testid="gnc-command-kpis"]').classes()).toEqual(
      expect.arrayContaining(["grid-cols-2", "sm:grid-cols-4", "min-w-0"]),
    );
    expect(
      wrapper.get('[data-testid="gnc-operator-primary-actions"]').classes(),
    ).toEqual(
      expect.arrayContaining([
        "h-[52px]",
        "min-w-0",
        "flex-nowrap",
        "xl:h-12",
        "xl:justify-end",
      ]),
    );
    expect(
      wrapper.get('[data-testid="gnc-operator-primary-actions"]').classes(),
    ).not.toContain("flex-wrap");
    expect(
      wrapper.get('[data-testid="gnc-operator-primary-actions"]').classes(),
    ).not.toContain("overflow-x-auto");
    expect(wrapper.get('[data-testid="gnc-live-verdict"]').classes()).toEqual(
      expect.arrayContaining(["min-w-0", "border-s-[3px]"]),
    );
    expect(
      wrapper.get('[data-testid="gnc-operator-primary-actions"]').classes(),
    ).toContain("xl:col-span-1");
    expect(
      wrapper.get('[data-testid="gnc-operator-first-cause"]').classes(),
    ).toEqual(expect.arrayContaining(["whitespace-normal", "break-words"]));
    expect(
      wrapper
        .get('[data-testid="gnc-operator-first-cause"]')
        .attributes("title"),
    ).toBe("Inside the authored radius.");
    for (const reason of wrapper.findAll('[data-testid="gnc-axis-reason"]')) {
      expect(reason.classes()).toContain("sr-only");
      expect(reason.element.closest("[data-axis]")?.getAttribute("title")).toBe(
        reason.text(),
      );
    }
  });

  it.each(["readiness", "diagnose"] as const)(
    "keeps Result out of the normal %s compact context",
    (activeWorkMode) => {
      const wrapper = mount(GncOperatorStatusBar, {
        props: {
          model: model(),
          activeWorkMode,
          missLabel: "Miss",
          missText: "12.5 m",
          apogeeText: "4.50 km",
        },
      });

      expect(
        wrapper
          .get('[data-testid="gnc-operator-identity-summary"]')
          .findAll("[data-summary-identity]")
          .map((item) => item.attributes("data-summary-identity")),
      ).toEqual(["vehicle", "mission", "freshness"]);
      expect(wrapper.find('[data-detail-identity="result"]').exists()).toBe(
        true,
      );
    },
  );

  it.each(["compare", "evidence"] as const)(
    "keeps the same deliberate compact context in %s mode",
    (activeWorkMode) => {
      const wrapper = mount(GncOperatorStatusBar, {
        props: {
          model: model(),
          activeWorkMode,
          missLabel: "Miss",
          missText: "12.5 m",
          apogeeText: "4.50 km",
        },
      });

      expect(
        wrapper
          .get('[data-testid="gnc-operator-identity-summary"]')
          .findAll("[data-summary-identity]")
          .map((item) => item.attributes("data-summary-identity")),
      ).toEqual(["vehicle", "mission", "freshness"]);
      expect(wrapper.find('[data-detail-identity="result"]').exists()).toBe(
        true,
      );
    },
  );

  it.each([
    {
      name: "replay",
      executionContext: "replay" as const,
      dataState: "current" as const,
    },
    {
      name: "stale result",
      executionContext: "design_run" as const,
      dataState: "stale" as const,
    },
    {
      name: "superseded result",
      executionContext: "design_run" as const,
      dataState: "superseded" as const,
    },
  ])(
    "keeps Result in Details when the context is $name",
    ({ executionContext, dataState }) => {
      const current = model();
      const wrapper = mount(GncOperatorStatusBar, {
        props: {
          model: { ...current, executionContext, dataState },
          activeWorkMode: "readiness",
          missLabel: "Miss",
          missText: "12.5 m",
          apogeeText: "4.50 km",
        },
      });

      expect(
        wrapper
          .get('[data-testid="gnc-operator-identity-summary"]')
          .find('[data-summary-identity="result"]')
          .exists(),
      ).toBe(false);
      expect(wrapper.find('[data-detail-identity="result"]').exists()).toBe(
        true,
      );
    },
  );

  it("shows a localized, textual mission-version mismatch next to Mission", () => {
    useI18n().setLocale("ar");
    const current = model();
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: {
          ...current,
          dataState: "stale",
          identity: {
            ...current.identity,
            mission: {
              ...current.identity.mission,
              detail: "المسودة النشطة v24 · اللقطة v23",
              state: "stale",
            },
          },
        },
        activeWorkMode: "readiness",
        missLabel: "Miss",
        missText: "12.5 m",
        apogeeText: "4.50 km",
      },
    });

    const warning = wrapper.get('[data-testid="gnc-mission-mismatch-warning"]');
    expect(warning.attributes("role")).toBe("alert");
    expect(warning.text()).toBe("النتيجة تخص إصدارًا آخر من المهمة.");
    expect(
      wrapper
        .get('[data-testid="gnc-operator-identity-summary"]')
        .find('[data-summary-identity="result"]')
        .exists(),
    ).toBe(false);
    expect(wrapper.get('[data-testid="gnc-freshness-badge"]').text()).toBe(
      "قديم",
    );
  });

  it("never preserves terminal numbers behind a horizon result", () => {
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: model("not_reached"),
        missLabel: "Miss",
        missText: "12.5 m",
        apogeeText: "4.50 km",
      },
    });

    expect(wrapper.get('[data-kpi="miss"]').text()).toBe("—");
    expect(wrapper.get('[data-kpi="apogee"]').text()).toBe("—");
    expect(wrapper.get('[data-axis="outcome"]').text()).not.toContain("12.5");
    expect(
      wrapper
        .get('[data-testid="gnc-live-verdict"]')
        .attributes("data-terminal-validity"),
    ).toBeUndefined();
    expect(wrapper.get("[data-terminal-validity]").attributes()).toMatchObject({
      "data-terminal-validity": "not_reached",
    });
  });

  it("discloses the gate reason and recovery action when a terminal KPI is withheld (§5.3)", () => {
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: model("not_reached"),
        missLabel: "Miss",
        missText: "12.5 m",
        apogeeText: "4.50 km",
      },
    });
    const gate = wrapper.get('[data-testid="gnc-terminal-gate"]');
    expect(gate.attributes("data-terminal-validity")).toBe("not_reached");
    expect(
      gate.get('[data-testid="gnc-terminal-gate-reason"]').text(),
    ).toContain("Terminal condition not reached");
    expect(
      gate.get('[data-testid="gnc-terminal-gate-recovery"]').text(),
    ).toContain("Raise the simulation horizon");
    // Not an interim result → no interim value tag.
    expect(
      gate.find('[data-testid="gnc-terminal-interim-value"]').exists(),
    ).toBe(false);
  });

  it("renders an identical first cause and terminal reason once in the rail while retaining full Details provenance", () => {
    const current = model("valid");
    const duplicateReason = "3 blocking issues require review.";
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: {
          ...current,
          decision: {
            ...current.decision,
            verdict: {
              kind: "invalid",
              label: "Run blocked",
              detail: duplicateReason,
              status: "negative",
            },
            firstCause: duplicateReason,
            terminal: {
              ...current.decision.terminal,
              reason: duplicateReason,
            },
          },
        },
        missLabel: "Miss",
        missText: "—",
        apogeeText: "—",
      },
    });

    const railText = wrapper.get('[data-testid="gnc-live-verdict"]').text();
    expect(railText.match(/3 blocking issues require review\./g)).toHaveLength(
      1,
    );
    expect(wrapper.find('[data-testid="gnc-terminal-gate"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-testid="gnc-terminal-reason"]').exists()).toBe(
      false,
    );
    expect(wrapper.get('[data-testid="gnc-terminal-detail"]').text()).toContain(
      duplicateReason,
    );
  });

  it("shows one full run-error cause, one concise terminal status, and its grounded recovery", () => {
    const current = model("not_applicable");
    const firstCause =
      "round-earth targeting requires both launch_latitude_deg and launch_longitude_deg";
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: {
          ...current,
          dataState: "error",
          decision: {
            verdict: {
              kind: "error",
              label: "Run failed",
              detail: firstCause,
              status: "negative",
            },
            firstCause,
            terminal: {
              validity: "not_applicable",
              terminationKind: "error",
              reason: "No accepted current result is available.",
              terminalTimeS: null,
              recoveryAction:
                "Set a complete mission launch site (latitude and longitude), then re-run.",
            },
          },
        },
        missLabel: "Miss",
        missText: "—",
        apogeeText: "—",
      },
    });

    expect(wrapper.get('[data-testid="gnc-operator-first-cause"]').text()).toBe(
      firstCause,
    );
    expect(wrapper.text().match(/launch_latitude_deg/g)).toHaveLength(1);
    const genericGateReason = wrapper.get(
      '[data-testid="gnc-terminal-gate-reason"]',
    );
    expect(genericGateReason.text()).toBe(
      "No accepted current result is available.",
    );
    expect(genericGateReason.classes()).toContain("sr-only");
    expect(
      wrapper.get('[data-testid="gnc-terminal-gate"]').classes(),
    ).not.toEqual(
      expect.arrayContaining(["border-warning/40", "bg-warning/[0.06]"]),
    );
    expect(
      wrapper.get('[data-testid="gnc-terminal-gate-recovery"]').text(),
    ).toContain("latitude and longitude");
    expect(wrapper.get('[data-testid="gnc-terminal-detail"]').text()).toContain(
      "No accepted current result is available.",
    );
    expect(wrapper.text()).not.toContain("Terminal validity");
    expect(wrapper.text()).not.toContain("not applicable");
  });

  it("tags an interim value as NOT a terminal KPI (§5.3)", () => {
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: model("interim"),
        missLabel: "Miss",
        missText: "12.5 m",
        apogeeText: "4.50 km",
      },
    });
    const interim = wrapper.get('[data-testid="gnc-terminal-interim-value"]');
    expect(interim.text()).toContain("12.5 m");
    expect(interim.text()).toContain("INTERIM · not a terminal KPI");
  });

  it("shows no terminal gate when the outcome is valid", () => {
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: model("valid"),
        missLabel: "Miss",
        missText: "12.5 m",
        apogeeText: "4.50 km",
      },
    });
    expect(wrapper.find('[data-testid="gnc-terminal-gate"]').exists()).toBe(
      false,
    );
    expect(wrapper.get('[data-testid="gnc-terminal-reason"]').text()).toBe(
      "Terminal reached",
    );
  });

  it("styles the verdict exclusively from model truth", () => {
    const currentModel = model();
    const unavailableModel: GncOperatorViewModel = {
      ...currentModel,
      dataState: "unavailable",
      decision: {
        ...currentModel.decision,
        verdict: {
          kind: "unavailable",
          label: "Awaiting accepted result",
          detail: "No accepted result",
          status: "unavailable",
        },
      },
    };

    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: unavailableModel,
        missLabel: "Miss",
        missText: "12.5 m",
        apogeeText: "4.50 km",
      },
    });

    const verdict = wrapper.get('[data-testid="gnc-live-verdict"]');
    expect(verdict.attributes("data-verdict-status")).toBe("unavailable");
    expect(verdict.classes()).toContain("border-line-strong");
    expect(
      wrapper.get('[data-testid="gnc-verdict-signal-icon"]').classes(),
    ).toEqual(expect.arrayContaining(["border-line/80", "text-text-muted"]));
    expect(verdict.classes()).not.toContain("border-success");
    expect(verdict.text()).not.toContain("Accuracy pass");
  });

  it.each([
    {
      state: "disconnected" as const,
      displayState: "degraded" as const,
      label: "Disconnected",
      className: "text-warning",
    },
    {
      state: "error" as const,
      displayState: "error" as const,
      label: "Connection error",
      className: "text-danger",
    },
  ])(
    "renders $state as an explicit connection condition",
    ({ state, displayState, label, className }) => {
      const current = model();
      const wrapper = mount(GncOperatorStatusBar, {
        props: {
          model: {
            ...current,
            connection: {
              state,
              displayState,
              label,
              reason: `vehicle:${state}`,
            },
          },
          missLabel: "Miss",
          missText: "12.5 m",
          apogeeText: "4.50 km",
        },
      });

      const connection = wrapper.get('[data-identity="connection"]');
      expect(connection.attributes("data-connection-state")).toBe(state);
      expect(connection.text()).toContain(label);
      expect(connection.get("dd").classes()).toContain(className);
    },
  );

  it("emits axisActivate when an axis chip is clicked (§5.8 verdict→evidence)", () => {
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: model(),
        missLabel: "Miss",
        missText: "12.5 m",
        apogeeText: "4.50 km",
      },
    });
    const integrityAxis = wrapper.get('[data-axis="integrity"]');
    expect(integrityAxis.element.tagName).toBe("BUTTON");
    expect(integrityAxis.attributes("type")).toBe("button");
    expect(integrityAxis.attributes("role")).toBeUndefined();
    expect(integrityAxis.attributes("tabindex")).toBeUndefined();
    integrityAxis.trigger("click");
    expect(wrapper.emitted("axisActivate")).toBeTruthy();
    expect(wrapper.emitted("axisActivate")![0][0]).toBe("integrity");
  });

  it("uses native button semantics for all four keyboard-activatable axes", () => {
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: model(),
        missLabel: "Miss",
        missText: "12.5 m",
        apogeeText: "4.50 km",
      },
    });
    for (const axisId of ["outcome", "integrity", "authority", "timing"]) {
      const axis = wrapper.get(`[data-axis="${axisId}"]`);
      expect(axis.element.tagName).toBe("BUTTON");
      expect(axis.attributes("type")).toBe("button");
      axis.trigger("click");
    }
    expect(wrapper.emitted("axisActivate")).toHaveLength(4);
    expect(wrapper.emitted("axisActivate")!.map(([id]) => id)).toEqual([
      "outcome",
      "integrity",
      "authority",
      "timing",
    ]);
  });

  it("keeps the native axis button inside the Details disclosure", async () => {
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: model(),
        missLabel: "Miss",
        missText: "12.5 m",
        apogeeText: "4.50 km",
      },
    });
    const details = wrapper.get('[data-testid="gnc-identity-disclosure"]');
    expect(
      wrapper.get('[data-axis="outcome"]').element.closest("details"),
    ).toBe(details.element);

    const outcome = wrapper.get('[data-axis="outcome"]');
    expect(outcome.element.tagName).toBe("BUTTON");
    expect(outcome.attributes("type")).toBe("button");
    await outcome.trigger("click");

    expect(wrapper.emitted("axisActivate")?.[0]).toEqual(["outcome"]);
  });

  it("localizes the clearly named Details disclosure in Arabic", () => {
    useI18n().setLocale("ar");
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: model(),
        missLabel: "Miss",
        missText: "12.5 m",
        apogeeText: "4.50 km",
      },
    });

    const toggle = wrapper.get(
      '[data-testid="gnc-identity-disclosure-toggle"]',
    );
    expect(toggle.text()).toContain("اجتياز البصمة");
    expect(toggle.attributes("aria-label")).toContain("سياق التشغيل");
  });

  it("exposes readable compact labels and emits controlled Details state", async () => {
    const wrapper = mount(GncOperatorStatusBar, {
      props: {
        model: model(),
        detailsOpen: true,
        missLabel: "Miss",
        missText: "12.5 m",
        apogeeText: "4.50 km",
      },
    });

    expect(
      (
        wrapper.get('[data-testid="gnc-identity-disclosure"]')
          .element as HTMLDetailsElement
      ).open,
    ).toBe(true);
    expect(
      wrapper.get('[data-summary-identity="vehicle"] dt').text(),
    ).toContain("V");
    expect(
      wrapper.get('[data-summary-identity="mission"] dt').text(),
    ).toContain("M");
    expect(wrapper.get('[data-testid="gnc-freshness-badge"]').text()).toBe(
      "Current",
    );
    const details = wrapper.get('[data-testid="gnc-identity-disclosure"]');
    const toggle = wrapper.get(
      '[data-testid="gnc-identity-disclosure-toggle"]',
    );
    expect(toggle.classes()).toEqual(
      expect.arrayContaining(["h-11", "w-11", "xl:h-7"]),
    );
    expect(toggle.attributes("aria-label")).toContain("Footprint pass");
    expect(toggle.attributes("title")).toBe("Footprint pass");
    (details.element as HTMLDetailsElement).open = false;
    await details.trigger("toggle");
    expect(wrapper.emitted("detailsToggle")?.at(-1)).toEqual([false]);
  });

  it("enforces a 12px minimum for visible status text, including slotted controls", () => {
    const source = readFileSync(
      resolve(__dirname, "../GncOperatorStatusBar.vue"),
      "utf-8",
    );

    expect(source).not.toMatch(/text-\[(?:[0-9]|1[01])px\]/);
    expect(source).not.toMatch(/\btext-(?:2xs|3xs)\b/);
    expect(source).not.toContain(":deep(*)");
    expect(source).not.toContain("font-size: max(");
    expect(source).toContain(
      "xl:grid-cols-[minmax(18rem,1fr)_minmax(22rem,1.15fr)_auto]",
    );
    expect(source).toContain("data-verdict-chip");
    expect(source).not.toMatch(/\buppercase\b/);
    expect(source).not.toMatch(/\btracking-(?:wide|wider|widest|\[[^\]]+\])/);
  });
});
