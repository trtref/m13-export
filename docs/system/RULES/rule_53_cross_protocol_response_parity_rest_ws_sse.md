> Rule #53 — Cross-Protocol Response Parity (REST ↔ WS ↔ SSE)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #53 — Cross-Protocol Response Parity (REST ↔ WS ↔ SSE)

> أُسِّسَت **2026-06-04** بَعد Stage 4 deep inspection كَشَفَ أنّ WS `streamTelemetry` يَفقد 11 sidecar reports (ablation، spin، wind، gLoad، envelope، aero، propulsion، seeker، rcs، launcher، acceptance). الـ Rule #14 يَفرِض request parity، **لا response parity بَين الـ protocols**. Cinema Live mode يَعرِض vehicle «ناجِح بَصَرياً» بَينَما الـ REST response يَقول aborted.

#### القاعِدَة في سَطر واحِد

> **«أَيّ data structure تُنشَر عَبر بَروتوكولَيْن (REST + WS، REST + SSE) يَجِب أن يَكون لَها response shape equivalent. الـ subset المَقصود يُسَجَّل في `docs/system/PROTOCOL_RESPONSE_SCOPE.yaml` مَع scope (`shared` / `rest_only` / `ws_only` / `frame_subset`) + rationale + `parity_target_session`.»**

#### Enforcement + F-class

- **CI gate** `tools/check_protocol_response_parity.py` (يَفحَص Pydantic field coverage + scope validity)
- **Registry** `docs/system/PROTOCOL_RESPONSE_SCOPE.yaml` — 21 entries covering كُلّ `RunResponse` fields (6 shared + 14 rest_only debt + 1 frame_subset)
- **F53** Cross-protocol response gap
- **السُؤال 46** في الـ checklist

---
