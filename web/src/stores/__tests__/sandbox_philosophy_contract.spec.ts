// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.FINDING11 — Rule #34 sandbox-philosophy contract guard.
//
// Pin the documented Rule #34 contract that the 3 non-locked stores
// (sim, validate, verify) accept mutations REGARDLESS of an
// upstream sign on mission or vehicle. Pre-fix the contract was
// implicit + undocumented for these stores (only useGncStore.ts
// lines 57-76 carried the explanation); a future audit could have
// mistaken the missing guard for a defect and "fixed" it by adding a
// hard lock — breaking Rule #34 sandbox philosophy («كُلّ شَيء
// editable دائماً — لا أَقفال») in the process. Their docstrings now
// say the same thing the GncStore docstring does, and THIS test
// runtime-pins the contract so a future "let me just guard this for
// safety" PR is rejected at CI.
//
// What this test does NOT cover: the mission + vehicle stores' HARD
// guards (those are tested in `useVehicleStore.spec.ts` lines 920-955
// + the equivalent mission tests — Rule #38 honest scope: do not
// duplicate sibling coverage). The burn store carries its OWN
// `certifiedAt` (two-person rule signing) and is intentionally OUT
// OF SCOPE — a missing guard there is a SEPARATE finding that needs
// its own deliberation, not this finding's scope.
//
// @req Rule #34 Sandbox Philosophy («every change editable always»)
// @req Rule #15 root-cause (one contract, four sibling stores)
// @req Rule #23 reusability (one assertion helper, four stores)
// @req Rule #38 honest verdict (allow-list of NON-locked stores is
//                              explicit; future store added to that
//                              list is a deliberate decision)
import { beforeEach, describe, expect, it } from "vitest";
import { createPinia, setActivePinia } from "pinia";

import { useSimulationScenarioStore } from "../useSimulationScenarioStore";
import { useSimStore } from "../useSimStore";
import { useValidateStore } from "../useValidateStore";
import { useVehicleStore } from "../useVehicleStore";
import { useVerifyStore } from "../useVerifyStore";
import { freshVehicleDraft } from "@/types/vehicle";

beforeEach(() => {
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

/**
 * Set BOTH mission AND vehicle as signed — the maximal upstream-lock
 * scenario a sandbox store would face. Any non-locked store
 * must STILL accept its `update()` mutations regardless.
 */
function setAllUpstreamSigned(): { signed_at: string } {
  const stamp = new Date().toISOString();
  useSimulationScenarioStore().signedAt = stamp;
  useVehicleStore().signedAt = stamp;
  return { signed_at: stamp };
}

describe("Rule #34 sandbox-philosophy contract (J-R7.FINDING11)", () => {
  describe("useSimStore.update() — sim is sandbox, no own signed_at", () => {
    it("accepts mutations when BOTH upstream mission AND vehicle are signed", () => {
      setAllUpstreamSigned();
      const sim = useSimStore();
      // Mutation that would be REJECTED by mission/vehicle's hard guard
      // — sim must accept it (the run is what-if experimentation, not an
      // audit-chain mutation).
      sim.update({ charts: { sentinel: "sandbox-edit-after-sign" } });
      expect(sim.draft.charts).toEqual({ sentinel: "sandbox-edit-after-sign" });
    });

    it("accepts multiple back-to-back mutations after upstream sign", () => {
      setAllUpstreamSigned();
      const sim = useSimStore();
      sim.update({ charts: { round: 1 } });
      sim.update({ map: { round: 2 } });
      sim.update({ cinema: { round: 3 } });
      expect(sim.draft.charts).toEqual({ round: 1 });
      expect(sim.draft.map).toEqual({ round: 2 });
      expect(sim.draft.cinema).toEqual({ round: 3 });
    });
  });

  describe("useValidateStore.update() — validate is sandbox, no own signed_at", () => {
    it("accepts mutations when upstream mission/vehicle are signed", () => {
      setAllUpstreamSigned();
      const validate = useValidateStore();
      // The cached audit-id field IS persisted in the draft but not
      // sign-locked — a sandbox edit can override a prior cache.
      validate.update({ lastAuditId: "audit-after-sign-001" });
      expect(validate.draft.lastAuditId).toBe("audit-after-sign-001");
    });
  });

  describe("useVerifyStore.update() — verify is sandbox, no own signed_at", () => {
    it("accepts mutations when upstream mission/vehicle are signed", () => {
      setAllUpstreamSigned();
      const verify = useVerifyStore();
      verify.update({ lastAuditId: "audit-after-sign-002" });
      expect(verify.draft.lastAuditId).toBe("audit-after-sign-002");
    });
  });

  describe("Cross-store: the sandbox stores share the same contract", () => {
    // Single rule-of-truth: enumerate the stores by `update()` shape
    // so a future store added that breaks this contract is caught at CI.
    // Rule #38 honest scope: this list is EXPLICIT — adding a new store
    // here is a deliberate Rule #34 decision, not a silent expansion.
    it.each([
      [
        "useSimStore",
        useSimStore,
        (s: ReturnType<typeof useSimStore>) =>
          s.update({ charts: { ok: true } as never }),
      ],
      [
        "useValidateStore",
        useValidateStore,
        (s: ReturnType<typeof useValidateStore>) =>
          s.update({ lastAuditId: "cross-store" }),
      ],
      [
        "useVerifyStore",
        useVerifyStore,
        (s: ReturnType<typeof useVerifyStore>) =>
          s.update({ lastAuditId: "cross-store" }),
      ],
    ] as const)(
      "%s.update() does NOT throw on upstream-signed sandbox edits",
      (_label, useFactory, mutate) => {
        setAllUpstreamSigned();
        const store = useFactory() as never;
        // The Rule #34 guarantee: no throw, no silent drop. If a future
        // PR adds `if (mission.signedAt) throw …` to any of these, this
        // test would fail and the change would be reviewed against the
        // sandbox-philosophy docstring before landing.
        expect(() => mutate(store)).not.toThrow();
      },
    );
  });

  describe("Negative control — mission + vehicle DO guard (canonical lock)", () => {
    // Symmetric pin: ensure the test framework actually distinguishes
    // a guarded store from a sandbox store, otherwise the positive
    // tests above would silently pass even on a broken store.
    it("useSimulationScenarioStore.update() rejects mutations after signedAt is set", () => {
      const mission = useSimulationScenarioStore();
      mission.signedAt = new Date().toISOString();
      const before = JSON.stringify(mission.draft);
      mission.update({ missionType: "air_to_ground" as never });
      // Mission rejects — the draft must be unchanged after the call.
      expect(JSON.stringify(mission.draft)).toBe(before);
    });

    it("useVehicleStore.update() rejects mutations after signedAt is set", () => {
      const vehicle = useVehicleStore();
      vehicle.signedAt = new Date().toISOString();
      const before = JSON.stringify(vehicle.draft);
      vehicle.update({ name: "rejected-after-sign" });
      expect(JSON.stringify(vehicle.draft)).toBe(before);
    });

    it("useVehicleStore exposes no post-sign hardware mutation escape hatch", () => {
      const vehicle = useVehicleStore();
      vehicle.signedAt = new Date().toISOString();
      expect(
        (vehicle as unknown as { setHardwareComponents?: unknown })
          .setHardwareComponents,
      ).toBeUndefined();
    });

    it("signed server refresh restores the exact server-owned components", () => {
      const vehicle = useVehicleStore();
      vehicle.draft.components = { fc: "local-unsealed-value" };
      vehicle.loadFromServer({
        id: "veh-signed-001",
        ownerActor: "operator",
        draft: { ...freshVehicleDraft(), components: null },
        version: 1,
        parentVehicleId: null,
        variantOfRocketId: null,
        signedAt: new Date().toISOString(),
        signedBy: "operator",
        signedHash: "sha256:test",
        signedHashAlgorithmVersion: 1,
        signedManifest: null,
      });
      expect(vehicle.draft.components).toBeNull();
    });
  });
});
