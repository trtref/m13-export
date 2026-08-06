// SPDX-License-Identifier: Apache-2.0
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const here = dirname(fileURLToPath(import.meta.url));
const pageSrc = readFileSync(resolve(here, "../Page44Cinema.vue"), "utf-8");
const dockSrc = readFileSync(
  resolve(here, "../../../components/wizard/CinemaProgressionDock.vue"),
  "utf-8",
);

describe("Page44Cinema — Stage 4 progression", () => {
  it("mounts the progression dock unconditionally before the replay banners and canvas", () => {
    expect(pageSrc).toContain(
      'import CinemaProgressionDock from "@/components/wizard/CinemaProgressionDock.vue"',
    );
    const dockIndex = pageSrc.indexOf("<CinemaProgressionDock />");
    const firstBannerIndex = pageSrc.indexOf("<VisualPhysicsDecouplingBanner");
    const dataBranchIndex = pageSrc.indexOf('<template v-else>');

    expect(dockIndex).toBeGreaterThan(-1);
    expect(dockIndex).toBeLessThan(firstBannerIndex);
    expect(dockIndex).toBeLessThan(dataBranchIndex);
  });

  it("restores the canonical simulate approval and guarded Verify hand-off", () => {
    expect(dockSrc).toMatch(
      /<ApprovalGate[\s\S]{0,260}stage-id="simulate"[\s\S]{0,260}:validator="validateCurrentRun"[\s\S]{0,160}:auto-advance="false"/,
    );
    expect(dockSrc).toContain('deps.isAccessible("verify")');
    expect(dockSrc).toContain("if (!canProceed.value) return;");
    expect(dockSrc).toContain("name: STAGE_BY_ID.verify.routeName");
    expect(dockSrc).toContain('data-testid="cinema-progression-next"');
  });
});
