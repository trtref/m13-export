> Rule #10 — Consumer-Reach Discipline (No Orphan Backends)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #10 — Consumer-Reach Discipline (No Orphan Backends)

> الـ converse الناقِصَة لِـ Rule #1. Rule #1 تَمنَع «UI بِلا backend»، Rule #10 تَمنَع «backend بِلا consumer». كُلّ module بِـ SR coverage يَجِب أن يَصِل إلى consumer واحِد على الأَقَلّ.

| الحالَة | السُلوك |
|---|---|
| Module جَديد بِـ SR | declared consumer surface (UI / endpoint / CLI) قَبل closure |
| `flight_essential` | consumer ضِمنيّ (boot، scheduler، runner) — `.deps.yaml` يُسَمّي الـ callsite |
| `flight_optional` | في Algorithm Registry + selectable في wizard Stage 3 |
| `design_only` | ≥ 1 مِن: WASM binding، pybind binding، `tools/<name>_runner.py` |
| Module بِلا consumer لِأَكثَر مِن release | entry في `docs/system/ALGORITHM_REACH.yaml` كَ `status: orphan` + `planned_session` |
| Orphan لِأَكثَر مِن releaseَين | risk register في next plan |
| ادّعاء «X module complete» | يَفحَص consumer surface قَبل القَبول |

- CI gate: `tools/check_algorithm_reach.py` — لِكُلّ `.cpp` يَحمِل SR، يُؤَكِّد ≥ 1 consumer (WASM / pybind / tools/) أَو entry orphan في `ALGORITHM_REACH.yaml`
- F6 fault class: orphan backend = converse-mirror لِـ F1 integration gap
- **Implementation status (2026-05-18)**: policy مَكتوبَة هُنا، tooling مُجَدوَل في `PENDING_PLAN.md` **J-R7.3.5** (P1c). الـ 6 orphans المُكتَشَفَة في design-folder audit (hinf_weights، word_length_analyzer، balanced_truncation، ltr_recovery، arx_identifier، eigenstructure_assignment) أُغلِقَت في **P1g R7.5 Design Reviewer Studio**. **J-R7.5.1 ✅ مُغلَق 2026-05-18 night**: hinf_weights + ltr_recovery + eigenstructure_assignment wired (134/6/3). **J-R7.5.2 ✅ مُغلَق 2026-05-18 late night**: word_length_analyzer + balanced_truncation + arx_identifier wired (**137/6/0 — أَوَّل مَرَّة 0 orphans**)
