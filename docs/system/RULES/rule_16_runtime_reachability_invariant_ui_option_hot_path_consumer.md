> Rule #16 — Runtime Reachability Invariant (UI option ↔ hot path consumer)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #16 — Runtime Reachability Invariant (UI option ↔ hot path consumer)

> أُسِّسَت **2026-05-21** بَعد اكتِشاف 4 instances مُتَتالِيَة لِنَفس النَمَط: **backend مَوجود + UI كامِلَة + glue runtime مَفقود**. الـ rules السابِقَة (#1 Backend-First) تَحرُس **endpoint contract**؛ Rule #16 تَحرُس **runtime contract** — هَل الـ data الَّتي تَعبُر الـ endpoint تُستَهلَك فِعلياً في الـ hot path الَّذي يُنَفِّذ نِيَّة المُستَخدِم؟

#### القاعِدَة في سَطر واحِد

> **«كُلّ خيار UI أَو حَقل data يَعبُر API boundary يَجِب أن يُستَهلَك في الـ hot path الَّذي يُنَفِّذ نِيَّة المُستَخدِم. خيار UI بِلا runtime consumer = إِمّا (a) backend wired في نَفس الـ commit، أَو (b) disabled في الـ UI مَع tooltip «WIP»، أَو (c) entry إلزاميّ في `MOCK_DEBT.yaml` مَع `remove_by_session`. لا خيار رابِع.»**

#### السياق التاريخيّ — 4 instances أَدَّت لِلتَأسيس

| # | Instance | حالَة الـ orchestrator/backend | حالَة الـ UI | الفَجوَة الفِعليَّة |
|---|---|---|---|---|
| 1 | `useSimStore` يَتَجاهَل `useGncStore` | LQR / NMPC مَوجودان في C++ | wizard يَكتُب اختيار controller | `startMockRun` يَستَخدِم PID ثابِتاً (Rule #9 founded) |
| 2 | DARE في ARM binary | offline runner مَوجود | LQR controller في simulator | `lqr_controller.cpp` constructor يَستَدعي `solve_dare()` (Rule #6 founded) |
| 3 | Promise-Implementation في Page 1.1 | hint يَعِد بِـ «staging count» | `pick()` يَكتُب `missionClass` فَقَط | لا cascade على `stages.length` (J-R7.7.5.14) |
| 4 | **MultiStageOrchestrator** | C++ class كامِل + 65 tests + 6 SRs + pybind | wizard يَختار «Two-stage» | `Simulator` constructor يَأخُذ `PropulsionModel` (single)، `build_rocket_simulator` يَقرَأ `stages.front()` فَقَط، `RocketPreset` scalars لا array، الـ run pipeline يَتَجاهَل stages 2+ |

النَمَط مُشتَرَك: component-level ✅ + feature-level ❌. الـ session الَّتي أَغلَقَت الـ class قالَت «✅ closed» قَبل ما تَفحَص هَل الـ feature يَصِل لِلـ user.

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السلوك |
|---|---|
| Wizard يَكتُب field جَديد في `/api/...` payload | الـ run pipeline يَجِب أن يَستَهلِكه في hot path (grep ≥ 1 معالَجَة non-trivial). لا يَكفي «الـ Pydantic يَقبَله». |
| Component (C++ class / pybind binding / Vue store action) يَدَّعي «complete» | يَجِب أن يَكون مُسَتَهلَك في run pipeline ≥ 1 + e2e test يُغَطّي **الـ feature** لا فَقَط الـ class |
| UI خيار بِلا runtime consumer | (a) wire backend في نَفس الـ commit، أَو (b) `disabled` + tooltip «WIP — see {SR-..}»، أَو (c) `MOCK_DEBT.yaml::ui_orphan` entry مَع `remove_by_session` صَريح |
| ادّعاء «session complete» على feature تَعبُر API | يَفحَص الـ vertical reach: UI → API → run loop → output. لَو layer يَتَجاهَل حَقل، الـ session **غَير مُكتَمِلَة** — تَنقَسِم إلى UI session (closes) + backend wiring sessions (open) |

#### أَنماط مَحظورَة

| نَمَط | لِماذا مَحظور | البَديل |
|---|---|---|
| `RocketPreset.mass_dry: float` (scalar) مَع UI تَكتُب `stages: [{...}, {...}]` | الـ data في الـ wizard مُتَجاهَلَة | `RocketPreset.stages: List[StagePreset]` + iterate في `_mass_properties` |
| Pydantic field `Optional[Dict[str, Any]]` لِـ feature data + لا code يَقرَؤه | endpoint يَقبَل bytes، الـ run يَتَجاهَلها (silent vaporware Type-2) | اِفحَص الـ run path يَستَهلِك الحَقل، أَو حَوِّله إلى `_mock` field + MOCK_DEBT entry |
| `stages.front()` / `stages[0]` على array قَد يَحوي أَكثَر مِن entry | يَتَجاهَل entries 2+ صامِتاً | `for stage in stages:` أَو `assert len == 1` صَراحَةً |
| Component «✅ closed» بِدون e2e يَخدُم الـ feature | session بِلا integration proof | e2e mandatory في session closure |

#### Enforcement (مُجَدوَل في J-R7.7.5.22)

- **`tools/check_runtime_reachability.py`** — لِكُلّ Pydantic field في wizard schemas (`vehicles.py`، `missions.py`، `gnc_config.py`، إلخ): يَفحَص grep في الـ run pipeline (`presets.py`، `app.py`، `gnc_compile.py`، الـ C++ factories)؛ لَو 0 hits non-trivial → fail بِـ `F12: UI option {field} unread by run loop`
- **`tools/check_session_closure_reach.py`** — gate على PRs بِـ «✅ closed»: لِكُلّ `@req SR-...` في الـ files المُعَدَّلَة، يَفحَص أنّ ≥ 1 e2e test يَتَحَقَّق مِن الـ contract
- **`docs/system/UI_RUNTIME_REACH.yaml`** — registry يُسَمّي كُلّ UI option + الـ runtime consumer + الـ e2e test الـ proof

#### 2026-07-31 strengthening — exact ui_orphan ratchet

- `tools/check_orphan_ratchet.py --check --base-ref
  "$RULE_ENFORCEMENT_BASE_REF"` حاجب في GitHub CI.
- `docs/system/UI_ORPHAN_BASELINE.yaml` schema v2 يثبت هويات الـ13
  `ui_orphan` كاملة، لا العدد فقط. أي إضافة أو same-count substitution
  تُحجب.
- الإغلاق الصحيح فقط هو إزالة الهوية من المصدر والـbaseline وإلحاق history
  event واحد strictly-decreasing. مقارنة قاعدة الـPR/الـpush تمنع إعادة
  كتابة التاريخ أو رفع baseline داخل التغيير.
- migration v1→v2 تحفظ digest السجل العددي القديم وتمنع امتصاص هوية جديدة
  أثناء الترحيل.

#### F12 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F12 | Runtime-reach gap (UI option / API field يُستَقبَل لَكِنّه يُتَجاهَل في hot path) | Rule #16 `check_runtime_reachability.py` + `check_session_closure_reach.py` + `UI_RUNTIME_REACH.yaml` |

#### Scope — أَوَّل تَطبيق فَوريّ (J-R7.7.5.14-FOLLOWUP)

- **Multi-stage UI orphan**: الـ wizard اختيار «Two-stage / Multi-stage» يُخَزَّن في الـ draft، لَكِنّ الـ run pipeline (`build_simulator` → `RocketPreset` → `Simulator`) يَتَجاهَل stages 2+. هذا instance رابِع لِلنَمَط، الَّذي حَفَّز تَأسيس Rule #16. الإصلاح المُؤَقَّت: disable «Two-stage / Multi-stage» في UI مَع tooltip «WIP — see J-R7.7.5.15-21»، MOCK_DEBT entry، إعادَة فَتح J-R7.7.5.14 closure note لِيَعكِس الـ truth (UI-only، backend WIP).

#### 2026-06-08 strengthening — Behavioral-diff Coupling (J-RULE-FIX-2026-06-08)

> أُضيفَت بَعد كَشف 14 defects في `CATALOG_RUNTIME_WIRE_PLAN.md` v1.1 — كُلُّها fields/options تَجتاز Rule #16 الـ AST-grep (الـ field يَصِل ctor parameter) لَكِنّ تَفشَل الـ behavioral effect (الـ ctor يَتَجاهَل القيمَة، الـ stash-and-warn، الـ display-only). الـ Rule #16 الأَصليَّة كانَت تَفترِض ضِمنياً أَنّ «الـ data flow = الـ data effect» — هذا الافتِراض كاذِب.

**الـ strengthening**: Rule #16 لَم تَعُد تَكفي وَحدها لِـ `audience: operator` fields في DAL ≥ B. تُكَمَّل بِـ **Rule #99** (Input Influence Verification) كَ مَطلوب behavioral.

- **Rule #16 يَفحَص**: structural reach (الـ field يَصِل الـ ctor parameter عَبر AST-grep)
- **Rule #99 يَفحَص**: behavioral effect (تَغيير الـ field يُنتِج delta مَقيس في الـ output)

كِلاهُما إلزاميّ لِـ `audience: operator` fields في DAL ≥ B. الـ field الَّذي يَجتاز Rule #16 وَ يَفشَل Rule #99 = silent backdoor (F99 fault class). الـ field يَجتاز Rule #99 وَ يَفشَل Rule #16 لا يَنبَغي أَن يَحدُث (Rule #99 يَستَهلِك الـ chain الَّتي Rule #16 يَفحَصها).

**Cross-references** لِلـ catalog assets (لَيست UI options): Rule #98 (Catalog Field Reach) هي الـ analogous structural rule لِلـ catalog، وَ Rule #99 يُكَمِّلها behaviorally بِنَفس الـ pattern. Rule #16 يَبقى scoped لِلـ UI options فَقَط.

| الـ asset type | الـ structural rule | الـ behavioral rule |
|---|---|---|
| UI option / API field | Rule #16 | Rule #99 |
| Catalog CSV column / YAML block / companion | Rule #98 | Rule #99 |
