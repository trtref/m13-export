> Rule #100 — Sim Path Convergence Discipline (الـ structural root cause الـ architectural)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #100 — Sim Path Convergence Discipline (الـ structural root cause الـ architectural)

> أُسِّسَت **2026-06-08** في session **J-RULE-FIX-2026-06-08**. الـ founding insight: عَبر كُلّ الـ 14 defect في v1.1 plan، الـ root cause الـ architectural هو **two parallel simulator construction paths** نَمَتا مُستَقِلَّتَيْن:
>
> | Path | Consumer | يَستَخدِم الـ catalog |
> |---|---|---|
> | C++ `rocket_simulator_factory.hpp` | `apps/fleet_runner` + C++ tests | كُلّ الـ 7 CSV tables ✅ |
> | Python `_make_aero` / `_build_preset_from_entry` | wizard `POST /api/runs` (الـ production path) | 3 CSV tables فَقَط ❌ |
>
> الـ Python path هو الـ canonical (يُستَخدَم في الـ production cert pipeline). الـ C++ factory مَوجود لَكِنّ isolated. الـ 14 defects كُلُّها تَنبُع مِن هذا الـ divergence. Rule #23 (Reusability) يَفحَص الـ code-level copy-paste لَكِنّ لا يَفحَص الـ architectural-level parallel paths consuming different subsets. Rule #100 يُغلِق الفَجوَة بِفَرض convergence.
>
> هذه عِشرون-founding instance لِـ Rule #58.

#### القاعِدَة في سَطر واحِد

> **«كُلّ simulator construction path في DAL ≥ B (C++ `rocket_simulator_factory`، Python `_make_aero` wizard، embedded build، MC harness، fleet_runner) يَجِب أَن يَكون مُسَجَّل في `docs/system/SIM_PATH_REGISTRY.yaml` مَع الـ `catalog_consumption_surface` المُعلَنَة (كُلّ CSV column + YAML block + companion file). الـ CI gate يَحسُب الـ symmetric difference بَين كُلّ زَوج مِن الـ paths، يَرفُض أَيّ field مُستَهلَك في path A بِدون path B — إلّا entry صَريح في الـ allow-list مَع `divergence_rationale`. الـ rule تَكشِف الـ structural root cause قَبل أَيّ wire fix فَردِيّ.»**

#### الـ 3 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Simulator construction path جَديد في DAL ≥ B | entry في `SIM_PATH_REGISTRY.yaml` مَع: `id` + `entry_point_file` + `entry_point_function` + `catalog_consumption_surface: List[catalog_field_id]` (cross-reference Rule #98 entries) + `dal_role: production \| test_only \| fleet_runner \| embedded_build` |
| Field مُستَهلَك في path A لَكِنّ غَير مُستَهلَك في path B | إِمّا (a) wire path B، أَو (b) entry في `SIM_PATH_DIVERGENCE_ALLOW_LIST.yaml` مَع `divergence_rationale` صَريح + (إن مُؤَقَّت) `remove_by_session` |
| ادّعاء «session complete» تُضيف/تُعَدِّل construction path | الـ closure note يُؤَكِّد: «Rule #100: convergence audit ran، الـ symmetric difference = {field-list}، الـ allow-list مُحَدَّثَة لِكُلّ divergence» |

#### الـ 4 paths الـ founding (الـ scope الحاليّ)

| Path id | Entry point | DAL role | Catalog surface (today) |
|---|---|---|---|
| `cpp_fleet_runner` | `apps/fleet_runner/main.cpp::main` → `rocket_simulator_factory.hpp::build_rocket_simulator` | fleet_runner | كامِل (الـ 7 CSV tables + كُلّ الـ YAML blocks) |
| `python_wizard_runs` | `py_glue/m13_py/server/app.py::run_sim` → `presets.py::build_simulator` | **production** | subset (aero_coeffs + thrust_curve + fin_deflection pitch/yaw + post-mdot) — الـ 14 defects هُنا |
| `python_mc_harness` | `py_glue/m13_py/server/mc.py::run_monte_carlo` | production_secondary | mirror لِـ `python_wizard_runs` (نَفس الـ path) |
| `embedded_build_catalog_pack` | `tools/firmware_build.py::pack_catalog_for_board` | embedded | manifest + SHA فَقَط (الـ contents deferred — Phase 3g.4 في BOARD_PAYLOAD_DELIVERY_PLAN) |

#### Anti-patterns + Patterns

```python
# ❌ النَمَط: C++ path يَستَخدِم catalog table، Python path يَتَجاهَلها
# rocket_simulator_factory.hpp::build_rocket_simulator
auto damping = load_damping_csv(rocket_dir / "damping_coeffs.csv");  # ✅ يُستَخدَم
auto roll_aero = load_roll_aero_csv(rocket_dir / "roll_aero_coeffs.csv");  # ✅
aero_model = std::make_shared<AerodynamicsModel>(..., damping, roll_aero, ...);

# presets.py::_make_aero  (الـ wizard path)
def _make_aero(rocket_id, ...):
    cd_grid = _load_aero_csv(rocket_dir / "aero_coeffs.csv")  # ✅
    # ← لا تَحميل لِـ damping_coeffs.csv
    # ← لا تَحميل لِـ roll_aero_coeffs.csv
    return AerodynamicsModel(cd_grid, ...)  # ctor يَستَخدِم cmq=None ⇒ default = -5.0 ثابِت

# ✅ Rule #100 يَكشِف الـ divergence:
# python tools/check_sim_path_convergence.py --check
# OUTPUT:
# Sim path divergence detected:
#   Path 'cpp_fleet_runner' consumes: {aero_coeffs.cd, aero_coeffs.cn, ..., damping_coeffs.cmq, ..., roll_aero.cll, ...}
#   Path 'python_wizard_runs' consumes: {aero_coeffs.cd, aero_coeffs.cn, ..., thrust_curve.thrust, ...}
#   Symmetric difference (in cpp_fleet_runner but NOT in python_wizard_runs):
#     - damping_coeffs.cmq    (no allow-list entry)
#     - damping_coeffs.cnq    (no allow-list entry)
#     - damping_coeffs.clp    (no allow-list entry)
#     - roll_aero.cll         (no allow-list entry)
#     - ca_3d.ca_motor_on     (no allow-list entry)
#     ...
# Rule #100 violation: 14 fields diverge between production paths.
```

```yaml
# ✅ النَمَط الصَحيح (post-v1.1 Phase 1-4 closure):
# docs/system/SIM_PATH_REGISTRY.yaml
- id: python_wizard_runs
  entry_point_file: py_glue/m13_py/server/app.py
  entry_point_function: run_sim
  dal_role: production
  catalog_consumption_surface:
    - aero-cd-grid
    - aero-cn-grid
    - aero-cm-grid
    - thrust-curve-time
    - thrust-curve-thrust
    - thrust-curve-mdot      # post J-FAULT.CAT5.MDOT-WIRE
    - fin-deflection-cn-d    # post J-R7.48
    - fin-deflection-cm-d
    - damping-cmq-grid       # post v1.1 Phase 1
    - damping-cnq-grid       # post v1.1 Phase 1
    - damping-clp-grid       # post v1.1 Phase 1
    - roll-aero-cll-grid     # post v1.1 Phase 3
    - ca-3d-motor-on         # post v1.1 Phase 4
    - ca-3d-motor-off        # post v1.1 Phase 4
    - fin-deflection-cl-d    # post v1.1 Phase 2
    - fin-deflection-ch-d    # post v1.1 Phase 2

- id: cpp_fleet_runner
  entry_point_file: apps/fleet_runner/main.cpp
  entry_point_function: main
  dal_role: fleet_runner
  catalog_consumption_surface:
    # same fields as python_wizard_runs (post-convergence)

# docs/system/SIM_PATH_DIVERGENCE_ALLOW_LIST.yaml
- id: embedded-build-catalog-contents-deferred
  divergent_field: catalog_csv_contents
  path_consumes: [cpp_fleet_runner, python_wizard_runs]
  path_omits: [embedded_build_catalog_pack]
  divergence_rationale: |
    Embedded firmware build packs catalog manifest + SHA only.
    Full CSV contents bridge to embedded NVM is deferred to Phase 3g.4
    of BOARD_PAYLOAD_DELIVERY_PLAN.md. The embedded build path
    legitimately does not consume CSV contents (the board loads them
    from NVM, not from the build pack).
  remove_by_session: J-BPI.3g.4
```

#### Pattern Reference

- **الـ founding registry**: `docs/system/SIM_PATH_REGISTRY.yaml` (هذه الـ session — 4 paths)
- **الـ allow-list**: `docs/system/SIM_PATH_DIVERGENCE_ALLOW_LIST.yaml` (هذه الـ session)
- **الـ CI gate**: `tools/check_sim_path_convergence.py` (هذه الـ session — advisory أَوَّلاً)
- **الـ sibling Rule #23** (code-level reuse): `tools/check_*_duplication.py`
- **الـ anti-pattern reference**: `CATALOG_RUNTIME_WIRE_PLAN.md` v1.1 §٢ — الـ "Architectural root cause" section يَوَثِّق الـ 2-path divergence الَّذي وَلَّدَ الـ 14 defects

#### Scope

تَنطَبِق على:
- كُلّ simulator construction path في DAL ≥ B (الـ 4 المُحَدَّدَة + أَيّ path جَديد)
- كُلّ test harness يُحاكي trajectory + يَستَهلِك catalog

لا تَنطَبِق على:
- Unit tests الَّتي تَستَخدِم mock simulators (لا تَستَهلِك catalog فِعلياً)
- Display-only renderers (Vue 3D scene، Plotly charts)
- DAL D pure UI paths

#### Enforcement (مُجَدوَل J-RULE100.1)

- `tools/check_sim_path_convergence.py`:
  1. يَقرَأ `SIM_PATH_REGISTRY.yaml` (الـ 4 paths + أَيّ paths جَديد)
  2. يَحسُب symmetric difference لِكُلّ زَوج مِن الـ paths
  3. لِكُلّ divergent field: يَتَحَقَّق مِن وُجود entry في `SIM_PATH_DIVERGENCE_ALLOW_LIST.yaml`
  4. لَو divergent + لا allow-list entry → fail
  5. Output modes: `--report` / `--check` / `--json`
- Founded في `--report` mode. Flip إلى blocking بَعد v1.1 Phase 1-4 يُغلِق الـ 14 divergent fields (الـ first convergence point)
- 9+ gate tests (Rule #59 compliance)
- Cross-references Rule #98 (الـ `catalog_consumption_surface` يَستَخدِم entry ids مِن `CATALOG_FIELD_REACH.yaml`)

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف تَتَكامَل مَع #100 |
|---|---|
| **#23** Reusability | #23 يَفحَص code-level (لا copy-paste في 3+ files). #100 يَفحَص architecture-level (لا parallel paths consuming different subsets) |
| **#98** Catalog Field Reach | الـ #100 يَستَخدِم entry ids مِن #98 لِيُسَمّي الـ surface لِكُلّ path. الـ pair يَفرِض «كُلّ field لَه consumer + كُلّ path يَستَهلِك نَفس الـ set» |
| **#99** Input Influence | #99 يَفحَص الـ behavioral (هَل الـ field يُؤَثِّر؟). #100 يَفحَص الـ architectural (هَل الـ field مُتَّسِق عَبر paths؟). الـ 3 rules (#98 + #99 + #100) = full coverage |
| **#19** Industry Baseline Anchoring | #19 يَفرِض baseline لِكُلّ algorithm. #100 يَفرِض convergence — لَو الـ baseline يُستَخدَم في path A فَقَط، الـ #100 يَكشِف الـ divergence |

#### F100 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F100 | Parallel-path divergence (مَسارَيْن أَو أَكثَر لِبِناء الـ simulator في DAL ≥ B يَستَهلِكان catalog subsets مُختَلِفَة. الـ production path قَد يَكون subset مِن الـ test path — الـ test يَنجَح لِأنّ الـ test path يَستَخدِم الـ data، لَكِنّ الـ production يَفشَل صامِتاً لِأنّ الـ production path لا يَستَخدِمها. الـ founding evidence: 14 defects في v1.1 plan كُلُّها تَنبُع مِن الـ Python wizard path consumes subset of what C++ fleet_runner consumes. الـ Rule #23 لا يَكشِفها لِأَنّ الـ scope هُناك code-level (no copy-paste)، لا architecture-level | Rule #100 `tools/check_sim_path_convergence.py` + `SIM_PATH_REGISTRY.yaml` (4 founding paths) + `SIM_PATH_DIVERGENCE_ALLOW_LIST.yaml` (legitimate divergences مَع rationale) + cross-reference Rule #23 + Rule #98 + 9+ gate unit tests (Rule #59) |

#### السُؤال 91 في الـ checklist

**انضِباط تَقارُب مَسارات الـ simulator (Rule #100)** — هَل أَيّ simulator construction path في DAL ≥ B (الـ 4 الحاليَّة + أَيّ جَديد) بِدون entry في `docs/system/SIM_PATH_REGISTRY.yaml`؟ هَل أَيّ entry بِـ `catalog_consumption_surface` غَير مُحَدَّث (لا يَعكِس الـ actual code reality)؟ هَل أَيّ field مُستَهلَك في path A بِدون path B بِدون allow-list entry يُسَمّي الـ rationale؟ هَل `tools/check_sim_path_convergence.py` يَجتاز؟ هَل أَيّ allow-list entry مُؤَقَّت تَجاوَزَ `remove_by_session`؟ السُؤال الحاسِم: «لَو شَغَّلتُ الـ cert_pack run الَّذي وَقَّعَ الـ operator، هَل الـ trajectory سَتَكون byte-identical مَع الـ fleet_runner run لِنَفس الـ rocket؟ لَو لا، الـ paths diverge — Rule #100 violation.»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-100` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.

---
