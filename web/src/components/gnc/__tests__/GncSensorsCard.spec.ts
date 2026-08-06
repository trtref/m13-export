// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncSensorsCard.spec.ts
//
// J-GNC-LIVE-LAB.2.B.7 — mount tests for the Sensors card. Pins:
//   * Realism mode picker (3 modes — `ideal`/`library`/`custom`).
//   * Per-phase × per-sensor matrix (3 × 4 = 12 cells, IMU
//     backbone-locked).
//   * Noise multiplier sliders (4 — `imu`/`gps`/`baro`/`mag`).
//   * Shared composables (`useNavSensorGateInert` +
//     `useNoiseMultiplierInert*`) drive the inert banners + the
//     slider greying. Mocked here so tests stay deterministic.

import { mount } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { computed } from "vue";

import GncSensorsCard from "../GncSensorsCard.vue";
import { useGncStore } from "@/stores/useGncStore";

// Mock the shared composables so each test controls the inert
// reasoning without touching the nav store directly. Default: no
// inert state (clean baseline).
let __mockPhaseGateInert = false;
let __mockNoiseMultiplierInertSliderIds: string[] = [];
let __mockNavBackendName: string | null = null;

vi.mock("@/composables/useNavSensorGateInert", () => ({
  useNavSensorGateInert: () => computed(() => __mockPhaseGateInert),
  useNavSensorGateBackendName: () => computed(() => __mockNavBackendName),
}));

vi.mock("@/composables/useNoiseMultiplierInert", () => ({
  useNoiseMultiplierInert: () =>
    computed(() => ({
      hasInertSliders: __mockNoiseMultiplierInertSliderIds.length > 0,
      inertSliderIds: __mockNoiseMultiplierInertSliderIds,
      consumedSliderIds: [],
      backendName: __mockNavBackendName,
      recommendedBackends: [],
      reason: null,
    })),
  useNoiseMultiplierInertForSlider: () => {
    const inertSet = new Set(__mockNoiseMultiplierInertSliderIds);
    return computed(() => (kind: string) => inertSet.has(kind));
  },
}));

// J-GNC-LIVE-LAB.SENSORS-EXPERT — mock the sensor library so the lazy
// fetch in `ensureLibraryLoaded` returns a deterministic shape under
// jsdom (no network). Each test that needs the catalog populated
// awaits `flushPromises` after the mode-flip click that triggers the
// fetch. Bit-exact mirror of the api/sensors.ts SensorLibraryResponse
// shape (only the 4 kinds we actually exercise).
const _fakeLibrary = {
  sensors: {
    imu: [
      {
        id: "bmi088",
        name: "BMI088",
        manufacturer: "Bosch",
        kind: "imu",
        gyro_noise_density_dps_rthz: 0.014,
        accel_noise_density_ug_rthz: 175,
        gyro_bias_stability_dph: 2,
        accel_bias_stability_mg: 0.4,
        gyro_dynamic_range_dps: 2000,
        accel_dynamic_range_g: 24,
        bandwidth_hz: 280,
        update_rate_hz: 2000,
      },
    ],
    gps: [
      {
        id: "zedf9p",
        name: "ZED-F9P",
        manufacturer: "u-blox",
        kind: "gps",
        pos_noise_m: 0.01,
        vel_noise_mps: 0.005,
        update_rate_hz: 10,
      },
    ],
    baro: [
      {
        id: "bmp388",
        name: "BMP388",
        manufacturer: "Bosch",
        kind: "baro",
        noise_rms_pa: 1.5,
        update_rate_hz: 200,
      },
    ],
    mag: [
      {
        id: "rm3100",
        name: "RM3100",
        manufacturer: "PNI",
        kind: "mag",
        noise_rms_nt: 13,
        update_rate_hz: 220,
      },
    ],
  },
};
vi.mock("@/api/sensors", () => ({
  fetchSensorLibrary: vi.fn(async () => _fakeLibrary),
}));

beforeEach(() => {
  if (typeof localStorage !== "undefined") localStorage.clear();
  setActivePinia(createPinia());
  __mockPhaseGateInert = false;
  __mockNoiseMultiplierInertSliderIds = [];
  __mockNavBackendName = null;
});

// ── Realism mode picker ──────────────────────────────────────────────

describe("GncSensorsCard — realism mode picker", () => {
  it("renders 3 mode chips (ideal/library/custom)", () => {
    const w = mount(GncSensorsCard);
    expect(w.find('[data-mode="ideal"]').exists()).toBe(true);
    expect(w.find('[data-mode="library"]').exists()).toBe(true);
    expect(w.find('[data-mode="custom"]').exists()).toBe(true);
  });

  it("default seed has mode=ideal — the ideal chip is active", () => {
    const w = mount(GncSensorsCard);
    expect(w.find('[data-mode="ideal"]').classes()).toContain("border-accent");
    expect(w.find('[data-mode="ideal"]').classes()).toContain(
      "bg-accent/[0.18]",
    );
    expect(w.find('[data-mode="ideal"]').attributes("data-selected")).toBe(
      "true",
    );
  });

  it("picking library writes through to gnc.draft.sensors.mode + surfaces the chip catalog section", async () => {
    const gnc = useGncStore();
    const w = mount(GncSensorsCard);
    await w.find('[data-mode="library"]').trigger("click");
    expect(gnc.draft.sensors?.mode).toBe("library");
    expect(w.find('[data-mode="library"]').attributes("data-selected")).toBe(
      "true",
    );
    expect(w.find('[data-mode="library"]').classes()).toContain(
      "bg-accent/[0.18]",
    );
    expect(gnc.draft.sensors?.imu?.chipRef).toBe("bmi088");
    expect(gnc.draft.sensors?.gps?.chipRef).toBe("ublox-zed-f9p");
    expect(gnc.draft.sensors?.baro?.chipRef).toBe("bmp388");
    expect(gnc.draft.sensors?.mag?.chipRef).toBe("bmm150");
    // J-GNC-LIVE-LAB.SENSORS-EXPERT — the legacy `mode-placeholder`
    // pointing operators to Page 3.1 is replaced by the in-card chip
    // catalog section, marked with the Rule #94 progressive-disclosure
    // surface tag.
    const section = w.find('[data-section="chip-catalog"]');
    expect(section.exists()).toBe(true);
    expect(section.attributes("data-rule94-surface")).toBe(
      "sensors-chip-catalog",
    );
  });

  it("keeps the selected mode visually obvious in read-only catalog mode", () => {
    const w = mount(GncSensorsCard, { props: { readOnly: true } });
    const ideal = w.find('[data-mode="ideal"]');
    expect(ideal.attributes("disabled")).toBeDefined();
    expect(ideal.attributes("data-selected")).toBe("true");
    expect(ideal.classes()).toContain("border-accent");
    expect(ideal.classes()).toContain("bg-accent/[0.18]");
    expect(ideal.classes()).toContain("disabled:bg-accent/[0.18]");

    expect(w.find('[data-mode="library"]').attributes("data-selected")).toBe(
      "false",
    );
  });

  it("ideal mode hides the chip catalog section (Rule #16 — ideal rejects chip refs server-side)", () => {
    const w = mount(GncSensorsCard);
    expect(w.find('[data-section="chip-catalog"]').exists()).toBe(false);
  });
});

// ── Per-phase × per-sensor matrix ────────────────────────────────────

describe("GncSensorsCard — per-phase × per-sensor matrix", () => {
  it("renders all 12 cells (3 phases × 4 sensors)", () => {
    const w = mount(GncSensorsCard);
    for (const phase of ["boost", "coast", "terminal"]) {
      for (const kind of ["imu", "gps", "baro", "mag"]) {
        expect(w.find(`[data-cell="${phase}-${kind}"]`).exists()).toBe(true);
      }
    }
  });

  it("default seed: IMU TRUE every phase, GPS/Baro/Mag vary per phase", () => {
    const w = mount(GncSensorsCard);
    // IMU always active.
    for (const phase of ["boost", "coast", "terminal"]) {
      expect(
        w.find(`[data-cell="${phase}-imu"]`).attributes("data-active"),
      ).toBe("true");
    }
    // Boost: GPS=off, Baro=on, Mag=off (legacy default).
    expect(w.find('[data-cell="boost-gps"]').attributes("data-active")).toBe(
      "false",
    );
    expect(w.find('[data-cell="boost-baro"]').attributes("data-active")).toBe(
      "true",
    );
    expect(w.find('[data-cell="boost-mag"]').attributes("data-active")).toBe(
      "false",
    );
  });

  it("IMU backbone is locked — clicking it does NOT toggle (simulator requires it)", async () => {
    const gnc = useGncStore();
    const w = mount(GncSensorsCard);
    // Force-seed the sensors so we can observe non-mutation.
    await w.find('[data-mode="library"]').trigger("click");
    await w.find('[data-mode="ideal"]').trigger("click");
    expect(gnc.draft.sensors?.perPhase.boost.imu).toBe(true);
    // Try to click — disabled button, but ensure even bypass keeps it true.
    const imuCell = w.find('[data-cell="boost-imu"]');
    expect(imuCell.attributes("disabled")).toBeDefined();
    expect(imuCell.attributes("title")).toContain("backbone");
    await imuCell.trigger("click");
    expect(gnc.draft.sensors?.perPhase.boost.imu).toBe(true);
  });

  it("toggling a non-backbone cell flips its state in gnc.draft.sensors", async () => {
    const gnc = useGncStore();
    const w = mount(GncSensorsCard);
    // Default: boost.gps = false.
    await w.find('[data-cell="boost-gps"]').trigger("click");
    expect(gnc.draft.sensors?.perPhase.boost.gps).toBe(true);
    // Toggle back.
    await w.find('[data-cell="boost-gps"]').trigger("click");
    expect(gnc.draft.sensors?.perPhase.boost.gps).toBe(false);
  });

  it("shows the phase-gate inert banner when the shared composable returns true", () => {
    __mockPhaseGateInert = true;
    __mockNavBackendName = "truth";
    useGncStore().update({ navigation: { backend: "truth" } as never });
    const w = mount(GncSensorsCard);
    expect(w.find('[data-state="phase-gate-banner"]').exists()).toBe(true);
    expect(w.find('[data-state="phase-gate-banner"]').text()).toContain(
      "truth",
    );
  });

  it("hides the phase-gate inert banner when the composable returns false", () => {
    __mockPhaseGateInert = false;
    const w = mount(GncSensorsCard);
    expect(w.find('[data-state="phase-gate-banner"]').exists()).toBe(false);
  });

  it("keeps inert and backbone cells readable while still disabled", () => {
    __mockNavBackendName = "truth";
    useGncStore().update({ navigation: { backend: "truth" } as never });
    const w = mount(GncSensorsCard);

    const backbone = w.find('[data-cell="boost-imu"]');
    expect(backbone.attributes("disabled")).toBeDefined();
    expect(backbone.classes()).toContain("opacity-100");
    expect(backbone.classes().join(" ")).not.toMatch(/opacity-(40|50|70)/);

    const inert = w.find('[data-cell="boost-gps"]');
    expect(inert.attributes("disabled")).toBeDefined();
    expect(inert.attributes("data-inert")).toBe("true");
    expect(inert.classes()).toContain("text-warning-foreground");
    expect(inert.classes()).toContain("opacity-100");
    expect(inert.classes().join(" ")).not.toMatch(/opacity-(40|50|70)/);
  });
});

// ── Noise multiplier sliders ─────────────────────────────────────────

describe("GncSensorsCard — noise multiplier sliders", () => {
  it("renders 4 sliders (imu/gps/baro/mag)", () => {
    const w = mount(GncSensorsCard);
    for (const kind of ["imu", "gps", "baro", "mag"]) {
      expect(w.find(`[data-field="multiplier-${kind}"]`).exists()).toBe(true);
    }
  });

  it("default seed: every slider at ×1.00", () => {
    const w = mount(GncSensorsCard);
    for (const kind of ["imu", "gps", "baro", "mag"]) {
      const input = w.find(`[data-field="multiplier-${kind}"]`)
        .element as HTMLInputElement;
      expect(Number(input.value)).toBeCloseTo(1.0, 2);
    }
  });

  it("slider input writes through to gnc.draft.sensors.noiseMultipliers", async () => {
    const gnc = useGncStore();
    const w = mount(GncSensorsCard);
    await w.find('[data-field="multiplier-gps"]').setValue(2.5);
    expect(gnc.draft.sensors?.noiseMultipliers.gps).toBeCloseTo(2.5, 2);
  });

  it("clamps values above 10 (server-side validator MAX is 10.0)", async () => {
    const gnc = useGncStore();
    const w = mount(GncSensorsCard);
    await w.find('[data-field="multiplier-baro"]').setValue(50);
    expect(gnc.draft.sensors?.noiseMultipliers.baro).toBeCloseTo(10.0, 2);
  });

  it("clamps values below 0.05 (server-side validator floor — never let 0 reach the wire)", async () => {
    const gnc = useGncStore();
    const w = mount(GncSensorsCard);
    await w.find('[data-field="multiplier-mag"]').setValue(0);
    expect(gnc.draft.sensors?.noiseMultipliers.mag).toBeCloseTo(0.05, 2);
  });

  it("shows the noise-multiplier inert banner + keeps disabled sliders readable (Rule #41 RULE41-EXT)", () => {
    __mockNoiseMultiplierInertSliderIds = ["baro", "mag"];
    __mockNavBackendName = "noisy";
    const w = mount(GncSensorsCard);
    expect(w.find('[data-state="multiplier-inert-banner"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-state="multiplier-inert-banner"]').text()).toContain(
      "noisy",
    );
    // baro + mag inert.
    expect(
      w.find('[data-field="multiplier-baro"]').attributes("data-inert"),
    ).toBe("true");
    expect(
      w.find('[data-field="multiplier-mag"]').attributes("data-inert"),
    ).toBe("true");
    expect(
      w.find('[data-field="multiplier-baro"]').attributes("disabled"),
    ).toBeDefined();
    expect(
      w.find('[data-multiplier-row="baro"]').attributes("data-inert-row"),
    ).toBe("true");
    expect(w.find('[data-multiplier-row="baro"] label').classes()).toContain(
      "text-warning-foreground",
    );
    expect(w.find('[data-multiplier-row="baro"] span').classes()).toContain(
      "text-warning-foreground",
    );
    expect(
      w.find('[data-field="multiplier-baro"]').classes(),
    ).toContain("disabled:opacity-100");
    expect(
      w.find('[data-multiplier-row="baro"]').classes().join(" "),
    ).not.toMatch(/opacity-(40|50|70)/);
    // gps + imu live.
    expect(
      w.find('[data-field="multiplier-gps"]').attributes("data-inert"),
    ).toBeUndefined();
    expect(
      w.find('[data-field="multiplier-imu"]').attributes("data-inert"),
    ).toBeUndefined();
  });

  it("hides the inert banner when no slider is inert", () => {
    __mockNoiseMultiplierInertSliderIds = [];
    const w = mount(GncSensorsCard);
    expect(w.find('[data-state="multiplier-inert-banner"]').exists()).toBe(
      false,
    );
  });
});

// ── Summary + active prop ─────────────────────────────────────────────

describe("GncSensorsCard — summary + active prop", () => {
  it("summary mirrors the mode + per-phase active counts (Rule #36 honest)", () => {
    const w = mount(GncSensorsCard);
    // Default: ideal mode + boost=2 (imu+baro), coast=4 (imu+gps+baro+mag), terminal=2 (imu+gps).
    expect(w.find('[data-state="summary"]').text()).toContain("ideal");
    expect(w.find('[data-state="summary"]').text()).toContain("B2/C4/T2");
  });

  it("active prop paints the cyan accent edge", () => {
    const w = mount(GncSensorsCard, { props: { active: true } });
    expect(w.find('[data-active-edge="true"]').exists()).toBe(true);
  });
});

// ── Inspector visual structure ───────────────────────────────────────

describe("GncSensorsCard — professional inspector layout", () => {
  it("splits the dense editor into compact titled sections with icon-only overrides", async () => {
    const w = mount(GncSensorsCard, { props: { active: true } });

    expect(w.find('[data-layout-section="phase-use"]').exists()).toBe(true);
    expect(w.find('[data-layout-section="noise-injection"]').exists()).toBe(
      true,
    );

    await w.find('[data-mode="library"]').trigger("click");

    expect(w.find('[data-layout-section="sensor-parts"]').exists()).toBe(true);
    expect(w.find('[data-list="sensor-parts"]').exists()).toBe(true);

    const overrideToggle = w.find('[data-action="toggle-override-imu"]');
    expect(overrideToggle.exists()).toBe(true);
    expect(overrideToggle.attributes("aria-label")).toContain("Overrides");
    expect(overrideToggle.classes()).toContain("w-7");
    expect(overrideToggle.find("span.sr-only").exists()).toBe(true);
  });
});

// ── J-GNC-LIVE-LAB.SENSORS-EXPERT — chip catalog + override editor ──

describe("GncSensorsCard — chip catalog (library + custom modes)", () => {
  it("chip catalog stays hidden in ideal mode (Rule #16 — ideal rejects chip refs server-side)", () => {
    const w = mount(GncSensorsCard);
    expect(w.find('[data-section="chip-catalog"]').exists()).toBe(false);
  });

  it("flipping to library renders 4 chip-row blocks (imu/gps/baro/mag) under the Rule #94 surface tag", async () => {
    const w = mount(GncSensorsCard);
    await w.find('[data-mode="library"]').trigger("click");
    expect(w.find('[data-section="chip-catalog"]').exists()).toBe(true);
    expect(w.find('[data-chip-row="imu"]').exists()).toBe(true);
    expect(w.find('[data-chip-row="gps"]').exists()).toBe(true);
    expect(w.find('[data-chip-row="baro"]').exists()).toBe(true);
    expect(w.find('[data-chip-row="mag"]').exists()).toBe(true);
  });

  it("keeps disabled chip selectors readable while the library loads", async () => {
    const { fetchSensorLibrary } = await import("@/api/sensors");
    const fetchSpy = vi.mocked(fetchSensorLibrary);
    fetchSpy.mockImplementationOnce(
      () => new Promise(() => undefined) as ReturnType<typeof fetchSensorLibrary>,
    );

    const w = mount(GncSensorsCard);
    await w.find('[data-mode="library"]').trigger("click");

    const select = w.find('[data-field="chip-imu"]');
    expect(select.attributes("disabled")).toBeDefined();
    expect(select.classes()).toContain("disabled:opacity-100");
    expect(select.classes()).toContain("disabled:text-text-primary");
    expect(select.classes().join(" ")).not.toMatch(
      /disabled:opacity-50|opacity-(40|50|70)/,
    );
  });

  it("read-only catalog mode allows opening sensor details but blocks data edits", async () => {
    const gnc = useGncStore();
    gnc.update({
      sensors: {
        mode: "library",
        perPhase: {
          boost: { imu: true, gps: false, baro: true, mag: true },
          coast: { imu: true, gps: true, baro: true, mag: true },
          terminal: { imu: true, gps: true, baro: false, mag: false },
        },
        noiseMultipliers: { imu: 1, gps: 1, baro: 1, mag: 1 },
        imu: { chipRef: "bmi088", overrides: null },
        gps: { chipRef: "zedf9p", overrides: null },
        baro: { chipRef: "bmp388", overrides: null },
        mag: { chipRef: "rm3100", overrides: null },
        faults: null,
      },
    });

    const w = mount(GncSensorsCard, { props: { readOnly: true } });
    await new Promise((resolve) => setTimeout(resolve, 0));
    await w.vm.$nextTick();

    const modeCustom = w.find('[data-mode="custom"]');
    expect(modeCustom.attributes("disabled")).toBeDefined();
    await modeCustom.trigger("click");
    expect(gnc.draft.sensors?.mode).toBe("library");

    const select = w.find('[data-field="chip-imu"]');
    expect(select.attributes("disabled")).toBeDefined();
    (select.element as HTMLSelectElement).value = "";
    await select.trigger("change");
    expect(gnc.draft.sensors?.imu?.chipRef).toBe("bmi088");

    const toggle = w.find('[data-action="toggle-override-imu"]');
    expect(toggle.attributes("disabled")).toBeUndefined();
    expect(toggle.attributes("data-readonly-inspect")).toBe("true");
    expect(toggle.attributes("title")).toContain("Inspect");
    await toggle.trigger("click");
    expect(toggle.attributes("aria-expanded")).toBe("true");
    expect(w.find('[data-state="override-open-imu"]').exists()).toBe(true);
    expect(w.find('[data-state="baseline-source-imu"]').text()).toContain(
      "Source: sensor library · BMI088",
    );
    expect(w.find('[data-state="baseline-source-imu"]').text()).toContain(
      "rocket catalog stores the chip reference",
    );

    const override = w.find(
      '[data-field="override-imu-gyroNoiseDensityDpsRtHz"]',
    );
    expect(override.attributes("disabled")).toBeDefined();
    await override.trigger("input");
    expect(gnc.draft.sensors?.imu?.overrides ?? null).toBeNull();

    const cell = w.find('[data-cell="boost-gps"]');
    expect(cell.attributes("disabled")).toBeDefined();
    await cell.trigger("click");
    expect(gnc.draft.sensors?.perPhase.boost.gps).toBe(false);

    const multiplier = w.find('[data-field="multiplier-gps"]');
    expect(multiplier.attributes("disabled")).toBeDefined();
    (multiplier.element as HTMLInputElement).value = "2.5";
    await multiplier.trigger("input");
    expect(gnc.draft.sensors?.noiseMultipliers.gps).toBe(1);
  });

  it("flipping to library triggers fetchSensorLibrary lazy fetch (verified via the mock call count)", async () => {
    const { fetchSensorLibrary } = await import("@/api/sensors");
    const fetchSpy = vi.mocked(fetchSensorLibrary);
    fetchSpy.mockClear();
    const w = mount(GncSensorsCard);
    expect(fetchSpy).not.toHaveBeenCalled(); // ideal mode shouldn't fetch
    await w.find('[data-mode="library"]').trigger("click");
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    // Flipping again to custom must NOT re-fetch (library is cached).
    await w.find('[data-mode="custom"]').trigger("click");
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it("eager-fetches the library on mount when the draft ALREADY arrives in library mode (catalog projection — no mode click)", async () => {
    // Regression: a Qabthah1-style catalog draft lands with mode='library'
    // + chipRef=bmi088 WITHOUT the operator ever clicking the mode button.
    // The eager `watch(..., { immediate: true })` must fetch the library so
    // the bound chipRef has a matching <option> (else the dropdown renders
    // empty even though the value is set).
    const { fetchSensorLibrary } = await import("@/api/sensors");
    const fetchSpy = vi.mocked(fetchSensorLibrary);
    fetchSpy.mockClear();
    const gnc = useGncStore();
    gnc.update({
      sensors: {
        mode: "library",
        perPhase: {
          boost: { imu: true, gps: false, baro: true, mag: true },
          coast: { imu: true, gps: true, baro: true, mag: true },
          terminal: { imu: true, gps: true, baro: false, mag: false },
        },
        noiseMultipliers: { imu: 1.0, gps: 1.0, baro: 1.0, mag: 1.0 },
        imu: { chipRef: "bmi088" },
        baro: null,
        mag: null,
        gps: null,
        faults: null,
      },
    });
    const w = mount(GncSensorsCard);
    // The immediate watcher fires synchronously on mount — no click needed.
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    await new Promise((resolve) => setTimeout(resolve, 0));
    await w.vm.$nextTick();
    // The pre-set chipRef resolves to its <option> once the library loads.
    const select = w.find('[data-field="chip-imu"]');
    expect((select.element as HTMLSelectElement).value).toBe("bmi088");
  });

  it("selecting a chip in the dropdown writes through to gnc.draft.sensors.<kind>.chipRef", async () => {
    const gnc = useGncStore();
    const w = mount(GncSensorsCard);
    await w.find('[data-mode="library"]').trigger("click");
    // Wait one microtask so the async fetch resolves + Vue re-renders
    // the dropdown <option> children.
    await new Promise((resolve) => setTimeout(resolve, 0));
    await w.vm.$nextTick();
    const select = w.find('[data-field="chip-imu"]');
    expect(select.exists()).toBe(true);
    await select.setValue("bmi088");
    expect(
      (gnc.draft.sensors as { imu?: { chipRef?: string | null } } | null)?.imu
        ?.chipRef,
    ).toBe("bmi088");
  });

  it("editing an override from library mode switches to custom so the wire stays valid", async () => {
    const gnc = useGncStore();
    const w = mount(GncSensorsCard);
    await w.find('[data-mode="library"]').trigger("click");
    await w.find('[data-action="toggle-override-baro"]').trigger("click");
    await w.find('[data-field="override-baro-noiseRmsPa"]').setValue("5.5");
    expect(gnc.draft.sensors?.mode).toBe("custom");
    expect(gnc.draft.sensors?.baro?.chipRef).toBe("bmp388");
    expect(gnc.draft.sensors?.baro?.overrides?.noiseRmsPa).toBeCloseTo(5.5, 4);
  });

  it("override toggle is collapsed by default + flips aria-expanded on click", async () => {
    const w = mount(GncSensorsCard);
    await w.find('[data-mode="library"]').trigger("click");
    const toggle = w.find('[data-action="toggle-override-gps"]');
    expect(toggle.exists()).toBe(true);
    expect(toggle.attributes("aria-expanded")).toBe("false");
    expect(w.find('[data-state="override-open-gps"]').exists()).toBe(false);
    await toggle.trigger("click");
    expect(toggle.attributes("aria-expanded")).toBe("true");
    expect(w.find('[data-state="override-open-gps"]').exists()).toBe(true);
  });

  it("opening the GPS override panel reveals the 3 GPS override fields (posNoise + velNoise + updateRate)", async () => {
    const w = mount(GncSensorsCard);
    await w.find('[data-mode="library"]').trigger("click");
    await w.find('[data-action="toggle-override-gps"]').trigger("click");
    expect(w.find('[data-field="override-gps-posNoiseM"]').exists()).toBe(true);
    expect(w.find('[data-field="override-gps-velNoiseMps"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-field="override-gps-updateRateHz"]').exists()).toBe(
      true,
    );
  });

  it("typing an override writes through + clearing it unsets so the resolver falls back to chip baseline (Rule #36)", async () => {
    const gnc = useGncStore();
    const w = mount(GncSensorsCard);
    await w.find('[data-mode="custom"]').trigger("click");
    await w.find('[data-action="toggle-override-baro"]').trigger("click");
    const input = w.find('[data-field="override-baro-noiseRmsPa"]');
    await input.setValue("5.5");
    let baro = (
      gnc.draft.sensors as {
        baro?: { overrides?: Record<string, number> | null };
      } | null
    )?.baro;
    expect(baro?.overrides?.noiseRmsPa).toBeCloseTo(5.5, 4);
    // Now clear → empty string → unset.
    await input.setValue("");
    baro = (
      gnc.draft.sensors as {
        baro?: { overrides?: Record<string, number> | null };
      } | null
    )?.baro;
    // The slot may still exist (chipRef-set) but its overrides goes
    // back to null when the last field is removed.
    expect(baro?.overrides ?? null).toBeNull();
  });

  it("override floor is enforced (Pydantic ge=0 / gt=0 — never let 422 reach the wire — Rule #32 / Rule #14)", async () => {
    const gnc = useGncStore();
    const w = mount(GncSensorsCard);
    await w.find('[data-mode="custom"]').trigger("click");
    await w.find('[data-action="toggle-override-gps"]').trigger("click");
    // updateRateHz has min=0.1 — typing 0 must floor to 0.1.
    await w.find('[data-field="override-gps-updateRateHz"]').setValue("0");
    const gps = (
      gnc.draft.sensors as {
        gps?: { overrides?: Record<string, number> | null };
      } | null
    )?.gps;
    expect(gps?.overrides?.updateRateHz).toBeCloseTo(0.1, 4);
  });

  it("flipping back to ideal hides the chip catalog entirely + does not retrigger a fetch", async () => {
    const { fetchSensorLibrary } = await import("@/api/sensors");
    const fetchSpy = vi.mocked(fetchSensorLibrary);
    fetchSpy.mockClear();
    const w = mount(GncSensorsCard);
    await w.find('[data-mode="library"]').trigger("click");
    expect(w.find('[data-section="chip-catalog"]').exists()).toBe(true);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    await w.find('[data-mode="ideal"]').trigger("click");
    expect(w.find('[data-section="chip-catalog"]').exists()).toBe(false);
    // No additional fetch on ideal flip.
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });
});

// J-IMU-UI (2026-07-10) — regression coverage for the primary IMU field
// expansion (4 new operator-tagged inputs) + the Expert calibration pane.
describe("GncSensorsCard — IMU knobs + expert pane (J-IMU-UI)", () => {
  async function _openImuOverrides() {
    const gnc = useGncStore();
    gnc.update({
      sensors: {
        mode: "custom",
        perPhase: {
          boost: { imu: true, gps: true, baro: true, mag: true },
          coast: { imu: true, gps: true, baro: true, mag: true },
          terminal: { imu: true, gps: true, baro: true, mag: true },
        },
        noiseMultipliers: { imu: 1.0, gps: 1.0, baro: 1.0, mag: 1.0 },
        imu: { chipRef: null },
        baro: null,
        mag: null,
        gps: null,
        faults: null,
      },
    });
    const w = mount(GncSensorsCard);
    await w.find('[data-action="toggle-override-imu"]').trigger("click");
    return w;
  }

  it("renders all 8 operator-tagged IMU knobs (was 4 pre-J-IMU-UI)", async () => {
    const w = await _openImuOverrides();
    // The 4 pre-existing.
    expect(w.find('[data-field="override-imu-gyroNoiseDensityDpsRtHz"]').exists()).toBe(true);
    expect(w.find('[data-field="override-imu-accelNoiseDensityUgRtHz"]').exists()).toBe(true);
    expect(w.find('[data-field="override-imu-gyroBiasStabilityDph"]').exists()).toBe(true);
    expect(w.find('[data-field="override-imu-accelBiasStabilityMg"]').exists()).toBe(true);
    // The 4 new operator-tagged additions.
    expect(w.find('[data-field="override-imu-gyroDynamicRangeDps"]').exists()).toBe(true);
    expect(w.find('[data-field="override-imu-accelDynamicRangeG"]').exists()).toBe(true);
    expect(w.find('[data-field="override-imu-bandwidthHz"]').exists()).toBe(true);
    expect(w.find('[data-field="override-imu-updateRateHz"]').exists()).toBe(true);
  });

  it("expert pane exists (default-closed) and toggles open on click", async () => {
    const w = await _openImuOverrides();
    // Pane container renders.
    expect(w.find('[data-state="imu-expert-pane"]').exists()).toBe(true);
    // Default closed — grid + warning + inputs absent.
    expect(w.find('[data-state="imu-expert-open"]').exists()).toBe(false);
    expect(w.find('[data-state="imu-expert-warning"]').exists()).toBe(false);
    await w.find('[data-action="toggle-imu-expert"]').trigger("click");
    expect(w.find('[data-state="imu-expert-open"]').exists()).toBe(true);
    expect(w.find('[data-state="imu-expert-warning"]').exists()).toBe(true);
  });

  it("renders all 16 expert-tagged IMU fields when open", async () => {
    const w = await _openImuOverrides();
    await w.find('[data-action="toggle-imu-expert"]').trigger("click");
    const expertKeys = [
      // 6 scale factors
      "accelScaleFactorX", "accelScaleFactorY", "accelScaleFactorZ",
      "gyroScaleFactorX", "gyroScaleFactorY", "gyroScaleFactorZ",
      // 6 non-orthogonalities
      "accelNonorthoXy", "accelNonorthoXz", "accelNonorthoYz",
      "gyroNonorthoXy", "gyroNonorthoXz", "gyroNonorthoYz",
      // 3 g-sensitivities
      "gyroGSensX", "gyroGSensY", "gyroGSensZ",
      // 2 thermal drifts
      "accelBiasDriftPerC", "gyroBiasDriftPerC",
      // 2 bias random-walks (audit's 4→24 gap)
      "gyroBiasRwDensity", "accelBiasRwDensity",
    ];
    for (const k of expertKeys) {
      expect(
        w.find(`[data-field="override-imu-${k}"]`).exists(),
        `expert IMU field '${k}' should render inside the expert pane`,
      ).toBe(true);
    }
  });

  it("typing into a new operator knob writes through to the draft (Rule #99 reach)", async () => {
    const gnc = useGncStore();
    const w = await _openImuOverrides();
    const input = w.find('[data-field="override-imu-bandwidthHz"]');
    (input.element as HTMLInputElement).value = "200";
    await input.trigger("input");
    expect(
      (gnc.draft.sensors?.imu?.overrides as Record<string, unknown> | null)
        ?.bandwidthHz,
    ).toBe(200);
  });

  it("typing into an expert knob (e.g. accelScaleFactorX) writes through to the draft", async () => {
    const gnc = useGncStore();
    const w = await _openImuOverrides();
    await w.find('[data-action="toggle-imu-expert"]').trigger("click");
    const input = w.find('[data-field="override-imu-accelScaleFactorX"]');
    (input.element as HTMLInputElement).value = "1.002";
    await input.trigger("input");
    expect(
      (gnc.draft.sensors?.imu?.overrides as Record<string, unknown> | null)
        ?.accelScaleFactorX,
    ).toBe(1.002);
  });

  it("does NOT render an expert pane for non-IMU sensors (audience: IMU-only)", async () => {
    const gnc = useGncStore();
    gnc.update({
      sensors: {
        mode: "custom",
        perPhase: {
          boost: { imu: true, gps: true, baro: true, mag: true },
          coast: { imu: true, gps: true, baro: true, mag: true },
          terminal: { imu: true, gps: true, baro: true, mag: true },
        },
        noiseMultipliers: { imu: 1.0, gps: 1.0, baro: 1.0, mag: 1.0 },
        imu: null,
        baro: null,
        mag: null,
        gps: { chipRef: null },
        faults: null,
      },
    });
    const w = mount(GncSensorsCard);
    await w.find('[data-action="toggle-override-gps"]').trigger("click");
    // The IMU expert pane must not appear inside the GPS override block.
    // We assert on the toggle button data-action which is IMU-scoped.
    expect(w.find('[data-action="toggle-imu-expert"]').exists()).toBe(false);
  });
});
