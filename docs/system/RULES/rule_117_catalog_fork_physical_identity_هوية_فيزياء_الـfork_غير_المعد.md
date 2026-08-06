> Rule #117 — Catalog Fork Physical Identity (هويّة فيزياء الـfork غير المعدّل)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #117 — Catalog Fork Physical Identity (هويّة فيزياء الـfork غير المعدّل)

> أُسِّسَت **2026-07-24** بعد أن غيّر fork غير معدّل لصاروخ Qabthah1 نتيجتَي RK4 وRunge–Kutta–Gill: الخادم يملك افتراض `enable_high_mach_corrections=true`، بينما إسقاط الواجهة كان يفرض `false`؛ كما استبدلت بذرة geodetic مخصّصة للعرض الهدفَ النسبي السلطوي. ظهر الـfork كأنه نسخة، لكنه كان تحويلاً فيزيائياً صامتاً.
>

> **«الـcatalog fork هو copy-on-write. قبل أول تعديل مشغّل، يجب أن يترجم المرجع المقفل والـfork إلى `RunRequest` متطابق تماماً بلا قائمة استثناءات فيزيائية. اختلاف الاسم/الهوية/قابلية التحرير مسموح خارج طلب التشغيل فقط؛ أي اختلاف في حقل تشغيل أو مسار أو نتيجة = blocker. أول تعديل ينقل سلطة الحقل المعدّل وحده إلى `custom` ولا يغيّر بقية الحقول.»**
>
1. كل قيمة كاتلوجية تغيّر الفيزياء تُؤلَّف صراحةً؛ `aero.enable_high_mach_corrections` Boolean إلزامي في كل كاتلوج جذري، ولا يُسمح بالاسم القديم `hypersonic_corrections`.
2. default الواجهة والخادم واحد، لكن قيمة الكاتلوج الصريحة هي السلطة في المرجع والـfork؛ لا يجوز لـUI default أن ينسخ فوقها.
3. سياسات التكامل العامة ليست خصائص صاروخ كاتلوجية: يُمنع `integrator` و`integration_frame`/`integrationFrame` و`round_earth_gravity_model`/`roundEarthGravityModel` وحقلا handoff التاريخيان `launcher_handoff_policy`/`launcherHandoffPolicy` في كاتلوجات الصواريخ. الافتراضي العددي المشترك هو `rk4`؛ أُزيل Gill ومسار ذاكرة handoff الخاص به من النظام، وإطار الأرض الافتراضي `ecef`، وقانون الأرض الافتراضي داخله `firing_frame_j2`؛ اختيار قانون الأرض يملك أيضاً تحويل ارتفاع الغلاف المقترن به (`firing_frame_j2` ⇒ التحويل المستعاد، `wgs84_j2` ⇒ التحويل الجيوديسي WGS-84)، ولا يُسمح بحقل/كاتلوج يفصل الاثنين. تظهر السياسات والحالة المشتقة في الواجهة، وتبقى `rk45` و`fixed-euler` و`flat_ned` و`wgs84_j2` اختيارات تشغيل صريحة.
4. بيانات العرض المشتقة (مثل geodetic seed) لا تستبدل execution authority (مثل `targetPose` النسبي). أول تحرير حقيقي للهدف وحده يسقط سلطة pose الموروثة.
5. الـfork غير المعدّل يُجمّع عبر المسار catalog-native؛ لا تُعاد مادية geometry/mass/stages كـoverrides مكافئة لأن ذلك قد يغيّر التقريب العددي أو يصطدم بحدود authoring أضيق.
6. المقارنة على dump كامل مُكتشف ديناميكياً من `RunRequest`؛ لا allow-list للحقول ولا مقارنة حقول مختارة يدوياً. لذلك أي حقل جديد يدخل الحماية تلقائياً.
7. الواجهة تعرض اسم السياسة التقني وقيمتها ومصدرها `catalog | default | custom` بجانب control نفسه؛ الاسم الداخلي المخفي لا يُعد exposure.
8. `tools/check_catalog_fork_identity.py --check` بوابة blocking: تفحص كل الكاتلوجات الجذرية، تحظر سياسات integrator/frame/gravity/launcher-handoff الكاتلوجية، وتفحص عقود المصدر/الواجهة وكل كاتلوج مكتمل عبر reference→fork production compilers.
9. Rule #59: للبوابة اختبارات negative/positive/malformed/no-exemption/live-smoke. Rule #61: كل الكاتلوجات الجذرية 37/37 مؤلّفة، وكل الكاتلوجات المكتملة المكتشفة ديناميكياً تدخل مقارنة runtime.
10. القاعدة `structural_meta: false`: عقد تشغيل وفيزياء، وليست إعفاءً فوقياً.

#### F117

| Fault | الوصف | الحارس |
| --- | --- | --- |
| F117 | No-edit fork drift: نسخة كاتلوج قابلة للتحرير تغيّر default أو سلطة هدف أو تعيد مادية override مكافئ، فتختلف الفيزياء/النتيجة قبل أن يغيّر المشغّل شيئاً. | explicit catalog policy + forbidden catalog integration policies + shared RK4/ECEF/firing-frame-J2 system defaults + catalog-native no-edit compiler + authoritative targetPose + visible provenance + exact full-RunRequest gate بلا exemptions + all-complete-catalog discovery |

#### السُؤال 117 في الـ checklist

**Catalog Fork Physical Identity (Rule #117)** — هل ضغطت Fork ثم Run بلا أي تعديل؟ هل الـRunRequest كامل مطابق للمرجع، لا مجموعة حقول منتقاة؟ هل كل catalog policy صريحة ومرئية بمصدرها؟ هل display seed بقي للعرض ولم يأخذ سلطة التنفيذ؟ هل أول تعديل نقل الحقل المقصود وحده إلى `custom`؟ وهل كل كاتلوج مكتمل يدخل الحارس تلقائياً؟

---
