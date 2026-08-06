// SPDX-License-Identifier: Apache-2.0
// J-CINEMA-LAUNCHER — regression for the default Cesium world dropping the
// launcher while it moved only the rocket into Cesium's depth buffer.

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

const SRC = readFileSync(resolve(__dirname, "../Page44Cinema.vue"), "utf-8");

describe("Page44Cinema launcher bridge", () => {
  it("exports the built launcher and forwards it to the Cesium world", () => {
    expect(SRC).toContain("exportPreviewCinematicLauncherGlbUrl");
    expect(SRC).toContain("generatedCesiumLauncherModelUrl");
    expect(SRC).toMatch(
      /exportPreviewCinematicLauncherGlbUrl\(\s*vehicleScene\?\.launcher \?\? null,\s*built\?\.metadata\.total_length_m \?\? null,\s*sceneReferenceGeometry,?\s*\)/u,
    );
    expect(SRC).toContain(
      ':launcher-model-url="generatedCesiumLauncherModelUrl"',
    );
  });

  it("does not retain the removed legacy Three.js launcher path", () => {
    expect(SRC).not.toContain("measurePreviewCinematicLauncherMountTransform");
    expect(SRC).not.toContain("applyPreviewCinematicLauncherMountToRocketPose");
    expect(SRC).not.toContain("worldEngine");
  });

  it("revokes the generated launcher URL during scene disposal", () => {
    expect(SRC).toMatch(
      /function disposeScene\(\): void \{[\s\S]*?replaceGeneratedCesiumLauncherModelUrl\(null\)/u,
    );
  });

  it("uses run-snapshot launcher identity and rebuilds when the run changes", () => {
    expect(SRC).toContain("resolvePreviewCinematicLauncherSelection");
    expect(SRC).toMatch(/runSnapshot: sim\.lastRunSnapshot/u);
    expect(SRC).toMatch(
      /launcherSelection: cinematicLauncherSelection\.value/u,
    );
    expect(SRC).toMatch(
      /:key="`cinema-world-cesium-\$\{cinemaVisualIdentity\}-\$\{[\s\S]*?cinemaEffectsLayerEnabled \? 'effects' : 'model-only'[\s\S]*?\}`"/u,
    );
    expect(SRC).toMatch(/return `run-\$\{snapshot\.requestHash\}`/u);
  });
});
