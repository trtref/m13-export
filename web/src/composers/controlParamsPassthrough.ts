import type { ControlParamsRequest } from "@/api/sim";

/**
 * Project the catalog/scenario `control.params` bag onto the run wire.
 *
 * The bag is intentionally dynamic because it mirrors Python
 * `ControlParams`, but only JSON values accepted by that contract may cross
 * this boundary. In particular, booleans are first-class policy values (for
 * example `alt_hold_direct_fin_output`) and must not be mistaken for invalid
 * non-numeric tuning.
 */
export function sanitizeControlParamsPassthrough(
  raw: unknown,
): ControlParamsRequest | null {
  if (raw == null || typeof raw !== "object" || Array.isArray(raw)) return null;

  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(raw)) {
    if (typeof value === "boolean") {
      out[key] = value;
    } else if (typeof value === "number" && Number.isFinite(value)) {
      out[key] = value;
    } else if (
      Array.isArray(value) &&
      value.length > 0 &&
      value.every((item) => typeof item === "number" && Number.isFinite(item))
    ) {
      out[key] = [...value];
    }
  }

  return Object.keys(out).length > 0 ? (out as ControlParamsRequest) : null;
}
