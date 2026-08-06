> Rule #14 — Cross-Language Schema Parity
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #14 — Cross-Language Schema Parity

> أُسِّسَت **2026-05-20** بَعد اكتِشاف 18 schema drift bug في Vehicle wizard (`POST /api/vehicles` يَرجِع 422 لِكُلّ صاروخ في المَكتَبَة مُنذ ~6 أَشهُر، الـ store يَلتَقِط الفَشَل صامِتاً عَبر offline-tolerance). الـ 13 قاعِدَة السابِقَة كُلُّها حَرَسَت **النَوايا** (intent: هَل أَنشَأنا الشَيء؟ وَصَّلناه؟ اِختَبَرناه؟). **#14 تَحرُس اتِّفاق الشَكل (schema contract) بَين لُغَتَيْن**: حين تَعبُر data بَين TypeScript و Python (أَو WASM ↔ JS، أَو C++ ↔ Python)، هَل الجانِبان يَتَّفِقان حَرفياً على أَسماء الحُقول؟

> **«كُلّ مَوضِع تَعبُر فيه data بَين لُغَتَيْن أَو طَبَقَتَيْن مُختَلِفَتَيْن يَجِب أن يَحمِل CI gate يَفحَص parity الشَكل بِـ payload حَقيقيّ، لَيس mocked. الـ tests مَعَ `vi.spyOn(api).mockResolvedValue(...)` تُؤَكِّد الـ logic، لا تُؤَكِّد الـ contract.»**

**القاعِدَة في 4 شُروط** (cross-boundary):

| الحالة | السلوك |
|---|---|
| TypeScript interface يُمَرَّر كَ JSON إلى Pydantic `_AliasModel` بِـ `extra="forbid"` | كُلّ TS field name يَجِب أن يُطابِق Python snake_case أَو الـ alias المُولَّد. **«شِبه-camelCase» مَحظور** (e.g. `wallThickness_mm` — لا snake وَلا alias) |
| TS schema يَتَوَسَّع بِحَقل جَديد (e.g. `seekerConfig`) | يَجِب إضافَة نَفس الحَقل في Python Pydantic model في نَفس الـ commit، **أَو** إضافَة entry في `MOCK_DEBT.yaml` يَشرَح أَنّ الحَقل لا يَزال محَلِّيّاً |
| Python schema يَتَوَسَّع بِحَقل جَديد | يَجِب إضافَة نَفس الحَقل في TS interface في نَفس الـ commit |
| Manifest / catalog file (e.g. `index.json::family`) يَستَخدِم enum | الـ enum values يَجِب أن تُطابِق الـ canonical taxonomy في الـ backend (e.g. `CANONICAL_FAMILIES`). الـ "UI label" mapping يَجِب أن يَكون صَريحاً (lookup table)، لَيس ضِمنيّاً |
| ادّعاء «session complete» مَع تَعديل cross-boundary schema | يَتَطَلَّب 1+ wire-level integration test يَجلِب payload فِعليّاً من الـ frontend (e.g. عَبر `vehicleDraftFromSpec` على spec حَقيقيّ) ويُرسِله إلى endpoint حَيّ (FastAPI TestClient، لَيس mock) ويُؤَكِّد 2xx |

**4 أَنماط مَحظورَة**:

```typescript
// ❌ النَمَط 1: «شِبه-camelCase» (mix snake + camel)
interface FrameSpec {
  wallThickness_mm: number  // ❌ — لا snake (wall_thickness_mm) وَلا alias (wallThicknessMm)
  separationTime_s: number  // ❌ — نَفس المُشكِلَة
}

// ❌ النَمَط 2: TS field غَير مَوجود في Python Pydantic
interface VehicleDraft {
  seekerConfig: SeekerConfig | null  // Python VehicleDraft لا يَعرِف seekerConfig → extra="forbid" يَرفُض
}

// ❌ النَمَط 3: enum value mismatch
// manifest.json: { "family": "tactical" }
// Python CANONICAL_FAMILIES: ["single_stage_tactical", ...]
// inferFamily('tactical') → null → silent data loss

// ❌ النَمَط 4: silent error swallow عِندَ schema rejection
async function createVehicle(draft) {
  try { return await api.post('/vehicles', draft) }
  catch (e) { state = 'offline'; return null }  // 422 يُعامَل كَ network outage
}
```

**4 أَنماط مَسموحَة**:

```typescript
// ✅ النَمَط 1: snake_case كامِل (يُطابِق Python name مَع populate_by_name=True)
interface FrameSpec {
  length_m: number          // ✅ يُطابِق Python length_m
  diameter_m: number        // ✅
}

// ✅ النَمَط 2: camelCase كامِل (يُطابِق alias المُولَّد)
interface FrameSpec {
  wallThicknessMm: number   // ✅ alias لِـ wall_thickness_mm
  finenessRatio: number     // ✅ alias لِـ fineness_ratio
}

// ✅ النَمَط 3: explicit enum mapping (لا ضِمنيّ)
const FAMILY_LABEL_TO_CANONICAL: Record<UILabel, CanonicalFamily> = {
  tactical: 'single_stage_tactical',
  sounding: 'sounding_rocket',
  glide:    'hypersonic_glide_vehicle',
}

// ✅ النَمَط 4: schema rejection يُعرَض لِلـ user (تَطبيق Rule #13 على cross-boundary)
async function createVehicle(draft) {
  try { return await api.post('/vehicles', draft) }
  catch (e) {
    if (e.response?.status === 422) {
      toast.error(`Schema mismatch: ${e.response.data.detail}`)
      // 422 ≠ offline — نُخبِر الـ user صَراحَةً
    }
    if (isNetworkError(e)) state = 'offline'
    throw e
  }
}
```

**Anti-patterns الَّتي تَكشِفُها**:

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `vi.spyOn(api, 'post').mockResolvedValue({...})` يَحرُس الـ store logic فَقَط | إضافَة wire-level test يَستَخدِم `vi.fn()` لِـ axios + يَفحَص الـ payload الفِعليّ، أَو يُشَغِّل FastAPI TestClient | الـ mock يَجعَل أَيّ شَكل payload يَنجَح، فَالـ schema drift لا تُكشَف |
| `extra="forbid"` على الـ Python + `try/catch silently` على الـ TS | إِمّا تَخفيف Pydantic إلى `extra="ignore"` مَع warning، أَو إِظهار الـ 422 للمُستَخدِم | كُلّ rejection يَجِب أن تَكون مَرئيَّة (Rule #13 يَمتَدّ إلى DAL D عِندَ 4xx) |
| Enum في الـ manifest يُكتَب يَدَوياً | toolgen يُنشِئه مِن canonical YAML، أَو CI check يَفحَص parity | الـ يَدَوِيّ يَنحَرِف بَعد كُلّ تَطَوُّر |
| `vehicleDraftFromSpec()` يَستَخدِم `inferFamily()` يَرجِع `null` صامِتاً | يَرجِع `Result<Family, FamilyMappingError>` أَو يَرفَع | الـ null البِنيَوِيّ يُخفي الـ enum drift |

**Scope**: تَنطَبِق على كُلّ حُدود بَين لُغَتَيْن في المَشروع:
- `web/src/types/{vehicle,mission,gnc,sim,burn,verify,hardware,validate}.ts` ↔ `py_glue/m13_py/server/{vehicles,missions,gnc_config,burn,verify,...}.py`
- `web/src/api/*.ts` ↔ `py_glue/m13_py/server/*.py` (الـ wire layer — مَثَلاً `api/verify.ts` ↔ `verify.py` بَعد J-PIPELINE.G4-VERIFY-SCHEMA-PARITY 2026-06-05)
- `web/src/lib/wasm/*.ts` ↔ `core_cpp/src/wasm/wasm_bindings.cpp`
- `py_glue/bindings/jihad_py_module.cpp` ↔ `py_glue/m13_py/jihad_py.pyi`
- `data/**/*.{json,yaml}` ↔ Pydantic schemas الَّتي تَستَهلِكها
- C++ DDS messages ↔ Python `.msg` definitions (مُستَقبَلاً)

> **Scope blind spot (G4 discovery, J-PIPELINE.G4 2026-06-05)**: قَبل G4 الـ `SCHEMA_PAIRS` registry في `tools/check_ts_python_schema_parity.py` كانَ يُغَطّي 37 pair فَقَط — كُلُّها مُسَجَّلَة surface-by-surface كَ كُلّ wizard wire يُنشَأ. الـ Stage-5 verify wire (8 Pydantic classes في `verify.py` ↔ `api/verify.ts`) كانَ مَوجوداً مُنذ J-13.1 (Phase 13) لَكِنّ **0 hits لِـ `verify` في الـ registry** (مُؤَكَّد بِالـ grep). الـ shapes كانَت مُحاذاة manually عَبر 3 same-day closures (J-PIPELINE.RULE75.VERIFY + STAGE5-UI + G2)، لَكِنّ الـ 4th change كانَت سَتَنحَرِف صامِتاً. الـ G4 closure أَضافَ 8 entries (الـ gate يُشَغِّل 45 pair الآن، 0 drift على أَوَّل run). الـ meta-improvement (Rule #14 يَحتاج entry في `RULE_SCOPE_COVERAGE.yaml` لِيَكشِف الـ NEXT wire surface الَّتي تُنشَأ بِدون SCHEMA_PAIRS entry) مُجَدوَل في `MOCK_DEBT::rule-14-scope-coverage-meta-improvement-pending` لِـ J-RULE-14.SCOPE-COVERAGE.

**Enforcement** (مُجَدوَل لِـ J-R7.8.x):
- **CI gate جَديد** `tools/check_ts_python_schema_parity.py` — لِكُلّ Python `_AliasModel`، يَفحَص أَنّ TS interface المُقابِل (مَوجود في الـ wire docstring) يَحوي نَفس الحُقول بِنَفس الـ aliases
- **CI gate جَديد** `tools/check_manifest_enum_parity.py` — يَفحَص أَنّ كُلّ enum value في `data/**/*.{json,yaml}` يَنتَمي إلى canonical taxonomy في `vehicle_taxonomy_generated.py` أَو مَوجود في explicit mapping table
- **Wire-level integration test جَديد** لِكُلّ wizard stage: يَجلِب payload فِعليّاً مِن fixture (e.g. spec من المَكتَبَة) ويُرسِله إلى FastAPI TestClient ويُؤَكِّد 201/200، لَيس 422
- **Acceptance test جَديد**: كُلّ session تُعَدِّل cross-boundary schema يَجِب أن تَلمِس الجانِبَيْن (TS + Python) في نَفس الـ commit، أَو تُضيف entry في `MOCK_DEBT.yaml::cross_language_drift`

**Pattern reference الصَحيح** (لِلتَقليد):

`@/home/yoga/FULL/m13/web/src/types/simulationScenario.ts:24-29` — `LaunchSiteSpec` يَستَخدِم snake_case كامِل (`lat_deg`, `lon_deg`, `alt_m`) يُطابِق Python `LaunchSiteSpec` بِالضَبط عَبر `populate_by_name=True`. لا «شِبه-camelCase»، لا حُقول إضافيَّة.

**Anti-pattern reference الحَيّ** (الَّذي أَسَّس القاعِدَة):

`@/home/yoga/FULL/m13/web/src/types/vehicle.ts:55-62` — `FrameSpec.wallThickness_mm` (شِبه-camelCase) + `@/home/yoga/FULL/m13/web/src/types/vehicle.ts:357` — `VehicleDraft.seekerConfig` (TS-only، Python يَجهَلها). 18 bug مُتَطابِق في النَمَط، POST 422 لِكُلّ صاروخ في المَكتَبَة. يُغلَق في J-R7.7.5.6 (مُجَدوَل).
