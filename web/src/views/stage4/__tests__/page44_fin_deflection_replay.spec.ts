import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = readFileSync(resolve(__dirname, "..", "Page44Cinema.vue"), "utf-8");

describe("Page44Cinema fin-deflection replay parity", () => {
  it("interpolates the backend fin_deflections into the active replay sample", () => {
    expect(SRC).toMatch(
      /finDeflections:\s*finDeflectionsAt\(\s*a\.fin_deflections,\s*b\.fin_deflections,\s*effectiveFrac/,
    );
  });

  it("passes the same current sample to the visible Cesium hinges and Three driver", () => {
    expect(SRC).toContain(
      ':fin-deflections="currentSample?.finDeflections ?? []"',
    );
    expect(SRC).toMatch(
      /finFrame\.applyFrame\(\{\s*rocket: built,\s*activeSnapshot,/,
    );
    expect(SRC).toMatch(
      /const hudSnapshot\s*=\s*computed\([\s\S]*?telemetrySampleToSnapshot\(currentSample\.value\)/,
    );
    expect(SRC).toContain("const activeSnapshot = hudSnapshot.value");
  });
});
