// @vitest-environment jsdom
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useHardwareStore } from "@/stores/useHardwareStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import type {
  HardwareCatalogV2,
  HardwareConfigurationRecord,
} from "@/types/hardwareConfiguration";

const configurationApi = vi.hoisted(() => ({
  fetchHardwareCatalogV2: vi.fn(),
  listHardwareConfigurations: vi.fn(),
  getHardwareConfiguration: vi.fn(),
  createHardwareConfiguration: vi.fn(),
  rebindHardwareConfiguration: vi.fn(),
  patchHardwareConfiguration: vi.fn(),
  getHardwareTopology: vi.fn(),
  getHardwareProbePlan: vi.fn(),
  listHardwareEvidence: vi.fn(),
  recordHardwareEvidence: vi.fn(),
  validateHardwareConfiguration: vi.fn(),
  materializeHardwareConfiguration: vi.fn(),
  buildHardwareConfiguration: vi.fn(),
  signHardwareConfiguration: vi.fn(),
}));

vi.mock("@/api/hardwareConfigurations", () => configurationApi);

function record(version = 3): HardwareConfigurationRecord {
  return {
    configuration_id: "hwcfg-1",
    owner_actor: "operator",
    version,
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
    configuration_hash: `configuration-${version}`,
    topology_fingerprint: `topology-${version}`,
    catalog_snapshot_sha256: "catalog-sha",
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
  };
}

function catalog(snapshotSha256: string): HardwareCatalogV2 {
  return {
    schema_version: 2,
    snapshot_sha256: snapshotSha256,
    source_versions: {
      components: 2,
      board_protocols: 2,
      protocol_schema_versions: ["2"],
    },
    categories: [],
    boards: [],
    components: [],
    protocols: [],
    drivers: [],
    endpoints: [],
  };
}

describe("useHardwareStore HardwareConfigurationV2 contract", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.clearAllMocks();
    configurationApi.getHardwareTopology.mockResolvedValue(null);
    configurationApi.getHardwareProbePlan.mockResolvedValue({
      configuration_id: "hwcfg-1",
      version: 4,
      configuration_hash: "configuration-4",
      catalog_snapshot_sha256: "catalog-sha",
      topology_fingerprint: "topology-4",
      channel_ids: [],
      channels: [],
    });
    configurationApi.listHardwareEvidence.mockResolvedValue([]);
  });

  it("creates with the explicit non-default hardware-preflight purpose", async () => {
    const vehicle = useVehicleStore();
    vehicle.serverId = "vehicle-1";
    vehicle.signedHash = "vehicle-hash";
    vehicle.draft.family = "tactical_ballistic_missile";
    vehicle.draft.aerodynamics = {
      stabilizationMode: "fin",
    } as typeof vehicle.draft.aerodynamics;

    const store = useHardwareStore();
    store.catalog = {
      schema_version: 2,
      snapshot_sha256: "catalog-sha",
      source_versions: {
        components: 2,
        board_protocols: 2,
        protocol_schema_versions: ["2"],
      },
      categories: [],
      boards: [
        {
          id: "board/canonical",
          display_name: "Canonical MCU",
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
    store.pendingBoardId = "board/canonical";
    expect(store.pendingConfigurationPurpose).toBe("flight");
    await expect(
      store.setConfigurationPurpose("hardware_preflight"),
    ).resolves.toBe(true);

    const created = record(1);
    created.configuration.configuration_purpose = "hardware_preflight";
    configurationApi.createHardwareConfiguration.mockResolvedValue({
      data: created,
      etag: '"hwcfg-1-v1"',
    });

    await expect(store.createConfiguration()).resolves.toBe(true);
    expect(configurationApi.createHardwareConfiguration).toHaveBeenCalledWith({
      configuration: expect.objectContaining({
        schema_version: 2,
        configuration_purpose: "hardware_preflight",
      }),
    });
    expect(store.activeConfiguration?.configuration.configuration_purpose).toBe(
      "hardware_preflight",
    );
    expect(store.pendingConfigurationPurpose).toBe("flight");
  });

  it("patches purpose through OCC and refuses to change a signed record", async () => {
    const store = useHardwareStore();
    store.activeConfiguration = record(3);
    store.activeEtag = '"hwcfg-1-v3"';
    const next = record(4);
    next.configuration.configuration_purpose = "hardware_preflight";
    configurationApi.patchHardwareConfiguration.mockResolvedValue({
      data: next,
      etag: '"hwcfg-1-v4"',
    });

    await expect(
      store.setConfigurationPurpose("hardware_preflight"),
    ).resolves.toBe(true);
    expect(configurationApi.patchHardwareConfiguration).toHaveBeenCalledWith(
      "hwcfg-1",
      { configuration_purpose: "hardware_preflight" },
      '"hwcfg-1-v3"',
    );

    next.signed_at = "2026-07-28T12:00:00Z";
    store.activeConfiguration = next;
    configurationApi.patchHardwareConfiguration.mockClear();
    await expect(store.setConfigurationPurpose("flight")).resolves.toBe(false);
    expect(configurationApi.patchHardwareConfiguration).not.toHaveBeenCalled();
    expect(store.activeConfiguration.configuration.configuration_purpose).toBe(
      "hardware_preflight",
    );
  });

  it("passes the exact ETag to PATCH and replaces state only with the server response", async () => {
    const store = useHardwareStore();
    store.activeConfiguration = record(3);
    store.activeEtag = '"hwcfg-1-v3"';
    const next = record(4);
    configurationApi.patchHardwareConfiguration.mockResolvedValue({
      data: next,
      etag: '"hwcfg-1-v4"',
    });

    await expect(store.patchConfiguration({ components: [] })).resolves.toBe(
      true,
    );
    expect(configurationApi.patchHardwareConfiguration).toHaveBeenCalledWith(
      "hwcfg-1",
      { components: [] },
      '"hwcfg-1-v3"',
    );
    expect(store.activeConfiguration).toEqual(next);
    expect(store.activeEtag).toBe('"hwcfg-1-v4"');
    expect(configurationApi.getHardwareProbePlan).toHaveBeenCalledWith(
      "hwcfg-1",
    );
    expect(store.currentProbePlan?.configuration_hash).toBe("configuration-4");
  });

  it("surfaces a 409 OCC conflict without inventing a merged configuration", async () => {
    const store = useHardwareStore();
    const original = record(3);
    store.activeConfiguration = original;
    store.activeEtag = '"hwcfg-1-v3"';
    configurationApi.patchHardwareConfiguration.mockRejectedValue({
      response: {
        status: 409,
        data: {
          detail: {
            reason: "version_conflict",
            expected_version: 3,
            stored_version: 4,
          },
        },
      },
    });

    await expect(store.patchConfiguration({ components: [] })).resolves.toBe(
      false,
    );
    expect(store.activeConfiguration).toEqual(original);
    expect(store.occConflict).toMatchObject({
      reason: "version_conflict",
      expectedVersion: 3,
      storedVersion: 4,
    });
  });

  it("builds only a current validated identity and stores the server binding", async () => {
    const store = useHardwareStore();
    const current = record(3);
    current.validation_result = {
      configuration_id: current.configuration_id,
      version: current.version,
      configuration_hash: current.configuration_hash,
      topology_fingerprint: current.topology_fingerprint,
      catalog_snapshot_sha256: current.catalog_snapshot_sha256,
      ok: true,
      findings: [],
      validated_at: "2026-07-21T00:02:00Z",
    };
    store.activeConfiguration = current;
    store.activeEtag = '"3"';
    const binding = {
      audit_id: "audit-build-3",
      configuration_id: current.configuration_id,
      version: current.version,
      configuration_hash: current.configuration_hash,
      topology_fingerprint: current.topology_fingerprint,
      catalog_snapshot_sha256: current.catalog_snapshot_sha256,
      materialization_hash: "materialization-3",
      artifact_sha256: "artifact-3",
      artifact_signature_b64: "artifact-signature-3",
      artifact_url: `/api/hardware-configurations/${current.configuration_id}/builds/audit-build-3/firmware.bin`,
      artifact_role: "hardware_preflight" as const,
      compiler: "arm-none-eabi-g++ 13",
      mcu_profile: "stm32h7",
      state: "succeeded" as const,
      built_at: "2026-07-21T00:03:00Z",
    };
    configurationApi.buildHardwareConfiguration.mockResolvedValue({
      data: binding,
      etag: '"3"',
    });

    await expect(store.buildConfiguration()).resolves.toBe(true);
    expect(configurationApi.buildHardwareConfiguration).toHaveBeenCalledWith(
      "hwcfg-1",
      '"3"',
    );
    expect(store.currentBuild).toEqual(binding);
  });

  it("rejects a validation/build identity when the live signed vehicle hash drifts", () => {
    const vehicle = useVehicleStore();
    vehicle.serverId = "vehicle-1";
    vehicle.signedHash = "vehicle-hash";
    const store = useHardwareStore();
    const current = record(3);
    current.validation_result = {
      configuration_id: current.configuration_id,
      version: current.version,
      configuration_hash: current.configuration_hash,
      topology_fingerprint: current.topology_fingerprint,
      catalog_snapshot_sha256: current.catalog_snapshot_sha256,
      ok: true,
      findings: [],
      validated_at: "2026-07-21T00:02:00Z",
    };
    store.activeConfiguration = current;
    expect(store.liveUpstreamMatchesActive).toBe(true);
    expect(store.currentValidation?.ok).toBe(true);

    vehicle.signedHash = "new-live-vehicle-hash";
    expect(store.liveUpstreamMatchesActive).toBe(false);
    expect(store.currentValidation).toBeNull();
    expect(store.currentBuild).toBeNull();
  });

  it("rejects stale authority when the live hardware catalog snapshot drifts", () => {
    const vehicle = useVehicleStore();
    vehicle.serverId = "vehicle-1";
    vehicle.signedHash = "vehicle-hash";
    const store = useHardwareStore();
    const current = record(3);
    current.validation_result = {
      configuration_id: current.configuration_id,
      version: current.version,
      configuration_hash: current.configuration_hash,
      topology_fingerprint: current.topology_fingerprint,
      catalog_snapshot_sha256: current.catalog_snapshot_sha256,
      ok: true,
      findings: [],
      validated_at: "2026-07-21T00:02:00Z",
    };
    store.activeConfiguration = current;
    store.catalog = catalog("catalog-sha");
    expect(store.liveCatalogMatchesActive).toBe(true);
    expect(store.currentValidation?.ok).toBe(true);

    store.catalog = catalog("new-live-catalog-sha");
    expect(store.liveCatalogMatchesActive).toBe(false);
    expect(store.currentValidation).toBeNull();
    expect(store.currentBuild).toBeNull();
    expect(store.currentProbePlan).toBeNull();
  });

  it("uses the explicit rebind endpoint for the current signed vehicle pin", async () => {
    const vehicle = useVehicleStore();
    vehicle.serverId = "vehicle-1";
    vehicle.signedHash = "vehicle-hash";
    const store = useHardwareStore();
    store.activeConfiguration = record(3);
    store.activeEtag = '"hwcfg-1-v3"';
    const next = record(4);
    configurationApi.rebindHardwareConfiguration.mockResolvedValue({
      data: next,
      etag: '"hwcfg-1-v4"',
    });

    await expect(store.rebindConfiguration()).resolves.toBe(true);
    expect(configurationApi.rebindHardwareConfiguration).toHaveBeenCalledWith(
      "hwcfg-1",
      expect.objectContaining({
        vehicle_id: "vehicle-1",
      }),
      '"hwcfg-1-v3"',
    );
  });

  it("refreshes the selected record when another tab broadcasts a hardware mutation", async () => {
    const store = useHardwareStore();
    const current = record(3);
    store.activeConfiguration = current;
    store.activeEtag = '"hwcfg-1-v3"';
    configurationApi.getHardwareConfiguration.mockResolvedValue({
      data: record(4),
      etag: '"hwcfg-1-v4"',
    });
    const stop = store.startCrossTabSync();
    window.dispatchEvent(
      new StorageEvent("storage", {
        key: "jihad.hardware-configuration.v2",
        newValue: JSON.stringify({
          type: "configuration-mutated",
          configurationId: "hwcfg-1",
        }),
      }),
    );
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(configurationApi.getHardwareConfiguration).toHaveBeenCalledWith(
      "hwcfg-1",
    );
    expect(store.activeConfiguration?.version).toBe(4);
    stop();
  });

  it("returns and stores the canonical hash emitted by the Stage-6 sign endpoint", async () => {
    const store = useHardwareStore();
    const current = record(3);
    store.activeConfiguration = current;
    const canonicalHash = "server-canonical-hardware-hash";
    configurationApi.signHardwareConfiguration.mockResolvedValue({
      configuration_id: current.configuration_id,
      version: current.version,
      signed_hash: canonicalHash,
      signature_b64: "server-signature",
      manifest: {
        schema_version: 2,
        configuration_id: current.configuration_id,
        version: current.version,
        configuration_hash: current.configuration_hash,
        topology_fingerprint: current.topology_fingerprint,
        catalog_snapshot_sha256: current.catalog_snapshot_sha256,
        identity: current.configuration.identity,
        evidence_hashes: {},
        build_artifact_sha256: "artifact-hash",
        build_artifact_role: "hardware_preflight",
        materialization_hash: "materialization-hash",
        signed_at: "2026-07-21T00:04:00Z",
        signed_by: "operator",
      },
    });

    await expect(store.signConfiguration()).resolves.toBe(canonicalHash);
    expect(configurationApi.signHardwareConfiguration).toHaveBeenCalledWith(
      current.configuration_id,
      {
        expected_version: current.version,
        expected_configuration_hash: current.configuration_hash,
        expected_topology_fingerprint: current.topology_fingerprint,
      },
    );
    expect(store.activeConfiguration?.signed_hash).toBe(canonicalHash);
  });

  it("captures exact current evidence through the server-owned target HAL", async () => {
    const store = useHardwareStore();
    const current = record(3);
    store.activeConfiguration = current;
    store.probePlan = {
      schema_version: 1,
      configuration_id: current.configuration_id,
      version: current.version,
      configuration_hash: current.configuration_hash,
      catalog_snapshot_sha256: current.catalog_snapshot_sha256,
      topology_fingerprint: current.topology_fingerprint,
      board_id: current.configuration.board.component_id,
      provider_id: "test-provider",
      provider_contract_version: 1,
      transport: "swd_mailbox",
      command_policy: "observation_only",
      max_report_bytes: 8192,
      probe_plan_hash: "d".repeat(64),
      required_probe_keys: [],
      deferred_probe_keys: [],
      prohibited_probe_keys: [],
      channel_ids: ["channel/imu"],
      channels: [],
      entries: [],
    };
    const captured = {
      kind: "calibration" as const,
      configuration_version: current.version,
      topology_fingerprint: current.topology_fingerprint,
      source: "hardware" as const,
      probe_channel_ids: ["channel/imu"],
      producer: {
        kind: "hal" as const,
        implementation_id: "target-hal-v2",
        device_identity: "board-serial-1",
        sample_count: 512,
      },
      passed: true,
      payload: {
        schema_version: 1 as const,
        kind: "calibration" as const,
        configuration_id: current.configuration_id,
        configuration_version: current.version,
        topology_fingerprint: current.topology_fingerprint,
        probe_channel_ids: ["channel/imu"],
        calibrations: [],
      },
      measured_at: "2026-07-21T00:05:00Z",
      evidence_id: "evidence-1",
      configuration_id: current.configuration_id,
      payload_sha256: "payload-sha",
      recorded_at: "2026-07-21T00:05:01Z",
      recorded_by: "operator",
    };
    configurationApi.recordHardwareEvidence.mockResolvedValue(captured);

    await expect(store.captureEvidence("calibration")).resolves.toBe(true);
    expect(configurationApi.recordHardwareEvidence).toHaveBeenCalledWith(
      current.configuration_id,
      {
        kind: "calibration",
        configuration_version: current.version,
        topology_fingerprint: current.topology_fingerprint,
      },
    );
    expect(store.evidence).toEqual([captured]);
  });

  it("captures hardware preflight with the exact OCC identity and refreshes the stored report", async () => {
    const store = useHardwareStore();
    const current = record(3);
    current.configuration.configuration_purpose = "hardware_preflight";
    current.build_result = {
      audit_id: "audit-build-3",
      configuration_id: current.configuration_id,
      version: current.version,
      configuration_hash: current.configuration_hash,
      topology_fingerprint: current.topology_fingerprint,
      catalog_snapshot_sha256: current.catalog_snapshot_sha256,
      materialization_hash: "materialization-3",
      artifact_sha256: "artifact-3",
      artifact_signature_b64: "artifact-signature-3",
      artifact_url: "/firmware.bin",
      artifact_role: "hardware_preflight",
      compiler: "arm-none-eabi-g++ 13",
      mcu_profile: "stm32h7",
      elf_sha256: "elf-3",
      elf_path: "/firmware.elf",
      map_sha256: "map-3",
      map_path: "/firmware.map",
      hardware_config_source_sha256: "hardware-source-3",
      state: "succeeded",
      built_at: "2026-07-28T11:00:00Z",
    };
    store.activeConfiguration = current;
    store.probePlan = {
      schema_version: 1,
      configuration_id: current.configuration_id,
      version: current.version,
      configuration_hash: current.configuration_hash,
      catalog_snapshot_sha256: current.catalog_snapshot_sha256,
      topology_fingerprint: current.topology_fingerprint,
      board_id: current.configuration.board.component_id,
      provider_id: "test-provider",
      provider_contract_version: 1,
      transport: "swd_mailbox",
      command_policy: "observation_only",
      max_report_bytes: 8192,
      probe_plan_hash: "e".repeat(64),
      required_probe_keys: [],
      deferred_probe_keys: [],
      prohibited_probe_keys: [],
      channel_ids: ["channel/lins", "channel/iim"],
      channels: [],
      entries: [],
    };

    const captured = {
      kind: "hardware_preflight" as const,
      configuration_version: current.version,
      topology_fingerprint: current.topology_fingerprint,
      source: "hardware" as const,
      probe_channel_ids: ["channel/lins", "channel/iim"],
      producer: {
        kind: "hal" as const,
        implementation_id: "mpilot-target-mailbox-v1",
        device_identity: "mpilot-board-01",
        sample_count: 34,
      },
      passed: false,
      payload: {
        schema_version: 1 as const,
        kind: "hardware_preflight" as const,
        configuration_id: current.configuration_id,
        configuration_version: current.version,
        topology_fingerprint: current.topology_fingerprint,
        probe_channel_ids: ["channel/lins", "channel/iim"],
        configuration_purpose: "hardware_preflight" as const,
        measurement_source: "physical_sensor_bus" as const,
        board_id: "board/mpilot-h753",
        configuration_hash: current.configuration_hash,
        catalog_snapshot_sha256: current.catalog_snapshot_sha256,
        build_audit_id: "audit-build-3",
        artifact_role: "hardware_preflight" as const,
        artifact_sha256: "artifact-3",
        elf_sha256: "elf-3",
        materialization_hash: "materialization-3",
        hardware_config_source_sha256: "hardware-source-3",
        boot_id: "boot-42",
        processor_identity: "mpilot-board-01",
        target_overall_status: 5,
        memory_self_test_passed: true,
        peripheral_bringup_status: 0,
        devices: [
          {
            component_instance_id: "imu-lins-1",
            catalog_id: "component/imu-lins688bf",
            endpoint_id: "endpoint/mpilot/imu-primary",
            driver_id: "driver/drivers_imu_lins688bf",
            device_identity: null,
            status: "probe_failed" as const,
            fault_code: "driver_init_failed" as const,
            probe_attempt_count: 3,
            sample_count: 0,
          },
        ],
      },
      measured_at: "2026-07-28T11:01:00Z",
      evidence_id: "preflight-new",
      configuration_id: current.configuration_id,
      payload_sha256: "payload-preflight-new",
      recorded_at: "2026-07-28T11:01:01Z",
      recorded_by: "operator",
    };
    store.evidence = [{ ...captured, evidence_id: "preflight-old" }];
    configurationApi.recordHardwareEvidence.mockResolvedValue(captured);

    await expect(store.captureEvidence("hardware_preflight")).resolves.toBe(
      true,
    );
    expect(configurationApi.recordHardwareEvidence).toHaveBeenCalledWith(
      current.configuration_id,
      {
        kind: "hardware_preflight",
        configuration_version: current.version,
        topology_fingerprint: current.topology_fingerprint,
      },
    );
    expect(store.evidence).toEqual([captured]);
  });

  it("locks soldered onboard tuples in flight but preserves partial preflight authoring", async () => {
    const store = useHardwareStore();
    const current = record(3);
    current.configuration.components = [
      {
        instance_id: "imu-primary",
        catalog_id: "component/imu-lins688bf",
        role: "imu",
        redundancy_group: "imu-triplex",
      },
    ];
    const assignment = {
      component_instance_id: "imu-primary",
      board_endpoint_id: "endpoint/mpilot-h753/imu_primary",
      transport: "spi" as const,
      bus_instance: "SPI3",
      address_or_node: null,
      application_protocol_id: null,
      driver_id: "driver/drivers_imu_lins688bf",
      power_rail_id: "rail/sensors-3v3",
      connector_id: null,
      pin_aliases: ["CS=PI4"],
      actuator_channels: [],
    };
    current.configuration.assignments = [assignment];
    store.activeConfiguration = current;
    store.activeEtag = '"hwcfg-1-v3"';
    store.catalog = {
      schema_version: 2,
      snapshot_sha256: "catalog-sha",
      source_versions: {
        components: 2,
        board_protocols: 2,
        protocol_schema_versions: ["2"],
      },
      categories: [],
      boards: [],
      components: [],
      protocols: [],
      drivers: [],
      endpoints: [
        {
          id: assignment.board_endpoint_id,
          board_id: "board/mpilot-h753",
          slot: "imu_primary",
          role: "imu",
          transport: "SPI",
          bus_instance: "SPI3",
          pin_aliases: ["CS=PI4"],
          driver_id: assignment.driver_id,
          compatible_driver_ids: [assignment.driver_id],
          binding_domain: "onboard",
          required_peer_endpoint_ids: [],
          compatible_item_ids: ["component/imu-lins688bf"],
          compatible_protocol_ids: [],
          electrical_level_v: 3.3,
          bandwidth_hz: 2000,
          capacity: 1,
          data_ready_mode: "dedicated",
          data_ready_pin_aliases: ["PI7"],
          runtime_status: "available",
          unavailable_reason: null,
          source: "embedded/boards/mpilot-h753/default.bsp",
          source_line: 5,
        },
      ],
    };

    await expect(store.removeComponent("imu-primary")).resolves.toBe(false);
    await expect(store.removeAssignment("imu-primary")).resolves.toBe(false);
    await expect(
      store.saveAssignment({
        ...assignment,
        driver_id: "driver/drivers_imu_icm45686",
      }),
    ).resolves.toBe(false);
    expect(configurationApi.patchHardwareConfiguration).not.toHaveBeenCalled();

    store.catalog.endpoints[0]!.binding_domain = "variant";
    await expect(store.removeAssignment("imu-primary")).resolves.toBe(false);
    expect(configurationApi.patchHardwareConfiguration).not.toHaveBeenCalled();

    current.configuration.configuration_purpose = "hardware_preflight";
    const next = record(4);
    next.configuration.configuration_purpose = "hardware_preflight";
    configurationApi.patchHardwareConfiguration.mockResolvedValue({
      data: next,
      etag: '"hwcfg-1-v4"',
    });
    await expect(store.removeAssignment("imu-primary")).resolves.toBe(true);
    expect(configurationApi.patchHardwareConfiguration).toHaveBeenCalledWith(
      "hwcfg-1",
      { assignments: [] },
      '"hwcfg-1-v3"',
    );
  });

  it("updates one endpoint without deleting its required peer assignment", async () => {
    const store = useHardwareStore();
    const current = record(3);
    current.configuration.configuration_purpose = "hardware_preflight";
    current.configuration.components = [
      {
        instance_id: "fin-actuator-1",
        catalog_id: "component/fin-actuator-ac160",
        role: "fin-actuator",
        redundancy_group: null,
      },
    ];
    const command = {
      component_instance_id: "fin-actuator-1",
      board_endpoint_id: "endpoint/mpilot-h753/servo_command",
      transport: "uart" as const,
      bus_instance: "UART4",
      address_or_node: null,
      application_protocol_id: "protocol/ac160-rs232-v1",
      driver_id: "driver/drivers_actuator_ac160_uart",
      power_rail_id: null,
      connector_id: null,
      pin_aliases: ["AC160 command bus"],
      actuator_channels: [],
    };
    const feedback = {
      ...command,
      board_endpoint_id: "endpoint/mpilot-h753/servo_feedback",
      bus_instance: "USART3_UART7",
      pin_aliases: ["AC160 identifier-routed feedback"],
    };
    current.configuration.assignments = [command, feedback];
    store.activeConfiguration = current;
    store.activeEtag = '"hwcfg-1-v3"';
    const next = record(4);
    next.configuration.configuration_purpose = "hardware_preflight";
    next.configuration.components = current.configuration.components;
    next.configuration.assignments = [
      feedback,
      { ...command, power_rail_id: "rail/actuator-28v" },
    ];
    configurationApi.patchHardwareConfiguration.mockResolvedValue({
      data: next,
      etag: '"hwcfg-1-v4"',
    });

    await expect(
      store.saveAssignment({
        ...command,
        power_rail_id: "rail/actuator-28v",
      }),
    ).resolves.toBe(true);
    expect(configurationApi.patchHardwareConfiguration).toHaveBeenCalledWith(
      "hwcfg-1",
      {
        assignments: [
          feedback,
          { ...command, power_rail_id: "rail/actuator-28v" },
        ],
      },
      '"hwcfg-1-v3"',
    );
  });

  it("authors only component choice and consumes the backend-projected actuator fabric", async () => {
    const store = useHardwareStore();
    const current = record(3);
    current.configuration.configuration_purpose = "hardware_preflight";
    store.activeConfiguration = current;
    store.activeEtag = '"hwcfg-1-v3"';
    store.catalog = catalog("catalog-sha");
    store.catalog.components = [
      {
        id: "component/fin-actuator-ac160",
        category: "fin-actuator",
        name: "AC160",
        manufacturer: null,
        mass_g: 0,
        dimensions_mm: null,
        stats: {},
        source_path: "embedded/drivers/actuator/ac160_uart",
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    const next = record(4);
    next.configuration.configuration_purpose = "hardware_preflight";
    next.configuration.components = [
      {
        instance_id: "fin-actuator-1",
        catalog_id: "component/fin-actuator-ac160",
        role: "fin-actuator",
        redundancy_group: null,
      },
    ];
    next.configuration.assignments = [
      {
        component_instance_id: "fin-actuator-1",
        board_endpoint_id: "endpoint/mpilot-h753/servo_command",
        transport: "uart",
        bus_instance: "UART4",
        address_or_node: null,
        application_protocol_id: "protocol/ac160-rs232-v1",
        driver_id: "driver/drivers_actuator_ac160_uart",
        power_rail_id: "rail/fin-actuator-1",
        connector_id: null,
        pin_aliases: ["AC160 command bus"],
        actuator_channels: [],
      },
      {
        component_instance_id: "fin-actuator-1",
        board_endpoint_id: "endpoint/mpilot-h753/servo_feedback",
        transport: "uart",
        bus_instance: "USART3_UART7",
        address_or_node: null,
        application_protocol_id: "protocol/ac160-rs232-v1",
        driver_id: "driver/drivers_actuator_ac160_uart",
        power_rail_id: "rail/fin-actuator-1",
        connector_id: null,
        pin_aliases: ["AC160 identifier-routed feedback"],
        actuator_channels: [],
      },
    ];
    next.configuration.power = {
      battery_instance_id: null,
      rails: [
        {
          rail_id: "rail/fin-actuator-1",
          nominal_voltage_v: 28,
          current_limit_a: 1.43,
          source_instance_id: null,
        },
      ],
      known_loads: [
        {
          component_instance_id: "fin-actuator-1",
          rail_id: "rail/fin-actuator-1",
          current_max_a: 1.43,
          evidence_basis: "manufacturer_maximum",
        },
      ],
    };
    configurationApi.patchHardwareConfiguration.mockResolvedValue({
      data: next,
      etag: '"hwcfg-1-v4"',
    });

    await expect(
      store.addComponent("component/fin-actuator-ac160"),
    ).resolves.toBe("fin-actuator-1");
    expect(configurationApi.patchHardwareConfiguration).toHaveBeenCalledWith(
      "hwcfg-1",
      { components: next.configuration.components },
      '"hwcfg-1-v3"',
    );
    expect(store.activeConfiguration?.configuration.assignments).toHaveLength(
      2,
    );
    expect(
      store.activeConfiguration?.configuration.assignments.map(
        (assignment) => assignment.power_rail_id,
      ),
    ).toEqual(["rail/fin-actuator-1", "rail/fin-actuator-1"]);
    expect(store.activeConfiguration?.configuration.power.known_loads).toEqual([
      expect.objectContaining({
        component_instance_id: "fin-actuator-1",
        evidence_basis: "manufacturer_maximum",
      }),
    ]);
  });

  it("makes the first battery the primary rail source atomically", async () => {
    const store = useHardwareStore();
    const current = record(3);
    current.configuration.power.rails = [
      {
        rail_id: "rail/avionics-5v",
        nominal_voltage_v: 5,
        current_limit_a: 3,
        source_instance_id: null,
      },
    ];
    store.activeConfiguration = current;
    store.activeEtag = '"hwcfg-1-v3"';
    store.catalog = catalog("catalog-sha");
    store.catalog.components = [
      {
        id: "component/battery-li-ion-6s-3500",
        category: "battery",
        name: "Li-Ion 6S 3500mAh",
        manufacturer: "Generic",
        mass_g: 0,
        dimensions_mm: null,
        stats: { voltage_v: 22.2 },
        source_path:
          "data/components/_non_driver/battery/battery-li-ion-6s-3500.yaml",
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    const next = record(4);
    next.configuration.components = [
      {
        instance_id: "battery-1",
        catalog_id: "component/battery-li-ion-6s-3500",
        role: "battery",
        redundancy_group: null,
      },
    ];
    next.configuration.power = {
      ...current.configuration.power,
      battery_instance_id: "battery-1",
      rails: current.configuration.power.rails.map((rail) => ({
        ...rail,
        source_instance_id: "battery-1",
      })),
    };
    configurationApi.patchHardwareConfiguration.mockResolvedValue({
      data: next,
      etag: '"hwcfg-1-v4"',
    });

    await expect(
      store.addComponent("component/battery-li-ion-6s-3500"),
    ).resolves.toBe("battery-1");
    expect(configurationApi.patchHardwareConfiguration).toHaveBeenCalledWith(
      "hwcfg-1",
      {
        components: next.configuration.components,
        power: next.configuration.power,
      },
      '"hwcfg-1-v3"',
    );
  });

  it("keeps additional batteries independent until their physical rails are authored", async () => {
    const store = useHardwareStore();
    const current = record(3);
    current.configuration.components = [
      {
        instance_id: "battery-1",
        catalog_id: "component/battery-li-ion-6s-3500",
        role: "battery",
        redundancy_group: null,
      },
    ];
    current.configuration.power = {
      battery_instance_id: "battery-1",
      rails: [
        {
          rail_id: "rail/avionics-5v",
          nominal_voltage_v: 5,
          current_limit_a: 3,
          source_instance_id: "battery-1",
        },
      ],
      known_loads: [],
    };
    store.activeConfiguration = current;
    store.activeEtag = '"hwcfg-1-v3"';
    store.catalog = catalog("catalog-sha");
    store.catalog.components = [
      {
        id: "component/battery-lipo-4s-2200",
        category: "battery",
        name: "LiPo 4S 2200mAh",
        manufacturer: "Generic",
        mass_g: 0,
        dimensions_mm: null,
        stats: { voltage_v: 14.8 },
        source_path:
          "data/components/_non_driver/battery/battery-lipo-4s-2200.yaml",
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    const next = record(4);
    next.configuration.components = [
      ...current.configuration.components,
      {
        instance_id: "battery-2",
        catalog_id: "component/battery-lipo-4s-2200",
        role: "battery",
        redundancy_group: null,
      },
    ];
    next.configuration.power = current.configuration.power;
    configurationApi.patchHardwareConfiguration.mockResolvedValue({
      data: next,
      etag: '"hwcfg-1-v4"',
    });

    await expect(
      store.addComponent("component/battery-lipo-4s-2200"),
    ).resolves.toBe("battery-2");
    expect(configurationApi.patchHardwareConfiguration).toHaveBeenCalledWith(
      "hwcfg-1",
      { components: next.configuration.components },
      '"hwcfg-1-v3"',
    );
    expect(
      store.activeConfiguration?.configuration.power.rails[0]
        .source_instance_id,
    ).toBe("battery-1");
  });
});
