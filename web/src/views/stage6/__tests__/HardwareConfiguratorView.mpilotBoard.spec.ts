// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useI18n } from "@/i18n/useI18n";
import HardwareTopologyCanvas from "@/components/hwConfigurator/HardwareTopologyCanvas.vue";
import { useHardwareStore } from "@/stores/useHardwareStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import type {
  HardwareBoardV2,
  HardwareCatalogV2,
  HardwareConfigurationRecord,
  HardwareEvidenceRecord,
  HardwareEvidenceKind,
  HardwarePreflightFaultCode,
  HardwareProbePlan,
  HardwareTopologyProjection,
} from "@/types/hardwareConfiguration";
import HardwareConfiguratorView from "@/views/stage6/HardwareConfiguratorView.vue";

const routerMock = vi.hoisted(() => ({
  query: { mode: "configure", configurationId: "hwcfg-mpilot" },
  replace: vi.fn(),
}));

vi.mock("vue-router", () => ({
  useRoute: () => ({ query: routerMock.query }),
  useRouter: () => ({ replace: routerMock.replace }),
}));

const MPILOT_BOARD: HardwareBoardV2 = {
  id: "board/mpilot-h753",
  display_name: "mPilot STM32H753",
  profile: "mcu",
  dal_target: "B",
  physical_validation_level: "pcb_fabricated",
  physical_validation_evidence:
    "docs/validation/mpilot-h753/board_bench_2026-07-19.md",
  runtime_status: "available",
  unavailable_reason: null,
  endpoint_ids: ["endpoint/mpilot/imu", "endpoint/mpilot/fdcan"],
  driver_ids: ["driver/mpilot/imu", "driver/mpilot/fdcan"],
  source_board_yaml: "embedded/boards/mpilot-h753/board.yaml",
  source_bsp: "embedded/boards/mpilot-h753/default.bsp",
  source_pin_map: "embedded/boards/mpilot-h753/pin_map.hpp",
  revision_detection: null,
  variants: [],
  hardware_probe_provider: null,
};

const BUS_CLOSE_FAULT: HardwarePreflightFaultCode = "bus_close_failed";

const viewSource = readFileSync(
  resolve(process.cwd(), "src/views/stage6/HardwareConfiguratorView.vue"),
  "utf-8",
);

function catalog(): HardwareCatalogV2 {
  return {
    schema_version: 2,
    snapshot_sha256: "catalog-mpilot-sha",
    source_versions: {
      components: 2,
      board_protocols: 2,
      protocol_schema_versions: ["2"],
    },
    categories: [],
    boards: [MPILOT_BOARD],
    components: [],
    protocols: [],
    drivers: [],
    endpoints: [],
  };
}

function record(): HardwareConfigurationRecord {
  return {
    configuration_id: "hwcfg-mpilot",
    owner_actor: "operator",
    version: 1,
    configuration: {
      schema_version: 2,
      configuration_purpose: "hardware_preflight",
      identity: {
        vehicle_id: "vehicle-1",
        vehicle_signed_hash: "vehicle-hash",
      },
      board: {
        component_id: MPILOT_BOARD.id,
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
    configuration_hash: "configuration-mpilot-sha",
    topology_fingerprint: "topology-mpilot-sha",
    catalog_snapshot_sha256: "catalog-mpilot-sha",
    created_at: "2026-07-28T00:00:00Z",
    updated_at: "2026-07-28T00:00:00Z",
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

function topology(): HardwareTopologyProjection {
  return {
    configuration_id: "hwcfg-mpilot",
    version: 1,
    catalog_snapshot_sha256: "catalog-mpilot-sha",
    topology_fingerprint: "topology-mpilot-sha",
    nodes: [
      {
        node_id: MPILOT_BOARD.id,
        kind: "board",
        label: MPILOT_BOARD.display_name,
        catalog_id: MPILOT_BOARD.id,
      },
    ],
    edges: [],
  };
}

function currentBuildRecord(): HardwareConfigurationRecord {
  const current = record();
  current.build_result = {
    audit_id: "audit-mpilot-1",
    configuration_id: current.configuration_id,
    version: current.version,
    configuration_hash: current.configuration_hash,
    topology_fingerprint: current.topology_fingerprint,
    catalog_snapshot_sha256: current.catalog_snapshot_sha256,
    materialization_hash: "materialization-mpilot-1",
    artifact_sha256: "artifact-mpilot-1",
    artifact_signature_b64: "signature-mpilot-1",
    artifact_url: "/api/hardware/firmware.bin",
    artifact_role: "hardware_preflight",
    compiler: "arm-none-eabi-g++ 13",
    mcu_profile: "stm32h7",
    elf_sha256: "elf-mpilot-1",
    elf_path: "/tmp/mpilot.elf",
    map_sha256: "map-mpilot-1",
    map_path: "/tmp/mpilot.map",
    hardware_config_source_sha256: "hardware-source-mpilot-1",
    state: "succeeded",
    built_at: "2026-07-28T14:00:00Z",
  };
  return current;
}

function signingReadyRecord(
  purpose: "flight" | "hardware_preflight",
): HardwareConfigurationRecord {
  const current = currentBuildRecord();
  current.configuration.configuration_purpose = purpose;
  current.validation_result = {
    configuration_id: current.configuration_id,
    version: current.version,
    configuration_hash: current.configuration_hash,
    topology_fingerprint: current.topology_fingerprint,
    catalog_snapshot_sha256: current.catalog_snapshot_sha256,
    ok: true,
    findings: [],
    validated_at: "2026-07-28T13:59:00Z",
  };
  return current;
}

function probePlan(current: HardwareConfigurationRecord): HardwareProbePlan {
  return {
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
    probe_plan_hash: "a".repeat(64),
    required_probe_keys: ["board/core"],
    deferred_probe_keys: ["external/gps"],
    prohibited_probe_keys: [],
    channel_ids: ["channel/lins", "channel/iim"],
    channels: [],
    entries: [],
  };
}

function l431ProbePlan(current: HardwareConfigurationRecord): HardwareProbePlan {
  const base = probePlan(current);
  return {
    ...base,
    required_probe_keys: ["board/core"],
    deferred_probe_keys: ["fuze/l431-presence", "ignition/l431-fdcan2"],
    prohibited_probe_keys: ["ignition/l431-pulse"],
    channel_ids: ["channel/l431-fdcan2"],
    channels: [
      {
        channel_id: "channel/l431-fdcan2",
        kind: "pyro",
        source_node_id: MPILOT_BOARD.id,
        target_node_id: "l431-ignition",
        endpoint_id: "endpoint/mpilot-h753/ignition",
        transport: "fdcan2",
        bus_instance: "FDCAN2",
        address_or_node: "1",
        application_protocol_id: "protocol/l431-ignition-v1",
        driver_id: "driver/drivers_ignition_l431_fdcan_pending",
        connector_id: "P12",
        pin_aliases: ["FDCAN2_RX", "FDCAN2_TX"],
      },
    ],
    entries: [
      {
        probe_key: "fuze/l431-presence",
        source_kind: "endpoint",
        endpoint_id: "endpoint/mpilot-h753/fuze",
        endpoint_slot: "fuze",
        component_instance_id: "l431-fuze",
        component_catalog_id: "component/l431-fuze",
        requirement: "configured_external",
        board_preflight_policy: "deferred",
        assemble_policy: "deferred",
        observability: "identity_only",
        sample_schema_id: "l431-fuze-presence-v1",
        safety_class: "non_actuating_identity_query",
        handler_id: "mpilot-h753-l431-fuze-presence",
        cadence_hz: null,
        freshness_ms: null,
        source: "hardware_probe_plan",
        selected: true,
        required_for_board_preflight: false,
        channel_ids: ["channel/l431-fdcan2"],
        transport: "fdcan2",
        bus_instance: "FDCAN2",
        address_or_node: "1",
        application_protocol_id: "protocol/l431-fuze-presence-v1",
        driver_id: "driver/drivers_fuze_l431_fdcan",
        connector_id: "P12",
        pin_aliases: ["FDCAN2_RX", "FDCAN2_TX"],
      },
      {
        probe_key: "ignition/l431-fdcan2",
        source_kind: "endpoint",
        endpoint_id: "endpoint/mpilot-h753/ignition",
        endpoint_slot: "ignition",
        component_instance_id: "l431-ignition",
        component_catalog_id: "component/l431-ignition",
        requirement: "configured_external",
        board_preflight_policy: "prohibited",
        assemble_policy: "prohibited",
        observability: "active_test_prohibited",
        sample_schema_id: "l431-ignition-command-v1",
        safety_class: "active_test_prohibited",
        handler_id: "mpilot-h753-l431-board-event",
        cadence_hz: null,
        freshness_ms: null,
        source: "hardware_probe_plan",
        selected: true,
        required_for_board_preflight: false,
        channel_ids: ["channel/l431-fdcan2"],
        transport: "fdcan2",
        bus_instance: "FDCAN2",
        address_or_node: "1",
        application_protocol_id: "protocol/l431-ignition-v1",
        driver_id: "driver/drivers_ignition_l431_fdcan_pending",
        connector_id: "P12",
        pin_aliases: ["FDCAN2_RX", "FDCAN2_TX"],
      },
    ],
  };
}

type BaseEvidenceKind = Exclude<HardwareEvidenceKind, "hardware_preflight">;

function baseEvidence(
  current: HardwareConfigurationRecord,
  kind: BaseEvidenceKind,
): HardwareEvidenceRecord {
  const payloadIdentity = {
    schema_version: 1 as const,
    configuration_id: current.configuration_id,
    configuration_version: current.version,
    topology_fingerprint: current.topology_fingerprint,
    probe_channel_ids: [`channel/${kind}`],
  };
  const recordIdentity = {
    configuration_version: current.version,
    topology_fingerprint: current.topology_fingerprint,
    source: "hardware" as const,
    probe_channel_ids: [`channel/${kind}`],
    producer: {
      kind: "hal" as const,
      implementation_id: "mpilot-target-mailbox-v1",
      device_identity: "mpilot-board-01",
      sample_count: 1,
    },
    passed: true,
    measured_at: "2026-07-28T14:01:00Z",
    evidence_id: `evidence-${kind}`,
    configuration_id: current.configuration_id,
    payload_sha256: `payload-${kind}`,
    recorded_at: "2026-07-28T14:01:01Z",
    recorded_by: "operator",
  };

  switch (kind) {
    case "inventory":
      return {
        ...recordIdentity,
        kind,
        payload: { ...payloadIdentity, kind, devices: [] },
      };
    case "wiring":
      return {
        ...recordIdentity,
        kind,
        payload: { ...payloadIdentity, kind, channels: [] },
      };
    case "calibration":
      return {
        ...recordIdentity,
        kind,
        payload: { ...payloadIdentity, kind, calibrations: [] },
      };
    case "actuator":
      return {
        ...recordIdentity,
        kind,
        payload: { ...payloadIdentity, kind, channels: [] },
      };
    case "power":
      return {
        ...recordIdentity,
        kind,
        payload: { ...payloadIdentity, kind, rails: [] },
      };
    case "comms":
      return {
        ...recordIdentity,
        kind,
        payload: { ...payloadIdentity, kind, channels: [] },
      };
  }
}

function preflightEvidence(
  current: HardwareConfigurationRecord,
): HardwareEvidenceRecord {
  const build = current.build_result;
  if (!build) throw new Error("Preflight fixture requires a current build.");
  return {
    kind: "hardware_preflight",
    configuration_version: current.version,
    topology_fingerprint: current.topology_fingerprint,
    source: "hardware",
    probe_channel_ids: ["channel/lins", "channel/iim"],
    producer: {
      kind: "hal",
      implementation_id: "mpilot-target-mailbox-v1",
      device_identity: "mpilot-board-01",
      sample_count: 66,
    },
    passed: true,
    payload: {
      schema_version: 1,
      kind: "hardware_preflight",
      configuration_id: current.configuration_id,
      configuration_version: current.version,
      topology_fingerprint: current.topology_fingerprint,
      probe_channel_ids: ["channel/lins", "channel/iim"],
      configuration_purpose: "hardware_preflight",
      measurement_source: "physical_sensor_bus",
      board_id: MPILOT_BOARD.id,
      configuration_hash: current.configuration_hash,
      catalog_snapshot_sha256: current.catalog_snapshot_sha256,
      build_audit_id: build.audit_id,
      artifact_role: "hardware_preflight",
      artifact_sha256: build.artifact_sha256,
      elf_sha256: build.elf_sha256,
      materialization_hash: build.materialization_hash,
      hardware_config_source_sha256: build.hardware_config_source_sha256,
      boot_id: "boot-mpilot-42",
      processor_identity: "mpilot-board-01",
      target_overall_status: 1,
      memory_self_test_passed: true,
      peripheral_bringup_status: 0,
      devices: [
        {
          component_instance_id: "imu-lins-1",
          catalog_id: "component/imu-lins688bf",
          endpoint_id: "endpoint/mpilot/imu-primary",
          driver_id: "driver/drivers_imu_lins688bf",
          device_identity: "LINS688BF:4056",
          status: "ready",
          fault_code: "none",
          probe_attempt_count: 1,
          sample_count: 33,
        },
        {
          component_instance_id: "imu-iim-1",
          catalog_id: "component/imu-iim42652",
          endpoint_id: "endpoint/mpilot/imu-redundant-1",
          driver_id: "driver/drivers_imu_iim42652",
          device_identity: "IIM42652:6F",
          status: "ready",
          fault_code: "none",
          probe_attempt_count: 1,
          sample_count: 33,
        },
      ],
    },
    measured_at: "2026-07-28T14:01:00Z",
    evidence_id: "preflight-report-1",
    configuration_id: current.configuration_id,
    payload_sha256: "payload-preflight-1",
    recorded_at: "2026-07-28T14:01:01Z",
    recorded_by: "operator",
  };
}

function actuatorEvidence(
  current: HardwareConfigurationRecord,
  channelId: string,
  evidenceId: string,
): HardwareEvidenceRecord {
  return {
    kind: "actuator",
    configuration_version: current.version,
    topology_fingerprint: current.topology_fingerprint,
    source: "hardware",
    probe_channel_ids: [channelId],
    producer: {
      kind: "hal",
      implementation_id: "physical-actuator-bench-v1",
      device_identity: "actuator-bench-01",
      sample_count: 32,
    },
    passed: true,
    payload: {
      schema_version: 1,
      kind: "actuator",
      configuration_id: current.configuration_id,
      configuration_version: current.version,
      topology_fingerprint: current.topology_fingerprint,
      probe_channel_ids: [channelId],
      channels: [
        {
          channel_id: channelId,
          command_normalized: 0.25,
          feedback_normalized: 0.25,
          settled: true,
          sample_count: 32,
        },
      ],
    },
    measured_at: "2026-07-28T16:00:00Z",
    evidence_id: evidenceId,
    configuration_id: current.configuration_id,
    payload_sha256: `payload-${evidenceId}`,
    recorded_at: "2026-07-28T16:00:01Z",
    recorded_by: "operator",
  };
}

let wrapper: VueWrapper | null = null;
let clipboardWrite: ReturnType<typeof vi.fn>;

beforeEach(() => {
  setActivePinia(createPinia());
  useI18n().setLocale("en");
  clipboardWrite = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: clipboardWrite },
  });
  vi.clearAllMocks();
  routerMock.query.mode = "configure";
  routerMock.query.configurationId = "hwcfg-mpilot";
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

async function mountWorkspace(
  options: {
    activeRecord?: HardwareConfigurationRecord;
    evidenceRows?: HardwareEvidenceRecord[];
    activeProbePlan?: HardwareProbePlan | null;
  } = {},
) {
  const store = useHardwareStore();
  const activeRecord = options.activeRecord ?? record();
  store.catalog = catalog();
  store.activeConfiguration = activeRecord;
  store.activeEtag = '"hwcfg-mpilot-v1"';
  store.configurations = [activeRecord];
  store.topology = topology();
  store.evidence = options.evidenceRows ?? [];
  store.probePlan = options.activeProbePlan ?? null;
  vi.spyOn(store, "initialiseWorkspace").mockResolvedValue(undefined);
  vi.spyOn(store, "startCrossTabSync").mockReturnValue(vi.fn());
  const selectBoard = vi
    .spyOn(store, "selectBoardForConfiguration")
    .mockResolvedValue(true);
  const captureEvidence = vi
    .spyOn(store, "captureEvidence")
    .mockResolvedValue(true);
  const flashHardwarePreflight = vi
    .spyOn(store, "flashHardwarePreflight")
    .mockResolvedValue(true);

  const mounted = mount(HardwareConfiguratorView, {
    global: {
      stubs: {
        ActuatorSizingAdvisory: true,
        ApprovalGate: true,
      },
    },
  });
  wrapper = mounted;
  await flushPromises();
  return {
    mounted,
    selectBoard,
    captureEvidence,
    flashHardwarePreflight,
    store,
  };
}

describe("HardwareConfiguratorView mPilot catalog projection", () => {
  it("keeps the selected hardware-preflight purpose and safety boundary visible", async () => {
    const { mounted } = await mountWorkspace();
    const preflight = mounted.get(
      '[data-testid="configuration-purpose-hardware_preflight"]',
    ).element as HTMLInputElement;

    expect(preflight.checked).toBe(true);
    const disclosure = mounted.get(
      '[data-testid="configuration-purpose-safety-disclosure"]',
    );
    expect(disclosure.text()).toContain("bench-only");
    expect(disclosure.text()).toContain("no-flight-core");
    expect(disclosure.text()).toContain(
      "does not waive unavailable endpoint errors",
    );
  });

  it("selects and discloses the canonical mPilot board without a UI-local board definition", async () => {
    const { mounted, selectBoard } = await mountWorkspace();

    const boardSelect = mounted.get('[data-testid="board-selection"]');
    const boardOption = boardSelect.find(`option[value="${MPILOT_BOARD.id}"]`);
    expect(boardOption.exists()).toBe(true);
    expect(boardOption.attributes("disabled")).toBeUndefined();
    expect(boardOption.text()).toContain(MPILOT_BOARD.display_name);
    await boardSelect.setValue(MPILOT_BOARD.id);
    expect(selectBoard).toHaveBeenCalledWith(MPILOT_BOARD.id);

    const disclosure = mounted.get('[data-testid="selected-board-disclosure"]');
    expect(disclosure.text()).toContain(MPILOT_BOARD.display_name);
    expect(disclosure.text()).toContain(MPILOT_BOARD.id);
    expect(disclosure.text()).toContain(MPILOT_BOARD.profile);
    expect(disclosure.text()).toContain(MPILOT_BOARD.dal_target);
    expect(disclosure.text()).toContain(MPILOT_BOARD.physical_validation_level);
    expect(disclosure.text()).toContain("2 endpoints · 2 drivers");
    expect(
      mounted.get('[data-testid="selected-board-runtime-status"]').text(),
    ).toContain("Runtime available");
    expect(
      mounted.get('[data-testid="selected-board-sources"]').text(),
    ).toContain(MPILOT_BOARD.source_board_yaml);
    expect(
      mounted
        .get('[data-testid="selected-board-source-physicalEvidence"]')
        .text(),
    ).toBe(MPILOT_BOARD.physical_validation_evidence);
    const truthBoundary = mounted.get(
      '[data-testid="selected-board-truth-boundary"]',
    );
    expect(truthBoundary.text()).toContain("Donor and catalog evidence");
    expect(truthBoundary.text()).toContain("m13 execution boundary");
    expect(truthBoundary.text()).toContain("m13 HIL");
    expect(truthBoundary.text()).toContain("Not attested");
    expect(truthBoundary.text()).toContain(
      "The m13 flight binary has no HIL attestation on this board.",
    );
    expect(truthBoundary.text()).toContain("Current bench evidence");
    expect(truthBoundary.text()).toContain("0/1 current");
    expect(truthBoundary.text()).toContain("Stage 6 workflow");
    expect(truthBoundary.text()).toContain("Draft");
    expect(
      mounted.get('[data-testid="selected-board-hil-status"]').classes(),
    ).toContain("hil-attestation--warning");

    const boardYaml = mounted.get(
      '[data-testid="selected-board-source-boardYaml"]',
    );
    expect(boardYaml.attributes("title")).toBe(MPILOT_BOARD.source_board_yaml);
    await mounted
      .get('[aria-label="Copy full Board manifest path"]')
      .trigger("click");
    expect(clipboardWrite).toHaveBeenCalledWith(MPILOT_BOARD.source_board_yaml);

    const topologyCanvas = mounted.getComponent(HardwareTopologyCanvas);
    expect(topologyCanvas.props("topology")).toEqual(topology());
  });

  it("localizes the safety boundary in Arabic without translating canonical identifiers", async () => {
    useI18n().setLocale("ar");
    const { mounted } = await mountWorkspace();

    const disclosure = mounted.get('[data-testid="selected-board-disclosure"]');
    const hil = mounted.get('[data-testid="selected-board-hil-status"]');
    expect(disclosure.text()).toContain("حَدّ تَنفيذ m13");
    expect(disclosure.text()).toContain("مُتاح وَقت التَشغيل");
    expect(hil.text()).toContain("غَير مُثبَت");
    expect(hil.text()).toContain(
      "لا تُوجَد شَهادَة HIL لِمَلَفّ طَيران m13 على هذه اللَوحَة.",
    );
    expect(disclosure.text()).toContain(MPILOT_BOARD.id);
    expect(disclosure.text()).toContain(MPILOT_BOARD.physical_validation_level);
    expect(disclosure.text()).toContain(
      MPILOT_BOARD.physical_validation_evidence,
    );
  });

  it("defines dedicated 768px and 375px-compatible disclosure layouts", () => {
    expect(viewSource).toContain("@media (max-width: 768px)");
    expect(viewSource).toContain("@media (max-width: 420px)");
    expect(viewSource).toMatch(
      /@media \(max-width: 768px\)[\s\S]*?\.selected-board-facts \{\s*grid-template-columns: 1fr;/,
    );
    expect(viewSource).toMatch(
      /\.selected-board-source code \{[\s\S]*?overflow-wrap: anywhere;/,
    );
    expect(viewSource).toMatch(
      /@media \(max-width: 420px\)[\s\S]*?\.live-preflight__identity,[\s\S]*?\.live-preflight-device dl \{[\s\S]*?grid-template-columns: 1fr;/,
    );
  });

  it("keeps the runtime-backed mPilot board authorable while leaving validation authority to the backend", async () => {
    const store = useHardwareStore();
    store.catalog = catalog();

    expect(await store.selectBoardForConfiguration(MPILOT_BOARD.id)).toBe(true);
    expect(store.pendingBoardId).toBe(MPILOT_BOARD.id);
    expect(store.creationBlockers).not.toContain("board_unavailable");
    expect(store.selectedBoard?.runtime_status).toBe("available");
  });

  it("keeps soldered mPilot sensors out of the operator-installed catalog", async () => {
    const { mounted, store } = await mountWorkspace();
    store.catalog!.categories = [
      {
        id: "mag",
        runtime_status: "available",
        unavailable_reason: null,
        item_ids: ["component/mag-bmm150"],
      },
    ];
    store.catalog!.components = [
      {
        id: "component/mag-bmm150",
        category: "mag",
        name: "BMM150",
        manufacturer: "Bosch Sensortec",
        mass_g: 0,
        dimensions_mm: null,
        stats: {},
        source_path: "embedded/drivers/mag/bmm150/metadata.yaml",
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    store.catalog!.endpoints = [
      {
        id: "endpoint/mpilot-h753/mag",
        board_id: MPILOT_BOARD.id,
        slot: "mag",
        role: "mag",
        transport: "i2c",
        bus_instance: "I2C4",
        address_or_node: "0x10",
        pin_aliases: ["0x10"],
        driver_id: "driver/drivers_mag_bmm150",
        compatible_driver_ids: ["driver/drivers_mag_bmm150"],
        binding_domain: "onboard",
        required_peer_endpoint_ids: [],
        compatible_item_ids: ["component/mag-bmm150"],
        compatible_protocol_ids: [],
        electrical_level_v: 3.3,
        bandwidth_hz: 100,
        capacity: 1,
        data_ready_mode: "polled",
        data_ready_pin_aliases: [],
        runtime_status: "available",
        unavailable_reason: null,
        source: "embedded/boards/mpilot-h753/default.bsp",
        source_line: 1,
      },
    ];
    store.catalog!.drivers = [
      {
        id: "driver/drivers_mag_bmm150",
        token: "drivers_mag_bmm150",
        applicable_profiles: ["mcu"],
        endpoint_ids: ["endpoint/mpilot-h753/mag"],
        component_ids: ["component/mag-bmm150"],
        protocol_ids: [],
        implementation_paths: ["embedded/drivers/mag/bmm150"],
        electrical_level_v: 3.3,
        bandwidth_hz: 100,
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    await flushPromises();

    const category = mounted.get(".category-list button");
    expect(category.text()).toContain("Magnetometer");
    expect(category.get("b").text()).toBe("0/0");
    await category.trigger("click");
    expect(mounted.find(".catalog-item").exists()).toBe(false);
    expect(mounted.get(".catalog-scope-note").text()).toContain(
      "Fixed onboard devices are included automatically",
    );
  });

  it("keeps fixed mPilot INA228 monitors out while retaining external power modules", async () => {
    const { mounted, store } = await mountWorkspace();
    store.catalog!.categories = [
      {
        id: "power-monitor",
        runtime_status: "available",
        unavailable_reason: null,
        item_ids: [
          "component/power-monitor-ina226",
          "component/power-monitor-ina228",
        ],
      },
    ];
    store.catalog!.components = [
      {
        id: "component/power-monitor-ina226",
        category: "power-monitor",
        name: "INA226 power monitor",
        manufacturer: "Texas Instruments",
        mass_g: 0,
        dimensions_mm: null,
        stats: { driver_path: "embedded/drivers/power/ina226" },
        source_path: "embedded/drivers/power/ina226/metadata.yaml",
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
      {
        id: "component/power-monitor-ina228",
        category: "power-monitor",
        name: "INA228 power monitor",
        manufacturer: "Texas Instruments",
        mass_g: 0,
        dimensions_mm: null,
        stats: { driver_path: "embedded/drivers/power/ina228" },
        source_path: "embedded/drivers/power/ina228/metadata.yaml",
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    store.catalog!.endpoints = [
      {
        id: "endpoint/mpilot-h753/power_monitor_pm1",
        board_id: MPILOT_BOARD.id,
        slot: "power_monitor_pm1",
        role: "power-monitor",
        transport: "i2c",
        bus_instance: "I2C1",
        address_or_node: "0x41",
        pin_aliases: ["INA228 @0x41"],
        driver_id: "driver/drivers_power_ina228",
        compatible_driver_ids: ["driver/drivers_power_ina228"],
        binding_domain: "onboard",
        required_peer_endpoint_ids: [],
        compatible_item_ids: ["component/power-monitor-ina228"],
        compatible_protocol_ids: [],
        electrical_level_v: 3.3,
        bandwidth_hz: 20,
        capacity: 1,
        data_ready_mode: "polled",
        data_ready_pin_aliases: [],
        runtime_status: "available",
        unavailable_reason: null,
        source: "embedded/boards/mpilot-h753/default.bsp",
        source_line: 13,
      },
      {
        id: "endpoint/other-board/external-power",
        board_id: "board/other-board",
        slot: "power_monitor",
        role: "power-monitor",
        transport: "i2c",
        bus_instance: "I2C1 external",
        address_or_node: null,
        pin_aliases: ["external I2C"],
        driver_id: "driver/drivers_power_ina226",
        compatible_driver_ids: [
          "driver/drivers_power_ina226",
          "driver/drivers_power_ina228",
        ],
        binding_domain: "installation",
        required_peer_endpoint_ids: [],
        compatible_item_ids: [
          "component/power-monitor-ina226",
          "component/power-monitor-ina228",
        ],
        compatible_protocol_ids: [],
        electrical_level_v: 3.3,
        bandwidth_hz: 20,
        capacity: 1,
        data_ready_mode: "polled",
        data_ready_pin_aliases: [],
        runtime_status: "available",
        unavailable_reason: null,
        source: "embedded/boards/other-board/default.bsp",
        source_line: 1,
      },
    ];
    await flushPromises();

    const category = mounted.get(".category-list button");
    expect(category.get("b").text()).toBe("0/1");
    await category.trigger("click");

    const items = mounted.findAll(".catalog-item");
    expect(items).toHaveLength(1);
    expect(items[0].text()).toContain("INA226 power monitor");
    expect(items[0].text()).not.toContain("INA228 power monitor");
    expect(items[0].get("button").attributes()).toHaveProperty("disabled");
    expect(items[0].get(".catalog-item__availability").text()).toContain(
      "No external installation endpoint",
    );
  });

  it("keeps multiple battery sources selectable and binds each rail explicitly", async () => {
    const current = record();
    current.configuration.components = [
      {
        instance_id: "battery-1",
        catalog_id: "component/battery-li-ion-6s-3500",
        role: "battery",
        redundancy_group: null,
      },
      {
        instance_id: "battery-2",
        catalog_id: "component/battery-lipo-4s-2200",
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
    const { mounted, store } = await mountWorkspace({ activeRecord: current });
    store.catalog!.categories = [
      {
        id: "battery",
        runtime_status: "available",
        unavailable_reason: null,
        item_ids: [
          "component/battery-li-ion-6s-3500",
          "component/battery-lipo-4s-2200",
        ],
      },
    ];
    store.catalog!.components = [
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
    await flushPromises();

    const batteryCategory = mounted
      .findAll(".category-list button")
      .find((button) => button.text().includes("Battery"));
    expect(batteryCategory).toBeDefined();
    await batteryCategory!.trigger("click");
    const items = mounted.findAll(".catalog-item");
    expect(items).toHaveLength(2);
    expect(
      items.every(
        (item) => item.get("button").attributes("disabled") === undefined,
      ),
    ).toBe(true);

    const patchConfiguration = vi
      .spyOn(store, "patchConfiguration")
      .mockResolvedValue(true);
    await mounted
      .get('[data-testid="power-rail-source-rail/avionics-5v"]')
      .setValue("battery-2");
    expect(patchConfiguration).toHaveBeenCalledWith({
      power: {
        ...current.configuration.power,
        rails: [
          {
            ...current.configuration.power.rails[0],
            source_instance_id: "battery-2",
          },
        ],
      },
    });
    expect(
      mounted.get('[data-testid="hardware-power-authoring"]').text(),
    ).toContain("the LTC4417 selects it electrically");
  });

  it("shows the projected load and its evidence basis beside the power rail", async () => {
    const current = record();
    current.configuration.components = [
      {
        instance_id: "battery-1",
        catalog_id: "component/battery-li-ion-6s-3500",
        role: "battery",
        redundancy_group: null,
      },
      {
        instance_id: "radio-1",
        catalog_id: "component/radio-rfd900x",
        role: "radio",
        redundancy_group: null,
      },
    ];
    current.configuration.power = {
      battery_instance_id: "battery-1",
      rails: [
        {
          rail_id: "rail/radio-1",
          nominal_voltage_v: 5,
          current_limit_a: 1,
          source_instance_id: "battery-1",
        },
      ],
      known_loads: [
        {
          component_instance_id: "radio-1",
          rail_id: "rail/radio-1",
          current_max_a: 1,
          evidence_basis: "manufacturer_peak",
        },
      ],
    };

    const { mounted } = await mountWorkspace({ activeRecord: current });
    const load = mounted.get('[data-testid="power-known-load-radio-1"]');

    expect(load.text()).toContain("radio-1 · rail/radio-1 · 1 A");
    expect(load.text()).toContain("manufacturer peak");
    expect(
      mounted.get('[data-testid="hardware-power-authoring"]').text(),
    ).toContain("the server creates its rail, known load, endpoint binding");
  });

  it("closes only unbound legacy rails when a primary battery is selected", async () => {
    const current = record();
    current.configuration.components = [
      {
        instance_id: "battery-1",
        catalog_id: "component/battery-li-ion-6s-3500",
        role: "battery",
        redundancy_group: null,
      },
      {
        instance_id: "battery-2",
        catalog_id: "component/battery-lipo-4s-2200",
        role: "battery",
        redundancy_group: null,
      },
    ];
    current.configuration.power = {
      battery_instance_id: null,
      rails: [
        {
          rail_id: "rail/unbound-avionics",
          nominal_voltage_v: 5,
          current_limit_a: 3,
          source_instance_id: null,
        },
        {
          rail_id: "rail/already-authored",
          nominal_voltage_v: 8.4,
          current_limit_a: 5,
          source_instance_id: "battery-1",
        },
      ],
      known_loads: [],
    };
    const { mounted, store } = await mountWorkspace({ activeRecord: current });
    store.catalog!.components = [
      {
        id: "component/battery-li-ion-6s-3500",
        category: "battery",
        name: "Li-Ion 6S 3500mAh",
        manufacturer: "Generic",
        mass_g: 0,
        dimensions_mm: null,
        stats: { voltage_v: 22.2 },
        source_path: null,
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
      {
        id: "component/battery-lipo-4s-2200",
        category: "battery",
        name: "LiPo 4S 2200mAh",
        manufacturer: "Generic",
        mass_g: 0,
        dimensions_mm: null,
        stats: { voltage_v: 14.8 },
        source_path: null,
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    await flushPromises();
    const patchConfiguration = vi
      .spyOn(store, "patchConfiguration")
      .mockResolvedValue(true);

    await mounted
      .get('[data-testid="primary-battery-source"]')
      .setValue("battery-2");
    expect(patchConfiguration).toHaveBeenCalledWith({
      power: {
        ...current.configuration.power,
        battery_instance_id: "battery-2",
        rails: [
          {
            ...current.configuration.power.rails[0],
            source_instance_id: "battery-2",
          },
          current.configuration.power.rails[1],
        ],
      },
    });
  });

  it("shows external catalog devices that are unavailable on mPilot with the board-specific reason", async () => {
    const { mounted, store } = await mountWorkspace();
    store.catalog!.categories = [
      {
        id: "gps",
        runtime_status: "available",
        unavailable_reason: null,
        item_ids: ["component/gps-navdata160", "component/gps-ubx"],
      },
    ];
    store.catalog!.components = [
      {
        id: "component/gps-navdata160",
        category: "gps",
        name: "mPilot NavData160 GPS receiver",
        manufacturer: null,
        mass_g: 0,
        dimensions_mm: null,
        stats: {},
        source_path: "embedded/drivers/gps/navdata160/metadata.yaml",
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
      {
        id: "component/gps-ubx",
        category: "gps",
        name: "Holybro H-RTK F9P Rover",
        manufacturer: "Holybro / u-blox",
        mass_g: 117,
        dimensions_mm: [78, 78, 22],
        stats: { driver_path: "embedded/drivers/gps/ubx" },
        source_path: "embedded/drivers/gps/ubx/metadata.yaml",
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    store.catalog!.endpoints = [
      {
        id: "endpoint/mpilot-h753/gps-primary",
        board_id: MPILOT_BOARD.id,
        slot: "gps_primary",
        role: "gps",
        transport: "uart",
        bus_instance: "UART5",
        address_or_node: null,
        pin_aliases: ["RX=PD2"],
        driver_id: "driver/drivers_gps_navdata160",
        compatible_driver_ids: ["driver/drivers_gps_navdata160"],
        binding_domain: "installation",
        required_peer_endpoint_ids: [],
        compatible_item_ids: ["component/gps-navdata160"],
        compatible_protocol_ids: ["protocol/navdata160"],
        electrical_level_v: 3.3,
        bandwidth_hz: 115200,
        capacity: 1,
        data_ready_mode: "not_applicable",
        data_ready_pin_aliases: [],
        runtime_status: "available",
        unavailable_reason: null,
        source: "embedded/boards/mpilot-h753/default.bsp",
        source_line: 1,
      },
    ];
    store.catalog!.drivers = [
      {
        id: "driver/drivers_gps_navdata160",
        token: "drivers_gps_navdata160",
        applicable_profiles: ["mcu"],
        endpoint_ids: ["endpoint/mpilot-h753/gps-primary"],
        component_ids: ["component/gps-navdata160"],
        protocol_ids: ["protocol/navdata160"],
        implementation_paths: ["embedded/drivers/gps/navdata160"],
        electrical_level_v: 3.3,
        bandwidth_hz: 115200,
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    store.catalog!.protocols = [
      {
        id: "protocol/navdata160",
        display_name: "NavData160",
        kind: "gnss",
        transports: ["uart"],
        dal_target: "B",
        applicable_profiles: ["mcu"],
        driver_ids: ["driver/drivers_gps_navdata160"],
        implementation_path:
          "embedded/drivers/gps/navdata160/navdata160_driver.cpp",
        source_path: "data/protocols/navdata160.yaml",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    await flushPromises();

    const category = mounted.get(".category-list button");
    expect(category.get("b").text()).toBe("1/2");
    await category.trigger("click");

    const items = mounted.findAll(".catalog-item");
    expect(items).toHaveLength(2);
    expect(items[0].text()).toContain("NavData160");
    expect(items[0].get("button").attributes("disabled")).toBeUndefined();
    expect(items[1].text()).toContain("H-RTK F9P");
    expect(items[1].classes()).toContain("catalog-item--unavailable");
    expect(items[1].get("button").attributes()).toHaveProperty("disabled");
    expect(items[1].get(".catalog-item__availability").text()).toContain(
      "No external installation endpoint",
    );
    expect(items[1].get(".catalog-item__availability").text()).toContain(
      MPILOT_BOARD.display_name,
    );
  });

  it("does not present the soldered LAN8742 board bus as an external radio", async () => {
    const { mounted, store } = await mountWorkspace();
    store.catalog!.categories = [
      {
        id: "radio",
        runtime_status: "available",
        unavailable_reason: null,
        item_ids: ["component/radio-lan8742"],
      },
    ];
    store.catalog!.components = [
      {
        id: "component/radio-lan8742",
        category: "radio",
        name: "LAN8742 Ethernet PHY",
        manufacturer: "Microchip Technology",
        mass_g: 0,
        dimensions_mm: null,
        stats: {
          driver_path: "embedded/drivers/ethernet/lan8742",
          placement: "onboard_only",
        },
        source_path: "embedded/drivers/ethernet/lan8742",
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    store.catalog!.endpoints = [
      {
        id: "endpoint/mpilot-h753/ethernet",
        board_id: MPILOT_BOARD.id,
        slot: "ethernet",
        role: "board-bus",
        transport: "ethernet",
        bus_instance: "RMII/LAN8742",
        address_or_node: null,
        pin_aliases: ["fixed RC06 RMII"],
        driver_id: "driver/drivers_eth_lan8742",
        compatible_driver_ids: ["driver/drivers_eth_lan8742"],
        binding_domain: "unspecified",
        required_peer_endpoint_ids: [],
        compatible_item_ids: ["component/radio-lan8742"],
        compatible_protocol_ids: [],
        electrical_level_v: null,
        electrical_standard: "IEEE 802.3 100BASE-TX / STM32 RMII",
        bandwidth_hz: null,
        capacity: null,
        data_ready_mode: "not_applicable",
        data_ready_pin_aliases: [],
        runtime_status: "available",
        unavailable_reason: null,
        source: "embedded/boards/mpilot-h753/default.bsp",
        source_line: 30,
      },
    ];
    store.catalog!.drivers = [
      {
        id: "driver/drivers_eth_lan8742",
        token: "drivers_eth_lan8742",
        applicable_profiles: ["mcu"],
        endpoint_ids: ["endpoint/mpilot-h753/ethernet"],
        component_ids: ["component/radio-lan8742"],
        protocol_ids: [],
        implementation_paths: ["embedded/drivers/ethernet/lan8742"],
        electrical_level_v: null,
        electrical_standard: "IEEE 802.3 100BASE-TX / STM32 RMII",
        bandwidth_hz: 100000000,
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    await flushPromises();

    const category = mounted.get(".category-list button");
    expect(category.get("b").text()).toBe("0/0");
    await category.trigger("click");
    expect(mounted.find(".catalog-item").exists()).toBe(false);
  });

  it("offers both physical mPilot P9 PWM and FDCAN1 XQPOWER actuator paths", async () => {
    const { mounted, store } = await mountWorkspace();
    store.catalog!.categories = [
      {
        id: "fin-actuator",
        runtime_status: "available",
        unavailable_reason: null,
        item_ids: [
          "component/fin-actuator-pwm-dshot",
          "component/fin-actuator-xqpower-can",
        ],
      },
    ];
    store.catalog!.components = [
      {
        id: "component/fin-actuator-pwm-dshot",
        category: "fin-actuator",
        name: "PWM/DShot fin actuator",
        manufacturer: "Generic",
        mass_g: 0,
        dimensions_mm: [0, 0, 0],
        stats: { driver_path: "embedded/drivers/actuator/pwm_dshot" },
        source_path: "embedded/drivers/actuator/pwm_dshot/metadata.yaml",
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
      {
        id: "component/fin-actuator-xqpower-can",
        category: "fin-actuator",
        name: "XQPOWER CAN servo",
        manufacturer: "XQPOWER",
        mass_g: 75,
        dimensions_mm: [40, 20, 40],
        stats: { driver_path: "embedded/drivers/actuator/xqpower_can" },
        source_path: "embedded/drivers/actuator/xqpower_can/metadata.yaml",
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    store.catalog!.endpoints = [
      {
        id: "endpoint/mpilot-h753/servo",
        board_id: MPILOT_BOARD.id,
        slot: "servo",
        role: "fin-actuator",
        transport: "pwm",
        bus_instance: "USART6:PX4IO:P9",
        address_or_node: null,
        pin_aliases: ["P9 IO_CH1..6"],
        driver_id: "driver/drivers_servo_pwm_dshot",
        compatible_driver_ids: ["driver/drivers_servo_pwm_dshot"],
        binding_domain: "installation",
        required_peer_endpoint_ids: [],
        compatible_item_ids: ["component/fin-actuator-pwm-dshot"],
        compatible_protocol_ids: ["protocol/dshot"],
        electrical_level_v: null,
        electrical_standard: "3V3_CMOS_PWM",
        bandwidth_hz: 400,
        capacity: 1,
        data_ready_mode: "not_applicable",
        data_ready_pin_aliases: [],
        runtime_status: "available",
        unavailable_reason: null,
        source: "embedded/boards/mpilot-h753/default.bsp",
        source_line: 24,
      },
      {
        id: "endpoint/mpilot-h753/servo_can",
        board_id: MPILOT_BOARD.id,
        slot: "servo_can",
        role: "fin-actuator",
        transport: "can",
        bus_instance: "FDCAN1",
        address_or_node: null,
        pin_aliases: ["500 kbps external CAN connector"],
        driver_id: "driver/drivers_servo_xqpower_can",
        compatible_driver_ids: ["driver/drivers_servo_xqpower_can"],
        binding_domain: "installation",
        required_peer_endpoint_ids: [],
        compatible_item_ids: ["component/fin-actuator-xqpower-can"],
        compatible_protocol_ids: ["protocol/xqpower-canopen"],
        electrical_level_v: null,
        electrical_standard: "ISO-11898-2",
        bandwidth_hz: 100,
        capacity: 1,
        data_ready_mode: "not_applicable",
        data_ready_pin_aliases: [],
        runtime_status: "available",
        unavailable_reason: null,
        source: "embedded/boards/mpilot-h753/default.bsp",
        source_line: 25,
      },
    ];
    store.catalog!.drivers = [
      {
        id: "driver/drivers_servo_pwm_dshot",
        token: "drivers_servo_pwm_dshot",
        applicable_profiles: ["mcu"],
        endpoint_ids: ["endpoint/mpilot-h753/servo"],
        component_ids: ["component/fin-actuator-pwm-dshot"],
        protocol_ids: ["protocol/dshot"],
        implementation_paths: ["embedded/drivers/actuator/pwm_dshot"],
        electrical_level_v: null,
        electrical_standard: "3V3_CMOS_PWM",
        bandwidth_hz: 400,
        runtime_status: "available",
        unavailable_reason: null,
      },
      {
        id: "driver/drivers_servo_xqpower_can",
        token: "drivers_servo_xqpower_can",
        applicable_profiles: ["mcu"],
        endpoint_ids: ["endpoint/mpilot-h753/servo_can"],
        component_ids: ["component/fin-actuator-xqpower-can"],
        protocol_ids: ["protocol/xqpower-canopen"],
        implementation_paths: ["embedded/drivers/actuator/xqpower_can"],
        electrical_level_v: null,
        electrical_standard: "ISO-11898-2",
        bandwidth_hz: 250,
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    store.catalog!.protocols = [
      {
        id: "protocol/dshot",
        display_name: "DShot / PWM actuator output",
        kind: "actuator_output",
        transports: ["dshot", "pwm"],
        dal_target: "B",
        applicable_profiles: ["mcu"],
        driver_ids: ["driver/drivers_servo_pwm_dshot"],
        implementation_path:
          "embedded/drivers/actuator/pwm_dshot/pwm_dshot_driver.cpp",
        source_path: "data/hw_catalog/protocols.yaml",
        runtime_status: "available",
        unavailable_reason: null,
      },
      {
        id: "protocol/xqpower-canopen",
        display_name: "XQPOWER CANopen servo protocol",
        kind: "actuator_output",
        transports: ["can", "fdcan"],
        dal_target: "B",
        applicable_profiles: ["mcu"],
        driver_ids: ["driver/drivers_servo_xqpower_can"],
        implementation_path:
          "embedded/drivers/actuator/xqpower_can/xqpower_can_driver.cpp",
        source_path: "data/hw_catalog/protocols.yaml",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    await flushPromises();

    const category = mounted.get(".category-list button");
    expect(category.get("b").text()).toBe("2/2");
    await category.trigger("click");
    const items = mounted.findAll(".catalog-item");
    expect(items).toHaveLength(2);
    expect(items[0].text()).toContain("PWM/DShot fin actuator");
    expect(items[0].get("button").attributes("disabled")).toBeUndefined();
    expect(items[1].text()).toContain("XQPOWER CAN servo");
    expect(items[1].get("button").attributes("disabled")).toBeUndefined();
    expect(mounted.find(".catalog-item__availability").exists()).toBe(false);
  });

  it("keeps the mPilot identity in test data rather than hardcoding it in the view", () => {
    expect(viewSource).not.toContain("mpilot-h753");
    expect(viewSource).not.toContain("mPilot STM32H753");
  });

  it("mounts the AC160 diagnostic beside the selected component inspector only after selecting its instance", async () => {
    const active = record();
    active.configuration.components = [
      {
        instance_id: "fin-actuator-1",
        catalog_id: "component/fin-actuator-ac160",
        role: "fin-actuator",
        redundancy_group: null,
      },
    ];
    active.configuration.assignments = [
      {
        component_instance_id: "fin-actuator-1",
        board_endpoint_id: "endpoint/mpilot-h753/servo_command",
        transport: "uart",
        bus_instance: "UART4",
        address_or_node: null,
        application_protocol_id: "protocol/ac160-rs232-v1",
        driver_id: "driver/drivers_actuator_ac160_uart",
        power_rail_id: null,
        connector_id: null,
        pin_aliases: ["TX=PH13", "RX=PH14", "FB=PD9/PF6"],
        actuator_channels: [],
      },
    ];
    const { mounted, store } = await mountWorkspace({
      activeRecord: active,
    });
    store.catalog!.categories = [
      {
        id: "fin-actuator",
        runtime_status: "available",
        unavailable_reason: null,
        item_ids: ["component/fin-actuator-ac160"],
      },
    ];
    store.catalog!.components = [
      {
        id: "component/fin-actuator-ac160",
        category: "fin-actuator",
        name: "AC160 fin actuator",
        manufacturer: null,
        mass_g: 0,
        dimensions_mm: [0, 0, 0],
        stats: {
          baud: 115200,
          serial_format: "8-N-1",
          command_bus: "UART4",
          feedback_buses: "UART4_RX,USART3,UART7",
          feedback_ports_wired: 3,
          feedback_ports_total: 4,
          fourth_feedback_port: "unconnected",
          servo_ids: "1,2,3,4",
          center_count: 8191,
          counts_per_degree: 40,
          min_angle_deg: -25,
          max_angle_deg: 25,
          request_frame_bytes: 5,
          response_frame_bytes: 7,
          failsafe: "center-on-command-write-failure",
          protocol: "AC160-RS232-v1",
          driver_path: "embedded/drivers/actuator/ac160_uart",
          physical_validation_level: "catalog_only",
          donor_evidence_ref: "donor-reference-only",
        },
        source_path: "embedded/drivers/actuator/ac160_uart/metadata.yaml",
        physical_validation_level: "catalog_only",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    store.catalog!.endpoints = [
      {
        id: "endpoint/mpilot-h753/servo_command",
        board_id: MPILOT_BOARD.id,
        slot: "servo_command",
        role: "fin-actuator",
        // A stale pre-canonicalization API snapshot used upper-case BSP
        // spelling. The UI must still recognize the real UART protocol path.
        transport: "UART",
        bus_instance: "UART4",
        pin_aliases: ["TX=PH13", "RX=PH14", "FB=PD9/PF6"],
        driver_id: "driver/drivers_actuator_ac160_uart",
        compatible_driver_ids: ["driver/drivers_actuator_ac160_uart"],
        binding_domain: "installation",
        required_peer_endpoint_ids: ["endpoint/mpilot-h753/servo_feedback"],
        compatible_item_ids: ["component/fin-actuator-ac160"],
        compatible_protocol_ids: ["protocol/ac160-rs232-v1"],
        electrical_level_v: 3.3,
        bandwidth_hz: 115200,
        capacity: 4,
        data_ready_mode: "not_applicable",
        data_ready_pin_aliases: [],
        runtime_status: "available",
        unavailable_reason: null,
        source: "embedded/boards/mpilot-h753/pin_map.hpp",
        source_line: 84,
      },
      {
        id: "endpoint/mpilot-h753/servo_feedback",
        board_id: MPILOT_BOARD.id,
        slot: "servo_feedback",
        role: "fin-actuator",
        transport: "UART",
        bus_instance: "USART3_UART7",
        pin_aliases: ["AC160 identifier-routed feedback"],
        driver_id: "driver/drivers_actuator_ac160_uart",
        compatible_driver_ids: ["driver/drivers_actuator_ac160_uart"],
        binding_domain: "installation",
        required_peer_endpoint_ids: ["endpoint/mpilot-h753/servo_command"],
        compatible_item_ids: ["component/fin-actuator-ac160"],
        compatible_protocol_ids: ["protocol/ac160-rs232-v1"],
        electrical_level_v: 3.3,
        bandwidth_hz: 115200,
        capacity: 4,
        data_ready_mode: "not_applicable",
        data_ready_pin_aliases: [],
        runtime_status: "available",
        unavailable_reason: null,
        source: "embedded/boards/mpilot-h753/pin_map.hpp",
        source_line: 85,
      },
    ];
    store.catalog!.drivers = [
      {
        id: "driver/drivers_actuator_ac160_uart",
        token: "drivers_actuator_ac160_uart",
        applicable_profiles: ["mcu"],
        endpoint_ids: [
          "endpoint/mpilot-h753/servo_command",
          "endpoint/mpilot-h753/servo_feedback",
        ],
        component_ids: ["component/fin-actuator-ac160"],
        protocol_ids: ["protocol/ac160-rs232-v1"],
        implementation_paths: ["embedded/drivers/actuator/ac160_uart"],
        electrical_level_v: 3.3,
        bandwidth_hz: 115200,
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    store.catalog!.protocols = [
      {
        id: "protocol/ac160-rs232-v1",
        display_name: "AC160 RS-232 v1",
        kind: "actuator",
        transports: ["uart"],
        dal_target: "B",
        applicable_profiles: ["mcu"],
        driver_ids: ["driver/drivers_actuator_ac160_uart"],
        implementation_path:
          "embedded/drivers/actuator/ac160_uart/ac160_uart_driver.cpp",
        source_path: "data/protocols/ac160-rs232-v1.yaml",
        runtime_status: "available",
        unavailable_reason: null,
      },
    ];
    store.topology!.edges = [
      {
        edge_id: "edge/ac160-control",
        kind: "control",
        source_node_id: MPILOT_BOARD.id,
        target_node_id: "fin-actuator-1",
        endpoint_id: "endpoint/mpilot-h753/servo_command",
        transport: "uart",
        bus_instance: "UART4",
        address_or_node: null,
        application_protocol_id: "protocol/ac160-rs232-v1",
        driver_id: "driver/drivers_actuator_ac160_uart",
        connector_id: null,
        pin_aliases: ["TX=PH13", "RX=PH14", "FB=PD9/PF6"],
      },
      {
        edge_id: "edge/other-actuator",
        kind: "control",
        source_node_id: MPILOT_BOARD.id,
        target_node_id: "other-actuator-1",
        endpoint_id: "endpoint/mpilot-h753/other-actuator",
        transport: "pwm",
        bus_instance: "TIM1",
        address_or_node: null,
        application_protocol_id: null,
        driver_id: "driver/other-actuator",
        connector_id: null,
        pin_aliases: [],
      },
    ];
    store.evidence = [
      actuatorEvidence(active, "edge/other-actuator", "evidence-other-device"),
    ];
    await flushPromises();

    const category = mounted.get(".category-list button");
    expect(category.get("b").text()).toBe("1/1");
    await category.trigger("click");
    const ac160CatalogItem = mounted.get(".catalog-item");
    expect(ac160CatalogItem.text()).toContain("AC160 fin actuator");
    expect(
      ac160CatalogItem.get("button").attributes("disabled"),
    ).toBeUndefined();

    expect(
      mounted.find('[data-testid="ac160-integration-panel"]').exists(),
    ).toBe(false);
    await mounted.get(".instance-ledger button").trigger("click");
    expect(
      mounted.get('[data-testid="ac160-integration-panel"]').text(),
    ).toContain("SOFTWARE READY");
    const physicalEvidence = () =>
      mounted.get('[data-testid="ac160-physical-evidence"]');
    expect(physicalEvidence().attributes("data-evidence-state")).toBe(
      "not-captured",
    );
    expect(physicalEvidence().text()).not.toContain("evidence-other-device");

    const wrongConfigurationEvidence = actuatorEvidence(
      active,
      "edge/ac160-control",
      "evidence-other-configuration",
    );
    wrongConfigurationEvidence.configuration_id = "hwcfg-other";
    if (wrongConfigurationEvidence.payload.kind !== "actuator") {
      throw new Error("Expected an actuator evidence payload.");
    }
    wrongConfigurationEvidence.payload.configuration_id = "hwcfg-other";
    store.evidence = [wrongConfigurationEvidence];
    await flushPromises();
    expect(physicalEvidence().attributes("data-evidence-state")).toBe(
      "not-captured",
    );

    store.evidence = [
      actuatorEvidence(active, "edge/ac160-control", "evidence-ac160-current"),
    ];
    await flushPromises();
    expect(physicalEvidence().attributes("data-evidence-state")).toBe(
      "captured-pass",
    );
    expect(physicalEvidence().text()).toContain("evidence-ac160-current");
  });
});

describe("HardwareConfiguratorView live mPilot preflight", () => {
  it("places board preflight before Assemble and requires every physical interlock", async () => {
    routerMock.query.mode = "preflight";
    const vehicle = useVehicleStore();
    vehicle.serverId = "vehicle-1";
    vehicle.signedHash = "vehicle-hash";
    vehicle.draft.family = "tactical_ballistic_missile";
    const active = signingReadyRecord("hardware_preflight");
    const { mounted, flashHardwarePreflight } = await mountWorkspace({
      activeRecord: active,
      activeProbePlan: probePlan(active),
    });

    const tabs = mounted
      .findAll(".mode-tabs button")
      .map((button) => button.text());
    expect(tabs[0]).toContain("Configure");
    expect(tabs[1]).toContain("Board preflight");
    expect(tabs[2]).toContain("Assemble");

    const flashButton = mounted.get('[data-testid="flash-hardware-preflight"]');
    expect((flashButton.element as HTMLButtonElement).disabled).toBe(true);
    const safety = mounted.get('[data-testid="hardware-preflight-safety"]');
    const checks = safety.findAll('input[type="checkbox"]');
    expect(checks).toHaveLength(5);
    for (const check of checks) await check.setValue(true);
    expect((flashButton.element as HTMLButtonElement).disabled).toBe(false);

    await flashButton.trigger("click");
    await flushPromises();
    expect(flashHardwarePreflight).toHaveBeenCalledWith({
      board_only_connected: true,
      actuator_power_isolated: true,
      pyro_power_isolated: true,
      current_limited_supply_enabled: true,
      swd_wiring_verified: true,
    });
    expect((flashButton.element as HTMLButtonElement).disabled).toBe(true);
  });

  it("shows the L431 board-event bench path without exposing a browser fire command", async () => {
    routerMock.query.mode = "bench";
    const active = currentBuildRecord();
    const { mounted } = await mountWorkspace({
      activeRecord: active,
      activeProbePlan: l431ProbePlan(active),
    });

    const card = mounted.get('[data-testid="l431-board-event-bench-card"]');
    expect(card.text()).toContain("L431 FDCAN2 event path");
    expect(card.text()).toContain("JBEB package");
    expect(card.text()).toContain("FDCAN2");
    expect(card.text()).toContain("HIL pending · no active fire UI");
    expect(card.text()).toContain("physical pulse test prohibited");
    expect(card.text()).toContain("Software bridge exists in the selected board adapter");

    const dangerousButtons = card
      .findAll("button")
      .filter((button) => /fire|ignite|pulse/i.test(button.text()));
    expect(dangerousButtons).toHaveLength(0);
  });

  it("renders processor, SRAM, peripheral, and physical device truth without promoting it to HIL", async () => {
    routerMock.query.mode = "firmware";
    const active = currentBuildRecord();
    const report = preflightEvidence(active);
    const { mounted } = await mountWorkspace({
      activeRecord: active,
      evidenceRows: [report],
      activeProbePlan: probePlan(active),
    });

    expect(mounted.get('[data-testid="live-preflight-state"]').text()).toBe(
      "PASS",
    );
    const panel = mounted.get('[data-testid="live-board-preflight"]');
    expect(panel.text()).toContain("physical_sensor_bus");
    expect(panel.text()).toContain(MPILOT_BOARD.id);
    expect(panel.text()).toContain("boot-mpilot-42");
    expect(panel.text()).toContain("preflight-report-1");
    expect(mounted.get('[data-testid="live-preflight-processor"]').text()).toBe(
      "mpilot-board-01",
    );
    expect(mounted.get('[data-testid="live-preflight-sram"]').text()).toBe(
      "PASS",
    );
    expect(
      mounted.get('[data-testid="live-preflight-peripherals"]').text(),
    ).toBe("PASS");
    expect(
      mounted.get('[data-testid="live-preflight-target-overall"]').text(),
    ).toContain("1");
    expect(
      mounted.get('[data-testid="live-preflight-device-imu-lins-1"]').text(),
    ).toContain("LINS688BF:4056");
    expect(
      mounted.get('[data-testid="live-preflight-device-imu-iim-1"]').text(),
    ).toContain("IIM42652:6F");
    expect(panel.text()).toContain("Host and SIL results are not accepted");
    expect(panel.text()).toContain(
      "it is not flight readiness or HIL certification",
    );
    expect(panel.text()).not.toContain("HIL certified");
  });

  it("renders a completed failed report and keeps the device fault beside the row", async () => {
    routerMock.query.mode = "firmware";
    const active = currentBuildRecord();
    const report = preflightEvidence(active);
    report.passed = false;
    if (report.payload.kind !== "hardware_preflight") {
      throw new Error("Unexpected preflight test payload.");
    }
    report.payload.target_overall_status = 8;
    report.payload.devices[1] = {
      ...report.payload.devices[1],
      device_identity: null,
      status: "probe_failed",
      fault_code: BUS_CLOSE_FAULT,
      probe_attempt_count: 3,
      sample_count: 0,
    };
    const { mounted } = await mountWorkspace({
      activeRecord: active,
      evidenceRows: [report],
      activeProbePlan: probePlan(active),
    });

    expect(mounted.get('[data-testid="live-preflight-state"]').text()).toBe(
      "FAIL",
    );
    const failedDevice = mounted.get(
      '[data-testid="live-preflight-device-imu-iim-1"]',
    );
    expect(failedDevice.text()).toContain("PROBE FAILED");
    expect(
      failedDevice.get('[data-testid="live-preflight-device-fault"]').text(),
    ).toContain(BUS_CLOSE_FAULT);
  });

  it("marks a passing report stale when its exact configuration identity drifts", async () => {
    routerMock.query.mode = "firmware";
    const active = currentBuildRecord();
    const report = preflightEvidence(active);
    report.configuration_version = active.version - 1;
    if (report.payload.kind !== "hardware_preflight") {
      throw new Error("Unexpected preflight test payload.");
    }
    report.payload.configuration_version = active.version - 1;
    report.payload.configuration_hash = "previous-configuration-hash";
    const { mounted } = await mountWorkspace({
      activeRecord: active,
      evidenceRows: [report],
      activeProbePlan: probePlan(active),
    });

    expect(mounted.get('[data-testid="live-preflight-state"]').text()).toBe(
      "STALE",
    );
    expect(
      mounted.get('[data-testid="live-preflight-stale"]').text(),
    ).toContain("different configuration, topology, board, or build identity");
  });

  it.each([
    ["configuration_version", 999],
    ["topology_fingerprint", "payload-only-stale-topology"],
  ] as const)(
    "marks the mounted report stale when payload.%s drifts while its envelope stays current",
    async (field, value) => {
      routerMock.query.mode = "firmware";
      const active = currentBuildRecord();
      const report = preflightEvidence(active);
      if (report.payload.kind !== "hardware_preflight") {
        throw new Error("Unexpected preflight test payload.");
      }
      if (field === "configuration_version") {
        report.payload.configuration_version = value as number;
      } else {
        report.payload.topology_fingerprint = value as string;
      }

      const { mounted } = await mountWorkspace({
        activeRecord: active,
        evidenceRows: [report],
        activeProbePlan: probePlan(active),
      });

      expect(report.configuration_version).toBe(active.version);
      expect(report.topology_fingerprint).toBe(active.topology_fingerprint);
      expect(mounted.get('[data-testid="live-preflight-state"]').text()).toBe(
        "STALE",
      );
    },
  );

  it("isolates every technical preflight identifier in RTL and preserves its full value", async () => {
    routerMock.query.mode = "firmware";
    useI18n().setLocale("ar");
    const active = currentBuildRecord();
    const report = preflightEvidence(active);
    if (report.payload.kind !== "hardware_preflight") {
      throw new Error("Unexpected preflight test payload.");
    }
    const { mounted } = await mountWorkspace({
      activeRecord: active,
      evidenceRows: [report],
      activeProbePlan: probePlan(active),
    });
    const panel = mounted.get('[data-testid="live-board-preflight"]');
    const requiredFullValues = [
      report.payload.board_id,
      report.payload.processor_identity,
      report.payload.boot_id,
      report.evidence_id,
      report.payload.configuration_hash,
      report.payload.catalog_snapshot_sha256,
      report.payload.artifact_sha256,
      report.payload.elf_sha256,
      report.payload.materialization_hash,
      report.payload.hardware_config_source_sha256,
      ...report.payload.devices.flatMap((device) => [
        device.component_instance_id,
        device.device_identity!,
        device.catalog_id,
        device.endpoint_id,
        device.driver_id,
      ]),
    ];

    for (const value of requiredFullValues) {
      const identifier = panel
        .findAll(".technical-identifier")
        .find((candidate) => candidate.attributes("title") === value);
      expect(identifier, value).toBeDefined();
      expect(identifier?.attributes("dir")).toBe("ltr");
    }
    expect(viewSource).toMatch(
      /\.live-preflight \.technical-identifier \{[\s\S]*?unicode-bidi: isolate;/,
    );
  });

  it("shows not captured as unavailable and gates capture on purpose, build, plan, and signature", async () => {
    routerMock.query.mode = "firmware";
    const active = currentBuildRecord();
    const activePlan = probePlan(active);
    const { mounted, captureEvidence, store } = await mountWorkspace({
      activeRecord: active,
      activeProbePlan: activePlan,
    });
    const captureButton = () =>
      mounted.get('[data-testid="capture-live-hardware-preflight"]');

    expect(mounted.get('[data-testid="live-preflight-state"]').text()).toBe(
      "NOT CAPTURED",
    );
    expect(
      mounted.get('[data-testid="live-preflight-unavailable"]').text(),
    ).toContain("Unavailable is not a failed result");
    expect((captureButton().element as HTMLButtonElement).disabled).toBe(false);
    await captureButton().trigger("click");
    expect(captureEvidence).toHaveBeenCalledWith("hardware_preflight");

    store.operation = "build";
    await flushPromises();
    expect((captureButton().element as HTMLButtonElement).disabled).toBe(true);
    store.operation = null;

    store.activeConfiguration!.configuration.configuration_purpose = "flight";
    await flushPromises();
    expect((captureButton().element as HTMLButtonElement).disabled).toBe(true);

    store.activeConfiguration!.configuration.configuration_purpose =
      "hardware_preflight";
    store.activeConfiguration!.signed_at = "2026-07-28T15:00:00Z";
    await flushPromises();
    expect((captureButton().element as HTMLButtonElement).disabled).toBe(true);

    store.activeConfiguration!.signed_at = null;
    store.probePlan = null;
    await flushPromises();
    expect((captureButton().element as HTMLButtonElement).disabled).toBe(true);

    store.probePlan = activePlan;
    store.activeConfiguration!.build_result = null;
    await flushPromises();
    expect((captureButton().element as HTMLButtonElement).disabled).toBe(true);
  });

  it("opens signing at 1/1 for hardware preflight and blocks it while an operation is active", async () => {
    routerMock.query.mode = "review";
    const active = signingReadyRecord("hardware_preflight");
    const { mounted, store } = await mountWorkspace({
      activeRecord: active,
      evidenceRows: [preflightEvidence(active)],
      activeProbePlan: probePlan(active),
    });
    const signButton = () =>
      mounted.get('[data-testid="sign-hardware-configuration"]');

    expect(mounted.get(".review-matrix").text()).toContain("1 / 1");
    expect((signButton().element as HTMLButtonElement).disabled).toBe(false);

    store.operation = "build";
    await flushPromises();
    expect((signButton().element as HTMLButtonElement).disabled).toBe(true);
  });

  it("keeps flight signing on the six base evidence kinds at 6/6", async () => {
    routerMock.query.mode = "review";
    const active = signingReadyRecord("flight");
    const kinds: BaseEvidenceKind[] = [
      "inventory",
      "wiring",
      "calibration",
      "actuator",
      "power",
      "comms",
    ];
    const { mounted } = await mountWorkspace({
      activeRecord: active,
      evidenceRows: kinds.map((kind) => baseEvidence(active, kind)),
      activeProbePlan: probePlan(active),
    });

    expect(mounted.get(".review-matrix").text()).toContain("6 / 6");
    expect(
      (
        mounted.get('[data-testid="sign-hardware-configuration"]')
          .element as HTMLButtonElement
      ).disabled,
    ).toBe(false);
  });
});
