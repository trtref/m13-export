// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath, URL } from "node:url";
import router from "@/router";

const source = (relative: string) =>
  readFileSync(fileURLToPath(new URL(relative, import.meta.url)), "utf8");

describe("public landmarks route registration", () => {
  it("registers the named /landmarks route", () => {
    const route = router
      .getRoutes()
      .find((item) => item.name === "landmarks.catalog");
    expect(route?.path).toBe("/landmarks");
    expect(route?.meta.title).toBe("Sourced Reference Landmarks");
    expect(String(route?.meta.title).toLowerCase()).not.toContain("target");
  });

  it("registers the route as full-bleed and exposes it in primary navigation", () => {
    expect(source("../../layouts/MainLayout.vue")).toContain(
      'route.name === "landmarks.catalog"',
    );
    expect(source("../../components/TopNav.vue")).toContain(
      "name: 'landmarks.catalog'",
    );
    expect(source("../../components/TopNav.vue")).toContain(
      "labelKey: 'nav.landmarks'",
    );
  });

  it("exposes the sourced catalogue without the removed legacy map mode", () => {
    const missionLayout = source("../../views/stage2/MissionWizardLayout.vue");
    const missionMap = source("../../components/cesium/MissionMap.vue");
    expect(missionLayout).toContain(
      'data-testid="open-public-landmarks-catalogue"',
    );
    expect(missionLayout).toContain("name: 'landmarks.catalog'");
    expect(missionLayout).not.toContain("allow-target-search");
    expect(missionMap).not.toContain("allowTargetSearch");
    expect(missionMap).not.toContain("target-search-arm");
  });
});
