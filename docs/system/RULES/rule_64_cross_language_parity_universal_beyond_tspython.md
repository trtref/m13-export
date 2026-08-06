> Rule #64 — Cross-Language Parity Universal (Beyond TS↔Python)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #64 — Cross-Language Parity Universal (Beyond TS↔Python)

> أُسِّسَت **2026-06-04** بَعد rule-system audit كَشَفَ أنّ Rule #14 (Cross-Language Schema Parity) مَحدودَة على **TS ↔ Python (Pydantic) فَقَط**. الـ system فيه **6 cross-language boundaries**، 4 منها (وقتَ التَأسيس) بِلا parity gate: C++ ↔ Python pybind، C++ ↔ WASM Emscripten، JSON Schema ↔ TS، YAML catalog ↔ Pydantic. Rule #52 (founded اليَوم) يُغَطّي C++ enum ↔ TS labels بِشَكل جُزئيّ.

> **تَحديث 2026-06-29 (J-RULE64.MATRIX — Rule #38 honesty correction)**: الـ founding table أَدناه كانَ **stale**. ثَلاثَة مِن الـ "4 missing" boundaries كانَت قَد اكتَسَبَت gates بُنِيَت تَحت أَرقام قَواعِد أُخرى لَكِنّها لَم تُكتَلَج تَحت Rule #64: `check_binding_parity.py` (pybind ⇄ WASM، J-WEP)، `check_enum_codegen_freshness.py` (C++ enum → TS، Rule #52)، وَ مَكدَس YAML↔Pydantic (`test_web_public_schema` + `check_manifest_enum_parity` + `check_rocket_ssot`، SSOT migration 2026-05-19). الحالة الصادِقَة الفِعليَّة = **4 wired / 1 partial / 1 pending** — لا "4 missing". الـ matrix الآن مَبنيّ (`docs/system/CROSS_LANGUAGE_PARITY_MATRIX.yaml`) + الـ meta-gate (`tools/check_cross_language_matrix.py`) يَشحَن **blocking + clean**.

#### القاعِدَة في سَطر واحِد

> **«Rule #14 يَتَوَسَّع لِيُغَطّي 6 cross-language boundaries — كُلّ boundary إِمّا مُحَصَّن بِـ gate موجود (`status: wired`) أَو يَحمِل tracked debt صَريح (`status: partial`/`pending` + `mock_debt_id` + `remove_by_session`) في `docs/system/CROSS_LANGUAGE_PARITY_MATRIX.yaml`. الـ meta-gate `tools/check_cross_language_matrix.py` يَفرِض هذا + يَمنَع أَيّ boundary مِن السُقوط الصامِت مِن الـ matrix. الـ 2 boundaries المُتَبَقّيَة بِلا gate (pybind header-half، JSON-schema↔TS) مُسَجَّلَة في MOCK_DEBT بِـ `remove_by_session`.»**

#### الـ 6 boundaries (الحالة الصادِقَة 2026-06-29)

| # | Boundary | Gate الفِعليّ | Status | Founding/closure |
|---|---|---|---|---|
| 1 | **TS ↔ Python Pydantic** | `check_ts_python_schema_parity.py` | ✅ wired | 2026-05-20 (Rule #14) |
| 2 | **C++ header → pybind** | — (downstream-half فَقَط عَبر `check_binding_parity.py`) | 🟡 partial | `MOCK_DEBT::cross-language-cpp-header-pybind-gate-pending` → J-R7.RULE64.PYBIND |
| 3 | **pybind ↔ WASM embind** | `check_binding_parity.py` | ✅ wired | J-WEP |
| 4 | **C++ enum → TS/Python** | `check_enum_codegen_freshness.py` | ✅ wired | 2026-06-04 (Rule #52) |
| 5 | **JSON Schema ↔ TS** | — | ⏳ pending | `MOCK_DEBT::cross-language-json-schema-ts-gate-pending` → J-R7.RULE64.JSON |
| 6 | **YAML catalog ↔ Pydantic** | `test_web_public_schema` + `check_manifest_enum_parity` + `check_rocket_ssot` | ✅ wired | 2026-05-19 (SSOT migration) |

#### Enforcement

- **Registry** `docs/system/CROSS_LANGUAGE_PARITY_MATRIX.yaml` — ✅ مَبنيّ (J-RULE64.MATRIX). كُلّ boundary لَه `status` (wired/partial/pending) + `gate` + (لِلـ غَير-wired) `mock_debt_id` + `remove_by_session`. الـ taxonomy block (Rule #62) يُقَيِّد `status`.
- **CI gate** `tools/check_cross_language_matrix.py` — ✅ مَبنيّ، **blocking** في `.github/workflows/test.yml`. meta-gate يَتَحَقَّق: (1) كُلّ `wired` لَه gate file مَوجود، (2) كُلّ `partial`/`pending` لَه tracker، (3) الـ 6 canonical boundaries كُلُّها حاضِرَة (لا boundary يَسقُط صامِتاً). 11 unit tests (Rule #59) في `tools/tests/test_check_cross_language_matrix.py`.

#### F64 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F64 | Cross-language drift خارج TS↔Python (pybind struct field renamed في C++ بِدون تَحديث pybind binding → silent garbage في Python؛ WASM Emscripten binding يَفقُد field → silent crash في browser؛ JSON Schema يُعَدَّل بِدون تَحديث TS interface) | Rule #64 `CROSS_LANGUAGE_PARITY_MATRIX.yaml` (matrix، 4 wired / 1 partial / 1 pending) + meta-gate `check_cross_language_matrix.py` (blocking) + الـ 4 wired boundary gates + MOCK_DEBT tracking لِلـ 2 المُتَبَقّيَة |

#### السُؤال 57 في الـ checklist

**Cross-language parity universal** — هَل الـ 6 boundaries كُلُّها مُحَصَّنَة (TS↔Python ✅، pybind ❓، WASM ❓، C++ enum→TS ❓، JSON Schema ❓، YAML→Pydantic ❓)؟ هَل أَيّ session تَلمِس boundary بِدون gate؟

---
