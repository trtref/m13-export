// @vitest-environment jsdom
/**
 * J-R7.RULE82.MISSIONS — `<MissionCompletionMeter>` mount tests.
 *
 * Rule #82 (Completion-Ratio Transparency Discipline) — D-MIS-5 closure.
 *
 * The meter is the operator-facing surface that turns the abstract
 * "ratio of visited authoring pages" into a concrete, actionable
 * picture BEFORE the sign CTA fires. Reactivity contract:
 *
 *   * `ratio.ratio === 1.0` → show the "fully reviewed" success note,
 *     hide the partial-block + checkbox entirely.
 *   * `ratio.ratio < 1.0` → show the partial-block (warning banner +
 *     skipped-pages list + acknowledgement checkbox).
 *   * Checkbox is a controlled input — emits `update:acknowledged`
 *     so the parent's `v-model:acknowledged` is the source of truth.
 *   * `:disabled="true"` (signed mission) makes the checkbox
 *     non-interactive — mirrors the broader Stage-2 signed-draft
 *     guard pattern.
 *   * a11y: progress bar is `role="progressbar"` with proper
 *     `aria-valuenow` / `aria-valuemax` / `aria-label`.
 *
 * Tests use plain `mount` (no Pinia needed — the meter takes its
 * ratio as a prop) so the test stays under 1ms per spec.
 */
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import MissionCompletionMeter from "../MissionCompletionMeter.vue";

function fullRatio() {
  return {
    visitedPages: [
      "constraints",
      "environment",
      "launch-setup",
      "launch-site",
      "mission-type",
      "success",
      "target-details",
      "target-type",
      "trajectory",
    ],
    totalPages: 9,
    skippedPages: [] as string[],
    ratio: 1.0,
  };
}

function partialRatio() {
  return {
    visitedPages: ["launch-site", "mission-type", "target-type"],
    totalPages: 9,
    skippedPages: [
      "constraints",
      "environment",
      "launch-setup",
      "success",
      "target-details",
      "trajectory",
    ],
    ratio: 3 / 9,
  };
}

describe("MissionCompletionMeter (J-R7.RULE82.MISSIONS)", () => {
  it("full ratio: shows success summary + hides the partial-block", () => {
    const wrapper = mount(MissionCompletionMeter, {
      props: { ratio: fullRatio(), acknowledged: false },
    });

    // Header summary reads "9 / 9 (100%)" with success styling.
    const summary = wrapper.find('[data-testid="completion-summary"]');
    expect(summary.exists()).toBe(true);
    expect(summary.text()).toContain("9 / 9");
    expect(summary.text()).toContain("100%");
    expect(summary.classes()).toContain("text-success");

    // Success note rendered; partial-block + skipped list + checkbox absent.
    expect(
      wrapper.find('[data-testid="completion-complete-note"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="completion-partial-block"]').exists(),
    ).toBe(false);
    expect(
      wrapper.find('[data-testid="completion-skipped-list"]').exists(),
    ).toBe(false);
    expect(
      wrapper.find('[data-testid="completion-acknowledge-checkbox"]').exists(),
    ).toBe(false);
  });

  it("partial ratio: shows the warning + lists the skipped pages + exposes the checkbox", () => {
    const wrapper = mount(MissionCompletionMeter, {
      props: { ratio: partialRatio(), acknowledged: false },
    });

    // Header summary reads "3 / 9 (33%)" with warning styling.
    const summary = wrapper.find('[data-testid="completion-summary"]');
    expect(summary.text()).toContain("3 / 9");
    expect(summary.text()).toContain("33%");
    expect(summary.classes()).toContain("text-warning");

    // Partial-block + checkbox + skipped list ALL rendered.
    expect(
      wrapper.find('[data-testid="completion-partial-block"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="completion-acknowledge-checkbox"]').exists(),
    ).toBe(true);
    const skipped = wrapper.find('[data-testid="completion-skipped-list"]');
    expect(skipped.exists()).toBe(true);
    // All 6 skipped pages rendered; pretty labels include the page number.
    const items = skipped.findAll("li");
    expect(items).toHaveLength(6);
    const labels = items.map((li) => li.text()).join(" ");
    expect(labels).toContain("2.3"); // launch-setup
    expect(labels).toContain("2.5"); // target-details
    expect(labels).toContain("2.6"); // trajectory
    expect(labels).toContain("2.7"); // environment
    expect(labels).toContain("2.8"); // constraints
    expect(labels).toContain("2.9"); // success

    // Success note hidden.
    expect(
      wrapper.find('[data-testid="completion-complete-note"]').exists(),
    ).toBe(false);
  });

  it("emits update:acknowledged when the checkbox is ticked", async () => {
    const wrapper = mount(MissionCompletionMeter, {
      props: { ratio: partialRatio(), acknowledged: false },
    });

    const checkbox = wrapper.find(
      '[data-testid="completion-acknowledge-checkbox"]',
    );
    expect(checkbox.exists()).toBe(true);
    expect((checkbox.element as HTMLInputElement).checked).toBe(false);

    await checkbox.setValue(true);
    const emissions = wrapper.emitted("update:acknowledged");
    expect(emissions).toBeTruthy();
    expect(emissions?.[emissions.length - 1]).toEqual([true]);
  });

  it("respects controlled `acknowledged` prop on initial render", () => {
    const wrapper = mount(MissionCompletionMeter, {
      props: { ratio: partialRatio(), acknowledged: true },
    });

    const checkbox = wrapper.find(
      '[data-testid="completion-acknowledge-checkbox"]',
    ).element as HTMLInputElement;
    expect(checkbox.checked).toBe(true);
  });

  it("disabled=true (signed draft) makes the checkbox non-interactive", () => {
    const wrapper = mount(MissionCompletionMeter, {
      props: { ratio: partialRatio(), acknowledged: false, disabled: true },
    });

    const checkbox = wrapper.find(
      '[data-testid="completion-acknowledge-checkbox"]',
    ).element as HTMLInputElement;
    expect(checkbox.disabled).toBe(true);
    // Wrapper label inherits the opacity + pointer-events guard.
    expect(wrapper.find("label").classes()).toContain("opacity-50");
  });

  it("progressbar has correct a11y attributes", () => {
    const wrapper = mount(MissionCompletionMeter, {
      props: { ratio: partialRatio(), acknowledged: false },
    });
    const bar = wrapper.find('[role="progressbar"]');
    expect(bar.exists()).toBe(true);
    expect(bar.attributes("aria-valuenow")).toBe("3");
    expect(bar.attributes("aria-valuemax")).toBe("9");
    expect(bar.attributes("aria-valuemin")).toBe("0");
    expect(bar.attributes("aria-label")).toContain("3 of 9");
  });
});
