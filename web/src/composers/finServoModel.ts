// SPDX-License-Identifier: Apache-2.0

import type { ActuatorOverrideRequest } from "@/api/sim";
import type {
  FinServoModelSource,
  FinServoModelSpec,
} from "@/types/gnc";

/**
 * Backward-compatible source migration for pre-source persisted drafts.
 * Existing numbers are never changed; an unmarked model is operator-authored
 * rather than falsely attributed to a catalog.
 */
export function effectiveFinServoSource(
  model: FinServoModelSpec | null | undefined,
): FinServoModelSource {
  return model?.source === "catalog" ||
    model?.source === "ideal" ||
    model?.source === "custom"
    ? model.source
    : "custom";
}

/**
 * Canonical Stage-3 fin-servo draft -> simulation wire projection.
 * Both the Live Lab request builder and useSimStore use this helper so the
 * source selector cannot diverge between run paths.
 */
export function finServoModelToActuatorOverride(
  model: FinServoModelSpec | null | undefined,
): ActuatorOverrideRequest | null {
  if (model == null) return null;
  return {
    kind: effectiveFinServoSource(model) === "ideal" ? "ideal" : "first_order",
    tau_servo_s: model.tauServoS,
    delta_max_deg: model.deltaMaxDeg,
    delta_min_deg: model.deltaMinDeg,
    rate_max_dps: model.rateMaxDps,
  };
}
