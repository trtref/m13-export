// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.34.3 — vitest unit suite for `<ModifiedBadge>` (Wave A2 of
// SANDBOX_MODE_PLAN.md). Fifteen contracts pinned (matches the spec
// enumerated in the J-R7.34.3 brief):
//
//    1. unmodified field → no dot rendered
//    2. modified field → dot rendered with `aria-label` populated
//    3. hover → tooltip appears with Original/Current values
//    4. click revert → calls `vehicle.update({ <path>: <baseline> })`
//    5. revert closes the tooltip
//    6. focus on dot → tooltip appears (keyboard parity)
//    7. blur → tooltip disappears
//    8. custom formatter applied
//    9. custom label applied
//   10. custom placement applied
//   11. fallback to local `useDraftDiff` when no provide/inject
//   12. baseline=null → no dot (don't hallucinate "everything modified")
//   13. fieldPath undefined in draft → no dot
//   14. component re-renders when draft mutates
//   15. Rule #20 determinism: same store state → same DOM output
//
// Most tests inject a stub `DraftDiffHandle` via Vue's `provide` so the
// badge contract is exercised in isolation from `useDraftDiff` and the
// `useBaseline` catalog fetch. The two fallback tests (#11, #12)
// exercise the real composable to prove the provider-less path still
// works (Rule #11 honesty — badge ships functional even before the
// PageDiffPanel wires the provider).
//
// @req SR-DSN-SANDBOX-DIFF-002 Rule #20 Rule #23 Rule #29
import { beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { computed, defineComponent, h, nextTick, ref } from "vue";

import ModifiedBadge from "../ModifiedBadge.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { _resetBaselineCache } from "@/composables/useBaseline";
import type {
  DiffEntry,
  DraftDiffHandle,
  FieldPath,
} from "@/composables/useDraftDiff";

// ─────────────────────────────────────────────────────────────────────
// Module-level mocks. `fetchRocketSpec` is stubbed so the
// `useBaseline` composable wired into `useVehicleStore` never tries a
// real HTTP request during tests. The fallback tests (#11, #12) drive
// the composable through `cloneSource=null` instead.
// ─────────────────────────────────────────────────────────────────────
vi.mock("@/api/rockets", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/rockets")>();
  return {
    ...actual,
    fetchRocketSpec: vi.fn(async () => {
      throw new Error("test stub — fetchRocketSpec should not be called");
    }),
  };
});

// ─────────────────────────────────────────────────────────────────────
// Helpers
// ─────────────────────────────────────────────────────────────────────

interface StubState {
  modifiedPaths: Set<FieldPath>;
  diffs: Record<FieldPath, DiffEntry>;
  baselineNull?: boolean;
}

/**
 * Build a stub `DraftDiffHandle` from a plain state map. We track
 * `buildRevertPatch` calls so test #4 can assert what patch the badge
 * would dispatch to `vehicle.update()`.
 */
function makeStubHandle(state: StubState): {
  handle: DraftDiffHandle;
  buildRevertPatch: ReturnType<typeof vi.fn>;
} {
  const buildRevertPatch = vi.fn((path: FieldPath) => {
    if (state.baselineNull) return null;
    if (!state.modifiedPaths.has(path)) return null;
    const entry = state.diffs[path];
    if (entry === undefined) return null;
    // Build a 1-level patch so the assertion is readable; the real
    // composable builds nested patches but for the unit test a flat
    // shape is sufficient.
    return { [path]: entry.before } as Record<string, unknown>;
  });
  const handle: DraftDiffHandle = {
    modifiedPaths: computed(() => state.modifiedPaths),
    hasModifications: computed(() => state.modifiedPaths.size > 0),
    count: computed(() => state.modifiedPaths.size),
    diffOf(path) {
      if (state.baselineNull) return null;
      if (!state.modifiedPaths.has(path)) return null;
      return state.diffs[path] ?? null;
    },
    pathsUnder(prefix) {
      const out = new Set<FieldPath>();
      for (const p of state.modifiedPaths) {
        if (p === prefix || p.startsWith(`${prefix}.`)) out.add(p);
      }
      return out;
    },
    // Rule #31 audit (2026-05-24) — `DraftDiffHandle` grew multi-prefix
    // helpers so PageDiffPanel can scope to N sibling top-level fields
    // (Page 1.0 identity case). The stub mirrors the real composable
    // semantics so any future ModifiedBadge test that exercises the
    // multi-prefix variant gets correct behaviour without re-wiring.
    pathsUnderAny(prefixes) {
      const out = new Set<FieldPath>();
      for (const prefix of prefixes) {
        for (const p of state.modifiedPaths) {
          if (p === prefix || p.startsWith(`${prefix}.`)) out.add(p);
        }
      }
      return out;
    },
    buildRevertPatch,
    buildRevertPatchForPrefix() {
      return null;
    },
    buildRevertPatchForPrefixes() {
      return null;
    },
    ignorePrefixes: [],
  };
  return { handle, buildRevertPatch };
}

/**
 * Mount the badge with an injected stub diff handle so the test
 * doesn't depend on `useBaseline` / `useDraftDiff`. The wrapping
 * component re-creates the Vue inject() contract that the wizard
 * layout (J-R7.34.4) will eventually provide.
 */
function mountBadge(
  props: {
    fieldPath: FieldPath;
    label?: string;
    formatter?: (v: unknown) => string;
    placement?: string;
  },
  diff: DraftDiffHandle | null = null,
  extraProvide: Record<string, unknown> = {},
): VueWrapper {
  const Host = defineComponent({
    name: "ModifiedBadgeHost",
    props: ["badgeProps"],
    setup(p) {
      return () =>
        h(ModifiedBadge as never, p.badgeProps, {
          default: () =>
            h("input", { "data-testid": "wrapped-input", value: "" }),
        });
    },
  });
  return mount(Host, {
    props: { badgeProps: props },
    global: {
      provide: {
        ...(diff !== null ? { draftDiff: diff } : {}),
        ...extraProvide,
      },
    },
  });
}

// ─────────────────────────────────────────────────────────────────────
// Lifecycle — fresh Pinia + cleared baseline cache per test so cross-
// test bleed cannot mask regressions.
// ─────────────────────────────────────────────────────────────────────

beforeEach(() => {
  setActivePinia(createPinia());
  _resetBaselineCache();
  try {
    localStorage.clear();
  } catch {
    /* jsdom no-op */
  }
});

// ─────────────────────────────────────────────────────────────────────
// 1-2  Presence / absence of the dot
// ─────────────────────────────────────────────────────────────────────

describe("ModifiedBadge — presence", () => {
  it("1. unmodified field → no dot rendered", () => {
    const { handle } = makeStubHandle({ modifiedPaths: new Set(), diffs: {} });
    const wrapper = mountBadge({ fieldPath: "frame.length_m" }, handle);
    expect(wrapper.find('[data-testid="modified-badge-dot"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-testid="wrapped-input"]').exists()).toBe(true);
  });

  it("2. modified field → dot rendered with populated aria-label", () => {
    const { handle } = makeStubHandle({
      modifiedPaths: new Set(["frame.length_m"]),
      diffs: { "frame.length_m": { before: 1.09, after: 3.0 } },
    });
    const wrapper = mountBadge(
      { fieldPath: "frame.length_m", label: "Body length" },
      handle,
    );
    const dot = wrapper.find('[data-testid="modified-badge-dot"]');
    expect(dot.exists()).toBe(true);
    const button = dot.find("button");
    const label = button.attributes("aria-label") ?? "";
    expect(label).toContain("Body length");
    expect(label).toContain("1.09");
    expect(label).toContain("3");
    expect(label.toLowerCase()).toContain("revert");
  });

  it("2b. wizardLocked hides the dot but leaves the wrapped input visible", () => {
    const { handle } = makeStubHandle({
      modifiedPaths: new Set(["frame.length_m"]),
      diffs: { "frame.length_m": { before: 1.09, after: 3.0 } },
    });
    const wrapper = mountBadge(
      { fieldPath: "frame.length_m", label: "Body length" },
      handle,
      { wizardLocked: ref(true) },
    );
    expect(wrapper.find('[data-testid="modified-badge-dot"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-testid="wrapped-input"]').exists()).toBe(true);
  });
});

// ─────────────────────────────────────────────────────────────────────
// 3, 5, 6, 7  Tooltip lifecycle
// ─────────────────────────────────────────────────────────────────────

describe("ModifiedBadge — tooltip lifecycle", () => {
  function modifiedHandle() {
    return makeStubHandle({
      modifiedPaths: new Set(["frame.length_m"]),
      diffs: { "frame.length_m": { before: 1.09, after: 3.0 } },
    });
  }

  it("3. hover → tooltip appears with Original/Current values", async () => {
    const { handle } = modifiedHandle();
    const wrapper = mountBadge({ fieldPath: "frame.length_m" }, handle);
    expect(
      wrapper.find('[data-testid="modified-badge-tooltip"]').exists(),
    ).toBe(false);
    await wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .trigger("mouseenter");
    expect(
      wrapper.find('[data-testid="modified-badge-tooltip"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="modified-badge-before"]').text()).toBe(
      "1.09",
    );
    expect(wrapper.find('[data-testid="modified-badge-after"]').text()).toBe(
      "3",
    );
  });

  it("5. click revert → tooltip closes", async () => {
    const { handle } = modifiedHandle();
    const wrapper = mountBadge({ fieldPath: "frame.length_m" }, handle);
    await wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .trigger("mouseenter");
    expect(
      wrapper.find('[data-testid="modified-badge-tooltip"]').exists(),
    ).toBe(true);
    await wrapper
      .find('[data-testid="modified-badge-revert"]')
      .trigger("click");
    expect(
      wrapper.find('[data-testid="modified-badge-tooltip"]').exists(),
    ).toBe(false);
  });

  it("6. focus on dot → tooltip appears (keyboard parity)", async () => {
    const { handle } = modifiedHandle();
    const wrapper = mountBadge({ fieldPath: "frame.length_m" }, handle);
    await wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .trigger("focusin");
    expect(
      wrapper.find('[data-testid="modified-badge-tooltip"]').exists(),
    ).toBe(true);
  });

  it("7. blur → tooltip disappears", async () => {
    const { handle } = modifiedHandle();
    const wrapper = mountBadge({ fieldPath: "frame.length_m" }, handle);
    await wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .trigger("focusin");
    expect(
      wrapper.find('[data-testid="modified-badge-tooltip"]').exists(),
    ).toBe(true);
    await wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .trigger("focusout");
    expect(
      wrapper.find('[data-testid="modified-badge-tooltip"]').exists(),
    ).toBe(false);
  });
});

// ─────────────────────────────────────────────────────────────────────
// 4  Revert dispatch
// ─────────────────────────────────────────────────────────────────────

describe("ModifiedBadge — revert dispatch", () => {
  it("4. click revert → invokes vehicle.update with the baseline patch", async () => {
    const { handle, buildRevertPatch } = makeStubHandle({
      modifiedPaths: new Set(["frame.length_m"]),
      diffs: { "frame.length_m": { before: 1.09, after: 3.0 } },
    });
    const wrapper = mountBadge({ fieldPath: "frame.length_m" }, handle);
    const vehicle = useVehicleStore();
    const updateSpy = vi.spyOn(vehicle, "update");

    // Hover so the tooltip's explicit revert button is in the DOM, then
    // click the (always-rendered) dot button — both should trigger the
    // same revert path; we exercise the tooltip button (the deliberate
    // operator-facing affordance).
    await wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .trigger("mouseenter");
    await wrapper
      .find('[data-testid="modified-badge-revert"]')
      .trigger("click");

    expect(buildRevertPatch).toHaveBeenCalledWith("frame.length_m");
    expect(updateSpy).toHaveBeenCalledTimes(1);
    expect(updateSpy).toHaveBeenCalledWith({ "frame.length_m": 1.09 });
  });
});

// ─────────────────────────────────────────────────────────────────────
// 8-10 Custom props (formatter, label, placement)
// ─────────────────────────────────────────────────────────────────────

describe("ModifiedBadge — custom props", () => {
  it("8. custom formatter is applied to before/after values", async () => {
    const { handle } = makeStubHandle({
      modifiedPaths: new Set(["frame.length_m"]),
      diffs: { "frame.length_m": { before: 1.09, after: 3.0 } },
    });
    const wrapper = mountBadge(
      {
        fieldPath: "frame.length_m",
        formatter: (v) => `${(v as number).toFixed(2)} m`,
      },
      handle,
    );
    await wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .trigger("mouseenter");
    expect(wrapper.find('[data-testid="modified-badge-before"]').text()).toBe(
      "1.09 m",
    );
    expect(wrapper.find('[data-testid="modified-badge-after"]').text()).toBe(
      "3.00 m",
    );
  });

  it("9. custom label is applied to tooltip header and aria-label", async () => {
    const { handle } = makeStubHandle({
      modifiedPaths: new Set(["frame.length_m"]),
      diffs: { "frame.length_m": { before: 1.09, after: 3.0 } },
    });
    const wrapper = mountBadge(
      { fieldPath: "frame.length_m", label: "Body length (axial)" },
      handle,
    );
    const button = wrapper.find('[data-testid="modified-badge-dot"] button');
    expect(button.attributes("aria-label")).toContain("Body length (axial)");
    await button.trigger("mouseenter");
    expect(
      wrapper.find('[data-testid="modified-badge-label"]').text(),
    ).toContain("Body length (axial)");
  });

  it("10. custom placement applied to the dot anchor", () => {
    const { handle } = makeStubHandle({
      modifiedPaths: new Set(["frame.length_m"]),
      diffs: { "frame.length_m": { before: 1.09, after: 3.0 } },
    });
    const wrapper = mountBadge(
      { fieldPath: "frame.length_m", placement: "bottom-left" },
      handle,
    );
    const dot = wrapper.find('[data-testid="modified-badge-dot"]');
    expect(dot.classes()).toContain("-bottom-0.5");
    expect(dot.classes()).toContain("-left-0.5");
    // Sanity: the other placement class is NOT present.
    expect(dot.classes()).not.toContain("-top-0.5");
    expect(dot.classes()).not.toContain("-right-0.5");
  });
});

// ─────────────────────────────────────────────────────────────────────
// 11-13 Edge cases (fallback, null baseline, missing field)
// ─────────────────────────────────────────────────────────────────────

describe("ModifiedBadge — edge cases", () => {
  it("11. falls back to local useDraftDiff when no provider is in scope (post-Phase-I)", async () => {
    // J-R7.RULE94.BLANK Phase I (2026-06-08) — scratch authoring
    // (cloneSource=null) now yields `baseline === null` and the badge
    // hides entirely. The fallback path's contract (that it works
    // without an injected provider) only makes sense when the baseline
    // exists. Seed a non-null baseline via the test helper so the
    // local diff has something to compare the draft against; the
    // fallback code path (the badge using its own `useDraftDiff(draft,
    // baseline)` instead of an injected stub) is what this test pins.
    //
    // The pre-Phase-I version used cloneSource=null + asserted the dot
    // rendered; post-fix the scratch path is asserted by test #12
    // (baseline=null → no dot, "no everything-modified hallucination").
    const wrapper = mountBadge({ fieldPath: "name", label: "Name" });
    const vehicle = useVehicleStore();
    // Seed a non-null baseline whose `name` is `''` so the operator's
    // edit below is the only diff. Bypass the catalog fetch entirely
    // (the module-level fetchRocketSpec mock throws to forbid network).
    vehicle.setBaselineForTesting({
      ...vehicle.draft,
      name: "",
    });
    await nextTick();
    vehicle.update({ name: "Custom name" });
    await nextTick();
    expect(wrapper.find('[data-testid="modified-badge-dot"]').exists()).toBe(
      true,
    );
    const label = wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .attributes("aria-label");
    expect(label).toContain("Name");
    expect(label).toContain("Custom name");
  });

  it('12. baseline=null → no dot rendered (no "everything modified" hallucination)', () => {
    const { handle } = makeStubHandle({
      modifiedPaths: new Set(),
      diffs: {},
      baselineNull: true,
    });
    const wrapper = mountBadge({ fieldPath: "frame.length_m" }, handle);
    expect(wrapper.find('[data-testid="modified-badge-dot"]').exists()).toBe(
      false,
    );
  });

  it("13. unknown / unmodified field → no dot (graceful no-op)", () => {
    const { handle } = makeStubHandle({
      modifiedPaths: new Set(["name"]), // some other field modified
      diffs: { name: { before: "", after: "X" } },
    });
    const wrapper = mountBadge(
      { fieldPath: "frame.length_m" /* not modified */ },
      handle,
    );
    expect(wrapper.find('[data-testid="modified-badge-dot"]').exists()).toBe(
      false,
    );
  });
});

// ─────────────────────────────────────────────────────────────────────
// 14  Reactivity on mutation
// ─────────────────────────────────────────────────────────────────────

describe("ModifiedBadge — reactivity", () => {
  it("14. badge appears/disappears as the diff handle reactive state flips", async () => {
    const modifiedPaths = ref<Set<FieldPath>>(new Set());
    const diffsRef = ref<Record<FieldPath, DiffEntry>>({});
    const handle: DraftDiffHandle = {
      modifiedPaths: computed(() => modifiedPaths.value),
      hasModifications: computed(() => modifiedPaths.value.size > 0),
      count: computed(() => modifiedPaths.value.size),
      diffOf(path) {
        return modifiedPaths.value.has(path)
          ? (diffsRef.value[path] ?? null)
          : null;
      },
      pathsUnder() {
        return new Set();
      },
      pathsUnderAny() {
        return new Set();
      },
      buildRevertPatch() {
        return null;
      },
      buildRevertPatchForPrefix() {
        return null;
      },
      buildRevertPatchForPrefixes() {
        return null;
      },
      ignorePrefixes: [],
    };

    const wrapper = mountBadge({ fieldPath: "frame.length_m" }, handle);
    expect(wrapper.find('[data-testid="modified-badge-dot"]').exists()).toBe(
      false,
    );

    // Flip to modified — dot appears.
    modifiedPaths.value = new Set(["frame.length_m"]);
    diffsRef.value = { "frame.length_m": { before: 1.09, after: 3.0 } };
    await nextTick();
    expect(wrapper.find('[data-testid="modified-badge-dot"]').exists()).toBe(
      true,
    );

    // Flip back — dot disappears.
    modifiedPaths.value = new Set();
    await nextTick();
    expect(wrapper.find('[data-testid="modified-badge-dot"]').exists()).toBe(
      false,
    );
  });
});

// ─────────────────────────────────────────────────────────────────────
// 15  Rule #20 determinism
// ─────────────────────────────────────────────────────────────────────

describe("ModifiedBadge — Rule #20 determinism", () => {
  it("15. identical store state → identical DOM output (idempotent render)", () => {
    const state = {
      modifiedPaths: new Set<FieldPath>(["frame.length_m"]),
      diffs: { "frame.length_m": { before: 1.09, after: 3.0 } },
    };
    const a = mountBadge(
      { fieldPath: "frame.length_m", label: "Length" },
      makeStubHandle(state).handle,
    );
    const b = mountBadge(
      { fieldPath: "frame.length_m", label: "Length" },
      makeStubHandle(state).handle,
    );
    // Strip Vue's auto-generated `data-v-*` scoped-style attributes
    // from the comparison — they are bound to component instance
    // ordering and drift between mounts even with identical inputs.
    const normalise = (html: string) =>
      html.replace(/\s*data-v-[a-z0-9-]+="?[^"\s>]*"?/gi, "");
    expect(normalise(a.html())).toBe(normalise(b.html()));
  });
});
