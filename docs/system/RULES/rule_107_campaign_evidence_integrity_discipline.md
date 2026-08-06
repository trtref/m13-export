> Rule #107 — Campaign Evidence Integrity Discipline (Machine-Gated Capture Validation)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #107 — Campaign Evidence Integrity Discipline (Machine-Gated Capture Validation)

> **«لا verdict بدون evidence مُثبَتة. أداة الحملة تفشل ميكانيكياً إذا كان
> الطلب ناقصاً، أو baseline لا يطابق B00، أو GNC Current مفقوداً، أو Cinema
> evidence مفقودة. غياب دليل إلزامي يجعل الحالة `PARTIAL` ولا يجوز تحويلها
> إلى `COMPLETE` بالوصف اليدوي.»**

#### الشروط الإلزامية

1. طلب الحملة يحفظ مدخلاته الفعلية، ومنها `dt` و`launch_pitch_deg`; bare
   preset ليس دليلاً كافياً.
2. Baseline المسمّى B00 يطابق KPIs المرجعية ضمن 1% قبل المقارنة.
3. غياب GNC Current يمنع verdict كامل ويجعل الحالة `PARTIAL`.
4. غياب `cinema_visual.json` يمنع اكتمال حزمة الأدلة المرئية.
5. كل verdict يشير إلى artifact قابل لإعادة الفحص، لا إلى وصف جلسة فقط.

#### الإنفاذ

- التحقق يتم داخل أداة capture نفسها قبل كتابة verdict.
- الفشل يكون fail-loud ويذكر الدليل الناقص أو الانحراف المقاس.
- تقارير التنفيذ والإغلاق الناتجة تُسجل في `PENDING_PLAN.md` فقط وفق Rule #11.

#### السؤال 107 في الـchecklist

**Campaign Evidence Integrity (Rule #107)** — هل الطلب كامل؟ هل baseline هو
B00 فعلاً؟ هل GNC Current وCinema evidence موجودتان؟ هل الأداة نفسها تمنع
`COMPLETE` عند غياب أي دليل، أم يعتمد الحكم على وصف يدوي؟
