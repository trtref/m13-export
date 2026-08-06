> Rule #120 — Replacement Closure Discipline (Replace Means Remove the Old Path)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #120 — Replacement Closure Discipline (Replace Means Remove the Old Path)

> أُسِّسَت **2026-08-05** بعد أن كشف فصل سلطة المهمة أن مسار الحزم
> الجديد كان يحوّلها إلى `Mission/Params` ثم يستدعي
> `build_legacy_sandbox_flight_bindings`، بينما بقي الفرع القديم ورايته
> واختباراته في شجرة الإنتاج. اجتازت الإضافة اختبارات الوصول، لكن
> الاستبدال نفسه لم يُغلق لأن النظام لم يكن يطلب دليلاً سلبياً على زوال
> القديم.

#### القاعدة في سطر واحد

> **«الاستبدال ليس إضافة مسار جديد بجانب القديم. متى أُعلن البديل جاهزاً
> أو اكتملت الهجرة، تُحذف في التغيير نفسه كل نقطة دخول قديمة، وراية بناء،
> وadapter يعيد التنفيذ إلى القديم، وملف مصدر، وتسجيل build، واختبار خاص
> بالقديم. لا تُقبل عبارة compatibility أو fallback لتبرير بقائه من دون
> مستهلك خارجي حيّ مسمّى ومسار deprecation محدود بموعد. لا يُقال “مكتمل”
> حتى ينجح بحث سلبي في المصدر ورسم البناء والرموز الثنائية.»**

#### الشروط الإلزامية

1. قبل التنفيذ تُكتب قائمة الاستبدال: نقاط الدخول القديمة، الملفات، رايات
   البناء، التسجيل في CMake/router، الاختبارات، والرموز الثنائية المتوقعة.
2. البديل لا يجوز أن يترجم عقده الجديد إلى aggregate قديم ثم يستدعي
   implementation القديم؛ هذا التفاف على الاستبدال لا إعادة استخدام.
3. عند إغلاق الاستبدال تُحذف الأدلة القديمة وتُسجل النتيجة في
   `docs/system/REPLACEMENT_CLOSURE_CONTRACTS.yaml`، وتتحقق البوابة من
   وجود البديل وغياب كل artifact/symbol قديم.
4. التوافق الانتقالي مسموح فقط قبل إعلان الإغلاق، وبـentry حي في
   `docs/system/DEPRECATIONS.yaml` يذكر المستهلك الخارجي، warning sink،
   المالك، والإصدار/التاريخ النهائي. «قد يحتاجه أحد» ليس دليلاً.
5. لا يعيش transition في hot path للطيران ولا يصبح trust bypass. يكون
   عند حد ingress مستقل، ويفشل صراحة بعد موعده. انقضاء الموعد يعني الحذف،
   لا تمديداً ضمنياً.
6. اختبارات المسار المحذوف تُحذف معه. تُنقل فقط assertions التي تصف عقداً
   ما زال مطلوباً إلى اختبارات البديل، ولا يبقى test ليحافظ على API متقاعد.
7. تُزال أو تُعاد كتابة كل وثيقة وسجل نشط يثبت المسار السابق، بما في ذلك
   SRS وtraceability وinventory وmock debt وworkflow gates. لا يجوز أن
   تطلب السياسة النشطة implementation متقاعداً؛ التاريخ يبقى فقط في Git
   أو `docs/system/SESSION_ARCHIVE/`.
8. سجل الإغلاق لا يجوز أن يكون فارغاً؛ القائمة الفارغة نجاح زائف لا دليل
   إغلاق. كل استبدال معلن مكتمل يملك عقداً مسمّى ودليلاً سلبياً.
9. تقرير الإغلاق يذكر بدقة ما بقي لسبب خارجي؛ إن بقي شيء فالاستبدال
   `transition` وليس `closed` ولا `complete`.

#### ما لا تعنيه القاعدة

- خوارزميتان صالحتان لحالتين فيزيائيتين مختلفتين ليستا «قديم/جديد».
- safety fallback مصمم كجزء من عقد التشغيل الحالي، ومختبر ضد fault محدد،
  ليس مسار توافق.
- قارئ archive تاريخي معزول عن الإنتاج ليس implementation بديلاً، لكنه
  يبقى بحاجة إلى سلطة ومدة احتفاظ معلنتين.
- كلمة `compatible` التي تصف توافق لوحة أو firmware ليست دليلاً على مسار
  قديم؛ الحكم على السببية والبناء، لا على الكلمة وحدها.

#### Enforcement

- **بوابة حاجبة:** `tools/check_replacement_closure.py --check` تقرأ
  `REPLACEMENT_CLOSURE_CONTRACTS.yaml`، تفشل إذا بقي retired artifact أو
  forbidden symbol في scan roots، أو غاب replacement/evidence، أو كان
  السجل فارغاً، أو كان المسار خارج الجذر.
- **دليل Rule #59:** `tools/tests/test_check_replacement_closure.py` يغطي
  positive وnegative وedge وlive smoke، ويثبت كشف الملف القديم والرمز
  القديم وغياب البديل.
- **CI:** البوابة واختبارها حاجبان في `test.yml` و`release-gate.yml`،
  وتعمل محلياً عبر `check_gate_test_coverage.py --run-tests`.
- **دليل ثنائي عند flight replacement:** بناء ARM حقيقي ثم `nm -C` يجب
  ألا يعرض الرموز المحظورة؛ فحص السجل البنيوي لا يحل محل هذا الدليل.

#### Anti-patterns

```cpp
// خطأ: API جديد، لكن التنفيذ القديم ما زال هو الحقيقة.
NewBindings build(const NewPackages& packages) {
    OldMission old = translate(packages);
    return build_legacy(old);
}

// خطأ: المسار القديم محفوظ خلف راية غير مستخدمة.
#if NEW_PATH
run_new();
#else
run_old();
#endif

// صحيح: التنفيذ يستهلك العقد الجديد مباشرة، والقديم غير موجود.
NewBindings build(const NewPackages& packages) {
    return compose_from_signed_domains(packages);
}
```

#### العلاقة بالقواعد الأخرى

| Rule | العلاقة |
| --- | --- |
| **#15** | السبب الجذري ليس كِبر diff، بل غياب عقد إغلاق يفرض حذف المستبدل. |
| **#24** | #24 تنظّم فترة deprecation؛ #120 تفرض الإزالة الفعلية عند نهايتها وتمنع إعلان الإغلاق قبلها. |
| **#44** | #44 تكشف dead/unreachable code محلياً؛ #120 تكشف مساراً قديماً قابلاً للوصول أو مبنياً عمدًا بجانب البديل. |
| **#59** | بوابة الإغلاق نفسها لها اختبارات عدائية. |
| **#61** | القاعدة عامة على كل replacement surface، لا على حادثة المهمة فقط. |
| **#87/#96** | الوصول الرأسي لا يثبت زوال المسار الموازي؛ دليل الإغلاق يكمله. |

#### F120 fault class

| F# | الفئة | الحارس |
| --- | --- | --- |
| F120 | Additive replacement: بديل جديد يمر عبر القديم، أو يبقي القديم ورايته ومصادره واختباراته في build graph ثم يُعلن مكتملاً. | Rule #120 + replacement closure registry + source/build/symbol negative evidence. |

---
