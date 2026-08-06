// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.21.21-F4 — Page 2.3 signed/frozen visual + read-only guard
// (Rule #31 category 6: "input looks alive but is read-only").
//
// When the mission draft is signed, MissionWizardLayout provides
// `wizardSigned = true`. Page 2.3 must then:
//   (a) disable every input (attitude / azimuth / window) + freeze the
//       launcher picker (all 10 archetypes disabled, signed tooltip);
//   (b) bail its mutation handlers (`patch`, `selectLauncherType`) and the
//       default-materialising `watchEffect` so a frozen draft is never
//       mutated and never gets a fresh launchSetup written.
//
// Mirrors Page 1.2 / Page 1.7's signed-draft pattern (Rule #23) — the store
// guard (J-R7.53) is the backstop; this is the operator-visible affordance.
//
// @req SR-LAUNCH-UI-001 Rule #16 Rule #23 Rule #31
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

vi.mock("@/api/launchers", () => {
  const entry = (id: string, applicableLaunchModes: readonly string[]) => ({
    id,
    displayName: id.replace(/_/g, " "),
    description: "test launcher registry entry",
    reference: "test",
    dal: "D",
    availability: "available",
    requiredCapabilities: [],
    applicablePhases: [],
    applicableLaunchModes,
    paramSchema: { type: "object", properties: {} },
  });

  return {
    fetchLauncherList: vi.fn(() =>
      Promise.resolve({
        archetypes: [
          entry("free_body", ["ground", "air", "ship"]),
          entry("rail", ["ground"]),
          entry("tube", ["ground"]),
          entry("soft_tube", ["ground"]),
          entry("canister_vls", ["ground", "ship"]),
          entry("silo", ["ground"]),
          entry("tel", ["ground"]),
          entry("tower", ["ground"]),
          entry("aircraft_pylon", ["air"]),
          entry("aircraft_rail", ["air"]),
        ],
      }),
    ),
  };
});

vi.mock("@/components/wizard/launchers/LaunchPlatformPreviewRail.vue", () => ({
  default: {
    name: "LaunchPlatformPreviewRail",
    template: '<div data-testid="rail-stub" />',
    props: ["compact"],
  },
}));

import Page23LaunchSetup from "@/views/stage2/Page23LaunchSetup.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import {
  freshLaunchModeSpec,
  type LaunchModeSpec,
  type LaunchSetupSpec,
} from "@/types/simulationScenario";
import {
  replaceLauncherConfig,
  switchLauncherArchetype,
} from "@/composers/launcherTypeTransition";

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
  vi.clearAllMocks();
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
});

function mountPage(
  signed: boolean,
  opts: { canonicalSigned?: boolean } = {},
): VueWrapper {
  // Set the CANONICAL signed state on the store as well as the injected
  // `wizardSigned` provide. Page 2.3's seeding watchEffect now gates on
  // `mission.signedAt` (the real "frozen draft" predicate) rather than
  // the broader `wizardSigned` flag — which is also true for a
  // locked catalog reference where seeding defaults IS the right thing
  // to do (the inputs stay disabled via the inject regardless).
  if (opts.canonicalSigned ?? signed) {
    useSimulationScenarioStore().signedAt = "2026-01-01T00:00:00.000Z";
  }
  wrapper = mount(Page23LaunchSetup, {
    global: {
      // MissionWizardLayout provides this via provide('wizardSigned', ...).
      provide: { wizardSigned: ref(signed) },
      stubs: {
        WizardFooter: {
          name: "WizardFooter",
          template: '<div data-testid="footer-stub" />',
          props: ["pages", "canContinue"],
        },
        BaseLauncherForm: {
          name: "BaseLauncherForm",
          template: '<div data-testid="base-form-stub" />',
          props: ["archetype"],
        },
        LauncherTypePicker: {
          name: "LauncherTypePicker",
          // Echo the disabled-set size + tooltip back so the test can assert
          // the frozen state without depending on the real picker internals.
          template:
            '<div data-testid="picker-stub" :data-disabled-count="disabled ? disabled.size : 0" :data-tooltip="disabledTooltip ?? \'\'" :data-readonly="readOnlyDisabled ? \'true\' : \'false\'" />',
          props: [
            "selected",
            "disabled",
            "disabledTooltip",
            "readOnlyDisabled",
          ],
          emits: ["select"],
        },
      },
    },
  });
  return wrapper;
}

function seedLaunchSetup(mission: ReturnType<typeof useSimulationScenarioStore>): void {
  const s: LaunchSetupSpec = {
    elevation_deg: 80,
    azimuth_mode: "manual",
    azimuth_deg: 90,
    window_start: null,
    window_end: null,
  };
  // Author before the page treats it as signed so the inputs render.
  mission.update({ launchSetup: s });
}

async function flush(w: VueWrapper): Promise<void> {
  for (let i = 0; i < 4; i += 1) {
    await Promise.resolve();
    await w.vm.$nextTick();
  }
}

describe("Page 2.3 signed/frozen read-only (F4)", () => {
  it("disables attitude / azimuth / window inputs when signed", async () => {
    seedLaunchSetup(useSimulationScenarioStore());
    const w = mountPage(true);
    await flush(w);
    expect(
      (w.find("#setup-attitude").element as HTMLInputElement).disabled,
    ).toBe(true);
    expect(
      (w.find("#setup-azimuth").element as HTMLInputElement).disabled,
    ).toBe(true);
    expect((w.find("#window-start").element as HTMLInputElement).disabled).toBe(
      true,
    );
    expect((w.find("#window-end").element as HTMLInputElement).disabled).toBe(
      true,
    );
  });

  it("leaves the inputs editable when not signed", async () => {
    seedLaunchSetup(useSimulationScenarioStore());
    const w = mountPage(false);
    await flush(w);
    expect(
      (w.find("#setup-attitude").element as HTMLInputElement).disabled,
    ).toBe(false);
    expect(
      (w.find("#setup-azimuth").element as HTMLInputElement).disabled,
    ).toBe(false);
    expect((w.find("#window-start").element as HTMLInputElement).disabled).toBe(
      false,
    );
  });

  it("freezes the whole launcher picker (all 10 archetypes) with a signed tooltip", async () => {
    seedLaunchSetup(useSimulationScenarioStore());
    const w = mountPage(true);
    await flush(w);
    const picker = w.find('[data-testid="picker-stub"]');
    expect(picker.attributes("data-disabled-count")).toBe("10");
    expect(picker.attributes("data-tooltip")).toMatch(/signed/i);
  });

  it("gates the unsigned picker from launch mode, not rocket catalog", async () => {
    seedLaunchSetup(useSimulationScenarioStore());
    const w = mountPage(false);
    await flush(w);
    const picker = w.find('[data-testid="picker-stub"]');
    // Default ground launch enables the 8 ground-capable archetypes and only
    // disables the two aircraft cards. The rocket catalog is only a hint now.
    expect(picker.attributes("data-disabled-count")).toBe("2");
    expect(picker.attributes("data-tooltip")).toMatch(/launch mode/i);
  });

  it("air launch opens the aircraft platform family even for a non-air catalog rocket", async () => {
    const mission = useSimulationScenarioStore();
    seedLaunchSetup(mission);
    mission.update({
      launchMode: { ...freshLaunchModeSpec(), mode: "air" },
    });
    const w = mountPage(false);
    await flush(w);
    const picker = w.find('[data-testid="picker-stub"]');
    // Air launch enables free_body + aircraft_pylon + aircraft_rail.
    expect(picker.attributes("data-disabled-count")).toBe("7");
  });

  it("catalog-reference lock stays readable and labels the launcher surface as read-only", async () => {
    const mission = useSimulationScenarioStore();
    seedLaunchSetup(mission);
    mission.update({
      launchMode: switchLauncherArchetype(
        freshLaunchModeSpec(),
        "free_body",
      ),
    });

    const w = mountPage(true, { canonicalSigned: false });
    await flush(w);

    expect(mission.signedAt).toBeNull();
    expect(w.find('[data-testid="launch-setup-readonly-notice"]').exists()).toBe(
      true,
    );
    const surface = w.find('[data-testid="launch-setup-readonly-surface"]');
    expect(surface.classes()).toContain("outline-warning/35");

    const elevation = w.find("#setup-attitude");
    expect((elevation.element as HTMLInputElement).disabled).toBe(true);
    expect(elevation.classes().join(" ")).not.toContain("opacity-50");
    expect(elevation.classes()).toContain("disabled:opacity-100");
    expect(elevation.classes()).toContain(
      "disabled:[-webkit-text-fill-color:var(--color-text-primary)]",
    );
    expect((elevation.element as HTMLInputElement).value).toBe("80");
    const azimuth = w.find("#setup-azimuth");
    expect((azimuth.element as HTMLInputElement).disabled).toBe(true);
    expect(azimuth.classes().join(" ")).not.toContain("opacity-50");
    expect(azimuth.classes()).toContain("disabled:opacity-100");
    expect(azimuth.classes()).toContain(
      "disabled:[-webkit-text-fill-color:var(--color-text-primary)]",
    );
    expect((azimuth.element as HTMLInputElement).value).toBe("90");

    const picker = w.find('[data-testid="picker-stub"]');
    expect(picker.attributes("data-disabled-count")).toBe("10");
    expect(picker.attributes("data-readonly")).toBe("true");
    expect(picker.attributes("data-tooltip")).toMatch(/catalog reference/i);
  });

  it("does not materialise launchSetup defaults on a signed draft (watchEffect bails)", async () => {
    const mission = useSimulationScenarioStore();
    const w = mountPage(true); // launchSetup left null + signed
    await flush(w);
    expect(mission.draft.launchSetup).toBeNull();
  });

  it("patch() is a no-op while signed (handler bail, not just the store guard)", async () => {
    const mission = useSimulationScenarioStore();
    seedLaunchSetup(mission);
    const w = mountPage(true);
    await flush(w);
    // Force an input event on the (disabled) attitude field; patch must bail.
    await w.find("#setup-attitude").setValue("45");
    expect(mission.draft.launchSetup?.elevation_deg).toBe(80); // unchanged
  });

  it("onAzimuthInput is a no-op while signed (wrap path handler bail)", async () => {
    const mission = useSimulationScenarioStore();
    seedLaunchSetup(mission);
    const w = mountPage(true);
    await flush(w);

    const azimuth = w.find<HTMLInputElement>("#setup-azimuth");
    azimuth.element.value = "450";
    await azimuth.trigger("input");
    await flush(w);

    expect(mission.draft.launchSetup?.azimuth_deg).toBe(90); // unchanged
  });

  it("resets a mode-incompatible launcher to free_body once the registry resolves", async () => {
    const mission = useSimulationScenarioStore();
    seedLaunchSetup(mission);
    mission.update({
      launchMode: replaceLauncherConfig(
        freshLaunchModeSpec(),
        "aircraft_pylon",
        {
          pylon_station_index: 2,
          eject_velocity_m_s: 4.5,
        },
      ),
    });

    const w = mountPage(false);
    await flush(w);

    expect(mission.draft.launchMode?.launcher_type).toBe("free_body");
    expect(mission.draft.launchMode?.launcher_config).toBeUndefined();
  });

  it("drops the previous archetype config when the operator selects a different launcher", async () => {
    const mission = useSimulationScenarioStore();
    seedLaunchSetup(mission);
    mission.update({
      launchMode: {
        ...freshLaunchModeSpec(),
        mode: "ground",
        launcher_type: "tube",
        launcher_config: {
          tube_length_m: 3.3,
          tube_inner_diameter_m: 2.44,
        },
      } as unknown as LaunchModeSpec,
    });

    const w = mountPage(false);
    await flush(w);
    w.findComponent({ name: "LauncherTypePicker" }).vm.$emit(
      "select",
      "free_body",
    );
    await flush(w);

    expect(mission.draft.launchMode?.launcher_type).toBe("free_body");
    expect(mission.draft.launchMode?.launcher_config).toBeUndefined();
  });

  it("repairs an already-persisted free_body draft carrying stale tube fields", async () => {
    const mission = useSimulationScenarioStore();
    seedLaunchSetup(mission);
    // Simulate a draft persisted by an older version. The current mutation
    // API correctly rejects discriminator/payload mismatches before they can
    // enter the store; hydration still has to repair already-stored data.
    mission.draft.launchMode = {
      ...freshLaunchModeSpec(),
      mode: "ground",
      launcher_type: "free_body",
      launcher_config: {
        tube_length_m: 3.3,
        tube_inner_diameter_m: 2.44,
      },
    } as unknown as LaunchModeSpec;

    const w = mountPage(false);
    await flush(w);

    expect(mission.draft.launchMode?.launcher_type).toBe("free_body");
    expect(mission.draft.launchMode?.launcher_config).toBeUndefined();
  });

  it("does not reset an incompatible launcher on a signed draft", async () => {
    const mission = useSimulationScenarioStore();
    seedLaunchSetup(mission);
    mission.update({
      launchMode: switchLauncherArchetype(
        freshLaunchModeSpec(),
        "aircraft_pylon",
      ),
    });

    const w = mountPage(true);
    await flush(w);

    expect(mission.draft.launchMode?.launcher_type).toBe("aircraft_pylon");
  });
});

// ---------------------------------------------------------------------------
// Source-text — the shared layout provides the signed state + shows the banner
// (the global visual indicator, visible on every Stage 2 page).
// ---------------------------------------------------------------------------
const LAYOUT_SRC = readFileSync(
  resolve(
    dirname(fileURLToPath(import.meta.url)),
    "..",
    "MissionWizardLayout.vue",
  ),
  "utf-8",
);

describe("MissionWizardLayout — signed banner + provide (F4)", () => {
  it("computes isSigned from mission.signedAt and bridges wizardSigned through wizardLocked", () => {
    expect(LAYOUT_SRC).toMatch(
      /const\s+isSigned\s*=\s*computed\([\s\S]*?mission\.signedAt/,
    );
    expect(LAYOUT_SRC).toMatch(/const\s+isWizardLocked\s*=\s*computed/);
    expect(LAYOUT_SRC).toMatch(
      /provide\(\s*['"]wizardLocked['"]\s*,\s*isWizardLocked\s*\)/,
    );
    expect(LAYOUT_SRC).toMatch(
      /provide\(\s*['"]wizardSigned['"]\s*,\s*isWizardLocked\s*\)/,
    );
  });

  it("renders the signed-frozen banner gated on isSigned", () => {
    expect(LAYOUT_SRC).toContain('data-testid="mission-signed-banner"');
    expect(LAYOUT_SRC).toMatch(/v-if="isSigned"/);
  });
});
