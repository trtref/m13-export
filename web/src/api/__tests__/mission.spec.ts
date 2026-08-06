/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * Vitest tests for the canonical `SimulationScenarioDraft` →
 * `ReferenceMissionInput` projection.
 */
import { describe, expect, it } from "vitest";

import { missionDraftToReferenceInput } from "../mission";
import type {
  SimulationScenarioDraft,
  StationaryTargetSpec,
  MovingTargetSpec,
  AreaTargetSpec,
  NoneTargetSpec,
} from "@/types/simulationScenario";

// ---------------------------------------------------------------------------
// SimulationScenarioDraft → ReferenceMissionInput converter
// ---------------------------------------------------------------------------

function emptyDraft(): SimulationScenarioDraft {
  return {
    missionType: null,
    vehicleId: null,
    launchSite: null,
    launchMode: null,
    launchSetup: null,
    targetType: null,
    target: null,
    trajectory: null,
    environment: null,
    constraints: null,
    success: null,
    integrationFrame: null,
    targetPose: null,
    visitedPages: [],
    autoVisitedVia: null,
    createdAt: null,
    lastEditedAt: null,
  };
}

describe("missionDraftToReferenceInput", () => {
  it("returns null when the draft is incomplete", () => {
    const draft = emptyDraft();
    expect(missionDraftToReferenceInput(draft, "r")).toBeNull();
    draft.missionType = "ballistic";
    expect(missionDraftToReferenceInput(draft, "r")).toBeNull();
    draft.launchSite = {
      country: null,
      siteName: "A",
      lat_deg: 33,
      lon_deg: 35,
      alt_m: 0,
    };
    expect(missionDraftToReferenceInput(draft, "r")).toBeNull(); // no target yet
  });

  it("converts a stationary target draft (degrees → radians)", () => {
    const draft = emptyDraft();
    draft.missionType = "ballistic";
    draft.launchSite = {
      country: null,
      siteName: "A",
      lat_deg: 33,
      lon_deg: 35,
      alt_m: 100,
    };
    const stat: StationaryTargetSpec = {
      type: "stationary",
      lat_deg: 33.5,
      lon_deg: 35.5,
      alt_m: 0,
      facility: "depot",
      radius_m: 0,
      cep_m: 50,
      tot_s: null,
    };
    draft.target = stat;
    const req = missionDraftToReferenceInput(draft, "tactical-1900");
    expect(req).not.toBeNull();
    expect(req!.rocket_model_id).toBe("tactical-1900");
    expect(req!.mission_type).toBe("ballistic");
    expect(req!.launch_site.lat_rad).toBeCloseTo((33 * Math.PI) / 180, 12);
    const t = req!.target as { kind: string; cep_required_m?: number };
    expect(t.kind).toBe("stationary");
    expect(t.cep_required_m).toBe(50);
  });

  it("seals the operator launch setup into the reference request", () => {
    const draft = emptyDraft();
    draft.missionType = "ballistic";
    draft.launchSite = {
      country: null,
      siteName: "A",
      lat_deg: 33,
      lon_deg: 35,
      alt_m: 100,
    };
    draft.launchSetup = {
      elevation_deg: 20,
      azimuth_mode: "manual",
      azimuth_deg: 71,
      aiming_azimuth_offset_deg: 0.25,
      window_start: null,
      window_end: null,
    };
    draft.target = {
      type: "stationary",
      lat_deg: 33.5,
      lon_deg: 35.5,
      alt_m: 0,
      facility: "depot",
      radius_m: 0,
      cep_m: 50,
      tot_s: null,
    };

    const req = missionDraftToReferenceInput(draft, "tactical-1900")!;

    expect(req.launch_setup).toEqual({
      elevation_deg: 20,
      azimuth_mode: "manual",
      azimuth_deg: 71,
      aiming_azimuth_offset_deg: 0.25,
    });
  });

  it("converts a moving target draft", () => {
    const draft = emptyDraft();
    draft.missionType = "intercept";
    draft.launchSite = {
      country: null,
      siteName: "",
      lat_deg: 0,
      lon_deg: 0,
      alt_m: 0,
    };
    const mov: MovingTargetSpec = {
      type: "moving",
      vehicle: "aircraft",
      initial_lat_deg: 1,
      initial_lon_deg: 0,
      initial_alt_m: 5000,
      speed_mps: 250,
      heading_deg: 90,
      maneuverability_g: 5,
      maneuver_g: 0,
      maneuver_dir: "right",
      maneuver_kind: "constant",
      maneuver_freq_rad_s: 0,
    };
    draft.target = mov;
    const req = missionDraftToReferenceInput(draft, "r")!;
    expect(req.mission_type).toBe("intercept");
    const t = req.target as {
      kind: string;
      speed_mps?: number;
      heading_rad?: number;
    };
    expect(t.kind).toBe("moving");
    expect(t.speed_mps).toBe(250);
    expect(t.heading_rad).toBeCloseTo(Math.PI / 2, 12);
  });

  it("converts an area target draft", () => {
    const draft = emptyDraft();
    draft.missionType = "ballistic";
    draft.launchSite = {
      country: null,
      siteName: "",
      lat_deg: 0,
      lon_deg: 0,
      alt_m: 0,
    };
    const area: AreaTargetSpec = {
      type: "area",
      shape: "circle",
      geometry: [0.1, 0.2, 5000],
    };
    draft.target = area;
    const req = missionDraftToReferenceInput(draft, "r")!;
    const t = req.target as {
      kind: string;
      shape?: string;
      geometry?: number[];
    };
    expect(t.kind).toBe("area");
    expect(t.shape).toBe("circle");
    expect(t.geometry).toEqual([0.1, 0.2, 5000]);
  });

  it("converts a none/data-collection target draft", () => {
    const draft = emptyDraft();
    draft.missionType = "data-collection";
    draft.launchSite = {
      country: null,
      siteName: "",
      lat_deg: 0,
      lon_deg: 0,
      alt_m: 0,
    };
    const none: NoneTargetSpec = {
      type: "none",
      testKind: "full-envelope",
      measurementGoals: ["max-Q"],
    };
    draft.target = none;
    const req = missionDraftToReferenceInput(draft, "r")!;
    expect(req.mission_type).toBe("data_collection");
    const t = req.target as { kind: string; test_kind?: string };
    expect(t.kind).toBe("data_collection");
    expect(t.test_kind).toBe("full_envelope");
  });
});

// ---------------------------------------------------------------------------
// Page 2.6 (Environment) + Page 2.7 (Constraints) → reference generation.
// The authored values are part of the sealed generation input.
// ---------------------------------------------------------------------------

describe("missionDraftToReferenceInput — Page 2.6/2.8 reach", () => {
  function ballisticDraft(): SimulationScenarioDraft {
    const draft = emptyDraft();
    draft.missionType = "ballistic";
    draft.launchSite = {
      country: null,
      siteName: "A",
      lat_deg: 33,
      lon_deg: 35,
      alt_m: 0,
    };
    draft.target = {
      type: "stationary",
      lat_deg: 33.5,
      lon_deg: 35.5,
      alt_m: 0,
      facility: "",
      radius_m: 0,
      cep_m: 50,
      tot_s: null,
    } as StationaryTargetSpec;
    return draft;
  }

  it("forwards Page 2.7 constraints (max_q_pa→max_q_pa, maxG→max_g, geofence km→m)", () => {
    const draft = ballisticDraft();
    // Operator's authored Page 2.7 values — none of them defaults.
    draft.constraints = {
      geofence: {
        max_range_km: 120,
        max_altitude_m: 40000,
        lateral_bound_km: 8,
      },
      maxG: 18,
      max_q_pa: 250_000,
      minFuelRemainingPct: 5,
      minBatteryV: 11.5,
      max_temp_c: 80,
      noFlyZonesEnabled: false,
    } as unknown as Record<string, unknown>;
    const req = missionDraftToReferenceInput(draft, "r")!;
    expect(req.constraints!.max_q_pa).toBe(250_000);
    expect(req.constraints!.max_g).toBe(18);
    expect(req.constraints!.geofence_radius_m).toBe(120_000); // 120 km → m
  });

  it("preserves disabled constraint defaults without inventing a hidden gate", () => {
    const req = missionDraftToReferenceInput(ballisticDraft(), "r")!;
    expect(req.constraints!.max_q_pa).toBe(0);
    expect(req.constraints!.max_g).toBe(0);
  });

  it("preserves explicit zero constraints", () => {
    const draft = ballisticDraft();
    draft.constraints = {
      geofence: { max_range_km: 0, max_altitude_m: 0, lateral_bound_km: 0 },
      maxG: 0,
      max_q_pa: 0,
    } as unknown as Record<string, unknown>;
    const req = missionDraftToReferenceInput(draft, "r")!;
    expect(req.constraints!.max_q_pa).toBe(0);
    expect(req.constraints!.max_g).toBe(0);
    expect(req.constraints!.geofence_radius_m).toBe(0);
  });

  it("forwards Page 2.6 environment (temp offset + density ratio + surface wind)", () => {
    const draft = ballisticDraft();
    draft.environment = {
      atmosphere: "custom",
      atmosphereProfileId: "raj_v4_bl5t1_legacy",
      surface_temp_c: 35,
      surface_pressure_hpa: 1013.25,
      humidityPct: 50,
      windLayers: [{ altitude_m: 0, speed_mps: 10, heading_deg: 90 }],
    } as unknown as Record<string, unknown>;
    const req = missionDraftToReferenceInput(draft, "r")!;
    expect(req.env!.temperature_offset_K).toBeCloseTo(20, 9); // 35 − 15
    // wind blowing FROM east (90°) → air moves WEST → NED [0, −10, 0]
    expect(req.env!.wind_ned![0]).toBeCloseTo(0, 9);
    expect(req.env!.wind_ned![1]).toBeCloseTo(-10, 9);
    expect(req.env!.wind_ned![2]).toBeCloseTo(0, 9);
    // hotter than ISA at the same pressure → density ratio < 1
    expect(req.env!.density_factor).toBeLessThan(1);
    expect(req.env!.atmosphere_profile_id).toBe("raj_v4_bl5t1_legacy");
  });

  it("preserves a snake-case atmosphere profile from a hydrated mission", () => {
    const draft = ballisticDraft();
    draft.environment = {
      atmosphere: "isa",
      atmosphere_profile_id: "raj_v4_bl5t1_legacy",
      windLayers: [],
    } as unknown as Record<string, unknown>;

    const req = missionDraftToReferenceInput(draft, "r")!;

    expect(req.env!.atmosphere_profile_id).toBe("raj_v4_bl5t1_legacy");
  });

  it("ISA-default environment maps to nominal (offset 0, density factor 1)", () => {
    const req = missionDraftToReferenceInput(ballisticDraft(), "r")!;
    expect(req.env!.temperature_offset_K).toBeCloseTo(0, 9);
    expect(req.env!.density_factor).toBeCloseTo(1, 6);
    // Tri-state policy: a genuinely absent legacy field keeps the visible
    // Wind is operator opt-in: an untouched Page 2.6 remains exact no-wind.
    expect(req.env!.wind_ned![0]).toBeCloseTo(0, 9);
    expect(req.env!.wind_ned![1]).toBeCloseTo(0, 9);
    expect(req.env!.wind_ned![2]).toBe(0);
  });

  // @req SR-MIS-015
  it("preserves explicit Wind None + windLayers=[] in the sealed input", () => {
    const draft = ballisticDraft();
    draft.environment = {
      atmosphere: "isa",
      atmosphereProfileId: "isa_standard",
      windLayers: [],
    } as unknown as Record<string, unknown>;

    const req = missionDraftToReferenceInput(draft, "r")!;
    expect(req.env!.wind_ned).toEqual([0, 0, 0]);
  });

  it("picks the lowest-altitude wind layer as the surface wind", () => {
    const draft = ballisticDraft();
    draft.environment = {
      atmosphere: "isa",
      surface_temp_c: 15,
      surface_pressure_hpa: 1013.25,
      humidityPct: 50,
      windLayers: [
        { altitude_m: 5000, speed_mps: 40, heading_deg: 0 },
        { altitude_m: 0, speed_mps: 5, heading_deg: 0 }, // surface — wind FROM north
      ],
    } as unknown as Record<string, unknown>;
    const req = missionDraftToReferenceInput(draft, "r")!;
    // surface layer (alt 0): FROM north (0°) → air moves SOUTH → N = −5
    expect(req.env!.wind_ned![0]).toBeCloseTo(-5, 9);
  });

  it("humid air lowers the density factor below the dry value (custom mode)", () => {
    const base = {
      atmosphere: "custom",
      surface_temp_c: 30,
      surface_pressure_hpa: 1013.25,
      windLayers: [{ altitude_m: 0, speed_mps: 0, heading_deg: 0 }],
    };
    const dry = missionDraftToReferenceInput(
      {
        ...ballisticDraft(),
        environment: { ...base, humidityPct: 0 } as unknown as Record<
          string,
          unknown
        >,
      },
      "r",
    )!;
    const humid = missionDraftToReferenceInput(
      {
        ...ballisticDraft(),
        environment: { ...base, humidityPct: 100 } as unknown as Record<
          string,
          unknown
        >,
      },
      "r",
    )!;
    // 100 % RH at 30 °C ⇒ ≈1.6 % lighter than dry at the same T/P.
    // density_factor is Optional on MissionEnvironmentDTO but the mapper always
    // returns it, so the non-null assertion is safe (matches the file's env! style).
    expect(humid.env!.density_factor!).toBeLessThan(dry.env!.density_factor!);
    expect(humid.env!.density_factor! / dry.env!.density_factor!).toBeCloseTo(
      0.984,
      2,
    );
  });

  it("ISA mode gates the thermodynamic conditions to nominal even when authored (toggle master switch)", () => {
    const draft = ballisticDraft();
    draft.environment = {
      atmosphere: "isa",
      surface_temp_c: 50, // would be ΔT=+35 if applied
      surface_pressure_hpa: 1080, // would be k_P>1 if applied
      humidityPct: 90, // would be f_h<1 if applied
      windLayers: [{ altitude_m: 0, speed_mps: 7, heading_deg: 180 }],
    } as unknown as Record<string, unknown>;
    const req = missionDraftToReferenceInput(draft, "r")!;
    // Thermodynamic conditions ignored in ISA mode → nominal (run ≡ preview).
    expect(req.env!.temperature_offset_K).toBeCloseTo(0, 9);
    expect(req.env!.density_factor).toBeCloseTo(1, 6);
    // Wind is NOT gated → the surface layer still reaches generation.
    // FROM south (180°) → air moves NORTH → N = +7.
    expect(req.env!.wind_ned![0]).toBeCloseTo(7, 9);
  });

  it("applies liquid throttle to effective thrust and burn time", async () => {
    const { freshVehicleDraft } = await import("@/types/vehicle");
    const draft = ballisticDraft();
    const vehicle = freshVehicleDraft();
    vehicle.stages = [
      {
        ...vehicle.stages[0],
        propulsion: {
          kind: "liquid",
          dry_mass_kg: 10,
          propellant_mass_kg: 20,
          liquid: {
            nominal_thrust_vac_N: 1200,
            isp_vac_s: 300,
            isp_sl_s: 280,
            mixture_ratio: 2.5,
            throttle: 0.5,
          },
        },
      } as never,
    ];

    const request = missionDraftToReferenceInput(
      draft,
      "liquid-test",
      vehicle,
    )!;
    const stage = request.stages_override![0];
    const effectiveThrustN = 600;
    expect(stage.nominal_thrust_N).toBe(effectiveThrustN);
    expect(stage.burn_time_s).toBeCloseTo(
      20 / (effectiveThrustN / (300 * 9.80665)),
      9,
    );
  });
});
