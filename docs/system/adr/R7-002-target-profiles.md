# ADR R7-002 — Target Profiles (mcu / linux / accelerated)

## Status

ACCEPTED (2026-05-18)

## Context

JIHAD must run on hardware classes that are physically and
computationally **incommensurate**:

- **Pixhawk 6X** (STM32H7, 480 MHz, 1 MB RAM, no FPU exceptions,
  no dynamic memory in flight) — the production flight controller.
- **Raspberry Pi 5 / Jetson Nano** (ARM Cortex-A76, 4-8 GB RAM,
  Linux userspace, full pthread + malloc) — heavier algorithms
  (LMPC, factor-graph smoothers, image-based seekers).
- **Jetson Orin / Snapdragon** (GPU + DSP + NPU + multi-core)
  — ML / CV target recognition, RL guidance.

Today, the algorithm registry has no machine-readable answer to
"does this algorithm fit on this board?". The UI offers Nonlinear
MPC for selection alongside Pixhawk 6X — the resulting build
either fails to link (no malloc), runs out of memory at first
solve, or trips the watchdog at 1.7 ms tick. Fissures E (Pixhawk
6X missing from catalog) and G (no algorithm manifests) both
depend on this missing taxonomy.

## Options Considered

| ID | Option | Pros | Cons |
|---|---|---|---|
| A | Compile-time `#ifdef` flags per board | familiar to embedded devs | runtime introspection impossible; UI cannot filter; combinatorial explosion |
| **B** | String label `profile: mcu \| linux \| accelerated` on `board.yaml`; algorithms declare `applicable_profiles: [...]` | machine-readable; UI can grey-out; validator runs server-side | requires explicit author intent on every algorithm |
| C | Numeric thresholds (CPU MHz, RAM MB, FPU class) | precise; future-proof | over-engineered for 3 well-known classes; thresholds drift with algorithm parameter choices |
| D | Capability bitmask (`HAS_LINUX`, `HAS_GPU`, …) | composable | bitmask exploded with every new device; YAML readability dies |
| E | Runtime probe (let the algorithm test itself on boot) | self-correcting | fails on-target — too late; not auditable; DAL-B blocker |

## Decision

**(B) — three frozen target profiles declared on the board and
mirrored on every algorithm.**

```yaml
# embedded/boards/pixhawk-6x/board.yaml
profile: mcu

# data/algorithms/nmpc.deps.yaml
applicable_profiles: [linux, accelerated]
excluded_from_profiles: [mcu]
```

| Profile | Hardware examples | RAM floor | Allocator | Exception model | Typical algos |
|---|---|---|---|---|---|
| **mcu** | Pixhawk 6X, MicoAir H743 | ≤ 1 MB | static pool only | forbidden | LQR, Three-loop, SMC, H∞, INDI subset |
| **linux** | RPi 5, Jetson Nano (CPU side) | ≥ 1 GB | malloc | allowed | mcu set + LMPC + UKF15 + factor-graph |
| **accelerated** | Jetson Orin, Snapdragon | ≥ 4 GB + GPU | malloc + CUDA | allowed | everything + NMPC live + ML/CV/RL |

The set is **closed** for R7. Adding a fourth profile requires a
superseding ADR (`R7-NNN`).

## Rationale

- **Three classes match the procurement reality**. Today only
  `mcu` ships; `linux` and `accelerated` are scoped in R8 but
  the schema is already in place so R7.1+ code does not bake
  the assumption "MCU = always".
- **Server-side enforcement** (per Rule #3, backend-first):
  `POST /api/simulationScenarios/validate` returns 422 with a clear
  `incompatible_profile` error before the operator reaches the
  build button. The UI greys out incompatible algorithms with a
  tooltip explaining why (Fissure E + G integration).
- **Strict subset relation**: a `linux`-profile algorithm can
  always run on `accelerated` (subset transitivity). The validator
  encodes this so we don't need to enumerate every
  (algo, profile) pair separately.
- **`forbidden` vs `allowed` exception model** is intentionally
  blunt: DAL-A flight code does not allocate. Period.

## Consequences

**Positive**:

- The validator in J-R7.4.4 has a single source of truth.
- R8 (Linux profile bring-up) becomes a config exercise, not an
  architecture exercise — the schema already accepts `linux`.
- Operators cannot ship NMPC to a Pixhawk by accident.
- `arm-none-eabi-nm` post-link sanity check (CI gate, P0.8.x) is
  scoped: `mcu` profile binaries must not export
  `_design_only_*` symbols (Fissure I dependency).

**Negative**:

- A new algorithm authoring step: each `*.deps.yaml` must declare
  `applicable_profiles`. Forgetting this defaults to *nothing
  permitted* (fail-closed), which is loud but disruptive.
- The schema cannot express "runs on RPi 5 but not RPi 3" — that
  would need a sub-profile dimension. We accept this; if the
  granularity bites, we write `R7-NNN-rpi-subprofiles.md`.
- Three-loop algorithms that only work on `accelerated` due to
  *runtime* (not RAM) constraints (e.g. NMPC at 1 kHz) are
  permitted by this schema. We rely on R7-003 (per-mission build)
  + benchmark gates to catch that.

## Implementation

| Artifact | Location | Owning session |
|---|---|---|
| `profile` schema on `board.yaml` | `tools/board_manifest_validator.py` | **J-R7.4.1** |
| `applicable_profiles` + `excluded_from_profiles` schema on `<algo>.deps.yaml` | `shared/schemas/algorithm_deps.json` | J-R7.4.2 (extends R7-003) |
| UI capability filter (disables incompatible algorithms) | `web/src/components/gnc/GncNavigationCard.vue`, `GncControlCard.vue`, `GncAllocationCard.vue` | J-R7.4.3 |
| Server validator returning 422 + machine-readable error | `POST /api/simulationScenarios/validate` | J-R7.4.4 |
| `arm-none-eabi-nm` sanity check | `.github/workflows/test.yml` cpp-embedded job | post-R7.3.4 |

## Cross-references

- **Fissures closed**: **E** (Pixhawk 6X gets a profile and lands
  in the catalog correctly), **G** (algorithm manifests declare
  applicable profiles).
- **Related ADRs**: R7-001 (Mission Bundle carries the resolved
  profile in `manifest.yaml::target.profile`), R7-003 (per-mission
  build consumes the profile to select sources).
- **Discipline rules**: `AGENTS.md` §1 Rule #8 (Target Profile
  Explicitness) is enforced by this ADR.
- **SRs**: SR-PROFILE-001 (schema), SR-PROFILE-002 (validator
  422 contract), SR-PROFILE-003 (UI greying).
- **Plan rows**: `PENDING_PLAN.md` §P1f (J-R7.4.1..4).

## Signature

| Role | Name | Ed25519 fingerprint | Date | Audit row ID |
|---|---|---|---|---|
| **GNC technical lead** | _pending_ | _pending_ | — | — |
| **DAL-B reviewer** | _pending_ | _pending_ | — | — |
