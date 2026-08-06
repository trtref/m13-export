# R7-006 — FlightEventPlan authority boundary

Status: accepted for Phase 1 contract work.

## Context

`FlightExecutionPackage v2` mixed three concerns in one post-GNC surface:
physical phase policy, hardware endpoints, and logical event intent. That made
the interface after GNC look like a second flight-program editor instead of the
small surface the operator actually needs for intermittent events.

The replacement must support many rocket shapes and both simulation and flight,
but it must not copy plant truth, guidance laws, or board wiring into the event
authoring page.

## Decision

Define `FlightEventPlan` as a logical, ground-side, reviewed plan:

- it names discrete event intents such as separation, ignition, pyro, and
  deployment;
- it references typed predicates produced by other authorities;
- it carries ordering, timeout, acknowledgement, refusal, and bounded
  operational parameters;
- it does not carry phase state, GNC law, vehicle timing, board profile,
  firmware hash, HAL endpoint, pin, channel, launch site, or target.

The board-facing object is a later
`m13.board-event-binding-package.v1`, produced by Hardware/Release from a
reviewed `FlightEventPlan`, signed hardware configuration, firmware identity,
and evidence. Phase 1 intentionally does not wire runtime loading.

## Reference-system lessons

From `simulator_2 - mex 397_v3.1`, keep the simplicity: events are explicit
intent, not a full mission program. Do not copy simulator plant access, because
Rule #112 forbids plant truth from becoming flight authority.

From `GNC_STM - نسخة`, keep the bounded runtime instinct: a small deterministic
set of event types and predicates. Do not copy board-global assumptions or
hard-coded channel mappings into the logical plan; those belong to the later
hardware binding package.

## Consequences

The UI after GNC should become understandable because it only answers:
what discrete event may happen, under which typed facts, and what bounds are
available for the later operational mission. Anything about vehicle physics,
GNC control, flight phases, board endpoints, firmware, or real mission target is
rejected before it can become part of this contract.
