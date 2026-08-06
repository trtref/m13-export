/**
 * Real browser regression for the launcher lost at the Three.js → Cesium
 * renderer boundary. The default Cinema world is Cesium; a source-only test
 * cannot prove the generated blob survived the live GLB probe and became a
 * Cesium model entity.
 */
import { expect, test, type Locator } from "@playwright/test";

const DEV_USER = "operator";
const DEV_PASS = "operator";

async function expectNoOverlap(
  first: Locator,
  second: Locator,
): Promise<void> {
  const a = await first.boundingBox();
  const b = await second.boundingBox();
  expect(a).not.toBeNull();
  expect(b).not.toBeNull();
  if (!a || !b) return;
  const overlaps =
    a.x < b.x + b.width &&
    a.x + a.width > b.x &&
    a.y < b.y + b.height &&
    a.y + a.height > b.y;
  expect(overlaps).toBe(false);
}

test("Cinema loads the selected physical launcher into the Cesium world", async ({
  page,
  request,
}) => {
  const login = await request.post("http://127.0.0.1:8000/api/auth/login", {
    data: { username: DEV_USER, password: DEV_PASS },
  });
  expect(login.ok()).toBe(true);
  const token = ((await login.json()) as { token: string }).token;

  // Reproduce the real failure: the mutable mission draft says free-body,
  // while the completed run snapshot says tube. Cinema must follow the exact
  // replay identity echoed by the server, not the stale wizard state.
  await page.route("**/api/runs", async (route) => {
    if (route.request().method() !== "POST") {
      await route.continue();
      return;
    }
    const payload = route.request().postDataJSON() as Record<string, unknown>;
    const launchMode = (payload.launch_mode ?? {}) as Record<string, unknown>;
    const response = await route.fetch({
      postData: JSON.stringify({
        ...payload,
        launch_mode: {
          ...launchMode,
          launcher_type: "tube",
          launcher_config: { tube_length_m: 8.25 },
        },
      }),
    });
    await route.fulfill({ response });
  });

  await page.addInitScript((authToken) => {
    localStorage.setItem("jihad.auth.token.v1", authToken);
    localStorage.removeItem("jihad.simulationScenario.serverId.v1");
    localStorage.removeItem("jihad.vehicle.serverId.v1");
    localStorage.removeItem("jihad.sim.draft.v1");
    const approved = {
      status: "approved",
      contentHash: "cinema-launcher-regression",
      signedPayloadHash: "cinema-launcher-regression",
      upstreamHashes: {},
      approvedAt: "2026-07-13T00:00:00Z",
      approvedBy: "playwright",
      signature: "test-only",
      invalidationReason: null,
    };
    localStorage.setItem(
      "jihad.deps.v1",
      JSON.stringify({ vehicle: approved, mission: approved, gnc: approved }),
    );
    localStorage.setItem(
      "jihad.simulationScenario.draft.v1",
      JSON.stringify({
        missionType: "ballistic",
        launchSite: {
          country: "YE",
          siteName: "Cinema launcher regression",
          lat_deg: 15.3694,
          lon_deg: 44.191,
          alt_m: 2250,
        },
        launchMode: {
          mode: "ground",
          carrier_altitude_m: 6000,
          carrier_speed_mps: 250,
          carrier_heading_deg: 0,
          carrier_pitch_deg: 0,
          carrier_bank_deg: 0,
          release_pitch_offset_deg: 0,
          release_heading_offset_deg: 0,
          release_separation_mps: 0,
          drop_delay_s: 0,
          deck_altitude_m: 20,
          vessel_heading_deg: 0,
          vessel_speed_mps: 0,
          vessel_pitch_deg: 0,
          vessel_roll_deg: 0,
          canister_eject_velocity_mps: 30,
          launcher_elevation_deg: 90,
          launcher_azimuth_deg: 0,
          launcher_type: "free_body",
        },
      }),
    );
  }, token);

  await page.goto("/stage/simulate/cinema");

  const cesium = page.getByTestId("preview-cinematic-cesium");
  await expect(cesium).toBeVisible({ timeout: 20_000 });
  await expect(cesium).toHaveAttribute(
    "data-launcher-representation",
    "authored-model",
    { timeout: 20_000 },
  );
  await expect(cesium.locator("canvas").first()).toBeVisible();

  const terrainUnavailable = page.getByTestId("cinema-terrain-unavailable");
  if (await terrainUnavailable.isVisible()) {
    await expect(terrainUnavailable).not.toHaveText(/^\s*$/u);
  }

  await page.setViewportSize({ width: 1280, height: 768 });
  await expectNoOverlap(
    page.locator("#cinema-hud-panel"),
    page.getByTestId("preview-inframe-transport-shell"),
  );

  await page.setViewportSize({ width: 820, height: 360 });
  await expectNoOverlap(
    page.getByTestId("preview-view-switcher"),
    page.getByTestId("cinema-flight-status-zone"),
  );
  await expectNoOverlap(
    page.getByTestId("cinema-flight-status-zone"),
    page.getByTestId("preview-cinematic-cesium-scene-info-toggle"),
  );
  await expectNoOverlap(
    page.getByTestId("cinema-secondary-tools-zone"),
    page.getByTestId("cinema-camera-zone"),
  );
  await expectNoOverlap(
    page.getByTestId("cinema-camera-zone"),
    page.getByTestId("preview-mini-charts-shell"),
  );

  const chartCollapse = page.getByTestId("preview-mini-charts-collapse");
  await chartCollapse.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("preview-mini-charts-restore")).toBeVisible();
  const hudCollapse = page.getByTestId("cinema-hud-toggle");
  await hudCollapse.focus();
  await page.keyboard.press("Space");
  await expect(page.getByTestId("cinema-hud-shell")).toHaveAttribute(
    "data-collapsed",
    "true",
  );
  await expect(page.getByTestId("preview-mini-charts-restore")).toBeVisible();

  // A legacy saved response with no geodetic_lla must anchor to the mission
  // launch site instead of jumping to the mapper's historical default origin.
  await page.setViewportSize({ width: 1280, height: 768 });
  await page.getByTestId("cinema-external-flight-action").click();
  await page
    .getByTestId("external-flight-run-response-input")
    .setInputFiles({
      name: "external-no-geodetic.json",
      mimeType: "application/json",
      buffer: Buffer.from(
        JSON.stringify({
          preset: "external-e2e",
          duration: 1,
          steps: 2,
          final_time: 1,
          max_altitude: 100,
          flight_phase_final: 2,
          warnings: [],
          history: [
            {
              t: 0,
              pos_ned: [0, 0, 0],
              vel_ned: [0, 0, 0],
              quat: [1, 0, 0, 0],
              altitude: 0,
              dynamic_pressure: 0,
              thrust: 20,
              flight_phase: 0,
            },
            {
              t: 1,
              pos_ned: [1000, 500, -100],
              vel_ned: [10, 5, -5],
              quat: [1, 0, 0, 0],
              altitude: 100,
              dynamic_pressure: 12,
              thrust: 0,
              flight_phase: 2,
            },
          ],
        }),
      ),
    });
  await expect(page.getByTestId("external-flight-visual-step")).toBeVisible();
  await page.getByTestId("external-flight-visual-current").check();
  await page.getByTestId("external-flight-view").click({ noWaitAfter: true });
  await expect(page.getByTestId("external-flight-dialog")).toBeHidden();
  await expect(page.getByTestId("cinema-external-replay-source")).toHaveAttribute(
    "data-geodetic-origin",
    "mission-rebased",
  );
  await expect(
    page.getByTestId("cinema-external-origin-provenance"),
  ).not.toHaveText(/^\s*$/u);
  await expect(
    page.getByTestId("cinema-external-visual-disclosure"),
  ).toContainText(/Display model|نموذج العرض/u);
  await expect(page.getByTestId("preview-cinematic-cesium")).toHaveAttribute(
    "data-vehicle-representation",
    "authored-model",
  );
});
