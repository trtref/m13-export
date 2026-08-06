# خطة مستقبلية اختيارية — ربط المسار الاسمي بالتوجيه (Reference-Tracking Guidance)

> الحالة: **خطة مستقبلية اختيارية**، لا تُنفَّذ الآن.
> التاريخ: 2026-06-19.
> الأصل: هذه الخطة هي تفصيل **قرار G** المؤجَّل من
> [`MISSION_TRAJECTORY_REFERENCE_RENDERING_PLAN.md`](./MISSION_TRAJECTORY_REFERENCE_RENDERING_PLAN.md).
> شرط البدء: **لا تبدأ هذه الخطة إلا بعد إنجاز واختبار وإغلاق الخطة الأصلية بالكامل**
> (معايير القبول 1–32 فيها)، وبموافقة صريحة من المستخدم.

---

## 0. التبعية والشرط المسبق

```text
الخطة الأصلية (MISSION_TRAJECTORY_REFERENCE_RENDERING_PLAN)
  تنتج:  gravityTurnNominalTrajectory / mpcOptimizedNominalTrajectory
         كمسار تخطيط/عرض design-only معزول عن التشغيل
              ↓  (هذه الخطة — لاحقة واختيارية)
  تحويله صراحةً إلى:  guidanceReferenceTrajectory
         يستهلكه قانون توجيه جديد "Track Nominal" يقود الصاروخ فعليا
```

شروط لا يجوز تجاوزها قبل بدء هذه الخطة:

1. الخطة الأصلية مغلقة: endpoint المسار الاسمي يعمل، الرسم يعتمد samples حقيقية،
   القوس البالستي محذوف، staleness يعمل، طبقات GNC Live Lab مكتملة.
2. اختبارات الخطة الأصلية (الأقسام 8.1–8.6) كلها خضراء.
3. المسار الاسمي مُثبَت أنه **معزول** عن التشغيل (لا يلمس المحاكاة/firmware/اختيار
   الخوارزميات) — أي معايير القبول #20/#21 محقَّقة فعليا.
4. موافقة مستخدم صريحة على فتح الربط بالتوجيه (لأنه يكسر العزل عمدا).

---

## 1. لماذا هذه الخطة منفصلة واختيارية

المسار الاسمي في الخطة الأصلية هو **عرض/مقارنة فقط**. ربطه بالتوجيه يحوّله من خط على
الخريطة إلى **مرجع يقود الصاروخ فعليا** — وهذا قرار حسّاس للسلامة:

```text
اختيار/إضافة قانون توجيه يقود المركبة  =  DAL ≥ B  →  Rule #3
يحتاج: SR جديد + backend validation + audit + state mutation محكومة
```

لذلك لا يُدمج في v1، بل يبقى خطة واعية مستقلة تُفتح فقط بعد أن يثبت الأساس.

---

## 2. ما الذي يعنيه "الربط بالتوجيه" بدقة

### 2.1 ما لا يعنيه (تصحيح خلط شائع)

```text
لا يُلغي الاستيجات (staging): انفصال مراحل الصاروخ حدث فيزيائي للمركبة، لا علاقة له بالتوجيه.
لا يُلغي بنية مراحل/خطوات التوجيه (segments): آلة الحالة في GncGuidanceCard تبقى الحاوية.
لا يصير المسار مرجع توجيه تلقائيا بمجرد توليده: يحتاج تصديرا صريحا.
```

### 2.2 ما يعنيه فعلا

إضافة **قانون توجيه جديد** (guidance law) إلى الكتالوج، تقريبا:

```text
guidance_law_id = "track_nominal"   (reference-tracking / trajectory-following)
المعنى: بدل حساب الوجهة من قانون (مثل PN نحو الهدف)، يتتبّع التوجيه
        المسار الاسمي المحسوب مسبقا (guidanceReferenceTrajectory).
```

هذا القانون **خيار إضافي** ضمن نفس القائمة المنسدلة في `GncGuidanceCard.vue`:

```text
Segment 1: [ Ballistic ▼ ]
           [ PN          ]
           [ Track Nominal ]   ← يُضاف هنا
```

ويبقى ملتزما بعقد `guidance_program` القائم: خطوات ≤ 16، آخر خطوة immediate/manual،
guards من القائمة المغلقة FlightPhase (0–14). قد يُمثَّل كبرنامج خطوة واحدة (تتبّع طوال
الرحلة) أو خطوة ضمن برنامج أطول (تتبّع في الصعود ثم PN في المرحلة النهائية).

---

## 3. Meaning Contract (تحوّل حالات المسار)

نفس المسار يمرّ بثلاث حالات معنى لا يجوز خلطها:

| الحالة | المعنى | متى |
|---|---|---|
| `gravityTurnNominalTrajectory` / `mpcOptimizedNominalTrajectory` | مسار تخطيط/عرض design-only | الخطة الأصلية (الآن) |
| `guidanceReferenceTrajectory` | مرجع يستهلكه التوجيه فعلا بعد تصدير صريح | **هذه الخطة** |
| `actualClosedLoopTrajectory` | نتيجة 6DOF/closed-loop | تشغيل GNC |

قاعدة الإغلاق:

```text
المسار لا يحمل دور guidanceReferenceTrajectory إلا بعد:
  export صريح → validation توافق المركبة/المهمة → audit row → state mutation محكومة.
لا يكفي أن يكون موجودا أو معروضا.
```

---

## 4. سؤالا القرار اللذان تحسمهما هذه الخطة

### 4.1 متى/كيف يتحول المسار الاسمي إلى مرجع توجيه؟

```text
المصدر:   guidanceReferenceTrajectory = export(gravityTurn|mpcOptimized nominal)
الشرط:    fingerprint طازج + semantic role صحيح + توافق المركبة الحالية
الفشل:    إذا كان المسار stale أو غير متوافق → يُرفض export برسالة صريحة، لا تتبّع لمسار قديم.
```

### 4.2 هل ننقل Stage 4 launch handoff إلى `nominalLaunch`؟

```text
اليوم:    Stage 4 (useSimStore) يقرأ selectedSolution.launch.{pitch,azimuth,initial_speed}
الخيار أ: إبقاء selectedSolution.launch (هجرة مؤجلة، أقل مخاطرة) — الموقف الافتراضي
الخيار ب: نقل إلى nominalLaunch الآن (أكثر اكتمالا، أعلى مخاطرة كسر)
```

القرار يُحسم في جلسة نقاش مستقلة قبل التنفيذ؛ الافتراضي الآمن هو الخيار أ مع adapter
مثبَّت باختبار fresh/stale قبل أي نقل.

---

## 5. المعمارية المطلوبة (عند التنفيذ)

### 5.1 Backend أولا (Rule #1)

```text
core_cpp: إضافة guidance law "track_nominal" إلى كتالوج قوانين التوجيه
          (reference-tracking: cross-track / along-track error → command)
py_glue:  endpoint تصدير صريح:
          POST /api/mission/export-guidance-reference
          input:  nominal trajectory hash/fingerprint + vehicle/mission context
          output: guidanceReferenceTrajectory + validation report + audit ref
          فشل صريح عند stale/incompatible.
```

### 5.2 عقد قانون التوجيه

```text
guidance_law_id = "track_nominal"
inputs:   guidanceReferenceTrajectory (sampled reference)
          current nav state (truth/estimated per GNC config)
outputs:  guidance command وفق عقد ControlCmd/guidance الحالي
behavior: reference-tracking مع حدود معلنة على الأمر، لا يتجاوز عقد التوجيه القائم.
```

### 5.3 الواجهة

```text
GncGuidanceCard.vue:  إضافة "Track Nominal" كخيار قانون في القائمة المنسدلة فقط.
                      لا تغيير في بنية segments/guards.
عرض حالة المرجع:      "reference: <nominal hash> — fresh/stale"، ومنع التتبّع لمرجع stale.
```

### 5.4 العزل والحدود

```text
لا يدخل CasADi/IPOPT ولا أي planner dependency إلى jihad_core_flight.
"track_nominal" قانون توجيه flight-eligible (يعمل على البورد) — بخلاف mpc_optimized
   الذي يبقى design-only ground planner. الاثنان منفصلان تماما في الـ IDs والكتالوج.
export صريح لا يحدث تلقائيا: لا solve/draw ولا تشغيل محاكاة يكتب guidanceReferenceTrajectory.
```

---

## 6. الجلسات التنفيذية (عند فتح الخطة)

### الجلسة G.1 — جلسة قرار قبل أي كود
- حسم 4.1 (آلية/شرط التصدير) و4.2 (هجرة nominalLaunch الآن أم لاحقا).
- تثبيت SR جديد: `SR-GNC-TRACK-NOMINAL-001` وما يلزم.
- موافقة مستخدم صريحة.

### الجلسة G.2 — عقد التصدير backend
- `POST /api/mission/export-guidance-reference` مع validation + audit + فشل صريح للـ stale.
- Meaning Contract داخل response.

### الجلسة G.3 — قانون التوجيه في الكور
- `track_nominal` reference-tracking law + اختبارات وحدة.
- ربطه بكتالوج قوانين التوجيه و`GncGuidanceCard` كخيار.

### الجلسة G.4 — التتبّع المغلق والتحقق
- تشغيل closed-loop يثبت تتبّع المسار الاسمي ضمن حدود معلنة.
- مقارنة في GNC Live Lab: nominal (مرجع) مقابل actual closed-loop (تتبّع).

### الجلسة G.5 — هجرة handoff (إن قُرّرت في G.1)
- adapter لـ `nominalLaunch` مع fresh/stale، دون كسر `selectedSolution.launch`.

### الجلسة G.6 — الإغلاق والتحقق النهائي
- حزمة الاختبارات كاملة + إثبات بقاء العزل حيث يجب (firmware payload لا يتغير إلا
  عبر مسار lock/apply الصريح).

---

## 7. الاختبارات المطلوبة (عند التنفيذ)

- المسار الاسمي لا يحمل دور `guidanceReferenceTrajectory` قبل export صريح.
- export لمسار stale أو غير متوافق يُرفض برسالة صريحة، ولا ينتج مرجعا.
- `track_nominal` يظهر كخيار قانون توجيه فقط، ضمن عقد `guidance_program` (≤16 خطوة،
  آخر خطوة immediate/manual، guards من القائمة المغلقة).
- اختيار `track_nominal` في خطوة لا يكسر بنية segments ولا الاستيجات الفيزيائية.
- closed-loop مع `track_nominal` يتتبّع المسار الاسمي ضمن حدود الخطأ المعلنة.
- `track_nominal` (flight-eligible) منفصل تماما عن `mpc_optimized` (design-only): IDs
  مختلفة، ولا يظهر `mpc_optimized` في كتالوج قوانين الطيران.
- لا solve/draw/تشغيل محاكاة يكتب `guidanceReferenceTrajectory` تلقائيا.
- firmware payload لا يتغير إلا عبر مسار lock/apply الصريح.
- إن نُقل handoff: Stage 4 يستخدم `nominalLaunch` فقط عند fresh + semantic role صحيح،
  وإلا يعود إلى `selectedSolution.launch`.

---

## 8. معايير القبول (لإغلاق هذه الخطة لاحقا)

1. الخطة الأصلية مغلقة ومختبَرة قبل بدء أي عمل هنا.
2. يوجد endpoint تصدير صريح يحوّل المسار الاسمي إلى `guidanceReferenceTrajectory` مع
   validation + audit، ويفشل صراحة للـ stale/incompatible.
3. قانون `track_nominal` موجود في الكور والكتالوج والواجهة كخيار ضمن segments.
4. التتبّع المغلق مُثبَت باختبار ضمن حدود خطأ معلنة.
5. الاستيجات الفيزيائية وبنية segments/guards لم تتغير ولم تُلغَ.
6. العزل محفوظ: لا تحوّل تلقائي من nominal إلى reference، ولا تغيّر firmware payload
   إلا عبر مسار صريح محكوم.
7. `track_nominal` (flight) و`mpc_optimized` (design-only) منفصلان في الـ IDs والكتالوجات.
8. قرار 4.2 (handoff) محسوم وموثَّق، وأي نقل لـ `nominalLaunch` مثبَّت باختبار fresh/stale.

---

## 9. الخلاصة

```text
هذه الخطة = الخطوة التالية الاختيارية بعد الخطة الأصلية.
تحوّل المسار الاسمي من "خط عرض/مقارنة" إلى "مرجع توجيه يتتبّعه قانون track_nominal".
لا تُلغي الاستيجات ولا مراحل التوجيه — تضيف قانون توجيه واحدا ضمن نفس البنية.
لا تبدأ إلا بعد إنجاز واختبار الخطة الأصلية + موافقة صريحة، لأنها تكسر العزل عمدا
وتدخل مجال DAL ≥ B.
```
