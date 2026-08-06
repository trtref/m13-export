export const GCS_PHASES = [
  "pre_launch",
  "boost",
  "coast",
  "apogee",
  "terminal",
  "recovery",
] as const;

export type GcsPhaseGroup = (typeof GCS_PHASES)[number];

const BOARD_PHASE_GROUPS: Readonly<Record<string, GcsPhaseGroup>> = {
  safe_on_pad: "pre_launch",
  preflight: "pre_launch",
  armed: "pre_launch",
  launch: "boost",
  powered_ascent: "boost",
  burnout: "coast",
  coast_ascent: "coast",
  near_space_ascent: "coast",
  exoatm_coast: "coast",
  midcourse: "coast",
  apogee: "apogee",
  terminal: "terminal",
  impact_prep: "terminal",
  impact: "terminal",
  mission_complete: "recovery",
};

/** Preserve exact board phase text while projecting it onto the compact timeline. */
export function gcsPhaseGroup(phase: string): GcsPhaseGroup | null {
  if ((GCS_PHASES as readonly string[]).includes(phase)) {
    return phase as GcsPhaseGroup;
  }
  return BOARD_PHASE_GROUPS[phase] ?? null;
}

export function gcsPhaseIndex(phase: string): number {
  const group = gcsPhaseGroup(phase);
  return group === null ? -1 : GCS_PHASES.indexOf(group);
}
