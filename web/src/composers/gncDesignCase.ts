// SPDX-License-Identifier: Apache-2.0
// Simulation-only mission variations for GNC design. This module is the one
// projection used by both the naked reference and current-controller run.

import type { GncDesignCase, RunPurpose, RunRequest } from "@/api/sim";

export interface GncDesignCaseDraft {
  enabled: boolean;
  caseId: string;
  label: string;
  campaignId: string | null;
  launchPitchDeg: number | null;
  launchHeadingDeg: number | null;
  launchAltitudeM: number | null;
  targetPositionNed: [number | null, number | null, number | null];
  windNed: [number | null, number | null, number | null];
}

export const DEFAULT_GNC_DESIGN_CASE: Readonly<GncDesignCaseDraft> = Object.freeze({
  enabled: false,
  caseId: "design-case-1",
  label: "GNC design case",
  campaignId: null,
  launchPitchDeg: null,
  launchHeadingDeg: null,
  launchAltitudeM: null,
  targetPositionNed: [null, null, null] as [null, null, null],
  windNed: [null, null, null] as [null, null, null],
});

const FAULT_FIELDS: readonly (keyof RunRequest)[] = [
  "actuator_faults", "engine_faults", "pogo_fault", "fcs_fault",
  "comms_fault", "power_fault", "environment_fault", "recontact_fault",
  "plume_impingement_fault", "tumble_fault", "separation_fault",
];

function completeVector(
  value: [number | null, number | null, number | null],
  name: string,
): [number, number, number] | null {
  if (value.every((item) => item == null)) return null;
  if (!value.every((item) => typeof item === "number" && Number.isFinite(item))) {
    throw new TypeError(`${name} must contain either zero or three finite values`);
  }
  return value as [number, number, number];
}

function finiteOrNull(value: unknown, name: string): number | null {
  if (value === null || value === undefined || value === "") return null;
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new TypeError(`${name} must be a finite number or empty`);
  }
  return value;
}

export function designCaseHasPhysicalOverrides(
  draft: GncDesignCaseDraft,
): boolean {
  return Boolean(
    finiteOrNull(draft.launchPitchDeg, "launchPitchDeg") != null ||
      finiteOrNull(draft.launchHeadingDeg, "launchHeadingDeg") != null ||
      finiteOrNull(draft.launchAltitudeM, "launchAltitudeM") != null ||
      draft.targetPositionNed.some(
        (value) => finiteOrNull(value, "targetPositionNed") != null,
      ) ||
      draft.windNed.some(
        (value) => finiteOrNull(value, "windNed") != null,
      ),
  );
}

export function designCaseHasOverrides(draft: GncDesignCaseDraft): boolean {
  return draft.enabled && designCaseHasPhysicalOverrides(draft);
}

export function applyGncDesignCase(
  base: RunRequest,
  draft: GncDesignCaseDraft,
  purpose: RunPurpose = draft.campaignId ? "gnc_campaign" : "gnc_design",
): RunRequest {
  if (!designCaseHasOverrides(draft)) {
    const clean = { ...base };
    delete clean.run_purpose;
    delete clean.design_case;
    return clean;
  }
  const target = completeVector(draft.targetPositionNed, "targetPositionNed");
  const wind = completeVector(draft.windNed, "windNed");
  const launchPitchDeg = finiteOrNull(draft.launchPitchDeg, "launchPitchDeg");
  const launchHeadingDeg = finiteOrNull(draft.launchHeadingDeg, "launchHeadingDeg");
  const launchAltitudeM = finiteOrNull(draft.launchAltitudeM, "launchAltitudeM");
  const design: GncDesignCase = {
    case_id: draft.caseId.trim() || "design-case-1",
    label: draft.label.trim() || "GNC design case",
    campaign_id: draft.campaignId,
    launch_pitch_deg: launchPitchDeg,
    launch_heading_deg: launchHeadingDeg,
    launch_altitude_m: launchAltitudeM,
    target_position_ned: target,
    wind_ned: wind,
  };
  const hasFault = FAULT_FIELDS.some((field) => base[field] != null);
  const resolvedPurpose: RunPurpose = hasFault ? "gnc_robustness" : purpose;
  const request: RunRequest = {
    ...base,
    run_purpose: resolvedPurpose,
    design_case: design,
  };
  if (launchPitchDeg != null) request.launch_pitch_deg = launchPitchDeg;
  if (launchHeadingDeg != null) request.launch_heading_deg = launchHeadingDeg;
  if (launchAltitudeM != null) {
    request.launch_altitude_m = launchAltitudeM;
    // HAE is derived from MSL + geoid at the backend boundary. Reusing an HAE
    // captured for the baseline pad altitude would create a vertical-datum
    // contradiction and correctly 422; clear it so the authoritative resolver
    // recomputes the experimental origin.
    request.launch_altitude_hae_m = null;
  }
  if (wind) request.wind_ned = wind;
  if (target) {
    request.target_geodetic = null;
    request.target_pose = {
      ...(base.target_pose ?? {}),
      position_ned: target,
      velocity_ned: base.target_pose?.velocity_ned ?? [0, 0, 0],
      acceleration_ned: base.target_pose?.acceleration_ned ?? [0, 0, 0],
    };
  }
  return request;
}

export interface GncCampaignAxis {
  min: number;
  max: number;
  step: number;
}

function axisValues(axis: GncCampaignAxis): number[] {
  if (![axis.min, axis.max, axis.step].every(Number.isFinite) || axis.step <= 0 || axis.max < axis.min) {
    throw new RangeError("campaign axis requires finite min <= max and step > 0");
  }
  const values: number[] = [];
  for (let value = axis.min; value <= axis.max + axis.step * 1e-9; value += axis.step) {
    values.push(Number(value.toFixed(9)));
  }
  return values;
}

export function generateGncCampaignCases(
  base: GncDesignCaseDraft,
  pitch: GncCampaignAxis,
  altitude: GncCampaignAxis,
  maxCases = 64,
): GncDesignCaseDraft[] {
  const cases: GncDesignCaseDraft[] = [];
  for (const pitchDeg of axisValues(pitch)) {
    for (const altitudeM of axisValues(altitude)) {
      if (cases.length >= maxCases) throw new RangeError(`campaign exceeds ${maxCases} cases`);
      cases.push({
        ...base,
        enabled: true,
        caseId: `p${pitchDeg}-h${altitudeM}`.replace(/[^A-Za-z0-9._:-]/g, "_"),
        label: `Pitch ${pitchDeg}°, altitude ${altitudeM} m`,
        campaignId: base.campaignId ?? "gnc-envelope",
        launchPitchDeg: pitchDeg,
        launchAltitudeM: altitudeM,
        targetPositionNed: [...base.targetPositionNed],
        windNed: [...base.windNed],
      });
    }
  }
  return cases;
}
