// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import PublicLandmarksMap from "@/components/landmarks/PublicLandmarksMap.vue";

describe("PublicLandmarksMap domain contract", () => {
  it("renders the non-interactive three-domain legend", () => {
    const wrapper = mount(PublicLandmarksMap, {
      props: { items: [] },
      global: {
        stubs: {
          CesiumViewer: { template: '<div data-testid="cesium-stub" />' },
        },
      },
    });
    const legend = wrapper.get('[data-testid="landmark-domain-legend"]');
    expect(legend.text()).toContain("Civilian public");
    expect(legend.text()).toContain("Infrastructure");
    expect(legend.text()).toContain("Publicly documented security");
    expect(legend.attributes("class")).toContain("pointer-events-none");
    expect(legend.attributes("class")).toContain("max-w-[calc(100%-1.5rem)]");
    expect(legend.get("div").attributes("class")).toContain("flex-wrap");
    expect(legend.get("p").attributes("class")).toContain("hidden");
  });

  it("uses the same domain palette for point and polygon drawing", () => {
    const source = readFileSync(
      resolve(process.cwd(), "src/components/landmarks/PublicLandmarksMap.vue"),
      "utf8",
    );
    expect(source).toContain('civilian_public: { base: "#4FB8D6"');
    expect(source).toContain('infrastructure: { base: "#8B5CF6"');
    expect(source).toContain('security_public: { base: "#F59E0B"');
    expect(source).toContain("const domainColor = DOMAIN_COLORS[item.domain]");
    expect(source).toContain(
      "selected ? domainColor.selected : domainColor.base",
    );
    expect(source).toContain('item.geometry.type === "LineString"');
    expect(source).toContain('item.geometry.type === "MultiLineString"');
    expect(source).toContain("polyline:");
    expect(source).toContain("clampToGround: true");
    expect(source).toContain('split(":line:", 1)[0]');
  });

});
