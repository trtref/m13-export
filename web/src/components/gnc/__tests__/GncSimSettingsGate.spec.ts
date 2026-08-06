// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncSimSettingsGate.spec.ts
//
// J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — unit tests for the numerical
// settings gate shown before the GNC Live Lab. Covers:
//
//   * Renders the settings (integrator / dt / duration / Earth rotation)
//     seeded from the `initial` prop.
//   * `rk4` / `rk45` / `fixed-euler` are selectable; only `dop853` is
//     DISABLED (Rule #38 honest — the backend 422s on dop853 alone).
//   * موافق (confirm) emits the EDITED settings, not the seed.
//   * Falls back to server defaults when `initial` is omitted.

import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import GncSimSettingsGate from "../GncSimSettingsGate.vue";
import { DEFAULT_GNC_SIM_SETTINGS } from "@/stores/useGncLiveComparison";

describe("GncSimSettingsGate", () => {
  it("seeds the inputs from the initial prop", () => {
    const wrapper = mount(GncSimSettingsGate, {
      props: {
        hasLaunchLatitude: true,
        integrationFrame: "flat_ned",
        initial: {
          integrator: "rk4",
          dtS: 0.005,
          durationS: 120,
          earthRotationMode: "coriolis",
        },
      },
    });
    expect(
      (
        wrapper.find('[data-testid="gnc-sim-gate-dt"]')
          .element as HTMLInputElement
      ).value,
    ).toBe("0.005");
    expect(
      (
        wrapper.find('[data-testid="gnc-sim-gate-duration"]')
          .element as HTMLInputElement
      ).value,
    ).toBe("120");
    expect(
      (
        wrapper.find('[data-testid="gnc-sim-gate-integrator"]')
          .element as HTMLSelectElement
      ).value,
    ).toBe("rk4");
    expect(
      (
        wrapper.find('[data-testid="gnc-sim-gate-earth-rotation"]')
          .element as HTMLSelectElement
      ).value,
    ).toBe("coriolis");
    expect(
      (
        wrapper.find('[data-testid="gnc-sim-gate-gravity-model"]')
          .element as HTMLSelectElement
      ).value,
    ).toBe("firing_frame_j2");
  });

  it("falls back to server defaults when no initial prop is given", () => {
    const wrapper = mount(GncSimSettingsGate, {
      props: { hasLaunchLatitude: true },
    });
    expect(
      (
        wrapper.find('[data-testid="gnc-sim-gate-dt"]')
          .element as HTMLInputElement
      ).value,
    ).toBe(String(DEFAULT_GNC_SIM_SETTINGS.dtS));
    expect(
      (
        wrapper.find('[data-testid="gnc-sim-gate-duration"]')
          .element as HTMLInputElement
      ).value,
    ).toBe(String(DEFAULT_GNC_SIM_SETTINGS.durationS));
    expect(
      (
        wrapper.find('[data-testid="gnc-sim-gate-integrator"]')
          .element as HTMLSelectElement
      ).value,
    ).toBe(DEFAULT_GNC_SIM_SETTINGS.integrator);
    expect(
      (
        wrapper.find('[data-testid="gnc-sim-gate-earth-rotation"]')
          .element as HTMLSelectElement
      ).value,
    ).toBe(DEFAULT_GNC_SIM_SETTINGS.earthRotationMode);
    expect(
      (
        wrapper.find('[data-testid="gnc-sim-gate-gravity-model"]')
          .element as HTMLSelectElement
      ).value,
    ).toBe("firing_frame_j2");
  });

  it("Rule #38 — wired integrators selectable; only dop853 disabled", () => {
    const wrapper = mount(GncSimSettingsGate);
    const options = wrapper.findAll(
      '[data-testid="gnc-sim-gate-integrator"] option',
    );
    const byValue = new Map(
      options.map((o) => [
        o.element.getAttribute("value"),
        o.element as HTMLOptionElement,
      ]),
    );
    expect(byValue.get("rk4")!.disabled).toBe(false);
    expect(byValue.get("rk45")!.disabled).toBe(false);
    expect(byValue.get("dop853")!.disabled).toBe(true);
    expect(byValue.get("fixed-euler")!.disabled).toBe(false);
    expect(byValue.has("runge-kutta-gill-4")).toBe(false);
    expect(Array.from(byValue.keys()).indexOf("rk4")).toBe(0);
  });

  it("P4.8 — integrator selection emits rk4 -> fixed-euler -> rk4", async () => {
    const wrapper = mount(GncSimSettingsGate, {
      props: {
        hasLaunchLatitude: true,
        integrationFrame: "flat_ned",
        initial: {
          integrator: "rk4",
          dtS: 0.01,
          durationS: 1,
          earthRotationMode: "off",
        },
      },
    });
    const integrator = wrapper.get('[data-testid="gnc-sim-gate-integrator"]');
    const confirm = wrapper.get('[data-testid="gnc-sim-gate-confirm"]');

    const emitIntegrator = async (value: "rk4" | "fixed-euler") => {
      await integrator.setValue(value);
      await confirm.trigger("click");
    };
    const emittedIntegrators = () =>
      (wrapper.emitted("confirm") ?? []).map(
        ([payload]) =>
          (payload as { integrator: "rk4" | "fixed-euler" }).integrator,
      );

    await emitIntegrator("rk4");
    await emitIntegrator("fixed-euler");
    await emitIntegrator("rk4");

    expect(emittedIntegrators()).toEqual(["rk4", "fixed-euler", "rk4"]);
  });

  it("P4.9 — ECEF gravity model emits firing-frame -> WGS-84 -> firing-frame", async () => {
    const wrapper = mount(GncSimSettingsGate, {
      props: {
        hasLaunchLatitude: true,
        integrationFrame: "ecef",
        initial: {
          integrator: "rk4",
          dtS: 0.01,
          durationS: 1,
          roundEarthGravityModel: "firing_frame_j2",
          earthRotationMode: "full",
        },
      },
    });
    const gravityModel = wrapper.get(
      '[data-testid="gnc-sim-gate-gravity-model"]',
    );
    const confirm = wrapper.get('[data-testid="gnc-sim-gate-confirm"]');

    const emitGravityModel = async (value: "firing_frame_j2" | "wgs84_j2") => {
      await gravityModel.setValue(value);
      await confirm.trigger("click");
    };
    const emittedGravityModels = () =>
      (wrapper.emitted("confirm") ?? []).map(
        ([payload]) =>
          (
            payload as {
              roundEarthGravityModel: "firing_frame_j2" | "wgs84_j2";
            }
          ).roundEarthGravityModel,
      );

    await emitGravityModel("firing_frame_j2");
    await emitGravityModel("wgs84_j2");
    await emitGravityModel("firing_frame_j2");

    expect(emittedGravityModels()).toEqual([
      "firing_frame_j2",
      "wgs84_j2",
      "firing_frame_j2",
    ]);
  });

  it("renders the raised glow treatment used by the wizard field pages", () => {
    const wrapper = mount(GncSimSettingsGate);
    expect(
      wrapper.find('[data-testid="gnc-sim-settings-gate"]').classes().join(" "),
    ).toContain("bg-gradient-to-br");
    expect(
      wrapper.find('[data-testid="gnc-sim-settings-gate"]').classes().join(" "),
    ).toContain("0_0_48px");
    for (const testId of [
      "gnc-sim-gate-integrator-shell",
      "gnc-sim-gate-dt-shell",
      "gnc-sim-gate-duration-shell",
      "gnc-sim-gate-gravity-model-shell",
      "gnc-sim-gate-earth-rotation-shell",
    ]) {
      const classes = wrapper
        .find(`[data-testid="${testId}"]`)
        .classes()
        .join(" ");
      expect(classes).toContain("focus-within:ring-2");
      expect(classes).toContain("0_0_24px");
    }
    expect(
      wrapper.find('[data-testid="gnc-sim-gate-confirm"]').classes().join(" "),
    ).toContain("0_0_30px");
  });

  it("موافق emits an operator-edited 8 second duration exactly", async () => {
    const wrapper = mount(GncSimSettingsGate, {
      props: {
        hasLaunchLatitude: true,
        integrationFrame: "flat_ned",
        initial: {
          integrator: "rk4",
          dtS: 0.01,
          durationS: 30,
          earthRotationMode: "off",
        },
      },
    });
    const duration = wrapper.find('[data-testid="gnc-sim-gate-duration"]');
    expect(duration.attributes("min")).not.toBe("30");
    await duration.setValue(8);
    await wrapper.find('[data-testid="gnc-sim-gate-dt"]').setValue(0.002);
    await wrapper
      .find('[data-testid="gnc-sim-gate-earth-rotation"]')
      .setValue("coriolis");
    await wrapper.find('[data-testid="gnc-sim-gate-confirm"]').trigger("click");

    const emitted = wrapper.emitted("confirm");
    expect(emitted).toBeTruthy();
    expect(emitted![0][0]).toEqual({
      integrator: "rk4",
      dtS: 0.002,
      durationS: 8,
      roundEarthGravityModel: "firing_frame_j2",
      earthRotationMode: "coriolis",
    });
  });

  it("rejects a non-positive duration visibly instead of replacing it", async () => {
    const wrapper = mount(GncSimSettingsGate);
    const duration = wrapper.get('[data-testid="gnc-sim-gate-duration"]');
    await duration.setValue(0);

    expect(duration.attributes("aria-invalid")).toBe("true");
    expect(
      wrapper.get('[data-testid="gnc-sim-gate-duration-error"]').text(),
    ).toContain("greater than zero");
    const confirm = wrapper.get('[data-testid="gnc-sim-gate-confirm"]');
    expect((confirm.element as HTMLButtonElement).disabled).toBe(true);
    await confirm.trigger("click");
    expect(wrapper.emitted("confirm")).toBeUndefined();
  });

  it("discloses a scheduler-forced dt refinement before reconfirmation", () => {
    const wrapper = mount(GncSimSettingsGate, {
      props: {
        schedulerAdjustedFromS: 0.01,
        initial: {
          integrator: "rk4",
          dtS: 0.001,
          durationS: 30,
          earthRotationMode: "off",
        },
      },
    });
    const notice = wrapper.get(
      '[data-testid="gnc-sim-gate-scheduler-dt-adjustment"]',
    );
    expect(notice.attributes("role")).toBe("alert");
    expect(notice.text()).toContain("0.01");
    expect(notice.text()).toContain("0.001");
  });

  it("fails closed when the signed scheduler ParameterStore contract is unavailable", async () => {
    const wrapper = mount(GncSimSettingsGate, {
      props: { schedulerContractError: "scheduler.guidance_rate_hz: missing" },
    });
    expect(
      wrapper
        .get('[data-testid="gnc-sim-gate-scheduler-contract-error"]')
        .text(),
    ).toContain("scheduler.guidance_rate_hz: missing");
    const confirm = wrapper.get('[data-testid="gnc-sim-gate-confirm"]');
    expect((confirm.element as HTMLButtonElement).disabled).toBe(true);
    await confirm.trigger("click");
    expect(wrapper.emitted("confirm")).toBeUndefined();
    await wrapper
      .get('[data-testid="gnc-sim-gate-scheduler-retry"]')
      .trigger("click");
    expect(wrapper.emitted("retry-scheduler")).toHaveLength(1);
  });

  it("disables Coriolis until the launch site latitude is known", async () => {
    const wrapper = mount(GncSimSettingsGate, {
      props: {
        integrationFrame: "flat_ned",
        initial: {
          integrator: "rk4",
          dtS: 0.01,
          durationS: 30,
          earthRotationMode: "coriolis",
        },
      },
    });
    const options = wrapper.findAll(
      '[data-testid="gnc-sim-gate-earth-rotation"] option',
    );
    const byValue = new Map(
      options.map((o) => [
        o.element.getAttribute("value"),
        o.element as HTMLOptionElement,
      ]),
    );
    expect(byValue.get("off")!.disabled).toBe(false);
    expect(byValue.get("coriolis")!.disabled).toBe(true);
    expect(byValue.get("full")!.disabled).toBe(true);

    await wrapper.find('[data-testid="gnc-sim-gate-confirm"]').trigger("click");
    expect(wrapper.emitted("confirm")![0][0]).toEqual({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      roundEarthGravityModel: "firing_frame_j2",
      earthRotationMode: "off",
    });
  });

  it("shows ECEF as full Coriolis + centrifugal and never as unsupported", async () => {
    const wrapper = mount(GncSimSettingsGate, {
      props: {
        hasLaunchLatitude: true,
        integrationFrame: "ecef",
        initial: {
          integrator: "rk4",
          dtS: 0.01,
          durationS: 60,
          // Legacy localStorage may still contain this stale value.
          earthRotationMode: "off",
        },
      },
    });
    const select = wrapper.find('[data-testid="gnc-sim-gate-earth-rotation"]');
    expect((select.element as HTMLSelectElement).value).toBe("full");
    expect((select.element as HTMLSelectElement).disabled).toBe(true);
    const full = select.find('option[value="full"]');
    const coriolis = select.find('option[value="coriolis"]');
    expect((full.element as HTMLOptionElement).disabled).toBe(false);
    expect(full.text()).toBe("Coriolis + centrifugal");
    expect(coriolis.text()).toContain("controlled by the ECEF Earth model");
    expect(coriolis.text()).not.toContain("requires launch latitude");
    expect(select.text()).not.toContain("not yet supported");
    const gravity = wrapper.find('[data-testid="gnc-sim-gate-gravity-model"]');
    expect((gravity.element as HTMLSelectElement).disabled).toBe(false);
    expect((gravity.element as HTMLSelectElement).value).toBe(
      "firing_frame_j2",
    );

    await wrapper.find('[data-testid="gnc-sim-gate-confirm"]').trigger("click");
    expect(wrapper.emitted("confirm")![0][0]).toMatchObject({
      earthRotationMode: "full",
    });
  });

  it("exposes WGS-84 J2 as a real ECEF alternative", async () => {
    const wrapper = mount(GncSimSettingsGate, {
      props: {
        hasLaunchLatitude: true,
        integrationFrame: "ecef",
      },
    });
    const gravity = wrapper.find('[data-testid="gnc-sim-gate-gravity-model"]');
    const options = gravity.findAll("option");
    expect(options.map((option) => option.attributes("value"))).toEqual([
      "firing_frame_j2",
      "wgs84_j2",
    ]);
    expect(options[0].text()).toContain("system default");
    const atmosphereAltitude = wrapper.find(
      '[data-testid="gnc-sim-gate-atmosphere-altitude-conversion"]',
    );
    expect(atmosphereAltitude.text()).toContain(
      "recovered firing-frame conversion",
    );
    expect(atmosphereAltitude.text()).toContain("enabled automatically");

    await gravity.setValue("wgs84_j2");
    expect(atmosphereAltitude.text()).toContain("WGS-84 geodetic conversion");
    await wrapper.find('[data-testid="gnc-sim-gate-confirm"]').trigger("click");
    expect(wrapper.emitted("confirm")![0][0]).toMatchObject({
      roundEarthGravityModel: "wgs84_j2",
    });
  });

  it("warns when ECEF lacks launch latitude without misreporting the mode", async () => {
    const wrapper = mount(GncSimSettingsGate, {
      props: { integrationFrame: "ecef" },
    });
    const confirm = wrapper.find('[data-testid="gnc-sim-gate-confirm"]');
    expect((confirm.element as HTMLButtonElement).disabled).toBe(false);
    expect(
      wrapper
        .find('[data-testid="gnc-sim-gate-earth-rotation-blocker"]')
        .exists(),
    ).toBe(true);
    await confirm.trigger("click");
    expect(wrapper.emitted("confirm")![0][0]).toMatchObject({
      earthRotationMode: "full",
    });
  });
});
