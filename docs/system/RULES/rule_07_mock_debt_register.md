> Rule #7 — Mock Debt Register
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #7 — Mock Debt Register

كُلّ `_MOCK_MODE` أو stub أو fake حيّ له entry نشطة تحمل `id` و`kind`
و`status` و`owner` و`remove_by_session` و`blocker` و`rationale`. لا يجوز
ادّعاء اكتمال feature بينما دينها النشط باقٍ.

#### المصدر السلطوي

- `docs/system/MOCK_DEBT.yaml` بيان schema v2 صغير؛ ليس مكان الإدخالات.
- الإدخالات النشطة في `docs/system/mock_debt/active/*.yaml`.
- التاريخ المغلق في `docs/system/mock_debt/archive/*.yaml` ولا يدخل افتراضيًا
  في قرارات waiver أو reachability.
- `docs/system/mock_debt/SUMMARY.md` عرض مراجعة بشرية مولّد، وليس مصدر حقيقة.
- كل مستهلك Python يستعمل `tools/mock_debt_registry.py`. القراءة المباشرة
  للبيان أو لشظية منفردة ممنوعة لأنها تتجاوز فحص البصمة ودلالة lifecycle.

#### حدود المراجعة والإنفاذ

- حجم البيان ≤ 64 KiB، وحجم كل شظية ≤ 256 KiB، وإجمالي البيان والشظايا
  والملخص ≤ 4 MiB.
- عدد الدين النشط ≤ الحد المعلن (حاليًا 300)؛ بلوغه يتطلب إغلاق الدين أو
  schema bump ومراجعة صريحة، لا رفع السقف بصمت.
- الأرشيف ≤ 2000 entry؛ تجاوزه يتطلب ترحيلًا مضغوطًا/مفهرسًا ومراجعًا،
  فلا تتحول الشظايا المحدودة منفردة إلى نمو كلي بلا سقف.
- جميع الـIDs فريدة عالميًا عبر active + archive، والـkinds/statuses مغلقة
  حسب taxonomy البيان.
- كل شظية مربوطة في البيان بـSHA-256 وعدد bytes وعدد entries؛ أي اختلاف يفشل.
- `python3 tools/check_mock_debt_registry.py --check` يفرض البنية والحدود
  والتصنيف والتفرّد والبصمات وحداثة الملخص ومنع المستهلكين المباشرين.
- `python3 tools/scan_mock_debt.py --check` يطابق أنماط mock الحية مع الدين
  النشط؛ التاريخ المغلق لا يمنح waiver.

#### الترحيل

أي تغيير schema يحتاج `tools/migrate_mock_debt_v<N>_to_v<N+1>.py` حتميًا
مع حفظ عدد الإدخالات وبصمة المصدر وحلّ أي ID مكرر باسم تاريخي صريح. لا تُنقل
closed entries إلى active، ولا تُخفى الحقول القديمة الناقصة؛ تسجل في
`migration_incomplete_fields` مع جلسة إغلاق معلنة.
