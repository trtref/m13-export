> Rule #11 — Session Closure Discipline (Plan-as-Code)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.
> Session records never live here.

### Rule #11 — Session Closure Discipline (Plan-as-Code)

<!-- SESSION_CLOSURE_TARGET: PENDING_PLAN.md -->

> `PENDING_PLAN.md` هو **مصدر الحالة النشطة** لا السجلّ التاريخي. يجب أن
> يجيب سريعاً عن: ما المفتوح الآن؟ ما المانع؟ وما الخطوة التالية؟ حجمه
> الأقصى `10 KiB` ويحمل سجل جلسة حالية واحداً لا يتجاوز `2 KiB`.
> سجلات الإغلاق السابقة تُحفظ كملفات مستقلة مبصومة في
> `docs/system/SESSION_ARCHIVE/` ويُفهرس كل ملف في
> `docs/system/SESSION_ARCHIVE/INDEX.md`.

#### دورة الإغلاق الإلزامية

1. قبل إغلاق جلسة جديدة، إذا كانت كتلة
   `CURRENT_SESSION_RECORD_BEGIN/END` غير فارغة، شغّل:

   ```bash
   python3 tools/archive_pending_session.py --archive
   ```

   الأداة تكتب الأرشيف وفهرسه أولاً، ثم تفرغ الكتلة؛ الفشل لا يمحو المصدر.
2. حدّث صفوف الحالة النشطة فقط: `open/partial/blocked/next`. أزل وصف العمل
   المكتمل من الجدول بدل شطبه وتكديسه.
3. اكتب داخل كتلة السجل الحالية عنواناً واحداً بالشكل:
   `### J-ID — YYYY-MM-DD — STATUS`، ثم ملخص النتيجة والاختبارات والحدود.
4. شغّل `python3 tools/check_session_record_location.py --check`. لا يجوز
   ادعاء الإغلاق قبل نجاحه.

| الحالة | السلوك السلطوي |
|---|---|
| بند اكتمل | يُزال من الحالة النشطة؛ ملخصه يعيش في سجل الجلسة الحالية ثم الأرشيف |
| بند جزئي أو محجوب | يبقى بصف واحد: الحقيقة الحالية + المانع + الخطوة التالية + رابط الخطة |
| حقيقة قديمة في الأرشيف تقول `pending` | لا تعيد فتح العمل؛ يجب التحقق من الكود وGit والسجل السلطوي الخاص بالمجال |
| تصحيح سجل مؤرشف | سجل لاحق يذكر التصحيح؛ لا تعديل صامت لملف مبصوم |
| تقرير أو transcript طويل | ممنوع في `PENDING_PLAN.md`; يوضع في خطة موضوعية أو artifact ويربط به |
| سجل جلسة داخل `AGENTS.md` أو `docs/system/RULES/` | مرفوض؛ هذه الملفات للسياسة فقط |

#### الإنفاذ

- **الـguardian الحاجب:** `tools/check_session_record_location.py --check`
  يفحص حد `10 KiB`، حد السجل `2 KiB`، وجود سجل واحد، موضع سجلات
  الجلسات، وفهرس الأرشيف وبصمات SHA-256 وأحجام ملفاته.
- **أداة التدوير:** `tools/archive_pending_session.py --archive` تنشئ ملفاً
  غير قابل للاستبدال باسم التاريخ ومعرّف الجلسة، تحدّث الفهرس، ثم تفرغ
  السجل الحالي بكتابة ذرّية.
- **اختبارات Rule #59:** `tools/tests/test_check_session_record_location.py`
  و`tools/tests/test_archive_pending_session.py`.
- **F7 fault class:** plan drift/context burial — الحالة الحية تضيع بين
  ملايين بايتات الإغلاقات القديمة، أو يُفقد دليل إغلاق أثناء التقطير.
  العلاج هو active-only + archive-before-remove + hash verification.

**قالب السجل المختصر**:

```markdown
### J-ID — YYYY-MM-DD — CLOSED

- **النتيجة:** ما تغيّر وما بقي.
- **التحقق:** الاختبارات والبوابات الفعلية فقط.
- **الحدود:** HIL/عتاد/مراجعة لم تُنجز إن وُجدت.
```
