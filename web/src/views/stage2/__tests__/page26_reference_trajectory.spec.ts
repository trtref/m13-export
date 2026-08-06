// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Page 2.9 — catalog reference trajectory generation UI.
//
// Proves the Raj reference trajectory is surfaced in the mission trajectory
// page as a JSON catalog artifact, not as a raw legacy .dat workflow.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import Page26Trajectory from "@/views/stage2/Page26Trajectory.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useRocketStore } from "@/stores/useRocketStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { buildDefaultAerodynamics } from "@/types/vehicle";
import { freshLaunchModeSpec } from "@/types/simulationScenario";
import {
  adoptReferenceTrajectory,
  fetchGeneratedReferenceTrajectory,
  fetchReferenceTrajectoryCases,
  generateReferenceTrajectory,
} from "@/api/referenceTrajectory";

vi.mock("@/api/referenceTrajectory", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/api/referenceTrajectory")>();
  return {
    ...actual,
    adoptReferenceTrajectory: vi.fn(),
    fetchGeneratedReferenceTrajectory: vi.fn(),
    fetchReferenceTrajectoryCases: vi.fn(),
    generateReferenceTrajectory: vi.fn(),
  };
});

vi.mock("@/composables/useBaseline", () => ({
  useBaseline: () => ({
    baseline: {
      value: {
        frame: null,
        stages: [],
        massProperties: null,
      },
    },
    error: { value: null },
    refresh: vi.fn(),
  }),
}));

const mockedAdoptReferenceTrajectory = vi.mocked(adoptReferenceTrajectory);
const mockedFetchGeneratedReferenceTrajectory = vi.mocked(
  fetchGeneratedReferenceTrajectory,
);
const mockedFetchReferenceTrajectoryCases = vi.mocked(
  fetchReferenceTrajectoryCases,
);
const mockedGenerateReferenceTrajectory = vi.mocked(
  generateReferenceTrajectory,
);

let wrapper: VueWrapper | null = null;

function mountPage(): VueWrapper {
  return mount(Page26Trajectory, {
    global: {
      provide: { wizardSigned: ref(false) },
      stubs: {
        WizardFooter: {
          name: "WizardFooter",
          template: '<div data-testid="footer-stub" />',
          props: ["pages", "canContinue"],
        },
      },
    },
  });
}

function acceptedGeneratedReference(generationHash: string) {
  const component = (consumer: string) => ({
    status: "available" as const,
    source: "generation.generated_reference",
    samples: 2,
    consumer,
    note: "Generated and accepted.",
  });
  const acceptance = {
    status: "accepted",
    overall_pass: true,
    display_tone: "green",
    policy: "all_limits_must_pass_no_green_on_partial_match",
    checks: [],
  };
  const attitudeParity = {
    compared_samples: 2,
    pitch_rmse_deg: 0,
    pitch_max_abs_deg: 0,
    bearing_rmse_deg: 0,
    bearing_max_abs_deg: 0,
    lateral_position_rmse_m: 0,
    lateral_velocity_rmse_m_s: 0,
  };
  return {
    schema: "jih-m13-reference-trajectory.v1",
    rocket_id: "rocket_canard_warhead_raj",
    case_id: "raj_v4_bl5t1",
    legacy_case: "BL5T1",
    source: {
      simulator: "M273N/Raj v4 legacy output",
      legacy_root_name: "simulator_rajeh_v4",
      source_files: {},
      pitch_conversion: "pitch",
      bearing_conversion: "bearing",
      position_frame: "range-altitude",
    },
    guidance_params: {
      pitch_program_mode: "tabulated",
      pitch_program_schedule_s: [0, 1],
      pitch_program_schedule_deg: [64, 63],
      pitch_program_bearing_schedule_deg: [67, 67.1],
    },
    legacy_reference: {
      position_samples: [
        { time_s: 0, legacy_x_m: 0, legacy_y_m: 0, speed_m_s: 0 },
        { time_s: 1, legacy_x_m: 100, legacy_y_m: 50, speed_m_s: 120 },
      ],
      burnout: [],
      guidance_event: [],
      zm_samples: [],
    },
    reference_package: {
      schema: "jih-m13-reference-package.v1",
      attitude_schedule: component("guidance.pitch_program"),
      lateral_reference: {
        ...component("guidance.yaw_lateral_reference"),
        samples_data: [
          {
            time_s: 0,
            lateral_position_m: 0,
            lateral_velocity_m_s: 0,
          },
          {
            time_s: 1,
            lateral_position_m: -2,
            lateral_velocity_m_s: -0.5,
          },
        ],
        k_vz: 20,
        firing_azimuth_deg: 67,
        cross_track_sign: 1,
      },
      reference_path: component("control.reference_path"),
      guidance_correction: component("guidance.correction"),
      burnout_reference: {
        ...component("control.burnout"),
        samples: 1,
        samples_data: [
          {
            time_s: 1,
            speed_m_s: 120,
            body_pitch_rad: 1.1,
          },
        ],
      },
      completeness: {
        ready_for_guidance_replay: true,
        ready_for_control_tuning_reference: true,
        available: [
          "attitude_schedule",
          "lateral_reference",
          "reference_path",
          "guidance_correction",
          "burnout_reference",
        ],
        partial: [],
        missing: [],
      },
    },
    artifact_sha256: "a".repeat(64),
    generation: {
      generation_artifact_sha256: generationHash,
      source_artifact_sha256: "c".repeat(64),
      mode: "operational_mission_generation",
      status: "mission_reference_ready",
      mission_solve_request_sha256: "b".repeat(64),
      launch_geometry_solution: {
        status: "converged",
        algorithm: "legacy_zero_table_launcher_elevation_and_aiming_solve",
        tolerance_m: 100,
        max_iterations: 100,
        requested_max_iterations: 100,
        final_launcher_elevation_deg: 65,
        final_aiming_angle_deg: 0,
        final_launch_heading_deg: 67,
        final_miss_m: 0,
        iterations: [],
      },
      base_angle_refinement: {
        status: "converged",
        algorithm: "legacy_teta0_base_angle_replay_solve",
        acceptance_radius_m: 100,
        final_miss_m: 0,
        authored_base_pitch_deg: 55,
        final_base_pitch_deg: 55,
        final_pitch_table_offset_deg: 0,
        max_iterations: 100,
        requested_max_iterations: 100,
        iterations: [],
      },
      ascent_attitude_schedule: {
        status: "generated_from_modern_physical_run",
        source: "generation",
        parity: attitudeParity,
        authoring_parity: attitudeParity,
        pitch_schedule: [{ time_s: 0 }, { time_s: 1 }],
        final_replay_schedule: [],
        lateral_reference: [],
      },
      generated_reference: {
        coordinate_frame: "launch_ned",
        position_samples: [
          { time_s: 0, horizontal_range_m: 0, altitude_m: 0, speed_m_s: 0 },
          {
            time_s: 1,
            horizontal_range_m: 100,
            altitude_m: 50,
            speed_m_s: 120,
          },
        ],
        attitude_schedule: [],
        authored_attitude_state_table: [],
        lateral_samples: [],
        burnout: {},
        guidance_event: {},
        terminal_event: {},
      },
      parity: {
        attitude_and_lateral: attitudeParity,
        position: {
          compared_samples: 2,
          legacy_samples: 2,
          generated_samples: 2,
          range_rmse_m: 0,
          range_max_abs_m: 0,
          altitude_rmse_m: 0,
          altitude_max_abs_m: 0,
          speed_rmse_m_s: 0,
          speed_max_abs_m_s: 0,
        },
        burnout: {},
        guidance_linearization: {},
        metrics: {},
        acceptance,
      },
      acceptance,
      stages: [],
      note: "accepted test reference",
    },
  } as never;
}

function currentGeneratedReference(generationHash: string) {
  const current = acceptedGeneratedReference(generationHash) as unknown as {
    generation: Record<string, any>;
  };
  const generation = current.generation;
  delete generation.base_angle_refinement;
  delete generation.ascent_attitude_schedule.parity;
  delete generation.ascent_attitude_schedule.authoring_parity;
  generation.generated_reference.guidance_tables = {
    sample_count: 132,
  };
  generation.authoring_pass_sequence = {
    algorithm: "choice3_independent_launcher_then_aim2_tables",
    passes: [
      "launcher_geometry_with_authored_laun_dat_teta0",
      "tetac_psic_zm_table_generation_with_same_teta0",
    ],
    persistent_input_teta0_deg: 55,
    source: "M273N.CPP::main1 Choice 3",
    stopped_before: "m_flag=1 / Guidance_parameter",
  };
  generation.parity = {
    metrics: {
      tetac_rmse_deg: 1.0967325265754115,
      psic_rmse_deg: 0.00886985019175874,
      zm_position_rmse_m: 13.098173865027327,
      zm_velocity_rmse_m_s: 0.290163054996408,
    },
    sample_contract: {
      expected_samples: 132,
      lengths: {
        candidate_attitude: 132,
        candidate_lateral: 132,
      },
      serialized_decimals: 3,
      time_grid_exact: true,
    },
  };
  generation.acceptance = {
    status: "failed",
    overall_pass: false,
    display_tone: "amber",
    policy: "all_limits_must_pass_no_green_on_partial_match",
    checks: [],
  };
  generation.launch_geometry_solution.final_miss_m = 96.93258085685815;
  generation.launch_geometry_solution.iterations = Array.from(
    { length: 7 },
    (_, index) => ({ index }),
  );
  generation.ascent_attitude_schedule.pitch_schedule = Array.from(
    { length: 132 },
    (_, index) => ({ time_s: index }),
  );
  return current as never;
}

function softwareSilAcceptedReference(generationHash: string) {
  const current = currentGeneratedReference(generationHash) as any;
  current.generation.mode = "operational_mission_generation";
  current.generation.guidance_reference_runtime_acceptance = {
    schema: "jih-m13-guidance-reference-runtime-acceptance.v1",
    runtimeStatus: "accepted",
    verificationScope: "software_sil",
    hardwareValidationStatus: "hil_deferred",
  };
  current.generation.acceptance = {
    status: "passed",
    overall_pass: true,
    display_tone: "green",
    policy: "software/SIL runtime evidence",
    checks: [],
    semantic_role: "guidance_reference_handoff_validity",
    qualification_status: "operational_self_validation",
    acceptance_eligible: true,
  };
  current.reference_package.completeness = {
    ready_for_guidance_replay: true,
    ready_for_control_tuning_reference: false,
    available: ["attitude_schedule", "lateral_reference"],
    partial: [],
    missing: ["reference_path", "guidance_correction", "burnout_reference"],
  };
  return current;
}

beforeEach(() => {
  setActivePinia(createPinia());
  const rocketStore = useRocketStore();
  rocketStore.propertiesById.rocket_canard_warhead_raj = {
    reference_authoring_cp_shift_m: 0.0421912179,
  } as never;
  rocketStore.propertiesById.Qabthah1 = {
    reference_authoring_cp_shift_m: 0,
  } as never;
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
  vi.clearAllMocks();
  mockedFetchReferenceTrajectoryCases.mockImplementation(
    async (rocketId: string) => {
      if (rocketId !== "rocket_canard_warhead_raj") {
        return { rocket_id: rocketId, cases: [] };
      }
      return {
        rocket_id: rocketId,
        cases: [
          {
            rocket_id: "rocket_canard_warhead_raj",
            case_id: "raj_v4_bl5t1",
            legacy_case: "BL5T1",
            artifact_sha256: "c".repeat(64),
            simulator: "M273N/Raj v4 legacy output",
          },
        ],
      };
    },
  );
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
  vi.useRealTimers();
});

describe("Page 2.9 reference trajectory generation card", () => {
  it("shows elapsed multi-pass progress instead of looking frozen", async () => {
    vi.useFakeTimers();
    useRocketStore().select("rocket_canard_warhead_raj");
    useSimulationScenarioStore().update({
      missionType: "ballistic",
      launchSite: {
        country: null,
        siteName: "Raj pad",
        lat_deg: 33,
        lon_deg: 35,
        alt_m: 0,
      },
      targetType: "stationary",
      target: {
        type: "stationary",
        lat_deg: 33.5,
        lon_deg: 35.5,
        alt_m: 0,
        facility: "",
        radius_m: 0,
        cep_m: 50,
        tot_s: null,
      },
      targetPose: {
        position_ned: [3500, 0, 0],
        velocity_ned: [0, 0, 0],
        acceleration_ned: [0, 0, 0],
        moving: false,
      },
    });

    let finishGeneration!: (
      value: Awaited<ReturnType<typeof generateReferenceTrajectory>>,
    ) => void;
    let setRecoveryState!: (recovering: boolean) => void;
    mockedGenerateReferenceTrajectory.mockImplementationOnce(
      (_rocketId, _caseId, _missionInput, options) =>
        new Promise((resolve) => {
          finishGeneration = resolve;
          setRecoveryState = options?.onRecoveryStateChange ?? (() => {});
        }),
    );

    wrapper = mountPage();
    await flushPromises();
    await wrapper
      .find('[data-testid="generate-reference-trajectory-button"]')
      .trigger("click");
    await Promise.resolve();
    await wrapper.vm.$nextTick();

    expect(
      wrapper
        .find('[data-testid="generate-reference-trajectory-button"]')
        .text(),
    ).toContain("00:00 elapsed");
    expect(
      wrapper.find('[data-testid="reference-generation-progress"]').text(),
    ).toContain("physical-path passes");

    setRecoveryState(true);
    await wrapper.vm.$nextTick();
    expect(
      wrapper.find('[data-testid="reference-generation-progress"]').text(),
    ).toContain("browser request timed out");
    expect(
      wrapper.find('[data-testid="reference-generation-progress"]').text(),
    ).toContain("saved result automatically");

    vi.advanceTimersByTime(65_000);
    await wrapper.vm.$nextTick();
    expect(
      wrapper
        .find('[data-testid="generate-reference-trajectory-button"]')
        .text(),
    ).toContain("01:05 elapsed");

    setRecoveryState(false);
    finishGeneration(acceptedGeneratedReference("f".repeat(64)));
    await flushPromises();
    expect(
      wrapper.find('[data-testid="reference-generation-progress"]').exists(),
    ).toBe(false);
    expect(
      wrapper
        .find('[data-testid="generate-reference-trajectory-button"]')
        .text(),
    ).toContain("Regenerate from scratch");
  });

  it("preserves operator generator gains across a page reload", async () => {
    const mission = useSimulationScenarioStore();
    useRocketStore().select("rocket_canard_warhead_raj");
    mockedGenerateReferenceTrajectory.mockResolvedValueOnce(
      acceptedGeneratedReference("f".repeat(64)),
    );
    mission.update({
      missionType: "ballistic",
      launchSite: {
        country: null,
        siteName: "Raj pad",
        lat_deg: 33,
        lon_deg: 35,
        alt_m: 0,
      },
      targetType: "stationary",
      target: {
        type: "stationary",
        lat_deg: 33.5,
        lon_deg: 35.5,
        alt_m: 0,
        facility: "",
        radius_m: 0,
        cep_m: 50,
        tot_s: null,
      },
      targetPose: {
        position_ned: [3500, 0, 0],
        velocity_ned: [0, 0, 0],
        acceleration_ned: [0, 0, 0],
        moving: false,
      },
    });

    wrapper = mountPage();
    await flushPromises();
    await wrapper
      .find('[data-testid="raj-launcher-far-pitch-gain-input"]')
      .setValue("16.5");
    await wrapper
      .find('[data-testid="raj-stage1-teta0-gain-input"]')
      .setValue("7.7");

    expect(mission.draft.trajectory).toMatchObject({
      referenceGeneratorSettings: expect.objectContaining({
        launcherFarPitchGain: 16.5,
        basePitchStage1Gain: 7.7,
      }),
    });

    wrapper.unmount();
    wrapper = null;
    wrapper = mountPage();
    await flushPromises();

    expect(
      (
        wrapper.find('[data-testid="raj-launcher-far-pitch-gain-input"]')
          .element as HTMLInputElement
      ).value,
    ).toBe("16.5");
    expect(
      (
        wrapper.find('[data-testid="raj-stage1-teta0-gain-input"]')
          .element as HTMLInputElement
      ).value,
    ).toBe("7.7");

    await wrapper
      .find('[data-testid="generate-reference-trajectory-button"]')
      .trigger("click");
    await flushPromises();
    expect(mockedGenerateReferenceTrajectory).toHaveBeenCalledWith(
      "rocket_canard_warhead_raj",
      "mission_generated_v1",
      expect.any(Object),
      expect.objectContaining({
        generatorSettings: expect.objectContaining({
          launcherFarPitchGain: 16.5,
          basePitchStage1Gain: 7.7,
        }),
      }),
    );
  });

  it("renders the current target→launch + Aim2 artifact without retaining a loading state", async () => {
    const generationHash = "9".repeat(64);
    const mission = useSimulationScenarioStore();
    useRocketStore().select("rocket_canard_warhead_raj");
    mission.update({
      missionType: "ballistic",
      launchSite: {
        country: null,
        siteName: "Raj pad",
        lat_deg: 33,
        lon_deg: 35,
        alt_m: 0,
      },
      targetType: "stationary",
      target: {
        type: "stationary",
        lat_deg: 33.5,
        lon_deg: 35.5,
        alt_m: 0,
        facility: "",
        radius_m: 0,
        cep_m: 50,
        tot_s: null,
      },
      targetPose: {
        position_ned: [3500, 0, 0],
        velocity_ned: [0, 0, 0],
        acceleration_ned: [0, 0, 0],
        moving: false,
      },
      launchMode: {
        ...freshLaunchModeSpec(),
        mode: "ground",
        launcher_type: "rail",
        launcher_config: {
          rail_length_m: 5,
          rail_effective_length_m: 5,
          rail_friction_coefficient: 0.1,
        },
      },
      trajectory: {
        referenceTrajectoryCaseId: "raj_v4_bl5t1",
        referenceTrajectoryHash: "a".repeat(64),
        referenceTrajectoryLegacyCase: "BL5T1",
        referenceTrajectoryCandidateHash: generationHash,
      },
    });
    mockedFetchGeneratedReferenceTrajectory.mockResolvedValueOnce(
      currentGeneratedReference(generationHash),
    );

    wrapper = mountPage();
    await flushPromises();
    await wrapper.vm.$nextTick();

    const card = wrapper.find(
      '[data-testid="catalog-reference-trajectory-card"]',
    );
    expect(card.text()).not.toContain("Loading reference cases");
    expect(card.text()).not.toContain("Generating reference");
    const schedule = wrapper.find('[data-testid="ascent-attitude-schedule"]');
    expect(schedule.text()).toContain("132");
    expect(schedule.text()).toContain("Lateral knots");
    const generatedPath = wrapper.find(
      '[data-testid="generated-reference-path"]',
    );
    expect(generatedPath.text()).toContain("96.933");
    const generatedValues = wrapper.find(
      '[data-testid="mission-guidance-reference-viewer"]',
    );
    expect(generatedValues.exists()).toBe(true);
    expect(generatedValues.findAll("[data-mission-attitude-row]")).toHaveLength(
      2,
    );
    expect(generatedValues.findAll("[data-mission-lateral-row]")).toHaveLength(
      2,
    );
  });

  it("shows the Raj JSON reference card and persists the selected artifact identity", async () => {
    useRocketStore().select("rocket_canard_warhead_raj");
    const vehicle = useVehicleStore();
    vehicle.draft.aerodynamics = buildDefaultAerodynamics();
    vehicle.draft.aerodynamics.enableHighMachCorrections = false;
    useSimulationScenarioStore().update({
      missionType: "ballistic",
      launchSite: {
        country: null,
        siteName: "Raj pad",
        lat_deg: 33,
        lon_deg: 35,
        alt_m: 0,
      },
      targetType: "stationary",
      target: {
        type: "stationary",
        lat_deg: 33.5,
        lon_deg: 35.5,
        alt_m: 0,
        facility: "",
        radius_m: 0,
        cep_m: 50,
        tot_s: null,
      },
      targetPose: {
        position_ned: [3500, 0, 0],
        velocity_ned: [0, 0, 0],
        acceleration_ned: [0, 0, 0],
        moving: false,
      },
    });
    mockedGenerateReferenceTrajectory.mockResolvedValueOnce({
      schema: "jih-m13-reference-trajectory.v1",
      rocket_id: "rocket_canard_warhead_raj",
      case_id: "raj_v4_bl5t1",
      legacy_case: "BL5T1",
      source: {
        simulator: "M273N/Raj v4 legacy output",
        legacy_root_name: "simulator_rajeh_v4",
        source_files: {},
        pitch_conversion:
          "modern_pitch_deg_above_horizon = reference_inputs.engagement.teta0_deg + tetac_deg",
        bearing_conversion: "modern_bearing_deg = psic_deg",
        position_frame: "legacy_position_dat_columns_time_x_y_speed",
      },
      guidance_params: {
        pitch_program_mode: "tabulated",
        pitch_program_schedule_s: [1.09, 1.69],
        pitch_program_schedule_deg: [64.082662, 61.618662],
        pitch_program_bearing_schedule_deg: [0.209, 0.206],
      },
      legacy_reference: {
        position_samples: [
          {
            time_s: 30.03,
            legacy_x_m: 24787.552,
            legacy_y_m: 26081.572,
            speed_m_s: 2200.307,
          },
          {
            time_s: 64.99,
            legacy_x_m: 79120.35,
            legacy_y_m: 73649.478,
            speed_m_s: 1954.521,
          },
        ],
        burnout: [],
        guidance_event: [],
        zm_samples: [],
      },
      reference_package: {
        schema: "jih-m13-reference-package.v1",
        attitude_schedule: {
          status: "available",
          source: "legacy_reference.attitude_schedule",
          samples: 132,
          consumer: "guidance.pitch_program",
          note: "Pitch and bearing command table.",
        },
        lateral_reference: {
          status: "available",
          source: "legacy_reference.zm_samples",
          samples: 132,
          consumer: "guidance.yaw_lateral_reference",
          note: "Legacy zm.dat projection.",
        },
        reference_path: {
          status: "available",
          source: "legacy_reference.position_samples",
          samples: 438,
          consumer: "guidance.gamma_correction_and_control_design_reference",
          note: "Reference range/altitude/speed path.",
        },
        guidance_correction: {
          status: "available",
          source: "legacy_reference.guidance_event",
          samples: 1,
          consumer: "guidance.Gama_correction",
          note: "Legacy guidance.dat coefficients.",
        },
        burnout_reference: {
          status: "available",
          source: "legacy_reference.burnout",
          samples: 1,
          consumer: "guidance.velocity_correction_trigger",
          note: "Legacy BurnOutVelocity.dat reference.",
        },
        completeness: {
          ready_for_guidance_replay: false,
          ready_for_control_tuning_reference: false,
          available: [
            "attitude_schedule",
            "lateral_reference",
            "reference_path",
            "guidance_correction",
            "burnout_reference",
          ],
          partial: [],
          missing: [],
        },
      },
      artifact_sha256: "a".repeat(64),
      generation: {
        generation_artifact_sha256: "f".repeat(64),
        source_artifact_sha256: "c".repeat(64),
        mode: "mission_page_reference_trajectory_generation",
        status: "generated_but_parity_limits_failed",
        mission_solve_request_sha256: "b".repeat(64),
        note: "modern reference workflow",
        modern_run: {
          status: "generated_from_modern_run_history",
          history_samples: 2,
          final_time_s: 65,
          max_altitude_m: 1000,
        },
        launch_geometry_solution: {
          status: "not_converged",
          algorithm: "legacy_zero_table_launcher_elevation_and_aiming_solve",
          tolerance_m: 100,
          max_iterations: 100,
          requested_max_iterations: 100,
          final_launcher_elevation_deg: 66.789558,
          final_aiming_angle_deg: 0.212743,
          final_launch_heading_deg: 12.25,
          final_miss_m: 1234.5,
          iterations: [
            {
              index: 0,
              launcher_elevation_deg: 65,
              aiming_angle_deg: 0,
              launch_heading_deg: 10,
              miss_m: 2000,
              downrange_error_m: 1000,
              crossrange_error_m: 500,
            },
            {
              index: 1,
              launcher_elevation_deg: 66.789558,
              aiming_angle_deg: 0.212743,
              launch_heading_deg: 11,
              miss_m: 1234.5,
              downrange_error_m: 700,
              crossrange_error_m: 300,
            },
          ],
        },
        base_angle_refinement: {
          status: "not_converged",
          algorithm: "legacy_teta0_base_angle_replay_solve",
          acceptance_radius_m: 100,
          final_miss_m: 1234.5,
          authored_base_pitch_deg: 64.550662,
          final_base_pitch_deg: 64.2,
          final_pitch_table_offset_deg: -0.350662,
          max_iterations: 100,
          requested_max_iterations: 100,
          iterations: [
            {
              index: 0,
              base_pitch_deg: 55,
              pitch_table_offset_deg: -9.550662,
              miss_m: 2000,
              downrange_error_m: 1000,
              crossrange_error_m: 500,
            },
            {
              index: 1,
              base_pitch_deg: 64.2,
              pitch_table_offset_deg: -0.350662,
              miss_m: 1234.5,
              downrange_error_m: 700,
              crossrange_error_m: 300,
            },
          ],
        },
        ascent_attitude_schedule: {
          status: "generated_from_modern_physical_run",
          source: "ported_y19_psim_rmf_vmf_equations",
          parity: {
            compared_samples: 132,
            pitch_rmse_deg: 0.2,
            pitch_max_abs_deg: 0.4,
            bearing_rmse_deg: 0.1,
            bearing_max_abs_deg: 0.2,
            lateral_position_rmse_m: 25,
            lateral_velocity_rmse_m_s: 2,
          },
          authoring_parity: {
            compared_samples: 132,
            pitch_rmse_deg: 0.15,
            pitch_max_abs_deg: 0.3,
            bearing_rmse_deg: 0.08,
            bearing_max_abs_deg: 0.15,
            lateral_position_rmse_m: 20,
            lateral_velocity_rmse_m_s: 1,
          },
          pitch_schedule: [
            {
              time_s: 1.09,
              legacy_pitch_state_deg: -0.468,
              pitch_command_deg: 64.082662,
              bearing_command_deg: 67.081166,
            },
          ],
          final_replay_schedule: [],
          lateral_reference: [],
        },
        generated_reference: {
          coordinate_frame: "wgs84_ecef_with_launch_ned_telemetry",
          position_samples: [
            {
              time_s: 30.03,
              horizontal_range_m: 2.2,
              altitude_m: 3,
              speed_m_s: 4,
            },
            {
              time_s: 64.99,
              horizontal_range_m: 7.8,
              altitude_m: 7,
              speed_m_s: 8,
            },
          ],
          attitude_schedule: [],
          authored_attitude_state_table: [],
          lateral_samples: [],
          burnout: {},
          guidance_event: {},
          terminal_event: {},
        },
        parity: {
          attitude_and_lateral: {
            compared_samples: 132,
            pitch_rmse_deg: 0.2,
            pitch_max_abs_deg: 0.4,
            bearing_rmse_deg: 0.1,
            bearing_max_abs_deg: 0.2,
            lateral_position_rmse_m: 25,
            lateral_velocity_rmse_m_s: 2,
          },
          position: {
            compared_samples: 2,
            legacy_samples: 438,
            generated_samples: 2,
            range_rmse_m: 12.3,
            range_max_abs_m: 20,
            altitude_rmse_m: 45.6,
            altitude_max_abs_m: 70,
            speed_rmse_m_s: 1.2,
            speed_max_abs_m_s: 2.3,
          },
          burnout: {},
          guidance_linearization: {},
          metrics: { impact_m: 1234.5, pitch_rmse_deg: 0.2 },
          acceptance: {
            status: "failed",
            overall_pass: false,
            display_tone: "amber",
            policy: "all_limits_must_pass_no_green_on_partial_match",
            checks: [
              {
                metric: "impact_m",
                value: 1234.5,
                limit: 100,
                evaluation_status: "evaluated",
                passed: false,
              },
              {
                metric: "pitch_rmse_deg",
                value: 0.2,
                limit: 0.25,
                evaluation_status: "evaluated",
                passed: true,
              },
              {
                metric: "path_range_rmse_m",
                value: 12.3,
                limit: 100,
                evaluation_status: "evaluated",
                passed: true,
              },
            ],
          },
        },
        acceptance: {
          status: "failed",
          overall_pass: false,
          display_tone: "amber",
          policy: "all_limits_must_pass_no_green_on_partial_match",
          checks: [
            {
              metric: "terminal_miss_m",
              value: 1234.5,
              limit: 100,
              evaluation_status: "evaluated",
              passed: false,
            },
            {
              metric: "path_shape_errors",
              value: 0,
              limit: 0,
              evaluation_status: "evaluated",
              passed: true,
            },
          ],
        },
        stages: [
          {
            id: "launcher_geometry_solution",
            title: "Launcher geometry solution",
            outputs: ["generation.launch_geometry_solution.final_miss_m"],
            modern_status: "not_converged",
          },
          {
            id: "ascent_attitude_schedule_synthesis",
            title: "Ascent attitude schedule synthesis",
            outputs: ["guidance_params.pitch_program_schedule_s"],
            modern_status: "generated_from_modern_physical_run",
          },
          {
            id: "physical_path_projection",
            title: "Physical path projection",
            outputs: ["generation.generated_reference.position_samples"],
            modern_status: "not_converged",
          },
        ],
      },
    });

    wrapper = mountPage();
    await flushPromises();
    await wrapper.vm.$nextTick();

    const card = wrapper.find(
      '[data-testid="catalog-reference-trajectory-card"]',
    );
    expect(card.exists()).toBe(true);
    expect(card.text()).toContain("Generated decision artifact");
    expect(card.text()).toContain("Generate reference from scratch");
    expect(card.text()).toContain("exact immutable package");
    expect(card.text()).toContain("never loaded from the vehicle catalog");
    expect(
      (
        wrapper.find('[data-testid="raj-launcher-initial-elevation-input"]')
          .element as HTMLInputElement
      ).value,
    ).toBe("65");
    expect(
      (
        wrapper.find('[data-testid="raj-base-pitch-initial-input"]')
          .element as HTMLInputElement
      ).value,
    ).toBe("55");
    await wrapper
      .find('[data-testid="raj-launcher-initial-elevation-input"]')
      .setValue("66.5");
    await wrapper
      .find('[data-testid="raj-launcher-far-pitch-gain-input"]')
      .setValue("17.25");
    await wrapper
      .find('[data-testid="raj-refinement-tolerance-input"]')
      .setValue("75");
    await wrapper
      .find('[data-testid="raj-max-iterations-input"]')
      .setValue("84");
    expect(
      wrapper.find('[data-testid="raj-generator-settings-source"]').text(),
    ).toContain("operator edited");
    const authoringCpShift = wrapper.find(
      '[data-testid="reference-authoring-cp-shift-input"]',
    );
    expect((authoringCpShift.element as HTMLInputElement).value).toBe(
      "0.0421912179",
    );
    await authoringCpShift.setValue("0.125");

    await wrapper
      .find('[data-testid="generate-reference-trajectory-button"]')
      .trigger("click");
    await Promise.resolve();
    await wrapper.vm.$nextTick();

    expect(mockedGenerateReferenceTrajectory).toHaveBeenCalledWith(
      "rocket_canard_warhead_raj",
      "mission_generated_v1",
      expect.objectContaining({
        rocket_model_id: "rocket_canard_warhead_raj",
        mission_type: "ballistic",
        target_pose: expect.objectContaining({
          position_ned: [3500, 0, 0],
        }),
        reference_authoring: {
          cp_shift_m: 0.125,
        },
      }),
      expect.objectContaining({
        refinementToleranceM: 75,
        refinementMaxIterations: 84,
        generatorSettings: expect.objectContaining({
          algorithmId: "raj_choice3_v4",
          launcherInitialElevationDeg: 66.5,
          launcherInitialAimingDeg: 0,
          launcherFarPitchGain: 17.25,
          launcherFarAimingGain: 20,
          basePitchInitialDeg: 55,
          basePitchStage1Gain: 7,
        }),
        enableHighMachCorrections: false,
      }),
    );
    expect(useSimulationScenarioStore().draft.trajectory).toMatchObject({
      referenceTrajectoryCaseId: "raj_v4_bl5t1",
      referenceTrajectoryHash: "a".repeat(64),
      referenceTrajectoryLegacyCase: "BL5T1",
      referenceTrajectoryCandidateHash: "f".repeat(64),
    });
    expect(
      (useSimulationScenarioStore().draft.trajectory as Record<string, unknown>)
        .activeGncReferenceHash,
    ).toBeUndefined();
    const adoptionButton = wrapper.find(
      '[data-testid="adopt-reference-for-gnc-button"]',
    );
    expect(adoptionButton.attributes("disabled")).toBeDefined();
    expect(
      wrapper.find('[data-testid="reference-adoption-blocked"]').exists(),
    ).toBe(true);
    const stages = wrapper.find('[data-testid="reference-generation-stages"]');
    expect(stages.exists()).toBe(true);
    expect(stages.text()).toContain("Launcher geometry solution");
    expect(stages.text()).toContain("Ascent attitude schedule synthesis");
    expect(stages.text()).toContain("Physical path projection");
    expect(stages.text()).not.toContain("f_flag");
    expect(stages.text()).not.toContain("m_flag");
    const acceptance = wrapper.find(
      '[data-testid="reference-generation-acceptance"]',
    );
    expect(acceptance.exists()).toBe(true);
    expect(acceptance.text()).toContain("Mission reference invalid");
    expect(acceptance.text()).toContain("1234.5");
    expect(acceptance.text()).toContain("100.0");
    const badge = wrapper.find('[data-testid="reference-acceptance-badge"]');
    expect(badge.text()).toContain("generation not valid");
    expect(badge.classes()).toContain("text-warning");
    expect(badge.classes()).not.toContain("text-success");
    const refinement = wrapper.find('[data-testid="launch-geometry-solution"]');
    expect(refinement.exists()).toBe(true);
    expect(refinement.text()).toContain("Launcher geometry");
    expect(refinement.text()).toContain("1234.5");
    expect(refinement.text()).toContain("legacy_zero_table");
    const schedule = wrapper.find('[data-testid="ascent-attitude-schedule"]');
    expect(schedule.exists()).toBe(true);
    expect(schedule.text()).toContain("Attitude tables");
    expect(schedule.text()).toContain("Lateral knots");
    const generatedPath = wrapper.find(
      '[data-testid="generated-reference-path"]',
    );
    expect(generatedPath.text()).toContain("Reference path");
    const plot = wrapper.find('[data-testid="reference-path-plot"]');
    expect(plot.exists()).toBe(true);
    // Rule #114: the path profile is the primary shape-adequate decision view,
    // not the former h-28 thumbnail beside the action buttons.
    expect(plot.classes()).toContain("h-64");
    expect(plot.classes()).toContain("w-full");
    expect(card.find("figure").text()).toContain(
      "Generated mission trajectory",
    );
    expect(
      wrapper.find('[data-testid="reference-path-legacy-line"]').exists(),
    ).toBe(false);
    expect(
      plot.find('[data-testid="reference-path-generated-line"]').exists(),
    ).toBe(true);
    const referencePackage = wrapper.find(
      '[data-testid="reference-package-completeness"]',
    );
    expect(referencePackage.exists()).toBe(true);
    expect(referencePackage.text()).toContain("Reference package completeness");
    expect(referencePackage.text()).toContain("Guidance replay");
    expect(referencePackage.text()).toContain("Control tuning reference");
    expect(referencePackage.text()).toContain("Guidance correction");
    expect(referencePackage.text()).toContain("available");
    expect(referencePackage.text()).toContain("438");
    expect(referencePackage.findAll("article")).toHaveLength(5);
  });

  it("adopts an accepted candidate explicitly and persists a distinct active hash", async () => {
    const generationHash = "f".repeat(64);
    const mission = useSimulationScenarioStore();
    useRocketStore().select("rocket_canard_warhead_raj");
    mission.update({
      missionType: "ballistic",
      launchSite: {
        country: null,
        siteName: "Raj pad",
        lat_deg: 33,
        lon_deg: 35,
        alt_m: 0,
      },
      targetType: "stationary",
      target: {
        type: "stationary",
        lat_deg: 33.5,
        lon_deg: 35.5,
        alt_m: 0,
        facility: "",
        radius_m: 0,
        cep_m: 50,
        tot_s: null,
      },
      targetPose: {
        position_ned: [3500, 0, 0],
        velocity_ned: [0, 0, 0],
        acceleration_ned: [0, 0, 0],
        moving: false,
      },
      launchMode: {
        ...freshLaunchModeSpec(),
        mode: "ground",
        launcher_type: "rail",
        launcher_config: {
          rail_length_m: 5,
          rail_effective_length_m: 5,
          rail_friction_coefficient: 0.1,
        },
      },
      trajectory: {
        referenceTrajectoryCaseId: "raj_v4_bl5t1",
        referenceTrajectoryHash: "a".repeat(64),
        referenceTrajectoryLegacyCase: "BL5T1",
        referenceTrajectoryCandidateHash: generationHash,
      },
    });
    mission.serverId = "mission-raj";
    mission.serverVersion = 7;
    vi.spyOn(mission, "ensureCreated").mockResolvedValue();
    vi.spyOn(mission, "flush").mockResolvedValue(true);
    mockedFetchGeneratedReferenceTrajectory.mockResolvedValueOnce(
      acceptedGeneratedReference(generationHash),
    );
    mockedAdoptReferenceTrajectory.mockResolvedValueOnce({
      schema: "jih-m13-reference-trajectory-adoption.v1",
      mission_id: "mission-raj",
      mission_version: 7,
      rocket_id: "rocket_canard_warhead_raj",
      case_id: "raj_v4_bl5t1",
      generation_sha256: generationHash,
      source_artifact_sha256: "c".repeat(64),
      mission_solve_request_sha256: "b".repeat(64),
      runtime_acceptance: {
        schema: "jih-m13-guidance-reference-runtime-acceptance.v1",
        runtimeStatus: "accepted",
        verificationScope: "software_sil",
        hardwareValidationStatus: "hil_deferred",
      },
      ready_for_guidance_replay: true,
      ready_for_control_tuning_reference: true,
      available_components: [
        "attitude_schedule",
        "lateral_reference",
        "reference_path",
        "guidance_correction",
        "burnout_reference",
      ],
    });

    wrapper = mountPage();
    await flushPromises();

    const button = wrapper.find(
      '[data-testid="adopt-reference-for-gnc-button"]',
    );
    expect(button.attributes("disabled")).toBeUndefined();
    await button.trigger("click");
    await flushPromises();

    expect(mockedAdoptReferenceTrajectory).toHaveBeenCalledWith(
      "mission-raj",
      7,
      "rocket_canard_warhead_raj",
      generationHash,
      expect.objectContaining({
        rocket_model_id: "rocket_canard_warhead_raj",
        mission_type: "ballistic",
        target_pose: expect.objectContaining({
          position_ned: [3500, 0, 0],
        }),
        launch_mode: expect.objectContaining({
          launcher_type: "rail",
          launcher_config: expect.objectContaining({
            rail_length_m: 5,
            rail_effective_length_m: 5,
            rail_friction_coefficient: 0.1,
          }),
        }),
      }),
    );
    expect(mission.draft.trajectory).toMatchObject({
      referenceTrajectoryCandidateHash: generationHash,
      activeGncReferenceHash: generationHash,
      activeGncReferenceCaseId: "raj_v4_bl5t1",
      activeGncReferenceMissionSha256: "b".repeat(64),
      activeGncReferenceRuntimeAcceptance: {
        runtimeStatus: "accepted",
        verificationScope: "software_sil",
        hardwareValidationStatus: "hil_deferred",
      },
    });
    expect(
      wrapper.find('[data-testid="reference-adoption-active"]').exists(),
    ).toBe(true);
  });

  it("labels a sealed Raj candidate as software/SIL accepted with HIL deferred", async () => {
    const generationHash = "7".repeat(64);
    useRocketStore().select("rocket_canard_warhead_raj");
    useSimulationScenarioStore().update({
      trajectory: {
        referenceTrajectoryCaseId: "raj_v4_bl5t1",
        referenceTrajectoryHash: "a".repeat(64),
        referenceTrajectoryLegacyCase: "BL5T1",
        referenceTrajectoryCandidateHash: generationHash,
      },
    });
    mockedFetchGeneratedReferenceTrajectory.mockResolvedValueOnce(
      softwareSilAcceptedReference(generationHash),
    );

    wrapper = mountPage();
    await flushPromises();

    expect(
      wrapper.find('[data-testid="reference-acceptance-badge"]').text(),
    ).toContain("software/SIL accepted · HIL deferred");
    expect(
      wrapper
        .find('[data-testid="adopt-reference-for-gnc-button"]')
        .attributes("disabled"),
    ).toBeUndefined();
    expect(
      wrapper.find('[data-testid="reference-adoption-blocked"]').exists(),
    ).toBe(false);
    expect(
      wrapper.find('[data-testid="reference-generation-acceptance"]').text(),
    ).toContain("Software/SIL runtime accepted");
  });

  it("keeps Raj Choice-3 adoptable when only terminal miss is diagnostic", async () => {
    const generationHash = "6".repeat(64);
    useRocketStore().select("rocket_canard_warhead_raj");
    useSimulationScenarioStore().update({
      trajectory: {
        referenceTrajectoryCaseId: "raj_v4_bl5t1",
        referenceTrajectoryHash: "a".repeat(64),
        referenceTrajectoryLegacyCase: "not_applicable",
        referenceTrajectoryCandidateHash: generationHash,
      },
    });
    const candidate = softwareSilAcceptedReference(generationHash) as any;
    candidate.generation.status = "mission_reference_ready_with_diagnostics";
    candidate.generation.acceptance.diagnostic_overall_pass = false;
    candidate.generation.acceptance.display_tone = "amber";
    candidate.generation.acceptance.checks = [
      {
        metric: "terminal_miss_m",
        value: 550.5287099462502,
        limit: 100,
        evaluation_status: "evaluated",
        passed: false,
        gate_role: "diagnostic",
      },
      {
        metric: "terminal_nonfinite_values",
        value: 0,
        limit: 0,
        evaluation_status: "evaluated",
        passed: true,
        gate_role: "blocking",
      },
    ];
    mockedFetchGeneratedReferenceTrajectory.mockResolvedValueOnce(candidate);

    wrapper = mountPage();
    await flushPromises();

    const badge = wrapper.find('[data-testid="reference-acceptance-badge"]');
    expect(badge.text()).toContain("GNC-ready · open-plant miss is diagnostic");
    expect(badge.classes()).toContain("text-warning");
    expect(
      wrapper
        .find('[data-testid="adopt-reference-for-gnc-button"]')
        .attributes("disabled"),
    ).toBeUndefined();
    expect(
      wrapper.find('[data-testid="reference-adoption-blocked"]').exists(),
    ).toBe(false);
    const evidence = wrapper.find(
      '[data-testid="reference-generation-acceptance"]',
    );
    expect(evidence.text()).toContain(
      "GNC handoff ready · terminal miss remains diagnostic",
    );
    expect(
      wrapper.find('[data-testid="reference-check-terminal_miss_m"]').text(),
    ).toContain("DIAGNOSTIC");
  });

  it("generates a saved JSON reference case from authored mission inputs", async () => {
    useRocketStore().select("Qabthah1");
    useSimulationScenarioStore().update({
      missionType: "ballistic",
      launchSite: {
        country: null,
        siteName: "Qabthah pad",
        lat_deg: 33,
        lon_deg: 35,
        alt_m: 0,
      },
      targetType: "stationary",
      target: {
        type: "stationary",
        lat_deg: 33.1,
        lon_deg: 35.1,
        alt_m: 0,
        facility: "",
        radius_m: 0,
        cep_m: 50,
        tot_s: null,
      },
      trajectory: {},
    });
    mockedGenerateReferenceTrajectory.mockResolvedValueOnce({
      schema: "jih-m13-reference-trajectory.v1",
      rocket_id: "Qabthah1",
      case_id: "mission_generated_min_energy_abc123",
      legacy_case: "modern_mission_page_generated",
      source: {
        simulator: "JIHAD modern mission trajectory generator",
        legacy_root_name: "modern_generated_from_page_2_6",
        source_files: {},
        pitch_conversion:
          "modern pitch is stored directly as degrees above horizon",
        bearing_conversion:
          "modern azimuth is stored directly as degrees clockwise from north",
        position_frame:
          "modern run history projected to legacy x=horizontal_range/y=altitude",
      },
      guidance_params: {
        pitch_program_mode: "tabulated",
        pitch_program_schedule_s: [0, 30],
        pitch_program_schedule_deg: [63.025, 63.025],
        pitch_program_bearing_schedule_deg: [11.459, 11.459],
      },
      legacy_reference: {
        position_samples: [
          { time_s: 0, legacy_x_m: 0, legacy_y_m: 0, speed_m_s: 0 },
          { time_s: 30, legacy_x_m: 3500, legacy_y_m: 0, speed_m_s: 180 },
        ],
        burnout: [],
        guidance_event: [],
        zm_samples: [],
      },
      reference_package: {
        schema: "jih-m13-reference-package.v1",
        attitude_schedule: {
          status: "available",
          source: "legacy_reference.attitude_schedule",
          samples: 2,
          consumer: "guidance.pitch_program",
          note: "Generated modern pitch table.",
        },
        lateral_reference: {
          status: "available",
          source: "legacy_reference.zm_samples",
          samples: 2,
          consumer: "guidance.yaw_lateral_reference",
          note: "Generated modern lateral projection.",
        },
        reference_path: {
          status: "available",
          source: "legacy_reference.position_samples",
          samples: 2,
          consumer: "guidance.gamma_correction_and_control_design_reference",
          note: "Generated modern path projection.",
        },
        guidance_correction: {
          status: "not_generated_yet",
          source: "legacy_reference.guidance_event",
          samples: 0,
          consumer: "guidance.Gama_correction",
          note: "Modern guidance coefficient generation is not ported yet.",
        },
        burnout_reference: {
          status: "not_generated_yet",
          source: "legacy_reference.burnout",
          samples: 0,
          consumer: "guidance.velocity_correction_trigger",
          note: "Modern burnout reference generation is not ported yet.",
        },
        completeness: {
          ready_for_guidance_replay: true,
          ready_for_control_tuning_reference: false,
          available: [
            "attitude_schedule",
            "lateral_reference",
            "reference_path",
          ],
          partial: [],
          missing: ["guidance_correction", "burnout_reference"],
        },
      },
      artifact_sha256: "d".repeat(64),
      generation: null,
    });

    wrapper = mountPage();
    await flushPromises();
    await wrapper.vm.$nextTick();

    const card = wrapper.find(
      '[data-testid="catalog-reference-trajectory-card"]',
    );
    expect(card.exists()).toBe(true);
    expect(card.text()).toContain("Generate reference from scratch");

    await wrapper
      .find('[data-testid="generate-reference-trajectory-button"]')
      .trigger("click");
    await Promise.resolve();
    await wrapper.vm.$nextTick();

    expect(mockedGenerateReferenceTrajectory).toHaveBeenCalledWith(
      "Qabthah1",
      "mission_generated_v1",
      expect.objectContaining({
        rocket_model_id: "Qabthah1",
        mission_type: "ballistic",
        reference_authoring: {
          cp_shift_m: 0,
        },
      }),
      expect.objectContaining({
        refinementToleranceM: 100,
        refinementMaxIterations: 100,
      }),
    );
    expect(useSimulationScenarioStore().draft.trajectory).toMatchObject({
      referenceTrajectoryCaseId: "mission_generated_min_energy_abc123",
      referenceTrajectoryHash: "d".repeat(64),
      referenceTrajectoryLegacyCase: "modern_mission_page_generated",
    });
  });
});
