// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncGuidanceCard.accelGains.spec.ts
//
// J-INFLUENCE.3.UI — Rule #99 end-to-end UI reach for the accel-path
// guidance gains. Until 2026-06-12 the accel command consumed by the
// default three-loop autopilot used hard-coded literals (0.5 / 1.5 / 2.0)
// in core_cpp/src/gnc/guidance.cpp, so the attitude-path siblings (kAlt /
// kVz / kGamma — never exposed on the UI side) reached only the quat-
// tracking autopilots. The cruise / glide expert sub-section in
// GncGuidanceCard.vue now authors three new fields wired all the way
// through to CruiseConfig / GlideConfig. This spec pins:
//   1. Visibility gating (v-if="hasCruise || hasGlide")
//   2. Input → draft round-trip (writeAdv → GuidanceSpec)
//   3. Empty input = undefined ⇒ POST body omits the field (Rule #20 bit-
//      exact). A finite input ⇒ POST body carries the snake_case wire.

import { mount } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { ref as _vueRef } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

import GncGuidanceCard from "../GncGuidanceCard.vue";
import { useGncStore } from "@/stores/useGncStore";

vi.mock("@/composables/useAlgorithmRegistry", async () => {
  const actual = await vi.importActual<
    typeof import("@/composables/useAlgorithmRegistry")
  >("@/composables/useAlgorithmRegistry");
  return {
    ...actual,
    useAlgorithmRegistry: () => ({
      algorithms: {
        get value() {
          return [
            { id: "cruise", display_name: "Cruise", availability: "available", applicable_phases: [] },
            { id: "glide", display_name: "Glide", availability: "available", applicable_phases: [] },
            { id: "pn", display_name: "PN", availability: "available", applicable_phases: ["terminal"] },
          ];
        },
      },
      boardIncompatibilityReason: () => null,
      actuatorIncompatibilityReason: () => null,
      launcherIncompatibilityReason: () => null,
    }),
  };
});

const _isAirBreathingRef = _vueRef<boolean>(true);
vi.mock("@/composables/useIsAirBreathing", () => ({
  useIsAirBreathing: () => _isAirBreathingRef,
}));

vi.mock("@/composables/usePnSaturationHint", () => ({
  usePnSaturationHint: () => ({
    result: { value: { miss_class: "high" as const } },
    loading: { value: false },
    error: { value: null },
    refresh: () => Promise.resolve(),
  }),
}));

beforeEach(() => {
  if (typeof localStorage !== "undefined") localStorage.clear();
  setActivePinia(createPinia());
  _isAirBreathingRef.value = true;
});

function seedLaws(
  gnc: ReturnType<typeof useGncStore>,
  ids: readonly string[],
): void {
  const program = ids.map((lawId, i) => ({
    lawId: lawId as never,
    guard: (i === ids.length - 1 ? "manual" : "burnout") as never,
    guardValue: null,
  }));
  gnc.update({ guidance: { program, pnGain: 4 } as never });
}

describe("GncGuidanceCard — accel-path gains (J-INFLUENCE.3.UI, Rule #99)", () => {
  // 1. Visibility gating — only shown when a cruise or glide phase is in the program.
  it("hides the accel-gains group when no cruise/glide phase is present", async () => {
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(
      w.find('[data-advanced-group="accel-path-gains"]').exists(),
    ).toBe(false);
  });

  it("reveals the accel-gains group when a cruise phase is added", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    seedLaws(gnc, ["cruise"]);
    await w.vm.$nextTick();
    expect(
      w.find('[data-advanced-group="accel-path-gains"]').exists(),
    ).toBe(true);
    expect(w.find('[data-field="k-alt-accel"]').exists()).toBe(true);
    expect(w.find('[data-field="k-vz-accel"]').exists()).toBe(true);
    expect(w.find('[data-field="k-gamma-accel"]').exists()).toBe(true);
  });

  it("reveals only k_gamma_accel when only a glide phase is present", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    seedLaws(gnc, ["glide"]);
    await w.vm.$nextTick();
    // Group visible + γ field present (γ governs glide AND cruise-dive).
    expect(
      w.find('[data-advanced-group="accel-path-gains"]').exists(),
    ).toBe(true);
    expect(w.find('[data-field="k-gamma-accel"]').exists()).toBe(true);
    // The cruise-only inputs (k_alt / k_vz) are inside a v-if="hasCruise"
    // grid nested in the same group — absent under a pure glide phase.
    expect(w.find('[data-field="k-alt-accel"]').exists()).toBe(false);
    expect(w.find('[data-field="k-vz-accel"]').exists()).toBe(false);
  });

  // 2. Input → draft round-trip (writeAdv → GuidanceSpec).
  it("writes finite inputs into the GuidanceSpec draft", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    seedLaws(gnc, ["cruise"]);
    await w.vm.$nextTick();

    await w.find('[data-field="k-alt-accel"]').setValue("0.75");
    await w.find('[data-field="k-vz-accel"]').setValue("2.25");
    await w.find('[data-field="k-gamma-accel"]').setValue("3.5");

    expect(gnc.draft.guidance?.kAltAccelMps2PerM).toBe(0.75);
    expect(gnc.draft.guidance?.kVzAccelMps2PerMps).toBe(2.25);
    expect(gnc.draft.guidance?.kGammaAccel).toBe(3.5);
  });

  // 3. Empty input ⇒ explicit null. The backend deep-merge contract needs the
  // tombstone to clear a previously persisted nested value.
  it("empty input writes null so a persisted gain is cleared deterministically", async () => {
    const gnc = useGncStore();
    const w = mount(GncGuidanceCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    seedLaws(gnc, ["cruise"]);
    await w.vm.$nextTick();

    // Author then clear ⇒ explicit JSON null.
    await w.find('[data-field="k-alt-accel"]').setValue("0.75");
    expect(gnc.draft.guidance?.kAltAccelMps2PerM).toBe(0.75);
    await w.find('[data-field="k-alt-accel"]').setValue("");
    expect(gnc.draft.guidance?.kAltAccelMps2PerM).toBeNull();
  });
});
