import { api } from "./client";

export type EventType =
  | "separate_stage"
  | "ignite_stage"
  | "fire_pyro"
  | "deploy_device";

export interface LifecycleTransition {
  from_phase: string;
  to_phase: string;
  guard: string;
  guard_value: number | null;
  dwell_s: number;
}

export interface FlightPhasePolicy {
  stage_burnout_times_s: number[];
  stage_ignition_delays_s: number[];
  burnout_accel_g: number;
  burnout_hold_s: number;
  burnout_detection_ratio: 1;
  start_in_free_flight: boolean;
}

export interface EventCapability {
  capability_id: string;
  event_type: EventType;
  hal_endpoint: string;
  allowed_phases: string[];
  timeout_ms: number;
  max_retries: number;
  acknowledgement_required: boolean;
  continuity_required: boolean;
}

export interface EventProfile {
  profile_id: string;
  capability_ids: string[];
  min_event_offset_s: number;
  max_event_offset_s: number;
}

export type FlightPackageStatus = "compiled" | "signed" | "revoked";

export interface SchedulerRates {
  nav_hz: number;
  guidance_hz: number;
  control_hz: number;
  allocation_hz: number;
  telemetry_hz: number;
  health_hz: number;
}

export type LaunchMode = "ground" | "air" | "sea";

export interface QualifiedEnvelope {
  altitude_m_min: number;
  altitude_m_max: number;
  speed_m_s_min: number;
  speed_m_s_max: number;
  mach_min: number;
  mach_max: number;
  qbar_pa_min: number;
  qbar_pa_max: number;
  mass_kg_min: number;
  mass_kg_max: number;
  max_target_range_m: number;
  max_waypoints: number;
  allowed_launch_modes: LaunchMode[];
}

export interface GuidanceSegment {
  law_id: string;
  guard: string;
  guard_value: number | null;
  reference_epoch: string;
  preactivation_policy: string;
  reset_policy: string;
  guard_dwell_s: number;
  handoff_type: "immediate" | "crossfade";
  handoff_duration_s: number;
  handoff_slew_rate_mps3: number;
}

export interface RuntimeParameter {
  path: string;
  value: number;
  unit: string;
  source: "gnc_design";
}

export interface GainScheduleArtifact {
  format: "jgtb" | "jtls" | "jtlq";
  sha256: string;
  byte_length: number;
  design_dt_s: number;
}

export interface SensorAcceptance {
  phase: "boost" | "coast" | "terminal";
  sensor: "imu" | "baro" | "mag" | "gps";
  accepted: boolean;
}

export interface DerivedRuntimeModel {
  field_id: string;
  value: number;
  unit: string;
  frame: string;
  derivation_id: string;
  source_hash: string;
}

export interface SeekerRuntimeConfig {
  kind: "IR" | "RFActive" | "RFSemiActive" | "Optical" | "Multispectral";
  activation_guard: string;
  activation_guard_value: number | null;
  fov_half_angle_rad: number;
  boresight_az_rad: number;
  boresight_el_rad: number;
  min_range_m: number;
  max_range_m: number;
}

export interface CompileFlightGncRequest {
  gnc_design_id: string;
}

export interface FlightGncPackage {
  package_id: string;
  schema_version: "m13.flight-gnc-package.v1";
  created_at: string;
  compiler_version: string;
  navigation_id: string;
  control_id: string;
  allocation_id: string;
  gain_schedule_artifact: GainScheduleArtifact | null;
  guidance_program: GuidanceSegment[];
  runtime_parameters: RuntimeParameter[];
  scheduler_rates: SchedulerRates;
  sensor_acceptance_matrix: SensorAcceptance[];
  seeker: SeekerRuntimeConfig | null;
  execution_topology: "separated" | "fused-reserve";
  derived_runtime_models: DerivedRuntimeModel[];
  qualified_envelope: QualifiedEnvelope;
  gnc_design_hash: string;
}

export interface FlightGncPackageRecord {
  package: FlightGncPackage;
  payload_sha256: string;
  status: FlightPackageStatus;
  compiled_by: string;
  signed_at: string | null;
  signed_by: string | null;
  signer_role: "gnc_release_authority" | null;
  signature_b64: string | null;
  public_key_b64: string | null;
  revoked_at: string | null;
  revoked_by: string | null;
  revocation_reason: string | null;
  version: number;
}

export interface FlightExecutionPackage {
  package_id: string;
  schema_version: "m13.flight-execution-package.v2";
  created_at: string;
  compiler_version: string;
  flight_gnc_package_hash: string;
  hardware_configuration_hash: string | null;
  board_profiles: string[];
  compatible_firmware_hashes: string[];
  flight_phase_policy: FlightPhasePolicy;
  lifecycle: LifecycleTransition[];
  capabilities: EventCapability[];
  event_profiles: EventProfile[];
}

export interface FlightExecutionPackageRecord {
  package: FlightExecutionPackage;
  payload_sha256: string;
  status: FlightPackageStatus;
  compiled_by: string;
  signed_at: string | null;
  signed_by: string | null;
  signer_role: "flight_software_release_authority" | null;
  signature_b64: string | null;
  public_key_b64: string | null;
  revoked_at: string | null;
  revoked_by: string | null;
  revocation_reason: string | null;
  version: number;
}

/**
 * Server-owned containment state for the retired FlightExecution v2
 * authoring lifecycle. A missing or inconsistent response is never evidence
 * that authoring is available; consumers must remain fail-closed.
 */
export interface FlightExecutionAuthoringStatus {
  schema_version: "m13.flight-execution-authoring-status.v1";
  authoring_enabled: false;
  signing_enabled: false;
  build_enabled: false;
  release_enabled: false;
  upload_enabled: false;
  operational_mission_enabled: false;
  certificate_signing_enabled: false;
  history_read_enabled: true;
  integrity_verification_enabled: true;
  revocation_enabled: true;
  contained_schema: "m13.flight-execution-package.v2";
  replacement_artifact: "FlightEventPlan";
  reason: "flight_execution_v2_contained";
  message: string;
}

/**
 * Verify the complete server containment contract. Partial responses and any
 * newly-enabled forward capability remain blocked until the UI explicitly
 * understands the revised authority model.
 */
export function isFlightExecutionV2Contained(
  status: FlightExecutionAuthoringStatus | null,
): status is FlightExecutionAuthoringStatus {
  return (
    status !== null &&
    status.schema_version === "m13.flight-execution-authoring-status.v1" &&
    status.contained_schema === "m13.flight-execution-package.v2" &&
    status.replacement_artifact === "FlightEventPlan" &&
    status.reason === "flight_execution_v2_contained" &&
    status.authoring_enabled === false &&
    status.signing_enabled === false &&
    status.build_enabled === false &&
    status.release_enabled === false &&
    status.upload_enabled === false &&
    status.operational_mission_enabled === false &&
    status.certificate_signing_enabled === false &&
    status.history_read_enabled === true &&
    status.integrity_verification_enabled === true &&
    status.revocation_enabled === true
  );
}

export type FlightReleaseEvidenceStatus = "unverified" | "passed";
export type FlightReleaseStatus = "draft" | "approved" | "signed" | "revoked";

export interface FlightReleaseManifest {
  release_id: string;
  schema_version: "m13.flight-release-manifest.v1";
  created_at: string;
  valid_until: string;
  firmware_artifact_hash: string;
  flight_gnc_package_hash: string;
  flight_execution_package_hash: string;
  compatible_boards: string[];
  hardware_configuration_hash: string | null;
  design_evidence_hash: string | null;
  verification_status: FlightReleaseEvidenceStatus;
  validation_status: FlightReleaseEvidenceStatus;
  hil_status: FlightReleaseEvidenceStatus;
}

export interface FlightReleaseApproval {
  actor: string;
  approved_at: string;
  payload_sha256: string;
}

export interface FlightReleaseRecord {
  manifest: FlightReleaseManifest;
  payload_sha256: string;
  build_id: string;
  flight_gnc_package_id: string;
  flight_execution_package_id: string;
  status: FlightReleaseStatus;
  created_by: string;
  approvals: FlightReleaseApproval[];
  signed_at: string | null;
  signed_by: string | null;
  signer_role: "release_authority" | null;
  signature_b64: string | null;
  public_key_b64: string | null;
  revoked_at: string | null;
  revoked_by: string | null;
  revocation_reason: string | null;
  version: number;
}

export async function compileFlightGncPackage(
  body: CompileFlightGncRequest,
): Promise<FlightGncPackageRecord> {
  const response = await api.post<FlightGncPackageRecord>(
    "/flight-packages/gnc/compile",
    body,
  );
  return response.data;
}

export async function listFlightGncPackages(): Promise<
  FlightGncPackageRecord[]
> {
  const response = await api.get<FlightGncPackageRecord[]>(
    "/flight-packages/gnc",
  );
  return response.data;
}

export async function signFlightGncPackage(
  packageId: string,
): Promise<FlightGncPackageRecord> {
  const response = await api.post<FlightGncPackageRecord>(
    `/flight-packages/gnc/${encodeURIComponent(packageId)}/sign`,
  );
  return response.data;
}

export async function listFlightExecutionPackages(): Promise<
  FlightExecutionPackageRecord[]
> {
  const response = await api.get<FlightExecutionPackageRecord[]>(
    "/flight-packages/execution",
  );
  return response.data;
}

export async function getFlightExecutionAuthoringStatus(): Promise<FlightExecutionAuthoringStatus> {
  const response = await api.get<FlightExecutionAuthoringStatus>(
    "/flight-packages/execution/authoring-status",
  );
  return response.data;
}

/** Read the durable server-owned release candidates used by the HIL gate. */
export async function listFlightReleases(): Promise<FlightReleaseRecord[]> {
  const response = await api.get<FlightReleaseRecord[]>(
    "/flight-packages/releases",
  );
  return response.data;
}

/** Read one release by its server-issued identity; the id is never trusted raw. */
export async function readFlightRelease(
  releaseId: string,
): Promise<FlightReleaseRecord> {
  const response = await api.get<FlightReleaseRecord>(
    `/flight-packages/releases/${encodeURIComponent(releaseId)}`,
  );
  return response.data;
}
