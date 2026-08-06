/**
 * Canonical HardwareCatalogV2 -> actuator-sizing WASM boundary.
 *
 * This composer owns no sizing formula and no physical fallbacks. It validates
 * SI-keyed capability facts from `HardwareComponentV2`, combines them with the
 * current vehicle/GNC demand, and dispatches `evaluate_actuator_match`.
 * Incomplete physical data stays explicit; zero crosses the WASM boundary only
 * where the C++ ABI defines it as the canonical design-policy sentinel.
 *
 * @req SR-DSN-AUTH-001 SR-DSN-AUTH-002 SR-DSN-AUTH-003
 */
import { getJihadCore } from "@/lib/wasm/jihad-core";
import type {
  ActuatorCapability,
  ActuatorSizingOptions,
  ActuatorSizingResult,
  JihadCoreModule,
} from "@/lib/wasm/types";
import {
  ActuatorMatchVerdict,
  defaultActuatorSizingOptions,
} from "@/lib/wasm/types";
import type {
  HardwareComponentV2,
  StatValue,
} from "@/types/hardwareConfiguration";

let _core: JihadCoreModule | null = null;
let _coreReady: Promise<JihadCoreModule> | null = null;

function ensureCore(): Promise<JihadCoreModule> {
  if (_core) return Promise.resolve(_core);
  if (_coreReady) return _coreReady;
  _coreReady = getJihadCore().then((module) => {
    _core = module;
    return module;
  });
  return _coreReady;
}

export type ActuatorSizingFactKey =
  | "torque_max_Nm"
  | "rate_max_dps"
  | "delta_max_deg"
  | "model_order"
  | "tau_servo_s"
  | "wn_rad_s"
  | "hinge_moment_Nm"
  | "autopilot_bandwidth_hz"
  | "torque_safety_factor"
  | "bandwidth_ratio"
  | "runtime_status"
  | "category";

export interface ActuatorSizingFactIssue {
  fact: ActuatorSizingFactKey;
  reason: "missing" | "invalid";
}

export interface ReadyActuatorSizingInput {
  status: "ready";
  componentId: string;
  capability: ActuatorCapability;
  options: ActuatorSizingOptions;
}

export interface UnavailableActuatorSizingInput {
  status: "unavailable";
  componentId: string | null;
  issues: ActuatorSizingFactIssue[];
}

export type PreparedActuatorSizingInput =
  | ReadyActuatorSizingInput
  | UnavailableActuatorSizingInput;

/** Vehicle/GNC-owned inputs used to grade one catalogued actuator. */
export interface ActuatorSizingDemand {
  hinge_moment_Nm: StatValue | null | undefined;
  control_bandwidth_hz?: StatValue | null;
  torque_safety_factor?: StatValue | null;
  bandwidth_ratio?: StatValue | null;
}

type NumericFact =
  | { status: "ready"; value: number }
  | { status: "unavailable" };

function parseFiniteNumber(raw: StatValue | undefined): number | null {
  if (raw === undefined) return null;
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
  const normalized = raw.trim();
  if (
    normalized === "" ||
    !/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(normalized)
  ) {
    return null;
  }
  const parsed = Number(normalized);
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * Prepare the complete, explicit C++ input from a canonical catalog component
 * plus current vehicle/GNC demand. Capability facts belong to the hardware
 * catalog; a vehicle-dependent hinge moment must never be copied into it.
 */
export function prepareActuatorSizingInput(
  component: HardwareComponentV2 | null | undefined,
  demand: ActuatorSizingDemand | null | undefined,
): PreparedActuatorSizingInput {
  if (!component) {
    return {
      status: "unavailable",
      componentId: null,
      issues: [{ fact: "category", reason: "missing" }],
    };
  }

  const issues: ActuatorSizingFactIssue[] = [];
  if (component.category !== "fin-actuator") {
    issues.push({ fact: "category", reason: "invalid" });
  }
  if (component.runtime_status !== "available") {
    issues.push({ fact: "runtime_status", reason: "invalid" });
  }

  const readPositive = (
    fact: ActuatorSizingFactKey,
    raw: StatValue | null | undefined = component.stats[fact],
  ): NumericFact => {
    if (
      raw === undefined ||
      raw === null ||
      (typeof raw === "string" && raw.trim() === "")
    ) {
      issues.push({ fact, reason: "missing" });
      return { status: "unavailable" };
    }
    const value = parseFiniteNumber(raw);
    if (value === null || value <= 0) {
      issues.push({ fact, reason: "invalid" });
      return { status: "unavailable" };
    }
    return { status: "ready", value };
  };

  const torque = readPositive("torque_max_Nm");
  const rate = readPositive("rate_max_dps");
  const deflection = readPositive("delta_max_deg");
  const hingeMoment = readPositive("hinge_moment_Nm", demand?.hinge_moment_Nm);

  // Zero is an explicit ABI sentinel for the canonical C++ defaults. These
  // are design-policy values, not missing actuator capability facts.
  const defaultOptions = defaultActuatorSizingOptions();
  const readOptionalPolicy = (
    fact: ActuatorSizingFactKey,
    raw: StatValue | null | undefined,
    fallback: number,
  ): NumericFact => {
    if (raw === undefined || raw === null) {
      return { status: "ready", value: fallback };
    }
    if (typeof raw === "string" && raw.trim() === "") {
      issues.push({ fact, reason: "invalid" });
      return { status: "unavailable" };
    }
    const value = parseFiniteNumber(raw);
    if (value === null || value < 0) {
      issues.push({ fact, reason: "invalid" });
      return { status: "unavailable" };
    }
    return { status: "ready", value };
  };
  const controlBandwidth = readOptionalPolicy(
    "autopilot_bandwidth_hz",
    demand?.control_bandwidth_hz,
    defaultOptions.control_bandwidth_hz,
  );
  const torqueSafetyFactor = readOptionalPolicy(
    "torque_safety_factor",
    demand?.torque_safety_factor,
    defaultOptions.torque_safety_factor,
  );
  const bandwidthRatio = readOptionalPolicy(
    "bandwidth_ratio",
    demand?.bandwidth_ratio,
    defaultOptions.bandwidth_ratio,
  );

  const modelOrderRaw = component.stats.model_order;
  const modelOrder = parseFiniteNumber(modelOrderRaw);
  if (
    modelOrderRaw === undefined ||
    (typeof modelOrderRaw === "string" && modelOrderRaw.trim() === "")
  ) {
    issues.push({ fact: "model_order", reason: "missing" });
  } else if (modelOrder !== 1 && modelOrder !== 2) {
    issues.push({ fact: "model_order", reason: "invalid" });
  }

  let tauServo = 0;
  let naturalFrequency = 0;
  if (modelOrder === 1) {
    const tau = readPositive("tau_servo_s");
    if (tau.status === "ready") tauServo = tau.value;
  } else if (modelOrder === 2) {
    const frequency = readPositive("wn_rad_s");
    if (frequency.status === "ready") naturalFrequency = frequency.value;
  }

  if (
    issues.length > 0 ||
    torque.status !== "ready" ||
    rate.status !== "ready" ||
    deflection.status !== "ready" ||
    hingeMoment.status !== "ready" ||
    controlBandwidth.status !== "ready" ||
    torqueSafetyFactor.status !== "ready" ||
    bandwidthRatio.status !== "ready" ||
    (modelOrder !== 1 && modelOrder !== 2)
  ) {
    return {
      status: "unavailable",
      componentId: component.id,
      issues,
    };
  }

  return {
    status: "ready",
    componentId: component.id,
    capability: {
      torque_max_Nm: torque.value,
      rate_max_dps: rate.value,
      delta_max_deg: deflection.value,
      model_order: modelOrder,
      // The inactive dynamics representation is the C++ contract's explicit
      // not-applicable sentinel, never a substituted physical measurement.
      tau_servo_s: tauServo,
      wn_rad_s: naturalFrequency,
      id: component.id,
    },
    options: {
      hinge_moment_Nm: hingeMoment.value,
      control_bandwidth_hz: controlBandwidth.value,
      torque_safety_factor: torqueSafetyFactor.value,
      bandwidth_ratio: bandwidthRatio.value,
    },
  };
}

function hasCompleteEngineInput(
  capability: ActuatorCapability | null,
  options: ActuatorSizingOptions | null,
): capability is ActuatorCapability {
  if (!capability || !options) return false;
  const positiveValues = [
    capability.torque_max_Nm,
    capability.rate_max_dps,
    capability.delta_max_deg,
    options.hinge_moment_Nm,
  ];
  if (positiveValues.some((value) => !Number.isFinite(value) || value <= 0))
    return false;
  const defaultablePolicyValues = [
    options.control_bandwidth_hz,
    options.torque_safety_factor,
    options.bandwidth_ratio,
  ];
  if (
    defaultablePolicyValues.some(
      (value) => !Number.isFinite(value) || value < 0,
    )
  )
    return false;
  if (capability.model_order === 1) {
    return (
      Number.isFinite(capability.tau_servo_s) && capability.tau_servo_s > 0
    );
  }
  if (capability.model_order === 2) {
    return Number.isFinite(capability.wn_rad_s) && capability.wn_rad_s > 0;
  }
  return false;
}

/** Dispatch synchronously only after warm-up and with a complete input. */
export function evaluateActuatorSizingSync(
  capability: ActuatorCapability | null,
  options: ActuatorSizingOptions | null,
): ActuatorSizingResult | null {
  if (!_core || !options || !hasCompleteEngineInput(capability, options))
    return null;
  return normalizeActuatorSizingResult(
    _core.evaluate_actuator_match(capability, options),
  );
}

/** Await the canonical WASM module, then normalize its Embind enum objects. */
export async function evaluateActuatorSizing(
  capability: ActuatorCapability | null,
  options: ActuatorSizingOptions | null,
): Promise<ActuatorSizingResult | null> {
  if (!options || !hasCompleteEngineInput(capability, options)) return null;
  const core = await ensureCore();
  return normalizeActuatorSizingResult(
    core.evaluate_actuator_match(capability, options),
  );
}

export function warmUpActuatorSizing(): Promise<void> {
  return ensureCore().then(() => undefined);
}

/**
 * Embind exposes C++ enum fields as enum-handle objects (`{ value: 2 }`),
 * whereas the generated TypeScript mirror uses numeric enum values. Collapse
 * that representation exactly once at the WASM boundary. An unknown shape is
 * a schema-parity failure and must surface loudly instead of becoming an
 * `undefined` translation key in the operator UI.
 */
function normalizeVerdict(raw: unknown): ActuatorMatchVerdict {
  const value =
    typeof raw === "number"
      ? raw
      : typeof raw === "object" &&
          raw !== null &&
          "value" in raw &&
          typeof raw.value === "number"
        ? raw.value
        : Number.NaN;

  switch (value) {
    case ActuatorMatchVerdict.Pass:
    case ActuatorMatchVerdict.Warn:
    case ActuatorMatchVerdict.Fail:
    case ActuatorMatchVerdict.NotEvaluated:
      return value;
    default:
      throw new TypeError(
        `Invalid ActuatorMatchVerdict from WASM: ${String(value)}`,
      );
  }
}

function normalizeActuatorSizingResult(
  raw: ActuatorSizingResult,
): ActuatorSizingResult {
  const wire = raw as unknown as Record<string, unknown>;
  return {
    required_torque_Nm: raw.required_torque_Nm,
    required_rate_dps: raw.required_rate_dps,
    required_bandwidth_hz: raw.required_bandwidth_hz,
    actuator_bandwidth_hz: raw.actuator_bandwidth_hz,
    torque_margin: raw.torque_margin,
    rate_margin: raw.rate_margin,
    bandwidth_margin: raw.bandwidth_margin,
    torque_verdict: normalizeVerdict(wire.torque_verdict),
    rate_verdict: normalizeVerdict(wire.rate_verdict),
    bandwidth_verdict: normalizeVerdict(wire.bandwidth_verdict),
    overall_verdict: normalizeVerdict(wire.overall_verdict),
    torque_undersized: raw.torque_undersized,
    rate_undersized: raw.rate_undersized,
    bandwidth_undersized: raw.bandwidth_undersized,
  };
}

export function verdictTone(
  v: ActuatorMatchVerdict,
): "success" | "warning" | "danger" | "muted" {
  switch (v) {
    case ActuatorMatchVerdict.Pass:
      return "success";
    case ActuatorMatchVerdict.Warn:
      return "warning";
    case ActuatorMatchVerdict.Fail:
      return "danger";
    case ActuatorMatchVerdict.NotEvaluated:
      return "muted";
    default:
      throw new TypeError(`Invalid actuator verdict: ${String(v)}`);
  }
}

export function verdictLabel(v: ActuatorMatchVerdict): string {
  switch (v) {
    case ActuatorMatchVerdict.Pass:
      return "pass";
    case ActuatorMatchVerdict.Warn:
      return "warn";
    case ActuatorMatchVerdict.Fail:
      return "fail";
    case ActuatorMatchVerdict.NotEvaluated:
      return "not_evaluated";
    default:
      throw new TypeError(`Invalid actuator verdict: ${String(v)}`);
  }
}

export type { ActuatorCapability, ActuatorSizingOptions, ActuatorSizingResult };
export { ActuatorMatchVerdict };
