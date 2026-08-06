// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import type { ReferenceTrajectory } from "@/api/referenceTrajectory";
import MissionGuidanceReferenceViewer from "../MissionGuidanceReferenceViewer.vue";

function referenceFixture(): ReferenceTrajectory {
  const component = {
    status: "available" as const,
    source: "generation.generated_reference",
    samples: 3,
    consumer: "fused_reserve",
    note: "fixture",
  };
  return {
    schema: "jih-m13-reference-trajectory.v1",
    rocket_id: "rocket_canard_warhead_raj",
    case_id: "mission_generated_v1",
    legacy_case: "modern",
    source: {
      simulator: "modern",
      legacy_root_name: "modern",
      source_files: {},
      pitch_conversion: "direct",
      bearing_conversion: "direct",
      position_frame: "launch_ned",
    },
    reference_inputs: {
      source_file: "mission",
      note: "fixture",
      launch: { altitude_m: 0, latitude_deg: 0, longitude_deg: 0 },
      target: { altitude_m: 0, latitude_deg: 1, longitude_deg: 1 },
      engagement: {
        range_m: 1000,
        firing_azimuth_deg: 67.25,
        aiming_azimuth_deg: 0,
        launcher_elevation_deg: 65,
        teta0_deg: 64.5,
        target_position_ned_m: [1000, 0, 0],
      },
    },
    guidance_params: {
      pitch_program_mode: "tabulated",
      pitch_program_schedule_s: [1, 2, 3],
      pitch_program_schedule_deg: [64, 62, 59],
      pitch_program_bearing_schedule_deg: [67.25, 67.4, 67.7],
    },
    legacy_reference: {
      position_samples: [],
      burnout: [],
      guidance_event: [],
      zm_samples: [],
    },
    reference_package: {
      schema: "jih-m13-reference-package.v1",
      attitude_schedule: {
        ...component,
        pre_table_pitch_hold_deg: 64.5,
        pre_table_bearing_hold_deg: 67.25,
        pre_table_hold_source: "mission.reference_inputs.engagement",
      },
      lateral_reference: {
        ...component,
        samples_data: [
          {
            time_s: 1,
            lateral_position_m: 0,
            lateral_velocity_m_s: 0,
          },
          {
            time_s: 2,
            lateral_position_m: -0.5,
            lateral_velocity_m_s: -1,
          },
          {
            time_s: 3,
            lateral_position_m: -2,
            lateral_velocity_m_s: -2.5,
          },
        ],
        k_vz: 20,
        firing_azimuth_deg: 67.25,
        cross_track_sign: 1,
      },
      reference_path: component,
      guidance_correction: component,
      burnout_reference: {
        ...component,
        samples: 1,
        samples_data: [
          {
            time_s: 23.6,
            speed_m_s: 2316.754036,
            body_pitch_rad: 0.8,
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
    artifact_sha256: "b".repeat(64),
    generation: {
      generation_artifact_sha256: "a".repeat(64),
    },
  } as unknown as ReferenceTrajectory;
}

describe("MissionGuidanceReferenceViewer", () => {
  it("renders the exact attitude and lateral rows with shape-adequate plots", () => {
    const wrapper = mount(MissionGuidanceReferenceViewer, {
      props: { reference: referenceFixture(), activeInGnc: true },
    });

    expect(wrapper.findAll("[data-mission-attitude-row]")).toHaveLength(3);
    expect(wrapper.findAll("[data-mission-lateral-row]")).toHaveLength(3);
    expect(
      wrapper
        .find('[data-testid="mission-attitude-pitch-line"]')
        .attributes("points"),
    ).not.toBe("");
    expect(
      wrapper
        .find('[data-testid="mission-lateral-position-line"]')
        .attributes("points"),
    ).not.toBe("");
    expect(
      wrapper
        .find('[data-testid="mission-lateral-velocity-line"]')
        .attributes("points"),
    ).not.toBe("");
  });

  it("keeps the generation identity beside the active-in-GNC state", () => {
    const wrapper = mount(MissionGuidanceReferenceViewer, {
      props: { reference: referenceFixture(), activeInGnc: true },
    });

    expect(
      wrapper.find('[data-testid="mission-guidance-reference-state"]').text(),
    ).toContain("active in GNC");
    expect(
      wrapper.find('[data-testid="mission-guidance-reference-hash"]').text(),
    ).toBe("a".repeat(12));
  });

  it("labels a generated but unadopted package as a candidate", () => {
    const wrapper = mount(MissionGuidanceReferenceViewer, {
      props: { reference: referenceFixture(), activeInGnc: false },
    });

    expect(
      wrapper.find('[data-testid="mission-guidance-reference-state"]').text(),
    ).toContain("generated candidate");
  });

  it("shows the mission-owned pre-table holds and burnout reference", () => {
    const wrapper = mount(MissionGuidanceReferenceViewer, {
      props: { reference: referenceFixture(), activeInGnc: true },
    });
    const datums = wrapper.find(
      '[data-testid="mission-guidance-reference-datums"]',
    );

    expect(datums.text()).toContain("64.5°");
    expect(datums.text()).toContain("67.25°");
    expect(datums.text()).toContain("2,316.754 m/s");
  });

  it("fails loud instead of truncating misaligned lateral schedule bytes", () => {
    const reference = referenceFixture();
    reference.reference_package!.lateral_reference.samples_data![2]!.time_s = 3.1;
    const wrapper = mount(MissionGuidanceReferenceViewer, {
      props: { reference, activeInGnc: false },
    });

    expect(
      wrapper.find('[data-testid="mission-guidance-reference-error"]').text(),
    ).toContain("lateral arrays do not align");
    expect(
      wrapper.find('[data-testid="mission-attitude-reference-chart"]').exists(),
    ).toBe(false);
    expect(wrapper.findAll("[data-mission-lateral-row]")).toHaveLength(0);
  });
});
