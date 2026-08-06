> Rule #84 — Endpoint Dispatch Consistency (Pre-Flight vs Runtime Agreement)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #84 — Endpoint Dispatch Consistency (Pre-Flight vs Runtime Agreement)

> أُسِّسَت **2026-06-05** بَعد المُستَخدِم اكتَشَفَ D4 — Chain Backend Dual-Endpoint Drift: «الـ chain navigation backend مَحجوب في 3 طَبَقات + مَكشوف في طَبقَة واحِدَة». الـ POST `/api/gnc-config/validate` يَقبَل `navigation.backend = 'chain'` (الـ Pydantic `NavigationBackend` Literal يَحوي الـ id لِأنّ الـ catalog يُعلِنه)، لَكِنّ POST `/api/runs::build_navigation_backend` يَرفُضه بِـ HTTP 422 مَع رِسالَة «WIP: composer recorded server-side; C++ runner wrapper pending». نَفس الـ shape على الـ control side: `control.backend = 'adaptive'` يَجتاز /validate لَكِنّ `build_autopilot_backend` يَرفَع ValueError لِأنّ الـ L1AdaptiveController هو SISO design-time tool، لا AutopilotBackend.
>
> الـ catastrophic scenario: مُهَندِس يَكتُب draft عَبر curl/notebook (يَتَخَطّى الـ wizard الَّذي يُغَطّيها grey-out)، يَجتاز /validate بِـ `valid: true + isReady: true`، يَطبَع تَقرير، يَعرِضه عَلى الفَريق، يَحصُل عَلى approval، ثُمّ في يَوم التَشغيل الـ POST /api/runs يَردّ 422 في الإنتاج. الـ schedule يَنفَجِر، الثِقَة في /validate تَنهار، الـ certification chain تَكشِف أنّ الـ pre-flight gate كَذِب.
>
> الـ rules السابِقَة تَحرُس bَعد واحِد في كُلّ مَرَّة:
> - **Rule #16** (runtime reach) — يَفحَص هَل الـ field لَه consumer (نَعَم — في /validate). لا يَفحَص consistency بَين endpoints.
> - **Rule #14** (schema parity) — يَفحَص cross-language (TS ↔ Python). لا يَفحَص cross-endpoint داخِل نَفس اللُغَة.
> - **Rule #76** (authority validation) — يَفحَص entity references مَوجودَة في catalog. لا يَفحَص dispatch consistency بَين endpoints مُتَعاوِنَة.
>
> Rule #84 يُغلِق الفَجوَة: كُلّ endpoint pair الَّذي يَتَشارَك input field يَجِب أن يَتَّفِق عَلى الـ accepted values عَبر **importing نَفس الـ SSOT** (Rule #23) — لَيس عَبر validation parallel (الَّتي تَنحَرِف). الـ founding instance D4 = ثاني founding instance لِـ Rule #58 (rule-system self-audit) في 2026-06-05، يُكَمِّل الـ converse-discovery pattern: #1 ↔ #10 (vaporware/orphan)، #16 ↔ #47 (UI option/operator-tagged Pydantic field)، #34 ↔ #72 (approximation contract/hardcoded literal)، **#84 يُؤَسِّس بُعد جَديد** = pre-flight ↔ runtime cross-endpoint agreement.

#### القاعِدَة في سَطر واحِد

> **«كُلّ endpoint pair في DAL ≥ B الَّذي يَتَشارَك input field (typically pre-flight `/validate` ↔ runtime `/runs`، أَو `/compile-to-X` ↔ runtime) يَجِب أن يَتَّفِق عَلى الـ accepted values عَبر **importing نَفس الـ runnable-set SSOT** (frozenset/dict) مِن الـ runtime module — لَيس عَبر redefining a parallel copy في الـ pre-flight (Rule #23 violation). الـ pre-flight gate يَجِب أن يَنشُر الـ same diagnostic text الَّذي الـ runtime يَرفَع بِه (Rule #13 fail-loud cross-boundary). الـ catalog-but-non-runnable ids (Pydantic Literal يَقبَلهم لَكِنّ الـ factory يَرفَعهم) يَجِب أن يَكون لَهم entry في `<DOMAIN>_NON_RUNNABLE_REASON` map الَّتي يُقتَبَس مِنها في الـ pre-flight + الـ runtime مَعاً. كُلّ pair مُسَجَّل في `docs/system/ENDPOINT_DISPATCH_PAIRS.yaml` كَ `enforced` أَو `deferred` (مَع `remove_by_session`). الـ tools/check_endpoint_dispatch_consistency.py CI gate يَفرِض الـ import + الـ symbol existence + الـ Rule #23 SSOT invariant.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Endpoint pair جَديد في DAL ≥ B يَتَشارَك input field (pre-flight ↔ runtime) | entry إلزاميّ في `ENDPOINT_DISPATCH_PAIRS.yaml` مَع: `id` + `status: enforced\|deferred` + `field` + `pre_flight: {endpoint, file, function, dispatch_check, accepted_via}` + `runtime: {endpoint, file, function, accepted_via, non_runnable_reason_map?}` + `founding_session` + `founding_fault` |
| الـ runnable-set SSOT | يَعيش في الـ **runtime module** (الَّذي يَدفَع الـ ValueError/HTTPException)، لَيس في الـ pre-flight. الـ pre-flight يَستَورِده عَبر `from .<runtime> import <SSOT>` — يَفرَضه `check_endpoint_dispatch_consistency.py` (Rule #23 single-source). الـ catalog-but-non-runnable ids لَها entry في `<DOMAIN>_NON_RUNNABLE_REASON` بِجانِب الـ runnable set. الـ pre-flight يُقتَبَس مِن نَفس الـ reason map |
| Status `enforced` | يَتَطَلَّب `pre_flight.dispatch_check` (helper function) مَوجود في الـ pre-flight file + يَفحَص الـ catalog-but-non-runnable ids قَبل إعلان `valid: true`. الـ failure يَدفَع كَ structured error (لَيس exception 422) في /validate (UX-friendly)، لَكِنّ يَدفَع 422 في /compile-to-sim (committed path) |
| Status `deferred` | يَتَطَلَّب `tracker` (MOCK_DEBT id) + `remove_by_session: J-RX.Y.Z` صَريح (Rule #11 closure discipline) |

#### الـ 3 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: pre-flight يَقبَل ما يَرفَضه الـ runtime (founding D4 instance)
@router.post("/api/gnc-config/validate")
def validate_config(payload):
    cfg = GncConfig.model_validate(payload)  # Pydantic accepts 'chain'
    return ValidateResult(valid=True, ...)  # ← الـ runtime يَرفَع 422 لاحِقاً

# ❌ النَمَط 2: pre-flight يَعيد تَعريف الـ runnable set (Rule #23 violation)
# في gnc.py:
_OWN_RUNNABLE = frozenset({"truth", "noisy", "ekf15", ...})  # copy of runtime
# لَو الـ runtime يُضيف 'ekf26'، الـ pre-flight يَنحَرِف صامِتاً.

# ❌ النَمَط 3: silent dispatch_check بِدون reason text
def _check_dispatch(cfg):
    if cfg.navigation.backend not in _OWN_RUNNABLE:
        return [{"loc": ["navigation"], "msg": "not allowed"}]  # ← يُقتَبَس مِن أَين؟
    return []
```

#### الـ 3 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: pre-flight يَستَورِد runnable set + reason map مِن الـ runtime
from .gnc_factories import (
    NAV_NON_RUNNABLE_REASON,
    RUNNABLE_NAVIGATION_BACKENDS,
)

def _check_dispatch_consistency(cfg):
    issues = []
    if cfg.navigation is not None:
        nav_id = cfg.navigation.backend
        if nav_id not in RUNNABLE_NAVIGATION_BACKENDS:
            reason = NAV_NON_RUNNABLE_REASON.get(
                nav_id, "Not a runnable real-time navigation backend.",
            )
            issues.append(ValidationIssue(
                loc=["navigation", "backend"],
                msg=f"backend '{nav_id}' validates structurally but cannot "
                    f"be run by /api/runs: {reason} Runnable backends: "
                    f"{', '.join(sorted(RUNNABLE_NAVIGATION_BACKENDS))}.",
                type="dispatch_drift.navigation_backend_not_runnable",
            ))
    return issues

# ✅ النَمَط 2: /validate يَدفَع errors (soft) + /compile-to-sim يَرفَع 422 (hard)
@router.post("/api/gnc-config/validate")
def validate_config(payload):
    cfg = GncConfig.model_validate(payload)
    dispatch_errors = _check_dispatch_consistency(cfg)
    return ValidateResult(
        valid=not dispatch_errors,  # ← drift flips valid=False
        config=cfg,
        errors=dispatch_errors,
        readiness=_drop_section_from_readiness(dispatch_errors, _readiness_for(cfg)),
    )

@router.post("/api/gnc-config/compile-to-sim")
def compile_to_sim(cfg):
    dispatch_errors = _check_dispatch_consistency(cfg)
    if dispatch_errors:
        raise HTTPException(422, detail={
            "rule": "Rule #84 — Endpoint Dispatch Consistency",
            "message": "Cannot compile: non-runnable backend id.",
            "issues": [issue.model_dump() for issue in dispatch_errors],
        })
    return _summarise(cfg)

# ✅ النَمَط 3: runtime يَقتَبِس نَفس reason map (Rule #23 cross-direction)
def _raise_adaptive_error():
    raise ValueError(
        "Control backend 'adaptive': "
        + CONTROL_NON_RUNNABLE_REASON["adaptive"]  # ← same dict the pre-flight quotes
    )
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `/validate` يَعرِض `valid: true` لِـ id يَرفَضه `/runs` بِـ 422 | الـ pre-flight يَستَورِد الـ runnable set + يَدفَع dispatch_drift error | D4 catastrophic — operator يُوَقِّع draft غَير قابِل لِلتَشغيل |
| pre-flight يُعيد تَعريف الـ runnable set parallel | الـ pre-flight يَستَورِده عَبر `from .X import SET` | الـ 2 ينحَرِفان بَعد كُلّ schema change (Rule #23) |
| `_RUNNABLE_*` privacy في الـ pre-flight module | الـ SSOT public name (`RUNNABLE_*`) في الـ runtime module | الـ CI gate يَكشِف الـ Rule #23 violation (مُؤَكَّد بِالـ gate output) |
| Different reason text بَين الـ pre-flight + الـ runtime | الـ runtime يَقتَبِس مِن نَفس الـ `<DOMAIN>_NON_RUNNABLE_REASON` dict | الـ operator يَرى رِسالَتَيْن مُختَلِفَتَيْن في wizard vs production logs |
| الـ /compile-to-sim soft-only (لا 422 على dispatch drift) | الـ committed path يَرفَع 422 مَع Rule #84 envelope | الـ committed path يَجِب أن يَكون hard (لا silent compile لِـ non-runnable) |
| `deferred` entry بِدون `tracker` + `remove_by_session` | يَجِب الـ entry كامِل (Rule #11) | الـ deferred يَتَحَوَّل إلى silent debt |

#### Pattern Reference (لِلتَقليد)

- **Founding instance + الإصلاح**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/gnc_factories.py::RUNNABLE_NAVIGATION_BACKENDS` + `NAV_NON_RUNNABLE_REASON` + `RUNNABLE_CONTROL_BACKENDS` + `CONTROL_NON_RUNNABLE_REASON` (الـ 4 SSOTs مَوجودَة في الـ runtime module حَيث يَدفَع الـ factory الـ ValueError) + `@/home/yoga/FULL/m13/py_glue/m13_py/server/gnc.py::_check_dispatch_consistency` (الـ pre-flight يَستَورِدهم وَ يَستَخدِمهم) + `@/home/yoga/FULL/m13/py_glue/m13_py/server/gnc.py::validate_config` (الـ /validate يَدفَع soft errors) + `compile_to_sim` (الـ /compile-to-sim يَرفَع HTTP 422 مَع Rule #84 envelope)
- **Registry**: `@/home/yoga/FULL/m13/docs/system/ENDPOINT_DISPATCH_PAIRS.yaml` (4 founding pairs: 2 nav × 2 endpoints)
- **CI gate**: `@/home/yoga/FULL/m13/tools/check_endpoint_dispatch_consistency.py` (يَفرِض الـ 6 شُروط: schema completeness + file existence + symbol existence + dispatch_check existence + runtime SSOT existence + pre-flight imports runtime SSOT)
- **Wire-level tests**: `@/home/yoga/FULL/m13/py_glue/tests/test_gnc_validate_dispatch_consistency.py` (15 tests covering negative + positive + envelope + readiness + multi-error aggregation + D4 catastrophic reproduction)
- **Gate unit tests** (Rule #59 compliance): `@/home/yoga/FULL/m13/tools/tests/test_check_endpoint_dispatch_consistency.py` (9 tests covering 8 negative/positive scenarios + 1 live-repo smoke)
- **Anti-pattern reference (الَّذي أَسَّسَ القاعِدَة)**: `gnc.py::validate_config` قَبل J-D4.RULE84.1 — كانَ يَعرِض `valid: true` لِأَيّ Pydantic-valid payload رَغم أنّ الـ runtime يَرفُض `chain`/`factor-graph`/`mht`/`adaptive` (4 من 17 enum values). الـ D4 catastrophic scenario في `test_d4_full_catastrophic_scenario_reproduction` يَلتَقِط الـ pre-fix vs post-fix gap.

#### Scope

تَنطَبِق على:
- `py_glue/m13_py/server/gnc.py::validate_config` (الـ founding pre-flight)
- `py_glue/m13_py/server/gnc.py::compile_to_sim` (الـ committed compile path)
- `py_glue/m13_py/server/gnc_factories.py::build_navigation_backend` + `build_autopilot_backend` (الـ runtime factories)
- أَيّ `*_router.py` يُضيف pre-flight endpoint جَديد يَستَخدِم Pydantic Literal كَ catalog enum + runtime factory يَفرِض runnable subset

لا تَنطَبِق على:
- Endpoint pairs حَيث الـ pre-flight + الـ runtime يَتَشارَكان نَفس الـ schema بِالضَبط (لا dispatch divergence — مَثَلاً `/vehicles/{id}/draft` PATCH ↔ `/vehicles/{id}/sign` يَستَخدِمان نَفس `VehicleDraft` بِنَفس الـ Pydantic Literal)
- Read-only endpoints (`GET`) — لا dispatch decisions
- DAL D pure UI surfaces
- Test fixtures + generated code

#### Enforcement (الحالة 2026-06-05)

- **CI gate** ✅ مَبنيّ J-D4.RULE84.1 — `tools/check_endpoint_dispatch_consistency.py` (يَفرِض الـ 6 شُروط بِما فيها Rule #23 SSOT import invariant، blocking في `.github/workflows/test.yml`)
- **Registry** ✅ مَبنيّ — `docs/system/ENDPOINT_DISPATCH_PAIRS.yaml` (4 founding pairs، schema versioned + taxonomy block)
- **Gate unit tests** ✅ — 9 tests في `tools/tests/test_check_endpoint_dispatch_consistency.py` (Rule #59 compliance: 5 negative + 1 positive + 1 deferred + 2 edge cases + 1 live-repo smoke)
- **Wire-level tests** ✅ — 15 tests في `py_glue/tests/test_gnc_validate_dispatch_consistency.py` (cover الـ 4 dispatch drifts الفِعليَّة: nav `chain`/`factor-graph`/`mht` + control `adaptive` + happy path on الـ 6 runnable nav backends + aggregation + D4 reproduction)
- **Blocking-from-day-one**: الـ founding shipped clean (4 pairs ✅، 15+9 tests خَضراء، 0 legacy debt في `MOCK_DEBT.yaml::endpoint_dispatch_drift` لِأنّ النَمَط مُتَقَيِّد بِـ 4 instances كُلّها مُغلَقَة)
- **مُؤَجَّل لِـ J-R7.RULE84.WIDER-SWEEP** (~6h): فَحص باقي endpoint pairs في الـ codebase (`mission.gnc.*` ↔ run pipeline، `burn.target_board` ↔ firmware build، إلخ) لِكَشف dispatch drifts إضافيَّة وَ تَسجيلهم كَ enforced/deferred

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #84 |
|---|---|
| **#13** Fail-loud | الـ pre-flight يَدفَع soft errors في /validate (UX-friendly) + الـ committed path /compile-to-sim يَرفَع 422 مَع Rule #84 envelope (hard fail) |
| **#14** Schema parity (TS ↔ Python) | #14 يَحرُس cross-language، #84 يَحرُس cross-endpoint داخِل نَفس اللُغَة. الاثنان مَعاً يُغَطّيان الـ 2-D consistency matrix |
| **#16** Runtime reach | #16 يَفحَص هَل الـ field لَه consumer (نَعَم — في /validate); #84 يَفحَص هَل **نَفس الـ consumer logic** عَبر الـ endpoint pair. الـ chain backend كانَ لَه consumer في /validate (Rule #16 passing) لَكِنّ يَنحَرِف عَن /runs |
| **#23** Reusability | الـ runnable set في الـ runtime module + الـ pre-flight يَستَورِده — الـ Rule #84 invariant الأَساسيّ. الـ gate يَفرِض الـ import statement فِعلياً (`from .X import SET`) |
| **#76** Authority validation | #76 يَفحَص entity references في catalog (existence)، #84 يَفحَص runnability. الاثنان مُتَكامِلان: lock يَتَحَقَّق وُجود `control_id`، runs يَتَحَقَّق runnability |
| **#11** Session Closure | الـ `deferred` entries تَتَطَلَّب `tracker` + `remove_by_session` — لا silent debt |
| **#58** Rule-system self-audit | **Rule #84 هو founding instance عاشِر لِـ Rule #58** (post-D2 + D3 + D4 series) — يُكَمِّل الـ converse-discovery pattern عَلى مُستَوى endpoint pairs. الـ pattern الـ الـ hierarchical: كُلّ rule جَديدَة تَكشِف بُعد جَديد كانَت الـ rules السابِقَة تَفتَرِضه silently |
| **#59** Test-the-tester | الـ gate لَه 9 unit tests (تَجاوُز الـ 5 الإلزاميَّة) |
| **#60** Advisory sunset | غَير مَطلوب — الـ gate blocking from day one (4 pairs ✅) |
| **#62** Registry taxonomy | الـ `ENDPOINT_DISPATCH_PAIRS.yaml` يَحوي `schema_version: 1` + `taxonomy: {status: [enforced, deferred]}` block — مُتَّسِق مَع schema discipline |
| **#82** Completion-Ratio Transparency | الـ Rule #82 يَحرُس operator-awareness (هَل المُشَغِّل قَرَأ كُلّ pages?)، الـ Rule #84 يَحرُس technical agreement (هَل الـ endpoints مُتَّفِقَة على ما هو valid؟). الاثنان مَعاً يُحَصِّنان الـ sign-off chain |

#### F84 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F84 | Cross-endpoint dispatch drift (endpoint pair يَتَشارَك input field — typically pre-flight `/validate` ↔ runtime `/runs` — لَكِنّ كُلّ endpoint يَستَخدِم validation parallel بَدَل importing نَفس الـ runnable-set SSOT. الـ Pydantic Literal كَ catalog enum يَقبَل ids الَّتي الـ runtime factory يَرفَعها — الـ /validate يَعرِض `valid: true + isReady: true`، الـ operator يُوَقِّع draft، الـ /runs يَردّ 422 في الإنتاج لاحِقاً مَع رِسالَة بَعيدَة عَن الـ wizard. الـ founding instance D4 2026-06-05: `navigation.backend = 'chain'` (+ `factor-graph` + `mht`) + `control.backend = 'adaptive'` كانَت تَجتاز /validate لَكِنّ تَرفَض في /runs بِـ HTTP 422. الـ catastrophic scenario: certification reviewer يَوافِق على draft شَرعيّ structurally، الـ engineer يَكتَشِف الـ gap في يَوم التَشغيل الحَقيقيّ، schedule يَنفَجِر. الـ Rule #16 لا يَكشِفه (الـ /validate consumer مَوجود)، الـ Rule #14 لا يَكشِفه (لا cross-language drift)، الـ Rule #76 لا يَكشِفه (entity references صَحيحَة، فَقَط non-runnable)؛ فِئَة كامِلَة (cross-endpoint dispatch agreement) خارِجَة عَن الـ rule system) | Rule #84 `tools/check_endpoint_dispatch_consistency.py` (CI gate — 6 شُروط: schema completeness + file existence + function existence + dispatch_check existence + runtime SSOT existence + pre-flight imports runtime SSOT via `from .X import SET`) + `docs/system/ENDPOINT_DISPATCH_PAIRS.yaml` (registry بِـ 4 founding pairs، schema versioned + taxonomy {enforced, deferred}) + Pattern References (`RUNNABLE_NAVIGATION_BACKENDS` + `NAV_NON_RUNNABLE_REASON` + `RUNNABLE_CONTROL_BACKENDS` + `CONTROL_NON_RUNNABLE_REASON` في `gnc_factories.py` كَ public SSOTs + `gnc.py::_check_dispatch_consistency` كَ pre-flight helper that imports them + `compile_to_sim` raises HTTP 422 with Rule #84 envelope) + 15 wire-level tests `test_gnc_validate_dispatch_consistency.py` + 9 gate unit tests `tools/tests/test_check_endpoint_dispatch_consistency.py` (Rule #59 compliance) + cross-reference Rules #13 (soft errors in /validate + hard 422 in /compile-to-sim) + #14 (cross-language complement) + #16 (per-endpoint consumer existence complement) + #23 (single SSOT — the gate's core invariant) + #76 (existence vs runnability complement) + #82 (UX-awareness complement) + #58 founding instance #10 |

#### السُؤال 76 في الـ checklist

**Endpoint Dispatch Consistency (Rule #84)** — هَل أَيّ endpoint pair في DAL ≥ B (pre-flight `/validate` ↔ runtime `/runs`، أَو `/compile-to-X` ↔ runtime) يَتَشارَك input field بِدون entry في `docs/system/ENDPOINT_DISPATCH_PAIRS.yaml`؟ هَل أَيّ pair بِـ `status: enforced` بِدون `pre_flight.dispatch_check` helper مَوجود في الـ pre-flight file؟ هَل أَيّ `accepted_via` (runnable-set SSOT) يَعيش في الـ pre-flight module بَدَل الـ runtime module (Rule #23 violation)؟ هَل الـ pre-flight يَستَورِد الـ runnable set عَبر `from .<runtime_module> import <SSOT_NAME>` (الـ gate يَفرِض هذا بِالـ regex)؟ هَل أَيّ `<DOMAIN>_NON_RUNNABLE_REASON` map يُقتَبَس مِنه فَقَط في طَرَف واحِد (الـ pre-flight أَو الـ runtime لَكِنّ لَيس الاثنَيْن)؟ هَل الـ `/validate` يَدفَع dispatch errors كَ soft `valid: false + errors[]` (UX-friendly) بَدَل rise 422؟ هَل الـ `/compile-to-sim` يَرفَع HTTP 422 مَع `{rule: "Rule #84", issues: [...]}` envelope (committed path)؟ هَل أَيّ `status: deferred` entry بِدون `tracker` + `remove_by_session` (Rule #11 violation)؟ هَل `tools/check_endpoint_dispatch_consistency.py` يَجتاز في الـ CI؟ هَل أَيّ test fixture في `test_gnc_validate_dispatch_consistency.py` لِلـ D4 catastrophic scenario يَكشِف pre-fix `valid: true` vs post-fix `valid: false` فَرق؟ السُؤال الحاسِم: «لَو شَخص هَنى ‘chain’ في navigation.backend عَبر curl، هَل الـ /validate يُحَذِّره قَبل sign، أَم يَكتَشِف الـ /runs الـ 422 بَعد التَوقيع؟»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-84` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
