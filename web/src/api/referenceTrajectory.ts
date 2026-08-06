import axios from "axios";

import { api, LONG_RUN_TIMEOUT_MS } from "./client";
import type {
  GncDiscreteCommandsSpec,
  GuidanceReferenceRuntimeAcceptance,
} from "@/types/gnc";
import type { StageMassSemantics } from "@/types/vehicle";

export interface FixedChoice3GeneratorSettings {
  algorithmId: "fixed_choice3_v1";
  launcherInitialElevationDeg: number;
  launcherInitialAimingDeg: number;
  launcherNearRangeThresholdM: number;
  launcherNearPitchGain: number;
  launcherNearAimingGain: number;
  launcherFarPitchGain: number;
  launcherFarAimingGain: number;
  tableAuthoringTeta0Deg: number;
  basePitchInitialDeg: number;
  stage1MaxRangeM: number;
  basePitchStage1Gain: number;
  basePitchRangeBreaksM: [number, number, number, number];
  basePitchGainBelow1500Km: number;
  basePitchGainBelow1700Km: number;
  basePitchGainBelow1900Km: number;
  basePitchGainBelow2200Km: number;
  basePitchGainAtOrAbove2200Km: number;
  launcherElevationCeilingDeg: number;
  basePitchCeilingDeg: number;
  linearizationDelayFromBurnS: number;
}

/**
 * Optional fixed Choice-3 override defaults.
 *
 * These values are sent only when the operator explicitly selects or edits
 * the fixed solver. The normal system default is the adaptive solver and sends
 * no settings object.
 */
export const DEFAULT_FIXED_CHOICE3_GENERATOR_SETTINGS: Readonly<FixedChoice3GeneratorSettings> =
  Object.freeze<FixedChoice3GeneratorSettings>({
    algorithmId: "fixed_choice3_v1",
    launcherInitialElevationDeg: 65,
    launcherInitialAimingDeg: 0,
    launcherNearRangeThresholdM: 450_000,
    launcherNearPitchGain: 5,
    launcherNearAimingGain: 15,
    launcherFarPitchGain: 15,
    launcherFarAimingGain: 20,
    tableAuthoringTeta0Deg: 65.225262,
    basePitchInitialDeg: 55,
    stage1MaxRangeM: 1_050_000,
    basePitchStage1Gain: 7,
    basePitchRangeBreaksM: [1_500_001, 1_700_001, 1_900_001, 2_200_001],
    basePitchGainBelow1500Km: 15,
    basePitchGainBelow1700Km: 20,
    basePitchGainBelow1900Km: 30,
    basePitchGainBelow2200Km: 55,
    basePitchGainAtOrAbove2200Km: 40,
    launcherElevationCeilingDeg: 90,
    basePitchCeilingDeg: 80,
    linearizationDelayFromBurnS: 35,
  });

export interface ReferenceSourceFile {
  sha256: string;
  rows: number;
}

export interface ReferenceTrajectorySource {
  simulator: string;
  legacy_root_name: string;
  source_files: Record<string, ReferenceSourceFile>;
  pitch_conversion: string;
  bearing_conversion: string;
  position_frame: string;
}

export interface ReferenceGuidanceParams {
  pitch_program_mode: "tabulated";
  pitch_program_schedule_s: number[];
  pitch_program_schedule_deg: number[];
  pitch_program_bearing_schedule_deg: number[];
}

export interface ReferencePositionSample {
  time_s: number;
  legacy_x_m: number;
  legacy_y_m: number;
  speed_m_s: number;
}

export interface ReferenceBurnoutSample {
  time_s: number;
  speed_m_s: number;
  body_pitch_rad: number;
}

export interface ReferenceTrajectoryCaseSummary {
  rocket_id: string;
  case_id: string;
  legacy_case: string;
  artifact_sha256: string;
  simulator: string;
}

export interface ReferenceTrajectoryCaseList {
  rocket_id: string;
  cases: ReferenceTrajectoryCaseSummary[];
}

export type ReferencePackageStatus =
  | "available"
  | "partial"
  | "not_generated_yet"
  | "missing";

export interface ReferencePackageComponent {
  status: ReferencePackageStatus;
  source: string;
  samples: number;
  consumer: string;
  note: string;
  [key: string]: unknown;
}

export interface ReferenceLateralSample {
  time_s: number;
  lateral_position_m: number;
  lateral_velocity_m_s: number;
}

export interface ReferenceBurnoutSample {
  time_s: number;
  speed_m_s: number;
  body_pitch_rad: number;
}

export interface ReferencePackage {
  schema: "jih-m13-reference-package.v1";
  attitude_schedule: ReferencePackageComponent & {
    pitch_schedule?: Array<{
      time_s: number;
      pitch_deg: number;
      bearing_deg: number;
    }>;
    pre_table_pitch_hold_deg?: number;
    pre_table_bearing_hold_deg?: number;
    pre_table_hold_source?: string;
  };
  lateral_reference: ReferencePackageComponent & {
    samples_data?: ReferenceLateralSample[];
    k_vz?: number;
    firing_azimuth_deg?: number;
    cross_track_sign?: -1 | 1;
  };
  reference_path: ReferencePackageComponent;
  guidance_correction: ReferencePackageComponent;
  burnout_reference: ReferencePackageComponent & {
    samples_data?: ReferenceBurnoutSample[];
  };
  completeness: {
    ready_for_guidance_replay: boolean;
    ready_for_control_tuning_reference: boolean;
    available: string[];
    partial: string[];
    missing: string[];
  };
}

export interface ReferenceParityAcceptanceCheck {
  metric: string;
  value: number | null;
  limit: number;
  evaluation_status: "evaluated" | "not_evaluable";
  passed: boolean;
  /** Blocking checks protect package integrity. Diagnostic checks remain
   * visible but leave final closed-loop performance judgment to full GNC. */
  gate_role?: "blocking" | "diagnostic";
}

export interface ReferenceParityAcceptance {
  status: "passed" | "failed";
  overall_pass: boolean;
  display_tone: "green" | "amber";
  checks: ReferenceParityAcceptanceCheck[];
  policy: string;
  semantic_role?: string;
  qualification_status?: string;
  acceptance_eligible?: boolean;
  diagnostic_overall_pass?: boolean;
}

export interface ReferenceAttitudeParity {
  compared_samples: number;
  pitch_rmse_deg: number;
  pitch_max_abs_deg: number;
  bearing_rmse_deg: number;
  bearing_max_abs_deg: number;
  lateral_position_rmse_m: number;
  lateral_velocity_rmse_m_s: number;
}

export interface ReferencePathParity {
  compared_samples: number;
  legacy_samples: number;
  generated_samples: number;
  range_rmse_m: number;
  range_max_abs_m: number;
  altitude_rmse_m: number;
  altitude_max_abs_m: number;
  speed_rmse_m_s: number;
  speed_max_abs_m_s: number;
}

export interface GeneratedReferencePositionSample {
  time_s: number;
  horizontal_range_m: number;
  altitude_m: number;
  speed_m_s: number;
  // These fields were appended after v1 artifacts had already been
  // persisted. They remain optional on the read wire so old artifacts and
  // fixtures can be decoded. The active Mission plot mapper still requires
  // every field to be finite and rejects old artifacts with a visible
  // regenerate-required error rather than fabricating missing channels.
  north_m?: number;
  east_m?: number;
  down_m?: number;
  downrange_m?: number;
  crossrange_m?: number;
  velocity_north_m_s?: number;
  velocity_east_m_s?: number;
  velocity_down_m_s?: number;
  downrange_speed_m_s?: number;
  crossrange_speed_m_s?: number;
  vertical_up_speed_m_s?: number;
  total_speed_m_s?: number;
  flight_path_angle_deg?: number;
  body_pitch_deg?: number;
  body_heading_deg?: number;
}

export interface ReferenceTrajectory {
  schema: "jih-m13-reference-trajectory.v1";
  rocket_id: string;
  case_id: string;
  legacy_case: string;
  source: ReferenceTrajectorySource;
  reference_inputs?: {
    source_file: string;
    note: string;
    launch: {
      altitude_m: number;
      latitude_deg: number;
      longitude_deg: number;
    };
    target: {
      altitude_m: number;
      latitude_deg: number;
      longitude_deg: number;
    };
    engagement: {
      range_m: number;
      firing_azimuth_deg: number;
      aiming_azimuth_deg: number;
      launcher_elevation_deg: number;
      teta0_deg: number;
      target_position_ned_m: number[];
    };
    generation_policy?: Record<string, unknown> | null;
  };
  guidance_params: ReferenceGuidanceParams;
  legacy_reference: {
    position_samples: ReferencePositionSample[];
    burnout: ReferenceBurnoutSample[];
    guidance_event: Array<Record<string, number>>;
    zm_samples: Array<Record<string, number>>;
  };
  reference_package?: ReferencePackage | null;
  artifact_sha256: string;
  generation?: {
    generation_artifact_sha256: string;
    source_artifact_sha256: string;
    mode: string;
    status: string;
    mission_solve_request_sha256: string;
    generation_request_sha256?: string;
    generator_settings?: {
      source: string;
      catalog_dependency: false;
      values: Record<string, unknown>;
      refinement_tolerance_m: number;
      refinement_max_iterations: number;
    };
    guidance_reference_runtime_acceptance?: GuidanceReferenceRuntimeAcceptance;
    modern_run?: {
      status: string;
      history_samples: number;
      final_time_s: number;
      max_altitude_m?: number;
    };
    launch_geometry_solution: {
      status: string;
      algorithm: string;
      tolerance_m: number;
      max_iterations: number;
      requested_max_iterations: number;
      final_launcher_elevation_deg: number;
      final_aiming_angle_deg: number;
      final_launch_heading_deg: number;
      final_miss_m: number;
      iterations: Array<{
        index: number;
        launcher_elevation_deg: number;
        aiming_angle_deg: number;
        launch_heading_deg: number;
        miss_m: number;
        downrange_error_m: number;
        crossrange_error_m: number;
      }>;
    };
    /** Present in the first generated-reference schema. Current candidates
     * stop after the independent launcher→Aim2 table-authoring pass. */
    base_angle_refinement?: {
      status: string;
      algorithm: string;
      acceptance_radius_m: number;
      final_miss_m: number;
      authored_base_pitch_deg: number;
      final_base_pitch_deg: number;
      final_pitch_table_offset_deg: number;
      max_iterations: number;
      requested_max_iterations: number;
      iterations: Array<{
        index: number;
        base_pitch_deg: number;
        pitch_table_offset_deg: number;
        miss_m: number;
        downrange_error_m: number;
        crossrange_error_m: number;
      }>;
    };
    ascent_attitude_schedule: {
      status: string;
      source: string;
      /** Compatibility fields present in the first generated-reference schema. */
      parity?: ReferenceAttitudeParity;
      authoring_parity?: ReferenceAttitudeParity;
      /** Current RK4-native authoring evidence. */
      authoring_run?: Record<string, unknown>;
      command_correction_state?: Record<string, unknown>;
      sample_grid?: Record<string, unknown>;
      serialization?: Record<string, unknown>;
      pitch_schedule: Array<{
        time_s: number;
        legacy_pitch_state_deg: number;
        pitch_command_deg: number;
        bearing_command_deg: number;
      }>;
      final_replay_schedule?: Array<Record<string, number>>;
      lateral_reference: Array<Record<string, number>>;
    };
    /** Compatibility block retained for generated artifacts authored before
     * the independent launcher→Aim2 table pipeline became authoritative. */
    generated_reference: {
      coordinate_frame: string;
      position_samples?: GeneratedReferencePositionSample[];
      attitude_schedule?: Array<Record<string, number>>;
      authored_attitude_state_table: Array<Record<string, number>>;
      lateral_samples: Array<Record<string, number>>;
      guidance_tables?: Record<string, unknown>;
      burnout?: Record<string, number>;
      guidance_event?: Record<string, number>;
      terminal_event?: Record<string, number | string>;
    };
    parity?: {
      /** Original aggregate layout. */
      attitude_and_lateral?: ReferenceAttitudeParity;
      position?: ReferencePathParity;
      burnout?: Record<string, number>;
      guidance_linearization?: Record<string, number>;
      /** Current independent target→launch + Aim2-table evidence layout. */
      sample_contract?: {
        expected_samples?: number;
        lengths?: Record<string, number>;
        serialized_decimals?: number;
        time_grid_exact?: boolean;
      };
      metrics: Record<string, number>;
      acceptance?: ReferenceParityAcceptance;
      engineering_acceptance?: ReferenceParityAcceptance;
      exact_acceptance?: Record<string, unknown>;
    };
    authoring_pass_sequence?: {
      algorithm?: string;
      passes?: string[];
      persistent_input_teta0_deg?: number;
      source?: string;
      stopped_before?: string;
    };
    acceptance: ReferenceParityAcceptance;
    stages?: Array<{
      id: string;
      title: string;
      legacy_equivalence?: Record<string, unknown>;
      outputs: string[];
      modern_status: string;
    }>;
    note: string;
  } | null;
}

export interface ReferenceTrajectoryAdoption {
  schema: "jih-m13-reference-trajectory-adoption.v1";
  mission_id: string;
  mission_version: number;
  rocket_id: string;
  case_id: string;
  generation_sha256: string;
  source_artifact_sha256: string;
  mission_solve_request_sha256: string;
  runtime_acceptance: GuidanceReferenceRuntimeAcceptance;
  ready_for_guidance_replay: boolean;
  ready_for_control_tuning_reference: boolean;
  available_components: string[];
}

export async function fetchReferenceTrajectoryCases(
  rocketId: string,
): Promise<ReferenceTrajectoryCaseList> {
  const res = await api.get<ReferenceTrajectoryCaseList>(
    `/reference-trajectories/${encodeURIComponent(rocketId)}/cases`,
  );
  return res.data;
}

export async function fetchReferenceTrajectory(
  rocketId: string,
  caseId: string,
): Promise<ReferenceTrajectory> {
  const res = await api.get<ReferenceTrajectory>(
    `/reference-trajectories/${encodeURIComponent(rocketId)}/${encodeURIComponent(caseId)}`,
  );
  return res.data;
}

export async function fetchGeneratedReferenceTrajectory(
  generationSha256: string,
): Promise<ReferenceTrajectory> {
  const res = await api.get<ReferenceTrajectory>(
    `/reference-trajectories/generated/${encodeURIComponent(generationSha256)}`,
  );
  return res.data;
}

export async function adoptReferenceTrajectory(
  missionId: string,
  expectedMissionVersion: number,
  rocketId: string,
  generationSha256: string,
  missionSolveRequest: Record<string, unknown>,
): Promise<ReferenceTrajectoryAdoption> {
  const res = await api.post<ReferenceTrajectoryAdoption>(
    "/reference-trajectories/adopt",
    {
      mission_id: missionId,
      expected_mission_version: expectedMissionVersion,
      rocket_id: rocketId,
      generation_sha256: generationSha256,
      mission_solve_request: missionSolveRequest,
    },
  );
  return res.data;
}

export async function generateReferenceTrajectory(
  rocketId: string,
  caseId: string,
  missionSolveRequest: Record<string, unknown>,
  options?: {
    refinementToleranceM?: number;
    refinementMaxIterations?: number;
    generatorSettings?: FixedChoice3GeneratorSettings;
    enableHighMachCorrections?: boolean;
    gncDiscreteCommands?: GncDiscreteCommandsSpec;
    onRecoveryStateChange?: (recovering: boolean) => void;
    // J-REF-VEHICLE-UI-READ — operator-authored vehicle overrides so the
    // reference is generated from the UI (signed-vehicle) draft, not the
    // catalog preset alone. Omitted/undefined fields ⇒ catalog (bit-exact).
    vehicleOverrides?: {
      stages_override?: unknown;
      stage_mass_semantics?: StageMassSemantics;
      geometry_override?: unknown;
      wing_override?: unknown;
      mass_override?: unknown;
    };
  },
): Promise<ReferenceTrajectory> {
  const generatorSettings = options?.generatorSettings;
  const request = {
    rocket_id: rocketId,
    case_id: caseId,
    mission_solve_request: missionSolveRequest,
    enable_high_mach_corrections: options?.enableHighMachCorrections ?? null,
    refinement_tolerance_m: options?.refinementToleranceM ?? 100,
    // Both adaptive authoring passes are deterministically bounded.
    refinement_max_iterations: options?.refinementMaxIterations ?? 100,
    generator_settings:
      generatorSettings === undefined
        ? null
        : {
            algorithm_id: generatorSettings.algorithmId,
            launcher_initial_elevation_deg:
              generatorSettings.launcherInitialElevationDeg,
            launcher_initial_aiming_deg:
              generatorSettings.launcherInitialAimingDeg,
            launcher_near_range_threshold_m:
              generatorSettings.launcherNearRangeThresholdM,
            launcher_near_pitch_gain: generatorSettings.launcherNearPitchGain,
            launcher_near_aiming_gain:
              generatorSettings.launcherNearAimingGain,
            launcher_far_pitch_gain: generatorSettings.launcherFarPitchGain,
            launcher_far_aiming_gain:
              generatorSettings.launcherFarAimingGain,
            table_authoring_teta0_deg:
              generatorSettings.tableAuthoringTeta0Deg,
            base_pitch_initial_deg: generatorSettings.basePitchInitialDeg,
            stage1_max_range_m: generatorSettings.stage1MaxRangeM,
            base_pitch_stage1_gain: generatorSettings.basePitchStage1Gain,
            base_pitch_range_breaks_m: [
              ...generatorSettings.basePitchRangeBreaksM,
            ],
            base_pitch_gain_below_1500_km:
              generatorSettings.basePitchGainBelow1500Km,
            base_pitch_gain_below_1700_km:
              generatorSettings.basePitchGainBelow1700Km,
            base_pitch_gain_below_1900_km:
              generatorSettings.basePitchGainBelow1900Km,
            base_pitch_gain_below_2200_km:
              generatorSettings.basePitchGainBelow2200Km,
            base_pitch_gain_at_or_above_2200_km:
              generatorSettings.basePitchGainAtOrAbove2200Km,
            launcher_elevation_ceiling_deg:
              generatorSettings.launcherElevationCeilingDeg,
            base_pitch_ceiling_deg: generatorSettings.basePitchCeilingDeg,
            linearization_delay_from_burn_s:
              generatorSettings.linearizationDelayFromBurnS,
          },
    // Vehicle read from the UI draft (null fields ⇒ catalog preset).
    stages_override: options?.vehicleOverrides?.stages_override ?? null,
    gnc_discrete_commands: options?.gncDiscreteCommands ?? null,
    // Stage records may be physical stack components or successive intact-
    // vehicle snapshots. Keep that meaning beside the records on every wire.
    stage_mass_semantics:
      options?.vehicleOverrides?.stage_mass_semantics ?? "component_stack",
    geometry_override: options?.vehicleOverrides?.geometry_override ?? null,
    wing_override: options?.vehicleOverrides?.wing_override ?? null,
    mass_override: options?.vehicleOverrides?.mass_override ?? null,
  };

  try {
    const res = await api.post<ReferenceTrajectory>(
      "/reference-trajectories/generate",
      request,
      // The synchronous response remains the fast path. If this transport
      // budget expires, the durable request record below recovers the result
      // without starting a second physical generation.
      { timeout: LONG_RUN_TIMEOUT_MS },
    );
    return res.data;
  } catch (error) {
    const recoverableTransportDetach =
      axios.isAxiosError(error) &&
      (error.code === "ECONNABORTED" ||
        error.code === "ETIMEDOUT" ||
        // Browsers report a proxy/socket detach as ERR_NETWORK with no HTTP
        // response.  The server may still own the durable generation job, so
        // recover by the deterministic request identity instead of returning
        // the UI to an idle-looking Generate button.
        error.response === undefined ||
        error.response?.status === 409);
    if (!recoverableTransportDetach) throw error;
  }

  const recoveryDeadlineMs = Date.now() + 60 * 60 * 1_000;
  options?.onRecoveryStateChange?.(true);
  try {
    while (Date.now() < recoveryDeadlineMs) {
      try {
        const statusResponse = await api.post<{
          schema: "jih-m13-reference-trajectory-generation-status.v1";
          request_sha256: string;
          status: "running" | "completed" | "failed";
          generation_sha256: string | null;
          error_detail: string | null;
        }>("/reference-trajectories/generation-status", request);
        const status = statusResponse.data;
        if (status.status === "completed") {
          if (!status.generation_sha256) {
            throw new Error(
              "Reference generation completed without a result identity.",
            );
          }
          return await fetchGeneratedReferenceTrajectory(
            status.generation_sha256,
          );
        }
        if (status.status === "failed") {
          throw new Error(
            `Reference generation failed on the server: ${
              status.error_detail ?? "no failure detail was persisted"
            }`,
          );
        }
      } catch (error) {
        // A duplicate request can receive 409 during the tiny interval between
        // in-process ownership and the durable SQLite row. A busy/restarting
        // server can also transiently time out or return a gateway/service
        // status. Retry only those transport states; validation and other
        // client errors remain fail-loud.
        const responseStatus = axios.isAxiosError(error)
          ? error.response?.status
          : undefined;
        const transientStatusFailure =
          axios.isAxiosError(error) &&
          (error.code === "ECONNABORTED" ||
            error.code === "ETIMEDOUT" ||
            error.response === undefined ||
            responseStatus === 404 ||
            responseStatus === 502 ||
            responseStatus === 503 ||
            responseStatus === 504);
        if (!transientStatusFailure) {
          throw error;
        }
      }
      await new Promise<void>((resolve) => setTimeout(resolve, 2_000));
    }
    throw new Error(
      "Reference generation is still not complete after one hour of recovery polling.",
    );
  } finally {
    options?.onRecoveryStateChange?.(false);
  }
}
