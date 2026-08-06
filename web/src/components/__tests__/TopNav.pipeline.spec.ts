// SPDX-License-Identifier: Apache-2.0
// Source-level regression guard for the compact pipeline strip. This keeps the
// route label visible without requiring a hover-capable pointer.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const SRC = readFileSync(resolve(__dirname, "../TopNav.vue"), "utf-8");
const DRAWER_SRC = readFileSync(
  resolve(__dirname, "../composer/CouplingDrawer.vue"),
  "utf-8",
);

describe("TopNav pipeline stage identity", () => {
  it("derives the current stage from nested routes and exposes it as the current step", () => {
    expect(SRC).toMatch(
      /const currentPipelineStageId = computed<StageId \| null>/,
    );
    expect(SRC).toContain("routeName.startsWith(`${stage.routeName}.`)");
    expect(SRC).toContain(
      ":aria-current=\"isCurrentPipelineStage(s.id) ? 'step' : undefined\"",
    );
    expect(SRC).toContain('data-testid="pipeline-stage-button"');
  });

  it("renders every visible stage label in flow without hover-only disclosure", () => {
    const labelIndex = SRC.indexOf('data-testid="pipeline-stage-label"');
    expect(labelIndex).toBeGreaterThan(-1);
    const labelContext = SRC.slice(
      Math.max(0, labelIndex - 500),
      labelIndex + 100,
    );
    expect(labelContext).toContain("? 'inline text-accent'");
    expect(labelContext).toContain(
      "'inline text-text-muted group-hover:text-text-secondary'",
    );
    expect(labelContext).not.toContain("hidden text-text-muted");
    expect(labelContext).not.toContain("xl:inline");
    expect(labelContext).not.toContain("opacity-0");
    expect(labelContext).not.toContain("absolute");
  });

  it("gives the nine-stage sequence a flexible distributed center region", () => {
    const regionIndex = SRC.indexOf('data-testid="pipeline-region"');
    const sequenceIndex = SRC.indexOf('data-testid="pipeline-sequence"');

    expect(regionIndex).toBeGreaterThan(-1);
    expect(sequenceIndex).toBeGreaterThan(regionIndex);

    const regionContext = SRC.slice(
      Math.max(0, regionIndex - 220),
      regionIndex + 80,
    );
    const sequenceContext = SRC.slice(
      Math.max(0, sequenceIndex - 220),
      sequenceIndex + 80,
    );

    expect(regionContext).toContain("flex-1");
    expect(sequenceContext).toContain("flex-1");
    expect(sequenceContext).toContain("justify-between");
    expect(sequenceContext).toContain("max-w-3xl");
  });

  it("uses exactly one aggregate coupling trigger with counts and worst status", () => {
    expect(SRC.match(/data-testid="coupling-summary-button"/g)).toHaveLength(1);
    expect(SRC).toContain(':data-coupling-status="couplingStatus"');
    expect(SRC).toContain(':aria-label="couplingSummaryLabel"');
    expect(SRC).toMatch(/t\(["']nav\.couplingDrawerOpen["']\)/);
    expect(SRC).toContain('t("reviewBody.errorCount"');
    expect(SRC).toContain('t("reviewBody.warningCount"');
    expect(SRC).toContain("coupling.errorCount.value");
    expect(SRC).toContain("coupling.warnCount.value");
    expect(SRC).toContain('@click="drawerOpen = true"');
  });

  it("keeps the single coupling trigger reachable below lg without mobile overflow", () => {
    const triggerIndex = SRC.indexOf('data-testid="coupling-summary-button"');
    const triggerStart = SRC.lastIndexOf("<button", triggerIndex);
    const triggerOpenTag = SRC.slice(
      triggerStart,
      SRC.indexOf(">", triggerIndex) + 1,
    );

    expect(triggerOpenTag).toContain("h-7");
    expect(triggerOpenTag).toContain("min-w-7");
    expect(triggerOpenTag).toContain("shrink-0");
    expect(triggerOpenTag).toContain("ms-auto");
    expect(triggerOpenTag).not.toContain("hidden");
    expect(triggerOpenTag).not.toContain("lg:flex");
    expect(SRC).toMatch(
      /data-testid="pipeline-sequence"[\s\S]*?<\/ol>\s*<\/div>\s*<!-- One aggregate integrity surface/,
    );
  });

  it("layers the modal drawer and overlay above the fixed TopNav", () => {
    expect(SRC).toContain("z-50");
    expect(DRAWER_SRC).toContain("z-[70]");
    expect(DRAWER_SRC).toContain("z-[60]");
    expect(DRAWER_SRC).toContain('id="coupling-drawer"');
    expect(DRAWER_SRC).toContain('aria-labelledby="coupling-drawer-title"');
    expect(DRAWER_SRC).toContain("w-full max-w-full");
    expect(DRAWER_SRC).toContain("sm:w-96");
    expect(DRAWER_SRC).toContain("bg-graphite-surface");
    expect(DRAWER_SRC).not.toMatch(/(?:^|\s)bg-surface(?:\s|$)/);
  });
});
