> Rule #56 — Label Semantic Conditional (Display ≠ Static)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #56 — Label Semantic Conditional (Display ≠ Static)

> أُسِّسَت **2026-06-04** بَعد Stage 4 deep inspection كَشَفَ: (أ) Cesium «IMPACT» pin يَظهَر لِـ aborted-apex run في mid-air، (ب) Page 4.6 «Compare» button يُوحي MC وَ الـ impl single-trial، (ج) Phase indicator يَقول "coast" لِـ Abort. الـ Rule #36 يَفحَص الـ data origin، لَيس الـ label semantic match مَع الـ data state.

#### القاعِدَة في سَطر واحِد

> **«كُلّ visual label / badge / pin / icon / status indicator في DAL ≥ B operator surface يَجِب أن يَكون semantically conditional عَلى الـ data state. الـ static label الَّذي يَفتَرِض state افتراضيّ = blocker. كُلّ label/pin/badge لَه entry في `docs/system/LABEL_SEMANTIC_REGISTRY.yaml` مَع conditional expression + fallback + test يُؤَكِّد الـ label يَتَغَيَّر مَع الـ state.»**

#### Enforcement + F-class

- **CI gate** `tools/check_label_semantic_registry.py`
- **Registry** `docs/system/LABEL_SEMANTIC_REGISTRY.yaml` — 3 entries (IMPACT pin + Compare button + Phase indicator)
- **F56** Label semantic mismatch
- **السُؤال 49** في الـ checklist

---
