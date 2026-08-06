> Rule #68 — Source-of-Truth Integrity Discipline (Catalog / Library / Reference Data Tamper Detection)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #68 — Source-of-Truth Integrity Discipline (Catalog / Library / Reference Data Tamper Detection)

> أُسِّسَت **2026-06-04** بَعد المُستَخدِم اكتَشَفَ SG-3: «Catalog tampering غَير مُكتَشَف — Critical». بَعد ٤ ساعات مِن إغلاق Rule #67 (الـ provenance لِلسِجِلّات المُوَقَّعَة)، فَحص deep لِـ `tools/check_rocket_ssot.py` كَشَفَ أنّ الـ gate الحاليّ يَفحَص **مَكان** الـ catalog files (legacy roots banned) لَكِنّ **صِفر hits لِـ `sha256`/`integrity`/`signature`/`hash`/`checksum`**. الـ `index.json` يَحوي metadata بِلا أَيّ hash fields. النَتيجَة: attacker / mis-edit يُغَيِّر `web/public/data/rocket_models/Qabthah1/aero_coeffs.csv` بَعد CI لَكِنّ قَبل أَوَّل sign بَعد التَلاعُب → كُلّ re-clone جَديد يَأخُذ الـ catalog المَلوَّث كَ baseline → Rule #67 يَلتَقِط الـ snapshot المَلوَّث كَ truth في الـ manifest → verify-provenance يَقول `ok=true` لِأنّه يُقارِن الـ catalog ضِدّ snapshot يَلتَقِط نَفس الـ catalog المَلوَّث → التَزوير غَير مَرئيّ بِالكامِل. MIL-STD-882E §4.3.7 (hazard control tampering) مَكسور — الـ aero CSV هو safety-critical data، وَ النِظام يَأخُذه كَ truth بِلا فَحص.

> الـ 5-Whys (Rule #15) كَشَفَ نَفس نَمَط SG-1 + SG-2 — كُلّ rule حالياً تَفتَرِض أنّ الطَبَقَة الأَدنى مَوثوقَة:
> - Rule #20 يَحرُس الـ runtime (الـ run الواحِد، يَفتَرِض الـ inputs مَعروفَة)
> - Rule #66 يَحرُس الـ ديمومَة (السِجِلّ يَنجو، يَفتَرِض الـ catalog مَوثوق وَقت الكِتابَة)
> - Rule #67 يَحرُس الـ provenance (الـ signed_hash يَغطّي catalog snapshot، يَفتَرِض الـ snapshot الَّذي يَلتَقِطه هو truth في تِلكَ اللَحظَة)
> - **لا rule** يَحرُس أنّ الـ catalog نَفسه — كَ source-of-truth لِكُلّ re-clone مُسَتَقبَليّ — لَم يُلوَّث بَين CI وَ runtime
>
> **ثالِث founding instance لِـ Rule #58 (rule-system self-audit) في يَوم واحِد** (SG-1 صَباحاً → Rule #66؛ SG-2 ظَهراً → Rule #67؛ SG-3 بَعد الظَهر → Rule #68). الـ pattern الـ هَرَميّ يَتَأَكَّد: كُلّ مَرَّة تَتَّضِح الطَبَقَة الأَدنى الَّتي تَفتَرِضها الـ rule الجَديدَة هي نَفسها بِحاجَة إلى حِراسَة.

#### القاعِدَة في سَطر واحِد

> **«كُلّ source-of-truth data في DAL ≥ B (catalog files تَحت `web/public/data/rocket_models/`، library files تَحت `web/public/data/`، baseline fixtures تَحت `core_cpp/tests/baselines/`، canonical schemas تَحت `shared/schemas/`، canonical taxonomy تَحت `docs/system/`) يَجِب أن يَحمِل integrity manifest مَنسوخ في CI + مَفحوص في كُلّ catalog read على الـ runtime. الـ manifest يَضُمّ SHA-256 لِكُلّ ملَفّ regular (recursive، dotfiles + auto-generated sidecars مُستَثناة) + per-rocket root_sha256 + global catalog_root_sha256. الـ CI gate يَرفُض أَيّ PR يُعَدِّل source-of-truth بِلا تَحديث الـ manifest المُقابِل (تَلاعُب مَقصود ⇒ regenerate + review؛ تَلاعُب غَير مَقصود ⇒ reject). الـ runtime hook يَرفَع `<X>TamperedError` على أَيّ drift بَين الـ catalog الحالي وَ الـ sealed manifest، الـ sign endpoint يُترجِمه إلى HTTP 422 صَريح. defense-in-depth ثُلاثيّ: build-time generation + pre-merge gate + runtime verify.»**

#### الـ 6 شُروط الإلزاميَّة

| الحالة | السُلوك |
|---|---|
| Source-of-truth folder جَديدَة في DAL ≥ B (catalog، library، baseline، schema، taxonomy) | يَجِب إنشاء integrity manifest helper في `py_glue/m13_py/server/<name>_integrity.py` (mirror `catalog_integrity.py` pattern) + CLI builder + CI gate + runtime hook. الـ helper يَفحَص كُلّ ملَفّ regular recursive، يَتَجاهَل dotfiles + auto-generated sidecars + matching الـ path conventions |
| Build-time generation | tool في `tools/build_<name>_manifest.py` يَحسُب الـ manifest وَ يَكتُبه (canonical-JSON: `sort_keys=True` + `indent=2` لِـ git diff readability). الـ output deterministic — re-run على unchanged source يُعطي byte-identical file |
| Pre-merge CI gate | `tools/check_<name>_integrity.py` يُقارِن الـ manifest الحاليّ مَع re-build. drift = exit 1 (blocker)؛ missing manifest = exit 2 (distinct، يُميِّز "fresh checkout" عَن "tampered"). الـ output يُعَدِّد الـ drifted files مَع expected + actual SHA-256 (≤ 20 entries، الباقي summarised) |
| Runtime hook في كُلّ source-of-truth read | يُستَدعى مِن الـ helper الَّذي يَقرَأ الـ data (مَثَلاً `vehicles._build_catalog_snapshot` يَستَدعي `catalog_integrity.verify_rocket_integrity` قَبل الـ snapshot). drift = `<X>TamperedError` (subclass of `<X>IntegrityError`)؛ الـ caller يُترجِمها إلى HTTP 422 مَع `rule: "Rule #68"` في الـ detail. مَع `JIHAD_<X>_STRICT=1` (Rule #42)، missing manifest يَصير أَيضاً HTTP 503 loud |
| ادّعاء «session complete» على feature تَلمِس source-of-truth | الـ closure note يُؤَكِّد: «Rule #68: source-of-truth manifest regenerated + check passes + runtime hook wired». لا تَعديل لِـ source-of-truth بِلا regenerate + diff review صَريح |
| **تَعديل أَيّ `rocket_properties.yaml` (أَو أَيّ YAML تَحت `web/public/data/rocket_models/`)** | الـ YAML هو الـ SSOT لَكِنّه **لا يُقرَأ مُباشَرَة إلّا مِن الباكند** (`catalog_scenarios` يَستَخدِم `yaml.safe_load` حَيّاً). **الـ مُتَصَفِّح** (`web/src/api/rockets.ts`) **وَ محمّل C++** (`nlohmann_json`، لا `yaml-cpp`) يَقرآن الـ **JSON twin المُولَّد** (`rocket_properties.json`). لِذا كُلّ تَعديل YAML يَجِب أن يُتبَع فَوراً بِـ **`python3 tools/regenerate_rocket_json.py`** (ثُمّ `--check` = 0 drift) **وَ `python3 tools/build_catalog_manifest.py --write`** قَبل أَيّ ادّعاء «مَوجود في الواجهة». الـ تَحَقُّق عَبر `build_catalog_scenario` (باكند، YAML حَيّ) **لا يُثبِت** أنّ الـ مُتَصَفِّح/C++ يَرَون التَعديل — هُم عَلى الـ JSON. (J-CAT-LIVE.GNC-VERIFY 2026-06-11 — founding instance: عُدِّلَ YAML للقبضة، تَحَقَّقَ الباكند صَحيحاً، لَكِنّ الـ JSON بَقِيَ قَديماً حَتّى سُؤال المُستَخدِم عَن دَور الـ `.json`.) |

#### الـ 4 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: CI gate يَفحَص paths فَقَط (founding instance قَبل J-R7.RULE68.1)
# tools/check_rocket_ssot.py
def main():
    for f in walk_repo():
        if mentions_legacy_path(f):
            fail(f"legacy path reference in {f}")
        # ↑ صِفر hits لِـ sha256/integrity — لا أَحَد يَفحَص المُحتَوى

# ❌ النَمَط 2: index.json بِلا hash fields
{
  "rockets": [
    {"id": "Qabthah1", "name": "Qabthah1", "family": "tactical"}
    # ↑ name + family + config + description... بِلا rootSha256
  ]
}
# attacker يُعَدِّل aero_coeffs.csv، الـ index.json لا يَتَغَيَّر، لا أَحَد يَكتَشِف

# ❌ النَمَط 3: runtime يَأخُذ الـ catalog كَ truth بِلا verification
def _build_catalog_snapshot(catalog_id):
    root = catalog_root() / catalog_id
    # ↓ يَقرَأ مُباشَرَةً بِدون verify_rocket_integrity
    for path in root.rglob("*"):
        ...

# ❌ النَمَط 4: silent skip لِـ missing manifest في production
def verify_rocket_integrity(rocket_id):
    try:
        manifest = load_manifest()
    except FileNotFoundError:
        return  # ← مَمنوع: في strict mode يَجِب أن نَفشَل loud (Rule #13)
```

#### الـ 4 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: shared helper module (single source of truth — Rule #23)
# py_glue/m13_py/server/catalog_integrity.py
def compute_catalog_manifest(root=None) -> CatalogManifest:
    """Walk catalog + hash every file + compute root_sha256."""
    ...

def verify_rocket_integrity(rocket_id, *, strict=None) -> None:
    """Runtime hook: raise CatalogTamperedError on drift."""
    if strict is None:
        strict = bool(os.environ.get("JIHAD_CATALOG_STRICT"))
    try:
        manifest = load_manifest()
    except CatalogManifestMissingError:
        if strict:
            raise
        return  # dev shell: no-op
    actual = compute_rocket_integrity(rocket_id)
    expected = manifest.rockets.get(rocket_id)
    if expected is None:
        raise CatalogTamperedError(f"rocket '{rocket_id}' on disk but missing from manifest")
    if expected.root_sha256 != actual.root_sha256:
        raise CatalogTamperedError(f"rocket '{rocket_id}' drifted: ...")

# ✅ النَمَط 2: thin CLI wrapper (Rule #23)
# tools/build_catalog_manifest.py — calls compute_catalog_manifest + write_manifest
# tools/check_catalog_integrity.py — calls load_manifest + verify_catalog_against_manifest
# Both ≤ 100 lines, the logic lives in the shared module.

# ✅ النَمَط 3: runtime hook wired into the natural read path
# vehicles.py::_build_catalog_snapshot
def _build_catalog_snapshot(catalog_id):
    root = _catalog_root() / catalog_id
    if not root.is_dir():
        raise CatalogNotFoundError(...)
    # Rule #68 hook BEFORE the per-file walk.
    catalog_integrity.verify_rocket_integrity(catalog_id)
    ...

# ✅ النَمَط 4: sign endpoint translates the tamper error to HTTP 422 (Rule #13)
try:
    manifest = _build_sign_manifest(rec.draft)
except catalog_integrity.CatalogTamperedError as exc:
    raise HTTPException(
        status_code=422,
        detail={
            "message": "cannot sign: catalog tampered (manifest drift)",
            "reason": str(exc),
            "rule": "Rule #68 — Source-of-Truth Integrity",
            "remediation": "...",
        },
    ) from exc
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `check_rocket_ssot.py` يَفحَص paths فَقَط | `check_catalog_integrity.py` يَفحَص hashes | path-only gate يَكشِف الـ duplication، لا الـ tampering |
| `index.json` بِلا hash fields | `catalog_manifest.json` فيه `catalog_root_sha256` + per-rocket `root_sha256` | بِلا hash، الـ tamper غَير مَرئيّ |
| Runtime يَفتَح catalog file بِدون verify | helper يَستَدعي `verify_rocket_integrity(id)` قَبل الـ read | كُلّ catalog read يَجِب أن يَكون مُتَحَقَّقاً |
| Manifest builder غَير deterministic (random ordering، wall clock في الـ hash) | `sort_keys=True` + canonical-JSON + timestamps خارِج الـ hash | non-deterministic manifest = false positive drift |
| Auto-generated sidecar (e.g. `rocket_properties.json`) داخِل الـ hash | walker يَتَجاهَل `*.generated.*` + الـ JSON sidecar | كُلّ YAML edit يُرَجِّع JSON ⇒ false drift |
| Dotfiles (`.DS_Store`، `.git/`) في الـ hash | walker يَتَجاهَل `.*` | manifest drift بَين الـ devs + الـ CI لِأَسباب cosmetic |
| `try: load_manifest(); except: pass` صامِت في production | `JIHAD_CATALOG_STRICT=1` يَفرِض loud + dev shells lax | silent skip في production = الـ tamper يَمُرّ |
| Tamper test يَستَخدِم `subprocess.run` فَقَط | combination: في-process helper tests + subprocess CLI tests | الـ in-process أَسرَع + الـ subprocess يُؤَكِّد الـ exit codes |
| Source-of-truth folder جَديدَة بِلا integrity helper | كُلّ folder جَديدَة تَحت `web/public/data/` أَو `core_cpp/tests/baselines/` أَو `shared/schemas/` تَحتاج integrity helper مُماثِل | تَكرار النَمَط على كُلّ source-of-truth جَديد (Rule #23) |
| فَحص الـ data وَقت الـ read فَقَط (لا CI gate) | الـ defense-in-depth ثُلاثيّ (build + CI + runtime) | runtime-only لا يَكفي — الـ tamper بَين CI runs لا يَنكَشِف حَتّى الـ first read |

#### Pattern Reference (لِلتَقليد)

- **Founding instance + الإصلاح**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/catalog_integrity.py` (الـ shared helper) + `@/home/yoga/FULL/m13/tools/build_catalog_manifest.py` (الـ CLI builder) + `@/home/yoga/FULL/m13/tools/check_catalog_integrity.py` (الـ CI gate) + `@/home/yoga/FULL/m13/py_glue/m13_py/server/vehicles.py::_build_catalog_snapshot` (الـ runtime hook المَوصول)
- **الـ test contract**: `@/home/yoga/FULL/m13/py_glue/tests/test_catalog_integrity.py` (30 tests) — manifest determinism + walk skip + drift detection × 5 kinds (modify/add/remove file + add/remove rocket) + load round-trip + JSON malformed + runtime hook clean/tampered/unsealed + strict-mode toggle + sign-endpoint integration × 4 cases + CLI tool integration × 4 + canonical disk format
- **الـ initial manifest**: `@/home/yoga/FULL/m13/web/public/data/rocket_models/catalog_manifest.json` — مُولَّد بِـ `tools/build_catalog_manifest.py --write` لِـ 38 صاروخ، `catalog_root_sha256=292eed6a544a153e…`
- **Anti-pattern reference (الَّذي أَسَّسَ القاعِدَة)**: `@/home/yoga/FULL/m13/tools/check_rocket_ssot.py` — صِفر hits لِـ `sha256`/`integrity`/`hash` رَغم أنّه الـ "rocket SSOT drift gate". يَحرُس paths، لا content

#### Scope

تَنطَبِق على كُلّ source-of-truth data في DAL ≥ B:
- **Rocket catalog** (`web/public/data/rocket_models/` — الـ founding instance، closed J-R7.RULE68.1)
- **Sensor / actuator libraries** (`web/public/data/sensors/`، `web/public/data/actuators/` — لَو ظَهَرَت كَ separate folders)
- **Baseline fixtures** (`core_cpp/tests/baselines/<algo>/*.csv` + `*.meta.yaml` — Rule #19 — يُكَمَّل بِـ integrity manifest)
- **Canonical schemas** (`shared/schemas/*.yaml` — الـ enum taxonomy، الـ generated mirror files)
- **Canonical taxonomy registries** (`docs/system/{vehicle_taxonomy,MDB,DEPRECATIONS,KPI_FORMULA_REGISTRY}.yaml` — يَدخُل فيها CI gates، يَجِب أن لا تَتَلَوَّث بَين builds)
- **Manifest-style sidecars** (`web/public/data/rocket_models/<id>/datasheet.yaml` — مَشمولَة في الـ catalog manifest)

لا تَنطَبِق على:
- **Generated code** (`*_generated.{py,hpp,ts,cpp}`) — الـ generator هو الـ source، الـ generated file derivative؛ يَكفي verify الـ generator
- **Build artifacts** (`build/`، `dist/`، `_deps/`) — يُعاد بِناؤها، لَيست source-of-truth
- **DAL D pure UI assets** (`web/public/icons/`، `web/public/fonts/` — لا تُؤَثِّر على الـ simulation)
- **Test fixtures** الَّتي تَستَخدِم env override لِـ per-test temp dir (مُحَصَّنَة بِالـ isolation، لَيست production source)
- **MCAP recordings + audit logs** (مَكتوبَة في runtime، لَيست authored data)

#### Enforcement

- **CI gate** `tools/check_catalog_integrity.py` ✅ مَبنيّ J-R7.RULE68.1 — مُجَدوَل لِـ blocking في `.github/workflows/test.yml` (`python tools/check_catalog_integrity.py --check`)؛ exit 0 = no drift، exit 1 = drift detected (مَع per-file diff في stderr)، exit 2 = manifest missing (distinct from drift)
- **Runtime hook** ✅ مَبنيّ J-R7.RULE68.1 — `catalog_integrity.verify_rocket_integrity()` يُستَدعى مِن `vehicles._build_catalog_snapshot()` قَبل الـ per-file walk؛ tampering = `CatalogTamperedError` → HTTP 422 مَع `rule: "Rule #68"` في الـ detail
- **Strict mode** `JIHAD_CATALOG_STRICT=1` (Rule #42 naming) — production deploys يَفعَّلوها فَيَصير missing manifest فَشَل loud (HTTP 503)؛ dev shells lax (no-op لِكَيلا يَكسِر الـ sign على fresh checkout)
- **Builder tool** `tools/build_catalog_manifest.py` ✅ مَبنيّ J-R7.RULE68.1 — `--write` (regenerate)، `--report` (preview)، `--check` (mirror of CI gate)
- **Initial sealed manifest** ✅ مُولَّد J-R7.RULE68.1 — `web/public/data/rocket_models/catalog_manifest.json` يَحوي 38 صاروخ، `catalog_root_sha256=292eed6a544a153e…`
- **مُؤَجَّل لِـ J-R7.RULE68.2** (الـ wider sweep): integrity helpers لِـ `baselines/`، `shared/schemas/`، `docs/system/*REGISTRY*.yaml`. كُلّ source-of-truth جَديدَة تَحتاج helper مُماثِل
- **CI integration session** `J-R7.RULE68.3`: إضافَة الـ `check_catalog_integrity.py` step إلى `.github/workflows/test.yml` (blocking)

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | كَيف يَتَكامَل مَع #68 |
|---|---|---|
| **#13** Fail-loud | exception → audit + propagate | #68 يَفرِض: `CatalogTamperedError` loud، `JIHAD_CATALOG_STRICT=1` يَجعَل missing manifest loud أَيضاً |
| **#23** Reusability | shared helper بَدَل copy-paste | `catalog_integrity.py` هو single source of truth — الـ tools + الـ runtime + الـ tests كُلُّها تَستَدعيه |
| **#42** JIHAD_* env naming | env vars discipline | `JIHAD_CATALOG_PATH` (test override) + `JIHAD_CATALOG_MANIFEST_PATH` (test override) + `JIHAD_CATALOG_STRICT` (production opt-in) — كُلُّها تَتبَع naming convention |
| **#66** Durable Evidence | السِجِلّ يَنجو بَعد restart | #68 يُكَمِّل: #66 يَحرُس أنّ السِجِلّ يَبقى، #68 يَحرُس أنّ الـ catalog الَّذي يَنجو هو الـ catalog المَوثوق |
| **#67** Artifact Provenance | الـ signed_hash يَغطّي catalog snapshot | #67 يَلتَقِط الـ catalog كَ truth في لَحظَة التَوقيع؛ #68 يَضمَن أنّ الـ catalog في لَحظَة التَوقيع هو الَّذي وافَقَ عَلَيه CI — بَدون #68، الـ snapshot يَلتَقِط الـ tampered catalog كَ truth |
| **#58** Rule-system self-audit | meta-review دَوريّ | **Rule #68 هو ثالِث founding instance لِـ Rule #58 في يَوم واحِد** — يُثبِت أنّ الـ meta-audit يَكشِف pattern هَرَميّ (السَطر السُفليّ مَفروض mai، الـ rule العُليا تَفتَرِضه مَوثوق، حَتّى يَتَّضِح أنّه نَفسه بِحاجَة إلى حِراسَة) |

#### F68 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F68 | Tampered source-of-truth (الـ catalog files / library files / baseline fixtures / canonical schemas / canonical taxonomies الَّتي تَدخُل النِظام مِن CI ثُمّ تَتَلَوَّث بَين الـ deploy وَ الـ runtime read بِدون فَحص — attacker / mis-edit / supply-chain compromise يُعَدِّل `aero_coeffs.csv` أَو `thrust_curve.csv` أَو `rocket_properties.yaml`؛ الـ Rule #67 يَلتَقِط الـ tampered file كَ truth في الـ snapshot الَّذي يَأخُذه عِندَ التَوقيع — كُلّ re-clone جَديد بَعد التَلَوُّث يَدخُل في chain «شَرعيّ» لَكِنّ يَعكِس physics مَكسورَة؛ verify-provenance بَعد ذَلِك يُقارِن الـ tampered catalog بِـ snapshot أَخَذه مِن نَفس الـ tampered catalog → دائِماً `ok=true` → الـ tampering غَير مَرئيّ كامِلاً؛ kein cryptographic attack لازِم — تَعديل ملَفّ واحِد يَكفي؛ MIL-STD-882E §4.3.7 (hazard control tampering) مَكسور — الـ aero CSV هو safety-critical data؛ founding instance 2026-06-04 SG-3 في `check_rocket_ssot.py` (صِفر hits لِـ sha256/integrity/hash) + `index.json` (صِفر hash fields)؛ Rule #20 يَحرُس runtime، #66 يَحرُس storage durability، #67 يَحرُس signed artifact provenance — لَكِنّ لا rule يَحرُس مَصدَر الـ data نَفسه (source-of-truth integrity)) | Rule #68 `tools/check_catalog_integrity.py` (CI gate — يُقارِن `catalog_manifest.json` مَع re-hash، exit 1 على drift، exit 2 على missing) + `tools/build_catalog_manifest.py` (CLI builder — `--write`/`--report`/`--check`) + `py_glue/m13_py/server/catalog_integrity.py` (shared helper — `compute_catalog_manifest` + `verify_rocket_integrity` + `CatalogTamperedError` + `CatalogManifestMissingError`) + `vehicles._build_catalog_snapshot` runtime hook (verify قَبل snapshot، tampering → CatalogTamperedError → HTTP 422 مَع `rule: "Rule #68"`) + `JIHAD_CATALOG_PATH` + `JIHAD_CATALOG_MANIFEST_PATH` + `JIHAD_CATALOG_STRICT` envs (Rule #42) + `web/public/data/rocket_models/catalog_manifest.json` (sealed manifest، 38 صاروخ، `catalog_root_sha256=292eed6a544a153e…`) + Pattern References (`catalog_integrity.py` post-J-R7.RULE68.1 + `tools/build_catalog_manifest.py` + `tools/check_catalog_integrity.py`) + Anti-pattern reference الحَيّ (`check_rocket_ssot.py` يَحرُس paths فَقَط — صِفر hits لِـ hash؛ `index.json` بِلا hash fields) |
| F70 | Stale-state sign-off (side-effect action — sign، lock، release، deploy، commit — يُكمِل بَعد فَشَل صامِت في pre-action helper مِثل save/flush/sync؛ الـ helper يُرجِع `void` + يَكتُب toast فَقَط، الـ caller لا يَفحَص + يُكمِل، الـ side-effect يَختِم على state أَسبَق مِن ما رَآه المُشَغِّل؛ الـ signature/hash/lock شَرعيّ تَقنياً، الـ Rule #67/#68 stays green، لَكِنّ السِجِلّ يُمَثِّل state يُخالِف ما وافَقَ عَلَيه المُشَغِّل؛ نَفس catastrophic level كَـ SG-2 لَكِنّ في بُعد زَمَنيّ بَدَل مَكانيّ؛ founding instance 2026-06-04 SG-6: `useVehicleStore::flush(): Promise<void>` يَبتَلِع 422، `signDraftServer` يُكمِل، الـ POST /sign يَختِم على pre-PATCH state؛ Rule #13 لا يَكشِف (الـ toast «loud»)، Rule #67/#68 لا يَكشِف (الـ snapshot شَرعيّ)؛ بِدون backend OCC، أَيّ frontend bug يَتَجاوُز الـ atomicity gate يُصبِح catastrophic) | Rule #70 `useVehicleStore::flush(): Promise<boolean>` (returns checkable result) + `signDraftServer` يَفحَص `flushOk` + workflow-level error message + `signVehicle(id, summary, expectedVersion?)` يُمَرِّر OCC guard + `SignRequest.expected_version: Optional[int]` Pydantic + `sign_vehicle` HTTP 409 envelope مَع `{message, reason, rule, stored_version, expected_version}` + 9 backend wire tests + 3 frontend mount tests + 3 existing tests مُصَحَّحَة لِتَكشِف silent flush failure + Pattern References (`useVehicleStore::flush` post-J-R7.RULE70.1 + `sign_vehicle` 409 branch) + Anti-pattern reference الحَيّ (`useVehicleStore::flush` pre-J-R7.RULE70.1: `Promise<void>` يَبتَلِع 422، الـ sign يُكمِل على stale state) |
| F71 | Lost-update via concurrent mutations (Tab A و Tab B يُعَدِّلان نَفس الـ resource في وَقت واحِد، الـ second writer يَدوس على الأَوَّل بِالكامِل لِأنّ الـ PATCH endpoint لا يَفحَص `If-Match` أَو equivalent OCC؛ أَسوَأ بِـ shallow merge: حَتّى partial PATCH يَدوس siblings — `{"frame": {"length": 1.5}}` يَدوس diameter + wallThickness صامِتاً؛ الـ Tab الأُولى تَستَمِرّ تَعرِض الـ local state القَديم وَ لا تَعرِف؛ لَو Tab الأُولى تُوَقِّع، الـ Rule #70 يَكشِف stale-version لِلـ SIGN لَكِنّ الـ data الـ ضائِعَة بَين الـ writes لا تَرجِع؛ founding instance 2026-06-04 SG-7: `vehicles.py::patch_vehicle_draft` بِلا `If-Match` parameter + `_merge_patch` shallow — 0 hits لِـ If-Match/ETag/expected_version في الكود قَبل الـ fix؛ Rule #14 لا يَكشِف (no schema drift)، Rule #20 لا يَكشِف (each PATCH deterministic standalone)، Rule #70 لا يَكشِف (يَحرُس Sign فَقَط، لَيس PATCH)؛ CWE-362 race condition + lost-update anomaly مَنشور في ANSI SQL-92 § 4.28 + RFC 7232 § 2.1 ETag rationale) | Rule #71 `_deep_merge(base, patch)` recursive merge (RFC 7396 subset) + `patch_vehicle_draft` `If-Match` header support + HTTP 409 envelope مَع `{message, reason, rule, stored_version, expected_version}` كامِل + tolerant على client-ahead (`<` لا `!=`) + accept quoted + bare ETag values + reject 0/negative as 400 (distinct from stale 409) + `patchVehicleDraft(id, patch, expectedVersion?)` 3rd arg in TS wrapper + `flush()` passes `serverVersion.value` as `If-Match` + `isStaleVersion(e)` discriminator from "signed and frozen" 409 + `refetchAfterStaleVersion()` recovery helper (refetch → replace local → warn → return false) + 16 tests (12 backend wire + 4 frontend mount) + 1 legacy test updated for 3-arg patch signature + Pattern References (`_deep_merge` + `isStaleVersion` + `refetchAfterStaleVersion` chain) + Anti-pattern reference الحَيّ (`patch_vehicle_draft` pre-J-R7.RULE71.1: 0 OCC + shallow merge — the SG-7 minimal-reproduction has Tab A's lengthM=2 silently clobbered by Tab B's {frame: {diameterM: 0.2}} in 2 lines of code) + composes with Rule #70 (lost-update + stale-sign barrier complete across mutation + seal layers) |
| F72 | Undeclared design regime literal (hardcoded `/*<param>=*/<literal>` داخِل design solver بِلا تَسجيل في `APPROXIMATION_REGISTRY.yaml::hardcoded_design_params` block — الـ literal يَنشُر regime ضِمنيّ على كُلّ الـ codebase، صامِتاً، بِلا escape hatch لِلـ caller الَّذي يَطير خارِج الـ regime؛ Rule #34 schema gate لا يَكشِفه — يَفحَص entries المَوجودَة لا الـ converse؛ Rule #37 لا يَكشِفه — scope production paths لا design helpers؛ founding instance 2026-06-04 SG-8: `static_margin.cpp:127-129` `/*mach=*/0.3` hardcoded بِلا تَسجيل، الـ Page 1.9 traffic-light + Rule #18 classifier كِلاهُما يَستَخدِم Mach 0.3 رَغم الـ vehicle's operational Mach 0.7/2.0؛ LRASM-class بِـ cruise Mach 0.7 يَحصُل green badge بَينَما الـ SM الفِعليّ marginal (operator يَختار PID → controller غَير كافٍ في الـ field)؛ ATGM Mach 2 يَحصُل red badge بَينَما الـ SM فِعليّ super-stable (operator يَختار LQR over-engineered)؛ transonic CP migration 0.5-2 cal بَين Mach 0.85-1.15 غَير مَرئيّ بِالكامِل؛ CWE-1041 + DO-178C §6.4.4.2 «verification of design» لِلـ envelope عَبر operational regime مَكسور) | Rule #72 `compute_static_margin(spec, frac, mach=kDefaultDesignTimeMach)` Mach-aware overload + `compute_static_margin_envelope(spec, frac, M_lo, M_hi, N)` worst-case variant + `StaticMarginResult.mach` output provenance + `APPROXIMATION_REGISTRY.yaml::static_margin_barrowman::hardcoded_design_params` block (4 mandatory fields per item: param/location/valid_regime/outside_regime_behavior + escape_overload/escape_envelope/waiver) + `tools/check_approximation_hardcoded_params.py` CI gate (regex AST scan + per-file matching + per-item schema check + HELPER_ONLY_FILES allow-list + waiver support) + 8 backend C++ tests (Rule72_* in test_wing_lift.cpp) + 8 gate unit tests (Rule #59) + Pattern Reference (`static_margin_barrowman` + `acceptance_three_loop` canonical-Bode literals) + Anti-pattern reference الحَيّ (`static_margin.cpp:127-129` pre-fix: silent Mach freeze without registry entry, escape hatch, or `applicable_regimes` mention) + composes with Rule #34 (shape) + Rule #36 (provenance) + Rule #37 (production paths) + Rule #18 wider sweep deferred to J-R7.RULE72.2 |
| F73 | Run-result identity loss (run-time computation endpoint يُنتِج result + يَرجِعه إلى UI، لَكِنّ بِلا identity binding على ما-كانَت-عَلَيه الـ inputs؛ الـ UI يَعرِض الـ result بِجانِب الـ live draft side panel، الـ operator يَفتَرِض الـ زَوج يُمَثِّل نَفس الـ state — وَ الـ result تَمَّ حِسابها لِـ snapshot أَسبَق؛ founding instance 2026-06-04 SG-9: operator hits Run بِـ mass=50، يَفتَح Page 1.6 يُغَيِّر mass=60، يَعود لِـ Stage 4، يَرى apogee=12km مَحسوب لِـ mass=50 بَجانِب «Vehicle: 60 kg» في side panel، يَوَقّع certification report مَع الـ زَوج الخاطِئ؛ Rule #67/#68/#70/#71 stays green — الـ signed_hash لا يَخلَط، الـ catalog سَليم، الـ sign atomic، الـ PATCH OCC-checked — لَكِنّ الـ engineering decision pinned to numbers الـ visible UI لا تُمَثِّلها؛ Rule #36 يَحرُس الـ displayed value tracks to backend source (not fabricated) لَكِنّ لا يَفحَص هَل الـ source يُمَثِّل الـ same state الـ visible؛ CWE-345 + DO-178C §6.3.3 «test results shall be traceable to inputs» مَكسور) | Rule #73 `RunRequest.vehicle_draft_version + .mission_draft_version` (Optional[int], ge=1) + `RunSnapshot` Pydantic model (4 fields: request_hash + echoed versions + captured_at) + `RunResponse.run_snapshot` (Optional, always populated) + server-side deterministic SHA-256 hash (sort_keys + tight separators on canonical-JSON) + `useSimStore.lastRunSnapshot` ref + `runResultIsStale` computed (uses `>` not `!=` for client-ahead tolerance) + `useSimStore.runSim` forwards `useVehicleStore().serverVersion ?? null` + `<RunStalenessBanner>` Vue component (severity-styled + edit count + age display + re-run emit) + Page 4.5 Review mounted with `@re-run` handler routing to Page 4.1 + 8 backend wire tests (`test_run_snapshot_identity.py`) + 9 frontend mount tests (`RunStalenessBanner.spec.ts`) + Pattern References (`schemas.py::RunSnapshot` + `app.py::run_sim` capture + `useSimStore::runResultIsStale` + `RunStalenessBanner.vue`) + composes with Rule #71 (consumes the `serverVersion` Rule #71 creates) + Rule #67 converse-pair (#67 sign-time provenance, #73 run-time provenance) + Rule #36 strengthens (displayed value + traceable source identity) |

#### السُؤال 61 في الـ checklist

**Source-of-Truth Integrity (Rule #68)** — هَل أَيّ source-of-truth folder في DAL ≥ B (rocket catalog، sensor library، actuator library، baseline fixtures، canonical schemas، canonical taxonomy registries) بِلا integrity manifest helper + CLI builder + CI gate + runtime hook؟ هَل الـ manifest يَحوي SHA-256 لِكُلّ ملَفّ regular (recursive)؟ هَل الـ walker يَتَجاهَل dotfiles + auto-generated sidecars (وَإلّا false-positive drift عَلى كُلّ regenerate)؟ هَل الـ canonical-JSON `sort_keys=True` + `indent=2` (لِـ git diff readability + determinism)؟ هَل الـ root_sha256 مُحَسَّب كَ SHA-256 لِـ canonical-JSON لِلـ sorted files dict؟ هَل الـ CI gate يُقارِن الـ manifest الحاليّ مَع re-build في كُلّ PR؟ هَل drift = exit 1 (per-file diff في stderr)؟ هَل missing manifest = exit 2 (distinct مِن drift)؟ هَل الـ runtime hook يُستَدعى مِن الـ helper الَّذي يَقرَأ الـ data (نَمَط `verify_rocket_integrity()` في `_build_catalog_snapshot()`)؟ هَل الـ tampering tested → exception loud (CatalogTamperedError) → HTTP 422 مَع `rule: "Rule #68"` في الـ detail؟ هَل `JIHAD_<X>_STRICT=1` (production) يَفرِض missing manifest = loud (HTTP 503)؟ هَل dev shells lax (no-op على missing) لِكَيلا تَكسِر الـ sign على fresh checkout؟ هَل الـ initial manifest مُولَّد + مُلتَزَم في git؟ هَل offline auditor مَع manifest JSON + الـ catalog files يَستَطيع verify بِنَفس الـ helper الـ runtime يَستَخدِمه؟ السُؤال الحاسِم: «لَو شَخص عَدَّلَ ملَفّاً في الـ catalog بَعد آخِر CI run، هَل يَكشِف النِظام التَعديل قَبل sign جَديد؟ لَو لا — Rule #68 violation.»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-68` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.
