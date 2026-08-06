# الطور 0 — الأساس: مواطن SSOT الثلاثة
# Phase 0 — Foundation: The Three SSOT Artifacts

> **الحالة**: 📐 مُقترَحة. جزء من `J-GNC-DESIGN-CLEARANCE` (اقرأ `00_MASTER_PLAN.md` أولاً).
> **يعتمد على**: لا شيء. **يسبق**: كل الأطوار (Rule #3 — backend SSOT قبل أي مستهلك).
> **التصنيف**: النماذج `flight_essential` (النموذج الخطّي مشترك)؛ المُسلسِلات/الـ schema `design_only` حيث لا تطير. DAL B.
> **القاعدة الحاكمة**: Rule #14 (schema parity) + Rule #20 (determinism) + Rule #67 (provenance) + Rule #79 (typed opaque fields).

---

## 0. الهدف | Goal

تعريف **مصدر الحقيقة الوحيد** لثلاثة مواطن قبل أي منطق يستهلكها. لا خدمة، لا UI، لا تركيب — فقط **العقود الدلالية** عبر C++ / Python / TS بتطابق مُثبَت (Rule #14). هذا الطور يمنع أن يخترع كل مستهلك شكلاً خاصاً (درس Rule #108).

---

## 1. الموطن الأول — `AirframeCharacterization`

### 1.1 الدلالة
مخرج توصيف الهيكل عبر شبكة ظروف الطيران. يُشتق حتمياً من مركبة موقّعة. **لا يحمل أرقاماً ثابتة** — كل قيمة محسوبة أو مُشتقّة من عُقَد الإيرو (Rule #37/#108/#111).

### 1.2 الحقول (Pydantic — `py_glue/m13_py/server/design_assurance_types.py` جديد)
```
FlightConditionPoint:
    mach: float                      # من عُقَد جدول الإيرو (مُشتق لا literal)
    altitude_m: float                # من غلاف الطيران
    dynamic_pressure_pa: float       # q̄ من مصدر الغلاف الجوي الموحّد (Rule #108)
    trim_g: float                    # نقطة اتزان المناورة

AirframePointModel:
    condition: FlightConditionPoint
    trim_alpha_rad: float
    trim_delta_rad: float
    omega_af_rad_s: float            # تردد الهيكل الطبيعي
    zeta_af: float                   # تخميد الهيكل
    tau_af_s: float                  # = 1/omega_af (ثابت زمن الهيكل)
    static_margin: float             # موجب=مستقر
    nmp_zero_rad_s: float | None     # صفر RHP (ذيلي) — None لو أدنى-طوري
    n_max_aero_g: float
    n_max_actuator_g: float
    n_max_structural_g: float
    n_max_achievable_g: float        # = min(الثلاثة)
    # مشتقات الاتزان والتحكم:
    cm_alpha_per_rad: float
    cm_delta_per_rad: float
    cm_q: float
    cn_beta_per_rad: float
    clp: float
    cll_delta_per_rad: float

AirframeCharacterization:
    schema_id: Literal["jih-m13-airframe-characterization.v1"]
    vehicle_id: str
    vehicle_hash: str                # المركبة الموقّعة (Rule #75 pin)
    aero_table_shas: Dict[str, str]  # SHA لكل CSV إيرو (Rule #67)
    build_env_sha: str               # binary SHA (Rule #67)
    grid: List[AirframePointModel]
    content_sha256: str              # يغطّي كل ما سبق (Rule #67)
    physical_validation_level: str   # Rule #95 (catalog_only ابتداءً)
    generated_by_version: str
```

### 1.3 نظير C++ (POD — `core_cpp/include/jihad/design/airframe_characterization.hpp` جديد)
- `struct AirframePointModel` سعة ثابتة (Rule #26 — لا heap).
- `struct AirframeCharacterization` بمصفوفة `kMaxGridPoints` (يطابق `gain_schedule_envelope` grid cap، SSOT `static_assert`).
- `// CATEGORY: flight_essential` للنموذج الخطّي (يُقرأ في مسار مشترك)، لكن **مولّده** `design_only`.

### 1.4 نظير TS (`web/src/types/designAssurance.ts` جديد)
- `interface AirframeCharacterization` مطابق snake→camel عبر mapper (نمط `mapRunResponse`).

---

## 2. الموطن الثاني — `ControlRequirementsContract` (المفتاح)

### 2.1 الدلالة
العقد الكمّي. **كل حقل مُوسَّم بمصدره** حتى لا يتحوّل إلى رقم مخترَع (Rule #37 + Rule #88 disclosure).

### 2.2 الحقول
```
RequirementField:                    # نمط مُعاد استخدامه لكل بند
    value: float
    source: Literal["mil_baseline", "airframe_derived", "operator_override"]
    rationale: str                   # نص قصير (Rule #25/#88)

ControlRequirementsContract:
    schema_id: Literal["jih-m13-control-requirements.v1"]
    vehicle_id: str
    archetype: str                   # من GNC_ARCHETYPES.yaml
    mission_hash: str | None         # لو مهمة-specific
    min_gain_margin_db: RequirementField        # ≥6.0 (MIL-F-9490D)
    min_phase_margin_deg: RequirementField      # ≥45.0 (MIL-F-9490D)
    required_bw_rad_s: RequirementField         # airframe_derived: k·omega_af
    max_time_constant_s: RequirementField
    target_damping: RequirementField            # ~0.6–0.7
    max_overshoot_pct: RequirementField
    mission_demanded_g: RequirementField        # من المهمة (منعطف/اعتراض)
    guidance_to_control_ratio_min: RequirementField   # ≥5 (Zarchan)
    applies_to_conditions: List[FlightConditionPoint]
    content_sha256: str
```

### 2.3 مصدر الأرقام (قرار §2 من `03`)
- `mil_baseline`: ثوابت من MIL-F-9490D (6 dB / 45°) — مرجع خارجي (Rule #19/#54).
- `airframe_derived`: مُشتق من `AirframeCharacterization` (BW = كسر من `omega_af`؛ demanded-g من المهمة مقابل `n_max_achievable_g`).
- `operator_override`: تعديل صريح مُوسَّم (sandbox R7.34).

> **Rule #110**: قيم العقد `evaluation_threshold` — تُقيِّم ولا تُنفِّذ. يُمنَع أن يقرأها الـ plant أو الـ synthesis كـ `plant_input`. تُسجَّل في `SEMANTIC_ROLE_REGISTRY.yaml` بدور `evaluation_threshold`.

### 2.4 نظائر C++ / TS
- POD في `core_cpp/include/jihad/design/control_requirements.hpp` (RequirementField = value + enum source).
- `web/src/types/designAssurance.ts`.

---

## 3. الموطن الثالث — `ClearanceReport`

### 3.1 الحقول
```
EnvelopeMarginCell:
    condition: FlightConditionPoint
    gain_margin_db: float
    phase_margin_deg: float
    closed_loop_bw_rad_s: float
    meets_contract: bool

ClearanceMonteCarloSummary:
    n_runs: int
    seed: int                        # حتمية (Rule #20)
    miss_mean_m: float
    miss_std_m: float
    cep_m: float                     # 50% دائرة الخطأ المحتمل (Rule #54 صيغة قياسية)
    worst_miss_m: float

RequirementVerdict:
    requirement: str
    required: float
    achieved_worst_case: float
    passed: bool
    evaluation_status: Literal["evaluated", "not_evaluable", "not_applicable"]  # Rule #17/#110

ClearanceReport:
    schema_id: Literal["jih-m13-clearance-report.v1"]
    vehicle_id: str
    vehicle_hash: str
    mission_hash: str
    controller_kind: str
    contract_hash: str               # يربط بالعقد المُقاس ضده
    envelope_margin_map: List[EnvelopeMarginCell]
    monte_carlo: ClearanceMonteCarloSummary
    per_requirement: List[RequirementVerdict]
    verdict: Literal["CLEARED", "CLEARED_WITH_LIMITS", "NOT_CLEARED"]
    physical_validation_level: str   # Rule #95 — "sim_6dof" ابتداءً
    content_sha256: str
```

---

## 4. الملفات | Files

| الملف | النوع | المحتوى |
|---|---|---|
| `py_glue/m13_py/server/design_assurance_types.py` | جديد | الـ 3 Pydantic models + FlightConditionPoint + RequirementField |
| `core_cpp/include/jihad/design/airframe_characterization.hpp` | جديد | POD نظير (flight_essential) |
| `core_cpp/include/jihad/design/control_requirements.hpp` | جديد | POD نظير |
| `core_cpp/include/jihad/design/clearance_report.hpp` | جديد | POD نظير |
| `web/src/types/designAssurance.ts` | جديد | 3 interfaces + mappers |
| `docs/system/SEMANTIC_ROLE_REGISTRY.yaml` | تعديل | تسجيل حقول العقد كـ `evaluation_threshold` (Rule #110) |

---

## 5. الاختبارات | Tests

| الاختبار | الملف | يثبت |
|---|---|---|
| Pydantic round-trip | `py_glue/tests/test_design_assurance_types.py` | serialize→parse لكل الـ 3، رفض الحقول الناقصة (Rule #13) |
| Schema parity C++↔Py↔TS | `py_glue/tests/test_design_assurance_parity.py` | payload حقيقي عبر اللغات، field-for-field (Rule #14 — لا mock) |
| Determinism hash | `py_glue/tests/test_design_assurance_types.py::test_content_sha_stable` | نفس المدخل → نفس `content_sha256` (Rule #20) |
| Semantic role gate | `tools/tests/test_check_semantic_role_flow.py` | حقول العقد مُسجَّلة `evaluation_threshold` (Rule #110) |
| TS mapper | `web/src/types/__tests__/designAssurance.spec.ts` | snake↔camel، لا حقل يُسقَط (Rule #55) |

---

## 6. بوابة القبول | Acceptance Gate

- ✅ الـ 3 models تعبر parity gate بـ payload حقيقي (Rule #14).
- ✅ `content_sha256` حتميّ ومُغطٍّ لكل المدخلات (Rule #20/#67).
- ✅ كل `RequirementField` يحمل `source` صالحاً — لا حقل بلا مصدر (Rule #37/#88).
- ✅ حقول العقد مُسجَّلة `evaluation_threshold` في `SEMANTIC_ROLE_REGISTRY.yaml` (Rule #110).
- ✅ رفض fail-loud للـ payload الناقص/الفاسد (Rule #13).
- ✅ `PENDING_PLAN.md` مُحدَّث (Rule #11).

> **ملاحظة تسلسل**: لا يبدأ الطور 1 قبل خضرة هذا الطور — الـ artifacts هي العقد الذي تنتجه/تستهلكه كل الأطوار.
