# خطة اتساق منظومة التحكم مع تبدّل المرحلة

**المعرّف:** `J-STAGE-CONTROL-CONFIG`

**الحالة:** خطة تنفيذ معتمدة النطاق — التنفيذ لم يبدأ

**التاريخ:** 2026-07-15

**النطاق:** Stage aero contract + Simulator + ClosedLoopRunner + GNC factories + aero fidelity/parity + envelope reporting + gain artifacts + flight image/board parity

**السبب الجذري:** تبدّل نموذج النبات عند الانفصال لا يبدّل عقد التحكم الفيزيائي المرتبط به كوحدة ذرّية، كما أن عقد بيانات الإيروديناميك الحالي لا يحفظ دائماً دلالة المعاملات وأبعاد الجداول والغلاف والقنوات الفيزيائية عبر مساري Python وC++.

---

## 0. النتيجة المطلوبة

بعد أي انفصال يغيّر `active_stage_index`، يجب أن تنتقل المنظومة قبل أول أمر تحكم للمرحلة الجديدة إلى **حزمة تهيئة واحدة متطابقة الهوية** تشمل:

- النموذج الإيروديناميكي للمرحلة.
- نموذج المشغلات وحدودها وحالتها الابتدائية.
- نموذج فعالية أسطح التحكم وهندسة الزعانف.
- موزّع التحكم `allocator`.
- المتحكم وجدول مكاسبه.
- الهوية والمصدر والـ hashes التي تثبت أن هذه المكونات بُنيت للمرحلة نفسها.

وتشمل النتيجة أيضاً عقد `StageAeroContract` يمنع فقد الأبعاد أو خلط المحاور أو إسقاط القنوات عند عبور البيانات من الكتالوج إلى Python ثم C++، ويجعل تقارير الغلاف تراكمية وقابلة للتفسير لكل مرحلة ولكل جدول.

معيار الإغلاق الصارم:

> لا يجوز تنفيذ `Simulator::step()` للمرحلة الجديدة إذا كان أي مكوّن من مكونات التحكم ما يزال تابعاً للمرحلة السابقة، أو مجهول الهوية، أو غير مطابق للـ configuration hash النشط.

التبديل المطلوب ليس تبديل مؤشر `aero_` فقط، وليس تعديل معاملات `FinAllocator` في مكانها. المطلوب **تبديل عقد تشغيل كامل transactionally** عند حدّ واضح ومختبَر.

---

## 1. الحقائق المثبتة في التنفيذ الحالي

### 1.1 النبات الإيروديناميكي يتبدّل فعلاً

عند نجاح الانفصال، يغيّر `Simulator` المرحلة النشطة ثم يعيّن نموذج الإيروديناميك الجديد في:

- [`core_cpp/src/sim/simulator.cpp`](../../core_cpp/src/sim/simulator.cpp)

المسار الحالي يجعل النبات بعد الانفصال يستخدم جدول المرحلة الجديدة.

### 1.2 حلقة التحكم تملك موزّعاً واحداً ثابتاً

`ClosedLoopRunner` يحتفظ بمتحكم واحد وموزّع واحد طوال التشغيل في:

- [`core_cpp/include/jihad/sim/closed_loop_runner.hpp`](../../core_cpp/include/jihad/sim/closed_loop_runner.hpp)
- [`core_cpp/src/sim/closed_loop_runner.cpp`](../../core_cpp/src/sim/closed_loop_runner.cpp)

ويستدعي الموزّع نفسه في كل دورة، بصرف النظر عن `active_stage_index`.

### 1.3 Python يبني الموزّع من المصدر العام لا من المرحلة النشطة

مسار الخادم يبني `FinAeroMatch` واحداً من `aero_source` العام، ثم يبني سلسلة تحكم واحدة:

- [`py_glue/m13_py/server/app.py`](../../py_glue/m13_py/server/app.py)
- [`py_glue/m13_py/server/gnc_factories.py`](../../py_glue/m13_py/server/gnc_factories.py)

وفي بناء إيروديناميك المراحل، تُهمَل نتيجة تقرير كل مرحلة بصيغة مكافئة لـ:

```python
stage_aero, _ = _make_aero(...)
```

داخل:

- [`py_glue/m13_py/server/presets.py`](../../py_glue/m13_py/server/presets.py)

وبذلك لا تصل هوية فعالية التحكم الخاصة بكل مرحلة إلى مصنع الموزّع.

### 1.4 معاملات الموزّع مرتبطة مباشرة بفيزياء المرحلة

`FinAllocatorParams` يتضمن، من بين أشياء أخرى:

- `S_ref` و`D_ref`.
- موضع الزعانف وتخطيطها.
- مشتقات `Cm_delta` و`Cn_delta` و`Cl_delta`.
- الحدود والـ trim والـ scale.

العزم المنفذ يعتمد على حاصل من نمط:

\[
q\,S_{ref}\,D_{ref}\,C_{m_\delta}\,\delta
\]

إذن إبقاء `S` و`D` أو إشارة الميل من المرحلة القديمة ليس خطأ tuning صغيراً؛ بل يغيّر مقدار واتجاه فعل التحكم.

### 1.5 مثال Gehad2 يكشف حجم الخطر

تقريباً:

\[
(S D)_{full}=0.2827433388\times0.6=0.1696460033
\]

\[
(S D)_{warhead}=0.007854\times0.1=0.0007854
\]

ومن ثم:

\[
\frac{(S D)_{full}}{(S D)_{warhead}}\approx216
\]

إذا استمر الموزّع في قلب نموذج المرحلة الكاملة بينما النبات يستخدم الرأس، فقد لا يتحقق من العزم المطلوب إلا نحو:

\[
\frac{1}{216}\approx0.46\%
\]

عند افتراض تساوي باقي المشتقات. وإذا تغيّرت إشارة مشتقة التحكم، فقد يتحول الخطأ من ضعف authority إلى **تغذية راجعة موجبة**.

### 1.6 حدّ الزمن الحالي مهم

الانفصال يحدث داخل `sim_.step(fin_cmd)` بعد أن يكون أمر الدورة الحالية حُسب للنبات القديم. هذا الأمر صحيح: الأمر القديم يُطبّق على التكوين القديم. الخلل يبدأ في **الدورة التالية** إذا لم يكتشف `ClosedLoopRunner` تغيّر المرحلة قبل حساب التحكم الجديد.

إذن حدّ التبديل الصحيح هو:

```text
نهاية step N: نجاح الانفصال + تبديل plant + زيادة epoch
بداية step N+1: اكتشاف epoch + تفعيل حزمة المرحلة الجديدة
قبل control/allocation في step N+1: تفريغ الأوامر القديمة وإجبار refresh
ثم فقط: sim.step() التالي
```

### 1.7 المشغل نفسه غير مرحلي حالياً

`Simulator` يملك `actuator_` واحداً، ومسار Python يبني مشغلاً واحداً عاماً. لكن ملفات مراحل Gehad2 تصف عتاداً مختلفاً، مثل hydraulic مقابل brushless وحدود rate مختلفة. لذلك تبديل الموزّع وحده يترك النبات actuator model قديماً.

### 1.8 توجد مشكلة بيانات مستقلة يجب عدم إخفائها

في بيانات Gehad2 الحالية، أحجام جداول deflection لا تطابق الشبكات المتوقعة تقريباً:

- booster: 91 قيمة لشبكة متوقعة `10 × 10`.
- warhead: 102 قيمة لشبكة متوقعة `12 × 10`.

والـ resolver يلتقط `ValueError` ويعيد نتيجة فارغة، ما قد يحوّل الزعانف إلى inert بصمت. لذلك:

- العيب البنيوي في تبديل المرحلة قائم ومستقل.
- بيانات Gehad2 قد تمنع حالياً ظهور حالة “ميل قديم صالح” لأنها تسقط قبل ذلك.
- يجب إصلاح fail-loud وصحة الجداول أولاً كي يكون اختبار التكامل صادقاً.

### 1.9 التغطية الاختبارية الحالية ناقصة

الاختبار:

- [`py_glue/tests/test_run_endpoint_perstage_aero_swap.py`](../../py_glue/tests/test_run_endpoint_perstage_aero_swap.py)

يثبت تبديل الإيروديناميك وهندسة المرجع، لكنه لا يثبت التبديل الذري للمتحكم والموزّع والمكاسب والمشغل، ولا يحرس بقايا ZOH عند دورات multi-rate.

### 1.10 مسح جداول الزعانف: 3 تعريفات من 56 تفشل وتتحول إلى authority صفرية

وفق مسح التدقيق المرفق:

- 56 تعريفاً لجدول زعانف في الكتالوج.
- 53 تعريفاً تُقرأ.
- 3 تعريفات تفشل: Gehad2 في المستوى العام والـbooster والـwarhead.

المسار الحالي في:

- [`py_glue/m13_py/server/presets.py`](../../py_glue/m13_py/server/presets.py)

يلتقط خطأ resolver ويعيد نتيجة فارغة، فتتحول النتيجة عملياً إلى:

```text
fin_control_live = false
CN_delta = 0
CM_delta = 0
```

والاختبار:

- [`py_glue/tests/test_fin_control_authority_warning.py`](../../py_glue/tests/test_fin_control_authority_warning.py)

يقبل HTTP 200 مع warning. هذا سلوك غير كافٍ في closed-loop guided run: غياب control authority ليس degradation تجميلياً، بل precondition مفقود يجب أن يمنع التشغيل المغلق. ويبقى ballistic run مسموحاً فقط إذا اختاره المستخدم صراحة ولم يدّع النظام أنه guided.

كذلك لا يكفي فحص `slope == 0.0`: جدول `ZO_n/warhead` يمكن أن يمر live مع slopes في رتبة `10^-17`. المطلوب حد authority فيزيائي مشتق من:

\[
M_{available}=q\,S\,D\,|C_{m_\delta}|\,\delta_{available}
\]

ومقارنته بحد أدنى مرتبط بطلب المتحكم وenvelope التشغيل، لا مقارنة floating-point بالصفر.

### 1.11 انهيار جداول الزعانف ثلاثية الأبعاد في مسار Python

مصنع C++ يحافظ على:

\[
C_{N\delta},C_{M\delta}=f(M,\alpha,\delta)
\]

في:

- [`core_cpp/include/jihad/fleet/rocket_simulator_factory.hpp`](../../core_cpp/include/jihad/fleet/rocket_simulator_factory.hpp)

أما المسار التشغيلي في Python فيأخذ المتوسط عبر قيم `alpha`، فيحوّل الجدول إلى اعتماد ثنائي الأبعاد ويمحو جزءاً من ديناميكا الزعانف. القياسات الواردة من التدقيق:

| النموذج | الخلايا المعتمدة على alpha | أكبر خطأ `CN_delta` | أكبر خطأ `CM_delta` |
|---|---:|---:|---:|
| Gehad3 warhead | 66 من 77 | 1.170 | 1.293 |
| ph2_n warhead | — | 1.283 | 1.585 |

هذا يعني أن Python وC++ يستطيعان بناء نباتين مختلفين للمركبة والملف نفسيهما. يجب منع alpha-mean collapse وإصدار representation واحدة تُستهلك على المسارين.

### 1.12 الصفوف السالبة لـ alpha: بند عدم ارتداد إلزامي

الحادثة الأصلية كانت: قبول signed-alpha tables ثم query بـ`abs(alpha)` مع إعادة إشارة خارج الجدول، ما جعل الصفوف السالبة ميتة. المسح وجد 17 جدولاً صحيحاً يحمل صفوف alpha سالبة. المثال المؤسس:

```text
rocket_canard_single_ba_s, Mach 0.8, ±20°
CM(-20°) في الملف = -19.69147
CM(+20°) في الملف = -19.69147
المسار القديم أعاد السالب ≈ +19.69147
الخطأ = 39.38294
```

هذا البند **عولج سابقاً على مستوى الاستهلاك وقاعدة Rule #111**، لذلك لا يُعاد تنفيذه كإصلاح جديد داخل هذه الخطة. لكنه يدخل كـ regression gate ملزم لكل refactor جديد للجداول:

- `direct_signed`: استهلاك الصف السالب نفسه.
- `magnitude_even/odd`: لا يُسمح به إلا مع symmetry contract واختبار equivalence.
- أي `abs/clamp/fold` جديد على محور مقبول يفشل gate إن لم يكن العقد صريحاً.

### 1.13 خلط `Cd` و`CA` يمحو هوية المحاور

الـloader يقبل `Cd` و`CA` كمرادفين ويخزنهما في مصفوفة `ca`، بينما معظم decks الممسوحة، 60 من 62، تعلن `Cd`. ثم يستخدم runtime القيمة كقوة محورية body-axis في:

- [`core_cpp/src/dynamics/aerodynamics.cpp`](../../core_cpp/src/dynamics/aerodynamics.cpp)

عند `alpha != 0`:

- `CD` معامل سحب في wind axes.
- `CA` معامل محوري في body axes.

لا يجوز alias بينهما. يجب أن يحمل artifact `coefficient_kind` و`coefficient_frame` وأن ينفذ التحويل المحدد مع sign convention موثق ومختبر.

### 1.14 سلوك low-Mach الحالي ينتج تناسباً من رتبة V⁴

عندما يكون Mach دون أدنى نقطة، يضرب التنفيذ المعامل تقريباً في:

\[
(M/M_{min})^2
\]

وبما أن `q ∝ V²` تصبح القوة `F ∝ V⁴`. نتائج المجس الواردة:

| السرعة m/s | القوة N |
|---:|---:|
| 10 | 0.144 |
| 20 | 2.307 |
| 40 | 36.909 |
| 80 | 590.542 |

كل مضاعفة للسرعة تعطي تقريباً `16×`، ما يضعف السحب في الإطلاق والسقوط والمرحلة السابقة لدخول deck. لا تُستبدل الصيغة بحدس آخر؛ المطلوب اختيار policy فيزيائية موثقة: امتداد معامل، نموذج subsonic منفصل، أو رفض خارج envelope، مع continuity وdimensional/metamorphic tests.

### 1.15 حواجز NaN/Inf وحالة fallback غير مكتملة

الحارس الحالي لا يغطي بالكامل:

- السرعة الزاوية.
- أوامر الزعانف.
- CG.
- شرط إيجابية الضغط والكثافة وسرعة الصوت.
- quaternion صفري رغم أنه finite.

النتائج المرصودة تشمل NaN/Inf في العزوم، واختزال NaN في control أحياناً إلى صفر بلا رفض، ورمي `DegenerateQuaternionError` بعد مرور الحارس. كما أن fallback الموصوف بأنه `drag-only` يعيّن `CA=0.3` ثم يعود قبل حساب القوة، فتكون القوة الفعلية صفراً.

المطلوب:

- validation كامل قبل interpolation والحساب.
- quaternion norm envelope قبل normalization.
- لا “safe drag” اسمي؛ إما حساب قوة drag صحيحة ومختبرة أو fault/neutral policy معلنة.
- توصيل `AeroState.rejected_inputs` إلى تقرير التشغيل والـtelemetry.

### 1.16 interpolator يسمح ببيانات non-finite وبغلاف مشترك فارغ

التحقق في:

- [`core_cpp/include/jihad/dynamics/aero_interp.hpp`](../../core_cpp/include/jihad/dynamics/aero_interp.hpp)

يفحص الأحجام والترتيب وعدد القيم، لكنه يجب أن يرفض أيضاً:

- NaN/Inf في كل محور وقيمة.
- duplicate axis coordinates/duplicate `(mach, alpha, delta)` keys.
- تقاطعاً فارغاً بين المجالات المطلوبة للـCA/CN/CM والقنوات المقترنة.

المثال الوارد: CA على Mach 5–6 وCN/CM على 0.1–1 يعطي `mach_min=5` و`mach_max=1` ومع ذلك يُبنى النموذج. هذا contract مستحيل ويجب رفضه في البناء، لا تركه للـhot path.

### 1.17 عداد تجاوز الغلاف لا يمثل الغلاف الحقيقي

العداد الحالي يركز على `mach_raw > mach_max` في حالة HMA disabled، ولا يحصي بصورة كاملة:

- alpha خارج الجدول.
- Reynolds خارج الجدول.
- deflection خارج الجدول.
- Mach تحت الحد الأدنى.
- clamping في damping/control/roll.
- clamping لـCN/CM مع HMA مفعلة، بينما HMA يصحح CA فقط.

لذلك وصف API في:

- [`py_glue/m13_py/server/schemas.py`](../../py_glue/m13_py/server/schemas.py)

بأن الصفر يعني بقاء التشغيل داخل الغلاف بلا فقد دقة غير صحيح. المطلوب event/count structure لكل stage/table/axis/policy، لا scalar مضلل.

### 1.18 عدادات وتقرير المرحلة السابقة تضيع بعد الفصل

بعد تبديل `aero_` يعيد accessor في:

- [`core_cpp/src/sim/simulator.cpp`](../../core_cpp/src/sim/simulator.cpp)

عداد النموذج الحالي فقط، فيختفي تجاوز حدث في booster بعد الانتقال إلى warhead. كما أن `AeroReport` في:

- [`py_glue/m13_py/server/app.py`](../../py_glue/m13_py/server/app.py)

يُبنى من `aero_source` العام ولا يحمل لكل مرحلة source/envelope/fallback/damping/hinge/CA3D provenance. يجب أن يكون التقرير cumulative مع تفاصيل per-stage/per-table وأن تبقى counters المرحلة المنفصلة محفوظة بعد التخلص منها فيزيائياً.

### 1.19 توصية HMA الكتالوجية تُلغى عند غياب override في الواجهة

بعض النماذج، مثل `x43`، تعلن `hypersonic_corrections: true`، لكن مساري الواجهة:

- [`web/src/composers/buildSharedRunContext.ts`](../../web/src/composers/buildSharedRunContext.ts)
- [`web/src/stores/useSimStore.ts`](../../web/src/stores/useSimStore.ts)

يرسلان `false` عند غياب قيمة UI صريحة. المطلوب tri-state semantics:

```text
unset → catalog default
true  → explicit enable
false → explicit disable
```

مع provenance في الطلب والنتيجة يوضح هل القيمة catalog-derived أم operator override.

### 1.20 قنوات فيزيائية مفقودة أو جزئية

يضم برنامج الإصلاح القنوات التالية، وكل واحدة لها اختبار مستقل:

1. **السحب على السكة:** نموذج [`core_cpp/src/sim/launchers/rail_launcher.cpp`](../../core_cpp/src/sim/launchers/rail_launcher.cpp) يحسب الدفع والجاذبية والاحتكاك دون القوة الإيروديناميكية. المطلوب إدخال aero force المتسقة مع قيد السكة من دون double-count بعد التحرر.
2. **Fin drag parity:** مسار [`py_glue/m13_py/server/presets.py`](../../py_glue/m13_py/server/presets.py) يعطل `compute_fin_drag` رغم وجود ملفات fin-drag، بينما مصنع C++ يفعله عند وجودها. يجب أن تأتي السياسة من artifact واحد.
3. **عدد قنوات fin drag:** الحلقة ثابتة على أربع قنوات في [`core_cpp/src/dynamics/aerodynamics.cpp`](../../core_cpp/src/dynamics/aerodynamics.cpp). يجب أن تستخدم fin count/layout المعلن وتدعم 3/4/6/8 أو ترفض غير المدعوم.
4. **CG الجانبي:** mass model يحتفظ بإزاحات CG الجانبية في العطالة، لكن الإيروديناميك لا يضيف عزم `r × F` الناتج عنها. المطلوب تعريف frame/reference واضح وإضافة النقل مرة واحدة فقط.
5. **`Cl_d` و`CH_d`:** تُقرأ للتقرير ولا تصل إنتاجياً إلى `cll_delta_2d/ch_delta_2d`، فتبقى قنوات roll/hinge cross-coupling خاملة. يجب إثبات consumer reach عددياً.
6. **Wing per stage:** النموذج العام يمرر `_wing_geom` بينما نموذج المرحلة لا يستلم wing. يجب أن يكون wing جزءاً من `StageAeroContract`.
7. **Damping units:** يجب التصريح هل المشتقات per-rad أم per-deg وتحويلها مرة واحدة عند boundary.

### 1.21 فجوات مصدر الحقيقة في deck contract

لا يكتمل `StageAeroContract` من دون الحقول التالية:

- هل المعامل الطولي `CD` أم `CA`.
- frame لكل coefficient: body/wind وغيرها.
- `reference_area_m2` ومصدرها.
- `moment_reference_length_m` ودلالته.
- `moment_reference_point` وإطارها.
- damping/control derivative units.
- symmetry contracts لمحوري alpha وdelta.
- stage id/index/configuration hash.
- fin count/layout/location وwing geometry.
- policies خارج الغلاف لكل محور وجدول.

كما يجب:

- احترام `ref_area_m2` المؤلف في YAML وعدم إعادة حسابه دائماً من القطر.
- رفض duplicate keys بدلاً من overwrite صامت عبر `points[(mach, alpha)] = ...`.
- حفظ provenance للملف والصف/العمود والتحويلات المطبقة.

### 1.22 لماذا لم تكشف الاختبارات الحالية هذه الفئة

الاختبار المرحلي الحالي يفحص اختلاف object identity، لا invariants الفيزيائية. واختبارات authority الحالية تقبل “لا crash + warning” حتى عند تحول مركبة موجهة إلى ballistic. كذلك تسمح قوائم استثناء للجداول الناقصة من دون فحص أن الاستثناء لا يدخل closed-loop production.

التغطية الجديدة يجب أن تفحص:

- `S,D,L,x_ref` وframe/units بعد الفصل.
- نسب القوى والعزوم واتجاهاتها، لا مجرد finiteness.
- parity بين Python وC++ عند نقاط داخلية وحدود الغلاف.
- provenance والعدادات المرحلية.
- authority الأدنى المطلوب للـclosed loop.
- perturbation لكل dimension/channel/partition مع non-interference.

### 1.23 وضع `AERO.CPP` القديم

الملف القديم مرجع مقارنة تاريخي، وليس مصدراً صالحاً للنسخ، بسبب globals، stages hardcoded، غياب حواجز NaN/Inf، مساحة مرجعية خاطئة بعد الفصل من نمط `Aref = D_body = 0.1`، `fclose` مزدوج، hinge-alpha مضروب في صفر، وflags خفية تجعل مصدر المعامل صعب التتبع.

يُستخدم فقط لاستخراج **عقود سلوكية مرشحة** ثم إثباتها مستقلاً، مثل:

- الفصل المرحلي الصريح.
- جداول ممتدة حتى Mach 15.
- drag على السكة.
- عزم CG الجانبي.
- فصل قنوات fin-drag/hinge/bending.

أي سلوك من الملف القديم لا يدخل النظام الجديد قبل اشتقاقه الفيزيائي واختباره مقابل مصدر مستقل.

---

## 2. تصنيف العيب والسبب الجذري

برنامج العيوب يجمع الأصناف الآتية:

1. **Configuration-coherence bug:** مكونات الدورة الواحدة لا تنتمي إلى configuration واحد.
2. **Lifecycle/state-transition bug:** حدث الانفصال يغيّر جزءاً من الحالة ولا يبلّغ كل المستهلكين.
3. **Cross-subsystem identity bug:** plant/controller/allocator/actuator لا تحمل رابط هوية قابلاً للتحقق.
4. **Multi-rate stale-command bug:** buffer قد يحتفظ بأمر المرحلة القديمة إذا وقع الانفصال في tick لا يعمل فيه controller أو allocator.
5. **Silent data-degradation bug:** خطأ جدول فعالية التحكم يتحول إلى fallback فارغ بدلاً من رفض التشغيل.
6. **Dimensionality-loss bug:** جدول `f(M,alpha,delta)` يتحول إلى تمثيل أقل أبعاداً أثناء العبور بين اللغات.
7. **Semantic aliasing bug:** معاملات مختلفة في المحاور، مثل `CD` و`CA`، تُعامل كاسمين للقيمة نفسها.
8. **Envelope-accounting bug:** clamping/extrapolation يحدث من دون عدّ أو provenance شامل.
9. **Cross-language plant-parity bug:** المصنعان يبنيان فيزياء مختلفة من artifact واحد.
10. **Physical-channel reachability bug:** بيانات تُقرأ وتظهر في التقرير لكن لا تصل إلى القوة/العزم.
11. **Invalid-domain construction bug:** interpolator/model يُبنى ببيانات non-finite أو تقاطع مجال فارغ.
12. **Operator-default precedence bug:** UI يحول غياب override إلى `false` فيلغي catalog truth.

السبب الجذري ليس “نسيان if بعد الانفصال”. السبب هو أن النظام لا يملك مفهوماً أولياً يعبّر عن:

> **Stage Flight-Control Configuration**: كل الحقائق الفيزيائية والتنفيذية التي يجب أن تتغير معاً عندما تتغير المرحلة.

ويلازمه عقد ثانٍ داخل الحزمة:

> **Stage Aero Contract**: الدلالة والأبعاد والمحاور والمراجع والوحدات والغلاف والقنوات التي تجعل deck واحداً ينتج النبات نفسه عند كل مستهلك مشروع.

---

## 3. ما لا يُعد إصلاحاً كاملاً

ترفض الخطة الحلول الآتية بوصفها ترقيعات:

- إضافة `allocator_ = allocators_[stage]` بجانب `aero_` فقط.
- تغيير `S_ref` و`D_ref` دون تبديل المشتقات والهندسة.
- إعادة استخدام متحكم المرحلة الأولى مع مكاسبها لأن Mach والارتفاع متشابهان.
- إبقاء actuator واحد لأن مخارج الموزّع “زوايا فقط”.
- السماح fallback إلى آخر profile صالح عند فقد profile المرحلة الجديدة.
- إبقاء direct-fin bypass غير مرحلي.
- إصلاح CSV وحده ثم اعتبار مشكلة التبديل منتهية.
- بناء schedule مرحلي في المحاكاة من دون إدخاله في flight image والـ board dispatcher.
- تحويل جدول ثلاثي الأبعاد إلى متوسط ثنائي الأبعاد لتسهيل factory binding.
- قبول closed-loop guided run لأن HTTP 200 يحمل warning عن fins خاملة.
- استعمال threshold شكلي مثل `slope != 0.0` بدلاً من authority budget فيزيائي.
- تسمية `CD` باسم `CA` من دون frame conversion.
- إصلاح عداد Mach وحده مع إبقاء alpha/deflection/damping clamps غير مرئية.
- نسخ حساب من `AERO.CPP` القديم دون اشتقاق واختبار مستقل.

---

## 4. القرارات المعمارية الملزمة

### D1 — حزمة تهيئة غير قابلة للتغيير لكل مرحلة

يُعرّف عقد باسم مبدئي:

```cpp
struct StageFlightControlProfile final {
    StageId stage_id;
    std::uint32_t stage_index;
    std::uint64_t configuration_epoch_seed;
    ArtifactHash configuration_hash;

    AeroArtifactIdentity aero_identity;
    ActuatorArtifactIdentity actuator_identity;
    AllocatorArtifactIdentity allocator_identity;
    GainArtifactIdentity gain_identity;

    ReferenceGeometry reference_geometry;
    FinGeometry fin_geometry;

    AutopilotBackend* autopilot;
    ControlAllocatorBackend* allocator;
};
```

الاسم النهائي يمكن أن يتغير، لكن العقد يجب أن يكون:

- immutable بعد اكتمال البناء.
- مملوكاً في bank ثابت مُسبق البناء.
- مفهرساً بـ `stage_index` ومتحققاً أيضاً بـ `stage_id` و`configuration_hash`.
- بلا heap allocation في hot path.

### D2 — بنك مكونات، لا mutation ساخنة

يُبنى قبل التشغيل:

```text
stage_profiles[0] → controller₀ + allocator₀ + actuator₀ + identities₀
stage_profiles[1] → controller₁ + allocator₁ + actuator₁ + identities₁
...
```

هذا يسمح باختلاف نوع المتحكم أو الموزّع بين المراحل، ويمنع حالة نصف المعاملات القديمة ونصفها الجديدة.

### D3 — Epoch واحد يعلن اكتمال انتقال النبات

يضيف `SimulatorSnapshot` على الأقل:

```cpp
StageId active_stage_id;
std::uint32_t active_stage_index;
std::uint64_t configuration_epoch;
ArtifactHash active_configuration_hash;
```

لا تُزاد `configuration_epoch` إلا بعد نجاح تبديل كل مكونات النبات المرحلية داخل `Simulator`، وتشمل في هذه الخطة `aero` و`actuator`.

### D4 — تفعيل ذري في بداية دورة runner التالية

في بداية `ClosedLoopRunner::step()`:

1. قراءة snapshot واحد متسق.
2. مقارنة epoch بالـ epoch المطبّق محلياً.
3. إيجاد profile مطابق بالـ index/id/hash.
4. رفض الانتقال عند أي mismatch.
5. تعيين `active_profile_` مرة واحدة.
6. تطبيق transition hook للمتحكم.
7. تصفير/إبطال buffers التي قد تحمل أوامر قديمة.
8. إجبار control + allocation refresh في tick الانتقال.

يمنع استدعاء `sim_.step()` التالي قبل نجاح الخطوات السابقة.

### D5 — سياسة واضحة لحالة المتحكم عند الانفصال

تُضاف واجهة من نمط:

```cpp
virtual TransitionResult on_stage_activate(
    const StageTransitionContext& context) noexcept = 0;
```

السياسة الافتراضية الآمنة:

- متحكم مستقل مسبق التهيئة لكل مرحلة.
- reset لحالات integrator/filter الخاصة بالمرحلة الجديدة إلى قيم معلنة.
- لا نقل أعمى لـ integrator من مرحلة إلى أخرى.
- يمكن تنفيذ bumpless transfer فقط إذا كان backend يعلن دعمه وله اختبارات وحدود.
- navigation state يستمر ما لم يعلن navigation backend خلاف ذلك.

### D6 — لا تُترك أوامر ZOH قديمة عبر الانتقال

عند تغير epoch:

- `ctrl_buf_` و`act_buf_` يصبحان invalid فوراً.
- `guid_buf_` يعاد تقييمه أو يُثبت أن دلالته لا تعتمد على المرحلة؛ الخيار المبدئي الآمن هو refresh.
- تُجبر مهام guidance/control/allocation على العمل حتى لو لم يحن tick المعتاد.
- الخرج بين اكتشاف mismatch والفشل النهائي neutral ومصحوب fault صريح، لا آخر أمر صالح.

### D7 — مكاسب مرتبطة بهوية المرحلة لا بـ Mach/altitude فقط

يفضل الحفاظ على scheduler ثنائي الأبعاد داخل كل profile:

```text
profile(stage A).gain_schedule(Mach, altitude)
profile(stage B).gain_schedule(Mach, altitude)
```

بدلاً من إدخال stage كرقم ثالث في كل scheduler. artifact كل مرحلة يحمل:

- `applies_to_stage_id`.
- `configuration_hash`.
- hash للإيروديناميك والكتلة والعطالة والمشغل المستخدمة في synthesis.
- algorithm/version/build provenance.

لا inheritance صامتاً لجدول المرحلة الأولى. السماح بالمشاركة يتطلب declaration صريحاً واختبار equivalence.

### D8 — فعالية التحكم مشتقة من المصدر الإيروديناميكي نفسه

`FinAeroMatch` الحالي أضيق من العقد الفيزيائي اللازم. يُستبدل أو يوسّع إلى `ControlEffectivenessModel` يحتوي:

- fin count/layout/location.
- sign convention والمحاور والوحدات.
- `S_ref` و`D_ref` وهوية نقطة المرجع.
- مشتقات/جدول فعالية محلي عبر مجال التشغيل.
- validity envelope وapproximation level.

مرحلة أولى من التنفيذ قد تستخدم slopes ممثلة، لكن يجب وسمها approximation وقياس خطئها. الإغلاق الكامل يستخدم Jacobian محلياً من artifact نفسه، بحساب bounded ثابت الكلفة ومناسب للـ real-time.

### D9 — لا oracle leak من plant إلى flight controller

أي query لفعالية التحكم يجب أن يعتمد فقط على إشارات متاحة في الطيران أو مقدّرة من navigation/air-data. لا يجوز قراءة “الحقيقة الداخلية” للمحاكي مباشرة. كل approximation بسبب غياب alpha أو beta يجب أن يكون معلناً ومقاساً.

### D10 — direct-fin command لا يتجاوز العقد المرحلي

المسار الذي يخرج زوايا زعانف مباشرة يجب أن يكون أحد خيارين:

- يُحوّل إلى طلب moment/virtual-control ثم يمر عبر allocator النشط؛ وهذا هو الخيار المفضل.
- أو يُعرّف كـ stage-aware physical command يحمل `stage_id/configuration_hash` ويُرفض عند mismatch.

في multi-stage flight لا يُسمح بمتجه زعانف خام مجهول التكوين.

### D11 — Fail-loud قبل الخطوة الفيزيائية التالية

الحالات التالية تمنع استمرار الحلقة:

- profile مفقود أو null.
- index موجود لكن stage id مختلف.
- hash مختلف.
- جدول فعالية تحكم غير مستطيل أو غير قابل للبناء.
- gain artifact تابع لمرحلة/تكوين آخر.
- fin layout غير متوافق مع actuator/output dimension.

الفشل ينتج fault structured، وneutral command، ولا يعيد استخدام profile قديم.

### D12 — توافق المرحلة الواحدة عبر profile ضمني واحد

المركبات القديمة أحادية المرحلة تُرفع أثناء البناء إلى bank حجمه واحد. لا يبقى مساران hot-path منفصلان “legacy” و“staged”. بذلك يختبر المسار الواحد دائماً.

### D13 — `StageAeroContract` هو SSOT للـdeck والمرحلة

يندرج داخل كل profile عقد immutable يشمل الجداول الأصلية بكل أبعادها، coefficient kinds/frames، المرجع الهندسي، نقطة العزم، الوحدات، symmetry، wing، fin geometry، وسياسات الغلاف. لا يعيد أي factory استنتاج هذه الحقائق من أسماء الأعمدة أو قطر الجسم إذا كانت مؤلفة صراحة.

### D14 — Representation واحدة بلا alpha-mean collapse

يُحفظ جدول فعالية الزعانف `f(M,alpha,delta)` إلى C++ وPython/pybind من canonical bytes واحدة. أي projection لأغراض design-time يحمل اسماً مختلفاً وapproximation contract، ولا يجوز استخدامه كنبات runtime.

### D15 — Closed-loop authority preflight gate

قبل تشغيل guided closed loop، يحسب preflight authority envelope من model المرحلة والمشغل والمكاسب/طلبات المتحكم. `missing`, `malformed`, `non-finite`, `near-zero`, أو `insufficient` كلها حالات رفض typed. warning فقط مسموح لتحليل ballistic صريح أو design preview موسوم degraded وغير قابل للتوقيع كتشغيل موجه.

### D16 — Coefficient frame صريح والتحويل عند boundary واحد

لا alias بين `CD` و`CA`. يُخزن النوع والمحور ويُحوّل مرة واحدة في helper مشترك مع convention مختبر. القوة النهائية تُركب في body frame بعد تحويل wind/body coefficients وفق alpha/beta، ولا يكرر أي consumer التحويل.

### D17 — Envelope ledger تراكمي ومتعدد الأبعاد

يستبدل العداد scalar بـledger ثابت الحجم يسجل لكل `stage × table × axis`:

- underflow/overflow.
- clamp/extrapolation/reject/HMA policy.
- أول وآخر زمن وأقصى مقدار تجاوز.
- عدد العينات المتأثرة.

ينقل ledger المرحلة عند الفصل إلى cumulative report ولا يُفقد بتبديل pointer.

### D18 — لا fallback اسمي أو صامت في الفيزياء

كل recovery له دلالة حسابية واختبار force/moment. `drag-only` يجب أن ينتج drag فعلياً، وإلا يسمى reject/neutral لا drag. أخطاء parse/interpolation لا تعود بقيم صفرية تبدو كبيانات صحيحة.

### D19 — كل قناة معلنة لها consumer-reach test

`fin_drag`, `Cl_d`, `CH_d`, wing، lateral-CG moment، rail aero force، damping units: وجودها في artifact أو report يتطلب perturbation test يصل إلى القوة/العزم/launcher outcome الصحيح مع isolation عن القنوات غير المعنية.

### D20 — Catalog defaults تستخدم tri-state precedence

كل خيار فيزيائي قابل للـoverride، ومنه HMA، يستخدم `unset/catalog`, `explicit_true`, `explicit_false`. الـwire يحمل value + origin، ولا يحول composer غياب القيمة إلى false.

---

## 5. واجهة البيانات المستهدفة

### 5.1 عقد Python عند البناء

شكل إرشادي:

```python
@dataclass(frozen=True)
class StageControlBuildReport:
    stage_id: str
    stage_index: int
    configuration_hash: str
    aero_artifact_hash: str
    actuator_artifact_hash: str
    allocator_profile_hash: str
    gain_artifact_hash: str
    reference_area_m2: float
    reference_diameter_m: float
    fin_layout: str
    fin_location: str
    fin_count: int
    effectiveness_source: str
    approximation_level: str
```

مصنع الإيروديناميك لا يعيد `(aero, _)` بعد الآن، بل تقريراً typed إلزامياً يستهلكه مصنع control profile.

ويحمل `StageAeroContract` على الأقل:

```python
@dataclass(frozen=True)
class StageAeroContract:
    stage_id: str
    configuration_hash: str
    coefficient_kinds: tuple[str, ...]       # CA/CD/CN/CY/Cl/Cm/Cn...
    coefficient_frames: tuple[str, ...]      # body/wind
    reference_area_m2: float
    reference_length_m: float
    reference_diameter_m: float
    moment_reference_point_m: tuple[float, float, float]
    derivative_angle_unit: str               # per_rad/per_deg
    alpha_symmetry_contract: str
    delta_symmetry_contract: str
    fin_count: int
    fin_layout: str
    fin_location: str
    wing_geometry_hash: str | None
    table_descriptors: tuple[AeroTableDescriptor, ...]
    envelope_policies: tuple[EnvelopePolicy, ...]
    source_manifest_hash: str
```

كل `AeroTableDescriptor` يحدد المحاور بالترتيب والوحدات، الشكل الكامل، min/max، data hash، وprovenance. duplicate coordinates أو non-finite values أو empty common domain تمنع البناء.

### 5.2 عقد الانتقال

```cpp
struct StageTransitionContext final {
    StageId previous_stage_id;
    StageId next_stage_id;
    std::uint64_t previous_epoch;
    std::uint64_t next_epoch;
    double transition_time_s;
    StageTransitionReason reason;
    EstimatedFlightState estimated_state;
};
```

### 5.3 telemetry إلزامية

كل sample/transition record يحمل:

- `active_stage_id`, `active_stage_index`.
- `configuration_epoch`, `active_configuration_hash`.
- aero/actuator/allocator/gain hashes.
- وقت وسبب الانتقال.
- نتيجة تفعيل profile.
- controller/allocator backend kinds.
- gain cell/interpolation provenance أو القيم الفعالة.
- fault code واضح عند الرفض.
- authority status والـavailable/requested moment margins لكل محور.
- envelope ledger تراكمي وper-stage/per-table/per-axis.
- coefficient conversion path (`CD→body force` أو `CA direct`).
- rejected-input reason/count، بما فيه quaternion/omega/control/CG/atmosphere.
- HMA effective value وorigin (`catalog` أو `operator`).

---

## 6. خطة التنفيذ المرحلية

## Phase 0 — تثبيت baseline وصدق بيانات Gehad2

**الهدف:** منع البيانات غير الصالحة من التحول إلى زعانف inert بصمت، وإنشاء fixture صادق قبل تعديل المعمارية.

**الملفات الأساسية:**

- [`py_glue/m13_py/server/presets.py`](../../py_glue/m13_py/server/presets.py)
- ملفات catalog الخاصة بـ Gehad2.
- اختبارات preset/aero في [`py_glue/tests`](../../py_glue/tests)

**الأعمال:**

1. تحويل مسح 56 تعريف fin-table إلى inventory test دائم؛ baseline المرفق `53 valid / 3 failing` يجب أن يصبح `56/56 valid` أو رفض catalog entry صريحاً، لا allow-list صامتة.
2. جعل parser يفحص أبعاد Mach × alpha × deflection × coefficient بأسماء المرحلة والملف والأبعاد المتوقعة/الفعلية.
3. إزالة التقاط `ValueError` العام الذي يحول فساد الملف إلى `_FinResolveResult()` فارغ.
4. السماح بـ “لا توجد بيانات fins” فقط عندما يصرح schema بذلك، لا عند parse failure.
5. تصحيح ملفات Gehad2 الثلاثة من المصدر، بعد تحديد خطأ header/row/export؛ ممنوع اختراع قيم.
6. فحص finiteness لكل محور وقيمة، والتصاعد الصارم، والشكل، والـduplicate coordinates.
7. رفض duplicate `(mach, alpha, delta)`/`(mach, alpha)` keys بدلاً من overwrite صامت.
8. حساب تقاطع المجالات المطلوبة ورفض `mach_min > mach_max` أو أي common domain فارغ.
9. إضافة test يثبت أن كل stage control table usable وأن authority finite وقابلة للقياس ضمن envelope؛ `!= 0.0` ليس معيار قبول.
10. تغيير عقد `test_fin_control_authority_warning.py`: guided closed loop مع fins missing/malformed/insufficient يعيد رفضاً typed، بينما ballistic الصريح وحده يستطيع المتابعة.
11. حفظ baseline لتبديل aero الحالي ونتائج single-stage قبل أي تغيير سلوكي.
12. تسجيل signed-alpha fixtures القائمة كـblocking regression في كل fleet sweep.

**بوابة القبول:**

- الملف المكسور يفشل برسالة تحدد stage/file/dimensions.
- Gehad2 لا يعمل بجداول زعانف فارغة.
- non-finite/duplicate/empty-intersection fixtures كلها مرفوضة قبل hot path.
- guided HTTP 200 لا يمكن أن يخفي مركبة ballistic بسبب fins خاملة.
- لا تغيير عددي في fixtures السليمة أحادية المرحلة.

---

## Phase 1 — تأسيس Stage Configuration Contract والـ provenance

**الهدف:** إنشاء SSOT مرحلي typed من دون تغيير hot-path بعد.

**الملفات المتوقعة:**

- ملف C++ جديد تحت [`core_cpp/include/jihad/sim`](../../core_cpp/include/jihad/sim)
- [`core_cpp/include/jihad/sim/closed_loop_runner.hpp`](../../core_cpp/include/jihad/sim/closed_loop_runner.hpp)
- [`py_glue/m13_py/server/gnc_factories.py`](../../py_glue/m13_py/server/gnc_factories.py)
- [`py_glue/m13_py/server/presets.py`](../../py_glue/m13_py/server/presets.py)
- schemas/pybind ذات الصلة.

**الأعمال:**

1. تعريف `StageId`, `ArtifactHash`, `StageFlightControlProfile` بأنواع غير قابلة للخلط.
2. توسيع تقرير `_make_aero` ليعيد هوية وهندسة وفعالية تحكم كاملة.
3. بناء `StageControlBuildReport` لكل مرحلة وعدم إسقاطه.
4. بناء `StageAeroContract` بالحقول المحددة في §1.21 و§5.1، ومنها coefficient kind/frame، area/length/reference point، units/symmetry، wing، fin geometry، envelope policies وstage identity.
5. احترام `reference_area_m2` المؤلفة؛ الاشتقاق من القطر مسموح فقط عند الغياب وبـprovenance صريح.
6. canonical serialization وحساب `configuration_hash` من كل المدخلات الفيزيائية والتنفيذية.
7. فحص cardinality وترتيب profiles مقابل stages قبل إنشاء simulator/runner.
8. رفع المركبة أحادية المرحلة إلى profile bank حجمه واحد.
9. إضافة negative tests لتبديل ترتيب stage reports أو تغيير hash أو coefficient frame/unit.

**بوابة القبول:**

- كل run يملك profile واحداً لكل stage، مطابقاً بالـ id/index/hash.
- mutation لأي input منتج يغيّر hash.
- نفس المدخلات تنتج bytes/hash متماثلة deterministically.
- لا fallback إلى root `aero_source` عند وجود per-stage sources.
- لا factory يستنتج `CD/CA` أو units/symmetry من اسم غامض أو default صامت.
- النموذج المرحلي يستلم wing geometry مثل النموذج العام.

---

## Phase 2 — جعل النبات actuator-aware لكل مرحلة

**الهدف:** انتقال النبات نفسه كوحدة `aero + actuator` قبل إعلان epoch الجديد.

**الملفات المتوقعة:**

- [`core_cpp/src/sim/simulator.cpp`](../../core_cpp/src/sim/simulator.cpp)
- headers المقابلة في [`core_cpp/include/jihad/sim`](../../core_cpp/include/jihad/sim)
- [`py_glue/m13_py/server/presets.py`](../../py_glue/m13_py/server/presets.py)
- pybind factories.

**الأعمال:**

1. استبدال actuator وحيد بـ bank مرحلي مسبق البناء.
2. فحص توافق عدد قنوات actuator مع fin layout للمرحلة.
3. تحديد state initialization للمرحلة الجديدة: neutral أو قيمة معلنة مشتقة من transition contract؛ لا نقل حالة servo لعتاد انفصل.
4. تنفيذ `activate_stage_plant(stage_index)` داخلياً بحيث يبدّل aero وactuator ثم يحدّث id/hash/epoch في آخر العملية.
5. عدم زيادة epoch عند fairing/drop-tank event لا يغيّر stage، أو عند separation suppressed/failed.
6. إضافة snapshot fields وpybind parity.
7. إدخال reference point الكامل ثلاثي المحاور في stage plant، وحساب عزم نقل `r × F` للـCG الطولي/الجانبي في موضع واحد فقط.
8. الحفاظ على إصلاحي مرجع عزم المرحلة وتطبيع النقل بالقطر كاختبارات عدم ارتداد؛ لا يعاد تعريف `moment_reference_length_m` ضمنياً.

**بوابة القبول:**

- stage actuator rate/limits تتغير عند المرحلة الصحيحة.
- epoch لا يرى حالة نصف مبدلة.
- لا heap allocation داخل transition/hot path.
- fairing/drop-tank/suppressed separation لا تفعل profile switch.
- lateral-CG perturbation يغير العزم المتوقع ولا يضاعف النقل الطولي.

---

## Phase 3 — بنك الموزّعات المرحلي

**الهدف:** جعل allocator المستخدم في كل دورة مبنياً حصراً من فعالية المرحلة النشطة.

**الملفات المتوقعة:**

- [`core_cpp/include/jihad/gnc/allocation.hpp`](../../core_cpp/include/jihad/gnc/allocation.hpp)
- [`core_cpp/src/gnc/allocation.cpp`](../../core_cpp/src/gnc/allocation.cpp)
- [`core_cpp/include/jihad/sim/closed_loop_runner.hpp`](../../core_cpp/include/jihad/sim/closed_loop_runner.hpp)
- [`core_cpp/src/sim/closed_loop_runner.cpp`](../../core_cpp/src/sim/closed_loop_runner.cpp)
- [`py_glue/m13_py/server/gnc_factories.py`](../../py_glue/m13_py/server/gnc_factories.py)
- [`py_glue/m13_py/server/app.py`](../../py_glue/m13_py/server/app.py)

**الأعمال:**

1. تعريف `ControlAllocatorBackend` أو توحيد الواجهة الحالية لتقبل أنواعاً مختلفة بلا RTTI في hot path.
2. بناء allocator لكل profile من report المرحلة نفسها.
3. إدخال fin layout/location/count فعلياً؛ لا defaults صامتة من نوع X/Tail.
4. ربط dimension للخرج بعقد actuator.
5. إضافة profile identity إلى allocator والتحقق منها عند التفعيل.
6. إزالة بناء allocator الوحيد من `aero_source` العام.
7. إبقاء implementation الحالي كنوع allocator صالح داخل bank، لا كـ singleton.
8. إضافة closed-loop authority preflight يحسب available moment/force margin لكل محور عبر stage envelope.
9. تصنيف authority إلى `live_sufficient`, `live_insufficient`, `missing`, `malformed`, `non_finite` مع fault codes ثابتة.
10. رفض guided run إذا كانت authority أقل من الحد المطلوب حتى لو كانت slope غير صفرية عددياً.

**بوابة القبول:**

- fixture بمرحلتين وميلين متعاكسي الإشارة يعطي اتجاه moment الصحيح قبل وبعد الانفصال.
- fixture بنسبة `S×D` كبيرة يحقق requested/achieved moment ضمن tolerance المعلن في المرحلتين.
- تغطية Tail/Canard، X/+، وعدد زعانف 3/4/6/8 أو رفض صريح للتركيبات غير المدعومة.
- جدول slopes في رتبة `10^-17` لا يمر بوصفه live sufficient.
- ballistic mode الصريح لا يُخلط بتقرير guided closed-loop success.

---

## Phase 4 — التبديل الذري داخل ClosedLoopRunner

**الهدف:** لا يصل أول tick للمرحلة الجديدة إلى الفيزياء بأمر قديم أو profile قديم.

**الملفات الأساسية:**

- [`core_cpp/include/jihad/sim/closed_loop_runner.hpp`](../../core_cpp/include/jihad/sim/closed_loop_runner.hpp)
- [`core_cpp/src/sim/closed_loop_runner.cpp`](../../core_cpp/src/sim/closed_loop_runner.cpp)

**الأعمال:**

1. إضافة `last_applied_configuration_epoch_` و`active_profile_`.
2. تنفيذ `synchronize_active_stage(snapshot)` في بداية الدورة.
3. تحقق متسلسل من index/id/hash قبل pointer switch.
4. استدعاء `on_stage_activate` مع context كامل.
5. invalidation صريح لـ guidance/control/allocation buffers.
6. force-fire لكل المهام المتأثرة في tick الانتقال، بصرف النظر عن divisors.
7. منع `sim_.step()` عند transition fault.
8. إخراج neutral command وتسجيل fault structured.
9. جعل A→B→A في الاختبارات يعيد نتائج deterministic بعد reset، حتى لو لم يكن سيناريو طيران واقعي.

**بوابة القبول:**

- separation في tick لا يعمل فيه allocator دورياً لا يمرر ZOH قديم.
- missing/null/hash mismatch يفشل قبل أول `sim.step` لاحق.
- لا توجد نافذة دورة واحدة يستخدم فيها plant B مع allocator A.
- timing budget موثق ومقاس.

---

## Phase 5 — متحكمات ومكاسب مرحلية

**الهدف:** controller state وgain schedule يطابقان نفس profile.

**الملفات المتوقعة:**

- autopilot interfaces تحت [`core_cpp/include/jihad/gnc`](../../core_cpp/include/jihad/gnc)
- schedulers ذات الصلة.
- [`py_glue/m13_py/server/gnc_factories.py`](../../py_glue/m13_py/server/gnc_factories.py)
- أدوات بناء المكاسب، ومنها ما تحت [`tools`](../../tools)
- schemas/artifact loaders ذات الصلة.

**الأعمال:**

1. بنك autopilot backends لكل مرحلة.
2. إضافة transition hook وسياسات reset/bumpless typed.
3. جعل أداة synthesis تقبل `--stage <stage_id>` وتقرأ mass/inertia/aero/actuator للمرحلة نفسها.
4. إصدار artifacts تحت مسار مرحلي مثل `stages/<stage_id>/gain_table.*`.
5. pin/hash لكل gain artifact إلى `configuration_hash`.
6. رفض root gain schedule العام في multi-stage إلا عند equivalence declaration مُثبت.
7. إبقاء binary-first loading والـ signed bytes نفسهما لكل profile.

**بوابة القبول:**

- نفس Mach والارتفاع مع مرحلتين ينتج gain set مختلفاً عندما تختلف artifacts.
- gain artifact مع stage id أو hash خاطئ يُرفض قبل التشغيل.
- integrator قديم لا يتسرب إلى controller جديد.
- binary/JSON parity يبقى bit-exact حيث ينطبق.

---

## Phase 6 — إغلاق دقة Control Effectiveness وعقد الإيروديناميك والقنوات الفيزيائية

**الهدف:** جعل artifact واحد ينتج النبات نفسه على Python وC++، والانتقال من scalar slope تقريبي إلى نموذج فعالية صالح عبر envelope، وإغلاق القنوات والمسارات التي تفقد دلالتها أو تتجاوز الموزّع.

**الأعمال:**

### Track 6A — 3D fin tables وفعالية التحكم

1. تعريف `ControlEffectivenessSchedule` من نفس aero artifact.
2. تمرير `f(M,alpha,delta)` كاملة عبر Python/pybind/C++؛ حذف alpha-mean collapse من runtime path.
3. query محلي bounded للـJacobian بحسب إشارات flight-producible.
4. inverse/least-squares bounded مع condition checks وauthority limits.
5. إعلان approximation budget إذا استُخدم representative slope في design-only path.
6. قياس خطأ approximation عبر alpha/Mach/deflection envelope.
7. تثبيت signed-alpha Rule #111 influence/isolation tests بعد refactor.

### Track 6B — دلالة المعاملات والمحاور

8. فصل `CD` عن `CA` في schema/types/storage؛ لا alias في loader.
9. تنفيذ helper مشترك لتحويل wind-axis coefficients إلى body forces والعكس عند الحاجة.
10. توحيد sign conventions والوحدات والمحاور ونقطة المرجع.
11. تحويل damping derivatives per-deg/per-rad مرة واحدة عند boundary وتخزين الوحدة الأصلية في provenance.
12. parity anchors عند `alpha=0` وعند alpha/beta غير صفريين، حيث يجب أن يظهر الفرق الصحيح بين CD وCA.

### Track 6C — الحدود والمتانة

13. إغلاق isfinite/envelope guards للـomega، fin commands، CG، quaternion norm، pressure/density/sound speed.
14. منع interpolation على بيانات non-finite أو common domain فارغ، مع defense-in-depth في C++ حتى لو مر parser آخر.
15. إعادة تعريف fallback: حساب drag فعلي إن كان `drag-only` policy، أو fault/neutral صريح؛ ممنوع early return ينتج صفراً تحت اسم drag.
16. استبدال low-Mach `V⁴` policy بسياسة مشتقة وموثقة، مع continuity واختبارات scale؛ القرار العددي لا يُثبت قبل مرجع فيزيائي/صناعي.
17. اختبارات singular/near-singular/NaN/Inf/saturation/zero-quaternion/negative-atmosphere.

### Track 6D — القنوات الفيزيائية المفقودة

18. تفعيل `fin_drag` من العقد نفسه على Python وC++، وعدم فرض false في مسار واحد.
19. جعل حلقة fin-drag تعتمد على fin count/layout الفعلي، لا أربع قنوات ثابتة.
20. توصيل `Cl_d` و`CH_d` إلى `cll_delta_2d/ch_delta_2d` وإثبات تأثيرهما العددي.
21. تمرير wing geometry لكل stage وإثبات أثره وعدم تسرب wing مرحلة أخرى.
22. إضافة lateral-CG `r × F` وفق قرار Phase 2 واختبار عدم double-count.
23. إدخال aero force في rail dynamics وفق projection الصحيح على قيد السكة، مع فصل واضح قبل/بعد rail release.

### Track 6E — مسارات التحكم البديلة

24. تحويل direct fin outputs إلى virtual-control demands، أو جعلها stage-aware ومرفوضة افتراضياً في multi-stage.
25. منع أي bypass من تجاوز authority preflight أو stage hash validation.

**بوابة القبول:**

- achieved moment error ضمن budget موثق عبر envelope، لا عند نقطة واحدة فقط.
- لا قراءة لحقائق simulator غير المتاحة في flight.
- لا bypass مجهول الهوية يستطيع إصدار أمر زعانف بعد الانفصال.
- Python وC++ متطابقان عند كل 3D interior/boundary anchor المختار، لا عند المتوسط فقط.
- `CD` و`CA` يعطيان قوى متكافئة فقط بعد التحويل الصحيح، لا بالـalias.
- low-Mach force scaling يطابق policy الموثقة ولا يظهر `16×` لكل مضاعفة إلا إذا أثبت المرجع ذلك صراحة.
- كل قناة fin-drag/Cl_d/CH_d/wing/lateral-CG/rail لها perturbation + isolation test.
- signed-alpha regressions تبقى خضراء.

---

## Phase 7 — Observability وAPI وprovenance

**الهدف:** جعل كل انتقال قابلاً للتفسير وإعادة الإنتاج.

**الملفات المتوقعة:**

- telemetry structs وbindings.
- [`py_glue/m13_py/server/app.py`](../../py_glue/m13_py/server/app.py)
- schemas/REST/WS/SSE المستخدمة لنتائج التشغيل.
- واجهة العرض إن كانت تعرض stage/controller provenance.

**الأعمال:**

1. إضافة حقول telemetry المحددة في §5.3.
2. parity بين C++/Python وكل protocols المستهلكة.
3. transition event غير قابل للضياع في downsampling.
4. logs تحمل event code ثابتاً ولا تعتمد على نص حر فقط.
5. نتيجة run تربط hashes بالـ signed vehicle/GNC inputs.
6. استبدال `envelope_exceeded_count` المنفرد بـcumulative envelope ledger لكل stage/table/axis مع إبقاء حقل legacy مشتقاً وموسوماً deprecated أثناء migration فقط.
7. عدّ Mach under/over، alpha، Reynolds، deflection، damping/control/roll clamps، وCN/CM clamps مع HMA.
8. حفظ counters المرحلة السابقة عند تبديل `aero_`، وعدم قراءة model الحالي فقط عند بناء التقرير النهائي.
9. بناء `AeroReport` من stage reports الفعلية، شاملاً source/envelope/fallback/damping/hinge/CA3D/wing/fin-drag provenance لكل مرحلة.
10. توصيل `AeroState.rejected_inputs` وأسباب الرفض إلى run report والـtelemetry.
11. تصحيح وصف API: الصفر لا يعني “لا فقد دقة” إلا إذا لم يقع clamp/extrapolation/reject في أي جدول أو محور.
12. جعل HMA tri-state عبر UI/request/runtime، مع catalog default وoperator override provenance.
13. إضافة tests للمسارين `buildSharedRunContext.ts` و`useSimStore.ts` تثبت أن unset لا يتحول إلى false.

**بوابة القبول:**

- يمكن تحديد أي controller/allocator/gains/actuator استُخدمت لأي sample.
- انتقال المرحلة محفوظ حتى عند downsampling.
- mismatch يظهر كـ structured fault لا كفشل غامض أو نجاح أخضر.
- تجاوز booster يبقى ظاهراً بعد الانتقال إلى warhead.
- `envelope=0` لا يظهر مع clamp في alpha/deflection/damping أو Mach-underflow.
- x43 مع UI unset يستهلك `hypersonic_corrections: true` من الكتالوج، بينما explicit false يظل false وموسوم المصدر.

---

## Phase 8 — Sim ↔ Flight/Board parity

**الهدف:** ألا يبقى الإصلاح ميزة simulator فقط.

**الأعمال:**

1. إدراج stage profile bank والـ hashes في flight image/SSF.
2. dispatcher على اللوحة يستخدم stage id/epoch نفسه لتفعيل profile.
3. عدم شحن profiles غير موقعة أو غير pinned إلى vehicle/mission/GNC chain.
4. host-instrumented test يشغّل transition bytes نفسها.
5. HIL test يثبت actuator/controller switch عند event حقيقي/محاكى على واجهة اللوحة.
6. مقارنة أوامر host simulator وflight implementation عند نفس input sequence.
7. مقارنة forces/moments من canonical aero bytes نفسها بين Python-assembled host وC++ factory وflight consumer عند نقاط 3D مختارة.
8. تضمين coefficient frames/units/symmetry/envelope policies في flight image وعدم إعادة تفسيرها على اللوحة.

**بوابة القبول:**

- serialized profile bytes واحدة من build حتى board consumer.
- parity test يثبت stage selection وhash verification على host واللوحة.
- plant parity يثبت CA/CD conversion و3D fin effectiveness وfin-count handling على كل consumer.
- لا ادعاء flight-ready قبل HIL rung موثق؛ sim-only يبقى موسوماً sim-only.

---

## Phase 9 — الحواجز الآلية والإغلاق

**الهدف:** تحويل العيب من اكتشاف يدوي إلى invariant يُفشل CI.

**الأعمال:**

1. Gate يفحص أن كل multi-stage runnable يملك profile مطابقاً لكل stage.
2. Gate يفحص أن كل profile يربط aero/actuator/allocator/gains بالـ configuration hash نفسه.
3. Semantic perturbation test: تغيير control data للمرحلة `i` يغيّر controller/allocator/profile `i` فقط، ولا يغير مرحلة أخرى.
4. Mutation tests للـ gate نفسه: missing profile، duplicate stage id، swapped order، stale hash، root fallback، dimension mismatch.
5. Mutants إضافية: alpha-mean collapse، CD/CA alias، non-finite cell، duplicate key، empty common domain، four-fin hardcode، dead `Cl_d/CH_d`، HMA unset→false، وضياع counter عند الفصل.
6. Gate consumer reach لكل قناة معلنة، وaccepted-domain partition influence/isolation لكل بعد في الجدول.
7. Gate يرفض guided closed-loop runnable بلا authority margin كافية.
8. تحديث rule coverage map ليشمل stage configuration coherence وaero semantic/dimensional parity في sim/GNC/flight artifacts.
9. fleet sweep لكل 56 fin-table definition وكل multi-stage preset، ثم regression كامل.
10. مقارنة force/moment metamorphic قبل/بعد الفصل ولـ3/4/6/8 fins وعبر Python/C++.
11. تحديث الخطة و`PENDING_PLAN.md` بالأدلة الفعلية فقط.

**بوابة القبول:**

- gate يفشل على كل mutant المقصود وينجح على fixture الصحيح.
- لا preset متعدد المراحل يمر مع singleton allocator/controller/actuator غير معلن.
- لا جدول runtime يفقد بعداً أو frame/unit metadata عند عبور لغة أو factory.
- كل الـ56 تعريفاً له verdict صريح، ولا توجد allow-list تخفي parse failure.
- جميع معايير Definition of Done أدناه لها دليل قابل لإعادة التشغيل.

---

## 6.1 مصفوفة استيعاب نتائج التدقيق المرفق

| نتيجة التدقيق | موضع المعالجة في الخطة | اختبارات القبول |
|---|---|---|
| 6 — 4/57 fin tables تسقط إلى fins خاملة | §1.10، D15، Phase 0/3/9 | SC-14, SC-21, SC-22, SC-45 |
| 7 — 3D fin tables تتحول إلى 2D | §1.11، D14، Phase 6A/8 | SC-23, SC-44 |
| 8 — signed-alpha rows غير مستهلكة | §1.12، Phase 0/6A/9؛ regression لإصلاح سابق | SC-24 |
| 9 — خلط CD وCA | §1.13، D16، Phase 6B/8 | SC-25, SC-26, SC-44 |
| 10 — low-Mach `V⁴` | §1.14، Phase 6C | SC-27 |
| 11 — NaN/Inf/quaternion/fallback gaps | §1.15، D18، Phase 6C/7 | SC-28, SC-29, SC-30 |
| 12 — non-finite tables/common-domain فارغ | §1.16، Phase 0/6C | SC-31, SC-32, SC-33 |
| 13 — envelope counter ناقص | §1.17، D17، Phase 7 | SC-34 |
| 14 — ضياع عداد booster وغياب per-stage report | §1.18، D17، Phase 7 | SC-35 |
| 15 — HMA catalog default يُلغى من UI | §1.19، D20، Phase 7 | SC-36 |
| rail aerodynamic force مفقودة | §1.20، D19، Phase 6D | SC-42 |
| Python/C++ fin-drag mismatch | §1.20، D19، Phase 6D/8 | SC-37 |
| fin-drag hardcoded إلى 4 | §1.20، Phase 6D/9 | SC-38 |
| lateral CG `r×F` مفقود | §1.20، Phase 2/6D | SC-41 |
| `Cl_d/CH_d` مقروءان بلا consumer | §1.20، D19، Phase 6D/9 | SC-39 |
| wing غير مرحلي | §1.20/1.21، Phase 1/6D | SC-40 |
| damping units مجهولة | §1.20/1.21، Phase 6B | SC-43 |
| نقص metadata/ref-area/duplicate keys | §1.21، D13، Phase 0/1 | SC-31, SC-33, SC-44 |
| اختبارات object identity/warning-only | §1.22، Phase 3/9 | SC-02, SC-04, SC-45 |
| عقود مفيدة في AERO.CPP القديم بلا نسخ كوده | §1.23، Phase 6D ومخاطر §12 | SC-41, SC-42 وغيرها حسب القناة |

أي نتيجة لا تملك صفاً هنا أو اختبار قبول لا تُعد مستوعبة في البرنامج.

---

## 7. مصفوفة الملفات والتغيير المتوقع

| المنطقة | الملف/المسار | التغيير المقصود |
|---|---|---|
| Simulator state | `core_cpp/include/jihad/sim/*` | stage id/hash/epoch وactuator bank |
| Plant transition | `core_cpp/src/sim/simulator.cpp` | تبديل aero+actuator ثم نشر epoch |
| Runner ownership | `closed_loop_runner.hpp` | profile bank وactive profile |
| Runner hot path | `closed_loop_runner.cpp` | synchronization وbuffer invalidation وforce-fire |
| Allocation API | `gnc/allocation.hpp/.cpp` | backend/profile identity وeffectiveness contract |
| Aero runtime | `core_cpp/src/dynamics/aerodynamics.cpp` | 3D tables، CA/CD، guards، envelope ledger، dynamic fin count/channels |
| Interpolation | `core_cpp/include/jihad/dynamics/aero_interp.hpp` | finiteness/duplicate/common-domain validation |
| Mass/reference | `core_cpp/src/dynamics/mass_properties.cpp` | lateral-CG provenance وتوافق `r×F` |
| Rail plant | `core_cpp/src/sim/launchers/rail_launcher.cpp` | aero force أثناء قيد السكة |
| Autopilot API | `core_cpp/include/jihad/gnc/*` | stage activation hook وbank ownership |
| Preset builder | `server/presets.py` | تقارير stage typed، actuator per stage، fail-loud tables |
| GNC factory | `server/gnc_factories.py` | controller/allocator لكل stage بلا defaults صامتة |
| Run assembly | `server/app.py` | تمرير profile bank لا singleton chain |
| API schema | `server/schemas.py` | envelope ledger وauthority/provenance semantics |
| UI request | `buildSharedRunContext.ts`, `useSimStore.ts` | HMA tri-state وcatalog-default precedence |
| Bindings/schema | pybind + Python models | parity للهوية والـ epoch والـ telemetry |
| Gain tools | `tools/*gain*` وما يرتبط بها | synthesis/artifacts مرحلية ومثبتة hash |
| Tests | `core_cpp/tests`, `py_glue/tests` | unit/integration/e2e/adversarial/parity |
| Flight image | SSF/build/board paths | نفس profile bytes والـ dispatcher |
| Rules/CI | `docs/system/RULES`, `tools`, CI | gate عام واختبارات للـ gate |

الأسماء الدقيقة للملفات الجديدة تُثبت في بداية كل Phase بعد تشغيل `rules_for_paths.py` على المسارات الفعلية.

---

## 8. مصفوفة الاختبارات الإلزامية

| ID | السيناريو | النتيجة المطلوبة | المستوى |
|---|---|---|---|
| SC-01 | مرحلتان، إشارتا `Cm_delta` متعاكستان | اتجاه control moment صحيح في المرحلتين | C++ unit/integration |
| SC-02 | نسبة `S×D` كبيرة | requested/achieved ضمن tolerance | C++ physics |
| SC-03 | نفس Mach/alt، مكاسب مرحلية مختلفة | اختيار gains بحسب stage profile | scheduler integration |
| SC-04 | انفصال في non-control tick | refresh فوري ولا stale ZOH | runner timing |
| SC-05 | profile مفقود/null | fault قبل `sim.step` التالي | negative |
| SC-06 | stage id صحيح وhash خاطئ | رفض صريح | provenance negative |
| SC-07 | fairing/drop tank | لا profile switch | event semantics |
| SC-08 | separation suppressed/failed | لا epoch increment | event semantics |
| SC-09 | actuator rates مختلفة | كل مرحلة تطبق حدودها | plant integration |
| SC-10 | Tail/Canard وX/+ | mapping صحيح أو رفض معلن | allocator |
| SC-11 | 3/4/6/8 fins | dimension/layout contract | allocator |
| SC-12 | direct-fin bypass | routed أو rejected في multi-stage | safety negative |
| SC-13 | A→B→A بعد reset | deterministic outputs | determinism |
| SC-14 | CSV dimensions فاسدة | fail-loud مع provenance | Python unit |
| SC-15 | Gehad2 e2e | hashes/epochs/commands متسقة بعد separation | endpoint e2e |
| SC-16 | downsampled telemetry | transition محفوظ | telemetry |
| SC-17 | host vs flight image | نفس profile selection/bytes | parity |
| SC-18 | mutated CI fixtures | gate يمسك كل mutant | Rule #59 |
| SC-19 | NaN/Inf/near-singular effectiveness | bounded fault/neutral | adversarial |
| SC-20 | single-stage legacy | لا فرق عددي غير مقصود | regression |
| SC-21 | fleet scan لـ57 fin tables | 57 verdict صريح، صفر silent inert fallback | catalog integration |
| SC-22 | slope≈`10^-17` | authority insufficient وguided run مرفوض | preflight physics |
| SC-23 | Gehad3/ph2_n 3D tables | لا alpha mean؛ interior cells تطابق المصدر | Python/C++ parity |
| SC-24 | signed alpha asymmetric/even/odd | direct consumption أو symmetry contract صحيح | Rule #111 regression |
| SC-25 | deck معلن `CD` عند alpha≠0 | wind→body conversion صحيح | aero physics |
| SC-26 | deck معلن `CA` | body-axis interpretation بلا تحويل مكرر | aero physics |
| SC-27 | low-Mach speed doubling | scaling/continuity يطابق policy الموثقة | metamorphic |
| SC-28 | NaN/Inf في omega/control/CG/atmosphere | رفض typed قبل الحساب | adversarial |
| SC-29 | quaternion صفري finite | رفض deterministic قبل normalization | adversarial |
| SC-30 | drag-only recovery | drag غير صفري صحيح أو policy reject صريحة | fallback semantics |
| SC-31 | non-finite table cell/axis | construction fails loud | parser+C++ defense |
| SC-32 | CA/CN/CM domains بلا تقاطع | construction fails loud | contract negative |
| SC-33 | duplicate grid key | رفض مع file/row provenance | parser negative |
| SC-34 | Mach-under/alpha/Re/deflection/damping clamp | ledger يسجل stage/table/axis/policy | reporting |
| SC-35 | booster exceed ثم separation | counter لا يضيع بعد تبديل aero | cumulative reporting |
| SC-36 | x43 HMA unset/true/false | catalog/override precedence صحيحة | UI→runtime wire |
| SC-37 | fin drag موجود | Python وC++ يفعلانه من artifact نفسه | parity |
| SC-38 | fin drag مع 3/6/8 fins | كل القنوات الفعلية فقط تدخل الحساب | aero physics |
| SC-39 | perturb `Cl_d` ثم `CH_d` | أثر roll/hinge المطلوب مع isolation | consumer reach |
| SC-40 | wing مختلف بين مرحلتين | stage wing الصحيح فقط يؤثر | stage aero |
| SC-41 | lateral CG perturbation | `r×F` صحيح مرة واحدة | moment physics |
| SC-42 | rail run مع/بدون aero | drag يؤثر أثناء السكة بلا double-count | launcher integration |
| SC-43 | per-deg/per-rad damping decks متكافئة | نتائج متطابقة بعد conversion | units parity |
| SC-44 | Python factory vs C++ factory | forces/moments متطابقة على anchors | cross-language parity |
| SC-45 | warning-only guided response mutant | test يفشل؛ لا HTTP 200 مضلل | Rule #59 |

---

## 9. أوامر التحقق المستهدفة

تُضبط أسماء targets أثناء التنفيذ، لكن سلم التحقق الأدنى هو:

```bash
python3 tools/rules_for_paths.py \
  core_cpp/src/sim/simulator.cpp \
  core_cpp/src/sim/closed_loop_runner.cpp \
  core_cpp/include/jihad/gnc/allocation.hpp \
  py_glue/m13_py/server/presets.py \
  py_glue/m13_py/server/gnc_factories.py \
  py_glue/m13_py/server/app.py

pytest -q py_glue/tests/test_run_endpoint_perstage_aero_swap.py
pytest -q py_glue/tests/test_fin_control_authority_warning.py
pytest -q py_glue/tests -k 'aero or stage or fin_control or envelope or hypersonic'

cmake --build build -j2
ctest --test-dir build --output-on-failure -R 'aero|interp|stage|allocator|closed_loop|actuator|gain|rail'

git diff --check
```

لا تكفي هذه الأوامر وحدها لإغلاق Phase 8؛ يلزم instrumented-host ثم HIL وفق العتاد المتاح.

---

## 10. ترتيب الاعتماد والتنفيذ

```text
Phase 0 data honesty
    ↓
Phase 1 profile identity/provenance
    ↓
Phase 2 plant aero+actuator epoch
    ↓
Phase 3 allocator bank
    ↓
Phase 4 runner atomic switch
    ↓
Phase 5 controller/gain bank
    ↓
Phase 6A 3D effectiveness parity
    ↓
Phase 6B coefficient frames/units
    ↓
Phase 6C validation + low-Mach/fallback
    ↓
Phase 6D physical-channel reach
    ↓
Phase 6E bypass closure
    ↓
Phase 7 telemetry/protocols
    ↓
Phase 8 flight/board parity
    ↓
Phase 9 CI/rules/fleet closure
```

يمكن تطوير Phase 2 وPhase 3 جزئياً بالتوازي بعد ثبات عقد Phase 1، لكن لا يدمجان في hot path قبل اكتمال Phase 4. ولا يبدأ ادعاء parity قبل ثبات serialization في Phase 7.

ترتيب Phase 6 مقصود: لا تبدأ HMA/low-Mach/rail/hinge refinements قبل ثبات عقد المرحلة، authority gate، والتمثيل ثلاثي الأبعاد. وإلا ستُحسّن قنوات فوق plant غير متطابق الهوية.

---

## 11. استراتيجية الدمج الآمن

1. **Commit/PR لكل Phase** مع tests الخاصة بها؛ لا big-bang patch.
2. Phase 1 يضيف العقد والتقارير دون تغيير نتائج التشغيل.
3. تُحفظ goldens أحادية المرحلة قبل التبديل، وتُقارن bit-exact حيث لا يُقصد تغيير الفيزياء.
4. أي فرق عددي مقصود في multi-stage يرفق before/after وسبب فيزيائي، لا تحديث golden أعمى.
5. feature flag مؤقت مسموح أثناء التطوير فقط، لكن مسار singleton القديم يُحذف قبل الإغلاق.
6. rollback يكون بإرجاع Phase commit المعني، لا بإضافة fallback صامت.

---

## 12. المخاطر وضوابطها

| الخطر | الأثر | الضابط |
|---|---|---|
| زيادة الذاكرة بسبب controller/allocator banks | ضغط على MCU | قياس static footprint، profiles ثابتة، رفض configurations غير الملائمة للـ board |
| discontinuity عند reset المتحكم | transient بعد الانفصال | bumpless policy معلنة + envelope tests |
| استخدام state غير متاح في الطيران لفعالية التحكم | sim-only success | flight-producible input contract + host/board parity |
| كلفة Jacobian/inverse | تجاوز deadline | bounded iterations، fixed dimensions، WCET measurement |
| hash غير شامل | profile يبدو مطابقاً وهو stale | canonical input manifest + mutation tests لكل input |
| اختلاف stage order بين Python وC++ | تفعيل profile خاطئ | تحقق id+index+hash، لا index وحده |
| إصلاح CSV بقيم مخترعة | فيزياء كاذبة | العودة للمصدر/إعادة التصدير؛ لا interpolation بلا provenance |
| ازدواج مسار legacy والجديد | عيب يعود لاحقاً | single-stage = bank حجمه واحد |
| event غير stage يفعّل switch | reset غير مطلوب | transition reason taxonomy واختبارات fairing/drop-tank |
| حد authority ثابت لا يناسب envelope | رفض صحيح ظاهرياً لكنه غير فيزيائي | اشتقاق available/requested margins عبر q/mass/inertia/actuator envelope |
| تحويل CD↔CA بإشارة/محور خاطئ | قوة مستقرة عددياً وخاطئة اتجاهياً | analytic anchors + independent oracle + metamorphic rotation tests |
| تضخم التقرير بسبب ledger | wire/ذاكرة مرتفعة | fixed taxonomy + counters/first/last/max، دون sample dump في hot path |
| rail aero double-count | تباطؤ مضاعف قرب التحرر | ownership boundary واختبار continuity حول release instant |
| lateral-CG moment مكرر | عزم زائف | reference-frame contract ومكان نقل واحد فقط |
| تصحيح low-Mach بلا مرجع | استبدال خطأ بخطأ | لا اعتماد قبل benchmark/derivation وregime declaration |

---

## 13. القواعد التي تحكم التنفيذ والفجوة المطلوب إغلاقها

تنطبق خصوصاً:

- Rule #11: تحديث `PENDING_PLAN.md` في كل جلسة إغلاق.
- Rule #12 و#32: حراسة NaN/Inf والمجالات الفيزيائية قبل hot path.
- Rule #13: لا fallback صامت عند فساد جدول أو profile mismatch.
- Rule #14 و#64: parity للعقود والنتائج عبر Python/C++/wire/flight.
- Rule #15: الإصلاح على مستوى عقد stage configuration، لا `if` محلي.
- Rule #16: كل قناة معلنة تصل إلى consumer runtime.
- Rule #17: authority/envelope acceptance metrics كاملة.
- Rule #18: توافق فيزياء المركبة مع المتحكم.
- Rule #20 و#26: deterministic وbounded hot path.
- Rule #23: helper/contract مشترك، لا نسخ Python/C++ متباعدة.
- Rule #34 و#37: لا يتحول approximation أو default مشتق إلى runtime truth مجهولة.
- Rule #36: provenance ملازم لكل قيمة/تحويل/override معروض.
- Rule #38: object identity أو HTTP 200 لا يثبت صحة الفيزياء.
- Rule #46: المكاسب المجدولة مستهلكة فعلياً.
- Rule #59: اختبار الحاجز نفسه بـ mutants.
- Rule #67: hashes تشمل كل مدخلات إعادة الإنتاج.
- Rule #91: حفظ حدث المرحلة في النتائج.
- Rule #101: parity بين simulator والتنفيذ الطيراني.
- Rule #108: اتساق الحقيقة الفيزيائية عبر الأنظمة الفرعية.
- Rule #109: قياس approximation fidelity.
- Rule #111: causal perturbation ضمن partitions المرحلية.
- Rule #112: منع simulator-oracle leakage.

الفجوة الحالية: القواعد المفاهيمية تغطي أجزاء العيب، لكن لا يوجد gate عام يفرض أن **كل المستهلكين المعتمدين على configuration partition يبدّلون الهوية نفسها ذرياً**. في Phase 9 يجب توسيع القاعدة/الحاجز المناسب ليشمل stage partitions، لا إنشاء gate خاص بـ Gehad2 وحده.

صيغة invariant المقترحة للحاجز:

> عند تغيّر `configuration_partition_id` لأي runtime entity، يجب أن تتغير قبل الاستهلاك التالي كل المكونات التي تعلن اعتمادها على ذلك partition إلى artifact set يحمل الهوية والـ epoch والـ configuration hash نفسها؛ أي مكوّن stale أو مجهول الهوية يوقف التشغيل fail-loud.

---

## 14. Definition of Done

لا تُغلق هذه الخطة إلا عند تحقق البنود كلها:

- [ ] لا يبني multi-stage run متحكماً أو allocator أو actuator singleton غير مرحلي.
- [ ] كل stage لها profile typed وموقّع/مثبت الهوية.
- [ ] Simulator يبدّل aero+actuator ثم ينشر epoch واحداً.
- [ ] Runner يبدّل controller+allocator قبل أول control tick للمرحلة الجديدة.
- [ ] لا stale ZOH command يعبر الانتقال.
- [ ] gain artifact تابع صراحة للمرحلة والتكوين.
- [ ] direct-fin bypass مغلق أو stage-aware ومتحقق.
- [ ] control-effectiveness approximation مقاسة أو أزيلت بنموذج محلي صالح.
- [ ] جميع تعريفات fin tables الـ56 لها verdict صالح، وGehad2 لا تسقط إلى parse failure صامت.
- [ ] guided closed-loop run لا يبدأ بلا authority margin فيزيائية كافية.
- [ ] جداول `f(M,alpha,delta)` لا تفقد بعد alpha في أي runtime factory.
- [ ] signed-alpha regression وعقود symmetry تبقى blocking.
- [ ] `CD` و`CA` منفصلان دلالياً وتحويل المحاور مختبر.
- [ ] finiteness/duplicates/common-domain validation تغطي Python وC++.
- [ ] low-Mach وdrag-only policies موثقة وتنتج السلوك المسمى فعلياً.
- [ ] envelope ledger تراكمي وper-stage/per-table/per-axis ولا يفقد booster history.
- [ ] HMA catalog default لا يُلغى بغياب UI override.
- [ ] fin drag/Cl_d/CH_d/wing/lateral-CG/rail/damping-unit channels كلها مستهلكة ومختبرة.
- [ ] جميع اختبارات SC-01..SC-45 ناجحة.
- [ ] single-stage regressions بلا فرق غير مقصود.
- [ ] telemetry تتيح إعادة بناء هوية كل مكوّن نشط.
- [ ] CI gate واختبارات mutants الخاصة به ناجحة.
- [ ] simulator/host/board parity موثقة حسب مستوى الادعاء.
- [ ] تحديث `PENDING_PLAN.md` وأدلة كل Phase وروابط النتائج.

---

## 15. حدود هذه الوثيقة

هذه الوثيقة **خطة إصلاح** وليست دليلاً على تنفيذ الإصلاح. في تاريخ إنشائها:

- لم يُغيّر hot path.
- لم تُصلح ملفات Gehad2 بعد.
- لم تُبنَ profile banks.
- لم يُلغ alpha-mean collapse من مسار Python بعد.
- لم يُفصل `CD` عن `CA` بعد.
- لم تُغلق حواجز NaN/Inf/interpolator/common-domain أو سياسة low-Mach بعد.
- لم تُوصل fin-drag/Cl_d/CH_d/wing/lateral-CG/rail channels ضمن هذا البرنامج بعد.
- لم يُستبدل envelope scalar بعداد تراكمي مرحلي بعد.
- لم تُصحح أسبقية HMA بين catalog والواجهة بعد.
- لم تُشغّل اختبارات تنفيذ جديدة.
- لم يُثبت HIL أو flight parity.

أول خطوة تنفيذية لاحقة هي Phase 0، ولا يجوز تخطيها لأن بيانات فعالية تحكم غير صالحة ستجعل أي اختبار تبديل لاحق مضللاً. بند signed-alpha وحده مسجل كإصلاح سابق يجب الحفاظ عليه واختباره ضد الارتداد؛ إدراجه هنا لا يعني أنه عاد مفتوحاً.
