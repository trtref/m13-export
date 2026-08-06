import { expect, test } from "@playwright/test";

test("Qabthah1 catalog → Stage-1 Cesium compiles textured materials without shader errors", async ({
  page,
}, testInfo) => {
  const runtimeErrors: string[] = [];
  page.on("pageerror", (error) => runtimeErrors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") runtimeErrors.push(message.text());
  });

  await page.goto("/login");
  await page.locator('input[autocomplete="username"]').fill("operator");
  await page.locator('input[autocomplete="current-password"]').fill("operator");
  await page.locator('input[autocomplete="current-password"]').press("Enter");
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10_000 });

  await page.goto("/library/Qabthah1");
  const discardFresh = page.getByRole("button", {
    name: /Discard.*start fresh/i,
  });
  if (await discardFresh.isVisible().catch(() => false)) {
    await discardFresh.click();
  }
  await expect(page.getByTestId("rocket-product-page")).toBeVisible({
    timeout: 20_000,
  });
  await page.getByTestId("rocket-product-simulate-catalog").click();
  await expect(page).toHaveURL(/\/stage\/vehicle/, { timeout: 10_000 });

  const preview = page.getByTestId("cesium-vehicle-preview");
  await expect(preview).toHaveAttribute("data-renderer", "cesium");
  await expect(
    page.getByTestId("cesium-vehicle-canvas").locator("canvas"),
  ).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("cesium-vehicle-preview-state")).toHaveCount(
    0,
    { timeout: 30_000 },
  );
  await expect(page.getByText("Preview unavailable")).toHaveCount(0);
  await page.waitForTimeout(1_500);

  const shaderErrors = runtimeErrors.filter((message) =>
    /shader|v_texCoord|fragment.*compile|dimension mismatch/i.test(message),
  );
  expect(shaderErrors).toEqual([]);

  const screenshotPath = testInfo.outputPath("qabthah1-stage1-cesium.png");
  await preview.screenshot({ path: screenshotPath });
  await testInfo.attach("qabthah1-stage1-cesium", {
    path: screenshotPath,
    contentType: "image/png",
  });
});
