> Rule #77 — Cross-Tab Coherence Discipline (Multi-Tab State Consistency)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #77 — Cross-Tab Coherence Discipline (Multi-Tab State Consistency)

> أُسِّسَت **2026-06-04** بَعد Stage 2 deep inspection (D-MIS-7): الـ `MissionWizardLayout.vue:68-75` يَستَخدِم `useVehicleStore().draft.cloneSource` reactive كَ baseline key لِـ `useMissionBaseline`. الـ scenario: Tab A في mission wizard مَع badges تَعكِس diffs ضِدّ Qabthah1 baseline. Tab B (نَفس المُستَخدِم) في vehicle wizard يُغَيِّر cloneSource إلى BrahMos. الـ Tab A's badges تَتَغَيَّر state صامِتاً بِدون أَيّ تَعديل مِن المُشغِّل، لا warning، لا diff snapshot.
>
> النِظام لا rules تُغَطّي multi-tab interaction — فِئَة كامِلَة خارِجَة.

#### القاعِدَة في سَطر واحِد

> **«كُلّ wizard يَعتَمِد على state مِن wizard آخَر (cross-store dependency عَبر Pinia reactive أَو localStorage) يَجِب أن: (1) يَكشِف التَغيير عَبر `BroadcastChannel` أَو storage event، (2) يُظهِر warning toast لِلمُشغِّل («Vehicle was modified in another tab — your diff baseline updated»)، (3) يَحفَظ snapshot لِلـ dependency state في الـ signedHash (Rule #75 cross-reference)، (4) كُلّ store cross-tab cache مُسَجَّل في `CROSS_TAB_STATE.yaml` registry.»**

#### الـ 3 شُروط الإلزاميَّة

| الحالَة | السلوك |
|---|---|
| Wizard A يَقرَأ state مِن wizard B store | يَجِب `BroadcastChannel('wizard-state-change')` أَو storage event listener — التَغيير في B يُطلِق notification في A |
| Notification في wizard A | toast واضِح بِـ timestamp + implication + action لِلـ refresh («Vehicle was modified — your mission baseline updated from X to Y») |
| Baseline snapshot في signedHash | الـ wizard A's signedHash يَحوي snapshot لِلـ wizard B's relevant state وقت التَوقيع (يَتَكامَل مَع Rule #75 dependency_pins) |

#### Pattern Reference (لِلتَقليد) — J-R7.RULE77.1 closure (2026-06-04)

- **Shared helper (Rule #23 single source of truth)**: `@/home/yoga/FULL/m13/web/src/lib/cross-tab.ts` — `publishWizardChange` / `subscribeWizardChanges` + 4 convenience wrappers (`publishVehicleChange` / `publishMissionChange` / `publishGncChange` / `publishBurnChange`) + per-tab `TAB_ID` for self-echo suppression + dual transport (`BroadcastChannel` primary + `localStorage` storage-event fallback for JSDOM + browsers without the API).
- **Vehicle publisher (3 sites)**: `useVehicleStore.update()` publishes `clone-source-changed` (from→to، no-op guard skips identity-reapply), `signOnce` publishes `signed` (after `r.signedAt` lands), `reset()` publishes `unsigned` (if was-signed) + `clone-source-changed` to null (or `draft-replaced` for never-cloned drafts).
- **Mission publisher (1 site)**: `useSimulationScenarioStore.signDraftServer` publishes `signed` after a successful sign; `reset()` publishes `unsigned` + `draft-replaced`. The body-mutating `update()` does NOT publish (no cross-store dep on mission body today; documented inline for the next dep author).
- **Subscribers (4 sites)**: each store rehydrates its own Pinia state on remote events of its own kind (`useVehicleStore` calls `vehiclesApi.getVehicle()` on clone-source-changed; `signed`/`unsigned` projections are direct ref writes — no refetch). `MissionWizardLayout` + `GncWizardLayout` subscribe AT MOUNT (toast warning naming the from→to transition + which upstream stage signed) and unsubscribe `onUnmounted`. The store subscribers register via `subscribeWizardChanges` + dispose via `onScopeDispose` so Pinia teardown between tests doesn't leak listeners.
- **Registry**: `@/home/yoga/FULL/m13/docs/system/CROSS_TAB_STATE.yaml` (5 founding entries: 2 clone-source-changed + 3 signed/unsigned across vehicle + mission publishers, vehicle/mission/gnc consumers).
- **CI gate**: `@/home/yoga/FULL/m13/tools/check_cross_tab_coherence.py` — 7-check contract (schema completeness + anti-drift publisher.file + grep publish_call + canonical wrapper-for-store mapping + subscribe-and-filter contract + canonical kind enum + status-dependent obligations). Blocking. 14 gate tests in `tools/tests/test_check_cross_tab_coherence.py` (Rule #59).
- **Wireup tests (51 total)**:
 - 14 cross-tab helper unit tests (`web/src/lib/__tests__/cross-tab.spec.ts`) — publish/subscribe/self-echo/storage-fallback/canonical wrappers.
 - 9 store wireup tests (`web/src/stores/__tests__/cross_tab_wireup.spec.ts`) — publisher emits the right kind/from/to + subscriber rehydrates + self-echo ignored.
 - 6 mission layout tests (`web/src/views/stage2/__tests__/MissionWizardLayout.cross_tab.spec.ts`) — toast on each kind + self-echo filter + store-scope filter + onUnmounted disposal.
 - 8 GNC layout tests (`web/src/views/stage3/__tests__/GncWizardLayout.cross_tab.spec.ts`) — same as mission plus mission-signed branch (the GNC layout subscribes to BOTH vehicle + mission upstreams).
 - 14 gate tests (`tools/tests/test_check_cross_tab_coherence.py`).
- **Anti-pattern reference (the founding instance)**: `@/home/yoga/FULL/m13/web/src/views/stage2/MissionWizardLayout.vue:72` pre-J-R7.RULE77.1 — `const cloneSource = computed(() => useVehicleStore().draft.cloneSource ?? null)` reactive ONLY within the same tab's Pinia instance; the cross-tab cloneSource change in Tab B never reached Tab A's `useMissionBaseline(cloneSource)` watcher, so the per-field diff badges silently flipped without the operator touching anything. D-MIS-7 reproducer.

#### Scope + Enforcement (الحالة 2026-06-04)

تَنطَبِق على: `useSimulationScenarioStore` ← `useVehicleStore` + `useGncStore` ← `useSimulationScenarioStore` + `useVehicleStore` + (future) `useBurnStore` ← `useGncStore` + أَيّ store يَستَخدِم Pinia computed مِن store آخَر.

**J-R7.RULE77.1 ✅ مَبنيّ 2026-06-04** — الـ founding closure shipped end-to-end:
- `web/src/lib/cross-tab.ts` shared helper (4 publisher wrappers + 1 subscriber + 2-transport fallback + self-echo suppression).
- 3 publisher sites (vehicle `update`/`signOnce`/`reset` + mission `signDraftServer`/`reset`) + 4 subscriber sites (vehicle store rehydrate + mission store rehydrate + Mission layout toast + GNC layout toast).
- `docs/system/CROSS_TAB_STATE.yaml` (5 dependencies registered, all `status: wired`).
- `tools/check_cross_tab_coherence.py` CI gate + 14 unit tests (Rule #59).
- 51 wireup + helper tests total, all passing. Pre-existing test failures (11) unrelated to Rule #77 (source-text comparisons on files not touched + pollution-mode flakes in pages that were already flaky).
- `onScopeDispose` in both stores so Pinia teardown unsubscribes ⇒ no cross-test listener leak.

**Wider rollout (مُجَدوَل، scope بَسيط)**:
- **J-R7.RULE77.2** (~3h): wire `useBurnStore` ← `useGncStore` publisher/subscriber pair once the burn wizard gains a cross-store dependency on GNC state (today it does not; the entry will appear in `CROSS_TAB_STATE.yaml` as soon as the first dep lands).
- **J-R7.RULE77.3** (~2h): extend the gate to enforce the `MOCK_DEBT::cross-tab-snapshot-in-signedhash` entry — Rule #75 dependency_pins already captures the canonical sibling artifact at sign time, but a future "soft pin" of the live cross-store reactive read at sign time is a separate guarantee.

#### F77 fault class + السُؤال 69

| F# | الفِئَة | الحارِس |
|---|---|---|
| F77 | Cross-tab silent state drift (Wizard A's state يَتَغَيَّر صامِتاً عِندَ تَعديل المُشغِّل لِـ wizard B في tab آخَر → الـ badges تَظهَر وَ تَختَفي بِلا تَفسير → المُشغِّل يَفقُد الثِقَة بِالـ UI أَو يَتَخَذ قَرار خاطِئ على state غَير مُحَدَّث) | Rule #77 `BroadcastChannel` infrastructure + toast notifications + baseline snapshot في signedHash + `CROSS_TAB_STATE.yaml` registry + `tools/check_cross_tab_coherence.py` |

**السُؤال 69 — Cross-tab coherence**: هَل كُلّ store cross-dependency مُسَجَّل في `CROSS_TAB_STATE.yaml`؟ هَل الـ BroadcastChannel notifications مَوصولَة؟ هَل الـ toast يَظهَر لِلمُشغِّل عِندَ تَغَيُّر state مِن tab آخَر؟ هَل الـ baseline snapshot مَحفوظ في signedHash؟

---
