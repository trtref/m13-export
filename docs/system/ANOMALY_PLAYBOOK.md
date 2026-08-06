# ANOMALY_PLAYBOOK — JIHAD anomaly investigation + RCA workflow

<!-- @req SR-DOC-ANOMALY-001 -->
<!-- @req SR-OPS-008 -->
<!-- @req SR-FLT-006 -->

> **Document ID**: `docs/system/ANOMALY_PLAYBOOK.md`
> **Version**: 0.1.0 (2026-05-17 — initial scaffold)
> **DAL**: B (ground test) / A (free flight)
> **Authoritative SRs**: SR-OPS-008 (RCA before next phase) · SR-FLT-001..006 (phase progression)
> **Signature**: This document is a scaffold. The signature block in §10 is empty until the Flight Authority Board signs off after a campaign cycle.

This document defines, in deterministic and reviewer-checkable terms, **how every JIHAD ground-test or flight anomaly is investigated**. The rule is simple:

> **No anomaly is closed without an RCA, no test phase opens until every prior anomaly is closed.**

Every entry below has a one-paragraph "why this exists" so the on-call engineer at 03:00 doesn't have to guess. References point at concrete files, not vague policy.

---

## 1. Definitions

| Term | Definition |
|---|---|
| **Anomaly** | Any observed behavior outside the **declared** acceptance band: a tripped FDIR detector, a missed deadline, a control deviation > 3σ, a sensor disagreement > spec, a payload safety event, **OR** any operator-reported observation that "feels wrong" even if the autopilot logged green. |
| **Acceptance band** | The numeric tolerance pinned in a `metric:` field in `docs/system/SRS.yaml` for the SR that the anomaly violated. If no SR, the campaign's ATP step (`docs/system/manufacturing/ATP.md`) defines the band. If neither, the playbook's §3 default ("3σ of nominal MC") applies. |
| **RCA** | Root-Cause Analysis. The 5-Why + fault-tree narrative that lands as an `rca` event in the traveler chain (`POST /api/manufacturing/traveler/{serial}/event` with `action=rca`) AND as a markdown writeup under `data/anomalies/<id>.md`. |
| **Quarantine** | The unit's traveler chain is marked `quarantine` (per SR-MFG-004). The unit is physically tagged + moved to the quarantine bin + cannot re-enter flight stock until §5 release path completes. |
| **Phase gate** | The Acceptance gate at the end of an R2.9 sub-phase (static fire → hold-down → tethered → free-flight). SR-OPS-008 forbids opening the next gate until every quarantine in this phase has `rca` AND `release` events on its chain. |

---

## 2. Anomaly intake

Every anomaly is **logged within 10 minutes** of detection. The on-call engineer fills the intake form below; the RCA owner is assigned same shift.

### 2.1 Intake form (`data/anomalies/<ANOM-NNNN>.md`)

```markdown
# ANOM-NNNN — <one-line title>

| Field | Value |
|---|---|
| Anomaly id | ANOM-NNNN (4-digit zero-padded, monotone) |
| Detected at | YYYY-MM-DDTHH:MM:SSZ (UTC) |
| Detected by | <operator id from data/operators/roster.yaml> |
| Phase | static_fire | hold_down | tethered | free_flight_low | free_flight_mid | free_flight_full |
| Unit serial | JH-XX-YYYY-NNNN (from manufacturing_traveler) |
| Severity | catastrophic | hazardous | major | minor |
| Source | telemetry | operator | FDIR | post-flight log | RSO observation |
| First raw signal | <link to MCAP / JSONL row / FDIR event id> |
| Tags | <comma-separated; pick from §7 keyword list> |
| Status | open (default) — flows through investigating → root-caused → closed |
| RCA owner | <operator id> |
| ETA RCA done | <YYYY-MM-DD>  (default: phase gate date minus 7 days) |

## Observation
<exactly what the operator saw. NO interpretation here.>

## Expected behavior
<reference to the SR / ATP step / metric the anomaly violates.>

## Initial impact
<damage / cost / schedule / safety impact known at intake time.>
```

### 2.2 Audit-chain coupling

The intake form is **not** the audit chain. It is the human-readable detail. The audit trail is:

1. `POST /api/manufacturing/traveler/{serial}/event` with `action=quarantine` carrying `payload.reason="anomaly:<ANOM-NNNN>"` (per SR-MFG-004).
2. The traveler chain's hash-link guarantees the timestamp is tamper-evident.
3. The markdown writeup under `data/anomalies/` is the narrative; the JSONL chain is the legal record.

---

## 3. Severity classification (per MIL-STD-882E §4.3.3)

| Severity | Quantitative band | Consequence | Phase gate impact |
|---|---|---|---|
| **Catastrophic** | death, loss of vehicle, range exclusion violation | I per MIL-STD-882E Table III | All current + future phase gates locked. RSO + Flight Authority Board re-convene. |
| **Hazardous** | injury, vehicle damage > 50 % of unit cost, NMAC | II | Current phase gate locked. Reviewer + RCA owner sign release. |
| **Major** | mission failure, equipment damage < 50 % | III | Current campaign run is invalidated for the phase progression count. RCA before next run. |
| **Minor** | logged observation, ≤ 3σ deviation, no consequence | IV | Logged in the chain; counter increments toward the 3-minor ATP cap (per `docs/system/manufacturing/ATP.md` §severity policy). |

The classification is **owned by the RCA owner** but **double-checked** by the on-call safety lead. Re-classification (e.g. "we thought it was Major but the fault tree shows Hazardous") is a normal flow — re-classification appends a new `rca` event with `payload.severity_change_to=...`.

---

## 4. RCA — the 5-Why + fault-tree workflow

The RCA narrative MUST contain four sections, in this order. Skipping a section blocks `release`.

### 4.1 The 5-Why chain

A literal "but why" chain ≥ 5 levels deep ending at a root cause that is:

- a **design specification** (e.g. "the YAML schema allowed `pyro_pulse_us=0`"),
- a **physical phenomenon** (e.g. "the resonance at 47 Hz aligned with the camera mount"),
- a **process gap** (e.g. "no INCOMING_QC step verifies the LiPo cell voltage spread"),

…and NOT at "operator error" alone. Operator error is always a symptom of an inadequate procedure or interface.

```
Symptom: Servo 3 oscillated at 3 Hz during hold-down run 4.
  Why #1: The control loop entered a limit cycle.
  Why #2: The integral term wound up against the saturated PWM rail.
  Why #3: Anti-windup was off in the live tuning that day.
  Why #4: The default config in /api/parameters has anti_windup=false.
  Why #5: The wizard's Stage 1.4 anti-windup gate was bypassed in unit-test mode and the bypass leaked into the bench config.
ROOT CAUSE: Wizard config inheritance crosses the host/bench boundary.
```

### 4.2 Fault tree

A markdown fault tree in the same format as `docs/system/SAFETY_CASE.md` §3. If the FTA already exists in SAFETY_CASE.md, cite it; otherwise add a new FTA-N entry and cross-link.

### 4.3 Reproduction recipe

A literal, copy-pasteable command that reproduces the anomaly in SIL OR HIL OR on the bench. If the anomaly is non-deterministic, the recipe documents the seed + the seed-search procedure that finds it.

### 4.4 Mitigation candidates + chosen path

A table:

| Mitigation | Cost | Schedule impact | DAL impact | Chosen? |
|---|---|---|---|---|
| <option A — change code> | 2 days | next-phase gate slips 1 week | DAL-B | ✅ |
| <option B — operational workaround> | 1 hour | 0 | DAL-B → DAL-A inherited | ❌ |
| <option C — accept risk> | 0 | 0 | unchanged | ❌ |

The chosen path goes into the next sprint as a `J-R2.X.Y` session, gets a unit test, and lands as an `rca` event with `payload.mitigation_ref="J-R2.X.Y"`.

---

## 5. Release path (un-quarantine after RCA)

A unit returns to flight stock only when **all four** of these are true:

1. The anomaly's RCA writeup at `data/anomalies/<id>.md` has all four §4 sections filled.
2. A second operator (not the RCA owner) has signed the `rca` event with `actor=<their id>`.
3. A reviewer (RSO for catastrophic/hazardous, EE-consultant for major, peer for minor) signs a `release` event with `payload.reviewer_id=<id>` AND `payload.rca_ref="<ANOM-NNNN>"`.
4. The mitigation's regression test passes locally + in CI. The test's `@req` tag references the SR the anomaly violated, so the traceability matrix shows the loop closed.

A unit that fails this path twice goes to `scrap` (terminal, immutable — per SR-MFG-004).

---

## 6. Phase-gate enforcement (SR-OPS-008)

Every R2.9 sub-phase carries a gate check that runs `tools/atp_runner.py --mode dryrun --procedure docs/system/manufacturing/ATP.md` + scans the traveler chain for any unit in `quarantine` state across the campaign. The gate fails with a clear diff if any:

- traveler chain has `quarantine` with no matching `release`
- `data/anomalies/<id>.md` is missing any of §4.1..4.4
- regression test for the mitigation isn't passing

This check runs in CI (`.github/workflows/test.yml` extends with a step in J-R2.9.8). The Flight Authority Board's signature on a phase gate is **conditional** on a green check.

---

## 7. Keyword taxonomy (for `Tags:` field)

Free-form tags are forbidden — they grow incoherently. Pick from this closed list (extend via a `J-R2.9.7.x` amendment):

| Domain | Tags |
|---|---|
| Hardware | `imu`, `gps`, `baro`, `mag`, `servo`, `pyro`, `arm_switch`, `battery`, `shield_v1`, `wiring`, `connector`, `solder_joint` |
| Software | `control`, `guidance`, `nav`, `allocation`, `fdir`, `scheduler`, `param_store`, `audit`, `bridge`, `mcap_log` |
| Operational | `range`, `weather`, `notam`, `rso`, `td`, `pad`, `igniter_handling`, `procedure_gap` |
| Process | `bom`, `incoming_qc`, `atp_step`, `traveler`, `reviewer`, `flight_authority`, `procurement` |

Multiple tags per anomaly are encouraged — they drive the post-campaign analytics (§9).

---

## 8. Tooling

| Tool | Purpose | Owner |
|---|---|---|
| `data/anomalies/<id>.md` | Human-readable narrative | RCA owner |
| `data/audit/manufacturing_travelers.jsonl` (hash-linked) | Legal record | manufacturing_traveler.py |
| `tools/atp_runner.py` | Triggers `atp_step` events that may produce `quarantine` | dock engineer |
| `tools/anomaly_dashboard.py` (J-R2.9.7.1, optional follow-on) | Stream the chain into a per-campaign anomaly density chart | analytics |
| `web/src/views/manufacturing/TravelerView.vue` | Read-only viewer for the chain | UI |

---

## 9. Post-campaign meta-analysis (informational, not gating)

After each campaign closes (e.g. all 3 static-fire runs completed), the analytics team produces a one-page brief:

- Anomaly density per phase (rate of NEW anomalies per run; should decrease)
- Severity distribution
- Tag-frequency heatmap (which domains keep failing?)
- Mitigation effectiveness (anomaly recurrence rate per mitigation)

This is **not** a phase gate — it's a learning loop. The brief lands at `docs/postflight/<campaign-id>/anomaly_summary.md`.

---

## 10. Signature block (intentionally empty)

This document is a scaffold. Signatures arrive **after** the first end-to-end campaign cycle that exercises the playbook in anger. Empty rows are deliberate — the audit chain is the source of truth between signatures.

| Role | Name | Date | Signature |
|---|---|---|---|
| Flight Director | _____________ | YYYY-MM-DD | _________________ |
| Range Safety Officer | _____________ | YYYY-MM-DD | _________________ |
| Test Director | _____________ | YYYY-MM-DD | _________________ |
| Safety Engineer (DAL-A reviewer) | _____________ | YYYY-MM-DD | _________________ |
| Independent Safety Reviewer | _____________ | YYYY-MM-DD | _________________ |

Notarization: the signed PDF is added to `docs/system/cert/DO178C_DAL_B_audit_package/` via the cert pack generator (per J-R2.10.7).

---

## Change log

| Version | Date | Author | Change |
|---|---|---|---|
| 0.1.0 | 2026-05-17 | J-R2.9.7 (Wave C) | initial scaffold — 5-Why + fault tree + release path + phase gate |
