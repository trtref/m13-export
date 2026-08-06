// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncControlCard.spec.ts
//
// J-GNC-LIVE-LAB.2.B.1 — mount tests for the Control card. Pins the
// MVP behaviour:
//
//   * No selection ⇒ picker (3 chips) visible, essentials hidden.
//   * Clicking a chip writes `gnc.draft.control.backend` + seeds
//     sensible defaults (Rule #94 starting-point).
//   * Per-backend essentials render the right fields (PID-cascade 3
//     sliders, LQR 2, Three-loop placeholder note).
//   * Editing an essential writes through to `gnc.draft.control` via
//     `useGncStore.update` (the deep watcher then runs the trajectory).
//   * Switching backends preserves the prior gains (Rule #94 +
//     R7.34 sandbox).
//   * Advanced link is the only thing slot supplies (MVP — full
//     per-axis / cascade tuning lives on Page34Control until 2.B.2).

import { mount, flushPromises, type VueWrapper } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { defineComponent, h, type ComponentObjectPropsOptions } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

import GncControlCard from "../GncControlCard.vue";
import { normalizeGncDraftForStore, useGncStore } from "@/stores/useGncStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useRocketStore } from "@/stores/useRocketStore";

// J-GNC-LIVE-LAB.CONTROL-PANES — stub the 5 specialised panes so the
// Card's per-backend collapsible tests can assert wiring (gating +
// collapse + Rule #94 surface tag + AttitudeDesignSummary props
// forward) without spinning the full panes (which pull api stores,
// chart libs, the design-from-aero solver, etc.). Same
// `__esModule: true` envelope GncSeekerCard.spec uses for the
// `defineAsyncComponent` resolver under jsdom — Vue's resolver
// inspects the module for ESM markers; a bare `{ default: ... }`
// trips an unhandled rejection even though every assertion still
// passes.
const _makeStub = (
  name: string,
  dataTestId: string,
  props: ComponentObjectPropsOptions = {},
) =>
  defineComponent({
    name,
    props,
    setup(p: Readonly<Record<string, unknown>>) {
      return () =>
        h(
          "div",
          {
            "data-testid": dataTestId,
            // Echo the props back so AttitudeDesignSummary forwarding
            // is observable. The other 4 panes are store-driven, so
            // they carry empty echoes.
            "data-stub-preset": String((p as { preset?: string }).preset ?? ""),
            "data-stub-controller": String(
              (p as { controller?: string }).controller ?? "",
            ),
          },
          `[${name} stub]`,
        );
    },
  });

vi.mock("@/components/wizard/controller_panes/LqrTuningPane.vue", () => ({
  __esModule: true,
  default: _makeStub("LqrTuningPane", "lqr-tuning-pane-stub"),
}));
vi.mock("@/components/wizard/controller_panes/MpcTuningPane.vue", () => ({
  __esModule: true,
  default: _makeStub("MpcTuningPane", "mpc-tuning-pane-stub"),
}));
vi.mock("@/components/wizard/controller_panes/SmcTuningPane.vue", () => ({
  __esModule: true,
  default: _makeStub("SmcTuningPane", "smc-tuning-pane-stub"),
}));
vi.mock("@/components/wizard/controller_panes/IndiInspectorPane.vue", () => ({
  __esModule: true,
  default: _makeStub("IndiInspectorPane", "indi-inspector-pane-stub"),
}));
vi.mock(
  "@/components/wizard/controller_panes/AttitudeDesignSummary.vue",
  () => ({
    __esModule: true,
    default: _makeStub(
      "AttitudeDesignSummary",
      "attitude-design-summary-stub",
      {
        preset: { type: String, default: "" },
        controller: { type: String, default: "" },
      },
    ),
  }),
);

// Slice 2.B.2/2.B.4 — the card now sources chips from
// `useAlgorithmRegistry('control', undefined, stabilityFilters, boardId)`
// (Rule #84 SSOT mirror + Rule #18 reactive filter) instead of a
// hardcoded list. Mock the composable so tests can pin behaviour
// deterministically (the real registry fires an HTTP fetch + WASM
// init + per-rocket-properties fetch the test environment can't
// satisfy).
//
// The mock is a configurable singleton: tests override
// `__mockBoardIncompatibilityReason` to simulate a board-picked
// scenario, and they pre-populate `applicable_classifications` to
// drive the second-pass `filterByStability(...)` the component
// applies downstream of the composable.
let __mockBoardIncompatibilityReason: (id: string) => string | null = () =>
  null;

vi.mock("@/composables/useAlgorithmRegistry", async () => {
  // Re-export the real `filterByStability` so the component's
  // downstream filtering still runs against real logic (we only
  // mock the composable that fetches over HTTP + applies WASM).
  const actual = await vi.importActual<
    typeof import("@/composables/useAlgorithmRegistry")
  >("@/composables/useAlgorithmRegistry");
  return {
    ...actual,
    useAlgorithmRegistry: () => ({
      algorithms: {
        get value() {
          // The 8 entries in RUNNABLE_CONTROL_BACKENDS (passthrough
          // included — the card filters it out). Order + ids match
          // gnc_factories.py::RUNNABLE_CONTROL_BACKENDS exactly.
          // `applicable_classifications` matches the meta the real
          // registry would publish — these drive `filterByStability`.
          return [
            {
              id: "passthrough",
              display_name: "Passthrough",
              availability: "available",
              applicable_classifications: ["stable", "marginal", "unstable"],
            },
            {
              id: "pid-cascade",
              display_name: "PID Cascade",
              availability: "available",
              applicable_classifications: ["stable"],
            },
            {
              id: "three-loop",
              display_name: "Three-loop",
              availability: "available",
              applicable_classifications: ["stable", "marginal"],
            },
            {
              id: "lqr",
              display_name: "LQR",
              availability: "available",
              applicable_classifications: ["marginal", "unstable"],
            },
            {
              id: "linear-mpc",
              display_name: "Linear MPC",
              availability: "available",
              applicable_classifications: ["stable", "marginal", "unstable"],
            },
            {
              id: "sliding-mode-control",
              display_name: "Sliding Mode",
              availability: "available",
              applicable_classifications: ["marginal", "unstable"],
            },
            {
              id: "h-infinity",
              display_name: "H∞",
              availability: "available",
              applicable_classifications: ["marginal", "unstable"],
            },
            {
              id: "dynamic-inversion",
              display_name: "Dynamic Inversion",
              availability: "available",
              applicable_classifications: ["stable", "marginal", "unstable"],
            },
            {
              id: "sdre",
              display_name: "SDRE",
              availability: "experimental",
              applicable_classifications: ["stable", "marginal", "unstable"],
            },
            {
              id: "adaptive",
              display_name: "Adaptive (L1, design-time)",
              availability: "experimental",
              runnable: false,
              reason:
                "L1AdaptiveController is a SISO design-time tool, not an AutopilotBackend.",
              applicable_classifications: ["stable", "marginal", "unstable"],
            },
          ];
        },
      },
      boardIncompatibilityReason: (id: string) =>
        __mockBoardIncompatibilityReason(id),
      // Slice 2.B.6 — the card now reads the actuator-axis filter
      // too (Rule #18). Mock returns null = "no incompatibility"
      // by default; tests can flip __mockActuatorIncompatibilityReason
      // to exercise the surface (mirrors the board-incompat knob).
      actuatorIncompatibilityReason: (id: string) =>
        __mockActuatorIncompatibilityReason(id),
    }),
  };
});

let __mockActuatorIncompatibilityReason: (id: string) => string | null = () =>
  null;

// Mock the WASM design-feedback so the static-margin filter input
// resolves to a deterministic value in jsdom (no Emscripten init).
vi.mock("@/lib/wasm/useDesignFeedback", () => ({
  useDesignFeedback: () => ({
    staticMarginDry: { value: null },
    update: vi.fn(),
  }),
}));

// Mock the design-spec composer so the watchEffect that calls
// `feedback.update(...)` doesn't blow up on a half-built draft
// during mount. Returning null means "spec not ready yet" → the
// watcher exits early (the real behaviour for a blank draft).
vi.mock("@/composers/draftToDesignSpec", () => ({
  vehicleDraftToDesignSpec: () => null,
}));

// The launch-angle helper is pure but lives in a module that pulls
// in the heavier `familyDesignProfile` graph — stub it to a fixed
// value so the mount doesn't need the full table.
vi.mock("@/composers/familyDesignProfile", () => ({
  getDefaultLaunchAngleDeg: () => 85,
}));

beforeEach(() => {
  // Clear the persisted GNC draft (key `jihad.gnc.draft.v3`) — the
  // store loads from localStorage on init, so a prior test's chip
  // click bleeds into the "no selection" case otherwise.
  if (typeof localStorage !== "undefined") localStorage.clear();
  setActivePinia(createPinia());
  // Reset the per-test mock knobs.
  __mockBoardIncompatibilityReason = () => null;
  __mockActuatorIncompatibilityReason = () => null;
});

async function pickStatic(wrapper: VueWrapper, backend: string): Promise<void> {
  await wrapper.find(`[data-chip="${backend}"]`).trigger("click");
  const staticMode = wrapper.find('[data-mode="static"]');
  if (staticMode.exists()) await staticMode.trigger("click");
}

describe("GncControlCard — picker (Rule #84 SSOT mirror — slice 2.B.2)", () => {
  it("renders all 7 runnable backends when no stability filter is active (custom rocket / blank draft)", () => {
    // No vehicle.draft.cloneSource + no rocket.selectedId + no
    // aerodynamics → `stabilityFilters.classification === null` AND
    // `staticMarginCal === null` → filterByStability is pass-through.
    const w = mount(GncControlCard);
    // Every runnable controller must be a clickable chip.
    expect(w.find('[data-chip="pid-cascade"]').exists()).toBe(true);
    expect(w.find('[data-chip="three-loop"]').exists()).toBe(true);
    expect(w.find('[data-chip="lqr"]').exists()).toBe(true);
    expect(w.find('[data-chip="linear-mpc"]').exists()).toBe(true);
    expect(w.find('[data-chip="sliding-mode-control"]').exists()).toBe(true);
    expect(w.find('[data-chip="h-infinity"]').exists()).toBe(true);
    expect(w.find('[data-chip="dynamic-inversion"]').exists()).toBe(true);
    // Passthrough must NOT be in the picker — "no control" is the
    // comparison reference's job (passthrough×3 on the right pane).
    expect(w.find('[data-chip="passthrough"]').exists()).toBe(false);
  });

  it("chip labels come from the registry display_name, not hand-translated keys", () => {
    const w = mount(GncControlCard);
    // The registry mock returns display_name='H∞' for h-infinity —
    // assert the rendered chip text matches verbatim (no i18n key
    // leakage that would prove the labels still come from CHIPS).
    expect(w.find('[data-chip="h-infinity"]').text()).toContain("H∞");
    expect(w.find('[data-chip="dynamic-inversion"]').text()).toContain(
      "Dynamic Inversion",
    );
    expect(w.find('[data-chip="linear-mpc"]').text()).toContain("Linear MPC");
  });

  it("shows Adaptive L1 as design-time and prevents selecting it", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    const adaptive = w.get('[data-chip="adaptive"]');

    expect(adaptive.text()).toContain("design-time");
    expect((adaptive.element as HTMLButtonElement).disabled).toBe(true);
    expect(adaptive.attributes("data-runtime-runnable")).toBe("false");
    expect(adaptive.attributes("title")).toContain("SISO design-time tool");

    await adaptive.trigger("click");
    expect(gnc.draft.control?.backend).not.toBe("adaptive");
  });

  it("writes through to the store + seeds PID defaults on chip click", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await pickStatic(w, "pid-cascade");
    expect(gnc.draft.control?.backend).toBe("pid-cascade");
    // Rule #94 starting-point: the chart must render something
    // immediately, so a sensible default seeds in (the same
    // historical Page34Control defaults).
    expect(gnc.draft.control?.gains?.kp).toBe(1.5);
    expect(gnc.draft.control?.gains?.ki).toBe(0.05);
    expect(gnc.draft.control?.gains?.kd).toBe(0.4);
  });

  it("switching from PID to LQR keeps the PID gains (R7.34 sandbox)", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await pickStatic(w, "pid-cascade");
    // Tweak Kp so we can detect preservation across the swap.
    gnc.update({
      control: {
        ...gnc.draft.control!,
        gains: {
          ...(gnc.draft.control!.gains ?? { kp: 1.5, ki: 0.05, kd: 0.4 }),
          kp: 2.7,
        },
      } as never,
    });
    // The picker hid after the first click (correct UX); the operator
    // re-opens it via the "Change" pill before picking another chip.
    await w.find('[data-action="change-selection"]').trigger("click");
    await pickStatic(w, "lqr");
    expect(gnc.draft.control?.backend).toBe("lqr");
    expect(gnc.draft.control?.gains?.kp).toBe(2.7);
  });
});

describe("GncControlCard — closed-loop evidence placement", () => {
  it("mounts the production visual exactly after overview and before gain mode without removing authoring fields", async () => {
    const w = mount(GncControlCard);
    await pickStatic(w, "pid-cascade");
    const overview = w.get('[data-state="control-overview"]').element;
    const visual = w.get('[data-testid="gnc-closed-loop-preview"]').element;
    const gainMode = w.get('[data-field="gain-mode-toggle"]').element;
    expect(
      overview.compareDocumentPosition(visual) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      visual.compareDocumentPosition(gainMode) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(w.find('[data-field="pid-kp"]').exists()).toBe(true);
  });
});

describe("GncControlCard — essentials per backend", () => {
  it("renders PID-cascade essentials (3 fields) when backend = pid-cascade", async () => {
    const w = mount(GncControlCard);
    await pickStatic(w, "pid-cascade");
    expect(w.find('[data-essentials="pid-cascade"]').exists()).toBe(true);
    expect(w.find('[data-field="pid-kp"]').exists()).toBe(true);
    expect(w.find('[data-field="pid-ki"]').exists()).toBe(true);
    expect(w.find('[data-field="pid-kd"]').exists()).toBe(true);
    // Other essentials sets must NOT mount.
    expect(w.find('[data-essentials="lqr"]').exists()).toBe(false);
    expect(w.find('[data-essentials="three-loop"]').exists()).toBe(false);
  });

  it("P4.10 — control-start delay writes 0 -> 2 -> 0 into the control draft", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await pickStatic(w, "pid-cascade");
    const delay = w.find('[data-field="control-start-delay"]');
    const observedDelays: number[] = [];
    const recordDelay = () => {
      observedDelays.push(
        (gnc.draft.control as unknown as { controlStartDelayS?: number })
          .controlStartDelayS ?? 0,
      );
    };

    await delay.setValue("0");
    recordDelay();
    await delay.setValue("2");
    recordDelay();
    await delay.setValue("0");
    recordDelay();

    expect(observedDelays).toEqual([0, 2, 0]);
    expect((delay.element as HTMLInputElement).value).toBe("0");
  });

  it("renders exactly one gain-source body and never mutates gains while switching modes", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await w.find('[data-chip="pid-cascade"]').trigger("click");
    expect(w.find('[data-field="gain-mode-toggle"]').exists()).toBe(true);
    expect(w.find('[data-mode="auto"]').exists()).toBe(false);
    expect(w.find('[data-mode="static"]').attributes("aria-checked")).toBe(
      "true",
    );
    expect(gnc.draft.control?.gainScheduleEnabled).toBeUndefined();
    expect(w.find('[data-source-body="static"]').exists()).toBe(true);
    expect(w.find('[data-field="pid-kp"]').exists()).toBe(true);
    const gainsBefore = JSON.stringify(gnc.draft.control?.gains);

    await w.find('[data-mode="static"]').trigger("click");
    expect(gnc.draft.control?.gainScheduleEnabled).toBe(false);
    expect(w.find('[data-source-body="static"]').exists()).toBe(true);
    expect(w.find('[data-field="pid-kp"]').exists()).toBe(true);

    await w.find('[data-mode="schedule"]').trigger("click");
    expect(gnc.draft.control?.gainScheduleEnabled).toBe(true);
    expect(w.find('[data-source-body="schedule"]').exists()).toBe(true);
    expect(w.find('[data-source-body="static"]').exists()).toBe(false);
    expect(w.find('[data-field="pid-kp"]').exists()).toBe(false);
    expect(w.find('[data-action="toggle-advanced"]').exists()).toBe(false);
    expect(w.find('[data-action="toggle-controller-policy"]').exists()).toBe(
      false,
    );
    expect(w.find('[data-section="controller-general-policy"]').exists()).toBe(
      false,
    );
    expect(w.find('[data-field="control-start-delay"]').exists()).toBe(false);
    expect(w.find('[data-field="pid-omega-lpf-cutoff-hz"]').exists()).toBe(
      false,
    );
    expect(JSON.stringify(gnc.draft.control?.gains)).toBe(gainsBefore);

    await w.find('[data-mode="static"]').trigger("click");
    expect(gnc.draft.control?.gainScheduleEnabled).toBe(false);
    expect(w.find('[data-source-body="static"]').exists()).toBe(true);
    expect(w.find('[data-source-body="schedule"]').exists()).toBe(false);
    expect(w.find('[data-field="pid-kp"]').exists()).toBe(true);
    expect(w.find('[data-action="toggle-advanced"]').exists()).toBe(true);
    expect(JSON.stringify(gnc.draft.control?.gains)).toBe(gainsBefore);
  });

  it("keeps catalog references inspectable but blocks every write in read-only mode", async () => {
    const gnc = useGncStore();
    gnc.update({
      control: {
        backend: "pid-cascade",
        gainScheduleEnabled: false,
        gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
        params: {
          kp_roll: 0,
          ki_roll: 0,
          kd_roll: 0,
          k_att_roll: 0,
        },
      } as never,
    });
    const w = mount(GncControlCard, { props: { readOnly: true } });
    expect(
      w.find('[data-action="change-selection"]').attributes("disabled"),
    ).toBeDefined();
    expect(w.find('[data-change-disabled="true"]').exists()).toBe(true);
    expect(w.find('[data-rule88-source="control-selection"]').exists()).toBe(
      true,
    );
    expect(
      w.find('[data-rule88-source="pid-broadcast-fallback"]').exists(),
    ).toBe(true);
    expect(
      w.find('[data-rule88-source="catalog-control-params"]').exists(),
    ).toBe(false);
    expect(w.find('[data-field="pid-kp"]').element).toHaveProperty(
      "value",
      "1.5",
    );
    expect(w.find('[data-field="pid-ki"]').element).toHaveProperty(
      "value",
      "0.05",
    );
    expect(w.find('[data-field="pid-kd"]').element).toHaveProperty(
      "value",
      "0.4",
    );
    expect(
      w.find('[data-field="pid-kp"]').attributes("readonly"),
    ).toBeDefined();
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-field="pid-k-att-pitch"]').element).toHaveProperty(
      "value",
      "4",
    );
    expect(
      w.find('[data-field="pid-k-att-pitch"]').attributes("data-source"),
    ).toBe("default");
    expect(w.find('[data-field="pid-k-att-roll"]').element).toHaveProperty(
      "value",
      "0",
    );
    expect(
      w.find('[data-field="pid-k-att-roll"]').attributes("data-source"),
    ).toBe("catalog");
    expect(w.find('[data-field="pid-kp-pitch"]').element).toHaveProperty(
      "value",
      "",
    );
    expect(
      w.find('[data-field="pid-kp-pitch"]').attributes("data-source"),
    ).toBe("broadcast");
    expect(w.find('[data-field="pid-kp-roll"]').element).toHaveProperty(
      "value",
      "0",
    );
    expect(w.find('[data-field="pid-ki-roll"]').element).toHaveProperty(
      "value",
      "0",
    );
    expect(w.find('[data-field="pid-kd-roll"]').element).toHaveProperty(
      "value",
      "0",
    );
    expect(w.find('[data-field="pid-kp-roll"]').attributes("data-source")).toBe(
      "catalog",
    );
    expect(w.find('[data-mode="auto"]').exists()).toBe(false);
    expect(w.find('[data-mode="static"]').attributes("disabled")).toBeDefined();
    expect(
      w.find('[data-mode="schedule"]').attributes("disabled"),
    ).toBeDefined();

    await w.find('[data-field="pid-kp"]').setValue("7.25");
    await w.find('[data-field="pid-kp-roll"]').setValue("7.25");
    expect(gnc.draft.control?.gains?.kp).toBe(1.5);
    expect(
      (gnc.draft.control as unknown as { params?: Record<string, unknown> })
        .params?.kp_roll,
    ).toBe(0);

    await w.find('[data-mode="schedule"]').trigger("click");
    expect(gnc.draft.control?.gainScheduleEnabled).toBe(false);
  });

  it("renders LQR essentials (Q + R) when backend = lqr", async () => {
    const w = mount(GncControlCard);
    await pickStatic(w, "lqr");
    expect(w.find('[data-essentials="lqr"]').exists()).toBe(true);
    expect(w.find('[data-field="lqr-q"]').exists()).toBe(true);
    expect(w.find('[data-field="lqr-r"]').exists()).toBe(true);
  });

  it("renders the Three-loop scalar essentials", async () => {
    const w = mount(GncControlCard);
    await pickStatic(w, "three-loop");
    expect(w.find('[data-essentials="three-loop"]').exists()).toBe(true);
    expect(w.find('[data-field="three-loop-k-a"]').exists()).toBe(true);
    expect(w.find('[data-field="three-loop-k-q"]').exists()).toBe(true);
    expect(w.find('[data-field="three-loop-k-d"]').exists()).toBe(true);
    expect(w.find('[data-field="three-loop-k-roll"]').exists()).toBe(true);
    expect(w.find('[data-field="three-loop-moment-max-roll"]').exists()).toBe(
      true,
    );
  });

  // Slice 2.B.3 — INDI / SMC / LMPC now each carry ONE scalar
  // essential slider (the most-visible knob per Rule #94). H∞ stays
  // placeholder-only because it has no scalar peer to the others —
  // it tunes via the LQR Q/R weights.

  it("renders the INDI essential (ω̇ cutoff Hz slider) when backend = dynamic-inversion", async () => {
    const w = mount(GncControlCard);
    await w.find('[data-chip="dynamic-inversion"]').trigger("click");
    expect(w.find('[data-essentials="dynamic-inversion"]').exists()).toBe(true);
    expect(w.find('[data-field="indi-omega-dot-cutoff-hz"]').exists()).toBe(
      true,
    );
    expect(w.text()).toContain("High cutoff = snappier response");
  });

  it("renders the SMC essential (η reaching-gain slider) when backend = sliding-mode-control", async () => {
    const w = mount(GncControlCard);
    await pickStatic(w, "sliding-mode-control");
    expect(w.find('[data-essentials="sliding-mode-control"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-field="smc-eta"]').exists()).toBe(true);
    expect(w.text()).toContain("Higher η reaches the sliding manifold faster");
  });

  it("renders the LMPC essential (attitude-integral-gain slider) when backend = linear-mpc", async () => {
    const w = mount(GncControlCard);
    await w.find('[data-chip="linear-mpc"]').trigger("click");
    expect(w.find('[data-essentials="linear-mpc"]').exists()).toBe(true);
    expect(w.find('[data-field="lmpc-attitude-integral-gain"]').exists()).toBe(
      true,
    );
    expect(w.text()).toContain("0 = bypass");
  });

  it("h-infinity STAYS placeholder-only (no scalar peer — uses LQR Q/R)", async () => {
    const w = mount(GncControlCard);
    await pickStatic(w, "h-infinity");
    expect(w.find('[data-essentials="h-infinity"]').exists()).toBe(true);
    expect(w.text()).toContain("H∞ shares the LQR Q/R weight matrices");
    // No scalar inputs for H∞.
    expect(w.find('[data-field="pid-kp"]').exists()).toBe(false);
    expect(w.find('[data-field="lqr-q"]').exists()).toBe(false);
    expect(w.find('[data-field="indi-omega-dot-cutoff-hz"]').exists()).toBe(
      false,
    );
    expect(w.find('[data-field="smc-eta"]').exists()).toBe(false);
    expect(w.find('[data-field="lmpc-attitude-integral-gain"]').exists()).toBe(
      false,
    );
  });

  it("renders SDRE essentials (pitch Q/R + online-solve toggle) when backend = sdre", async () => {
    const w = mount(GncControlCard);
    await w.find('[data-chip="sdre"]').trigger("click");
    expect(w.find('[data-essentials="sdre"]').exists()).toBe(true);
    expect(w.find('[data-field="sdre-q-attitude"]').exists()).toBe(true);
    expect(w.find('[data-field="sdre-r-control"]').exists()).toBe(true);
    expect(w.find('[data-field="sdre-online-solve"]').exists()).toBe(true);
  });

  it("SDRE online-solve toggle stays enabled (sim runs on server) and writes through", async () => {
    const w = mount(GncControlCard);
    const gnc = useGncStore();
    await w.find('[data-chip="sdre"]').trigger("click");
    const toggle = w.find('[data-field="sdre-online-solve"]');
    // Reachable (Rule #16): the Live-Lab sim always runs online (linux
    // server) — the toggle is never hard-disabled by the firmware board.
    expect(toggle.attributes("disabled")).toBeUndefined();
    await toggle.setValue(true);
    expect(
      (gnc.draft.control as unknown as { sdreOnlineSolve?: boolean })
        .sdreOnlineSolve,
    ).toBe(true);
  });

  it("SDRE pitch Q weight writes through index 1 only (roll index 0 preserved)", async () => {
    const w = mount(GncControlCard);
    const gnc = useGncStore();
    await w.find('[data-chip="sdre"]').trigger("click");
    await w.find('[data-field="sdre-q-attitude"]').setValue("25");
    const diag = (gnc.draft.control as unknown as { sdreQAttitude?: number[] })
      .sdreQAttitude;
    expect(diag?.[1]).toBe(25);
    // Roll channel (index 0) is untouched by the pitch knob.
    expect(diag?.[0]).toBe(10);
  });
});

describe("GncControlCard — stability filter (Rule #18 reactive — slice 2.B.4)", () => {
  // The real `filterByStability` is the unmocked actual export. The
  // mock above publishes `applicable_classifications` on every
  // algorithm; combining that with a non-null `stabilityFilters.
  // classification` (from `rocket.propertiesById[id].stability`)
  // narrows the chip list. We drive the classification via a
  // synthetic vehicle.draft.cloneSource + a pre-populated rocket
  // store — the same wiring Page34Control uses.

  it('keeps EVERY runnable controller when the rocket classification = "stable" (no over-engineering block — Rule #18 stable case)', async () => {
    // The real `filterByStability` ONLY hides chips for marginal /
    // unstable rockets (a PID can't handle them). For a STABLE
    // rocket, every controller is allowed — picking LQR on a
    // stable rocket is "over-engineered" but NOT physically wrong,
    // so Rule #18 doesn't reject it. This test pins that contract
    // (the absence of a stable-case filter is intentional).
    const vehicle = useVehicleStore();
    const rocket = useRocketStore();
    vehicle.draft.cloneSource = "fake-stable-rocket";
    vehicle.draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "fake-stable-rocket",
      recordedAt: "2026-06-22T00:00:00Z",
    };
    rocket.propertiesById["fake-stable-rocket"] = {
      stability: { classification: "stable" },
    } as never;
    const w = mount(GncControlCard);
    await flushPromises();
    // All 7 runnable chips stay visible.
    expect(w.find('[data-chip="pid-cascade"]').exists()).toBe(true);
    expect(w.find('[data-chip="three-loop"]').exists()).toBe(true);
    expect(w.find('[data-chip="lqr"]').exists()).toBe(true);
    expect(w.find('[data-chip="sliding-mode-control"]').exists()).toBe(true);
    expect(w.find('[data-chip="h-infinity"]').exists()).toBe(true);
    expect(w.find('[data-chip="linear-mpc"]').exists()).toBe(true);
    expect(w.find('[data-chip="dynamic-inversion"]').exists()).toBe(true);
  });

  it('hides pid-cascade + three-loop when classification = "unstable" (Rule #18 blocked set)', async () => {
    // `CONTROL_INCOMPATIBLE_BY_CLASS.unstable` ⇒
    // ['pid-cascade', 'three-loop', 'passthrough']. The runner 422s
    // a PID on an unstable airframe; the picker must hide it.
    const vehicle = useVehicleStore();
    const rocket = useRocketStore();
    vehicle.draft.cloneSource = "fake-unstable-rocket";
    vehicle.draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "fake-unstable-rocket",
      recordedAt: "2026-06-22T00:00:00Z",
    };
    rocket.propertiesById["fake-unstable-rocket"] = {
      stability: { classification: "unstable" },
    } as never;
    const w = mount(GncControlCard);
    await flushPromises();
    expect(w.find('[data-chip="pid-cascade"]').exists()).toBe(false);
    expect(w.find('[data-chip="three-loop"]').exists()).toBe(false);
    // The unstable-capable controllers stay visible.
    expect(w.find('[data-chip="lqr"]').exists()).toBe(true);
    expect(w.find('[data-chip="sliding-mode-control"]').exists()).toBe(true);
    expect(w.find('[data-chip="h-infinity"]').exists()).toBe(true);
    expect(w.find('[data-chip="linear-mpc"]').exists()).toBe(true);
    expect(w.find('[data-chip="dynamic-inversion"]').exists()).toBe(true);
  });

  it('hides NOTHING when classification = "marginal" (Rule #18 advisory class)', async () => {
    // J-RULE18-SEVERITY (2026-08-01): `CONTROL_INCOMPATIBLE_BY_CLASS.marginal`
    // carries severity `warn`, and only an `error` class hides a chip. A
    // `marginal` airframe has a POSITIVE (sub-caliber) static margin, so its
    // open-loop pole is in the left half-plane and the run endpoint no longer
    // 422s the combination — the picker must stay in step (Rule #14).
    const vehicle = useVehicleStore();
    const rocket = useRocketStore();
    vehicle.draft.cloneSource = "fake-marginal-rocket";
    vehicle.draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "fake-marginal-rocket",
      recordedAt: "2026-06-22T00:00:00Z",
    };
    rocket.propertiesById["fake-marginal-rocket"] = {
      stability: { classification: "marginal" },
    } as never;
    const w = mount(GncControlCard);
    await flushPromises();
    expect(w.find('[data-chip="pid-cascade"]').exists()).toBe(true);
    expect(w.find('[data-chip="three-loop"]').exists()).toBe(true);
    expect(w.find('[data-chip="lqr"]').exists()).toBe(true);
  });

  it("renders incompatible chips DISABLED + with a tooltip explaining the board mismatch", () => {
    __mockBoardIncompatibilityReason = (id) =>
      id === "sliding-mode-control"
        ? "SMC requires a Cortex-M7+ board for the 1 kHz loop rate; selected board is Cortex-M4."
        : null;
    const w = mount(GncControlCard);
    const smc = w.find('[data-chip="sliding-mode-control"]');
    expect(smc.exists()).toBe(true);
    expect(smc.attributes("data-incompatible")).toBe("true");
    expect(smc.attributes("disabled")).toBeDefined();
    expect(smc.attributes("title")).toContain(
      "SMC requires a Cortex-M7+ board",
    );
    // A sibling chip without an incompatibility reason stays clickable.
    const pid = w.find('[data-chip="pid-cascade"]');
    expect(pid.attributes("data-incompatible")).toBeUndefined();
    expect(pid.attributes("disabled")).toBeUndefined();
  });
});

describe("GncControlCard — essentials wire-through (slice 2.B.3 advanced backends)", () => {
  it("INDI: typing ω̇ cutoff writes through to gnc.draft.control.indi.omegaDotCutoffHz", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await w.find('[data-chip="dynamic-inversion"]').trigger("click");
    await w.find('[data-field="indi-omega-dot-cutoff-hz"]').setValue("75");
    const c = gnc.draft.control as unknown as {
      indi?: { omegaDotCutoffHz?: number };
    } | null;
    expect(c?.indi?.omegaDotCutoffHz).toBe(75);
  });

  it("SMC: typing η writes through to gnc.draft.control.smc.eta", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await pickStatic(w, "sliding-mode-control");
    await w.find('[data-field="smc-eta"]').setValue("8.5");
    const c = gnc.draft.control as unknown as { smc?: { eta?: number } } | null;
    expect(c?.smc?.eta).toBe(8.5);
  });

  it("LMPC: typing attitude-integral-gain writes through to gnc.draft.control.lmpc.attitudeIntegralGain", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await w.find('[data-chip="linear-mpc"]').trigger("click");
    await w.find('[data-field="lmpc-attitude-integral-gain"]').setValue("0.25");
    const c = gnc.draft.control as unknown as {
      lmpc?: { attitudeIntegralGain?: number };
    } | null;
    expect(c?.lmpc?.attitudeIntegralGain).toBe(0.25);
  });

  it("switching backends preserves sibling essentials (R7.34 sandbox — INDI knob survives LMPC swap)", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    // Tune INDI.
    await w.find('[data-chip="dynamic-inversion"]').trigger("click");
    await w.find('[data-field="indi-omega-dot-cutoff-hz"]').setValue("80");
    // Swap to LMPC via Change.
    await w.find('[data-action="change-selection"]').trigger("click");
    await w.find('[data-chip="linear-mpc"]').trigger("click");
    // The INDI knob the operator tuned must survive — preserves the
    // operator's prior tuning so a backend swap isn't a lossy operation.
    const c = gnc.draft.control as unknown as {
      indi?: { omegaDotCutoffHz?: number };
    } | null;
    expect(c?.indi?.omegaDotCutoffHz).toBe(80);
  });
});

describe("GncControlCard — essentials wire-through (Rule #16)", () => {
  it("shows the catalog direct-fin flag checked after fork and lets the operator clear it", async () => {
    const gnc = useGncStore();
    gnc.draft.control = normalizeGncDraftForStore({
      control: {
        backend: "pid-cascade",
        gainScheduleEnabled: false,
        gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
        params: {
          alt_hold_kp_per_qbar: 0.2,
          alt_hold_direct_fin_output: true,
        },
      },
    }).control;

    const w = mount(GncControlCard);
    await w.find('[data-action="toggle-controller-policy"]').trigger("click");
    const checkbox = w.find('[data-field="pid-alt-hold-direct-fin-output"]');
    expect((checkbox.element as HTMLInputElement).checked).toBe(true);

    await checkbox.setValue(false);
    expect(gnc.draft.control?.altHold?.directFinOutput).toBe(false);
    expect(
      (gnc.draft.control as unknown as { params?: Record<string, unknown> })
        .params?.alt_hold_direct_fin_output,
    ).toBe(false);
    expect((checkbox.element as HTMLInputElement).checked).toBe(false);
  });

  it("typing into the PID Kp input writes through to gnc.draft.control.gains.kp", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await pickStatic(w, "pid-cascade");
    const input = w.find('[data-field="pid-kp"]');
    await input.setValue("3.7");
    expect(gnc.draft.control?.gains?.kp).toBe(3.7);
  });

  it("typing PID Kp on a catalog-param draft records an explicit params.pid_kp override", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "pid-cascade",
      gainScheduleEnabled: false,
      gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
      params: {
        kp_roll: 0,
        ki_roll: 0,
        kd_roll: 0,
        k_att_roll: 0,
      },
    } as never;
    const w = mount(GncControlCard);
    const input = w.find('[data-field="pid-kp"]');
    await input.setValue("3.7");
    const control = gnc.draft.control as unknown as {
      gains?: { kp?: number };
      params?: Record<string, unknown>;
    };
    expect(control.gains?.kp).toBe(3.7);
    expect(control.params?.pid_kp).toBe(3.7);
    expect(control.params?.kp_roll).toBe(0);
  });

  it("editing catalog-derived PID advanced fields updates the same params keys in editable mode", async () => {
    const gnc = useGncStore();
    gnc.draft.control = {
      backend: "pid-cascade",
      gainScheduleEnabled: false,
      gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
      params: {
        kp_roll: 0,
        ki_roll: 0,
        kd_roll: 0,
        k_att_roll: 0,
      },
    } as never;
    const w = mount(GncControlCard);
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-field="pid-kp-roll"]').element).toHaveProperty(
      "value",
      "0",
    );
    expect(w.find('[data-field="pid-kp-roll"]').attributes("data-source")).toBe(
      "catalog",
    );
    expect(w.find('[data-field="pid-k-att-roll"]').element).toHaveProperty(
      "value",
      "0",
    );
    expect(
      w.find('[data-field="pid-k-att-roll"]').attributes("data-source"),
    ).toBe("catalog");

    await w.find('[data-field="pid-kp-roll"]').setValue("0.8");
    await w.find('[data-field="pid-k-att-roll"]').setValue("1.2");
    expect(w.find('[data-field="pid-kp-roll"]').attributes("data-source")).toBe(
      "draft",
    );
    expect(
      w.find('[data-field="pid-k-att-roll"]').attributes("data-source"),
    ).toBe("draft");

    const control = gnc.draft.control as unknown as {
      perAxisGains?: Record<string, unknown>;
      attitudeLoop?: Record<string, unknown>;
      params?: Record<string, unknown>;
    };
    expect(control.perAxisGains?.kpRoll).toBe(0.8);
    expect(control.params?.kp_roll).toBe(0.8);
    expect(control.attitudeLoop?.kAttRoll).toBe(1.2);
    expect(control.params?.k_att_roll).toBe(1.2);
  });

  // F-FE-5 (Rule #32 envelope + Rule #13 fail-loud) — the PID essentials
  // carry the server's `ControlParams.pid_kp/ki/kd` envelope (ge=0, le=1000)
  // as a `max` attribute AND a LOUD inline error, so an out-of-range gain is
  // caught at the point of entry instead of silently failing the run with a
  // 422 the operator cannot trace. We do NOT clamp the typed value (Rule #34
  // sandbox: the operator sees their value + the error).
  it('PID gain inputs carry the server envelope max="1000" (Rule #32)', async () => {
    const w = mount(GncControlCard);
    await pickStatic(w, "pid-cascade");
    expect(w.find('[data-field="pid-kp"]').attributes("max")).toBe("1000");
    expect(w.find('[data-field="pid-ki"]').attributes("max")).toBe("1000");
    expect(w.find('[data-field="pid-kd"]').attributes("max")).toBe("1000");
  });

  it("an above-envelope PID Kp surfaces a LOUD inline error (Rule #13)", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await pickStatic(w, "pid-cascade");
    const input = w.find('[data-field="pid-kp"]');
    // No error at a valid value.
    await input.setValue("5");
    expect(w.find('[data-error="ctrl-pid-kp"]').exists()).toBe(false);
    expect(input.attributes("aria-invalid")).toBeUndefined();
    // Above the le=1000 server envelope → loud error, aria-invalid set.
    await input.setValue("2000");
    expect(gnc.draft.control?.gains?.kp).toBe(2000); // NOT clamped (Rule #34)
    const err = w.find('[data-error="ctrl-pid-kp"]');
    expect(err.exists()).toBe(true);
    expect(err.text()).toContain("1000");
    expect(input.attributes("aria-invalid")).toBe("true");
  });

  it("typing into LQR Q writes through to gnc.draft.control.lqrQDiag[0]", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await pickStatic(w, "lqr");
    await w.find('[data-field="lqr-q"]').setValue("5.5");
    const c = gnc.draft.control as unknown as { lqrQDiag?: number[] } | null;
    expect(c?.lqrQDiag?.[0]).toBe(5.5);
    // Remaining 5 elements must remain at the default so the C++
    // canonical fallback path is preserved for them.
    expect(c?.lqrQDiag?.length).toBe(6);
    expect(c?.lqrQDiag?.slice(1)).toEqual([0.1, 0.1, 0.1, 0.1, 0.1]);
  });

  it("typing into LQR R writes through to gnc.draft.control.lqrRDiag[0]", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await pickStatic(w, "lqr");
    await w.find('[data-field="lqr-r"]').setValue("0.7");
    const c = gnc.draft.control as unknown as { lqrRDiag?: number[] } | null;
    expect(c?.lqrRDiag?.[0]).toBe(0.7);
    expect(c?.lqrRDiag?.length).toBe(3);
  });

  it("PID per-axis: typing pid-kp-pitch writes gnc.draft.control.perAxisGains.kpPitch (J-OOSC wire)", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await pickStatic(w, "pid-cascade");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-field="pid-kp-pitch"]').setValue("2.2");
    const c = gnc.draft.control as unknown as {
      perAxisGains?: { kpPitch?: number };
    } | null;
    expect(c?.perAxisGains?.kpPitch).toBe(2.2);
    // Clearing the cell DELETES the key ⇒ the axis falls back to the broadcast
    // triple ⇒ byte-identical to the broadcast-only wire (Rule #20).
    await w.find('[data-field="pid-kp-pitch"]').setValue("");
    const c2 = gnc.draft.control as unknown as {
      perAxisGains?: { kpPitch?: number };
    } | null;
    expect(c2?.perAxisGains?.kpPitch).toBeUndefined();
  });
});

describe("GncControlCard — Change re-opens the picker", () => {
  it("clicking Change shows the picker again, essentials hide", async () => {
    const w = mount(GncControlCard);
    await pickStatic(w, "lqr");
    expect(w.find('[data-state="picker-open"]').exists()).toBe(false);
    await w.find('[data-action="change-selection"]').trigger("click");
    expect(w.find('[data-state="picker-open"]').exists()).toBe(true);
    expect(w.find('[data-essentials="lqr"]').exists()).toBe(false);
  });
});

describe("GncControlCard — advanced slot", () => {
  it("LQR advanced surfaces the full Q (6) + R (3) diagonal in-card (no Page 3.4 redirect — Rule #94)", async () => {
    const w = mount(GncControlCard);
    await pickStatic(w, "lqr");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    // Six Q sliders + three R sliders inside the advanced panel.
    for (let i = 0; i < 6; i++) {
      expect(w.find(`[data-field="lqr-q-${i}"]`).exists()).toBe(true);
    }
    for (let i = 0; i < 3; i++) {
      expect(w.find(`[data-field="lqr-r-${i}"]`).exists()).toBe(true);
    }
    // No redirect copy survives.
    expect(w.find('[data-state="advanced-open"]').text()).not.toContain(
      "Open the full Control surface",
    );
  });

  it("keeps scheduled k_att gains separate from Static-only LPF controller policy", async () => {
    const w = mount(GncControlCard);
    await pickStatic(w, "pid-cascade");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-field="pid-k-att-pitch"]').exists()).toBe(true);
    expect(w.find('[data-field="pid-k-att-yaw"]').exists()).toBe(true);
    expect(w.find('[data-field="pid-k-att-roll"]').exists()).toBe(true);
    expect(w.find('[data-field="pid-omega-lpf-cutoff-hz"]').exists()).toBe(
      false,
    );
    await w.find('[data-action="toggle-controller-policy"]').trigger("click");
    expect(w.find('[data-field="pid-omega-lpf-cutoff-hz"]').exists()).toBe(
      true,
    );
  });

  it("PID-cascade advanced surfaces the per-axis Kp/Ki/Kd grid (9 inputs) — J-OOSC", async () => {
    const w = mount(GncControlCard);
    await pickStatic(w, "pid-cascade");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-field="pid-per-axis-grid"]').exists()).toBe(true);
    for (const axis of ["pitch", "yaw", "roll"]) {
      for (const term of ["kp", "ki", "kd"]) {
        expect(w.find(`[data-field="pid-${term}-${axis}"]`).exists()).toBe(
          true,
        );
      }
    }
  });

  it("three-loop advanced surfaces every operator accel-loop limiter in-card", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await pickStatic(w, "three-loop");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-field="three-loop-t-a"]').exists()).toBe(true);
    expect(w.find('[data-field="three-loop-k-i-a"]').exists()).toBe(true);
    expect(w.find('[data-field="three-loop-accel-int-clamp"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-field="three-loop-q-cmd-max"]').exists()).toBe(true);
    expect(
      w.find('[data-field="three-loop-accel-authority-qbar-coeff"]').exists(),
    ).toBe(true);
    expect(
      w.find('[data-field="three-loop-accel-authority-floor-mps2"]').exists(),
    ).toBe(true);

    await w.find('[data-field="three-loop-q-cmd-max"]').setValue("6.5");
    await w
      .find('[data-field="three-loop-accel-authority-qbar-coeff"]')
      .setValue("0.004");
    await w
      .find('[data-field="three-loop-accel-authority-floor-mps2"]')
      .setValue("7.5");
    expect(gnc.draft.control?.threeLoop).toMatchObject({
      qCmdMax: 6.5,
      accelAuthorityQbarCoeff: 0.004,
      accelAuthorityFloorMps2: 7.5,
    });
  });

  it("INDI advanced surfaces moment saturation + DAL-B throw switch in-card", async () => {
    const w = mount(GncControlCard);
    await w.find('[data-chip="dynamic-inversion"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-field="indi-moment-max-roll"]').exists()).toBe(true);
    expect(w.find('[data-field="indi-moment-max-pitch"]').exists()).toBe(true);
    expect(w.find('[data-field="indi-moment-max-yaw"]').exists()).toBe(true);
    expect(w.find('[data-field="indi-throw-on-singular-g"]').exists()).toBe(
      true,
    );
  });

  it("SMC advanced surfaces K, Φ, and all three moment limits in-card", async () => {
    const gnc = useGncStore();
    const w = mount(GncControlCard);
    await pickStatic(w, "sliding-mode-control");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    for (const axis of ["roll", "pitch", "yaw"]) {
      expect(w.find(`[data-field="smc-k-${axis}"]`).exists()).toBe(true);
      expect(w.find(`[data-field="smc-phi-${axis}"]`).exists()).toBe(true);
      expect(w.find(`[data-field="smc-moment-max-${axis}"]`).exists()).toBe(
        true,
      );
    }
    await w.find('[data-field="smc-moment-max-roll"]').setValue("0.8");
    await w.find('[data-field="smc-moment-max-pitch"]').setValue("8");
    await w.find('[data-field="smc-moment-max-yaw"]').setValue("9");
    expect(gnc.draft.control?.smc).toMatchObject({
      momentMaxRoll: 0.8,
      momentMaxPitch: 8,
      momentMaxYaw: 9,
    });
  });

  it("LMPC advanced surfaces per-axis integral clamp + leak Hz in-card", async () => {
    const w = mount(GncControlCard);
    await w.find('[data-chip="linear-mpc"]').trigger("click");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    for (const axis of ["roll", "pitch", "yaw"]) {
      expect(w.find(`[data-field="lmpc-clamp-${axis}"]`).exists()).toBe(true);
    }
    expect(w.find('[data-field="lmpc-leak-hz"]').exists()).toBe(true);
  });

  it("H∞ static Advanced exposes its controller-wide moment policy", async () => {
    const w = mount(GncControlCard);
    await pickStatic(w, "h-infinity");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-advanced="h-infinity"]').exists()).toBe(true);
    expect(w.find('[data-field="hinf-moment-max-roll"]').exists()).toBe(true);
  });
});

describe("GncControlCard — active prop forwards to GncStepCard", () => {
  it("paints the cyan left-edge accent when active", () => {
    const w = mount(GncControlCard, { props: { active: true } });
    expect(w.find('[data-active-edge="true"]').exists()).toBe(true);
  });
});

// ── J-GNC-LIVE-LAB.CONTROL-PANES — 5 specialised panes ──────────────

// Helper: pick a backend through the picker; the Card closes the
// picker after a pick, so subsequent picks need to re-open it via
// the GncStepCard "Change" pill (`data-action="change-selection"`) —
// same pattern the existing `GncControlCard — Change re-opens the
// picker` describe block uses.
async function pickBackend(
  w: ReturnType<typeof mount>,
  id: string,
): Promise<void> {
  const change = w.find('[data-action="change-selection"]');
  if (change.exists()) await change.trigger("click");
  await w.find(`[data-chip="${id}"]`).trigger("click");
  const staticMode = w.find('[data-mode="static"]');
  if (staticMode.exists()) await staticMode.trigger("click");
}

describe("GncControlCard — LqrTuningPane (per-backend gating + collapsible)", () => {
  it("LQR section + toggle render only when lqr is the picked backend (Rule #16)", async () => {
    const w = mount(GncControlCard);
    // Wrong backend: pane section absent.
    await pickBackend(w, "pid-cascade");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-section="lqr-pane"]').exists()).toBe(false);
    // Right backend: pane section present, collapsed.
    await pickBackend(w, "lqr");
    const section = w.find('[data-section="lqr-pane"]');
    expect(section.exists()).toBe(true);
    expect(section.attributes("data-rule94-surface")).toBe(
      "control-lqr-tuning-pane",
    );
    expect(
      w.find('[data-action="toggle-lqr-pane"]').attributes("aria-expanded"),
    ).toBe("false");
    expect(w.find('[data-state="lqr-pane-open"]').exists()).toBe(false);
  });

  it("clicking the LQR toggle flips aria-expanded + reveals the pane container", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "lqr");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-action="toggle-lqr-pane"]').trigger("click");
    expect(
      w.find('[data-action="toggle-lqr-pane"]').attributes("aria-expanded"),
    ).toBe("true");
    expect(w.find('[data-state="lqr-pane-open"]').exists()).toBe(true);
  });

  it("switching backend away from lqr collapses + unmounts the pane (no zombie state)", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "lqr");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-action="toggle-lqr-pane"]').trigger("click");
    expect(w.find('[data-state="lqr-pane-open"]').exists()).toBe(true);
    // Pick a non-LQR backend.
    await pickBackend(w, "pid-cascade");
    expect(w.find('[data-section="lqr-pane"]').exists()).toBe(false);
  });
});

describe("GncControlCard — MpcTuningPane (per-backend gating + collapsible)", () => {
  it("MPC section + toggle render only when linear-mpc is picked", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "pid-cascade");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-section="mpc-pane"]').exists()).toBe(false);
    await pickBackend(w, "linear-mpc");
    const section = w.find('[data-section="mpc-pane"]');
    expect(section.exists()).toBe(true);
    expect(section.attributes("data-rule94-surface")).toBe(
      "control-mpc-tuning-pane",
    );
  });

  it("MPC toggle reveals the pane container on click", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "linear-mpc");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-action="toggle-mpc-pane"]').trigger("click");
    expect(w.find('[data-state="mpc-pane-open"]').exists()).toBe(true);
  });

  it("MPC section disappears when backend switches to lqr", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "linear-mpc");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-section="mpc-pane"]').exists()).toBe(true);
    await pickBackend(w, "lqr");
    expect(w.find('[data-section="mpc-pane"]').exists()).toBe(false);
  });
});

describe("GncControlCard — SmcTuningPane (per-backend gating + collapsible)", () => {
  it("SMC section renders only when sliding-mode-control is picked", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "lqr");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-section="smc-pane"]').exists()).toBe(false);
    await pickBackend(w, "sliding-mode-control");
    expect(w.find('[data-section="smc-pane"]').exists()).toBe(true);
    expect(
      w.find('[data-section="smc-pane"]').attributes("data-rule94-surface"),
    ).toBe("control-smc-tuning-pane");
  });

  it("SMC toggle is collapsed by default + flips on click", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "sliding-mode-control");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(
      w.find('[data-action="toggle-smc-pane"]').attributes("aria-expanded"),
    ).toBe("false");
    await w.find('[data-action="toggle-smc-pane"]').trigger("click");
    expect(
      w.find('[data-action="toggle-smc-pane"]').attributes("aria-expanded"),
    ).toBe("true");
    expect(w.find('[data-state="smc-pane-open"]').exists()).toBe(true);
  });

  it("SMC section disappears when backend switches away", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "sliding-mode-control");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-section="smc-pane"]').exists()).toBe(true);
    await pickBackend(w, "three-loop");
    expect(w.find('[data-section="smc-pane"]').exists()).toBe(false);
  });
});

describe("GncControlCard — IndiInspectorPane (per-backend gating + collapsible)", () => {
  it("INDI section renders only when dynamic-inversion is picked", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "pid-cascade");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-section="indi-pane"]').exists()).toBe(false);
    await pickBackend(w, "dynamic-inversion");
    const section = w.find('[data-section="indi-pane"]');
    expect(section.exists()).toBe(true);
    expect(section.attributes("data-rule94-surface")).toBe(
      "control-indi-inspector-pane",
    );
  });

  it("INDI toggle reveals the pane on click", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "dynamic-inversion");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    await w.find('[data-action="toggle-indi-pane"]').trigger("click");
    expect(w.find('[data-state="indi-pane-open"]').exists()).toBe(true);
  });

  it("INDI section disappears when backend switches away", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "dynamic-inversion");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-section="indi-pane"]').exists()).toBe(true);
    await pickBackend(w, "lqr");
    expect(w.find('[data-section="indi-pane"]').exists()).toBe(false);
  });
});

describe("GncControlCard — AttitudeDesignSummary (ATTITUDE_FAMILY gating)", () => {
  it("design-summary section appears for every ATTITUDE_FAMILY backend (lqr/lmpc/h-inf/smc)", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "lqr");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-section="design-summary-pane"]').exists()).toBe(true);
    for (const backend of [
      "linear-mpc",
      "h-infinity",
      "sliding-mode-control",
    ]) {
      await pickBackend(w, backend);
      expect(w.find('[data-section="design-summary-pane"]').exists()).toBe(
        true,
      );
    }
  });

  it("design-summary section is HIDDEN for non-attitude backends (pid-cascade + three-loop + dynamic-inversion)", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "pid-cascade");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    expect(w.find('[data-section="design-summary-pane"]').exists()).toBe(false);
    for (const backend of ["three-loop", "dynamic-inversion"]) {
      await pickBackend(w, backend);
      expect(w.find('[data-section="design-summary-pane"]').exists()).toBe(
        false,
      );
    }
  });

  it("design-summary section + toggle render with the matching ATTITUDE_FAMILY backend (Rule #94 marker)", async () => {
    const w = mount(GncControlCard);
    await pickBackend(w, "lqr");
    await w.find('[data-action="toggle-advanced"]').trigger("click");
    const section = w.find('[data-section="design-summary-pane"]');
    expect(section.exists()).toBe(true);
    expect(section.attributes("data-rule94-surface")).toBe(
      "control-attitude-design-summary",
    );
    // Toggle starts collapsed (Rule #94 progressive disclosure).
    expect(
      w
        .find('[data-action="toggle-design-summary"]')
        .attributes("aria-expanded"),
    ).toBe("false");
    await w.find('[data-action="toggle-design-summary"]').trigger("click");
    expect(
      w
        .find('[data-action="toggle-design-summary"]')
        .attributes("aria-expanded"),
    ).toBe("true");
    // The open-container reveals + carries the rule-94 state marker.
    expect(w.find('[data-state="design-summary-open"]').exists()).toBe(true);
  });
});
