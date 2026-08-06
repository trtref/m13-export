// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
// web/src/components/verify/__tests__/RunWarningsBanner.spec.ts
//
// J-R7.34.6 — Vitest unit suite for the Sandbox Mode warnings banner.
//
// Twelve contracts pinned (SANDBOX_MODE_PLAN.md §9 J-R7.34.6):
//
//   1. empty warnings → renders nothing (no banner section)
//   2. single info warning → renders graphite styling
//   3. single warn warning → renders amber (text-warning)
//   4. single error warning → renders red (text-danger)
//   5. multiple warnings → grouped count in header
//   6. click on row → expands details
//   7. expanded row shows details `<dl>`
//   8. expanded row shows docs link for known rule (rule-18)
//   9. unknown rule → no docs link
//  10. click again → collapses
//  11. accessibility: role="region" via aria-label, button has aria-expanded
//  12. Rule #20 deterministic: same warnings array → same DOM markup
//
// The banner is mounted via `@vue/test-utils::mount` against jsdom so
// each test exercises the real reactive proxy, not source-text greps.
//
// @req SR-DSN-SANDBOX-WARNBAR-005 Rule #20
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";

import RunWarningsBanner from "../RunWarningsBanner.vue";
import type { RunWarning } from "@/api/sim";

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const warnRule18: RunWarning = {
  rule: "rule-18",
  severity: "warn",
  message: "PID may be insufficient for unstable airframe",
  details: {
    family: "cruise_missile",
    stabilization_mode: "spin",
    classification: "unstable",
  },
};

const infoRule32: RunWarning = {
  rule: "rule-32",
  severity: "info",
  message: "Mach 8.5 is near the upper aero-table edge",
  details: { mach: 8.5, kMachMax: 10.0 },
};

const errorRuleUnknown: RunWarning = {
  rule: "rule-99-experimental",
  severity: "error",
  message: "Negative mass detected — invalid configuration",
  details: { mass_kg: -1.5 },
};

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------
let wrapper: VueWrapper | null = null;

beforeEach(() => {
  // Each test starts fresh; nothing to seed.
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
});

function mountBanner(warnings: readonly RunWarning[]): VueWrapper {
  const w = mount(RunWarningsBanner, {
    props: { warnings },
  });
  return w;
}

function mountPopover(warnings: readonly RunWarning[]): VueWrapper {
  return mount(RunWarningsBanner, {
    props: { warnings, iconPopover: true },
    attachTo: document.body,
  });
}

// ---------------------------------------------------------------------------
// 1-4. Severity rendering
// ---------------------------------------------------------------------------
describe("RunWarningsBanner — render gating + severity styling", () => {
  it("1. empty warnings → renders nothing visible (v-if hides section)", () => {
    wrapper = mountBanner([]);
    expect(wrapper.find('[data-testid="run-warnings-banner"]').exists()).toBe(
      false,
    );
    // The component must yield no visible content when the prop list
    // is empty so the layout reserves no whitespace pre-run.
    expect(wrapper.html().trim()).toBe("<!--v-if-->");
  });

  it("2. single info warning → graphite (text-text-secondary) banner row", () => {
    wrapper = mountBanner([infoRule32]);
    expect(wrapper.find('[data-testid="run-warnings-banner"]').exists()).toBe(
      true,
    );
    const row = wrapper.find('[data-testid="run-warning-0"]');
    expect(row.exists()).toBe(true);
    expect(row.attributes("data-severity")).toBe("info");
    // JIHAD palette token for the neutral / graphite info chip.
    expect(row.classes().join(" ")).toMatch(/text-text-secondary/);
    // No amber / red tokens on an info row.
    expect(row.classes().join(" ")).not.toMatch(/text-warning|text-danger/);
  });

  it("3. single warn warning → amber (text-warning) banner row", () => {
    wrapper = mountBanner([warnRule18]);
    const row = wrapper.find('[data-testid="run-warning-0"]');
    expect(row.exists()).toBe(true);
    expect(row.attributes("data-severity")).toBe("warn");
    expect(row.classes().join(" ")).toMatch(/text-warning/);
    expect(row.classes().join(" ")).not.toMatch(/text-danger/);
  });

  it("4. single error warning → red (text-danger) banner row", () => {
    wrapper = mountBanner([errorRuleUnknown]);
    const row = wrapper.find('[data-testid="run-warning-0"]');
    expect(row.exists()).toBe(true);
    expect(row.attributes("data-severity")).toBe("error");
    expect(row.classes().join(" ")).toMatch(/text-danger/);
    // The default-mode `error` row still ships in the banner — strict
    // mode (HTTP 422) is opt-in on the server side; the UI is allowed
    // to render it loud (Rule #13). It must NOT carry warn / info
    // tokens at the same time.
    expect(row.classes().join(" ")).not.toMatch(/text-warning/);
  });
});

// ---------------------------------------------------------------------------
// 5. Grouped counts in header
// ---------------------------------------------------------------------------
describe("RunWarningsBanner — header counts", () => {
  it("5. multiple severities → header shows per-severity counts", () => {
    wrapper = mountBanner([
      infoRule32,
      warnRule18,
      warnRule18,
      errorRuleUnknown,
    ]);
    const headerErr = wrapper.find('[data-testid="run-warnings-count-error"]');
    const headerWarn = wrapper.find('[data-testid="run-warnings-count-warn"]');
    const headerInfo = wrapper.find('[data-testid="run-warnings-count-info"]');
    expect(headerErr.exists()).toBe(true);
    expect(headerErr.text()).toContain("1 error");
    expect(headerWarn.exists()).toBe(true);
    expect(headerWarn.text()).toContain("2 warn");
    expect(headerInfo.exists()).toBe(true);
    expect(headerInfo.text()).toContain("1 info");
  });

  it("5b. zero counts in a severity → that chip is hidden", () => {
    wrapper = mountBanner([warnRule18]);
    expect(
      wrapper.find('[data-testid="run-warnings-count-warn"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="run-warnings-count-error"]').exists(),
    ).toBe(false);
    expect(
      wrapper.find('[data-testid="run-warnings-count-info"]').exists(),
    ).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// 6-7. Expand interaction + details rendering
// ---------------------------------------------------------------------------
describe("RunWarningsBanner — expand / collapse interaction", () => {
  it("6. clicking the row toggle expands the details panel", async () => {
    wrapper = mountBanner([warnRule18]);
    // Collapsed by default — no details visible.
    expect(wrapper.find('[data-testid="run-warning-0-details"]').exists()).toBe(
      false,
    );
    const btn = wrapper.find('[data-testid="run-warning-0-toggle"]');
    expect(btn.attributes("aria-expanded")).toBe("false");
    await btn.trigger("click");
    expect(wrapper.find('[data-testid="run-warning-0-details"]').exists()).toBe(
      true,
    );
    expect(btn.attributes("aria-expanded")).toBe("true");
  });

  it("7. expanded row shows the details dl with each detail key", async () => {
    wrapper = mountBanner([warnRule18]);
    await wrapper.find('[data-testid="run-warning-0-toggle"]').trigger("click");
    const dl = wrapper.find('[data-testid="run-warning-details-list"]');
    expect(dl.exists()).toBe(true);
    const text = dl.text();
    // Every key from the fixture's `details` map must show up verbatim
    // (Rule #25 — unit suffixes preserved, the operator sees them).
    expect(text).toContain("family");
    expect(text).toContain("cruise_missile");
    expect(text).toContain("stabilization_mode");
    expect(text).toContain("spin");
    expect(text).toContain("classification");
    expect(text).toContain("unstable");
  });
});

// ---------------------------------------------------------------------------
// 8-9. Docs link gating per rule id
// ---------------------------------------------------------------------------
describe("RunWarningsBanner — docs link lookup", () => {
  it("8. expanded rule-18 row shows the AGENTS.md docs link", async () => {
    wrapper = mountBanner([warnRule18]);
    await wrapper.find('[data-testid="run-warning-0-toggle"]').trigger("click");
    const link = wrapper.find('[data-testid="run-warning-0-docs-link"]');
    expect(link.exists()).toBe(true);
    expect(link.attributes("href")).toContain("AGENTS.md");
    expect(link.attributes("href")).toContain("rule-18");
    // External-link discipline: opens in a new tab and clears the
    // opener for security (rel="noopener noreferrer").
    expect(link.attributes("target")).toBe("_blank");
    expect(link.attributes("rel")).toContain("noopener");
  });

  it("9. unknown rule id → no docs link rendered (graceful fallback)", async () => {
    wrapper = mountBanner([errorRuleUnknown]);
    await wrapper.find('[data-testid="run-warning-0-toggle"]').trigger("click");
    expect(
      wrapper.find('[data-testid="run-warning-0-docs-link"]').exists(),
    ).toBe(false);
    // The message + details must still be visible — the missing docs
    // link cannot suppress the operator-facing payload.
    expect(wrapper.text()).toContain("Negative mass detected");
    expect(wrapper.text()).toContain("mass_kg");
  });
});

// ---------------------------------------------------------------------------
// 10. Collapse on second click
// ---------------------------------------------------------------------------
describe("RunWarningsBanner — collapse semantics", () => {
  it("10. second click on the toggle collapses the details panel", async () => {
    wrapper = mountBanner([warnRule18]);
    const btn = wrapper.find('[data-testid="run-warning-0-toggle"]');
    await btn.trigger("click");
    expect(wrapper.find('[data-testid="run-warning-0-details"]').exists()).toBe(
      true,
    );
    expect(btn.attributes("aria-expanded")).toBe("true");
    await btn.trigger("click");
    expect(wrapper.find('[data-testid="run-warning-0-details"]').exists()).toBe(
      false,
    );
    expect(btn.attributes("aria-expanded")).toBe("false");
  });

  it("10b. independent rows toggle independently (no global expanded state)", async () => {
    wrapper = mountBanner([warnRule18, infoRule32]);
    await wrapper.find('[data-testid="run-warning-0-toggle"]').trigger("click");
    // Row 0 expanded, row 1 still collapsed.
    expect(wrapper.find('[data-testid="run-warning-0-details"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="run-warning-1-details"]').exists()).toBe(
      false,
    );
  });
});

describe("RunWarningsBanner — summary card mode", () => {
  it("renders one collapsed summary card instead of visible per-warning rows", () => {
    wrapper = mount(RunWarningsBanner, {
      props: { warnings: [warnRule18, infoRule32], summaryCard: true },
    });

    const section = wrapper.find('[data-testid="run-warnings-banner"]');
    expect(section.exists()).toBe(true);
    expect(
      wrapper.find('[data-testid="run-warnings-summary-toggle"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="run-warnings-summary-message"]').text(),
    ).toContain("2 advisories");
    expect(wrapper.find('[data-testid="run-warning-0"]').exists()).toBe(false);
    expect(
      wrapper.find('[data-testid="run-warnings-summary-details"]').exists(),
    ).toBe(false);
  });

  it("renders a compact summary strip for embedded tool surfaces", () => {
    wrapper = mount(RunWarningsBanner, {
      props: {
        warnings: [warnRule18, infoRule32],
        summaryCard: true,
        compact: true,
      },
    });

    const section = wrapper.find('[data-testid="run-warnings-banner"]');
    expect(section.classes()).toContain("inline-block");
    expect(section.classes()).toContain("py-1");
    expect(
      wrapper.find('[data-testid="run-warnings-summary-message"]').classes(),
    ).toContain("sr-only");
    expect(
      wrapper.find('[data-testid="run-warnings-summary-toggle"]').classes(),
    ).not.toContain("w-full");
  });

  it("expands the single card to show every warning payload and docs link", async () => {
    wrapper = mount(RunWarningsBanner, {
      props: { warnings: [warnRule18, infoRule32], summaryCard: true },
    });

    const toggle = wrapper.find('[data-testid="run-warnings-summary-toggle"]');
    expect(toggle.attributes("aria-expanded")).toBe("false");
    await toggle.trigger("click");

    expect(toggle.attributes("aria-expanded")).toBe("true");
    expect(
      wrapper.find('[data-testid="run-warnings-summary-details"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="run-warning-0"]').text()).toContain(
      "PID may be insufficient",
    );
    expect(wrapper.find('[data-testid="run-warning-1"]').text()).toContain(
      "Mach 8.5",
    );
    expect(
      wrapper.find('[data-testid="run-warning-0-docs-link"]').exists(),
    ).toBe(true);
  });
});

describe("RunWarningsBanner — icon popover mode", () => {
  it("renders only a compact highest-severity annunciator at rest", () => {
    wrapper = mountPopover([warnRule18, infoRule32, errorRuleUnknown]);

    const trigger = wrapper.find(
      '[data-testid="run-warnings-popover-trigger"]',
    );
    expect(trigger.exists()).toBe(true);
    expect(trigger.classes()).toContain("h-8");
    expect(trigger.classes()).toContain("w-8");
    expect(trigger.classes()).toContain("text-danger");
    expect(trigger.attributes("aria-haspopup")).toBe("dialog");
    expect(trigger.attributes("aria-expanded")).toBe("false");
    expect(trigger.attributes("aria-controls")).toBe(
      "run-warnings-popover-panel",
    );
    expect(
      wrapper.find('[data-testid="run-warnings-popover-total"]').text(),
    ).toBe("3");
    expect(
      wrapper.find('[data-testid="run-warnings-popover-panel"]').exists(),
    ).toBe(false);
    expect(wrapper.find('[data-testid="run-warning-0"]').exists()).toBe(
      false,
    );
  });

  it("opens an absolute bounded panel containing every advisory payload", async () => {
    wrapper = mountPopover([warnRule18, infoRule32, errorRuleUnknown]);
    await wrapper
      .find('[data-testid="run-warnings-popover-trigger"]')
      .trigger("click");

    const panel = wrapper.find('[data-testid="run-warnings-popover-panel"]');
    expect(panel.exists()).toBe(true);
    expect(panel.attributes("role")).toBe("dialog");
    expect(panel.attributes("aria-modal")).toBe("false");
    expect(panel.classes()).toContain("absolute");
    expect(panel.classes()).toContain("end-0");
    expect(panel.classes()).toContain("max-h-[60vh]");
    expect(panel.classes()).toContain(
      "w-[min(40rem,calc(100vw-2rem))]",
    );
    expect(panel.classes()).toContain("overflow-y-auto");
    expect(
      panel.findAll(
        '[data-testid^="run-warning-"][data-rule][data-severity]',
      ),
    ).toHaveLength(3);
    expect(wrapper.find('[data-testid="run-warning-0"]').text()).toContain(
      warnRule18.message,
    );
    expect(wrapper.find('[data-testid="run-warning-1"]').text()).toContain(
      infoRule32.message,
    );
    expect(wrapper.find('[data-testid="run-warning-2"]').text()).toContain(
      errorRuleUnknown.message,
    );
    expect(wrapper.text()).toContain("stabilization_mode");
    expect(
      wrapper.find('[data-testid="run-warning-0-docs-link"]').exists(),
    ).toBe(true);
  });

  it("dismisses on Escape and restores focus to the trigger", async () => {
    wrapper = mountPopover([warnRule18]);
    const trigger = wrapper.find(
      '[data-testid="run-warnings-popover-trigger"]',
    );
    await trigger.trigger("click");
    document.body.focus();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    await wrapper.vm.$nextTick();

    expect(
      wrapper.find('[data-testid="run-warnings-popover-panel"]').exists(),
    ).toBe(false);
    expect(document.activeElement).toBe(trigger.element);
  });

  it("dismisses on outside click", async () => {
    wrapper = mountPopover([warnRule18]);
    await wrapper
      .find('[data-testid="run-warnings-popover-trigger"]')
      .trigger("click");
    document.body.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await wrapper.vm.$nextTick();

    expect(
      wrapper.find('[data-testid="run-warnings-popover-panel"]').exists(),
    ).toBe(false);
  });

  it("dismisses with the explicit close control and restores focus", async () => {
    wrapper = mountPopover([warnRule18]);
    const trigger = wrapper.find(
      '[data-testid="run-warnings-popover-trigger"]',
    );
    await trigger.trigger("click");
    const close = wrapper.find('[data-testid="run-warnings-popover-close"]');
    expect(close.attributes("aria-label")).toBe("Close");
    await close.trigger("click");

    expect(
      wrapper.find('[data-testid="run-warnings-popover-panel"]').exists(),
    ).toBe(false);
    expect(document.activeElement).toBe(trigger.element);
  });
});

// ---------------------------------------------------------------------------
// 11. Accessibility — section landmark + per-row aria-expanded
// ---------------------------------------------------------------------------
describe("RunWarningsBanner — accessibility contracts", () => {
  it('11. section has role="region" + aria-label, toggle has aria-expanded', () => {
    wrapper = mountBanner([warnRule18]);
    const section = wrapper.find('[data-testid="run-warnings-banner"]');
    expect(section.exists()).toBe(true);
    expect(section.attributes("role")).toBe("region");
    expect(section.attributes("aria-label")).toBeTruthy();
    const btn = wrapper.find('[data-testid="run-warning-0-toggle"]');
    expect(btn.attributes("aria-expanded")).toBe("false");
    // aria-controls must match the details panel id so screen readers
    // know which region the button drives.
    expect(btn.attributes("aria-controls")).toBe("run-warning-0-details");
  });

  it("11b. custom title prop overrides the default aria-label", () => {
    wrapper = mountBanner([warnRule18]);
    const section = wrapper.find('[data-testid="run-warnings-banner"]');
    expect(section.attributes("aria-label")).toBe("Run advisories");
    wrapper.unmount();
    wrapper = mount(RunWarningsBanner, {
      props: { warnings: [warnRule18], title: "Custom advisories" },
    });
    expect(
      wrapper
        .find('[data-testid="run-warnings-banner"]')
        .attributes("aria-label"),
    ).toBe("Custom advisories");
  });
});

// ---------------------------------------------------------------------------
// 12. Rule #20 — Deterministic rendering
// ---------------------------------------------------------------------------
describe("RunWarningsBanner — Rule #20 determinism", () => {
  it("12. same warnings array → byte-identical DOM markup", () => {
    const warnings: readonly RunWarning[] = Object.freeze([
      infoRule32,
      warnRule18,
      errorRuleUnknown,
    ]);
    const first = mount(RunWarningsBanner, { props: { warnings } });
    const html1 = first.html();
    first.unmount();
    const second = mount(RunWarningsBanner, { props: { warnings } });
    const html2 = second.html();
    second.unmount();
    expect(html1).toBe(html2);
  });

  it("12b. detail-key ordering follows Object.entries() (insertion order)", async () => {
    const ordered: RunWarning = {
      rule: "rule-32",
      severity: "info",
      message: "order check",
      details: { a: 1, b: 2, c: 3 },
    };
    wrapper = mountBanner([ordered]);
    await wrapper.find('[data-testid="run-warning-0-toggle"]').trigger("click");
    const dl = wrapper.find('[data-testid="run-warning-details-list"]');
    const keys = dl.findAll("dt").map((dt) => dt.text());
    // ES2015 guarantees insertion order for string keys, so the row
    // order is deterministic given a deterministic backend payload.
    expect(keys).toEqual(["a:", "b:", "c:"]);
  });
});
