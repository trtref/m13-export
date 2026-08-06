/**
 * Handwritten wire companions for the generated HardwareConfigurationV2
 * authoring shape.
 *
 * The generated module owns the nested configuration contract. This file
 * mirrors the surrounding FastAPI record, validation, topology, evidence,
 * build, and sign response models from `hardware_configurations.py`, plus the
 * canonical read-only catalog projection from `hardware_catalog_v2.py`,
 * without duplicating the generated configuration fields.
 */
import type {
  ComponentCategory,
  HardwareApplicability,
  HardwareAssignment,
  HardwareBoardSelection,
  HardwareComponentInstance,
  HardwareConfigurationV2,
  HardwareIdentityBinding,
  HardwarePowerConfiguration,
} from "./hardwareConfiguration.generated";

/** Operator-authored execution boundary carried by every V2 configuration. */
export type HardwareConfigurationPurpose =
  HardwareConfigurationV2["configuration_purpose"];

export type {
  ComponentCategory,
  HardwareApplicability,
  HardwareAssignment,
  HardwareBoardProfile,
  HardwareBoardSelection,
  HardwareComponentInstance,
  HardwareConfigurationV2,
  HardwareIdentityBinding,
  HardwareKnownLoad,
  HardwarePowerConfiguration,
  HardwarePowerRail,
  HardwareStabilizationMode,
  HardwareTransport,
  HardwareValidationIdentity,
} from "./hardwareConfiguration.generated";

/** Canonical read-only catalog enums from `hardware_catalog_v2.py`. */
export type RuntimeStatus = "available" | "unavailable" | "disabled";
export type BoardProfile = "mcu" | "linux" | "accelerated" | "unknown";
export type PhysicalValidationLevel =
  | "catalog_only"
  | "cfd_validated"
  | "wind_tunnel_validated"
  | "pcb_fabricated"
  | "hil_bench_tested"
  | "sub_scale_flown"
  | "full_scale_flown";
export type DalTarget = "A" | "B" | "C" | "D";
export type DataReadyMode =
  | "dedicated"
  | "polled"
  | "not_applicable"
  | "unknown";
export type EndpointRole = ComponentCategory | "board-bus";
export type HardwareEndpointBindingDomain =
  | "onboard"
  | "variant"
  | "installation"
  | "unspecified";
export type StatValue = string | number;

export interface CatalogSourceVersions {
  components: number;
  board_protocols: number;
  protocol_schema_versions: string[];
}

export interface CatalogCategoryV2 {
  id: ComponentCategory;
  runtime_status: RuntimeStatus;
  unavailable_reason: string | null;
  item_ids: string[];
}

export interface HardwareComponentV2 {
  id: string;
  category: ComponentCategory;
  name: string;
  manufacturer: string | null;
  mass_g: number;
  dimensions_mm: [number, number, number] | null;
  stats: Record<string, StatValue>;
  source_path: string | null;
  physical_validation_level: PhysicalValidationLevel;
  runtime_status: RuntimeStatus;
  unavailable_reason: string | null;
}

export interface HardwareBoardV2 {
  id: string;
  display_name: string;
  profile: BoardProfile;
  dal_target: DalTarget | null;
  physical_validation_level: PhysicalValidationLevel;
  physical_validation_evidence: string | null;
  runtime_status: RuntimeStatus;
  unavailable_reason: string | null;
  endpoint_ids: string[];
  driver_ids: string[];
  source_board_yaml: string | null;
  source_bsp: string | null;
  source_pin_map: string | null;
  revision_detection: HardwareRevisionDetectionV2 | null;
  variants: HardwareBoardVariantV2[];
  hardware_probe_provider: HardwareProbeProviderV2 | null;
}

export interface HardwareProbeCapabilityV2 {
  probe_key: string;
  source_kind: "board_core" | "endpoint";
  endpoint_slot: string | null;
  requirement: "board_infrastructure" | "required_onboard" | "configured_external";
  board_preflight_policy: "required" | "deferred" | "prohibited";
  assemble_policy: "continuous" | "deferred" | "prohibited";
  observability:
    | "identity_and_sample"
    | "identity_only"
    | "passive_stream"
    | "connection_not_observable"
    | "active_test_prohibited";
  sample_schema_id: string;
  safety_class:
    | "read_only_passive"
    | "non_actuating_identity_query"
    | "connection_not_observable"
    | "active_test_prohibited";
  handler_id: string;
  cadence_hz: number | null;
  freshness_ms: number | null;
  source: string;
}

export interface HardwareProbeProviderV2 {
  id: string;
  contract_version: number;
  transport: "swd_mailbox";
  max_probe_entries: number;
  max_report_bytes: number;
  command_policy: "observation_only";
  capabilities: HardwareProbeCapabilityV2[];
}

export interface HardwareVariantSensorV2 {
  position: string;
  part: string;
  driver_token: string;
  fallback_driver_token: string | null;
  cs_pin: string | null;
  gyro_cs_pin: string | null;
  accel_cs_pin: string | null;
  drdy_pin: string | null;
  gyro_drdy_pin: string | null;
  accel_drdy_pin: string | null;
  rotation: number | null;
}

export interface HardwareBoardVariantV2 {
  id: string;
  fmu_module_id: number;
  runtime_status:
    | "available"
    | "available_with_identity_fallback"
    | "unsupported_driver";
  extended_id_required: boolean;
  sensors: HardwareVariantSensorV2[];
  internal_devices: HardwareVariantInternalDeviceV2[];
}

export interface HardwareVariantInternalDeviceV2 {
  role: "baro" | "mag";
  part: string;
  driver_token: string;
  bus: string;
  address: number;
}

export interface HardwareRevisionDetectionV2 {
  method: "split_adc_resistor_ladder";
  adc: string;
  drive_pin: string;
  version_channel: number;
  version_pin: string;
  revision_channel: number;
  revision_pin: string;
  samples_per_level: number;
  adc_reference_bits: number;
  present_high_threshold_permille: number;
  extended_id_ordinal: number;
  extended_id_device: string;
  extended_id_bus: string;
  extended_id_address: number;
  extended_id_partition: string;
  source_path: string;
  upstream_commit: string;
}

export interface HardwareProtocolV2 {
  id: string;
  display_name: string;
  kind: string;
  transports: string[];
  dal_target: DalTarget;
  applicable_profiles: BoardProfile[];
  driver_ids: string[];
  implementation_path: string | null;
  source_path: string;
  runtime_status: RuntimeStatus;
  unavailable_reason: string | null;
}

export interface HardwareDriverV2 {
  id: string;
  token: string;
  applicable_profiles: BoardProfile[];
  endpoint_ids: string[];
  component_ids: string[];
  protocol_ids: string[];
  implementation_paths: string[];
  electrical_level_v: number | null;
  electrical_standard?: string | null;
  bandwidth_hz: number | null;
  runtime_status: RuntimeStatus;
  unavailable_reason: string | null;
}

export interface HardwareEndpointV2 {
  id: string;
  board_id: string;
  slot: string;
  role: EndpointRole;
  transport: string;
  bus_instance: string;
  address_or_node?: string | null;
  pin_aliases: string[];
  driver_id: string;
  compatible_driver_ids: string[];
  binding_domain: HardwareEndpointBindingDomain;
  required_peer_endpoint_ids: string[];
  compatible_item_ids: string[];
  compatible_protocol_ids: string[];
  electrical_level_v: number | null;
  electrical_standard?: string | null;
  bandwidth_hz: number | null;
  capacity: number | null;
  data_ready_mode: DataReadyMode;
  data_ready_pin_aliases: string[];
  power_supply_voltage_v?: number | null;
  power_current_limit_a?: number | null;
  power_limit_kind?:
    | "connector_protection"
    | "reference_design_regulator_capacity"
    | null;
  power_limit_source?: string | null;
  runtime_status: RuntimeStatus;
  unavailable_reason: string | null;
  source: string;
  source_line: number;
}

/** Exact response contract for GET `/api/hardware/catalog`. */
export interface HardwareCatalogV2 {
  schema_version: 2;
  snapshot_sha256: string;
  source_versions: CatalogSourceVersions;
  categories: CatalogCategoryV2[];
  boards: HardwareBoardV2[];
  components: HardwareComponentV2[];
  protocols: HardwareProtocolV2[];
  drivers: HardwareDriverV2[];
  endpoints: HardwareEndpointV2[];
}

export type HardwareFindingSeverity = "error" | "warning" | "info";
export type HardwareEvidenceSource = "hardware" | "synthetic";
export type HardwareEvidenceKind =
  | "inventory"
  | "wiring"
  | "calibration"
  | "actuator"
  | "power"
  | "comms"
  | "hardware_preflight";

export interface HardwareConfigurationCreate {
  configuration: HardwareConfigurationV2;
}

export interface HardwareConfigurationRevisionCreate {
  identity?: HardwareIdentityBinding | null;
}

/** Server-authorable fields accepted by PATCH; validation is server-owned. */
export interface HardwareConfigurationPatch {
  configuration_purpose?: HardwareConfigurationPurpose | null;
  identity?: HardwareIdentityBinding | null;
  board?: HardwareBoardSelection | null;
  components?: HardwareComponentInstance[] | null;
  assignments?: HardwareAssignment[] | null;
  power?: HardwarePowerConfiguration | null;
  applicability?: HardwareApplicability | null;
}

export interface HardwareFinding {
  severity: HardwareFindingSeverity;
  code: string;
  message: string;
  field_path: string | null;
  node_id: string | null;
  edge_id?: string | null;
  remediation: string | null;
}

export interface HardwareValidationResult {
  configuration_id: string;
  version: number;
  configuration_hash: string;
  topology_fingerprint: string;
  catalog_snapshot_sha256: string;
  ok: boolean;
  findings: HardwareFinding[];
  validated_at: string;
}

export interface HardwareBuildBinding {
  audit_id: string;
  configuration_id: string;
  version: number;
  configuration_hash: string;
  topology_fingerprint: string;
  catalog_snapshot_sha256: string;
  materialization_hash: string;
  artifact_sha256: string;
  artifact_signature_b64: string;
  artifact_url: string;
  artifact_role: "hardware_preflight";
  compiler: string;
  mcu_profile: string;
  elf_sha256: string;
  elf_path: string;
  map_sha256: string;
  map_path: string;
  hardware_config_source_sha256: string;
  state: "succeeded";
  built_at: string;
}

export interface HardwareMaterializationResult {
  configuration_id: string;
  version: number;
  configuration_hash: string;
  catalog_snapshot_sha256: string;
  topology_fingerprint: string;
  manifest_hash: string;
  manifest_path: string;
  header_path: string;
  source_path: string;
  cmake_path: string;
}

export interface HardwareConfigurationRecord {
  configuration_id: string;
  owner_actor: string;
  version: number;
  configuration: HardwareConfigurationV2;
  configuration_hash: string;
  topology_fingerprint: string;
  catalog_snapshot_sha256: string;
  created_at: string;
  updated_at: string;
  supersedes_configuration_id: string | null;
  archived_at: string | null;
  archived_by: string | null;
  validation_result: HardwareValidationResult | null;
  build_result: HardwareBuildBinding | null;
  signed_at: string | null;
  signed_by: string | null;
  signed_hash: string | null;
  signature_b64: string | null;
  signed_manifest: HardwareArtifactManifest | null;
}

export type HardwareTopologyNodeKind = "board" | "component" | "rail";
export type HardwareTopologyEdgeKind = "data" | "power" | "control" | "pyro";

export interface HardwareTopologyNode {
  node_id: string;
  kind: HardwareTopologyNodeKind;
  label: string;
  catalog_id: string | null;
}

export interface HardwareTopologyEdge {
  edge_id: string;
  kind: HardwareTopologyEdgeKind;
  source_node_id: string;
  target_node_id: string;
  endpoint_id: string | null;
  transport: string | null;
  bus_instance: string | null;
  address_or_node: string | null;
  application_protocol_id: string | null;
  driver_id: string | null;
  connector_id: string | null;
  pin_aliases: string[];
}

export interface HardwareTopologyProjection {
  configuration_id: string;
  version: number;
  catalog_snapshot_sha256: string;
  topology_fingerprint: string;
  nodes: HardwareTopologyNode[];
  edges: HardwareTopologyEdge[];
}

export interface HardwareProbeChannel {
  channel_id: string;
  kind: HardwareTopologyEdgeKind;
  source_node_id: string;
  target_node_id: string;
  endpoint_id: string | null;
  transport: string | null;
  bus_instance: string | null;
  address_or_node: string | null;
  application_protocol_id: string | null;
  driver_id: string | null;
  connector_id: string | null;
  pin_aliases: string[];
}

export interface HardwareProbeEntry {
  probe_key: string;
  source_kind: "board_core" | "endpoint";
  endpoint_id: string | null;
  endpoint_slot: string | null;
  component_instance_id: string | null;
  component_catalog_id: string | null;
  requirement: "board_infrastructure" | "required_onboard" | "configured_external";
  board_preflight_policy: "required" | "deferred" | "prohibited";
  assemble_policy: "continuous" | "deferred" | "prohibited";
  observability: HardwareProbeCapabilityV2["observability"];
  sample_schema_id: string;
  safety_class: HardwareProbeCapabilityV2["safety_class"];
  handler_id: string;
  cadence_hz: number | null;
  freshness_ms: number | null;
  source: string;
  selected: boolean;
  required_for_board_preflight: boolean;
  channel_ids: string[];
  transport: string | null;
  bus_instance: string | null;
  address_or_node: string | null;
  application_protocol_id: string | null;
  driver_id: string | null;
  connector_id: string | null;
  pin_aliases: string[];
}

export interface HardwareProbePlan {
  schema_version: 1;
  configuration_id: string;
  version: number;
  configuration_hash: string;
  catalog_snapshot_sha256: string;
  topology_fingerprint: string;
  board_id: string;
  provider_id: string;
  provider_contract_version: number;
  transport: "swd_mailbox";
  command_policy: "observation_only";
  max_report_bytes: number;
  probe_plan_hash: string;
  required_probe_keys: string[];
  deferred_probe_keys: string[];
  prohibited_probe_keys: string[];
  channel_ids: string[];
  channels: HardwareProbeChannel[];
  entries: HardwareProbeEntry[];
}

export interface HardwareEvidenceProducer {
  kind: "hal";
  implementation_id: string;
  device_identity: string;
  sample_count: number;
}

export interface HardwareEvidenceCaptureRequest {
  kind: HardwareEvidenceKind;
  configuration_version: number;
  topology_fingerprint: string;
}

export interface HardwareEvidencePayloadIdentity {
  schema_version: 1;
  kind: HardwareEvidenceKind;
  configuration_id: string;
  configuration_version: number;
  topology_fingerprint: string;
  probe_channel_ids: string[];
}

export interface HardwareInventoryEvidencePayload extends HardwareEvidencePayloadIdentity {
  kind: "inventory";
  devices: Array<{
    component_instance_id: string;
    catalog_id: string;
    device_identity: string;
    health: "healthy" | "degraded" | "failed";
    sample_count: number;
  }>;
}

export interface HardwareWiringEvidencePayload extends HardwareEvidencePayloadIdentity {
  kind: "wiring";
  channels: Array<{
    channel_id: string;
    channel_kind: HardwareTopologyEdgeKind;
    continuity_ok: boolean;
    readback_ok: boolean;
    sample_count: number;
  }>;
}

export type HardwareCalibrationSensorId =
  | "accel"
  | "gyro"
  | "mag"
  | "pitot"
  | "baro";

export interface HardwareCalibrationEvidencePayload extends HardwareEvidencePayloadIdentity {
  kind: "calibration";
  calibrations: Array<{
    componentInstanceId: string;
    sensorId: HardwareCalibrationSensorId;
    channelIds: string[];
    source: "hardware";
    fittedAt: string;
    sampleCount: number;
    residualRms: number;
    bias: number | [number, number, number];
    scale: number | [number, number, number];
    hardIron?: [number, number, number] | null;
    softIron?:
      | [
          [number, number, number],
          [number, number, number],
          [number, number, number],
        ]
      | null;
    zeroOffset?: number | null;
    notes?: string | null;
  }>;
}

export interface HardwareActuatorEvidencePayload extends HardwareEvidencePayloadIdentity {
  kind: "actuator";
  channels: Array<{
    channel_id: string;
    command_normalized: number;
    feedback_normalized: number;
    settled: boolean;
    sample_count: number;
  }>;
}

export interface HardwarePowerEvidencePayload extends HardwareEvidencePayloadIdentity {
  kind: "power";
  rails: Array<{
    rail_id: string;
    nominal_voltage_v: number;
    current_limit_a: number;
    measured_voltage_v: number;
    measured_current_a: number;
    sample_count: number;
  }>;
}

export interface HardwareCommsEvidencePayload extends HardwareEvidencePayloadIdentity {
  kind: "comms";
  channels: Array<{
    channel_id: string;
    transmitted_frames: number;
    received_frames: number;
    crc_errors: number;
    timeout_count: number;
    max_round_trip_ms: number;
    sample_count: number;
  }>;
}

export type HardwarePreflightDeviceStatus =
  | "ready"
  | "bus_unavailable"
  | "probe_failed"
  | "identity_mismatch"
  | "sample_invalid";

export type HardwarePreflightFaultCode =
  | "none"
  | "rcc_configuration_failed"
  | "gpio_configuration_failed"
  | "bus_open_failed"
  | "bus_close_failed"
  | "driver_init_failed"
  | "identity_read_failed"
  | "identity_mismatch"
  | "sample_read_failed"
  | "sample_nonfinite";

export interface HardwarePreflightDeviceObservation {
  component_instance_id: string;
  catalog_id: string;
  endpoint_id: string;
  driver_id: string;
  device_identity: string | null;
  status: HardwarePreflightDeviceStatus;
  fault_code: HardwarePreflightFaultCode;
  probe_attempt_count: number;
  sample_count: number;
  sample?: HardwarePreflightDeviceSample | null;
}

export interface HardwarePreflightDeviceSample {
  timestamp_us: number;
  sample_kind: "imu" | "mag" | "baro" | "power" | "storage" | "unknown";
  gyro_rad_s?: [number, number, number] | null;
  accel_m_s2?: [number, number, number] | null;
  field_mgauss?: [number, number, number] | null;
  pressure_pa?: number | null;
  altitude_m?: number | null;
  voltage_v?: number | null;
  current_a?: number | null;
  power_w?: number | null;
  shunt_voltage_v?: number | null;
  temperature_c?: number | null;
}

export interface HardwareLiveBoardSnapshot {
  source: "swd_preflight_mailbox";
  board_id: string;
  configuration_id: string;
  configuration_version: number;
  configuration_hash: string;
  catalog_snapshot_sha256: string;
  topology_fingerprint: string;
  report_sha256: string;
  captured_at: string;
  processor_identity: string;
  target_overall_status: number;
  memory_self_test_passed: boolean;
  peripheral_bringup_status: number;
  matches_configuration: boolean;
  mismatch_fields: string[];
  devices: HardwarePreflightDeviceObservation[];
}

export interface HardwarePreflightEvidencePayload extends HardwareEvidencePayloadIdentity {
  kind: "hardware_preflight";
  configuration_purpose: "hardware_preflight";
  measurement_source: "physical_sensor_bus";
  board_id: string;
  configuration_hash: string;
  catalog_snapshot_sha256: string;
  build_audit_id: string;
  artifact_role: "hardware_preflight";
  artifact_sha256: string;
  elf_sha256: string;
  materialization_hash: string;
  hardware_config_source_sha256: string;
  boot_id: string;
  processor_identity: string;
  target_overall_status: number;
  memory_self_test_passed: boolean;
  peripheral_bringup_status: number;
  devices: HardwarePreflightDeviceObservation[];
}

export type HardwareEvidencePayload =
  | HardwareInventoryEvidencePayload
  | HardwareWiringEvidencePayload
  | HardwareCalibrationEvidencePayload
  | HardwareActuatorEvidencePayload
  | HardwarePowerEvidencePayload
  | HardwareCommsEvidencePayload
  | HardwarePreflightEvidencePayload;

export interface HardwareEvidenceRecord extends HardwareEvidenceCaptureRequest {
  source: "hardware";
  probe_channel_ids: string[];
  producer: HardwareEvidenceProducer;
  passed: boolean;
  payload: HardwareEvidencePayload;
  measured_at: string;
  evidence_id: string;
  configuration_id: string;
  payload_sha256: string;
  recorded_at: string;
  recorded_by: string;
}

export interface HardwarePreflightSafetyAcknowledgements {
  board_only_connected: true;
  actuator_power_isolated: true;
  pyro_power_isolated: true;
  current_limited_supply_enabled: true;
  swd_wiring_verified: true;
}

export interface HardwarePreflightFlashRequest {
  expected_build_audit_id: string;
  safety: HardwarePreflightSafetyAcknowledgements;
}

export interface HardwarePreflightFlashResponse {
  configuration_id: string;
  version: number;
  configuration_hash: string;
  topology_fingerprint: string;
  catalog_snapshot_sha256: string;
  build_audit_id: string;
  artifact_sha256: string;
  readback_sha256: string;
  flash_address: string;
  bytes_written: number;
  tool: string;
  device_identity: string;
  flashed_at: string;
  evidence: HardwareEvidenceRecord;
}

export interface HardwareSignRequest {
  expected_version: number;
  expected_configuration_hash: string;
  expected_topology_fingerprint: string;
}

export interface HardwareArtifactManifest {
  schema_version: 2;
  configuration_id: string;
  version: number;
  configuration_hash: string;
  topology_fingerprint: string;
  catalog_snapshot_sha256: string;
  identity: HardwareIdentityBinding;
  evidence_hashes: Record<string, string>;
  build_artifact_sha256: string;
  build_artifact_role: "hardware_preflight";
  materialization_hash: string;
  signed_at: string;
  signed_by: string;
}

export interface HardwareSignResponse {
  configuration_id: string;
  version: number;
  signed_hash: string;
  signature_b64: string;
  manifest: HardwareArtifactManifest;
}

export interface HardwareConfigurationListFilter {
  owner?: string;
  vehicle_id?: string;
  include_archived?: boolean;
}

/** Response envelope for endpoints that stamp an OCC ETag. */
export interface HardwareVersionedResponse<T> {
  data: T;
  etag: string;
}
