> Rule #52 — Enum Cross-Language Codegen (C++ ↔ TS/Python Mirror)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #52 — Enum Cross-Language Codegen (C++ ↔ TS/Python Mirror)

> أُسِّسَت **2026-06-04** بَعد Stage 4 deep inspection كَشَفَ كارثَة Phase enum mapping: TS `PHASE_NAMES` يُغَطّي 6/17 C++ `FlightPhase` values، 3 منها **مَعكوسَة** (`PoweredAscent`→`"terminal"`، `Launch`→`"apogee"`، `Armed`→`"coast"`)، 11 phase تَسقُط إلى `"coast"` fallback. الـ Rule #14 يَفحَص field names لا enum values، Rule #24 يَفرِض comment policy على C++ side فَقَط.

#### القاعِدَة في سَطر واحِد

> **«كُلّ `enum class` في `core_cpp/include/jihad/{dynamics,gnc,nav,fdir,bsp,control}/` يُستَهلَك من الـ TS أَو Python يَجِب أن يَكون لَه TS/Python mirror **مُولَّد** بِـ `tools/enum_codegen.py`، لَيس hand-written. الـ hand-written enum mapping في الـ TS = blocker إلّا في entry في `ENUM_DISPLAY_MAPPING.yaml` لِـ UI display labels فَقَط.»**

#### Enforcement + F-class

- **CI gate** `tools/check_enum_codegen_freshness.py`
- **Registry** `docs/system/ENUM_CODEGEN_REGISTRY.yaml` — 3 entries founding (FlightPhase + SeparationMode + AvailabilityStatus، كُلُّها `pending_codegen`)
- **F52** Enum mapping drift
- **السُؤال 45** في الـ checklist

---
