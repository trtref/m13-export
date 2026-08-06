/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Page 2.10 Review & sign — mount-level tests (Rule #5 + Rule #31 + Rule #29).
//
// These mount the real page and assert the canonical persisted-scenario
// signability call, the pending-write drain, and the readiness banners. There
// is deliberately no parallel client-built runnable artifact or validator.
//
// Pattern follows Page19Review.mount.spec.ts.
//
// @req SR-UX-WIZARD-REVIEW-001 Rule #16 + Rule #36 + Rule #11 + Rule #29
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, flushPromises, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

import Page210Review from "@/views/stage2/Page210Review.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useI18n } from "@/i18n/useI18n";
import type { SimulationScenarioSignabilityReport } from "@/api/simulationScenarios";

const {
  validateSignabilityMock,
  patchMissionDraftMock,
  getVehicleMock,
  listVehiclesMock,
} = vi.hoisted(() => ({
  validateSignabilityMock: vi.fn(),
  patchMissionDraftMock: vi.fn(),
  getVehicleMock: vi.fn(),
  listVehiclesMock: vi.fn(),
}));

vi.mock("@/api/vehicles", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/vehicles")>();
  return {
    ...actual,
    getVehicle: getVehicleMock,
    listVehicles: listVehiclesMock,
  };
});

vi.mock("@/api/simulationScenarios", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/simulationScenarios")>();
  return {
    ...actual,
    validateSimulationScenarioSignability: validateSignabilityMock,
    patchSimulationScenarioDraft: patchMissionDraftMock,
  };
});

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

function passSignabilityReport(): SimulationScenarioSignabilityReport {
  return {
    scenarioId: "mission-current",
    valid: true,
    errorCount: 0,
    warningCount: 0,
    issues: [],
  };
}

/** Seed a complete, consistent ballistic→stationary draft on the store. */
function seedConsistentDraft() {
  const m = useSimulationScenarioStore();
  // Contract check validates the persisted SimulationScenarioRecord. Keep existing tests
  // focused on assembly by providing an identity + successful drain; dedicated
  // tests below exercise ordering/failure explicitly.
  m.serverId = "mission-current";
  vi.spyOn(m, "flush").mockResolvedValue(true);
  m.draft.missionType = "ballistic";
  m.draft.launchSite = {
    country: null,
    siteName: "Kourou",
    lat_deg: 24,
    lon_deg: 47,
    alt_m: 14,
  };
  m.draft.targetType = "stationary";
  m.draft.target = {
    type: "stationary",
    lat_deg: 24.55,
    lon_deg: 45.1,
    alt_m: 0,
    facility: "Alpha",
    radius_m: 50,
    cep_m: 100,
    tot_s: null,
  };
  return m;
}

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  useI18n().setLocale("en");
  validateSignabilityMock.mockResolvedValue(passSignabilityReport());
  patchMissionDraftMock.mockResolvedValue({ version: 2 });
  getVehicleMock.mockRejectedValue(new Error("vehicle not found"));
  listVehiclesMock.mockResolvedValue([]);
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
});

function mountPage(): VueWrapper {
  return mount(Page210Review, {
    global: {
      stubs: {
        // The gate needs router + approvals API; we are not testing it here.
        ApprovalGate: {
          name: "ApprovalGate",
          template: '<div data-testid="approval-gate-stub" />',
          props: [
            "stageId",
            "payload",
            "pageNumber",
            "summary",
            "serverSign",
            "validator",
          ],
        },
        MissionCompletionMeter: {
          name: "MissionCompletionMeter",
          template: '<div data-testid="mission-completion-meter-stub" />',
          props: ["ratio", "acknowledged", "disabled"],
        },
        LauncherContributionCard: {
          name: "LauncherContributionCard",
          template: '<div data-testid="launcher-contribution-stub" />',
        },
      },
    },
  });
}

async function clickRunCheck(w: VueWrapper): Promise<void> {
  const btn = w.findAll("button").find((b) => b.text().includes("Run check"));
  expect(btn, "Run check button present").toBeTruthy();
  await btn!.trigger("click");
  await flushPromises();
  await w.vm.$nextTick();
}

// ---------------------------------------------------------------------------
// Generated-reference regression — Page 2.10 must preview the REAL sign gate
// ---------------------------------------------------------------------------
describe("Mission signability integration — persisted vehicle/trajectory gate", () => {
  it("merges a missing adopted reference into the visible Contract check report", async () => {
    seedConsistentDraft();
    validateSignabilityMock.mockResolvedValueOnce({
      scenarioId: "mission-current",
      valid: false,
      errorCount: 1,
      warningCount: 0,
      issues: [
        {
          severity: "error",
          code: "MISSION_REFERENCE_NOT_ADOPTED",
          message: "Generate and adopt a reference before signing",
          field: "trajectory.activeGncReferenceHash",
        },
      ],
    } satisfies SimulationScenarioSignabilityReport);

    wrapper = mountPage();
    await clickRunCheck(wrapper);

    expect(validateSignabilityMock).toHaveBeenCalledWith("mission-current");
    expect(wrapper.text()).toContain("MISSION_REFERENCE_NOT_ADOPTED");
    expect(wrapper.text()).toContain("Generate and adopt a reference");
  });

  // @req SR-MIS-015
  it("merges stale reference binding into Contract check instead of reporting zero issues", async () => {
    seedConsistentDraft();
    validateSignabilityMock.mockResolvedValueOnce({
      scenarioId: "mission-current",
      valid: false,
      errorCount: 1,
      warningCount: 0,
      issues: [
        {
          severity: "error",
          code: "MISSION_REFERENCE_INPUT_MISMATCH",
          message:
            "The adopted reference does not match the current mission input; regenerate Page 2.9",
          field: "trajectory.activeGncReferenceMissionSha256",
        },
      ],
    } satisfies SimulationScenarioSignabilityReport);

    wrapper = mountPage();
    await clickRunCheck(wrapper);

    expect(wrapper.text()).toContain("MISSION_REFERENCE_INPUT_MISMATCH");
    expect(wrapper.text()).toContain(
      "does not match the current mission input",
    );
  });

  it("drains the selected vehicle pin before validating the persisted scenario", async () => {
    const m = seedConsistentDraft();
    const v = useVehicleStore();
    v.serverId = "veh-live";
    v.draft.name = "Live Rocket";
    m.draft.vehicleId = "veh-pinned";
    listVehiclesMock.mockResolvedValue([
      {
        id: "veh-pinned",
        ownerActor: "operator",
        draft: { name: "Pinned Rocket" },
        version: 1,
        parentVehicleId: null,
        variantOfRocketId: null,
        signedAt: "2026-07-11T00:00:00Z",
        signedBy: "operator",
        signedHash: "abc123",
        signedHashAlgorithmVersion: 1,
        signedManifest: null,
      },
    ]);
    const order: string[] = [];
    vi.mocked(m.flush).mockImplementation(async () => {
      order.push(`flush:${m.draft.vehicleId}`);
      return true;
    });
    validateSignabilityMock.mockImplementationOnce(async (id: string) => {
      order.push(`signability:${id}`);
      return passSignabilityReport();
    });

    wrapper = mountPage();
    await flushPromises();
    await clickRunCheck(wrapper);

    expect(order).toEqual(["flush:veh-pinned", "signability:mission-current"]);
    expect(m.draft.vehicleId).toBe("veh-pinned");
  });

  it("pins the live Stage-1 vehicle before the flush when no picker pin exists", async () => {
    const m = seedConsistentDraft();
    const v = useVehicleStore();
    v.serverId = "veh-linear-flow";
    expect(m.draft.vehicleId).toBeNull();
    vi.mocked(m.flush).mockImplementation(async () => {
      expect(m.draft.vehicleId).toBe("veh-linear-flow");
      return true;
    });

    wrapper = mountPage();
    await clickRunCheck(wrapper);

    expect(m.draft.vehicleId).toBe("veh-linear-flow");
    expect(validateSignabilityMock).toHaveBeenCalledWith("mission-current");
  });

  it("fails loud and skips validation when pending PATCHes cannot drain", async () => {
    const m = seedConsistentDraft();
    m.lastError = "PATCH rejected with 422";
    vi.mocked(m.flush).mockResolvedValue(false);

    wrapper = mountPage();
    await clickRunCheck(wrapper);

    expect(validateSignabilityMock).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain("pending scenario changes failed to save");
    expect(wrapper.text()).toContain("PATCH rejected with 422");
  });
});

// ---------------------------------------------------------------------------
// Finding B — readiness checklist mirrors _check_completeness (consistency row)
// ---------------------------------------------------------------------------
describe("Finding B — readiness consistency row (Rule #11 doc-drift)", () => {
  it("passes a validator that blocks a zero stationary radius immediately", async () => {
    const m = seedConsistentDraft();
    if (m.draft.target?.type === "stationary") {
      m.draft.target.radius_m = 0;
    }
    wrapper = mountPage();
    await wrapper.vm.$nextTick();

    const gate = wrapper.findComponent({ name: "ApprovalGate" });
    const validator = gate.props("validator") as (payload: unknown) => {
      ok: boolean;
      reason?: string;
    };
    const verdict = validator(m.draft);

    expect(verdict.ok).toBe(false);
    expect(verdict.reason).toMatch(/radius.*greater than 0/i);
  });

  it("feeds a failed server contract report into the ApprovalGate validator", async () => {
    const m = seedConsistentDraft();
    m.draft.success = {} as never;
    m.draft.trajectory = {
      activeGncReferenceHash: "a".repeat(64),
      activeGncReferenceCaseId: "mission_generated_reference",
      activeGncReferenceMissionSha256: "b".repeat(64),
      activeGncReferenceRuntimeAcceptance: {
        runtimeStatus: "accepted",
        verificationScope: "software_sil",
        hardwareValidationStatus: "hil_deferred",
      },
    } as never;
    validateSignabilityMock.mockResolvedValueOnce({
      scenarioId: "mission-current",
      valid: false,
      errorCount: 1,
      warningCount: 0,
      issues: [
        {
          severity: "error",
          code: "TARGET_RADIUS_INVALID",
          message: "stationary target radius must be greater than 0 m",
          field: "target.radius_m",
        },
      ],
    } satisfies SimulationScenarioSignabilityReport);

    wrapper = mountPage();
    await clickRunCheck(wrapper);

    const gate = wrapper.findComponent({ name: "ApprovalGate" });
    const validator = gate.props("validator") as (payload: unknown) => {
      ok: boolean;
      reason?: string;
    };
    const verdict = validator(m.draft);
    expect(verdict.ok).toBe(false);
    expect(verdict.reason).toContain("TARGET_RADIUS_INVALID");
  });

  it("keeps signing blocked after the contract endpoint rejects with HTTP 422", async () => {
    const m = seedConsistentDraft();
    m.draft.success = {} as never;
    m.draft.trajectory = {
      activeGncReferenceHash: "a".repeat(64),
      activeGncReferenceCaseId: "mission_generated_reference",
      activeGncReferenceMissionSha256: "b".repeat(64),
      activeGncReferenceRuntimeAcceptance: {
        runtimeStatus: "accepted",
        verificationScope: "software_sil",
        hardwareValidationStatus: "hil_deferred",
      },
    } as never;
    validateSignabilityMock.mockRejectedValueOnce({
      message: "Request failed with status code 422",
      response: {
        data: {
          detail: [
            {
              loc: ["body", "target", "stationary", "radius_m"],
              msg: "Input should be greater than 0",
              type: "greater_than",
            },
          ],
        },
      },
    });

    wrapper = mountPage();
    await clickRunCheck(wrapper);

    const gate = wrapper.findComponent({ name: "ApprovalGate" });
    const validator = gate.props("validator") as (payload: unknown) => {
      ok: boolean;
      reason?: string;
    };
    const verdict = validator(m.draft);
    expect(verdict.ok).toBe(false);
    expect(verdict.reason).toContain(
      "target.stationary.radius_m: Input should be greater than 0",
    );
  });

  it("shows the blocking banner for an inconsistent regime↔target", async () => {
    const m = useSimulationScenarioStore();
    m.draft.missionType = "data-collection";
    m.draft.launchSite = {
      country: null,
      siteName: "K",
      lat_deg: 24,
      lon_deg: 47,
      alt_m: 14,
    };
    m.draft.targetType = "stationary"; // data-collection requires `none` → 400

    wrapper = mountPage();
    await wrapper.vm.$nextTick();

    const blocking = wrapper.find('[data-testid="readiness-blocking-banner"]');
    expect(blocking.exists()).toBe(true);
    expect(blocking.text()).toContain("Target type valid for mission");
  });

  it("shows no blocking banner for a complete, consistent draft", async () => {
    seedConsistentDraft();
    wrapper = mountPage();
    await wrapper.vm.$nextTick();

    expect(
      wrapper.find('[data-testid="readiness-blocking-banner"]').exists(),
    ).toBe(false);
  });

  it("localizes mission readiness rows in Arabic", async () => {
    useI18n().setLocale("ar");

    wrapper = mountPage();
    await wrapper.vm.$nextTick();

    const text = wrapper.text();
    expect(text).toContain("نوع المُهِمَّة مختار");
    expect(text).toContain("موقع الإطلاق محدَّد");
    expect(text).toContain("نوع الهدف مختار");
    expect(text).not.toContain("Mission type chosen");
    expect(text).not.toContain("Launch site set");
    expect(text).not.toContain("Target type chosen");
  });

  it("localizes known launch-site preset names in the Arabic summary", async () => {
    useI18n().setLocale("ar");
    const m = seedConsistentDraft();
    m.draft.launchSite = {
      country: "YE",
      siteName: "Sanaa",
      lat_deg: 15.3694,
      lon_deg: 44.191,
      alt_m: 2250,
    };

    wrapper = mountPage();
    await wrapper.vm.$nextTick();

    const siteName = wrapper.find(
      '[data-testid="mission-review-launch-site-name"]',
    );
    expect(siteName.exists()).toBe(true);
    expect(siteName.text()).toBe("صنعاء");
    expect(siteName.text()).not.toContain("Sanaa");
    expect(m.draft.launchSite.siteName).toBe("Sanaa");
  });
});

// ---------------------------------------------------------------------------
// Finding C — the dead "optional items" advisory banner is removed
// ---------------------------------------------------------------------------
describe("Finding C — no dead advisory banner (Rule #22)", () => {
  it("never renders the advisory banner (every mission row is blocking)", async () => {
    // Empty draft (max gaps) is the case most likely to trip an advisory branch.
    useSimulationScenarioStore();
    wrapper = mountPage();
    await wrapper.vm.$nextTick();

    expect(
      wrapper.find('[data-testid="readiness-advisory-banner"]').exists(),
    ).toBe(false);
    // The blocking banner DOES show (3 mandatory items missing).
    expect(
      wrapper.find('[data-testid="readiness-blocking-banner"]').exists(),
    ).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// YAML provenance label (Rule #13 + #36 — preview, not the sealed bytes)
// ---------------------------------------------------------------------------
describe("YAML preview provenance", () => {
  it('shows "preview of the draft" when unsigned', async () => {
    seedConsistentDraft();
    wrapper = mountPage();
    await wrapper.vm.$nextTick();

    const note = wrapper.find('[data-testid="yaml-provenance-note"]');
    expect(note.exists()).toBe(true);
    expect(note.text()).toContain("preview of the draft");
  });
});

// ---------------------------------------------------------------------------
// J-MIS-RULE75-PIN — the sign hook pins the Stage-1 vehicle (Rule #75)
//
// `signMissionOnServer` (the ApprovalGate `:server-sign` hook) must set
// `mission.draft.vehicleId` from `useVehicleStore().serverId` BEFORE calling
// `signDraftServer`, so the backend can fold the vehicle's signed_hash into the
// mission manifest. Pre-fix `draft.vehicleId` was permanently null (no Stage-2
// vehicle picker — MOCK_DEBT::ui-orphan-stage2-vehicle-picker), so EVERY mission
// sign hit the Rule #75 422 after the create succeeded.
// ---------------------------------------------------------------------------
describe("J-MIS-RULE75-PIN — pins the Stage-1 vehicle id at sign time", () => {
  function grabServerSign(
    w: VueWrapper,
  ): (s: string) => Promise<{ ok: boolean; hash?: string; reason?: string }> {
    const gate = w.findComponent({ name: "ApprovalGate" });
    return gate.props("serverSign") as (
      s: string,
    ) => Promise<{ ok: boolean; hash?: string; reason?: string }>;
  }

  it("sets draft.vehicleId from useVehicleStore.serverId before signing", async () => {
    const m = seedConsistentDraft();
    const v = useVehicleStore();
    v.serverId = "veh-123";
    expect(m.draft.vehicleId).toBeNull();

    // Isolate the pin — stub the store sign so no network call fires.
    const signSpy = vi
      .spyOn(m, "signDraftServer")
      .mockResolvedValue({ signedHash: "abc123" } as never);

    wrapper = mountPage();
    const result = await grabServerSign(wrapper)("confirm");

    // The pin fired (and BEFORE signDraftServer ran).
    expect(m.draft.vehicleId).toBe("veh-123");
    expect(signSpy).toHaveBeenCalled();
    expect(result).toEqual({ ok: true, hash: "abc123" });
  });

  it("does not overwrite an already-pinned vehicleId", async () => {
    const m = seedConsistentDraft();
    m.draft.vehicleId = "already-pinned";
    const v = useVehicleStore();
    v.serverId = "veh-999";
    vi.spyOn(m, "signDraftServer").mockResolvedValue({
      signedHash: "h",
    } as never);

    wrapper = mountPage();
    await grabServerSign(wrapper)("confirm");

    expect(m.draft.vehicleId).toBe("already-pinned");
  });

  it("leaves vehicleId null when no vehicle exists and surfaces the backend reason", async () => {
    const m = seedConsistentDraft();
    const v = useVehicleStore();
    v.serverId = null;
    // The backend refuses (Rule #75); the now-clear reason lands in lastError.
    vi.spyOn(m, "signDraftServer").mockImplementation(async () => {
      m.lastError = "cannot sign: vehicle dependency not provided — Rule #75";
      return null;
    });

    wrapper = mountPage();
    const result = await grabServerSign(wrapper)("confirm");

    expect(m.draft.vehicleId).toBeNull();
    expect(result.ok).toBe(false);
    expect(result.reason).toContain("vehicle dependency not provided");
  });
});

// ---------------------------------------------------------------------------
// J-STAGE2-VEHICLE-PICKER — vehicle picker dropdown (Rule #75 UI closure)
// ---------------------------------------------------------------------------
describe("J-STAGE2-VEHICLE-PICKER — vehicle picker on Page 2.10", () => {
  it("renders the vehicle picker section", async () => {
    seedConsistentDraft();
    wrapper = mountPage();
    await flushPromises();
    expect(
      wrapper.find('[data-testid="vehicle-picker-section"]').exists(),
    ).toBe(true);
  });

  it("shows the empty-state message when no signed vehicles exist", async () => {
    seedConsistentDraft();
    listVehiclesMock.mockResolvedValue([]);
    wrapper = mountPage();
    await flushPromises();
    expect(wrapper.find('[data-testid="vehicle-picker-select"]').exists()).toBe(
      false,
    );
    expect(wrapper.text()).toContain("No signed vehicles");
  });

  it("renders a <select> with one <option> per signed vehicle", async () => {
    seedConsistentDraft();
    listVehiclesMock.mockResolvedValue([
      {
        id: "veh-a",
        ownerActor: "alice",
        draft: { name: "Rocket A" },
        version: 1,
        parentVehicleId: null,
        variantOfRocketId: null,
        signedAt: "2026-06-29T00:00:00Z",
        signedBy: "alice",
        signedHash: "abcdef1234567890",
        signedHashAlgorithmVersion: 1,
        signedManifest: null,
      },
      {
        id: "veh-b",
        ownerActor: "bob",
        draft: { name: "Rocket B" },
        version: 1,
        parentVehicleId: null,
        variantOfRocketId: null,
        signedAt: "2026-06-29T01:00:00Z",
        signedBy: "bob",
        signedHash: "fedcba0987654321",
        signedHashAlgorithmVersion: 1,
        signedManifest: null,
      },
    ]);
    wrapper = mountPage();
    await flushPromises();
    const select = wrapper.find('[data-testid="vehicle-picker-select"]');
    expect(select.exists()).toBe(true);
    const options = select.findAll("option");
    // 1 placeholder + 2 vehicles = 3 options
    expect(options.length).toBe(3);
    expect(options[1].text()).toContain("Rocket A");
    expect(options[2].text()).toContain("Rocket B");
  });

  it("selecting a vehicle sets mission.draft.vehicleId", async () => {
    const m = seedConsistentDraft();
    listVehiclesMock.mockResolvedValue([
      {
        id: "veh-a",
        ownerActor: "alice",
        draft: { name: "Rocket A" },
        version: 1,
        parentVehicleId: null,
        variantOfRocketId: null,
        signedAt: "2026-06-29T00:00:00Z",
        signedBy: "alice",
        signedHash: "abcdef1234567890",
        signedHashAlgorithmVersion: 1,
        signedManifest: null,
      },
    ]);
    wrapper = mountPage();
    await flushPromises();
    const select = wrapper.find('[data-testid="vehicle-picker-select"]');
    await select.setValue("veh-a");
    expect(m.draft.vehicleId).toBe("veh-a");
  });

  it("auto-selects the current vehicle from useVehicleStore.serverId", async () => {
    const m = seedConsistentDraft();
    const v = useVehicleStore();
    v.serverId = "veh-current";
    listVehiclesMock.mockResolvedValue([
      {
        id: "veh-current",
        ownerActor: "alice",
        draft: { name: "Current Rocket" },
        version: 1,
        parentVehicleId: null,
        variantOfRocketId: null,
        signedAt: "2026-06-29T00:00:00Z",
        signedBy: "alice",
        signedHash: "abcdef1234567890",
        signedHashAlgorithmVersion: 1,
        signedManifest: null,
      },
    ]);
    wrapper = mountPage();
    await flushPromises();
    expect(m.draft.vehicleId).toBe("veh-current");
  });

  it("shows the signed-at info when a vehicle is selected", async () => {
    seedConsistentDraft();
    listVehiclesMock.mockResolvedValue([
      {
        id: "veh-a",
        ownerActor: "alice",
        draft: { name: "Rocket A" },
        version: 1,
        parentVehicleId: null,
        variantOfRocketId: null,
        signedAt: "2026-06-29T00:00:00Z",
        signedBy: "alice",
        signedHash: "abcdef1234567890",
        signedHashAlgorithmVersion: 1,
        signedManifest: null,
      },
    ]);
    wrapper = mountPage();
    await flushPromises();
    const select = wrapper.find('[data-testid="vehicle-picker-select"]');
    await select.setValue("veh-a");
    const info = wrapper.find('[data-testid="vehicle-picker-info"]');
    expect(info.exists()).toBe(true);
    expect(info.text()).toContain("2026-06-29");
  });
});
