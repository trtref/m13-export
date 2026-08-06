> Rule #57 — Frontend Helper Adversarial (Projection / Statistics / Sampling)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #57 — Frontend Helper Adversarial (Projection / Statistics / Sampling)

> أُسِّسَت **2026-06-04** بَعد Stage 4 deep inspection كَشَفَ: (أ) `nedToLatLon` divide-by-zero عِندَ launch lat=±90°، (ب) MC single shared `rng` لِـ 6 dimensions ⇒ correlated trials، (ج) لا cap على `samples.length` في Cesium/Plotly. الـ Rule #12 scope = C++ flight code، لا frontend helpers.

#### القاعِدَة في سَطر واحِد

> **«كُلّ helper function في `web/src/lib/*.ts` أَو `web/src/api/*.ts` تَستَهلِك physical input (projection، transformation، statistics، sampling) يَجِب أن تَخضَع لِـ Rule #12 ضِمنياً: (أ) edge case test يَحقُن divide-by-zero (lat=±90، speed=0، ±Inf، NaN)، (ب) bounds clamp مَع explicit error (لَيس silent NaN)، (ج) multi-dim sampling بِـ N independent RNGs، (د) collection size cap explicit.»**

#### Enforcement + F-class

- **CI gate** `tools/check_frontend_helper_adversarial.py`
- **Registry** `docs/system/FRONTEND_ADVERSARIAL_REGISTRY.yaml` — 5 founding entries (nedToLatLon، _apply_mc_dispersions، Cesium drawTrack، Plotly buildTraces، quatToEulerDeg)
- **F57** Frontend helper adversarial gap
- **السُؤال 50** في الـ checklist

---
