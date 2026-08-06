> Rule #13 — Fail-Loud Discipline (DAL ≥ B)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #13 — Fail-Loud Discipline (DAL ≥ B)

> أُسِّسَت **2026-05-19** بَعد اكتِشاف silent firmware-build hazard في `burn.py:675-676` (`except Exception: pass` يَبتَلِع فَشَل `_resolve_mission_sources` فَيَبني firmware بِالمَكتَبَة الكامِلَة بَدَل المَصادِر المُحَدَّدَة، مَع `status=SUCCESS` و `mock=False` صامِتاً).
>
> القَواعِد #5-#10 بُنيوية (هَل الكود مَوصول؟). #11 وَثائِقيّة (هَل الـ plan مُتَزامِن؟). #12 عَدَدية (هَل الخوارزمية تَنجو من NaN؟). **#13 سُلوكيّة عِندَ الفَشَل الذاتيّ**: حين يَفشَل الكود داخِليّاً، هَل يَكذِب أَم يَتَكَلَّم؟

> **«كُلّ خَطَأ يَخرُج مِن واحِد مِن بابَين فَقَط — لا ثالِث: (1) للأَعلى عَبر raise، (2) إلى audit row + status=FAILED + رِسالَة لِلمُستَخدِم. الابتِلاع الصامِت مَمنوع.»**

**القاعِدَة في 3 شُروط** (DAL ≥ B):

| الحالة | السلوك |
|---|---|
| `try` block في DAL ≥ B path | كُلّ `except` يَجِب أن يَنتَهي بِـ `raise` أَو يَكتُب audit row + يَنقُل الـ job إلى FAILED + يَتَضَمَّن `type(exc).__name__` في الرِسالَة |
| `except Exception: pass` (أَو `: continue`، `: return None`) | **مَمنوع تَماماً** في DAL ≥ B خارِج dataclass `__post_init__` |
| `except` يَكتُب log فَقَط ثُمّ يُكمِل | **مَمنوع** — log لَيس propagation. الكود يَجِب أن يَتَوَقَّف أَو يَتَفَرَّع إلى recovery branch صَريحَة |
| Recovery / fallback path (e.g. mock toolchain لَو production مَفقود) | DAL B+: مَسموح فَقَط لَو الـ exception مُحَدَّد (`ToolchainMissingError`، لَيس `Exception`) **و** الـ user يَرى flag صَريحَة (`mock=true`، `degraded=true`) **و** entry في `MOCK_DEBT.yaml` |
| ادّعاء "session complete" مَع `try/except` جَديد في DAL ≥ B | يَتَطَلَّب 1+ unit test يَحقُن exception ويُؤَكِّد أنّ النِظام يَفشَل بِالشَكل الصَحيح |

**3 أَنماط مَحظورَة** (CI grep gate):

```python
# ❌ النَمَط 1: silent swallow
try: do_thing()
except Exception: pass

# ❌ النَمَط 2: lying default
try: result = compute()
except Exception: result = None  # الـ caller يَعتَقِد أنّ compute نَجَحَت بِـ None

# ❌ النَمَط 3: log-only (يُكمِل كَأَنّ شَيئاً لَم يَحدُث)
try: do_thing()
except Exception as e:
    logger.warning(f"failed: {e}")
    # الكود يُكمِل ← مَمنوع
```

**3 أَنماط مَسموحَة**:

```python
# ✅ النَمَط 1: re-raise مَع context
try: do_thing()
except SpecificError as e:
    raise HTTPException(422, f"failed: {type(e).__name__}: {e}")

# ✅ النَمَط 2: audit + FAIL (لِلـ background jobs)
try: do_thing()
except Exception as e:
    audit_log(actor="system", passed=False,
              summary="job.failed",
              notes=f"build_id={job.id} exc={type(e).__name__}: {e}")
    job.status = FAILED
    return  # ← الـ job يَموت، لا يُكمِل صامِتاً

# ✅ النَمَط 3: specific catch + visible recovery
try: real_path()
except ToolchainMissingError as e:  # ← لَيس Exception
    audit_log(passed=False, summary="fallback.to.mock", notes=str(e))
    job.mock = True  # ← المُستَخدِم يَرى "mock" في الـ UI
    mock_path()
```

**Anti-patterns الَّتي تَكشِفُها**:

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| `try: x = compute(); except Exception: x = None` | `try: x = compute(); except SpecificError as e: raise HTTPException(422, ...)` | الـ `None` السكوتيّ يَكذِب على الـ caller — لَيس "no value"، هو "compute فَشِلَت" |
| `try: ...; except: pass` (bare except) | احتياج specific catch + raise/audit | bare except يَبتَلِع KeyboardInterrupt + SystemExit أَيضاً (catastrophic) |
| `if x is None: return ...` بَعد silent except | فَحص `signing_available()` قَبل الـ try (precondition) | تَخيير الـ caller بَين قِراءَة الـ None كَ "غَير مَوقَّع" أَم "فَشَل التَوقيع" |
| Log + continue | Log + raise/return FAILED | Log = telemetry، propagation = control flow. Log وَحده لا يَوقِف الكود |

**Scope**: تَنطَبِق على
- `py_glue/m13_py/server/{burn.py, missions.py, audit.py, vehicles.py, security.py}` (DAL A)
- `py_glue/m13_py/server/{app.py, gnc_factories.py, flight_packages.py, operational_missions.py, sim_runner.py}` (DAL A/B)
- `tools/firmware_build.py` + `py_glue/m13_py/server/firmware_upload.py` + `tools/dependency_resolver.py` (DAL A — تَلمِس flight binary)
- `core_cpp/src/{nav, gnc, dynamics}/` flight_essential + flight_optional (C++ exception handling عَبر `JIHAD_*_THROW` macros)

لا تَنطَبِق على: `web/src/` (DAL C/D — UI fallbacks مَسموحَة)، `tests/`، `tools/<analysis>_runner.py` (design-only).

**Enforcement**:
- **CI gate جَديد** `tools/check_no_silent_except.py` يَفحَص الـ scope أَعلاه ويَرفُض الـ 3 أَنماط المَحظورَة (يُحاكي `tools/check_no_inverse_in_nav.py` من J-R7.6.1)
- **Acceptance test جَديد** لِكُلّ session تَلمِس DAL ≥ B path: 1+ fault-injection test يَحقُن exception ويُؤَكِّد {audit row مَوجودة، status=FAILED، الـ caller يَتَلَقَّى exception أَو 422/500}
- **Rule #7 (Mock Debt) تَوَسَّع**: كُلّ "fall-through-on-error" path يُسَجَّل في `MOCK_DEBT.yaml` مَع `kind: silent_fallback` + DAL + remove session

**Pattern reference الصَحيح** (لِلتَقليد):

`@/home/yoga/FULL/m13/py_glue/m13_py/server/audit.py:280-310` — `verify_signature` يَرجِع `False` صَراحَةً (لَيس exception ابتِلاع) عَبر فَحوصات pre-condition. الـ caller يَفحَص الـ bool بَدَل أن يَفتَرِض النَجاح.

**Anti-pattern reference الحَيّ** (الَّذي أَسَّس القاعِدَة):

`@/home/yoga/FULL/m13/py_glue/m13_py/server/burn.py:668-678` — `_resolve_mission_sources` يَفشَل صامِتاً، الـ build يُكمِل بِـ `sources_cmake=None` (يَبني المَكتَبَة الكامِلَة بَدَل المَصادِر المُحَدَّدَة). يُغلَق في J-R7.7.1.
