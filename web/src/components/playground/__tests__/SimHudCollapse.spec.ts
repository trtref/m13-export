// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0

import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import SimHud from "@/components/playground/SimHud.vue";

describe("SimHud instrument drawer", () => {
  it("does not add drawer controls for existing consumers by default", () => {
    const wrapper = mount(SimHud, {
      props: { snapshot: null },
    });

    expect(wrapper.find('[data-testid="cinema-hud-shell"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-testid="cinema-hud-toggle"]').exists()).toBe(
      false,
    );
  });

  it("is expanded by default and exposes a complete collapse contract", async () => {
    const wrapper = mount(SimHud, {
      props: {
        snapshot: null,
        collapsible: true,
        panelId: "cinema-hud-panel",
        collapseLabel: "Hide instruments",
        expandLabel: "Show instruments",
      },
    });

    const shell = wrapper.find('[data-testid="cinema-hud-shell"]');
    const panel = wrapper.find("#cinema-hud-panel");
    const toggle = wrapper.find('[data-testid="cinema-hud-toggle"]');

    expect(shell.attributes("data-collapsed")).toBe("false");
    expect(panel.classes()).toContain("visible");
    expect(toggle.attributes("aria-expanded")).toBe("true");
    expect(toggle.attributes("aria-controls")).toBe("cinema-hud-panel");
    expect(toggle.attributes("aria-label")).toBe("Hide instruments");
    expect(toggle.attributes("title")).toBe("Hide instruments");

    await toggle.trigger("click");
    expect(wrapper.emitted("update:collapsed")?.[0]).toEqual([true]);
  });

  it("leaves only the lower-left restore tab interactive while collapsed", async () => {
    const wrapper = mount(SimHud, {
      props: {
        snapshot: null,
        collapsible: true,
        collapsed: true,
        panelId: "cinema-hud-panel",
        collapseLabel: "Hide instruments",
        expandLabel: "Show instruments",
      },
    });

    const shell = wrapper.find('[data-testid="cinema-hud-shell"]');
    const panel = wrapper.find("#cinema-hud-panel");
    const toggle = wrapper.find('[data-testid="cinema-hud-toggle"]');

    expect(shell.attributes("data-collapsed")).toBe("true");
    expect(panel.attributes("aria-hidden")).toBe("true");
    expect(panel.classes()).toContain("invisible");
    expect(panel.classes()).toContain("opacity-0");
    expect(toggle.classes()).toContain("left-0");
    expect(toggle.classes()).toContain("bottom-4");
    expect(toggle.attributes("aria-expanded")).toBe("false");
    expect(toggle.attributes("aria-controls")).toBe("cinema-hud-panel");
    expect(toggle.attributes("aria-label")).toBe("Show instruments");
    expect(toggle.attributes("title")).toBe("Show instruments");

    await wrapper.setProps({ snapshot: null });
    expect(
      wrapper
        .find('[data-testid="cinema-hud-shell"]')
        .attributes("data-collapsed"),
    ).toBe("true");

    await toggle.trigger("click");
    expect(wrapper.emitted("update:collapsed")?.[0]).toEqual([false]);
  });

  it("can hide duplicate header badges and reserve a bounded transport-safe lane", () => {
    const wrapper = mount(SimHud, {
      props: {
        snapshot: null,
        collapsible: true,
        showHeaderBadges: false,
        transportSafeArea: true,
      },
    });

    expect(wrapper.find('[data-testid="sim-hud-header-badges"]').exists()).toBe(
      false,
    );
    const panel = wrapper.get("#sim-hud-instrument-panel");
    expect(panel.classes()).toContain("max-h-full");
    expect(panel.classes()).toContain("overflow-y-auto");
    expect(panel.element.parentElement?.classList.contains("pb-28")).toBe(true);
  });
});
