# JIHAD — Safety Case (v3)

<!-- @req SR-DOC-SAFETY-CASE-002 -->
<!-- @req SR-SAF-001 -->

> **Document ID**: JIHAD-SAF-001
> **Version**: 3.0
> **Date**: 2026-08-03
> **Supersedes**: v2.0 (2026-05-17) and v1.0 (2026-05-07)
> **References**: `SRS.yaml`, `FAILURE_MATRIX.yaml`, `GROUND_TEST_PLAN.md`, `PENDING_PLAN.md`
> **Status**: unsigned scaffold; it is not flight-release evidence.

## 0. v3 scope correction

The executable architecture has **no post-launch stop authority**. It exposes
neither an operator command nor an autonomous state transition that stops or
redirects an active flight. The launch decision boundary is the final pad
release: countdown cancellation, disarming, and launch inhibition remain valid
only while the vehicle is still on the pad.

FDIR in this document means fault detection, isolation, and recovery. Its
permitted post-launch effects are health-state changes, bounded degraded modes,
logging, and telemetry. Geofence, maximum-Q, g-load, navigation-health, and
link-health checks produce measurements and violations; they do not command a
flight phase or end a run.

Earlier safety-case revisions credited a nonexistent post-launch mitigation in
their hazard arguments and quantitative casualty estimate. Those claims are
withdrawn. No numerical probability-of-casualty claim is accepted by v3.
Free-flight release remains blocked until an independent safety assessment is
constructed from the architecture that is actually implemented.

## 1. DAL classification

| DAL | Failure consequence | Current modules |
|---|---|---|
| **A** | Catastrophic pre-launch ignition or release error | Physical arming key sample, 3-of-3 pyro interlock, two-person parameter approval, launch-release interlocks |
| **B** | Hazardous control or mission failure | `pyro_controller`, `pyro_arming`, guidance, control, allocation, navigation, sensor calibration, runtime scheduler, watchdog, manufacturing traveler chain |
| **C** | Major degradation or lost evidence | Telemetry, MCAP logger, audit log, parameter transport, manufacturing UI and ATP runner |
| **D** | Operator inconvenience | Cosmetic UI, plotting, and non-authoritative analytics |

### DAL → coverage requirements

| DAL | Line | Branch | MC/DC proxy | Review |
|---|---|---|---|---|
| A | 100% | 100% | 100% | Independent reviewer |
| B, pyro chain | **100%** | **100%** | gcov line + branch proxy | Peer review |
| B, other | 100% | ≥95% | gcov branch proxy | Peer review |
| C | 100% | ≥90% | — | Peer review |
| D | ≥80% | — | — | Self-review |

The pinned pyro evidence covers `pyro_controller` and `pyro_arming`. It protects
pre-launch arming and commanded mission pyrotechnics; it is not evidence for a
post-launch stop function.

## 2. FMEA — current high-severity set

| # | Component | Failure mode | System effect | S | O | D | RPN | Current mitigation / evidence |
|---|---|---|---|---|---|---|---|---|
| 1 | IMU gyro | Stuck output | Navigation divergence | 5 | 2 | 2 | 20 | Triple voting and health telemetry (`SR-FDI-001`) |
| 2 | IMU accel | Bias jump | Guidance error | 4 | 2 | 3 | 24 | Temperature compensation and filter residuals (`SR-FDI-001`) |
| 3 | GPS | Complete dropout | INS drift accumulates | 4 | 3 | 2 | INS fallback, degraded-health declaration, logging and telemetry (`SR-FDI-002`) |
| 4 | GPS | Spoofed position | Wrong navigation solution | 5 | 1 | 3 | RAIM, IMU cross-check and authenticated corrections (`SR-SEC-003`) |
| 5 | Fin servo | Mechanical jam | Asymmetric control | 5 | 2 | 2 | Current monitoring and allocation reassignment (`SR-FDI-006`) |
| 6 | Motor | Thrust deviation | Off-nominal trajectory | 3 | 3 | 3 | Monte Carlo dispersion and preflight range acceptance (`SR-PER-001`) |
| 7 | Motor | Premature burnout | Under-range impact | 4 | 1 | 3 | Footprint prediction, violation reporting, and preflight range validation (`SR-SAF-001`) |
| 8 | Flight computer | Watchdog timeout | Loss of control computation | 5 | 2 | 1 | Hardware watchdog and per-task heartbeat (`SR-AVL-003`) |
| 9 | Power | Brownout | Reset or control interruption | 5 | 2 | 2 | Brownout monitor, health record, and hardware qualification (`SR-AVL-001`) |
| 10 | Pyro igniter | Premature firing | Unintended ignition or staging | 5 | 1 | 1 | 3-of-3 interlock, two-person signature, physical key, countdown gate and continuity check (`SR-PYR-ARM-001..004`) |
| 11 | Pyro igniter | Failure to fire | Staging failure | 4 | 2 | 2 | Redundant squib and continuity testing (`SR-DRV-008`) |
| 12 | Motor | Chamber over-pressure | Vehicle breakup | 5 | 1 | 2 | Incoming inspection, motor-batch qualification and test evidence (`SR-MFG-006`) |
| 13 | Telemetry | Complete loss | Operator loses live visibility | 4 | 2 | 2 | Store-forward logging and link-loss reporting (`SR-COM-001`) |
| 14 | Scheduler | Priority inversion | Control deadline miss | 5 | 2 | 2 | Priority inheritance and WCET monitoring (`SR-TIM-002`) |

The table deliberately does not claim that any post-launch envelope, geofence,
sensor, or link violation can stop the vehicle.

## 3. Fault-tree boundaries

### 3.1 Uncommanded ignition before release

The pre-launch protection chain is:

```text
physical key
  AND arm-switch sample
  AND independent double-vote sample
  AND shorting-plug state
  AND two-person authorization
  AND countdown/release state
  AND continuity within limits
```

Evidence is held by the `pyro_controller`, `pyro_arming`, and their 100% line +
100% branch coverage gate. An operator may cancel the countdown and disarm while
the vehicle remains on the pad.

### 3.2 Off-range impact

Contributors include navigation error, structural breakup, propulsion
dispersion, and wind outside the qualified envelope. Current controls are
preflight footprint analysis, range agreement, launch-direction constraints,
Monte Carlo evidence, and exclusion-zone enforcement. Post-launch monitoring
records deviations but is not credited as a risk-reduction control.

### 3.3 Premature staging

Phase-gated firing and the multi-condition authorization chain prevent a
staging command in an invalid mission phase. Hardware qualification and
continuity testing remain required.

## 4. Quantitative risk position

The prior numerical casualty estimate is invalid because it multiplied in
coverage from functionality absent from the executable system. Version 3 does
not publish a replacement number.

A future quantitative claim must, at minimum, use verified failure rates,
validated dispersion evidence, current range occupancy, common-cause analysis,
and the exact controls present in the released binary. Until that analysis is
independently reviewed and signed, `SR-SAF-001` is an open release obligation,
not a demonstrated probability claim.

## 5. Mitigation tracking

Every FMEA item with RPN ≥15 must have an SRS requirement, a
`FAILURE_MATRIX.yaml` entry, and executable or physical evidence.

| Component | Evidence | Status |
|---|---|---|
| IMU faults | `triple_imu_voter` tests and estimator residual tests | Implemented; hardware campaign pending |
| GPS dropout | INS fallback and navigation-health tests | Implemented; no post-launch command authority |
| Servo jam | Allocation reassignment tests | Partial; hardware soak pending |
| Motor dispersion | Monte Carlo campaign | Implemented model; physical correlation pending |
| Brownout | `brownout_monitor` tests | Implemented; bench qualification pending |
| Pyro chain | `test_pyro_controller.cpp`, `test_pyro_arming.cpp`, coverage gate | Software evidence present; independent review pending |
| Telemetry loss | link-health reporting and onboard logging | Implemented; no post-launch command authority |

## 6. Coverage Declaration

| # | Layer | Coverage in v3 |
|---|---|---|
| 1 | Math foundations | Implemented and tested |
| 2 | GNC algorithms | Implemented; campaign evidence remains configuration-specific |
| 3 | Embedded runtime | Scheduler, watchdog and health plumbing implemented |
| 4 | Board definition | Board-specific manifests and startup paths exist; hardware evidence is incomplete |
| 5 | Drivers | Mixed project and vendor implementation; qualification is per board |
| 6 | Manufacturing | `manufacturing_traveler` and ATP infrastructure exist; physical campaigns remain |
| 7 | Certification | Audit scaffolds exist; independent approval is absent |
| 8 | Operations | Preflight and ground-test procedures exist; range signatures are absent |

This declaration does not authorize free flight. The missing independent risk
assessment, range approval, insurance, and physical validation are release
blockers.

## 7. Traveler-chain linkage

Severity III or higher manufacturing findings are recorded in the hash-linked
traveler chain. Sensor, actuator, propulsion, power, and pyro failures enter
quarantine; catastrophic pyro or motor findings require scrap disposition.
Release after a non-terminal finding requires recorded root-cause analysis,
corrective action, retest, and an independent release signature.

## 8. Open issues

| Issue | Blocking free flight? |
|---|---|
| Architecture-matched quantitative risk assessment | Yes |
| Independent safety review | Yes |
| Range agreement and exclusion-zone approval | Yes |
| Insurance binder | Yes |
| Board-specific hardware qualification | Yes |
| Remaining DAL-B branch-coverage closure | Yes for the affected configuration |

## 9. Glossary

| Term | Meaning in v3 |
|---|---|
| **FDIR** | Fault detection, isolation, and recovery. Post-launch outputs are health status, bounded degraded operation, logging, and telemetry only. |
| **Preflight cancellation** | Cancellation of countdown/release and disarming while the vehicle is still on the pad. |
| **3-of-3 interlock** | `arm_switch ∧ double_vote ∧ shorting_plug`. |
| **Traveler chain** | Append-only manufacturing and disposition audit record. |
| **MC/DC proxy** | The project’s gcov line + branch coverage proxy, pinned for `pyro_controller` and `pyro_arming`. |

## 10. Signature block (intentionally empty)

This safety case remains an unsigned scaffold. Empty rows are deliberate.

| Role | Name | Date | Signature |
|---|---|---|---|
| Flight Director | _____________ | YYYY-MM-DD | _________________ |
| Range Safety Officer | _____________ | YYYY-MM-DD | _________________ |
| Test Director | _____________ | YYYY-MM-DD | _________________ |
| Safety Engineer | _____________ | YYYY-MM-DD | _________________ |
| Independent Safety Reviewer | _____________ | YYYY-MM-DD | _________________ |

## Change log

| Version | Date | Change |
|---|---|---|
| 1.0 | 2026-05-07 | Initial scaffold. |
| 2.0 | 2026-05-17 | Earlier expanded safety argument; superseded. |
| 3.0 | 2026-08-03 | Removed all post-launch stop claims and interfaces from the active safety argument; retained preflight cancellation/disarming; withdrew the unsupported casualty estimate. |
