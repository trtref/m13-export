// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-G6.LAUNCHER-MOUNT-TESTS — Mount tests for LauncherTypePicker.vue.
//
// Closes G6 finding #1 (Page 2.3 deep inspection): the existing
// `web/tests/unit/launcher_type_picker.spec.ts` is SOURCE-TEXT only — it
// reads the `.vue` file as text and greps for patterns. That cannot
// catch runtime crashes (e.g. `structuredClone(reactive)` would pass
// the source-text test but crash on the first user click — exactly
// the pattern Rule #31 cat 9 was founded to close).
//
// This spec MOUNTS the component via `@vue/test-utils` and proves:
//   (1) The component mounts without throwing in `onMounted` / setup.
//   (2) Clicking a card emits `select` with the right archetype.
//   (3) Clicking a DISABLED card does NOT emit (Rule #18 enforcement).
//   (4) `disabled` Set updates re-render the card states reactively.
//   (5) Selected card carries `aria-checked="true"`.
//   (6) `disabledTooltip` prop drives the `title` attribute on disabled cards.
//   (7) All 10 archetype cards render with stable test-ids.
//
// @req SR-LAUNCH-UI-001 Rule #18 Rule #31 cat 9 Rule #59 Rule #82
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";

import LauncherTypePicker from "@/components/wizard/launchers/LauncherTypePicker.vue";
import { LAUNCHER_ARCHETYPES, type LauncherArchetype } from "@/types/rocket";

let wrapper: VueWrapper | null = null;

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
});

beforeEach(() => {
  vi.clearAllMocks();
});

describe("LauncherTypePicker — mount lifecycle (Rule #31 cat 9 handler-execution proof)", () => {
  it("mounts without throwing in setup or onMounted", () => {
    // Catches any runtime crash a source-text test cannot see
    // (e.g. an undefined computed, a destructured `null`).
    expect(() => {
      wrapper = mount(LauncherTypePicker, {
        props: { selected: null },
      });
    }).not.toThrow();
    expect(wrapper).toBeTruthy();
    expect(wrapper!.find('[data-testid="launcher-type-picker"]').exists()).toBe(
      true,
    );
  });

  it("renders one card per archetype with stable test-id", () => {
    wrapper = mount(LauncherTypePicker, { props: { selected: null } });
    for (const arch of LAUNCHER_ARCHETYPES) {
      expect(
        wrapper.find(`[data-testid="launcher-card-${arch}"]`).exists(),
      ).toBe(true);
    }
    // Total card count is exactly 10 — no orphan cards in the picker.
    expect(wrapper.findAll('[data-testid^="launcher-card-"]')).toHaveLength(
      LAUNCHER_ARCHETYPES.length,
    );
  });
});

describe("LauncherTypePicker — select event emission", () => {
  it("emits `select` with the archetype id on click", async () => {
    wrapper = mount(LauncherTypePicker, { props: { selected: null } });
    await wrapper.find('[data-testid="launcher-card-rail"]').trigger("click");

    const events = wrapper.emitted("select");
    expect(events).toBeTruthy();
    expect(events).toHaveLength(1);
    expect(events![0]).toEqual(["rail" satisfies LauncherArchetype]);
  });

  it("emits the right archetype across multiple clicks", async () => {
    wrapper = mount(LauncherTypePicker, { props: { selected: null } });
    await wrapper.find('[data-testid="launcher-card-tube"]').trigger("click");
    await wrapper.find('[data-testid="launcher-card-tower"]').trigger("click");
    await wrapper
      .find('[data-testid="launcher-card-canister_vls"]')
      .trigger("click");

    const events = wrapper.emitted("select")!;
    expect(events.map((e) => e[0])).toEqual([
      "tube",
      "tower",
      "canister_vls",
    ] satisfies LauncherArchetype[]);
  });
});

describe("LauncherTypePicker — Rule #18 disabled-set behaviour", () => {
  it("does NOT emit `select` when clicking a disabled card", async () => {
    wrapper = mount(LauncherTypePicker, {
      props: {
        selected: null,
        disabled: new Set<LauncherArchetype>(["tube", "canister_vls"]),
      },
    });
    await wrapper.find('[data-testid="launcher-card-tube"]').trigger("click");
    await wrapper
      .find('[data-testid="launcher-card-canister_vls"]')
      .trigger("click");

    expect(wrapper.emitted("select")).toBeUndefined();
  });

  it("J-CAT-LOCKED-SELECT — a SELECTED card stays visibly selected even when disabled (locked/signed mission)", () => {
    // Locked catalog-reference / signed mission disables EVERY card
    // (Page23LaunchSetup `pickerDisabled` = all archetypes). The selected
    // archetype must still read as selected (accent), not vanish into the
    // grey disabled style — otherwise the operator cannot see what was chosen.
    wrapper = mount(LauncherTypePicker, {
      props: {
        selected: "free_body",
        disabled: new Set<LauncherArchetype>(LAUNCHER_ARCHETYPES),
      },
    });
    const card = wrapper.find('[data-testid="launcher-card-free_body"]');
    expect(card.attributes("aria-checked")).toBe("true");
    // Selection cue survives the disabled state: accent border, NOT the
    // greyed grayscale-only treatment.
    expect(card.classes().join(" ")).toContain("border-accent");
    expect(card.classes()).not.toContain("grayscale");
  });

  it("still emits `select` for ENABLED cards when others are disabled", async () => {
    wrapper = mount(LauncherTypePicker, {
      props: {
        selected: null,
        disabled: new Set<LauncherArchetype>(["tube", "canister_vls"]),
      },
    });
    await wrapper.find('[data-testid="launcher-card-rail"]').trigger("click");

    const events = wrapper.emitted("select")!;
    expect(events).toHaveLength(1);
    expect(events[0]).toEqual(["rail"]);
  });

  it('disabled cards carry aria-disabled="true" + the disabledTooltip', () => {
    const customTooltip =
      "This archetype is not allowed for the picked rocket.";
    wrapper = mount(LauncherTypePicker, {
      props: {
        selected: null,
        disabled: new Set<LauncherArchetype>(["silo"]),
        disabledTooltip: customTooltip,
      },
    });
    const siloBtn = wrapper.find('[data-testid="launcher-card-silo"]');
    expect(siloBtn.attributes("aria-disabled")).toBe("true");
    expect(siloBtn.attributes("disabled")).toBeDefined();
    expect(siloBtn.attributes("title")).toBe(customTooltip);
  });

  it("read-only disabled cards stay readable and carry a read-only state", () => {
    wrapper = mount(LauncherTypePicker, {
      props: {
        selected: "free_body",
        disabled: new Set<LauncherArchetype>(LAUNCHER_ARCHETYPES),
        readOnlyDisabled: true,
        disabledTooltip: "Catalog reference is locked.",
      },
    });

    const selected = wrapper.find('[data-testid="launcher-card-free_body"]');
    expect(selected.attributes("data-state")).toBe("selected");
    expect(selected.classes().join(" ")).not.toContain("opacity");
    expect(selected.classes().join(" ")).not.toContain("grayscale");

    const rail = wrapper.find('[data-testid="launcher-card-rail"]');
    expect(rail.attributes("data-state")).toBe("read-only");
    expect(rail.classes().join(" ")).not.toContain("opacity-60");
    expect(rail.classes().join(" ")).not.toContain("grayscale");
    expect(rail.text()).toContain("Read-only");
    expect(rail.attributes("title")).toBe("Catalog reference is locked.");
  });

  it("reactively re-renders when the disabled Set prop changes", async () => {
    wrapper = mount(LauncherTypePicker, {
      props: {
        selected: null,
        disabled: new Set<LauncherArchetype>(),
      },
    });
    // Initially every card is enabled.
    expect(
      wrapper
        .find('[data-testid="launcher-card-tube"]')
        .attributes("aria-disabled"),
    ).toBe("false");

    // Set disabled state via prop update.
    await wrapper.setProps({
      disabled: new Set<LauncherArchetype>(["tube"]),
    });

    expect(
      wrapper
        .find('[data-testid="launcher-card-tube"]')
        .attributes("aria-disabled"),
    ).toBe("true");
  });
});

describe("LauncherTypePicker — selected state", () => {
  it('marks the selected card with aria-checked="true"', () => {
    wrapper = mount(LauncherTypePicker, { props: { selected: "rail" } });
    expect(
      wrapper
        .find('[data-testid="launcher-card-rail"]')
        .attributes("aria-checked"),
    ).toBe("true");
    // Sibling cards stay aria-checked="false".
    expect(
      wrapper
        .find('[data-testid="launcher-card-tube"]')
        .attributes("aria-checked"),
    ).toBe("false");
  });

  it("renders selected cards with the emphasized glow while disabled cards stay muted", () => {
    wrapper = mount(LauncherTypePicker, {
      props: {
        selected: "rail",
        disabled: new Set<LauncherArchetype>(["tube"]),
      },
    });

    const selected = wrapper.find('[data-testid="launcher-card-rail"]');
    expect(selected.classes()).toContain("ring-2");
    expect(selected.classes()).toContain("ring-accent/50");
    expect(selected.classes()).toContain("bg-gradient-to-b");
    expect(selected.classes()).toContain("from-accent/[0.18]");
    expect(selected.classes()).toContain("to-accent/[0.04]");
    expect(selected.attributes("data-state")).toBe("selected");

    const disabled = wrapper.find('[data-testid="launcher-card-tube"]');
    expect(disabled.classes()).toContain("cursor-not-allowed");
    expect(disabled.classes()).toContain("opacity-60");
    expect(disabled.attributes("data-state")).toBe("disabled");
    expect(disabled.classes()).not.toContain("ring-2");
  });

  it("reactively re-renders when the selected prop changes", async () => {
    wrapper = mount(LauncherTypePicker, { props: { selected: "rail" } });
    expect(
      wrapper
        .find('[data-testid="launcher-card-rail"]')
        .attributes("aria-checked"),
    ).toBe("true");

    await wrapper.setProps({ selected: "tower" });

    expect(
      wrapper
        .find('[data-testid="launcher-card-rail"]')
        .attributes("aria-checked"),
    ).toBe("false");
    expect(
      wrapper
        .find('[data-testid="launcher-card-tower"]')
        .attributes("aria-checked"),
    ).toBe("true");
  });
});
