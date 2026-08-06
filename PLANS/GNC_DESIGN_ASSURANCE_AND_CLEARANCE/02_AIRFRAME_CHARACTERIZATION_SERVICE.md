# الطور 1 — خدمة توصيف الهيكل
# Phase 1 — Airframe Characterization Service (Stages 1–2)

> **الحالة**: 📐 مُقترَحة. جزء من `J-GNC-DESIGN-CLEARANCE`.
> **يعتمد على**: الطور 0 (SSOT artifacts). **يسبق**: 2, 3, 4.
> **التصنيف**: الخدمة `design_only` (تولّد بيانات، لا تطير)؛ النموذج الخطّي الذي تستهلكه `flight_essential`. DAL B.
> **القاعدة الحاكمة**: Rule #23 (لا إعادة كتابة — لفّ القائم) + Rule #20 (حتمية) + Rule #108 (مصدر فيزيائي واحد) + Rule #105 (تشخيص فيزيائي أولاً).

---

## 0. الهدف | Goal

تحويل **قدرات مبعثرة** (trim, linearize, achievable-g) إلى **خدمة واحدة حتمية** تأخذ مركبة موقّعة + شبكة ظروف طيران وتُنتِج `AirframeCharacterization`. هذا يغلق فجوة «كود لا مرحلة» (§1.1 من الماستر): التوصيف يصبح **خطوة تسبق التحكم**، لا قراءة جانبية داخله.

**المبدأ الأصعب (Rule #23)**: **لا كود رياضيّ جديد**. كل الرياضيات موجودة — نلفّها ونرتّبها فقط.

---

## 1. إعادة الاستخدام (لا إعادة كتابة) | Reuse Map

| ما نحتاجه | المصدر القائم | كيف نلفّه |
|---|---|---|
| Trim (α, δ) | `core_cpp/src/design/control_authority.cpp::compute_control_authority` | يُستدعى لكل نقطة grid |
| Achievable-g | نفس (`n_max_aero/actuator/structural_g`) | passthrough إلى الـ artifact |
| Linear model (ω_af, ζ, τ) | `py_glue/m13_py/server/local_plant_factory.py::build_local_plant` | يُستدعى لكل نقطة |
| S&C derivatives | `py_glue/m13_py/server/presets.py:1856-2164` (aero CSV harvest) | يُقرأ من نفس مصدر الإيرو |
| شبكة الظروف | `py_glue/m13_py/server/gain_schedule_envelope.py::build_flight_condition_grid` | نفس الشبكة (Rule #23) |
| q̄ / كثافة | مصدر الغلاف الجوي الموحّد (Rule #108 chokepoint) | لا `exp(−h/8500)` محلّي |

---

## 2. الخدمة | The Service

`py_glue/m13_py/server/airframe_characterization.py` (جديد):

```
def characterize_airframe(vehicle_id, vehicle_hash, *, grid=None) -> AirframeCharacterization:
    1. تحقّق أن المركبة موقّعة (Rule #75/#76) — وإلا 422 (معاينة draft = artifact غير معتمد).
    2. اشتقّ الشبكة من عُقَد الإيرو إن لم تُمرَّر (Rule #108/#111 — لا literals).
    3. لكل نقطة (Mach, alt, trim_g):
        a. q̄ من مصدر الغلاف الجوي الموحّد (Rule #108).
        b. trim via control_authority (α, δ, achievable-g).
        c. linear model via local_plant_factory (ω_af, ζ, τ, static margin, NMP zero).
        d. S&C derivatives من نفس مصدر الإيرو.
    4. جمّع في AirframePointModel[] + احسب content_sha256 (Rule #67).
    5. أرجِع AirframeCharacterization (physical_validation_level = catalog_only).
```

**Endpoint** (`app.py`): `POST /api/design/airframe/characterize` → `AirframeCharacterization`.

**حتمية (Rule #20)**: لا wall-clock، لا RNG، لا ترتيب dict غير مستقر. نفس (vehicle_hash, grid) → نفس `content_sha256` bit-exact.

---

## 3. التأثير لكل مستهلك (Rule #108/#99) | Per-Consumer Influence

كل مشتقّة في `AirframePointModel` يجب أن تؤثّر في مخرجها المقصود، ويُتحقَّق **عند كل مستهلك** لا عند المخرج المجمَّع:
- `cm_alpha × k` → `omega_af` أسرع (pole يتحرّك) — اختبار مباشر.
- `alt ↑` → `q̄ ↓` → `|cm_alpha| ↓` → `omega_af ↓` (Rule #99 directional، متّسق مع `GAIN_SCHEDULING_MASTER_PLAN`).
- `n_max_achievable_g` = `min(aero, actuator, structural)` — كل حدّ يقيّد فعلاً (اختبار لكل فرع).

---

## 4. الملفات | Files

| الملف | النوع | المحتوى |
|---|---|---|
| `py_glue/m13_py/server/airframe_characterization.py` | جديد | `characterize_airframe` + helpers (لفّ القائم) |
| `py_glue/m13_py/server/app.py` | تعديل | endpoint `POST /api/design/airframe/characterize` |
| `web/src/api/designAssurance.ts` | جديد | client مطابق (Rule #14) |
| `docs/system/APPROXIMATION_REGISTRY.yaml` | تعديل | تسجيل أي تقريب في النموذج الخطّي + budget مُقاس (Rule #109) |

**لا تعديل** لـ `control_authority.cpp` / `local_plant_factory.py` / `gain_schedule_envelope.py` — تُستهلَك كما هي (Rule #23).

---

## 5. الاختبارات | Tests

| الاختبار | يثبت |
|---|---|
| `test_airframe_characterization.py::test_deterministic_hash` | نفس المدخل → نفس hash عبر runs (Rule #20) |
| `::test_grid_derived_not_literal` | الشبكة من عُقَد الإيرو، رفض Mach خارج المجال بالاسم (Rule #108/#13) |
| `::test_draft_rejected` | مركبة غير موقّعة → 422 (Rule #75) |
| `::test_derivative_influence` | كل مشتقّة تحرّك مخرجها (Rule #99 per-consumer) |
| `::test_achievable_g_min_of_three` | كل فرع (aero/actuator/structural) يقيّد فعلاً |
| `::test_reuses_control_authority` | الأرقام تطابق `compute_control_authority` مباشرة (Rule #23 — لا فرع رياضيّ ثانٍ) |
| `test_design_assurance_parity.py` (تمديد) | الـ endpoint payload يطابق TS (Rule #14) |

---

## 6. الشريحة الرأسية | Vertical Slice (Rule #5)

e2e: مركبة موقّعة (`Qabthah1`) → `POST /api/design/airframe/characterize` → `AirframeCharacterization` بـ grid غير فارغ + `content_sha256` مستقر + كل نقطة لها `omega_af > 0` و`n_max_achievable_g > 0`. يُشغَّل مرتين ويُقارَن الـ hash (حتمية).

---

## 7. بوابة القبول | Acceptance Gate

- ✅ الخدمة تُنتِج artifact حتمياً (hash مستقر عبر runs/builds).
- ✅ **صفر رياضيات جديدة** — كل رقم يتتبّع إلى `control_authority`/`local_plant_factory` (Rule #23 مُثبَت باختبار).
- ✅ الشبكة مُشتقّة لا literal؛ رفض بالاسم خارج المجال (Rule #108).
- ✅ q̄ من مصدر الغلاف الجوي الموحّد، لا نموذج محلّي (Rule #108).
- ✅ مركبة draft مرفوضة للاعتماد (Rule #75).
- ✅ parity gate أخضر (Rule #14).
- ✅ `PENDING_PLAN.md` مُحدَّث (Rule #11).
