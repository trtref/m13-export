> Rule #71 — Mutation Concurrency Discipline (Optimistic Concurrency on Every State Mutation)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #71 — Mutation Concurrency Discipline (Optimistic Concurrency on Every State Mutation)

> أُسِّسَت **2026-06-04** بَعد المُستَخدِم اكتَشَفَ SG-7 — Two-Tab Silent Overwrite: «`vehicles.py:826-883` patch_vehicle_draft — 0 hits لِـ If-Match|ETag|expected.+version. Tab A يَكتُب frame.length=2.0، Tab B (لا يَعرِف) يَرسَل {frame: {length: 1.5, diameter: 0.15}} → shallow merge يَستَبدِل frame كامِلاً → Tab A's diameter يَنتَفي». بَعد ساعَتَيْن مِن إغلاق Rule #70 (SG-6 sign-time atomicity)، فَحص deep لِـ `PATCH /api/vehicles/{id}/draft` كَشَفَ غياب كامِل لِأَيّ optimistic-concurrency guard على مَسار الـ mutation، مَع shallow merge يُضاعِف المُشكِلَة (الـ partial PATCH يَدوس الـ siblings).

> الـ Rule #70 أَغلَقَ atomicity على مُستَوى **side-effect action** (sign، lock، release) — يَفحَص `expected_version` على الـ POST /sign. لَكِنّ الـ Rule #70 لا يَحرُس الـ **mutation** نَفسها (PATCH /draft). النَتيجَة: Tab B يُعَدِّل + Tab A يُعَدِّل بِالـ stale base → الـ writes الـ متَنافِسَة تَدوس بَعضها على الـ server بِدون OCC، حَتّى لَو الـ Rule #70 يُحَرِّر التَوقيع لاحِقاً (الـ Tab الَّذي يُوَقِّع بِـ stale version يُرفَض بِـ Rule #70 — لَكِنّ الـ data الَّتي ضاعَت قَبل ذَلِك لا تَرجِع).
>
> الـ 5-Whys (Rule #15) كَشَفَ أنّ **الـ shallow merge** + **غياب OCC على PATCH** = lost-update anomaly مُكتَمِلَة. حَتّى لَو الـ frontend يُرسِل الـ كامِل draft (كَما يَفعَل `useVehicleStore` الآن)، الـ Tab الـ ثانيَة تَدوس الـ Tab الأُولى بِالكامِل — وَ الـ Tab الأُولى لا تَعرِف لِأنّ الـ local state ما عَمَلَ re-fetch.
>
> **سادِس founding instance لِـ Rule #58 في 24 ساعَة** (SG-1 → Rule #66؛ SG-2 → Rule #67؛ SG-3 → Rule #68؛ SG-4/5 → MOCK_DEBT لِـ Rule #69 المُستَقبَلِيَّة؛ SG-6 → Rule #70؛ SG-7 → Rule #71). الـ pattern مُكتَمِل: الـ rules السابِقَة تَفتَرِض الـ writes تَتَكامَل بِشَكل sequential، وَ هذا الافتِراض نَفسه يَحتاج حِراسَة.

#### القاعِدَة في سَطر واحِد

> **«كُلّ state-mutating endpoint في DAL ≥ B (PATCH، PUT، DELETE على resources مُتَعَدِّدَة الـ writers — drafts، missions، configs، parameters) يَجِب أن يَدعَم optimistic concurrency عَبر `If-Match: <version>` header (RFC 7232 idiom) أَو equivalent `expected_version` field. الـ server يَرفُض HTTP 409 مَع envelope مُوَحَّد `{message, reason, rule, stored_version, expected_version}` لَو الـ client's version لاجَ. الـ merge strategy يَجِب أن يَكون deep (RFC 7396 subset) — shallow merge على nested objects يَدوس siblings صامِتاً وَ يَخلِق lost-update حَتّى مَع OCC. الـ frontend يَجِب أن يَتَعامَل مَع 409 stale بِـ refetch + workflow-level warning + return false، لِيَتَكامَل مَع Rule #70 sign-time check.»**

#### الـ 5 شُروط الإلزاميَّة

| الحالة | السُلوك |
|---|---|
| State-mutating endpoint في DAL ≥ B (PATCH/PUT على resource بِـ version field) | يَجِب أن يَقبَل `If-Match: <version>` header (RFC 7232). الـ field optional لِـ backward compat، لَكِنّ الـ frontend يُرسِله دائِماً. تَجاهُل الـ header بِالكامِل = blocker |
| OCC mismatch (`expected_version < stored_version`) | يَرفُض HTTP 409 مَع envelope `{message, reason, rule: "Rule #71 …", stored_version, expected_version}` كامِل. الـ tolerant على client-ahead (`<` لا `!=`) — replay / reorder بَريء لا يُسَبِّب فُرص قِفل |
| Partial-patch merge strategy | يَجِب أن يَكون **deep merge** (RFC 7396 JSON Merge Patch subset): dicts تُدمَج recursively، lists + scalars + null = atomic replace. shallow merge على nested objects = blocker (يَدوس siblings) |
| Frontend stale-409 handling | يَجِب refetch الـ canonical server state + replace الـ local، + surface workflow-level warning toast («Another tab modified this. Your screen was refreshed; re-apply edits.»)، + return false مِن الـ flush helper لِيَتَكامَل مَع Rule #70 sign-time check |
| ادّعاء «session complete» على feature تَلمِس mutation surface حَرِج (draft، mission، parameters) | الـ closure note يُؤَكِّد: «Rule #71: PATCH supports If-Match + 409 envelope تامّ + deep merge + frontend refetch helper + tests cover Tab-A-Tab-B race scenario» |

#### الـ 4 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: PATCH بِلا OCC (founding instance قَبل J-R7.RULE71.1)
@router.patch("/{id}/draft")
def patch_vehicle_draft(id, patch, actor):
    rec = _STORE.get(id)
    new_draft = _merge_patch(rec, patch)  # ← لا فَحص version
    rec.draft = new_draft
    rec.version += 1  # ← يَدوس على Tab الأُخرى صامِتاً

# ❌ النَمَط 2: shallow merge (founding partner of pattern 1)
def _merge_patch(rec, patch):
    base = rec.draft.model_dump(...)
    for k, v in patch.items():
        base[k] = v  # ← {"frame": {"length": 1.5}} يَدوس diameter+wallThickness
    return VehicleDraft.model_validate(base)

# ❌ النَمَط 3: 409 envelope بِدون stored_version/expected_version
if expected_version < rec.version:
    raise HTTPException(409, detail="version mismatch")  # ← الـ UI لا تَستَطيع render diff

# ❌ النَمَط 4: frontend يَتَجاهَل 409 stale أَو يَتَعامَل مَعها كَ 404
} catch (e) {
    if (e.response?.status === 404) recreateAfterOrphan()
    // ← الـ 409 stale تَسقُط في else block العامّ، الـ user يَرى "save failed"
    //   بِدون فَهم أنّ tab أُخرى تَعَدَّلَت
}
```

#### الـ 4 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: PATCH بِـ If-Match OCC
@router.patch("/{id}/draft")
def patch_vehicle_draft(
    id, patch, actor,
    if_match: Optional[str] = Header(None, alias="If-Match"),
):
    rec = _STORE.get(id)
    if if_match is not None:
        expected = int(if_match.strip().strip('"'))
        if expected < rec.version:
            raise HTTPException(409, detail={
                "message": "patch blocked: draft version mismatch (concurrent edit detected)",
                "reason": f"client expected {expected}, server has {rec.version} — refetch to see latest changes, then re-apply",
                "rule": "Rule #71 — Mutation Concurrency Discipline",
                "stored_version": rec.version,
                "expected_version": expected,
            })
    new_draft = _merge_patch(rec, patch)
    rec.draft = new_draft
    rec.version += 1

# ✅ النَمَط 2: deep merge (RFC 7396 subset)
def _deep_merge(base, patch):
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k] = _deep_merge(base[k], v)
        else:
            base[k] = v  # lists + scalars + null = atomic replace
    return base
```

```typescript
// ✅ النَمَط 3: frontend يُرسِل If-Match + يَتَعامَل مَع 409 stale
export async function patchVehicleDraft(id, patch, expectedVersion?: number) {
  const config = expectedVersion !== undefined
    ? { headers: { 'If-Match': String(expectedVersion) } }
    : undefined
  const r = await api.patch(`/vehicles/${id}/draft`, patch, config)
  return r.data
}

// ✅ النَمَط 4: store يُمَيِّز 409 stale عَن 409 signed + يَستَدعي refetch
} catch (e) {
  if (isOrphanedRecord(e)) orphaned = true        // 404 → re-create
  else if (isStaleVersion(e)) stale = true        // 409 Rule #71 → refetch
  else { serverState = 'error'; lastError = ... } // الـ else
}
if (stale) return await refetchAfterStaleVersion()
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `PATCH` endpoint بِلا `If-Match` parameter | `if_match: Optional[str] = Header(None, alias="If-Match")` + version check | بِدون OCC، Tab B يَدوس Tab A بِالكامِل (lost-update) |
| `for k, v in patch.items(): base[k] = v` (shallow) | `_deep_merge(base, patch)` recursive | الـ shallow على nested = silently drops siblings |
| 409 detail = string (`"version mismatch"`) | object `{message, reason, rule, stored_version, expected_version}` | الـ UI لا تَستَطيع render actionable diff |
| Frontend يَستَخدِم نَفس catch branch لِـ 404 + 409 | `isOrphanedRecord(e)` + `isStaleVersion(e)` discriminator | الـ 2 recovery paths مُختَلِفان (re-create vs refetch+warn) |
| Backend يَستَخدِم `!=` على version | `<` فَقَط (tolerant of client-ahead) | الـ `!=` يَلوِّك clients بَريئَة (replay، network reorder) |
| Refetch helper يَرجِع `true` (يَكتُم الـ recovery) | يَرجِع `false` (الـ local edits ضاعَت — الـ caller يَجِب أن يَعرِف) | الـ true يَخفي الـ lost-update مِن Rule #70 sign-time check |
| `If-Match: not-a-number` يُعامَل كـ "no check" | `raise 400` صَريح | silent fallback يَدوس الـ OCC purpose (Rule #13) |
| `If-Match: 0` أَو negative يُعامَل كَ valid | reject 400 (versions start at 1) | structurally invalid، distinct recovery path from stale 409 |
| `If-Match: "3"` (quoted) يُرفَض كَ ill-formed | accept both `3` و `"3"` (RFC 7232 ETag idiom) | الـ standard ETags quoted؛ refusal يَكسِر RFC compliance |
| Frontend warning toast = "save failed" generic | "Another tab modified this draft. Your screen was refreshed; re-apply edits before signing." | الـ operator لا يَفهَم الـ recovery action |

#### Pattern Reference (لِلتَقليد)

- **Founding instance + الإصلاح**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/vehicles.py::_deep_merge` + `::patch_vehicle_draft` (If-Match check) + `@/home/yoga/FULL/m13/web/src/api/vehicles.ts::patchVehicleDraft` (3rd arg expectedVersion) + `@/home/yoga/FULL/m13/web/src/stores/useVehicleStore.ts::flush` (passes serverVersion as If-Match) + `::isStaleVersion` (discriminator from "signed" 409) + `::refetchAfterStaleVersion` (recovery helper)
- **Backend defense composes with Rule #70**: Tab A's stale PATCH refused by Rule #71 → operator refetches → re-applies → bumps version → tries Sign → if a THIRD tab raced in between, Rule #70 catches that too. The two rules form a complete lost-update / stale-sign barrier across mutation + seal layers.
- **الـ test contract**: `@/home/yoga/FULL/m13/py_glue/tests/test_vehicles_mutation_concurrency.py` (12 backend wire tests — deep merge × 3 (sibling preservation + explicit null + list atomic replace) + OCC × 9 (no-If-Match backward compat + match success + stale 409 + envelope completeness + client-ahead tolerance + malformed-header reject + quoted-version accept + zero/negative reject + full SG-7 reproduction)) + `@/home/yoga/FULL/m13/web/src/stores/__tests__/useVehicleStore.spec.ts` (4 mount tests — If-Match forwarded + stale-409 refetch+warn + dual-failure surfacing + signed-409 NOT treated as stale)
- **Anti-pattern reference (الَّذي أَسَّسَ القاعِدَة)**: `vehicles.py` قَبل J-R7.RULE71.1 — 0 hits لِـ `If-Match`/`ETag`/`expected.+version` في `patch_vehicle_draft` + `_merge_patch` كانَ shallow (`for k, v in patch.items(): base[k] = v`)

#### Scope

تَنطَبِق على كُلّ state-mutating endpoint في DAL ≥ B الَّذي عِندَه `version` field + يَدعَم concurrent writers:
- **Vehicle PATCH** (`useVehicleStore::flush` + `vehicles.py::patch_vehicle_draft` — الـ founding instance، closed J-R7.RULE71.1)
- **Mission PATCH** (`useSimulationScenarioStore::save` + `missions.py::patch_simulation_scenario_draft` — يَحتاج نَفس الـ pattern)
- **GNC config PATCH** (`gnc_config.py::update_gnc_config` — operator-facing tuning، الـ Tab race مُحتَمَل)
- **Parameters PATCH** (`parameters.py` operator knobs — flight_director vs engineer race possible)
- **أي draft بديل مستقبلي لحزمة الأحداث/العمليات** إذا حمل `version` ودعم concurrent writers. أرشيف burn الحالي read-only ولا يملك PATCH.
- **Any future resource بِـ `version` + `signed_at` pair** — الـ pattern مُعَمَّم

لا تَنطَبِق على:
- **Read-only endpoints** (`GET /...`) — لا state mutation، لا OCC ضَروريّ
- **Idempotent creations** (`POST /vehicles` لا يُسَبِّب lost-update — الـ first writer wins بِتَصميم الـ id allocation)
- **Single-writer resources** (audit chain — `prev_hash` يَخدِم OCC ضِمنياً + لا concurrent appenders بِالتَصميم)
- **DAL D pure UI mutations** (theme، sidebar) — لا server state

#### Enforcement

- **Backend layer** ✅ مَبنيّ J-R7.RULE71.1 — `_deep_merge` helper + `patch_vehicle_draft` `If-Match` header support + HTTP 409 envelope
- **Frontend layer** ✅ مَبنيّ J-R7.RULE71.1 — `patchVehicleDraft` 3rd arg + `flush()` passes `serverVersion` + `isStaleVersion` discriminator + `refetchAfterStaleVersion` recovery helper
- **Schema parity** ✅ — `If-Match` header is RFC 7232 standard، not a Pydantic field؛ wire round-trip verified by backend tests + frontend mock-spy
- **Test coverage** ✅ — 16 new tests total (12 backend wire + 4 frontend mount) + 1 legacy test updated to accept 3-arg `patch(url, body, config)` signature
- **مُؤَجَّل لِـ J-R7.RULE71.2** (الـ wider sweep): تَطبيق الـ pattern على `missions.py` + `gnc_config.py` + `parameters.py` وعلى أي mutation endpoint بديل فعّال؛ لا توجد burn mutation endpoints نشطة في Phase 0B.
- **مُؤَجَّل لِـ J-R7.RULE71.3** (الـ CI gate): `tools/check_mutation_concurrency.py` — يَفحَص كُلّ DAL ≥ B PATCH/PUT endpoint يَدعَم `If-Match` + الـ frontend store الـ مُقابِل يُمَرّر `expectedVersion`

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #71 |
|---|---|
| **#13** Fail-loud | 409 envelope = loud + actionable (لَيس string detail عامّ) |
| **#14** Schema Parity | `If-Match` header standard، الـ 409 detail object = Pydantic-friendly |
| **#42** JIHAD_* env naming | لا envs جَديدَة |
| **#23** Reusability | `_deep_merge` helper مُشتَرَك لِكُلّ mutation endpoint مُسَتَقبَليّ |
| **#66** Durable Evidence | الـ سِجِلّ الَّذي يَنجو يَنجو بَعد OCC accepted PATCH فَقَط — لا lost-update يَتَسَلَّل |
| **#67** Artifact Provenance | الـ catalog snapshot يَلتَقِط truth، الـ Rule #71 يَضمَن الـ draft المَلتَقَط يُمَثِّل intent المُشَغِّل |
| **#70** Workflow Atomicity | **زَوج مَع #71** — #71 يَحرُس mutation layer، #70 يَحرُس sign layer. الـ refetchAfterStaleVersion يَرجِع `false` لِيُكَمِّل #70 sign-time `flushOk` check |
| **#58** Rule-system self-audit | **Rule #71 هو سادِس founding instance لِـ Rule #58 في 24 ساعَة** — يُكَمِّل الـ hierarchical pattern: storage → provenance → integrity → completeness → atomicity → **concurrency** |

#### F71 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F71 | Lost-update via concurrent mutations (Tab A و Tab B يُعَدِّلان نَفس الـ resource في وَقت واحِد، الـ second writer يَدوس على الأَوَّل بِالكامِل لِأنّ الـ PATCH endpoint لا يَفحَص `If-Match` أَو equivalent OCC؛ أَسوَأ بِـ shallow merge: حَتّى partial PATCH يَدوس siblings — `{"frame": {"length": 1.5}}` يَدوس diameter + wallThickness صامِتاً؛ الـ Tab الأُولى تَستَمِرّ تَعرِض الـ local state القَديم وَ لا تَعرِف؛ لَو Tab الأُولى تُوَقِّع، الـ Rule #70 يَكشِف الـ stale-version لِلـ SIGN لَكِنّ الـ data الـ ضائِعَة بَين الـ writes لا تَرجِع؛ founding instance 2026-06-04 SG-7: `vehicles.py::patch_vehicle_draft` بِلا `If-Match` parameter + `_merge_patch` shallow — 0 hits لِـ If-Match/ETag/expected_version في الكود قَبل الـ fix؛ Rule #14 لا يَكشِف (no schema drift)، Rule #20 لا يَكشِف (each PATCH deterministic standalone)، Rule #70 لا يَكشِف (يَحرُس Sign فَقَط، لَيس PATCH)؛ CWE-362 race condition + lost-update anomaly مَنشور في ANSI SQL-92 § 4.28 + RFC 7232 § 2.1 ETag rationale) | Rule #71 `_deep_merge(base, patch)` recursive merge (RFC 7396 subset) + `patch_vehicle_draft` `If-Match` header support + HTTP 409 envelope مَع `{message, reason, rule, stored_version, expected_version}` كامِل + tolerant على client-ahead (`<` لا `!=`) + accept quoted + bare ETag values + reject 0/negative as 400 (distinct from stale 409) + `patchVehicleDraft(id, patch, expectedVersion?)` 3rd arg in TS wrapper + `flush()` passes `serverVersion.value` as `If-Match` + `isStaleVersion(e)` discriminator from "signed and frozen" 409 + `refetchAfterStaleVersion()` recovery helper (refetch → replace local → warn → return false) + 16 tests (12 backend wire + 4 frontend mount) + 1 legacy test updated for 3-arg patch signature + Pattern References (`_deep_merge` + `_h` test helper with If-Match + `isStaleVersion` + `refetchAfterStaleVersion` chain) + Anti-pattern reference الحَيّ (`patch_vehicle_draft` pre-J-R7.RULE71.1: 0 OCC + shallow merge — the SG-7 minimal-reproduction has Tab A's lengthM=2 silently clobbered by Tab B's {frame: {diameterM: 0.2}} in 2 lines of code) + composes with Rule #70 (lost-update + stale-sign barrier complete across mutation + seal layers) |

#### السُؤال 63 في الـ checklist

> أي ذكر تاريخي لـ`burn.py` في السؤال التالي لا يضيف surface حالية؛ archive
> read-only والتومبستونات خارج mutation scope، والبوابة تفحص producers الفعالة فقط.

**Mutation Concurrency (Rule #71)** — هَل أَيّ state-mutating endpoint في DAL ≥ B (PATCH/PUT على `useVehicleStore`، `useSimulationScenarioStore`، `burn.py`، `gnc_config.py`، `parameters.py`) بِدون `If-Match: <version>` header support؟ هَل أَيّ `_merge_patch` يَستَخدِم shallow loop (`for k, v in patch.items(): base[k] = v`) بَدَل `_deep_merge` recursive؟ هَل الـ 409 envelope كامِل (`{message, reason, rule, stored_version, expected_version}`) أَم string detail عامّ؟ هَل الـ server tolerant على client-ahead (`<` لا `!=`)؟ هَل يَقبَل quoted + bare ETag values (RFC 7232)؟ هَل يَرفُض 0/negative كَ 400 distinct مِن stale 409؟ هَل الـ frontend store يُمَرِّر `serverVersion.value` كَ `If-Match` في كُلّ PATCH؟ هَل عِنده discriminator (`isStaleVersion` vs `isOrphanedRecord` vs الـ generic else) لِلـ 3 أَنماط 409/404؟ هَل عِنده `refetchAfterStaleVersion` helper يَرجِع `false` (الـ local edits ضاعَت — Rule #70 sign-time check يَجِب أن يَكشِف)؟ هَل الـ recovery toast يُسَمّي «Another tab modified this draft» (لا generic "save failed")؟ هَل الـ tests تُغَطّي: sibling-key preservation + explicit null + list atomic replace + no-If-Match backward compat + match success + stale 409 + envelope completeness + client-ahead tolerance + malformed reject + quoted accept + zero reject + SG-7 reproduction (backend) + If-Match forwarded + refetch+warn + dual-failure + signed-409-NOT-stale (frontend)؟ السُؤال الحاسِم: «لَو Tab B يُعَدِّل `frame.diameter` بَينَما Tab A يُعَدِّل `frame.length`، هَل يَكتَمِل الـ PATCH الثاني صامِتاً + يَدوس الأَوَّل؟ لَو نَعَم — Rule #71 violation.»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-71` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
