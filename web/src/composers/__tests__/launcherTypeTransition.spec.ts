import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import {
  isMissionOwnedLauncherConfigReady,
  materializeMissionOwnedLauncherConfig,
  reconcileLauncherConfig,
  reconcileLauncherSelection,
  switchLauncherArchetype,
} from "@/composers/launcherTypeTransition";
import { freshLaunchModeSpec } from "@/types/simulationScenario";

const TEST_DIR = dirname(fileURLToPath(import.meta.url));

describe("switchLauncherArchetype", () => {
  it("A→B removes an incompatible config bag when the discriminator changes", () => {
    const current = {
      ...freshLaunchModeSpec(),
      launcher_type: "tube" as const,
      launcher_config: {
        tube_length_m: 3.3,
        tube_inner_diameter_m: 2.44,
      },
    };

    const next = switchLauncherArchetype(current, "free_body");

    expect(next.launcher_type).toBe("free_body");
    expect(next).not.toHaveProperty("launcher_config");
    expect(current.launcher_config).toEqual({
      tube_length_m: 3.3,
      tube_inner_diameter_m: 2.44,
    });
  });

  it("B→A also removes the previous variant payload", () => {
    const current = {
      ...freshLaunchModeSpec(),
      launcher_type: "rail" as const,
      launcher_config: { rail_length_m: 8 },
    };

    const next = switchLauncherArchetype(current, "tube");

    expect(next.launcher_type).toBe("tube");
    expect(next).not.toHaveProperty("launcher_config");
  });

  it("preserves manual config when the current archetype is re-selected", () => {
    const current = {
      ...freshLaunchModeSpec(),
      launcher_type: "tube" as const,
      launcher_config: { tube_length_m: 3.3 },
    };

    expect(switchLauncherArchetype(current, "tube")).toBe(current);
  });

  it("materialises derived rail geometry without overwriting a manual value", () => {
    const current = {
      ...freshLaunchModeSpec(),
      launcher_type: "rail" as const,
      launcher_config: { rail_length_m: 9 },
    };

    const next = materializeMissionOwnedLauncherConfig(current, "rail", null, {
      rail_length_m: 4.75,
      rail_effective_length_m: 4.275,
    });

    expect(next.launcher_config).toEqual({
      rail_length_m: 9,
      rail_effective_length_m: 4.275,
    });
    expect(isMissionOwnedLauncherConfigReady(next)).toBe(true);
  });

  it("requires a mission-owned payload for every non-free-body launcher", () => {
    expect(
      isMissionOwnedLauncherConfigReady({
        ...freshLaunchModeSpec(),
        launcher_type: "tube",
      }),
    ).toBe(false);
    expect(
      isMissionOwnedLauncherConfigReady({
        ...freshLaunchModeSpec(),
        launcher_type: "tube",
        launcher_config: {},
      }),
    ).toBe(true);
    expect(
      isMissionOwnedLauncherConfigReady({
        ...freshLaunchModeSpec(),
        launcher_type: "free_body",
      }),
    ).toBe(true);
  });

  it("rejects incomplete or cross-field-invalid rail geometry", () => {
    const base = {
      ...freshLaunchModeSpec(),
      launcher_type: "rail" as const,
    };
    expect(isMissionOwnedLauncherConfigReady(base)).toBe(false);
    expect(
      isMissionOwnedLauncherConfigReady({
        ...base,
        launcher_config: {
          rail_length_m: 4,
          rail_effective_length_m: 5,
        },
      }),
    ).toBe(false);
    expect(
      isMissionOwnedLauncherConfigReady({
        ...base,
        launcher_config: {
          rail_length_m: 5,
          rail_effective_length_m: 4,
        },
      }),
    ).toBe(true);
  });

  it("repairs a persisted mixed bag while preserving valid overrides", () => {
    const current = {
      ...freshLaunchModeSpec(),
      launcher_type: "tube" as const,
      launcher_config: {
        tube_length_m: 3.3,
        tube_inner_diameter_m: 2.44,
        rail_length_m: 8,
      },
    };

    expect(
      reconcileLauncherConfig(current, [
        "tube_length_m",
        "tube_inner_diameter_m",
      ]),
    ).toMatchObject({
      launcher_type: "tube",
      launcher_config: {
        tube_length_m: 3.3,
        tube_inner_diameter_m: 2.44,
      },
    });
  });

  it("removes a stale bag from an already-selected free_body draft", () => {
    const current = {
      ...freshLaunchModeSpec(),
      launcher_type: "free_body" as const,
      launcher_config: {
        tube_length_m: 3.3,
        tube_inner_diameter_m: 2.44,
      },
    };

    expect(reconcileLauncherConfig(current, [])).not.toHaveProperty(
      "launcher_config",
    );
  });

  it("stale hydration repairs against the generated canonical key map", () => {
    const current = {
      ...freshLaunchModeSpec(),
      launcher_type: "tube" as const,
      launcher_config: {
        tube_length_m: 3.3,
        rail_length_m: 8,
      },
    };

    expect(reconcileLauncherSelection(current)).toMatchObject({
      launcher_type: "tube",
      launcher_config: { tube_length_m: 3.3 },
    });
  });

  it("is the single transition path for the picker and preview rail", () => {
    const pageSource = readFileSync(
      resolve(TEST_DIR, "../../views/stage2/Page23LaunchSetup.vue"),
      "utf-8",
    );
    const railSource = readFileSync(
      resolve(
        TEST_DIR,
        "../../components/wizard/launchers/LaunchPlatformPreviewRail.vue",
      ),
      "utf-8",
    );
    const recordAdapterSource = readFileSync(
      resolve(TEST_DIR, "../missionRecordToDraft.ts"),
      "utf-8",
    );
    const storeSource = readFileSync(
      resolve(TEST_DIR, "../../stores/useSimulationScenarioStore.ts"),
      "utf-8",
    );

    expect(pageSource.match(/switchLauncherArchetype\(/g)).toHaveLength(2);
    expect(railSource.match(/switchLauncherArchetype\(/g)).toHaveLength(1);
    expect(recordAdapterSource).toContain(
      "reconcileLauncherSelection(candidate)",
    );
    expect(storeSource).toContain(
      "reconcileLauncherSelection(cachedLaunchMode as LaunchModeSpec)",
    );
  });
});
