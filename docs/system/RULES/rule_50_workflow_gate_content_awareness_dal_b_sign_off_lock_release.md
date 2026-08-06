> Rule #50 — Workflow Gate Content-Awareness (DAL ≥ B — Sign-off / Lock / Release)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #50 — Workflow Gate Content-Awareness (DAL ≥ B — Sign-off / Lock / Release)

> أُسِّسَت **2026-06-04** بَعد Stage 4 deep inspection (سَبعَة أَعماق) كَشَفَ أنّ `ApprovalGate` يُوَقِّع `aborted` run + `acceptance.gain_margin_db < 6` (Rule #17 violation) بِدون أَيّ مَنع — الـ `canSign` formula = `accessible + acknowledged + payloadHash` فَقَط. الـ rules القائِمَة (#17 acceptance، #36 provenance، #29 essential #5) تَحرُس **الـ data** (هَل الـ KPIs مَحسوبَة + مَعروضَة + ضِمنَ الـ thresholds؟) لَكِنّ **لا تَحرُس الـ workflow gate الَّذي يَستَهلكها**. الـ ApprovalGate يَأخُذ `payload: unknown` typeless boundary — يُوَقِّع أَيّ شَيء.

> النَتيجَة: المُشغِّل يُحَدِّد checkbox «I have read it» على run aborted + acceptance fails ⇒ التَوقيع يَدخُل audit log ⇒ Stage 5 verify يُولِّد DO-178C evidence على truncated KPIs. هذا أَخطَر backdoor في الـ certification chain — أَخطَر مِن silent wire-drop لِأنّه يُؤَكِّد رِسمياً run فاشِل كَ pass.

#### القاعِدَة في سَطر واحِد

> **«كُلّ workflow gate في DAL ≥ B (approve / sign / lock / release / unlock / commit) يَجِب أن يَحوي business-rule validator صَريح يَفحَص الـ payload semantics قَبل السَماح بِالـ acknowledgment. الـ checkbox-only gate في DAL ≥ B = blocker. الـ validator يَفحَص: (1) verdict.status في الـ allowed set، (2) كُلّ acceptance metric ضِمن threshold، (3) كُلّ envelope/abort flag = false، (4) كُلّ critical KPI ضِمن limit، (5) لا فاشِل fidelity flag (los_fidelity, maneuver_fidelity). الـ gate الَّذي لا يَفحَص = silent backdoor لِلـ certification.»**

#### Enforcement + F-class

- **CI gate** `tools/check_workflow_gate_content.py` (`--report` advisory، `--check` blocking بَعد population)
- **Registry** `docs/system/WORKFLOW_GATE_REGISTRY.yaml` — 8 live ApprovalGate entries؛ retired gates must be removed under Rule #120.
- **F50** Content-blind workflow gate — checkbox-only sign-off يَقبَل aborted/acceptance-fails/envelope-breach
- **السُؤال 43** في الـ checklist

#### Pattern Reference

- **founding anti-pattern**: `@/home/yoga/FULL/m13/web/src/components/ApprovalGate.vue:156-163` (`canSign` = accessible + acknowledged، typeless payload)
- **founding consumer**: `@/home/yoga/FULL/m13/web/src/views/stage4/Page45Review.vue:599-604` (gate بِلا `:validator` prop)

---
