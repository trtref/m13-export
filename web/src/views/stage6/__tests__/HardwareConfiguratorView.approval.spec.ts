// @vitest-environment jsdom
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as approvalsApi from "@/api/approvals";
import ApprovalGate from "@/components/ApprovalGate.vue";
import { useI18n } from "@/i18n/useI18n";
import type { ServerSignResult } from "@/lib/signResult";
import { useDependenciesStore } from "@/stores/useDependenciesStore";
import { useHardwareStore } from "@/stores/useHardwareStore";
import type { HardwareConfigurationRecord } from "@/types/hardwareConfiguration";
import HardwareConfiguratorView from "@/views/stage6/HardwareConfiguratorView.vue";

const approvalApiMock = vi.hoisted(() => ({
  requestChallenge: vi.fn(async () => ({
    challenge: "hardware-challenge",
    expiresAt: 1_700_000_000,
    assertion: "signed-hardware-intent",
  })),
  submitApproval: vi.fn(async () => ({ ok: true })),
}));

const routerMock = vi.hoisted(() => ({
  query: { mode: "review", configurationId: "hwcfg-signed" },
  push: vi.fn(),
  replace: vi.fn(),
}));

vi.mock("@/api/approvals", () => approvalApiMock);

vi.mock("@/lib/hash", () => ({
  hashArtifact: vi.fn(async () => "client-hardware-approval-snapshot"),
  softSign: vi.fn(async () => "soft-signature"),
  sha256: vi.fn(async (value: string) => `sha:${value}`),
}));

vi.mock("vue-router", () => ({
  useRoute: () => ({ query: routerMock.query }),
  useRouter: () => ({
    push: routerMock.push,
    replace: routerMock.replace,
  }),
}));

const SEALED_HASH = "server-canonical-hardware-hash";

function signedRecord(): HardwareConfigurationRecord {
  return {
    configuration_id: "hwcfg-signed",
    owner_actor: "operator",
    version: 7,
    configuration: {
      schema_version: 2,
      configuration_purpose: "flight",
      identity: {
        vehicle_id: "vehicle-1",
        vehicle_signed_hash: "vehicle-hash",
      },
      board: {
        component_id: "board/canonical",
        board_profile: "mcu",
        variant_id: null,
      },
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
    configuration_hash: "configuration-hash-7",
    topology_fingerprint: "topology-hash-7",
    catalog_snapshot_sha256: "catalog-hash-7",
    created_at: "2026-07-21T00:00:00Z",
    updated_at: "2026-07-21T00:10:00Z",
    supersedes_configuration_id: null,
    archived_at: null,
    archived_by: null,
    // Deliberately absent: a sealed record is no longer eligible for the
    // pre-seal readiness predicate, yet ApprovalGate must reuse its hash.
    validation_result: null,
    build_result: null,
    signed_at: "2026-07-21T00:10:00Z",
    signed_by: "operator",
    signed_hash: SEALED_HASH,
    signature_b64: "server-signature",
    signed_manifest: null,
  };
}

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  localStorage.clear();
  setActivePinia(createPinia());
  useI18n().setLocale("en");
  vi.clearAllMocks();
  approvalApiMock.requestChallenge.mockResolvedValue({
    challenge: "hardware-challenge",
    expiresAt: 1_700_000_000,
    assertion: "signed-hardware-intent",
  });
  approvalApiMock.submitApproval.mockResolvedValue({ ok: true });
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("HardwareConfiguratorView sealed-record approval", () => {
  it("reuses the sealed server hash and reaches the approvals API", async () => {
    const record = signedRecord();
    const store = useHardwareStore();
    store.activeConfiguration = record;
    store.activeEtag = '"hwcfg-signed-v7"';
    store.configurations = [record];

    vi.spyOn(store, "initialiseWorkspace").mockResolvedValue(undefined);
    vi.spyOn(store, "startCrossTabSync").mockReturnValue(vi.fn());
    const signConfiguration = vi
      .spyOn(store, "signConfiguration")
      .mockResolvedValue(null);

    const dependencies = useDependenciesStore();
    dependencies.commitArtifact("vehicle", "vehicle-hash");
    dependencies.signArtifact(
      "vehicle",
      "operator",
      "vehicle-signature",
      "client-vehicle-hash",
    );

    wrapper = mount(HardwareConfiguratorView, {
      global: {
        stubs: {
          HardwareTopologyCanvas: true,
        },
      },
    });
    await flushPromises();

    expect(
      wrapper
        .get('[data-testid="configuration-purpose-control"]')
        .attributes("disabled"),
    ).toBeDefined();
    expect(
      (
        wrapper.get('[data-testid="configuration-purpose-flight"]')
          .element as HTMLInputElement
      ).disabled,
    ).toBe(true);
    expect(
      wrapper
        .get('[data-testid="configuration-purpose-safety-disclosure"]')
        .text(),
    ).toContain("Signed record · read-only");

    const gate = wrapper.getComponent(ApprovalGate);
    const serverSign = gate.props("serverSign") as (
      summary: string,
    ) => Promise<ServerSignResult>;
    await expect(serverSign("Approve signed hardware")).resolves.toEqual({
      ok: true,
      hash: SEALED_HASH,
    });

    await gate.get('input[type="checkbox"]').setValue(true);
    await flushPromises();
    await gate.get("button").trigger("click");
    await flushPromises();

    expect(signConfiguration).not.toHaveBeenCalled();
    expect(approvalsApi.requestChallenge).toHaveBeenCalledWith(
      expect.objectContaining({
        stageId: "hardware",
        pageNumber: "6",
        artifactHash: SEALED_HASH,
        summary: expect.any(String),
        verdictSnapshot: expect.any(Object),
      }),
    );
    expect(approvalsApi.submitApproval).toHaveBeenCalledWith(
      expect.objectContaining({
        stageId: "hardware",
        artifactHash: SEALED_HASH,
        verdictSnapshot: expect.objectContaining({
          configurationId: "hwcfg-signed",
          signedHash: SEALED_HASH,
          findings: [],
          waivers: [],
        }),
      }),
    );
    expect(dependencies.get("hardware")).toMatchObject({
      status: "approved",
      contentHash: SEALED_HASH,
    });
  });
});
