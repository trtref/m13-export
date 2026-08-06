// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter } from "vue-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useI18n } from "@/i18n/useI18n";
import Page82Build from "../Page82Build.vue";

const apiMocks = vi.hoisted(() => ({
  getExecutionStatus: vi.fn(),
  listGnc: vi.fn(),
}));

vi.mock("@/api/flightPackages", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/flightPackages")>();
  return {
    ...actual,
    getFlightExecutionAuthoringStatus: apiMocks.getExecutionStatus,
    listFlightGncPackages: apiMocks.listGnc,
  };
});

const WEB_ROOT = resolve(
  dirname(fileURLToPath(import.meta.url)),
  "../../../..",
);
const source = readFileSync(
  resolve(WEB_ROOT, "src/views/stage8/Page82Build.vue"),
  "utf-8",
);

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  useI18n().setLocale("en");
  apiMocks.getExecutionStatus.mockResolvedValue({
    schema_version: "m13.flight-execution-authoring-status.v1",
    authoring_enabled: false,
    signing_enabled: false,
    build_enabled: false,
    release_enabled: false,
    upload_enabled: false,
    operational_mission_enabled: false,
    certificate_signing_enabled: false,
    history_read_enabled: true,
    integrity_verification_enabled: true,
    revocation_enabled: true,
    contained_schema: "m13.flight-execution-package.v2",
    replacement_artifact: "FlightEventPlan",
    reason: "flight_execution_v2_contained",
    message: "contained",
  });
  apiMocks.listGnc.mockResolvedValue([]);
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  useI18n().setLocale("en");
});

describe("Page 8.2 authority-separated build contract", () => {
  it("contains no browser-persisted build projection", () => {
    expect(source).not.toContain("useBurnStore");
    expect(source).not.toContain("burn.draft");
    expect(source).not.toContain("Existing backend build record");
    expect(source).toContain("const canContinue = false");
  });

  it("keeps signed GNC history visible without loading contained execution records", () => {
    const signedGncFilter = source.slice(
      source.indexOf("const signedGncPackages"),
      source.indexOf("const selectedGnc"),
    );

    expect(source).toContain("listFlightGncPackages");
    expect(source).toContain("stage8.page82.containment.signedGncHistory");
    expect(source).not.toContain("listFlightExecutionPackages");
    expect(source).not.toContain("compatibleExecutionPackages");
    expect(source).not.toContain("selectedExecutionId");
    expect(source).not.toContain("compatible_firmware_hashes");
    expect(signedGncFilter).not.toContain("board_profiles");
  });

  it("fetches and validates the server-owned containment status", () => {
    expect(source).toContain("getFlightExecutionAuthoringStatus");
    expect(source).toContain("isFlightExecutionV2Contained");
    expect(source).toContain("flight_execution_v2_contained");
    expect(source).toContain("statusError.value");
    expect(source).toContain("stage8.page82.containment.statusUnavailable");
  });

  it("renders build containment as status, not a dead button", () => {
    const buildStatus = source.slice(
      source.indexOf('data-testid="contained-build-action"') - 300,
      source.indexOf('data-testid="contained-build-action"') + 700,
    );

    expect(buildStatus).toContain('role="status"');
    expect(buildStatus).not.toContain("<button");
    expect(buildStatus).not.toContain('@click="build"');
    expect(source).not.toContain("burn.runBuild");
    expect(source).not.toContain("flightExecutionPackageId");
    expect(source).not.toContain("firmwareCompatibilityHash");
  });

  it("does not claim board or firmware compatibility for v2 history", () => {
    expect(source).toContain("stage8.page82.containment.cause");
    expect(source).not.toContain("useHardwareStore");
    expect(source).not.toContain("Select a compatible execution package");
  });

  it("keeps Continue · Sign disabled", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);

    const EmptyRoute = { template: "<div />" };
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        {
          path: "/stage/burn/target",
          name: "stage.burn.target",
          component: EmptyRoute,
          meta: { wizardSlug: "target" },
        },
        {
          path: "/stage/burn/build",
          name: "stage.burn.build",
          component: Page82Build,
          meta: { wizardSlug: "build" },
        },
        {
          path: "/stage/burn/sign",
          name: "stage.burn.sign",
          component: EmptyRoute,
          meta: { wizardSlug: "sign" },
        },
      ],
    });
    await router.push({ name: "stage.burn.build" });
    await router.isReady();

    wrapper = mount(Page82Build, {
      global: { plugins: [pinia, router] },
    });
    await flushPromises();

    const continueButton = wrapper
      .findAll("button")
      .find((button) => button.text().includes("Continue · Sign"));
    expect(continueButton).toBeDefined();
    expect(continueButton?.attributes("disabled")).toBeDefined();
    await continueButton?.trigger("click");
    expect(router.currentRoute.value.name).toBe("stage.burn.build");
  });

  it("contains no retired mock, custom, or execution-v2 build branch", () => {
    expect(source).not.toContain("isMockBuild");
    expect(source).not.toContain("JIHAD_MOCK_BUILD");
    expect(source).not.toContain("customTarget");
    expect(source).not.toContain("packageReady");
  });
});
