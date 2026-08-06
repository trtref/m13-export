> Rule #51 — Physical KPI Truth-vs-Derivation (DAL ≥ B Sign-Off KPIs)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #51 — Physical KPI Truth-vs-Derivation (DAL ≥ B Sign-Off KPIs)

> أُسِّسَت **2026-06-04** بَعد Stage 4 deep inspection كَشَفَ 4 KPI defects خَطيرَة: (1) `max_q_pa` مَحسوب من JS subsampled history بَدَل backend full-rate truth ⇒ true peak في 0.05s window يَضيع، (2) `maxG = d|v⃗|/dt + 1` (scalar derivative، لَيس acceleration vector magnitude) رياضياً خاطِئ، (3) `apogee_m` ثُنائيّ المَصدَر (backend vs frontend index)، (4) `impactSite = last sample` بِلا فَحص ground impact. الـ Rule #36 لا يُمَيِّز بَين «backend truth» و «backend subsampled snapshot of truth».

#### القاعِدَة في سَطر واحِد

> **«كُلّ physical KPI يَدخُل acceptance gate / certification evidence / operator sign-off يَجِب أن يَأتي مِن backend truth field مَحسوب على الـ integration ticks (C++ full-rate)، لَيس re-derived في الـ frontend من subsampled history. الـ frontend re-derivation مَسموحَة فَقَط لِـ secondary informational displays (scrubber readout) مَع label صَريح. الـ KPI الَّذي يَدخُل decision = backend truth إلزاميّ. كُلّ KPI re-derivation = entry في `KPI_TRUTH_SOURCE.yaml`.»**

#### Enforcement + F-class

- **CI gate** `tools/check_kpi_truth_source.py`
- **Registry** `docs/system/KPI_TRUTH_SOURCE.yaml` — 8 entries (5 backend truth + 3 frontend_derived debt-tracked)
- **Backend additions مَطلوبَة**: `RunResponse.peak_q_pa` + `RunResponse.peak_lateral_g` (J-R7.RULE51.1-2)
- **F51** Frontend-derived sign-off KPI
- **السُؤال 44** في الـ checklist

---
