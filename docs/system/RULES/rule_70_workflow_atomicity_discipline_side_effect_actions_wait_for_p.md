> Rule #70 — Workflow Atomicity Discipline (Side-Effect Actions Wait for Pending Mutations)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #70 — Workflow Atomicity Discipline (Side-Effect Actions Wait for Pending Mutations)

> أُسِّسَت **2026-06-04** بَعد المُستَخدِم اكتَشَفَ SG-6: «Sign during inflight 422 PATCH يُوَقِّع stale bytes صامِتاً — Critical». بَعد ساعَتَيْن مِن إغلاق Rule #68، فَحص deep لِـ `web/src/stores/useVehicleStore.ts:578-649` كَشَفَ أنّ `signDraftServer` يَستَدعي `await flush()` قَبل `signOnce()`، لَكِنّ `flush()` كانَت تُرجِع `Promise<void>` — تَكتُب toast على failure (422 / network drop) ثُمّ تَبتَلِع الـ exception بِصَمت. الـ caller (`signDraftServer`) يُكمِل إلى `signOnce()` كَما لَو الـ flush نَجَح، الـ `POST /sign` يُختَم على الـ server state القَديم (الَّذي قَبل الـ PATCH الفاشِل) → الـ signedHash يُمَثِّل bytes لَم يَرها المُشَغِّل في الـ UI. كُلّ Rule #67/#68 stays green لِأنّ السِجِلّ المُوَقَّع شَرعيّ تَقنياً + الـ catalog سَليم — لَكِنّ يُمَثِّل state يُخالِف ما وافَقَ عَلَيه المُشَغِّل.

> الـ 5-Whys (Rule #15) أَكَّدَ نَفس نَمَط SG-1/2/3 — كُلّ rule حالياً تَحرُس **خُطوَة مُفرَدَة**، لا rule تَحرُس **atomicity بَين خُطوَتَيْن مُتَتالِيَتَيْن**:
> - Rule #13 (fail-loud): الـ flush كَتَبَت toast → تَقنياً «loud»، لَكِنّ الـ caller يُكمِل دون فَحص
> - Rule #20/#26 (determinism + bounded execution): الـ run الواحِد deterministic، لَكِنّ الـ workflow الـ مُؤَلَّف مِن عِدَّة calls لَيس
> - Rule #66 (durability): الـ chain يَنجو بَعد restart، لَكِنّ يَنجو state خاطِئ
> - Rule #67/#68 (provenance + integrity): الـ snapshot شَرعيّ، الـ catalog سَليم، لَكِنّ يَعكِس state أَسبَق مِن ما رَآه المُشَغِّل
>
> **خامِس founding instance لِـ Rule #58 في يَوم واحِد** (SG-1 → Rule #66؛ SG-2 → Rule #67؛ SG-3 → Rule #68؛ SG-4/5 → tracked كَ MOCK_DEBT لِـ Rule #69 مُستَقبَلِيَّة؛ SG-6 → Rule #70). الـ pattern: في كُلّ مَرَّة الـ rules السابِقَة تَفتَرِض الـ sequence سَليم بَين العَمَلِيَّات، وَ هذا الافتِراض نَفسه يَحتاج حِراسَة.

#### القاعِدَة في سَطر واحِد

> **«كُلّ side-effect-emitting action في DAL ≥ B (sign، lock، release، deploy، commit، POST/PUT/DELETE يَختِم state) يَجِب أن يَنتَظِر كُلّ pending mutations بِشَكل صَريح، وَ يَرفُض التَنفيذ لَو أَيٌّ مِنها فَشَل. الـ pre-action helper يَجِب أن يُرجِع `boolean`/`Result<T, E>` (لا `void` صامِت)، الـ caller يَجِب أن يَفحَص النَتيجَة قَبل المُتابَعَة، وَ الـ rejection يَجِب أن يَكون مَرئياً لِلمُشَغِّل بِرِسالَة workflow-level (لَيس مُجَرَّد repeat لِلـ underlying error). Defense-in-depth: الـ backend يَجِب أن يَنفُذ نَفس الفَحص (optimistic concurrency عَبر `expected_version` أَو `If-Match` ETag) — لَو الـ frontend gate تَجاوُزَ، الـ backend يَرفُض 409 صَريح.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالة | السُلوك |
|---|---|
| Pre-action helper (`flush`، `save`، `sync`، `commit`) يَسبِق side-effect action | يَجِب أن يُرجِع نَتيجَة قابِلَة لِلفَحص (`Promise<boolean>` أَو `Result<T, E>`)، لا `void`/`Promise<void>` صامِت. الـ caller يَجِب أن يَفحَص + يَرفُض الـ action لَو الـ helper فَشَل |
| الـ caller يُترجِم الفَشَل إلى workflow-level error | الـ message يَجِب أن يَقول «الـ action مَحجوبَة لِأنّ X فَشَل»، لا فَقَط repeat الـ underlying error. الـ operator يَجِب أن يَفهَم **أَيّ side-effect action مَحجوبَة** + ما الـ recovery |
| Backend defense-in-depth | الـ side-effect endpoint يَجِب أن يَقبَل `expected_version: int` (optimistic concurrency). لَو الـ client's `expected_version` < الـ stored version → HTTP 409 مَع `{message, reason, rule, stored_version, expected_version}` envelope. الـ field optional لِـ backward compat، لَكِنّ الـ frontend يَجِب أن يُرسِله دائِماً |
| ادّعاء «session complete» على feature تَلمِس workflow حَرِج (sign، lock، release) | الـ closure note يُؤَكِّد: «Rule #70: pre-action helper returns checkable result + caller checks it + backend has optimistic concurrency check + tests cover the race scenario» |

#### الـ 4 أَنماط مَحظورَة

```typescript
// ❌ النَمَط 1: pre-action helper يَرجِع void صامِت (founding instance قَبل J-R7.RULE70.1)
async function flush(): Promise<void> {
  try { await api.patch(...) } catch (e) {
    serverState.value = 'error'
    lastError.value = errorMessage(e)
    // ← لا re-throw، لا return value — الـ caller لا يَعرِف
  }
}
// caller:
await flush()  // ← لا يَفحَص شَيئاً، يُكمِل لِـ signOnce()

// ❌ النَمَط 2: signOnce يُكمِل بَعد فَشَل flush
async function signDraftServer() {
  if (pendingFlush || inFlight) {
    await flush()  // ← لا فَحص لِنَتيجَة
  }
  return await signOnce()  // ← يَختِم على stale server state
}

// ❌ النَمَط 3: backend بِلا optimistic concurrency
@router.post("/{id}/sign")
def sign_vehicle(id, body, actor):
    rec = _STORE.get(id)
    # ← يَختِم على أَيّ version مَوجود حالياً، حَتّى لَو الـ client يَتَوَقَّع version أَقدَم
    rec.signed_hash = _draft_hash(rec.draft)
    ...

// ❌ النَمَط 4: error message يَكرِّر الـ raw underlying error
lastError.value = errorMessage(e)
// ← الـ operator يَرى "Request failed with status code 422" — لا يَعرِف
//   أنّ هذا حَجَب الـ sign
```

#### الـ 4 أَنماط مَسموحَة

```typescript
// ✅ النَمَط 1: pre-action helper يُرجِع boolean (or Result<T, E>)
async function flush(): Promise<boolean> {
  let succeeded = false
  try {
    await api.patch(...)
    succeeded = true
  } catch (e) {
    serverState.value = 'error'
    lastError.value = errorMessage(e)
    reportError('save', e)
  }
  return succeeded  // ← الـ caller يَفحَص
}

// ✅ النَمَط 2: caller يَفحَص + يَرفُض الـ action مَع workflow-level message
async function signDraftServer(summary: string) {
  if (pendingFlush || inFlight) {
    const flushOk = await flush()
    if (!flushOk) {
      // Workflow-level error: تَوضيح أنّ هذه الـ action مَحجوبَة
      const detail = lastError.value || 'unknown error'
      lastError.value = `Sign blocked: pending changes failed to save (${detail}). Reload the page to retry.`
      serverState.value = 'error'
      return null  // ← لا signOnce على stale state
    }
  }
  // الـ defense-in-depth: نُمَرِّر expectedVersion لِلـ backend
  return await api.signVehicle(serverId.value, summary, serverVersion.value)
}

// ✅ النَمَط 3: backend optimistic concurrency check (HTTP 409)
class SignRequest(_AliasModel):
    summary: str = Field("", max_length=240)
    expected_version: Optional[int] = Field(
        None, ge=1,
        description="Rule #70 OCC guard — server rejects 409 if stale",
    )

@router.post("/{id}/sign")
def sign_vehicle(id, body, actor):
    rec = _STORE.get(id)
    # Optimistic concurrency — silently signing the newer state would
    # mean the operator approved bytes they never saw.
    if body.expected_version is not None and body.expected_version < rec.version:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "sign blocked: draft version mismatch (concurrent edit detected)",
                "reason": f"client expected {body.expected_version}, server has {rec.version} — reload to review then sign again",
                "rule": "Rule #70 — Workflow Atomicity Discipline",
                "stored_version": rec.version,
                "expected_version": body.expected_version,
            },
        )

// ✅ النَمَط 4: actionable operator-facing error
lastError.value = `Sign blocked: ${context}. ${remediation}`
// ← الـ operator يَفهَم: الـ sign لَم يَحدُث، السَبَب X، الحَلّ Y
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `async function flush(): Promise<void>` يَبتَلِع الفَشَل | `Promise<boolean>` أَو `Promise<Result<T, E>>` | الـ void يَخفي الـ pre-condition failure |
| `await flush()` ثُمّ `await signOnce()` بِلا فَحص | `const ok = await flush(); if (!ok) return null` | الـ silent proceed = توقيع على stale state |
| Backend `sign()` بِلا `expected_version` check | `if expected_version < rec.version: raise 409` | بِدون OCC، أَيّ frontend bug يَتَجاوُز الـ atomicity gate |
| `lastError = errorMessage(e)` (raw underlying) | `lastError = "Sign blocked: <action> failed (<detail>). <remediation>"` | الـ operator لا يَعرِف أَيّ workflow مَحجوبَة |
| Test يَتَوَقَّع الـ sign يَنجَح بِلا mock لِـ PATCH | Test يَmock PATCH (success) أَو يَختَبِر الـ refusal صَراحَةً | pre-Rule-70 tests كانَت تَخفي silent failure |
| 409 detail بِلا `stored_version` + `expected_version` | الـ envelope كامِل: `{message, reason, rule, stored_version, expected_version}` | الـ UI لا تَستَطيع render diff لِلمُشَغِّل |
| `formatSignError` لا يَتَعامَل مَع الـ Rule #70 envelope | يَستَخرِج الـ `message` على الأَقَلّ (الـ generic object handler) | الـ operator يَرى empty toast بَدَل الـ recovery hint |
| Backend `>=` بَدَل `<` على version check | `<` فَقَط (tolerant of client-ahead-of-server) | `!=` لَو الـ client بَريء فَوق الـ server (replay)، نَلوِّك مُشَغِّل صالِح |

#### Pattern Reference (لِلتَقليد)

- **Founding instance + الإصلاح**: `@/home/yoga/FULL/m13/web/src/stores/useVehicleStore.ts::flush` (returns `Promise<boolean>`) + `::signDraftServer` (checks `flushOk` + calls backend with `serverVersion.value` as `expectedVersion`) + `@/home/yoga/FULL/m13/web/src/api/vehicles.ts::signVehicle` (3rd arg `expectedVersion?: number`)
- **Backend defense-in-depth**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/vehicles.py::SignRequest::expected_version` + `::sign_vehicle` HTTP 409 envelope مَع كامل الـ recovery context
- **الـ test contract**: `@/home/yoga/FULL/m13/py_glue/tests/test_vehicles_workflow_atomicity.py` (9 backend wire tests — schema acceptance + happy path + stale-version 409 + envelope completeness + tolerance + zero-version Pydantic + SG-6 reproduction + backward compat) + `@/home/yoga/FULL/m13/web/src/stores/__tests__/useVehicleStore.spec.ts` (3 mount tests — refuse on inflight 422 + forward expectedVersion + surface 409)
- **Anti-pattern reference (الَّذي أَسَّسَ القاعِدَة)**: `useVehicleStore.ts` قَبل J-R7.RULE70.1 — `flush()` returned `void`، `signDraftServer` proceeded blindly، السِجِلّ المُوَقَّع كانَ يُمَثِّل server state أَسبَق مِن الـ local draft

#### Scope

تَنطَبِق على كُلّ side-effect-emitting action في DAL ≥ B الَّذي يَختِم state بَعد pre-condition:
- **Vehicle sign** (`useVehicleStore::signDraftServer` — الـ founding instance، closed J-R7.RULE70.1)
- **Mission sign / lock** (`useSimulationScenarioStore::signSimulationScenario` + `lockSimulationScenario` — يَحتاج نَفس الـ pattern)
- **أي sign/release/deploy بديل مستقبلي** لحزمة الأحداث أو العمليات، بعد وجود producer معتمد فعلاً. مسارات burn/cert-pack الحالية archive/tombstone وليست side-effect workflows.
- **Audit append سَلسِلَة-تَوقيع** (`audit.py::append` — الـ chain prev_hash هو implicit OCC، مَحفوظ بِالفِعل)

لا تَنطَبِق على:
- **Read-only actions** (`GET /...`، fetch، query) — لا state mutation، لا pre-condition
- **Idempotent retries** (replay safe، نَتيجَة نَفسها) — الـ OCC غَير ضَروريّ
- **Optimistic UI updates** الَّتي تَتَزامَن لاحِقاً (DAL D فَقَط، operator يَرى local state أَوَّلاً)
- **CI-side scripts** (`tools/*.py` بِـ single-shot execution، لا workflow racing)

#### Enforcement

- **Frontend layer** ✅ مَبنيّ J-R7.RULE70.1 — `flush(): Promise<boolean>` + `signDraftServer` يَفحَص + `signVehicle(id, summary, expectedVersion)` 3rd arg + workflow-level error message
- **Backend layer** ✅ مَبنيّ J-R7.RULE70.1 — `SignRequest.expected_version: Optional[int]` + `sign_vehicle` 409 check مَع full envelope
- **Schema parity** ✅ — `SignRequest` في `IGNORED_PYTHON_CLASSES` مَع rationale يُشير إلى wire-level tests
- **Test coverage** ✅ — 12 tests جَديدَة (9 backend wire + 3 frontend mount) + 3 existing tests مُصَحَّحَة لِتَكشِف الـ silent flush failure
- **المتابعة**: تطبيق الـpattern على `useSimulationScenarioStore` (sign + lock) وعلى أي producer بديل يُضاف مستقبلاً؛ لا يوجد burn deploy gate أو cert-pack release نشط في Phase 0B.
- **مُؤَجَّل لِـ J-R7.RULE70.3** (الـ CI gate): `tools/check_workflow_atomicity.py` — يَفحَص كُلّ DAL ≥ B store/endpoint يَستَخدِم pre-action helpers يَعود `void` بِدون OCC مُماثِل

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #70 |
|---|---|
| **#13** Fail-loud | #70 يَفرِض الـ caller يَلتَقِط — الـ toast وَحده لا يَكفي، الـ workflow يَجِب أن يَرفُض |
| **#14** Schema Parity | الـ `expected_version` في الـ wire — TS↔Python parity مَكفولَة عَبر wire-level tests |
| **#42** JIHAD_* env naming | لا envs جَديدَة (الـ OCC opt-in عَبر field، لَيس env) |
| **#66** Durable Evidence | #70 يَكسِب: الـ سِجِلّ الَّذي يَنجو لَن يَكون stale-state — الـ workflow refuses قَبل الـ persistence |
| **#67** Artifact Provenance | #70 يَضمَن أنّ الـ snapshot الَّذي يَلتَقِطه #67 يُمَثِّل state وافَقَ عَلَيه المُشَغِّل، لَيس state اعتَبَره catch-up |
| **#68** Source-of-Truth Integrity | #70 يَكسِب على بُعد زَمَنيّ ما يَكسِبه #68 على بُعد مَكانيّ — الـ atomicity بَين الـ steps يُكَمِّل الـ integrity في كُلّ step |
| **#58** Rule-system self-audit | **Rule #70 هو خامِس founding instance لِـ Rule #58 في يَوم واحِد** — كُلّ rule جَديدَة تَفتَرِض الـ step-level integrity كافٍ، وَ Rule #70 يَكشِف أنّ الـ sequence-level atomicity مَفقودَة |

#### F70 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F70 | Stale-state sign-off (side-effect action — sign، lock، release، deploy، commit — يُكمِل بَعد فَشَل صامِت في pre-action helper مِثل save/flush/sync؛ الـ helper يُرجِع `void` + يَكتُب toast فَقَط، الـ caller لا يَفحَص + يُكمِل، الـ side-effect يَختِم على state أَسبَق مِن ما رَآه المُشَغِّل؛ الـ signature/hash/lock شَرعيّ تَقنياً، الـ Rule #67/#68 stays green، لَكِنّ السِجِلّ يُمَثِّل state يُخالِف ما وافَقَ عَلَيه المُشَغِّل؛ نَفس catastrophic level كَـ SG-2 لَكِنّ في بُعد زَمَنيّ بَدَل مَكانيّ؛ founding instance 2026-06-04 SG-6: `useVehicleStore::flush(): Promise<void>` يَبتَلِع 422، `signDraftServer` يُكمِل، الـ POST /sign يَختِم على pre-PATCH state؛ Rule #13 لا يَكشِف (الـ toast «loud»)، Rule #67/#68 لا يَكشِف (الـ snapshot شَرعيّ)؛ بِدون backend OCC، أَيّ frontend bug يَتَجاوُز الـ atomicity gate يُصبِح catastrophic) | Rule #70 `useVehicleStore::flush(): Promise<boolean>` (returns checkable result) + `signDraftServer` يَفحَص `flushOk` + workflow-level error message + `signVehicle(id, summary, expectedVersion?)` يُمَرِّر OCC guard + `SignRequest.expected_version: Optional[int]` Pydantic + `sign_vehicle` HTTP 409 envelope مَع `{message, reason, rule, stored_version, expected_version}` + 9 backend wire tests + 3 frontend mount tests + 3 existing tests مُصَحَّحَة لِتَكشِف silent flush failure + `formatSignError` يَستَخرِج الـ Rule #70 envelope message + Pattern References (`useVehicleStore::flush` post-J-R7.RULE70.1 + `sign_vehicle` 409 branch) + Anti-pattern reference الحَيّ (`useVehicleStore::flush` pre-J-R7.RULE70.1: `Promise<void>` يَبتَلِع 422، الـ sign يُكمِل على stale state) |

#### السُؤال 62 في الـ checklist

**Workflow Atomicity (Rule #70)** — هَل أَيّ side-effect-emitting action فعّال في DAL ≥ B (sign، lock، release، deploy، commit) في `useVehicleStore`، `useSimulationScenarioStore`، أو أي producer بديل يَستَخدِم pre-action helper (`flush`، `save`، `sync`، `commit`) يَرجِع `void`/`Promise<void>` بَدَل `boolean`/`Result<T, E>`؟ هَل الـ caller يَفحَص النَتيجَة + يَرفُض الـ action على الفَشَل (لا silent proceed)؟ هَل الـ workflow-level error message يَقول «Sign/Lock/Release blocked: …» بَدَل repeat الـ raw underlying error؟ هَل الـ backend يَدعَم optimistic concurrency عَبر `expected_version: int` field على الـ POST body؟ هَل الـ 409 envelope يَحوي `{message, reason, rule, stored_version, expected_version}` كامِل؟ هَل الـ Pydantic يَفرِض `ge=1` على `expected_version` (zero structurally impossible)؟ هَل الـ server tolerant of client-ahead (`<` لا `!=`)؟ هَل `formatSignError` يَستَخرِج الـ Rule #70 envelope message؟ هَل الـ tests تُغَطّي: refusal on inflight 422 + forward expectedVersion + surface 409 (frontend) + accept camelCase + match version success + stale 409 + envelope completeness + tolerance + zero-version + SG-6 reproduction + backward compat (backend)? السُؤال الحاسِم: «لَو المُشَغِّل ضَغَطَ Sign أَثناء PATCH inflight + الـ PATCH فَشَل بِـ 422، هَل يُمَكِّن النِظام تَوقيعاً على bytes لَم يَرها المُشَغِّل؟ لَو نَعَم — Rule #70 violation.»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-70` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
