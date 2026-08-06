/**
 * E2E — J-R4.5.8 — Cinema Realistic Replay Viewer.
 *
 * J-CINEMA.E2E-REFRESH (2026-07-01) — full rewrite after the Stage 4
 * single-page consolidation + Live/Replay split. The legacy suite
 * asserted against retired UI (the `/stage/simulate/run` button +
 * LiveModeToggle + WASM Live), so every test it carried was theatre
 * against the current shell. The rewrite below tracks the real
 * contracts the cinema page exposes today:
 *
 *   1. `/stage/simulate/cinema` auto-runs `sim.startMockRun()` on mount
 *      (J-CINEMA.RERUN-FIX, 2026-06-17) — no separate "Run simulation"
 *      button exists. We assert the canvas + HUD mount instead of
 *      clicking a retired button.
 *   2. Cinema is **replay-only** (the WASM Live path was retired with
 *      LiveModeToggle). The pre-fix Live/Replay toggle tests were
 *      dropped — the toggle is gone.
 *   3. CameraModeToggle is a 9-mode radiogroup (Follow / Close / Fins /
 *      Director / Flyby / Chase / Ground / Target / Free). Fins is the close,
 *      oblique hinge-station inspection camera.
 *   4. Replay transport lives in PreviewPlayControls (data-testid
 *      `preview-play-toggle` + `preview-time-scrubber`) — the scrub
 *      helper now targets this element.
 *   5. Crash summary panel is unchanged (same testids as before).
 *
 * Why not exhaust the crash flow on every run? The mock telemetry
 * curve ends at altitude ≈ 0 with vz ≈ −260 m/s (up-positive
 * convention). After the adapter's NED sign flip the detector fires
 * during the last few scrubbed frames — we jump the scrubber to the
 * tail so the test runs in ≈ 10 s wall-clock instead of replaying
 * 142 s at 1×.
 */
import { test, expect, type Page } from "@playwright/test";

const DEV_USER = "operator";
const DEV_PASS = "operator";
const STAGE_CINEMA = "/stage/simulate/cinema";

async function login(page: Page) {
  await page.goto("/login");
  await page.locator('input[autocomplete="username"]').fill(DEV_USER);
  await page.locator('input[autocomplete="current-password"]').fill(DEV_PASS);
  await page.locator('input[autocomplete="current-password"]').press("Enter");
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10_000 });
}

/**
 * Drive the scrubber to its tail so the crash detector fires against
 * the final telemetry frame (mock curve ends at altitude ≈ 0 with a
 * downward vz). Targeted at PreviewPlayControls' `preview-time-scrubber`
 * input — the legacy version relied on a generic `input[type="range"]`
 * selector that also caught the speed-control slider.
 */
async function scrubToTail(page: Page) {
  const scrubber = page.getByTestId("preview-time-scrubber");
  await scrubber.waitFor({ state: "visible", timeout: 8_000 });
  await scrubber.evaluate((el) => {
    const input = el as HTMLInputElement;
    input.value = (Number(input.max) - 0.5).toString();
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

// ---------------------------------------------------------------------------

test.describe("J-R4.5 · Cinema realistic replay viewer", () => {
  test("Cinema mounts canvas + HUD + camera toggle after auto-run", async ({
    page,
  }) => {
    await login(page);
    // Direct navigation to the cinema page. The auto-run watcher
    // (Page44Cinema.vue:757) fires `sim.startMockRun()` on mount —
    // there is no separate "Run simulation" button anywhere in the
    // current wizard.
    await page.goto(STAGE_CINEMA);

    // Stage 4 is a single Cinema surface now. A one-item left wizard
    // rail is redundant chrome and should not occupy a column.
    await expect(page.getByText("Wizard pages")).toHaveCount(0);
    await expect(
      page.getByRole("complementary", { name: /Simulate wizard nav/i }),
    ).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: /Continue.*Done/i }),
    ).toHaveCount(0);

    // Canvas (PreviewCinematic) must render before any HUD assertion.
    await expect(
      page.getByTestId("preview-cinematic-canvas").first(),
    ).toBeVisible({ timeout: 10_000 });
    const viewport = await page.evaluate(() => ({
      width: window.innerWidth,
      height: window.innerHeight,
    }));
    const multiviewBox = await page
      .getByTestId("preview-multiview")
      .boundingBox();
    expect(multiviewBox).not.toBeNull();
    expect(multiviewBox!.x).toBeLessThanOrEqual(4);
    expect(multiviewBox!.width).toBeGreaterThanOrEqual(viewport.width - 8);
    expect(multiviewBox!.x + multiviewBox!.width).toBeGreaterThanOrEqual(
      viewport.width - 4,
    );

    // The old Stage 4 layout rail duplicated the same run KPIs/reports around
    // Cinema. Cinema now keeps only a compact status rail; details live in
    // Verify and the time-synced values live in the HUD.
    await expect(page.getByText("Run reports")).toHaveCount(0);
    await expect(
      page.locator('[data-section="cinema-summary-rail"] [data-kpi]'),
    ).toHaveCount(0);

    // The SimHud carries the LIVE/REPLAY badge. Cinema is replay-only
    // post J-CINEMA.E2E-REFRESH, so the badge must settle on REPLAY
    // once the first mock tick arrives.
    await expect(page.getByTestId("sim-hud-mode-badge")).toHaveText(/replay/i, {
      timeout: 10_000,
    });

    // Cinema is always in the enlarged in-display mode. It fills the
    // foreground display surface without leaving it, and there is no
    // maximize/minimize choice to fight the layout.
    const foreground = page.getByTestId("preview-foreground");
    const cinematic = page.getByTestId("preview-cinematic");
    await expect(cinematic).toHaveAttribute("data-theater", "true");
    await expect(page.getByTestId("preview-time-scrubber")).toHaveCount(1);
    await expect(page.getByTestId("preview-transport-shell")).toHaveCount(0);
    await expect(foreground).toHaveAttribute("data-immersive", "true");
    await expect(page.locator('[data-action="toggle-theater"]')).toHaveCount(0);
    const foregroundBox = await foreground.boundingBox();
    const cinematicBox = await cinematic.boundingBox();
    expect(foregroundBox).not.toBeNull();
    expect(cinematicBox).not.toBeNull();
    expect(foregroundBox!.x).toBeLessThanOrEqual(4);
    expect(foregroundBox!.x + foregroundBox!.width).toBeGreaterThanOrEqual(
      viewport.width - 4,
    );
    expect(foregroundBox!.y + foregroundBox!.height).toBeGreaterThanOrEqual(
      viewport.height - 2,
    );
    expect(cinematicBox!.x).toBeGreaterThanOrEqual(foregroundBox!.x - 1);
    expect(cinematicBox!.y).toBeGreaterThanOrEqual(foregroundBox!.y - 1);
    expect(cinematicBox!.width).toBeGreaterThanOrEqual(
      foregroundBox!.width - 2,
    );
    expect(cinematicBox!.height).toBeGreaterThanOrEqual(
      foregroundBox!.height - 2,
    );
    expect(cinematicBox!.x + cinematicBox!.width).toBeLessThanOrEqual(
      foregroundBox!.x + foregroundBox!.width + 1,
    );
    expect(cinematicBox!.y + cinematicBox!.height).toBeLessThanOrEqual(
      foregroundBox!.y + foregroundBox!.height + 1,
    );
    const scrollBeforeWheel = await page.evaluate(() => window.scrollY);
    await page.mouse.wheel(0, 1200);
    const scrollAfterWheel = await page.evaluate(() => window.scrollY);
    expect(scrollAfterWheel).toBe(scrollBeforeWheel);

    // CameraModeToggle exposes a 9-mode radiogroup, including the dedicated
    // hinge-station view used to inspect logged control-surface motion.
    const radiogroup = page.getByRole("radiogroup").first();
    await expect(radiogroup).toBeVisible({ timeout: 8_000 });
    await expect(
      radiogroup.getByRole("radio", { name: /^close$/i }),
    ).toBeVisible();
    await expect(
      radiogroup.getByRole("radio", { name: /^fins$/i }),
    ).toBeVisible();
    await expect(
      radiogroup.getByRole("radio", { name: /^director$/i }),
    ).toBeVisible();
    await expect(
      radiogroup.getByRole("radio", { name: /^flyby$/i }),
    ).toBeVisible();
    await expect(
      radiogroup.getByRole("radio", { name: /^chase$/i }),
    ).toBeVisible();
    await expect(
      radiogroup.getByRole("radio", { name: /^target$/i }),
    ).toBeVisible();
    await expect(
      radiogroup.getByRole("radio", { name: /^follow$/i }),
    ).toBeVisible();
  });

  test("CameraModeToggle cycles through all nine modes", async ({ page }) => {
    await login(page);
    await page.goto(STAGE_CINEMA);
    await expect(
      page.getByTestId("preview-cinematic-canvas").first(),
    ).toBeVisible({ timeout: 10_000 });

    const group = page.getByRole("radiogroup").first();
    await expect(group).toBeVisible({ timeout: 8_000 });

    for (const label of [
      "Close",
      "Fins",
      "Director",
      "Flyby",
      "Chase",
      "Ground",
      "Target",
      "Free",
      "Follow",
    ]) {
      const btn = group.getByRole("radio", {
        name: new RegExp(`^${label}$`, "i"),
      });
      await btn.click();
      await expect(btn).toHaveAttribute("aria-checked", "true");
    }
  });

  test("PreviewPlayControls scrubber reaches terminal impact", async ({
    page,
  }) => {
    await login(page);
    await page.goto(STAGE_CINEMA);
    await expect(
      page.getByTestId("preview-cinematic-canvas").first(),
    ).toBeVisible({ timeout: 10_000 });

    await scrubToTail(page);

    // Summary panel must mount within a few frames of the scrub.
    await expect(page.getByTestId("crash-summary-panel")).toBeVisible({
      timeout: 12_000,
    });

    // Confirm the apogee + impact readouts rendered values (non-empty,
    // not "—").
    const apogee = await page.getByTestId("crash-stat-apogee").innerText();
    expect(apogee).not.toBe("—");
    const impact = await page.getByTestId("crash-stat-impact").innerText();
    expect(impact).toMatch(/\d+\s*m\/s/i);
  });

  test("Save flight button dismisses the crash panel", async ({ page }) => {
    await login(page);
    await page.goto(STAGE_CINEMA);
    await expect(
      page.getByTestId("preview-cinematic-canvas").first(),
    ).toBeVisible({ timeout: 10_000 });

    await scrubToTail(page);
    await expect(page.getByTestId("crash-summary-panel")).toBeVisible({
      timeout: 12_000,
    });

    // Click "Save flight" — the panel should disappear.
    await page.getByTestId("crash-save-btn").click();
    await expect(page.getByTestId("crash-summary-panel")).not.toBeVisible();
  });
});
