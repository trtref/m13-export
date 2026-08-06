/**
 * J-CAT-FORK-SOLE-GATE — source-shape regression guard for
 * `MissionWizardLayout.vue`.
 *
 * User rule: "اذا لم اعمل فورك فيجب ان تكون مغلقة" — a fork is the SOLE gate
 * that unlocks the Vehicle → Mission → GNC chain. Signing a vehicle does NOT
 * imply a fork: a pure catalog-reference vehicle can carry a `signedAt` +
 * `serverId` (pre-signed catalog artifact, or an in-place sign) without the
 * operator ever forking.
 *
 * The pre-fix J-CAT-SIGNED-BINDING watch rebound the active scenario pointer
 * to the signed vehicle (`bindCurrentScenarioToSignedVehicle`) whenever
 * `signedAt !== null && serverId`, silently detaching the catalog lock and
 * opening Mission for editing without any fork (F103 mode drift). The fix
 * gates the rebind on `vehicle.isForkWorkspace`.
 *
 * Source-text contract (no mount — the store + provide/inject friction is not
 * worth it for a watch-condition regression guard).
 */
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const VIEW = resolve(__dirname, "..", "MissionWizardLayout.vue");

function readView(): string {
  return readFileSync(VIEW, "utf-8");
}

describe("MissionWizardLayout — fork is the sole unlock gate", () => {
  it("rebinds to the signed vehicle only when it is an explicit fork", () => {
    const src = readView();
    // The watch tracks the fork signal alongside signedAt + serverId.
    expect(src).toMatch(/\(\) => vehicle\.isForkWorkspace/);
    // The rebind fires only when all three hold (signed AND has id AND fork).
    expect(src).toMatch(
      /if \(signedAt !== null && serverId && isFork\) \{[\s\S]{0,120}bindCurrentScenarioToSignedVehicle\(serverId\)/,
    );
  });

  it("does NOT unlock on signedAt alone (no fork ⇒ locked)", () => {
    const src = readView();
    // Regression guard: the old signed-alone unlock condition is gone.
    expect(src).not.toMatch(
      /if \(signedAt !== null && serverId\) \{[\s\S]{0,120}bindCurrentScenarioToSignedVehicle/,
    );
  });
});
