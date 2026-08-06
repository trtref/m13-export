// SPDX-License-Identifier: Apache-2.0
//
// Focused source contracts for the Cinema vehicle-identity and true-scale
// inspection framing path. Full Cesium rendering is covered by the adjacent
// component suite; these guards keep Page 4.4 from silently returning to the
// mutable-live-draft / distant-follow composition that made Raj look like a
// striped rod.

import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const __dirname = dirname(fileURLToPath(import.meta.url));
const cinemaSource = readFileSync(
  resolve(__dirname, "../Page44Cinema.vue"),
  "utf-8",
);
const cesiumSource = readFileSync(
  resolve(__dirname, "../../../components/preview/PreviewCinematicCesium.vue"),
  "utf-8",
);

describe("Page 4.4 Cinema — run-bound vehicle visibility contract", () => {
  it("prefers external replay selection, then the run snapshot, then the legacy live draft", () => {
    expect(cinemaSource).toMatch(
      /sim\.externalReplaySource\?\.visualSelection\.draft\s*\?\?\s*sim\.lastRunSnapshot\?\.vehicleDraftAtRun\s*\?\?\s*vehicle\.draft/u,
    );
  });

  it("defaults to true-scale Close framing so slender vehicles remain legible", () => {
    expect(cinemaSource).toContain(
      'const cameraMode = ref<CinemaCameraMode>("close");',
    );
    expect(cesiumSource).toContain("scale: 1,");
    expect(cesiumSource).not.toContain("minimumPixelSize");
    expect(cesiumSource).not.toContain("maximumScale");
  });

  it("suppresses the locator over an exact Close model but retains it when geometry is unavailable", () => {
    expect(cesiumSource).toContain(
      'const locatorVisible = !model || props.cameraMode !== "close";',
    );
    expect(cesiumSource).toMatch(
      /point:\s*props\.worldOnly[\s\S]*?show:\s*locatorVisible/u,
    );
    expect(cesiumSource).toMatch(
      /label:\s*props\.worldOnly[\s\S]*?show:\s*locatorVisible/u,
    );
    expect(
      cesiumSource.match(
        /new Cesium\.ConstantProperty\(\s*vehicleRepresentation\.value === "geometry-unavailable" \|\|\s*props\.cameraMode !== "close",?\s*\)/gu,
      ),
    ).toHaveLength(2);
  });

  it("never substitutes the selected vehicle with the removed wire cone", () => {
    expect(cesiumSource).not.toContain("procedural-proxy");
    expect(cesiumSource).not.toContain("topRadius: 0");
    expect(cesiumSource).not.toMatch(/\bcylinder:/u);
    expect(cesiumSource).toContain(
      "Vehicle · geometry unavailable · no substitute rendered",
    );
    expect(cesiumSource).toContain(
      'data-testid="preview-cinematic-cesium-vehicle-representation"',
    );
    expect(cesiumSource).toContain(
      'data-testid="preview-cinematic-cesium-vehicle-geometry-unavailable"',
    );
  });

  it("labels the exported procedural build as generated geometry, not a hand-authored asset", () => {
    expect(cesiumSource).toContain(
      "Vehicle · generated design geometry · true scale",
    );
    expect(cesiumSource).not.toContain("authored vehicle mesh");
  });
});
