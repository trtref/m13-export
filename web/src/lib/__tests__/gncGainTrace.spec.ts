// J-GNC-GAINTRACE — unit tests for the live-gain / hinge display helpers.
// Rule #59 (test-the-tester): the helper's own docstring promises this test
// catches a drift between the C++ `AutopilotDiagnosticKind` enum and its TS
// mirror, and pins the per-controller label fill order to the C++ SSOT
// (`jihad::gnc::AutopilotDiagnostics`).
import { describe, it, expect } from "vitest";
import {
  AutopilotDiagnosticKind,
  gncGainLabels,
  hingeFinLabels,
} from "@/lib/gncGainTrace";

describe("gncGainTrace", () => {
  it("mirrors the C++ AutopilotDiagnosticKind ordinals exactly", () => {
    // Must match core_cpp/include/jihad/gnc/types.hpp::AutopilotDiagnosticKind.
    expect(AutopilotDiagnosticKind).toEqual({
      None: 0,
      PidCascade: 1,
      Lqr: 2,
      SlidingMode: 3,
      LinearMpc: 4,
      HInfinity: 5,
      Sdre: 6,
      ThreeLoop: 7,
    });
  });

  it("labels the full 12-entry PID-cascade gain set in fill order", () => {
    expect(gncGainLabels(AutopilotDiagnosticKind.PidCascade, 12)).toEqual([
      "K_att_p",
      "K_att_y",
      "K_att_r",
      "Kp_pitch",
      "Ki_pitch",
      "Kd_pitch",
      "Kp_yaw",
      "Ki_yaw",
      "Kd_yaw",
      "Kp_roll",
      "Ki_roll",
      "Kd_roll",
    ]);
  });

  it("labels the 4-entry three-loop gain set", () => {
    expect(gncGainLabels(AutopilotDiagnosticKind.ThreeLoop, 4)).toEqual([
      "K_a",
      "K_q",
      "K_d",
      "K_roll",
    ]);
  });

  it("labels LQR / SDRE gains as the leading K-diagonal", () => {
    expect(gncGainLabels(AutopilotDiagnosticKind.Lqr, 3)).toEqual([
      "K₁",
      "K₂",
      "K₃",
    ]);
    expect(gncGainLabels(AutopilotDiagnosticKind.Sdre, 2)).toEqual(["K₁", "K₂"]);
  });

  it("falls back to generic g-labels for an unknown controller kind", () => {
    expect(gncGainLabels(999, 2)).toEqual(["g₁", "g₂"]);
  });

  it("bounds count to the meaningful entries (never overflows the capacity)", () => {
    // count < available labels → truncate.
    expect(gncGainLabels(AutopilotDiagnosticKind.PidCascade, 3)).toEqual([
      "K_att_p",
      "K_att_y",
      "K_att_r",
    ]);
    // count > 12 clamps to 12; count <= 0 yields [].
    expect(gncGainLabels(AutopilotDiagnosticKind.PidCascade, 99)).toHaveLength(12);
    expect(gncGainLabels(AutopilotDiagnosticKind.ThreeLoop, 0)).toEqual([]);
  });

  it("pads a partially-labelled controller past its named gains with g-subscripts", () => {
    // Three-loop has 4 named gains; asking for 6 pads with g₅, g₆.
    expect(gncGainLabels(AutopilotDiagnosticKind.ThreeLoop, 6)).toEqual([
      "K_a",
      "K_q",
      "K_d",
      "K_roll",
      "g₅",
      "g₆",
    ]);
  });

  it("labels the control fins for the hinge-moment series", () => {
    expect(hingeFinLabels(4)).toEqual(["Fin 1", "Fin 2", "Fin 3", "Fin 4"]);
    expect(hingeFinLabels(2)).toEqual(["Fin 1", "Fin 2"]);
    expect(hingeFinLabels(9)).toHaveLength(4); // clamped to the 4 physical fins
  });
});
