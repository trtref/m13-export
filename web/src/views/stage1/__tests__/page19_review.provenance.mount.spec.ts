// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Page 1.9 — Verify vehicle sign provenance (J-R7.RULE67.2).
//
// Closes MOCK_DEBT::ui-orphan-vehicles-verifyVehicleProvenance: the
// `verifyVehicleProvenance` API wrapper shipped + was wire-tested but had no
// Vue caller (Rule #49 orphan). These mount the real page and assert the
// operator-facing surface:
//
//   * gated — the section is HIDDEN until the vehicle is server-signed
//     (the catalog snapshot the probe re-clones is only captured at sign);
//   * ok    — a green badge renders when the backend reports `ok=true`;
//   * drift — the reason + per-file drift table render when `ok=false`;
//   * wire  — the click calls `verifyVehicleProvenance(serverId)`.
//
// Mock setup mirrors Page19Review.mount.spec.ts (the WASM composables are
// stubbed inert so no engine loads) plus a `verifyVehicleProvenance` spy.
//
// @req SR-UX-WIZARD-REVIEW-001 · Rule #67 · Rule #49
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, flushPromises, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { computed, ref, readonly } from "vue";

import Page19Review from "@/views/stage1/Page19Review.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";
import {
  designFeedbackKey,
  type DesignFeedback,
} from "@/lib/wasm/useDesignFeedback";
import { useI18n } from "@/i18n/useI18n";
import type { ProvenanceVerification } from "@/api/vehicles";

// ---------------------------------------------------------------------------
// Heavy / network deps stubbed so the mount stays fast + deterministic.
// ---------------------------------------------------------------------------
const { verifyMock } = vi.hoisted(() => ({ verifyMock: vi.fn() }));
vi.mock("@/api/vehicles", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/vehicles")>();
  return { ...actual, verifyVehicleProvenance: verifyMock };
});

vi.mock("@/composers/controlAuthority", () => ({
  evaluateControlAuthorityForDraftSync: vi.fn(() => null),
  warmUpControlAuthority: () => {},
}));
vi.mock("@/composers/qEnvelope", () => ({
  evaluateQEnvelopeSync: () => null,
  qClassDescription: () => "",
  qClassLabel: () => "",
  qVerdictLabel: () => "",
  warmUpQEnvelope: () => {},
  QEnvelopeVerdict: { Safe: 0, Marginal: 1, Danger: 2, NotEvaluated: 3 },
  StructuralClass: { Hobby: 0 },
  STRUCTURAL_CLASSES: [0],
}));
vi.mock("@/composers/couplingRules", () => ({
  evaluateCouplingsSync: () => [],
  warmUpCouplingRules: () => {},
}));
vi.mock("@/api/templateValidator", () => ({
  validateTemplate: vi.fn(),
}));
vi.mock("@/composables/useStructuralClassPreference", () => ({
  useStructuralClassPreference: () => ref(0),
}));

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------
function makeMockFeedback(): DesignFeedback {
  return {
    staticMarginFull: readonly(ref(null)),
    staticMarginDry: readonly(ref(null)),
    twRatioLiftoff: readonly(ref(null)),
    twRatioBurnout: readonly(ref(null)),
    ballistic: readonly(ref(null)),
    trimLd: readonly(ref(null)),
    launchAngleDeg: readonly(ref(90)),
    isReady: readonly(ref(false)),
    update: vi.fn(),
  } as unknown as DesignFeedback;
}

function ok(vehicleId: string, signedHash: string): ProvenanceVerification {
  return {
    artifactId: vehicleId,
    artifactVersion: 2,
    artifactHash: signedHash,
    ok: true,
    reason: null,
    catalogId: "cat-1",
    capturedRootSha256: "a".repeat(64),
    currentRootSha256: "a".repeat(64),
    drift: [],
  };
}

function drifted(vehicleId: string, signedHash: string): ProvenanceVerification {
  return {
    artifactId: vehicleId,
    artifactVersion: 2,
    artifactHash: signedHash,
    ok: false,
    reason: "catalog root changed since sign",
    catalogId: "cat-1",
    capturedRootSha256: "a".repeat(64),
    currentRootSha256: "b".repeat(64),
    drift: [
      {
        path: "rockets/falcon/aero.yaml",
        changeKind: "modified",
        capturedSha256: "a".repeat(64),
        currentSha256: "b".repeat(64),
      },
      {
        path: "rockets/falcon/extra.yaml",
        changeKind: "added",
        capturedSha256: null,
        currentSha256: "c".repeat(64),
      },
    ],
  };
}

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  vi.clearAllMocks();
  useI18n().setLocale("en");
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
  return mount(Page19Review, {
    global: {
      provide: {
        [designFeedbackKey as symbol]: makeMockFeedback(),
        wizardSigned: computed(() => false),
        draftDiff: {
          hasModifications: ref(false),
          count: ref(0),
          entries: ref([]),
        },
      },
      stubs: {
        ApprovalGate: {
          name: "ApprovalGate",
          template: '<div data-testid="approval-gate-stub" />',
          props: [
            "stageId",
            "payload",
            "pageNumber",
            "summary",
            "serverSign",
            "serverOwnsApproval",
          ],
        },
        WizardPageHeader: {
          name: "WizardPageHeader",
          template: '<div data-testid="page-header-stub"><slot /></div>',
          props: ["page", "title"],
        },
        EstimateBadge: {
          name: "EstimateBadge",
          template: '<span data-testid="estimate-badge" />',
          props: ["label", "budgetPct", "truthSource"],
        },
      },
    },
  });
}

describe("Page 1.9 verify vehicle provenance (J-R7.RULE67.2)", () => {
  it("hides the provenance surface until the vehicle is signed", () => {
    wrapper = mountPage();
    expect(
      wrapper.find('[data-testid="vehicle-provenance-section"]').exists(),
    ).toBe(false);
  });

  it("renders the surface + a green badge when provenance is intact", async () => {
    const v = useVehicleStore();
    v.serverId = "veh-ok";
    v.serverVersion = 2;
    v.signedAt = "2026-06-19T00:00:00Z";
    v.signedHash = "ok-hash";
    verifyMock.mockResolvedValue(ok("veh-ok", "ok-hash"));

    wrapper = mountPage();
    expect(
      wrapper.find('[data-testid="vehicle-provenance-section"]').exists(),
    ).toBe(true);

    await wrapper
      .find('[data-testid="verify-vehicle-provenance-button"]')
      .trigger("click");
    await flushPromises();

    expect(verifyMock).toHaveBeenCalledWith("veh-ok");
    expect(
      wrapper.find('[data-testid="vehicle-prov-ok-badge"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="vehicle-prov-drift"]').exists()).toBe(
      false,
    );
  });

  it("renders the drift reason + per-file table when the snapshot drifted", async () => {
    const v = useVehicleStore();
    v.serverId = "veh-drift";
    v.serverVersion = 2;
    v.signedAt = "2026-06-19T00:00:00Z";
    v.signedHash = "drift-hash";
    verifyMock.mockResolvedValue(drifted("veh-drift", "drift-hash"));

    wrapper = mountPage();
    await wrapper
      .find('[data-testid="verify-vehicle-provenance-button"]')
      .trigger("click");
    await flushPromises();

    expect(wrapper.find('[data-testid="vehicle-prov-drift"]').exists()).toBe(
      true,
    );
    const table = wrapper.find('[data-testid="vehicle-prov-drift-table"]');
    expect(table.exists()).toBe(true);
    expect(table.text()).toContain("rockets/falcon/aero.yaml");
    expect(table.text()).toContain("rockets/falcon/extra.yaml");
    expect(table.text().toLowerCase()).toContain("modified");
    expect(table.text().toLowerCase()).toContain("added");
    expect(
      wrapper.find('[data-testid="vehicle-prov-ok-badge"]').exists(),
    ).toBe(false);
  });

  it("surfaces the backend error without rendering a badge", async () => {
    const v = useVehicleStore();
    v.serverId = "veh-err";
    v.serverVersion = 2;
    v.signedAt = "2026-06-19T00:00:00Z";
    v.signedHash = "err-hash";
    verifyMock.mockRejectedValue(new Error("network down"));

    wrapper = mountPage();
    await wrapper
      .find('[data-testid="verify-vehicle-provenance-button"]')
      .trigger("click");
    await flushPromises();

    const err = wrapper.find('[data-testid="vehicle-prov-error"]');
    expect(err.exists()).toBe(true);
    expect(err.text()).toContain("network down");
    expect(
      wrapper.find('[data-testid="vehicle-prov-ok-badge"]').exists(),
    ).toBe(false);
  });

  it("discards an old green result when the vehicle identity changes", async () => {
    const v = useVehicleStore();
    v.serverId = "veh-a";
    v.serverVersion = 2;
    v.signedAt = "2026-06-19T00:00:00Z";
    v.signedHash = "hash-a";
    verifyMock.mockResolvedValue(ok("veh-a", "hash-a"));
    wrapper = mountPage();
    await wrapper.find('[data-testid="verify-vehicle-provenance-button"]').trigger("click");
    await flushPromises();
    expect(wrapper.find('[data-testid="vehicle-prov-ok-badge"]').exists()).toBe(true);

    v.serverId = "veh-b";
    v.serverVersion = 1;
    v.signedHash = "hash-b";
    await flushPromises();
    expect(wrapper.find('[data-testid="vehicle-prov-ok-badge"]').exists()).toBe(false);
  });

  it("rejects a provenance response bound to another signed vehicle", async () => {
    const v = useVehicleStore();
    v.serverId = "veh-current";
    v.serverVersion = 2;
    v.signedAt = "2026-06-19T00:00:00Z";
    v.signedHash = "current-hash";
    verifyMock.mockResolvedValue(ok("veh-other", "other-hash"));
    wrapper = mountPage();
    await wrapper.find('[data-testid="verify-vehicle-provenance-button"]').trigger("click");
    await flushPromises();
    expect(wrapper.find('[data-testid="vehicle-prov-ok-badge"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="vehicle-prov-error"]').text()).toContain("identity");
  });
});
