> Rule #106 — Decision-Support Affordance Co-location Discipline
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #106 — Decision-Support Affordance Co-location Discipline

> أُسِّسَت **2026-07-12** بعد جرد كامل لأدوات تصميم GNC في النظام: Design Reviewer Studio (`/design-studio`، 9 تبويبات فوق `/api/design/*`)، Guidance Dashboard (`/guidance-dashboard`)، وTuner Studio (`/gcs/:flightId/tuner`) كلّها تخدم قرارات التوجيه والتحكم، لكنّها تعيش كمسارات مستقلة. مختبر GNC الحي (`/stage/gnc/live-lab`) — سطح قرار التحكم الوحيد — لا يحوي أي زر/أيقونة/رابط إليها. بوابات Rule #10/#16/#49 خضراء لأنّ رابط TopNav أو قائمة حساب المستخدم يكفي كـ «مستهلك». المستخدم لاحظ الفجوة: الأدوات موجودة لكنها ليست حيث يُتَّخذ القرار.
>

> **«كل أداة دعم قرار تواجه المُشغّل وُجدت لإعلام أو تشكيل سطح تأليف/قرار مُعيَّن يجب أن تكون قابلة للوصول من ذلك السطح نفسه (أيقونة / زر / درج / لوحة) مع استمرارية هوية للمسودّة النشطة (vehicle / mission / GNC). رابط يتيم في TopNav أو قائمة الحساب يُرضي Rule #10/#16/#49 لكنه ليس موضعًا كافيًا. الأداة التي تخدم قرار التحكم ولا تظهر في سطح قرار التحكم = F106.»**
>

#### جوهر القاعدة

Rule #10 تسأل: هل للـ backend مستهلك؟

Rule #16 تسأل: هل خيار الـ UI يصل إلى الـ runtime؟

Rule #49 تسأل: هل الدالة المُصدَّرة لها caller؟

Rule #94 تسأل: هل السطح نفسه قابل للاستخدام؟

**Rule #106 تسأل سؤال الموضع:** هل الأداة موجودة حيث يُتَّخذ القرار الذي تخدمه؟

«وجود مستهلك في مكان ما» ≠ «وضع الأداة عند نقطة القرار». مستهلك TopNav يُغلق orphan-backend (Rule #10) ويترك orphan-decision (Rule #106).

#### التصنيف الإلزامي قبل وضع أي أداة دعم قرار

قبل إضافة أو الإبقاء على أي سطح `design_time` / what-if / margins / SysID / Bode / tuner يخدم قرار مشغّل:

1. سمِّ **سطح القرار** الذي تخدمه الأداة (مثال: GNC Live Lab، بطاقة Guidance، بطاقة Control، Stage 2.3 Launch).
2. سمِّ **فعل الوصول** من ذلك السطح (أيقونة سكة / زر بطاقة / درج / تبويب مضمَّن).
3. سمِّ **جسر السياق** الذي يمرّر المسودّة النشطة إلى الأداة (composer يملأ airframe/gains/geometry من stores — لا plant افتراضي قانوني منفصل ما لم يُعلَن صراحةً كـ reference-only).
4. إن بقي مسار مستقل (للمراجع / DER / post-flight)، فهو **ثانوي** — لا يغني عن فعل الوصول من سطح القرار.

#### الممنوع

- أداة دعم قرار GNC/guidance/control تعيش فقط تحت `/design-studio` أو `/guidance-dashboard` أو قائمة حساب المستخدم بدون affordance داخل سطح القرار.
- اعتبار رابط TopNav / hamburger / user-menu إغلاقًا لـ Rule #10 كافيًا لوضع الأداة (يكفي للوصول التقني، لا لوضع القرار).
- أداة تقرأ plant افتراضي / هندسة اشتباك محلية بينما المشغّل يعمل على مسودّة مركبة/مهمة/GNC نشطة، بلا جسر سياق وبلا label `reference-only`.
- سير عمل يشير إلى صفحة متقاعدة (مثال: «الصق في Stage 3.6») بعد أن انتقل القرار إلى سطح آخر.
- دمج شكلي يفتح المسار المستقل في تبويب جديد دون مشاركة draft identity (يفتح الأداة «بجانب» القرار دون ربطه).

#### النمط الصحيح

- الـ affordance داخل سطح القرار: أيقونة/زر في سكة مختبر GNC أو بطاقة القسم يفتح درجًا/لوحة تستضيف الأداة (نمط `GncGainSchedulePanel` يلفّ صفحة التصميم كسولًا؛ ونمط هجرة Sensitivity → `GncSensitivityCard`).
- جسر سياق: `buildCurrentRequest()` / draft stores → بارامترات الأداة (airframe، gains، range، Vc) — نفس هوية المركبة/المهمة.
- مسار مستقل مسموح للمراجع طالما السطح القراري يملك الدخول الأولي.
- CLI campaigns (`gnc_design_campaign.py` وأشباهها) تبقى أدوات بناء/كاتالوج — Rule #106 للمُشغّل-الواجهة، لا تلغي الـ CLI.

#### اختبار إلزامي

أي أداة دعم قرار جديدة أو مُعاد وضعها يجب أن تملك اختبارًا (أو عقدًا مكافئًا) يثبت:

- سطح القرار يعرض affordance ظاهرًا (testid دلالي ثابت عبر الأوضاع إن انطبق Rule #103).
- الضغط يفتح الأداة **من داخل** ذلك السطح (لا يعتمد على تنقّل TopNav فقط).
- عند فتح الأداة من سطح القرار، المدخلات الأولية مشتقّة من المسودّة النشطة (أو معلَّمة `reference-only` صراحةً).
- لا يُعتبر وجود route مستقل وحده قبولًا.

#### العلاقة مع القواعد الأخرى

- **Rule #10 / #16 / #49**: تحرس الوجود والوصول التقني؛ **#106** تحرس موضع القرار.
- **Rule #94**: تحرس قابلية استخدام السطح؛ **#106** تحرس أن أداة الدعم ليست بعيدة عن السطح الذي يحتاجها.
- **Rule #47**: تفرّق audience؛ **#106** تفرّض أن `design_time` الذي يُعلم قرار `operator` يظهر عند قرار الـ operator.
- **Rule #1 / #23**: Backend-first + shared helper — الدمج يعيد استخدام التبويبات الموجودة، لا يعيد كتابتها.
- **Rule #36 / #88 / #89**: استمرارية الهوية + قرب الإفصاح — الأداة يجب أن تعرض قيم المسودّة النشطة لا جسمًا غريبًا صامتًا.
- **Rule #15**: إصلاح الموضع في مصدر القرار (سطح القرار)، لا ترقيع برابط إضافي في القائمة.
- **Rule #58**: founding instance لفئة صامتة — كل البوابات خضراء والمشغّل لا يجد الأداة عند القرار.

#### Pattern Reference

- **founding anti-pattern**: Design Reviewer Studio + Guidance Dashboard + Tuner Studio — backends موصولة ومستهلكة، لكن GNC Live Lab (`GncFlowView.vue`) بلا أي outbound link؛ Guidance Dashboard في قائمة الحساب بجانب Sign out؛ Tuner يشير إلى Stage 3.6 المحذوف؛ تبويبات الاستوديو لا تقرأ `useVehicleStore`/`useGncStore`.
- **corrected mental model (جزئي موجود في النظام)**: هجرة Page 4.8 Sensitivity → `GncSensitivityCard` داخل المختبر مع `buildCurrentRequest`؛ `GncGainSchedulePanel` يضمّن أداة الجدولة في بطاقة التحكم؛ تلميح PN saturation داخل `GncGuidanceCard`.

#### F106

| Fault | الوصف | الحارس |
| --- | --- | --- |
| F106 | Decision-support orphan placement: أداة دعم قرار موجودة ولها مستهلك تقني (TopNav/route) لكنها غائبة عن سطح القرار الذي تخدمه، أو تعمل على سياق منفصل عن المسودّة النشطة بلا إفصاح. | Rule #106 + affordance-from-decision-surface test + context-bridge contract (draft → tool inputs) |

#### السُؤال 106 في الـ checklist

**Decision-Support Affordance Co-location (Rule #106)** — لكل أداة دعم قرار (margins / Bode / SysID / what-if guidance / tuner): هل يمكن الوصول إليها من سطح القرار الذي تخدمه (لا TopNav فقط)؟ هل المدخلات مربوطة بالمسودّة النشطة أو معلَّمة reference-only؟ هل أي مسار مستقل ثانوي فقط؟ السؤال الحاسم: «لو كان المشغّل داخل سطح القرار، هل يجد الأداة ويعمل على نفس المركبة/المهمة، أم يجب أن يعرف URL سحريًا ويعيد إدخال الأرقام؟»

---
