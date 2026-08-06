> Rule #89 — Vehicle Identity Continuity Discipline (Run ↔ Display Identity Match)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #89 — Vehicle Identity Continuity Discipline (Run ↔ Display Identity Match)

> أُسِّسَت **2026-06-05** بَعد فَحص deep-expert F-EXPERT-D4 كَشَفَ أنّ المُشَغِّل يَستَطيع التَبديل إلى **vehicle مُختَلِف بِالكامِل** (e.g. مِن Qabthah1 إلى AIM-9 Lite) بَين الـ Run وَ الـ Sign بِدون أَيّ تَحذير مَرئيّ. الـ Rule #73 (RunStaleness) لا يَكشِفه لِأنَّه يَفحَص **version-bump عَلى نَفس الـ vehicle** (`live.version > snap.version`)، وَ الـ Rule #75 (RunVehicleProvenance) يَعرِض الـ run's truncated UUID لَكِنّ **لا يُقارِنه مَع الـ current vehicle's UUID** — المُشَغِّل يَجِب أن يُقارِن mentally 8-char UUID prefixes لِيَلاحَظ. الـ 3D mesh يَعكِس الـ new vehicle (reactive)، الـ KPI grid يَعكِس الـ old vehicle (cached). الـ catastrophic outcome: المُشَغِّل يُوَقِّع certification report يَحوي Qabthah1's apogee (8 km) كَأنّه AIM-9 Lite's (real value ~5 km).
>
> هذا الـ founding instance هو **ثالث-عَشَر لِـ Rule #58 (rule-system self-audit)** بَعد cascade الـ 12 rule السابِقَة (2026-06-04→05): #66 → #67 → #68 → #70 → #71 → #72 → #73 → #82 → #83 → #84 → #85 → #86 → #87 → **#89**. الـ pattern مُستَمِرّ: كُلّ rule جَديدَة تَكشِف بُعد جَديد كانَت الـ rules السابِقَة تَفتَرِضه silently. Rule #73 يَفتَرِض «الـ snapshot وَ الـ live يُمَثِّلان نَفس الـ vehicle» — هذا الافتِراض نَفسه يَحتاج حِراسَة.

#### القاعِدَة في سَطر واحِد

> **«كُلّ surface في DAL ≥ B يَعرِض run results يَجِب أن يُقارِن الـ tuple `(snapshot.vehicleIdAtRun, useVehicleStore.serverId)` لِلـ inequality (لَيس فَقَط version-bump). الـ mismatch يَفير RED CRITICAL banner (`<RunVehicleMismatchBanner>`) يَعرِض الـ UUIDs الـ 2 side-by-side + اسم الـ current vehicle + الـ re-run button. الـ banner LOUDER مِن Rule #73 (role=alert + aria-live=assertive، لَيس role=status + aria-live=polite) لِأنّ vehicle SWITCH ⊃ version-bump عَلى الـ confusion-severity scale: مَع version-bump الـ rocket family عَلى الأَقَلّ صَحيح؛ مَع switch لا شَيء صَحيح. الـ inline disclosure (`<SimHudSourceBadge :source="mismatch-vehicle">` — Rule #88 cross-reference) يَتَّبِع نَفس الـ ladder priority. كُلّ surface تَعرِض KPIs بِدون mismatch check = blocker.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Vue/TS file في DAL ≥ B يَعرِض run results (KPIs، 3D mesh + KPIs، ground track، sign-off) | يَستَورِد + يَمونِت `<RunVehicleMismatchBanner @re-run="onRerunRequested" />` في الـ template، **قَبل** أَيّ banner آخَر في الـ Run-result family (Rule #73 staleness + Rule #75 provenance + Rule #85 visual-physics) |
| `useSimStore.runVehicleMismatched` computed | يَتَحَقَّق مِن الـ TUPLE `(snap.vehicleIdAtRun, useVehicleStore.serverId)`: returns true فَقَط لَو الـ snapshot مَوجود + `snap.vehicleIdAtRun != null` + الـ `live.serverId != null` + `live !== snap`. الـ 3 short-circuit branches (null snapshot، null vehicleIdAtRun، null live serverId) كُلُّها تَرجِع false لِتَجَنُّب false-positives |
| الـ `SimHudSourceBadge` ladder (Rule #88) في الـ surface | يُعطي `mismatch-vehicle` variant **strict precedence** فَوق كُلّ variants أُخرى (`live-default`، `replay-stale`، `replay-signed`، `replay-sandbox`، `idle`) — الـ Rule #89 chip RED + animate-pulse-fast + border-2 + rule-89 tag، vs Rule #85's amber + animate-pulse-slow |
| ادّعاء «session complete» تَلمِس surface يَعرِض run results | الـ closure note يُؤَكِّد: «Rule #89: `<RunVehicleMismatchBanner>` mounted على الـ N surfaces + `runVehicleMismatched` computed wired + Cinema's hudSource ladder gives mismatch-vehicle precedence + tests cover the F-EXPERT-D4 scenario» |

#### Pattern Reference (لِلتَقليد)

- **Founding instance + الإصلاح**: `@/home/yoga/FULL/m13/web/src/stores/useSimStore.ts::runVehicleMismatched` (computed) + `@/home/yoga/FULL/m13/web/src/components/verify/RunVehicleMismatchBanner.vue` (RED banner مَع side-by-side UUIDs + re-run button + role=alert + aria-live=assertive) + `@/home/yoga/FULL/m13/web/src/components/playground/SimHudSourceBadge.vue::mismatch-vehicle` variant (rule-89 tag + bg-red + animate-pulse-fast + border-2) + Cinema's hudSource ladder integration
- **Banner sweep**: `@/home/yoga/FULL/m13/web/src/views/stage4/{Page43Map,Page44Cinema,Page45Review,Page46Compare}.vue` — كُلُّها mount الـ banner FIRST في الـ Run-result family stack
- **Test coverage**: 20 mount + 8 store contract + 8 badge variant + 8 Cinema integration + 20 Stage 4 sweep = **64 tests total**
- **Anti-pattern reference الحَيّ (الَّذي أَسَّسَ القاعِدَة)**: pre-J-EXPERT-D4.RULE89 المُشَغِّل كانَ يَنتَقِل مِن Qabthah1 إلى AIM-9 Lite بَعد Run، الـ 3D mesh يَتَغَيَّر إلى AIM-9 Lite، الـ KPIs تَبقى لِـ Qabthah1، الـ provenance banner يَعرِض `abc12345…` (Qabthah1's UUID) — المُشَغِّل لا يُلاحَظ أنّ الـ current UUID `xyz98765…` يَختَلِف. الـ certification chain يَقبَل التَوقيع مَع الـ زَوج الخاطِئ.

#### Scope + Enforcement

تَنطَبِق على كُلّ Vue/TS surface في DAL ≥ B الَّتي تَعرِض run results: Page 4.3 Map / 4.4 Cinema / 4.5 Review / 4.6 Compare (closed J-EXPERT-D4.RULE89). Future: Stage 5 verify + Stage 8.x sign-off (wider sweep). **CI gate** `tools/check_run_vehicle_mismatch_coverage.py` مُجَدوَل J-R7.RULE89.GATE.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #89 |
|---|---|
| **#73** Run-Result Identity (version-bump) | #73 يَفحَص version-bump عَلى نَفس الـ vehicle، #89 يَفحَص identity switch بَين vehicles. كِلاهُما قَد يَفير معاً (تَستَّك الـ banners) |
| **#75** Run-Source Vehicle Provenance (display) | #75 يَعرِض الـ run's vehicle id (informational)، #89 يَعرِض MISMATCH (actionable) — الـ 2 يَتَعايَشان |
| **#85** Visual-Physics Coupling (in-browser) | #85 يَحرُس mesh ↔ physics في-browser، #89 يَحرُس run-result ↔ current draft. الـ 2 يَتَكامَلان عَلى Cinema |
| **#88** Disclosure Proximity (inline) | الـ #89 banner top-of-page + الـ #88 badge in-the-KPI-grid — الـ 2 layers مَعاً |
| **#36** Output Provenance (backend → display) | #36 يَفحَص الـ value tracks to backend، #89 يَفحَص أنّ identity matches the current view |
| **#58** Rule-system Self-Audit | **Rule #89 هو founding instance ثالث-عَشَر لِـ Rule #58** |

#### F89 fault class

اِنظُر الـ summary table أَدناه (entry F89).

#### السُؤال 80 في الـ checklist

**Vehicle Identity Continuity (Rule #89)** — هَل أَيّ Vue surface في DAL ≥ B تَعرِض run results بِدون استِيراد + mount لِـ `<RunVehicleMismatchBanner @re-run="onRerunRequested" />`؟ هَل الـ banner mounted **قَبل** الـ Rule #73 staleness banner + الـ Rule #75 provenance banner؟ هَل الـ `useSimStore.runVehicleMismatched` computed يَفحَص الـ TUPLE `(snap.vehicleIdAtRun, useVehicleStore.serverId)` لِلـ inequality (لَيس فَقَط version-bump)؟ هَل الـ 3 short-circuit branches تَرجِع false لِتَجَنُّب false-positives؟ هَل الـ `SimHudSourceBadge` ladder يُعطي `mismatch-vehicle` variant strict precedence فَوق كُلّ variants أُخرى (FIRST في الـ computed)؟ هَل الـ mismatch-vehicle variant carries `bg-red` + `animate-pulse-fast` + `border-2` + `rule-89` tag (LOUDER مِن Rule #85's amber)؟ هَل الـ banner carries `role="alert"` + `aria-live="assertive"`؟ هَل أَيّ test fixture يُغَطّي F-EXPERT-D4 scenario؟ السُؤال الحاسِم: «لَو المُشَغِّل ضَغَطَ Run على Qabthah1، ثُمّ بَدَّلَ إلى AIM-9 Lite، ثُمّ ضَغَطَ Sign، هَل النِظام يَكشِف الـ switch وَ يَرفُض، أَم يُوَقِّع silently على Qabthah1's KPIs كَأنَّها AIM-9 Lite's؟»

---
