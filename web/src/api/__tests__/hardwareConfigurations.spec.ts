import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../client";
import {
  buildHardwareConfiguration,
  archiveHardwareConfiguration,
  createHardwareConfiguration,
  createHardwareConfigurationRevision,
  fetchHardwareCatalogV2,
  getHardwareConfiguration,
  getHardwareProbePlan,
  getHardwareTopology,
  listHardwareConfigurations,
  listHardwareEvidence,
  materializeHardwareConfiguration,
  patchHardwareConfiguration,
  readHardwareConfigurationEtag,
  rebindHardwareConfiguration,
  recordHardwareEvidence,
  signHardwareConfiguration,
  validateHardwareConfiguration,
} from "../hardwareConfigurations";
import type {
  HardwareBuildBinding,
  HardwareCatalogV2,
  HardwareConfigurationCreate,
  HardwareConfigurationRecord,
  HardwareConfigurationV2,
  HardwareEvidenceCaptureRequest,
  HardwareEvidenceRecord,
  HardwareIdentityBinding,
  HardwareMaterializationResult,
  HardwareProbePlan,
  HardwareSignResponse,
  HardwareTopologyProjection,
  HardwareValidationResult,
} from "@/types/hardwareConfiguration";

const HASH_A = "a".repeat(64);
const HASH_B = "b".repeat(64);
const HASH_C = "c".repeat(64);

const hardwareCatalog: HardwareCatalogV2 = {
  schema_version: 2,
  snapshot_sha256: HASH_A,
  source_versions: {
    components: 2,
    board_protocols: 1,
    protocol_schema_versions: ["1.0"],
  },
  categories: [
    {
      id: "imu",
      runtime_status: "available",
      unavailable_reason: null,
      item_ids: ["component/imu-bmi088"],
    },
  ],
  boards: [
    {
      id: "board/pixhawk-6x",
      display_name: "Pixhawk 6X",
      profile: "mcu",
      dal_target: "B",
      physical_validation_level: "catalog_only",
      physical_validation_evidence: null,
      runtime_status: "available",
      unavailable_reason: null,
      endpoint_ids: ["endpoint/pixhawk-6x/imu-primary"],
      driver_ids: ["driver/drivers_imu_bmi088"],
      source_board_yaml: "embedded/boards/pixhawk-6x/board.yaml",
      source_bsp: "embedded/boards/pixhawk-6x/bsp.cpp",
      source_pin_map: null,
      revision_detection: null,
      variants: [],
      hardware_probe_provider: null,
    },
  ],
  components: [
    {
      id: "component/imu-bmi088",
      category: "imu",
      name: "BMI088",
      manufacturer: "Bosch",
      mass_g: 1.2,
      dimensions_mm: [4.5, 3, 0.95],
      stats: { gyro_range_dps: 2000, interface: "SPI" },
      source_path: "data/components/imu-bmi088.yaml",
      physical_validation_level: "catalog_only",
      runtime_status: "available",
      unavailable_reason: null,
    },
  ],
  protocols: [
    {
      id: "protocol/uavcan",
      display_name: "UAVCAN",
      kind: "application",
      transports: ["can"],
      dal_target: "B",
      applicable_profiles: ["mcu", "linux"],
      driver_ids: ["driver/drivers_imu_bmi088"],
      implementation_path: "embedded/protocols/uavcan",
      source_path: "data/hw_catalog/protocols.yaml",
      runtime_status: "available",
      unavailable_reason: null,
    },
  ],
  drivers: [
    {
      id: "driver/drivers_imu_bmi088",
      token: "drivers/imu/bmi088",
      applicable_profiles: ["mcu"],
      endpoint_ids: ["endpoint/pixhawk-6x/imu-primary"],
      component_ids: ["component/imu-bmi088"],
      protocol_ids: ["protocol/uavcan"],
      implementation_paths: ["embedded/drivers/imu/bmi088"],
      electrical_level_v: 3.3,
      bandwidth_hz: 1000,
      runtime_status: "available",
      unavailable_reason: null,
    },
  ],
  endpoints: [
    {
      id: "endpoint/pixhawk-6x/imu-primary",
      board_id: "board/pixhawk-6x",
      slot: "imu-primary",
      role: "imu",
      transport: "spi",
      bus_instance: "SPI1",
      pin_aliases: ["SCK", "MISO", "MOSI", "CS"],
      driver_id: "driver/drivers_imu_bmi088",
      compatible_driver_ids: ["driver/drivers_imu_bmi088"],
      binding_domain: "variant",
      required_peer_endpoint_ids: [],
      compatible_item_ids: ["component/imu-bmi088"],
      compatible_protocol_ids: ["protocol/uavcan"],
      electrical_level_v: 3.3,
      bandwidth_hz: 1000,
      capacity: 1,
      data_ready_mode: "dedicated",
      data_ready_pin_aliases: ["DRDY"],
      runtime_status: "available",
      unavailable_reason: null,
      source: "embedded/boards/pixhawk-6x/bsp.cpp",
      source_line: 42,
    },
  ],
};

const identity: HardwareIdentityBinding = {
  vehicle_id: "vehicle-1",
  vehicle_signed_hash: HASH_A,
};

const configuration: HardwareConfigurationV2 = {
  schema_version: 2,
  configuration_purpose: "flight",
  identity,
  board: {
    component_id: "board/pixhawk-6x",
    board_profile: "mcu",
    variant_id: null,
  },
  components: [
    {
      instance_id: "imu-primary",
      catalog_id: "component/imu-bmi088",
      role: "imu",
      redundancy_group: null,
    },
  ],
  assignments: [
    {
      component_instance_id: "imu-primary",
      board_endpoint_id: "endpoint/pixhawk-6x/imu-primary",
      transport: "i2c",
      bus_instance: "I2C1",
      address_or_node: "0x68",
      application_protocol_id: null,
      driver_id: "driver/drivers_imu_bmi088",
      power_rail_id: "rail/avionics-3v3",
      connector_id: "J9",
      pin_aliases: ["SCL", "SDA"],
      actuator_channels: [],
    },
  ],
  power: {
    battery_instance_id: null,
    rails: [
      {
        rail_id: "rail/avionics-3v3",
        nominal_voltage_v: 3.3,
        current_limit_a: 2,
        source_instance_id: null,
      },
    ],
    known_loads: [
      {
        component_instance_id: "imu-primary",
        rail_id: "rail/avionics-3v3",
        current_max_a: 0.02,
        evidence_basis: "engineering_limit",
      },
    ],
  },
  applicability: {
    vehicle_family: "single_stage_tactical",
    stabilization_mode: "fin",
    target_profile: "mcu",
  },
  validation: {
    catalog_snapshot_sha256: HASH_B,
    topology_fingerprint: HASH_C,
  },
};

const record: HardwareConfigurationRecord = {
  configuration_id: "cfg-1",
  owner_actor: "operator",
  version: 1,
  configuration,
  configuration_hash: HASH_A,
  topology_fingerprint: HASH_C,
  catalog_snapshot_sha256: HASH_B,
  created_at: "2026-07-21T10:00:00Z",
  updated_at: "2026-07-21T10:00:00Z",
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

const validation: HardwareValidationResult = {
  configuration_id: record.configuration_id,
  version: record.version,
  configuration_hash: record.configuration_hash,
  topology_fingerprint: record.topology_fingerprint,
  catalog_snapshot_sha256: record.catalog_snapshot_sha256,
  ok: true,
  findings: [],
  validated_at: "2026-07-21T10:01:00Z",
};

const materialization: HardwareMaterializationResult = {
  configuration_id: record.configuration_id,
  version: record.version,
  configuration_hash: record.configuration_hash,
  topology_fingerprint: record.topology_fingerprint,
  catalog_snapshot_sha256: record.catalog_snapshot_sha256,
  manifest_hash: HASH_A,
  manifest_path: "/tmp/hardware/manifest.json",
  header_path: "/tmp/hardware/generated.hpp",
  source_path: "/tmp/hardware/generated.cpp",
  cmake_path: "/tmp/hardware/CMakeLists.txt",
};

const build: HardwareBuildBinding = {
  audit_id: "audit-build-1",
  configuration_id: record.configuration_id,
  version: record.version,
  configuration_hash: record.configuration_hash,
  topology_fingerprint: record.topology_fingerprint,
  catalog_snapshot_sha256: record.catalog_snapshot_sha256,
  materialization_hash: HASH_A,
  artifact_sha256: HASH_B,
  artifact_signature_b64: "artifact-signature",
  artifact_url: `/api/hardware-configurations/${record.configuration_id}/builds/audit-build-1/firmware.bin`,
  artifact_role: "hardware_preflight",
  compiler: "arm-none-eabi-g++ 13",
  mcu_profile: "stm32h7",
  elf_sha256: HASH_A,
  elf_path: "/tmp/build/firmware.elf",
  map_sha256: HASH_B,
  map_path: "/tmp/build/firmware.map",
  hardware_config_source_sha256: HASH_C,
  state: "succeeded",
  built_at: "2026-07-21T10:03:00Z",
};

const topology: HardwareTopologyProjection = {
  configuration_id: record.configuration_id,
  version: record.version,
  catalog_snapshot_sha256: record.catalog_snapshot_sha256,
  topology_fingerprint: record.topology_fingerprint,
  nodes: [
    {
      node_id: "board/pixhawk-6x",
      kind: "board",
      label: "pixhawk-6x",
      catalog_id: "board/pixhawk-6x",
    },
  ],
  edges: [],
};

const probePlan: HardwareProbePlan = {
  schema_version: 1,
  configuration_id: record.configuration_id,
  version: record.version,
  configuration_hash: record.configuration_hash,
  catalog_snapshot_sha256: record.catalog_snapshot_sha256,
  topology_fingerprint: record.topology_fingerprint,
  board_id: record.configuration.board.component_id,
  provider_id: "legacy-test-provider",
  provider_contract_version: 1,
  transport: "swd_mailbox",
  command_policy: "observation_only",
  max_report_bytes: 8192,
  probe_plan_hash: "d".repeat(64),
  required_probe_keys: ["legacy/data-imu-primary"],
  deferred_probe_keys: [],
  prohibited_probe_keys: [],
  channel_ids: ["data-imu-primary"],
  channels: [
    {
      channel_id: "data-imu-primary",
      kind: "data",
      source_node_id: "board/pixhawk-6x",
      target_node_id: "imu-primary",
      endpoint_id: "endpoint/pixhawk-6x/imu-primary",
      transport: "spi",
      bus_instance: "SPI1",
      address_or_node: "CS0",
      application_protocol_id: null,
      driver_id: "driver/drivers_imu_bmi088",
      connector_id: null,
      pin_aliases: ["SCK", "MISO", "MOSI", "CS"],
    },
  ],
  entries: [],
};

const evidenceCaptureRequest: HardwareEvidenceCaptureRequest = {
  kind: "inventory",
  configuration_version: 1,
  topology_fingerprint: HASH_C,
};

const evidence: HardwareEvidenceRecord = {
  ...evidenceCaptureRequest,
  source: "hardware",
  probe_channel_ids: [...probePlan.channel_ids],
  producer: {
    kind: "hal",
    implementation_id: "pixhawk-hal-v1",
    device_identity: "serial-123",
    sample_count: 4,
  },
  passed: true,
  payload: {
    schema_version: 1,
    kind: "inventory",
    configuration_id: record.configuration_id,
    configuration_version: record.version,
    topology_fingerprint: record.topology_fingerprint,
    probe_channel_ids: [...probePlan.channel_ids],
    devices: [
      {
        component_instance_id: "imu-primary",
        catalog_id: "component/imu-bmi088",
        device_identity: "bmi088-serial-1",
        health: "healthy",
        sample_count: 4,
      },
    ],
  },
  measured_at: "2026-07-21T10:02:00Z",
  evidence_id: "evidence-1",
  configuration_id: record.configuration_id,
  payload_sha256: HASH_A,
  recorded_at: "2026-07-21T10:02:01Z",
  recorded_by: "hardware-bridge",
};

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("hardwareConfigurations client", () => {
  it("fetches HardwareCatalogV2 from the API-prefixed catalog path", async () => {
    const spy = vi
      .spyOn(api, "get")
      .mockResolvedValue({ data: hardwareCatalog } as never);

    await expect(fetchHardwareCatalogV2()).resolves.toBe(hardwareCatalog);
    expect(spy).toHaveBeenCalledWith("/hardware/catalog");
  });

  it("lists with the exact owner and vehicle_id query names", async () => {
    const spy = vi
      .spyOn(api, "get")
      .mockResolvedValue({ data: [record] } as never);

    await expect(
      listHardwareConfigurations({
        owner: "operator",
        vehicle_id: "vehicle-1",
      }),
    ).resolves.toEqual([record]);
    expect(spy).toHaveBeenCalledWith("/hardware-configurations", {
      params: { owner: "operator", vehicle_id: "vehicle-1" },
    });
  });

  it("creates the exact wrapper body and returns the response ETag", async () => {
    const body: HardwareConfigurationCreate = { configuration };
    const spy = vi.spyOn(api, "post").mockResolvedValue({
      data: record,
      headers: { etag: '"1"' },
    } as never);

    await expect(createHardwareConfiguration(body)).resolves.toEqual({
      data: record,
      etag: '"1"',
    });
    expect(spy).toHaveBeenCalledWith("/hardware-configurations", body);
  });

  it("gets an encoded configuration id and accepts the canonical ETag header", async () => {
    const spy = vi.spyOn(api, "get").mockResolvedValue({
      data: record,
      headers: { ETag: '"4"' },
    } as never);

    await expect(getHardwareConfiguration("cfg/alpha?1")).resolves.toEqual({
      data: record,
      etag: '"4"',
    });
    expect(spy).toHaveBeenCalledWith(
      "/hardware-configurations/cfg%2Falpha%3F1",
    );
  });

  it("PATCH requires and forwards the exact opaque If-Match value", async () => {
    const spy = vi.spyOn(api, "patch").mockResolvedValue({
      data: { ...record, version: 8 },
      headers: { etag: '"8"' },
    } as never);
    const patch = { assignments: configuration.assignments };

    await expect(
      patchHardwareConfiguration("cfg-1", patch, '"7"'),
    ).resolves.toMatchObject({ etag: '"8"', data: { version: 8 } });
    expect(spy).toHaveBeenCalledWith("/hardware-configurations/cfg-1", patch, {
      headers: { "If-Match": '"7"' },
    });
  });

  it("rejects a missing If-Match before issuing PATCH", async () => {
    const spy = vi.spyOn(api, "patch");
    await expect(patchHardwareConfiguration("cfg-1", {}, "  ")).rejects.toThrow(
      "exact non-empty ETag",
    );
    expect(spy).not.toHaveBeenCalled();
  });

  it("rebinds with the identity body, exact If-Match, and fresh ETag", async () => {
    const spy = vi.spyOn(api, "post").mockResolvedValue({
      data: { ...record, version: 2 },
      headers: { etag: '"2"' },
    } as never);

    await expect(
      rebindHardwareConfiguration("cfg-1", identity, '"1"'),
    ).resolves.toMatchObject({ etag: '"2"', data: { version: 2 } });
    expect(spy).toHaveBeenCalledWith(
      "/hardware-configurations/cfg-1/rebind",
      identity,
      { headers: { "If-Match": '"1"' } },
    );
  });

  it("creates an explicit successor and archives with exact OCC", async () => {
    const successor = {
      ...record,
      configuration_id: "cfg-2",
      supersedes_configuration_id: "cfg-1",
    };
    const postSpy = vi.spyOn(api, "post").mockResolvedValue({
      data: successor,
      headers: { etag: '"1"' },
    } as never);
    await expect(
      createHardwareConfigurationRevision("cfg-1", { identity }),
    ).resolves.toEqual({ data: successor, etag: '"1"' });
    expect(postSpy).toHaveBeenCalledWith(
      "/hardware-configurations/cfg-1/revisions",
      { identity },
    );

    const archived = {
      ...record,
      archived_at: "2026-07-21T11:00:00Z",
      archived_by: "operator",
    };
    const deleteSpy = vi.spyOn(api, "delete").mockResolvedValue({
      data: archived,
      headers: { etag: '"1"' },
    } as never);
    await expect(archiveHardwareConfiguration("cfg-1", '"1"')).resolves.toEqual(
      { data: archived, etag: '"1"' },
    );
    expect(deleteSpy).toHaveBeenCalledWith("/hardware-configurations/cfg-1", {
      headers: { "If-Match": '"1"' },
    });
  });

  it("validates with no invented body and returns the endpoint ETag", async () => {
    const spy = vi.spyOn(api, "post").mockResolvedValue({
      data: validation,
      headers: { etag: '"1"' },
    } as never);

    await expect(
      validateHardwareConfiguration("cfg-1", '"1"'),
    ).resolves.toEqual({ data: validation, etag: '"1"' });
    expect(spy).toHaveBeenCalledWith(
      "/hardware-configurations/cfg-1/validate",
      undefined,
      { headers: { "If-Match": '"1"' } },
    );
  });

  it("materializes the exact OCC snapshot with no invented body", async () => {
    const spy = vi.spyOn(api, "post").mockResolvedValue({
      data: materialization,
      headers: { etag: '"1"' },
    } as never);
    await expect(
      materializeHardwareConfiguration("cfg-1", '"1"'),
    ).resolves.toEqual({ data: materialization, etag: '"1"' });
    expect(spy).toHaveBeenCalledWith(
      "/hardware-configurations/cfg-1/materialize",
      undefined,
      { headers: { "If-Match": '"1"' } },
    );
  });

  it("builds the exact OCC snapshot with no legacy build request", async () => {
    const spy = vi.spyOn(api, "post").mockResolvedValue({
      data: build,
      headers: { etag: '"1"' },
    } as never);
    await expect(buildHardwareConfiguration("cfg-1", '"1"')).resolves.toEqual({
      data: build,
      etag: '"1"',
    });
    expect(spy).toHaveBeenCalledWith(
      "/hardware-configurations/cfg-1/build",
      undefined,
      { headers: { "If-Match": '"1"' } },
    );
  });

  it("fetches the deterministic topology URL", async () => {
    const spy = vi
      .spyOn(api, "get")
      .mockResolvedValue({ data: topology } as never);
    await expect(getHardwareTopology("cfg-1")).resolves.toBe(topology);
    expect(spy).toHaveBeenCalledWith("/hardware-configurations/cfg-1/topology");
  });

  it("fetches the topology-derived physical probe plan", async () => {
    const spy = vi
      .spyOn(api, "get")
      .mockResolvedValue({ data: probePlan } as never);
    await expect(getHardwareProbePlan("cfg-1")).resolves.toBe(probePlan);
    expect(spy).toHaveBeenCalledWith(
      "/hardware-configurations/cfg-1/probe-plan",
    );
  });

  it("lists and records evidence on the same configuration resource", async () => {
    const getSpy = vi
      .spyOn(api, "get")
      .mockResolvedValue({ data: [evidence] } as never);
    await expect(listHardwareEvidence("cfg-1")).resolves.toEqual([evidence]);
    expect(getSpy).toHaveBeenCalledWith(
      "/hardware-configurations/cfg-1/evidence",
    );

    const postSpy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: evidence } as never);
    await expect(
      recordHardwareEvidence("cfg-1", evidenceCaptureRequest),
    ).resolves.toBe(evidence);
    expect(evidenceCaptureRequest).not.toHaveProperty("probe_channel_ids");
    expect(evidence.probe_channel_ids).toEqual(probePlan.channel_ids);
    expect(postSpy).toHaveBeenCalledWith(
      "/hardware-configurations/cfg-1/evidence",
      evidenceCaptureRequest,
    );
  });

  it("posts the complete sign identity to the sign endpoint", async () => {
    const body = {
      expected_version: 1,
      expected_configuration_hash: HASH_A,
      expected_topology_fingerprint: HASH_C,
    };
    const signed: HardwareSignResponse = {
      configuration_id: "cfg-1",
      version: 1,
      signed_hash: HASH_B,
      signature_b64: "c2lnbmF0dXJl",
      manifest: {
        schema_version: 2,
        configuration_id: "cfg-1",
        version: 1,
        configuration_hash: HASH_A,
        topology_fingerprint: HASH_C,
        catalog_snapshot_sha256: HASH_B,
        identity,
        evidence_hashes: { inventory: HASH_A },
        build_artifact_sha256: HASH_B,
        build_artifact_role: "hardware_preflight",
        materialization_hash: HASH_C,
        signed_at: "2026-07-21T10:03:00Z",
        signed_by: "operator",
      },
    };
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: signed } as never);

    await expect(signHardwareConfiguration("cfg-1", body)).resolves.toBe(
      signed,
    );
    expect(spy).toHaveBeenCalledWith(
      "/hardware-configurations/cfg-1/sign",
      body,
    );
  });

  it("fails loudly when an ETag-bearing response omits ETag", () => {
    expect(() =>
      readHardwareConfigurationEtag({ headers: {} } as never),
    ).toThrow("missing its ETag");
  });

  it("propagates API failures unchanged", async () => {
    const failure = new Error("409 configuration_version_conflict");
    vi.spyOn(api, "get").mockRejectedValue(failure);

    await expect(getHardwareTopology("cfg-1")).rejects.toBe(failure);
  });
});
