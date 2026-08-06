import { expect, test, type Page, type TestInfo } from "@playwright/test";

const DRAFT_KEY = "jihad.vehicle.draft.v4";

async function seedCompleteAuthoredDraft(page: Page): Promise<void> {
  await page.addInitScript(
    ({ key, recordedAt }) => {
      localStorage.setItem(
        key,
        JSON.stringify({
          name: "CesiumPreviewFixture",
          family: "anti_tank_atgm",
          source: "new",
          cloneSource: null,
          physicsLineage: {
            kind: "scratch",
            representativeId: null,
            recordedAt,
          },
          missionClass: "single-stage",
          frame: {
            length_m: 1.094,
            diameter_m: 0.13,
            finenessRatio: 8.415,
            wallThicknessMm: 2,
          },
          stages: [
            {
              index: 1,
              name: "Booster",
              finConfig: "X",
              finCount: 4,
              finLocation: "both",
              canardGeom: {
                root_chord_m: 0.12,
                tip_chord_m: 0.08,
                span_m: 0.11,
                sweep_deg: 12,
                thickness_m: 0.004,
                position_from_tail_m: 0.72,
              },
              propulsion: {
                name: "Booster",
                kind: "solid",
                dry_mass_kg: 11.11,
                propellant_mass_kg: 1.63,
                solid: {
                  nominal_thrust_N: 825,
                  isp_s: 230,
                  burn_time_s: 4.5,
                },
              },
              role: null,
              separationMode: null,
              massProperties: null,
              aerodynamics: null,
              thermal: null,
            },
          ],
          components: null,
          pyrotechnics: null,
          seekerConfig: null,
          payloadMassKg: null,
          massProperties: {
            wet: {
              mass_kg: 12.74,
              cg_x_m: 0.572,
              inertia_kgm2: [0.0389, 1.1651, 1.166],
            },
            dry: {
              mass_kg: 11.11,
              cg_x_m: 0.5684,
              inertia_kgm2: [0.0356, 1.0789, 1.0779],
            },
          },
          cgAuthored: true,
          aerodynamics: {
            preset: "tactical-tail",
            csvFilename: null,
            csvGrid: null,
            aeroTableOverrides: null,
            caMultiplier: 1,
            enableHighMachCorrections: false,
            highMachConeHalfAngleDeg: 12,
            stabilizationMode: "fin",
            initialSpinRateRadS: 0,
            spinBodyDiameterM: 0.13,
            spinMagnusCoefficient: 0.3,
            spinRollingDampingCoefficient: -0.001,
          },
          thermal: {
            enableAblation: false,
            ablationMaterial: "carbon-carbon",
            tpsThicknessMm: 5,
            noseRadiusM: 0.05,
          },
          visitedPages: [
            "entry",
            "mission-class",
            "frame",
            "stages",
            "mass",
            "aerodynamics",
            "thermal",
          ],
          createdAt: recordedAt,
          lastEditedAt: recordedAt,
        }),
      );
    },
    { key: DRAFT_KEY, recordedAt: "2026-07-12T12:00:00.000Z" },
  );
}

async function login(page: Page): Promise<void> {
  await page.goto("/login");
  await page.locator('input[autocomplete="username"]').fill("operator");
  await page.locator('input[autocomplete="current-password"]').fill("operator");
  await page.locator('input[autocomplete="current-password"]').press("Enter");
  await page.waitForURL((url) => !url.pathname.includes("/login"));
}

function intersects(
  a: { x: number; y: number; width: number; height: number },
  b: { x: number; y: number; width: number; height: number },
): boolean {
  const overlapWidth =
    Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);
  const overlapHeight =
    Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
  // Adjacent instrument cells intentionally share a one-device-pixel border;
  // only a positive interior overlap is a collision.
  return overlapWidth > 1 && overlapHeight > 1;
}

async function assertPopulatedPreview(
  page: Page,
  testInfo: TestInfo,
  viewportName: string,
): Promise<void> {
  const preview = page.getByTestId("cesium-vehicle-preview");
  await expect(preview).toHaveAttribute("data-renderer", "cesium");
  await expect(page.getByTestId("cesium-cp-cg-overlay")).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByTestId("constraint-badge-overlay")).toBeVisible();

  const previewBox = await preview.boundingBox();
  expect(previewBox).not.toBeNull();
  const ids = [
    "cesium-cg-value",
    "cesium-cg-label",
    "cesium-sm-value",
    "cesium-sm-label",
    "cesium-cp-value",
    "cesium-cp-label",
  ];
  const boxes = [];
  for (const id of ids) {
    const locator = page.getByTestId(id);
    await expect(locator).toBeVisible();
    const box = await locator.boundingBox();
    expect(box).not.toBeNull();
    if (!box || !previewBox) continue;
    expect(box.x).toBeGreaterThanOrEqual(previewBox.x - 1);
    expect(box.x + box.width).toBeLessThanOrEqual(
      previewBox.x + previewBox.width + 1,
    );
    boxes.push(box);
  }
  for (let first = 0; first < boxes.length; first += 1) {
    for (let second = first + 1; second < boxes.length; second += 1) {
      expect(
        intersects(boxes[first]!, boxes[second]!),
        `${viewportName}: ${ids[first]} collides with ${ids[second]}`,
      ).toBe(false);
    }
  }

  const screenshotPath = testInfo.outputPath(
    `vehicle-cesium-${viewportName}.png`,
  );
  await preview.screenshot({ path: screenshotPath });
  await testInfo.attach(`vehicle-cesium-${viewportName}`, {
    path: screenshotPath,
    contentType: "image/png",
  });
}

test.describe("Stage 1 Cesium authored preview — populated visual fixture", () => {
  test("desktop and 375 px callouts remain readable and unobscured", async ({
    page,
  }, testInfo) => {
    await seedCompleteAuthoredDraft(page);
    await login(page);
    await page.goto("/stage/vehicle/frame");

    await page.setViewportSize({ width: 1440, height: 1000 });
    await assertPopulatedPreview(page, testInfo, "desktop");

    await page.setViewportSize({ width: 375, height: 812 });
    await assertPopulatedPreview(page, testInfo, "mobile-375");
  });
});
