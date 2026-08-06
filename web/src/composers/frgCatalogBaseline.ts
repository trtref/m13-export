import type { FrgGainRational, RocketProperties } from "@/api/rockets";
import type { FrgParamsDraft, FrgPhaseGainsDraft } from "@/types/gnc";
import { FRG_PROFILE_SUPERSEDED_DRAFT_KEYS } from "@/composers/frgSurfaceContract";

export type FrgCatalogBaselineSource = Pick<
  RocketProperties,
  | "frg_gain_schedule"
  | "frg_control_profile"
  | "frg_terminal_guidance"
  | "frg_stage_machine"
  | "frg_saturation"
>;

const VEHICLE_BLOCK_LABELS = {
  frg_control_profile: "causal control profile",
  frg_terminal_guidance: "terminal guidance",
  frg_saturation: "saturation schedule",
} as const;

function cloneCatalogBlock<T>(value: T): T {
  if (Array.isArray(value)) {
    return value.map((entry) => cloneCatalogBlock(entry)) as T;
  }
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value).map(([key, entry]) => [
        key,
        cloneCatalogBlock(entry),
      ]),
    ) as T;
  }
  return value;
}

function assertFiniteArray(
  value: number[],
  phase: string,
  channel: string,
  part: "num" | "den",
): void {
  if (
    value.length === 0 ||
    value.some((coefficient) => !Number.isFinite(coefficient))
  ) {
    throw new Error(
      `Catalog FRG ${phase}.${channel}.${part} must contain finite coefficients.`,
    );
  }
}

function translateRational(
  target: FrgPhaseGainsDraft,
  phase: string,
  channel: "k_att" | "k_rate" | "k_int" | "k_roll",
  gain: FrgGainRational | null,
): void {
  if (gain === null) return;
  assertFiniteArray(gain.num, phase, channel, "num");
  assertFiniteArray(gain.den, phase, channel, "den");
  if (gain.den.every((coefficient) => coefficient === 0)) {
    throw new Error(`Catalog FRG ${phase}.${channel}.den cannot be all zero.`);
  }
  target[`${channel}_num`] = [...gain.num];
  target[`${channel}_den`] = [...gain.den];
}

function translatePhase(
  phase: string,
  source: NonNullable<
    NonNullable<RocketProperties["frg_gain_schedule"]>["phases"][string]
  >,
): FrgPhaseGainsDraft {
  if (!Number.isFinite(source.q_floor_pa) || source.q_floor_pa <= 0) {
    throw new Error(
      `Catalog FRG ${phase}.q_floor_pa must be finite and positive.`,
    );
  }
  if (source.form === "none") {
    return { form: "none", q_floor_pa: source.q_floor_pa };
  }

  // The catalog wire normalizes every gain to num(q̄)/den(q̄), including
  // legacy q-normalized scalars. Author the exact normalized expression in the
  // draft's rational shape so the run cannot reinterpret it as a scalar.
  const target: FrgPhaseGainsDraft = {
    form: "q_rational",
    q_floor_pa: source.q_floor_pa,
  };
  translateRational(target, phase, "k_att", source.k_att);
  translateRational(target, phase, "k_rate", source.k_rate);
  translateRational(target, phase, "k_int", source.k_int);
  translateRational(target, phase, "k_roll", source.k_roll);
  return target;
}

/**
 * Convert the complete vehicle-owned catalog FRG policy into the operator
 * draft schema. Mission-owned fields on `existing` are deliberately preserved.
 *
 * This operation is atomic: a missing/malformed vehicle block throws before a
 * draft is returned, so callers cannot publish a partial editable baseline.
 */
export function buildFrgCatalogBaseline(
  source: FrgCatalogBaselineSource,
  existing: FrgParamsDraft | null | undefined,
): FrgParamsDraft {
  for (const [key, label] of Object.entries(VEHICLE_BLOCK_LABELS)) {
    if (source[key as keyof FrgCatalogBaselineSource] == null) {
      throw new Error(
        `Catalog FRG ${label} is missing; baseline was not created.`,
      );
    }
  }

  const controlProfile = cloneCatalogBlock(source.frg_control_profile!);
  const baseline: FrgParamsDraft = { ...(existing ?? {}) };
  // The causal regime pages and the legacy phase table are alternative runtime
  // policies. A catalog fork must not publish both and imply that both are
  // tunable. Preserve the legacy table only for an explicitly disabled causal
  // profile.
  if (controlProfile.enabled) {
    if (Object.keys(controlProfile.regime_gains).length === 0) {
      throw new Error(
        "Catalog FRG causal profile has no regime gains; baseline was not created.",
      );
    }
    // The legacy phase table and these global fallbacks are all overwritten
    // every control tick by the active profile's per-phase pages. Carrying any
    // of them into an editable fork would create controls that can never
    // influence the run (Rule #111). `buildFrgRuntimeParams` strips the same
    // shared list again at the wire.
    for (const key of FRG_PROFILE_SUPERSEDED_DRAFT_KEYS) delete baseline[key];
  } else {
    const schedule = source.frg_gain_schedule;
    if (schedule == null) {
      throw new Error(
        "Catalog FRG legacy gain schedule is missing; baseline was not created.",
      );
    }
    const phases = Object.fromEntries(
      Object.entries(schedule.phases).map(([phase, page]) => [
        phase,
        translatePhase(phase, page),
      ]),
    );
    if (Object.keys(phases).length === 0) {
      throw new Error(
        "Catalog FRG gain schedule has no phases; baseline was not created.",
      );
    }
    baseline.phases = phases;
  }

  // The phase machine is OPTIONAL by runtime contract: absent (or inactive)
  // means the reserve core keeps mapping the primary FlightPhase estimator
  // (fused_reserve_loader._stage_machine_tuple, Rule #20). Publish it only when
  // the catalog ships one, so a vehicle without it does not gain a control that
  // authors nothing.
  const stageMachine = source.frg_stage_machine;
  return {
    ...baseline,
    control_profile: controlProfile,
    terminal: cloneCatalogBlock(source.frg_terminal_guidance!),
    ...(stageMachine == null
      ? {}
      : { stage_machine: cloneCatalogBlock(stageMachine) }),
    saturation: cloneCatalogBlock(source.frg_saturation!),
  };
}
