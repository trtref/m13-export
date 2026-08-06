/*
 * BoardEventBindingPackage v1.
 *
 * This is the hardware/release product that maps a reviewed FlightEventPlan to
 * signed hardware endpoints. It is not editable event intent and not a
 * replacement name for FlightExecutionPackage v2.
 */

export const BOARD_EVENT_BINDING_SCHEMA_VERSION =
  "m13.board-event-binding-package.v1" as const;

export type BoardEventEndpointRole = "pyro" | "propulsion-interface" | "motor";
export type BindingContinuityPolicy = "required" | "not_required";
export type BindingAcknowledgementPolicy = "required" | "not_expected";
export type BindingRefusalPolicy = "fail_closed" | "hold_and_report";

export interface BoundBoardEvent {
  event_id: string;
  event_type: "separate_stage" | "ignite_stage" | "fire_pyro" | "deploy_device";
  logical_capability_id: string;
  predicates: Array<Record<string, unknown>>;
  depends_on: string[];
  board_endpoint_id: string;
  component_instance_id: string;
  component_role: BoardEventEndpointRole;
  transport: string;
  driver_id: string;
  continuity: BindingContinuityPolicy;
  acknowledgement: BindingAcknowledgementPolicy;
  timeout_s: number;
  max_attempts: number;
  refusal_policy: BindingRefusalPolicy;
}

export interface BoardEventBindingPackage {
  schema_version: typeof BOARD_EVENT_BINDING_SCHEMA_VERSION;
  package_id: string;
  created_at: string;
  flight_event_plan_schema: "m13.flight-event-plan.v1";
  flight_event_plan_id: string;
  flight_event_plan_hash: string;
  flight_gnc_package_id: string;
  flight_gnc_package_hash: string;
  hardware_configuration_id: string;
  hardware_configuration_hash: string;
  firmware_sha256: string;
  board_component_id: string;
  board_profile: "mcu" | "linux" | "accelerated";
  event_bindings: BoundBoardEvent[];
}
