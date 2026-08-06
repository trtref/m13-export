> Rule #78 — Hash Stability Under Schema Evolution Discipline
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #78 — Hash Stability Under Schema Evolution Discipline

> أُسِّسَت **2026-06-04** بَعد Stage 2 deep inspection (D-MIS-8): `missions.py::_HASH_EXCLUDE = {"createdAt", "lastEditedAt"}` + `_draft_hash` يَستَخدِم `exclude_none=True`. الـ scenario: اليَوم mission مُوَقَّعَة بِبَصمَة X. غَداً developer يُضيف `mission_priority: Optional[str] = Field("normal", ...)` (non-null default). على الـ load: Pydantic يُهَيِّئ الحَقل بِالـ default الجَديد → `exclude_none=True` لا يُسقِطه → الـ hash يَتَغَيَّر → verify السابِق يَفشَل صامِتاً.
>
> Rule #14 + Rule #67 يَفحَصان الـ schema parity + provenance، لَكِنّ لا rule تَفحَص hash stability عَبر الزَمَن.
>
> **مَبنيَّة J-R7.RULE78.1 (2026-06-04 evening — D-MIS-8 closure)**: الـ infrastructure كامِلَة في الـ founding session بَدَل التَوزيع عَبر 3 sessions كَما اقتَرَحَ التَخطيط الأَوَّليّ. الـ scope الفِعليّ: `py_glue/m13_py/server/_hash_stability.py` (Rule #23 shared helper — dispatcher ثُنائيّ لِـ draft + manifest hashes، 2 frozen v1 recipes، dispatchers مَع unknown-version raise، supported-versions helpers) + `missions._draft_hash` + `vehicles._draft_hash` + `_provenance.manifest_hash` كُلُّها تُحَوِّلَت إلى dispatchers تَأخُذ `version=` parameter (default = CURRENT) + `SimulationScenarioRecord.signed_hash_algorithm_version` + `SimulationScenarioRecord.lock_hash_algorithm_version` + `VehicleRecord.signed_hash_algorithm_version` Pydantic fields (default 1، operator-tagged Rule #47) + sign endpoints تَستَمِرّ stamp explicit + verify endpoints تَدخُل في dispatch on الـ Record-level version + `docs/system/HASH_STABILITY_FIXTURES.yaml` (4 founding exemplars: 2 mission + 2 vehicle) + `tools/check_hash_stability.py` CI gate (modes: `--check` blocking، `--report` advisory، `--json` machine-readable) + 9 unit tests Rule #59-compliant + `tools/migrate_hash_schema.py` skeleton template + 15 critical-scenario tests في `py_glue/tests/test_hash_stability.py` (تَشمَل D-MIS-8 catastrophic reproduction + Optional-None forward-compat + legacy-recipe byte-for-byte parity + dispatcher contract + record-level version stamping) + CI wire blocking في pr-fast + release-gate jobs + TS schema parity مَحفوظَة (`signedHashAlgorithmVersion` + `lockHashAlgorithmVersion` على `SimulationScenarioRecord` + `signedHashAlgorithmVersion` على `VehicleRecord` — 34/34 SCHEMA_PAIRS تَجتاز Rule #14). الـ key design decision: الـ algorithm version يَعيش على الـ Record (لا الـ Manifest body) حَتّى إضافَته **لا تُغَيِّر** الـ manifest hash لِلـ records المَوجودَة — pure no-op على الـ wire، 270/270 existing tests passing بِدون أَيّ migration. الـ legacy records loaded post-deploy تَحصُل على version=1 تِلقائياً عَبر Pydantic default (الـ only version الَّتي كانَت تَوجَد قَبل الـ fix).

#### القاعِدَة في سَطر واحِد

> **«كُلّ Pydantic model يَحمِل `signed_hash` (`SimulationScenarioRecord`، `VehicleRecord`، `BurnManifest` مُسَتَقبَليّ) يَجِب أن يَحمِل `signed_hash_algorithm_version: int` field (default 1) يَتِمّ stamp-ه عِندَ كُلّ sign. كُلّ verify endpoint يَستَخدِم الـ captured version لِلـ dispatching على الـ recipe (لَيس الـ current version). كُلّ recipe v1 frozen forever في `_hash_stability.py` (compute_draft_hash_v1 + compute_manifest_hash_v1) + كُلّ schema change يَلمِس Pydantic field default يُعتَبَر تَهديد لِـ hash stability — يُكشَف بِالـ `tools/check_hash_stability.py` gate الَّذي يُعيد حِساب كُلّ exemplar في `HASH_STABILITY_FIXTURES.yaml` + يَفشَل بِصَوت عالٍ على أَيّ drift. الـ heavy hammer لِلـ schema flip الَّذي **يَجِب** أن يَكسِر الـ hash: `tools/migrate_hash_schema.py --from-version 1 --to-version 2 --commit` يَمشي كُلّ stored record + يُعيد حِساب الـ hash تَحت v2 + يَبمب الـ version على كُلّ row.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السلوك |
|---|---|
| Pydantic Record يَحمِل `signed_hash` | يَحمِل أَيضاً `signed_hash_algorithm_version: int = Field(default=_hash_stability.CURRENT_MANIFEST_HASH_VERSION, ge=1, ...)` بِـ operator-tagged audience (Rule #47). الـ default يُطَبَّق عَلى الـ load لِلـ legacy records (الـ only version الَّتي كانَت قَبل الـ rule = 1) |
| Sign endpoint يَختِم `signed_hash` | يَختِم أَيضاً `signed_hash_algorithm_version = _hash_stability.CURRENT_MANIFEST_HASH_VERSION` صَريحاً (لا اعتِماد عَلى الـ default وَحده — لِئَلّا maintainer مُسَتَقبَليّ يَبمب CURRENT بِدون تَحديث الـ stamp) |
| Verify endpoint | يَستَخدِم الـ captured `signed_hash_algorithm_version` (لَيس CURRENT) لِلـ dispatching: `_draft_hash(rec.draft, version=rec.signed_hash_algorithm_version)`. الـ unknown version يُسبِب `UnknownDraftHashAlgorithmError` (Rule #13 fail-loud) — surface كَ HTTP 500 بَدَل silent mis-hash |
| Schema change يَلمِس Pydantic default | الـ `tools/check_hash_stability.py` gate يَفحَص كُلّ exemplar في `HASH_STABILITY_FIXTURES.yaml`. لَو الـ hash يَتَحَرَّك: 3 خيارات مَشروعَة — (1) revert الـ schema change، (2) جَعل الـ field `Optional[X] = None` (يَبقى مَستَثنَى عَن الـ hash عَبر `exclude_none=True`)، (3) bump CURRENT_*_HASH_VERSION + إضافَة compute_*_v2 + ship migration via `migrate_hash_schema.py` + إضافَة new fixtures (legacy v1 entries تَبقى مَحفوظَة) |

#### Pattern Reference (لِلتَقليد)

- **Shared dispatcher**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/_hash_stability.py` — `compute_draft_hash_v1` + `compute_manifest_hash_v1` (frozen forever) + `dispatch_draft_hash` + `dispatch_manifest_hash` + `UnknownDraftHashAlgorithmError` + `UnknownManifestHashAlgorithmError` + `supported_*_versions()` helpers
- **Mission integration**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/missions.py::_draft_hash` (dispatcher) + `SimulationScenarioRecord.signed_hash_algorithm_version` + `SimulationScenarioRecord.lock_hash_algorithm_version` + `sign_simulation_scenario` stamping + `verify_simulation_scenario_sign_provenance` dispatch
- **Vehicle integration**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/vehicles.py::_draft_hash` (dispatcher) + `VehicleRecord.signed_hash_algorithm_version` + `sign_vehicle` stamping
- **Manifest dispatcher**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/_provenance.py::manifest_hash` (يَأخُذ `version=` parameter، defaults إلى CURRENT)
- **Fixtures registry**: `@/home/yoga/FULL/m13/docs/system/HASH_STABILITY_FIXTURES.yaml` — 4 founding entries: `mission-minimal-v1` + `mission-with-target-v1` + `vehicle-minimal-v1` + `vehicle-with-frame-v1`
- **CI gate**: `@/home/yoga/FULL/m13/tools/check_hash_stability.py` + 9 unit tests في `@/home/yoga/FULL/m13/tools/tests/test_check_hash_stability.py` (Rule #59)
- **Migration tool template**: `@/home/yoga/FULL/m13/tools/migrate_hash_schema.py` — skeleton مَع safety checks + backup + idempotency؛ بَنية كامِلَة، body مُتروك فارِغ لِأنّ founding session لَيس فيها bump فِعليّ
- **Critical scenarios tests**: `@/home/yoga/FULL/m13/py_glue/tests/test_hash_stability.py` — 15 tests تَشمَل D-MIS-8 catastrophic reproduction + Optional-None forward-compat + dispatcher contract + legacy byte-for-byte parity + record-level version stamping

#### Scope

تَنطَبِق على كُلّ Pydantic Record يَحمِل `signed_hash` في DAL ≥ B:
- **Vehicle sign** (`VehicleRecord.signed_hash`) ✅ closed J-R7.RULE78.1
- **Mission sign** (`SimulationScenarioRecord.signed_hash`) ✅ closed J-R7.RULE78.1
- **Mission lock** (`SimulationScenarioRecord.lock_hash`) ✅ closed J-R7.RULE78.1
- **أي burn/event أو certification producer بديل مستقبلي** — يدخل النطاق عند وجود model وforward sign/release فعليين. أرشيفا burn/cert-pack الحاليان read-only ولا يُدّعى أن لهما signed-hash producer.

لا تَنطَبِق على:
- Records بِلا `signed_hash` (drafts، caches، etc.)
- Generated code
- DAL D UI state
- Test fixtures (يَستَخدِمون temp DBs)

#### Enforcement

- **Blocking from day 1**: الـ 4 founding fixtures تَجتاز تَحت الـ unchanged v1 recipe، فَالـ `check_hash_stability.py` blocking في pr-fast + release-gate لا يَكسِر أَيّ baseline
- **CI gate** `tools/check_hash_stability.py --check`:
 - `--check` (default): exit 1 على أَيّ drift. wired في `.github/workflows/test.yml` (pr-fast + release-gate)
 - `--report`: advisory mode (always exit 0)
 - `--json`: machine-readable JSON لِلـ dashboards
- **Registry** `docs/system/HASH_STABILITY_FIXTURES.yaml` — schema_version: 1 + taxonomy block (Rule #62) + 4 founding entries
- **Unit tests** `tools/tests/test_check_hash_stability.py` — 9 tests (Rule #59)
- **Critical-scenario tests** `py_glue/tests/test_hash_stability.py` — 15 tests
- **Migration tool** `tools/migrate_hash_schema.py` — skeleton ready (body fills in when first v2 bump lands)

#### F78 fault class + السُؤال 70

| F# | الفِئَة | الحارِس |
|---|---|---|
| F78 | Hash drift under schema evolution (Pydantic schema يَتَطَوَّر — إضافَة default، rename field — الـ stored records تُعاد تَهيئَتها بِالـ new schema عِندَ الـ load → الـ hash يَتَغَيَّر → verify السابِق يَفشَل صامِتاً → المُفَتِّش يَرى «mismatch» رَغم أنّ المُشغِّل لَم يَلمَس شَيئاً) | Rule #78 versioned hashing (`schema_version` في payload) + `HASH_STABILITY_FIXTURES.yaml` (frozen exemplar hashes) + migration scripts قَبل كُلّ schema change + `tools/check_hash_stability.py` |

**السُؤال 70 — Hash stability**: هَل كُلّ signedHash يَحوي `schema_version` في الـ payload؟ هَل `HASH_STABILITY_FIXTURES.yaml` مَوجود + مُحَدَّث؟ هَل كُلّ schema bump لَه migration script؟ هَل `tools/check_hash_stability.py` يَجتاز؟

---
