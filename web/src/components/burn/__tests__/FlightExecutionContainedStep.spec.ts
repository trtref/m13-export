// @vitest-environment jsdom

import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FlightExecutionAuthoringStatus } from "@/api/flightPackages";
import FlightExecutionContainedStep from "@/components/burn/FlightExecutionContainedStep.vue";
import { useI18n } from "@/i18n/useI18n";

const apiMocks = vi.hoisted(() => ({ getStatus: vi.fn() }));

vi.mock("@/api/flightPackages", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/flightPackages")>();
  return {
    ...actual,
    getFlightExecutionAuthoringStatus: apiMocks.getStatus,
  };
});

function containedStatus(): FlightExecutionAuthoringStatus {
  return {
    schema_version: "m13.flight-execution-authoring-status.v1",
    contained_schema: "m13.flight-execution-package.v2",
    replacement_artifact: "FlightEventPlan",
    reason: "flight_execution_v2_contained",
    message: "FlightExecution v2 is contained.",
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
  };
}

let wrapper: VueWrapper | null = null;

async function mountStep(
  action: "target" | "sign" | "upload" | "certificate",
): Promise<VueWrapper> {
  const page =
    action === "target"
      ? "8.1"
      : action === "sign"
        ? "8.3"
        : action === "upload"
          ? "8.4"
          : "8.5";
  wrapper = mount(FlightExecutionContainedStep, {
    props: { action, page },
    global: {
      stubs: {
        RouterLink: { template: "<a><slot /></a>" },
      },
    },
  });
  await flushPromises();
  return wrapper;
}

beforeEach(() => {
  vi.clearAllMocks();
  useI18n().setLocale("en");
  apiMocks.getStatus.mockResolvedValue(containedStatus());
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("contained Stage 8 forward steps", () => {
  it.each([
    ["target", "Board selection happens later"],
    ["sign", "Signing is contained"],
    ["upload", "Upload is contained"],
    ["certificate", "Certification is contained"],
  ] as const)("renders %s as non-executable", async (action, title) => {
    const view = await mountStep(action);

    expect(view.text()).toContain(title);
    expect(view.text()).toContain("flight_execution_v2_contained");
    expect(view.text()).toContain("Historical browser or backend state cannot unlock");
    expect(view.find("button").exists()).toBe(false);
    expect(view.find("form").exists()).toBe(false);
  });

  it("requires every server flag before reporting verified containment", async () => {
    apiMocks.getStatus.mockResolvedValue({
      ...containedStatus(),
      certificate_signing_enabled: true,
    });
    const view = await mountStep("certificate");

    expect(view.text()).toContain("partial or forward-enabled contract");
    expect(view.find("button").exists()).toBe(false);
  });

  it("fails closed when the server status cannot be read", async () => {
    apiMocks.getStatus.mockRejectedValue(new Error("offline"));
    const view = await mountStep("upload");

    expect(view.text()).toContain("unavailable");
    expect(view.text()).toContain("fail-closed");
    expect(view.find("button").exists()).toBe(false);
  });

  it("renders the fixed containment disclosure in Arabic", async () => {
    useI18n().setLocale("ar");
    const view = await mountStep("sign");

    expect(view.attributes("dir")).toBe("rtl");
    expect(view.text()).toContain("التوقيع محتوى");
    expect(view.text()).toContain("flight_execution_v2_contained");
  });
});
