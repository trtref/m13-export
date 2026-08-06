// SPDX-License-Identifier: Apache-2.0
//
// J-R7.7.5.22 — Vitest regression guard for the wizard-authored
// multi-stage wire-up (Rule #16 closure for the wizard path).
//
// Pre-J-R7.7.5.22 a 2+ stage rocket built on Page 1.3 from a BLANK
// draft (no `cloneSource`) was silently dropped at the wizard↔engine
// boundary — `useSimStore.startMockRun()` forwarded
// `preset: cloneSource ?? selectedId ?? 'single_stage_tactical'`
// and the server ran the single-stage catalog default.
//
// This spec asserts the **wire contract** by spying on raw axios
// (`api.post`) and inspecting the request body. Rule #14: this is
// the wire-level test class — we do NOT mock the API helper above
// the HTTP layer, we inspect what crosses the boundary.
//
// Locks five contracts:
//
//   1. Single-stage draft → `stages_override` is null (catalog path
//      stays bit-exact).
//   2. 2+ stage draft WITH cloneSource → `stages_override` is EMITTED
//      (J-R7.31: an extractable multi-stage clone honours the operator's
//      per-stage Page 1.3 edits; an unedited clone emits the catalog values
//      verbatim = bit-parity, so the SSOT is preserved by equality, not by
//      null-suppression).
//   3. 2+ stage draft WITHOUT cloneSource → `stages_override` is a
//      length-N array whose entries match the schema field names
//      Python's `StageOverrideSpec` expects (`mass_dry_kg`,
//      `mass_propellant_kg`, `burn_time_s`, `nominal_thrust_n`,
//      `isp_s`, and the physical-only `separation_trigger` fallback).
//   4. Solid-stage entries carry the trapezoidal-curve scalars
//      (nominal_thrust_n + isp_s).
//   5. Partial authoring (one stage missing propulsion) bails to
//      the legacy path (stages_override = null) so the operator
//      doesn't ship a half-formed payload.
//
// @req SR-DSN-MULTISTAGE-WIRE-002 Rule #16 wizard closure
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import { api } from "../../api/client";
import {
  SOLID_DEFAULTS,
  type StagePreviewInput,
} from "@/api/propulsionPreview";
import type { StageOverrideRequest } from "@/api/sim";
import type { StageSpec } from "@/types/vehicle";
import { useVehicleStore } from "../useVehicleStore";
import { useSimStore } from "../useSimStore";

beforeEach(() => {
  vi.restoreAllMocks();
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

afterEach(() => {
  vi.restoreAllMocks();
});

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function solidInput(
  name: string,
  dry: number,
  prop: number,
  thrustN: number,
  burnS: number,
  isp: number,
): StagePreviewInput {
  return {
    name,
    kind: "solid",
    dry_mass_kg: dry,
    propellant_mass_kg: prop,
    solid: {
      ...SOLID_DEFAULTS,
      nominal_thrust_N: thrustN,
      burn_time_s: burnS,
      isp_s: isp,
    },
  };
}

function makeStage(
  index: number,
  name: string,
  propulsion: StagePreviewInput | null,
): StageSpec {
  return {
    index,
    name,
    finConfig: "X",
    finCount: 4,
    finLocation: "tail",
    propulsion,
  };
}

function mockEmptyRunResponse() {
  return {
    data: {
      preset: "single_stage_tactical",
      duration: 0,
      steps: 0,
      final_time: 0,
      max_altitude: 0,
      flight_phase_final: 0,
      history: [],
      propulsion: null,
    },
  };
}

// ---------------------------------------------------------------------------
// 1. Single-stage drafts — stages_override must stay null
// ---------------------------------------------------------------------------
describe("useSimStore.startMockRun — stages_override (Rule #16 wizard closure)", () => {
  it("sends stages_override = null for a single-stage blank draft", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      stages: [
        makeStage(1, "Booster", solidInput("Booster", 50, 200, 5000, 30, 240)),
      ],
    });

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockEmptyRunResponse() as never);
    await sim.startMockRun();

    expect(post).toHaveBeenCalledTimes(1);
    const body = post.mock.calls[0][1] as Record<string, unknown>;
    expect(body.stages_override).toBeNull();
  });

  it("sends stages_override = null for an empty stages list", async () => {
    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockEmptyRunResponse() as never);
    await sim.startMockRun();

    const body = post.mock.calls[0][1] as Record<string, unknown>;
    expect(body.stages_override).toBeNull();
  });

  it("emits an explicit zero burn time for a typed coast warhead stage", async () => {
    const vehicle = useVehicleStore();
    const coast: StagePreviewInput = {
      name: "Warhead coast",
      kind: "coast",
      dry_mass_kg: 107.217,
      propellant_mass_kg: 0,
      propulsion_mode: "manual",
    };
    const booster = makeStage(
      1,
      "Booster",
      solidInput("Booster", 199.584, 422.979, 44615, 23.4656, 249.885),
    );
    const warhead = makeStage(2, "Warhead", coast);
    warhead.role = "coast";
    warhead.finLocation = "tail";
    vehicle.update({ stages: [booster, warhead] });

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockEmptyRunResponse() as never);
    await sim.startMockRun();

    const body = post.mock.calls[0][1] as Record<string, unknown>;
    const override = body.stages_override as StageOverrideRequest[];
    expect(override).toHaveLength(2);
    expect(override[1]).toMatchObject({
      name: "Warhead",
      mass_dry_kg: 107.217,
      mass_propellant_kg: 0,
      burn_time_s: 0,
      role: "coast",
      fin_location: "tail",
    });
  });

  it("emits a single-stage operator thrust table with mdot samples", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      stages: [
        makeStage(1, "Scratch", {
          name: "Scratch",
          kind: "solid",
          dry_mass_kg: 20,
          propellant_mass_kg: 10,
          solid: { ...SOLID_DEFAULTS },
          propulsion_mode: "table",
          operator_thrust_curve: [
            { t_s: 0, thrust_N: 0, mdot_kg_s: 0 },
            { t_s: 1, thrust_N: 1000, mdot_kg_s: 1 },
            { t_s: 2, thrust_N: 0, mdot_kg_s: 0 },
          ],
          thrust_profile_source: "operator_table",
        }),
      ],
    });

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockEmptyRunResponse() as never);
    await sim.startMockRun();

    const body = post.mock.calls[0][1] as Record<string, unknown>;
    const override = body.stages_override as StageOverrideRequest[] | null;
    expect(override).not.toBeNull();
    expect(override).toHaveLength(1);
    expect(override![0].burn_time_s).toBe(2);
    expect(override![0].nominal_thrust_n).toBe(500);
    expect(override![0].isp_s).toBeCloseTo(1000 / 9.80665, 6);
    expect(override![0].thrust_profile).toEqual([
      { t_s: 0, thrust_n: 0, mdot_kg_s: 0 },
      { t_s: 1, thrust_n: 1000, mdot_kg_s: 1 },
      { t_s: 2, thrust_n: 0, mdot_kg_s: 0 },
    ]);
  });

  // ---------------------------------------------------------------------
  // 1b. Single-stage catalog clone whose solid motor is CURVE-BACKED
  //     (J-CAT-CURVE-WIRE, 2026-07-10 — Rule #34 / #100 / #101).
  //
  //     A catalog clone (e.g. Qabthah1) hydrates its solid stage with
  //     `propulsion_mode: 'curve'` + a `thrust_curve_ref` while the
  //     `solid.nominal_thrust_N` holds only the DISPLAY-ONLY average.
  //     Pre-fix `_extractStageOverride` ignored the mode and flattened
  //     the motor to that scalar, so the sim flew a constant-thrust
  //     trapezoid (apogee 207→240 m) and a Qabthah1 HIT degraded to a
  //     ~590 m MISS on the Stage-4 / signed-run path. The fix forwards
  //     `propulsion_spec` carrying the curve ref so presets.py's
  //     solid+curve branch loads the real CSV — converging the Stage-4
  //     wire with the catalog-preset path.
  // ---------------------------------------------------------------------
  it("forwards propulsion_spec with the thrust_curve_ref for a curve-backed single-stage solid", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      cloneSource: "Qabthah1",
      stages: [
        makeStage(1, "Booster", {
          name: "Booster",
          kind: "solid",
          dry_mass_kg: 11.11,
          propellant_mass_kg: 1.63,
          solid: {
            ...SOLID_DEFAULTS,
            // Display-only AVERAGE thrust preview — must NOT become the
            // simulated constant thrust when a curve ref is present.
            nominal_thrust_N: 819.7732058684952,
            burn_time_s: 4.77081425,
            isp_s: 224.79035447487664,
          },
          propulsion_mode: "curve",
          thrust_curve_ref: "Qabthah1/thrust_curve.csv",
          operator_thrust_curve: null,
        }),
      ],
    });

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockEmptyRunResponse() as never);
    await sim.startMockRun();

    const body = post.mock.calls[0][1] as Record<string, unknown>;
    const override = body.stages_override as StageOverrideRequest[] | null;
    expect(override).not.toBeNull();
    expect(override).toHaveLength(1);
    // The real curve must reach the server via propulsion_spec so the
    // solid+curve branch fires instead of the scalar trapezoid.
    const spec = override![0].propulsion_spec as StagePreviewInput | null;
    expect(spec).not.toBeNull();
    expect(spec!.propulsion_mode).toBe("curve");
    expect(spec!.thrust_curve_ref).toBe("Qabthah1/thrust_curve.csv");
  });

  // ---------------------------------------------------------------------
  // 1c. A non-curve single-stage solid (operator-authored scalar, no
  //     curve ref) must stay on the legacy scalar path — propulsion_spec
  //     null so the operator's explicit thrust is honoured (no regression).
  // ---------------------------------------------------------------------
  it("keeps propulsion_spec null for a scalar (non-curve) single-stage solid", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      stages: [
        makeStage(1, "Booster", solidInput("Booster", 50, 200, 6000, 8, 245)),
      ],
    });

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockEmptyRunResponse() as never);
    await sim.startMockRun();

    const body = post.mock.calls[0][1] as Record<string, unknown>;
    const override = body.stages_override as StageOverrideRequest[] | null;
    expect(override).not.toBeNull();
    expect(override).toHaveLength(1);
    expect(override![0].propulsion_spec ?? null).toBeNull();
    // The operator's scalar thrust still reaches the wire.
    expect(override![0].nominal_thrust_n).toBe(6000);
  });

  // ---------------------------------------------------------------------
  // 2. Catalog clone — even with N stages, the override is suppressed
  // ---------------------------------------------------------------------
  it("emits stages_override reflecting the draft when cloneSource is set (catalog clone)", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      cloneSource: "rocket_canard_warhead_ZO_n",
      stages: [
        makeStage(1, "Booster", solidInput("Booster", 80, 220, 9000, 6, 240)),
        makeStage(
          2,
          "Sustainer",
          solidInput("Sustainer", 35, 50, 3500, 8, 250),
        ),
      ],
    });

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockEmptyRunResponse() as never);
    await sim.startMockRun();

    const body = post.mock.calls[0][1] as Record<string, unknown>;
    // J-R7.31 (buildStagesOverride) — a multi-stage clone whose stages all
    // extract cleanly now EMITS the override so the operator's per-stage
    // Page 1.3 edits are honoured (pre-fix they were silently discarded at
    // the wizard↔sim boundary — Rule #16). For an UNEDITED clone every stage
    // still holds the hydrated catalog propulsion, so the emitted array
    // reflects the catalog exactly (bit-parity); here the draft carries
    // explicit per-stage values, so the override mirrors them.
    const override = body.stages_override as StageOverrideRequest[] | null;
    expect(override).not.toBeNull();
    expect(override).toHaveLength(2);
    expect(override![0].name).toBe("Booster");
    expect(override![0].mass_dry_kg).toBe(80);
    expect(override![1].name).toBe("Sustainer");
    expect(override![1].mass_dry_kg).toBe(35);
  });

  // ---------------------------------------------------------------------
  // 3. Blank multi-stage draft — full array emitted
  // ---------------------------------------------------------------------
  it("emits a length-2 stages_override for a blank 2-stage draft", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      stages: [
        makeStage(1, "Booster", solidInput("Booster", 80, 220, 9000, 6, 240)),
        makeStage(
          2,
          "Sustainer",
          solidInput("Sustainer", 35, 50, 3500, 8, 250),
        ),
      ],
    });

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockEmptyRunResponse() as never);
    await sim.startMockRun();

    const body = post.mock.calls[0][1] as Record<string, unknown>;
    const override = body.stages_override as StageOverrideRequest[] | null;
    expect(override).not.toBeNull();
    expect(override).toHaveLength(2);
    expect(override![0].name).toBe("Booster");
    expect(override![0].mass_dry_kg).toBe(80);
    expect(override![0].mass_propellant_kg).toBe(220);
    expect(override![0].burn_time_s).toBe(6);
    expect(override![0].nominal_thrust_n).toBe(9000);
    expect(override![0].isp_s).toBe(240);
    expect(override![0].separation_trigger).toBe("Burnout");
    expect(override![1].name).toBe("Sustainer");
    expect(override![1].mass_dry_kg).toBe(35);
  });

  // ---------------------------------------------------------------------
  // 4. Field names match the Python wire schema (Rule #14)
  // ---------------------------------------------------------------------
  it("emits only the fields Python StageOverrideSpec accepts", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      stages: [
        makeStage(1, "B", solidInput("B", 80, 220, 9000, 6, 240)),
        makeStage(2, "S", solidInput("S", 35, 50, 3500, 8, 250)),
      ],
    });
    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockEmptyRunResponse() as never);
    await sim.startMockRun();

    const body = post.mock.calls[0][1] as Record<string, unknown>;
    const override = body.stages_override as StageOverrideRequest[];
    const allowed = new Set([
      "name",
      "mass_dry_kg",
      "mass_propellant_kg",
      "burn_time_s",
      "nominal_thrust_n",
      "isp_s",
      "separation_trigger",
      "gnc_separation_logic",
      // J-R7.7.5.23 — per-stage fin authoring + canard geometry.
      "fin_location",
      "fin_count",
      "fin_config",
      "fin_set_id",
      "canard_geom",
      // Physical topology remains vehicle-owned. Separation and ignition
      // timing are absent here and overlaid only by GNC run composition.
      "role",
      "separation_mode",
      // J-R7.11.4 Phase E — per-stage mass authoring on the run wire.
      // When the operator opens Page 1.6's per-stage tab, the authored
      // wet/dry anchor ships through this field and replaces the
      // slender-cylinder Iyy/Izz heuristic in `_apply_stage_overrides`.
      "mass_properties",
      // Rule #31 — Full propulsion spec for non-solid upper stages +
      // dual-thrust SRM explicit time-thrust curve.
      "propulsion_spec",
      "thrust_profile",
      // J-R7.AERO-FIX (2026-05-23) — per-stage aero preset.
      "aero_preset",
      "reference_diameter_m",
      "reference_area_m2",
      "separation_device",
      "sideslip_angle_policy",
      "ca_angle_policy",
      // Stage-owned primary/secondary coefficient decks. These fields keep
      // an upper-stage upload inside the upper-stage run envelope.
      "aero_override",
      "aero_table_overrides",
      "aero_damping_units",
      // J-R7.AERO-CA-PERSTAGE (2026-05-23) — per-stage CA multiplier.
      "ca_multiplier",
      // J-R31-Page12-perstage-length (2026-05-24) — per-stage axial length.
      // Closes the Rule #16 F12 gap on Page 1.2 multi-stage authoring;
      // see `stages_override_length_wireup.spec.ts` for the contract.
      "length_m",
      // J-R7.11.13c (2026-05-25) — per-stage TPS authoring (closes
      // `MOCK_DEBT::wire-per-stage-tps-ui-followup`). When the operator
      // opens Page 1.8's per-stage tab the {enable_ablation,
      // ablation_material, tps_thickness_mm, nose_radius_m} blob
      // ships here so the simulator builds a distinct AblationModel
      // per stage. See `per_stage_thermal_wireup.spec.ts` for the
      // dedicated contract.
      "thermal",
      // J-PROP.NOZZLE-EXIT — explicit nozzle exit area for thrust
      // altitude correction, authored on the Propulsion composer's
      // solid panel. Forwarded so `_apply_stage_overrides` drives the
      // real F_alt = F_SL + (P_SL - P_amb)·A_exit correction instead of
      // back-deriving the area from an SL/vac thrust split.
      "nozzle_exit_area_m2",
      "nozzle_exit_pressure_pa",
      "nozzle_exit_station_from_nose_m",
    ]);
    for (const entry of override) {
      for (const key of Object.keys(entry)) {
        expect(allowed.has(key), `unexpected StageOverride field: ${key}`).toBe(
          true,
        );
      }
    }
  });

  // ---------------------------------------------------------------------
  // 7. J-R7.7.5.23 — Canard geometry travels on the wire
  // ---------------------------------------------------------------------
  it("emits canard_geom + fin_location for a canard-bearing stage", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      stages: [
        makeStage(1, "Booster", solidInput("Booster", 80, 220, 9000, 6, 240)),
        {
          ...makeStage(
            2,
            "Sustainer",
            solidInput("Sustainer", 35, 50, 3500, 8, 250),
          ),
          finLocation: "canard",
          canardGeom: {
            root_chord_m: 0.123,
            tip_chord_m: 0.077,
            span_m: 0.099,
            sweep_deg: 27,
            thickness_m: 0.005,
            position_from_tail_m: 1.27,
          },
        },
      ],
    });

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockEmptyRunResponse() as never);
    await sim.startMockRun();

    const body = post.mock.calls[0][1] as Record<string, unknown>;
    const override = body.stages_override as StageOverrideRequest[];
    expect(override).toHaveLength(2);
    // Booster tail-only: no canard_geom.
    expect(override[0].fin_location).toBe("tail");
    expect(override[0].canard_geom).toBeNull();
    // Sustainer: canard with full geometry, snake_case wire shape.
    expect(override[1].fin_location).toBe("canard");
    const c = override[1].canard_geom!;
    expect(c.root_chord_m).toBe(0.123);
    expect(c.sweep_deg).toBe(27);
    expect(c.position_from_tail_m).toBe(1.27);
    // J-R7.8.4 — TS interface is pure snake_case; ensure no phantom
    // legacy `sweepDeg` key leaks from old localStorage drafts.
    expect((c as unknown as { sweepDeg?: number }).sweepDeg).toBeUndefined();
  });

  it("emits canard_geom=null when finLocation is tail even if canardGeom present", async () => {
    // Defensive: operator might have toggled into canard, authored
    // dimensions, then toggled back to tail. The wizard preserves
    // canardGeom on the draft so toggling forward again doesn't lose
    // data, but the run payload must respect the active layout.
    const vehicle = useVehicleStore();
    vehicle.update({
      stages: [
        makeStage(1, "Booster", solidInput("Booster", 80, 220, 9000, 6, 240)),
        {
          ...makeStage(
            2,
            "Sustainer",
            solidInput("Sustainer", 35, 50, 3500, 8, 250),
          ),
          finLocation: "tail",
          canardGeom: {
            root_chord_m: 0.1,
            tip_chord_m: 0.06,
            span_m: 0.08,
            sweep_deg: 25,
            thickness_m: 0.004,
            position_from_tail_m: 1.4,
          },
        },
      ],
    });
    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockEmptyRunResponse() as never);
    await sim.startMockRun();

    const body = post.mock.calls[0][1] as Record<string, unknown>;
    const override = body.stages_override as StageOverrideRequest[];
    expect(override[1].fin_location).toBe("tail");
    expect(override[1].canard_geom).toBeNull();
  });

  // ---------------------------------------------------------------------
  // 6. Partial authoring — one stage missing propulsion → bail to legacy
  // ---------------------------------------------------------------------
  it("bails to stages_override=null when a stage is missing propulsion", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      stages: [
        makeStage(1, "Booster", solidInput("Booster", 80, 220, 9000, 6, 240)),
        // Sustainer has no propulsion authoring yet.
        makeStage(2, "Sustainer", null),
      ],
    });

    const sim = useSimStore();
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockEmptyRunResponse() as never);
    await sim.startMockRun();

    const body = post.mock.calls[0][1] as Record<string, unknown>;
    // Partial → catalog path stays bit-exact. The server will use the
    // preset's catalog stages; no half-formed wizard payload is sent.
    expect(body.stages_override).toBeNull();
  });
});
