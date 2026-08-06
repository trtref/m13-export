// SPDX-License-Identifier: Apache-2.0
// J-PIPELINE.E2E.CAL-K5-PUSH-UI — Stage 9 calibration push UI tests.
// J-CWE Phase 4 — Stage 9 import + board-id discipline coverage.

// @vitest-environment jsdom

import { describe, it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { reactive } from "vue";
import CalibrationView from "../CalibrationView.vue";
import calibrationApi from "@/api/calibration";
import { useHardwareStore } from "@/stores/useHardwareStore";
import { useFlightStore } from "@/stores/useFlightStore";
import * as gcsApi from "@/api/gcs";
import type { CalLoadResultFrame, CalLoadResultStatus } from "@/api/gcs";
import type { SensorCalibrationCoefficients } from "@/types/hardware";
import type {
  HardwareCatalogV2,
  HardwareConfigurationRecord,
  HardwareEvidenceRecord,
} from "@/types/hardwareConfiguration";

const routerHarness = vi.hoisted(() => ({
  route: {
    query: { flightId: "flight-stage9" } as Record<string, string | undefined>,
  },
  push: vi.fn(),
  replace: vi.fn(),
}));

vi.mock("vue-router", () => ({
  useRoute: () => routerHarness.route,
  useRouter: () => ({
    push: routerHarness.push,
    replace: routerHarness.replace,
  }),
}));

vi.mock("@/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/client")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      get: vi.fn().mockResolvedValue({ data: [] }),
      post: vi.fn().mockResolvedValue({ data: {} }),
      patch: vi.fn().mockResolvedValue({ data: {} }),
      delete: vi.fn().mockResolvedValue({ data: {} }),
    },
  };
});

vi.mock("@/api/gcs", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/gcs")>();
  return {
    ...actual,
    listFlights: vi.fn(),
    getFlight: vi.fn(),
    streamFlight: vi.fn(),
  };
});

const steps = vi.hoisted(
  () =>
    [
      {
        id: "connect",
        label: "Connect board",
        detail: "Connected",
        required: true,
      },
      { id: "gyro", label: "Gyro bias", detail: "Still", required: true },
      {
        id: "accel",
        label: "Accel six-position",
        detail: "Six poses",
        required: true,
      },
      { id: "mag", label: "Mag ellipsoid", detail: "Rotated", required: true },
      {
        id: "baro_pitot",
        label: "Baro and pitot zero",
        detail: "Zeroed",
        required: true,
      },
      {
        id: "review",
        label: "Review and push",
        detail: "Accepted",
        required: true,
      },
    ] as const,
);

vi.mock("@/api/calibration", () => ({
  default: {
    start: vi.fn().mockResolvedValue({
      sessionId: "CAL-2026-001",
      flightId: "flight-stage9",
      boardId: "micoair-h743",
      method: "dfu",
      port: "/dev/ttyACM0",
      startedAt: "2026-06-09T20:00:00Z",
      steps,
      flashAddress: "0x081E0000",
      auditId: "audit-start",
    }),
    finish: vi.fn().mockResolvedValue({
      status: "ok",
      sessionId: "CAL-2026-001",
      flightId: "flight-stage9",
      completedSteps: steps.map((s) => s.id),
      flash: {
        status: "ok",
        boardId: "micoair-h743",
        method: "dfu",
        address: "0x081E0000",
        bytesWritten: 184,
        crc32: "0x12345678",
        verifyOk: true,
        verifySkipped: true,
        dryRun: true,
        auditId: "audit-finish",
        signatureMode: "ed25519_server",
        keyFingerprint: "abcd1234",
        detail: "dry-run",
      },
    }),
  },
  stepFallbackLabel: (s: string) => s,
}));

function makeAccelFit(
  overrides: Partial<SensorCalibrationCoefficients> = {},
): SensorCalibrationCoefficients {
  return {
    sensorId: "accel",
    source: "hardware",
    fittedAt: "2026-06-21T10:00:00Z",
    residualRms: 0.008,
    passed: true,
    bias: [0.1, 0.2, 0.3],
    scale: [1.01, 0.99, 1.0],
    ...overrides,
  };
}

function makeGyroFit(
  overrides: Partial<SensorCalibrationCoefficients> = {},
): SensorCalibrationCoefficients {
  return {
    sensorId: "gyro",
    source: "hardware",
    fittedAt: "2026-06-21T10:01:00Z",
    residualRms: 0.0001,
    passed: true,
    bias: [0.001, 0.002, -0.003],
    scale: [1, 1, 1],
    ...overrides,
  };
}

function makeMagFit(
  overrides: Partial<SensorCalibrationCoefficients> = {},
): SensorCalibrationCoefficients {
  return {
    sensorId: "mag",
    source: "hardware",
    fittedAt: "2026-06-21T10:02:00Z",
    residualRms: 0.5,
    passed: true,
    bias: [10, 20, 30],
    scale: [1, 1, 1],
    hardIron: [10, 20, 30],
    softIron: [
      [1.1, -0.12, 0.03],
      [0.04, 0.91, -0.07],
      [-0.02, 0.05, 1.06],
    ],
    ...overrides,
  };
}

function makeBaroFit(
  overrides: Partial<SensorCalibrationCoefficients> = {},
): SensorCalibrationCoefficients {
  return {
    sensorId: "baro",
    source: "hardware",
    fittedAt: "2026-06-21T10:03:00Z",
    residualRms: 1.0,
    passed: true,
    bias: 100,
    scale: 1,
    zeroOffset: 100,
    ...overrides,
  };
}

function makePitotFit(
  overrides: Partial<SensorCalibrationCoefficients> = {},
): SensorCalibrationCoefficients {
  return {
    sensorId: "pitot",
    source: "hardware",
    fittedAt: "2026-06-21T10:04:00Z",
    residualRms: 0.3,
    passed: true,
    bias: 12.5,
    scale: 1,
    zeroOffset: 12.5,
    ...overrides,
  };
}

function selectHardwareBoard(boardId: string): void {
  const hardware = useHardwareStore();
  const canonicalId = `board/${boardId}`;
  hardware.catalog = {
    schema_version: 2,
    snapshot_sha256: "catalog-test",
    source_versions: {
      components: 1,
      board_protocols: 1,
      protocol_schema_versions: [],
    },
    categories: [],
    boards: [
      {
        id: canonicalId,
        display_name: boardId,
        profile: "mcu",
        dal_target: "B",
        physical_validation_level: "catalog_only",
        physical_validation_evidence: null,
        runtime_status: "available",
        unavailable_reason: null,
        endpoint_ids: [],
        driver_ids: [],
        source_board_yaml: null,
        source_bsp: null,
        source_pin_map: null,
        revision_detection: null,
        variants: [],
        hardware_probe_provider: null,
      },
    ],
    components: [],
    protocols: [],
    drivers: [],
    endpoints: [],
  } satisfies HardwareCatalogV2;
  hardware.pendingBoardId = canonicalId;
}

function seedCalibrationEvidence(
  sensorCalibrations: Record<string, SensorCalibrationCoefficients>,
  source: "hardware" | "synthetic" = "hardware",
): void {
  const hardware = useHardwareStore();
  const boardId = hardware.selectedBoard?.id ?? "board/test";
  const hash = "a".repeat(64);
  hardware.activeConfiguration = {
    configuration_id: "cfg-calibration",
    owner_actor: "operator",
    version: 1,
    configuration: {
      schema_version: 2,
      configuration_purpose: "flight",
      identity: {
        vehicle_id: "vehicle-1",
        vehicle_signed_hash: hash,
      },
      board: {
        component_id: boardId,
        board_profile: "mcu",
        variant_id: null,
      },
      components: [],
      assignments: [],
      power: { battery_instance_id: null, rails: [], known_loads: [] },
      applicability: {
        vehicle_family: "single_stage_tactical",
        stabilization_mode: "fin",
        target_profile: "mcu",
      },
      validation: null,
    },
    configuration_hash: hash,
    topology_fingerprint: hash,
    catalog_snapshot_sha256: hash,
    created_at: "2026-07-21T00:00:00Z",
    updated_at: "2026-07-21T00:00:00Z",
    supersedes_configuration_id: null,
    archived_at: null,
    archived_by: null,
    validation_result: null,
    build_result: null,
    signed_at: null,
    signed_by: null,
    signed_hash: null,
    signature_b64: null,
    signed_manifest: null,
  } satisfies HardwareConfigurationRecord;
  const channelId = "1234567890abcdef12345678";
  hardware.evidence = [
    {
      kind: "calibration",
      source,
      configuration_version: 1,
      topology_fingerprint: hash,
      probe_channel_ids: [channelId],
      producer: {
        kind: "hal",
        implementation_id: "fixture-hal",
        device_identity: "fixture-board",
        sample_count: 100,
      },
      passed:
        source === "hardware" &&
        Object.values(sensorCalibrations).every((fit) => fit.passed),
      payload: {
        schema_version: 1,
        kind: "calibration",
        configuration_id: "cfg-calibration",
        configuration_version: 1,
        topology_fingerprint: hash,
        probe_channel_ids: [channelId],
        calibrations: Object.entries(sensorCalibrations).map(
          ([sensorId, fit]) => ({
            componentInstanceId: `${sensorId}-primary`,
            sensorId: fit.sensorId,
            channelIds: [channelId],
            source: "hardware" as const,
            fittedAt: fit.fittedAt,
            sampleCount: 100,
            residualRms: fit.residualRms,
            bias: fit.bias,
            scale: fit.scale,
            ...(fit.hardIron !== undefined ? { hardIron: fit.hardIron } : {}),
            ...(fit.softIron !== undefined
              ? {
                  softIron: fit.softIron as [
                    [number, number, number],
                    [number, number, number],
                    [number, number, number],
                  ],
                }
              : {}),
            ...(fit.zeroOffset !== undefined
              ? { zeroOffset: fit.zeroOffset }
              : {}),
            ...(fit.notes !== undefined ? { notes: fit.notes } : {}),
          }),
        ),
      },
      measured_at: "2026-07-21T00:00:00Z",
      evidence_id: "evidence-calibration",
      configuration_id: "cfg-calibration",
      payload_sha256: hash,
      recorded_at: "2026-07-21T00:00:01Z",
      recorded_by: "hardware-bridge",
    } as HardwareEvidenceRecord,
  ];
}

function awaitedFlightSummary() {
  return {
    flightId: "flight-stage9",
    rocketId: "Qabthah1",
    missionName: "Burned vehicle · CAL target",
    operationalMissionId: null,
    flightReleaseId: null,
    boardUid: null,
    operationalMissionHash: null,
    status: "created" as const,
    phase: "pre_launch",
    createdAt: "2026-07-15T12:00:00Z",
    armedAt: null,
    launchedAt: null,
    recoveredAt: null,
    sampleCount: 0,
    launchSite: { lat: 0, lon: 0, alt: 0 },
    geofenceRadiusM: 5000,
  };
}

describe("CalibrationView", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
    setActivePinia(createPinia());
    routerHarness.route = reactive({
      query: { flightId: "flight-stage9" } as Record<
        string,
        string | undefined
      >,
    });
    vi.mocked(calibrationApi.start).mockResolvedValue({
      sessionId: "CAL-2026-001",
      flightId: "flight-stage9",
      boardId: "micoair-h743",
      method: "dfu",
      port: "/dev/ttyACM0",
      startedAt: "2026-06-09T20:00:00Z",
      steps: [...steps],
      flashAddress: "0x081E0000",
      auditId: "audit-start",
    });
    vi.mocked(calibrationApi.finish).mockResolvedValue({
      status: "ok",
      sessionId: "CAL-2026-001",
      flightId: "flight-stage9",
      completedSteps: steps.map((step) => step.id),
      flash: {
        status: "ok",
        boardId: "micoair-h743",
        method: "dfu",
        address: "0x081E0000",
        bytesWritten: 184,
        crc32: "0x12345678",
        verifyOk: true,
        verifySkipped: true,
        dryRun: true,
        auditId: "audit-finish",
        signatureMode: "ed25519_server",
        keyFingerprint: "abcd1234",
        detail: "dry-run",
      },
    });
    vi.mocked(gcsApi.listFlights).mockResolvedValue([
      {
        flightId: "flight-stage9",
        rocketId: "Qabthah1",
        missionName: "Burned vehicle · CAL target",
        operationalMissionId: null,
        flightReleaseId: null,
        boardUid: null,
        operationalMissionHash: null,
        status: "created",
        phase: "pre_launch",
        createdAt: "2026-07-15T12:00:00Z",
        armedAt: null,
        launchedAt: null,
        recoveredAt: null,
        sampleCount: 0,
        launchSite: { lat: 0, lon: 0, alt: 0 },
        geofenceRadiusM: 5000,
      },
    ]);
    vi.mocked(gcsApi.getFlight).mockResolvedValue({
      ...awaitedFlightSummary(),
      signedCertHash: "cert-123",
      lastKnownPosition: null,
      checklist: [],
      lastTelemetry: null,
      calLoadResult: null,
      riskAssessment: null,
      riskAcknowledgement: null,
    });
    vi.mocked(gcsApi.streamFlight).mockReturnValue({ close: vi.fn() });
  });

  // ── Pre-Phase-4 contract still holds with the new pinia harness ────────────

  it("starts disabled until operator AND board are present", async () => {
    const wrapper = mount(CalibrationView);
    const btn = wrapper.find('[data-test="cal-start-button"]');

    // Pristine: no FC selected + no operator + no manual board → disabled.
    expect(btn.attributes("disabled")).toBeDefined();

    // Add operator alone → still no board → disabled.
    await wrapper.find('[data-test="cal-operator-id"]').setValue("cal-tech");
    expect(btn.attributes("disabled")).toBeDefined();

    // Manual board id → now enabled.
    await wrapper.find('[data-test="cal-board-id"]').setValue("micoair-h743");
    expect(btn.attributes("disabled")).toBeUndefined();
  });

  it("opens an audited session and renders the six backend steps", async () => {
    selectHardwareBoard("micoair-h743");

    const wrapper = mount(CalibrationView);
    await wrapper.find('[data-test="cal-operator-id"]').setValue("cal-tech");
    await wrapper.find('[data-test="cal-start-button"]').trigger("click");
    await flushPromises();

    expect(calibrationApi.start).toHaveBeenCalledWith({
      flightId: "flight-stage9",
      boardId: "micoair-h743",
      method: "dfu",
      port: "/dev/ttyACM0",
      operatorId: "cal-tech",
    });
    expect(wrapper.find('[data-test="cal-session-id"]').text()).toContain(
      "CAL-2026-001",
    );
    expect(wrapper.findAll('[data-test^="cal-step-"]')).toHaveLength(6);
  });

  it("fails loud when the start response names a different flight", async () => {
    vi.mocked(calibrationApi.start).mockResolvedValueOnce({
      sessionId: "CAL-wrong-flight",
      flightId: "flight-other",
      boardId: "micoair-h743",
      method: "dfu",
      port: "/dev/ttyACM0",
      startedAt: "2026-06-09T20:00:00Z",
      steps: [...steps],
      flashAddress: "0x081E0000",
      auditId: "audit-start-other",
    });
    selectHardwareBoard("micoair-h743");
    const wrapper = mount(CalibrationView);
    await wrapper.find('[data-test="cal-operator-id"]').setValue("cal-tech");
    await wrapper.find('[data-test="cal-start-button"]').trigger("click");
    await flushPromises();

    expect(wrapper.find('[data-test="cal-session-id"]').text()).toContain(
      "no-session",
    );
    expect(wrapper.text()).toContain("calibration start identity mismatch");
  });

  it("blocks finish until every required step is checked, then pushes CAL", async () => {
    selectHardwareBoard("micoair-h743");

    const wrapper = mount(CalibrationView);
    await wrapper.find('[data-test="cal-operator-id"]').setValue("cal-tech");
    await wrapper.find('[data-test="cal-start-button"]').trigger("click");
    await flushPromises();

    const finish = wrapper.find('[data-test="cal-finish-button"]');
    expect(finish.attributes("disabled")).toBeDefined();

    for (const step of steps) {
      await wrapper.find(`[data-test="cal-step-${step.id}"]`).trigger("click");
    }
    expect(finish.attributes("disabled")).toBeUndefined();

    await wrapper.find('[data-test="cal-gyro-0"]').setValue("0.01");
    await finish.trigger("click");
    await flushPromises();

    expect(calibrationApi.finish).toHaveBeenCalledWith(
      expect.objectContaining({
        sessionId: "CAL-2026-001",
        flightId: "flight-stage9",
        boardId: "micoair-h743",
        method: "dfu",
        completedSteps: steps.map((s) => s.id),
        gyroBiasRadS: [0.01, 0, 0],
        verifyAfterWrite: true,
      }),
    );
    expect(wrapper.find('[data-test="cal-done-section"]').text()).toContain(
      "audit-finish",
    );
  });

  // ── J-CWE Phase 4 — board id discipline ───────────────────────────────────

  describe("board id source (Phase 4)", () => {
    it("reads boardId from useHardwareStore when Stage 6 selected one", () => {
      selectHardwareBoard("pixhawk-6x");

      const wrapper = mount(CalibrationView);
      const input = wrapper.find('[data-test="cal-board-id"]');
      expect((input.element as HTMLInputElement).value).toBe("pixhawk-6x");
      expect(input.attributes("data-test-source")).toBe(
        "hardware-configuration",
      );
      expect(input.attributes("readonly")).toBeDefined();
      expect(
        wrapper.find('[data-test="cal-board-source-banner"]').text(),
      ).toContain("From the signed Stage 6");
    });

    it("falls back to a manual editable input when Stage 2 has no FC selected", async () => {
      // Default pinia state — selectedBoardRuntimeId is null.
      const wrapper = mount(CalibrationView);
      const input = wrapper.find('[data-test="cal-board-id"]');
      expect(input.attributes("data-test-source")).toBe("manual");
      expect(input.attributes("readonly")).toBeUndefined();
      expect(
        wrapper.find('[data-test="cal-board-source-banner"]').text(),
      ).toContain("No flight controller selected");

      await input.setValue("hand-typed-board");
      expect(
        (wrapper.find('[data-test="cal-board-id"]').element as HTMLInputElement)
          .value,
      ).toBe("hand-typed-board");
    });

    it("forwards the canonical configuration BSP id to calibrationApi.start", async () => {
      selectHardwareBoard("pixhawk-6x");

      const wrapper = mount(CalibrationView);
      await wrapper.find('[data-test="cal-operator-id"]').setValue("cal-tech");
      await wrapper.find('[data-test="cal-start-button"]').trigger("click");
      await flushPromises();

      // Critical: the operator could not have edited the field to lie about
      // the board id (readonly is enforced when Stage 2 sourced it).
      expect(calibrationApi.start).toHaveBeenCalledWith(
        expect.objectContaining({ boardId: "pixhawk-6x" }),
      );
    });
  });

  // ── J-CWE Phase 4 — Import from Stage 6.3 ─────────────────────────────────

  describe("Import from Stage 6.3 (Phase 4)", () => {
    it("disables the Import button + shows the empty-hint when no Stage 6.3 fits in draft", () => {
      const wrapper = mount(CalibrationView);
      const btn = wrapper.find('[data-test="cal-import-from-stage6"]');
      expect(btn.attributes("disabled")).toBeDefined();
      expect(wrapper.find('[data-test="cal-import-empty-hint"]').exists()).toBe(
        true,
      );
    });

    it("enables the Import button when at least one fit is present", async () => {
      seedCalibrationEvidence({ gyro: makeGyroFit() });
      const wrapper = mount(CalibrationView);
      expect(
        wrapper
          .find('[data-test="cal-import-from-stage6"]')
          .attributes("disabled"),
      ).toBeUndefined();
      expect(wrapper.find('[data-test="cal-import-empty-hint"]').exists()).toBe(
        false,
      );
    });

    it("populates all 5 sensor fields from durable HAL evidence on click", async () => {
      seedCalibrationEvidence({
        accel: makeAccelFit(),
        gyro: makeGyroFit(),
        mag: makeMagFit(),
        baro: makeBaroFit(),
        pitot: makePitotFit(),
      });

      const wrapper = mount(CalibrationView);
      await wrapper
        .find('[data-test="cal-import-from-stage6"]')
        .trigger("click");
      await flushPromises();

      expect(
        (wrapper.find('[data-test="cal-gyro-0"]').element as HTMLInputElement)
          .value,
      ).toBe("0.001");
      expect(
        (wrapper.find('[data-test="cal-gyro-1"]').element as HTMLInputElement)
          .value,
      ).toBe("0.002");
      expect(
        (wrapper.find('[data-test="cal-gyro-2"]').element as HTMLInputElement)
          .value,
      ).toBe("-0.003");
      expect(
        (
          wrapper.find('[data-test="cal-accel-bias-0"]')
            .element as HTMLInputElement
        ).value,
      ).toBe("0.1");
      expect(
        (
          wrapper.find('[data-test="cal-accel-scale-0"]')
            .element as HTMLInputElement
        ).value,
      ).toBe("1.01");
      expect(
        (wrapper.find('[data-test="cal-mag-0"]').element as HTMLInputElement)
          .value,
      ).toBe("10");
      expect(
        (wrapper.find('[data-test="cal-baro"]').element as HTMLInputElement)
          .value,
      ).toBe("100");
      expect(
        (wrapper.find('[data-test="cal-pitot"]').element as HTMLInputElement)
          .value,
      ).toBe("12.5");
    });

    it("renders the IMPORTED badge with fittedAt per imported sensor", async () => {
      seedCalibrationEvidence({
        accel: makeAccelFit(),
        gyro: makeGyroFit(),
        mag: makeMagFit(),
      });

      const wrapper = mount(CalibrationView);
      await wrapper
        .find('[data-test="cal-import-from-stage6"]')
        .trigger("click");
      await flushPromises();

      expect(wrapper.find('[data-test="cal-imported-accel"]').text()).toContain(
        "IMPORTED · 2026-06-21T10:00:00Z",
      );
      expect(wrapper.find('[data-test="cal-imported-gyro"]').text()).toContain(
        "IMPORTED · 2026-06-21T10:01:00Z",
      );
      expect(wrapper.find('[data-test="cal-imported-mag"]').text()).toContain(
        "IMPORTED · 2026-06-21T10:02:00Z",
      );
    });

    it("fails the whole calibration envelope closed when any sensor fit fails", async () => {
      seedCalibrationEvidence({
        accel: makeAccelFit({ passed: false }),
        gyro: makeGyroFit(),
      });

      const wrapper = mount(CalibrationView);
      await wrapper.find('[data-test="cal-accel-bias-0"]').setValue("0.99"); // manual value
      await wrapper
        .find('[data-test="cal-import-from-stage6"]')
        .trigger("click");
      await flushPromises();

      // Manual value preserved — a partially passing HAL envelope is not
      // authority, so no sibling fit may be imported from it either.
      expect(
        (
          wrapper.find('[data-test="cal-accel-bias-0"]')
            .element as HTMLInputElement
        ).value,
      ).toBe("0.99");
      expect(
        (wrapper.find('[data-test="cal-gyro-0"]').element as HTMLInputElement)
          .value,
      ).toBe("0");
      expect(wrapper.find('[data-test="cal-imported-accel"]').exists()).toBe(
        false,
      );
      expect(wrapper.find('[data-test="cal-imported-gyro"]').exists()).toBe(
        false,
      );
    });

    it("keeps passed synthetic fits visible but outside flashable Stage 9 refs", async () => {
      seedCalibrationEvidence(
        {
          mag: makeMagFit({
            source: "synthetic",
            hardIron: [900, 800, 700],
            bias: [900, 800, 700],
          }),
        },
        "synthetic",
      );

      const wrapper = mount(CalibrationView);
      const importButton = wrapper.get('[data-test="cal-import-from-stage6"]');
      expect(importButton.attributes("disabled")).toBeDefined();
      expect(
        wrapper.get('[data-test="cal-import-empty-hint"]').text(),
      ).toContain("No Stage 6.3 fits");
      expect(
        (wrapper.get('[data-test="cal-mag-0"]').element as HTMLInputElement)
          .value,
      ).toBe("0");
      expect(wrapper.find('[data-test="cal-imported-mag"]').exists()).toBe(
        false,
      );
    });

    it("rejects malformed passed hardware fits without replacing manual values", async () => {
      seedCalibrationEvidence({
        accel: makeAccelFit({ scale: [1, Number.NaN, 1] }),
      });

      const wrapper = mount(CalibrationView);
      await wrapper.get('[data-test="cal-accel-scale-1"]').setValue("1.234");
      expect(
        wrapper
          .get('[data-test="cal-import-from-stage6"]')
          .attributes("disabled"),
      ).toBeDefined();
      expect(wrapper.find('[data-test="cal-import-empty-hint"]').exists()).toBe(
        true,
      );
      expect(
        (
          wrapper.get('[data-test="cal-accel-scale-1"]')
            .element as HTMLInputElement
        ).value,
      ).toBe("1.234");
    });

    it("updates the live visual from the same imported refs, then marks manual edits operator-entered", async () => {
      seedCalibrationEvidence({
        accel: makeAccelFit(),
        mag: makeMagFit(),
      });
      const wrapper = mount(CalibrationView);

      await wrapper
        .get('[data-test="cal-import-from-stage6"]')
        .trigger("click");
      await flushPromises();
      expect(
        wrapper.get('[data-test="cal-axis-accelScale-x"]').text(),
      ).toContain("1.01");
      expect(wrapper.get('[data-test="cal-cell-Mxy"]').text()).toContain(
        "-0.12",
      );
      expect(
        wrapper.get('[data-test="cal-provenance-magHardIron"]').text(),
      ).toContain("Stage 6.3 fit · 2026-06-21T10:02:00Z");

      await wrapper.get('[data-test="cal-mag-0"]').setValue("41");
      expect(
        wrapper.get('[data-test="cal-axis-magHardIron-x"]').text(),
      ).toContain("41");
      expect(
        wrapper.get('[data-test="cal-provenance-magHardIron"]').text(),
      ).toContain("operator-entered");
    });

    it("focuses and highlights the exact editable field selected in the visual", async () => {
      const wrapper = mount(CalibrationView, { attachTo: document.body });
      await wrapper.get('[data-test="cal-axis-accelScale-y"]').trigger("click");
      await flushPromises();
      const input = wrapper.get('[data-test="cal-accel-scale-1"]');
      expect(document.activeElement).toBe(input.element);
      expect(input.classes()).toContain("cal-coefficient-input--selected");
      wrapper.unmount();
    });

    it("clears the IMPORTED badge when the operator edits an imported field (Rule #36)", async () => {
      seedCalibrationEvidence({ gyro: makeGyroFit() });

      const wrapper = mount(CalibrationView);
      await wrapper
        .find('[data-test="cal-import-from-stage6"]')
        .trigger("click");
      await flushPromises();
      expect(wrapper.find('[data-test="cal-imported-gyro"]').exists()).toBe(
        true,
      );

      await wrapper.find('[data-test="cal-gyro-0"]').setValue("0.123");
      // Badge cleared — operator authored a deviation, so the claim of
      // provenance from Stage 6.3 is no longer honest.
      expect(wrapper.find('[data-test="cal-imported-gyro"]').exists()).toBe(
        false,
      );
    });

    it("forwards imported coefficients verbatim to calibrationApi.finish", async () => {
      selectHardwareBoard("micoair-h743");
      seedCalibrationEvidence({
        accel: makeAccelFit(),
        gyro: makeGyroFit(),
        mag: makeMagFit(),
      });

      const wrapper = mount(CalibrationView);
      await wrapper.find('[data-test="cal-operator-id"]').setValue("cal-tech");
      await wrapper.find('[data-test="cal-start-button"]').trigger("click");
      await flushPromises();
      await wrapper
        .find('[data-test="cal-import-from-stage6"]')
        .trigger("click");
      await flushPromises();

      for (const step of steps) {
        await wrapper
          .find(`[data-test="cal-step-${step.id}"]`)
          .trigger("click");
      }
      await wrapper.find('[data-test="cal-finish-button"]').trigger("click");
      await flushPromises();

      expect(calibrationApi.finish).toHaveBeenCalledWith(
        expect.objectContaining({
          gyroBiasRadS: [0.001, 0.002, -0.003],
          accelBiasMS2: [0.1, 0.2, 0.3],
          accelScale: [1.01, 0.99, 1.0],
          magHardIronUt: [10, 20, 30],
          magSoftIron: [
            [1.1, -0.12, 0.03],
            [0.04, 0.91, -0.07],
            [-0.02, 0.05, 1.06],
          ],
        }),
      );
    });

    it("reset clears the imported-from map (Phase 4)", async () => {
      selectHardwareBoard("micoair-h743");
      seedCalibrationEvidence({ gyro: makeGyroFit() });

      const wrapper = mount(CalibrationView);
      await wrapper.find('[data-test="cal-operator-id"]').setValue("cal-tech");
      await wrapper.find('[data-test="cal-start-button"]').trigger("click");
      await flushPromises();
      await wrapper
        .find('[data-test="cal-import-from-stage6"]')
        .trigger("click");
      await flushPromises();
      expect(wrapper.find('[data-test="cal-imported-gyro"]').exists()).toBe(
        true,
      );

      await wrapper.find('[data-test="cal-reset-button"]').trigger("click");
      await flushPromises();
      expect(wrapper.find('[data-test="cal-imported-gyro"]').exists()).toBe(
        false,
      );
    });
  });

  describe("flight-bound boot receipt proof chain", () => {
    async function pushCal(wrapper: ReturnType<typeof mount>) {
      selectHardwareBoard("micoair-h743");
      await flushPromises();
      await wrapper.find('[data-test="cal-operator-id"]').setValue("cal-tech");
      await wrapper.find('[data-test="cal-start-button"]').trigger("click");
      await flushPromises();
      for (const step of steps) {
        await wrapper
          .find(`[data-test="cal-step-${step.id}"]`)
          .trigger("click");
      }
      await wrapper.find('[data-test="cal-finish-button"]').trigger("click");
      await flushPromises();
    }

    it("does not show the proof chain before a successful write", () => {
      const wrapper = mount(CalibrationView);
      expect(wrapper.find('[data-test="cal-proof-chain"]').exists()).toBe(
        false,
      );
    });

    it("binds start and finish to the route-selected flight", async () => {
      const wrapper = mount(CalibrationView);
      await pushCal(wrapper);

      expect(calibrationApi.start).toHaveBeenCalledWith(
        expect.objectContaining({ flightId: "flight-stage9" }),
      );
      expect(calibrationApi.finish).toHaveBeenCalledWith(
        expect.objectContaining({ flightId: "flight-stage9" }),
      );
      expect(wrapper.find('[data-test="cal-proof-chain"]').exists()).toBe(true);
      expect(wrapper.text()).toContain("Awaiting board reboot");
    });

    it("clears an old receipt after finish and cannot replay it after reconnect", async () => {
      const oldReceipt = {
        boot_timestamp_us: 1_000_000,
        status: "Ok" as const,
        cal_key_fingerprint: "abcd1234",
        gyro_applied_bias: [0, 0, 0] as [number, number, number],
        accel_applied_bias: [0, 0, 0] as [number, number, number],
        mag_applied_hard_iron: [0, 0, 0] as [number, number, number],
        bsp_verifier_name: "monocypher",
      };
      vi.mocked(gcsApi.getFlight)
        .mockResolvedValueOnce({
          ...awaitedFlightSummary(),
          signedCertHash: "cert-123",
          lastKnownPosition: null,
          checklist: [],
          lastTelemetry: null,
          calLoadResult: oldReceipt,
          riskAssessment: null,
          riskAcknowledgement: null,
        })
        .mockResolvedValue({
          ...awaitedFlightSummary(),
          signedCertHash: "cert-123",
          lastKnownPosition: null,
          checklist: [],
          lastTelemetry: null,
          calLoadResult: null,
          riskAssessment: null,
          riskAcknowledgement: null,
        });
      const wrapper = mount(CalibrationView);
      await flushPromises();
      const flightStore = useFlightStore();
      expect(flightStore.calLoadResult?.cal_key_fingerprint).toBe("abcd1234");

      await pushCal(wrapper);
      expect(flightStore.calLoadResult).toBeNull();

      flightStore.detach();
      await flightStore.attach("flight-stage9");
      expect(flightStore.calLoadResult).toBeNull();
      expect(wrapper.text()).not.toContain("CAL APPLIED — fp:abcd1234");
    });

    it("discards flight A session, result, and proof when the route changes to flight B", async () => {
      const wrapper = mount(CalibrationView);
      await pushCal(wrapper);
      expect(wrapper.find('[data-test="cal-proof-chain"]').exists()).toBe(true);
      expect(
        wrapper.find('[data-test="cal-flight-select"]').attributes("disabled"),
      ).toBeDefined();

      routerHarness.route.query.flightId = "flight-b";
      await flushPromises();

      expect(wrapper.find('[data-test="cal-proof-chain"]').exists()).toBe(
        false,
      );
      expect(wrapper.find('[data-test="cal-done-section"]').exists()).toBe(
        false,
      );
      expect(
        wrapper.find('[data-test="cal-continue-preflight"]').exists(),
      ).toBe(false);
      expect(wrapper.find('[data-test="cal-session-id"]').text()).toContain(
        "no-session",
      );
      expect(
        wrapper.find('[data-test="cal-flight-select"]').attributes("disabled"),
      ).toBeUndefined();
      expect(wrapper.get('[data-test="cal-identity-notice"]').text()).toContain(
        "prior calibration session and proof were discarded",
      );
    });

    it.each([
      {
        name: "full match",
        overrides: {},
        comparison: "match",
        rail: "Expected CAL proven applied",
        railClass: "text-success",
        continueEnabled: true,
      },
      {
        name: "coefficient mismatch",
        overrides: { gyro_applied_bias: [0.1, 0, 0] },
        comparison: "coefficients-mismatch",
        rail: "Applied coefficients differ",
        railClass: "text-warning",
        continueEnabled: false,
      },
      {
        name: "unknown status",
        overrides: { status: "FutureStatus" as CalLoadResultStatus },
        comparison: "unknown-status",
        rail: "Unknown status: FutureStatus",
        railClass: "text-danger",
        continueEnabled: false,
      },
    ])(
      "keeps proof rail and detailed receipt aligned for $name",
      async ({ overrides, comparison, rail, railClass, continueEnabled }) => {
        const wrapper = mount(CalibrationView);
        await pushCal(wrapper);
        const flightStore = useFlightStore();
        flightStore.calLoadResult = {
          boot_timestamp_us: 1_000_000,
          status: "Ok",
          cal_key_fingerprint: "abcd1234",
          gyro_applied_bias: [0, 0, 0],
          accel_applied_bias: [0, 0, 0],
          mag_applied_hard_iron: [0, 0, 0],
          bsp_verifier_name: "monocypher",
          ...overrides,
        } as CalLoadResultFrame;
        await wrapper.vm.$nextTick();

        const appliedRail = wrapper.get('[data-test="cal-applied-rail"]');
        expect(appliedRail.text()).toContain(rail);
        expect(appliedRail.classes()).toContain(railClass);
        expect(
          wrapper
            .get('[data-testid="cal-receipt"]')
            .attributes("data-comparison"),
        ).toBe(comparison);
        expect(
          wrapper
            .get('[data-test="cal-continue-preflight"]')
            .attributes("disabled") === undefined,
        ).toBe(continueEnabled);
      },
    );

    it("navigates only with the exact fully-matched result flight identity", async () => {
      const wrapper = mount(CalibrationView);
      await pushCal(wrapper);
      const flightStore = useFlightStore();
      flightStore.calLoadResult = {
        boot_timestamp_us: 1_000_000,
        status: "Ok",
        cal_key_fingerprint: "abcd1234",
        gyro_applied_bias: [0, 0, 0],
        accel_applied_bias: [0, 0, 0],
        mag_applied_hard_iron: [0, 0, 0],
        bsp_verifier_name: "monocypher",
      };
      await wrapper.vm.$nextTick();

      await wrapper
        .get('[data-test="cal-continue-preflight"]')
        .trigger("click");

      expect(routerHarness.push).toHaveBeenCalledWith({
        name: "gcs.preflight",
        params: { flightId: "flight-stage9" },
      });
    });
  });

  // ── M11 (Rule #32) — physical-envelope clamps on coefficient inputs ───────
  // Client-side defense: the operator cannot type physically-impossible
  // calibration values (accel scale far from 1, gyro bias > ±57°/s, etc.).

  describe("M11 physical-envelope clamps", () => {
    it("clamps accel scale to a near-unity window [0.5, 1.5]", () => {
      const wrapper = mount(CalibrationView);
      const input = wrapper.find('[data-test="cal-accel-scale-0"]');
      expect(input.attributes("min")).toBe("0.5");
      expect(input.attributes("max")).toBe("1.5");
    });

    it("bounds gyro bias to a physically-reasonable rad/s window", () => {
      const wrapper = mount(CalibrationView);
      const input = wrapper.find('[data-test="cal-gyro-0"]');
      expect(input.attributes("min")).toBe("-1");
      expect(input.attributes("max")).toBe("1");
    });

    it("bounds soft-iron matrix elements (dimensionless, near identity)", () => {
      const wrapper = mount(CalibrationView);
      // soft-iron is a 3×3 matrix; the first element input must carry bounds.
      const input = wrapper.find('[data-test="cal-mag-soft-0-0"]');
      expect(input.exists()).toBe(true);
      expect(input.attributes("min")).toBe("-2");
      expect(input.attributes("max")).toBe("2");
    });

    it("bounds accel bias + mag hard-iron + baro + pitot coefficient inputs", () => {
      const wrapper = mount(CalibrationView);
      for (const sel of [
        "cal-accel-bias-0",
        "cal-mag-0",
        "cal-baro",
        "cal-pitot",
      ]) {
        const input = wrapper.find(`[data-test="${sel}"]`);
        expect(input.exists()).toBe(true);
        // Both clamps present (exact values asserted above for the key fields;
        // here we just prove no coefficient field ships unbounded).
        expect(input.attributes("min")).toBeDefined();
        expect(input.attributes("max")).toBeDefined();
      }
    });
  });
});
