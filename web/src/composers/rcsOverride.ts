import type { RcsOverrideRequest } from "@/api/sim";
import type { ActuatorSubsystems, AllocationBackend } from "@/types/gnc";

/** Block UI run paths whose allocator command cannot reach a plant consumer. */
export function assertAllocationPlantRealizable(
  allocationBackend: AllocationBackend | null | undefined,
  actuators: ActuatorSubsystems | null | undefined,
  activeSteeringCommand: boolean,
): void {
  if (allocationBackend === "tvc") {
    throw new Error(
      "TVC gimbal commands are not consumed by the simulator thrust plant",
    );
  }
  if (
    allocationBackend === "ballistic-passthrough" &&
    activeSteeringCommand
  ) {
    throw new Error(
      "A passive ballistic allocator would discard the active guidance/control steering command",
    );
  }
  if (allocationBackend === "rcs" || allocationBackend === "blended") {
    if (actuators?.hasRCS !== true || !actuators.rcsConfig) {
      throw new Error(
        `${allocationBackend} allocation requires an enabled RCS plant model`,
      );
    }
    if (actuators.rcsConfig.thrusters.length !== 6) {
      throw new Error(
        `${allocationBackend} allocation requires exactly 6 RCS thrusters ` +
          `(±roll, ±pitch, ±yaw); received ${actuators.rcsConfig.thrusters.length}`,
      );
    }
  }
}

/**
 * Canonical Stage-3/Stage-4 projection of the authored RCS plant model.
 *
 * `hasRCS=true` is a physical claim, so a missing config fails before network
 * dispatch.  The native RCS allocator has a fixed six-command vector; when it
 * is selected, accepting any other array size would create a command/plant
 * mismatch at the C++ boundary.
 */
export function buildRcsOverrideForRun(
  actuators: ActuatorSubsystems | null | undefined,
  allocationBackend: AllocationBackend | null | undefined,
): RcsOverrideRequest | null {
  if (actuators?.hasRCS !== true) return null;
  const rcs = actuators.rcsConfig;
  if (!rcs) {
    throw new Error("RCS is enabled but its thruster/tank model is missing");
  }
  if (rcs.thrusters.length === 0) {
    throw new Error("RCS is enabled but its thruster array is empty");
  }
  if (
    (allocationBackend === "rcs" || allocationBackend === "blended") &&
    rcs.thrusters.length !== 6
  ) {
    throw new Error(
      `${allocationBackend} allocation requires exactly 6 RCS thrusters ` +
        `(±roll, ±pitch, ±yaw); received ${rcs.thrusters.length}`,
    );
  }
  return {
    thrusters: rcs.thrusters.map((thruster) => ({
      name: thruster.name,
      direction_body: thruster.direction_body,
      position_body: thruster.position_body,
      nominal_thrust_N: thruster.nominal_thrust_N,
      specific_impulse_s: thruster.specific_impulse_s,
      min_pulse_width_s: thruster.min_pulse_width_s,
    })),
    config: {
      tank_volume_m3: rcs.tank_volume_m3,
      tank_temperature_K: rcs.tank_temperature_K,
      regulator_pressure_Pa: rcs.regulator_pressure_Pa,
      shutoff_pressure_Pa: rcs.shutoff_pressure_Pa,
      gamma_adiabatic: rcs.gamma_adiabatic,
    },
    initial_propellant_mass_kg: rcs.initial_propellant_mass_kg,
  };
}
