// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/verify/__tests__/run_report_export_pdf.spec.ts
//
// J-REPORT-DISP Work B/C — export button reach + wire contract.

import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import type { Component } from "vue";

vi.mock("@/api/sim", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/sim")>();
  return {
    ...actual,
    downloadFlightReportPdf: vi.fn(),
  };
});

import { downloadFlightReportPdf } from "@/api/sim";
import { useSimStore } from "@/stores/useSimStore";
import type { RunVerdict } from "@/types/sim";

let RunReportPanels: Component;

function verdict(over: Partial<RunVerdict> = {}): RunVerdict {
  return {
    status: "pass",
    startedAt: null,
    envelope: {
      peak_q_pa: 1,
      max_q_pa_configured: 2,
      peak_range_m: 100,
      peak_altitude_m: 50,
      peak_lateral_m: 0,
      violated: false,
      violation_reason: "",
    },
    ...over,
  } as unknown as RunVerdict;
}

beforeEach(async () => {
  setActivePinia(createPinia());
  vi.mocked(downloadFlightReportPdf).mockReset();
  RunReportPanels = (await import("../RunReportPanels.vue")).default;
});

describe("RunReportPanels — flight report PDF export (Work B/C)", () => {
  it("renders the immutable GNC execution identity beside the report KPIs", () => {
    const sim = useSimStore();
    sim.draft.verdict = verdict();
    sim.lastRunResponse = {
      preset: "Qabthah1",
      reliable: true,
      run_snapshot: {
        gnc_execution: {
          closed_loop: true,
          mode: "separated",
          derived_from_mission_type: false,
          navigation_backend: "chain",
          navigation_chain_stages: [
            { backend: "ekf15", phase: "boost", enabled: true },
            { backend: "ukf15", phase: "coast", enabled: true },
          ],
          guidance_source: "program",
          guidance_laws: ["pitch-program", "apn"],
          control_backend: "pid-cascade",
          allocation_backend: "fins",
        },
      },
    } as never;

    const wrapper = mount(RunReportPanels);
    expect(wrapper.get('[data-testid="report-gnc-navigation"]').text()).toBe(
      "chain · 2",
    );
    expect(wrapper.get('[data-testid="report-gnc-guidance"]').text()).toBe(
      "pitch-program → apn",
    );
    expect(wrapper.get('[data-testid="report-gnc-control"]').text()).toBe(
      "pid-cascade",
    );
    expect(wrapper.get('[data-testid="report-gnc-allocation"]').text()).toBe(
      "fins",
    );
  });

  it("shows the export button only when lastRunResponse is present", async () => {
    const sim = useSimStore();
    sim.draft.verdict = verdict();

    const w1 = mount(RunReportPanels);
    expect(w1.find('[data-testid="export-flight-report-pdf"]').exists()).toBe(
      false,
    );

    sim.lastRunResponse = { preset: "Qabthah1", reliable: true } as never;
    const w2 = mount(RunReportPanels);
    expect(w2.find('[data-testid="export-flight-report-pdf"]').exists()).toBe(
      true,
    );
  });

  it("calls downloadFlightReportPdf with the verbatim RunResponse", async () => {
    const sim = useSimStore();
    const run = {
      preset: "Qabthah1",
      reliable: true,
      history: [],
      run_snapshot: {
        vehicle_id: "vehicle-at-run",
        signed_vehicle_hash: "a".repeat(64),
        catalog_snapshot_sha256: "b".repeat(64),
      },
    } as never;
    sim.lastRunResponse = run;
    sim.draft.verdict = verdict();

    vi.mocked(downloadFlightReportPdf).mockResolvedValue({
      blob: new Blob(["%PDF-"], { type: "application/pdf" }),
      filename: "Qabthah1_flight_report.pdf",
      canonicalSha256: "a".repeat(64),
    });

    const wrapper = mount(RunReportPanels);
    await wrapper
      .find('[data-testid="export-flight-report-pdf"]')
      .trigger("click");
    await flushPromises();

    expect(downloadFlightReportPdf).toHaveBeenCalledTimes(1);
    expect(downloadFlightReportPdf).toHaveBeenCalledWith(
      expect.objectContaining({
        run,
        provenance: {
          vehicle_id: "vehicle-at-run",
          signed_vehicle_hash: "a".repeat(64),
          catalog_snapshot_sha: "b".repeat(64),
        },
      }),
    );
  });
});
