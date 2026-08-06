> Rule #61 — Universal Scope Discipline (Rules Apply Everywhere They Should)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #61 — Universal Scope Discipline (Rules Apply Everywhere They Should)

> أُسِّسَت **2026-06-04** بَعد rule-system audit كَشَفَ أنّ Rule #50 (Workflow Gate Content-Awareness) مُطَبَّق على **1/8 stages فَقَط** (Page45Review = Stage 4 Simulate). 7 ApprovalGate أُخرى — بِما فيها **burn approval** (Page85Cert = أَخطَر sign-off في النِظام، live missile launch authorization) — **بِلا validator prop**. نَفس الـ pattern في Rules #51/#52/#55: founded على instance واحِد، لَم تُعَمَّم.

#### القاعِدَة في سَطر واحِد

> **«كُلّ rule founded لِفِئَة generic (workflow gate، KPI display، wire helper، label semantic، إلخ) يَجِب أن تُسَجِّل scope coverage في `docs/system/RULE_SCOPE_COVERAGE.yaml`: `total_surfaces`, `wired_surfaces`, `pending_surfaces`. تَجاوُز 30 يَوم بِـ coverage < 100% = warning. تَجاوُز 90 يَوم = release-gate blocker. الـ founding instance لا تَعني closure — يَجِب coverage على كُلّ similar surfaces.»**

#### الـ 3 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Rule founded لِفِئَة (مَثَلاً «كُلّ workflow gate يَحوي `:validator`») | entry في `RULE_SCOPE_COVERAGE.yaml` يَعُدّ الـ surfaces (مَثَلاً 8 ApprovalGate × 8 stages = 64 cells) + wired_count |
| Session تُضيف instance جَديد | يَجِب تَوسيع الـ coverage (لا session تُضيف Stage 9 wizard بِدون `:validator` لَو Rule #50 founded) |
| Release-gate يَفحَص coverage | لِكُلّ rule بِـ scope < 100%، الـ release يَفشَل لَو لَم يَتَقَدَّم coverage عَن آخِر release |

#### Founding instances + current coverage

| Rule | Surface type | Total | Wired | Coverage |
|---|---|---|---|---|
| **#50** Workflow Gate Content | ApprovalGate instances | 8 | 1 (Page45) | **12.5%** 🔴 |
| **#51** KPI Truth Source | KPI fields يَدخُلون sign-off | ~12 (Stage 4 + 5 + 8) | 5 (Stage 4 only) | **~40%** 🟠 |
| **#52** Enum Codegen | C++ enum classes used in TS | ~17 | 3 (flight_phase + 2) | **~18%** 🔴 |
| **#55** Wire Helper Completeness | wire-helper functions | ~5 | 1 (`buildRunRequestPayload`) | **20%** 🔴 |

#### Anti-pattern (founding instance)

```vue
<!-- web/src/views/stage8/Page85Cert.vue — burn approval (most critical sign-off) -->
<ApprovalGate
  stage-id="burn"
  :payload="burn.draft"
  page-number="8.5"
  :summary="..."
  :server-sign="signBurnOnServer"
  <!-- ← NO :validator prop! Rule #50 founded but not applied here. -->
/>
```

#### Enforcement

- **Registry جَديد** `docs/system/RULE_SCOPE_COVERAGE.yaml`:

```yaml
- rule_number: 50
  surface_type: ApprovalGate
  detector_pattern: 'grep -l "<ApprovalGate" web/src/views/*/*.vue'
  required_pattern: 'grep -l ":validator" web/src/views/*/*.vue'
  total_surfaces: 8
  wired_surfaces: 1
  pending_surfaces:
    - web/src/views/stage1/Page19Review.vue
    - web/src/views/stage2/Page210Review.vue
    - ...
    - web/src/views/stage8/Page85Cert.vue   # CRITICAL: burn approval
  flip_to_full_coverage_by: 2026-09-01
  tracking_session: J-R7.RULE50-EXPAND
```

- **CI gate** `tools/check_universal_rule_scope.py` (built J-PIPELINE.RULE61.BLOCKING 2026-06-05):
 1. Reads `RULE_SCOPE_COVERAGE.yaml`
 2. Runs `detector_pattern` (counts total surfaces)
 3. Runs `required_pattern` (counts wired surfaces)
 4. Verifies match مَع الـ registry counts
 5. Tracks coverage progression release-to-release
 6. **BLOCKING (J-PIPELINE.RULE61.BLOCKING, 2026-06-05)**: لَو coverage progression تَراجَعَ أَو ثَبَتَ < 100% لِأَكثَر مِن 30 يَوم → exit 1 + CI fail
 7. **Founding-velocity gate**: لَو session تُؤَسِّس rule جَديدَة (grep `^### Rule #\d+` ضِدّ آخِر commit في AGENTS.md) بَينَما ≥ 3 rules قائِمَة بِـ coverage < 50% AND الـ rule الجَديدَة لا تَحمِل `structural_meta: true`، يَفشَل
 8. **Structural-meta exemption** (إلزاميّ لِتَجَنُّب الـ self-deadlock): rules مِن نَوع «meta-rule على rules أُخرى» — حالياً Rule #58 (self-audit) + Rule #61 (universal scope) + Rule #65 (audit cadence) + الـ Rule #87 (pipeline chain integrity) — مُستَثناة مِن الـ founding-velocity gate لِأنّها تَحرُس الـ rule system نَفسها. الـ list مَحفوظَة في `RULE_SCOPE_COVERAGE.yaml::structural_meta_rules` block

> **«تَوسيع (J-PIPELINE.RULE61.BLOCKING 2026-06-05)**: الـ gate يَتَحَوَّل مِن advisory إلى blocking بَعد 60 يَوماً مِن founding rule. تَجاوُز 90 يَوماً بِـ coverage < 100% = release-gate blocker. الـ founding-velocity gate يَكسِر الـ pattern «founding velocity > closure velocity» الَّذي اكتُشِفَ في 24-ساعَة sweep (2026-06-04→05: Rules #82-#87 = 6 rules في يَومَيْن، 4 wider sweeps لَم تُغلَق بَعد). الـ **structural-meta exemption** يَمنَع الـ rule نَفسها مِن التَسَبُّب في self-deadlock — الـ meta-rules الَّتي تَحرُس الـ rule system لا تَخضَع لِفَحص الـ coverage الَّتي تَفرِضه على غَيرها.»**

#### F61 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F61 | Founding-instance-only scope (rule مَكتوبَة على 1 instance، 7 instances أُخرى نَفس النَوع نَفس الـ pattern → false sense of coverage، أَخطَر instance — burn approval — بِلا حِمايَة) | Rule #61 `tools/check_universal_rule_scope.py` + `docs/system/RULE_SCOPE_COVERAGE.yaml` + release-gate coverage progression check |

#### السُؤال 54 في الـ checklist

**Universal scope** — هَل كُلّ rule founded لِفِئَة generic لَها entry في `RULE_SCOPE_COVERAGE.yaml`؟ هَل coverage progression تَتَحَسَّن release-to-release؟ هَل Rule #50 يُغَطّي 8/8 ApprovalGate أَم لا يَزال 1/8؟ هَل burn approval (Page85Cert) لَه validator؟

---
