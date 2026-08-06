> Rule #103 — Mode-Invariant Domain Surface Discipline
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #103 — Mode-Invariant Domain Surface Discipline

> أُسِّسَت **2026-06-30** بعد ملاحظة المستخدم في واجهة كتالوج الصواريخ: `canonical family` ظهر كـ dropdown مغلق في وضع catalog-reference. السؤال كشف فجوة أعمق: لماذا يتغيّر شكل حقيقة domain بين locked/fork/edit كأنّ لكل وضع واجهة مستقلة؟
>

> **«حقائق الـ domain التي تمثل identity / provenance / classification / source / readiness / signed artifact status يجب أن تملك تمثيلاً أساسياً واحداً عبر locked / catalog-reference / signed / fork / edit. الوضع يغيّر الأفعال المتاحة فقط، لا يبدّل معنى السطح ولا يحوّل الحقيقة إلى control مختلف.»**
>

#### جوهر القاعدة

الـ mode ليس product مختلفاً. هو permission/state فوق نفس الحقيقة. إذا كان الشيء “هوية” أو “نَسَب مصدر” أو “تصنيف” أو “حالة ختم”، فتمثيله الأساسي يجب أن يبقى نفس السطح الدلالي في كل الأوضاع. في وضع editable تظهر action صريحة مثل `Change` أو `Refine`. في وضع locked تظهر نفس الحقيقة مع action غير متاحة أو `Fork to edit`. لا يتحول السطح إلى dropdown في fork وإلى disabled dropdown في locked وإلى label في signed.

#### التصنيف الإلزامي للسطح

قبل تصميم أي سطح operator-facing في DAL >= B أو DAL D critical، صنّفه كواحد من:

- `domain_fact`: هوية، مصدر، تصنيف، provenance، signed/locked status، validation level، result identity.
- `operator_command`: فعل يغيّر الحالة أو يطلق workflow.
- `tunable_parameter`: قيمة هندسية أو إعداد تشغيل قابل للضبط.

Rule #103 تطبق مباشرة على `domain_fact`. لا تستخدم widget تحرير كتمثيل أساسي لحقيقة domain. إذا احتجت التغيير، افصل الحقيقة عن فعل التغيير.

#### الممنوع

- `domain_fact` يظهر كـ enabled `<select>` في fork، وdisabled `<select>` في locked، وlabel في signed.
- استخدام `disabled` form control كبديل عن read-only domain display.
- إنشاء components منفصلة لكل mode تحمل labels أو semantics مختلفة لنفس الحقيقة.
- اختيار widget بناءً على نوع الـ schema فقط (`enum => dropdown`) من دون سؤال: هل هذا field حقيقة domain أم parameter؟
- جعل locked mode يبدو كواجهة مكسورة أو ناقصة بدلاً من نفس surface مع actions محجوبة.

#### النمط الصحيح

- اعرض الحقيقة في component ثابت مثل `DomainIdentityRow` أو `ProvenanceFactRow`.
- اربط كل الأوضاع بنفس `label`, `value`, `source`, و`testid` الدلالي.
- اجعل التغيير command منفصلاً: `Change family`, `Refine classification`, `Fork to edit`.
- في locked/catalog-reference/signed: أخفِ action أو عطّلها مع سبب واضح، لكن لا تغيّر تمثيل الحقيقة.
- في fork/edit: أظهر نفس الحقيقة ومعها action التغيير، لا تجعل control التعديل هو الحقيقة نفسها.

#### اختبار إلزامي

أي سطح `domain_fact` جديد أو مُعاد تصميمه يجب أن يملك `mode_surface_contract_test` أو اختباراً مكافئاً يثبت:

- locked/fork/edit يعرضون نفس surface semantic لنفس الحقيقة.
- النص أو الـ accessible name والقيمة الأساسية لا ينجرفان بين الأوضاع.
- الاختلاف الوحيد هو action availability أو disclosure، لا representation.
- لا يوجد disabled select كـ read-only display لحقيقة identity/provenance/classification.

#### العلاقة مع القواعد الأخرى

- Rule #94 يمنع UI يربك قرار المشغّل؛ Rule #103 تضيف invariant: لا تقسّم الواجهة دلالياً حسب mode.
- Rule #102 يحرس معنى الاسم/الclaim؛ Rule #103 يحرس ثبات تمثيل نفس المعنى عبر الأوضاع.
- Rule #47 يفرّق audience للـ backend field؛ Rule #103 تفرّق نوع السطح: fact أم command أم tunable.
- Rule #36 وRule #88 يحرسان provenance/source display؛ Rule #103 تمنع drift في شكل هذا العرض بين locked وfork.
- Rule #23 يمنع نسخ components متعددة تنجرف؛ Rule #103 تجعل shared domain-surface component هو الافتراض.
- Rule #15 يرفض علاج العرض كحالة خاصة لو كان الأصل هو خلط fact مع edit control.

#### Pattern Reference

- **founding anti-pattern**: `web/src/views/stage1/identity/IdentityFamilyPicker.vue` عرض `canonical family` كـ `<select>` مع `:disabled="isSigned"` في مسار catalog-reference. السلوك كان يمنع التعديل، لكنه جعل الحقيقة تبدو كـ dropdown مغلق بدلاً من identity surface قابلة للتصفح.
- **corrected mental model**: `canonical family` حقيقة domain. تمثيلها الأساسي صف هوية ثابت؛ تغييرها فعل صريح يظهر فقط عند السماح بالتحرير.

#### F103

| Fault | الوصف | الحارس |
| --- | --- | --- |
| F103 | Mode-split domain surface drift: نفس الحقيقة تظهر كأداة مختلفة في locked/fork/edit، فيفهم المشغّل أنّ لكل mode واجهة مستقلة أو معنى مختلف. | Rule #103 + shared domain-surface component + mode_surface_contract_test |

#### السُؤال 103 في الـ checklist

**Mode-Invariant Domain Surface (Rule #103)** — لكل identity/provenance/classification/source/status surface: هل التمثيل الأساسي واحد عبر locked/fork/edit؟ هل الـ mode يغيّر actions فقط؟ هل أي enum-domain fact عُرض كـ disabled dropdown بدلاً من read-only fact row؟ هل توجد tests تقارن surface semantics عبر modes؟ السؤال الحاسم: «لو رآها المستخدم في وضعين مختلفين، هل يفهم أنها نفس الحقيقة مع صلاحيات مختلفة، أم يظن أنها واجهتان مستقلتان؟»

---
