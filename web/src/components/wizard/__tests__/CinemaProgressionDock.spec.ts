// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
import { beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

import CinemaProgressionDock from "@/components/wizard/CinemaProgressionDock.vue";
import { useI18n } from "@/i18n/useI18n";
import { SOURCE_TAG } from "@/lib/runSourceTag";
import { useDependenciesStore } from "@/stores/useDependenciesStore";
import { useSimStore } from "@/stores/useSimStore";
import type { RunVerdict } from "@/types/sim";

const push = vi.fn();
const currentRoute = {
  hash: "",
  meta: { stageId: "simulate", wizardSlug: "cinema" },
};

vi.mock("vue-router", () => ({
  useRouter: () => ({ push }),
  useRoute: () => currentRoute,
}));

function mountDock() {
  return mount(CinemaProgressionDock, {
    attachTo: document.body,
    global: {
      stubs: {
        ApprovalGate: {
          name: "ApprovalGate",
          template: '<div data-testid="approval-gate-stub" />',
        },
      },
    },
  });
}

function signableVerdict(): RunVerdict {
  return {
    status: "pass",
    strictPhysicsCheck: true,
    startedAt: "2026-07-21T00:00:00Z",
    endedAt: "2026-07-21T00:00:10Z",
    kpis: { source: SOURCE_TAG.REAL_BACKEND },
  };
}

beforeEach(() => {
  document.body.innerHTML = "";
  localStorage.clear();
  setActivePinia(createPinia());
  useI18n().setLocale("en");
  push.mockReset();
});

describe("CinemaProgressionDock", () => {
  it("keeps the canonical next-stage affordance visible and blocked with a remediation", async () => {
    const wrapper = mountDock();
    const next = wrapper.get('[data-testid="cinema-progression-next"]');

    expect(next.text()).toContain("Continue to Verify");
    expect((next.element as HTMLButtonElement).disabled).toBe(true);
    expect(wrapper.get('[data-testid="cinema-progression-state"]').text()).toBe(
      "Run is not signable",
    );
    expect(
      wrapper.get('[data-testid="cinema-progression-blocker"]').text(),
    ).toContain("failed simulation gate");
    expect(
      wrapper.get('[data-testid="cinema-progression-chevron"]').classes(),
    ).not.toContain("rotate-180");
    const review = wrapper.get('[data-testid="cinema-progression-review"]');
    expect((review.element as HTMLButtonElement).disabled).toBe(false);

    await next.trigger("click");
    expect(push).not.toHaveBeenCalled();
    await review.trigger("click");
    expect(
      document.body.querySelector('[data-testid="cinema-approval-drawer"]'),
    ).not.toBeNull();
    expect(
      document.body.querySelector('[data-testid="approval-gate-stub"]'),
    ).not.toBeNull();
    wrapper.unmount();
  });

  it("navigates to the canonical Verify stage only after Stage 4 is approved", async () => {
    const deps = useDependenciesStore();
    const sim = useSimStore();
    sim.draft.verdict = signableVerdict();
    deps.artifacts.simulate.status = "approved";

    const wrapper = mountDock();
    const next = wrapper.get('[data-testid="cinema-progression-next"]');

    expect((next.element as HTMLButtonElement).disabled).toBe(false);
    expect(wrapper.get('[data-testid="cinema-progression-state"]').text()).toBe(
      "Ready for Verify",
    );

    await next.trigger("click");
    expect(push).toHaveBeenCalledTimes(1);
    expect(push).toHaveBeenCalledWith({ name: "stage.verify" });
    wrapper.unmount();
  });

  it("localizes the blocked reason and action in Arabic", () => {
    useI18n().setLocale("ar");
    const wrapper = mountDock();

    expect(wrapper.get('[data-testid="cinema-progression-state"]').text()).toBe(
      "التشغيلَة غير قابلة للاعتماد",
    );
    expect(
      wrapper.get('[data-testid="cinema-progression-blocker"]').text(),
    ).toContain("افتح «مراجعة واعتماد»");
    expect(
      wrapper.get('[data-testid="cinema-progression-chevron"]').classes(),
    ).toContain("rotate-180");
    wrapper.unmount();
  });
});
