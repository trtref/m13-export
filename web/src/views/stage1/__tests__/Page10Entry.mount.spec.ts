// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { computed } from "vue";

import Page10Entry from "@/views/stage1/Page10Entry.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  localStorage.clear();
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

function mountPage10(readOnly = true): VueWrapper {
  return mount(Page10Entry, {
    global: {
      provide: {
        wizardSigned: computed(() => readOnly),
      },
      stubs: {
        WizardPageHeader: { template: "<header><slot /></header>" },
        WizardFooter: { template: "<footer />" },
        PageDiffPanel: { template: "<aside />" },
        IdentityNameField: { template: "<section />" },
        IdentityFamilyPicker: { template: "<section />" },
      },
    },
  });
}

describe("Page10Entry — signed vs catalog read-only identity copy", () => {
  it("labels a signed frozen vehicle as signed, not as a catalog reference", () => {
    const vehicle = useVehicleStore();
    vehicle.signedAt = "2026-07-05T00:00:00Z";
    vehicle.signedHash = "signed-hash";

    wrapper = mountPage10(true);
    const notice = wrapper.find('[data-testid="identity-readonly-notice"]');

    expect(notice.exists()).toBe(true);
    expect(notice.text()).toContain("Signed and frozen");
    expect(notice.text()).not.toMatch(/catalog reference/i);
  });

  it("keeps the catalog-reference copy when the read-only state is not signed", () => {
    wrapper = mountPage10(true);
    const notice = wrapper.find('[data-testid="identity-readonly-notice"]');

    expect(notice.exists()).toBe(true);
    expect(notice.text()).toContain("Read-only catalog reference");
  });
});
