> Rule #9 — Cross-Store / Cross-Service Wiring Test
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #9 — Cross-Store / Cross-Service Wiring Test

أَيّ store/service يَقرَأ مِن آخَر = wiring test بِـ **non-default value** يَعبُر الحُدود الفِعليَّة.

- Vue store ↔ Vue store → Playwright test يَلتَقِط الـ request payload
- Endpoint ↔ service → integration test يُمَرِّر non-default لِكُلّ service
- C++ runner ↔ backend → unit test يَتَحَقَّق أنّ الـ specific class استُدعِيَت
- Default في الـ caller لا يَكفي — يُخفي عَدَم القِراءَة
