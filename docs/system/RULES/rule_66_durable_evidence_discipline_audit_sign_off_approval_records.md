> Rule #66 — Durable Evidence Discipline (Audit / Sign-off / Approval Records Survive Restart)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #66 — Durable Evidence Discipline (Audit / Sign-off / Approval Records Survive Restart)

> أُسِّسَت **2026-06-04** بَعد المُستَخدِم اكتَشَفَ SG-1: «الـ Audit Chain يَعيش في الذاكِرَة فَقَط — Catastrophic». الـ `py_glue/m13_py/server/audit.py` كانَ يَحفَظ كُلّ سِجِلّ Ed25519-signed audit في `List[AuditEntry]` بِالـ RAM فَقَط — 0 hits لِـ `sqlite`/`persist`/`conn`. كُلّ server restart = كُلّ history يَختَفي، الـ tamper-evident chain يَنكَسِر عِندَ كُلّ deploy، DO-178C §11.13 (software life cycle data — audit durability) FAILED. الـ 5-Whys (Rule #15) كَشَفَ أنّ Rule #45 (Global State) قَبِلَ `_ENTRIES` كَ allow-listed mutable singleton — لَكِنّ كُلّ القَواعِد الـ 65 السابِقَة سَأَلَت «هَل الكود يَعمَل أَثناء التَشغيل؟»، لا واحِدَة سَأَلَت «ماذا يَبقى بَعد إيقاف العَمَل؟». فِئَة كامِلَة (الديمومَة) خارِج النِظام.

> القَواعِد السابِقَة تَحرُس **سَلامَة الكود وَهو يَعمَل**: #20 (نَفس inputs → نَفس outputs خِلال الـ run الواحِد)، #26 (الـ tick يَنتَهي قَبل الـ deadline داخِل الـ run)، #29 (9 essential tests قَبل القُفل)، #45 (لا state عالَميَّة فَوضَوِيَّة في الـ memory). **Rule #66 يَحرُس ما يَنجو بَعد الإيقاف** — الجانِب الَّذي تَجاهَلَه كُلّ التَصميم السابِق.

#### القاعِدَة في سَطر واحِد

> **«كُلّ سِجِلّ يُعتَبَر «دَليلاً رَسمياً» (audit chain entry، approval signature، sign-off manifest، Ed25519 signed artifact، DO-178C §11.13 life-cycle data، MIL-STD-882E hazard log، authority decision) يَجِب أن يَحيا على القُرص — أَو في storage مَنيع لِلـ restart — **قَبل** أن يُعتَبَر مَكتوباً. الـ in-memory list/dict/set كَ الـ source of truth الوَحيد لِسِجِلّ رَسميّ = blocker. الـ write-through إلزاميّ (قُرص أَوَّلاً، ذاكِرَة على نَجاح القُرص فَقَط — Rule #13). الـ load عِندَ البَدء يَفحَص الـ integrity (chain links + signatures + hashes) وَيَفشَل بِصَوت عالٍ لَو مَكسور — لا silent partial load.»**

#### الـ 5 شُروط الإلزاميَّة

| الحالة | السُلوك |
|---|---|
| سِجِلّ DAL ≥ B مَحفوظ في `List`/`Dict`/`Set` على module level وَ يَدخُل في **audit chain أَو certification evidence** | **مَمنوع** كَ source of truth. يَجِب persistence layer (SQLite + WAL، append-only log file، أَو equivalent crash-safe). الـ in-memory يَبقى كَ cache فَقَط، يُعاد بِناؤه عِندَ البَدء |
| الـ write path | **write-through**: persistence layer أَوَّلاً (transaction-protected)، الـ in-memory cache ثانياً وَ فَقَط على commit نَجَح. فَشَل القُرص = exception loud (Rule #13)، الـ cache لا يَتَغَيَّر |
| الـ counter / id sequence | يُستَنبَط مِن `MAX(counter)` على القُرص عِندَ الـ load — لا يَعود إلى 0 بَعد restart، لا يَتَصادَم مَع id كانَ مَوجوداً قَبل الـ crash (Rule #20 deterministic restart) |
| الـ load عِندَ البَدء | يَفحَص integrity كامِلَة: chain prevHash linkage + entry hash recompute + signature verification (لَو configured) — أَيّ مُخالَفَة = exception loud (Rule #13)، لا silent skip لِلصُفوف الفاسِدَة، لا load جُزئيّ. corruption في DAL ≥ B سِجِلّ certification = أَخطَر مِن crash |
| ادّعاء «session complete» على feature يَكتُب audit/sign-off | الـ closure note يُؤَكِّد صَراحَةً: «test يَنجَح بَعد simulated restart (الـ data تَعود مِن القُرص بِنَفس الـ ids/hashes/signatures)» |

#### الـ 4 أَنماط مَحظورَة

```python
# ❌ النَمَط 1: in-memory list كَ source of truth (founding instance قَبل J-R7.RULE66.1)
_ENTRIES: List[AuditEntry] = []
_COUNTER = 0

def append(body):
    with _LOCK:
        entry = build_entry(body, prev=_ENTRIES[-1] if _ENTRIES else None)
        _ENTRIES.append(entry)  # ← الوَحيد. restart = كُلّ شَيء يَختَفي
    return entry

# ❌ النَمَط 2: cache write قَبل disk write (يَكسِر atomicity)
def append(body):
    with _LOCK:
        entry = build_entry(body, ...)
        _ENTRIES.append(entry)        # ← الـ cache مُلَوَّث الآن
        _persist(entry)               # ← لَو فَشَل، الـ cache فيه entry بِلا backing
    return entry

# ❌ النَمَط 3: corruption silent skip عِندَ الـ load (load جُزئيّ يُخفي السَلسِلَة المَكسورَة)
def _load_from_db():
    out = []
    for row in db.query("SELECT * FROM audit"):
        try:
            out.append(AuditEntry.parse(row.data))
        except Exception:
            logger.warning("skipping corrupt row %s", row.id)  # ← مَمنوع لِـ audit
            continue
    return out

# ❌ النَمَط 4: counter يَعود إلى 0 بَعد restart (id collisions، chain root rewrite)
def _load_from_db():
    global _COUNTER
    _COUNTER = 0  # ← restart يَعطي audit-000001 مِن جَديد، الـ PK collision حَتمي
    return [...]
```

#### الـ 4 أَنماط مَسموحَة

```python
# ✅ النَمَط 1: write-through (قُرص أَوَّلاً، ذاكِرَة على نَجاح)
def append(body):
    _ensure_db()  # lazy hydrate الـ cache مِن القُرص لَو لَم يَتِمّ بَعد
    with _LOCK:
        next_counter = _COUNTER + 1            # ← reserve، لا commit بَعد
        entry = build_entry(body, counter=next_counter, ...)
        _persist(entry, next_counter)          # ← قُرص أَوَّلاً (transaction)
        _ENTRIES.append(entry)                 # ← ذاكِرَة بَعد نَجاح
        _commit_counter(next_counter)          # ← الآن فَقَط نَتَقَدَّم
    return entry

# ✅ النَمَط 2: counter يَستَمِرّ مِن القُرص عَبر restart
def _ensure_db():
    global _COUNTER
    loaded = _load_all_from_db()  # raises لَو corrupt
    with _LOCK:
        _ENTRIES.extend(loaded)
        _COUNTER = (
            _counter_from_id(loaded[-1].id) if loaded else 0
        )  # ← يَستَخرِج 23 مِن "audit-000023"، الـ id 24 هو الـ next

# ✅ النَمَط 3: load يَفحَص integrity + يَفشَل بِصَوت عالٍ
def _load_all_from_db():
    if not _DB_PATH.exists():
        return []                  # first boot OK
    rows = db.query("... ORDER BY counter ASC")
    out, expected_prev = [], None
    for row_id, counter, data in rows:
        entry = AuditEntry.parse(data)  # raises على JSON corrupt
        if entry.prevHash != expected_prev:
            raise AuditChainCorruptError(
                f"row {row_id}: prevHash mismatch"
            )
        if _entry_hash(entry.dump()) != entry.entryHash:
            raise AuditChainCorruptError(
                f"row {row_id}: entryHash drift"
            )
        if not _verify_signature(entry):
            raise AuditChainCorruptError(
                f"row {row_id}: Ed25519 signature failed"
            )
        out.append(entry)
        expected_prev = entry.entryHash
    return out

# ✅ النَمَط 4: test يَنجَح بَعد simulated restart (الـ contract كامِل)
def test_chain_survives_restart():
    _seed(3)
    ids_before = [e.id for e in audit._ENTRIES]
    audit._simulate_restart_for_tests()  # يُفرِغ الـ cache، يُعيد التَحميل مِن DB
    assert [e.id for e in audit._ENTRIES] == ids_before  # ← byte-identical
    assert audit._COUNTER == 3                            # ← counter resumed
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `_AUDIT_LOG: list = []` على module level لِسِجِلّ Ed25519-signed | `_persist()` write-through إلى SQLite + WAL، الـ list cache فَقَط | المُفَتِّش يَطلُب 6 أَشهُر، أَنتَ تَملِك ساعات (نَفس founding bug) |
| `_persist(entry); _ENTRIES.append(entry)` بِلا transaction | `_persist()` يَرفَع لَو فَشَل، الـ cache يُحَدَّث فَقَط على نَجاح | قَتل العَمَلِيَّة بَين الاثنَين = chain divergence على restart |
| `except: continue` على corrupt row في load | `raise AuditChainCorruptError(...)` صَريح | silent partial load = الـ certification يَقبَل truncated evidence |
| `_COUNTER = 0` في `_load_from_db()` | يُستَنبَط مِن `MAX(counter)` (أَو decode الـ id الأَخير) | id collision بَعد restart = PK violation أَو chain root rewrite |
| الـ DB path hard-coded | `JIHAD_AUDIT_DB_PATH` env override (Rule #42 naming) | الـ deployment لا يَستَطيع توجيه الـ DB إلى volume مُستَقِلّ |
| `try/except: pass` على disk write فَشَل | `raise` (Rule #13)، الـ caller يَتَلَقّى 500 | silent drop لِسِجِلّ certification = أَخطَر مِن crash |

#### Pattern Reference (لِلتَقليد)

- **Founding instance + الإصلاح**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/audit.py` — قَبل J-R7.RULE66.1 كانَت `_ENTRIES: List[...] = []` فَقَط؛ بَعدها SQLite + WAL + `_persist()` + `_load_all_from_db()` + `_ensure_db()` + `_simulate_restart_for_tests()` + integrity replay على الـ load
- **Reused pattern**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/vehicles.py:507-590` (SQLite + WAL + write-through في `_persist()` + lazy `_ensure_db()`) + `@/home/yoga/FULL/m13/py_glue/m13_py/server/missions.py:485-563` (نَفس الـ pattern لِـ mission drafts) — Rule #66 يَستَهلِك نَفس الـ pattern (Rule #23)
- **Live state-machine cache rebuild (4th canonical instance — first non-record-store consumer)**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/command_verifier.py` post-J-R7.RULE66.COMMAND-VERIFIER.CACHE-REBUILD (2026-06-06) — the in-memory `_RECORDS: Dict[int, _CommandRecord]` for R5.12 commands was previously wiped on every process restart while the audit chain persisted on disk (the chain itself was closed by J-R7.RULE66.1; this closes the live cache that *depends* on it). Lazy hydration via `_ensure_records_hydrated()` walks the audit chain on first endpoint access (mirroring `audit._ensure_db` / `vehicles._ensure_db` / `missions._ensure_db` — Rule #23) and replays every R5.12 transition (`stageId="system" AND pageNumber="5.12"`) against a fresh `CommandVerifier`. Payload + timeouts restored byte-for-byte from JSON-encoded `notes` on the Loaded row (deterministic `sort_keys=True` JSON so the audit-chain hash stays stable — Rule #20); legacy pre-rebuild rows fall back to defaults + WARN log. `ChainReplayError` raised loudly on impossible-first-row or refused-transition (Rule #13). The 4th instance proves the rule generalises beyond CRUD-on-Pydantic-record stores to live state-machine caches.
- **The restart test contract**: `@/home/yoga/FULL/m13/py_glue/tests/test_audit_durability.py::test_chain_survives_simulated_restart` (12 tests تُغَطّي restart، counter continuity، chain link، signature survival، corrupt-row detection، partial-write rollback، first-boot empty) + `@/home/yoga/FULL/m13/py_glue/tests/test_command_verifier_cache_rebuild.py` (24 tests — empty chain + 5 forward stages + 4 failure stages + mixed states + payload/timeouts fidelity + post-restart behaviour + idempotency + seq-id resumption + legacy fallback + corrupt-chain fail-loud + encoder round-trip)
- **Anti-pattern reference (الَّذي أَسَّسَ القاعِدَة)**: `audit.py` قَبل 2026-06-04 — `_ENTRIES = []` على module level، 0 sqlite hits، كُلّ deploy يَمحو الـ chain. Companion anti-pattern (Gap #7, 2026-06-06): `command_verifier.py:159` — `_RECORDS: Dict[int, _CommandRecord] = {}` على module level، الـ audit chain تَنجو لَكِنّ الـ live tracking cache يُمحى، بُرهان أنّ Rule #66 يَنطَبِق على أَيّ live cache يَعتَمِد على chain، لَيس على الـ chain نَفسه فَقَط.

#### Scope

تَنطَبِق على كُلّ سِجِلّ يُعتَبَر «دَليلاً رَسمياً» في DAL ≥ B + كُلّ live state-machine cache يَعتَمِد عَلى chain على disk:
- **Audit chain**: `py_glue/m13_py/server/audit.py` (الـ founding instance — closed J-R7.RULE66.1)
- **Approval / sign-off records**: `vehicles.py` signed vehicle records (closed J-R7.RULE66.WIDER-SWEEP)، `missions.py` signed mission records (closed J-R7.RULE66.WIDER-SWEEP)، و`approvals.py`. سجلات `burn.py` الباقية أرشيف تاريخي فقط ولا يوجد مسار توقيع أو إنتاج نشط.
- **Live state-machine caches that depend on the chain**: `command_verifier.py` R5.12 `_RECORDS` map (closed J-R7.RULE66.COMMAND-VERIFIER.CACHE-REBUILD 2026-06-06 — 4th canonical instance, first non-record-store consumer). Any future module that maintains a live `Dict[id, state]` keyed off audit-chain-driven events MUST hydrate from the chain on first access.
- **Certification artefacts**: أرشيف `cert_pack.py` المقروء فقط (والـgenerate tombstone ثابت)، و`mcap_archive.py` flight log persistence، و`flight_state.py` recorded states
- **Hazard / safety logs**: أَيّ سِجِلّ يَدعَم MIL-STD-882E hazard tracking أَو DO-178C §11.13 evidence
- **Hardware-bound records**: `hardware.py` HIL bench session records (لَو DAL ≥ B)

لا تَنطَبِق على:
- **Caches** الَّتي يُمكِن إعادَة بِنائها (`@lru_cache` على catalog، parsed schema، loaded fleet data) — الـ source يَبقى على القُرص
- **In-flight tick state** (`closed_loop_runner.cpp` state) — هذا runtime، يُعاد initialise كُلّ run، الـ MCAP log هو الـ durable evidence
- **DAL D UI state** (Pinia stores، Vue refs) — الـ user state، يُعاد بِناؤه مِن backend
- **Test fixtures + ephemeral data** — مَقصودَة الـ ephemeral
- **Diagnostic logs** الَّتي لا تَدخُل certification chain (Rule #33 structured logs لِلـ post-flight analysis — تُوَجَّه إلى MCAP الَّذي هو durable بِالتَصميم)

#### Enforcement (الحالة 2026-06-04 — wider sweep closure)

- **CI gate** `tools/check_durable_evidence.py` ✅ **مَبنيّ J-R7.RULE66.WIDER-SWEEP (2026-06-04)** — يَقرَأ `docs/system/DURABLE_EVIDENCE_INVENTORY.yaml` + يَفحَص لِكُلّ entry: (1) `load_fn` يَحوي ≥ 1 `raise` (الـ contract يَتَطَلَّب per-row corruption يُرفَع)، (2) لا silent-swallow pattern (`except Exception:` + `logger.exception(...)` بِدون `raise`)، (3) `_simulate_restart_for_tests` exists، (4) الـ exception class exists، (5) الـ test file يُغَطّي الـ corruption branch. wired blocking في `.github/workflows/test.yml`. 7 unit tests (Rule #59) في `tools/tests/test_check_durable_evidence.py`.

- **Registry** `docs/system/DURABLE_EVIDENCE_INVENTORY.yaml` ✅ — كل entries المسجّلة hardened و`pending_stores: []`. أرشيف cert-pack وأرشيف burn مسجّلان صراحةً كـ`archived_records`: قراءتهما تتحقق من الفساد وتفشل بصوت عالٍ، ولا يوجد لهما producer أمامي.

- **Shared helper** `py_glue/m13_py/server/_record_durability.py` ✅ **مَبنيّ J-R7.RULE66.WIDER-SWEEP (2026-06-04)** — `RecordCorruptError` base class (Rule #23). كُلّ store subclasses it (`SimulationScenarioRecordCorruptError`، `VehicleRecordCorruptError`، …) فَالـ caller يُمكِنه التَمييز على الـ boundary، لَكِنّ الـ contract مُوَحَّد (catch base لِأَيّ certification corruption).

- **Test pattern إلزاميّ** — كُلّ session تُضيف feature تَكتُب «دَليلاً رَسمياً» تَكتُب `tests/test_<feature>_durability.py` بِـ ≥ 4 tests (restart survives، first-boot empty، corrupt row raises، DB read failure propagates) — `test_audit_durability.py` (14 tests) + `test_missions_durability.py` (9 tests، J-R7.RULE66.WIDER-SWEEP) + `test_vehicles_durability.py` (9 tests، J-R7.RULE66.WIDER-SWEEP) كَ templates.

- **Founding closure (J-R7.RULE66.1)**: audit.py SQLite persistence ✅ + 14 durability tests ✅ + Rule #66 founded ✅ + Rule #65 (advisory deadline) entry update جاهِز

- **Wider sweep closure (J-R7.RULE66.WIDER-SWEEP، 2026-06-04 — D-MIS-6 closure)**:
 - missions.py: `SimulationScenarioRecordCorruptError` + `_load_all_from_db` raises + `_simulate_restart_for_tests` + 9 durability tests ✅
 - vehicles.py: `VehicleRecordCorruptError` + nَفس الـ pattern + 9 durability tests ✅
 - `_record_durability.py` shared base ✅
 - `tools/check_durable_evidence.py` + 7 gate tests ✅
 - `DURABLE_EVIDENCE_INVENTORY.yaml` (3 hardened + 2 pending) ✅
 - CI wired blocking في `.github/workflows/test.yml` ✅

- **إغلاق Phase 0B**: `cert_pack.py` يقرأ الأرشيف عبر `_read_manifest` ويفشل بـ`CertPackBundleCorruptError` عند فساد manifest أو فقد ZIP، بينما `/generate` tombstone غير منتج. `burn.py` يعيد تحميل الأرشيف عبر `_decode_historical_record` ويفشل بـ`BurnRecordCorruptError`؛ build/sign/upload tombstones غير منتجة.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | كَيف يَتَكامَل مَع #66 |
|---|---|---|
| **#13** Fail-loud | exception → audit + propagate | #66 يَفرِض: لَو الـ persistence فَشَل، raise (لا cache mutation) — الـ Rule #13 يَنتَشِر إلى الـ caller |
| **#20** Determinism | نَفس inputs → نَفس outputs | #66 يَتَكامَل: الـ counter يُستَنبَط مِن القُرص، الـ id sequence يَستَمِرّ deterministic عَبر restart (نَفس test، نَفس DB، نَفس النَتيجَة) |
| **#42** Forbidden stdlib + JIHAD_* env | `os.environ.get` يَبدأ بِـ `JIHAD_*` | `JIHAD_AUDIT_DB_PATH` يَتبَع naming convention |
| **#45** Encapsulated global state | `_ENTRIES` module-level mutable | Rule #45 يَقبَل الـ list كَ Meyers-singleton style cache، لَكِنّ Rule #66 يَفرِض أنّ الـ list cache لا source of truth — الـ القُرص هو الـ truth |
| **#23** Reusability | shared helper بَدَل copy-paste | `_persist` / `_ensure_db` / `_load_all_from_db` تَتبَع نَفس الـ shape مِن `vehicles.py` + `missions.py` |
| **#33** Observability | structured logs لِـ post-flight | الـ structured logs تَذهَب إلى MCAP (durable بِالتَصميم)، الـ audit chain durability يَكمِل الـ certification evidence من الجانِب الآخَر |
| **#29** Test priority | 9 essential tests blocker | Rule #66 يُضيف essential test #11 شَرطيّ: لَو الـ session تَكتُب «دَليلاً رَسمياً» (audit/sign-off/cert)، test simulated-restart إلزاميّ |
| **#58** Rule-system self-audit | meta-review دَوريّ | Rule #66 هو **founding instance** لِـ Rule #58 — اكتِشاف SG-1 = «فِئَة كامِلَة (الديمومَة) خارِج النِظام»، وَ Rule #66 هو الإجابَة |

#### F66 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F66 | Volatile certification evidence (سِجِلّ يُعتَبَر «دَليلاً رَسمياً» — audit chain، Ed25519 signed approval، sign-off manifest، DO-178C §11.13 life-cycle data، MIL-STD-882E hazard log — مَحفوظ في `List`/`Dict`/`Set` بِالـ memory فَقَط؛ كُلّ server restart يَمحو الـ history، الـ tamper-evident chain يَنكَسِر عِندَ كُلّ deploy، الـ المُفَتِّش يَطلُب 6 أَشهُر مِن الـ evidence فَيَجِد ساعات، الـ certification chain يَسقُط؛ التَزوير يَصير سَهلاً — لا يَحتاج اختِراق التَشفير، يَكفي زِرّ restart؛ كُلّ القَواعِد السابِقَة تَحرُس سَلامَة الكود وَهو يَعمَل، لا واحِدَة سَأَلَت «ماذا يَبقى بَعد الإيقاف؟»؛ Rule #45 (Global State) قَبِلَ الـ list كَ allow-listed mutable singleton بِدون فَحص durability؛ نَفس النَمَط قَد يَتَسَلَّل إلى approvals.py / cert_pack.py / mcap_archive.py / flight_state.py إن لَم يُحرَس) | Rule #66 `tools/check_durable_evidence.py` (يَفحَص ملَفّات DAL ≥ B لِـ certification-record list/dict/set بِلا matching `_DB_PATH` + `_persist`) + `docs/system/DURABLE_EVIDENCE_INVENTORY.yaml` (registry كُلّ سِجِلّ رَسميّ → storage backend + restart test + corruption test) + `docs/system/DURABLE_EVIDENCE_ALLOW_LIST.yaml` (caches مُسَتَثناة) + write-through pattern (قُرص → ذاكِرَة، لا العَكس) + integrity replay على الـ load (chain + hashes + signatures) + `JIHAD_AUDIT_DB_PATH` env override (Rule #42) + essential test #11 شَرطيّ (simulated restart يَنجَح) + Pattern References (`audit.py` post-J-R7.RULE66.1 + `vehicles.py` + `missions.py` shared write-through pattern) + Anti-pattern reference الحَيّ (audit.py pre-J-R7.RULE66.1: `_ENTRIES = []`، 0 sqlite hits، كُلّ deploy يَمحو الـ chain) |

#### السُؤال 59 في الـ checklist

**Durable evidence (Rule #66)** — هَل أَيّ سِجِلّ DAL ≥ B يُعتَبَر «دَليلاً رَسمياً» (audit chain، Ed25519 signed approval، sign-off manifest، DO-178C §11.13 life-cycle data، MIL-STD-882E hazard log، authority decision) مَحفوظ في `List`/`Dict`/`Set` على module level بِلا persistence layer (SQLite/append-log/MCAP)؟ هَل الـ write path يَتبَع write-through (قُرص أَوَّلاً في transaction، ذاكِرَة فَقَط على commit نَجَح — Rule #13)؟ هَل الـ counter / id sequence يُستَنبَط مِن `MAX(counter)` على القُرص عِندَ الـ load (يَستَمِرّ عَبر restart بِلا collision)؟ هَل الـ load عِندَ البَدء يَفحَص integrity كامِلَة (chain links + entry hashes + signatures) وَ يَفشَل بِصَوت عالٍ على corruption (لا silent partial load)؟ هَل الـ DB path يَتبَع `JIHAD_*` naming convention (Rule #42)؟ هَل الـ session تَكتُب «دَليلاً رَسمياً» لَها test simulated-restart يُؤَكِّد الـ chain يَعود byte-identical بَعد إيقاف العَمَل وَإعادَة تَشغيلها؟ هَل `tools/check_durable_evidence.py` يَجتاز (لا silent in-memory storage of certification record خارِج الـ allow-list)؟ هَل `docs/system/DURABLE_EVIDENCE_INVENTORY.yaml` مُحَدَّث (كُلّ سِجِلّ رَسميّ مُسَجَّل بِـ storage backend + restart test + corruption test)؟ السُؤال الحاسِم: «لَو أَعَدتُ تَشغيل الخادِم الآن، ما الَّذي يَختَفي؟ لَو الجَواب يَتَضَمَّن certification evidence — Rule #66 violation.»

---
