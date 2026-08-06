// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { afterEach, describe, expect, it } from "vitest";

import GncWorkModeNav from "@/components/gnc/GncWorkModeNav.vue";
import type { GncOperatorViewModel } from "@/types/gncOperatorInterface";

const modes: GncOperatorViewModel["workModes"] = [
  { id: "readiness", label: "Readiness", question: "Ready and why?" },
  { id: "compare", label: "Compare", question: "Where does it differ?" },
  { id: "diagnose", label: "Diagnose", question: "Which subsystem?" },
  { id: "evidence", label: "Evidence", question: "Which source?" },
];

const model = {
  workModes: modes,
} as GncOperatorViewModel;

afterEach(() => {
  document.documentElement.dir = "";
});

describe("GncWorkModeNav", () => {
  it("renders four accessible top-level modes and the active question", () => {
    const wrapper = mount(GncWorkModeNav, {
      props: { model, activeMode: "compare" },
    });

    const buttons = wrapper.findAll('[data-testid="gnc-work-mode-button"]');
    expect(buttons).toHaveLength(4);
    expect(
      wrapper.get('[data-testid="gnc-work-mode-options"]').classes(),
    ).toEqual(expect.arrayContaining(["grid", "grid-cols-4"]));
    expect(
      wrapper.get('[data-testid="gnc-work-mode-options"]').classes(),
    ).not.toContain("overflow-x-auto");
    for (const button of buttons) {
      expect(button.classes()).toContain("min-w-0");
      expect(button.classes()).toContain("min-h-12");
      const mode = button.attributes("data-mode");
      expect(button.attributes("id")).toBe(`gnc-work-mode-tab-${mode}`);
      expect(button.attributes("role")).toBe("tab");
      expect(button.attributes("aria-controls")).toBe(
        `gnc-work-mode-panel-${mode}`,
      );
    }
    expect(
      wrapper.get('[data-testid="gnc-work-mode-options"]').attributes("role"),
    ).toBe("tablist");
    expect(buttons[1].attributes("aria-selected")).toBe("true");
    expect(buttons[0].attributes("aria-selected")).toBe("false");
    expect(
      wrapper.get('[data-testid="gnc-work-mode-question"]').text(),
    ).toContain("Where does it differ?");
    const question = wrapper.get('[data-testid="gnc-work-mode-question"]');
    expect(question.classes()).toContain("sr-only");
    expect(question.get("span:last-child").classes()).toContain("truncate");
    expect(question.get("span:last-child").attributes("title")).toBe(
      "Where does it differ?",
    );
    expect(buttons[1].attributes("title")).toBe("Where does it differ?");
  });

  it("emits an explicit selection without changing the underlying model", async () => {
    const wrapper = mount(GncWorkModeNav, {
      props: { model, activeMode: "readiness" },
    });

    await wrapper.get('[data-mode="evidence"]').trigger("click");
    expect(wrapper.emitted("select")).toEqual([["evidence"]]);
    expect(model.workModes).toBe(modes);
  });

  it("moves selection and focus with Arrow/Home/End in LTR visual order", async () => {
    document.documentElement.dir = "ltr";
    const wrapper = mount(GncWorkModeNav, {
      attachTo: document.body,
      props: { model, activeMode: "readiness" },
    });

    const readiness = wrapper.get('[data-mode="readiness"]');
    (readiness.element as HTMLElement).focus();
    await readiness.trigger("keydown", { key: "ArrowRight" });
    expect(wrapper.emitted("select")?.at(-1)).toEqual(["compare", true]);
    expect(document.activeElement).toBe(
      wrapper.get('[data-mode="compare"]').element,
    );

    await wrapper.setProps({ activeMode: "compare" });
    const compare = wrapper.get('[data-mode="compare"]');
    expect(compare.attributes("tabindex")).toBe("0");
    await compare.trigger("keydown", { key: "End" });
    expect(wrapper.emitted("select")?.at(-1)).toEqual(["evidence", true]);
    expect(document.activeElement).toBe(
      wrapper.get('[data-mode="evidence"]').element,
    );

    await wrapper
      .get('[data-mode="evidence"]')
      .trigger("keydown", { key: "Home" });
    expect(wrapper.emitted("select")?.at(-1)).toEqual(["readiness", true]);
    expect(document.activeElement).toBe(readiness.element);
    wrapper.unmount();
  });

  it("reverses logical arrow movement in RTL so focus follows visual direction", async () => {
    document.documentElement.dir = "rtl";
    const wrapper = mount(GncWorkModeNav, {
      attachTo: document.body,
      props: { model, activeMode: "compare" },
    });

    const compare = wrapper.get('[data-mode="compare"]');
    (compare.element as HTMLElement).focus();
    await compare.trigger("keydown", { key: "ArrowRight" });
    expect(wrapper.emitted("select")?.at(-1)).toEqual(["readiness", true]);
    expect(document.activeElement).toBe(
      wrapper.get('[data-mode="readiness"]').element,
    );

    await wrapper
      .get('[data-mode="readiness"]')
      .trigger("keydown", { key: "ArrowLeft" });
    expect(wrapper.emitted("select")?.at(-1)).toEqual(["compare", true]);
    expect(document.activeElement).toBe(compare.element);
    wrapper.unmount();
  });
});
