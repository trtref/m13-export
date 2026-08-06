/**
 * TEMP repro (delete after diagnosis) — fork a catalog reference, sign it,
 * go to mission, then return to the vehicle. Dumps the state + screenshots
 * so we can see exactly what the operator sees.
 */
import {
  expect,
  type APIRequestContext,
  type Page,
  test,
} from "@playwright/test";

const DEV_USER = "operator";
const DEV_PASS = process.env.PLAYWRIGHT_DEV_PASS ?? "operator";
const ROCKET_ID = process.env.PLAYWRIGHT_ROCKET_ID ?? "Qabthah1";
const API_BASE = process.env.PLAYWRIGHT_API_BASE_URL ?? "http://127.0.0.1:8000";
const SHOT = process.env.PLAYWRIGHT_JOURNEY_SHOT_PREFIX ?? "/tmp/repro";
const RUN_FULL_RAJ_JOURNEY = process.env.PLAYWRIGHT_RAJ_FULL_JOURNEY === "1";
const RESUME_SCENARIO_ID = process.env.PLAYWRIGHT_RESUME_SCENARIO_ID ?? "";
const RESUME_VEHICLE_ID = process.env.PLAYWRIGHT_RESUME_VEHICLE_ID ?? "";
const RESUME_MISSION_ID = process.env.PLAYWRIGHT_RESUME_MISSION_ID ?? "";
const RESUME_GENERATED_RAJ =
  RESUME_SCENARIO_ID !== "" &&
  RESUME_VEHICLE_ID !== "" &&
  RESUME_MISSION_ID !== "";

async function login(page: Page, request: Page["request"]): Promise<string> {
  const tokRes = await request.post(`${API_BASE}/api/auth/login`, {
    data: { username: DEV_USER, password: DEV_PASS },
  });
  expect(tokRes.ok()).toBe(true);
  const tok = ((await tokRes.json()) as { token: string }).token;
  await page.addInitScript((token: string) => {
    localStorage.setItem("jihad.auth.token.v1", token);
  }, tok);
  if (RUN_FULL_RAJ_JOURNEY) {
    // Headless system Chrome renders the WebGL globe through SwiftShader and
    // can otherwise consume every CPU core that the numerical generator needs.
    // Keep the real UI and WebGL surface active, but cap visual animation to
    // 4 fps for this deterministic compute-heavy journey.
    await page.addInitScript(() => {
      const schedule = window.setTimeout.bind(window);
      const cancel = window.clearTimeout.bind(window);
      window.requestAnimationFrame = (callback: FrameRequestCallback) =>
        schedule(() => callback(performance.now()), 250);
      window.cancelAnimationFrame = (handle: number) => cancel(handle);
    });
  }
  return tok;
}

async function restoreGeneratedRajWorkspace(
  page: Page,
  request: APIRequestContext,
  token: string,
): Promise<void> {
  const headers = { Authorization: `Bearer ${token}` };
  const [scenarioResponse, vehicleResponse, missionResponse] =
    await Promise.all([
      request.get(`${API_BASE}/api/scenarios/${RESUME_SCENARIO_ID}`, {
        headers,
      }),
      request.get(`${API_BASE}/api/vehicles/${RESUME_VEHICLE_ID}`, { headers }),
      request.get(`${API_BASE}/api/simulationScenarios/${RESUME_MISSION_ID}`, { headers }),
    ]);
  expect(scenarioResponse.ok()).toBe(true);
  expect(vehicleResponse.ok()).toBe(true);
  expect(missionResponse.ok()).toBe(true);

  const scenario = (await scenarioResponse.json()) as Record<string, unknown>;
  const vehicle = (await vehicleResponse.json()) as {
    draft: Record<string, unknown>;
  };
  const mission = (await missionResponse.json()) as {
    draft: Record<string, unknown>;
  };
  const meta = { ...scenario };
  delete meta.vehicleDraft;
  delete meta.missionDraft;
  delete meta.gncDraft;
  delete meta.simDraft;

  await page.addInitScript(
    ({
      scenarioState,
      vehicleState,
      missionState,
      gncState,
      vehicleId,
      missionId,
    }) => {
      localStorage.setItem(
        "jihad.scenario.current.v1",
        JSON.stringify({
          id: scenarioState.id,
          mode: scenarioState.kind,
          meta: scenarioState,
        }),
      );
      localStorage.setItem(
        "jihad.vehicle.draft.v4",
        JSON.stringify(vehicleState),
      );
      localStorage.setItem("jihad.vehicle.serverId.v2", vehicleId);
      localStorage.setItem(
        "jihad.simulationScenario.draft.v1",
        JSON.stringify(missionState),
      );
      localStorage.setItem("jihad.simulationScenario.serverId.v1", missionId);
      localStorage.setItem("jihad.gnc.draft.v3", JSON.stringify(gncState));
      localStorage.removeItem("jihad.gnc.serverId.v1");
    },
    {
      scenarioState: meta,
      vehicleState: vehicle.draft,
      missionState: mission.draft,
      gncState:
        (scenario.gncDraft as Record<string, unknown> | undefined) ?? {},
      vehicleId: RESUME_VEHICLE_ID,
      missionId: RESUME_MISSION_ID,
    },
  );
}

async function dumpState(page: Page, label: string): Promise<void> {
  const state = await page.evaluate(() => {
    const g = (k: string) => localStorage.getItem(k);
    return {
      url: location.pathname,
      scenario: g("jihad.scenario.current.v1"),
      vehicleServerId: g("jihad.vehicle.serverId.v2"),
      vehicleSigned: g("jihad.vehicle.signed.v1"),
      badge:
        document
          .querySelector('[data-testid="wizard-scenario-mode-kind"]')
          ?.textContent?.trim() ?? null,
      lockedChip:
        document
          .querySelector('[data-testid="wizard-scenario-mode-locked"]')
          ?.textContent?.trim() ?? null,
      signedBanner: Array.from(document.querySelectorAll("div")).some((d) =>
        /signed and frozen|frozen/i.test(d.textContent ?? ""),
      ),
      nameInputDisabled:
        (
          document.querySelector(
            'input[data-testid="identity-name-input"], input',
          ) as HTMLInputElement | null
        )?.disabled ?? null,
      saveScenarioBtn: !!document.querySelector(
        '[data-testid="wizard-save-scenario-button"]',
      ),
      forkBtn:
        document
          .querySelector('[data-testid="wizard-save-vehicle-variant-button"]')
          ?.textContent?.trim() ?? null,
      identityNotice:
        document
          .querySelector('[data-testid="identity-readonly-notice"]')
          ?.textContent?.trim() ?? null,
    };
  });
  console.log(`\n=== STATE @ ${label} ===\n` + JSON.stringify(state, null, 2));
}

async function expectNoCatalogModeAfterFork(page: Page): Promise<void> {
  await expect(
    page.locator('[data-testid="wizard-scenario-mode-banner"]'),
  ).toHaveCount(0);
  await expect(
    page.locator('[data-testid="identity-readonly-notice"]'),
  ).toHaveCount(0);
  await expect(page.locator("body")).not.toContainText(
    /Catalog customized|Read-only catalog reference|Catalog data/i,
  );
}

async function expectCatalogReferenceLockedBeforeFork(
  page: Page,
): Promise<void> {
  await page.goto("/stage/mission/mission-type");
  await expect(
    page.locator('[data-testid="wizard-scenario-mode-banner"]').first(),
  ).toBeVisible();
  await expect(
    page.locator('[data-testid="mission-type-readonly-notice"]'),
  ).toBeVisible();
  await expect(
    page.locator('[data-testid="mission-type-ballistic"]'),
  ).toBeDisabled();

  await page.goto("/stage/gnc/live-lab");
  await expect(
    page.locator('[data-testid="wizard-scenario-mode-banner"]').first(),
  ).toBeVisible();
  await expect(
    page.locator('[data-testid="gnc-sim-settings-gate"]'),
  ).toHaveCount(0);
  await expect(page.locator('[data-testid="gnc-cockpit-shell"]')).toBeVisible();

  // Catalog-reference locks source DATA, not operational browse/run commands.
  // The Lab should render read-only analysis immediately while still allowing
  // source browsing, sim-settings reopening, run-mode toggles, and re-run.
  for (const testId of [
    "gnc-live-source-open-picker",
    "gnc-reopen-sim-settings",
    "gnc-run-mode-auto",
    "gnc-run-mode-manual",
  ]) {
    await expect(page.locator(`[data-testid="${testId}"]`)).toBeEnabled();
  }
  await expect(
    page.locator('[data-testid="gnc-run-current-now"]'),
  ).toBeDisabled();
  await expect(
    page.locator('[data-testid="gnc-template-picker-button"]'),
  ).toBeDisabled();

  await page.locator('[data-section="sensors"]').click();
  await expect(
    page.locator('[data-testid="gnc-inspector-lock-fieldset"]'),
  ).toHaveAttribute("disabled", "");
}

async function runRajReferenceJourney(page: Page): Promise<void> {
  // Verify that the operator surface carries the independently sampled ground
  // target, then generate/adopt the reference through the Page 2.9 controls.
  // The two smart changes match the external old/new experiment; comparison
  // data itself never enters the product.
  await page.goto("/stage/mission/target-details");
  await expect(page.locator("#target-alt")).toHaveValue("788.6572225657952");
  await expect(page.locator("body")).toContainText(
    /Terrain-locked.*N17E049.*EGM96 MSL/s,
  );
  await page.screenshot({
    path: `${SHOT}_6_ground_target.png`,
    fullPage: true,
  });

  await page.goto("/stage/mission/trajectory");
  const generatorSettings = page.locator(
    '[data-testid="raj-generator-settings"]',
  );
  await expect(generatorSettings).toBeVisible({ timeout: 30_000 });
  await generatorSettings.locator(":scope > details > summary").click();
  const farPitch = page.locator(
    '[data-testid="raj-launcher-far-pitch-gain-input"]',
  );
  const teta0Gain = page.locator('[data-testid="raj-stage1-teta0-gain-input"]');
  await expect(farPitch).toBeVisible({ timeout: 30_000 });
  await farPitch.fill("16.5");
  await teta0Gain.fill("7.7");
  const generate = page.locator(
    '[data-testid="generate-reference-trajectory-button"]',
  );
  await expect(generate).toBeEnabled();
  await generate.click();
  await expect(
    page.locator('[data-testid="reference-generation-progress"]'),
  ).toBeVisible({ timeout: 20_000 });

  const adopt = page.locator('[data-testid="adopt-reference-for-gnc-button"]');
  await expect(adopt).toBeEnabled({ timeout: 360_000 });
  await page.screenshot({
    path: `${SHOT}_7_generated_reference.png`,
    fullPage: true,
  });
  await adopt.click();
  await expect(adopt).toContainText(/Active in Guidance & Control/i, {
    timeout: 30_000,
  });

  await runRajGncResult(page);
}

async function runRajGncResult(page: Page): Promise<void> {
  // Enter the real GNC lab. The explicit "Generate reference" command runs a
  // no-control baseline first and then a controlled current trajectory. The
  // browser sends only missionId to the Scenario replay endpoint; the backend
  // must derive and echo the exact adopted package without accepting tables
  // from browser state.
  await page.goto("/stage/gnc/live-lab");
  const commandActionsToggle = page.locator(
    '[data-testid="gnc-command-actions-toggle"]',
  );
  if (await commandActionsToggle.isVisible()) {
    await commandActionsToggle.click();
  }
  const generateGncReference = page.locator(
    '[data-testid="gnc-generate-reference"]',
  );
  await expect(generateGncReference).toBeVisible({ timeout: 60_000 });
  await expect(generateGncReference).toBeEnabled();
  const controlledRunResponse = page.waitForResponse(
    (response) => {
      if (
        !/\/api\/scenarios\/[^/]+\/run(?:\?|$)/.test(response.url()) ||
        response.request().method() !== "POST"
      ) {
        return false;
      }
      try {
        const body = response.request().postDataJSON() as {
          missionId?: unknown;
        };
        return typeof body.missionId === "string" && body.missionId.length > 0;
      } catch {
        return false;
      }
    },
    { timeout: 180_000 },
  );
  await generateGncReference.click();
  const response = await controlledRunResponse;
  expect(response.ok()).toBe(true);
  const requestBody = response.request().postDataJSON() as {
    missionId?: string;
    guidanceReferencePackage?: unknown;
    frgParams?: unknown;
  };
  if (RESUME_MISSION_ID !== "") {
    expect(requestBody.missionId).toBe(RESUME_MISSION_ID);
  } else {
    expect(requestBody.missionId).toBeTruthy();
  }
  expect(requestBody.guidanceReferencePackage).toBeUndefined();
  expect(requestBody.frgParams).toBeUndefined();
  const missKpi = page.locator('[data-kpi="miss"]');
  await expect(missKpi).not.toHaveText(/—|N\/A/i, { timeout: 60_000 });
  const runtimeReferenceIdentity = page.locator(
    '[data-testid="gnc-runtime-reference-identity"]',
  );
  await expect(runtimeReferenceIdentity).toHaveAttribute(
    "title",
    /^[0-9a-f]{64}$/,
    { timeout: 60_000 },
  );
  const runtimeArtifactSha256 = await runtimeReferenceIdentity.getAttribute(
    "title",
  );
  const missText = (await missKpi.innerText()).trim();
  const missM = Number.parseFloat(missText.replace(/[^0-9.+-]/g, ""));
  expect(Number.isFinite(missM)).toBe(true);
  expect(missM).toBeLessThan(100.0);
  const warningSummary = page.locator(
    '[data-testid="run-warnings-summary-toggle"]',
  );
  const warningFacts: Array<{
    rule: string | null;
    severity: string | null;
    message: string;
  }> = [];
  if (await warningSummary.isVisible()) {
    await warningSummary.click();
    const warningRows = page.locator(
      '[data-testid^="run-warning-"][data-rule]',
    );
    for (const row of await warningRows.all()) {
      warningFacts.push({
        rule: await row.getAttribute("data-rule"),
        severity: await row.getAttribute("data-severity"),
        message: (
          (await row
            .locator('[data-testid="run-warning-message"]')
            .textContent()) ?? ""
        ).trim(),
      });
    }
  }
  expect(warningFacts).toEqual([]);
  const actuationHealth = page.locator(
    '[data-testid="gnc-subsystem-health-chain"] [data-subsystem="actuation"]',
  );
  await expect(actuationHealth).toBeVisible({ timeout: 60_000 });
  const actuationStatus = await actuationHealth.getAttribute("data-status");
  const actuationReason = (await actuationHealth.getAttribute("title")) ?? "";
  expect(actuationStatus).not.toBe("failed");
  expect(actuationReason).not.toMatch(/motor[_ ]anomaly/i);
  await page.screenshot({ path: `${SHOT}_8_gnc_result.png`, fullPage: true });
  await page.screenshot({
    path: `${SHOT}_9_gnc_advisories.png`,
    fullPage: true,
  });
  console.log(
    `RAJ_UI_PARITY_RESULT ${JSON.stringify({
      rocketId: ROCKET_ID,
      artifactSha256: runtimeArtifactSha256,
      missText,
      missM,
      warnings: warningFacts,
      actuationStatus,
      actuationReason,
    })}`,
  );
}

test("repro: fork → sign → mission → return to vehicle", async ({
  page,
  request,
}) => {
  test.setTimeout(RUN_FULL_RAJ_JOURNEY ? 600_000 : 120_000);
  const token = await login(page, request);
  if (RESUME_GENERATED_RAJ) {
    await restoreGeneratedRajWorkspace(page, request, token);
    await runRajGncResult(page);
    return;
  }

  // 1. Product page → simulate catalog data (locked catalog-reference).
  await page.goto(`/library/${ROCKET_ID}`);
  const sim = page.locator('[data-testid="rocket-product-simulate-catalog"]');
  await expect(sim).toBeVisible({ timeout: 30_000 });
  await sim.click();
  await expect(page).toHaveURL(/\/stage\/vehicle\/entry/, { timeout: 30_000 });
  await page.waitForTimeout(1500);
  await page.screenshot({ path: `${SHOT}_1_reference.png`, fullPage: false });
  await dumpState(page, "after simulate (catalog-reference)");
  if (!RUN_FULL_RAJ_JOURNEY) {
    await expectCatalogReferenceLockedBeforeFork(page);
  }
  if (RUN_FULL_RAJ_JOURNEY) {
    await runRajReferenceJourney(page);
  }
  await page.goto("/stage/vehicle/entry");
  await page.waitForTimeout(800);

  // 2. Fork the locked reference from the wizard header.
  const forkBtn = page.locator(
    '[data-testid="wizard-save-vehicle-variant-button"]',
  );
  await expect(forkBtn).toBeVisible({ timeout: 15_000 });
  await forkBtn.click();
  await page
    .locator('[data-testid="save-vehicle-variant-name"]')
    .fill(`${ROCKET_ID} UI parity variant`);
  const forkResp = page.waitForResponse(
    (r) =>
      r.url().includes("/api/vehicles/fork") && r.request().method() === "POST",
    { timeout: 30_000 },
  );
  await page.locator('[data-testid="save-vehicle-variant-submit"]').click();
  await forkResp;
  await page.waitForTimeout(1500);
  await page.screenshot({ path: `${SHOT}_2_forked.png`, fullPage: false });
  await dumpState(page, "after fork (detached editable VehicleRecord)");
  await expectNoCatalogModeAfterFork(page);
  await expect(page.locator("#vehicle-name")).toBeEnabled();

  if (!RUN_FULL_RAJ_JOURNEY) {
    await page.goto("/stage/vehicle/stages");
    await page.waitForTimeout(800);
    await expectNoCatalogModeAfterFork(page);
    await expect(
      page.locator('[data-testid="page13-propulsion-catalog-panel"]'),
    ).toHaveCount(0);

    await page.goto("/stage/vehicle/aerodynamics");
    await page.waitForTimeout(800);
    await expectNoCatalogModeAfterFork(page);
    await expect(
      page.locator('[data-testid="catalog-data-status-panel"]'),
    ).toHaveCount(0);
  }

  // 3. Go to the vehicle Review page and sign.
  await page.goto("/stage/vehicle/review");
  await page.waitForTimeout(1500);
  if (RUN_FULL_RAJ_JOURNEY) {
    await page
      .locator('[data-testid="q-envelope-class-picker"]')
      .selectOption("4");
    await page.waitForTimeout(500);
  }
  const partialAck = page
    .locator("label")
    .filter({ hasText: /skipped authoring surface/i })
    .locator('input[type="checkbox"]');
  await expect(partialAck).toBeVisible({ timeout: 20_000 });
  await partialAck.check();
  await page
    .getByLabel(/I have read this artifact in full/i)
    .check({ timeout: 20_000 });
  const signButton = page.getByRole("button", { name: /Sign & continue/i });
  const signAllowed = await signButton.isEnabled();
  if (!signAllowed && !RUN_FULL_RAJ_JOURNEY) {
    throw new Error("vehicle sign unexpectedly blocked");
  }
  if (signAllowed) {
    const signResp = page.waitForResponse(
      (r) =>
        r.url().includes("/api/vehicles/") &&
        r.url().includes("/sign") &&
        r.request().method() === "POST",
      { timeout: 30_000 },
    );
    await signButton.click();
    await signResp;
    await page.waitForTimeout(2000);
    await page.screenshot({
      path: `${SHOT}_3_after_sign.png`,
      fullPage: false,
    });
    await dumpState(page, "after sign (URL may have auto-advanced)");

    // 4. Go to mission explicitly, then return to the vehicle entry.
    await page.goto("/stage/mission/mission-type");
    await page.waitForTimeout(1200);
    await page.screenshot({ path: `${SHOT}_4_mission.png`, fullPage: false });
    await expect(
      page.locator('[data-testid="wizard-scenario-mode-kind"]'),
    ).not.toContainText(/Catalog reference|Catalog customized/i);
    await expect(
      page.locator('[data-testid="mission-type-readonly-notice"]'),
    ).toHaveCount(0);
    await expect(
      page.locator('[data-testid="mission-type-ballistic"]'),
    ).toBeEnabled();

    await page.goto("/stage/vehicle/entry");
    await page.waitForTimeout(1800);
    await page.screenshot({
      path: `${SHOT}_5_return_vehicle.png`,
      fullPage: true,
    });
    await dumpState(page, "RETURN to vehicle (the reported bug)");
    const notice = page.locator('[data-testid="identity-readonly-notice"]');
    await expect(notice).toContainText(/Signed and frozen/i);
    await expect(notice).not.toContainText(/catalog reference/i);

    // 5. Continue from an unsigned child so mission authoring stays editable.
    const cloneBtn = page.locator(
      '[data-testid="wizard-save-vehicle-variant-button"]',
    );
    await expect(cloneBtn).toContainText(/Clone to edit/i);
    await cloneBtn.click();
    await page
      .locator('[data-testid="save-vehicle-variant-name"]')
      .fill(`${ROCKET_ID} editable after sign`);
    const cloneResp = page.waitForResponse(
      (r) =>
        r.url().includes("/api/vehicles/fork") &&
        r.request().method() === "POST",
      { timeout: 30_000 },
    );
    await page.locator('[data-testid="save-vehicle-variant-submit"]').click();
    await cloneResp;
    await page.waitForTimeout(1500);
    await dumpState(page, "after Clone to edit (editable unsigned child)");
    await expectNoCatalogModeAfterFork(page);
    await expect(page.locator("#vehicle-name")).toBeEnabled();
  } else {
    await page.screenshot({
      path: `${SHOT}_3_sign_blocked.png`,
      fullPage: true,
    });
    const reason = await page.locator("body").innerText();
    console.log(
      `RAJ_UI_SIGN_BLOCKED ${JSON.stringify({ hasStaticStabilityBlock: /static stability|unstable/i.test(reason) })}`,
    );
  }
});
