> Rule #93 — Comment-Constraint Semantic Match Discipline (Math Symbol ↔ Operator Strictness Agreement)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #93 — Comment-Constraint Semantic Match Discipline (Math Symbol ↔ Operator Strictness Agreement)

> أُسِّسَت **2026-06-05** في session J-R7.RULE93.SWEEP (Linear XZ-222) — wider sweep founding session بَعد D5 (J-D5.PN-GAIN.1، 2026-06-05). الـ D5 founding instance: `pn_gain: Field(default=4.0, ge=2.0, le=10.0)` paired مَع comment «Floor 2.0: PN convergence requires N′ > 2». الـ inclusive `ge=2.0` admitted الـ boundary value الَّذي الـ math (strict `> 2`، Zarchan Ch.6 — homing-loop characteristic polynomial gains a positive real root at N = 2 exactly) forbids. الـ operator could set N = 2.0 via curl/notebook bypassing the wizard slider clamp، الـ schema accepted، الـ run silently produced an oscillatory homing loop with huge miss distance.
>
> الـ D5 surgical fix tightened 6 layers (`pn_gain ge=2.0 → gt=2.0` في `GuidanceParams` + `GuidanceConfig` + `TuningConfig` + `MDB.yaml` range + Vue slider min + Vue clamp helper). لَكِنّ الـ wider audit — هَل هذا الـ pattern (math-citing comment + strictness-disagreeing operator) يَتَكَرَّر على fields أُخرى — كانَ OUT OF SCOPE لِلـ D5 closure. Rule #93 يُغلِق الـ wider sweep: gate يَفحَص كُلّ Pydantic `Field(...)` في DAL ≥ B لِلـ same class of mismatch.
>
> الـ Rule مُكَمِّلَة لِـ #14 (cross-language schema parity) + #32 (physical envelope validation): #14 يَفحَص أَنّ الـ schema parities (TS ↔ Python) match each other، #32 يَفحَص أَنّ كُلّ physical envelope لَه `kMin/kMax` constants مَع comment يَشرَح الـ physics. **Rule #93 يَفحَص أَنّ الـ documentation وَالـ constraint operator فيها agreement على الـ strictness** — pattern لا تَكشِفه الـ rules الأُخرى لِأنّها لا تَقرأ الـ comment narrative.

#### القاعِدَة في سَطر واحِد

> **«كُلّ Pydantic `Field(...)` في DAL ≥ B (`py_glue/m13_py/server/*.py`) يَجِب أن يَكون constraint operator strictness-ه (`ge`/`gt` لِلـ lower-bound، `le`/`lt` لِلـ upper-bound) متَّفِق مَع math symbols الَّتي تَستَشهِد بِها الـ documentation surface (الـ preceding `#` comment block + الـ `description=` string): comment يَقول «requires N > 2» (strict) يَتَطَلَّب `gt=2.0` (strict)؛ comment يَقول «requires N ≥ 2» (inclusive) يَتَطَلَّب `ge=2.0` (inclusive). الـ strictness mismatch يَفتَح الـ schema لِقيمَة الـ math forbids (D5 founding) أَو يَرفُض قيمَة الـ math admits (opposite drift). الـ gate `tools/check_comment_constraint_semantic_match.py` يَستَخدِم declarative-vs-behavioural heuristic لِيَكشِف فَقَط الـ بَيانات الـ declarative («requires»، «must»، «convergence»، «stability») وَيَتَجاهَل الـ behavioural («when»، «⇒»، «makes») لِيَحفَظ الـ signal-to-noise rate. الاستِثناءات تُسَجَّل في `docs/system/COMMENT_CONSTRAINT_SEMANTIC_ALLOW_LIST.yaml`.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السلوك |
|---|---|
| Pydantic `Field(...)` في DAL ≥ B بِـ `ge`/`gt`/`le`/`lt` كَيوورد + preceding `#` comment أَو `description=` يَستَشهِد بِـ math symbol (`> X`، `< X`، `≥ X`، `≤ X`، `>= X`، `<= X`) | الـ math operator strictness MUST match الـ constraint operator strictness على نَفس الـ value: strict comment ⇔ `gt`/`lt`، inclusive comment ⇔ `ge`/`le` |
| Strict comment (`> X` أَو `< X`) paired مَع inclusive operator (`ge=X` أَو `le=X`) | Tighten الـ operator إلى `gt` / `lt` (D5 founding pattern) — OR revise the comment to be inclusive if the math is actually inclusive — OR add an allow-list entry with rationale |
| Inclusive comment (`>= X` / `≥ X` / `<= X` / `≤ X`) paired مَع strict operator (`gt=X` / `lt=X`) | Relax the operator to `ge` / `le` — OR revise the comment to be strict if the math is actually strict — OR add an allow-list entry |
| الـ math symbol يَظهَر في behavioural context («0 ⇒ pure integrator. > 0 makes it leaky»، «Required > 0 when X is periodic») — NOT a bound declaration | الـ gate skips it via the declarative-vs-behavioural heuristic. لَو الـ gate يَفلت + يَكشف false positive، الـ exception goes in الـ allow-list مَع `rule: heuristic_false_positive` |

#### الـ 3 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: D5 founding — strict comment + inclusive operator
# Floor 2.0: PN convergence requires N′ > 2 ...
pn_gain: float = Field(default=4.0, ge=2.0, le=10.0)  # ← ge admits N=2.0 silently

# ❌ النَمَط 2: opposite drift — inclusive comment + strict operator
# Convergence requires margin >= 0.5 (inclusive per spec).
margin: float = Field(default=1.0, gt=0.5, le=10.0)  # ← gt rejects 0.5 that ≥ admits

# ❌ النَمَط 3: description-only D5 pattern
pn_gain: float = Field(
    default=4.0, ge=2.0, le=10.0,
    description="N navigation ratio. Convergence requires N > 2 strictly ...",
    # ↑ math lives in description, mismatch detected the same way
)
```

#### الـ 4 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: aligned strict bound (D5 post-fix)
# Floor 2.0: PN convergence requires N > 2 strictly (Zarchan Ch.6).
pn_gain: float = Field(default=4.0, gt=2.0, le=10.0)

# ✅ النَمَط 2: aligned inclusive bound (Unicode ≥)
# Stability requires margin ≥ 0.5 (inclusive per spec).
margin: float = Field(default=1.0, ge=0.5, le=10.0)

# ✅ النَمَط 3: behavioural pattern (heuristic skips — both 0 and >0 valid)
# 0 ⇒ pure integrator (pole at origin). > 0 makes the integrator leaky.
leak_hz: float = Field(default=0.0, ge=0.0, le=100.0)

# ✅ النَمَط 4: documented exception in allow-list
# Convergence requires N > 2 (Zarchan Ch.6).
pn_gain: float = Field(default=4.0, ge=2.0, le=10.0)  # ← allowed in
                                                       #   COMMENT_CONSTRAINT_SEMANTIC_ALLOW_LIST.yaml
                                                       #   with rule: permanent + rationale
```

#### Pattern Reference (لِلتَقليد)

- **D5 founding closure (post-fix canonical shape)**:
  - `@/home/yoga/FULL/m13/py_glue/m13_py/server/schemas.py:810-831` — `GuidanceParams.pn_gain` `gt=2.0` + description explicitly explains «STRICT `gt=2.0`، NOT `ge=2.0`»
  - `@/home/yoga/FULL/m13/py_glue/m13_py/server/gnc_config.py:862-868` — `GuidanceConfig.pn_gain` `gt=2.0` mirror + cross-reference comment
  - `@/home/yoga/FULL/m13/py_glue/m13_py/server/gnc_config.py:1138-1141` — `TuningConfig.pn_gain` `gt=2.0` mirror
  - `@/home/yoga/FULL/m13/py_glue/tests/test_pn_gain_d5_strict_floor.py` — 8 cross-schema regression tests (Rule #14 invariant — the 3 schemas must agree)
- **CI gate**: `@/home/yoga/FULL/m13/tools/check_comment_constraint_semantic_match.py` (AST walker + declarative-vs-behavioural heuristic + allow-list integration + 3 modes: `--report` / `--check` / `--json`)
- **Gate unit tests (Rule #59-compliance)**: `@/home/yoga/FULL/m13/tools/tests/test_check_comment_constraint_semantic_match.py` — 12 tests (negative D5 founding + opposite drift + description-only + 3 positive behavioural + well-aligned strict + well-aligned inclusive Unicode + allow-list + SyntaxError edge + empty scope + live-repo smoke + declarative heuristic unit)
- **Allow-list registry**: `@/home/yoga/FULL/m13/docs/system/COMMENT_CONSTRAINT_SEMANTIC_ALLOW_LIST.yaml` (schema versioned + 3 rule categories: `permanent` / `heuristic_false_positive` / `temporary`; founding state = 0 entries — the heuristic eliminates the 15 pre-tuning false positives without per-instance overrides)
- **Anti-pattern reference الحَيّ (the D5 founding instance, pre-fix)**: `gnc_config.py::GuidanceConfig.pn_gain` pre-J-D5.PN-GAIN.1 was `Field(default=4.0, ge=2.0, le=10.0)` paired with comment «# Floor 2.0: PN convergence requires N′ > 2 ...» — the inclusive `ge=2.0` admitted the boundary value the strict math forbids. Reproducer in `py_glue/tests/test_pn_gain_d5_strict_floor.py::test_three_pn_gain_schemas_agree_on_strict_floor_two`.

#### Scope + Enforcement

تَنطَبِق على كُلّ Pydantic `Field(...)` في DAL ≥ B Python server modules:

- `py_glue/m13_py/server/schemas.py` (run-wire — `RunRequest` + sub-models — 469 Field calls)
- `py_glue/m13_py/server/gnc_config.py` (persist + tuning + recommended-GNC schemas — 111 Field calls)
- `py_glue/m13_py/server/vehicles.py` (vehicle drafts + sub-models — 34 Field calls)
- `py_glue/m13_py/server/missions.py` (mission drafts + sub-models — 49 Field calls)
- `py_glue/m13_py/server/burn.py` + `verify.py` + `gnc.py` + `gnc_factories.py` + `flight_packages.py` + `operational_missions.py` + `presets.py` + `rockets.py` + `_warnings.py` + `_provenance.py` + `cert_pack.py` + `app.py` (DAL A/B endpoints + factories)

لا تَنطَبِق على:

- Test fixtures (`py_glue/tests/`، `tools/tests/`) — intentional adversarial values (negative regression suites use boundary values to prove the bound rejects them)
- Generated code (`*_generated.py`، `*generated.py`) — codegen output mirrors hand-written shapes
- DAL D pure UI Pydantic (theming/dashboard config) — no physics semantics
- Non-DAL-≥-B helper modules (`py_glue/m13_py/lib/`، `py_glue/m13_py/mdb/`) — only relevant if a Field there feeds the run/persist path

**Blocking from day one**: the founding sweep on the post-D5 codebase yields **0 blocking findings** (the D5 surgical closure captured the only known instance + the heuristic eliminates 15 pre-tuning false positives). The gate ships with `--check` enabled in `.github/workflows/test.yml`. No advisory deadline needed (the wider sweep classified the legacy hits to zero).

**CI gate** `tools/check_comment_constraint_semantic_match.py`:

- `--check` (default in CI): exit 1 on any unallowed mismatch
- `--report`: advisory mode (always exit 0; emits findings for local triage)
- `--json`: machine-readable manifest for dashboards

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #93 |
|---|---|
| **#14** Schema parity (TS ↔ Python) | #14 enforces field shape parity ACROSS languages; #93 enforces strictness consistency BETWEEN comment + operator within the same Pydantic model. Companion rules: #14 catches the «TS says `wallThickness_mm`, Python says `wall_thickness_mm`» drift; #93 catches the «comment says `> 2`, operator says `ge=2.0`» drift. |
| **#32** Physical envelope validation | #32 enforces every physical scalar has `constexpr kMin/kMax` with a justifying comment; #93 enforces the comment's math symbols agree with the operator's strictness. Without #93, #32 can be satisfied by a comment that LIES about the bound. |
| **#13** Fail-loud | the mismatch surfaces with explicit remediation text («Tighten `ge` → `gt`» or «Relax `gt` → `ge`») + the SyntaxError edge case raises (Rule #13 fail-loud at the gate boundary) |
| **#15** Root-cause | D5 was symptom-only (single-field fix); Rule #93 is the root-cause wider sweep — the gate prevents the SAME class of mismatch from re-appearing on any other Field |
| **#23** Reusability (single source of truth) | The declarative-vs-behavioural heuristic constants (`DECLARATIVE_KEYWORDS` + `BEHAVIOURAL_KEYWORDS`) live in one place — the gate module — so the truth table can't drift across consumers |
| **#42** JIHAD_* env naming | no envs needed |
| **#58** Self-audit | the D5 founding + #93 wider sweep IS a Rule #58 cycle — the operator's deep-inspection question «is this a wider class?» was the audit trigger; Rule #93 closes the class with a gate |

#### F93 fault class + السُؤال 84

| F# | الفِئَة | الحارِس |
|---|---|---|
| F93 | Comment-constraint semantic mismatch (Pydantic `Field(...)` constraint operator strictness (`ge`/`gt`/`le`/`lt`) disagrees with math symbols in the surrounding documentation (`# comment` + `description=`) — strict comment (`> X`) paired with inclusive bound (`ge=X`) admits the boundary value the math forbids (D5 founding pattern, oscillatory PN homing loop at N=2.0 exactly); OR inclusive comment (`>= X`) paired with strict bound (`gt=X`) rejects the boundary value the math admits (opposite drift). The mismatch is invisible to Rule #14 (no cross-language drift), Rule #32 (envelope present + commented), Rule #15 (no band-aid — the comment + the operator EACH look correct, only their disagreement is the bug). Slips through curl/notebook callers that bypass wizard slider clamps. D5 founding instance closed J-D5.PN-GAIN.1; wider sweep founded Rule #93 in J-R7.RULE93.SWEEP (XZ-222)) | Rule #93 `tools/check_comment_constraint_semantic_match.py` (AST walker + declarative-vs-behavioural heuristic + 3 CLI modes) + `docs/system/COMMENT_CONSTRAINT_SEMANTIC_ALLOW_LIST.yaml` (3 rule categories: permanent / heuristic_false_positive / temporary) + 12 gate unit tests (Rule #59-compliance) + Pattern References (D5 post-fix canonical shape across `schemas.py` + `gnc_config.py` GuidanceConfig + TuningConfig + `test_pn_gain_d5_strict_floor.py` 8-test regression suite) |

**السُؤال 84 — Comment-Constraint Semantic Match**: هَل أَيّ Pydantic `Field(...)` في DAL ≥ B (`py_glue/m13_py/server/*.py`) فيه math symbol (`> X`، `< X`، `≥ X`، `≤ X`) في الـ preceding `#` comment block أَو الـ `description=` string لا تَتَّفِق strictness-ه مَع الـ constraint operator (`ge`/`gt`/`le`/`lt`)؟ هَل أَيّ strict comment (`> X`) paired مَع inclusive operator (`ge=X`) — الـ D5 founding pattern؟ هَل أَيّ inclusive comment (`>= X`/`≥ X`) paired مَع strict operator (`gt=X`) — opposite drift؟ هَل أَيّ legitimate exception (paper-cited bound intentionally relaxed، heuristic false positive، temporary drift pending fix) مُسَجَّلَة في `docs/system/COMMENT_CONSTRAINT_SEMANTIC_ALLOW_LIST.yaml` مَع `rule` category + rationale؟ هَل `tools/check_comment_constraint_semantic_match.py --check` يَجتاز في الـ CI؟ السُؤال الحاسِم: «لَو شَخص يَنسَخ pattern مِن D5 (comment `> X` + bound `ge=X`) على Field آخَر بَعد سَنَة، هَل الـ next sweep يَكشِفه قَبل ما يَصِل لِـ production، أَم يَدخُل بِصَمت كَ D5 لِما يَستَقِرّ في حالَة جَديدَة؟»

#### السياق التاريخيّ

> الـ D5 founding instance: J-D5.PN-GAIN.1 (2026-06-05) — surgical 6-layer tightening + `test_pn_gain_d5_strict_floor.py` regression. الـ wider sweep: J-R7.RULE93.SWEEP (2026-06-05، Linear XZ-222) — built the gate, the heuristic, the test suite, the allow-list registry, and confirmed 0 blocking findings on the post-D5 codebase. Total founding effort: ~3h (vs the ~6h estimate in the MOCK_DEBT description — the heuristic tuning was tighter than expected because the D5 closure already cleaned the canonical instance).

---
