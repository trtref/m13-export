> Rule #109 — Approximation-Budget Validation Discipline (Declared Budget Must Be Measured, Not Claimed)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #109 — Approximation-Budget Validation Discipline (Declared Budget Must Be Measured, Not Claimed)

> أُسِّسَت **2026-07-13** بعد الدليل الدامغ: `APPROXIMATION_REGISTRY.yaml` ادّعى أن `exp(−h/8500)` يطابق US-Standard-1976 «within ~5% in [0, 30 km]» بينما وثيقة داخلية أخرى (`GAIN_SCHEDULING_MASTER_PLAN.md`) قالت «~30% at 20 km»، والحقيقة +[31%@20km](mailto:31%@20km)، +[95%@30km](mailto:95%@30km). البوابة `check_approximation_contract.py` مرّت لأنها — بنصّ تقرير التدقيق — «accepts the field because it only verifies the file exists». الميزانية كانت ادّعاءً لم يقسه أحد رغم وجود المصدر المرجعي في الريبو.
>

> **«كل approximation في `APPROXIMATION_REGISTRY` تحمل `declared_error_budget_pct`. حين يكون `truth_source` دالّة قابلة للاستدعاء موجودة في الريبو، الميزانية يجب أن تُقاس آلياً باختبار يعيّن الخطأ الأقصى بين التقريب والحقيقة عبر الـ regime المُعلَن ويفشل إن تجاوز الميزانية — لا تُترَك رقماً نصّياً. بوابة تفحص الوجود/الشكل فقط لا تكفي؛ الميزانية القابلة للقياس والمتروكة بلا قياس = مخالفة.»**
>

#### جوهر القاعدة

Rules #34/#72 تفرضان **إعلان** الـ regime + budget؛ Rule #109 تفرض **قياسهما** حين يكون القياس ممكناً. الميزانية ادّعاء، والادّعاءات تحتاج اختباراً (Rule #59 مطبَّقة على الميزانيات).

- **المصدر المرجعي موجود في الريبو** ⇒ اختبار إلزاميّ: يأخذ عيّنات عبر شبكة الـ regime، يقيس `|approx − truth|/truth`، يؤكّد `max ≤ declared_error_budget_pct`.
- **المصدر المرجعي غير موجود في الريبو** (مثال: رقم منشور، wind-tunnel) ⇒ الميزانية تبقى تقديراً مُعلَناً (Rule #34) لكن تُوسَم `budget_unvalidated: true` + tracker، فلا تُقرأ كأنها مقيسة.
- **التناقض ممنوع**: رقم ميزانية تناقضه وثيقة أخرى في الريبو بلا مصالحة = مخالفة فورية (كان يجب أن يفشل عند أول قياس).

#### الممنوع

- entry بـ `declared_error_budget_pct` ومصدره المرجعي في الريبو لكن لا اختبار يقيسه.
- رقم ميزانية تناقضه وثيقة داخلية أخرى بلا مصالحة (registry يقول 5% وmaster-plan يقول 30%).
- بوابة تُخضِّر approximation بوجود الحقل فقط بينما الميزانية قابلة للقياس.
- توسيم `budget_unvalidated` على تقريب مصدره المرجعي فعلاً في الريبو (تهرّب من القياس).

#### النمط الصحيح

- entry → حقل `budget_validation_test` يسمّي اختباراً يعيّن truth-vs-approx عبر الـ regime → الاختبار يؤكّد `max_error ≤ budget` → CI يشغّله.
- الاختبار يسمّي: دالّة المصدر المرجعي + شبكة الـ regime (نقاط العيّنات) + الخطأ الأقصى المقيس.
- توسيع `check_approximation_contract.py`: لو `truth_source` يحلّ إلى callable في الريبو ⇒ `budget_validation_test` إلزاميّ (نظير Rule #59 «اختبر الادّعاء»).

#### العلاقة مع القواعد الأخرى

- **#34** (fidelity contract) + **#72** (regime coverage): يُعلِنان الـ regime + budget؛ **#109**: يقيس الـ budget.
- **#59** (test-the-tester): **#109** هي #59 مطبَّقة على ميزانيات التقريب — الميزانية بوابة/ادّعاء، والبوابات تحتاج اختباراتها.
- **#38** (honesty): ميزانية كاذبة = «أخضر فوق باطل»؛ **#109** يغلقها.
- **#19** (industry baseline): يرسّخ المصدر المرجعي؛ **#109** يستخدمه كمرجع القياس.
- **#108**: يفرض المصدر الواحد؛ **#109**: حين يبقى نموذج مستقل، يجعل انحرافه **مقيساً لا مُدّعىً**.

#### Pattern Reference

- **founding anti-pattern**: `docs/system/APPROXIMATION_REGISTRY.yaml::scheduler-air-data-isa` (+ `q_normalised_three_loop_isa`) ادّعى «~5% في [0,30km]»؛ المصدر المرجعي `AtmosphereModel::get_properties` موجود في الريبو؛ لا اختبار؛ الحقيقة +[31%@20km](mailto:31%@20km). التناقض: `GAIN_SCHEDULING_MASTER_PLAN.md:329` قال ~30% — وثيقتان متعارضتان بلا مصالحة.
- **corrected pattern**: Phase 0 من `PLANS/ATMOSPHERE_CONTROL_UNIFICATION` يعيد كتابة الـ regime بالجدول الحقيقي + يضيف اختبار budget-validation يقيس exp-vs-table عبر [0, 30km].

#### F109

| Fault | الوصف | الحارس |
| --- | --- | --- |
| F109 | Unvalidated approximation budget: `declared_error_budget_pct` مصدره المرجعي في الريبو لكن لم يُقَس آلياً، فينجرف الرقم إلى الخيال (5% مُدّعى بينما الحقيقة 31%) بينما بوابة العقد تبقى خضراء على وجود الحقل. | Rule #109 + `budget_validation_test` field + `check_approximation_contract.py` truth-source-callable check + Rule #59 gate test |

#### السُؤال 109 في الـ checklist

**Approximation-Budget Validation (Rule #109)** — لكل entry في `APPROXIMATION_REGISTRY` بميزانية خطأ: هل `truth_source` قابل للاستدعاء في الريبو؟ إن نعم: هل يوجد `budget_validation_test` يقيس approx-vs-truth عبر الـ regime ويفشل عند التجاوز؟ هل الرقم يتّسق مع كل وثيقة أخرى تذكره؟ السؤال الحاسم: «هل الميزانية مقيسة ضد الحقيقة الموجودة في الريبو، أم رقم كتبه أحدهم ولم يقِسه أحد؟»

---
