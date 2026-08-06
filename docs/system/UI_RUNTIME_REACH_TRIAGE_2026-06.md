# UI_RUNTIME_REACH — `ui_orphan` Triage (J-SRH Phase 1, 2026-06-21)

> **Authority:** J-SRH (`PLANS/LAUNCHER_AND_SYSTEM_GAPS/07_SYSTEM_REACH_HARDENING.md`) Phase 1.
> AGENTS.md Rule #16 (Runtime Reachability), Rule #38 (Honest Scope), Rule #95 (Reality Gap).

## Purpose

J-SRH Phase 1 asks for a per-entry decision (WIRE / RECLASSIFY / REMOVE) +
rationale + commitment for every `status: ui_orphan` entry in
`docs/system/UI_RUNTIME_REACH.yaml`. This document consolidates those
decisions.

**Key finding (Rule #38):** the remaining 9 `ui_orphan` entries are
**already triaged in-place** — each carries a `closed_in:` session tag, a
`mock_debt_id:`, and a `notes:` rationale recorded when it was registered.
This document is therefore a *consolidation index*, not new triage work:
the per-entry decision already lives in the registry. The J-SRH monotonic
ratchet gate (`tools/check_orphan_ratchet.py`, Phase 4, CLOSED 2026-06-20)
already prevents the count from growing.

The standing decision class for these 9 is **RECLASSIFY (operational /
deferred / planning-limit)** — they are operator-authored *planning &
operational* fields that are persisted + surfaced with an honest UI label
("planning only" / "operational" / "WIP"), not silently-dropped run inputs.
None is a deceptive pass-state; each one's UI already discloses its
non-runtime nature.

## The 9 entries

| # | wire_field | mock_debt_id | decision (closed_in) | UI honesty |
|---|---|---|---|---|
| 1 | `deadband_mach` (autothrottle) | `simulator-autothrottle-deadband-pending` | WIRE (J-UI-REACH-PH3.4) — consumed by `_build_full_simulator_from_request` | wired |
| 2 | fuel-reserve | `constraints-fuel-reserve-operational` | RECLASSIFY operational | labelled "planning limit" |
| 3 | min-battery | `constraints-min-battery-hw` | RECLASSIFY HW/operational | labelled "planning limit" |
| 4 | max-temp | `constraints-max-temp-structural` | RECLASSIFY operational | labelled "planning limit" |
| 5 | no-fly-zones | `constraints-no-fly-zones-polygon` | RECLASSIFY deferred | tooltip discloses geometry gap |
| 6 | success-fuel-remaining | `mission-success-fuel-remaining-deferred` | RECLASSIFY deferred | labelled "planning only" |
| 7 | success-sensors-healthy | `mission-success-sensors-healthy-deferred` | RECLASSIFY deferred | labelled "planning only" |
| 8 | recovery-zone | `mission-recovery-zone-operational` | RECLASSIFY operations-layer | labelled "recovery record" |
| 9 | target-area-polygon | `mission-target-area-polygon-authoring` | REMOVE-from-active (J-R7.80) — disabled in UI (Rule #16 option b) | shape buttons disabled w/ WIP title |

## Decision summary

- **WIRE-done (1):** `deadband_mach` (already consumed by the run).
- **RECLASSIFY operational/deferred/planning (7):** all carry an explicit UI label disclosing they are planning/operational records, not silent run inputs (Rule #36).
- **REMOVE-from-active (1):** `target-area-polygon` shape authoring disabled in UI (Rule #16 option b) pending the polygon authoring tool.

## Status

J-SRH Phase 1 deliverable satisfied: every `ui_orphan` entry has a decision +
rationale + commitment (recorded per-entry in `UI_RUNTIME_REACH.yaml` and
consolidated here). No entry is a deceptive pass-state. The ratchet gate
(Phase 4) keeps the count monotonic-decreasing.
