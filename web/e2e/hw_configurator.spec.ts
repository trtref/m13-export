/**
 * HardwareConfigurationV2 workspace smoke coverage.
 *
 * The durable authoring journey itself is covered by API/store integration
 * tests because creation requires signed vehicle, mission, and GNC fixtures.
 * These browser checks guard the operator-visible cutover: one route, one
 * workspace, explicit creation, and no request to the retired `/api/hw`
 * authoring surface.
 */
import { expect, test } from "@playwright/test";

test.describe("Hardware Configurator V2", () => {
  test("mounts the one Stage-6 dossier without auto-creating a record", async ({
    page,
  }) => {
    await page.goto("/stage/hardware/configurator");
    const workspace = page.getByTestId("hardware-configurator-v2");
    await expect(workspace).toBeVisible();
    await expect(page.getByTestId("configuration-selector")).toHaveValue("");
    await expect(page.getByTestId("topology-unenergized")).toBeVisible();
    await expect(
      page.getByRole("button", { name: /create configuration/i }),
    ).toBeDisabled();
  });

  test("canonical URL selects intent modes inside the same component", async ({
    page,
  }) => {
    await page.goto(
      "/stage/hardware/configurator?configuration_id=hwcfg-42&mode=assemble",
    );
    await expect(page.getByTestId("hardware-configurator-v2")).toBeVisible();
    await expect(
      page.getByRole("button", { name: /assemble/i }),
    ).toHaveAttribute("aria-current", "page");
  });

  test("never calls the retired /api/hw authoring client", async ({ page }) => {
    const legacyRequests: string[] = [];
    page.on("request", (request) => {
      if (/\/api\/hw(?:\/|$)/.test(new URL(request.url()).pathname)) {
        legacyRequests.push(request.url());
      }
    });

    await page.goto("/stage/hardware/configurator?mode=firmware");
    await expect(page.getByTestId("hardware-configurator-v2")).toBeVisible();
    await expect(
      page.getByRole("button", { name: /firmware/i }),
    ).toHaveAttribute("aria-current", "page");
    expect(legacyRequests).toEqual([]);
  });
});
