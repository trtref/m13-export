import { describe, expect, it } from "vitest";

import { buildNavigationParams } from "@/composers/navigationParams";
import {
  defaultNavigationChainConfig,
  defaultNavigationSpec,
  type GncDraft,
} from "@/types/gnc";

describe("buildNavigationParams — estimator chain", () => {
  it("projects the exact ordered runtime stages and excludes design-only policy", () => {
    const draft = { sensors: null, navigation: {
      ...defaultNavigationSpec(),
      backend: "chain",
      chain: {
        ...defaultNavigationChainConfig(),
        policy: "wcet_only",
        wcetBudgetUs: 9876,
        stages: [
          { backend: "ckf15", phase: "terminal", enabled: true },
          { backend: "ekf22", phase: null, enabled: false },
        ],
      },
    } } as GncDraft;

    expect(buildNavigationParams(draft)?.chain).toEqual({
      stages: [
        { backend: "ckf15", phase: "terminal", enabled: true },
        { backend: "ekf22", phase: null, enabled: false },
      ],
    });
    expect(buildNavigationParams(draft)?.chain).not.toHaveProperty("policy");
    expect(buildNavigationParams(draft)?.chain).not.toHaveProperty(
      "wcetBudgetUs",
    );
  });

  it("does not leak a chain payload under a different discriminator", () => {
    const draft = { sensors: null, navigation: {
      ...defaultNavigationSpec(),
      backend: "ekf15",
      chain: defaultNavigationChainConfig(),
    } } as GncDraft;
    expect(buildNavigationParams(draft)?.chain).toBeUndefined();
  });
});
