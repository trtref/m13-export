# GROUND_TEST_PLAN — JIHAD pre-flight ground test campaign

<!-- @req SR-DOC-GROUND-TEST-001 -->
<!-- @req SR-FLT-001 -->
<!-- @req SR-FLT-002 -->
<!-- @req SR-FLT-003 -->
<!-- @req SR-OPS-007 -->

> **Document ID**: `docs/system/GROUND_TEST_PLAN.md`
> **Version**: 0.1.1 (2026-08-05 — Phase-0B authority containment update)
> **DAL**: B (static fire / hold-down) · A (tethered launch)
> **Authoritative SRs**: SR-FLT-001..006 · SR-OPS-001..008
> **Signature**: §13 is intentionally empty until the campaign closes.

This document is the **operator-facing handbook** for JIHAD's ground-test campaign. Every test sub-phase from R2.9 lands as a labelled section below with:

- a numbered procedure (cross-referenced into `docs/system/manufacturing/ATP.md` when the same step appears at the bench)
- a quantitative acceptance band (cross-referenced into `docs/system/SRS.yaml`)
- an explicit go/no-go gate (cross-referenced into `docs/system/ANOMALY_PLAYBOOK.md` for the anomaly path)

The plan is **scaffold**: every section is filled with the procedure that runs **today** on simulator + bench. Range-specific details (NOTAM windows, pad coordinates, observer roles) arrive as amendments **on the day** the range agreement is signed.

---

## 1. Scope + non-scope

In-scope:

- **R2.9.1 / R2.9.2 — Static fire** (3 successful firings; SR-FLT-001)
- **R2.9.3 / R2.9.4 — Hold-down** (3 successful runs; SR-FLT-002)
- **R2.9.5 / R2.9.6 — Tethered launch** (≤ 10 m altitude; 3 successful; SR-FLT-003) — **DAL-A**
- **R2.9.7 — Anomaly handling** (per `ANOMALY_PLAYBOOK.md`)
- **R2.9.8 — this document** (`GROUND_TEST_PLAN.md`, the operator handbook)

Out of scope:

- Free-flight progression (R2.10 — see `FLIGHT_TEST_PLAN.md` v0.1.0)
- Shield manufacturing (R2.8 Wave A — gated on EE consultant)

---

## 2. Pre-campaign readiness checklist

Run once, **before** any pad day. Every item is a hard gate; ANY no-go suspends the campaign.

| # | Item | Owner | Source of truth |
|---|---|---|---|
| 1 | Range agreement signed + NOTAM filed | Flight Director | `data/operations/range_agreement.pdf` (out of repo) |
| 2 | RSO certified for JIHAD class | RSO | `data/operators/roster.yaml` carries `cert: rso_jihad_b` |
| 3 | Insurance binder active and naming the range | Flight Director | range admin |
| 4 | Flight unit traveler in `shipped` state for at least one (1) `integrated_flight_unit` | Manufacturing | `GET /api/manufacturing/travelers` |
| 5 | All R2.8 ATP critical steps PASS on the unit | Manufacturing | traveler chain `atp_ship` event present |
| 6 | Pyro initiators on-hand and in-date (≥ 6 months remaining) | Pyro Lead | `data/pyro/inventory.yaml` (out of repo) |
| 7 | Propellant on-hand and inspected within 24 h | Pyro Lead | same |
| 8 | Pre-flight BIT (built-in test) green on the unit | TD | `BitRunner` post-flight log AND wizard Page 23 green |
| 9 | Pre-flight checklist (`web/src/views/flight-authority/PreflightChecklist.vue`) 100 % complete | TD | SR-OPS-004 |
| 10 | Two-person operator pairing confirmed; both certified non-expired | RSO | `data/operators/roster.yaml` |
| 11 | Wind aloft within design envelope ± 3σ | RSO | range weather feed |
| 12 | Comms link (telemetry downlink) RSSI > -90 dBm at pad | Comms | ATP-044 last-pass timestamp ≤ 24 h |
| 13 | No open anomaly in `quarantine` state on the campaign's unit(s) | Safety | per `ANOMALY_PLAYBOOK.md` §6 |
| 14 | Existing certification evidence identified and its archive manifest hash recorded; no new release certificate is claimed during Phase 0B | Cert | Historical `/api/cert_pack/{list,manifest,download}` record verifies; the replacement FlightRelease/certification producer is a future hard gate |

---

## 3. R2.9.1 / R2.9.2 — Static fire

### 3.1 Procedure (per run, 3 runs total per SR-FLT-001)

1. Mount the motor on the static stand; verify thrust-load cell zero ± 5 N at 0 N applied (calibration check).
2. Connect the pyro initiator via the shorting-plug (`docs/system/manufacturing/BOM_jihad-pyro-shield-v1.csv` row `J3`) **with the plug seated**.
3. Mount the dataline that streams thrust + chamber pressure + body temperature into the wizard at 1 kHz.
4. Confirm the Pixhawk is in **safe-on-ground mode** (`PARAM_BIT[0]=1`); FDIR is disarmed; the autopilot will NOT issue commands during this test.
5. Step the operator team back to the pad-perimeter shelter; only the TD remains at the firing console (RSO on the radio).
6. TD initiates the **5-of-5 launch authority chain** per SR-OPS-001 from the operator console.
7. TD removes the shorting plug at T-30 s. The chain's last signature (TD) opens the firing window.
8. At T-0, the pyro driver issues the fire pulse (50–250 ms, clamped per `pyro_controller.cpp`).
9. Motor burn proceeds until natural cutoff. The data acquisition continues for +60 s past cutoff to capture post-burn thermal transient.
10. After 5 minutes of stand cooldown the team approaches. Visual inspection per `INCOMING_QC.md` §2.3 on the motor housing.

### 3.2 Acceptance bands (SR-FLT-001 gate)

- Thrust profile within ± 8 % of vendor-provided curve at every t in [0, t_burnout] (matches the design dispersion per `web/public/data/rocket_models/<id>/thrust_curve.csv` — the canonical SSOT after the 2026-05-19 cleanup; previously `data/rockets/<id>/thrust_curve.csv`).
- No structural anomaly (visual + chamber-pressure trace clean).
- Telemetry recovered for 100 % of the burn duration.
- 1 kHz dataline missed deadlines ≤ 0.1 % (matches `SR-TIM-001`).
- No `quarantine` event on the unit's traveler chain after the run.

A run that misses any band is **not** counted toward the SR-FLT-001 3-run requirement. A 4-th run is added.

### 3.3 Go / no-go gate

The Acceptance gate for R2.9.1/.2 opens to R2.9.3 only when:

- 3 successive runs PASS all acceptance bands.
- All anomalies opened during the runs have `rca` + `release` events on their chains (per `ANOMALY_PLAYBOOK.md` §6).
- The Flight Authority Board signs the gate page in `data/audit/phase_gates.jsonl` (new chain, mirrors `hardware_builds.jsonl` hashing).

---

## 4. R2.9.3 / R2.9.4 — Hold-down

### 4.1 Procedure

1. Anchor the assembled airframe to the hold-down rig with the four M8 bolts at 8 N·m ± 0.5 N·m.
2. Connect telemetry + power per the §3 wiring map but with the autopilot **armed for control output** (PARAM_BIT[0]=0).
3. Commanded fin deflections at 5° / 10° / 15° amplitudes through a chirp from 0.5 Hz to 50 Hz.
4. Repeat the firing sequence from §3 but with the autopilot allowed to drive servos in response to its (mock) trajectory.
5. The hold-down rig has a load cell on each anchor bolt; live readings stream into the wizard for the operator to abort if any bolt exceeds 12 kN.

### 4.2 Acceptance bands (SR-FLT-002 gate)

- Fin command tracking error ≤ 1° RMS over the chirp.
- Yaw + pitch + roll body rates remain within ± 3°/s of the SITL bench prediction over the burn.
- No structural anomaly; bolt loads ≤ 10 kN at the worst transient.
- Thermal envelope of the airframe (skin + electronics bay) within bounds documented in `web/public/data/rocket_models/<id>/thermal_envelope.yaml` (when present — the canonical SSOT after the 2026-05-19 cleanup; previously `data/rockets/<id>/thermal_envelope.yaml`) OR ≤ 75 °C at the electronics bay (default).
- 1 kHz control loop deadline miss ≤ 0.1 %.

### 4.3 Go / no-go gate

Same flow as §3.3 but for R2.9.5.

---

## 5. R2.9.5 / R2.9.6 — Tethered launch — DAL-A

### 5.1 Procedure

1. Mount the airframe on the tethered rig — a 10-meter Kevlar tether with a 50 kg break strength.
2. Re-run pre-flight per §2 (this is a fresh hardware day; do not assume yesterday's checklist counts).
3. RSO confirms the range is clear; observers are at distances ≥ specified by the range agreement.
4. TD initiates the 5-of-5 launch authority chain.
5. The autopilot is in **full control authority** for the first time. It will follow a mock guidance command toward a virtual target ≤ 10 m above the pad.
6. The tether is the physical containment boundary. Health and envelope monitors
   record observations only and must not command a post-launch state change.
7. After motor cutoff + 60 s the unit is approached, inspected, and recovered.

### 5.2 Acceptance bands (SR-FLT-003 gate)

- Trajectory parity with SITL ≤ 5 % RMS over the burn (per the R2.9.6 requirement text).
- No `quarantine` event on the unit's traveler chain.
- The unit completed the run and health/envelope violations, if any, were recorded
  without a post-launch command being generated.
- Pyro chain (per `pyro_controller.cpp` + `pyro_arming.cpp`) recorded an `arm` + `fire` + `fired` sequence with no spurious `interlock_breaks` increment.

### 5.3 Go / no-go gate

R2.9.5/.6 closes when:

- 3 successive tethered runs PASS.
- 100 % parity with SITL within tolerance.
- Independent reviewer (DAL-A safety reviewer per SR-OPS-006) signs the gate.

Only after this gate is the **free-flight progression** (R2.10) authorized.

---

## 6. Cross-references

| Concern | Document |
|---|---|
| Per-step ATP procedure on the bench | `docs/system/manufacturing/ATP.md` |
| Per-unit audit chain | `data/audit/manufacturing_travelers.jsonl` via `manufacturing_traveler.py` |
| Anomaly path (5-Why + release) | `docs/system/ANOMALY_PLAYBOOK.md` |
| Authority chain (5 signatures) | `docs/system/FLIGHT_AUTHORITY.md` (when authored) |
| Hazard analysis + FTA | `docs/system/SAFETY_CASE.md` v3 |
| Pyro chain (firing-side software) | `core_cpp/src/safety/pyro_controller.cpp` + `pyro_arming.cpp` |
| Two-person rule on parameter writes (flight mode) | SR-PARAM-003 in `docs/system/SRS.yaml` |

---

## 7. Tooling — bench-day commands

```bash
# Open a new traveler chain for the integrated flight unit:
curl -X POST http://localhost:8000/api/manufacturing/serialize \
  -H 'Content-Type: application/json' \
  -d '{ "unit_kind": "integrated_flight_unit",
        "vendor_serial": "N/A",
        "received_by": "tech-alice",
        "batch_qc_passed": true }'
# → returns jihad_serial=JH-IF-2026-NNNN

# Run the full ATP on the unit (in CI mode for dry run, interactive on the bench):
python3 tools/atp_runner.py \
  --procedure docs/system/manufacturing/ATP.md \
  --unit JH-IF-2026-NNNN \
  --operator tech-alice \
  --mode interactive \
  --report data/atp_runs/JH-IF-2026-NNNN.jsonl

# Open an anomaly on the unit:
curl -X POST http://localhost:8000/api/manufacturing/traveler/JH-IF-2026-NNNN/event \
  -H 'Content-Type: application/json' \
  -d '{ "action": "quarantine",
        "actor": "tech-bob",
        "notes": "thrust deviation +12% on static run #2",
        "payload": { "reason": "anomaly:ANOM-0001" } }'

# After RCA writeup + reviewer sign-off, release:
curl -X POST http://localhost:8000/api/manufacturing/traveler/JH-IF-2026-NNNN/event \
  -H 'Content-Type: application/json' \
  -d '{ "action": "release",
        "actor": "reviewer-rso",
        "notes": "RCA in data/anomalies/ANOM-0001.md; mitigation J-R3.X.Y merged",
        "payload": { "reviewer_id": "rso-charlie", "rca_ref": "ANOM-0001" } }'
```

---

## 8. Operator roles + authority

| Role | Authority | Single-person veto? |
|---|---|---|
| Flight Director | Calls start-of-day go/no-go on the campaign | Yes |
| Range Safety Officer (RSO) | Range clearance, distance enforcement, and pre-launch hold/cancel authority | Yes — RSO can prevent release |
| Test Director (TD) | Initiates the 5-of-5 chain at the firing console; commands T-0 | Yes — TD abort before T-0 |
| Pyro Lead | Initiator handling, shorting-plug operation | Yes — pyro lead can refuse to remove the plug |
| Safety Engineer (DAL-A reviewer) | Hazard re-assessment authority + post-run inspection sign-off | Yes — refuses release |
| Two-person operator pair | All parameter changes via the wizard (SR-PARAM-003) | No — but each individually can refuse to sign |

A unit goes hot ONLY with the 5-of-5 chain (per SR-OPS-001) — no single role can authorize fire.

---

## 9. Data products from a campaign

Per run, the campaign produces:

1. **MCAP archive** (`data/mcap/<campaign>/<run>.mcap`) — all telemetry + control + FDIR streams at native rates.
2. **Audit chain rows** (`data/audit/manufacturing_travelers.jsonl`) — at minimum an `atp_start` + per-step events + the run's `atp_ship` or `quarantine` event.
3. **Anomaly markdowns** (`data/anomalies/ANOM-NNNN.md`) — one per anomaly with the full §4 of `ANOMALY_PLAYBOOK.md`.
4. **Phase-gate signature row** (`data/audit/phase_gates.jsonl`) — appended only when the Flight Authority Board signs the gate.
5. **Certification evidence reference** — historical bundles under
   `artifacts/cert_packs/` are archive-only. The run records their manifest
   hash but does not regenerate or relabel them. A new bundle becomes required
   only when the replacement FlightRelease authority owns an active,
   independently verified certification producer.

---

## 10. Failure-to-thrive policy

If a sub-phase fails to reach its 3-success requirement after **6 attempts**, the campaign is paused. The Flight Authority Board reviews the cumulative anomaly density (per `ANOMALY_PLAYBOOK.md` §9), and either:

- approves a **mitigation sprint** (typically 1–2 software sessions OR 1 hardware iteration), or
- escalates to **scope re-baseline** (the v0 plan is amended; the SRS gets a `J-R2.9.X.Y` row that documents the deviation).

A sub-phase cannot be skipped — the progression `static → hold-down → tethered → free-flight` is a hard sequence per SR-FLT-001..003.

---

## 11. Operational rhythm (per range day)

```
06:00  Crew arrives, weather briefing
06:30  Vehicle assembly review, pre-flight per §2
07:30  Range opens (per range agreement)
08:00  Static-fire run #1 (or hold-down / tethered as scheduled)
09:00  Visual inspection + traveler events appended
09:30  Run #2
10:30  Visual inspection + traveler events appended
11:00  Run #3 (if cleared)
12:00  Lunch + post-run analytics
13:00  Anomaly RCA work session
15:00  Phase-gate review (if 3-of-3 succeeded)
16:30  Range secured for the day
```

This is a template; the actual cadence is governed by the range agreement.

---

## 12. Glossary

| Term | Meaning |
|---|---|
| **Phase gate** | The reviewer-signed transition between sub-phases of R2.9. Hard gate. |
| **Run** | One execution of a sub-phase procedure (one motor firing, one hold-down sequence, one tethered launch). |
| **Tether** | The Kevlar safety line during R2.9.5/.6; mechanical safety, not software. |
| **5-of-5 chain** | Per SR-OPS-001 — the five signatures (Flight Director, RSO, TD, Pyro Lead, Safety Engineer) needed to authorize a fire command. |
| **Quarantine** | The unit's traveler state after a critical-severity anomaly. Per SR-MFG-004. |
| **Release** | The traveler event that returns a quarantined unit to flight stock after RCA. Per `ANOMALY_PLAYBOOK.md` §5. |

---

## 13. Signature block (intentionally empty)

Signatures arrive after each phase gate closes. Append rows; don't overwrite — this is a campaign-spanning ledger.

| Phase gate | Date | Flight Director | RSO | TD | Safety | DAL-A Reviewer |
|---|---|---|---|---|---|---|
| R2.9.1/.2 (static fire) | YYYY-MM-DD | _________ | _________ | _________ | _________ | _________ |
| R2.9.3/.4 (hold-down) | YYYY-MM-DD | _________ | _________ | _________ | _________ | _________ |
| R2.9.5/.6 (tethered) | YYYY-MM-DD | _________ | _________ | _________ | _________ | _________ |

During Phase 0B the signed PDF is retained with the campaign evidence and its
hash is recorded directly. It is not added through the contained
`POST /api/cert_pack/generate` tombstone. Future release tooling must attach it
under the replacement certification authority.

---

## Change log

| Version | Date | Author | Change |
|---|---|---|---|
| 0.1.1 | 2026-08-05 | J-MISSION-EVENT-PHASE0B | Marked old cert bundles archive-only and moved new-certificate responsibility to the replacement FlightRelease authority |
| 0.1.0 | 2026-05-17 | J-R2.9.8 (Wave C) | initial scaffold — pre-flight checklist, 3 sub-phases, go/no-go bands, tooling commands, signature block |
