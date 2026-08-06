> Rule #92 — Runtime Catalog Integrity Discipline (Sandbox-Run Catalog Trust)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #92 — Runtime Catalog Integrity Discipline (Sandbox-Run Catalog Trust)

> أُسِّسَت **2026-06-05** بَعد F-EXPERT-D10: الـ `POST /api/runs` sandbox iteration path كانَ يَقرَأ `aero_coeffs.csv` / `thrust_curve.csv` مُباشَرَةً مِن `web/public/data/rocket_models/<preset>/` بِدون أَيّ integrity check. الـ Rule #68 (Source-of-Truth Integrity) لَه scope ضَيِّق: sign-time فَقَط (`vehicles.sign` + `missions.lock` + `_provenance.build_catalog_snapshot`). بَين الـ CI run (آخِر integrity verify) وَ الـ sign-time (الـ first Rule #68 fire on next sign)، أَيّ tampering يَلحَق بِالـ catalog files كانَ يَتَسَلَّل إلى الـ sandbox runs لِساعات/أَيّام. الـ operator يَتَّخِذ engineering decisions على tampered physics قَبل ما يَكتَشِف. الـ certification chain تَبقى مَحميَّة (Rule #68 يَفير عِندَ الـ sign) لَكِنّ الـ engineering effort الـ مُهدَر + الـ mental model الـ مُضَلِّل = damage حَقيقيّ.
>
> Founding instance سادِس-عَشَر لِـ Rule #58 في cascade 2026-06-04→05. الـ pattern: الـ Rule #68 يَفتَرِض أنّ الـ catalog مَحميّ بِالـ CI gate، الـ runtime لا يَحتاج إعادَة فَحص. هذا الافتِراض يَترُك نافِذَة حَرِجَة بَين الـ event-based CI check وَ الـ state-based runtime read.

#### القاعِدَة في سَطر واحِد

> **«كُلّ pre-sign path في DAL ≥ B يَقرَأ مِن `web/public/data/rocket_models/<id>/` (sandbox runs + sim previews + WS telemetry + الـ design helpers الَّتي تَستَخدِم نَفس الـ catalog) يَجِب أن يَستَدعي `catalog_integrity.ensure_verified_for_run(preset_name)` كَ first line — لَيس فَقَط sign-time. الـ check mtime-cached (O(1) عَلى الـ hot path، O(N files) عَلى الـ first call أَو cache invalidation). الـ failure يَتَرجَم إلى HTTP 503 مَع `rule: "Rule #92"` envelope في الـ run endpoint + WS error frame في الـ live-telemetry path (Rule #14 cross-protocol parity).»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| `presets.build_simulator_with_aero_report(preset_name)` (الـ canonical entry — `build_simulator` يُفَوِّض إلَيه) | يَدعو `catalog_integrity.ensure_verified_for_run(preset_name)` كَ first executable statement (بَعد الـ docstring + قَبل `get_preset(preset_name)`) |
| `app.py::run_sim` (REST) + `app.py::stream_telemetry` (WS) | يَلُفّ `_build_full_simulator_from_request` بِـ try/except يَلتَقِط `CatalogTamperedError` + `CatalogManifestMissingError` + يُحَوِّلهما إلى HTTP 503 (REST) أَو WS error frame (parity) مَع envelope `{message, reason, rule: "Rule #92 ...", preset, remediation}` |
| الـ escape hatch `_skip_runtime_catalog_check=True` | يَبقى داخِل الـ test tree (`py_glue/tests/`، `tools/tests/`). أَيّ استِخدام production = blocker |
| الـ bypass env `JIHAD_CATALOG_RUNTIME_BYPASS` | تُحَدَّد فَقَط مِن الـ operator runtime (env shell)، لا تُكتَب في الـ source. الـ catalog_integrity module نَفسه يَقرَأها (الـ implementation site الوَحيد المَسموح بِه يَتَعامَل مَع الـ env name) |

#### الـ 3 أَنماط مَحظورَة + مَسموحَة

```python
# ❌ النَمَط 1: presets.build_simulator يَقرَأ الـ catalog بِلا verify
def build_simulator_with_aero_report(preset_name, ...):
    preset = get_preset(preset_name)  # ← يَفتَح aero_coeffs.csv قَبل أَيّ integrity check
    return Simulator(preset)

# ❌ النَمَط 2: app.py::run_sim بِلا تَرجَمَة CatalogTamperedError
@app.post("/api/runs")
def run_sim(req):
    sim = _build_full_simulator_from_request(req)  # ← يُسبِب HTTP 500 غامِض
    return sim

# ❌ النَمَط 3: production code يُعَيِّن الـ bypass env
import os
os.environ['JIHAD_CATALOG_RUNTIME_BYPASS'] = '1'  # ← يَكسِر الـ runtime check دائِماً

# ✅ النَمَط 1: verify كَ first line في الـ canonical entry
def build_simulator_with_aero_report(preset_name, ..., _skip_runtime_catalog_check=False):
    """..."""
    if not _skip_runtime_catalog_check:
        catalog_integrity.ensure_verified_for_run(preset_name)
    preset = get_preset(preset_name)
    return Simulator(preset)

# ✅ النَمَط 2: HTTP 503 envelope في الـ REST + WS paths
@app.post("/api/runs")
def run_sim(req):
    try:
        sim, ... = _build_full_simulator_from_request(req)
    except catalog_integrity.CatalogTamperedError as exc:
        raise HTTPException(503, detail={
            "message": "cannot run: catalog tampered (manifest drift)",
            "reason": str(exc),
            "rule": "Rule #92 — Runtime Catalog Integrity Discipline",
            "preset": req.preset,
            "remediation": "Regenerate the manifest via `tools/build_catalog_manifest.py --write` ...",
        }) from exc
    return ...

# ✅ النَمَط 3: bypass env عَبر runtime shell فَقَط
# (في deployment runbook، لَيس في الـ source)
# JIHAD_CATALOG_RUNTIME_BYPASS=1 uvicorn m13_py.server:app
```

#### Pattern Reference (لِلتَقليد)

- **Founding implementation**:
  - `py_glue/m13_py/server/catalog_integrity.py::ensure_verified_for_run` — mtime-cached wrapper around `verify_rocket_integrity` (Rule #23 single source of truth: same behaviour matrix as the sign-time check, just cached)
  - `py_glue/m13_py/server/catalog_integrity.py::_max_mtime` — recursive max-mtime walker (skips dotfiles, same exclusions as `compute_rocket_integrity`)
  - `py_glue/m13_py/server/catalog_integrity.py::reset_runtime_verifier_for_tests` — explicit cache reset for test isolation (called by the `tmp_catalog` fixture in `test_catalog_integrity_runtime.py`)
  - `py_glue/m13_py/server/presets.py::build_simulator_with_aero_report` — calls the verify as first executable statement, with `_skip_runtime_catalog_check` opt-out for tests
  - `py_glue/m13_py/server/presets.py::build_simulator` — shim, forwards `_skip_runtime_catalog_check` through to the canonical entry
  - `py_glue/m13_py/server/app.py::run_sim` (REST) + `stream_telemetry` (WS) — try/except blocks that translate the integrity errors to operator-facing envelopes
- **CI gate**: `tools/check_runtime_catalog_verification.py` — scans `presets.py` + `app.py` for the wiring contract + flags bypass-in-flight-code violations
- **Allow-list**: `docs/system/RUNTIME_CATALOG_VERIFY_ALLOW_LIST.yaml` (empty founding — baked-in default covers tests + the gate itself)
- **Env knobs (Rule #42)**:
  - `JIHAD_CATALOG_STRICT` (Rule #68 existing) — production deploy strict mode (missing manifest raises)
  - `JIHAD_CATALOG_RUNTIME_STRICT` (Rule #92 new) — Rule #92-specific strict mode; defaults to `JIHAD_CATALOG_STRICT` so one env knob covers both layers
  - `JIHAD_CATALOG_RUNTIME_BYPASS` (Rule #92 new) — emergency bypass, logged loud (stderr WARN — Rule #13) every time it fires
- **Test coverage**:
  - `py_glue/tests/test_catalog_integrity_runtime.py` — 12 integration tests covering: happy path + cache discipline (3) + tampering detection (4: modified / added / removed / unknown rocket) + env modes (4: lax / runtime-strict / legacy-strict / bypass) + end-to-end POST /api/runs → HTTP 503 with envelope (1)
  - `tools/tests/test_check_runtime_catalog_verification.py` — 9 gate unit tests (Rule #59 compliance: 3 negative + 2 positive + 2 allow-list + 2 live-repo / CLI)
- **Anti-pattern reference الحَيّ (الَّذي أَسَّسَ القاعِدَة)**: pre-J-EXPERT-D10.RULE92 `presets.build_simulator_with_aero_report` كانَ يَستَدعي `get_preset(preset_name)` مُباشَرَةً → الـ registry يَفتَح `aero_coeffs.csv` بِدون أَيّ integrity check. الـ founding session اكتَشَفَ أَيضاً أنّ الـ production catalog manifest كانَ stale (38 rocket_properties.yaml drifts) — هذا exactly الـ scenario Rule #92 يَكشِفه، وَ تَمَّ regenerate الـ manifest كَ part of the closure.

#### Scope + Enforcement

تَنطَبِق على:
- `py_glue/m13_py/server/presets.py` (الـ 2 entry points — closed J-EXPERT-D10.RULE92)
- `py_glue/m13_py/server/app.py` (REST `/api/runs` + WS `/ws/telemetry` — closed J-EXPERT-D10.RULE92)
- أَيّ surface مُسَتَقبَليّ يَستَدعي `presets.build_simulator*` (المُتَطَلَّب وَراء الـ verify يَنفِذ بِالـ encapsulation)
- أَيّ surface مُسَتَقبَليّ يَقرَأ مِن `catalog_root()` مُباشَرَةً — يَجِب أن يَستَدعي الـ verify (wider sweep إذا اكتُشِفَت instance جَديدَة)

لا تَنطَبِق على:
- الـ sign-time paths (Rule #68 يُغَطّيها بِالفِعل)
- Read-only consumers (الـ wizard's `<RocketPicker>` يَقرَأ metadata من `index.json` فَقَط، لا physics files)
- Generated code + test fixtures
- DAL D pure UI (theming، sidebar)

CI gate `tools/check_runtime_catalog_verification.py` blocking from day one (founding ships clean: presets.py + app.py both wire، 12 integration + 9 gate tests passing).

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #92 |
|---|---|
| **#68** Source-of-Truth Integrity | #68 يَحرُس sign-time؛ #92 يَحرُس run-time. الاثنان مَعاً = catalog integrity مَحفوظَة على كُلّ مَسار يَلمِس الـ files |
| **#67** Artifact Provenance | الـ signed records تَحوي catalog snapshot (Rule #67). #92 يَضمَن أنّ الـ snapshot الَّتي تَلتَقَط في الـ sign-time لَم تُلَوَّث في الـ runs قَبل ذَلِك |
| **#23** Reusability (SoT) | `ensure_verified_for_run` يُفَوِّض إلى `verify_rocket_integrity` لِنَفس الـ behaviour matrix — لا duplicate. الـ thresholds + the exception hierarchy + the env semantics single source of truth |
| **#13** Fail-loud | الـ tampering → CatalogTamperedError → HTTP 503 loud (لَيس silent fallback) |
| **#42** JIHAD_* env naming | الـ 3 envs (`JIHAD_CATALOG_STRICT`، `JIHAD_CATALOG_RUNTIME_STRICT`، `JIHAD_CATALOG_RUNTIME_BYPASS`) تَتبَع الـ naming convention |
| **#14** Cross-Protocol Response Parity | الـ REST 503 envelope + WS error frame يَحمِلان نَفس الـ `{message, reason, rule, preset, remediation}` shape — operator يَرى نَفس الـ detail في الـ 2 protocols |
| **#58** Self-Audit | founding instance سادِس-عَشَر |

#### F92 fault class

اِنظُر الـ summary table أَدناه (entry F92).

#### السُؤال 83 في الـ checklist

**Runtime Catalog Integrity (Rule #92)** — هَل أَيّ pre-sign path في DAL ≥ B يَقرَأ مِن `web/public/data/rocket_models/<id>/` بِدون استِدعاء `catalog_integrity.ensure_verified_for_run`؟ هَل `presets.build_simulator_with_aero_report` يَدعو الـ verify كَ first executable statement؟ هَل `app.py::run_sim` (REST) + الـ WS telemetry handler يَلُفّان الـ build call بِـ try/except يُحَوِّل `CatalogTamperedError` + `CatalogManifestMissingError` إلى HTTP 503 / WS error frame مَع envelope `{message, reason, rule: "Rule #92 ...", preset, remediation}`؟ هَل أَيّ استِخدام لِـ `_skip_runtime_catalog_check=True` خارِج الـ test tree؟ هَل أَيّ كود في الـ source يُعَيِّن `JIHAD_CATALOG_RUNTIME_BYPASS` (يَجِب أن يَكون runtime env فَقَط)؟ هَل `tools/check_runtime_catalog_verification.py` يَجتاز؟ هَل الـ production manifest synced مَع الـ catalog (إذا كانَ drift، Rule #92 سَيَكشِفها في الـ first run بَعد deploy)؟ السُؤال الحاسِم: «لَو شَخص يُغَيِّر `aero_coeffs.csv` لِـ rocket في الـ production filesystem الآن، هَل الـ next sandbox run يَكشِف ذَلِك بِـ HTTP 503، أَم يَستَهلِك الـ tampered values + يُعطي wrong physics لِساعات قَبل ما الـ sign-time check يَفير؟»

---
