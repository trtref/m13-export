# Fault Injection — Scheduling Envelope

> **J-SRH Phase 3 closure 2026-06-20.** Groups every `status: pending` (30) + `status: deferred` (3) entry in [FAULT_INJECTION_INVENTORY.yaml](FAULT_INJECTION_INVENTORY.yaml) into thematic buckets with delivery slots so no fault type lacks a scheduling commitment.

## Authority

- AGENTS.md §1 Rule #38 (Honest Scope), Rule #95 (Reality Gap).
- `PLANS/LAUNCHER_AND_SYSTEM_GAPS/07_SYSTEM_REACH_HARDENING.md` §Phase 3.
- Memory: [[seven-systemic-gap-patterns]] (the patterns this scheduling discharges).

## Honest scope (Rule #38)

This document **schedules**; it does NOT implement. Each bucket names the J-FAULT-X.Y session(s) that will close the contained entries; the per-fault wire work is owned by those sessions. The drift gate that enforces "every taxonomy entry has a bucket reference" lives at the bottom of this document under [Drift gate](#drift-gate).

The scheduling is honest about reality-gap risk: faults that are deferred carry an explicit reason + a revisit-by date so the deferral does not silently turn into permanent ignored debt.

## Cross-references

- [FAULT_INJECTION_INVENTORY.yaml](FAULT_INJECTION_INVENTORY.yaml) — per-entry `remove_by_session` field MUST point at one of the J-FAULT-X.Y session ids declared below.
- [FAULT_INJECTION_MASTER_PLAN.md](../../FAULT_INJECTION_MASTER_PLAN.md) §4 phases.
- [FAULT_TAXONOMY.yaml](FAULT_TAXONOMY.yaml) — canonical category names.

## Bucket allocation (30 pending)

### Bucket A — Comms (4 entries)

Delivery slots: `J-FAULT-COMMS.1`, `J-FAULT-COMMS.2`.

| Fault id | Name | Category | Slot | Notes |
|---|---|---|---|---|
| F.1 | link_dropout | F (comms) | J-FAULT-COMMS.1 | foundational link-loss model; precedes the others |
| F.2 | link_latency_spike | F (comms) | J-FAULT-COMMS.1 | rides the same link-loss harness |
| F.3 | link_jitter | F (comms) | J-FAULT-COMMS.2 | depends on the timestamping work in COMMS.1 |
| F.6 | link_corrupt_payload | F (comms) | J-FAULT-COMMS.2 | depends on CRC framing scaffold |

### Bucket B — Power (1 entry)

Delivery slot: `J-FAULT-POWER.1`.

| Fault id | Name | Category | Slot | Notes |
|---|---|---|---|---|
| G.4 | battery_temp_thermal_runaway | G (power) | J-FAULT-POWER.1 | extends the existing `K.6` weather-temp coupling; needs thermal model |

### Bucket C — FCS (4 entries)

Delivery slots: `J-FAULT-FCS.1`, `J-FAULT-FCS.2`.

| Fault id | Name | Category | Slot | Notes |
|---|---|---|---|---|
| H.1 | fcs_panic_reboot | H (fcs) | J-FAULT-FCS.1 | hardest of the four; requires watchdog re-entry model |
| H.2 | fcs_clock_drift | H (fcs) | J-FAULT-FCS.1 | reuses watchdog scaffold |
| H.3 | fcs_memory_corruption | H (fcs) | J-FAULT-FCS.2 | needs scrubber model; J-FCS-DAL-A-MEM as prerequisite |
| H.4 | fcs_interrupt_storm | H (fcs) | J-FAULT-FCS.2 | depends on event-loop instrumentation in FCS.1 |

### Bucket D — Mass / Inertia dispersions (8 entries)

Delivery slots: `J-FAULT-DISP-MI.1`, `J-FAULT-DISP-MI.2`.

These are dispersion families — not pointwise injectors. Implementation is per-family Monte-Carlo sampling at run start.

| Fault id | Name | Category | Slot | Notes |
|---|---|---|---|---|
| L.1 | mass_dry_dispersion | L (mass/inertia) | J-FAULT-DISP-MI.1 | trivial — random sample on mass_dry |
| L.2 | mass_propellant_dispersion | L (mass/inertia) | J-FAULT-DISP-MI.1 | pairs with L.1 |
| L.3 | xcg_dry_dispersion | L (mass/inertia) | J-FAULT-DISP-MI.1 | depends on `shift_cg` (already wired) |
| L.4 | xcg_propellant_dispersion | L (mass/inertia) | J-FAULT-DISP-MI.1 | pairs with L.3 |
| L.5 | ixx_dispersion | L (mass/inertia) | J-FAULT-DISP-MI.2 | inertia tensor — needs spec scaling |
| L.6 | iyy_dispersion | L (mass/inertia) | J-FAULT-DISP-MI.2 | pairs with L.5 |
| L.7 | izz_dispersion | L (mass/inertia) | J-FAULT-DISP-MI.2 | pairs with L.5 |
| L.8 | mass_props_correlated | L (mass/inertia) | J-FAULT-DISP-MI.2 | joint correlated sampler — must come last in family |

### Bucket E — Initial-condition dispersions (7 entries)

Delivery slots: `J-FAULT-DISP-IC.1`, `J-FAULT-DISP-IC.2`.

| Fault id | Name | Category | Slot | Notes |
|---|---|---|---|---|
| M.1 | launch_lat_lon_dispersion | M (init conds) | J-FAULT-DISP-IC.1 | geodesy-aware; reuses `geodetic_to_ned` |
| M.2 | launch_altitude_dispersion | M (init conds) | J-FAULT-DISP-IC.1 | trivial — random sample on launch site altitude |
| M.3 | launch_attitude_dispersion | M (init conds) | J-FAULT-DISP-IC.1 | quaternion sample over a small cone |
| M.4 | launch_heading_dispersion | M (init conds) | J-FAULT-DISP-IC.1 | reuses M.3 |
| M.5 | launch_velocity_dispersion | M (init conds) | J-FAULT-DISP-IC.2 | for aircraft pylon / canister VLS launchers |
| M.6 | release_time_dispersion | M (init conds) | J-FAULT-DISP-IC.2 | composes with launcher tip-off ω from J-GLB Phase 1 |
| M.7 | initial_omega_dispersion | M (init conds) | J-FAULT-DISP-IC.2 | small initial body-rate noise |

### Bucket F — Atmospheric dispersions (6 entries)

Delivery slots: `J-FAULT-DISP-ATMO.1`, `J-FAULT-DISP-ATMO.2`.

| Fault id | Name | Category | Slot | Notes |
|---|---|---|---|---|
| O.1 | temperature_profile_dispersion | O (atmo) | J-FAULT-DISP-ATMO.1 | ISA-deviation sampler |
| O.2 | pressure_profile_dispersion | O (atmo) | J-FAULT-DISP-ATMO.1 | pairs with O.1 (correlated through ISA) |
| O.3 | density_dispersion | O (atmo) | J-FAULT-DISP-ATMO.1 | derived from O.1+O.2 — last in family |
| O.4 | wind_profile_dispersion | O (atmo) | J-FAULT-DISP-ATMO.2 | reuses existing `K.6` gust wiring |
| O.5 | humidity_profile_dispersion | O (atmo) | J-FAULT-DISP-ATMO.2 | minor — small density correction |
| O.6 | atmosphere_seasonal_variance | O (atmo) | J-FAULT-DISP-ATMO.2 | top-level scenario selector (summer / winter / equatorial) |

## Deferred bucket — 3 entries

These three carry `status: deferred` with explicit rationale + revisit-by date. Deferral is not "ignored forever"; the revisit-by date forces a scheduling check.

| Fault id | Name | Category | Reason for deferral | Revisit by |
|---|---|---|---|---|
| K.12 | aero_uncertainty_combined_dispersion | K (aero) | Requires the per-coefficient dispersion samplers K.1-K.11 to be wired first (they are wired); but the **joint covariance matrix** that K.12 needs has no published source for the airframe family. Authoring requires either CFD ensemble runs OR a curated correlation matrix from `docs/system/AERO_COVARIANCE_BUDGET.yaml` (not yet authored). | 2026-09-01 (Q3 2026 — paired with J-AERO-COVAR session) |
| N.2 | tvc_misalignment_pitch_dispersion | N (thrust vector) | The wired `B.6` already injects a chronic thrust-misalignment bias as a deterministic value; N.2 would add a Monte-Carlo dispersion variant. Deferred because the operator value of a 0-1° misalignment Monte-Carlo over the existing deterministic bias is marginal until the engagement-2D MC harness lands. | 2026-09-01 (after J-CPG Phase 1 envelope authoring) |
| N.6 | tvc_misalignment_yaw_dispersion | N (thrust vector) | Same reason as N.2 (paired). | 2026-09-01 |

## Drift gate (FAULT_INJECTION_SCHEDULING completeness)

A tool ships in a follow-on session (`J-FAULT-SCHED.GATE`) that asserts every `pending` or `deferred` entry in FAULT_INJECTION_INVENTORY.yaml has a row in one of the buckets above. Until that gate ships, the completeness invariant is hand-curated; the J-CPG Phase 4 [tools/check_fault_observable_map.py](../../tools/check_fault_observable_map.py) gate already enforces the inverse (every WIRED entry has ≥1 observable), so the system gate net is:

```
status=wired    ⇒ FAULT_OBSERVABLE_MAP entry        (J-CPG Phase 4 — strict CI)
status=pending  ⇒ bucket in this document           (J-FAULT-SCHED.GATE — pending)
status=deferred ⇒ rationale + revisit-by here       (J-FAULT-SCHED.GATE — pending)
```

## Closure checklist (this session — J-SRH Phase 3)

1. **Problem stated.** 33 entries (30 pending + 3 deferred) carried no scheduling commitment; reality-gap risk (Rule #95) — "we'll do it later" without a date is not a plan.
2. **Root cause.** FAULT_INJECTION_INVENTORY.yaml is a per-entry status registry but has no orthogonal scheduling axis; the master plan §4 phases group BY phase number, not by team-deliverable cohort.
3. **Fix.** This document groups the 33 entries into 6 active buckets (A–F) + 1 deferred bucket; each entry is assigned a `J-FAULT-X.Y` session slot; deferred entries carry a revisit-by date.
4. **Tests.** None in this session (pure scheduling document). The drift gate that enforces the schema is owned by the follow-on `J-FAULT-SCHED.GATE` session.
5. **Reconcile.** MOCK_DEBT entry `fault-injection-unscheduled-pending-33` (declared in J-SRH plan §MOCK_DEBT entries) is closed by this document.
6. **Rule honesty.** Buckets are commitments, not implementations. The 6 active buckets need their session ids registered in the J-FAULT phase index when those sessions are scheduled. The 3 deferred entries are deferred WITH a date — silent eternal deferral is what this document prevents.
