// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom

import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";

import GncDiscreteCommandsCard from "../GncDiscreteCommandsCard.vue";
import { useGncStore } from "@/stores/useGncStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { makeFreshStage } from "@/types/vehicle";

beforeEach(() => {
  localStorage.clear();
  setActivePinia(createPinia());
});

function authorTwoStageTopology(): void {
  useVehicleStore().update({
    stages: [makeFreshStage(1), makeFreshStage(2)],
  });
}

describe("GncDiscreteCommandsCard", () => {
  it("initializes one editable MEX397 boundary from a two-stage topology", () => {
    authorTwoStageTopology();

    const wrapper = mount(GncDiscreteCommandsCard, {
      props: { active: true },
    });
    const commands = useGncStore().draft.discreteCommands;

    expect(wrapper.find('[data-rule94-surface="gnc-discrete-commands"]').exists()).toBe(true);
    expect(wrapper.find('[data-boundary="1"]').exists()).toBe(true);
    expect(commands?.transitions).toHaveLength(1);
    expect(commands?.transitions[0]).toMatchObject({
      stageNumber: 1,
      separationTrigger: "condition_set",
      conditions: {
        minimumStageElapsedS: 5,
        dynamicPressureBelowPa: 3000,
        elapsedTimeAtLeastS: 80,
        verticalVelocityBelowMS: 0,
      },
      sequence: {
        stopControlToBeltS: 0.03,
        beltToPushS: 0.05,
        pushToSeparationS: 0,
      },
      ignitionDelayS: 0.226,
    });
  });

  it("switches to manual without retaining ignored automatic payload", async () => {
    authorTwoStageTopology();
    const wrapper = mount(GncDiscreteCommandsCard, {
      props: { active: true },
    });

    await wrapper.findAll(".trigger-option")[2].trigger("click");

    expect(useGncStore().draft.discreteCommands?.transitions[0]).toMatchObject({
      separationTrigger: "manual",
      conditions: null,
      sequence: null,
    });
  });

  it("shows topology drift and requires an explicit resync", async () => {
    authorTwoStageTopology();
    const wrapper = mount(GncDiscreteCommandsCard, {
      props: { active: true },
    });

    useVehicleStore().update({
      stages: [makeFreshStage(1), makeFreshStage(2), makeFreshStage(3)],
    });
    await wrapper.vm.$nextTick();
    expect(wrapper.find('[data-state="topology-drift"]').exists()).toBe(true);

    await wrapper.find('[data-action="resync-discrete-commands"]').trigger("click");
    expect(useGncStore().draft.discreteCommands?.transitions).toHaveLength(2);
    expect(wrapper.find('[data-state="topology-drift"]').exists()).toBe(false);
  });

  it("renders a truthful zero-boundary state for a single-stage vehicle", () => {
    useVehicleStore().update({ stages: [makeFreshStage(1)] });
    const wrapper = mount(GncDiscreteCommandsCard, {
      props: { active: true },
    });

    expect(wrapper.find('[data-state="single-stage"]').exists()).toBe(true);
    expect(useGncStore().draft.discreteCommands?.transitions).toEqual([]);
  });
});
