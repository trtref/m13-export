// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.12.3-NAV — vitest mount suite for <BaseWizardNav> (Rule #23
// extraction of the six canonical wizard navs into one shared rail +
// Rule #31 cat 9 handler-execution proof: the click handler must
// actually run, not just type-check). Pins:
//   1. one button per page, with number / title / hint + aria-label
//   2. completed slug → success Check icon
//   3. current slug (route.meta.wizardSlug) → accent CircleDot
//   4. inaccessible page → button disabled + Lock icon
//   5. click accessible row → router.push({ name }) called
//   6. click inaccessible row → router.push NOT called (gating holds)
import { describe, it, expect, vi, beforeEach } from "vitest";
import { ref } from "vue";
import { mount } from "@vue/test-utils";
import { Check, CircleDot, Lock } from "lucide-vue-next";
import BaseWizardNav from "../BaseWizardNav.vue";
import { useI18n } from "@/i18n/useI18n";

const push = vi.fn();
let currentMeta: Record<string, unknown> = { wizardSlug: "a" };

vi.mock("vue-router", () => ({
  useRouter: () => ({ push }),
  useRoute: () => ({ meta: currentMeta }),
}));

const PAGES = [
  {
    slug: "a",
    number: "1.0",
    title: "Alpha",
    hint: "first step",
    routeName: "r.a",
  },
  {
    slug: "b",
    number: "1.1",
    title: "Bravo",
    hint: "second step",
    routeName: "r.b",
  },
  {
    slug: "c",
    number: "1.2",
    title: "Charlie",
    hint: "third step",
    routeName: "r.c",
  },
] as const;

// J-WIZARD-HORIZONTAL-NAV — horizontal mode reads `shortLabel` from
// page meta when provided, so the regression suite for the new
// orientation needs at least one page that exercises the fallback.
const PAGES_WITH_SHORT = [
  {
    slug: "a",
    number: "1.0",
    title: "Mass properties", // long title that would crowd a pill
    shortLabel: "Mass",
    hint: "first step",
    routeName: "r.a",
  },
  {
    slug: "b",
    number: "1.1",
    title: "Bravo", // no shortLabel — falls back to title
    hint: "second step",
    routeName: "r.b",
  },
] as const;

interface TestPageMeta {
  slug: string;
  number: string;
  title: string;
  shortLabel?: string;
  hint: string;
  routeName: string;
}

function mountNav(
  opts: {
    completed?: string[];
    accessible?: string[];
    orientation?: "vertical" | "horizontal";
    pages?: ReadonlyArray<TestPageMeta>;
    wizardLocked?: boolean;
    i18nPrefix?: string;
  } = {},
) {
  const pages = opts.pages ?? PAGES;
  const completed = new Set(opts.completed ?? []);
  const accessible = new Set(opts.accessible ?? pages.map((p) => p.slug));
  return mount(BaseWizardNav, {
    props: {
      pages,
      isCompleted: (slug: string) => completed.has(slug),
      isAccessible: (slug: string) => accessible.has(slug),
      label: "Test wizard pages",
      ...(opts.orientation ? { orientation: opts.orientation } : {}),
      ...(opts.i18nPrefix ? { i18nPrefix: opts.i18nPrefix } : {}),
    },
    global: {
      provide:
        opts.wizardLocked === undefined
          ? {}
          : { wizardLocked: ref(opts.wizardLocked) },
    },
  });
}

beforeEach(() => {
  push.mockClear();
  currentMeta = { wizardSlug: "a" };
  useI18n().setLocale("en");
});

describe("<BaseWizardNav>", () => {
  it("renders one button per page with number/title/hint + aria-label", () => {
    const w = mountNav();
    expect(w.findAll("button")).toHaveLength(PAGES.length);
    expect(w.find("ol").attributes("aria-label")).toBe("Test wizard pages");
    expect(w.text()).toContain("Alpha");
    expect(w.text()).toContain("1.0");
    expect(w.text()).toContain("first step");
  });

  it("completed slug renders the success Check icon", () => {
    const w = mountNav({ completed: ["b"] });
    const bravo = w.findAll("button")[1];
    expect(bravo.findComponent(Check).exists()).toBe(true);
  });

  it("current slug renders the accent CircleDot icon", () => {
    currentMeta = { wizardSlug: "a" };
    const w = mountNav();
    const alpha = w.findAll("button")[0];
    expect(alpha.findComponent(CircleDot).exists()).toBe(true);
    expect(alpha.attributes("aria-current")).toBe("page");
  });

  it("current slug keeps the active marker even when the page is completed", () => {
    currentMeta = { wizardSlug: "a" };
    const w = mountNav({ completed: ["a"] });
    const alpha = w.findAll("button")[0];
    expect(alpha.findComponent(CircleDot).exists()).toBe(true);
    expect(alpha.findComponent(Check).exists()).toBe(false);
  });

  it("inaccessible page is disabled and shows the Lock icon", () => {
    const w = mountNav({ accessible: ["a"] }); // b, c gated
    const charlie = w.findAll("button")[2];
    expect((charlie.element as HTMLButtonElement).disabled).toBe(true);
    expect(charlie.findComponent(Lock).exists()).toBe(true);
  });

  it("clicking an accessible row pushes its route", async () => {
    const w = mountNav();
    await w.findAll("button")[1].trigger("click");
    expect(push).toHaveBeenCalledWith({ name: "r.b" });
  });

  it("clicking an inaccessible row does NOT navigate", async () => {
    const w = mountNav({ accessible: ["a"] });
    await w.findAll("button")[2].trigger("click");
    expect(push).not.toHaveBeenCalled();
  });

  it("wizardLocked keeps read-only references browsable even when page data is incomplete", async () => {
    const w = mountNav({ accessible: ["a"], wizardLocked: true });
    const charlie = w.findAll("button")[2];
    expect((charlie.element as HTMLButtonElement).disabled).toBe(false);
    expect(charlie.findComponent(Lock).exists()).toBe(false);
    await charlie.trigger("click");
    expect(push).toHaveBeenCalledWith({ name: "r.c" });
  });
});

// ───────────────────────────────────────────────────────────────────────
// Horizontal mode (J-WIZARD-HORIZONTAL-NAV, 2026-06-07)
//
// Pinned contract for the opt-in `orientation="horizontal"` flag used
// by the Vehicle wizard layout to free up width for the form + 3D
// preview. The vertical mode above stays bit-identical; this block
// is the regression guard that prevents a refactor from silently
// flipping the horizontal pills back to the vertical rail (which
// would re-cramp Page 1.0).
// ───────────────────────────────────────────────────────────────────────

describe("<BaseWizardNav> — horizontal mode", () => {
  it("flips the <ol> to a flex strip with overflow-x-auto + aria-orientation", () => {
    const w = mountNav({ orientation: "horizontal" });
    const ol = w.find("ol");
    expect(ol.classes()).toContain("flex");
    expect(ol.classes()).toContain("flex-nowrap");
    expect(ol.classes()).toContain("max-w-full");
    expect(ol.classes()).toContain("overflow-x-auto");
    // The vertical spacing class MUST NOT survive — its presence would
    // re-stack the pills and defeat the whole point of the strip.
    expect(ol.classes()).not.toContain("space-y-1.5");
    expect(ol.attributes("aria-orientation")).toBe("horizontal");
  });

  it("uses meta.shortLabel when provided + falls back to title otherwise", () => {
    const w = mountNav({
      orientation: "horizontal",
      pages: PAGES_WITH_SHORT,
    });
    const text = w.text();
    // First page has shortLabel='Mass' — the long title MUST NOT leak
    // into the visible pill (the pill would crowd the strip).
    expect(text).toContain("Mass");
    expect(text).not.toContain("Mass properties");
    // Second page has no shortLabel — the title is the fallback.
    expect(text).toContain("Bravo");
  });

  it("prefers translated shortLabel over English meta.shortLabel in horizontal mode", () => {
    useI18n().setLocale("ar");
    currentMeta = { wizardSlug: "mission-type" };
    const w = mountNav({
      orientation: "horizontal",
      i18nPrefix: "stage2.pages",
      pages: [
        {
          slug: "mission-type",
          number: "2.1",
          title: "Mission type",
          shortLabel: "Type",
          hint: "Ballistic, glide, cruise, intercept, or data collection.",
          routeName: "stage.mission.mission-type",
        },
      ],
    });

    expect(w.text()).toContain("النَوع");
    expect(w.text()).not.toContain("Type");
    expect(w.find("button").attributes("title")).toContain("نوع المُهِمَّة");
  });

  it("localizes Stage 1 horizontal short labels instead of leaking vehicle meta literals", () => {
    useI18n().setLocale("ar");
    currentMeta = { wizardSlug: "entry" };
    const w = mountNav({
      orientation: "horizontal",
      i18nPrefix: "stage1.pages",
      pages: [
        {
          slug: "entry",
          number: "1.0",
          title: "Identity",
          shortLabel: "Identity",
          hint: "Name the rocket; pick a class.",
          routeName: "stage.vehicle.entry",
        },
        {
          slug: "mission-class",
          number: "1.1",
          title: "Mission class",
          shortLabel: "Class",
          hint: "Single-stage, two-stage, or multi-stage staging structure.",
          routeName: "stage.vehicle.mission-class",
        },
      ],
    });

    expect(w.text()).toContain("الهوية");
    expect(w.text()).toContain("البنية");
    expect(w.text()).not.toContain("Identity");
    expect(w.text()).not.toContain("Class");
  });

  it("moves the hint into the button's title attribute (tooltip) instead of inline text", () => {
    const w = mountNav({ orientation: "horizontal" });
    const buttons = w.findAll("button");
    // Hint MUST NOT appear as visible inline text — there's no room
    // on a one-line pill, and Rule #94 (operator decision-support)
    // accepts the tradeoff so the form/preview can breathe.
    expect(w.text()).not.toContain("first step");
    expect(w.text()).not.toContain("second step");
    // But it MUST still be reachable via the per-pill tooltip so
    // screen readers + mouse hover users keep the long-form
    // description.
    expect(buttons[0].attributes("title")).toContain("first step");
    expect(buttons[1].attributes("title")).toContain("second step");
  });

  it("preserves status icons + click navigation + gating in horizontal mode", async () => {
    const w = mountNav({
      orientation: "horizontal",
      completed: ["a"],
      accessible: ["a", "b"], // c gated
    });
    const buttons = w.findAll("button");
    // The active pill wins over completed status so "you are here" is explicit.
    expect(buttons[0].findComponent(CircleDot).exists()).toBe(true);
    expect(buttons[0].findComponent(Check).exists()).toBe(false);
    expect(buttons[0].attributes("aria-current")).toBe("page");
    // Inaccessible pill keeps the Lock + disabled attribute.
    expect(buttons[2].findComponent(Lock).exists()).toBe(true);
    expect((buttons[2].element as HTMLButtonElement).disabled).toBe(true);
    // Accessible click still routes; gated click still no-ops.
    await buttons[1].trigger("click");
    expect(push).toHaveBeenCalledWith({ name: "r.b" });
    push.mockClear();
    await buttons[2].trigger("click");
    expect(push).not.toHaveBeenCalled();
  });
});
