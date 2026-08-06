> Rule #67 — Artifact Provenance Discipline (Sign-Off Hash Covers Every Reproducibility Input)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #67 — Artifact Provenance Discipline (Sign-Off Hash Covers Every Reproducibility Input)

> أُسِّسَت **2026-06-04** بَعد المُستَخدِم اكتَشَفَ SG-2: «signedHash لا يَربُط الـ catalog الَّذي بُنيَ مِنه — Catastrophic لِلتَكرار». الـ `vehicles.py::_draft_hash` كانَ يَهش الـ VehicleDraft JSON فَقَط — لا الـ catalog files (aero CSVs، thrust curves، rocket_properties.yaml تَحت `web/public/data/rocket_models/<cloneSource>/`)، لا الـ server/C++/WASM binary versions. `cloneSource: "Qabthah1"` كانَ string فَقَط، أَكثَر مِن «اسم العُلبَة في الخِزانَة» في وَصفَة طَبخ بِلا تَوصيف المُحتَوى. ثَلاث سَنَوات لاحِقاً، re-clone Qabthah1 بَعد تَعديل بَيت واحِد في `aero_coeffs.csv` يُعطي نَفس الـ signedHash + trajectory مُختَلِفَة كامِلَةً ⇒ DO-178C §11.14 (reproducible build) FAILED بِنيَوياً. الـ Ed25519 signature يَبقى صَحيحاً لِأنَّه على الـ draft الَّذي لَم يَتَغَيَّر — لَكِنّ «الـ draft» الَّذي وَقَّعتَ عَلَيه لَم يَعُد يُمَثِّل النَتيجَة الَّتي يُنتِجها.

> الـ 5-Whys (Rule #15) كَشَفَ نَفس نَمَط SG-1: كُلّ القَواعِد السابِقَة تَحرُس بُعداً واحِداً وَ تَترُك بُعداً آخَر مَكشوفاً. Rule #20 (Determinism) تَقول «نَفس inputs → نَفس outputs» لَكِنَّها تَفتَرِض أنّ «inputs» مَعروفَة كامِلَةً؛ عِندَ clone، الـ inputs الحَقيقيَّة تَشمَل ملَفّات الـ catalog الَّتي لَيست في الـ draft. Rule #66 (Durable Evidence) أَسَّسَ في صَباح نَفس اليَوم يَحرُس الـ ديمومَة الزَمَنيَّة (ماذا يَنجو بَعد إيقاف العَمَل) — Rule #67 يَحرُس الـ artifact provenance (هَل الـ outputs قابِلَة لِلإِنتاج بَعد سَنَوات مَع تَغَيُّر المَنابِع الخارِجيَّة). فِئَة كامِلَة — الـ provenance — كانَت خارِج النِظام، تَماماً كَما كانَت الديمومَة. **ثاني founding instance لِـ Rule #58 (rule-system self-audit) في يَوم واحِد** — يُثبِت أنّ الـ meta-audit يَعمَل.

#### القاعِدَة في سَطر واحِد

> **«كُلّ `signed_hash` على «دَليل رَسميّ» في DAL ≥ B يَجِب أن يَكون SHA-256 لِـ canonical manifest يَضُمّ draft + external snapshots + build environment كامل. `server_version` يَحمِل release label **و** import-time Python-source SHA؛ C++ SHA يُلتَقَط من ملف الـmodule المحمّل نفسه (لا path env بديل)؛ WASM SHA من blob المنشور. `JIHAD_*_SHA` expected pins تطابق bytes ولا تستبدلها. `unknown`/`None` legacy-read-only وتمنع authority. كُلّ sign/lock/chain verifier يفرض السلسلة كاملة: live draft→manifest.draft_hash→manifest→stored hash، ثم captured environment→current executing environment. فشل persistence لا يُنشَر في الذاكرة. أَيّ حلقة مفقودة أو مختلفة = blocker.»**

#### الـ 5 شُروط الإلزاميَّة

| الحالة | السُلوك |
|---|---|
| `signed_hash` في DAL ≥ B يَحوي reference بِالاسم لِمَورِد خارِجيّ (`cloneSource: "X"`، `baseline_id: "Y"`، `library_ref: "Z"`) | الـ hash يَجِب أن يَضُمّ snapshot للـ مَورِد (هَش لِكُلّ ملَفّ + root hash) — لا يَكفي الـ name reference. الـ snapshot يَتَمَحَّض بِـ helper مَثل `_build_catalog_snapshot(id)` + يُخَزَّن في الـ record كَ `signed_manifest.<resource>_snapshot` |
| Catalog snapshot helper | يَمشي الـ folder كامِلاً (`rglob("*")`)، يَهش كُلّ ملَفّ بِـ streaming SHA-256، يَتَجاهَل dot-prefixed files (OS/VCS noise)، يَرفَع `<X>NotFoundError` لِلـ folder المَفقود + `<X>EmptyError` لِلـ folder الفارِغ (Rule #13)، يُسَلِسِل الـ files list بِـ canonical-JSON ثُمّ يَهشَه لِـ `root_sha256` |
| Build environment | `server_version = release + import-time server-source SHA`؛ C++ identity تُلتَقَط عند import من `jihad_py.__file__` وتُقارَن بالملف على disk لمنع hot-rebuild drift؛ WASM من blob فعلي. `JIHAD_*_SHA` expected pins؛ missing/malformed/mismatch = fail-loud. Nullable schema للـ legacy read فقط. |
| sign endpoint | يَبني detached candidate، يَلتقط manifest، يكتب SQLite أولاً، ثم ينشره في `_STORE`. manifest failure أو persistence failure لا يترك in-memory signed/locked authority. |
| verify / chain endpoint | يفرض manifest↔stored hash + live draft/selection↔captured sub-hash + captured env↔current env، ثم file snapshots. unknown hash version = unverifiable false لا 500. read-only دائماً. |

#### الـ 4 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: hash يَغطّي الـ user input فَقَط (founding instance قَبل J-R7.RULE67.1)
def _signed_hash(draft):
    return hashlib.sha256(
        json.dumps(draft.model_dump(), sort_keys=True).encode()
    ).hexdigest()
# ↑ الـ `cloneSource: "Qabthah1"` في الـ draft = string، لا content hash
#   تَعديل aero_coeffs.csv ⇒ نَفس signed_hash، different trajectory

# ❌ النَمَط 2: snapshot يَتَجاهَل الـ subfolders (multi-stage rockets)
def _walk_catalog(catalog_id):
    root = catalog_root() / catalog_id
    return [(p, sha256(p)) for p in root.iterdir() if p.is_file()]
    #                              ^^^^^^^^^^ غَير recursive
    # ↑ stages/booster/thrust_curve.csv + stages/warhead/thrust_curve.csv يُتَجاهَلان

# ❌ النَمَط 3: silent default على missing catalog
def _build_catalog_snapshot(catalog_id):
    root = catalog_root() / catalog_id
    if not root.is_dir():
        return CatalogSnapshot(catalog_id=catalog_id, files=[], root_sha256="0" * 64)
        # ↑ signs against deleted rocket بِصَمت، nothing can ever re-clone it

# ❌ النَمَط 4: build env يثق بوسم env أو يقبل gap كسلطة توقيع
def _build_environment():
    return BuildEnvironment(
        server_version=os.environ.get("JIHAD_SERVER_VERSION", "unknown"),
        cpp_binary_sha=os.environ.get("JIHAD_CPP_BINARY_SHA"),
        wasm_blob_sha=os.environ.get("JIHAD_WASM_BLOB_SHA"),
        # ↑ missing==missing كان يجعل verify أخضر؛ والـ env قد لا يطابق bytes الملف
    )
```

#### الـ 4 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: hash يَغطّي draft + catalog snapshot + build env
def _build_sign_manifest(d: VehicleDraft) -> SignManifest:
    snapshot = _build_catalog_snapshot(d.clone_source) if d.clone_source else None
    return SignManifest(
        manifest_version=1,
        draft_hash=_draft_hash(d),
        catalog_snapshot=snapshot,
        build_environment=_build_environment(),
    )

def _manifest_hash(m: SignManifest) -> str:
    raw = m.model_dump_json(by_alias=True, exclude_none=False)
    parsed = json.loads(raw)
    canonical = json.dumps(parsed, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()

# ✅ النَمَط 2: snapshot يَمشي رَوافِد (rglob) + يَتَجاهَل dotfiles
def _build_catalog_snapshot(catalog_id: str) -> CatalogSnapshot:
    root = _catalog_root() / catalog_id
    if not root.is_dir():
        raise CatalogNotFoundError(f"catalog rocket '{catalog_id}' not found at {root}")
    files = []
    for path in sorted(root.rglob("*")):
        if not path.is_file(): continue
        rel = path.relative_to(root)
        if any(part.startswith(".") for part in rel.parts): continue
        sha, size = _hash_file(path)
        files.append(CatalogFileHash(path=rel.as_posix(), sha256=sha, size_bytes=size))
    if not files:
        raise CatalogEmptyError(f"catalog rocket '{catalog_id}' has no files at {root}")
    return CatalogSnapshot(catalog_id=catalog_id, files=files, root_sha256=...)

# ✅ النَمَط 3: fail loud على missing catalog (Rule #13)
@router.post("/{vehicle_id}/sign")
def sign_vehicle(...):
    try:
        manifest = _build_sign_manifest(rec.draft)
    except CatalogNotFoundError as exc:
        raise HTTPException(422, detail={
            "message": "cannot sign: cloneSource catalog missing",
            "reason": str(exc),
            "rule": "Rule #67 — Artifact Provenance Discipline",
        }) from exc

# ✅ النَمَط 4: هوية كاملة مشتقة من الـ bytes + expected-pin verification
def _build_environment():
    cpp_sha = sha256_file(Path(jihad_py.__file__))
    wasm_sha = sha256_file(deployed_wasm_path())
    require_expected_pin_matches("JIHAD_CPP_BINARY_SHA", cpp_sha)
    require_expected_pin_matches("JIHAD_WASM_BLOB_SHA", wasm_sha)
    return BuildEnvironment(
        server_version=concrete_server_version_or_raise(),
        cpp_binary_sha=cpp_sha,
        wasm_blob_sha=wasm_sha,
        python_version=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    )

# وعند قراءة legacy: incomplete ⇒ readable but non-authoritative
require_complete_build_environment(record.signed_manifest.build_environment)
assert manifest_hash(record.signed_manifest, version=record.hash_version) == record.signed_hash
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `signed_hash = sha256(draft_json)` لِـ record يَستَشهِد بِـ catalog | `signed_hash = sha256(manifest_json)` حَيث manifest يَضُمّ snapshot | re-clone بَعد catalog edit = نَفس hash، different trajectory (founding bug) |
| String reference `cloneSource: "Qabthah1"` بِلا snapshot | `signed_manifest.catalog_snapshot` يَحوي SHA-256 لِكُلّ ملَفّ | الـ name لا يَحفَظ المُحتَوى — أَيّ مُهَندِس يَستَطيع تَعديل المُحتَوى لاحِقاً |
| Snapshot يَهش بَعض الـ files فَقَط (top-level only) | `rglob("*")` يَمشي subfolders كامِلاً | multi-stage rockets تَحت `stages/<id>/` يَتَجاهَلها |
| `try: snapshot(); except: snapshot=None` | catch مُحَدَّد + raise HTTPException 422 loud | silent acceptance لِـ deleted rocket = unverifiable sign |
| `cpp_binary_sha = env-or-None` أو الثقة بالـ env بلا فحص | SHA-256 مِن ملف C++ المحمَّل + env expected-pin comparison | `null==null` مرّر verify كاذباً، ووسم env وحده لا يثبت bytes التنفيذ |
| فحص `server/cpp/wasm` fields بلا إعادة حساب manifest hash | `manifest_hash_matches(manifest, stored_hash, captured_version)` في كُلّ authority path | يمنع laundering: تعديل null إلى قيم live شكلياً مع إبقاء hash القديم |
| Snapshot يَستَخدِم `os.path.join` (backslashes على Windows) | `path.relative_to(root).as_posix()` | الـ wire format يَنكَسِر بَين منصَّات؛ snapshot على Linux ≠ snapshot على Windows |
| لا verify endpoint لِلـ records مَع snapshot | `GET /{id}/verify-provenance` إلزاميّ | بِلا الـ endpoint، الـ drift لا يَنكَشِف حَتّى يَحدُث فَشَل |

#### Pattern Reference (لِلتَقليد)

- **Founding instance + الإصلاح**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/vehicles.py` — قَبل J-R7.RULE67.1 كانَ `_draft_hash` فَقَط؛ بَعدها `SignManifest` + `CatalogSnapshot` + `BuildEnvironment` + `_build_catalog_snapshot` + `_build_sign_manifest` + `_manifest_hash` + `verify_provenance` endpoint
- **التَطبيق الكامِل**: `vehicles.py::sign_vehicle` يَستَدعي `_build_sign_manifest()` قَبل `_manifest_hash()`، فَشَل الـ snapshot = HTTP 422 loud
- **الـ verify endpoint pattern**: `vehicles.py::verify_provenance` يَتَعامَل مَع 6 حالات (ok / not signed yet / legacy manifest / from-scratch design / catalog folder deleted / drift detected) — كُلّها explicit reasons
- **الـ test contract**: `@/home/yoga/FULL/m13/py_glue/tests/test_vehicles_provenance.py` (31 tests) — snapshot determinism + per-file drift detection + sign-time integration + offline verifier round-trip
- **Anti-pattern reference (الَّذي أَسَّسَ القاعِدَة)**: `vehicles.py::_draft_hash` قَبل 2026-06-04 — يَهش الـ draft فَقَط، الـ `cloneSource` string يَدخُل في الـ hash لَكِنّ المُحتَوى الَّذي يُشير إِلَيه لا يَدخُل

#### Scope

تَنطَبِق على كُلّ «دَليل رَسميّ» في DAL ≥ B يَستَشهِد بِمَورِد خارِجيّ:
- **Vehicle sign-off** (`vehicles.py` — الـ founding instance، closed J-R7.RULE67.1)
- **Simulation-scenario sign-off** (`missions.py::sign_simulation_scenario` — design evidence only؛ يثبت draft + build environment + signed VehicleDesign pin)
- **حزم الطيران/الأحداث المستقبلية**: عند إضافة producer بديل فعلي يجب أن يثبت firmware + GNC + hardware + سلطة الحدث النشطة ونتائج التحقق. في Phase 0B لا توجد سلطة board-event نشطة، لذلك لا يُدّعى وجود FlightRelease قابل للإنتاج.
- **أرشيفا burn وcert-pack**: قراءة تاريخية فقط مع تحقق fail-loud؛ `burn.py` و`cert_pack.py` لا يملكان sign/generate producer نشطاً ولا يمثلان pattern implementation لهذه القاعدة.
- **Operational mission البديلة**: ما تزال عقداً مستقبلياً للمحطة الأرضية؛ OperationalMission v1 التاريخية محتواة ولا تملك producer أو transport أو board slot نشطاً.

لا تَنطَبِق على:
- **Drafts غَير المُوَقَّعَة** — الـ draft can mutate freely، الـ provenance تُحجَز عِندَ الـ sign فَقَط
- **Caches وَ derived data** — يُعاد بِناؤها مِن الـ source؛ الـ source يُهش، الـ cache لا
- **DAL D UI state** (theming، dashboards) — لا تَدخُل certification chain
- **Test fixtures** — يَستَخدِمون env override (`JIHAD_CATALOG_PATH` نَحو tmp_path)
- **Diagnostic logs** (Rule #33 structured logs لِـ MCAP — الـ MCAP يَحمِل وقت + correlation_id؛ لَيس signed artifact)

#### Enforcement (الحالة 2026-06-04)

**مَبنيّ ✅**:
- **Build identity authority closure** (J-MISSION.PROVENANCE-COMPLETE، 2026-07-11): `_provenance.build_environment()` يثبت Python source عند import + loaded pybind path/SHA + deployed WASM؛ env SHAs expected pins. sign/lock تستخدم persist-before-publish candidates. Vehicle/Mission/Lock verify + verify-chain + full-chain تفرض live draft/selection↔sub-hash↔manifest↔stored hash + captured↔current environment. unknown versions والـlegacy gaps تعود false. السجلات القديمة تبقى قابلة للقراءة فقط وتحتاج fork/re-sign.
- **Vehicle surface** (J-R7.RULE67.1، 2026-06-04 noon): `vehicles.py` provenance manifest + `verify_provenance` endpoint + 31 wire tests + TS schema parity. الـ Rule founded.
- **Simulation-scenario surface**: `SimulationScenarioSignManifest` هو دليل تصميم، مع verify provenance وVehicleDesign pin؛ لا يلمس firmware.

**مُجَدوَل ⏳**:
- **FlightRelease evidence authority**: ربط إيصالات Verify/Validate/HIL السلطوية ما زال fail-closed حتى وصول backend receipts الحقيقية؛ لا يمكن التوقيع أو الرفع قبله.
- **CI gate** `tools/check_artifact_provenance.py` يَفحَص كل producer DAL ≥ B الفعّال الذي يحمل `signed_hash`. أرشيفا burn/cert-pack لا يدخلان كمنتجين ولا يجوز للبوابة أن تعاملهما كـpending implementation.
- **Registry جَديد** `docs/system/PROVENANCE_INVENTORY.yaml` (مُجَدوَل ضِمن نَفس الـ J-R7.RULE67.GATE) — لِكُلّ signed artifact: `module`، `record_class`، `external_resources[]`، `snapshot_helper`، `verify_endpoint`، `drift_test`.

**Rule #23 promotion (J-R7.RULE67.MISSIONS)**: الـ 5 provenance primitives (CatalogFileHash، CatalogSnapshot، BuildEnvironment، ProvenanceDrift، ProvenanceVerification) + 6 helpers (catalog_root، board_root، hash_file، build_catalog_snapshot، build_board_snapshot، build_environment، manifest_hash، enumerate_file_drift) + 4 exceptions نُقِلَت مِن `vehicles.py` إلى `_provenance.py` كَ shared module. `vehicles.py` يَحتَفِظ بِالـ legacy underscore-prefixed names كَ aliases (`_catalog_root = _provenance.catalog_root` ...) فَالـ 31 legacy test يَستَمِرّ مَع zero modification. الـ مَكسَب: الـ burn + cert_pack sessions القادِمَة تَستورِد مِن الـ shared module مُباشَرَةً بَدَل copy-paste — drift impossible by construction.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | كَيف يَتَكامَل مَع #67 |
|---|---|---|
| **#13** Fail-loud | exception → audit + propagate | #67 يَفرِض: catalog missing/empty = HTTP 422 loud، لا silent default snapshot |
| **#14** Schema parity | TS ↔ Python field matching | #67 schemas (CatalogFileHash, CatalogSnapshot, BuildEnvironment, SignManifest, ProvenanceDrift, ProvenanceVerification) في SCHEMA_PAIRS — wire-level parity مَفروضَة |
| **#20** Determinism | نَفس inputs → نَفس outputs | #67 يَكمِل: الـ inputs تَشمَل الـ external resources؛ بِلا snapshot، «نَفس inputs» يَكذِب بَين الـ runs المُنفَصِلَة |
| **#36** Output Provenance | KPI traced to backend | #67 هو الـ converse على input side: backend traced to inputs (لَيس فَقَط outputs traced to backend) |
| **#42** JIHAD_* env naming | env vars المُتَخَصِّصَة | `JIHAD_CATALOG_PATH` (test override) + `JIHAD_SERVER_VERSION` + `JIHAD_CPP_BINARY_SHA` + `JIHAD_WASM_BLOB_SHA` — كُلُّها تَتبَع الـ naming convention |
| **#49** UI Surface Reach | exported function → caller | `verifyVehicleProvenance` تَصير ui_orphan مُسَجَّل في MOCK_DEBT حَتّى J-R7.RULE67.2 يُضيف الـ button |
| **#66** Durable Evidence | السِجِلّ يَنجو بَعد restart | #67 يَضمَن أنّ السِجِلّ الَّذي يَنجو هو سِجِلّ قابِل لِلتَكرار — الاثنان مَعاً يُغَطِّيان certification durability كامِلَة (وَقت + provenance) |
| **#58** Rule-system self-audit | meta-review دَوريّ | Rule #67 هو **ثاني founding instance لِـ Rule #58 في يَوم واحِد** — يُثبِت أنّ الـ meta-audit يَكتَشِف فِئات كامِلَة (durability ثُمّ provenance) لا تَكشِفها الـ rules القائِمَة |

#### F67 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F67 | Volatile artifact provenance (سِجِلّ مُوَقَّع — sign-off، approval، certification artifact، release manifest — `signed_hash` يَغطّي الـ user draft فَقَط بِلا content hash لِلـ external resources الَّتي يُشير إِلَيها (catalog rocket، library file، baseline fixture، toolchain binary)؛ string reference (`cloneSource: "X"`) يَدخُل في الـ hash لَكِنّ المُحتَوى الفِعليّ الَّذي يَستَشهِد بِه لا يَدخُل؛ re-clone بَعد catalog edit = نَفس hash + different trajectory ⇒ DO-178C §11.14 reproducible build مَكسور بِنيَوياً؛ Ed25519 signature يَبقى صَحيحاً لِأنَّه على الـ draft الَّذي لَم يَتَغَيَّر، لَكِنّ النَتيجَة الَّتي تُمَثِّلها تَغَيَّرَت؛ التَزوير صارَ غَير مَرئيّ بِالكامِل — تَعديل ملَفّ واحِد في الـ catalog يُغَيِّر كُلّ re-clone مُسَتَقبَليّ بِدون كَسر التَوقيع؛ المُحَقِّق بَعد سَنَوات يَطلُب إِعادَة بِناء نَتيجَة سابِقَة، النِظام لا يَستَطيع ضَمان byte-identical لِأنّ snapshot لا مَوجود؛ founding instance 2026-06-04 SG-2 في vehicles.py؛ نَفس الـ pattern قَد يَتَسَلَّل إلى missions.py / burn.py / cert_pack.py / mission_file.py إن لَم يُحرَس؛ Rule #20 يَحرُس runtime determinism (الـ run الواحِد)، Rule #66 يَحرُس storage durability (السِجِلّ يَبقى)، Rule #67 يَحرُس artifact reproducibility (السِجِلّ يَنتِج نَفس النَتيجَة بَعد سَنَوات)) | Rule #67 `tools/check_artifact_provenance.py` (يَفحَص ملَفّات DAL ≥ B بِـ signed_hash يَستَشهِد بِمَورِد خارِجيّ بِلا matching catalog snapshot helper + manifest hash + verify endpoint) + `docs/system/PROVENANCE_INVENTORY.yaml` (registry كُلّ signed artifact → external resources + snapshot helper + verify endpoint + drift test) + `docs/system/PROVENANCE_ALLOW_LIST.yaml` (records بِلا external dependencies) + `SignManifest` pattern (draft_hash + catalog_snapshot + build_environment) + write-through على sign (snapshot قَبل hash assignment) + integrity check على verify (drift enumerated per-file) + `JIHAD_CATALOG_PATH` + `JIHAD_SERVER_VERSION` + `JIHAD_CPP_BINARY_SHA` + `JIHAD_WASM_BLOB_SHA` envs (Rule #42) + Pattern References (`vehicles.py` post-J-R7.RULE67.1) + Anti-pattern reference الحَيّ (vehicles.py pre-J-R7.RULE67.1: `_draft_hash` يَغطّي الـ draft فَقَط، cloneSource string بِلا content snapshot، كُلّ re-clone بَعد catalog edit يَكذِب بِصَمت) |

#### السُؤال 60 في الـ checklist

> قائمة الأسماء داخل السؤال تحفظ أمثلة التأسيس. في Phase 0B لا تُعامل
> `burn.sign` أو cert-pack أو mission-file كـproducers؛ inventory الحي يُشتق من
> endpoints الفعالة، وأي بديل يدخل النطاق عند بنائه فقط.

**Artifact provenance (Rule #67)** — هَل أَيّ `signed_hash` في DAL ≥ B (vehicles.sign، missions.sign، burn.sign، cert_pack، mission_file.lock) يَستَشهِد بِمَورِد خارِجيّ بِالاسم فَقَط (`cloneSource: "X"`، `library_ref: "Y"`، `toolchain_id: "Z"`) بِلا content snapshot؟ هَل الـ snapshot يَضُمّ SHA-256 لِكُلّ ملَفّ في الـ resource folder (recursive، POSIX paths، dotfiles مُستَثناة)؟ هَل الـ `root_sha256` يُحسَب كَ SHA-256 لِـ canonical-JSON لِلـ sorted files list؟ هَل الـ snapshot يَرفَع `<X>NotFoundError` على folder مَفقود وَ `<X>EmptyError` على folder فارِغ — لا silent default (Rule #13)؟ هَل الـ sign endpoint يَتَرجِم هذه الـ exceptions إلى HTTP 422/503 مَع `rule: "Rule #67"` في الـ detail قبل أَيّ mutation؟ هَل الـ `BuildEnvironment` كامل: server version غير placeholder + C++/WASM SHA-256 محسوبان من الـ artifact bytes الفعلية، والـ `JIHAD_*_SHA` pins مطابقة؟ هَل schema nullable للـ legacy read فقط، بينما unknown/null يمنع sign/lock/chain؟ هَل كُلّ authority verifier يعيد حساب manifest hash بالـ captured hash-algorithm version ويقارنه بـ stored signed/lock hash لمنع laundering؟ هَل `signed_hash` = SHA-256 لِـ canonical-JSON لِلـ full manifest (draft_hash + catalog_snapshot + build_environment) — لَيس draft_hash فَقَط؟ هَل `GET /api/<resource>/{id}/verify-provenance` endpoint مَوجود لِكُلّ resource مَع snapshot؟ هَل verify يُغَطّي ok / not signed / legacy / incomplete env / manifest-binding mismatch / missing artifact / drift؟ هَل offline verifier (مَع manifest JSON فَقَط + JSON parser + SHA-256) يَستَطيع إِعادَة إنتاج الـ signed_hash بِنَفس البَيت؟ هَل الـ TS schemas في `SCHEMA_PAIRS` (Rule #14)؟ السُؤال الحاسِم: «لَو أَخذتُ هذا الـ signed record بَعد 3 سَنَوات، هل أعرف bytes الخادم/C++/WASM التي وقّعته وهل لا يزال manifest نفسه مرتبطاً بالهاش الأصلي؟»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-67` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
