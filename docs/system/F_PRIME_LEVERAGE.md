# JIHAD — F´ (F Prime) Leverage Plan (v1 — amended 2026-05-10)

> **Status**: v1 (2026-05-10). Scope unchanged from v0 (2026-05-09); only the consistency note in §0 is added.
> **Scope**: define where F´ (Apache 2.0, NASA JPL) can complement JIHAD R2-R4, where it cannot, and how to integrate without breaking real-time guarantees.
> **Non-goal**: F´ is **not** a wholesale replacement for any JIHAD subsystem. It is a **soft-RT toolkit + architecture reference + heritage asset**.
> **Owner**: GNC-L (proposes); FAB (approves DAL ≥ B adoptions).

---

## 0. v1 amendment (2026-05-10) — consistency with PX4_LEVERAGE v2

`PX4_LEVERAGE.md` was upgraded to v2 (vendored fork + adaptation). The F´ leverage already followed the same pattern from v0 (§2.1: "verbatim or near-verbatim — soft-RT zones only"), so no scope correction is needed here. This v1 stamp exists only to:

1. **Document the parallel**: F´ services (`Fw/Tlm/`, `Fw/Cmd/`, `Svc/CmdSequencer/`, etc.) are vendored verbatim into `embedded/services/` then adapted to JIHAD's HAL + RT-zone discipline. Same lifecycle as PX4 drivers under `PX4_LEVERAGE.md` v2 §2.2, just confined to soft-RT zones.
2. **Confirm the Pixhawk 6X target**: F´ services are platform-agnostic (NuttX, Linux, POSIX), so the Pixhawk 6X primary path (per `BOARD_DECISION.md` v2) does not change F´ leverage scope. Activation trigger remains R2.7 (HIL bench + telemetry pipeline), unchanged.
3. **Heritage citation unaffected**: F´ flight heritage (Ingenuity, MarCO, NICER, etc.) continues to strengthen JIHAD's safety case for the soft-RT services regardless of which board they run on.

No deltas in §1-§13 below. The v0 content is retained verbatim and remains the active spec.

---

## 1. License posture

F´ is **Apache 2.0** — fully permissive for closed-source DAL certification.

| Action | Allowed | Note |
|---|---|---|
| Verbatim copy of files | ✅ | Keep header + add JIHAD copyright + DAL banner |
| Static link in flight binary | ✅ | No GPL contamination |
| Submodule / vendored fork | ✅ | Pin to release tag, never `devel` |
| Modification + closed-source release | ✅ | Apache 2.0 patent grant included |
| Claim "F´-derived" | ✅ | Heritage strengthens safety case |
| Claim "NASA-certified" | ❌ | F´ heritage ≠ JIHAD certification — JIHAD certifies its own integration |

---

## 2. What we leverage (3 categories)

### 2.1 Library adoption (verbatim or near-verbatim — soft-RT zones only)

| Asset | Source path in F´ | JIHAD target | Estimated saving |
|---|---|---|---|
| Telemetry channel framework | `Fw/Tlm/`, `Svc/TlmChan/` | `embedded/services/telemetry/` | 4 weeks |
| Event/log framework | `Fw/Log/`, `Svc/ActiveLogger/` | `embedded/services/events/` | 3 weeks |
| Command dispatch + ack/nack | `Fw/Cmd/`, `Svc/CmdDispatcher/` | `embedded/services/commands/` | 4 weeks |
| Time-tagged sequence executor | `Svc/CmdSequencer/` | `embedded/services/sequencer/` | 5 weeks |
| Health/heartbeat monitor | `Svc/Health/` | `embedded/services/health/` | 2 weeks |
| Buffer manager (zero-copy patterns) | `Svc/BufferManager/` | `embedded/services/buffers/` | 2 weeks |
| Linux/POSIX OS abstraction (host tests) | `Os/Posix/` | `embedded/host/` | 1 week |

**Total potential saving**: ~21 weeks (~5 months) on R2.7+ ground/services path.

### 2.2 Architecture patterns (study + apply, no code)

| Pattern | Source in F´ | Adoption gate |
|---|---|---|
| Component-port typed connections | `Fw/Comp/`, `.fpp` examples | After R2.2 (RTOS chosen) |
| Active vs passive component dichotomy | `Fw/Comp/PassiveComponentBase` | After R2.6 (FDIR design) |
| Generated test harness pattern | `Autocoders/Python/test/` | After R2.7 (HIL bench live) |
| Topology-as-code (ports → DAG) | `Ref/Top/` examples | After R3.5 (mission sequencing) |

### 2.3 Tooling (use as standalone or fork)

| Tool | Repo | JIHAD use |
|---|---|---|
| F´ GDS (Ground Data System) | `Gds/` | Secondary GCS for telemetry-only ops; complements Vue 3 GCS |
| FPP CLI tools | `Autocoders/`, `fpp` repo | Use as code-gen helpers, NOT as required workflow |
| `gds.html` browser GUI | `Gds/src/fprime_gds/` | Reference for JIHAD bench dashboards |

---

## 3. What we explicitly do NOT take

| Asset | Why not |
|---|---|
| F´ in hard-RT loops (1kHz control, 200Hz EKF, 100Hz guidance) | F´'s queue-based message passing adds non-deterministic overhead. JIHAD hard-RT zone forbids it |
| FPP language as required workflow | Adds toolchain complexity. Use F´ as a C++ library, not a code-gen pipeline |
| Spacecraft-specific components (eclipse, sun-keep-out, DSN) | Irrelevant for tactical missile (seconds-to-minutes flight) |
| Thread-per-component model in flight binary | Threading model is non-deterministic for DAL A. Soft-RT zones only |
| F´ scheduler / RateGroupDriver | JIHAD's own RTOS scheduler (R2.2) handles this with deterministic timing |
| Wholesale topology adoption | F´ topologies designed for spacecraft missions; tactical missile topology is fundamentally different |

---

## 4. Adoption pipeline (per asset)

Every F´-derived asset must pass the **9-station pipeline** + extra audit:

```
Standard JIHAD pipeline:
  SR → C++ → unit test → binding → parity → endpoint → API test → UI → E2E

F´ leverage extra steps:
  S0. Provenance: cite F´ commit hash + file path in source header
  S1. License compliance: Apache 2.0 NOTICE retained + JIHAD copyright added
  S2. RT-zone classification: declare which RT zone the asset operates in
       (hard-RT components are FORBIDDEN — only soft-RT and best-effort allowed)
  S3. DAL re-classification: F´ heritage is NOT a substitute for JIHAD DAL
  S4. Reviewer independence (DAL ≥ B): F´ origin is NOT a substitute for review
  S5. WCET measurement on target HW: prove the component fits its RT-zone budget
```

**Rule**: F´ origin grants zero exemption from JIHAD QA gates. F´ heritage strengthens safety case **only after** JIHAD-side qualification.

---

## 5. Phase mapping (when this plan activates)

| JIHAD phase | F´ leverage active | Acceptance |
|---|---|---|
| R2.0 (board decision) | ❌ inactive | n/a |
| R2.1 (board manifest) | ❌ inactive | n/a |
| R2.2 (RTOS + clock) | ❌ inactive | JIHAD RTOS choice independent of F´ |
| R2.3-R2.5 (drivers) | ❌ inactive | PX4 leverage zone, not F´ |
| R2.6 (FDIR) | 🟡 study patterns | Active vs passive component model |
| **R2.7 (HIL bench + telemetry)** | ✅ **active — primary leverage window** | Telemetry, events, commands frameworks |
| R2.8 (manufacturing tooling) | 🟡 reference GDS | Bench dashboard inspiration |
| R2.10 (safety case) | 🟡 cite heritage | F´ on Ingenuity strengthens DAL argument |
| R2.14 (live params) | 🟡 reference | F´ has parameter system, but JIHAD's own + Ed25519 is preferred |
| R3.x (controllers/guidance/nav) | ❌ inactive | Hard-RT zone — F´ forbidden |
| **R3.5 (mission sequences)** | ✅ active | Time-tagged command sequence executor |
| R4.x (manufacturing/cert) | 🟡 cite heritage in safety case | NASA NPR 7150.2 compliance reference |
| R5.x (test infra) | 🟡 GDS as secondary GCS | Optional bench tool |

---

## 6. Decision gate (per asset, before merge)

Before any F´-derived code merges to JIHAD `main`:

```
[ ] Provenance recorded: F´ git SHA + file path + retrieval date
[ ] Apache 2.0 NOTICE preserved + JIHAD copyright added
[ ] RT-zone declared in source header (must be soft-RT or best-effort)
[ ] WCET measured on target HW (≤ budget for declared zone)
[ ] DAL classified by JIHAD (not "inherited" from F´)
[ ] SR added to docs/system/SRS.yaml
[ ] Independent reviewer assigned if DAL ≥ B
[ ] Unit test in JIHAD style (GoogleTest, not F´ autocoder-generated)
[ ] No F´-specific runtime dependencies leak into hard-RT path
[ ] Threading model documented: must NOT spawn threads in flight binary
```

If any box fails → asset is rejected.

---

## 7. Sync strategy

| Cadence | Action |
|---|---|
| Once (foundation) | Clone F´ to `external/fprime/` pinned to v3.4.x release tag. Add to `.gitignore` |
| Quarterly | Scan F´ release notes for fixes affecting **adopted assets**. Open R2.X.Y session per fix |
| Per-session (services work) | Grep `external/fprime/` for the specific service before writing code |
| Per-fork (GDS) | Annual sync from upstream into JIHAD fork |

**Forbidden**: floating dependency on F´ `devel` branch. Every adoption pins a specific release tag.

---

## 8. RT-zone classification (mandatory)

Every F´-derived component must declare its RT zone in source header:

```cpp
// File: embedded/services/telemetry/tlm_channel.cpp
// SPDX-License-Identifier: Apache-2.0
// Original: F´ Svc/TlmChan/TlmChanComponentImpl.cpp @ commit abc1234
// Adapted for JIHAD by GNC-L on 2026-XX-YY under DAL: C
// JIHAD RT zone: soft-RT (telemetry pipeline)
// Forbidden in: hard-RT zones (control 1kHz, EKF 200Hz, guidance 100Hz)
// WCET budget: 500µs per channel update; measured on jihad-fc-v1
```

**Anyone modifying this header without measurement = revert commit.**

---

## 9. Heritage value (safety case argument)

F´ has flown on:
- **Mars Helicopter (Ingenuity)** — 72 successful flights, 2021-2024
- **MarCO CubeSats** — Mars 2018 mission
- **NICER, ASTERIA, RainCube, ISARA, M-Cubed-2** — multiple LEO missions
- **EELS** (Exobiology Extant Life Surveyor) — JPL prototype

For DAL audit (R4.2), this heritage is citable as:

```
SR-CRT-NNN: JIHAD telemetry framework derives from F´ NASA JPL flight software
  (Apache 2.0). F´ has flight heritage on Ingenuity (Mars 2021), MarCO (2018),
  and 5+ LEO missions. JIHAD's adoption is qualified independently per JIHAD QA
  gates (§4, §6 of F_PRIME_LEVERAGE.md). NASA NPR 7150.2 compliance of upstream
  F´ supports JIHAD's safety case under DO-178C §5.4 (previously developed
  software).
```

This argument **does not exempt** JIHAD from its own qualification — it **strengthens** it.

---

## 10. Forbidden anti-patterns

| Anti-pattern | Risk | Correction |
|---|---|---|
| F´ component in hard-RT loop | Non-deterministic timing → DAL A failure | RT zone enforcement (§8) |
| Wholesale F´ topology adoption | Heavy framework overhead, irrelevant features | Cherry-pick services only |
| FPP autocoder in JIHAD CI | Toolchain complexity, dual workflow | Hand-write C++ that mimics generated style |
| Trusting F´ for DAL inheritance | Cert audit fails | DAL classified fresh per JIHAD |
| F´ thread-per-component in flight binary | Threading non-determinism | Single-threaded execution; F´ services run on host/bench only |
| Floating `devel` dep | Surprise breakage | Pin SHA |

---

## 11. Activation trigger

This plan **does nothing** until R2.7 opens (HIL bench + telemetry pipeline session). At that point:

1. Foundation: `git clone --depth 1 --branch v3.4.0 https://github.com/nasa/fprime external/fprime`
2. First adoption: telemetry channel framework port (J-R2.7.X) under DAL C
3. First decision-gate run-through (§6) — sets the precedent for all subsequent adoptions

Until then this is forward-looking documentation only. No F´ code enters JIHAD before R2.7.

---

## 12. Comparison with PX4 leverage (relationship)

F´ and PX4 leverage are **complementary, not competing**:

| Aspect | PX4 leverage (`PX4_LEVERAGE.md`) | F´ leverage (this plan) |
|---|---|---|
| License | BSD-3 | Apache 2.0 |
| Primary value | sensor drivers + board init | telemetry + events + sequences + heritage |
| RT zone | hard-RT drivers OK | **soft-RT only** (forbidden in hard-RT) |
| Activation | R2.3 (drivers) | R2.7 (services) |
| Heritage citation | weak (drone hobby community) | strong (Mars Helicopter, NASA NPR 7150.2) |
| Tooling fork | Flight Review | GDS |

JIHAD takes from both, in different layers. PX4 fills layers 4-5 (drivers, board); F´ fills layers 7 partially (services for ground/bench).

---

## 13. References

- F´ source: github.com/nasa/fprime (Apache 2.0)
- License: apache.org/licenses/LICENSE-2.0
- Ingenuity flight software: nasa.gov/ingenuity
- NASA NPR 7150.2 (software classification): nodis3.gsfc.nasa.gov/npg_img/N_PR_7150_002D
- F´ user guide: nasa.github.io/fprime
- JIHAD pipeline: `PENDING_PLAN.md` §2.1 (9 stations)
- DAL classification: `PENDING_PLAN.md` §2.3
- Sister plan: `docs/system/PX4_LEVERAGE.md`
