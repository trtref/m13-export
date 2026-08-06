// SPDX-License-Identifier: Apache-2.0
// web/src/composers/buildStagesOverride.ts
//
// J-GNC-STAGES-OVERRIDE-EXTRACT (2026-07-11) — pure, store-free home for
// the wizard multi-stage → `RunRequest.stages_override` transform.
//
// Moved verbatim out of `useSimStore.ts` (Rule #23 SSOT) so
// `buildSharedRunContext` (the GNC Live-Lab reference + cyan builders)
// can converge onto the SAME per-stage projection Stage 4 Verify uses,
// WITHOUT importing the Pinia store (the composer's purity contract —
// Rule #20 bit-exact unit round-trips). Mirrors the earlier
// `windLayersToProfile` extraction to `@/lib/windProfile`.
//
// Pre-extraction the shared composer flattened `vehicleDraft.stages` with
// a forced `as unknown as StageOverrideRequest[]` cast, so every 2+ stage
// vehicle was rejected by the server with a Pydantic 422 (`mass_dry_kg:
// Field required +5`) — the cast hid the Rule #14 shape mismatch. The
// canonical `buildStagesOverride` below emits the real wire shape and
// gracefully bails to `null` (catalog fallback) for single-stage /
// partially-authored drafts.
//
// `useSimStore` re-exports `buildStagesOverride` from here so existing
// `import { buildStagesOverride } from '@/stores/useSimStore'` callers
// keep working.
//
// J-R7.7.5.22 — Wizard-authored multi-stage payload builder.
//
// Closes Rule #16 / F12 on the wizard side: until this helper, a 2+
// stage rocket the operator built on Page 1.3 from a BLANK draft was
// silently dropped at the wizard↔engine boundary — `useSimStore`
// forwarded `preset: cloneSource ?? selectedId ?? 'single_stage_tactical'`
// and the server ran the single-stage catalog default.
//
// `buildStagesOverride` walks `vehicle.draft.stages[]`, extracts the
// per-stage propulsion authoring from the Page 1.3 composer, and emits
// the shape `RunRequest.stages_override` expects (mirror of
// `schemas.StageOverrideSpec`). Returns `null` when the override is
// not appropriate (single-stage, catalog-cloned, or missing
// propulsion data) so the legacy path stays bit-exact.
//
// @req SR-DSN-MULTISTAGE-WIRE-002
// ---------------------------------------------------------------------------

import type { CanardGeomRequest, StageOverrideRequest } from "@/api/sim";
import type {
  AerodynamicsSpec,
  CanardGeomSpec,
  StageSpec,
  VehicleDraft,
} from "@/types/vehicle";
import type {
  OperatorThrustCurvePoint,
  StagePreviewInput,
} from "@/api/propulsionPreview";

/**
 * J-R7.7.5.23 — Canard geometry TS → wire mapper.
 *
 * Since J-R7.8.4 the TS `CanardGeomSpec` is pure snake_case
 * (matching Python's `CanardGeomSpec`), so this helper is a near
 * identity. It stays as a single-purpose function because:
 *   - It enforces the all-finite invariant before the wire crossing
 *     (bails to null on partial authoring so the server doesn't have
 *     to 422 on NaN).
 *   - It documents the wire contract in one place — future fields
 *     get added here so the call site stays clean.
 */
function _canardGeomToWire(
  c: CanardGeomSpec | null | undefined,
): CanardGeomRequest | null {
  if (!c) return null;
  const fields = [
    c.root_chord_m,
    c.tip_chord_m,
    c.span_m,
    c.sweep_deg,
    c.thickness_m,
    c.position_from_tail_m,
  ];
  if (!fields.every((v) => typeof v === "number" && Number.isFinite(v))) {
    return null;
  }
  return {
    root_chord_m: c.root_chord_m,
    tip_chord_m: c.tip_chord_m,
    span_m: c.span_m,
    sweep_deg: c.sweep_deg,
    thickness_m: c.thickness_m,
    position_from_tail_m: c.position_from_tail_m,
  };
}

function _operatorCurveToWire(
  curve: OperatorThrustCurvePoint[] | null | undefined,
): NonNullable<StageOverrideRequest["thrust_profile"]> {
  return (curve ?? []).map((p) => {
    const mdot = Number(p.mdot_kg_s);
    return {
      t_s: Number(p.t_s),
      thrust_n: Number(p.thrust_N),
      ...(p.mdot_kg_s != null && Number.isFinite(mdot)
        ? { mdot_kg_s: mdot }
        : {}),
    };
  });
}

function _operatorCurveSummary(
  wireCurve: NonNullable<StageOverrideRequest["thrust_profile"]>,
  propMassKg: number,
): { burnTimeS: number; nominalThrustN: number | null; ispS: number | null } {
  if (wireCurve.length < 2) {
    return { burnTimeS: 0, nominalThrustN: null, ispS: null };
  }

  let impulseNs = 0;
  let consumedMassKg = 0;
  let physicallyValid = true;
  const hasMdot = wireCurve.some((p) => p.mdot_kg_s != null);
  const completeMdot = hasMdot && wireCurve.every((p) => p.mdot_kg_s != null);
  for (let i = 0; i < wireCurve.length - 1; i++) {
    const a = wireCurve[i]!;
    const b = wireCurve[i + 1]!;
    if (
      !Number.isFinite(a.t_s) ||
      !Number.isFinite(a.thrust_n) ||
      !Number.isFinite(b.t_s) ||
      !Number.isFinite(b.thrust_n) ||
      a.thrust_n < 0 ||
      b.thrust_n < 0
    ) {
      physicallyValid = false;
      break;
    }
    const dt = b.t_s - a.t_s;
    if (dt <= 0) {
      physicallyValid = false;
      break;
    }
    impulseNs += 0.5 * (a.thrust_n + b.thrust_n) * dt;
    if (completeMdot) {
      consumedMassKg += 0.5 * (Number(a.mdot_kg_s) + Number(b.mdot_kg_s)) * dt;
    }
  }

  const burnTimeS = wireCurve[wireCurve.length - 1]!.t_s - wireCurve[0]!.t_s;
  if (!physicallyValid || burnTimeS <= 0 || impulseNs <= 0) {
    return {
      burnTimeS: Number.isFinite(burnTimeS) ? Math.max(0, burnTimeS) : 0,
      nominalThrustN: null,
      ispS: null,
    };
  }

  return {
    burnTimeS,
    nominalThrustN: impulseNs / burnTimeS,
    ispS:
      completeMdot && consumedMassKg > 0
        ? impulseNs / (consumedMassKg * 9.80665)
        : propMassKg > 0
          ? impulseNs / (propMassKg * 9.80665)
          : null,
  };
}

function _extractStageOverride(
  s: StageSpec,
  idx: number,
  hasFollowingStage: boolean,
): StageOverrideRequest | null {
  const p: StagePreviewInput | null = s.propulsion ?? null;
  if (!p) return null;
  const dryMass = Number(p.dry_mass_kg);
  const propMass = Number(p.propellant_mass_kg);
  if (!Number.isFinite(dryMass) || dryMass <= 0) return null;
  if (!Number.isFinite(propMass) || propMass < 0) return null;
  // J-R7.11.2 Phase C — Per-kind thrust + Isp + burn extraction.
  //
  // Pre-J-R7.11.2 this function had only `solid` + `liquid` + `hybrid`
  // branches; ramjet/scramjet wizard authoring fell through with all
  // three scalars null, producing burn_time_s=0 + zero thrust =
  // simulator runs upper stage as inert. coast wasn't even an option
  // (StageKind didn't include it). This Phase C update adds all 5
  // kinds + coast, computing the kind-specific (thrust, Isp, burn)
  // tuple from the operator's per-kind panel:
  //
  //   solid:    use authored (nominal_thrust_N, isp_s, burn_time_s)
  //   liquid:   derive burn from m_dot=T/(g0·Isp) → propellant/m_dot
  //   hybrid:   leave nullable → server inherits catalog curve
  //   ramjet:   estimate avg thrust = ṁ·g0·Isp (mass-derived),
  //             burn = fuel_mass / ṁ
  //   scramjet: same approach with scramjet panel scalars
  //   coast:    thrust = 0, isp = 0, burn = 0 (passthrough stage)
  let burnTimeS = 0;
  let nominalThrustN: number | null = null;
  let ispS: number | null = null;
  // J-PROP.NOZZLE-EXIT — explicit nozzle exit area authored on the
  // Propulsion composer's solid panel. Forwarded verbatim so the
  // server's `_apply_stage_overrides` drives real thrust altitude
  // correction instead of back-deriving the area. null ⇒ inherit the
  // catalog stage's value; 0 ⇒ correction disabled (bit-exact legacy).
  let nozzleExitAreaM2: number | null = null;
  let nozzleExitPressurePa: number | null = null;
  let nozzleExitStationFromNoseM: number | null = null;
  const G0 = 9.80665;
  // Rule #31 — Dual-thrust SRM profile. When the operator enabled
  // dual-thrust on the solid panel, build an explicit time-thrust
  // curve with boost + sustain phases so the sim sees the two-phase
  // profile instead of a single scalar.
  let thrustProfile: StageOverrideRequest["thrust_profile"] = null;

  if (p.propulsion_mode === "table") {
    thrustProfile = _operatorCurveToWire(p.operator_thrust_curve);
    const summary = _operatorCurveSummary(thrustProfile, propMass);
    burnTimeS = summary.burnTimeS;
    nominalThrustN = summary.nominalThrustN;
    ispS = summary.ispS;
  } else if (p.kind === "solid" && p.solid) {
    burnTimeS = Number(p.solid.burn_time_s);
    nominalThrustN = Number.isFinite(p.solid.nominal_thrust_N)
      ? Number(p.solid.nominal_thrust_N)
      : null;
    ispS = Number.isFinite(p.solid.isp_s) ? Number(p.solid.isp_s) : null;

    if (
      p.solid.dual_thrust &&
      p.solid.boost_thrust_N != null &&
      p.solid.boost_thrust_N > 0 &&
      p.solid.boost_duration_s != null &&
      p.solid.boost_duration_s > 0 &&
      p.solid.sustain_thrust_N != null &&
      p.solid.sustain_thrust_N > 0 &&
      p.solid.sustain_duration_s != null &&
      p.solid.sustain_duration_s > 0
    ) {
      const bT = p.solid.boost_thrust_N;
      const bD = p.solid.boost_duration_s;
      const sT = p.solid.sustain_thrust_N;
      const sD = p.solid.sustain_duration_s;
      const ramp = 0.02;
      thrustProfile = [
        { t_s: 0, thrust_n: 0 },
        { t_s: ramp, thrust_n: bT },
        { t_s: bD, thrust_n: bT },
        { t_s: bD + ramp, thrust_n: sT },
        { t_s: bD + sD, thrust_n: sT },
        { t_s: bD + sD + ramp, thrust_n: 0 },
      ];
      burnTimeS = bD + sD + ramp;
    }
  } else if (p.kind === "liquid" && p.liquid) {
    // For liquid stages, fall back to a derived burn time from
    // propellant + mass-flow-via-thrust/Isp so the server can still
    // build a sensible curve. Wizard's liquid panel doesn't author
    // burn_time directly — it implies it via (mass, throttle, Isp).
    const isp = Number(p.liquid.isp_vac_s);
    const thrustVac = Number(p.liquid.nominal_thrust_vac_N);
    const throttle = Number.isFinite(p.liquid.throttle)
      ? Number(p.liquid.throttle)
      : 1.0;
    ispS = Number.isFinite(isp) ? isp : null;
    nominalThrustN = Number.isFinite(thrustVac) ? thrustVac * throttle : null;
    if (ispS && nominalThrustN && propMass > 0) {
      const mdot = nominalThrustN / (G0 * ispS);
      burnTimeS = mdot > 0 ? propMass / mdot : 0;
    }
  } else if (p.kind === "hybrid" && p.hybrid) {
    const isp = Number(p.hybrid.isp_vac_design_s);
    const oxFlow = Number(p.hybrid.max_ox_flow_kg_s);
    const of = Number(p.hybrid.of_design);
    ispS = Number.isFinite(isp) ? isp : null;
    // J-R7.11.2 — Derive avg thrust + burn from grain regression
    // scalars when available. Pre-J-R7.11.2 hybrid left both null
    // → server fell back to the catalog curve (works for booster
    // but missed every upper-stage hybrid). m_dot_total = ox_flow *
    // (1 + 1/OF); thrust = m_dot * Isp * g0; burn = propellant /
    // m_dot.
    if (
      ispS &&
      Number.isFinite(oxFlow) &&
      oxFlow > 0 &&
      Number.isFinite(of) &&
      of > 0
    ) {
      const mdotTotal = oxFlow * (1 + 1 / of);
      const thrustEst = mdotTotal * ispS * G0;
      if (thrustEst > 0 && propMass > 0) {
        nominalThrustN = thrustEst;
        burnTimeS = propMass / mdotTotal;
      }
    }
  } else if (p.kind === "ramjet" && p.ramjet) {
    // J-R7.11.2 — Ramjet: air-breathing thrust is condition-dependent
    // (Mach + altitude), but the wizard's panel scalars
    // (fuel_heat_of_combustion + fuel_mass + design_mach + throttle)
    // let us emit a steady-state mean-thrust estimate that's far
    // better than zero. The simulator's full ramjet model lives in
    // C++ (`propulsion_factory::simulate_ramjet_burn`); this
    // estimate gates the `stages_override` path until the C++ ramjet
    // model is wire-attached to per-stage overrides (Phase F).
    const fuelMass = Number(p.ramjet.fuel_mass_kg);
    const lhv = Number(p.ramjet.fuel_heat_of_combustion_J_per_kg);
    const throttle = Number.isFinite(p.ramjet.throttle)
      ? Number(p.ramjet.throttle)
      : 0.85;
    // Stoichiometric LHV-based Isp estimate: Isp ≈ sqrt(2*LHV*η_th)/g0
    // with η_th ≈ 0.30 for ramjet at design Mach. For kerosene
    // (LHV = 43e6 J/kg) this yields Isp ≈ 1190 s, which matches
    // textbook ramjet specific impulse (Mattingly Ch. 6).
    if (
      Number.isFinite(lhv) &&
      lhv > 0 &&
      Number.isFinite(fuelMass) &&
      fuelMass > 0
    ) {
      const ispEst = Math.sqrt(2 * lhv * 0.3) / G0;
      ispS = ispEst;
      // Burn time = fuel / m_dot. Without a free-stream we estimate
      // m_dot from the wizard's fuel-mass and a 30-s default burn
      // (later overridden if propulsion_factory ships a ramjet
      // override path). Conservative defaults — the operator can
      // refine via the C++ ramjet override in Phase F.
      burnTimeS = 30.0; // ramjet sustainer typical burn (Meteor: ~60-80s; conservative)
      const mdot = fuelMass / burnTimeS;
      nominalThrustN = mdot * ispS * G0 * throttle;
    }
  } else if (p.kind === "scramjet" && p.scramjet) {
    // J-R7.11.2 — Scramjet: same estimation pattern as ramjet but
    // with higher Isp ceiling (η_th ≈ 0.40 for design Mach 7+
    // operation per X-43 / X-51 flight data).
    const fuelMass = Number(p.scramjet.fuel_mass_kg);
    const lhv = Number(p.scramjet.fuel_heat_of_combustion_J_per_kg);
    const throttle = Number.isFinite(p.scramjet.throttle)
      ? Number(p.scramjet.throttle)
      : 0.9;
    if (
      Number.isFinite(lhv) &&
      lhv > 0 &&
      Number.isFinite(fuelMass) &&
      fuelMass > 0
    ) {
      const ispEst = Math.sqrt(2 * lhv * 0.4) / G0;
      ispS = ispEst;
      burnTimeS = 10.0; // X-43A flight: 10 s (scramjet endurance limit)
      const mdot = fuelMass / burnTimeS;
      nominalThrustN = mdot * ispS * G0 * throttle;
    }
  } else if (p.kind === "coast") {
    // An unpowered physical phase contributes no thrust. Its logical exit
    // condition is supplied later by the signed GNC command design.
    burnTimeS = 0;
    nominalThrustN = 0;
    ispS = 0;
  }
  // Nozzle geometry/pressure is orthogonal to the thrust-source mode. Keep
  // forwarding these fields for manual, catalog-curve, and operator-table
  // solid stages alike; otherwise switching to table mode silently discards
  // the editable nozzle values even though the card remains visible.
  if (p.kind === "solid" && p.solid) {
    nozzleExitAreaM2 =
      p.solid.nozzle_exit_area_m2 != null &&
      Number.isFinite(p.solid.nozzle_exit_area_m2) &&
      Number(p.solid.nozzle_exit_area_m2) >= 0
        ? Number(p.solid.nozzle_exit_area_m2)
        : null;
    nozzleExitPressurePa =
      p.solid.nozzle_exit_pressure_pa != null &&
      Number.isFinite(p.solid.nozzle_exit_pressure_pa) &&
      Number(p.solid.nozzle_exit_pressure_pa) > 0
        ? Number(p.solid.nozzle_exit_pressure_pa)
        : null;
    nozzleExitStationFromNoseM =
      p.solid.nozzle_exit_station_from_nose_m != null &&
      Number.isFinite(p.solid.nozzle_exit_station_from_nose_m) &&
      Number(p.solid.nozzle_exit_station_from_nose_m) >= 0
        ? Number(p.solid.nozzle_exit_station_from_nose_m)
        : null;
  }
  if (!Number.isFinite(burnTimeS) || burnTimeS < 0) burnTimeS = 0;
  // J-R7.7.5.23 — Per-stage fin authoring. Canard geometry travels on
  // the same envelope so the C++ side has full visibility into the
  // operator's Page 1.3 choices. `fin_location` carries the physical geometry;
  // signed Cnd/Cmd tables remain the sole control-force/moment sign authority.
  // `canard_geom` is honored only when
  // `fin_location in ('canard', 'both')`; otherwise null on the wire.
  const wantsCanard = s.finLocation === "canard" || s.finLocation === "both";
  // Rule #16 closure (Page 1.2 multi-stage per-stage length, 2026-05-24).
  //
  // The wizard's Page 1.2 multi-stage block writes `stage.length_m` when
  // the operator types into the per-stage length inputs. Pre-fix, the
  // value reached `buildRocket.ts` (3D viewer) and round-tripped through
  // `setStageLength → commit({length_m: totalStages})` (total auto-sync)
  // but was DROPPED at the wizard↔sim boundary because
  // `StageOverrideRequest` had no `length_m` field. Now we forward it
  // verbatim — null when the operator left the input blank or the catalog
  // omitted it, the authored value otherwise. The server's immediate
  // consumer is the length-sum consistency check in
  // `_apply_stage_overrides`; C++ post-separation `L_ref` wired in J-R7.31.8.
  const stageLenWire =
    typeof s.length_m === "number" &&
    Number.isFinite(s.length_m) &&
    s.length_m > 0
      ? s.length_m
      : null;
  const stageAero: AerodynamicsSpec | null = s.aerodynamics ?? null;
  const aeroTables = stageAero?.aeroTableOverrides ?? null;
  const hasDampingTable =
    aeroTables?.some((table) => table.kind === "damping_coeffs") ?? false;
  return {
    name: s.name || (idx === 0 ? "Booster" : `Stage ${idx + 1}`),
    mass_dry_kg: dryMass,
    mass_propellant_kg: propMass,
    burn_time_s: burnTimeS,
    nominal_thrust_n: nominalThrustN,
    isp_s: ispS,
    nozzle_exit_area_m2: nozzleExitAreaM2,
    nozzle_exit_pressure_pa: nozzleExitPressurePa,
    nozzle_exit_station_from_nose_m: nozzleExitStationFromNoseM,
    // Vehicle supplies physical stages only. The backend simulator factory
    // overlays the logical condition set after signed GNC is selected.
    separation_trigger: "Manual",
    separation_device:
      hasFollowingStage && s.separationDevice != null
        ? {
            enabled: s.separationDevice.enabled,
            thruster_count: s.separationDevice.thrusterCount,
            force_per_thruster_n: s.separationDevice.forcePerThrusterN,
            duration_s: s.separationDevice.durationS,
            axial_cant_deg: s.separationDevice.axialCantDeg,
            ring_station_from_nose_m:
              s.separationDevice.ringStationFromNoseM,
            ring_radius_m: s.separationDevice.ringRadiusM,
            clocking_offset_deg: s.separationDevice.clockingOffsetDeg,
          }
        : null,
    length_m: stageLenWire,
    fin_location: s.finLocation ?? null,
    fin_count:
      typeof s.finCount === "number" && Number.isFinite(s.finCount)
        ? s.finCount
        : null,
    fin_config: s.finConfig ?? null,
    fin_set_id: s.finSetId ?? null,
    canard_geom: wantsCanard ? _canardGeomToWire(s.canardGeom) : null,
    // Physical topology remains Vehicle authority.
    role: s.role ?? null,
    separation_mode: s.separationMode ?? null,
    // J-R7.11.4 Phase E — Per-stage mass authoring on the run wire.
    //
    // When the operator opens Page 1.6's per-stage tab and authors a
    // mass blob, ship it verbatim so `_apply_stage_overrides` can use
    // the authored inertia + CG instead of the slender-cylinder
    // heuristic. Single-stage rockets and un-authored stages emit
    // null (the legacy code path is bit-exact).
    //
    // @req SR-DSN-MULTISTAGE-MASS-001
    mass_properties:
      s.massProperties != null
        ? {
            wet: {
              mass_kg: s.massProperties.wet.mass_kg,
              cg_x_m: s.massProperties.wet.cg_x_m,
              inertia_kgm2: s.massProperties.wet.inertia_kgm2,
            },
            dry: {
              mass_kg: s.massProperties.dry.mass_kg,
              cg_x_m: s.massProperties.dry.cg_x_m,
              inertia_kgm2: s.massProperties.dry.inertia_kgm2,
            },
          }
        : null,
    // Rule #31 — Full propulsion spec for non-solid upper stages.
    // Stage 0 non-solid goes via the separate `propulsion_override`;
    // upper stages (idx > 0) carry the full StagePreviewInput here
    // so the server can pre-bake a real LiquidEngine / HybridEngine
    // instead of the scalar trapezoid approximation.
    //
    // J-CAT-CURVE-WIRE (2026-07-10) — Rule #34 / #100 / #101. A catalog-
    // backed solid stage declares `propulsion_mode === "curve"` with a
    // `thrust_curve_ref` (e.g. "Qabthah1/thrust_curve.csv"). Pre-fix this
    // builder IGNORED that mode and always flattened the motor to the
    // DISPLAY-ONLY scalar `nominal_thrust_n` (an average-thrust preview),
    // so the sim flew a constant-thrust trapezoid instead of the real
    // time-varying curve (apogee 207→240 m, turning a Qabthah1 HIT into a
    // ~590 m MISS on the Stage-4 / signed-run path — while GNC Live-Lab
    // still HIT because `buildSharedRunContext` returns null for single-
    // stage). Carrying the spec makes presets.py's solid+curve branch in
    // `_apply_stage_overrides` load the SAME CSV bytes the catalog preset
    // path loads (J-CAT-CURVE-REACH), converging the two sim paths. An
    // operator who authors an explicit table (`propulsion_mode === "table"`)
    // or a non-curve scalar is unaffected — the declared mode wins.
    propulsion_spec:
      p &&
      p.propulsion_mode !== "table" &&
      ((idx > 0 && p.kind !== "solid" && p.kind !== "coast") ||
        (p.kind === "solid" &&
          p.propulsion_mode === "curve" &&
          typeof p.thrust_curve_ref === "string" &&
          p.thrust_curve_ref.length > 0))
        ? p
        : null,
    // Rule #31 — Dual-thrust SRM explicit time-thrust curve.
    thrust_profile: thrustProfile,
    // Per-stage aero preset from Page 1.7 per-stage tab (Rule #16).
    // When the operator picks a different preset per stage, forward it
    // so the server builds a distinct AerodynamicsModel per stage.
    aero_preset: stageAero?.preset ?? null,
    // Coefficient-deck reference scale, deliberately independent from the
    // physical stage diameter. Null preserves catalog-native inheritance;
    // only an explicit operator edit becomes a differential override.
    reference_diameter_m: stageAero?.referenceDiameterM ?? null,
    reference_area_m2: stageAero?.referenceAreaM2 ?? null,
    sideslip_angle_policy: stageAero?.sideslipAnglePolicy ?? null,
    ca_angle_policy: stageAero?.caAnglePolicy ?? null,
    // The selected stage owns its coefficient decks.  Convert the persisted
    // camelCase authoring shape into the strict snake_case run contract here;
    // otherwise stage 2 looks saved/signed while runtime silently inherits its
    // catalog deck.
    aero_override:
      stageAero?.csvGrid != null
        ? {
            mach_axis: stageAero.csvGrid.machAxis,
            alpha_axis_deg: stageAero.csvGrid.alphaAxisDeg,
            ca: stageAero.csvGrid.ca,
            cn: stageAero.csvGrid.cn,
            cm: stageAero.csvGrid.cm,
            source_filename: stageAero.csvFilename,
          }
        : null,
    aero_table_overrides:
      aeroTables != null && aeroTables.length > 0
        ? aeroTables.map((table) => ({
            kind: table.kind,
            header: table.header,
            rows: table.rows,
            source_filename: table.sourceFilename,
          }))
        : null,
    aero_damping_units: hasDampingTable
      ? (stageAero?.dampingUnits ?? "per_radian")
      : null,
    // J-R7.AERO-CA-PERSTAGE (2026-05-23) — Per-stage CA multiplier
    // from Page 1.7 per-stage tab. Null ⇒ rocket-level scalar applies
    // (legacy bit-exact path). When set, overrides the rocket-level
    // value for THIS stage only. Closes
    // `MOCK_DEBT::wizard-per-stage-ca-multiplier`.
    //
    // The stage authoring blob (`s.aerodynamics`) is null for un-
    // authored stages — we forward null then so the per-stage swap
    // branch in presets.py falls back to the rocket-level value.
    ca_multiplier: stageAero?.caMultiplier ?? null,
    // J-R7.11.13c — Per-stage TPS authoring from Page 1.8 per-stage
    // tab. Closes `MOCK_DEBT::wire-per-stage-tps-ui-followup`.
    //
    // Pre-fix the per-stage thermal blob authored via
    // `usePerStageAuthoring<ThermalSpec>('thermal')` reached the draft
    // + survived /api/vehicles round-trip but was DROPPED here at the
    // run wire boundary. Every stage shared the rocket-level
    // (material, thickness) tuple even when the operator typed cork
    // for the booster and carbon-carbon for the warhead. Now the
    // authored blob travels on the wire and the per-stage ablation
    // swap block in presets.py
    // (`build_simulator_with_aero_report`) builds a distinct
    // AblationModel for THIS stage.
    //
    // Field-name conversion (camel ↔ snake) mirrors `mass_properties`
    // above. Un-authored stages emit null so the rocket-level
    // ablation scalars apply (bit-exact pre-J-R7.11.13c fallback).
    //
    // @req SR-DSN-MULTISTAGE-THERMAL-001 Rule #16
    thermal:
      s.thermal != null
        ? {
            enable_ablation: s.thermal.enableAblation,
            ablation_material: s.thermal.ablationMaterial,
            tps_thickness_mm: s.thermal.tpsThicknessMm,
            nose_radius_m: s.thermal.noseRadiusM,
          }
        : null,
  };
}

export function buildStagesOverride(
  draft: VehicleDraft,
): StageOverrideRequest[] | null {
  const stages = draft.stages;
  if (!Array.isArray(stages) || stages.length === 0) return null;
  // Rule #31 — Single-stage solid override. Until this fix, single-stage
  // solid drafts fell through to the catalog CSV because:
  //   * `composerStageToOverride` returns null for solid (by design)
  //   * `stages.length < 2` gate blocked stages_override
  // The operator authored thrust/Isp/burn on Page 1.3 but the sim used
  // catalog values. Now: any single-stage with non-default propulsion
  // emits a 1-element stages_override so the sim uses the wizard values.
  if (stages.length === 1) {
    const s = stages[0];
    if (!s?.propulsion || _isSolidDefault(s.propulsion)) return null;
    const entry = _extractStageOverride(s, 0, false);
    return entry ? [entry] : null;
  }
  // Rule #31 — Catalog clone override. Pre-fix, clones suppressed
  // stages_override entirely (`cloneSource → return null`), so any
  // propulsion/separation/mass edit the operator made on Page 1.3
  // was silently discarded at the wizard↔sim boundary. Now: if the
  // operator has edited ANY stage (propulsion differs from catalog
  // hydration defaults), we emit stages_override so the sim honours
  // the wizard's values. Unedited clones still use catalog SSOT
  // (every stage holds the hydrated catalog propulsion → all
  // extractions succeed → override reflects the catalog exactly →
  // bit-parity with the legacy path).
  const out: StageOverrideRequest[] = [];
  for (let i = 0; i < stages.length; i++) {
    const entry = _extractStageOverride(stages[i], i, i < stages.length - 1);
    if (entry === null) return null; // partial authoring → bail to catalog
    out.push(entry);
  }
  return out;
}

function _isSolidDefault(prop: StagePreviewInput): boolean {
  if (prop.kind !== "solid") return false;
  if (prop.propulsion_mode === "table") return false;
  if ((prop.operator_thrust_curve?.length ?? 0) > 0) return false;
  const s = prop.solid;
  if (!s) return true;
  return (
    s.nominal_thrust_N === 5_000 && s.isp_s === 240 && s.burn_time_s === 30
  );
}
