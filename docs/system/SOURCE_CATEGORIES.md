# Source Category Policy (AGENTS.md Rule #6)

> **Status**: Active enforcement from R7.3.4.X onwards. The CI gate
> currently runs in soft-mode (`--report` smoke check) so the
> migration of the remaining ~120 source files can land
> incrementally. R7.3.4b promotes the gate to strict `--check` once
> the full sweep is complete.
>
> **Audience**: every contributor who adds, moves, or substantially
> edits a `.cpp` file under `core_cpp/src/`.

---

## 1. Why this exists

`AGENTS.md` §1 Rule #6 mandates source-set classification:

> "Source-set classification (flight vs design) — every `.cpp` is
> classified explicitly. Header comment `// CATEGORY: <...>` +
> `<algo>.deps.yaml` for each algorithm. CI gate:
> `arm-none-eabi-nm jihad_core_flight.a | grep design_only_symbol`
> = empty."

This is hidden fault class **F2** in the JIHAD threat taxonomy
("source-set leak — design_only ships in flight"). The R7.3 chain
spent over a week chasing one instance of this exact bug:
`dare.cpp` was producing a `throw std::runtime_error` from its
constructor — that exception then dragged `__cxa_*` and `unwind_*`
symbols into the ARM link, which `arm-none-eabi-g++` refused under
`-fno-exceptions`. The flight binary couldn't compile.

The root cause wasn't `dare.cpp` itself — it was the absence of an
automated declaration that says *"this file is design-time tooling,
not flight code"*. Without that declaration, the build system has no
basis to refuse the file's entry into the ARM library.

The tool that enforces the policy is
**`tools/source_category_check.py`** (R7.3.4.X). The full
human-readable policy lives in this document.

---

## 2. The three categories

| Label | When to use | Examples in the tree today |
|---|---|---|
| **`flight_essential`** | Always ships in the flight binary, regardless of which controller / estimator / guidance the operator picks. Foundational math, safety state machines, sensor primitives, FDIR. | `math/quaternion.cpp`, `safety/pyro_arming.cpp`, `nav/wmm.cpp`, `nav/air_data.cpp`, `fdir/voting.cpp`, `dynamics/atmosphere.cpp`, `gnc/triple_imu_voter.cpp`. |
| **`flight_optional`** | Ships only when the signed FlightGncPackage selects an algorithm this TU implements. The package compiler resolves the typed control/navigation/guidance/allocation ids; no mission identity participates. | `nav/ekf15.cpp` (active iff `navigation_id=="ekf15"`) and other algorithms admitted by the closed package-supported sets. |
| **`design_only`** | **Never** reaches the flight binary. Pure design-time tooling: covariance analysis, stability margins, browser-side previews, offline gain-table generation, vendor model exporters. | `design/covariance_homing.cpp`, `design/stability_analyzer.cpp`, `wasm/wasm_bindings.cpp`. |

### Two further rules

1. **No silent leaks** — every file in the ARM library
   (`libjihad_core_flight.a`) must be `flight_essential` or
   `flight_optional`. The CI ARM-canary script (`tools/check_arm_canary.sh`)
   asserts this by enumerating symbols with `arm-none-eabi-nm`. A
   single `design_only` symbol appearing in the canary triggers a CI
   failure.

2. **No category drift** — once a file is tagged, the tag is part of
   the contract. Re-classifying flight_essential → design_only (for
   example) requires a paired update to every consumer plus a fresh
   ARM canary pass to prove the symbol no longer leaks.

### Data-artifact classification — MSIS atmosphere profiles (J-ENV-MSIS, Rule #6/#8)

The empirical-atmosphere feature (Phase 6 of
`PLANS/ENV_MSIS_ATMOSPHERE/00_MSIS_ATMOSPHERE_PLAN.md`) splits across the
categories as follows — the **data is design-side, the consumer is flight
code**:

| Artifact | Category / reach | Rationale |
|---|---|---|
| `tools/msis_atmosphere_generator/` (pymsis offline generator) | `design_only` tooling (Python — never compiled, never shipped) | Generates the frozen climatology CSVs offline. NRLMSISE-00 itself is **never ported** to C++ (plan §D3). |
| `web/public/data/atmosphere_profiles/**` (sealed CSV library) | Design/server-side **data** — never flashed to an MCU | Loaded by the FastAPI server (sim runs) and the browser (`web/src/lib/atmosphere/` WASM/JS preview). The MCU flight image carries **no tabulated MSIS column**. |
| `core_cpp/src/dynamics/atmosphere.cpp` (`AtmosphereModel`) | `flight_essential` (unchanged) | The SAME consumer serves both paths: on the flight target it is initialised with the built-in truncated ISA table; in sim/design runs the server feeds it a tabulated MSIS column. No MSIS math enters the TU — only table lookup + interpolation that was already flight code. |
| Onboard atmosphere truth (Rule #8 `mcu` profile) | baro sensor + truncated ISA | The flight estimator corrects the analytic column with the **measured** baro pressure; a climatology table adds mass + certification surface without adding onboard truth. `atmosphere_profile_id` is a SimulationScenario/server-run field and is not admitted to FlightGncPackage. |

CI reach: the seal + manifest gate is
`tools/regenerate_atmosphere_index.py --check` (SR-ENV-ATM-MSIS-002); the
ARM canary (`tools/check_arm_canary.sh`) continues to prove no
`design_only` symbol leaks — the MSIS feature adds **zero** new symbols to
the flight archive.

---

## 3. Header format

A category header is a single comment line, anywhere in the first
**30 lines** of the `.cpp` file, matching this pattern:

```cpp
// CATEGORY: flight_essential
```

Acceptable variants (recognised by `tools/source_category_check.py`):

```cpp
// CATEGORY: flight_essential
// CATEGORY:flight_essential
//  CATEGORY:  flight_essential
//CATEGORY: flight_essential
    // CATEGORY: flight_essential   (indented is fine)
// category: flight_essential       (case-insensitive marker)
```

The **label** itself is case-sensitive — it must be exactly one of
`flight_essential`, `flight_optional`, or `design_only`. Any other
token triggers the `invalid_token` failure mode of the tool.

### Recommended placement

Place the marker immediately after the existing SPDX + filename
banner, separated by a blank-comment line, and follow it with a
one-line rationale that future readers can scan:

```cpp
// SPDX-License-Identifier: Apache-2.0
// jihad/nav/wmm.cpp — Simplified IGRF-style magnetic model.
//
// CATEGORY: flight_essential
// Rule #6 (AGENTS.md §1): Declination + reference field needed by every
// magnetometer-aided estimator on every mission profile. Allocation-free
// and deterministic — safe for the mcu profile.
//
// (existing description continues here…)
```

The first `// CATEGORY:` match wins, so a file containing both a
real header and a string literal like `"CATEGORY: foo"` inside an
HTML template is fine — the literal isn't a comment line.

---

## 4. Companion manifest — `<algo>.deps.yaml`

Every named **algorithm** (controller, estimator, guidance, safety
subsystem) also carries a sibling YAML manifest that the
DependencyResolver (J-R7.2.2) and DynamicCMakeGenerator (J-R7.2.3)
read to assemble FlightGncPackage-selected builds. The manifest lives next to the
primary source file:

```
core_cpp/src/gnc/lqr_controller.cpp
core_cpp/src/gnc/lqr_controller.deps.yaml   ← the manifest
```

Schema (v1):

```yaml
algorithm: lqr_controller             # snake_case id
display_name: "Linear Quadratic Regulator (LQR)"
kind: controller                       # controller | estimator | guidance | safety | …
category: flight_optional              # ← must match the .cpp header

sources:                               # all .cpp files this algo owns
  - core_cpp/src/gnc/lqr_controller.cpp
  - core_cpp/src/gnc/lqr_scheduler.cpp

transitive_deps:                       # every .cpp pulled in via #include
  - path: core_cpp/src/gnc/lqr_error.cpp
    category: flight_essential
  - path: core_cpp/src/math/quaternion.cpp
    category: flight_essential
  - path: core_cpp/src/math/dare.cpp
    category: flight_optional          # transitional, R7.3.4b will split

tuning_artifact:                       # optional — null if no offline data
  path: data/gain_tables/lqr_attitude_default.bin
  format: jihad-gain-table-v1
  produced_by: tools/dare_offline_runner.py + tools/pack_gain_table.py
  required: true

applicable_profiles: [mcu, linux, accelerated]
excluded_from_profiles: []

tick_time_us_estimate: 12              # worst-case per tick, Cortex-M7F @ 480 MHz

requirements:                          # SR ids in SRS.yaml
  - SR-CTL-LQR-001
  - SR-CTL-LQR-LOADER-003
  - SR-CTL-GAIN-TABLE-002

owner: GNC team
dal: B
status: production                     # production | partial | draft
notes: >
  Free-form notes for the reviewer. Be explicit about activation
  conditions and any cross-target caveats.
```

### Manifests in the tree (125)

As of J-R7.2.1 (2026-05-18), **125 manifests** cover the full
algorithm inventory: 29 `flight_essential` + 41 `flight_optional` +
55 `design_only`. Every `.cpp` with a `// CATEGORY:` header has a
corresponding `.deps.yaml` manifest.

Run `find core_cpp/ -name '*.deps.yaml' | wc -l` to verify the count.

---

## 5. How to add a new file

1. **Pick the category.** Use §2 of this document. If genuinely
   unsure, post a question — defaulting to `flight_essential` is
   not safe (it grows the ARM library without justification).

2. **Add the header.** Drop the four-line block (see §3) right
   after the SPDX banner.

3. **If the file is a new named algorithm**, also create the
   sibling `<algo>.deps.yaml` (§4). Reuse the closest existing
   manifest as a template.

4. **Run the tool locally** before pushing:

   ```bash
   python3 tools/source_category_check.py --check
   python3 -m pytest py_glue/tests/test_source_category_check.py -q
   ```

   `--check` reports zero offenders when every `.cpp` is tagged.
   While the migration is in progress, `--missing` lists only the
   still-untagged files — useful for picking the next batch.

5. **Cross-compile** with the ARM canary if the file is candidate
   for the flight library:

   ```bash
   ./tools/check_arm_canary.sh                  # non-STRICT
   JIHAD_ARM_CANARY_STRICT=1 ./tools/check_arm_canary.sh   # -fno-exceptions
   ```

---

## 6. How to re-classify an existing file

Re-classification is a contract change. Follow this sequence:

1. **Audit the consumers.** `rg "<filename>"` across `CMakeLists.txt`,
   `.deps.yaml`, header `#include` graphs, and the ARM canary
   manifest in `tools/check_arm_canary.sh`.

2. **Update the header.** Edit the `// CATEGORY:` line in the
   primary `.cpp` file.

3. **Update every `<algo>.deps.yaml`** that mentions the file under
   `sources:` or `transitive_deps:`.

4. **Update `tools/check_arm_canary.sh`** if the file enters or
   leaves the flight canary's exact-six-TU list. Re-run the canary
   in both normal and STRICT mode.

5. **Add a `PROGRESS.md` entry** describing the rationale (which
   AGENTS.md rule changed, which test pass was the trigger).

6. **Land the SR amendment** if the categorisation appears in a
   signed requirement (`SR-CTL-FLIGHT-CANARY-001`,
   `SR-CTL-LQR-LOADER-003`, etc).

---

## 7. CI enforcement

### Soft-mode gate (active from R7.3.4.X)

The `python-full-suite` job in `.github/workflows/test.yml` runs
two checks on every push / pull-request:

1. **Tool tests** — `pytest py_glue/tests/test_source_category_check.py`
   (24 tests) ensures the parser / discovery / CLI all behave per
   spec.

2. **Smoke report** — `python3 tools/source_category_check.py --report`
   followed by a JSON sanity assertion that (a) the schema is v1,
   (b) zero files carry an `invalid_token` value. Files still
   missing a category do **not** fail the build in soft mode.

### Strict-mode gate (planned for R7.3.4b)

Once every `.cpp` under `core_cpp/src/` carries a valid category,
the smoke step flips to `--check` and starts failing on any missing
header. At that point:

- New files **must** declare a category in the same PR that adds
  them.
- The strict canary in `cpp-embedded` is extended to assert that
  zero `design_only` symbols appear in `libjihad_core_flight.a`.

### Local pre-commit hook (optional)

Add to `.git/hooks/pre-commit`:

```bash
#!/usr/bin/env bash
python3 tools/source_category_check.py --check
```

---

## 8. Cross-references

- `AGENTS.md` §1 Rule #6 — the policy this document implements.
- `tools/source_category_check.py` — the enforcement tool
  (R7.3.4.X, `SR-RULE6-001`).
- `tools/check_arm_canary.sh` — the companion gate that proves no
  host-only symbol leaks into the flight library
  (`SR-CTL-FLIGHT-CANARY-001`).
- `docs/system/AUTHORITY_SEPARATION.md` — current build authority boundary
  ("design_only leaks into flight binary") is the live evidence
  ledger for this category of bugs.
- `PENDING_PLAN.md` §P1c (J-R7.3.4a / J-R7.3.4.X / J-R7.3.4b) —
  the session sequence that lands this policy and the full library
  split it unlocks.
- `PROGRESS.md` — closure entries for each session in the chain.

---

## 9. Future work

| Session | Scope |
|---|---|
| **R7.3.4b** | Sweep the remaining ~120 source files; promote CI to strict `--check`; split `jihad_core_flight` from `jihad_core_design`; produce the final 5-way ARM link acceptance gate (R2.3.10 + R2.4.5/6/7/8). |
| **R7.2.1** | Author the additional ~15 `<algo>.deps.yaml` manifests for the controllers, estimators, and guidance laws not yet covered by R7.3.4.X. |
| **R7.2.2** | Maintain `tools/dependency_resolver.py` as the package-slice resolver: `.deps.yaml` + typed FlightGncPackage selection + target profile → exact source list. |
| **R7.2.3** | Implement `tools/generate_cmake.py` that turns the resolver output into a `CMakeLists.txt` fragment the firmware build can consume. |
| **R8 (Linux profile)** | Honor `applicable_profiles` so files tagged `mcu`-only are excluded from `jihad_core_linux`, and `linux`-only algorithms (LMPC / factor_graph) are included only when the target profile says so. |
