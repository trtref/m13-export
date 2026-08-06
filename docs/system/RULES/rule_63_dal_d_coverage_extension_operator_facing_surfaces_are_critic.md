> Rule #63 — DAL D Coverage Extension (Operator-Facing Surfaces Are Critical Too)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #63 — DAL D Coverage Extension (Operator-Facing Surfaces Are Critical Too)

> أُسِّسَت **2026-06-04** بَعد rule-system audit كَشَفَ أنّ **169 mention لِـ «DAL ≥ B» في AGENTS.md vs 1 mention لِـ «DAL D included» فَقَط** (Rule #36 الوَحيدَة الَّتي امتَدَّت لِـ DAL D). النَتيجَة: الـ UI (الَّتي يَراها المُشَغِّل) خارِج 57/58 rule enforcement. لَكِنّ الـ ApprovalGate في DAL D، الـ KPI display في DAL D، traffic lights في DAL D، الـ toast errors في DAL D. F30 fabricated output الَّذي أَسَّسَ Rule #36 كانَ في DAL D — لا قاعِدَة سَدَّتها.

#### القاعِدَة في سَطر واحِد

> **«كُلّ rule تَلمِس operator-facing surface (ApprovalGate، KPI display، traffic light، toast، badge، 3D viewer marker) يَجِب أن تَمتَدّ صَراحَةً لِـ DAL D بِـ `scope_dal: [A, B, C, D]` declaration في الـ rule body. الـ rules التالية تَمتَدّ تِلقائياً: #13 (fail-loud عِندَ display)، #36 (output provenance)، #50 (workflow gate)، #51 (KPI truth)، #56 (label semantic). الـ rules الَّتي لا تَمتَدّ يَجِب أن تُوَضِّح `dal_d_excluded_rationale` صَريحاً.»**

#### الـ 3 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Rule founded لِـ surface operator-facing | يَجِب declaration `scope_dal:` في الـ rule body — لا يَكفي «DAL ≥ B» implicit |
| Rule DAL ≥ B تَلمِس UI element | إِمّا تَمتَدّ لِـ DAL D، أَو تُوَثِّق `dal_d_excluded_rationale` صَريحاً (مَثَلاً «الـ pattern لا يَنطَبِق لِأنّ DAL D لا يَطير») |
| CI gate يَفحَص | الـ rules الَّتي تَلمِس ApprovalGate/KPI/badge/traffic light بِدون `scope_dal: [..., D]` = blocker |

#### Rules الَّتي يَجِب أن تَمتَدّ (founding sweep)

| Rule | الحالَة الحاليَّة | الإجراء |
|---|---|---|
| **#12** Adversarial | DAL ≥ B فَقَط | تَمتَدّ لِـ Vue input handlers (Rule #57 يُغَطّي partially، #12 تَمتَدّ صَراحَةً) |
| **#13** Fail-Loud | DAL ≥ B + DAL D عِندَ عَرض قيمة (Rule #36 يَمتَدّه ضِمنياً) | declaration صَريحَة `scope_dal: [A, B, C, D]` |
| **#25** Self-documenting (units) | DAL ≥ B | تَمتَدّ لِـ TS interfaces لِلـ wire shapes (operator يَقرَأ JSON debug payload) |
| **#27** Defensive branching | DAL ≥ B | تَمتَدّ لِـ Vue conditional renders (Rule #56 partially) |
| **#32** Physical envelope | DAL ≥ B | تَمتَدّ لِـ Vue input clamps (Rule #14 partially) |
| **#33** Observability | DAL A-D server endpoints | تَمتَدّ لِـ Vue error toasts + audit display |

#### Anti-pattern (F30 fabricated output founding)

```typescript
// web/src/stores/useSimStore.ts:598 (pre-Rule #36 founding)
kpis: {
  apogee_m: Math.round(data.meta.apogee_m),   // ← real backend
  miss_distance_m: 6.2,                        // ← fabricated literal (DAL D)
}
// Rule #12/#13/#20/#25 كُلُّها تَستَثني DAL D صَراحَةً → لا rule كَشَفَ هذا
// F30 هو الـ direct consequence
```

#### Enforcement

- **CI gate** `tools/check_dal_d_coverage.py`:
 1. Reads each rule's `scope_dal:` declaration in AGENTS.md
 2. Identifies rules تَلمِس operator-facing patterns (Vue inputs، KPI display، badges)
 3. Verifies `scope_dal:` يَشمَل D أَو `dal_d_excluded_rationale` present
- **AGENTS.md rule template extension** — every new Rule founded must include `scope_dal:` declaration

#### F63 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F63 | DAL D blind spot (rule DAL ≥ B تَستَثني UI، لَكِنّ الـ UI تَحوي ApprovalGate/KPI/badge صانِعَة قَرار → الـ pattern الَّذي يَكشِفه الـ rule على flight code يَتَسَلَّل عَبر UI بِلا حِراسَة) | Rule #63 `scope_dal:` declaration + `tools/check_dal_d_coverage.py` + founding sweep لِـ 6 rules (#13/#25/#27/#32/#33 + future) |

#### السُؤال 56 في الـ checklist

**DAL D coverage extension** — هَل كُلّ rule تَلمِس operator-facing surface لَه `scope_dal:` declaration صَريح؟ هَل أَيّ rule DAL ≥ B تَستَثني UI بِدون `dal_d_excluded_rationale`؟ هَل founding sweep أُغلِقَ لِلـ 6 rules المُحَدَّدَة (#13/#25/#27/#32/#33 + observation)?

---
