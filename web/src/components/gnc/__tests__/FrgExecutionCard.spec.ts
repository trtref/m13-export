// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
//
// J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3) — FrgExecutionCard renders the
// execution-derived reserve identity read-only (Rule #36/#57/#73/#89).
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import FrgExecutionCard from "@/components/gnc/FrgExecutionCard.vue";
import type { FrgExecution } from "@/types/gnc";

function frgExecution(overrides: Partial<FrgExecution> = {}): FrgExecution {
  return {
    requested_mode: "fused_reserve",
    executed_mode: "fused_reserve",
    topology: "FusedDirectFin",
    authority_owner: "fused_gnc_core",
    has_fin_cmd_direct: true,
    direct_fin_sample_count: 240,
    gnc_sample_count: 240,
    verified_from_trace: true,
    frg_config_hash: "a".repeat(64),
    reference_package_artifact_sha256: "b".repeat(64),
    core_name: "fused-reserve",
    core_output_domain: "DirectFin",
    core_output_composition: "Single",
    core_contract_verified: true,
    ...overrides,
  };
}

describe("FrgExecutionCard", () => {
  it("renders nothing on a non-fused run (Rule #36)", () => {
    const wrapper = mount(FrgExecutionCard, {
      props: { frgExecution: null },
    });
    expect(wrapper.find('[data-testid="frg-execution-card"]').exists()).toBe(
      false,
    );
  });

  it("shows a Verified execution verdict when the identity is fully proven", () => {
    const wrapper = mount(FrgExecutionCard, {
      props: { frgExecution: frgExecution() },
    });
    expect(wrapper.find('[data-testid="frg-execution-card"]').exists()).toBe(
      true,
    );
    expect(wrapper.get('[data-testid="frg-execution-verdict"]').text()).toBe(
      "Verified execution",
    );
    // Core identity read back from the executed instance.
    const core = wrapper.get('[data-testid="frg-execution-core"]').text();
    expect(core).toContain("fused-reserve");
    expect(core).toContain("DirectFin");
    expect(core).toContain("contract verified");
    // Direct-fin authority tick counts from the trace.
    expect(wrapper.get('[data-testid="frg-execution-fins"]').text()).toContain(
      "240 / 240",
    );
  });

  it("shows Unverified when the executed core contract is not verified", () => {
    const wrapper = mount(FrgExecutionCard, {
      props: { frgExecution: frgExecution({ core_contract_verified: false }) },
    });
    expect(wrapper.get('[data-testid="frg-execution-verdict"]').text()).toBe(
      "Unverified",
    );
  });

  it("flags a requested/executed mode mismatch and stays Unverified", () => {
    const wrapper = mount(FrgExecutionCard, {
      props: { frgExecution: frgExecution({ executed_mode: "separated" }) },
    });
    expect(wrapper.get('[data-testid="frg-execution-modes"]').text()).toContain(
      "mismatch",
    );
    expect(wrapper.get('[data-testid="frg-execution-verdict"]').text()).toBe(
      "Unverified",
    );
  });
});
