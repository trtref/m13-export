> Rule #3 — Backend = Single Source of Truth (DAL ≥ B)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #3 — Backend = Single Source of Truth (DAL ≥ B)

> الـ backend يُؤَكِّد أَوَّلاً، ثُمّ الـ UI يُحَدِّث.

| State | DAL | القاعدة |
|---|---|---|
| Approval signatures، pyro، arming، launch auth | A | backend-first إلزاميّ، sync confirm |
| Mission save، validate، selected algorithm | B | backend-first إلزاميّ، polling OK |
| UI theme، sidebar، tooltips | D | optimistic مَسموح |

- **3 Patterns**: Synchronous confirm / Polling / SSE-WebSocket
- **Audit order** (DAL ≥ B): `validate → audit row → state mutation → respond`
