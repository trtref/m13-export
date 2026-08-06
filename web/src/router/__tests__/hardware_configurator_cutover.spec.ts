// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom

import {
  createMemoryHistory,
  createRouter,
  type RouteRecordRaw,
} from "vue-router";
import { describe, expect, it } from "vitest";

import appRouter from "../index";

function freshRouter(): ReturnType<typeof createRouter> {
  return createRouter({
    history: createMemoryHistory(),
    routes: appRouter.options.routes,
  });
}

function routeByName(name: string): RouteRecordRaw | undefined {
  const visit = (
    routes: readonly RouteRecordRaw[],
  ): RouteRecordRaw | undefined => {
    for (const route of routes) {
      if (route.name === name) return route;
      const child = visit(route.children ?? []);
      if (child) return child;
    }
    return undefined;
  };
  return visit(appRouter.options.routes);
}

const RETIRED_STAGE6_SLUGS = Object.freeze([
  "components",
  "inventory",
  "wiring",
  "calibration",
  "actuator",
  "pyrotechnics",
  "power",
  "comms",
  "review",
] as const);

describe("Hardware Configurator Stage-6 route cutover", () => {
  it("makes the Stage-6 root converge on the canonical configurator", async () => {
    const router = freshRouter();
    await router.push("/stage/hardware");

    expect(router.currentRoute.value.name).toBe("stage.hardware.configurator");
    expect(router.currentRoute.value.path).toBe("/stage/hardware/configurator");
  });

  for (const slug of RETIRED_STAGE6_SLUGS) {
    it(`removes the retired /stage/hardware/${slug} route`, () => {
      const router = freshRouter();
      expect(routeByName(`stage.hardware.${slug}`)).toBeUndefined();
      expect(router.resolve(`/stage/hardware/${slug}`).name).toBe("not-found");
    });
  }

  it("removes the retired standalone configurator URL", () => {
    const router = freshRouter();
    expect(routeByName("hardware.configurator")).toBeUndefined();
    expect(router.resolve("/hardware-configurator").name).toBe("not-found");
  });

  it("has exactly one Stage-6 authoring component and it is HardwareConfiguratorView", async () => {
    const hardwareParent = appRouter.options.routes.find(
      (route) => route.path === "/stage/hardware",
    );
    const mountedChildren = (hardwareParent?.children ?? []).filter(
      (route) => route.component !== undefined,
    );

    expect(mountedChildren.map((route) => route.name)).toEqual([
      "stage.hardware.configurator",
    ]);

    const canonical = routeByName("stage.hardware.configurator");
    expect(canonical?.redirect).toBeUndefined();
    expect(canonical?.meta?.stageId).toBe("hardware");

    const loadCanonical = canonical?.component as
      | (() => Promise<{ default: unknown }>)
      | undefined;
    expect(loadCanonical).toBeTypeOf("function");
    const [loaded, expected] = await Promise.all([
      loadCanonical!(),
      import("@/views/stage6/HardwareConfiguratorView.vue"),
    ]);
    expect(loaded.default).toBe(expected.default);
  });
});
