// @vitest-environment jsdom

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import router from "../index";

describe("GCS Operational Mission Authority route", () => {
  it("mounts a real view at the canonical GCS path", () => {
    const route = router.options.routes.find((row) => row.name === "gcs.operational-missions");
    expect(route?.path).toBe("/gcs/operational-missions");
    expect(route?.component).toBeDefined();
    expect(route?.redirect).toBeUndefined();
  });

  it("is prominently linked from the GCS flight hub", () => {
    const source = readFileSync(join(process.cwd(), "src/views/GcsListView.vue"), "utf8");
    expect(source).toContain('data-testid="gcs-operational-missions-link"');
    expect(source).toContain("gcs.operational-missions");
  });

  it("contains no Stage-2 promotion or design-store import path", () => {
    const source = readFileSync(
      join(process.cwd(), "src/views/gcs/OperationalMissionsView.vue"),
      "utf8",
    );
    expect(source).not.toContain("useVehicleStore");
    expect(source).not.toContain("useSimulationScenarioStore");
    expect(source).not.toContain("useScenarioStore");
    expect(source).not.toContain("simulation_scenario_id");
  });
});
