# Workflow & Communication

> المصدر السلطوي لتفاصيل سير العمل والتواصل المنقولة من `AGENTS.md`.
> هذه إرشادات تشغيلية ما لم تُربط ببوابة آلية صريحة.

## 3. Workflow & Communication

### Bug fixing

- minimal upstream fixes
- root cause قَبل implementation
- single-line عِندَما يَكفي

### Planning

- succinct plan لِلـ non-trivial
- خُطوة واحِدة `in_progress`
- تَحديث بَعد constraints جَديدة
- progress notes خَفيفة، تَجَنُّب `.md` مُتَكَرِّرة

### Testing

- tests قَبل أَو مَع implementation
- لا حَذف/إضعاف بِدون توجيه صَريح
- Playwright + unit tests للـ verification
- أَوامِر copy-pastable لَمّا لا أَستَطيع التَنفيذ

### Communication style

- Markdown، terse and direct
- بِدون phrases تَأكيديّة (لا “أَنتَ مُحِقّ” / “فِكرة عَظيمة”)
- Code style: لا تُضَف/تُحذَف comments إلا بِطَلب صَريح
- Citations بِصيغة `@/absolute/path:line-range`
- Lists: bullets قَصيرة، عَناوين bold
- Tools: parallel للـ independent calls، sequential للـ dependent
- Code search: `code_search` كَ first step، ثُمّ classical search

### Slash commands

- `/review` — code review (bugs، security، improvements)
- `/rocket_brief` — Rocket Brief، فَهم الصاروخ فيزيائيّاً قَبل اختيار مسار/تحكم

> ملاحَظَة: الـ `/tsan` / `/watchdog` / `/thermal` workflows القَديمَة أُزيلَت
(2026-06-02، J-R7.NO-ANDROID). كانَت تَعتَمِد عَلى مَشروع AndroidApp
خارِجيّ (`com.ardophone.px4v17` + Gradle + adb shell) لا يَخُصّ JIHAD.
الـ JIHAD-native sanitizer testing يَتِمّ مُباشَرَةً عَبر:
`cd core_cpp && cmake .. -DJIHAD_SANITIZER=thread && cmake --build . && ctest -R thread`.
>

### Sandbox Philosophy (R7.34، 2026-05-24)

> أُسِّسَت في R7.34 بَعد طَلَب صَريح مِن المُستَخدِم: «أُريد خيار أن يَكون لي الحُرّيَّة في تَغيير أَيّ جُزئيَّة مَهما كانَت لِأَرى كَيف سَيَتَصَرَّف الصاروخ».
>

الـ wizard (Stage 1 + Stage 4 Verify) يَعمَل في وَضع **sandbox مَفتوح + شَفّاف + قابِل لِلتَراجُع** افتِراضياً، لَيس وَضع **guarded editing**. الـ 3 مَبادِئ:

1. **كُلّ شَيء editable دائماً** — لا أَقفال، لا confirm dialogs، لا “هَل أَنتَ مُتَأَكِّد؟”. الاستِثناء الوَحيد: signed drafts (`signed_at != null` تَبقى مُجَمَّدَة).
2. **كُلّ تَغيير مَرئيّ بِوُضوح** — كُلّ حَقل عُدِّل عَن baseline يَحمِل `<ModifiedBadge>` (6px amber dot) + tooltip بِالقيمَة الأَصليَّة + زِرّ ↺ Revert.
3. **التَراجُع سَهل وَ مَوجود في كُلّ مَكان** — per-field revert، per-page Reset، per-wizard Reset all.

#### Default vs strict mode (Rule #18 + #32 reframing)

| Mode | `RunRequest.strict_physics_check` | Rule #18 / #32 violation |
| --- | --- | --- |
| **Sandbox (default)** | `false` | Run proceeds, violation surfaces in `response.warnings[]`, UI shows amber banner |
| **Strict (cert pipeline)** | `true` | Run rejected with HTTP 422 (pre-R7.34 behavior) |

السَبَب: الـ user يَكتَشِف فيزياء الصاروخ عَبر التَجرِبَة، لا عَبر مُحاوَلَة تَخمين ما يَقبَله النِظام. الـ certification pipeline يُفَعِّل strict mode صَراحَةً لِلـ release-gate.

#### Scenarios resource

الـ wizard draft الواحِد لا يَكفي لِلـ “what-if” tradeoffs. R7.34 يُضيف `/api/scenarios` كَ first-class resource:

- Save → name + notes + 3-tuple `(vehicleDraft, missionDraft, gncDraft)`
- Library → `/scenarios` view لِلـ browse/duplicate/delete
- Compare → Stage 4.6 لِـ side-by-side overlay (2-4 scenarios، acceptance metrics table)

#### CI gates (R7.34 enforcement)

- `tools/check_sandbox_schema_parity.py` — Scenario + RunWarning TS↔︎Py field parity (Rule #14)
- `tools/check_warning_not_block_rules.py` — مَنع regression لِـ `raise HTTPException(422)` في Rule #18/#32 paths (Rule #13 cross-reference)
- Both wired in `.github/workflows/test.yml` blocking

#### Backward compatibility

- Drafts قَديمَة بِدون `cloneSource` → `baseline = freshVehicleDraft()` (كُلّ حَقل يُعتَبَر “modified”)
- Pre-R7.34 API clients → `strict_physics_check` defaults to `false`، الـ extra `warnings` field يُتَجاهَل
- Pre-R7.34 tests الَّتي تَتَوَقَّع 422 على Rule #18 → مُحَدَّثَة في J-R7.34.5 لِتَستَخدِم `strict_physics_check=True`
- لا schema bump، لا migration، 0 breaking changes

---
