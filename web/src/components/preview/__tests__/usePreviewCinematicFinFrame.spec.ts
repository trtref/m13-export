// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5M -- fin visualizer frame driver contract.

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import * as THREE from "three";
import { describe, expect, it } from "vitest";

import {
  createPreviewCinematicFinFrameDriver,
  type PreviewCinematicFinFrameRocket,
} from "@/components/preview/usePreviewCinematicFinFrame";

const WEB_ROOT = resolve(__dirname, "..", "..", "..");
const SRC = readFileSync(
  resolve(WEB_ROOT, "components/preview/usePreviewCinematicFinFrame.ts"),
  "utf-8",
);

function rocket(finCount: number): PreviewCinematicFinFrameRocket {
  return {
    group: new THREE.Group(),
    controlSurfaces: Array.from(
      { length: finCount },
      () => new THREE.Object3D(),
    ),
  };
}

describe("usePreviewCinematicFinFrame", () => {
  it("centralizes exact, deterministic hinge replay from logged radians", () => {
    expect(SRC).toContain(
      "readonly controlSurfaces: readonly THREE.Object3D[]",
    );
    expect(SRC).toContain("loggedFinDeflectionRad(commands, i)");
    expect(SRC).toContain(
      "fin.rotation.x = loggedFinDeflectionRad(commands, i)",
    );
    expect(SRC).not.toMatch(/DEFAULT_SMOOTHING|DEFAULT_MAX_FINS/);
  });

  it("applies each logged post-actuator radian value exactly", () => {
    const driver = createPreviewCinematicFinFrameDriver();
    const built = rocket(4);

    const state = driver.applyFrame({
      rocket: built,
      activeSnapshot: { finDeflections: [0.1, -0.2, 0.3, -0.4] },
    });

    expect(state).toEqual({ updatedFins: 4 });
    expect(built.controlSurfaces[0].rotation.x).toBeCloseTo(0.1);
    expect(built.controlSurfaces[1].rotation.x).toBeCloseTo(-0.2);
    expect(built.controlSurfaces[2].rotation.x).toBeCloseTo(0.3);
    expect(built.controlSurfaces[3].rotation.x).toBeCloseTo(-0.4);
  });

  it("makes the same scrubber sample history-independent", () => {
    const driver = createPreviewCinematicFinFrameDriver();
    const built = rocket(1);
    built.controlSurfaces[0].rotation.set(1, 0, 0);

    driver.applyFrame({
      rocket: built,
      activeSnapshot: { finDeflections: [0.35] },
    });
    expect(built.controlSurfaces[0].rotation.x).toBeCloseTo(0.35);

    built.controlSurfaces[0].rotation.x = -1;
    driver.applyFrame({
      rocket: built,
      activeSnapshot: { finDeflections: [0.35] },
    });
    expect(built.controlSurfaces[0].rotation.x).toBeCloseTo(0.35);
  });

  it("holds missing or non-finite channels at neutral", () => {
    const driver = createPreviewCinematicFinFrameDriver();
    const built = rocket(2);

    driver.applyFrame({
      rocket: built,
      activeSnapshot: { finDeflections: [Number.NaN] },
    });

    expect(built.controlSurfaces[0].rotation.x).toBe(0);
    expect(built.controlSurfaces[1].rotation.x).toBe(0);
  });

  it("skips missing rocket, snapshot, or fin list without throwing", () => {
    const driver = createPreviewCinematicFinFrameDriver();
    const built = { group: new THREE.Group(), controlSurfaces: [] };

    expect(
      driver.applyFrame({
        rocket: null,
        activeSnapshot: { finDeflections: [1] },
      }),
    ).toEqual({ updatedFins: 0 });
    expect(driver.applyFrame({ rocket: built, activeSnapshot: null })).toEqual({
      updatedFins: 0,
    });
    expect(
      driver.applyFrame({
        rocket: built,
        activeSnapshot: { finDeflections: [1] },
      }),
    ).toEqual({ updatedFins: 0 });
  });
});
