// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Catalog-reference scenarios are intentionally read-only. Missing
// authorable fields should remain visible as backend gaps, but they
// must not trap the operator on the current page. These tests pin the
// shared footer contract: `canContinue=false` still blocks editable
// drafts, while `wizardLocked=true` permits read-only browsing.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { ref } from "vue";
import WizardFooter from "../WizardFooter.vue";
import { useI18n } from "@/i18n/useI18n";
import { WIZARD_PAGES } from "@/types/vehicle";

const push = vi.fn();
let currentMeta: Record<string, unknown> = { wizardSlug: "a" };

vi.mock("vue-router", () => ({
  useRouter: () => ({ push }),
  useRoute: () => ({ meta: currentMeta }),
}));

const PAGES = [
  { slug: "a", routeName: "r.a", title: "Alpha" },
  { slug: "b", routeName: "r.b", title: "Bravo" },
] as const;

function mountFooter(
  opts: {
    canContinue?: boolean;
    wizardLocked?: boolean;
    serverRejected?: boolean;
    serverRejectedReason?: string | null;
  } = {},
) {
  const provide: Record<string, unknown> = {};
  if (opts.wizardLocked !== undefined) {
    provide.wizardLocked = ref(opts.wizardLocked);
  }
  if (opts.serverRejected !== undefined) {
    provide.wizardServerRejected = ref(opts.serverRejected);
  }
  if (opts.serverRejectedReason !== undefined) {
    provide.wizardServerRejectedReason = ref(opts.serverRejectedReason);
  }
  return mount(WizardFooter, {
    props: {
      pages: PAGES,
      canContinue: opts.canContinue ?? false,
    },
    global: { provide },
  });
}

beforeEach(() => {
  push.mockClear();
  currentMeta = { wizardSlug: "a" };
  useI18n().setLocale("en");
});

describe("<WizardFooter> read-only navigation", () => {
  it("uses an explicit translation key for the next page label", () => {
    useI18n().setLocale("ar");
    const w = mount(WizardFooter, {
      props: {
        pages: [
          PAGES[0],
          {
            ...PAGES[1],
            titleKey: "stage5.pages.sanitizer.title",
          },
        ],
        canContinue: true,
      },
    });

    expect(w.findAll("button")[1].text()).toContain("فاحص الذاكرة والخيوط");
    expect(w.findAll("button")[1].text()).not.toContain("Bravo");
  });

  it("localizes the real Stage 1 previous and next page titles", () => {
    useI18n().setLocale("ar");
    currentMeta = { wizardSlug: "mission-class" };
    const w = mount(WizardFooter, {
      props: {
        pages: WIZARD_PAGES,
        canContinue: true,
      },
    });

    const [previous, next] = w.findAll("button");
    expect(previous.text()).toContain("الهوية");
    expect(previous.text()).not.toContain("Identity");
    expect(next.text()).toContain("الهيكل");
    expect(next.text()).not.toContain("Frame");
  });

  it("keeps Continue disabled for incomplete editable drafts", async () => {
    const w = mountFooter({ canContinue: false });
    const continueButton = w.findAll("button")[1];

    expect((continueButton.element as HTMLButtonElement).disabled).toBe(true);
    await continueButton.trigger("click");
    expect(push).not.toHaveBeenCalled();
  });

  it("allows locked catalog/signed records to browse forward without editing", async () => {
    const w = mountFooter({ canContinue: false, wizardLocked: true });
    const continueButton = w.findAll("button")[1];

    expect((continueButton.element as HTMLButtonElement).disabled).toBe(false);
    await continueButton.trigger("click");
    expect(push).toHaveBeenCalledWith({ name: "r.b" });
  });
});

// J-GAP6 — Server-divergence gate: Continue must NOT advance while the
// last debounced save was rejected by the backend, even though the local
// draft looks complete (silent UI↔server divergence).
describe("<WizardFooter> server-rejection gate (J-GAP6)", () => {
  it("blocks Continue when the last server save was rejected, even if canContinue is true", async () => {
    const w = mountFooter({ canContinue: true, serverRejected: true });
    const continueButton = w.findAll("button")[1];

    expect((continueButton.element as HTMLButtonElement).disabled).toBe(true);
    await continueButton.trigger("click");
    expect(push).not.toHaveBeenCalled();
  });

  it("still blocks Continue when a locked record has a rejected save", async () => {
    const w = mountFooter({
      canContinue: false,
      wizardLocked: true,
      serverRejected: true,
    });
    const continueButton = w.findAll("button")[1];

    expect((continueButton.element as HTMLButtonElement).disabled).toBe(true);
    await continueButton.trigger("click");
    expect(push).not.toHaveBeenCalled();
  });

  it("surfaces the server reason to the operator via an alert", () => {
    const w = mountFooter({
      canContinue: true,
      serverRejected: true,
      serverRejectedReason: "CG must lie within the body",
    });
    const alert = w.find('[data-testid="wizard-footer-server-rejected"]');

    expect(alert.exists()).toBe(true);
    expect(alert.text()).toContain("CG must lie within the body");
  });

  it("allows Continue once the server save succeeds (not rejected)", async () => {
    const w = mountFooter({ canContinue: true, serverRejected: false });
    const continueButton = w.findAll("button")[1];

    expect((continueButton.element as HTMLButtonElement).disabled).toBe(false);
    expect(
      w.find('[data-testid="wizard-footer-server-rejected"]').exists(),
    ).toBe(false);
    await continueButton.trigger("click");
    expect(push).toHaveBeenCalledWith({ name: "r.b" });
  });
});
