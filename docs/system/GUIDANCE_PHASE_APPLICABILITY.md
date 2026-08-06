# Guidance Phase Applicability — Per-Law Design Regime

> **J-APE Phase 1 (2026-06-23).** Documents the canonical mapping of
> guidance law → applicable flight phase(s), derived from each law's
> aerospace literature source. The mapping is the SSOT consumed by:
> - `py_glue/m13_py/server/gnc_factories.py::LAW_APPLICABLE_PHASES`
> - Pydantic `GuidanceProgram` validator (Phase 3 — PENDING)
> - `_warnings.collect_misapplied_guidance_warnings` (Phase 3 — PENDING)
> - UI `useAlgorithmRegistry::phaseIncompatibilityReason` (Phase 2 — PENDING)
>
> @req SR-GNC-PHASE-APPLICABILITY-001

## Flight phases

| Phase | Description | Typical t-go range |
|---|---|---|
| `boost` | Powered ascent; motor burning | t=0 → burnout |
| `midcourse` | Coasting; energy management | burnout → terminal handoff |
| `terminal` | End-game homing; short t-go | < 5 s to intercept |

## Registry

| Law | Applicable phases | Source / rationale |
|---|---|---|
| `pn` | midcourse, terminal | Zarchan Ch.2 — proportional navigation |
| `apn` | midcourse, terminal | Zarchan Ch.3 — augmented PN |
| `optimal-pn` | **terminal only** | Bryson & Ho 1969 §5.3 — minimises control effort; requires short t-go |
| `bang-bang` | **terminal only** | Switching-curve homing; no midcourse applicability |
| `pitch-program` | **boost only** | Ascent shaping (gravity turn trajectory) |
| `gravity-turn` | **boost only** | Ascent shaping (zero-lift gravity turn) |
| `clos` | midcourse, terminal | Command-to-line-of-sight |
| `igc` | **terminal only** | Integrated guidance-control (tight coupling needs short t-go) |
| `impact-angle` | **terminal only** | Constrained final attitude (needs intercept geometry) |
| `sliding-mode-guidance` | midcourse, terminal | Robust high-gain (handles midcourse disturbances + terminal accuracy) |
| `pure-pursuit` | midcourse, terminal | Classical pursuit; valid at any homing range |
| `lead-collision` | midcourse, terminal | Constant-bearing collision triangle |
| `cruise` | midcourse | Altitude hold + throttle (no boost/terminal applicability) |
| `glide` | midcourse, terminal | Lift-to-drag managed descent (midcourse glide + terminal dive) |
| `waypoint-3d` | boost, midcourse | Path following (post-launch routing; not terminal homing) |
| `passthrough` | all | No-op identity (always valid — no guidance applied) |
| `ballistic` | all | No guidance (default fallback for unguided flight) |

## Override semantics

An operator who intentionally wants to use a law outside its canonical
phase (experimental homing test, range-engineering study) can set
`force_phase_override: true` on the segment. The Pydantic validator
accepts; `_warnings` emits a `rule-guidance-override-acknowledged`
advisory (severity = warn, not error); the UI shows a yellow badge.

The override is **not** a free pass — the run still carries the advisory
warning in the audit chain + cert pack. An auditor reviewing the flight
log sees the override decision.
