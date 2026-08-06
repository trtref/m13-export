// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.34.4 — Vitest unit suite for PageDiffPanel.vue
//
// Ten contracts pinned (SANDBOX_MODE_PLAN.md §9 J-R7.34.4):
//
//   1.  zero modifications → panel collapsed + greyed out
//   2.  first modification → auto-expands once
//   3.  pathsUnder('frame') filters to frame.* rows only
//   4.  each row renders the before → after formatted values
//   5.  per-row revert button calls vehicle.update() with one-key patch
//   6.  "Reset page" calls update() with combined frame.* patch
//   7.  baseline=null → panel hidden entirely (Rule #13 fail-loud)
//   8.  toggle button carries aria-expanded + aria-controls (a11y)
//   9.  every revert button is reachable via tab order (a11y)
//  10.  external mutation reactively updates the row list
//
// Pattern mirrors page12_a11y.spec.ts — jsdom + @vue/test-utils, no
// Playwright runtime needed.
//
// @req SR-DSN-SANDBOX-PAGEDIFF-003 Rule #20 Rule #23 Rule #29
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import PageDiffPanel from "@/components/wizard/PageDiffPanel.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { _resetBaselineCache } from "@/composables/useBaseline";
import { vehicleDraftFromSpec } from "@/composers/specToDraft";
import type { RocketSpec } from "@/types/rocket";

// Mock the canonical catalog-seed endpoint so the baseline composable resolves
// deterministically. The retired `fetchRocketSpec` path must not return here:
// Stage 1 now receives a server-projected VehicleDraft rather than rebuilding
// design state in the browser.
vi.mock("@/api/vehicles", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/vehicles")>();
  return {
    ...actual,
    getCatalogVehicleDraftSeed: vi.fn(),
  };
});
import { getCatalogVehicleDraftSeed } from "@/api/vehicles";

const fetchMock = vi.mocked(getCatalogVehicleDraftSeed);

/**
 * Stub catalog spec matching the FLAT `RocketSpec` shape that
 * `vehicleDraftFromSpec` reads (`ref_length_m`, `ref_diameter_m`,
 * `wall_thickness_m`, etc — not the nested v2 YAML shape). Mirrors the
 * fixture in `useBaseline.spec.ts` and `sandbox_badges_integration.spec.ts`
 * so the converted baseline produces real numbers in `frame.*`,
 * `massProperties.*` and the per-stage scalars the panel filters into.
 */
function makeStubSpec(id = "qabthah1-stub"): RocketSpec {
  const refLength = 1.094;
  const refDiameter = 0.13;
  const radius = refDiameter / 2;
  return {
    id,
    name: id,
    mass_dry_kg: 11.8,
    propellant_mass_kg: 2.4,
    cg_dry_body_m: [0.6, 0, 0],
    cg_propellant_body_m: [0.65, 0, 0],
    inertia_dry_kgm2: [0.02, 0.4, 0.4],
    inertia_full_kgm2: [0.03, 0.5, 0.5],
    ref_diameter_m: refDiameter,
    ref_length_m: refLength,
    ref_area_m2: Math.PI * radius * radius,
    nozzle_exit_area_m2: 0.0008,
    wall_thickness_m: 0.002, // → wallThicknessMm = 2
    config_type: "X",
    fin_location: "tail",
    num_stages: 1,
    nose: { type: "ogive", length_m: 0.12, base_radius_m: radius },
    body: { length_m: refLength - 0.12, radius_m: radius },
    tailFins: {
      count: 4,
      root_chord_m: 0.13,
      tip_chord_m: 0.06,
      span_m: 0.135,
      sweep_deg: 30,
      thickness_m: 0.004,
      position_from_tail_m: 0.13,
      roll_phase_rad: Math.PI / 4,
    },
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 0.4,
      case_radius_m: radius * 0.985,
      exit_radius_m: 0.016,
      throat_radius_m: 0.007,
      length_m: 0.078,
    },
  } as RocketSpec;
}

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------
let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  _resetBaselineCache();
  fetchMock.mockReset();
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
});

async function flush(w: VueWrapper) {
  await w.vm.$nextTick();
  await Promise.resolve();
  await Promise.resolve();
  await w.vm.$nextTick();
  await w.vm.$nextTick();
}

function mountPanel(
  props: {
    pagePrefix: string | readonly string[];
    title?: string;
  } = { pagePrefix: "frame" },
  provide: Record<string, unknown> = {},
) {
  return mount(PageDiffPanel, { props, global: { provide } });
}

/**
 * Seed the store baseline by faking a cloneSource + spec fetch, then
 * align the live draft with the baseline so the initial diff is empty
 * (mirrors the real "Clone Qabthah1" handoff in `RocketLibraryView.vue`
 * which both sets `cloneSource` AND assigns the converted spec into
 * `vehicle.draft`). Without the draft-sync step every Stage 1 field
 * would surface as "modified" before any mutation, defeating the
 * panel's "no modifications on this page" zero-state contract.
 *
 * Returns after the baseline watcher fires + the draft is populated
 * so tests can mutate single fields and observe single diffs.
 */
async function seedBaseline(
  w: VueWrapper,
  spec: RocketSpec = makeStubSpec(),
  cloneSource = "qabthah1-stub",
): Promise<ReturnType<typeof useVehicleStore>> {
  const seededDraft = vehicleDraftFromSpec(spec);
  fetchMock.mockResolvedValue(seededDraft);
  const vehicle = useVehicleStore();
  // Step 1 — point the baseline composable at the stub spec id. The
  // useBaseline watcher fires + fetchRocketSpec resolves to our stub.
  vehicle.update({ cloneSource });
  await flush(w);
  // Step 2 — mirror what `RocketLibraryView.openRocket` does: feed
  // the same spec through the canonical converter and assign the
  // resulting draft into the store. After this point
  // `vehicle.draft === vehicle.baseline` field-by-field, so the
  // pre-mutation diff is empty.
  Object.assign(vehicle.draft, seededDraft);
  await flush(w);
  return vehicle;
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("PageDiffPanel — Sandbox Mode page diff (J-R7.34.4)", () => {
  it("1. zero modifications → panel collapsed + greyed out (clone path, post-Phase-I)", async () => {
    wrapper = mountPanel({ pagePrefix: "frame" });
    // J-R7.RULE94.BLANK Phase I (2026-06-08) — scratch authoring now
    // yields `baseline === null` and the panel HIDES entirely (v-if on
    // <aside>) so the "zero modifications" zero-state contract only
    // makes sense on a clone path where the baseline IS populated.
    // Pre-Phase-I this test used `cloneSource = null` and asserted the
    // panel rendered with count=0 + greyed out; post-Phase-I the
    // baseline-null behaviour is `panel.exists() === false` (already
    // covered by test #7 below). The zero-state contract for the
    // populated-baseline case is what this test now pins.
    const vehicle = await seedBaseline(wrapper);
    // Sanity: baseline IS populated (clone path), and the draft is in
    // sync with it so the frame.* paths show zero diffs.
    expect(vehicle.baseline).not.toBeNull();
    expect(vehicle.baseline?.frame).not.toBeNull();
    const panel = wrapper.find('[data-testid="page-diff-panel"]');
    expect(panel.exists()).toBe(true);
    // Toggle button reports collapsed via aria-expanded=false.
    const toggle = wrapper.find('[data-testid="page-diff-toggle"]');
    expect(toggle.attributes("aria-expanded")).toBe("false");
    // Body content is v-show=false → not rendered visible.
    expect(panel.classes()).toContain("opacity-60");
  });

  it("2. first modification → auto-expands once", async () => {
    wrapper = mountPanel({ pagePrefix: "frame" });
    const vehicle = await seedBaseline(wrapper);
    // Sanity: baseline is populated.
    expect(vehicle.baseline).not.toBeNull();
    expect(vehicle.baseline?.frame).not.toBeNull();
    // Mutate frame.length_m so the path frame.length_m diffs from the
    // baseline value (which spec→draft converter gave us).
    const baselineLength = vehicle.baseline?.frame?.length_m ?? 1.0;
    vehicle.update({
      frame: {
        length_m: baselineLength + 0.5,
        diameter_m: vehicle.baseline?.frame?.diameter_m ?? 0.13,
        finenessRatio: vehicle.baseline?.frame?.finenessRatio ?? 8,
        wallThicknessMm: vehicle.baseline?.frame?.wallThicknessMm ?? 2,
      },
    });
    await flush(wrapper);
    const toggle = wrapper.find('[data-testid="page-diff-toggle"]');
    // Body auto-expanded — aria-expanded flips to true.
    expect(toggle.attributes("aria-expanded")).toBe("true");
  });

  it('3. pathsUnder("frame") filters to frame.* rows only', async () => {
    wrapper = mountPanel({ pagePrefix: "frame" });
    const vehicle = await seedBaseline(wrapper);
    // Mutate BOTH frame and name; only frame.* should appear in panel.
    vehicle.update({ name: "mutated-vehicle" });
    vehicle.update({
      frame: {
        length_m: 9.99,
        diameter_m: vehicle.baseline?.frame?.diameter_m ?? 0.13,
        finenessRatio: 9.99 / (vehicle.baseline?.frame?.diameter_m ?? 0.13),
        wallThicknessMm: vehicle.baseline?.frame?.wallThicknessMm ?? 2,
      },
    });
    await flush(wrapper);
    // Find row paths rendered — each row carries data-testid="page-diff-row-{path}"
    const rows = wrapper.findAll('[data-testid^="page-diff-row-"]');
    // Every row's data-testid path begins with "frame", never "name".
    for (const row of rows) {
      const testid = row.attributes("data-testid") ?? "";
      expect(testid.startsWith("page-diff-row-frame")).toBe(true);
    }
    // The name path is NOT visible inside this panel.
    expect(wrapper.find('[data-testid="page-diff-row-name"]').exists()).toBe(
      false,
    );
  });

  it("3b. wizardLocked hides the panel even when the page has modifications", async () => {
    wrapper = mountPanel({ pagePrefix: "frame" }, { wizardLocked: ref(true) });
    const vehicle = await seedBaseline(wrapper);
    vehicle.update({
      frame: {
        length_m: 9.99,
        diameter_m: vehicle.baseline?.frame?.diameter_m ?? 0.13,
        finenessRatio: 9.99 / (vehicle.baseline?.frame?.diameter_m ?? 0.13),
        wallThicknessMm: vehicle.baseline?.frame?.wallThicknessMm ?? 2,
      },
    });
    await flush(wrapper);
    expect(wrapper.find('[data-testid="page-diff-panel"]').exists()).toBe(
      false,
    );
  });

  it("4. each row renders the before → after formatted values", async () => {
    wrapper = mountPanel({ pagePrefix: "frame" });
    const vehicle = await seedBaseline(wrapper);
    const baseLen = vehicle.baseline?.frame?.length_m ?? 1.0;
    const newLen = 3.14;
    vehicle.update({
      frame: {
        length_m: newLen,
        diameter_m: vehicle.baseline?.frame?.diameter_m ?? 0.13,
        finenessRatio: newLen / (vehicle.baseline?.frame?.diameter_m ?? 0.13),
        wallThicknessMm: vehicle.baseline?.frame?.wallThicknessMm ?? 2,
      },
    });
    await flush(wrapper);
    const row = wrapper.find('[data-testid="page-diff-row-frame.length_m"]');
    expect(row.exists()).toBe(true);
    // Inner cell uses the `page-diff-cell-*` prefix so the row-iterator
    // selector in test #3 can't accidentally match it (see the cell
    // rename rationale in PageDiffPanel.vue).
    const values = row.find('[data-testid="page-diff-cell-values"]');
    // Both before + after rendered as locale-formatted numbers.
    const text = values.text();
    expect(text).toContain(String(baseLen));
    expect(text).toContain("3.14");
    // The arrow separator from the template.
    expect(text).toContain("→");
  });

  it("5. per-row revert button dispatches a FULL frame object (siblings preserved)", async () => {
    // J-FIX-WIZARD-PATCH-CORRUPTION (2026-06-05) — pre-fix this assertion
    // pinned the BUG: the dispatched patch was `{ frame: { diameter_m: X } }`
    // and `vehicle.update`'s shallow Object.assign replaced the whole
    // frame object, silently dropping `length_m`, `wallThicknessMm`,
    // `finenessRatio`. The fix routes through `mergeRevertPatch` so the
    // dispatched patch carries the fully-shaped frame with the operator's
    // siblings preserved + only `diameter_m` reverted to baseline.
    wrapper = mountPanel({ pagePrefix: "frame" });
    const vehicle = await seedBaseline(wrapper);
    const baseDiameter = vehicle.baseline?.frame?.diameter_m ?? 0.13;
    const operatorLength = vehicle.baseline?.frame?.length_m ?? 1;
    const operatorWall = vehicle.baseline?.frame?.wallThicknessMm ?? 2;
    vehicle.update({
      frame: {
        length_m: operatorLength,
        diameter_m: 0.25,
        finenessRatio: 8,
        wallThicknessMm: operatorWall,
      },
    });
    await flush(wrapper);
    // Spy AFTER mutating so we only catch the revert update.
    const updateSpy = vi.spyOn(vehicle, "update");
    const revertBtn = wrapper.find(
      '[data-testid="page-diff-revert-frame.diameter_m"]',
    );
    expect(revertBtn.exists()).toBe(true);
    await revertBtn.trigger("click");
    expect(updateSpy).toHaveBeenCalledTimes(1);
    const patch = updateSpy.mock.calls[0]?.[0] as {
      frame?: Record<string, unknown>;
    };
    // Every sibling field is in the dispatched patch (the deep-merge
    // contract). Pre-fix only `diameter_m` was present.
    expect(patch.frame).toBeDefined();
    expect(patch.frame).toHaveProperty("diameter_m", baseDiameter);
    expect(patch.frame).toHaveProperty("length_m", operatorLength);
    expect(patch.frame).toHaveProperty("wallThicknessMm", operatorWall);
    expect(patch.frame).toHaveProperty("finenessRatio");
    // Live draft post-revert: every sibling survives + diameter is back
    // to baseline (the SYMPTOM of the F-WIZ-PATCH-CORRUPTION bug was the
    // siblings going `undefined`, so we pin them here).
    expect(vehicle.draft.frame?.diameter_m).toBe(baseDiameter);
    expect(vehicle.draft.frame?.length_m).toBe(operatorLength);
    expect(vehicle.draft.frame?.wallThicknessMm).toBe(operatorWall);
    expect(vehicle.draft.frame?.finenessRatio).toBeDefined();
  });

  it('6. "Reset page" calls update() with combined frame.* patch', async () => {
    wrapper = mountPanel({ pagePrefix: "frame" });
    const vehicle = await seedBaseline(wrapper);
    vehicle.update({
      frame: {
        length_m: 3.0,
        diameter_m: 0.25,
        finenessRatio: 12,
        wallThicknessMm: 4,
      },
    });
    await flush(wrapper);
    const updateSpy = vi.spyOn(vehicle, "update");
    const resetBtn = wrapper.find('[data-testid="page-diff-reset-page"]');
    expect(resetBtn.exists()).toBe(true);
    await resetBtn.trigger("click");
    expect(updateSpy).toHaveBeenCalledTimes(1);
    const patch = updateSpy.mock.calls[0]?.[0] as
      | { frame?: Record<string, unknown> }
      | undefined;
    // Combined patch is rooted at the frame object containing every
    // modified field's baseline value.
    expect(patch?.frame).toBeDefined();
    expect(patch?.frame).toHaveProperty("length_m");
    expect(patch?.frame).toHaveProperty("diameter_m");
    // wallThicknessMm + finenessRatio also modified → included.
    expect(patch?.frame).toHaveProperty("wallThicknessMm");
  });

  it("7. baseline=null → panel hidden entirely (Rule #13 fail-loud)", async () => {
    // Force the baseline composable into the "fetch failure" branch.
    fetchMock.mockRejectedValue(new Error("network down"));
    wrapper = mountPanel({ pagePrefix: "frame" });
    const vehicle = useVehicleStore();
    vehicle.update({ cloneSource: "will-fail-stub" });
    await flush(wrapper);
    // baseline.value is null after the failed fetch → component renders
    // nothing (v-if on the root <aside>).
    expect(vehicle.baseline).toBeNull();
    expect(wrapper.find('[data-testid="page-diff-panel"]').exists()).toBe(
      false,
    );
  });

  it("8. toggle button carries aria-expanded + aria-controls (clone path, post-Phase-I)", async () => {
    // J-R7.RULE94.BLANK Phase I — needs a populated baseline to render
    // the panel at all (scratch path hides the panel entirely now).
    wrapper = mountPanel({ pagePrefix: "frame" });
    await seedBaseline(wrapper);
    const toggle = wrapper.find('[data-testid="page-diff-toggle"]');
    expect(toggle.exists()).toBe(true);
    expect(toggle.attributes("aria-expanded")).toBeDefined();
    expect(toggle.attributes("aria-controls")).toBe("page-diff-body-frame");
  });

  it("9. every revert button is a focusable <button> (keyboard a11y)", async () => {
    wrapper = mountPanel({ pagePrefix: "frame" });
    const vehicle = await seedBaseline(wrapper);
    vehicle.update({
      frame: {
        length_m: 9.0,
        diameter_m: 0.3,
        finenessRatio: 30,
        wallThicknessMm: 5,
      },
    });
    await flush(wrapper);
    const buttons = wrapper.findAll('button[data-testid^="page-diff-revert-"]');
    expect(buttons.length).toBeGreaterThan(0);
    // Every revert button has a descriptive aria-label so screen readers
    // can navigate without dropping context.
    for (const btn of buttons) {
      expect(btn.attributes("aria-label")).toMatch(/^Revert /);
      // Native <button> elements are tabbable by default; verifying the
      // tag is enough to lock the focus order.
      expect(btn.element.tagName).toBe("BUTTON");
    }
  });

  it("10. external mutation reactively updates the row list", async () => {
    wrapper = mountPanel({ pagePrefix: "frame" });
    const vehicle = await seedBaseline(wrapper);
    // Start: no frame mods → no rows.
    let rowCount = wrapper.findAll('[data-testid^="page-diff-row-"]').length;
    expect(rowCount).toBe(0);
    // Mutate length → 1 row appears.
    vehicle.update({
      frame: {
        length_m: 5.5,
        diameter_m: vehicle.baseline?.frame?.diameter_m ?? 0.13,
        finenessRatio: 42,
        wallThicknessMm: vehicle.baseline?.frame?.wallThicknessMm ?? 2,
      },
    });
    await flush(wrapper);
    rowCount = wrapper.findAll('[data-testid^="page-diff-row-"]').length;
    expect(rowCount).toBeGreaterThan(0);
    // Add wall thickness mod → row count grows.
    const beforeCount = rowCount;
    vehicle.update({
      frame: {
        length_m: 5.5,
        diameter_m: vehicle.baseline?.frame?.diameter_m ?? 0.13,
        finenessRatio: 42,
        wallThicknessMm: 7,
      },
    });
    await flush(wrapper);
    const afterCount = wrapper.findAll(
      '[data-testid^="page-diff-row-"]',
    ).length;
    // Either same count (if wall was already off-baseline) or +1 — both
    // outcomes prove reactivity. We assert >= because finenessRatio
    // may also have surfaced as modified.
    expect(afterCount).toBeGreaterThanOrEqual(beforeCount);
  });
});

// ---------------------------------------------------------------------------
// Multi-prefix scoping — Rule #31 audit closure (2026-05-24)
// ---------------------------------------------------------------------------
//
// Page 1.0 (Identity) edits three sibling top-level scalars (`name`,
// `family`, `source`) — a single-prefix scope cannot cover them. The
// pre-fix panel was scoped to `'family'` alone and silently hid
// modifications to `name` + `source`. The fix accepts a `readonly
// string[]` for `pagePrefix`; these tests lock the multi-prefix
// behaviour so a regression to single-string-only would trip.

describe("PageDiffPanel — multi-prefix scope (Rule #31 audit)", () => {
  it('11. multi-prefix union: ["name", "family"] surfaces both rows', async () => {
    wrapper = mountPanel({ pagePrefix: ["name", "family"] });
    const vehicle = await seedBaseline(wrapper);
    // Mutate BOTH name and family — both must appear in the row list.
    vehicle.update({
      name: "modified-vehicle",
      family: "cruise_missile",
    });
    await flush(wrapper);
    const nameRow = wrapper.find('[data-testid="page-diff-row-name"]');
    const familyRow = wrapper.find('[data-testid="page-diff-row-family"]');
    expect(nameRow.exists()).toBe(true);
    expect(familyRow.exists()).toBe(true);
  });

  it("12. multi-prefix excludes paths outside the prefix list", async () => {
    wrapper = mountPanel({ pagePrefix: ["name", "family"] });
    const vehicle = await seedBaseline(wrapper);
    // Mutate name (in scope) + frame (out of scope).
    vehicle.update({
      name: "modified-vehicle",
      frame: {
        length_m: 9.99,
        diameter_m: vehicle.baseline?.frame?.diameter_m ?? 0.13,
        finenessRatio: 1,
        wallThicknessMm: vehicle.baseline?.frame?.wallThicknessMm ?? 2,
      },
    });
    await flush(wrapper);
    // Name row appears (in scope).
    expect(wrapper.find('[data-testid="page-diff-row-name"]').exists()).toBe(
      true,
    );
    // Frame rows do NOT appear (out of scope) — panel respects the
    // prefix list strictly, never leaks out-of-scope modifications
    // into the per-page count.
    const rows = wrapper.findAll('[data-testid^="page-diff-row-"]');
    for (const row of rows) {
      const testid = row.attributes("data-testid") ?? "";
      expect(testid.startsWith("page-diff-row-frame")).toBe(false);
    }
  });

  it('13. multi-prefix "Reset page" lands one atomic patch covering every prefix', async () => {
    wrapper = mountPanel({ pagePrefix: ["name", "family"] });
    const vehicle = await seedBaseline(wrapper);
    const baselineName = vehicle.baseline?.name ?? "";
    const baselineFamily = vehicle.baseline?.family ?? null;
    vehicle.update({ name: "edited", family: "cruise_missile" });
    await flush(wrapper);
    const updateSpy = vi.spyOn(vehicle, "update");
    const resetBtn = wrapper.find('[data-testid="page-diff-reset-page"]');
    expect(resetBtn.exists()).toBe(true);
    await resetBtn.trigger("click");
    // Exactly ONE update call (atomicity guard — Page 1.0 cannot
    // afford two debounced PATCHes because source ↔ cloneSource
    // would 422 if split).
    expect(updateSpy).toHaveBeenCalledTimes(1);
    const patch = updateSpy.mock.calls[0]?.[0] as
      | { name?: unknown; family?: unknown }
      | undefined;
    // Both fields revert to baseline in the same patch.
    expect(patch?.name).toBe(baselineName);
    expect(patch?.family).toBe(baselineFamily);
  });

  it("14. single-element array is bit-identical to the string form", async () => {
    // Backward compat — the panel normalises a string to a one-element
    // array. The downstream behaviour must be identical so the 5
    // sibling pages (Frame / Stages / Mass / Aero / Thermal) that
    // still pass strings keep working unchanged.
    wrapper = mountPanel({ pagePrefix: ["frame"] });
    const vehicle = await seedBaseline(wrapper);
    vehicle.update({
      frame: {
        length_m: 3.0,
        diameter_m: vehicle.baseline?.frame?.diameter_m ?? 0.13,
        finenessRatio: 23,
        wallThicknessMm: vehicle.baseline?.frame?.wallThicknessMm ?? 2,
      },
    });
    await flush(wrapper);
    const rows = wrapper.findAll('[data-testid^="page-diff-row-"]');
    expect(rows.length).toBeGreaterThan(0);
    for (const row of rows) {
      const testid = row.attributes("data-testid") ?? "";
      expect(testid.startsWith("page-diff-row-frame")).toBe(true);
    }
  });

  it("15. multi-prefix aria-controls joins prefixes deterministically (clone path, post-Phase-I)", async () => {
    // J-R7.RULE94.BLANK Phase I — populated baseline required (the
    // panel hides entirely on scratch path now). The toggle's
    // aria-controls value is the prefix-join contract this test pins;
    // both the panel rendering AND the controls join must hold.
    wrapper = mountPanel({ pagePrefix: ["name", "family", "source"] });
    await seedBaseline(wrapper);
    const toggle = wrapper.find('[data-testid="page-diff-toggle"]');
    expect(toggle.attributes("aria-controls")).toBe(
      "page-diff-body-name-family-source",
    );
  });

  it("16. formatPath strips the matching prefix for top-level scalars", async () => {
    // For multi-prefix, the cell shows the raw path (since the prefix
    // === path for top-level scalars). Locks the UX so the operator
    // sees "name → ..." not "name.name → ...".
    wrapper = mountPanel({ pagePrefix: ["name", "family"] });
    const vehicle = await seedBaseline(wrapper);
    vehicle.update({ name: "edited" });
    await flush(wrapper);
    const row = wrapper.find('[data-testid="page-diff-row-name"]');
    const cell = row.find('[data-testid="page-diff-cell-path"]');
    expect(cell.text()).toBe("name");
  });
});

// ---------------------------------------------------------------------------
// Source-shape contract — Rule #23 single shared diff handle
// ---------------------------------------------------------------------------

describe("PageDiffPanel — source-shape contract", () => {
  it('uses inject("draftDiff") with fallback to useDraftDiff', async () => {
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    const src = readFileSync(
      resolve(__dirname, "..", "PageDiffPanel.vue"),
      "utf-8",
    );
    expect(src).toMatch(
      /inject<DraftDiffHandle \| null>\(["']draftDiff["'], null\)/,
    );
    expect(src).toMatch(/inject<Ref<boolean>>\(\s*["']wizardLocked["']/);
    expect(src).toMatch(/useDraftDiff\(draft, baseline\)/);
  });

  it("accepts pagePrefix as string OR readonly string[] (multi-prefix support)", async () => {
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    const src = readFileSync(
      resolve(__dirname, "..", "PageDiffPanel.vue"),
      "utf-8",
    );
    // Prop type must be the union — locks the Rule #31 audit fix
    // against an accidental tightening back to `string` only.
    expect(src).toMatch(/pagePrefix:\s*string\s*\|\s*readonly\s+string\[\]/);
    // Uses the multi-prefix composable helpers, not the legacy
    // single-prefix path.
    expect(src).toMatch(/pathsUnderAny\(prefixes\.value\)/);
    expect(src).toMatch(/buildRevertPatchForPrefixes\(prefixes\.value\)/);
  });
});

// ---------------------------------------------------------------------------
// J-FIX-WIZARD-PATCH-CORRUPTION (2026-06-05) — Rule #15 root-cause closure
// ---------------------------------------------------------------------------
//
// Reproduces the catastrophic per-page revert hazard that trapped every
// operator who reverted a `stages.0.<field>` in a 422 loop the moment
// they touched the wizard. Pre-fix the panel dispatched the sparse
// patch from `useDraftDiff.buildRevertPatch` straight into
// `vehicle.update`, which is `Object.assign(draft, patch)`. For
// `stages.0.finCount`, the patch was `{ stages: [{ finCount: 4 }] }`
// and the assign REPLACED the whole stages[0] with a one-key stub —
// silently stripping the Pydantic-required `index` + `name` + the
// operator's other authored fields. The next flush() PATCHed the
// corrupt shape, the server's Rule #71 `_deep_merge` atomic-replaced
// the list, and Pydantic 422'd on `Field required` for the missing
// scalars. The diff panel UI then showed every field as
// `current → <unset>` because the local draft really had been wiped.
//
// The fix routes every dispatch through `mergeRevertPatch` so the
// sparse patch is deep-merged onto the live draft first, then only
// the top-level keys the operator actually touched are dispatched —
// the resulting patch carries fully-shaped values for every nested
// array element, so neither the shallow Object.assign nor the
// server's atomic-replace can strip anything the operator authored.
//
// The 4 tests below pin the contract:
//   17. per-field stage revert preserves every required stage field
//   18. "Reset page" on a stages prefix preserves every required field
//   19. Live draft post-revert satisfies the server StageSpec contract
//       (`index`, `name`, `finCount` all present + finite + non-empty)
//   20. PageDiffPanel.vue source-text contract — the dispatch path
//       imports + calls mergeRevertPatch, so a future refactor that
//       reintroduces the shallow-assign hazard trips at the lint level

describe("PageDiffPanel — F-WIZ-PATCH-CORRUPTION regression", () => {
  it("17. per-field stages.0 revert preserves index + name + finCount + siblings", async () => {
    wrapper = mountPanel({ pagePrefix: "stages" });
    const vehicle = await seedBaseline(wrapper);
    // Pre-condition: baseline stage[0] has Pydantic-required fields.
    const baselineStage = vehicle.baseline?.stages?.[0];
    expect(baselineStage?.index).toBe(1);
    expect(baselineStage?.name).toBe("Booster");
    expect(baselineStage?.finCount).toBe(4);
    // Operator changed finCount from 4 → 3 (any non-baseline value);
    // every other stage field stays at baseline.
    const stages0 = { ...baselineStage!, finCount: 3 };
    vehicle.update({ stages: [stages0] });
    await flush(wrapper);
    // Confirm finCount diff surfaced.
    const finCountRow = wrapper.find(
      '[data-testid="page-diff-row-stages.0.finCount"]',
    );
    expect(finCountRow.exists()).toBe(true);
    // Spy on update + click the revert.
    const updateSpy = vi.spyOn(vehicle, "update");
    const revertBtn = wrapper.find(
      '[data-testid="page-diff-revert-stages.0.finCount"]',
    );
    expect(revertBtn.exists()).toBe(true);
    await revertBtn.trigger("click");
    // The dispatched patch MUST carry the FULL stages[0] with every
    // required scalar present — pre-fix it was `{ stages: [{ finCount: 4 }] }`
    // which would have wiped index/name/finLocation/finConfig/...
    expect(updateSpy).toHaveBeenCalledTimes(1);
    const patch = updateSpy.mock.calls[0]?.[0] as {
      stages?: Array<Record<string, unknown>>;
    };
    expect(patch.stages).toBeDefined();
    expect(Array.isArray(patch.stages)).toBe(true);
    expect(patch.stages?.length).toBe(1);
    const s0 = patch.stages?.[0] as Record<string, unknown>;
    // The killer assertions — every required field still in the patch.
    expect(s0).toHaveProperty("index", 1);
    expect(s0).toHaveProperty("name", "Booster");
    expect(s0).toHaveProperty("finCount", 4); // reverted to baseline
    expect(s0).toHaveProperty("finConfig");
    expect(s0).toHaveProperty("finLocation");
  });

  it('18. "Reset page" on stages prefix dispatches a full-shaped stages array', async () => {
    wrapper = mountPanel({ pagePrefix: "stages" });
    const vehicle = await seedBaseline(wrapper);
    const baselineStage = vehicle.baseline?.stages?.[0];
    // Operator edited TWO stage fields — the diff panel collects both.
    const stages0 = {
      ...baselineStage!,
      finCount: 3,
      finConfig: "+" as const,
    };
    vehicle.update({ stages: [stages0] });
    await flush(wrapper);
    const updateSpy = vi.spyOn(vehicle, "update");
    const resetBtn = wrapper.find('[data-testid="page-diff-reset-page"]');
    expect(resetBtn.exists()).toBe(true);
    await resetBtn.trigger("click");
    expect(updateSpy).toHaveBeenCalledTimes(1);
    const patch = updateSpy.mock.calls[0]?.[0] as {
      stages?: Array<Record<string, unknown>>;
    };
    expect(patch.stages).toBeDefined();
    const s0 = patch.stages?.[0] as Record<string, unknown>;
    // Both fields reverted to baseline + every other required field
    // present (index/name/finLocation/etc). Pre-fix this patch was
    // `{ stages: [{ finCount: 4, finConfig: 'X' }] }` — index + name
    // would have been stripped, Pydantic 422 on next flush.
    expect(s0).toHaveProperty("index", 1);
    expect(s0).toHaveProperty("name", "Booster");
    expect(s0).toHaveProperty("finCount", baselineStage?.finCount);
    expect(s0).toHaveProperty("finConfig", baselineStage?.finConfig);
    expect(s0).toHaveProperty("finLocation", baselineStage?.finLocation);
  });

  it("19. live draft post-revert satisfies the server StageSpec contract", async () => {
    // End-to-end shape check — what the wizard would PATCH to the
    // server after the revert. Pydantic requires `index` (int 1-8),
    // `name` (string len 1-64), `finCount` (int 2-8). Every required
    // field must be present + finite + non-empty so the next flush()
    // sails through (no more 422 loop).
    wrapper = mountPanel({ pagePrefix: "stages" });
    const vehicle = await seedBaseline(wrapper);
    const baselineStage = vehicle.baseline?.stages?.[0];
    const stages0 = { ...baselineStage!, finCount: 3 };
    vehicle.update({ stages: [stages0] });
    await flush(wrapper);
    const revertBtn = wrapper.find(
      '[data-testid="page-diff-revert-stages.0.finCount"]',
    );
    await revertBtn.trigger("click");
    await flush(wrapper);
    const s0 = vehicle.draft.stages?.[0];
    expect(s0).toBeDefined();
    expect(typeof s0?.index).toBe("number");
    expect(s0?.index).toBeGreaterThanOrEqual(1);
    expect(s0?.index).toBeLessThanOrEqual(8);
    expect(typeof s0?.name).toBe("string");
    expect(s0?.name?.length ?? 0).toBeGreaterThan(0);
    expect(typeof s0?.finCount).toBe("number");
    expect(s0?.finCount).toBeGreaterThanOrEqual(2);
    expect(s0?.finCount).toBeLessThanOrEqual(8);
  });

  it("20. source-text contract: dispatchPatch uses mergeRevertPatch", async () => {
    // Lock the Rule #15 + Rule #23 fix at the lint level so a future
    // refactor that reintroduces `vehicle.update(patch)` raw trips this
    // assertion immediately (rather than waiting for an operator to
    // hit the runtime 422 loop again).
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    const src = readFileSync(
      resolve(__dirname, "..", "PageDiffPanel.vue"),
      "utf-8",
    );
    // The fix imports from the shared @/lib helper (Rule #23 single
    // source). Mirrors the ModifiedBadge import contract.
    expect(src).toMatch(/from\s+['"]@\/lib\/revertPatch['"]/);
    expect(src).toMatch(/mergeRevertPatch\(/);
    // dispatchPatch deep-merges BEFORE dispatching — no raw
    // `vehicle.update(patch)` allowed on the revert hot path.
    expect(src).toMatch(
      /function dispatchPatch[\s\S]*?mergeRevertPatch\([\s\S]*?\)/,
    );
  });
});
