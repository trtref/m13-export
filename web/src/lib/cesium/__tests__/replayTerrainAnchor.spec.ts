import { describe, expect, it } from "vitest";

import { replayTerrainDatumOffsetM } from "@/lib/cesium/replayTerrainAnchor";

describe("external replay terrain datum anchoring", () => {
  it("places the t=0 finite-body support on terrain", () => {
    const sourceT0M = 2250;
    const terrainM = 2311;
    const supportM = 0.7;
    const marginM = 0.02;
    const offsetM = replayTerrainDatumOffsetM(
      sourceT0M,
      terrainM,
      supportM,
      marginM,
    );
    expect(sourceT0M + offsetM - supportM).toBeCloseTo(terrainM + marginM);
  });

  it("preserves relative altitude deltas", () => {
    const source = [2250, 2260, 2350];
    const offsetM = replayTerrainDatumOffsetM(source[0], 2311, 0.7, 0.02);
    const rendered = source.map((altitudeM) => altitudeM + offsetM);
    expect(rendered[1] - rendered[0]).toBeCloseTo(source[1] - source[0]);
    expect(rendered[2] - rendered[0]).toBeCloseTo(source[2] - source[0]);
  });
});
