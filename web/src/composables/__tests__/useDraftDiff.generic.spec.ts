// SPDX-License-Identifier: Apache-2.0
// web/src/composables/__tests__/useDraftDiff.generic.spec.ts
/**
 * Vitest unit tests for the J-GNC.3.1 generalisation of `useDraftDiff`.
 *
 * The original composable was hard-typed to `VehicleDraft`. This spec
 * proves the generalised `useDraftDiff<T extends object>(current, baseline,
 * opts?)` engine:
 *
 *   A. works on an ARBITRARY nested draft shape (no `VehicleDraft` import),
 *      covering both an `interface` draft (the backward-compat shape) and a
 *      `type`-alias record draft (the GNC / Mission shape);
 *   B. preserves the default timestamp-exclusion behaviour byte-for-byte
 *      (`createdAt` + `lastEditedAt` ignored unless `opts.ignoreKeys` is
 *      overridden);
 *   C. honours an explicit `opts.ignoreKeys` (custom set, empty set, and
 *      nested dot-path exact-match);
 *   D. keeps the existing `VehicleDraft` call site type-checking AND
 *      behaving identically (generic inference → `T = VehicleDraft`).
 *
 * The exhaustive 22-case diff/revert matrix already lives in
 * `useDraftDiff.spec.ts`; this file only guards the genericity + the
 * options surface + the backward-compat contract (Rule #23 reuse, Rule #14
 * no behaviour drift across the boundary, Rule #31 deep inspection).
 *
 * @req SR-DSN-SANDBOX-DIFF-002 Rule #20 Rule #23 Rule #25 Rule #29
 */
import { ref, type Ref } from "vue";
import { describe, expect, it } from "vitest";

import {
  useDraftDiff,
  type DiffEntry,
  type DraftDiffHandle,
  type FieldPath,
  type UseDraftDiffOptions,
} from "../useDraftDiff";
import { freshVehicleDraft, type VehicleDraft } from "@/types/vehicle";

// ───────────────────────────── fixtures ─────────────────────────────

/**
 * An `interface` draft — deliberately an interface (not a type alias) so
 * this file is the compile-time proof that `T extends object` accepts
 * interface types. `Record<string, unknown>` would REJECT this (interfaces
 * get no implicit index signature), which is precisely why the constraint
 * is `object`. The two timestamp fields exercise the default ignore set.
 */
interface GenericDraft {
  a: { b: number; c: string };
  list: number[];
  createdAt: string | null;
  lastEditedAt: string | null;
}

function genericDraft(overrides: Partial<GenericDraft> = {}): GenericDraft {
  return {
    a: { b: 1, c: "x" },
    list: [1, 2, 3],
    createdAt: "2026-01-01T00:00:00Z",
    lastEditedAt: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

/**
 * A `type`-alias record draft — stands in for the `GncDraft` / `SimulationScenarioDraft`
 * shapes this generalisation unlocks. Proves the SAME engine diffs a
 * non-Vehicle schema with zero coupling.
 */
type GncLikeDraft = {
  controller: string;
  gains: { kp: number; ki: number; kd: number };
  createdAt: string | null;
  lastEditedAt: string | null;
};

// ───────────────── A. arbitrary nested shape (genericity) ─────────────

describe("useDraftDiff<T> — arbitrary nested draft shape (Rule #23)", () => {
  it("diffs a nested interface draft → correct dot-path + diffOf", () => {
    const cur = ref<GenericDraft>(genericDraft({ a: { b: 2, c: "x" } }));
    const base = ref<GenericDraft>(genericDraft());
    const handle = useDraftDiff(cur, base);
    expect(handle.count.value).toBe(1);
    expect(handle.modifiedPaths.value.has("a.b")).toBe(true);
    expect(handle.diffOf("a.b")).toEqual<DiffEntry>({ before: 1, after: 2 });
    expect(handle.hasModifications.value).toBe(true);
  });

  it("diffs a type-alias record draft (GNC/Mission-like) with no coupling", () => {
    const cur = ref<GncLikeDraft>({
      controller: "lqr",
      gains: { kp: 2, ki: 1, kd: 0 },
      createdAt: "a",
      lastEditedAt: "b",
    });
    const base = ref<GncLikeDraft>({
      controller: "pid",
      gains: { kp: 2, ki: 1, kd: 0 },
      createdAt: "c",
      lastEditedAt: "d",
    });
    const handle = useDraftDiff(cur, base);
    // Only the operator-content field surfaces; both timestamps ignored.
    expect([...handle.modifiedPaths.value]).toEqual(["controller"]);
    expect(handle.diffOf("controller")).toEqual<DiffEntry>({
      before: "pid",
      after: "lqr",
    });
  });

  it("reports a length-mismatched array as one whole-array path", () => {
    const cur = ref<GenericDraft>(genericDraft({ list: [1, 2] }));
    const base = ref<GenericDraft>(genericDraft({ list: [1, 2, 3] }));
    const handle = useDraftDiff(cur, base);
    expect(handle.modifiedPaths.value.has("list")).toBe(true);
    expect(handle.count.value).toBe(1);
  });

  it("null baseline → empty set + every helper returns null", () => {
    const cur = ref<GenericDraft>(genericDraft({ a: { b: 9, c: "x" } }));
    const base = ref<GenericDraft | null>(null);
    const handle = useDraftDiff(cur, base);
    expect(handle.count.value).toBe(0);
    expect(handle.hasModifications.value).toBe(false);
    expect(handle.diffOf("a.b")).toBeNull();
    expect(handle.buildRevertPatch("a.b")).toBeNull();
    expect(handle.buildRevertPatchForPrefix("a")).toBeNull();
    expect(handle.pathsUnder("a").size).toBe(0);
  });
});

// ───────────── B. default ignoreKeys (byte-identical behaviour) ───────

describe("useDraftDiff<T> — default ignoreKeys (Rule #14 no drift)", () => {
  it("excludes createdAt + lastEditedAt by default (content-only diff)", () => {
    const cur = ref<GenericDraft>(
      genericDraft({ createdAt: "CHANGED", lastEditedAt: "ALSO-CHANGED" }),
    );
    const base = ref<GenericDraft>(genericDraft());
    const handle = useDraftDiff(cur, base);
    // Both timestamp drifts are bookkeeping, not operator content.
    expect(handle.count.value).toBe(0);
    expect(handle.modifiedPaths.value.has("createdAt")).toBe(false);
    expect(handle.modifiedPaths.value.has("lastEditedAt")).toBe(false);
  });

  it("still surfaces a real content edit alongside ignored timestamps", () => {
    const cur = ref<GenericDraft>(
      genericDraft({ a: { b: 5, c: "x" }, createdAt: "CHANGED" }),
    );
    const base = ref<GenericDraft>(genericDraft());
    const handle = useDraftDiff(cur, base);
    expect([...handle.modifiedPaths.value]).toEqual(["a.b"]);
  });
});

// ───────────── C. explicit opts.ignoreKeys (the new surface) ──────────

describe("useDraftDiff<T> — opts.ignoreKeys override", () => {
  it("ignoreKeys: [] diffs EVERY field including the timestamps", () => {
    const cur = ref<GenericDraft>(
      genericDraft({ createdAt: "CHANGED", lastEditedAt: "ALSO-CHANGED" }),
    );
    const base = ref<GenericDraft>(genericDraft());
    const handle = useDraftDiff(cur, base, { ignoreKeys: [] });
    expect(handle.count.value).toBe(2);
    expect(handle.modifiedPaths.value.has("createdAt")).toBe(true);
    expect(handle.modifiedPaths.value.has("lastEditedAt")).toBe(true);
  });

  it("a custom ignoreKeys set replaces (does not extend) the default", () => {
    // Ignore only `createdAt`; `lastEditedAt` is NO LONGER in the set so
    // it must now surface. Proves the option fully overrides the default.
    const cur = ref<GenericDraft>(
      genericDraft({ createdAt: "CHANGED", lastEditedAt: "ALSO-CHANGED" }),
    );
    const base = ref<GenericDraft>(genericDraft());
    const handle = useDraftDiff(cur, base, { ignoreKeys: ["createdAt"] });
    expect([...handle.modifiedPaths.value]).toEqual(["lastEditedAt"]);
  });

  it("ignoreKeys matches by EXACT dot-path (nested target supported)", () => {
    const cur = ref<GenericDraft>(genericDraft({ a: { b: 2, c: "y" } }));
    const base = ref<GenericDraft>(genericDraft());
    // `a.b` ignored by exact path; `a.c` still surfaces.
    const handle = useDraftDiff(cur, base, { ignoreKeys: ["a.b"] });
    expect([...handle.modifiedPaths.value]).toEqual(["a.c"]);
  });

  it("revert builders honour the active ignore set", () => {
    const cur = ref<GenericDraft>(
      genericDraft({ a: { b: 2, c: "x" }, createdAt: "CHANGED" }),
    );
    const base = ref<GenericDraft>(genericDraft());
    // Default set ignores createdAt → no revert patch is offered for it,
    // but the content edit at a.b is.
    const handle = useDraftDiff(cur, base);
    expect(handle.buildRevertPatch("a.b")).toEqual({ a: { b: 1 } });
    expect(handle.buildRevertPatch("createdAt")).toBeNull();
    expect(handle.buildRevertPatchForPrefix("a")).toEqual({ a: { b: 1 } });
  });

  it("UseDraftDiffOptions is a usable exported type", () => {
    // Compile-time proof the options interface is exported + structurally
    // matches the task contract `{ ignoreKeys?: string[] }`.
    const opts: UseDraftDiffOptions = { ignoreKeys: ["createdAt"] };
    const opts2: UseDraftDiffOptions = {};
    expect(opts.ignoreKeys).toEqual(["createdAt"]);
    expect(opts2.ignoreKeys).toBeUndefined();
  });
});

// ───────────── D. VehicleDraft backward-compat (Rule #14) ─────────────

describe("useDraftDiff<T> — VehicleDraft backward compatibility", () => {
  it("infers T = VehicleDraft from the unchanged 2-arg call site", () => {
    // This is the exact call shape used by VehicleWizardLayout.vue:
    //   const draftDiff = useDraftDiff(draft, baseline)
    // If the `object` constraint did not accept the VehicleDraft INTERFACE,
    // this line would not compile (vue-tsc gate). It does — the proof.
    const cur = ref<VehicleDraft>({ ...freshVehicleDraft(), name: "mutated" });
    const base = ref<VehicleDraft>(freshVehicleDraft());
    const handle: DraftDiffHandle = useDraftDiff(cur, base);
    expect(handle.count.value).toBe(1);
    expect(handle.modifiedPaths.value.has("name")).toBe(true);
    expect(handle.diffOf("name")).toEqual<DiffEntry>({
      before: "",
      after: "mutated",
    });
  });

  it("VehicleDraft timestamp drift stays excluded (identical to legacy)", () => {
    const cur = ref<VehicleDraft>({
      ...freshVehicleDraft(),
      createdAt: "2026-02-02T00:00:00Z",
      lastEditedAt: "2026-02-02T00:00:00Z",
    });
    const base = ref<VehicleDraft>(freshVehicleDraft());
    const handle = useDraftDiff(cur, base);
    expect(handle.count.value).toBe(0);
  });

  it("accepts a nullable baseline ref (the store passes a ComputedRef)", () => {
    // `baseline` in the store is `computed<VehicleDraft | null>`. The param
    // shape `Ref<T | null>` must still accept it for T = VehicleDraft.
    const cur = ref<VehicleDraft>(freshVehicleDraft());
    const base: Ref<VehicleDraft | null> = ref<VehicleDraft | null>(null);
    const handle = useDraftDiff(cur, base);
    expect(handle.hasModifications.value).toBe(false);
    expect(handle.pathsUnderAny(["name", "family"]).size).toBe(0);
    expect(handle.buildRevertPatchForPrefixes(["name"])).toBeNull();
  });

  it("FieldPath remains a plain string alias", () => {
    const p: FieldPath = "a.b";
    expect(typeof p).toBe("string");
  });
});

// ───────────── E. ignorePrefixes (J-MIS.RULE36.TRAJECTORY-DIFF) ───────
//
// F30 closure: the catalog `recommended_mission` block does NOT carry
// Stage 2.6-2.9 detail, so the mission baseline has `null` for
// `trajectory` / `environment` / `constraints` / `success`. Without
// `ignorePrefixes` the diff engine reports the WHOLE subtree as a
// single modified path the moment the operator touches the section —
// a fabricated comparison the user reported on Page 2.9 ("the yellow
// modified shows regardless of the trajectory I pick"). These tests
// pin the surgical fix: declaring a prefix as ignored drops every
// path under it from the modified set + exposes it on the handle so
// PageDiffPanel can self-hide.

describe("useDraftDiff<T> — opts.ignorePrefixes (F30 closure)", () => {
  type SubtreeDraft = {
    a: { x: number } | null;
    section: { selectedShape: string | null; nested: { v: number } } | null;
    other: number;
  };

  function fixture(overrides: Partial<SubtreeDraft> = {}): SubtreeDraft {
    return {
      a: { x: 1 },
      section: null,
      other: 42,
      ...overrides,
    };
  }

  it("default → ignorePrefixes is the empty frozen array (no behaviour change)", () => {
    const cur = ref<SubtreeDraft>(fixture());
    const base = ref<SubtreeDraft>(fixture());
    const handle = useDraftDiff(cur, base);
    expect(handle.ignorePrefixes).toEqual([]);
    expect(Object.isFrozen(handle.ignorePrefixes)).toBe(true);
  });

  it("subtree where baseline is null vs current is {object} → reported WITHOUT ignorePrefixes", () => {
    // Reproduces the F30 founding scenario exactly: current has a
    // populated section object, baseline carries null (the catalog
    // simply did not supply this section). The diff engine reports
    // the WHOLE subtree as one modified path — fabricated comparison.
    const cur = ref<SubtreeDraft>(
      fixture({ section: { selectedShape: "lofted", nested: { v: 7 } } }),
    );
    const base = ref<SubtreeDraft>(fixture({ section: null }));
    const handle = useDraftDiff(cur, base);
    expect(handle.count.value).toBe(1);
    expect(handle.modifiedPaths.value.has("section")).toBe(true);
  });

  it("declaring the prefix as ignored drops the subtree (F30 closure)", () => {
    // Same scenario, this time with `ignorePrefixes: ['section']`.
    // The whole subtree disappears from the modified set — picking
    // any shape under section.* cannot fabricate a "modified vs
    // null" badge anymore.
    const cur = ref<SubtreeDraft>(
      fixture({ section: { selectedShape: "lofted", nested: { v: 7 } } }),
    );
    const base = ref<SubtreeDraft>(fixture({ section: null }));
    const handle = useDraftDiff(cur, base, { ignorePrefixes: ["section"] });
    expect(handle.count.value).toBe(0);
    expect(handle.modifiedPaths.value.has("section")).toBe(false);
    expect(handle.diffOf("section")).toBeNull();
    expect(handle.diffOf("section.selectedShape")).toBeNull();
    expect(handle.pathsUnder("section").size).toBe(0);
    expect(handle.buildRevertPatch("section")).toBeNull();
  });

  it("PREFIX match drops every descendant (including deeply nested fields)", () => {
    // Reproduce the case where baseline + current are BOTH non-null
    // objects but every field under the prefix has diverged. The
    // engine would normally emit one path per leaf; `ignorePrefixes`
    // drops them all.
    const cur = ref<SubtreeDraft>(
      fixture({ section: { selectedShape: "min-energy", nested: { v: 99 } } }),
    );
    const base = ref<SubtreeDraft>(
      fixture({ section: { selectedShape: "lofted", nested: { v: 7 } } }),
    );
    const handle = useDraftDiff(cur, base, { ignorePrefixes: ["section"] });
    expect(handle.count.value).toBe(0);
    expect(handle.modifiedPaths.value.has("section.selectedShape")).toBe(false);
    expect(handle.modifiedPaths.value.has("section.nested.v")).toBe(false);
  });

  it("siblings outside the ignored prefix still surface (no over-reach)", () => {
    // `section` is ignored, but `a.x` and `other` are NOT — a real
    // edit there must still flag as modified.
    const cur = ref<SubtreeDraft>(
      fixture({
        section: { selectedShape: "lofted", nested: { v: 7 } },
        a: { x: 99 },
        other: 7,
      }),
    );
    const base = ref<SubtreeDraft>(fixture({ section: null }));
    const handle = useDraftDiff(cur, base, { ignorePrefixes: ["section"] });
    expect([...handle.modifiedPaths.value].sort()).toEqual(["a.x", "other"]);
  });

  it("exact-prefix match does NOT bleed into a sibling with a shared prefix word", () => {
    // Guard against the "startsWith bug": `ignorePrefixes: ['nav']`
    // must NOT also drop `navigation.*`. We use the dotted form
    // (`nav.`) so only `nav` and `nav.<anything>` match, never
    // `navsomething.*`.
    type ShadowDraft = {
      nav: { x: number } | null;
      navigation: { y: number };
    };
    const cur = ref<ShadowDraft>({ nav: { x: 1 }, navigation: { y: 9 } });
    const base = ref<ShadowDraft>({ nav: null, navigation: { y: 1 } });
    const handle = useDraftDiff(cur, base, { ignorePrefixes: ["nav"] });
    expect(handle.modifiedPaths.value.has("nav")).toBe(false);
    expect(handle.modifiedPaths.value.has("navigation.y")).toBe(true);
  });

  it("multiple ignored prefixes compose (Mission 4-section scope)", () => {
    // The MissionWizardLayout passes
    //   ['trajectory', 'environment', 'constraints', 'success']
    // simultaneously. Every prefix must independently drop its subtree
    // while other fields still surface.
    type MissionLikeDraft = {
      missionType: string | null; // covered by baseline
      trajectory: Record<string, unknown> | null; // ignored
      environment: Record<string, unknown> | null; // ignored
      constraints: Record<string, unknown> | null; // ignored
      success: Record<string, unknown> | null; // ignored
    };
    const cur = ref<MissionLikeDraft>({
      missionType: "ballistic",
      trajectory: { selectedShape: "lofted" },
      environment: { wind: 5 },
      constraints: { maxG: 20 },
      success: { miss: 50 },
    });
    const base = ref<MissionLikeDraft>({
      missionType: "glide", // covered: surfaces as modified
      trajectory: null,
      environment: null,
      constraints: null,
      success: null,
    });
    const handle = useDraftDiff(cur, base, {
      ignorePrefixes: ["trajectory", "environment", "constraints", "success"],
    });
    expect([...handle.modifiedPaths.value]).toEqual(["missionType"]);
  });

  it("ignorePrefixes is exposed on the handle (sorted, frozen)", () => {
    const cur = ref<SubtreeDraft>(fixture());
    const base = ref<SubtreeDraft>(fixture());
    const handle = useDraftDiff(cur, base, {
      // Deliberately unsorted on input — handle MUST sort for
      // deterministic consumer reads (Rule #20).
      ignorePrefixes: ["z", "a", "m"],
    });
    expect(handle.ignorePrefixes).toEqual(["a", "m", "z"]);
    expect(Object.isFrozen(handle.ignorePrefixes)).toBe(true);
  });

  it("UseDraftDiffOptions exports the ignorePrefixes field (compile-time)", () => {
    const opts: UseDraftDiffOptions = {
      ignoreKeys: ["createdAt"],
      ignorePrefixes: ["trajectory"],
    };
    const opts2: UseDraftDiffOptions = {};
    expect(opts.ignorePrefixes).toEqual(["trajectory"]);
    expect(opts2.ignorePrefixes).toBeUndefined();
  });

  it("ignoreKeys + ignorePrefixes compose (exact-match AND subtree-match)", () => {
    type ComposedDraft = {
      section: { x: number } | null;
      keyMatch: string;
      sibling: number;
      createdAt: string;
    };
    const cur = ref<ComposedDraft>({
      section: { x: 99 },
      keyMatch: "CHANGED",
      sibling: 7,
      createdAt: "CHANGED",
    });
    const base = ref<ComposedDraft>({
      section: null,
      keyMatch: "orig",
      sibling: 7,
      createdAt: "orig",
    });
    const handle = useDraftDiff(cur, base, {
      ignoreKeys: ["keyMatch", "createdAt"],
      ignorePrefixes: ["section"],
    });
    // Both filters fire; only the unrelated sibling would surface,
    // and it's unchanged. → empty.
    expect(handle.count.value).toBe(0);
  });
});
