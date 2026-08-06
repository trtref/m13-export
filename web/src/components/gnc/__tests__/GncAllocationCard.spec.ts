// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncAllocationCard.spec.ts
//
// J-GNC-LIVE-LAB.2.B.6 — mount tests for the Allocation card. Pins
// the Rule #84 SSOT mirror (5 chips = RUNNABLE_ALLOCATION_BACKENDS)
// + the blended-only essentials + the q-crossover ordering validator
// (Rule #14 cross-language with Pydantic _q_crossover_ordering).

import { mount } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import GncAllocationCard from "../GncAllocationCard.vue";
import { finServoModelToActuatorOverride } from "@/composers/finServoModel";
import { useGncStore } from "@/stores/useGncStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useSimStore } from "@/stores/useSimStore";
import { freshRcsConfig } from "@/types/components";
import { makeFreshStage } from "@/types/vehicle";

// J-GNC-LIVE-LAB.ALLOC-HARDWARE — mock the actuator library so the
// in-card prefill dropdown renders deterministically under jsdom (no
// network). The shape mirrors `api/actuators.ts::ActuatorSpec`. The
// `fetchLibrary` resolves on the next microtask; tests that need the
// dropdown to be visible await `$nextTick` after mount.
const _fakeServoLibrary = {
  actuators: [
    {
      id: "hs-422",
      name: "HS-422 hobby servo",
      manufacturer: "Hitec",
      tau_servo_s: 0.04,
      delta_max_deg: 30,
      delta_min_deg: -30,
      rate_max_dps: 250,
      torque_max_Nm: 0.32,
    },
    {
      id: "epos4",
      name: "EPOS4 50/5",
      manufacturer: "maxon",
      tau_servo_s: 0.015,
      delta_max_deg: 90,
      delta_min_deg: -90,
      rate_max_dps: 1200,
      torque_max_Nm: 0.5,
    },
  ],
};
vi.mock("@/api/actuators", () => ({
  fetchLibrary: vi.fn(async () => _fakeServoLibrary),
}));

vi.mock("@/composables/useAlgorithmRegistry", async () => {
  const actual = await vi.importActual<
    typeof import("@/composables/useAlgorithmRegistry")
  >("@/composables/useAlgorithmRegistry");
  return {
    ...actual,
    useAlgorithmRegistry: () => ({
      algorithms: {
        get value() {
          // Exact mirror of RUNNABLE_ALLOCATION_BACKENDS.
          return [
            {
              id: "ballistic-passthrough",
              display_name: "Ballistic passthrough",
              availability: "available",
            },
            {
              id: "fins",
              display_name: "Aero fins",
              availability: "available",
            },
            {
              id: "tvc",
              display_name: "Thrust-vector control",
              availability: "available",
              allocation_configured_channels: ["tvc"],
              allocation_unavailable_reason:
                "TVC gimbal commands are not consumed by the simulator thrust plant",
            },
            {
              id: "rcs",
              display_name: "Reaction control",
              availability: "available",
              allocation_configured_channels: ["rcs"],
              allocation_requires_rcs_model: true,
            },
            {
              id: "blended",
              display_name: "Blended (q-crossover)",
              availability: "available",
              allocation_configured_channels: ["fins", "rcs"],
              allocation_requires_rcs_model: true,
            },
          ];
        },
      },
      boardIncompatibilityReason: () => null,
      actuatorIncompatibilityReason: () => null,
      launcherIncompatibilityReason: () => null,
    }),
  };
});

beforeEach(() => {
  if (typeof localStorage !== "undefined") localStorage.clear();
  setActivePinia(createPinia());
});

function enableCanonicalRcs(): void {
  useGncStore().update({
    actuators: {
      hasTVC: false,
      hasRCS: true,
      rcsConfig: freshRcsConfig(),
      finServoModel: null,
    },
  });
}

describe("GncAllocationCard — picker (Rule #84 SSOT mirror)", () => {
  it("renders all 5 runnable allocators as chips", () => {
    const w = mount(GncAllocationCard);
    expect(w.find('[data-chip="ballistic-passthrough"]').exists()).toBe(true);
    expect(w.find('[data-chip="fins"]').exists()).toBe(true);
    expect(w.find('[data-chip="tvc"]').exists()).toBe(true);
    expect(w.find('[data-chip="rcs"]').exists()).toBe(true);
    expect(w.find('[data-chip="blended"]').exists()).toBe(true);
  });

  it("chip click writes through to gnc.draft.allocation.backend", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    expect(gnc.draft.allocation?.backend).toBe("fins");
  });

  it("picking blended seeds the C++ canonical defaults (100/1000 Pa) so sliders never render NaN", async () => {
    const gnc = useGncStore();
    enableCanonicalRcs();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="blended"]').trigger("click");
    expect(gnc.draft.allocation?.blenderQLowPa).toBe(100);
    expect(gnc.draft.allocation?.blenderQHighPa).toBe(1000);
  });
});

describe("GncAllocationCard — per-backend essentials", () => {
  it("uses the engineering geometry in the hero position and preserves tuning fields below it", async () => {
    enableCanonicalRcs();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="blended"]').trigger("click");
    const visual = w.get('[data-testid="gnc-allocation-geometry"]').element;
    const qLow = w.get('[data-field="blender-q-low"]').element;
    expect(visual.getAttribute("data-state")).toBe("allocation-overview");
    expect(
      visual.compareDocumentPosition(qLow) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(w.find('[data-field="blender-q-high"]').exists()).toBe(true);
    expect(w.find('[data-field="fin-q-dyn-floor"]').exists()).toBe(true);
  });

  it("blended renders 2 q-crossover scalars + the explanation note", async () => {
    enableCanonicalRcs();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="blended"]').trigger("click");
    expect(w.find('[data-essentials="blended"]').exists()).toBe(true);
    expect(w.find('[data-field="blender-q-low"]').exists()).toBe(true);
    expect(w.find('[data-field="blender-q-high"]').exists()).toBe(true);
    expect(w.text()).toContain("Below the lower q, RCS owns");
  });

  it("rcs / ballistic render an honest placeholder note while TVC is blocked", async () => {
    // `fins` is no longer here — since J-FINALLOC-UI it owns real tunables
    // (q-floor + per-fin trim/scale) + a read-only mixing matrix.
    for (const id of ["rcs", "ballistic-passthrough"]) {
      if (typeof localStorage !== "undefined") localStorage.clear();
      setActivePinia(createPinia());
      if (id === "rcs") enableCanonicalRcs();
      const w = mount(GncAllocationCard);
      await w.find(`[data-chip="${id}"]`).trigger("click");
      expect(w.find(`[data-essentials="${id}"]`).exists()).toBe(true);
      // No scalars for these single-channel allocators.
      expect(w.find('[data-field="blender-q-low"]').exists()).toBe(false);
      expect(w.find('[data-field="blender-q-high"]').exists()).toBe(false);
      expect(w.find('[data-field="fin-q-dyn-floor"]').exists()).toBe(false);
    }
    if (typeof localStorage !== "undefined") localStorage.clear();
    setActivePinia(createPinia());
    const blocked = mount(GncAllocationCard).get('[data-chip="tvc"]');
    expect(blocked.attributes("disabled")).toBeDefined();
    expect(blocked.attributes("title")).toContain("not consumed");
  });
});

describe("GncAllocationCard — FinAllocator tunables + mixing matrix (J-FINALLOC-UI)", () => {
  it("fins renders the read-only mixing matrix (layout + location) + q-floor knob", async () => {
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    expect(w.find('[data-essentials="fin-tunables"]').exists()).toBe(true);
    expect(w.find('[data-state="mixing-matrix"]').exists()).toBe(true);
    // Layout is the canonical cruciform X; location falls back to Tail with no
    // vehicle loaded (both are read-only domain facts — Rule #103).
    expect(w.find('[data-fact="layout"]').text()).toContain("X");
    expect(w.find('[data-fact="location"]').exists()).toBe(true);
    expect(w.find('[data-field="fin-q-dyn-floor"]').exists()).toBe(true);
  });

  it("blended shows BOTH the q-crossover scalars AND the fin tunables (blended drives the fin leg)", async () => {
    enableCanonicalRcs();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="blended"]').trigger("click");
    expect(w.find('[data-field="blender-q-low"]').exists()).toBe(true);
    expect(w.find('[data-field="fin-q-dyn-floor"]').exists()).toBe(true);
    expect(w.find('[data-state="mixing-matrix"]').exists()).toBe(true);
  });

  it("q-floor input writes through to gnc.draft.allocation.finQDynFloorPa", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-field="fin-q-dyn-floor"]').setValue("120");
    expect(gnc.draft.allocation?.finQDynFloorPa).toBe(120);
  });

  it("advanced per-fin trim + scale inputs write through to the draft vectors", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-advanced="fin-trim-scale"]').exists()).toBe(true);
    await w.find('[data-field="fin-trim-0"]').setValue("2");
    await w.find('[data-field="fin-scale-1"]').setValue("0.8");
    expect(gnc.draft.allocation?.finDeltaTrimDeg?.[0]).toBe(2);
    expect(gnc.draft.allocation?.finDeltaScale?.[1]).toBe(0.8);
  });

  it("switching fins -> blended preserves the operator fin tuning (carry-forward)", async () => {
    const gnc = useGncStore();
    enableCanonicalRcs();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-field="fin-q-dyn-floor"]').setValue("200");
    await w.find('[data-action="change-selection"]').trigger("click");
    await w.find('[data-chip="blended"]').trigger("click");
    expect(gnc.draft.allocation?.finQDynFloorPa).toBe(200);
  });
});

describe("GncAllocationCard — mixing matrix layout + effectiveness (J-ACCELCAP-MIXMATRIX)", () => {
  it("layout FACT derives from the authored stages[0].finConfig (X vs +) — Rule #37, not hardcoded", async () => {
    const vehicle = useVehicleStore();
    // Authoring the cardinal '+' layout on Page 1.2 must surface here.
    vehicle.draft.stages = [{ ...makeFreshStage(0), finConfig: "+" }];
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    // '+' text appears (the exact i18n string carries the leading '+').
    expect(w.find('[data-fact="layout"]').text()).toContain("+");
    expect(w.find('[data-fact="layout"]').text()).not.toContain("X");
  });

  it("effectiveness panel is EMPTY (honest note) before any run resolves a live fin table", async () => {
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    expect(w.find('[data-state="mixing-effectiveness"]').exists()).toBe(false);
    expect(w.find('[data-state="mixing-effectiveness-empty"]').exists()).toBe(
      true,
    );
  });

  it("effectiveness panel shows the run-consumed slopes when the last run had a live fin table (Rule #36)", async () => {
    const sim = useSimStore();
    // Echo a completed run whose AeroReport resolved a live catalog fin table.
    sim.update({
      verdict: {
        aero: {
          source: "catalog_csv",
          fin_control_live: true,
          fin_cm_delta_per_rad: -17.49,
          fin_cn_delta_per_rad: 4.82,
          fin_yaw_moment_delta_per_rad: 17.49,
          fin_cl_delta_per_rad: -2.8,
          s_ref_m2: 0.01327,
          d_ref_m: 0.13,
        },
      } as unknown as import("@/types/sim").RunVerdict,
    });
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    expect(w.find('[data-state="mixing-effectiveness"]').exists()).toBe(true);
    expect(w.find('[data-fact="cm-delta"]').text()).toBe("-17.490");
    expect(w.find('[data-fact="cn-delta"]').text()).toBe("4.820");
    expect(w.find('[data-fact="yaw-moment-delta"]').text()).toBe("17.490");
    expect(w.find('[data-fact="cl-delta"]').text()).toBe("-2.800");
    expect(w.find('[data-fact="s-ref"]').text()).toBe("0.01327");
    expect(w.find('[data-fact="d-ref"]').text()).toBe("0.130");
    expect(w.find('[data-state="mixing-effectiveness-empty"]').exists()).toBe(
      false,
    );
  });

  it("an inert run (fin_control_live=false) still renders the honest empty note, not fabricated zeros", async () => {
    const sim = useSimStore();
    sim.update({
      verdict: {
        aero: {
          source: "synthetic",
          fin_control_live: false,
          fin_cm_delta_per_rad: null,
          fin_cn_delta_per_rad: null,
          fin_cl_delta_per_rad: null,
          s_ref_m2: null,
          d_ref_m: null,
        },
      } as unknown as import("@/types/sim").RunVerdict,
    });
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    expect(w.find('[data-state="mixing-effectiveness"]').exists()).toBe(false);
    expect(w.find('[data-state="mixing-effectiveness-empty"]').exists()).toBe(
      true,
    );
  });
});

describe("GncAllocationCard — q-crossover wire-through + validation (Rule #14)", () => {
  it("typing into the q-low input writes through to gnc.draft.allocation.blenderQLowPa", async () => {
    const gnc = useGncStore();
    enableCanonicalRcs();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="blended"]').trigger("click");
    await w.find('[data-field="blender-q-low"]').setValue("150");
    expect(gnc.draft.allocation?.blenderQLowPa).toBe(150);
  });

  it("typing into the q-high input writes through to gnc.draft.allocation.blenderQHighPa", async () => {
    const gnc = useGncStore();
    enableCanonicalRcs();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="blended"]').trigger("click");
    await w.find('[data-field="blender-q-high"]').setValue("1500");
    expect(gnc.draft.allocation?.blenderQHighPa).toBe(1500);
  });

  it('shows the "low >= high" validator warning when the operator inverts the order', async () => {
    enableCanonicalRcs();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="blended"]').trigger("click");
    // Default seed is {100, 1000}. Invert.
    await w.find('[data-field="blender-q-low"]').setValue("2000");
    expect(w.find('[data-state="blender-invalid"]').exists()).toBe(true);
    expect(w.find('[data-state="blender-invalid"]').text()).toContain(
      "strictly less than",
    );
  });

  it("hides the validator warning once the order is restored", async () => {
    enableCanonicalRcs();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="blended"]').trigger("click");
    await w.find('[data-field="blender-q-low"]').setValue("2000");
    expect(w.find('[data-state="blender-invalid"]').exists()).toBe(true);
    await w.find('[data-field="blender-q-low"]').setValue("100");
    expect(w.find('[data-state="blender-invalid"]').exists()).toBe(false);
  });
});

describe("GncAllocationCard — Change re-opens the picker + advanced", () => {
  it("clicking Change re-shows the picker, essentials hide", async () => {
    enableCanonicalRcs();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="blended"]').trigger("click");
    expect(w.find('[data-state="picker-open"]').exists()).toBe(false);
    await w.find('[data-action="change-selection"]').trigger("click");
    expect(w.find('[data-state="picker-open"]').exists()).toBe(true);
    expect(w.find('[data-essentials="blended"]').exists()).toBe(false);
  });

  it("keeps catalog allocation inspectable but blocks selection writes in read-only mode", async () => {
    const gnc = useGncStore();
    gnc.update({
      allocation: {
        backend: "fins",
        mixer: null,
        blenderQLowPa: null,
        blenderQHighPa: null,
      },
      actuators: null,
    });

    const w = mount(GncAllocationCard, { props: { readOnly: true } });

    const changeBtn = w.find('[data-action="change-selection"]');
    expect(changeBtn.exists()).toBe(true);
    expect(changeBtn.attributes("disabled")).toBeDefined();
    expect(changeBtn.attributes("data-change-disabled")).toBe("true");
    await changeBtn.trigger("click");
    expect(w.find('[data-state="picker-open"]').exists()).toBe(false);
    expect(
      w.find('[data-rule88-source="allocation-selection"]').text(),
    ).toContain("recommended_gnc.allocation");

    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-state="advanced-open"]').exists()).toBe(true);
    expect(w.find('[data-rule88-source="allocation-actuators"]').exists()).toBe(
      true,
    );
    expect(
      w.find('[data-rule88-source="allocation-actuators"]').text(),
    ).toContain("simulator generic defaults");
    expect(gnc.draft.actuators).toBeNull();
  });

  it("keeps actuator details expandable in read-only mode but blocks actuator edits", async () => {
    const gnc = useGncStore();
    const rcsConfig = freshRcsConfig();
    const originalTankVolume = rcsConfig.tank_volume_m3;
    gnc.update({
      allocation: {
        backend: "fins",
        mixer: null,
        blenderQLowPa: null,
        blenderQHighPa: null,
      },
      actuators: {
        hasTVC: false,
        hasRCS: true,
        rcsConfig,
        finServoModel: {
          tauServoS: 0.031,
          deltaMaxDeg: 20,
          deltaMinDeg: -20,
          rateMaxDps: 420,
        },
      },
    });

    const w = mount(GncAllocationCard, { props: { readOnly: true } });
    await w.find('[data-action="toggle-advanced"]').trigger("click");

    expect(
      w.find('[data-rule88-source="allocation-actuators"]').text(),
    ).toContain("recommended_gnc.actuator_model");
    expect(
      w.find('[data-field="toggle-hasTVC"]').attributes("disabled"),
    ).toBeDefined();
    expect(
      w.find('[data-field="toggle-hasRCS"]').attributes("disabled"),
    ).toBeDefined();
    expect(
      w.find('[data-field="fin-servo-tau-s"]').attributes("readonly"),
    ).toBeDefined();

    await w.find('[data-action="toggle-rcs-config"]').trigger("click");
    expect(w.find('[data-state="rcs-config-open"]').exists()).toBe(true);
    expect(
      w.find('[data-field="rcs-tank-volume-m3"]').attributes("readonly"),
    ).toBeDefined();
    await w.find('[data-field="rcs-tank-volume-m3"]').setValue("0.025");
    expect(gnc.draft.actuators?.rcsConfig?.tank_volume_m3).toBeCloseTo(
      originalTankVolume,
      6,
    );
  });

  it("advanced surfaces fin-servo model (τ + δ_max + δ_min + rate_max) in-card (Rule #94)", async () => {
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-field="fin-servo-tau-s"]').exists()).toBe(true);
    expect(w.find('[data-field="fin-servo-delta-max-deg"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-field="fin-servo-delta-min-deg"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-field="fin-servo-rate-max-dps"]').exists()).toBe(true);
    expect(w.find('[data-state="advanced-open"]').text()).not.toContain(
      "Open the Stage 3.5",
    );
  });

  it("editing the fin-servo τ writes through to gnc.draft.actuators.finServoModel", async () => {
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-field="fin-servo-tau-s"]').setValue(0.031);
    const gnc = (await import("@/stores/useGncStore")).useGncStore();
    expect(gnc.draft.actuators?.finServoModel?.tauServoS).toBeCloseTo(0.031, 4);
    expect(gnc.draft.actuators?.finServoModel?.source).toBe("custom");
  });

  it("preserves a catalog-authored model exactly until the operator explicitly forks it", async () => {
    const gnc = useGncStore();
    gnc.update({
      actuators: {
        hasTVC: false,
        hasRCS: false,
        rcsConfig: null,
        finServoModel: {
          source: "catalog",
          catalogRef: "recommended_gnc.actuator_model",
          tauServoS: 0.041,
          deltaMaxDeg: 22,
          deltaMinDeg: -18,
          rateMaxDps: 410,
        },
      },
    });
    const original = JSON.parse(
      JSON.stringify(gnc.draft.actuators?.finServoModel),
    );
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");

    expect(w.find('[data-source="catalog"]').attributes("aria-current")).toBe(
      "true",
    );
    expect(
      w.find('[data-field="fin-servo-tau-s"]').attributes("readonly"),
    ).toBeDefined();
    await w.find('[data-field="fin-servo-tau-s"]').setValue("0.01");
    expect(gnc.draft.actuators?.finServoModel).toEqual(original);

    await w.find('[data-source="custom"]').trigger("click");
    expect(gnc.draft.actuators?.finServoModel).toMatchObject({
      source: "custom",
      catalogRef: null,
      tauServoS: 0.041,
      deltaMaxDeg: 22,
      deltaMinDeg: -18,
      rateMaxDps: 410,
    });
    await w.find('[data-field="fin-servo-tau-s"]').setValue("0.01");
    expect(gnc.draft.actuators?.finServoModel?.tauServoS).toBeCloseTo(0.01, 4);
  });

  it("uses an explicit Ideal source: tau/rate are bypassed while hard stops remain editable", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-source="ideal"]').trigger("click");

    expect(gnc.draft.actuators?.finServoModel?.source).toBe("ideal");
    expect(w.find('[data-state="fin-servo-ideal"]').exists()).toBe(true);
    expect(
      w.find('[data-field="fin-servo-tau-s"]').attributes("readonly"),
    ).toBeDefined();
    expect(
      w.find('[data-field="fin-servo-rate-max-dps"]').attributes("readonly"),
    ).toBeDefined();
    expect(
      w.find('[data-field="fin-servo-delta-max-deg"]').attributes("readonly"),
    ).toBeUndefined();
    await w.find('[data-field="fin-servo-delta-max-deg"]').setValue("35");
    expect(gnc.draft.actuators?.finServoModel?.deltaMaxDeg).toBe(35);
  });

  it("P4.11 — fin-servo source reaches first_order -> ideal -> first_order", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-source="custom"]').trigger("click");

    const observedKinds = (): Array<"first_order" | "ideal" | undefined> => [
      finServoModelToActuatorOverride(gnc.draft.actuators?.finServoModel)?.kind,
    ];
    const kinds = observedKinds();
    await w.find('[data-source="ideal"]').trigger("click");
    kinds.push(
      finServoModelToActuatorOverride(gnc.draft.actuators?.finServoModel)?.kind,
    );
    await w.find('[data-source="custom"]').trigger("click");
    kinds.push(
      finServoModelToActuatorOverride(gnc.draft.actuators?.finServoModel)?.kind,
    );

    expect(kinds).toEqual(["first_order", "ideal", "first_order"]);
  });

  // ── J-GNC-LIVE-LAB.ALLOC-ADV-MORE — TVC + RCS status surface ──────

  it("TVC + RCS status badges reflect gnc.draft.actuators flags (absent by default)", async () => {
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-status="tvc"]').text()).toContain("absent");
    expect(w.find('[data-status="rcs"]').text()).toContain("absent");
  });

  it("flipping hasRCS shows the thruster count badge", async () => {
    const w = mount(GncAllocationCard);
    const gnc = (await import("@/stores/useGncStore")).useGncStore();
    gnc.update({
      actuators: {
        hasTVC: false,
        hasRCS: true,
        rcsConfig: {
          thrusters: [
            {
              name: "P",
              direction_body: [0, 1, 0],
              position_body: [-0.5, 0, 0],
              nominal_thrust_N: 10,
              specific_impulse_s: 220,
              min_pulse_width_s: 0.01,
            },
            {
              name: "N",
              direction_body: [0, -1, 0],
              position_body: [-0.5, 0, 0],
              nominal_thrust_N: 10,
              specific_impulse_s: 220,
              min_pulse_width_s: 0.01,
            },
          ],
          tank_volume_m3: 0.001,
          regulator_pressure_Pa: 7e6,
          shutoff_pressure_Pa: 5e6,
          tank_temperature_K: 293,
          gamma_adiabatic: 1.4,
          initial_propellant_mass_kg: 0.5,
        },
        finServoModel: null,
      },
    });
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-status="rcs"]').text()).toContain("2 thrusters");
    expect(w.find('[data-status="rcs"]').text()).not.toContain("absent");
  });

  it("blocks the TVC allocator because its command has no thrust-plant consumer", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    const tvc = w.get('[data-chip="tvc"]');
    expect(tvc.attributes("disabled")).toBeDefined();
    expect(tvc.attributes("title")).toContain("not consumed");
    await tvc.trigger("click");
    expect(gnc.draft.allocation).toBeNull();
  });

  it("blocks an RCS allocator whose enabled model is not the native six-command shape", async () => {
    const gnc = (await import("@/stores/useGncStore")).useGncStore();
    gnc.update({
      actuators: {
        hasTVC: false,
        hasRCS: true,
        rcsConfig: {
          thrusters: [],
          tank_volume_m3: 0,
          regulator_pressure_Pa: 0,
          shutoff_pressure_Pa: 0,
          tank_temperature_K: 293,
          gamma_adiabatic: 1.4,
          initial_propellant_mass_kg: 0,
        },
        finServoModel: null,
      },
    });
    const w = mount(GncAllocationCard);
    const rcs = w.get('[data-chip="rcs"]');
    expect(rcs.attributes("disabled")).toBeDefined();
    expect(rcs.attributes("title")).toContain("exactly 6");
  });

  it("allows RCS selection only after the canonical six-thruster plant exists", async () => {
    enableCanonicalRcs();
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    const rcs = w.get('[data-chip="rcs"]');
    expect(rcs.attributes("disabled")).toBeUndefined();
    await rcs.trigger("click");
    expect(gnc.draft.allocation?.backend).toBe("rcs");
  });

  it("active prop paints the cyan accent", () => {
    const w = mount(GncAllocationCard, { props: { active: true } });
    expect(w.find('[data-active-edge="true"]').exists()).toBe(true);
  });
});

// ── J-GNC-LIVE-LAB.ALLOC-HARDWARE — toggles + rcsConfig + library ───

describe("GncAllocationCard — hardware toggles (TVC/RCS)", () => {
  it("renders the TVC + RCS toggle checkboxes under the Rule #94 surface tag once Advanced is open", async () => {
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    const section = w.find('[data-section="hardware-toggles"]');
    expect(section.exists()).toBe(true);
    expect(section.attributes("data-rule94-surface")).toBe(
      "allocation-hardware-toggles",
    );
    expect(w.find('[data-field="toggle-hasTVC"]').exists()).toBe(true);
    expect(w.find('[data-field="toggle-hasRCS"]').exists()).toBe(true);
  });

  it("does not allow a new TVC hardware claim while the plant channel is unavailable", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    const toggle = w.get('[data-field="toggle-hasTVC"]');
    expect(toggle.attributes("disabled")).toBeDefined();
    await toggle.setValue(true);
    expect(gnc.draft.actuators?.hasTVC ?? false).toBe(false);
  });

  it("toggling RCS ON seeds the canonical 6-thruster rcsConfig", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-field="toggle-hasRCS"]').setValue(true);
    expect(gnc.draft.actuators?.hasRCS).toBe(true);
    expect(gnc.draft.actuators?.rcsConfig?.thrusters.length).toBe(6);
    const names =
      gnc.draft.actuators?.rcsConfig?.thrusters.map((t) => t.name) ?? [];
    expect(names).toEqual([
      "roll-positive",
      "roll-negative",
      "pitch-positive",
      "pitch-negative",
      "yaw-positive",
      "yaw-negative",
    ]);
  });

  it("toggling RCS OFF preserves the rcsConfig but clears hasRCS (Rule #20 — operator can re-enable without re-authoring)", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-field="toggle-hasRCS"]').setValue(true);
    await w.find('[data-field="toggle-hasRCS"]').setValue(false);
    expect(gnc.draft.actuators?.hasRCS).toBe(false);
    // rcsConfig stays — operator can re-toggle without losing edits.
    expect(gnc.draft.actuators?.rcsConfig?.thrusters.length).toBe(6);
  });
});

describe("GncAllocationCard — rcsConfig editor", () => {
  it("rcsConfig section is hidden when hasRCS=false (Rule #16 — no UI theatre)", async () => {
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-section="rcs-config"]').exists()).toBe(false);
  });

  it("rcsConfig section appears + collapsed when hasRCS=true; toggle reveals 6 tank fields + 6 thruster rows", async () => {
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-field="toggle-hasRCS"]').setValue(true);
    // Section visible + toggle collapsed by default.
    expect(w.find('[data-section="rcs-config"]').exists()).toBe(true);
    const toggle = w.find('[data-action="toggle-rcs-config"]');
    expect(toggle.exists()).toBe(true);
    expect(toggle.attributes("aria-expanded")).toBe("false");
    expect(w.find('[data-state="rcs-config-open"]').exists()).toBe(false);
    // Open the editor.
    await toggle.trigger("click");
    expect(toggle.attributes("aria-expanded")).toBe("true");
    expect(w.find('[data-state="rcs-config-open"]').exists()).toBe(true);
    // 6 tank fields + the fixed six-command allocator shape.
    expect(w.find('[data-field="rcs-tank-volume-m3"]').exists()).toBe(true);
    expect(w.find('[data-field="rcs-regulator-pa"]').exists()).toBe(true);
    expect(w.find('[data-field="rcs-shutoff-pa"]').exists()).toBe(true);
    expect(w.find('[data-field="rcs-tank-k"]').exists()).toBe(true);
    expect(w.find('[data-field="rcs-gamma"]').exists()).toBe(true);
    expect(w.find('[data-field="rcs-prop-mass-kg"]').exists()).toBe(true);
    expect(w.findAll("[data-thruster-row]").length).toBe(6);
  });

  it("editing a tank field writes through to gnc.draft.actuators.rcsConfig.tank_volume_m3", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-field="toggle-hasRCS"]').setValue(true);
    await w.find('[data-action="toggle-rcs-config"]').trigger("click");
    await w.find('[data-field="rcs-tank-volume-m3"]').setValue("0.025");
    expect(gnc.draft.actuators?.rcsConfig?.tank_volume_m3).toBeCloseTo(
      0.025,
      4,
    );
  });

  it("editing a thruster field writes through to that specific thruster (index-stable mapping)", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-field="toggle-hasRCS"]').setValue(true);
    await w.find('[data-action="toggle-rcs-config"]').trigger("click");
    await w.find('[data-field="rcs-thrust-roll-positive"]').setValue("25");
    const thrusters = gnc.draft.actuators?.rcsConfig?.thrusters ?? [];
    const rollPositive = thrusters.find((t) => t.name === "roll-positive");
    expect(rollPositive?.nominal_thrust_N).toBeCloseTo(25, 2);
    // Sibling thrusters untouched (cross-field invariant).
    const rollNegative = thrusters.find((t) => t.name === "roll-negative");
    expect(rollNegative?.nominal_thrust_N).not.toBeCloseTo(25, 2);
  });

  it("reset button restores the canonical 6-thruster default after operator edits", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-field="toggle-hasRCS"]').setValue(true);
    await w.find('[data-action="toggle-rcs-config"]').trigger("click");
    await w.find('[data-field="rcs-thrust-roll-positive"]').setValue("999");
    await w.find('[data-action="reset-rcs-config"]').trigger("click");
    const thr = gnc.draft.actuators?.rcsConfig?.thrusters.find(
      (t) => t.name === "roll-positive",
    );
    // Default is 10 N, NOT 999.
    expect(thr?.nominal_thrust_N).toBeCloseTo(10, 1);
  });
});

describe("GncAllocationCard — actuator library prefill", () => {
  it("library prefill dropdown renders after fetchLibrary resolves (Rule #23 reuse — same registry Page 3.5 uses)", async () => {
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    // Microtask flush so the onMounted async fetch resolves.
    await new Promise((resolve) => setTimeout(resolve, 0));
    await w.vm.$nextTick();
    const select = w.find('[data-field="servo-library-picker"]');
    expect(select.exists()).toBe(true);
    // 2 parts in the fake library + 1 "— pick a measured servo —" placeholder.
    expect(select.findAll("option").length).toBe(3);
  });

  it("picking a library part overwrites all 4 fin-servo scalars in a single gnc.update (Rule #20)", async () => {
    const gnc = useGncStore();
    const w = mount(GncAllocationCard);
    await w.find('[data-chip="fins"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await new Promise((resolve) => setTimeout(resolve, 0));
    await w.vm.$nextTick();
    await w.find('[data-field="servo-library-picker"]').setValue("epos4");
    // All 4 scalars now match the EPOS4 fake spec.
    expect(gnc.draft.actuators?.finServoModel?.tauServoS).toBeCloseTo(0.015, 4);
    expect(gnc.draft.actuators?.finServoModel?.deltaMaxDeg).toBeCloseTo(90, 1);
    expect(gnc.draft.actuators?.finServoModel?.deltaMinDeg).toBeCloseTo(-90, 1);
    expect(gnc.draft.actuators?.finServoModel?.rateMaxDps).toBeCloseTo(1200, 1);
    expect(gnc.draft.actuators?.finServoModel?.source).toBe("catalog");
    expect(gnc.draft.actuators?.finServoModel?.catalogRef).toBe(
      "actuator_library:epos4",
    );
    expect(
      w.find('[data-field="fin-servo-rate-max-dps"]').attributes("readonly"),
    ).toBeDefined();
  });
});
