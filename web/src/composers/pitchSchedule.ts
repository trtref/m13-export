/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * Pitch-schedule CSV parse + advisory validation composer (J-GNC-PITCHTAB).
 *
 * Extracts the Tabulated θ(t) schedule CSV-ingest + client-side validation
 * logic out of `GncGuidanceCard.vue` so it is unit-testable in isolation and
 * reusable by the auto-designer panel (Rule #23). The server remains the hard
 * gate (Rule #3); these helpers only surface advisory warnings + tolerate
 * pasted/imported CSV.
 */
import type { PitchScheduleRow } from "@/types/gnc";
import { MAX_PITCH_SCHEDULE_POINTS } from "@/types/gnc";

/** Pitch envelope (deg above horizon) — mirrors PitchProgramConfig sanitiser
 *  and Rule #32. */
export const PITCH_SCHEDULE_MIN_DEG = -90;
export const PITCH_SCHEDULE_MAX_DEG = 90;

/**
 * Parse a pasted/imported CSV of `t,pitch_deg[,bearing_deg]` rows (one per
 * line). Blank lines and a leading non-numeric header row are tolerated. Caps at
 * `MAX_PITCH_SCHEDULE_POINTS`. Returns the parsed rows (may be empty).
 */
export function parsePitchScheduleCsv(text: string): PitchScheduleRow[] {
  const parsed: PitchScheduleRow[] = [];
  for (const line of text.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const cols = trimmed.split(/[,;\t]/).map((c) => c.trim());
    if (cols.length < 2) continue;
    const timeS = Number(cols[0]);
    const pitchDeg = Number(cols[1]);
    const bearingDeg =
      cols.length >= 3 && cols[2] !== "" ? Number(cols[2]) : undefined;
    // Skip a non-numeric header row silently.
    if (
      !Number.isFinite(timeS) ||
      !Number.isFinite(pitchDeg) ||
      (bearingDeg !== undefined && !Number.isFinite(bearingDeg))
    )
      continue;
    parsed.push({
      timeS,
      pitchDeg,
      ...(bearingDeg !== undefined ? { bearingDeg } : {}),
    });
    if (parsed.length >= MAX_PITCH_SCHEDULE_POINTS) break;
  }
  return parsed;
}

/** Advisory-validation verdict for a schedule. `key` maps to an i18n message. */
export type PitchScheduleIssue =
  | "tooFew"
  | "nonFinite"
  | "envelope"
  | "monotonic";

/**
 * Return the first advisory issue for a schedule, or `null` if it is clean.
 * An empty schedule is clean (the mode simply holds γ₀). Mirrors the server's
 * hard-gate ordering (count → finite → envelope → strictly-increasing).
 */
export function validatePitchSchedule(
  rows: readonly PitchScheduleRow[],
): PitchScheduleIssue | null {
  if (rows.length === 0) return null;
  if (rows.length < 2) return "tooFew";
  for (let i = 0; i < rows.length; i += 1) {
    const r = rows[i];
    if (
      !Number.isFinite(r.timeS) ||
      !Number.isFinite(r.pitchDeg) ||
      (r.bearingDeg !== undefined && !Number.isFinite(r.bearingDeg))
    )
      return "nonFinite";
    if (
      r.pitchDeg < PITCH_SCHEDULE_MIN_DEG ||
      r.pitchDeg > PITCH_SCHEDULE_MAX_DEG
    )
      return "envelope";
    if (i > 0 && r.timeS <= rows[i - 1].timeS) return "monotonic";
  }
  return null;
}
