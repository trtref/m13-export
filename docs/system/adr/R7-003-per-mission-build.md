# ADR R7-003 — Per-Mission Build Generation

## Status

SUPERSEDED (2026-08-05) by R7-005. The dependency resolver and deterministic
CMake generator remain implementation primitives, but mission-owned build
authority and every per-mission artifact/path below are historical only.

## Context

Today JIHAD ships **one flight binary** containing **every
algorithm**: LQR, Three-loop, SMC, H∞, INDI, MPC, every estimator,
every guidance law, every Monte-Carlo scaffold. Whichever controller
the operator picks on Stage 3, the binary on silicon is the same.

This monolith causes three concrete failures:

1. **Fissure J — DARE in flight binary**: `LqrController`'s
   constructor calls `solve_dare()`. Linking it pulls `dare.cpp` and
   its Eigen template instantiations into the ARM `.a`, which then
   refuses to cross-compile. Every R2 ARM-targeting session
   (R2.3.10 / R2.4.5 / R2.4.6 / R2.4.7 / R2.4.8) is blocked by this
   single symbol — even though the operator may not have selected
   LQR.
2. **Fissure G — no algorithm manifests**: there is no
   machine-readable map from "algorithm X selected" to "compile
   these sources, exclude those sources, load this tuning artifact".
3. **Bin size explosion**: the current binary linker output
   includes ~3 MB of design-only scaffolding (Monte Carlo runners,
   trajectory designers, balanced truncation routines) that no
   flight code path could ever invoke.

We need to compile **only** what the chosen mission actually uses.

## Options Considered

| ID | Option | Pros | Cons |
|---|---|---|---|
| A | Status quo — one monolith binary per board | simplest CMake | Fissures G + J persist; ARM link broken; binary bloat |
| B | Per-algorithm `#ifdef JIHAD_HAS_LQR` guards | no extra tooling | combinatorial flag explosion; impossible to audit "what's in this binary" |
| **C** | Per-mission CMake generator driven by `<algo>.deps.yaml` manifests | manifest = single source of truth; generator deterministic; works for both host + ARM cross | one-time tooling investment (~3 sessions); needs `.deps.yaml` per algorithm |
| D | Plugin system with dynamic linking | extensible at runtime | MCU has no `dlopen`; symbol resolution at boot — DAL-B nightmare |
| E | Two binaries: "kitchen sink" host + per-mission ARM | reuses some today's tooling | maintains the monolith bug for SITL; two paths to keep in sync |

## Decision

**(C) — author one `<algo>.deps.yaml` per algorithm; build a
per-mission CMake generator that consumes them.**

### Manifest shape (every `*.deps.yaml`)

```yaml
# data/algorithms/lqr.deps.yaml
algorithm_id: lqr
category: flight_optional               # per Rule #6
sources:                                # the .cpp files that fly
  - core_cpp/src/gnc/lqr_controller.cpp
  - core_cpp/src/gnc/lqr_scheduler.cpp
transitive_deps: []                     # internal libs pulled in
tuning_artifact: gain_table.bin         # produced by tools/dare_offline_runner.py
tick_time_us_estimate: 12.3             # measured on H743 @ 480 MHz
applicable_profiles: [mcu, linux, accelerated]   # per R7-002
excluded_from_profiles: []
```

### Build pipeline (per-mission)

```
Mission Lock-in (R7-004)
        │
        ▼
{rocket_id, control_id, guidance_id, nav_id, allocation_id, target_profile}
        │
        ▼
tools/dependency_resolver.py
        │           reads all *.deps.yaml
        │           filters by selected ids + profile
        ▼
{flight_essential[], flight_optional_selected[], excluded[], tuning_artifacts[]}
        │
        ▼
tools/generate_cmake.py
        │
        ▼
build/<mission_id>/CMakeLists.txt   ← compiled with arm-none-eabi
        │
        ▼
build/<mission_id>/jihad_flight.bin
```

The DARE solver lives in `dare.cpp`, classified `design_only` in
its (forthcoming) `.deps.yaml`. The offline gain table runner
(`tools/dare_offline_runner.py`) computes K on the host, emits
`gain_table.bin`, and `LqrController::load_from_table(...)`
consumes it on-board — no DARE call inside the flight binary.

## Rationale

- **Closes Fissure J cleanly**: DARE never enters the ARM
  translation unit because no flight `.cpp` references it.
- **Audit trail in the binary**: the build emits `build_manifest.yaml`
  alongside the artifact, listing every `.cpp` that linked in plus
  the reason it was included (`flight_essential`,
  `flight_optional[selected_by=lqr]`). The RSO can answer "what
  exactly is in this binary?" in one grep.
- **Reproducible across machines**: the resolver is deterministic
  (sorted dict iteration, fixed compiler flags pinned in the
  generator). Bit-exact `.bin` across Linux / macOS / CI runners.
- **Plays naturally with R7-001 (Mission Bundle)**: the bundle's
  `algorithms/` directory carries the resolved manifest set; the
  bundle's `firmware/build_manifest.yaml` is the resolver output.
- **No runtime regressions**: host tests still link against a
  "design superset" library that includes every algorithm, so
  `pytest py_glue/tests/` and `ctest` keep their current coverage.

## Consequences

**Positive**:

- ARM cross-compilation finally works (unblocks R2.3.10, R2.4.5,
  R2.4.6, R2.4.7, R2.4.8 — 5 sessions stuck behind Fissure J).
- Flight binary size: estimated 60-70% reduction (~3 MB → ~1 MB).
- Static-analysis scope shrinks to what actually flies.
- Per-mission MCDC coverage becomes tractable (smaller code under
  scope per mission).

**Negative**:

- ~20 algorithms now need a `.deps.yaml` — one-time authoring tax,
  ≈ 8 hours of work split across 2 sessions (J-R7.2.1 + a
  follow-up cleanup pass).
- The `generate_cmake.py` step adds ≈ 5 s to a clean build. We
  pay this once per mission build, never on incremental rebuilds.
- A typo in a `.deps.yaml::sources` entry produces a
  "missing symbol at link time" instead of a clear diagnostic.
  Mitigation: `dependency_resolver.py --check` validates every
  source path exists before invoking CMake.
- The host superset and the per-mission build can diverge in
  behaviour if an algorithm depends on a `flight_optional` it does
  not declare. We catch this with a parity test: spin up
  the same scenario under host superset + per-mission build, assert
  bit-exact trajectories.

## Implementation

| Artifact | Location | Owning session |
|---|---|---|
| `<algo>.deps.yaml` for ~20 algorithms | `data/algorithms/*.deps.yaml` | **J-R7.2.1** |
| `dependency_resolver.py` (manifest → resolved set) | `tools/dependency_resolver.py` | J-R7.2.2 |
| `generate_cmake.py` (resolved set → CMakeLists.txt) | `tools/generate_cmake.py` | J-R7.2.3 |
| `POST /api/simulationScenarios/{id}/build` (orchestrator) | `py_glue/m13_py/server/mission_build.py` | J-R7.2.4 |
| `build_manifest.yaml` emission | `generate_cmake.py` output | J-R7.2.3 |
| Host-vs-per-mission parity test | `py_glue/tests/test_per_mission_parity.py` | J-R7.2.4 |
| `jihad_core_flight` library split (DARE excluded) | `core_cpp/CMakeLists.txt` | J-R7.3.4 |

## Cross-references

- **Fissures closed**: **G** (algorithm manifests authored), **J**
  (DARE excluded from flight binary via `category: design_only` on
  `dare.deps.yaml`).
- **Related ADRs**: R7-002 (target profiles drive resolver
  filtering), R7-001 (bundle carries the resolver output and the
  resulting binary).
- **Discipline rules**: `AGENTS.md` §1 Rule #6 (source-set
  classification via `category`), Rule #8 (profile gating).
- **SRs**: SR-PMB-001 (manifest schema), SR-PMB-002 (resolver
  determinism), SR-PMB-003 (host-vs-per-mission parity).
- **Plan rows**: `PENDING_PLAN.md` §P1e (J-R7.2.1..5), §P1c
  (J-R7.3.0..4 for the DARE extraction half).

## Signature

| Role | Name | Ed25519 fingerprint | Date | Audit row ID |
|---|---|---|---|---|
| **GNC technical lead** | _pending_ | _pending_ | — | — |
| **DAL-B reviewer** | _pending_ | _pending_ | — | — |
