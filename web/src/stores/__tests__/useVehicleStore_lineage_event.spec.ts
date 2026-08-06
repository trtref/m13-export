// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — cross-tab publisher tests
// for the new `physics-lineage-changed` event. Mirrors the existing
// `clone-source-changed` plumbing (see cross_tab_wireup.spec.ts) so
// other tabs whose baseline composables read `physicsLineage` can
// invalidate their cache when this tab seeds a family default / opens
// a library clone / resets to scratch.
//
// Cases:
//   1. update() that transitions lineage publishes the event with
//      a structured {kind, representativeId} payload on from/to.
//   2. update() that keeps lineage unchanged does NOT publish (no-op
//      guard — the wire must stay quiet on idempotent reapply).
//   3. reset() of a non-scratch draft publishes the event with the
//      pre-reset lineage as `fromValue` and scratch as `toValue`.
//
// @req SR-DSN-CROSS-TAB-COHERENCE-001 Rule #77
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";

import { useVehicleStore } from "../useVehicleStore";
import {
  CROSS_TAB_FALLBACK_KEY,
  _resetCrossTabForTests,
  type WizardStateMessage,
} from "../../lib/cross-tab";

function installLocalStorageShim(): void {
  const store = new Map<string, string>();
  const shim: Storage = {
    get length(): number {
      return store.size;
    },
    clear: () => store.clear(),
    getItem: (k: string) => store.get(k) ?? null,
    key: (i: number) => Array.from(store.keys())[i] ?? null,
    removeItem: (k: string) => {
      store.delete(k);
    },
    setItem: (k: string, v: string) => {
      store.set(k, String(v));
    },
  };
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  (globalThis as any).localStorage = shim;
}

function latestPublishedMessage(): WizardStateMessage | null {
  const raw = localStorage.getItem(CROSS_TAB_FALLBACK_KEY);
  if (raw === null) return null;
  return JSON.parse(raw) as WizardStateMessage;
}

function latestLineageMessage(): WizardStateMessage | null {
  const msg = latestPublishedMessage();
  if (!msg) return null;
  if (msg.kind !== "physics-lineage-changed") return null;
  return msg;
}

beforeEach(() => {
  vi.restoreAllMocks();
  setActivePinia(createPinia());
  installLocalStorageShim();
  localStorage.removeItem("jihad.vehicle.draft.v4");
  localStorage.removeItem("jihad.vehicle.draft.v3");
  localStorage.removeItem("jihad.vehicle.serverId.v2");
  _resetCrossTabForTests();
});

afterEach(() => {
  _resetCrossTabForTests();
});

describe("useVehicleStore — physics-lineage-changed publisher", () => {
  it("publishes physics-lineage-changed when update() transitions kind (scratch → family-default)", () => {
    const store = useVehicleStore();
    expect(latestLineageMessage()).toBeNull();

    store.update({
      physicsLineage: {
        kind: "family-default",
        representativeId: "Qabthah1",
        recordedAt: "2026-06-22T10:00:00.000Z",
      },
    });

    const msg = latestLineageMessage();
    expect(msg).not.toBeNull();
    expect(msg!.store).toBe("vehicle");
    expect(msg!.kind).toBe("physics-lineage-changed");
    expect(msg!.fromValue).toEqual({
      kind: "scratch",
      representativeId: null,
    });
    expect(msg!.toValue).toEqual({
      kind: "family-default",
      representativeId: "Qabthah1",
    });
  });

  it("does NOT publish when update() keeps lineage identical (idempotent reapply)", () => {
    const store = useVehicleStore();
    store.update({
      physicsLineage: {
        kind: "library-clone",
        representativeId: "aim9_lite",
        recordedAt: "2026-06-22T10:00:00.000Z",
      },
    });
    localStorage.removeItem(CROSS_TAB_FALLBACK_KEY);

    // Re-apply the same kind + representativeId (only recordedAt
    // differs). The publisher must compare on kind/representativeId,
    // NOT on recordedAt, so the cross-tab wire stays quiet on
    // apply-recommended idempotent paths.
    store.update({
      physicsLineage: {
        kind: "library-clone",
        representativeId: "aim9_lite",
        recordedAt: "2026-06-22T11:00:00.000Z",
      },
    });
    expect(latestLineageMessage()).toBeNull();
  });

  it("publishes physics-lineage-changed on reset() of a non-scratch draft", () => {
    const store = useVehicleStore();
    store.update({
      physicsLineage: {
        kind: "family-default",
        representativeId: "tomahawk_lite",
        recordedAt: "2026-06-22T10:00:00.000Z",
      },
    });
    localStorage.removeItem(CROSS_TAB_FALLBACK_KEY);

    store.reset();

    const msg = latestLineageMessage();
    expect(msg).not.toBeNull();
    expect(msg!.fromValue).toEqual({
      kind: "family-default",
      representativeId: "tomahawk_lite",
    });
    expect(msg!.toValue).toEqual({
      kind: "scratch",
      representativeId: null,
    });
  });
});
