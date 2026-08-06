# LAUNCHER ARCHETYPE — Single-Source-of-Truth + Codegen Plan (J-LARCH-SSOT)

> **Status: OPEN — not started.** Founding finding: the 10-archetype launcher
> list is hand-copied across 12+ sites in 5 languages/layers with **no
> generator and no cross-language parity gate**. Adding an 11th archetype in
> one layer passes every test while the others stay stale. This plan closes the
> Rule #52 (Enum Cross-Language Codegen) violation completely.

---

## ملخّص بالعربية (لماذا هذه الخطة)

قائمة أنواع القاذفات (عشرة أنواع: `free_body`، `rail`، `tube` ... `aircraft_rail`)
مكتوبة **بخطّ اليد ومكرّرة في أكثر من اثني عشر موضعاً** عبر الواجهة، الخادم،
ملفّ المخطّط، أداة الترحيل، ومحرّك سي++. لا يوجد **مولّد واحد** ولا **بوّابة فحص**
تضمن تطابقها. النتيجة: أيّ إضافة في مكان واحد تترك البقية قديمة بصمت.

**الحلّ الجذري** (هذه الخطة): مصدر واحد للحقيقة في ملفّ بيانات
`shared/schemas/launcher_archetypes.yaml`، ومنه **يُولَّد** كلّ تمثيل تلقائياً،
مع **بوّابة فحص آلية** تكسر البناء عند أيّ اختلاف. النمط منسوخ من حلٍّ موجود
ومُجرَّب في المستودع (`tools/taxonomy_codegen.py`).

---

## 1. Authority

- **AGENTS.md §1 Rule #52** — Enum Cross-Language Codegen (C++ ↔ TS/Python mirror): every cross-language enum MUST be **generated**, hand-written mirrors are a blocker. This is the rule the finding cites.
- **Rule #14** — Cross-Language Schema Parity (the wire-level CI gate discipline).
- **Rule #15** — Root-Cause (fix the duplication mechanism, not one copy).
- **Rule #20** — Determinism (the refactor MUST be bit-exact: same 10 ids, same order, same behaviour).
- **Rule #21** — Portability (codegen must not require a C++ build/pybind to regenerate the TS/Python side).
- **Rule #22 / #23 / #24** — Maintainability / Reusability / Extensibility (one pattern reused from `taxonomy_codegen.py`; adding an archetype becomes one edit + regen).
- **Rule #59** — Test-the-tester (the new gate ships with its own unit tests).
- **Reference precedent in-repo:** `tools/taxonomy_codegen.py` + `shared/schemas/vehicle_taxonomy.yaml` → `py_glue/m13_py/server/vehicle_taxonomy_generated.py` + `web/src/types/vehicle_taxonomy.generated.ts`, gated by `python3 tools/taxonomy_codegen.py --check`.
- **Enum-codegen infra precedent:** `tools/enum_codegen.py` / `tools/cpp_enum_codegen.py`, registry `docs/system/ENUM_CODEGEN_REGISTRY.yaml`, freshness gate `tools/check_enum_codegen_freshness.py`.

---

## 2. Goal

A single human-edited data file is the **only** place the launcher-archetype
id-set + canonical order lives. Every other representation is a generated
artifact carrying a `DO NOT EDIT` banner, and a CI gate fails the PR on any
drift OR on any newly-introduced hand-written copy.

**After J-LARCH-SSOT closes, the "add an 11th archetype" playbook is:**

1. Add one entry to `shared/schemas/launcher_archetypes.yaml`.
2. Add the C++ `ILauncherModel` subclass + its `JIHAD_REGISTER_LAUNCHER(...)` block + files (unchanged physics workflow).
3. Run `python3 tools/launcher_archetype_codegen.py` → all generated artifacts (C++ enum header, Python, TS, JSON-Schema `$def`) update atomically.
4. Author its parity envelope in `LAUNCHER_PARITY_ENVELOPES.yaml`.

If any of steps 1/3 is skipped, **the gate goes red** — silent drift becomes impossible.

---

## 3. Context — the duplication inventory (verified 2026-06-30)

The same 10-element list (or its `Literal`/`enum`/union form) is hand-maintained
in **all** of these. This is the surface the plan eliminates.

| # | Layer | Site | Form |
|---|---|---|---|
| 1 | Python server | `@/home/yoga/FULL/m13/py_glue/m13_py/server/schema_loader.py:67-78` | `LAUNCHER_ARCHETYPES` tuple |
| 2 | Python server | `@/home/yoga/FULL/m13/py_glue/m13_py/server/rockets.py:137-147` | `LaunchSpec.launcher_type` `Literal` |
| 3 | Python server | `@/home/yoga/FULL/m13/py_glue/m13_py/server/rockets.py:656-666` | second model `launcher_type` `Literal` |
| 4 | Python server | `@/home/yoga/FULL/m13/py_glue/m13_py/server/rockets.py:1853-1856` | `_CANONICAL_LAUNCHER_ARCHETYPES` frozenset |
| 5 | Python server | `@/home/yoga/FULL/m13/py_glue/m13_py/server/rockets.py:1913-1916` | inline duplicate set |
| 6 | Python server | `@/home/yoga/FULL/m13/py_glue/m13_py/server/schemas.py:419-430` | `LaunchModeSpec.launcher_type` `Literal` |
| 7 | TypeScript UI | `@/home/yoga/FULL/m13/web/src/types/rocket.ts:235-259` | union type + frozen tuple |
| 8 | JSON Schema | `@/home/yoga/FULL/m13/shared/schemas/universal_spec_v2_1_launcher.json:43-54` | geometry-level allowed array |
| 9 | JSON Schema | `@/home/yoga/FULL/m13/shared/schemas/universal_spec_v2_1_launcher.json:130-141` | `launch.launcher_type` enum (same file, 2nd copy) |
| 10 | Migration tool | `@/home/yoga/FULL/m13/tools/migrate_universal_spec_v2_to_v2_1_launcher.py:92-103` | `LAUNCHER_ARCHETYPES` tuple |
| 11 | C++ runtime | `@/home/yoga/FULL/m13/core_cpp/src/sim/launchers/launcher_registrations.cpp:60-...` | 10 `JIHAD_REGISTER_LAUNCHER("id", ...)` string registrations |
| 12 | CI tool | `@/home/yoga/FULL/m13/tools/check_launcher_r7_21_complete.py:91-101` | `ARCHETYPE_FILE_STEMS` (9, id→file-stem) |
| 13 | Data | `@/home/yoga/FULL/m13/docs/system/LAUNCHER_PARITY_ENVELOPES.yaml` | per-archetype envelope keys |
| 14 | TypeScript UI | `@/home/yoga/FULL/m13/web/src/views/stage2/Page23LaunchSetup.vue:383-384` | `VERTICAL_ONLY_LAUNCHER_ARCHETYPES = new Set(["canister_vls","silo","tower"])` hand-written **subset** |

### 3.1 Related finding — `requires_vertical_attitude` (J-LARCH-VERT)

**Finding (verified 2026-06-30):** site #14 above is a hand-maintained
**subset** of the archetypes — the three that always launch vertically by
hardware design (VLS canister / silo / tower). It drives the Stage 2.3
advisory banner that tells the operator "your typed attitude won't rotate
the launcher mesh; it manifests as a pitch-over after vertical launch"
(Rule #41 closure). The vertical-only fact is **physical metadata about the
archetype**, identical in kind to `applicable_launch_modes` (site that this
plan already routes through the SSOT) — yet:

- **There is NO `requires_vertical_attitude` field on `AlgorithmMetadata`**
  (`@/home/yoga/FULL/m13/core_cpp/include/jihad/gnc/registry.hpp:108-143`).
  A whole-repo grep for `requires_vertical_attitude` returns **zero** hits.
- The fact therefore can NOT flow through `GET /api/launchers` the way
  `applicable_launch_modes` does; the UI hard-codes the subset instead.
- **Drift scenario:** add an 11th archetype that is vertical-only (e.g. a new
  naval VLS variant). It registers in C++, appears in every generated list
  via this plan — but the Stage 2.3 banner stays silent because the
  hand-written `Set` does not know about it. The operator sees the typed
  attitude ignored and assumes the 3D preview is broken. Exactly the
  silent-drift failure this whole plan exists to eliminate.

**This is the same root cause (Rule #15) as the id-list duplication, one
field deeper.** The fix is to carry `requires_vertical_attitude` in the
SSOT, surface it on `AlgorithmMetadata` → `/api/launchers`, and have the
Vue picker derive its set from the payload instead of a literal. Scoped
into this plan below (5.2 / 5.3 / 5.4 / Phase 3b).

### What exists today (and why it is insufficient)

- **There is NO generator.** The file `tools/codegen_launcher_archetype_enum.py` referenced in `PLANS/GNC_OPERATOR_COMPLETENESS/06_LAUNCHER_TO_GNC_BRIDGE.md:47` **does not exist** — it was scoped as future work and never built.
- **There is NO `enum class LauncherArchetype` in C++.** The archetypes exist only as *strings* in the plugin registry (`JIHAD_REGISTER_LAUNCHER`). (This corrects the finding's wording — the C++ duplication is string registrations, not an enum.)
- **Partial gates exist but do not bind the layers together:**
  - `@/home/yoga/FULL/m13/web/tests/unit/launcher_phase_enum_parity.spec.ts` checks the **`LifecyclePhase`** enum (6 phases), **not** the archetype list.
  - `@/home/yoga/FULL/m13/tests/parity/test_launcher_parity_matrix.py:207-234` checks only that `LAUNCHER_PARITY_ENVELOPES.yaml` covers the **Python** `LaunchModeSpec.launcher_type` `Literal`. It never inspects TS, JSON Schema, the migration tool, or C++.
  - `check_launcher_r7_21_complete.py` checks that the 10 archetype **files exist**, not that the id-lists agree across languages — and it holds its own hand-written `ARCHETYPE_FILE_STEMS` copy (site #12).
- **Net:** TS / JSON-Schema / migration-tool can silently diverge from Python and C++. The finding's failure scenario is real.

---

## 4. Honest scope (Rule #38)

### IN scope
- One new SSOT data file: `shared/schemas/launcher_archetypes.yaml`.
- One new generator: `tools/launcher_archetype_codegen.py` (with `--check`).
- Four generated artifacts (C++ header, Python module, TS module, JSON-Schema `$def` fragment).
- Refactor of sites #1–#12 to **import / `$ref`** the generated artifacts (delete the hand copies).
- **`requires_vertical_attitude` metadata (J-LARCH-VERT):** add the field to the SSOT, surface it on `AlgorithmMetadata` → `GET /api/launchers`, and rewire site #14 (`Page23LaunchSetup.vue`) to derive `VERTICAL_ONLY_LAUNCHER_ARCHETYPES` from the payload instead of the hand-written `Set`.
- A C++ registry↔enum parity test + a grep-guard gate that forbids new hand copies.
- CI wiring + `ENUM_CODEGEN_REGISTRY.yaml` entry + test-the-tester.

### NOT in scope (explicitly)
- **No new archetypes** and **no removed archetypes** — the 10 ids and their order are frozen byte-for-byte (Rule #20). This is a *pure refactor of the duplication mechanism*.
- **No change to per-archetype `param_schema`** — the rich physics parameter schemas stay authored inline in `launcher_registrations.cpp` (they are archetype-physics-specific and belong with the model). The SSOT carries only the cross-cutting identity/order/launch-mode/display metadata that is currently duplicated — including the new `requires_vertical_attitude` flag (J-LARCH-VERT), which is the same *kind* of cross-cutting archetype metadata as `applicable_launch_modes`.
- **No change to the launcher physics, lifecycle, or 3D rendering.**
- **No change to the legacy 5-value `mode` enum** beyond documenting its many-to-one mapping in the SSOT (the mapping table already exists; we just give it one home).
- The deferred *quantitative* archetype→GNC effect work (`J-LGB`) stays deferred and independent of this plan.

---

## 5. Architecture

### 5.1 Design decision — YAML SSOT (not C++-registry SSOT)

Two candidate sources of truth were considered:

- **(A) A YAML data file** (`launcher_archetypes.yaml`) — human-edited; everything else generated, including a C++ enum header.
- **(B) The C++ registry** (`launcher_registry().list()`) — canonical; a tool dumps it for TS/Python.

**Chosen: (A).** Rationale:
- Mirrors the **already-proven** `vehicle_taxonomy.yaml` → `taxonomy_codegen.py` pattern (Rule #23 reuse, Rule #22 one-pattern maintainability).
- **Portable (Rule #21):** regenerating TS/Python must not require building C++ or pybind. The existing phase-parity test deliberately parses header *source text* to avoid the build dance; design (B) would reintroduce that coupling.
- Satisfies **Rule #52's intent** (no hand-written mirror) by *also generating* the C++ `enum class LauncherArchetype` header from the YAML, then proving at C++ test time that the runtime registrations equal the generated enum. The registry strings remain the runtime mechanism but become gate-verified, not a second source of truth.

### 5.2 SSOT file shape

```yaml
# shared/schemas/launcher_archetypes.yaml — SSOT. Edit here, then run codegen.
# Order = launcher_registry().list() order = wizard LauncherTypePicker card order.
schema_version: 1
archetypes:
  - id: free_body
    display_name: "Free body"
    dal: D
    applicable_launch_modes: [ground, air, ship]
    requires_vertical_attitude: false  # J-LARCH-VERT — always-vertical (VLS/silo/tower) drives Stage 2.3 banner
    legacy_mode_aliases: []          # legacy 5-value `mode` → this archetype
    file_stem: free_body_launcher    # for check_launcher_r7_21_complete derivation
  - id: rail
    display_name: "Rail"
    dal: B
    applicable_launch_modes: [ground]
    requires_vertical_attitude: false
    legacy_mode_aliases: [ground]
    file_stem: rail_launcher
  # ... 8 more, byte-identical to today's registration order ...
  # (canister_vls, silo, tower carry `requires_vertical_attitude: true`) ...
  - id: aircraft_rail
    display_name: "Aircraft rail"
    dal: B
    applicable_launch_modes: [air]
    requires_vertical_attitude: false
    legacy_mode_aliases: [air]
    file_stem: aircraft_rail_launcher
```

> `file_stem` captures the one real irregularity: `soft_tube` → `soft_launch_tube_launcher`. Encoding it in the SSOT lets `check_launcher_r7_21_complete.py` derive its list instead of holding copy #12.
>
> `requires_vertical_attitude` is `true` for exactly `canister_vls`, `silo`, `tower` today (byte-identical to the hand-written `Set` at site #14). Encoding it here lets the Stage 2.3 banner derive its set from `/api/launchers` instead of a literal (J-LARCH-VERT).

### 5.3 Generated artifacts (all carry a `DO NOT EDIT` banner + source/generator pointer)

| Artifact | Emits |
|---|---|
| `core_cpp/include/jihad/gnc/launcher_archetype.generated.hpp` | `enum class LauncherArchetype : uint8_t {...}`, `kNumLauncherArchetypes`, `kLauncherArchetypeNames[]`, `launcher_archetype_str()`, `launcher_archetype_from_str()`, `static_assert(kNumLauncherArchetypes == 10)` |
| `py_glue/m13_py/server/launcher_archetypes_generated.py` | `LauncherArchetypeId = Literal[...]`, `LAUNCHER_ARCHETYPES: tuple[...]`, `LAUNCHER_ARCHETYPE_LAUNCH_MODES: dict`, `LAUNCHER_FILE_STEMS: dict`, `LAUNCHER_REQUIRES_VERTICAL_ATTITUDE: dict[str, bool]` |
| `web/src/types/launcher_archetypes.generated.ts` | `LauncherArchetype` union, `LAUNCHER_ARCHETYPES` frozen tuple, `LAUNCHER_DISPLAY_NAMES`, `LAUNCHER_LAUNCH_MODES`, `LAUNCHER_REQUIRES_VERTICAL_ATTITUDE` (used as a fallback only — the live value is read from `/api/launchers`) |
| `shared/schemas/launcher_archetype.enum.generated.json` | a JSON-Schema `$def` fragment: `{ "LauncherArchetypeEnum": { "type": "string", "enum": [...] } }` |

### 5.4 Consumer rewiring (delete the hand copies)

| Site | After |
|---|---|
| #1 `schema_loader.py` | `from .launcher_archetypes_generated import LAUNCHER_ARCHETYPES` |
| #2,#3,#6 `rockets.py`/`schemas.py` `Literal`s | use generated `LauncherArchetypeId` as the field annotation |
| #4,#5 `rockets.py` sets | `frozenset(LAUNCHER_ARCHETYPES)` (single derived set) |
| #7 `rocket.ts` | `export { type LauncherArchetype, LAUNCHER_ARCHETYPES } from './launcher_archetypes.generated'` (public name preserved → zero churn for importers) |
| #8,#9 JSON Schema | both replaced with `{ "$ref": "launcher_archetype.enum.generated.json#/$defs/LauncherArchetypeEnum" }` |
| #10 migration tool | `from <generated> import LAUNCHER_ARCHETYPES` |
| #11 C++ registrations | unchanged source, **plus** a parity test (5.5) |
| #12 `check_launcher_r7_21_complete.py` | derive stems from generated `LAUNCHER_FILE_STEMS` |
| #14 `Page23LaunchSetup.vue` | delete the hand-written `VERTICAL_ONLY_LAUNCHER_ARCHETYPES` literal; derive it from the `/api/launchers` payload (`entry.requiresVerticalAttitude`), falling back to the generated `LAUNCHER_REQUIRES_VERTICAL_ATTITUDE` map only if the fetch is in flight |

### 5.5 The gates

- **`tools/launcher_archetype_codegen.py --check`** — regenerates into a temp buffer and diffs against the on-disk artifacts; exit 1 on drift. (Identical contract to `taxonomy_codegen.py --check`.)
- **C++ test `core_cpp/tests/test_launcher_archetype_registry_parity.cpp`** — asserts `launcher_registry().list()` ids == `kLauncherArchetypeNames` **in order**. This binds the runtime registry to the SSOT.
- **`AlgorithmMetadata::requires_vertical_attitude` + `/api/launchers` parity (J-LARCH-VERT)** — the C++ struct gains a `bool requires_vertical_attitude = false;` field (emitted in `to_json()`), set per-archetype in `launcher_registrations.cpp` and asserted equal to the SSOT by the registry-parity test; the Python `LauncherEntry` model + endpoint mirror it (Rule #14 wire parity); a Vue mount test proves the Stage 2.3 banner reacts to the payload, not a literal.
- **Grep-guard `tools/check_launcher_archetype_no_handcopy.py`** — fails if the literal id-sequence (`"free_body"`, `"rail"`, ... `"aircraft_rail"`) appears in any file **other than** the SSOT + generated artifacts. Prevents a future hand copy #14. Also forbids a re-introduced literal vertical-only `Set` in the web layer (J-LARCH-VERT).
- **`ENUM_CODEGEN_REGISTRY.yaml`** — add `LauncherArchetype` entry so `check_enum_codegen_freshness.py` tracks it.

---

## 6. Phases

> Each phase is independently mergeable and leaves the tree green. Phases 0–3 are a pure refactor (Rule #20 bit-exact); phase 3b adds one new metadata field while preserving observable behaviour (the same 3 archetypes stay vertical-only); phase 4 adds enforcement.

### Phase 0 — Author SSOT + prove equivalence
- Create `shared/schemas/launcher_archetypes.yaml` with the 10 archetypes in **today's registration order**.
- Write a one-shot audit `tools/tests/test_launcher_archetype_ssot_equivalence.py` that loads the YAML and asserts it equals **every** current copy (sites #1–#11) — id-set AND order.
- **Acceptance:** the equivalence test passes against the unmodified copies (proves the SSOT is a faithful snapshot, nothing changed yet).
- **Execution:** single agent. Token budget 20k.

### Phase 1 — Generator + generated artifacts
- Write `tools/launcher_archetype_codegen.py` mirroring `tools/taxonomy_codegen.py` (same `--check` contract, same banner style).
- Emit the four artifacts (5.3).
- **Acceptance:** `python3 tools/launcher_archetype_codegen.py` writes the files; `--check` is clean immediately after; the generated lists pass the Phase-0 equivalence test.
- **Execution:** single agent + `cross-review` for the generator. Token budget 35k.

### Phase 2 — C++ enum header + registry parity
- Wire `launcher_archetype.generated.hpp` into `core_cpp/CMakeLists.txt`.
- Add `test_launcher_archetype_registry_parity.cpp` (5.5) and register it in CTest.
- Add the `ENUM_CODEGEN_REGISTRY.yaml` entry.
- **Acceptance:** `ctest -R launcher_archetype` green; `static_assert` compiles.
- **Execution:** single agent + `verify`. Token budget 30k.

### Phase 3 — Rewire consumers, delete hand copies (fan-out)
- Apply the 5.4 table: Python (#1–#6), TS (#7), JSON Schema (#8,#9), migration tool (#10), CI tool (#12).
- **Acceptance:** the FULL existing suite stays green (bit-exact) — `pytest py_glue/tests/test_launcher_*`, `pytest py_glue/tests/test_v2_1_launcher_endpoint.py`, `pytest tests/parity/test_launcher_parity_matrix.py`, `vitest web/.../rocket*`, `pytest py_glue/tests/test_migrate_universal_spec_v2_to_v2_1_launcher.py`, `python3 tools/check_launcher_r7_21_complete.py`.
- **Execution:** `parallel()` — one agent for Python, one for TS+JSON, one for tooling. Token budget 25k each.

### Phase 3b — `requires_vertical_attitude` metadata (J-LARCH-VERT)
- Add `bool requires_vertical_attitude = false;` to `AlgorithmMetadata` (`registry.hpp`) + emit it in `to_json()`.
- Set the flag per-archetype in `launcher_registrations.cpp` (`true` for `canister_vls`, `silo`, `tower`; `false` for the other 7) — sourced from the SSOT; the Phase-2 registry-parity test gains an assertion that each archetype's flag equals the SSOT value.
- Mirror it on the Python `LauncherEntry` model (`launchers.py`) + ensure the endpoint serialises it (camelCase `requiresVerticalAttitude`, Rule #14 wire parity).
- Rewire site #14: `Page23LaunchSetup.vue` derives `VERTICAL_ONLY_LAUNCHER_ARCHETYPES` from the `/api/launchers` payload (reusing the already-fetched `loadLauncherValidation` result), with the generated `LAUNCHER_REQUIRES_VERTICAL_ATTITUDE` map as the only fallback while the fetch is in flight. Delete the hand-written literal `Set`.
- **Acceptance:** `pytest py_glue/tests/test_launchers*` green (endpoint carries the new field); a new Vue mount test asserts the Stage 2.3 advisory banner shows/hides from the payload (inject a vertical-only archetype via a stubbed payload → banner appears even though it is not in any literal); `vue-tsc` clean.
- **Execution:** single agent (C++ + Python + TS are one vertical slice here) + `verify`. Token budget 30k.

### Phase 4 — Enforcement: gates + CI wiring + test-the-tester
- Add `--check` invocation to `.github/workflows/test.yml` (next to the existing launcher gates).
- Add grep-guard `tools/check_launcher_archetype_no_handcopy.py` + wire into CI.
- Write `tools/tests/test_launcher_archetype_codegen.py` (Rule #59): (a) round-trip stability, (b) `--check` detects an injected drift, (c) **the 11th-archetype scenario** — add a fake archetype to a temp YAML → all four artifacts regenerate; add it to a temp C++ registry only → the parity test/`--check` fails.
- **Acceptance:** CI references all three gates; the test-the-tester suite passes; deliberately editing a generated file by hand makes `--check` red.
- **Execution:** single agent + `cross-review`. Token budget 30k.

### Phase 5 — Closure
- 6-part closure appended to `PENDING_PLAN.md` (Symptom → Root Cause → Fix Scope → Tests → Residual → Critical-question).
- Open/close `MOCK_DEBT.yaml` entry `launcher-archetype-no-codegen` (open at Phase-0 start, close at Phase-4 land).
- Memory update + `docs/system/RULES/_CONTEXT_MAP.yaml` area entry so `rules_for_paths.py` surfaces Rule #52 for these paths.

---

## 7. Dependencies

- **Blocked by:** none — fully independent.
- **Blocks:** the deferred `J-LGB` GNC-bridge work *benefits* (it wanted a typed C++ `LauncherArchetype` enum — Phase 2 delivers it) but does not require this plan to land first.
- **Reuses:** `tools/taxonomy_codegen.py` (pattern), `tools/enum_codegen.py` infra, `ENUM_CODEGEN_REGISTRY.yaml`, `check_enum_codegen_freshness.py`.

---

## 8. CI gates added by this plan

- `python3 tools/launcher_archetype_codegen.py --check` (drift).
- `python3 tools/check_launcher_archetype_no_handcopy.py` (no new hand copies).
- `ctest -R launcher_archetype` (registry ↔ generated-enum parity).
- `ENUM_CODEGEN_REGISTRY.yaml` entry consumed by `check_enum_codegen_freshness.py`.

---

## 9. Tests

| Test | Proves |
|---|---|
| `tools/tests/test_launcher_archetype_ssot_equivalence.py` | the SSOT is a faithful, lossless snapshot of all pre-existing copies (Phase 0) |
| `tools/tests/test_launcher_archetype_codegen.py` | generator round-trips, `--check` catches drift, the 11th-archetype scenario fails loudly (Rule #59) |
| `core_cpp/tests/test_launcher_archetype_registry_parity.cpp` | runtime registry == generated enum, in order; each archetype's `requires_vertical_attitude` flag == SSOT value (J-LARCH-VERT) |
| Stage 2.3 Vue mount test (`page23_*`) | the vertical-only advisory banner is driven by the `/api/launchers` payload, not a literal `Set` — a stubbed vertical-only archetype surfaces the banner (J-LARCH-VERT) |
| existing launcher suite (unchanged) | bit-exact behaviour after refactor (Rule #20) |

---

## 10. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Refactor accidentally changes an id or order | Phase-0 equivalence test gates every later phase; order asserted explicitly |
| Pydantic `Literal` from a generated module breaks model import order / circular import | generated module is leaf (stdlib `typing` only); `rockets.py` already keeps an inline copy "to avoid circular load" — generated leaf module removes that excuse cleanly |
| JSON-Schema `$ref` to a separate file breaks an offline validator | keep the generated `$def` in the same `shared/schemas/` dir; validate with the existing schema test; fall back to inlining the enum at generation time if `$ref` resolution proves brittle |
| C++ enum header churn triggers large rebuilds | header is tiny + changes only when an archetype is added (rare, Rule #24 closed-enum) |
| Someone regenerates on a different OS → CRLF/locale diff | mirror `taxonomy_codegen.py` exactly (LF, sorted, UTF-8) — Rule #21 portability |

---

## 11. Closure protocol

Per the session-closure debt protocol:
1. On Phase-0 start, open `MOCK_DEBT.yaml::launcher-archetype-no-codegen`.
2. Close it when Phase 4 lands (gate green in CI).
3. Append the 6-part closure to `PENDING_PLAN.md`.
4. Add the `_CONTEXT_MAP.yaml` area mapping for `shared/schemas/launcher_archetypes.yaml` + the generated artifacts → Rule #52.
5. Update memory with `[RESOLVED YYYY-MM-DD]` once verified.
