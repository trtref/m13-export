// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Page 2.10 — Verify sign provenance (J-R7.RULE67.MISSIONS-UI).
//
// Closes MOCK_DEBT::ui-orphan-missions-verify-sign-provenance: the
// `verifySimulationScenarioSignProvenance` API wrapper shipped + was wire-tested in
// J-R7.RULE67.MISSIONS but had no Vue caller (Rule #49 orphan). These mount
// the real page and assert the operator-facing surface:
//
//   * gated — the section is HIDDEN until the mission is server-signed
//     (the manifest the probe re-checks is only captured at sign time);
//   * ok    — a green badge renders when the backend reports `ok=true`;
//   * drift — the reason string renders when `ok=false`;
//   * wire  — the click calls `verifySimulationScenarioSignProvenance(serverId)`.
//
// Pattern follows page210_review.mount.spec.ts (ApprovalGate stubbed — the
// gate needs router + approvals API and is out of scope here).
//
// @req SR-UX-WIZARD-REVIEW-001 · Rule #67 · Rule #49
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, flushPromises, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

import Page210Review from "@/views/stage2/Page210Review.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useI18n } from "@/i18n/useI18n";
import type { ProvenanceVerification } from "@/api/simulationScenarios";

const { verifyMock } = vi.hoisted(() => ({ verifyMock: vi.fn() }));
vi.mock("@/api/simulationScenarios", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/simulationScenarios")>();
  return { ...actual, verifySimulationScenarioSignProvenance: verifyMock };
});

function ok(): ProvenanceVerification {
  return {
    ok: true,
    reason: null,
    catalogId: null,
    capturedRootSha256: "a".repeat(64),
    currentRootSha256: "a".repeat(64),
    drift: [],
  };
}

function drifted(): ProvenanceVerification {
  return {
    ok: false,
    reason: "server_version changed: '1.0.0' -> '1.1.0'",
    catalogId: null,
    capturedRootSha256: "a".repeat(64),
    currentRootSha256: "b".repeat(64),
    drift: [],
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
  return mount(Page210Review, {
    global: {
      stubs: {
        ApprovalGate: {
          name: "ApprovalGate",
          template: '<div data-testid="approval-gate-stub" />',
          props: ["stageId", "payload", "pageNumber", "summary", "serverSign"],
        },
      },
    },
  });
}

describe("Page 2.10 verify sign provenance", () => {
  it("hides the provenance surface until the mission is signed", () => {
    wrapper = mountPage();
    expect(
      wrapper.find('[data-testid="sign-provenance-section"]').exists(),
    ).toBe(false);
  });

  it("renders the surface + a green badge when provenance is intact", async () => {
    const m = useSimulationScenarioStore();
    m.serverId = "m-ok";
    m.signedAt = "2026-06-19T00:00:00Z";
    verifyMock.mockResolvedValue(ok());

    wrapper = mountPage();
    expect(
      wrapper.find('[data-testid="sign-provenance-section"]').exists(),
    ).toBe(true);

    await wrapper
      .find('[data-testid="verify-sign-provenance-button"]')
      .trigger("click");
    await flushPromises();

    expect(verifyMock).toHaveBeenCalledWith("m-ok");
    expect(wrapper.find('[data-testid="prov-ok-badge"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="prov-drift"]').exists()).toBe(false);
  });

  it("renders the drift reason when the sealed manifest drifted", async () => {
    const m = useSimulationScenarioStore();
    m.serverId = "m-drift";
    m.signedAt = "2026-06-19T00:00:00Z";
    verifyMock.mockResolvedValue(drifted());

    wrapper = mountPage();
    await wrapper
      .find('[data-testid="verify-sign-provenance-button"]')
      .trigger("click");
    await flushPromises();

    expect(wrapper.find('[data-testid="prov-drift"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="prov-reason"]').text()).toContain(
      "server_version changed",
    );
    expect(wrapper.find('[data-testid="prov-ok-badge"]').exists()).toBe(false);
  });
});
