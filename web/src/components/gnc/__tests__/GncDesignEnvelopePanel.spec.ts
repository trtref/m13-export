// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { mount } from "@vue/test-utils";

import GncDesignEnvelopePanel from "@/components/gnc/GncDesignEnvelopePanel.vue";
import { useGncLiveComparison } from "@/stores/useGncLiveComparison";

beforeEach(() => {
  localStorage.clear();
  setActivePinia(createPinia());
});

describe("GncDesignEnvelopePanel", () => {
  it("turns a typed pitch into an active case and emits a real-run intent", async () => {
    const wrapper = mount(GncDesignEnvelopePanel, {
      props: { open: true, buildCurrentRequest: () => ({}) },
    });
    const pitch = wrapper.find('input[type="number"]');
    await pitch.setValue("30");

    expect(wrapper.text()).toContain("ACTIVE · SIM ONLY");
    await wrapper.get('[data-testid="gnc-design-envelope-apply"]').trigger("click");

    const lab = useGncLiveComparison();
    expect(lab.designCaseActive).toBe(true);
    expect(lab.designCase.launchPitchDeg).toBe(30);
    expect(wrapper.emitted("applied")).toHaveLength(1);
  });

  it("fails loudly instead of closing when Apply has no physical override", async () => {
    const wrapper = mount(GncDesignEnvelopePanel, {
      props: { open: true, buildCurrentRequest: () => ({}) },
    });
    await wrapper.get('[data-testid="gnc-design-envelope-apply"]').trigger("click");

    expect(wrapper.text()).toContain("Enter at least one launch, target, or wind override");
    expect(wrapper.emitted("applied")).toBeUndefined();
  });
});
