// J-GNC-GAINTRACE / J-GNC-HINGE (2026-07-15) — display helpers for the two
// live GNC engineering time-histories added to the closed-loop trace:
//
//   1. The individual feedback gains the active autopilot applied each tick
//      (`GncControlTrace.active_gains`), the direct analogue of the classical
//      12-gain autopilot schedule plot. Labels are resolved from the
//      controller's diagnostic kind + the fixed fill order documented on
//      `jihad::gnc::AutopilotDiagnostics` (C++ SSOT — keep these in sync).
//
//   2. The per-fin hinge moment (`GncActualTrace.hinge_moment_per_fin_Nm`),
//      the in-flight actuator-load time-history.
//
// Pure display helpers (Rule #23 shared, Rule #6.5 web/src/lib convention):
// NO physics — the numbers come from the backend trace verbatim (Rule #3).

/**
 * `control.diagnostic_kind` ordinals — mirror of
 * `jihad::gnc::AutopilotDiagnosticKind` (types.hpp). Kept as a const map so a
 * drift between C++ and TS is caught by the gncGainTrace unit test.
 */
export const AutopilotDiagnosticKind = {
  None: 0,
  PidCascade: 1,
  Lqr: 2,
  SlidingMode: 3,
  LinearMpc: 4,
  HInfinity: 5,
  Sdre: 6,
  ThreeLoop: 7,
} as const;

// Fixed fill order per controller (mirror of the AutopilotDiagnostics doc).
const PID_CASCADE_GAIN_LABELS = [
  'K_att_p',
  'K_att_y',
  'K_att_r',
  'Kp_pitch',
  'Ki_pitch',
  'Kd_pitch',
  'Kp_yaw',
  'Ki_yaw',
  'Kd_yaw',
  'Kp_roll',
  'Ki_roll',
  'Kd_roll',
] as const;

const THREE_LOOP_GAIN_LABELS = ['K_a', 'K_q', 'K_d', 'K_roll'] as const;

/**
 * Resolve human-readable labels for the `active_gains` vector of a control
 * trace sample. `count` bounds how many entries are meaningful (the fixed
 * capacity is padded with zeros). Controllers whose gains are not named
 * scalars (LQR / SDRE) fall back to `K₁…Kₙ` (the leading gain-matrix
 * diagonal). An unknown kind yields generic `g₁…gₙ` so a future controller
 * never renders a blank axis.
 */
export function gncGainLabels(diagnosticKind: number, count: number): string[] {
  const n = Math.max(0, Math.min(count, 12));
  if (n === 0) return [];

  const pick = (src: readonly string[]): string[] =>
    Array.from({ length: n }, (_, i) => src[i] ?? subscript('g', i + 1));

  switch (diagnosticKind) {
    case AutopilotDiagnosticKind.PidCascade:
      return pick(PID_CASCADE_GAIN_LABELS);
    case AutopilotDiagnosticKind.ThreeLoop:
      return pick(THREE_LOOP_GAIN_LABELS);
    case AutopilotDiagnosticKind.Lqr:
    case AutopilotDiagnosticKind.Sdre:
      return Array.from({ length: n }, (_, i) => subscript('K', i + 1));
    default:
      return Array.from({ length: n }, (_, i) => subscript('g', i + 1));
  }
}

/** Labels for the 4 control fins driving the hinge-moment series. */
export function hingeFinLabels(count: number): string[] {
  const n = Math.max(0, Math.min(count, 4));
  return Array.from({ length: n }, (_, i) => `Fin ${i + 1}`);
}

// Subscript a base symbol with a decimal index (K1 → K₁) for compact legends.
const SUBSCRIPTS = '₀₁₂₃₄₅₆₇₈₉';
function subscript(base: string, value: number): string {
  const digits = String(value)
    .split('')
    .map((d) => SUBSCRIPTS[Number(d)] ?? d)
    .join('');
  return `${base}${digits}`;
}
