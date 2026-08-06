import { expect, test, type Page } from "@playwright/test";

const MPILOT_BOARD = {
  id: "board/mpilot-h753",
  display_name: "mPilot STM32H753",
  profile: "mcu",
  dal_target: "B",
  physical_validation_level: "pcb_fabricated",
  physical_validation_evidence:
    "docs/validation/mpilot-h753/board_bench_2026-07-19.md",
  runtime_status: "disabled",
  unavailable_reason:
    "m13 materialization is blocked until required board drivers are available.",
  endpoint_ids: ["endpoint/mpilot/imu", "endpoint/mpilot/fdcan"],
  driver_ids: ["driver/mpilot/imu", "driver/mpilot/fdcan"],
  source_board_yaml: "embedded/boards/mpilot-h753/board.yaml",
  source_bsp: "embedded/boards/mpilot-h753/default.bsp",
  source_pin_map: "embedded/boards/mpilot-h753/pin_map.hpp",
} as const;

const RECORD = {
  configuration_id: "hwcfg-mpilot-responsive",
  owner_actor: "operator",
  version: 1,
  configuration: {
    schema_version: 2,
    identity: {
      vehicle_id: "vehicle-responsive",
      vehicle_signed_hash: "vehicle-responsive-hash",
      mission_id: null,
      mission_signed_hash: null,
      gnc_config_id: null,
      gnc_signed_hash: null,
    },
    board: { component_id: MPILOT_BOARD.id, board_profile: "mcu" },
    components: [],
    assignments: [],
    power: { battery_instance_id: null, rails: [], known_loads: [] },
    applicability: {
      vehicle_family: "tactical_ballistic_missile",
      stabilization_mode: "fin",
      target_profile: "mcu",
    },
    validation: null,
  },
  configuration_hash: "configuration-responsive-sha",
  topology_fingerprint: "topology-responsive-sha",
  catalog_snapshot_sha256: "catalog-responsive-sha",
  created_at: "2026-07-28T00:00:00Z",
  updated_at: "2026-07-28T00:00:00Z",
  supersedes_configuration_id: null,
  archived_at: null,
  archived_by: null,
  validation_result: null,
  build_result: null,
  signed_at: null,
  signed_by: null,
  signed_hash: null,
  signature_b64: null,
  signed_manifest: null,
} as const;

const CATALOG = {
  schema_version: 2,
  snapshot_sha256: "catalog-responsive-sha",
  source_versions: {
    components: 2,
    board_protocols: 2,
    protocol_schema_versions: ["2"],
  },
  categories: [],
  boards: [MPILOT_BOARD],
  components: [],
  protocols: [],
  drivers: [],
  endpoints: [],
} as const;

const TOPOLOGY = {
  configuration_id: RECORD.configuration_id,
  version: 1,
  catalog_snapshot_sha256: "catalog-responsive-sha",
  topology_fingerprint: "topology-responsive-sha",
  nodes: [
    {
      node_id: MPILOT_BOARD.id,
      kind: "board",
      label: MPILOT_BOARD.display_name,
      catalog_id: MPILOT_BOARD.id,
    },
  ],
  edges: [],
} as const;

async function seedStageAccess(page: Page, token: string): Promise<void> {
  await page.addInitScript(
    ({ authToken, dependencyState }) => {
      localStorage.setItem("jihad.auth.token.v1", authToken);
      localStorage.setItem("jihad.deps.v1", JSON.stringify(dependencyState));
    },
    {
      authToken: token,
      dependencyState: {
        vehicle: {
          status: "approved",
          contentHash: "vehicle-responsive-hash",
          signedPayloadHash: null,
          upstreamHashes: {},
          approvedAt: "2026-07-28T00:00:00Z",
          approvedBy: "responsive-e2e",
          signature: "responsive-e2e-signature",
          invalidationReason: null,
        },
      },
    },
  );
}

async function mockPopulatedWorkspace(page: Page): Promise<void> {
  await page.route("**/api/hardware/catalog", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(CATALOG),
    }),
  );
  await page.route("**/api/hardware-configurations**", (route) => {
    const pathname = new URL(route.request().url()).pathname;
    let body: unknown;
    if (pathname.endsWith("/topology")) body = TOPOLOGY;
    else if (pathname.endsWith("/probe-plan")) body = null;
    else if (pathname.endsWith("/evidence")) body = [];
    else if (pathname.endsWith(`/${RECORD.configuration_id}`)) body = RECORD;
    else body = [RECORD];
    return route.fulfill({
      status: 200,
      headers: { ETag: '"hwcfg-responsive-v1"' },
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
}

async function expectContainedWorkspace(page: Page): Promise<void> {
  const metrics = await page.evaluate(() => {
    const workspace = document.querySelector<HTMLElement>(
      '[data-testid="hardware-configurator-v2"]',
    );
    const hil = document.querySelector<HTMLElement>(
      '[data-testid="selected-board-hil-status"]',
    );
    const sources = [
      ...document.querySelectorAll<HTMLElement>(".selected-board-source"),
    ];
    const modeTabs = document.querySelector<HTMLElement>(".mode-tabs");
    if (!workspace || !hil || sources.length === 0 || !modeTabs) {
      throw new Error("The populated Stage 6 decision surface did not mount.");
    }
    const workspaceRect = workspace.getBoundingClientRect();
    const hilRect = hil.getBoundingClientRect();
    const rightmostSource = Math.max(
      ...sources.map((source) => source.getBoundingClientRect().right),
    );
    const modeRect = modeTabs.getBoundingClientRect();
    return {
      innerWidth: window.innerWidth,
      documentScrollWidth: document.documentElement.scrollWidth,
      workspaceLeft: workspaceRect.left,
      workspaceRight: workspaceRect.right,
      hilLeft: hilRect.left,
      hilRight: hilRect.right,
      rightmostSource,
      modeLeft: modeRect.left,
      modeRight: modeRect.right,
      modeInternalOverflow: modeTabs.scrollWidth > modeTabs.clientWidth,
    };
  });

  expect(metrics.documentScrollWidth).toBeLessThanOrEqual(metrics.innerWidth);
  expect(metrics.workspaceLeft).toBeGreaterThanOrEqual(0);
  expect(metrics.workspaceRight).toBeLessThanOrEqual(metrics.innerWidth);
  expect(metrics.hilLeft).toBeGreaterThanOrEqual(metrics.workspaceLeft);
  expect(metrics.hilRight).toBeLessThanOrEqual(metrics.workspaceRight);
  expect(metrics.rightmostSource).toBeLessThanOrEqual(metrics.workspaceRight);
  expect(metrics.modeLeft).toBeGreaterThanOrEqual(metrics.workspaceLeft);
  expect(metrics.modeRight).toBeLessThanOrEqual(metrics.workspaceRight);
  if (metrics.innerWidth === 375) {
    expect(metrics.modeInternalOverflow).toBe(true);
  }
}

test("populated Stage 6 contains intrinsic topology width at 375px and 768px", async ({
  page,
  request,
}) => {
  const login = await request.post("/api/auth/login", {
    data: { username: "operator", password: "operator" },
  });
  expect(login.ok()).toBe(true);
  const { token } = (await login.json()) as { token: string };

  await seedStageAccess(page, token);
  await mockPopulatedWorkspace(page);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(
    `/stage/hardware/configurator?configurationId=${RECORD.configuration_id}`,
  );

  await expect(page.getByTestId("selected-board-disclosure")).toBeVisible();
  await expect(page.getByTestId("selected-board-hil-status")).toContainText(
    "Not attested",
  );
  await expectContainedWorkspace(page);

  await page.setViewportSize({ width: 768, height: 900 });
  await expectContainedWorkspace(page);
});
