// @vitest-environment jsdom

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FlightExecutionAuthoringStatus } from "@/api/flightPackages";
import type { OperationalMissionRecord } from "@/api/operationalMissions";
import { useI18n } from "@/i18n/useI18n";
import OperationalMissionsView from "@/views/gcs/OperationalMissionsView.vue";

const apiMocks = vi.hoisted(() => ({
  getStatus: vi.fn(),
  listHistory: vi.fn(),
}));

vi.mock("@/api/flightPackages", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/flightPackages")>();
  return {
    ...actual,
    getFlightExecutionAuthoringStatus: apiMocks.getStatus,
  };
});

vi.mock("@/api/operationalMissions", async (importOriginal) => {
  const actual = await importOriginal<
    typeof import("@/api/operationalMissions")
  >();
  return {
    ...actual,
    listOperationalMissions: apiMocks.listHistory,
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

function historicalRecord(): OperationalMissionRecord {
  return {
    package: {
      operational_mission_id: "op-mission-001",
      revision: 3,
      schema_version: "m13.operational-mission-package.v1",
      issued_at: "2026-08-04T16:00:00.000Z",
      flight_release_id: "release-001",
      flight_release_hash: "11".repeat(32),
      firmware_release_hash: "22".repeat(32),
      flight_gnc_package_hash: "33".repeat(32),
      flight_execution_package_hash: "44".repeat(32),
      board_profile: "pixhawk6x",
      board_uid: "board-001",
      mission_sequence_number: 7,
      nonce: "ab".repeat(32),
      expires_at: "2026-08-05T03:00:00.000Z",
      launch_window_start: "2026-08-05T01:00:00.000Z",
      launch_window_end: "2026-08-05T02:00:00.000Z",
      launch_mode: "ground",
      launch_site: { lat_deg: 24.7, lon_deg: 46.6, alt_m: 612 },
      launch_attitude: { pitch_deg: 85, roll_deg: 0, heading_deg: 32 },
      target: { lat_deg: 24.8, lon_deg: 46.7, alt_m: 650 },
      waypoints: [],
      event_profile_id: "historical-profile",
      events: [],
      prelaunch_constraints: {
        minimum_gps_satellites: 8,
        maximum_wind_m_s: 12,
        geofence_radius_m: 5_000,
        require_range_clear: true,
      },
      provenance: [],
    },
    payload_sha256: "55".repeat(32),
    wire_sha256: null,
    status: "committed",
    version: 4,
    created_by: "historical-operator",
    updated_at: "2026-08-04T18:00:00.000Z",
    validated_at: "2026-08-04T17:00:00.000Z",
    validated_by: "flight-director",
    approvals: [],
    signed_at: "2026-08-04T17:30:00.000Z",
    signed_by: "operations-authority",
    signer_role: "operations_authority",
    signature_b64: "signature",
    public_key_b64: "public-key",
    receipt: null,
    supersedes_id: null,
    terminal_reason: null,
  };
}

let wrapper: VueWrapper | null = null;

async function mountView(): Promise<VueWrapper> {
  wrapper = mount(OperationalMissionsView, {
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
  apiMocks.listHistory.mockResolvedValue([]);
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("Operational Mission Phase 0B containment", () => {
  it("removes every forward authoring and lifecycle mutation from the surface", () => {
    const source = readFileSync(
      join(process.cwd(), "src/views/gcs/OperationalMissionsView.vue"),
      "utf8",
    );

    expect(source).not.toMatch(/createOperationalMission/);
    expect(source).not.toMatch(/updateOperationalMission/);
    expect(source).not.toMatch(/advanceOperationalMission/);
    expect(source).not.toMatch(/terminateOperationalMission/);
    expect(source).not.toContain("submitMission");
    expect(source).not.toContain("lifecycleActions");
    expect(source).not.toContain("<form");
  });

  it("shows the fixed containment reason and no operational CTA", async () => {
    const view = await mountView();

    expect(view.get("[data-testid='operational-containment-disclosure']").text()).toContain(
      "flight_execution_v2_contained",
    );
    expect(view.text()).toContain("operational_mission_enabled=false");
    expect(view.find("form").exists()).toBe(false);
    expect(view.text()).not.toContain("Create mission");
    expect(view.text()).not.toContain("Validate");
    expect(view.text()).not.toContain("Commit");
  });

  it("keeps historical records read-only and labels stale committed state non-operational", async () => {
    apiMocks.listHistory.mockResolvedValue([historicalRecord()]);
    const view = await mountView();
    const record = view.get("[data-testid='historical-operational-record']");

    expect(record.text()).toContain("Historical status · committed");
    expect(record.text()).toContain("NON-OPERATIONAL");
    expect(record.text()).toContain("op-mission-001");
    expect(record.find("button").exists()).toBe(false);
  });

  it("fails closed when any forward capability is enabled", async () => {
    apiMocks.getStatus.mockResolvedValue({
      ...containedStatus(),
      operational_mission_enabled: true,
    });
    const view = await mountView();

    expect(view.text()).toContain("partial or forward-enabled contract");
    expect(view.find("form").exists()).toBe(false);
  });

  it("renders the containment decision in Arabic without restoring actions", async () => {
    useI18n().setLocale("ar");
    const view = await mountView();

    expect(view.get("main").attributes("dir")).toBe("rtl");
    expect(view.text()).toContain("تأليف المهمة التشغيلية محتوى");
    expect(view.text()).toContain("flight_execution_v2_contained");
    expect(view.find("form").exists()).toBe(false);
  });
});
