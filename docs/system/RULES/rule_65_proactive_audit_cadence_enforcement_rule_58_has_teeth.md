> Rule #65 — Proactive Audit Cadence Enforcement (Rule #58 Has Teeth)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #65 — Proactive Audit Cadence Enforcement (Rule #58 Has Teeth)

> أُسِّسَت **2026-06-04** بَعد rule-system audit كَشَفَ أنّ Rule #58 (meta-audit) founded اليَوم لَكِنّ `tools/check_rule_system_audit_freshness.py` advisory فَقَط (continue-on-error). الـ "monthly minimum" مَكتوبَة لَكِنّ لا CI gate يَفرِضها. النَتيجَة: الـ rule system قَد لا يُراجَع أَبَداً بَعد الـ founding entry.

#### القاعِدَة في سَطر واحِد

> **«`tools/check_rule_system_audit_freshness.py` يَتَحَوَّل مِن advisory إلى **blocking** بَعد 30 يَوم بِلا audit entry جَديد في `RULE_SYSTEM_AUDIT.yaml`. كُلّ release-gate (J-RX.Y.0 tag) يَتَطَلَّب: «آخِر audit entry تَاريخه ≤ 30 يَوم». الـ audit cadence يَتَكامَل مَع Rule #60 (advisory sunset) — كُلّ audit يَجِب أن يَعُدّ الـ advisory rules وَ يَتَحَقَّق مِن deadline progression.»**

> **تقوية 2026-07-31:** cadence بلا outcomes قابلة للقياس يمكن أن تتحول
> إلى طقس. لذلك `check_rule_system_audit_outcomes.py` حاجبة مع freshness:
> لا finding بلا هوية/مالك/موعد، لا closure بلا gate+test، لا حذف أو إعادة
> كتابة للتاريخ، ولا إصدار مع critical/high مفتوحة.

#### الـ 3 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| > 30 يَوم بِلا audit جَديد | CI fail (blocking)، رِسالَة: «آخِر Rule #58 audit تَاريخه YYYY-MM-DD. Run audit cycle now (template: `docs/templates/rule_system_audit.md`)» |
| Release-gate (tag) | يَتَطَلَّب audit ≤ 30 يَوم. لا release بِدون audit حَديث |
| Audit يَجِب أن يَتَضَمَّن | (1) findings_count + bucket breakdown، (2) advisory rules progression (Rule #60)، (3) universal scope progression (Rule #61)، (4) gate test coverage progression (Rule #59) |

#### Enforcement

- **`tools/check_rule_system_audit_freshness.py --check`** ✅ BLOCKING (closure ثُنائيّ المَرحَلَة):
 - **Phase 1a — CI invocation flip** (J-R7.RULE60.FLIP-PHASE1، 2026-06-05): الـ `.github/workflows/test.yml` يَستَدعي `--check` بَدَل `--report` + يُزيل `continue-on-error: true`
 - **Phase 1b — Script behavior fix** (J-R7.RULE58.BLOCKING، 2026-06-05): الـ `--check` mode في الـ script نَفسه refactored لِيَرجِع exit 1 على stale/missing (الـ pre-fix كانَ يَرجِع 0 دائماً — الـ flip كانَ cosmetic، لا أَسنان) + extracted `compute_freshness()` كَ pure function لِلـ testability + 24 unit test في `tools/tests/test_check_rule_system_audit_freshness.py` (Rule #59-compliant: 11 pure-function + 13 CLI subprocess including positive/negative/edge/json/live-smoke)
- **`tools/check_rule_system_audit_outcomes.py --check`** ✅ BLOCKING:
  schema v3، count/bucket reconciliation، fixed SLA، indexed sessions،
  gate+test resolution evidence، cluster disposition، legacy SHA، وtrusted
  Git baseline monotonicity. بوضع `--release-mode` يمنع critical/high
  المفتوحة، وهو موصول في release-tag وcert-pack signing.
- **Template جَديدَة** `docs/templates/rule_system_audit.md` — يُسَهِّل كِتابَة audit entry جَديد
- **Audit checklist mandatory items**:
 - [ ] Findings count + classification (structural/semantic/workflow)
 - [ ] Advisory rules: how many advanced (rule + deadline progress)?
 - [ ] Universal scope rules: coverage progression?
 - [ ] Gate test coverage: new gates with tests? Legacy backfill progress?
 - [ ] Proposed rules (if any new defect cluster ≥ 3 instances)

#### F65 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F65 | Rule-system staleness (Rule #58 founded لَكِنّ never re-audited → الـ rule system blind to new defect classes → الـ same reactive-burst pattern → الـ system maturity stagnates) | Rule #65 `check_rule_system_audit_freshness.py` BLOCKING + 30-day cap + release-gate audit-freshness check + mandatory checklist items |

#### السُؤال 58 في الـ checklist

**Proactive audit cadence** — هَل آخِر `RULE_SYSTEM_AUDIT.yaml` entry تَاريخه ≤ 30 يَوم؟ هَل الـ audit شَمَلَ progression check لِلـ Rules #59/#60/#61؟ هَل release-gate يَفرِض audit freshness؟ هَل أَيّ defect cluster ≥ 3 بِدون proposed rule في الـ audit؟

---
