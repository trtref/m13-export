// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import type { PropulsionStatus } from "@/api/rockets";
import PropulsionComposerPane from "@/components/wizard/PropulsionComposerPane.vue";
import { buildStagesOverride } from "@/composers/buildStagesOverride";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { makeFreshStage } from "@/types/vehicle";

const { fetchPropulsionStatusMock } = vi.hoisted(() => ({
  fetchPropulsionStatusMock: vi.fn(),
}));

vi.mock("@/api/rockets", async () => {
  const actual =
    await vi.importActual<typeof import("@/api/rockets")>("@/api/rockets");
  return {
    ...actual,
    fetchPropulsionStatus: fetchPropulsionStatusMock,
  };
});

vi.mock("@/api/propulsionPreview", async () => {
  const actual = await vi.importActual<
    typeof import("@/api/propulsionPreview")
  >("@/api/propulsionPreview");
  return {
    ...actual,
    previewPropulsion: vi.fn(async () => ({
      stages: [],
      total_delta_v_mps: 0,
      total_burn_time_s: 0,
      total_propellant_kg: 0,
      total_initial_mass_kg: 0,
      bindings_ok: true,
    })),
  };
});

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  localStorage.clear();
  fetchPropulsionStatusMock.mockReset();
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

function seedLibraryClone(rocketId: string): void {
  const vehicle = useVehicleStore();
  const stage = makeFreshStage(1);
  stage.propulsion = {
    name: "Booster",
    kind: "solid",
    dry_mass_kg: 200,
    propellant_mass_kg: 400,
    solid: {
      nominal_thrust_N: 1000,
      isp_s: 240,
      burn_time_s: 20,
      nozzle_exit_area_m2: 0.0706858347,
    },
  };
  vehicle.update({
    source: "clone",
    cloneSource: rocketId,
    physicsLineage: {
      kind: "library-clone",
      representativeId: rocketId,
      recordedAt: "2026-07-23T00:00:00Z",
    },
    missionClass: "single-stage",
    stages: [stage],
  });
}

function mountComposer(signed: boolean): VueWrapper {
  return mount(PropulsionComposerPane, {
    global: { provide: { wizardSigned: ref(signed) } },
  });
}

describe("PropulsionComposerPane Rule #113 nozzle semantics", () => {
  it.each([false, true])(
    "shows Raj catalog values, sources, and stage identity when signed=%s",
    async (signed) => {
      const status: PropulsionStatus = {
        rocket_id: "rocket_canard_warhead_raj",
        stage_id: "booster",
        stage_index: 0,
        nozzle_exit_pressure_pa: 74700,
        nozzle_exit_pressure_source: "catalog",
        nozzle_exit_station_from_nose_m: 4.188,
        nozzle_exit_station_source: "catalog",
      };
      fetchPropulsionStatusMock.mockResolvedValue(status);
      seedLibraryClone(status.rocket_id);
      wrapper = mountComposer(signed);
      await flushPromises();

      const pressure = wrapper.get(
        '[data-testid="propulsion-stage-0-solid-nozzle-exit-pressure"]',
      );
      const station = wrapper.get(
        '[data-testid="propulsion-stage-0-solid-nozzle-exit-station"]',
      );
      expect(
        wrapper
          .get(
            '[data-testid="propulsion-stage-0-solid-nozzle-exit-pressure-input"]',
          )
          .attributes("value"),
      ).toBe("74700");
      expect(pressure.text()).toContain("catalog");
      expect(pressure.attributes("data-source")).toBe("catalog");
      expect(
        wrapper
          .get(
            '[data-testid="propulsion-stage-0-solid-nozzle-exit-station-input"]',
          )
          .attributes("value"),
      ).toBe("4.188");
      expect(station.text()).toContain("catalog");
      expect(station.attributes("data-stage-id")).toBe("booster");
      expect(
        wrapper
          .get('[data-testid="propulsion-stage-0-solid-nozzle-stage-identity"]')
          .text(),
      ).toContain("booster");
    },
  );

  it("shows effective defaults rather than hiding omitted catalog fields", async () => {
    const status: PropulsionStatus = {
      rocket_id: "aim9_lite",
      stage_id: "main",
      stage_index: 0,
      nozzle_exit_pressure_pa: 101325,
      nozzle_exit_pressure_source: "default",
      nozzle_exit_station_from_nose_m: 3.028,
      nozzle_exit_station_source: "default",
    };
    fetchPropulsionStatusMock.mockResolvedValue(status);
    seedLibraryClone(status.rocket_id);
    wrapper = mountComposer(false);
    await flushPromises();

    const pressure = wrapper.get(
      '[data-testid="propulsion-stage-0-solid-nozzle-exit-pressure"]',
    );
    const station = wrapper.get(
      '[data-testid="propulsion-stage-0-solid-nozzle-exit-station"]',
    );
    expect(
      wrapper
        .get(
          '[data-testid="propulsion-stage-0-solid-nozzle-exit-pressure-input"]',
        )
        .attributes("value"),
    ).toBe("101325");
    expect(pressure.text()).toContain("default");
    expect(
      wrapper
        .get(
          '[data-testid="propulsion-stage-0-solid-nozzle-exit-station-input"]',
        )
        .attributes("value"),
    ).toBe("3.028");
    expect(station.text()).toContain("default");
  });

  it("fork edits become custom and reach stages_override", async () => {
    const status: PropulsionStatus = {
      rocket_id: "rocket_canard_warhead_raj",
      stage_id: "booster",
      stage_index: 0,
      nozzle_exit_pressure_pa: 74700,
      nozzle_exit_pressure_source: "catalog",
      nozzle_exit_station_from_nose_m: 4.188,
      nozzle_exit_station_source: "catalog",
    };
    fetchPropulsionStatusMock.mockResolvedValue(status);
    seedLibraryClone(status.rocket_id);
    const vehicle = useVehicleStore();
    wrapper = mountComposer(false);
    await flushPromises();

    const pressureInput = wrapper.get(
      '[data-testid="propulsion-stage-0-solid-nozzle-exit-pressure-input"]',
    );
    const stationInput = wrapper.get(
      '[data-testid="propulsion-stage-0-solid-nozzle-exit-station-input"]',
    );
    expect(pressureInput.element.matches(":disabled")).toBe(false);
    expect(stationInput.element.matches(":disabled")).toBe(false);

    await pressureInput.setValue("81234");
    await stationInput.setValue("4.250");
    await flushPromises();

    expect(
      vehicle.draft.stages[0]!.propulsion!.solid!.nozzle_exit_pressure_pa,
    ).toBe(81234);
    expect(
      vehicle.draft.stages[0]!.propulsion!.solid!
        .nozzle_exit_station_from_nose_m,
    ).toBe(4.25);
    expect(
      wrapper
        .get('[data-testid="propulsion-stage-0-solid-nozzle-exit-pressure"]')
        .attributes("data-source"),
    ).toBe("custom");
    expect(
      wrapper
        .get('[data-testid="propulsion-stage-0-solid-nozzle-exit-station"]')
        .attributes("data-source"),
    ).toBe("custom");

    const wire = buildStagesOverride(vehicle.draft);
    expect(wire?.[0]?.nozzle_exit_pressure_pa).toBe(81234);
    expect(wire?.[0]?.nozzle_exit_station_from_nose_m).toBe(4.25);
  });

  it("catalog-reference lock keeps the same values visible but disables editing", async () => {
    fetchPropulsionStatusMock.mockResolvedValue({
      rocket_id: "rocket_canard_warhead_raj",
      stage_id: "booster",
      stage_index: 0,
      nozzle_exit_pressure_pa: 74700,
      nozzle_exit_pressure_source: "catalog",
      nozzle_exit_station_from_nose_m: 4.188,
      nozzle_exit_station_source: "catalog",
    } satisfies PropulsionStatus);
    seedLibraryClone("rocket_canard_warhead_raj");
    wrapper = mountComposer(true);
    await flushPromises();

    expect(
      wrapper
        .get(
          '[data-testid="propulsion-stage-0-solid-nozzle-exit-pressure-input"]',
        )
        .element.matches(":disabled"),
    ).toBe(true);
    expect(
      wrapper
        .get(
          '[data-testid="propulsion-stage-0-solid-nozzle-exit-station-input"]',
        )
        .element.matches(":disabled"),
    ).toBe(true);
  });

  it("keeps the editable truth surface available for a scratch rocket", async () => {
    const vehicle = useVehicleStore();
    const stage = makeFreshStage(1);
    stage.propulsion = {
      name: "Scratch stage",
      kind: "solid",
      dry_mass_kg: 10,
      propellant_mass_kg: 5,
      solid: {
        nominal_thrust_N: 1000,
        isp_s: 240,
        burn_time_s: 5,
      },
    };
    stage.length_m = 2;
    vehicle.update({ missionClass: "single-stage", stages: [stage] });
    wrapper = mountComposer(false);
    await flushPromises();

    expect(fetchPropulsionStatusMock).not.toHaveBeenCalled();
    const pressureInput = wrapper.get(
      '[data-testid="propulsion-stage-0-solid-nozzle-exit-pressure-input"]',
    );
    const stationInput = wrapper.get(
      '[data-testid="propulsion-stage-0-solid-nozzle-exit-station-input"]',
    );
    expect(pressureInput.attributes("value")).toBe("101325");
    expect(stationInput.attributes("value")).toBe("2");
    expect(
      wrapper
        .get('[data-testid="propulsion-stage-0-solid-nozzle-exit-pressure"]')
        .attributes("data-source"),
    ).toBe("default");

    await pressureInput.setValue("88000");
    expect(
      wrapper
        .get('[data-testid="propulsion-stage-0-solid-nozzle-exit-pressure"]')
        .attributes("data-source"),
    ).toBe("custom");
  });
});
