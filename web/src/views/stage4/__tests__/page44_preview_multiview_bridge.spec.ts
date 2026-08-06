// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 8 -- Page 4.4 bridges the existing cinema into PreviewMultiView.

import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const VIEW = resolve(__dirname, "..", "Page44Cinema.vue");

function readView(): string {
  return readFileSync(VIEW, "utf-8");
}

describe("Page 4.4 Cinema -- PreviewMultiView bridge", () => {
  it("imports the orchestrator and cached trajectory source", () => {
    const src = readView();

    expect(src).toMatch(
      /import\s+PreviewMultiView\s+from\s+['"]@\/components\/preview\/PreviewMultiView\.vue['"]/,
    );
    expect(src).toMatch(
      /import\s+\{\s*CachedTrajectorySource\s*\}\s+from\s+['"]@\/lib\/preview\/cachedTrajectorySource['"]/,
    );
  });

  it("adapts sim.telemetry into a cached PreviewMultiView source", () => {
    const src = readView();

    expect(src).toMatch(
      /const\s+cachedPreviewSource\s*=\s*computed\(\(\)\s*=>\s*\{/,
    );
    expect(src).toMatch(/CachedTrajectorySource\.fromDataset\(sim\.telemetry/);
    // GAP-29/30 — the label is no longer a hardcoded "verified run" claim; it
    // is derived from the staleness-aware helper so a stale replay drops the
    // "verified" wording (see stage4ReplayLabel + its unit spec).
    expect(src).toMatch(
      /import\s+\{\s*stage4ReplayLabel\s*\}\s+from\s+['"]@\/lib\/preview\/stage4ReplayLabel['"]/,
    );
    expect(src).toMatch(
      /label:\s+sim\.externalReplaySource[\s\S]*?stage4ReplayLabel\(sim\.runResultIsStale\)/,
    );
    expect(src).toMatch(
      /start_s:\s+cachedPreviewSource\.value\?\.timeRange\.start_s\s+\?\?\s+0/,
    );
    expect(src).toMatch(
      /end_s:\s+cachedPreviewSource\.value\?\.timeRange\.end_s\s+\?\?\s+0/,
    );
  });

  it("wraps the existing cinematic renderer in the orchestrator slot", () => {
    const src = readView();

    expect(src).toMatch(
      /<PreviewMultiView[\s\S]*?:source="cachedPreviewSource"[\s\S]*?:current-time-s="sim\.scrubberT"/,
    );
    expect(src).toMatch(/<PreviewMultiView[\s\S]*?:show-transport="!theater"/);
    expect(src).toMatch(/<PreviewMultiView[\s\S]*?:show-charts-pane="false"/);
    expect(src).toMatch(/<PreviewMultiView[\s\S]*?:show-mini-charts="true"/);
    expect(src).toMatch(
      /<PreviewMultiView[\s\S]*?:mini-charts-collapsible="true"/,
    );
    expect(src).toMatch(
      /<PreviewMultiView[\s\S]*?:mini-charts-collapse-label="t\('cinemaBody\.miniChartsCollapse'\)"/,
    );
    expect(src).toMatch(
      /<PreviewMultiView[\s\S]*?:mini-charts-expand-label="t\('cinemaBody\.miniChartsExpand'\)"/,
    );
    expect(src).toMatch(/<PreviewMultiView[\s\S]*?:mini-charts-height="72"/);
    expect(src).toMatch(/<PreviewMultiView[\s\S]*?chart-set="flight"/);
    expect(src).toMatch(/<PreviewMultiView[\s\S]*?:immersive="theater"/);
    expect(src).toMatch(
      /const\s+cinemaImmersiveHeight\s*=\s*ref\(['"]calc\(100vh - 40px\)['"]\)/,
    );
    expect(src).toMatch(/function updateCinemaImmersiveHeight\(\): void/);
    expect(src).toMatch(/const\s+bottomChromePx\s*=\s*0/);
    expect(src).toMatch(
      /<PreviewMultiView[\s\S]*?:immersive-height="cinemaImmersiveHeight"/,
    );
    expect(src).toMatch(
      /<PreviewMultiView[\s\S]*?@toggle-play="togglePlay"[\s\S]*?@seek="seekPreview"/,
    );
    expect(src).toMatch(/const\s+theater\s*=\s*ref\(true\)/);
    expect(src).toMatch(/<PreviewCinematic[\s\S]*?:toggleable="false"/);
    expect(src).not.toMatch(/@toggle-theater=/);
    expect(src).toMatch(
      /<template #cinematic>[\s\S]*?<PreviewCinematic[\s\S]*?ref="cinematicRef"[\s\S]*?<\/PreviewCinematic>[\s\S]*?<\/template>[\s\S]*?<\/PreviewMultiView>/,
    );
  });

  it("does not keep the old standalone transport bar outside PreviewMultiView", () => {
    const src = readView();
    const afterBridge = src.split("</PreviewMultiView>")[1] ?? "";

    expect(afterBridge).not.toContain("Shared Preview transport bar");
    expect(afterBridge).not.toMatch(
      /<PreviewPlayControls[\s\S]*?:current-time-s="sim\.scrubberT"/,
    );
  });

  it("docks target decision evidence in a reserved row outside charts, HUD, and timeline", () => {
    const src = readView();

    expect(src).toMatch(
      /import\s+TargetAccuracyReadout\s+from\s+["']@\/components\/preview\/TargetAccuracyReadout\.vue["']/,
    );
    expect(src).toMatch(
      /<PreviewMultiView[\s\S]*?:decision-dock-active="simulationTargetAccuracy !== null"/,
    );
    expect(src).toMatch(
      /<template #decisionDock>[\s\S]*?<TargetAccuracyReadout[\s\S]*?variant="dock"[\s\S]*?:view="simulationTargetAccuracy"/,
    );
    expect(src).toMatch(
      /<PreviewMultiView[\s\S]*?:show-map-target-accuracy-readout="false"/,
    );
    expect(src).toMatch(
      /<PreviewCinematicCesium[\s\S]*?:show-target-accuracy-readout="false"/,
    );
  });

  it("opts both Cinema and Map HUD copies into one independent instrument drawer state", () => {
    const src = readView();

    expect(src).toMatch(/const\s+cinemaHudCollapsed\s*=\s*ref\(false\)/);
    expect(src.match(/v-model:collapsed="cinemaHudCollapsed"/g)).toHaveLength(
      2,
    );
    expect(
      src.match(/:collapsible="true"/g)?.length ?? 0,
    ).toBeGreaterThanOrEqual(2);
    expect(src.match(/panel-id="cinema-hud-panel"/g)).toHaveLength(2);
    expect(src.match(/t\('cinemaBody\.hudCollapse'\)/g)).toHaveLength(2);
    expect(src.match(/t\('cinemaBody\.hudExpand'\)/g)).toHaveLength(2);
    expect(src.match(/:show-header-badges="false"/g)).toHaveLength(2);
    expect(src.match(/:transport-safe-area="true"/g)).toHaveLength(2);
  });

  it("defines non-overlapping primary, status, tools, camera, and scene-info zones", () => {
    const src = readView();

    expect(src).toContain('data-testid="cinema-flight-status-zone"');
    expect(src).toContain('data-testid="cinema-secondary-tools-zone"');
    expect(src).toContain('data-testid="cinema-tools-disclosure"');
    expect(src).toContain('data-testid="cinema-camera-zone"');
    expect(src).toContain('<CameraModeToggle v-model="cameraMode" :compact="true" />');
    expect(src).not.toContain('data-testid="cinema-phase-pill"');
  });

  it("keeps External flight first-class and removes the legacy hidden import from Tools", () => {
    const src = readView();

    expect(src).toContain(
      'import ExternalFlightImporter from "@/components/playground/ExternalFlightImporter.vue"',
    );
    expect(src).toMatch(
      /<template #toolbar>[\s\S]*?<ExternalFlightImporter :launch-site="mission\.draft\.launchSite" \/>[\s\S]*?data-testid="cinema-secondary-tools-zone"/,
    );
    expect(src).toContain('data-testid="cinema-external-replay-source"');
    expect(src).toContain('data-testid="cinema-external-visual-disclosure"');
    expect(src).not.toContain('data-testid="cinema-import-run-input"');
    expect(src).not.toContain("function handleImportFile");
  });

  it("keeps the source-backed HUD in 3D and adds a synchronized map copy", () => {
    const src = readView();

    expect(src).toMatch(
      /<template #cinematic>[\s\S]*?<PreviewCinematic[\s\S]*?<SimHud[\s\S]*?:snapshot="hudSnapshot"[\s\S]*?<\/PreviewCinematic>/,
    );
    expect(src).toMatch(
      /<template #sharedOverlay="\{ activeView \}">[\s\S]*?<SimHud[\s\S]*?v-if="activeView === 'map'"/,
    );
    expect(src).toMatch(
      /<SimHud[\s\S]*?:snapshot="hudSnapshot"[\s\S]*?:source="hudSource"[\s\S]*?:source-vehicle-name="hudSourceVehicleName"/,
    );
    expect(src).not.toMatch(
      /v-if="activeView === 'cinematic' \|\| activeView === 'map'"/,
    );
  });
});
