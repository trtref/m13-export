// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-CAT-SCEN.8 — backend-stamped scenario mode disclosure. The banner must
// render catalog completeness gaps verbatim so reference-mode omissions are
// visible as gaps, not hidden behind defaults or diff warnings.
import { beforeEach, describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

import ScenarioModeBanner from "@/components/wizard/ScenarioModeBanner.vue";
import { useI18n } from "@/i18n/useI18n";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useVehicleStore } from "@/stores/useVehicleStore";

beforeEach(() => {
  localStorage.clear();
  setActivePinia(createPinia());
  useI18n().setLocale("en");
});

describe("ScenarioModeBanner — catalog reference gaps", () => {
  it("does not render without backend scenario metadata", () => {
    const wrapper = mount(ScenarioModeBanner);
    expect(
      wrapper.find('[data-testid="wizard-scenario-mode-banner"]').exists(),
    ).toBe(false);
  });

  it("does not treat a fork's internal cloneSource as catalog mode", () => {
    const vehicle = useVehicleStore();
    vehicle.serverId = "veh-forked";
    vehicle.draft.name = "Qabthah1 variant";
    vehicle.draft.cloneSource = "Qabthah1";

    const wrapper = mount(ScenarioModeBanner);

    expect(
      wrapper.find('[data-testid="wizard-scenario-mode-banner"]').exists(),
    ).toBe(false);
  });

  it("renders locked catalog-reference mode and every backend gap", () => {
    const store = useScenarioStore();
    store.currentScenarioMode = "catalog-reference";
    store.currentScenarioMeta = {
      id: "scn-1",
      name: "Catalog reference: AIM-120",
      notes: "",
      createdAt: "2026-06-10T00:00:00Z",
      updatedAt: "2026-06-10T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "aim120_amraam_lite",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: {
        ok: false,
        gaps: [
          "missing-catalog-input: recommended_mission.launch.site",
          "recommended_gnc.status is partial",
          "unexpected catalog mismatch",
        ],
      },
    };

    const wrapper = mount(ScenarioModeBanner);

    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-kind"]').text(),
    ).toBe("Catalog reference");
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-locked"]').text(),
    ).toBe("locked");
    expect(
      wrapper
        .get('[data-testid="wizard-scenario-mode-gap-list"]')
        .attributes("open"),
    ).toBeUndefined();
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gaps-intro"]').text(),
    ).toContain("source catalog is incomplete");
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-0-problem"]').text(),
    ).toBe(
      "Missing: launch site. The locked catalog reference has no value at recommended_mission.launch.site.",
    );
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-0-where"]').text(),
    ).toBe(
      "Catalog YAML → recommended_mission.launch.site · Mission 2.2 Launch site after fork",
    );
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-0-action"]').text(),
    ).toBe(
      "Add the missing value in the source catalog, or use Fork vehicle or Customize to author a local copy.",
    );
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-0-raw"]').text(),
    ).toContain("missing-catalog-input: recommended_mission.launch.site");
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-1-problem"]').text(),
    ).toBe(
      "Partial: recommended GNC status. The catalog marks this block incomplete, so direct reference replay cannot treat it as release-ready.",
    );
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-1-where"]').text(),
    ).toBe(
      "Catalog YAML → recommended_gnc.status · GNC review after completing recommendations",
    );
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-2-problem"]').text(),
    ).toBe("Catalog reported: unexpected catalog mismatch");
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-2-where"]').text(),
    ).toBe("Source catalog entry");
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-2-action"]').text(),
    ).toBe(
      "Open the source catalog entry and resolve the backend gap shown below.",
    );
  });

  it("keeps inline provenance non-collapsing and truncates it inside a bounded box", () => {
    const store = useScenarioStore();
    store.currentScenarioMode = "catalog-reference";
    store.currentScenarioMeta = {
      id: "scn-compact",
      name: "Catalog reference: Qabthah1",
      notes: "",
      createdAt: "2026-07-01T00:00:00Z",
      updatedAt: "2026-07-01T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "Qabthah1",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: { ok: true, gaps: [] },
    };

    const wrapper = mount(ScenarioModeBanner, { props: { inline: true } });
    const bannerClass =
      wrapper
        .get('[data-testid="wizard-scenario-mode-banner"]')
        .attributes("class") ?? "";

    expect(bannerClass).toContain("min-w-[8rem]");
    expect(bannerClass).toContain("max-w-[14rem]");
    expect(bannerClass).toContain("shrink-0");
    expect(bannerClass).toContain("text-xs");
    expect(bannerClass).not.toContain("text-2xs");
    expect(
      wrapper
        .get('[data-testid="wizard-scenario-mode-banner"]')
        .attributes("data-layout"),
    ).toBe("inline-bounded");

    const kind = wrapper.get('[data-testid="wizard-scenario-mode-kind"]');
    expect(kind.classes()).toContain("min-w-0");
    expect(kind.classes()).toContain("max-w-full");
    expect(kind.classes()).toContain("font-sans");
    expect(kind.classes()).not.toContain("font-mono");
    expect(kind.classes()).not.toContain("uppercase");
    expect(kind.attributes("title")).toBe("Catalog reference");
    expect(kind.get("span").classes()).toContain("truncate");
  });

  it("prioritizes signed vehicle identity over catalog-customized mode", () => {
    const scenario = useScenarioStore();
    scenario.currentScenarioMode = "catalog-customized";
    scenario.currentScenarioMeta = {
      id: "scn-signed",
      name: "Qabthah1 variant mission",
      notes: "",
      createdAt: "2026-07-05T00:00:00Z",
      updatedAt: "2026-07-05T00:00:00Z",
      lastRunId: null,
      kind: "catalog-customized",
      sourceRocketId: "Qabthah1",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: false,
      catalogCompleteness: {
        ok: false,
        gaps: ["missing-catalog-input: recommended_mission.launch.site"],
      },
    };
    const vehicle = useVehicleStore();
    vehicle.serverId = "veh-signed-fork";
    vehicle.signedAt = "2026-07-05T00:00:00Z";
    vehicle.signedHash = "deadbeef";
    vehicle.draft.name = "Qabthah1 signed fork";
    vehicle.draft.cloneSource = "Qabthah1";

    const wrapper = mount(ScenarioModeBanner);

    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-kind"]').text(),
    ).toBe("Signed vehicle");
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-locked"]').text(),
    ).toBe("locked");
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-vehicle"]').text(),
    ).toBe("veh-signed-fork");
    expect(
      wrapper.find('[data-testid="wizard-scenario-mode-rocket"]').exists(),
    ).toBe(false);
    expect(
      wrapper.find('[data-testid="wizard-scenario-mode-gaps"]').exists(),
    ).toBe(false);
    expect(wrapper.text()).not.toContain("Catalog customized");
  });

  it("combines signed identity and lock state into one compact inline badge", () => {
    const vehicle = useVehicleStore();
    vehicle.signedAt = "2026-07-05T00:00:00Z";
    vehicle.signedHash = "deadbeef";

    const wrapper = mount(ScenarioModeBanner, { props: { inline: true } });

    expect(
      wrapper
        .get('[data-testid="wizard-scenario-mode-kind"]')
        .text()
        .replace(/\s+/g, " "),
    ).toBe("Signed vehicle · locked");
    expect(
      wrapper.find('[data-testid="wizard-scenario-mode-locked"]').exists(),
    ).toBe(false);
    const kind = wrapper.get('[data-testid="wizard-scenario-mode-kind"]');
    expect(kind.classes()).toEqual(
      expect.arrayContaining([
        "border-transparent",
        "bg-transparent",
        "text-text-muted",
      ]),
    );
    expect(kind.classes()).not.toContain("border-accent/30");
    expect(kind.classes()).not.toContain("bg-accent/10");
  });

  it("localizes scenario mode chrome and known catalog gaps in Arabic", () => {
    useI18n().setLocale("ar");
    const store = useScenarioStore();
    store.currentScenarioMode = "catalog-reference";
    store.currentScenarioMeta = {
      id: "scn-1",
      name: "Qabthah1",
      notes: "",
      createdAt: "2026-06-10T00:00:00Z",
      updatedAt: "2026-06-10T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "Qabthah1",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: {
        ok: false,
        gaps: ["missing-catalog-input: recommended_gnc.control_gain_table"],
      },
    };

    const wrapper = mount(ScenarioModeBanner);

    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-kind"]').text(),
    ).toBe("مرجع الكتالوج");
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-locked"]').text(),
    ).toBe("مقفل");
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gaps"]').text(),
    ).toBe("نقص كتالوج واحد · أين يُصلَح");
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-list"]').text(),
    ).toContain("نواقص الكتالوج");
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-0-problem"]').text(),
    ).toBe(
      "ناقص: جدول معاملات تحكّم GNC. مرجع الكتالوج المقفل لا يحمل قيمة عند recommended_gnc.control_gain_table.",
    );
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-0-where"]').text(),
    ).toBe(
      "Catalog YAML → recommended_gnc.control_gain_table · تحكّم GNC بعد fork",
    );
    expect(
      wrapper.get('[data-testid="wizard-scenario-mode-gap-0-action"]').text(),
    ).toBe(
      "أضف القيمة الناقصة في كتالوج المصدر، أو استخدم Fork vehicle أو Customize لتأليف نسخة محليّة.",
    );
  });
});
