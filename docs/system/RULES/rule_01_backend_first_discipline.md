> Rule #1 — Backend-First Discipline
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #1 — Backend-First Discipline

> لا تُصمَّم واجهة لا backend لها. كُلّ ما لا يوجد له `service` أو `endpoint` هو وثيقة UX، لا feature.

| الحالة | السلوك |
|---|---|
| طلب feature في الـ UI | تَحَقَّق أوّلاً مِن وجود endpoint في `py_glue/m13_py/server/` أو binding في `core_cpp/` |
| لا يوجد endpoint | لا تَكتب Vue component. اُكتب backend أوّلاً |
| design doc بِلا backend | UX mockup فَقَط، لا يُحسَب feature |
| Stage جَديد في wizard | يَجِب أن يَستهلك endpoint مَوجود/مُخطَّط مَع SR |
| ادّعاء "feature complete" | endpoint + unit test + parity test + UI تَستهلكه فعلياً |
