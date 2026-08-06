> Rule #80 — Run-Source Vehicle Provenance (Signed-Vehicle Backing for Every Run)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #80 — Run-Source Vehicle Provenance (Signed-Vehicle Backing for Every Run)

> أُسِّسَت **2026-06-04** بَعد end-to-end audit كَشَفَ أنّ `POST /api/runs` لا يَحوي أَيّ field يُسَمّي الـ vehicle الَّذي الـ run مَحسوب لَه. الـ `preset` يُسَمّي rocket مِن الـ catalog (e.g. `'single_stage_tactical'` → Qabthah1)، الـ `geometry_override`/`mass_override`/`stages_override` تُطَبِّق sandbox overrides، لَكِنّ **لا حَقل يَربُط الـ run بِـ signed vehicle record**. النَتيجَة: السيناريو الكارثيّ — المُشغِّل يَنشِئ صاروخ في wizard tab A، يُكَمِّل + يُوَقِّع، يَفتَح tab B جَديد (الـ localStorage فارِغ)، يَضغَط Run → الـ wizard يُرسِل preset='single_stage_tactical' لِأنّ الـ store local فارِغ، الـ KPIs تَأتي لِـ Qabthah1، الـ side panel يَعرِض "Vehicle: AIM-9 Lite" بَصَرياً، المُشغِّل يَوَقّع certification report مَع الـ زَوج الخاطِئ.
>
> Rule #67 يَحرُس **sign-time provenance** (catalog snapshot في `signedHash`). Rule #73 يَحرُس **run-time staleness detection** (vehicle_draft_version echo لِكَشف edits بَعد POST). Rule #75 الحاليّ يَحرُس **cross-stage pin** (mission ← vehicle عِندَ الـ sign-off). **Rule #80 يَحرُس** الفَجوَة الَّتي تَركَتها الـ 3: «الـ Run نَفسه يُسَمّي WHICH signed vehicle يَستَخدِم — لَيس مُجَرَّد preset string».
>
> ثامِن founding instance لِـ Rule #58 (rule-system self-audit) في 24 ساعَة. الـ pattern الـ hierarchical: الـ rules السابِقَة تَحرُس signing (Rule #67) + tracking (Rule #73) + chaining (Rule #75) — لَكِنّ يَفتَرِضون أنّ الـ Run «طَبيعياً» يَستَخدِم الـ vehicle المَفروض. Rule #80 يَجعَل الـ binding صَريحَة.
>
> **تَوسيع 2026-06-04 (J-FIX-WIZARD-BACKEND-IDENTITY.L1) — data layer closure**: الـ founding implementation كانَت identity-only (تَفحَص الـ id + تَعكِسه في الـ snapshot، لَكِنّ لا تَستَخدِم الـ signed draft كَ run source). الـ verification الـ programmatic كَشَفَ 4 vehicles مُتَمَيِّزَة بِـ 16× في الكُتلَة → نَفس apogee (2686.7m) بِالضَبط — الـ snapshot يُسَمّي الـ vehicle الصَحيح، الـ KPIs مَحسوبَة لِـ Qabthah1 (preset default). F30 cross-layer (Rule #36 fabricated output). الـ L1 closure يُضيف `_run_vehicle_binding.apply_signed_vehicle_to_request` — يُحَوِّل الـ `VehicleDraft` المُوَقَّع إلى effective overrides قَبل بِناء الـ simulator، مَع caller-wins precedence (الـ overrides الَّتي أَرسَلها الـ caller تَفوز كَ sandbox tuning عَلى الـ signed base).

#### القاعِدَة في سَطر واحِد

> **«كُلّ `POST /api/runs` في DAL ≥ B يَجِب أن يَقبَل `vehicle_id: Optional[str]` field يُسَمّي signed vehicle record، وَ الـ server يَجِب أن يَستَخدِم الـ signed draft كَ run source (لَيس فَقَط يَعكِسه في الـ snapshot). الـ server يَفحَص: 404 لَو unknown، 422 لَو unsigned (sandbox drafts MUST go through `geometry_override`+`mass_override`+`stages_override` explicitly، لَيس عَبر `vehicle_id`). الـ data layer (L1): `apply_signed_vehicle_to_request` يَبني effective overrides مِن الـ signed draft (`frame` → `geometry_override`، `mass_properties` → `mass_override`، `stages[]` → `stages_override[]`، `clone_source` → `preset`، إلخ) قَبل بِناء الـ simulator. الـ caller-supplied overrides تَفوز verbatim (sandbox tuning عَلى الـ signed base). الـ `RunResponse.run_snapshot.vehicle_id` يَعكِس الـ id echo (None لِلـ legacy path — لا fabricated UUID). الـ wizard يُمَرِّر `useVehicleStore.serverId` لَمّا الـ draft signed (signedAt != null)، يُبقي `vehicle_id=null` لَمّا الـ draft sandbox — لِيَحفَظ Rule #34 sandbox philosophy. شارة المصدر داخل Cinema HUD تَعرِض signed/sandbox/none قرب الـKPIs عَبر `useSimStore.runVehicleProvenance` reactive computed.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السلوك |
|---|---|
| `POST /api/runs` في DAL ≥ B | `RunRequest` يَحوي `vehicle_id: Optional[str]` (max_length=128). Pre-fix callers (no field) get legacy preset+overrides behavior (Rule #14 backward compat) |
| Server dispatch (identity layer) | لَو `vehicle_id == None` → legacy path، `snapshot.vehicle_id = None` (لا fabrication، Rule #36)؛ لَو unknown → HTTP 404 مَع `rule: "Rule #80"` + remediation hint؛ لَو unsigned draft → HTTP 422 مَع `rule: "Rule #80"` + يَدُلّ على الـ overrides path |
| **Server dispatch (data layer)** | عِندَ `vehicle_id` صَحيح + signed، الـ server يَستَدعي `apply_signed_vehicle_to_request(req, signed_record.draft)` قَبل بِناء الـ simulator. الـ helper يَبني effective overrides مِن الـ signed draft لِكُلّ field omitted في الـ request (caller-wins precedence). KPIs تَنعَكِس الـ signed vehicle's geometry/mass/stages — لا تَبقى عِندَ catalog default |
| Frontend wire | `useSimStore.startMockRun()` يُمَرِّر `useVehicleStore.serverId` فَقَط لَمّا `signedAt != null` (لَيس قَبل). Unsigned drafts يَبقَون على الـ legacy overrides path (Rule #34 sandbox preserved) |
| ادّعاء «session complete» تَلمِس run pipeline | الـ closure note يُؤَكِّد: «Rule #80: snapshot.vehicle_id echoes (signed path) أَو null (sandbox path) + Cinema HUD source badge mounted + KPI divergence test pins data-layer binding» |

#### الـ 3 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: server يَخترِع vehicle_id مِن preset
def run_sim(req: RunRequest):
    snapshot.vehicle_id = req.vehicle_id or _resolve_from_preset(req.preset)  # ← Rule #36 violation
# الصَحيح: snapshot.vehicle_id = req.vehicle_id (None survives)

# ❌ النَمَط 2: wizard يُرسِل serverId قَبل signing
const runReq = { vehicle_id: useVehicleStore().serverId }  // ← unsigned draft → 422
# الصَحيح: vehicle_id: signedAt != null ? serverId : null

# ❌ النَمَط 3: silent fallback على 404
async function runSim(req) {
  try { return await api.post('/runs', req) }
  catch (e) { req.vehicle_id = null; return await api.post('/runs', req) }  # ← لَيس silent retry
  # ← Rule #13 violation
}
# الصَحيح: surface الـ 404 لِلمُشغِّل عَبر toast + لا re-issue
```

#### الـ 3 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: snapshot echoes truth (None = legacy، UUID = signed)
snapshot = RunSnapshot(
    request_hash=hashlib.sha256(req_canonical).hexdigest(),
    vehicle_id=req.vehicle_id,  # ← honest echo
    ...
)

# ✅ النَمَط 2: wizard forward conditional on signed state
const _veh = useVehicleStore()
const _signedVehicleId = _veh.signedAt != null ? _veh.serverId : null
const runReqWithVersion = { ...runReq, vehicle_id: _signedVehicleId }

# ✅ النَمَط 3: inline HUD source badge renders 3-state provenance
type RunVehicleProvenance = 'signed' | 'sandbox' | 'none'
const runVehicleProvenance = computed(() => {
  const snap = lastRunSnapshot.value
  if (!snap) return 'none'
  return snap.vehicleIdAtRun != null ? 'signed' : 'sandbox'
})
```

#### Pattern Reference

- **Backend dispatch (identity + data layer)**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/app.py::run_sim` — vehicle_id validation BEFORE warnings collectors fire، snapshot population AFTER، الـ data binding via `apply_signed_vehicle_to_request` AFTER snapshot (so legacy path stays bit-exact backward compatible)
- **Backend binder (data layer)**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/_run_vehicle_binding.py` — pure value-mapper مِن `VehicleDraft` إلى `RunRequest` overrides، caller-wins precedence على كُلّ field. Rule #23 reusable عَبر REST + WS + MC paths
- **Backend schema**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/schemas.py::RunRequest.vehicle_id` + `RunSnapshot.vehicle_id` (both Optional[str], max_length=128)
- **Frontend wire**: `@/home/yoga/FULL/m13/web/src/stores/useSimStore.ts::startMockRun` — conditional `_signedVehicleId` resolution
- **Frontend computed**: `@/home/yoga/FULL/m13/web/src/stores/useSimStore.ts::runVehicleProvenance` — 3-state reactive predicate
- **Inline UI disclosure**: `@/home/yoga/FULL/m13/web/src/components/playground/SimHudSourceBadge.vue` (signed/sandbox/stale/identity variants) mounted inside the KPI card by `SimHud.vue`; `Page44Cinema.vue::hudSource` supplies `runVehicleProvenance`
- **Tests (70 current)**: `py_glue/tests/test_run_vehicle_identity.py` (8) + `py_glue/tests/test_run_vehicle_binding.py` (26) + `web/src/stores/__tests__/sim_vehicle_id_wireup.spec.ts` (7) + `web/src/components/playground/__tests__/SimHudSourceBadge.spec.ts` (23) + `web/src/views/stage4/__tests__/page44_cinema_rule88_source.spec.ts` (6)
- **Verification harness**: `/tmp/jihad-audit-2026-06-04/verify_rule80_data_layer.py` — 4 vehicles مُتَمَيِّزَة، apogees مُختَلِفَة (2686.7 → 7278.6 → 8755.0 → 14475.2 m). Pre-fix: 4 identical apogees (broken data binding). Post-fix: 4 distinct apogees (effective data binding)

#### Scope + Enforcement

تَنطَبِق على `POST /api/runs` + (مُستَقبَلاً) `POST /api/runs/montecarlo` + `POST /api/runs/compare` + الـ WS `streamTelemetry` start frame. لا تَنطَبِق على read-only endpoints أَو DAL D UI mutations.

**J-FIX-WIZARD-BACKEND-IDENTITY** ✅ مَبنيّ 2026-06-04 (identity layer): backend wire + frontend wire + banner + 20 tests + AGENTS.md founding.
**J-FIX-WIZARD-BACKEND-IDENTITY.L1** ✅ مَبنيّ 2026-06-04 (data layer closure): `_run_vehicle_binding.apply_signed_vehicle_to_request` + integration في `app.py::run_sim` + 17 binder/wire tests + verification harness. SG-#80 (4 identical apogees) → 4 distinct apogees.
**J-R7.RULE80.0.5** (~5h): aero source binding لِـ custom-from-scratch drafts (الـ wider gap الَّذي ظَهَر في الـ L1 verification: `aero_warn=1` لِكُلّ signed vehicle لِأنّ `clone_source` غَير مُحَدَّد → الـ aero يَأتي مِن default catalog، لا تُناسِب الجِيومتري المُخَصَّصَة). الـ options: (أ) Rule #18 expand لِتَفرِض aero source لِكُلّ custom rocket، (ب) Rule #34 derived-aero approximation contract، (ج) الـ wizard Page 1.7 يُجبِر CSV upload لِـ from-scratch drafts.
**J-R7.RULE80.2** (~3h): توسيع شارة مصدر inline إلى كُلّ سطح KPI في Stage 5 + Page 8.x sign-off، مع الحفاظ على Rule #88 proximity.
**J-R7.RULE80.3** (~5h): توسيع الـ pattern (identity + data binding) إلى MC + WS endpoints.
**J-R7.RULE80.4** (~3h): `tools/check_run_vehicle_identity.py` CI gate يَفحَص: (أ) كُلّ POST /api/runs caller يُمَرِّر `vehicle_id` (أَو يَستَخدِم legacy path explicitly)، (ب) كُلّ frontend `simApi.runSim` call يَمُرّ عَبر `useSimStore.startMockRun` (لا direct calls يَتَجاوَزون الـ identity wire)، (ج) `apply_signed_vehicle_to_request` يَتِمّ استِدعاؤه قَبل بِناء الـ simulator في كُلّ run endpoint.

#### F80 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F80 | Run-source vehicle blindness (الـ Run يُحسَب لِـ vehicle مُختَلِف عَن الَّذي المُشغِّل ظَنّه — preset='single_stage_tactical' يُحسَب Qabthah1 بَينَما الـ wizard sidebar يَعرِض "Vehicle: AIM-9 Lite Signed v3"؛ الـ Ed25519 signature على الـ AIM-9 صَحيحَة + الـ Rule #67 catalog snapshot صَحيح + الـ Rule #73 staleness banner لا يَفير (الـ draft لا يَتَغَيَّر بَعد الـ Run)، لَكِنّ الـ certification report يَحوي KPIs مِن Qabthah1 مَع اسم AIM-9 Lite في الـ header؛ الـ catastrophic case في الـ deep audit 2026-06-04). **L1 sub-class (data layer)**: الـ identity layer مَبنيّ (snapshot يَعكِس الـ vehicle_id الصَحيح) لَكِنّ الـ data layer لا — الـ run يَستَخدِم catalog default بَدَل الـ signed draft. الـ snapshot يَكذِب structurally: يَعرِض UUID صَحيح + KPIs لِـ vehicle مُختَلِف. F30 cross-layer (Rule #36) | Rule #80 `RunRequest.vehicle_id` + server validation (404 unknown، 422 unsigned، echo to snapshot.vehicle_id) + **`_run_vehicle_binding.apply_signed_vehicle_to_request` (data layer L1، caller-wins precedence)** + `useSimStore.startMockRun` conditional wire on `signedAt != null` + `runVehicleProvenance` computed (3-state) + inline `SimHudSourceBadge` beside KPIs + 70 current tests across backend binding, store wiring, badge rendering, and Cinema source selection + cross-reference Rules #67 (sign-time provenance) + #73 (run-time staleness) + #75 (cross-stage pin) — Rule #80 closes the run-side gap they collectively left |

#### السُؤال 72 — Run-source vehicle provenance

هَل `POST /api/runs` يَقبَل `vehicle_id` field؟ هَل الـ server يُترجِم unknown id إلى 404 + unsigned draft إلى 422 (كِلاهُما مَع Rule #80 marker في الـ detail)؟ هَل الـ snapshot يَعكِس الـ vehicle_id بِأَمانَة (None لِلـ legacy path، UUID لِلـ signed path — لا fabrication)؟ هَل الـ wizard يُمَرِّر `useVehicleStore.serverId` فَقَط لَمّا `signedAt != null` (يُحافِظ على Rule #34 sandbox iteration)؟ هَل Cinema HUD يَعرِض signed/sandbox/none قرب الـKPIs حَسَب `runVehicleProvenance`؟ هَل أَيّ صَفحَة sign-off (Stage 5+8) تَستَهلِك KPIs بِدون عَرض الـ vehicle_id الَّذي تَستَخدِم؟

---
