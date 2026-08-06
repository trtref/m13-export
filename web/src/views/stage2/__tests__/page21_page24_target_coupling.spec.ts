// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.51 (GAP D) — mount tests proving the Stage 2.1 regime DRIVES the
// Stage 2.4 target page (the regime "constrains the valid target type" claim).
//
//   * Page 2.1: picking a single-target regime auto-resolves the target
//     (data-collection→none, intercept→moving) so the target-type page is
//     completed and downstream unlocks; an incompatible prior pick is dropped.
//   * Page 2.4: target types incompatible with the regime are disabled, and a
//     stale/forced selection is reconciled on entry + when the regime changes.
//
// @req SR-DSN-ENUMS-001 Rule #16 Rule #18 Rule #31
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import Page21MissionType from "@/views/stage2/Page21MissionType.vue";
import Page24TargetType from "@/views/stage2/Page24TargetType.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useRocketStore } from "@/stores/useRocketStore";

const STUBS = { WizardFooter: true };

let wrappers: VueWrapper[] = [];

function mountPage(
  comp: unknown,
  provide: Record<string, unknown> = {},
): VueWrapper {
  const w = mount(comp as never, { global: { provide, stubs: STUBS } });
  wrappers.push(w);
  return w;
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.spyOn(useRocketStore(), "ensureLoaded").mockResolvedValue([]);
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

afterEach(() => {
  wrappers.forEach((w) => w.unmount());
  wrappers = [];
  vi.restoreAllMocks();
});

describe("Page 2.1 — regime auto-resolves the target (GAP D)", () => {
  it("data-collection auto-sets targetType=none", async () => {
    const mission = useSimulationScenarioStore();
    const w = mountPage(Page21MissionType);
    await w.findAll("button")[4].trigger("click"); // 5th card = data-collection
    expect(mission.draft.missionType).toBe("data-collection");
    expect(mission.draft.targetType).toBe("none");
  });

  it("intercept auto-sets targetType=moving", async () => {
    const mission = useSimulationScenarioStore();
    const w = mountPage(Page21MissionType);
    await w.findAll("button")[3].trigger("click"); // 4th card = intercept
    expect(mission.draft.missionType).toBe("intercept");
    expect(mission.draft.targetType).toBe("moving");
  });

  it("multi-target regime keeps a compatible pick; incompatible ⇒ default", async () => {
    const mission = useSimulationScenarioStore();
    // Pre-set a compatible target, then pick ballistic — kept.
    mission.update({ targetType: "area" });
    const w = mountPage(Page21MissionType);
    await w.findAll("button")[0].trigger("click"); // ballistic (area is allowed)
    expect(mission.draft.targetType).toBe("area");

    // intercept admits moving|stationary — 'area' is incompatible ⇒ the
    // preferred default (moving) is applied.
    await w.findAll("button")[3].trigger("click"); // intercept
    expect(mission.draft.targetType).toBe("moving");

    // data-collection forces none regardless of the prior pick.
    await w.findAll("button")[4].trigger("click"); // data-collection
    expect(mission.draft.targetType).toBe("none");
  });
});

describe("Page 2.4 — incompatible target types disabled + reconciled (GAP D)", () => {
  it("disables every target type except none for data-collection", () => {
    useSimulationScenarioStore().update({ missionType: "data-collection" });
    const w = mountPage(Page24TargetType);
    const btn = (tt: string) => w.find(`[data-testid="target-type-${tt}"]`);
    expect(btn("none").attributes("disabled")).toBeUndefined();
    for (const tt of ["stationary", "moving", "area"]) {
      expect(btn(tt).attributes("disabled")).toBeDefined();
    }
  });

  it("enables moving + stationary for intercept, disables area + none", () => {
    useSimulationScenarioStore().update({ missionType: "intercept" });
    const w = mountPage(Page24TargetType);
    const btn = (tt: string) => w.find(`[data-testid="target-type-${tt}"]`);
    expect(btn("moving").attributes("disabled")).toBeUndefined();
    expect(btn("stationary").attributes("disabled")).toBeUndefined();
    for (const tt of ["area", "none"]) {
      expect(btn(tt).attributes("disabled")).toBeDefined();
    }
  });

  it("uses the emphasized target-card glow while disabled target types stay muted", () => {
    useSimulationScenarioStore().update({
      missionType: "intercept",
      targetType: "stationary",
    });
    const w = mountPage(Page24TargetType);

    const selectedCls =
      w.find('[data-testid="target-type-stationary"]').attributes("class") ??
      "";
    expect(selectedCls).toContain("ring-2");
    expect(selectedCls).toContain("ring-accent/50");
    expect(selectedCls).toContain("0_0_28px");

    const disabledArea = w.find('[data-testid="target-type-area"]');
    const disabledCls = disabledArea.attributes("class") ?? "";
    expect(disabledArea.attributes("disabled")).toBeDefined();
    expect(disabledCls).toContain("cursor-not-allowed");
    expect(disabledCls).toContain("grayscale");
    expect(disabledCls).toContain("shadow-none");
    expect(disabledCls).not.toContain("ring-accent");
    expect(disabledCls).not.toContain("0_0_28px");
  });

  it("catalog-reference lock keeps allowed target cards readable while blocking changes", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({
      missionType: "ballistic",
      targetType: "stationary",
    });
    const w = mountPage(Page24TargetType, { wizardLocked: ref(true) });

    expect(mission.signedAt).toBeNull();
    expect(w.find('[data-testid="target-type-readonly-notice"]').exists()).toBe(
      true,
    );
    const section = w.find('[data-testid="target-type-section"]');
    expect(section.classes()).toContain("outline-warning/35");

    const stationary = w.find('[data-testid="target-type-stationary"]');
    expect(stationary.attributes("disabled")).toBeDefined();
    const stationaryCls = stationary.attributes("class") ?? "";
    expect(stationaryCls).not.toContain("opacity-45");
    expect(stationaryCls).not.toContain("grayscale");
    expect(stationary.attributes("title")).toMatch(/catalog reference/i);

    const area = w.find('[data-testid="target-type-area"]');
    expect(area.attributes("disabled")).toBeDefined();
    const areaCls = area.attributes("class") ?? "";
    expect(areaCls).not.toContain("opacity-45");
    expect(areaCls).not.toContain("grayscale");
    await area.trigger("click");
    expect(mission.draft.targetType).toBe("stationary");

    const moving = w.find('[data-testid="target-type-moving"]');
    const movingCls = moving.attributes("class") ?? "";
    expect(moving.attributes("disabled")).toBeDefined();
    expect(movingCls).toContain("grayscale");
    expect(moving.text()).toContain("Not available");
    expect(
      w.get('[data-testid="target-type-visualizer"]').attributes("data-scene"),
    ).toBe("stationary");
  });

  it("reconciles a forced target on entry (data-collection ⇒ none)", () => {
    const mission = useSimulationScenarioStore();
    mission.update({ missionType: "data-collection" });
    mountPage(Page24TargetType);
    expect(mission.draft.targetType).toBe("none");
  });

  it("reconciles an incompatible stale pick on entry (ballistic + moving ⇒ default stationary)", () => {
    const mission = useSimulationScenarioStore();
    mission.update({ missionType: "ballistic", targetType: "moving" });
    mountPage(Page24TargetType);
    expect(mission.draft.targetType).toBe("stationary");
  });

  it("no regime ⇒ every target type selectable (no constraint)", () => {
    const w = mountPage(Page24TargetType);
    for (const tt of ["stationary", "moving", "area", "none"]) {
      expect(
        w.find(`[data-testid="target-type-${tt}"]`).attributes("disabled"),
      ).toBeUndefined();
    }
  });
});

describe("target invalidation on type switch (Rule #31 L3b persist-wire)", () => {
  // A stationary target left in the draft, then a switch to a different type,
  // must clear `target` — otherwise the next PATCH /api/simulationScenarios/{id}/draft
  // carries a {targetType:'area', target:{type:'stationary'}} pair that the
  // server's _target_matches_target_type validator 422s, silently diverging
  // the signed server record from the operator's last edit.
  const STATIONARY = {
    type: "stationary" as const,
    lat_deg: 33,
    lon_deg: 35,
    alt_m: 0,
    facility: "bridge",
    radius_m: 5,
    cep_m: 5,
    tot_s: null,
  };

  it("Page 2.4: switching type clears a now-mismatched target", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({
      missionType: "ballistic",
      targetType: "stationary",
      target: STATIONARY,
    });
    const w = mountPage(Page24TargetType);
    // 'area' is allowed for ballistic; clicking it switches the type.
    await w.find('[data-testid="target-type-area"]').trigger("click");
    expect(mission.draft.targetType).toBe("area");
    expect(mission.draft.target).toBeNull();
    expect(
      w.get('[data-testid="target-type-visualizer"]').attributes("data-scene"),
    ).toBe("area");
    expect(w.get('[data-testid="target-visualizer-status"]').text()).toContain(
      "type preview",
    );
  });

  it("Page 2.4: re-picking the SAME type keeps the target", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({
      missionType: "ballistic",
      targetType: "stationary",
      target: STATIONARY,
    });
    const w = mountPage(Page24TargetType);
    await w.find('[data-testid="target-type-stationary"]').trigger("click");
    expect(mission.draft.target).toEqual(STATIONARY);
  });

  it("Page 2.4: entry reconcile clears a target stranded by a regime change", () => {
    // ballistic + a stale moving-incompatible stationary is fine, but a
    // stationary target with targetType reconciled away (e.g. data-collection)
    // must drop the target on entry.
    const mission = useSimulationScenarioStore();
    mission.update({
      missionType: "data-collection",
      targetType: "stationary",
      target: STATIONARY,
    });
    mountPage(Page24TargetType); // onMounted → reconcile → none
    expect(mission.draft.targetType).toBe("none");
    expect(mission.draft.target).toBeNull();
  });

  it("Page 2.1: picking a regime that reconciles the type clears the stale target", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({
      missionType: "ballistic",
      targetType: "stationary",
      target: STATIONARY,
    });
    const w = mountPage(Page21MissionType);
    await w.findAll("button")[4].trigger("click"); // data-collection ⇒ none
    expect(mission.draft.missionType).toBe("data-collection");
    expect(mission.draft.targetType).toBe("none");
    expect(mission.draft.target).toBeNull();
  });

  it("Page 2.1: a still-compatible target survives the regime pick", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({
      missionType: "intercept",
      targetType: "stationary",
      target: STATIONARY,
    });
    const w = mountPage(Page21MissionType);
    await w.findAll("button")[0].trigger("click"); // ballistic (stationary allowed)
    expect(mission.draft.targetType).toBe("stationary");
    expect(mission.draft.target).toEqual(STATIONARY);
  });
});

describe("a11y — radiogroup semantics (GAP G)", () => {
  it("Page 2.1 exposes a radiogroup with aria-checked radios", () => {
    useSimulationScenarioStore().update({ missionType: "intercept" });
    const w = mountPage(Page21MissionType);
    const group = w.find('[data-testid="mission-type-section"]');
    expect(group.attributes("role")).toBe("radiogroup");
    expect(group.attributes("aria-label")).toBeTruthy();
    const sel = w.find('[data-testid="mission-type-intercept"]');
    expect(sel.attributes("role")).toBe("radio");
    expect(sel.attributes("aria-checked")).toBe("true");
    const other = w.find('[data-testid="mission-type-ballistic"]');
    expect(other.attributes("aria-checked")).toBe("false");
  });

  it("Page 2.4 exposes a radiogroup with aria-checked radios", () => {
    useSimulationScenarioStore().update({ missionType: "ballistic", targetType: "area" });
    const w = mountPage(Page24TargetType);
    const group = w.find('[data-testid="target-type-section"]');
    expect(group.attributes("role")).toBe("radiogroup");
    expect(group.attributes("aria-label")).toBeTruthy();
    const sel = w.find('[data-testid="target-type-area"]');
    expect(sel.attributes("role")).toBe("radio");
    expect(sel.attributes("aria-checked")).toBe("true");
  });

  it("signed mission disables the Page 2.1 radios (GAP F surfaced)", () => {
    const mission = useSimulationScenarioStore();
    mission.update({ missionType: "ballistic" });
    mission.signedAt = new Date().toISOString();
    const w = mountPage(Page21MissionType);
    const btn = w.find('[data-testid="mission-type-intercept"]');
    expect(btn.attributes("disabled")).toBeDefined();
    expect(btn.attributes("aria-disabled")).toBe("true");
  });

  it("signed mission disables the Page 2.4 radios", () => {
    const mission = useSimulationScenarioStore();
    mission.update({ missionType: "ballistic", targetType: "stationary" });
    mission.signedAt = new Date().toISOString();
    const w = mountPage(Page24TargetType);
    // 'stationary' is allowed for ballistic but the signed lock disables it.
    const btn = w.find('[data-testid="target-type-stationary"]');
    expect(btn.attributes("disabled")).toBeDefined();
    expect(btn.attributes("aria-disabled")).toBe("true");
  });
});
