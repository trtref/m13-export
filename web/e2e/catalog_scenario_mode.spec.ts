/**
 * E2E — Catalog scenario mode journey (J-CAT-SCEN.11).
 *
 * Pins the operator-facing slice of the catalog scenario plan:
 *
 *   /library → AGM-88 Simulate catalog data
 *     → backend creates locked catalog-reference scenario
 *     → wizard renders the server-stamped lock + catalog gaps
 *     → Save-as-scenario is hidden while reference-locked
 *     → Customize calls the backend again with mode=customize
 *     → wizard renders editable catalog-customized mode.
 *
 * The backend replay/run payload fidelity is pinned in
 * `py_glue/tests/test_scenarios_catalog_mode.py::
 * test_catalog_library_to_saved_scenario_run_journey_preserves_catalog_files`.
 *
 * Requires the dev stack running externally, per playwright.config.ts:
 * Vite on :5173 and FastAPI on :8000.
 *
 * @req SR-DSN-SCENARIO-PERSIST-006 Rule #1 Rule #5 Rule #16
 */
import { expect, type Page, test } from "@playwright/test";

const DEV_USER = "operator";
const DEV_PASS = "operator";
const ROCKET_ID = "agm88_lite";
const API_BASE = process.env.PLAYWRIGHT_API_BASE_URL ?? "http://127.0.0.1:8000";

async function login(page: Page, request: Page["request"]): Promise<void> {
  const tokRes = await request.post(`${API_BASE}/api/auth/login`, {
    data: { username: DEV_USER, password: DEV_PASS },
  });
  expect(tokRes.ok()).toBe(true);
  const tok = ((await tokRes.json()) as { token: string }).token;
  await page.addInitScript((token: string) => {
    localStorage.setItem("jihad.auth.token.v1", token);
  }, tok);
}

test.describe("Catalog scenario mode — J-CAT-SCEN.11", () => {
  test("Library simulate shows locked gaps; Customize opens editable catalog scenario", async ({
    page,
    request,
  }) => {
    await login(page, request);

    await page.goto("/library");
    const simulate = page.locator(
      `[data-testid="library-grid-simulate-catalog-${ROCKET_ID}"]`,
    );
    await expect(simulate).toBeVisible({ timeout: 20_000 });

    const referenceResponse = page.waitForResponse(
      (r) =>
        r.url().includes(`/api/scenarios/from-catalog/${ROCKET_ID}`) &&
        r.request().method() === "POST",
      { timeout: 15_000 },
    );
    await simulate.click();
    const reference = await referenceResponse;
    expect(reference.status()).toBe(201);
    const referenceBody = (await reference.json()) as {
      kind: string;
      locked: boolean;
      catalogCompleteness: { ok: boolean; gaps: string[] };
    };
    expect(referenceBody.kind).toBe("catalog-reference");
    expect(referenceBody.locked).toBe(true);
    expect(referenceBody.catalogCompleteness.ok).toBe(false);
    expect(referenceBody.catalogCompleteness.gaps).toContain(
      "recommended_gnc.status is partial",
    );

    await expect(page).toHaveURL(/\/stage\/vehicle\/entry/, {
      timeout: 15_000,
    });
    await expect(
      page.locator('[data-testid="wizard-scenario-mode-kind"]'),
    ).toContainText("Catalog reference");
    await expect(
      page.locator('[data-testid="wizard-scenario-mode-rocket"]'),
    ).toContainText(ROCKET_ID);
    await expect(
      page.locator('[data-testid="wizard-scenario-mode-locked"]'),
    ).toBeVisible();
    await expect(
      page.locator('[data-testid="wizard-scenario-mode-gap-list"]'),
    ).toContainText("recommended_gnc.status is partial");
    await expect(
      page.locator('[data-testid="wizard-save-scenario-button"]'),
    ).toHaveCount(0);

    const customizeResponse = page.waitForResponse(
      (r) =>
        r.url().includes(`/api/scenarios/from-catalog/${ROCKET_ID}`) &&
        r.request().method() === "POST",
      { timeout: 15_000 },
    );
    await page
      .locator('[data-testid="wizard-customize-scenario-button"]')
      .click();
    const customized = await customizeResponse;
    expect(customized.status()).toBe(201);
    const customizedBody = (await customized.json()) as {
      kind: string;
      locked: boolean;
    };
    expect(customizedBody.kind).toBe("catalog-customized");
    expect(customizedBody.locked).toBe(false);
    await expect(
      page.locator('[data-testid="wizard-scenario-mode-kind"]'),
    ).toContainText("Catalog customized");
    await expect(
      page.locator('[data-testid="wizard-save-scenario-button"]'),
    ).toBeVisible({ timeout: 10_000 });
  });
});
