// @vitest-environment jsdom

import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";

import router from "../index";
import { STAGES, STAGE_IDS } from "@/types/stages";
import { STAGE_ICONS } from "@/lib/stage-icons";

describe("Flight Execution pipeline stage", () => {
  it("is ordered between GNC and Simulate in the ten-stage pipeline", () => {
    expect(STAGE_IDS).toEqual([
      "vehicle",
      "mission",
      "gnc",
      "execution",
      "simulate",
      "verify",
      "hardware",
      "validate",
      "burn",
      "calibration",
    ]);
    expect(STAGES.map((stage) => stage.number)).toEqual([
      1, 2, 3, 4, 5, 6, 7, 8, 9, 10,
    ]);
    expect(STAGE_ICONS.execution).toBeDefined();
  });

  it("mounts the production page at /stage/execution", () => {
    const route = router.options.routes.find(
      (row) => row.name === "stage.execution",
    );
    expect(route?.path).toBe("/stage/execution");
    expect(route?.meta?.stageId).toBe("execution");
    expect(route?.component).toBeDefined();
    expect(route?.redirect).toBeUndefined();
  });

  it("labels Stage 2 as a ground-only simulation scenario", () => {
    const stage = STAGES.find((row) => row.id === "mission");
    expect(stage?.title).toBe("Simulation Scenario");
    expect(stage?.description).toContain("ground-only");
  });

  it("gives a signed GNC artifact an explicit Flight Execution continuation", () => {
    const source = readFileSync(
      join(process.cwd(), "src/views/stage3/GncFlowView.vue"),
      "utf8",
    );
    expect(source).toContain('data-testid="gnc-continue-flight-execution"');
    expect(source).toContain('router.push({ name: "stage.execution" })');
  });
});
