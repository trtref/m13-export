import type {
  GncDiscreteCommandsSpec,
  GncStageTransitionCommand,
} from "@/types/gnc";
const SCHEMA_VERSION = "m13.gnc-discrete-commands.v2" as const;
const MAX_STAGE_BOUNDARIES = 31;

type VehicleStageTopology = Readonly<{
  stages: readonly unknown[];
}>;

// System GNC baseline for an uninitialized sequential stage boundary. The
// policy is topology-derived and vehicle-independent; an authored/signed GNC
// command always wins over this editable starting point.
export const DEFAULT_GNC_DISCRETE_COMMAND_POLICY = Object.freeze({
  minimumStageElapsedS: 5,
  dynamicPressureBelowPa: 3_000,
  elapsedTimeAtLeastS: 80,
  verticalVelocityBelowMS: 0,
  stopControlToBeltS: 0.03,
  beltToPushS: 0.05,
  pushToSeparationS: 0,
  ignitionDelayS: 0.226,
});

function deriveBoundary(
  _draft: VehicleStageTopology,
  stageIndex: number,
): GncStageTransitionCommand {
  return {
    stageNumber: stageIndex + 1,
    separationTrigger: "condition_set",
    conditions: {
      operator: "any",
      minimumStageElapsedS:
        DEFAULT_GNC_DISCRETE_COMMAND_POLICY.minimumStageElapsedS,
      dynamicPressureBelowPa:
        DEFAULT_GNC_DISCRETE_COMMAND_POLICY.dynamicPressureBelowPa,
      elapsedTimeAtLeastS:
        DEFAULT_GNC_DISCRETE_COMMAND_POLICY.elapsedTimeAtLeastS,
      verticalVelocityBelowMS:
        DEFAULT_GNC_DISCRETE_COMMAND_POLICY.verticalVelocityBelowMS,
      burnoutEnabled: false,
    },
    sequence: {
      stopControlToBeltS:
        DEFAULT_GNC_DISCRETE_COMMAND_POLICY.stopControlToBeltS,
      beltToPushS: DEFAULT_GNC_DISCRETE_COMMAND_POLICY.beltToPushS,
      pushToSeparationS:
        DEFAULT_GNC_DISCRETE_COMMAND_POLICY.pushToSeparationS,
    },
    ignitionDelayS: DEFAULT_GNC_DISCRETE_COMMAND_POLICY.ignitionDelayS,
  };
}

export function gncDiscreteCommandsAreUninitialized(
  spec: GncDiscreteCommandsSpec | null,
  draft: VehicleStageTopology,
): boolean {
  if (spec === null) return true;
  const expectedBoundaries = Math.max(0, draft.stages.length - 1);
  return expectedBoundaries > 0 && spec.transitions.length === 0;
}

/** Upgrade only the legacy absent/empty representation; never overwrite edits. */
export function initializeGncDiscreteCommands(
  spec: GncDiscreteCommandsSpec | null,
  draft: VehicleStageTopology,
): GncDiscreteCommandsSpec {
  return gncDiscreteCommandsAreUninitialized(spec, draft)
    ? deriveGncDiscreteCommands(draft)
    : spec!;
}

/** Seed a complete logical command design from the current vehicle topology. */
export function deriveGncDiscreteCommands(
  draft: VehicleStageTopology,
): GncDiscreteCommandsSpec {
  const stageCount = Math.min(
    Array.isArray(draft.stages) ? draft.stages.length : 0,
    MAX_STAGE_BOUNDARIES + 1,
  );
  return {
    schemaVersion: SCHEMA_VERSION,
    transitions: Array.from(
      { length: Math.max(0, stageCount - 1) },
      (_, index) => deriveBoundary(draft, index),
    ),
  };
}

function assertCommand(command: GncStageTransitionCommand, index: number): void {
  if (command.stageNumber !== index + 1) {
    throw new Error(
      `Discrete command boundary ${index + 1} must target stage ${index + 1}.`,
    );
  }
  if (
    !Number.isFinite(command.ignitionDelayS) ||
    command.ignitionDelayS < -30 ||
    command.ignitionDelayS > 600
  ) {
    throw new Error(
      `Stage ${command.stageNumber} ignition delay must be within -30..600 s.`,
    );
  }
  if (command.separationTrigger === "condition_set") {
    if (command.conditions === null || command.sequence === null) {
      throw new Error(
        `Stage ${command.stageNumber} condition-set separation requires conditions and sequence.`,
      );
    }
    const c = command.conditions;
    if (c.operator !== "any") {
      throw new Error(`Stage ${command.stageNumber} conditions must use ANY semantics.`);
    }
    if (
      !Number.isFinite(c.minimumStageElapsedS) ||
      c.minimumStageElapsedS < 0 ||
      c.minimumStageElapsedS > 600
    ) {
      throw new Error(`Stage ${command.stageNumber} arm inhibit must be within 0..600 s.`);
    }
    const thresholds = [
      c.dynamicPressureBelowPa,
      c.elapsedTimeAtLeastS,
      c.verticalVelocityBelowMS,
    ];
    if (!c.burnoutEnabled && thresholds.every((value) => value === null)) {
      throw new Error(`Stage ${command.stageNumber} requires at least one separation condition.`);
    }
    if (
      c.dynamicPressureBelowPa !== null &&
      (!Number.isFinite(c.dynamicPressureBelowPa) ||
        c.dynamicPressureBelowPa < 0 ||
        c.dynamicPressureBelowPa > 10_000_000)
    ) {
      throw new Error(`Stage ${command.stageNumber} qbar threshold is invalid.`);
    }
    if (
      c.elapsedTimeAtLeastS !== null &&
      (!Number.isFinite(c.elapsedTimeAtLeastS) ||
        c.elapsedTimeAtLeastS <= 0 ||
        c.elapsedTimeAtLeastS > 86_400)
    ) {
      throw new Error(`Stage ${command.stageNumber} elapsed-time threshold is invalid.`);
    }
    if (
      c.verticalVelocityBelowMS !== null &&
      (!Number.isFinite(c.verticalVelocityBelowMS) ||
        c.verticalVelocityBelowMS < -20_000 ||
        c.verticalVelocityBelowMS > 20_000)
    ) {
      throw new Error(`Stage ${command.stageNumber} vertical-velocity threshold is invalid.`);
    }
  } else if (command.conditions !== null) {
    throw new Error(
      `Stage ${command.stageNumber} ${command.separationTrigger} separation must not carry conditions.`,
    );
  }
  if (command.separationTrigger === "manual") {
    if (command.sequence !== null) {
      throw new Error(`Stage ${command.stageNumber} manual separation must not carry a sequence.`);
    }
    return;
  }
  if (command.sequence === null) {
    throw new Error(`Stage ${command.stageNumber} automatic separation requires a sequence.`);
  }
  for (const [name, value] of Object.entries(command.sequence)) {
    if (!Number.isFinite(value) || value < 0 || value > 60) {
      throw new Error(`Stage ${command.stageNumber} ${name} must be within 0..60 s.`);
    }
  }
}

/** Fail loud when a GNC command design no longer matches Vehicle topology. */
export function assertGncDiscreteCommandsMatchVehicle(
  spec: GncDiscreteCommandsSpec | null,
  draft: VehicleStageTopology,
): asserts spec is GncDiscreteCommandsSpec {
  if (spec === null) {
    throw new Error(
      "GNC discrete commands are not configured. Open Discrete Commands or fork the legacy signed GNC artifact.",
    );
  }
  if (spec.schemaVersion !== SCHEMA_VERSION) {
    throw new Error(`Unsupported discrete-command schema: ${spec.schemaVersion}`);
  }
  if (!Array.isArray(spec.transitions)) {
    throw new Error("GNC discrete commands require a transitions array.");
  }
  const expectedBoundaries = Math.max(0, draft.stages.length - 1);
  if (spec.transitions.length !== expectedBoundaries) {
    throw new Error(
      `GNC discrete commands describe ${spec.transitions.length} stage boundaries, ` +
        `but Vehicle Design requires ${expectedBoundaries}. Re-sync the command design.`,
    );
  }
  spec.transitions.forEach((command, index) => {
    assertCommand(command, index);
  });
}

/**
 * Resolve the execution wire without mutating the GNC artifact.
 *
 * Editable drafts may still carry the pre-v2 null/empty representation when
 * a run is assembled outside the Stage 3 page.  They receive the same typed
 * vehicle-derived seed shown by the editor.  A signed artifact is immutable:
 * absence remains a fail-loud migration error and requires an explicit fork.
 */
export function resolveGncDiscreteCommandsForRun(
  spec: GncDiscreteCommandsSpec | null,
  draft: VehicleStageTopology,
  signed: boolean,
): GncDiscreteCommandsSpec {
  const resolved = signed ? spec : initializeGncDiscreteCommands(spec, draft);
  assertGncDiscreteCommandsMatchVehicle(resolved, draft);
  return resolved;
}
