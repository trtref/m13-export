> Rule #59 — Test-the-Tester Discipline (CI Gates Must Have Their Own Tests)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #59 — Test-the-Tester Discipline (CI Gates Must Have Their Own Tests)

> أُسِّسَت **2026-06-04** بَعد rule-system audit (J-R7.RULE-SYSTEM-PHASE1) كَشَفَ أنّ **65/80 = 81% مِن CI gates بِلا unit tests خاصَّة بِها**. الـ system يَفرِض على كُلّ algorithm DAL ≥ B أن يَكون لَه adversarial test (Rule #12) + baseline anchor (Rule #19) + Liskov contract test (Rule #30)، لَكِنّ الـ CI gates نَفسها (الَّتي تَحرُس كُلّ هذه الـ rules) **بِلا tests**. الـ gate قَد يَكون buggy (false-negative)، الـ commits تَمُرّ بِلا كَشف، وَ لا أَحَد يَكتَشِف لِأنّ «الـ gate أَخضَر».

#### القاعِدَة في سَطر واحِد

> **«كُلّ `tools/check_*.py`، بِما فيه `check_gate_test_coverage.py`
> نَفسه، يَجِب أن يَملِك ≥5 اختبارات pytest قابلة للجمع والتنفيذ. لا يكفي
> اسم `test_*`: كل اختبار معدود يَجِب أن يُنفّذ كوداً ويحوي oracle غير
> شكلي، واختبارات مستقلة يَجِب أن تثبت negative + positive + edge +
> live-repo smoke. إذا كانت البوابة تُنفّذ allow-list/waiver فعلياً يُضاف
> exemption test مستقل. أي دور ناقص أو اختبار `pass`/tautology أو mapping
> stale = blocker، ولا يمنح `MOCK_DEBT` إعفاءً.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Session تُضيف `tools/check_*.py` جَديد | يَجِب إنشاء `test_check_<name>.py` في `tools/tests/` أو `py_glue/tests/` بِـ ≥5 اختبارات substantive في نَفس التغيير. |
| Test cases مُتَطَلَّبَة | أربعة أدوار مستقلة دائماً: negative + positive + edge + live smoke. exemption دور خامس إلزامي فقط عندما تكشف AST سطح allow-list/waiver تنفيذي. يبقى الحد العددي ≥5 حتى إن لم ينطبق exemption. |
| معنى substantive | الاختبار يحوي استدعاءً تنفيذياً وoracle غير ثابت. `pass`، `...`، `assert True`، literal/self tautology لا تُحتسب. الدوال nested لا تُحتسب لأن pytest لا يجمعها؛ methods داخل `Test*` تُحتسب. |
| أسماء legacy غير القياسية | تُربط بأدوارها عبر exact pytest node في `GATE_TEST_ROLE_OVERRIDES.yaml`. الـmapping لا يعفي الفحص البنيوي، ولا يجوز إعادة test واحد لدورين. |
| Legacy debt | أُغلق نهائياً في 2026-07-31، ومع بوابتي MOCK_DEBT وRule #58 outcomes صار القياس الحالي 171/171 بوابة مطابقة و0 tracked legacy. أي entry مفتوح لاحقاً يبقى تشخيصاً لكنه **blocking** ولا يمر تحت `--check`. |
| ادّعاء «session complete» تُضيف gate | closure note يُؤَكِّد نتيجة `--check` و`--run-tests`. لا session تُغلَق بدليل static غير منفّذ. |

#### Anti-patterns

```python
# ❌ النَمَط 1: gate جَديد بِلا test (founding pattern في 65 من الـ 80 gates)
# tools/check_my_new_pattern.py — exists
# tools/tests/test_check_my_new_pattern.py — DOES NOT EXIST
# CI runs the gate, exit 0 = green. But is the gate actually correct? Nobody knows.

# ❌ النَمَط 2: test يَفحَص الـ gate بِـ smoke فَقَط (لا negative)
def test_gate_runs():
    result = subprocess.run(["python", "tools/check_foo.py"])
    assert result.returncode == 0
# ← هذا smoke test، لا يُؤَكِّد الـ gate يَكشِف الـ violations الَّتي يَدَّعي

# ❌ النَمَط 3: test يَفحَص code-path واحِد فَقَط
def test_gate_rejects_obvious():
    assert gate.check("obvious_bad") is False
# ← لا تَفحَص الـ allow-list، edge cases، malformed input

# ❌ النَمَط 4: خمسة أسماء شكلية
def test_negative(): pass
def test_positive(): assert True
def test_edge(): assert 1 == 1
def test_smoke_live_repo(): assert result == result
def test_extra(): ...
# ← العدد خمسة، لكن الدليل صفر؛ الفاحص يرفضها كـ quality_gap

# ✅ النَمَط الصَحيح: 5 cases minimum
def test_negative_violation_detected():
    assert gate.check(fixture_with_violation) != 0
def test_positive_legitimate_passes():
    assert gate.check(clean_fixture) == 0
def test_exemption_declared_exception_is_exact():
    assert gate.check(exempt_fixture) == 0
def test_edge_malformed_input_fails_closed():
    with pytest.raises(GateSchemaError):
        gate.load(malformed_fixture)
def test_smoke_live_repo_no_unexpected_violations():
    assert gate.check(REPO_ROOT) == 0
```

#### Pattern Reference

- `tools/tests/test_check_gate_test_coverage.py` (البرهان العدائي للـmeta-gate)
- `tools/tests/test_check_ui_surface_reach.py` (14 unit tests — exemplar)
- `tools/tests/test_check_quantity_handoff.py` (~12 tests)
- `tools/tests/test_check_param_audience.py` (~8 tests)
- `docs/system/GATE_TEST_ROLE_OVERRIDES.yaml` (exact legacy role bindings،
  closed taxonomy، لا waivers)

#### Enforcement

- **`tools/check_gate_test_coverage.py --check`**:
 1. يَسرد كل `tools/check_*.py`، والـmeta-gate نفسه ليس مستثنى.
 2. يجمع module tests و`Test*` class methods فقط من `tools/tests/` و
    `py_glue/tests/`، ويستبعد nested functions.
 3. يرفض الاختبارات بلا executable call + non-trivial oracle.
 4. يطابق أدواراً مستقلة من أسماء/docstrings مقيدة بتصنيف مغلق، أو exact
    node overrides مُتحقّق منها fail-closed.
 5. يكشف وجود exemption surface من AST التنفيذية لا من comments، ويطلب
    له دليلاً مستقلاً.
 6. يفشل على orphan أو tracked legacy أو semantic quality gap أو registry
    configuration error.
- **`--run-tests`**: لا يكتفي بالتحليل الساكن؛ يشغّل كل evidence module
  المطابق في الجذرين، ومُوصّل في GitHub CI و`tools/local_ci.sh`.
- **إغلاق الدَّين 2026-07-31**: أضيفت 50 حالة للبوابات العشر الأخيرة،
  ثم أضيف حارسا MOCK_DEBT وRule #58 outcomes بأدلتهما؛ الناتج الحالي
  171/171 `ok`، و0 orphan، و0 tracked legacy، و0 quality gap.

#### F59 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F59 | Untested أو superficially-tested CI gate: خمسة أسماء/tautologies تُنتج أخضر كاذباً، أو كل الحالات تختبر المسار نفسه، أو الدليل static لا يُنفّذ. | `check_gate_test_coverage.py --check` semantic roles + substantive-oracle guard + exact override validation + self-inclusion + debt non-amnesty، ثم `--run-tests` لكل evidence modules في CI. |

#### السُؤال 52 في الـ checklist

**Test-the-tester** — هَل كُلّ `tools/check_*.py`، بما فيه الـmeta-gate،
له ≥5 اختبارات substantive؟ هل negative/positive/edge/smoke أدلة مستقلة،
وexemption مستقل عندما ينطبق؟ هل `--check` و`--run-tests` يجتازان؟ هل
عدادات orphan/tracked/quality/config كلها صفر؟

---
