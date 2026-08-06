/**
 * E2E — Phase 0B command-history containment.
 *
 * The operator route is intentionally read-only: it may display durable
 * command-verifier history, but it must not restore command authoring or any
 * forward/failure transition control from the retired interactive UI.
 *
 * @req SR-CMD-007 SR-CMD-E2E-001
 */
import { test, expect, type Page, type Request } from "@playwright/test";

const DEV_USER = "operator";
const DEV_PASS = "operator";

const COMMAND_ROUTE = "/gcs/commands";

async function login(page: Page): Promise<void> {
  await page.goto("/login");
  await page.locator('input[autocomplete="username"]').fill(DEV_USER);
  await page.locator('input[autocomplete="current-password"]').fill(DEV_PASS);
  await page.locator('input[autocomplete="current-password"]').press("Enter");
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10_000 });
}

function isCommandRequest(request: Request): boolean {
  return new URL(request.url()).pathname.startsWith("/api/commands");
}

test.describe("Command history — Phase 0B containment", () => {
  test("shows durable history without restoring command authority", async ({
    page,
  }) => {
    await login(page);

    const commandMethods: string[] = [];
    page.on("request", (request) => {
      if (isCommandRequest(request)) commandMethods.push(request.method());
    });

    const initialHistoryResponse = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/api/commands" &&
        response.request().method() === "GET",
    );

    await page.goto(COMMAND_ROUTE);
    const response = await initialHistoryResponse;
    expect(response.ok()).toBe(true);

    const payload = (await response.json()) as { commands: unknown[] };
    expect(Array.isArray(payload.commands)).toBe(true);

    await expect(
      page.locator('[data-test="command-history-view"]'),
    ).toBeVisible();
    await expect(
      page.locator('[data-test="command-containment"]'),
    ).toBeVisible();
    await expect(page.locator('[data-test="containment-reason"]')).toHaveText(
      "flight_execution_v2_contained",
    );
    await expect(
      page.locator('[data-test="command-history-record"]'),
    ).toHaveCount(payload.commands.length);

    await expect(page.locator('[data-test="commands-tracker"]')).toHaveCount(0);
    await expect(page.locator('[data-test="cmd-load-form"]')).toHaveCount(0);
    await expect(page.locator("form")).toHaveCount(0);
    await expect(page.locator("select")).toHaveCount(0);
    await expect(page.locator("textarea")).toHaveCount(0);

    const refreshResponse = page.waitForResponse(
      (candidate) =>
        new URL(candidate.url()).pathname === "/api/commands" &&
        candidate.request().method() === "GET",
    );
    await page.locator('[data-test="command-history-refresh"]').click();
    expect((await refreshResponse).ok()).toBe(true);

    expect(commandMethods.length).toBeGreaterThanOrEqual(2);
    expect(new Set(commandMethods)).toEqual(new Set(["GET"]));
  });
});
