> Rule #2 — Hardware-First for Flight Code
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #2 — Hardware-First for Flight Code

> لا يوجد flight system بِدون board مُعَرَّف. لا يوجد board بِدون drivers حَقيقيّة. لا يوجد طَيران بِدون authority signed.

| الحالة | السلوك |
|---|---|
| ادّعاء "flight code ready" | board target مُحدَّد في `embedded/boards/<board>/board.yaml` + drivers حَقيقيّة + HIL test PASS |
| session يُؤثِّر على flight path | DAL مُحدَّد + reviewer مُستَقِلّ إذا DAL ≥ B + SR في SRS.yaml |
| ادّعاء "comprehensive system" | stack audit لِـ 8 طَبَقات + Coverage Declaration |
| ادّعاء "DAL A code" | hardware interlocks مَوجودة (ليست software فقط) |
| `stm32_hal_stubs.hpp` | للـ host tests فَقَط — لا يَدخل flight firmware |
