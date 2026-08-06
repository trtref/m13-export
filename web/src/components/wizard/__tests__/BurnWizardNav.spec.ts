// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
vi.mock("vue-router", () => ({
  useRoute: () => ({ meta: { wizardSlug: "upload" }, query: {} }),
  useRouter: () => ({ push: vi.fn() }),
}));

import BurnWizardNav from "@/components/wizard/BurnWizardNav.vue";

describe("BurnWizardNav — Phase 0B containment", () => {
  it("keeps every contained page directly inspectable", () => {
    const wrapper = mount(BurnWizardNav);
    const buttons = wrapper.findAll("button");

    expect(buttons).toHaveLength(5);
    for (const button of buttons) {
      expect(button.attributes()).not.toHaveProperty("disabled");
    }
  });
});
