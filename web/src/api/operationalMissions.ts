import { api } from "./client";

export interface OperationalGeoPoint {
  lat_deg: number;
  lon_deg: number;
  alt_m: number;
}

export interface LaunchAttitude {
  pitch_deg: number;
  roll_deg: number;
  heading_deg: number;
}

export type OperationalFactAuthority =
  | "range_control"
  | "flight_director"
  | "navigation_survey";

export interface OperationalFactSource {
  source_id: string;
  observed_at: string;
  authority: OperationalFactAuthority;
}

export interface OperationalEventInstance {
  capability_id: string;
  offset_s: number;
  parameters: Record<string, number>;
}

export interface PrelaunchConstraints {
  minimum_gps_satellites: number;
  maximum_wind_m_s: number;
  geofence_radius_m: number;
  require_range_clear: boolean;
}

/** Immutable fields preserved only for reading historical v1 archive records. */
export interface HistoricalOperationalMissionFields {
  flight_release_id: string;
  board_profile: string;
  board_uid: string;
  mission_sequence_number: number;
  nonce: string;
  expires_at: string;
  launch_window_start: string;
  launch_window_end: string;
  launch_mode: "ground" | "air" | "sea";
  launch_site: OperationalGeoPoint;
  launch_attitude: LaunchAttitude;
  target: OperationalGeoPoint;
  waypoints: OperationalGeoPoint[];
  event_profile_id: string;
  events: OperationalEventInstance[];
  prelaunch_constraints: PrelaunchConstraints;
  provenance: OperationalFactSource[];
}

export interface OperationalMissionPackage
  extends HistoricalOperationalMissionFields {
  operational_mission_id: string;
  revision: number;
  schema_version: "m13.operational-mission-package.v1";
  issued_at: string;
  flight_release_hash: string;
  firmware_release_hash: string;
  flight_gnc_package_hash: string;
  flight_execution_package_hash: string;
}

export interface OperationalApproval {
  actor: string;
  approved_at: string;
  payload_sha256: string;
}

export type OperationalMissionStatus =
  | "draft"
  | "validated"
  | "approved"
  | "signed"
  | "staged"
  | "board_verified"
  | "committed"
  | "launched"
  | "completed"
  | "aborted"
  | "revoked";

export interface OperationalMissionReceipt {
  board_uid: string;
  operational_mission_id: string;
  revision: number;
  mission_sequence_number: number;
  payload_sha256: string;
  release_hash: string;
  flight_gnc_package_hash: string;
  flight_execution_package_hash: string;
  status: "staged" | "verified" | "committed" | "aborted" | "launched";
  monotonic_counter: number;
  measured_at: string;
  reason: string | null;
}

export interface OperationalMissionRecord {
  package: OperationalMissionPackage;
  payload_sha256: string;
  wire_sha256: string | null;
  status: OperationalMissionStatus;
  version: number;
  created_by: string;
  updated_at: string;
  validated_at: string | null;
  validated_by: string | null;
  approvals: OperationalApproval[];
  signed_at: string | null;
  signed_by: string | null;
  signer_role: "operations_authority" | null;
  signature_b64: string | null;
  public_key_b64: string | null;
  receipt: OperationalMissionReceipt | null;
  supersedes_id: string | null;
  terminal_reason: string | null;
}

const BASE = "/gcs/operational-missions";

export async function listOperationalMissions(): Promise<
  OperationalMissionRecord[]
> {
  const response = await api.get<OperationalMissionRecord[]>(BASE);
  return response.data;
}
