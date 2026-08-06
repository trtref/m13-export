import { readFileSync, readdirSync, statSync } from "node:fs";
import { relative, resolve } from "node:path";

import { describe, expect, it } from "vitest";

const SRC_ROOT = resolve(__dirname, "..", "..", "..");

function vueFiles(root: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(root)) {
    const path = resolve(root, name);
    if (statSync(path).isDirectory()) out.push(...vueFiles(path));
    else if (path.endsWith(".vue")) out.push(path);
  }
  return out;
}

function source(pathFromSrc: string): string {
  return readFileSync(resolve(SRC_ROOT, pathFromSrc), "utf-8");
}

describe("all geographic maps share the system terrain boundary", () => {
  it("has one Cesium Viewer constructor and installs terrain before ready", () => {
    const constructors = vueFiles(SRC_ROOT)
      .filter((path) =>
        /new\s+\w+\.Viewer\s*\(/.test(readFileSync(path, "utf-8")),
      )
      .map((path) => relative(SRC_ROOT, path));

    expect(constructors).toEqual(["components/cesium/CesiumViewer.vue"]);
    const viewer = source("components/cesium/CesiumViewer.vue");
    const terrainIndex = viewer.indexOf("await ensureCesiumTerrain(");
    const readyIndex = viewer.indexOf("emit('ready', createdViewer)");
    expect(terrainIndex).toBeGreaterThan(-1);
    expect(readyIndex).toBeGreaterThan(terrainIndex);
  });

  it.each([
    "components/cesium/MissionMap.vue",
    "components/preview/PreviewMap.vue",
    "components/preview/PreviewCinematicCesium.vue",
    "components/gcs/GcsMapPane.vue",
  ])("%s renders through CesiumViewer", (path) => {
    expect(source(path)).toContain("<CesiumViewer");
  });

  it("keeps GCS telemetry above the absolute launch altitude on terrain", () => {
    const gcs = source("components/gcs/GcsMapPane.vue");
    expect(gcs).toContain("'launch_relative'");
    expect(gcs).toContain("frameWorldAltitudeM(s, worldDatumM)");
    expect(gcs).toContain("frameWorldAltitudeM(head, worldDatumM)");
    expect(gcs).toContain("sampleTerrainMostDetailed");
    expect(gcs).not.toContain("Math.max(0, s.alt)");
    expect(gcs).toContain("heightReference: C.HeightReference.CLAMP_TO_GROUND");
  });
});
