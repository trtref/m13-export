> Rule #90 — Origin-Stamp Integrity Discipline (KPI Source-Tag ↔ Value Coherence)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #90 — Origin-Stamp Integrity Discipline (KPI Source-Tag ↔ Value Coherence)

> أُسِّسَت **2026-06-05** بَعد F-EXPERT-D6: `Page44Cinema.vue::handleCrashSave` كانَ يَنسَخ `...v.kpis` فَوقَ stamp الـ `source: 1` (real backend) ثُمّ يَكتُب values مَأخوذَة مِن الـ WASM default-factory loop. الـ stamp يَدَّعي «backend حَقيقيّ»، الـ values مِن مَصدَر مُختَلِف. الـ sign-off validator (`if source === 0`) يَكشِف الـ mock فَقَط — الـ WASM_LIVE يَمُرّ. الـ certification chain تَقبَل AIM-9 Lite signed manifest مَع apogee الـ default-factory (15 km) بَدَل الـ user's vehicle (5 km).
>
> Founding instance رابِع-عَشَر لِـ Rule #58. الـ pattern: الـ Rules #50/#51/#36 يَفتَرِضون أنّ الـ stamp يُمَثِّل الـ values المَوجودَة مَعَه — افتِراض غَير مَحروس بِنيَوياً.

#### القاعِدَة في سَطر واحِد

> **«كُلّ كِتابَة على `verdict.kpis` في DAL ≥ B تَجمَع بَين `...x.kpis` spread وَ value override (`apogee_m`/`max_q_pa`/إلخ) يَجِب أن تُعيد كِتابَة `source:` بِالـ canonical `SOURCE_TAG.<VARIANT>` المُطابِق لِمَصدَر الـ values الجَديدَة. الـ stamp غَير المُحَدَّث = silent contamination. الـ sign-off validator يَستَخدِم `SIGNABLE_SOURCES` allow-list (closed-set: REAL_BACKEND فَقَط) لِيَرفُض MOCK_PREVIEW + WASM_LIVE + missing بِرِسالَة Rule #90 + تَوجيه إلى `/api/runs`.»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| كِتابَة على `verdict.kpis` تَستَخدِم `...x.kpis` + value override | إضافَة `source: SOURCE_TAG.<VARIANT>` في نَفس الـ literal، مُتَوافِق مَع مَصدَر الـ values |
| إضافَة source variant جَديد | (أ) `SOURCE_TAG.<NEW>` entry في `runSourceTag.ts` + canonical UI name، (ب) قَرار صَريح هَل يُضاف إلى `SIGNABLE_SOURCES` (افتِراضياً لا)، (ج) رِسالَة rejection مُحَدَّدَة في validator |
| `verdict.kpis` يُنشَأ مِن جَديد بِدون spread | يَجِب احتِواؤه على `source:` صَريح — الـ validator يَرفُض `null` source كَ «unknown / missing» |
| Session تَلمِس مَكان يَكتُب على `verdict.kpis` | الـ closure note يُؤَكِّد: «Rule #90: `source:` مَكتوب في كُلّ literal مَع spread + values، `tools/check_origin_stamp_integrity.py` يَجتاز» |

#### الـ 3 أَنماط مَحظورَة + مَسموحَة

```typescript
// ❌ النَمَط 1: spread + values بِدون source override (founding F-EXPERT-D6)
kpis: { ...v.kpis, apogee_m: Math.round(flightStats.value.apogeeM) }

// ❌ النَمَط 2: magic number (يَكسِر Rule #23 SoT)
kpis: { ...v.kpis, apogee_m: 5000, source: 2 }  // ← ماذا تَعني "2"؟

// ✅ النَمَط 1: stamp BEFORE values (visual pairing في نَفس الـ literal)
kpis: { ...v.kpis, source: SOURCE_TAG.WASM_LIVE, apogee_m: Math.round(...) }

// ✅ النَمَط 2: new from scratch with explicit stamp
kpis: { apogee_m: Math.round(data.meta.apogee_m), source: source === "live" ? SOURCE_TAG.REAL_BACKEND : SOURCE_TAG.MOCK_PREVIEW }

// ✅ النَمَط 3: spread without value overrides (no contamination)
kpis: { ...v.kpis }   // OK — same source, same values
```

#### Pattern Reference

- **Founding**: `web/src/lib/runSourceTag.ts` (Rule #23 central module: SOURCE_TAG enum + SIGNABLE_SOURCES allow-list + readSourceTag/sourceTagName/isSignableSource helpers) + `Page44Cinema.vue::handleCrashSave` (stamps `SOURCE_TAG.WASM_LIVE` BEFORE values) + `workflowGateValidator.ts::isSimulateRunSignable` (closed-set allow-list مَع per-variant rejection reasons) + `useSimStore.ts` (both write sites use SOURCE_TAG constants).
- **CI gate**: `tools/check_origin_stamp_integrity.py` (regex AST scan + balanced-brace walker + allow-list YAML loader، scope: `useSimStore.ts` + `web/src/views/stage{4,5,8}/`).
- **Allow-list**: `docs/system/ORIGIN_STAMP_ALLOW_LIST.yaml` (empty founding — كُلّ known violations fixed structurally).
- **Test coverage**: 21 module tests + 4 validator Rule #90 tests + 5 Cinema source-text wiring tests + 13 gate unit tests = **43 tests**.
- **Anti-pattern reference (الـ founding)**: pre-fix `handleCrashSave` نَسَخَ `...v.kpis` بِدون `source` override → stamp يَبقى `1` (preserved) + values مِن WASM default-factory → validator's mock-only check يَترُك الـ payload يَمُرّ → certification chain تَقبَل KPIs مِن engine مُختَلِف.

#### Scope + Enforcement

تَنطَبِق على `useSimStore.ts` + `web/src/views/stage{4,5,8}/`. CI gate blocking from day one (29 files scanned، 0 violations).

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #90 |
|---|---|
| **#36** Output Provenance | #36 يَحرُس "value tracks to backend"؛ #90 يَحرُس "stamp matches actual source". قَد يَكون الـ value مِن backend (Rule #36 مَرضِيَّة) لَكِنّ stamped خَطَأً (#90 violation) |
| **#50** Workflow Gate | الـ validator يَفحَص الـ payload + #90 يُمَكِّنه مِن التَمييز بَين الـ sources بِـ closed-set allow-list |
| **#51** KPI Truth | #51: KPIs مِن backend full-rate truth؛ #90: stamp يُسَمّي WHICH backend (REAL/WASM/MOCK). الاثنان مَعاً = "backend truth + identified-source" |
| **#23** Reusability (SoT) | `runSourceTag.ts` single source of truth لِلـ stamp constants — لا magic numbers مُتَناثِرَة |
| **#85** Visual-Physics | Cinema Live (#85 territory) يَستَخدِم `SOURCE_TAG.WASM_LIVE` كَ fence بَين الـ Live mode وَ الـ sign-off territory |
| **#58** Self-Audit | founding instance رابِع-عَشَر |

#### F90 fault class

اِنظُر الـ summary table أَدناه (entry F90).

#### السُؤال 81 في الـ checklist

**Origin-Stamp Integrity (Rule #90)** — هَل أَيّ كِتابَة على `verdict.kpis` في DAL ≥ B تَستَخدِم `...x.kpis` spread + value override بِدون إعادَة كِتابَة `source:`؟ هَل كُلّ ملَفّ في scope يَستَورِد `SOURCE_TAG` مِن `@/lib/runSourceTag` (لا magic numbers)؟ هَل `isSimulateRunSignable` يَستَخدِم `SIGNABLE_SOURCES` allow-list؟ هَل أَيّ source variant جَديد لَه قَرار صَريح هَل يُضاف إلى `SIGNABLE_SOURCES`؟ هَل `tools/check_origin_stamp_integrity.py` يَجتاز؟ هَل أَيّ allow-list entry بِدون tracker + `remove_by_session`؟ السُؤال الحاسِم: «لَو فَحَصتُ stamp الـ verdict.kpis، هَل يُمَثِّل بِأَمانَة الـ engine الَّذي أَنتَج كُلّ value هُناك؟»

---
