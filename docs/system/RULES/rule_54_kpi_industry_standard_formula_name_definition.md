> Rule #54 — KPI Industry-Standard Formula (Name = Definition)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #54 — KPI Industry-Standard Formula (Name = Definition)

> أُسِّسَت **2026-06-04** بَعد Stage 4 deep inspection كَشَفَ أنّ `cep = median(radial distances)` رياضياً ≠ CEP الكلاسيكيّ (RAND R-234 + MIL-STD-1235 يُعَرِّفان CEP كَ radius يَحوي 50% من 2D impacts ضِمن bivariate Gaussian). نَفس النَمَط في `maxG`. الـ Rule #19 (Industry Benchmark) scope = algorithms (controllers/estimators/guidance)، لا KPI helpers.

#### القاعِدَة في سَطر واحِد

> **«كُلّ KPI بِاسم industry-standard (CEP، gain_margin، phase_margin، rise_time، settling_time، Mach، dynamic_pressure، g_load، RMS) يَجِب أن يَكون لَه entry في `docs/system/KPI_FORMULA_REGISTRY.yaml` مَع: formula verbatim، citation، unit، implementation path، parity test، tolerance. الـ KPI name الَّذي لا يَطابِق الـ industry formula = blocker. مَسموح تَسمية proprietary بِأَسماء proprietary (e.g. `cep_radial_median` بَدَل `cep`).»**

#### Enforcement + F-class

- **CI gate** `tools/check_kpi_formula_registry.py`
- **Registry** `docs/system/KPI_FORMULA_REGISTRY.yaml` — 8 entries (cep + g_load debt-tracked + 6 healthy)
- **F54** KPI name ≠ industry formula
- **السُؤال 47** في الـ checklist

---
