import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

interface CatalogRocket {
  id: string;
  name?: string;
}

interface RuntimeDiagnostic {
  kind: "console" | "pageerror";
  message: string;
}

const catalog = JSON.parse(
  readFileSync(
    new URL("../public/data/rocket_models/index.json", import.meta.url),
    "utf-8",
  ),
) as { rockets: CatalogRocket[] };

if (catalog.rockets.length !== 35) {
  throw new Error(
    `Cesium runtime fleet gate expected 35 catalog vehicles, found ${catalog.rockets.length}`,
  );
}

const SCREENSHOT_IDS = new Set([
  "Qabthah1",
  "agm88_lite",
  "asmp_lite",
  "iskander_lite",
  "javelin_lite",
  "lancet_lite",
  "lrasm_lite",
  "meteor_lite",
  "storm_shadow_lite",
  "tomahawk_lite",
  "x43_lite",
]);

async function login(page: Page): Promise<void> {
  await page.goto("/login", {
    waitUntil: "domcontentloaded",
    timeout: 60_000,
  });
  await page.locator('input[autocomplete="username"]').fill("operator");
  await page.locator('input[autocomplete="current-password"]').fill("operator");
  await page.locator('input[autocomplete="current-password"]').press("Enter");
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10_000 });
}

for (const rocket of catalog.rockets) {
  test(`${rocket.id}: real catalog page reaches a ready Cesium preview without shader failure`, async ({
    page,
  }, testInfo) => {
    test.setTimeout(120_000);
    const diagnostics: RuntimeDiagnostic[] = [];
    page.on("pageerror", (error) => {
      diagnostics.push({ kind: "pageerror", message: error.message });
    });
    page.on("console", (message) => {
      if (message.type() === "error") {
        diagnostics.push({ kind: "console", message: message.text() });
      }
    });

    await login(page);
    await page.goto(`/library/${rocket.id}`, {
      waitUntil: "domcontentloaded",
      timeout: 60_000,
    });
    const discardFresh = page.getByRole("button", {
      name: /Discard.*start fresh/i,
    });
    if (await discardFresh.isVisible().catch(() => false)) {
      await discardFresh.click();
    }
    await expect(page.getByTestId("rocket-product-page")).toBeVisible({
      timeout: 20_000,
    });

    diagnostics.length = 0;
    await page.getByTestId("rocket-product-simulate-catalog").click();
    await expect(page).toHaveURL(/\/stage\/vehicle/, { timeout: 10_000 });

    const preview = page.getByTestId("cesium-vehicle-preview");
    await expect(preview).toHaveAttribute("data-renderer", "cesium");
    await expect(page.getByTestId("cesium-vehicle-preview-state")).toHaveCount(
      0,
      { timeout: 30_000 },
    );
    await expect(page.getByText("Preview unavailable")).toHaveCount(0);
    await page.waitForTimeout(500);

    const shaderErrors = diagnostics.filter((entry) =>
      /shader|v_texCoord|fragment.*compile|dimension mismatch/i.test(
        entry.message,
      ),
    );
    expect(shaderErrors, `${rocket.id} Cesium shader errors`).toEqual([]);

    const pageErrors = diagnostics.filter(
      (entry) => entry.kind === "pageerror",
    );
    await testInfo.attach(`${rocket.id}-runtime-diagnostics`, {
      body: Buffer.from(JSON.stringify(diagnostics, null, 2)),
      contentType: "application/json",
    });
    testInfo.annotations.push({
      type: "page-error-report",
      description: `${pageErrors.length} captured in ${rocket.id}-runtime-diagnostics`,
    });

    if (SCREENSHOT_IDS.has(rocket.id)) {
      const screenshotPath = testInfo.outputPath(
        `${rocket.id}-stage1-cesium.png`,
      );
      await preview.screenshot({ path: screenshotPath });
      await testInfo.attach(`${rocket.id}-stage1-cesium`, {
        path: screenshotPath,
        contentType: "image/png",
      });
    }
  });
}
