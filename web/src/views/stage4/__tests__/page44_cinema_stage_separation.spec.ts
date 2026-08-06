// SPDX-License-Identifier: Apache-2.0

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

const SOURCE = readFileSync(
  resolve(__dirname, "..", "Page44Cinema.vue"),
  "utf-8",
);

describe("Page44 Cinema native stage separation", () => {
  it("holds native stage identity until the preserved separation row", () => {
    expect(SOURCE).toMatch(
      /const activeConfigurationSample = frac === 1 \? b : a/,
    );
    expect(SOURCE).toMatch(
      /current_stage: activeConfigurationSample\.current_stage \?\? 0/,
    );
    expect(SOURCE).toContain("never switch it half a history interval early");
  });

  it("switches the Cesium body, dimensions, CG envelope, and fins as one configuration", () => {
    expect(SOURCE).toContain("exportPreviewCinematicStageGlbVariants(");
    expect(SOURCE).toMatch(
      /variant\.stageIndex === activeCinemaStageIndex\.value/,
    );
    expect(SOURCE).toMatch(
      /activeCinemaStageIndex\.value > 0[\s\S]*activeCesiumStageVariant\.value\?\.modelUrl/,
    );
    expect(SOURCE).toContain(
      "activeCesiumStageVariant.value?.referenceGeometry",
    );
    expect(SOURCE).toContain(
      "activeCesiumStageVariant.value?.controlSurfaceGeometry",
    );
  });

  it("revokes every generated stage GLB when the scene is rebuilt or disposed", () => {
    expect(SOURCE).toMatch(
      /for \(const variant of generatedCesiumStageVariants\.value\)[\s\S]*URL\.revokeObjectURL\(variant\.modelUrl\)/,
    );
    expect(SOURCE).toMatch(
      /function disposeScene\(\)[\s\S]*replaceGeneratedCesiumStageVariants\(\[\]\)/,
    );
  });
});
