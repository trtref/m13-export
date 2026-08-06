// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { flushPromises, mount } from "@vue/test-utils";

import * as mcapApi from "@/api/mcap";
import * as rocketsApi from "@/api/rockets";
import ExternalFlightImporter from "@/components/playground/ExternalFlightImporter.vue";
import { useSimStore } from "@/stores/useSimStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import type { RocketSpec } from "@/types/rocket";

function catalogSpec(): RocketSpec {
  const diameter = 0.13;
  return {
    id: "catalog-rocket",
    name: "Catalog Rocket",
    mass_dry_kg: 10,
    propellant_mass_kg: 2,
    cg_dry_body_m: [0.5, 0, 0],
    cg_propellant_body_m: [0.6, 0, 0],
    inertia_dry_kgm2: [0.04, 1, 1],
    inertia_full_kgm2: [0.05, 1.2, 1.2],
    ref_diameter_m: diameter,
    ref_length_m: 2,
    ref_area_m2: Math.PI * (diameter / 2) ** 2,
    nozzle_exit_area_m2: 0.001,
    wall_thickness_m: 0.002,
    config_type: "X",
    fin_location: "tail",
    num_stages: 1,
    nose: { type: "ogive", length_m: 0.3, base_radius_m: diameter / 2 },
    body: { length_m: 1.7, radius_m: diameter / 2 },
    tailFins: null,
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 0.5,
      case_radius_m: 0.06,
      exit_radius_m: 0.02,
      throat_radius_m: 0.01,
      length_m: 0.1,
    },
  };
}

function runResponse(vehicleId: string | null = null) {
  return {
    preset: "external-recording",
    duration: 1,
    steps: 2,
    final_time: 1,
    max_altitude: 100,
    flight_phase_final: 2,
    history: [
      {
        t: 0,
        pos_ned: [0, 0, 0],
        vel_ned: [0, 0, 0],
        quat: [1, 0, 0, 0],
        altitude: 0,
        dynamic_pressure: 0,
        thrust: 20,
        flight_phase: 0,
      },
      {
        t: 1,
        pos_ned: [10, 0, -100],
        vel_ned: [10, 0, -5],
        quat: [1, 0, 0, 0],
        altitude: 100,
        dynamic_pressure: 12,
        thrust: 0,
        flight_phase: 2,
      },
    ],
    run_snapshot: {
      request_hash: "external-hash",
      vehicle_draft_version: null,
      mission_draft_version: null,
      captured_at: "2026-07-13T12:00:00Z",
      vehicle_id: vehicleId,
    },
    warnings: [],
  };
}

async function chooseRunResponse(payload: unknown): Promise<void> {
  const input = document.querySelector(
    '[data-testid="external-flight-run-response-input"]',
  ) as HTMLInputElement;
  const file = {
    name: "external-flight.json",
    text: vi.fn().mockResolvedValue(JSON.stringify(payload)),
  } as unknown as File;
  Object.defineProperty(input, "files", { configurable: true, value: [file] });
  input.dispatchEvent(new Event("change", { bubbles: true }));
  await flushPromises();
}

const archive = {
  archive_id: "archive-7",
  label: "Range flight 7",
  profile: "external",
  library: "test",
  created_at: "2026-07-13T12:00:00Z",
  finalized_at: "2026-07-13T12:01:00Z",
  is_open: false,
  message_count: 12,
  schema_count: 1,
  channel_count: 1,
  duration_ns: 1_000_000_000,
  bytes_on_disk: 2048,
};

const mountImporter = () =>
  mount(ExternalFlightImporter, {
    attachTo: document.body,
    props: {
      launchSite: { lat_deg: 15.3694, lon_deg: 44.191, alt_m: 2250 },
    },
  });

beforeEach(() => {
  setActivePinia(createPinia());
  document.body.innerHTML = "";
  vi.spyOn(mcapApi, "listArchives").mockResolvedValue({ archives: [archive] });
  vi.spyOn(rocketsApi, "fetchRockets").mockResolvedValue([
    {
      id: "catalog-rocket",
      display_name: "Catalog Rocket",
      kind: "single_stage",
      stages: ["stage-1"],
      mass_dry_kg: 10,
      length_m: 2,
    },
  ]);
});

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

describe("ExternalFlightImporter", () => {
  it("exposes a first-class action and an accessible Escape-close dialog", async () => {
    const wrapper = mountImporter();
    const action = wrapper.get('[data-testid="cinema-external-flight-action"]');
    expect(action.attributes("aria-haspopup")).toBe("dialog");
    expect(action.attributes("aria-expanded")).toBe("false");

    await action.trigger("click");
    await flushPromises();

    const dialog = document.querySelector('[data-testid="external-flight-dialog"]');
    expect(dialog?.getAttribute("role")).toBe("dialog");
    expect(dialog?.getAttribute("aria-modal")).toBe("true");
    expect(document.activeElement?.getAttribute("aria-label")).toBeTruthy();
    expect(wrapper.get('[data-testid="cinema-external-flight-action"]').attributes("aria-expanded")).toBe("true");

    document
      .querySelector('[data-testid="external-flight-dialog-backdrop"]')
      ?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await flushPromises();

    expect(document.querySelector('[data-testid="external-flight-dialog"]')).toBeNull();
    expect(wrapper.get('[data-testid="cinema-external-flight-action"]').attributes("aria-expanded")).toBe("false");
    wrapper.unmount();
  });

  it("surfaces archive failures inline and preserves the active replay", async () => {
    vi.spyOn(mcapApi, "getArchive").mockRejectedValue(new Error("archive unavailable"));
    vi.spyOn(mcapApi, "fetchAllRecords").mockRejectedValue(new Error("records unavailable"));
    const sim = useSimStore();
    sim.runMockPreview();
    const telemetryBefore = sim.telemetry;
    const wrapper = mountImporter();

    await wrapper.get('[data-testid="cinema-external-flight-action"]').trigger("click");
    await flushPromises();
    const load = document.querySelector(
      '[data-testid="external-flight-load-archive"]',
    ) as HTMLButtonElement;
    expect(load.disabled).toBe(false);
    load.click();
    await flushPromises();

    const error = document.querySelector('[data-testid="external-flight-error"]');
    expect(error?.getAttribute("role")).toBe("alert");
    expect(error?.textContent).toMatch(/archive unavailable|records unavailable/);
    expect(sim.telemetry).toBe(telemetryBefore);
    wrapper.unmount();
  });

  it("only advertises the production-backed file formats", async () => {
    const wrapper = mountImporter();
    await wrapper.get('[data-testid="cinema-external-flight-action"]').trigger("click");
    await flushPromises();
    const responseInput = document.querySelector(
      '[data-testid="external-flight-run-response-input"]',
    ) as HTMLInputElement;
    const archiveInput = document.querySelector(
      '[data-testid="external-flight-archive-upload-input"]',
    ) as HTMLInputElement;
    expect(responseInput.accept).toContain(".json");
    expect(archiveInput.accept).toContain(".csv");
    expect(archiveInput.accept).toContain(".jsonl");
    expect(`${responseInput.accept} ${archiveInput.accept}`).not.toMatch(
      /ulog|tlog|ros/i,
    );
    wrapper.unmount();
  });

  it("keeps a validated candidate local until View flight and snapshots the explicit vehicle choice", async () => {
    const sim = useSimStore();
    const vehicle = useVehicleStore();
    vehicle.draft.name = "Stage 1 authored vehicle";
    sim.runMockPreview();
    const telemetryBefore = sim.telemetry;
    const wrapper = mountImporter();

    await wrapper.get('[data-testid="cinema-external-flight-action"]').trigger("click");
    await flushPromises();
    await chooseRunResponse(runResponse());

    expect(document.querySelector('[data-testid="external-flight-visual-step"]')).not.toBeNull();
    expect(sim.telemetry).toBe(telemetryBefore);
    expect(sim.externalReplaySource).toBeNull();
    const view = document.querySelector(
      '[data-testid="external-flight-view"]',
    ) as HTMLButtonElement;
    expect(view.disabled).toBe(true);

    const current = document.querySelector(
      '[data-testid="external-flight-visual-current"]',
    ) as HTMLInputElement;
    current.click();
    (document.querySelector(
      '[data-testid="external-flight-axis-reverse"]',
    ) as HTMLInputElement).click();
    await flushPromises();
    expect(view.disabled).toBe(false);
    view.click();
    await flushPromises();

    expect(sim.externalReplaySource?.visualSelection).toMatchObject({
      source: "current",
      label: "Stage 1 authored vehicle",
      identityMatch: false,
      axisConvention: "ned-frd-reverse-longitudinal",
    });
    expect(sim.draft.verdict?.kpis.source).toBe(3);
    vehicle.draft.name = "Edited after import";
    expect(sim.externalReplaySource?.visualSelection.draft.name).toBe(
      "Stage 1 authored vehicle",
    );
    wrapper.unmount();
  });

  it("preselects a provable signed vehicle-id match while keeping the choice visible", async () => {
    const vehicle = useVehicleStore();
    vehicle.serverId = "signed-current";
    vehicle.signedAt = "2026-07-13T12:00:00Z";
    const wrapper = mountImporter();

    await wrapper.get('[data-testid="cinema-external-flight-action"]').trigger("click");
    await flushPromises();
    await chooseRunResponse(runResponse("signed-current"));

    const current = document.querySelector(
      '[data-testid="external-flight-visual-current"]',
    ) as HTMLInputElement;
    expect(current.checked).toBe(true);
    expect(document.querySelector('[data-testid="external-flight-visual-step"]')).not.toBeNull();
    wrapper.unmount();
  });

  it("loads a selected catalog mesh into replay-local state without mutating Stage 1", async () => {
    vi.spyOn(rocketsApi, "fetchRocketSpec").mockResolvedValue(catalogSpec());
    const sim = useSimStore();
    const vehicle = useVehicleStore();
    vehicle.draft.name = "Do not replace me";
    const draftBefore = JSON.stringify(vehicle.draft);
    const wrapper = mountImporter();

    await wrapper.get('[data-testid="cinema-external-flight-action"]').trigger("click");
    await flushPromises();
    await chooseRunResponse(runResponse("catalog-rocket"));
    const catalog = document.querySelector(
      '[data-testid="external-flight-visual-catalog-catalog-rocket"]',
    ) as HTMLInputElement;
    expect(catalog.checked).toBe(true);
    (document.querySelector(
      '[data-testid="external-flight-view"]',
    ) as HTMLButtonElement).click();
    await flushPromises();

    expect(JSON.stringify(vehicle.draft)).toBe(draftBefore);
    expect(sim.externalReplaySource?.visualSelection).toMatchObject({
      source: "catalog",
      id: "catalog-rocket",
      label: "Catalog Rocket",
      identityMatch: true,
    });
    expect(sim.externalReplaySource?.visualSelection.draft.cloneSource).toBe(
      "catalog-rocket",
    );
    wrapper.unmount();
  });
});
