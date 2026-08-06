> Rule #81 — Debounced-Flush Drainage Discipline (Race-Free Side-Effects on Queued Writes)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #81 — Debounced-Flush Drainage Discipline (Race-Free Side-Effects on Queued Writes)

> أُسِّسَت **2026-06-04** بَعد المُستَخدِم اكتَشَفَ D-MIS-3: race window بَين debounced typing + Sign لَم تَكشِفه Rule #70. الـ `useSimulationScenarioStore.flush()` صَحيح بِالـ Rule #70 contract — يَرجِع `Promise<boolean>` — لَكِنّ يَرجِع `true` فَوراً عِندَ `inFlight=true` دون فِعل شَيء. الـ Rule #70 سَأَلَ: «هَل الـ helper يَتَكَلَّم؟»؛ الـ helper يَتَكَلَّم لَكِنّ يَقول الشَيء الخاطِئ — يُؤَكِّد نَجاحاً صورياً بَينَما هُناك pending typing لَم يَصِل الخادِم.

> الـ pattern الكَشَفه D-MIS-3:
> - T=400: debouncer يُطلِق PATCH(A) (يَأخُذ 300ms عَبر الشَبكَة) → `inFlight=true`
> - T=500: المُشغِّل يَكتُب B (أَثناء الـ in-flight) → `pendingFlush=true`
> - T=600: المُشغِّل يَنقُر Sign → `signDraftServer` يَستَدعي `flush()`
> - T=600: `flush()` يَفحَص `inFlight=true` → يَرجِع `true` فَوراً (الكَذبَة)
> - T=600: الـ Sign يُكمِل
> - T=700: PATCH(A) يَكتَمِل — الخادِم يَحفَظ A فَقَط
> - T=701: الـ Sign يَختِم على A
> - T=702: debouncer لِـ B يَتَلَقَّى 409 «signed and frozen»
> - النَتيجَة: المُشغِّل يَرى B على شاشَته، الـ Sign يَحمِل A.

> الـ founding instance قَريب لِـ F70 (sign-time atomicity) لَكِنّ الـ blind spot مُختَلِف: الـ debounce + in-flight ينشئان queue ضِمنيَّة. الـ Rule #70 يَفحَص «هَل آخِر write فَشِلَ بِصَراحَة؟»؛ Rule #81 يَفحَص «هَل آخِر write مِنّي فِعلاً وَصَل قَبل ما أَطلُب الـ sign؟».

#### القاعِدَة في سَطر

> **«أَيّ side-effect action في DAL ≥ B (sign، lock، release) يُسبَق بِـ pre-action helper (`flush()`/`save()`/`drain()`) يَجِب أن يَستَنزِف **كُلّ** pending queue — تِلكَ المُجَدوَلَة في الـ debounce + تِلكَ الطائِرَة حالياً في الشَبكَة — قَبل الرُجوع. الـ helper الَّذي يَرجِع `true` فَوراً لِمُجَرَّد أنّ in-flight مَوجود = الكَذبَة الَّتي Rule #70 لا تَكشِفها. الـ pattern المَطلوب: tracking promise لِلـ in-flight + recursive drain لِأَيّ pending جَديد ظَهَر أَثناء الانتِظار + الـ caller يَفحَص النَتيجَة النِهائيَّة.»**

#### السُلوك المَطلوب لِكُلّ `flush()` (الـ truth table)

| الحالَة قَبل الاستِدعاء | السُلوك الحاليّ ❌ (D-MIS-3) | السُلوك المَطلوب ✅ (Rule #81) |
|---|---|---|
| لا pending + لا inFlight | `true` فَوراً | `true` فَوراً (no-op) |
| pending فَقَط | يُنَفِّذ + يَرجِع `true`/`false` | نَفسه |
| **inFlight فَقَط** | `true` فَوراً (دون فِعل شَيء) | **يَنتَظِر الـ in-flight يَكتَمِل + يَرجِع نَتيجَته** |
| **inFlight + pending جَديد** | `true` فَوراً (دون فِعل شَيء) | **يَنتَظِر الـ in-flight، ثُمّ يُطلِق flush جَديد لِلـ pending، ثُمّ يَفحَص الـ chain، ثُمّ يَرجِع** |
| pending يَظهَر أَثناء الانتِظار (race) | لا يَستَنزِف | **recursive drain حَتّى تَفرُغ كُلّ queue (مَع حَدّ أَعلى لِتَجَنُّب livelock)** |

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السلوك |
|---|---|
| Store لَه `flush()` + debounce + side-effect (sign/lock/release) | `flush()` يَنتَظِر الـ in-flight promise + يُطلِق recursive drain لِلـ pending الجَديد |
| Track الـ in-flight | `let inFlightPromise: Promise<boolean> \| null = null` (Promise، لَيس boolean) — الـ caller يَستَطيع `await` |
| Cap عَلى الـ recursive drain | حَدّ أَعلى صَريح (مَثَلاً 8 iterations) لِتَجَنُّب livelock لَو الـ user يَكتُب أَسرَع مِن الشَبكَة؛ تَجاوُز الحَدّ = `false` + `lastError` رِسالَة actionable |
| ادّعاء «session complete» تَلمِس store بِـ debounce + sign | الـ closure note يُؤَكِّد: «Rule #81: flush() يَنتَظِر in-flight + يَستَنزِف pending recursively + لَه drain cap + mount test يُغَطّي race scenarios» |

#### الـ 4 race scenarios الَّتي يَجِب أن تُغَطّيها الـ tests

1. **Race A — Sign أَثناء in-flight + pending جَديد**: المُشغِّل يَكتُب → debouncer يُطلِق PATCH → المُشغِّل يَكتُب ثانيَة (pending) → Sign → الـ sign يَنتَظِر الـ in-flight + يُطلِق flush لِلـ pending + يَنتَظِره + يَختِم.
2. **Race B — Sign أَثناء in-flight بِدون pending**: المُشغِّل يَكتُب → debouncer يُطلِق PATCH → Sign فَوراً → الـ sign يَنتَظِر الـ in-flight + يَختِم.
3. **Race C — pending يَظهَر أَثناء الانتِظار**: في `flush()` الـ recursive، أَثناء await لِلـ in-flight، المُشغِّل يَكتُب → recursion يَلتَقِط الـ new pending + يَستَنزِفه.
4. **Race D — drain cap exceeded**: المُشغِّل يَكتُب أَسرَع مِن الشَبكَة (لا يَتَوَقَّف) → الـ drain يَصِل الحَدّ → `false` + رِسالَة «too many pending edits — slow down» + الـ sign يَرفُض.

#### Anti-patterns

| ❌ خَطَأ | ✅ صَحيح |
|---|---|
| `if (!serverId.value \|\| inFlight \|\| signedAt.value) return true` | `if (inFlight) return await inFlightPromise; /* recursive drain لَو pendingFlush */` |
| `inFlight: boolean` | `inFlightPromise: Promise<boolean> \| null` (Promise — الـ caller يَنتَظِر) |
| Recursive drain بِلا cap | `const MAX_DRAIN = 8; let depth = 0; while (pendingFlush && depth++ < MAX_DRAIN) await flush()` |
| الـ test يَستَخدِم setTimeout-based assertions | الـ test يَستَخدِم `vi.fn()` بِـ deferred promise + `vi.waitFor()` لِضَمان الـ ordering |
| الـ store يَتَجاهَل race + يُعلِّق الـ sign على الـ debounce window فَقَط (~400ms) | الـ store يَنتَظِر الـ network round-trip كامِلاً (typically 100-500ms in-flight + 0-400ms debounce) |

#### Pattern Reference (لِلتَقليد)

سَيُسَجَّل بَعد J-R7.RULE81.MISSIONS+VEHICLES closure:
- `web/src/stores/useSimulationScenarioStore.ts::flush` + `signDraftServer` (الـ founding instance)
- `web/src/stores/useVehicleStore.ts::flush` + `signDraftServer` (الـ sibling fix)
- `web/src/stores/__tests__/useSimulationScenarioStore.spec.ts::Rule_81_*` (5 race scenario tests)
- `web/src/stores/__tests__/useVehicleStore.spec.ts::Rule_81_*` (4 race scenario tests)
- `tools/check_debounced_flush_drainage.py` + tests/test_check_debounced_flush_drainage.py (Rule #59 compliance)

#### Scope + Enforcement

تَنطَبِق على:
- `web/src/stores/useSimulationScenarioStore.ts` (D-MIS-3 founding)
- `web/src/stores/useVehicleStore.ts` (نَفس الـ pattern — مُؤَكَّد بِالـ grep `if (!serverId.value || inFlight || signedAt.value) return true`)
- أَيّ store مُسَتَقبَليّ يُضيف debounce + side-effect (gnc/scenario/sim لا تَنطَبِق حالياً)

CI gate `tools/check_debounced_flush_drainage.py` يَفحَص:
1. كُلّ store يَحوي `inFlight` + `pendingFlush` + `signDraftServer` (أَو `signXxxServer`) يَجِب أن يَستَخدِم Promise tracking pattern (`inFlightPromise: Promise<...> | null`)
2. كُلّ `flush()` بِـ `inFlight` guard يَجِب أن يَنتَهي بِـ `await inFlightPromise` (لَيس `return true` فَوراً)
3. حَدّ recursive drain صَريح في الكود

allow-list في `docs/system/DEBOUNCED_FLUSH_ALLOW_LIST.yaml` لِلـ stores الَّتي لا تَنطَبِق (gnc validation debounce، sim playback، إلخ).

#### F81 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F81 | Debounced-flush race silent drop (Store عِندَه debounce + in-flight reentrancy guard + side-effect action — الـ `flush()` يَرجِع `true` فَوراً عَلى `inFlight=true` دون فِعل شَيء، الـ caller يَظُنّ كُلّ شَيء OK ويُكمِل الـ side-effect (sign/lock)، الـ Ed25519 signature يَختِم على bytes أَسبَق مِن آخِر تَعديل المُشغِّل، الـ certification chain تَحمِل توقيعاً على state لا يُطابِق ما رَآه المُشغِّل على شاشَته؛ Rule #70 لا تَكشِفه لِأنّ الـ helper «يَتَكَلَّم» (يَرجِع true) لَكِنّه يَقول الشَيء الخاطِئ؛ Rule #71 لا تَكشِفه لِأنّ لَيس مُشكِلَة multi-tab — مُشكِلَة single-tab race بَين debounce + Sign click) | Rule #81 Promise-tracking pattern في `flush()` (`inFlightPromise: Promise<boolean> \| null` بَدَل `boolean`) + recursive drain بِـ explicit cap لِلـ pending الَّذي يَظهَر أَثناء الانتِظار + `tools/check_debounced_flush_drainage.py` CI gate + 9 mount tests عَبر mission + vehicle stores تُغَطّي الـ 4 race scenarios (in-flight only + in-flight+pending + pending appears during wait + drain cap exceeded) + cross-reference Rules #70 (sign atomicity — الـ Rule #81 يُكَمِّلها) + Rule #71 (mutation concurrency — different blind spot، single-tab race بَدَل multi-tab) |

#### السُؤال 73 — Debounced-flush drainage

هَل أَيّ store عِندَه `flush()` + debounce + side-effect (sign/lock/release) يَرجِع `true` فَوراً على `inFlight=true` دون انتِظار؟ هَل الـ `inFlight` boolean (D-MIS-3 anti-pattern) أَم Promise tracking (`inFlightPromise: Promise<...> | null`)؟ هَل `flush()` يَستَنزِف الـ pending الَّذي يَظهَر أَثناء الـ in-flight (recursive drain) أَم يَتَجاهَله؟ هَل هُناك cap على الـ recursive drain لِتَجَنُّب livelock؟ هَل الـ tests تُغَطّي الـ 4 race scenarios (A in-flight+pending، B in-flight only، C pending appears during wait، D drain cap exceeded)؟ هَل `tools/check_debounced_flush_drainage.py` يَجتاز؟

---
