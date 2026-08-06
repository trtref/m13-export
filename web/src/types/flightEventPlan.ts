/*
 * Logical post-GNC event-plan contract.
 *
 * This file intentionally mirrors `m13.flight-event-plan.v1` only. It does not
 * model board pins, HAL endpoints, firmware hashes, vehicle physics, mission
 * targets, or GNC laws; those belong to other authorities.
 */

export const FLIGHT_EVENT_PLAN_SCHEMA_VERSION = "m13.flight-event-plan.v1" as const;
export const BOARD_EVENT_BINDING_SCHEMA_VERSION =
  "m13.board-event-binding-package.v1" as const;

export type FlightEventType =
  | "separate_stage"
  | "ignite_stage"
  | "fire_pyro"
  | "deploy_device";

export type FlightEventPredicateKind =
  | "flight_phase_entered"
  | "elapsed_since_event"
  | "gnc_fact"
  | "sensor_fact"
  | "operator_release";

export type FlightPhaseFact =
  | "standby"
  | "armed"
  | "boost"
  | "coast"
  | "terminal"
  | "free_flight";

export type GncRuntimeFact =
  | "guidance_ready"
  | "target_track_valid"
  | "seeker_lock_valid"
  | "navigation_solution_valid";

export type SensorRuntimeFact =
  | "continuity_ok"
  | "separation_confirmed"
  | "ignition_confirmed"
  | "deployment_confirmed";

export type AcknowledgementMode = "required" | "not_expected";
export type RefusalPolicy = "fail_closed" | "hold_and_report";

export type FlightEventPredicate =
  | {
      kind: "flight_phase_entered";
      producer: "flight_phase_manager";
      phase: FlightPhaseFact;
      dwell_s?: number;
    }
  | {
      kind: "elapsed_since_event";
      producer: "event_coordinator";
      event_id: string;
      min_elapsed_s: number;
    }
  | {
      kind: "gnc_fact";
      producer: "flight_gnc_runtime";
      fact: GncRuntimeFact;
    }
  | {
      kind: "sensor_fact";
      producer: "board_safety_monitor";
      fact: SensorRuntimeFact;
      dwell_s?: number;
    }
  | {
      kind: "operator_release";
      producer: "operations_gcs";
      release: "pre_t0_event_authorized";
    };

export interface EventParameterBound {
  parameter_id: string;
  unit: string;
  min_value: number;
  max_value: number;
}

export interface FlightEvent {
  event_id: string;
  event_type: FlightEventType;
  logical_capability_id: string;
  predicates: FlightEventPredicate[];
  depends_on?: string[];
  timeout_s: number;
  max_attempts?: number;
  acknowledgement?: AcknowledgementMode;
  refusal_policy?: RefusalPolicy;
  one_shot: true;
  parameter_bounds?: EventParameterBound[];
}

export interface FlightEventPlan {
  schema_version: typeof FLIGHT_EVENT_PLAN_SCHEMA_VERSION;
  plan_id: string;
  reviewed_with_flight_gnc_package_id: string;
  events: FlightEvent[];
  notes?: string | null;
}
