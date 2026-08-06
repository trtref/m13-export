> Rule #113 — Catalog-to-UI Semantic Reach Discipline
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #113 — Catalog-to-UI Semantic Reach Discipline

> أُسِّسَت **2026-07-16** بعد اكتشاف أن إضافة `aero.damping_units` اللازمة لمطابقة Raj الفيزيائية كان يمكن أن تُغلق عند YAML/JSON → parser → runtime فقط، بينما صفحة Aerodynamics لا تعرض للمشغّل هل مشتقات التخميد `per_degree` أم `per_radian`. Rule #98 تتوقف صراحة قبل frontend، وRule #49 تحرس exported functions لا catalog fields، وRule #47 تحرس Pydantic audience لا YAML/CSV semantics؛ لذلك بقي catalog→UI بلا حارس مباشر.
>

> **«كل catalog field يغيّر الفيزياء أو التحكم أو تفسير جدول يجب أن يصل في نفس التغيير إلى schema → typed parser → runtime consumer → API → UI في نفس card/row التي تعرض القيمة المتأثرة، مع effective value + source (`catalog | default | custom`) + per-stage identity. إن كان operator-authorable فله control وround-trip؛ وإن كان reference-locked فيظهر read-only. غياب UI أو source أو stage identity = blocker، ولا يجوز إظهار ready/green أو إغلاق الجلسة.»**
>

#### الشروط الإلزامية

1. كل field جديد في rocket/mission/GNC catalog يحمل تصنيف `operator_authorable | operator_visible | internal_only` في `docs/system/CATALOG_UI_REACH.yaml`; لا `internal_only` لحقل يغيّر معنى رقم/جدول يراه المشغّل.
2. `operator_visible` يصل عبر response typed إلى component فعلي، ويُعرض بجانب الجدول/القيمة لا في banner بعيد، مع unit/convention/effective source وstage/configuration (تكامل Rule #88).
3. `operator_authorable` يضيف control صريحاً + persistence round-trip + backend validation + runtime influence test بقيمة non-default؛ لا UI-only state ولا parser-only field.
4. default لا يُخفى بغياب key: الواجهة تعرض `per_radian · default` أو النظير بوضوح. override يعرض `custom`، والكاتلوج يعرض `catalog`.
5. field يغيّر interpretation لملف CSV (units/sign/reference frame/normalization) يُعرض داخل بطاقة ذلك الملف بالذات، ويمنع Apply/green إذا كانت الدلالة مفقودة أو غير صالحة.
6. اختبار الإغلاق الأدنى: parser/schema test + runtime A→B→A influence + API parity + Vue mount/e2e يثبت non-default value/source/stage؛ test fixture وحده لا يُعد UI reach.

#### الإنفاذ

- `docs/system/CATALOG_UI_REACH.yaml`: يسجل `catalog_path`, `audience`, `parser_field`, `runtime_consumer`, `api_field`, `ui_component`, `display_region`, `source_field`, `stage_binding`, و`tests`.
- gate `tools/check_catalog_ui_reach.py --check` (يُبنى مع أول registry slice) يرفض entry ناقصة أو component/test غير موجود؛ أي gap مؤقت يسجل في `MOCK_DEBT.yaml` بموعد إزالة، ولا يسمح بالأخضر.
- Session تلمس catalog schema/parser لا تُغلق حتى يذكر closure: Rule #98 runtime reach + Rule #99 influence + Rule #113 UI semantic reach.

#### العلاقة مع القواعد الأخرى

- **#98/#99/#111** تثبت أن catalog field يصل ويؤثر ويحافظ على كامل مجاله؛ **#113** تثبت أن المشغّل يراه ويفهم دلالته.
- **#47/#49** تحرسان backend/API surfaces العامة؛ **#113** تضيف field-level catalog→UI chain.
- **#36/#88** تحرسان provenance وقرب disclosure؛ **#113** تفرضهما على units/conventions/source لكل catalog table.
- **#1/#3/#16** تمنع vaporware وتثبت backend-first/runtime reach للـoverride الذي ينشئه المشغّل.

#### F113

| Fault | الوصف | الحارس |
| --- | --- | --- |
| F113 | Catalog semantics hidden from operator: field صحيح في YAML/runtime لكنه غائب عن UI أو ظاهر بلا effective source/stage، فيفسر المشغّل الجدول بوحدة/مرجع خاطئ ويظن أن green تعني parity. | Rule #113 registry + API/UI typed chain + inline source/unit/stage display + non-default mount/e2e + ready/green blocker |

#### السُؤال 113 في الـ checklist

**Catalog-to-UI Semantic Reach (Rule #113)** — لكل catalog field لمسته الجلسة: هل يغيّر physics/control/table interpretation؟ أين effective value في API؟ أين يراه المشغّل في نفس card؟ هل source وstage ظاهران؟ إن كان قابلًا للتعديل، هل round-trip وA→B→A مثبتان بقيمة non-default؟ هل green يتوقف عند غيابه؟ السؤال الحاسم: «لو تغيّرت هذه الوحدة في الكاتلوج اليوم، هل سيرى المشغّل التغيير في مكان الجدول نفسه قبل تشغيله؟»

---
