import { describe, expect, it } from "vitest";

import { transitionNavigationBackend } from "@/composers/navigationTuning";
import {
  defaultNavigationChainConfig,
  defaultNavigationSpec,
} from "@/types/gnc";

describe("transitionNavigationBackend", () => {
  it("extends EKF15 diagonals to EKF22 atomically while preserving shared tuning", () => {
    const current = {
      ...defaultNavigationSpec(),
      backend: "ekf15" as const,
      ekfQDiag: [0.12, 0.02, 0.003, 0.0004],
      ekfRDiag: [9, 0.25, 4],
    };
    const next = transitionNavigationBackend(current, "ekf22");
    expect(next.backend).toBe("ekf22");
    expect(next.ekfQDiag).toEqual([
      0.12, 0.02, 0.003, 0.0004, 1e-6, 1e-8, 1e-6,
    ]);
    expect(next.ekfRDiag).toEqual([9, 0.25, 4, 0.01]);
    expect(next.q).toHaveLength(22);
    expect(next.r).toHaveLength(10);
  });

  it.each(["ekf15", "ukf15", "ckf15"] as const)(
    "truncates EKF22 diagonals when switching to %s",
    (backend) => {
      const current = {
        ...defaultNavigationSpec(),
        backend: "ekf22" as const,
        ekfQDiag: [1, 2, 3, 4, 5, 6, 7],
        ekfRDiag: [8, 9, 10, 11],
      };
      const next = transitionNavigationBackend(current, backend);
      expect(next.ekfQDiag).toEqual([1, 2, 3, 4]);
      expect(next.ekfRDiag).toEqual([8, 9, 10]);
      expect(next.q).toHaveLength(15);
      expect(next.r).toHaveLength(6);
    },
  );

  it("repairs invalid shared entries with target defaults", () => {
    const current = {
      ...defaultNavigationSpec(),
      backend: "ekf15" as const,
      ekfQDiag: [Number.NaN, -1, 0, 0.2],
      ekfRDiag: [0, Number.POSITIVE_INFINITY, 2],
    };
    const next = transitionNavigationBackend(current, "ekf22");
    expect(next.ekfQDiag).toEqual([
      0.05, 0.005, 1e-4, 0.2, 1e-6, 1e-8, 1e-6,
    ]);
    expect(next.ekfRDiag).toEqual([4, 0.04, 2, 0.01]);
  });

  it.each(["truth", "noisy"] as const)(
    "normalizes persisted EKF22 covariance dimensions when switching to %s",
    (backend) => {
      const current = {
        ...defaultNavigationSpec(),
        backend: "ekf22" as const,
        q: Array.from({ length: 22 }, (_, i) => i + 1),
        r: Array.from({ length: 10 }, (_, i) => i + 1),
      };
      const next = transitionNavigationBackend(current, backend);
      expect(next.q).toEqual(Array.from({ length: 15 }, (_, i) => i + 1));
      expect(next.r).toEqual(Array.from({ length: 6 }, (_, i) => i + 1));
    },
  );

  it("keeps the chain discriminator and payload atomic through A→B→A", () => {
    const a = transitionNavigationBackend(defaultNavigationSpec(), "chain");
    expect(a.backend).toBe("chain");
    expect(a.chain).toEqual(defaultNavigationChainConfig());

    const b = transitionNavigationBackend(a, "ekf15");
    expect(b.backend).toBe("ekf15");
    expect(b.chain).toBeUndefined();

    const restored = transitionNavigationBackend(b, "chain");
    expect(restored.backend).toBe("chain");
    expect(restored.chain).toEqual(defaultNavigationChainConfig());
  });

  it("preserves an already-valid chain on chain→chain reconciliation", () => {
    const chain = {
      ...defaultNavigationSpec(),
      backend: "chain" as const,
      chain: {
        ...defaultNavigationChainConfig(),
        stages: [
          { backend: "ckf15" as const, phase: "terminal" as const, enabled: true },
        ],
      },
    };
    expect(transitionNavigationBackend(chain, "chain").chain).toEqual(chain.chain);
  });
});
