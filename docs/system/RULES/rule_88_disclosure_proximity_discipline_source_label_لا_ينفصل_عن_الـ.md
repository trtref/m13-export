> Rule #88 — Disclosure Proximity Discipline (Source label لا يَنفَصِل عَن الـ value)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #88 — Disclosure Proximity Discipline (Source label لا يَنفَصِل عَن الـ value)

> أُسِّسَت **2026-06-05** بَعد F-EXPERT-D2 — الـ expert-lens deep inspection اكتَشَفَ أنّ الـ 3 banners (Rule #85 VisualPhysics + Rule #73 RunStaleness + Rule #75 RunVehicleProvenance) الَّتي أَضَفناها فَوق الـ Cinema canvas كانَت **مَوجودَة** + **صَحيحَة** + **تَفي بِكُلّ شُروط الـ rules الَّتي وَلَدَتها** — لَكِنّها مَفصولَة جُغرافياً عَن المَكان الَّذي تَنظُر فيه عَين المُشَغِّل. الـ Apogee = 15.2 km مَكتوبَة بِأَحرُف كَبيرَة في الـ KPI grid؛ الـ تَحذير «default factory rocket — NOT your vehicle» مَكتوب في بَنر فَوق الصَفحَة بِـ 250 px مِن الـ KPI. عَين المُشَغِّل تَهبِط على الرَقَم؛ الـ تَحذير في الـ peripheral vision أَو يَتَطَلَّب scroll — وَ بَعد 3 جَلسات يَتَعَلَّم تَجاوُزه.
>
> **القواعِد الَّتي «فاتَتها» هذا** (وَهي السَبَب الَّذي اِستَدعى تَأسيس Rule #88):
> - Rule #13 (fail-loud): الـ banner مَوجود + مَكتوب — الـ صَوت مَسموع تَقنياً
> - Rule #36 (output provenance): الـ Apogee 15.2 km مَربوطَة بِـ backend حَقيقيّ (WASM default factory). الـ value لا يَكذِب
> - Rule #34 (approximation fidelity): الـ banner يَحمِل label «default factory» صَريح
> - Rule #56 (label semantic conditional): الـ banner يَتَغَيَّر مَع الـ state — يَظهَر في Live mode، يَختَفي في Replay
> - Rule #85 (visual-physics coupling): الـ Pattern 3 «advisory banner» مَقبول صَراحَةً — الـ rule بِنَفسها تَصنَع المُشكِلَة
>
> كُلّ هذه القَواعِد بِلُغَة **هَندَسَة البَرمَجيّات** («هَل العُنصُر مَوجود؟»). Rule #88 بِلُغَة **هَندَسَة العَين البَشَريَّة** («أَين العُنصُر نِسبَةً لِما تَنظُر إِلَيه العَين؟»).

#### القاعِدَة في سَطر واحِد

> **«كُلّ disclosure (warning, source-tag, mock label, sandbox indicator, staleness flag) عَن KPI أَو value مَعروض في DAL ≥ B يَجِب أن يَكون في **نَفس الـ visual region** كَالـ value الَّذي يَصِفه — نَفس الـ card، نَفس الـ tooltip، نَفس الـ inline label، أَو chip مَلتَصِق. بَنر فَوق الصَفحَة بِأَكثَر مِن 200 px من الـ value = خَرق proximity. الـ بَنر مَسموح كَطَبَقَة إضافيَّة لِلـ wider context، لَكِنّ **لَيس كَالطَبَقَة الوَحيدَة لِلـ disclosure**. كُلّ KPI display surface يَجِب أن يَحمِل source-tag inline يَكشِف: (أ) أَيّ vehicle، (ب) أَيّ source physics (live default / live spec / replay signed / replay sandbox / replay stale)، (ج) إذا الـ value approximation (Rule #34 estimate label).»**

#### الـ 4 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Surface يَعرِض KPI/value في DAL ≥ B (HUD، scrubber readout، dashboard card، sign-off display) | يَحمِل **inline source-tag** في نَفس الـ visual region — chip / badge / label / icon. الـ banner فَوق الصَفحَة مَسموح كَ supplement لَكِنّ لَيس بَديل |
| الـ source-tag | يُغَطّي 5 أَوضاع على الأَقَلّ: (1) live + correct vehicle، (2) live + default factory، (3) replay + signed vehicle، (4) replay + sandbox vehicle، (5) replay + stale. كُلّ وَضع يَحمِل لَون مُمَيَّز + label نَصّيّ + accessible aria-label |
| Catastrophic variants (default-factory + stale) | تَحمِل **animated pulse** + لَون amber/أَحمَر، وَ نَصّ يَحوي «NOT» صَريح («NOT your vehicle»، «stale — vehicle edited») — تَفي بِـ Rule #13 fail-loud على مُستَوى الـ disclosure |
| ادّعاء «session complete» يَلمِس KPI display surface | الـ closure note يُؤَكِّد: «Rule #88: inline source-tag mounted؟ يُغَطّي الـ 5 variants؟ Catastrophic variants pulse + لون أمبر + «NOT» word؟» |

#### الـ 3 أَنماط مَحظورَة

```vue
<!-- ❌ النَمَط 1: KPI بِلا inline source-tag (الـ founding F-EXPERT-D2 instance) -->
<template>
  <div class="hud-card">
    <div>Apogee: {{ value }} km</div>
    <!-- الـ disclosure؟ في بَنر فَوق، 300 px بَعيد -->
  </div>
</template>

<!-- ❌ النَمَط 2: source-tag في tooltip فَقَط (mouse-only — يَفشَل لِلـ touch + الـ a11y) -->
<template>
  <div class="hud-card">
    <div :title="`from ${source}`">Apogee: {{ value }} km</div>
  </div>
</template>

<!-- ❌ النَمَط 3: catastrophic variant بِدون "NOT" word -->
<template>
  <SourceChip variant="default-factory" label="default rocket physics" />
  <!-- الـ operator يَقرَأ "default" كَ "normal" — لا تَحذير حَقيقيّ -->
</template>
```

#### الـ 3 أَنماط مَسموحَة

```vue
<!-- ✅ النَمَط 1: chip داخِل نَفس الـ card كَالـ KPI -->
<template>
  <div class="hud-card">
    <SimHudSourceBadge :source="hudSource" :vehicle-name="vehicleName" />
    <div class="hud-grid">
      <div>Apogee: {{ value }} km</div>
      <!-- ... باقي الـ KPIs ... -->
    </div>
  </div>
</template>

<!-- ✅ النَمَط 2: inline label بِجانِب كُلّ KPI -->
<template>
  <div>
    Apogee: {{ value }} km
    <span class="source-tag" :data-source="source">{{ sourceLabel }}</span>
  </div>
</template>

<!-- ✅ النَمَط 3: catastrophic variant بِـ "NOT" + pulse + amber -->
<template>
  <SourceChip
    variant="live-default"
    label="default factory — NOT AIM-9 Lite"
    class="animate-pulse-slow bg-amber-500/25"
  />
</template>
```

#### Pattern Reference (لِلتَقليد)

- **founding implementation**: `web/src/components/playground/SimHudSourceBadge.vue` + `web/src/components/playground/SimHud.vue` (mount inside the KPI grid card) + `web/src/views/stage4/Page44Cinema.vue::hudSource` computed
- **tests**: `web/src/components/playground/__tests__/SimHudSourceBadge.spec.ts` (30 tests، 5 variants × 6 contract beats) + `web/src/views/stage4/__tests__/page44_cinema_rule88_source.spec.ts` (5 source-text wiring assertions)
- **anti-pattern (الَّذي أَسَّسَ القاعِدَة)**: `SimHud.vue` pre-fix كانَ يَصِف نَفسه «data-source-agnostic» في docstring — اعتِراف صَريح بِالعَمى عَن Rule #88

#### Scope (founding instance + wider sweep)

تَنطَبِق على:
- **Cinema HUD (Page 4.4)** — closed J-EXPERT-D2.RULE88 (2026-06-05، this session)
- **Page 4.5 Review KPI cards** — wider sweep (J-EXPERT-D2.RULE88.WIDER)
- **Page 4.2 Charts** (Plotly value readouts) — wider sweep
- **Page 4.3 Map** (Cesium pins + ground-track readouts) — wider sweep
- **Page 4.6 Compare table** (each row's KPI cells) — wider sweep
- **Stage 8 sign-off displays** — wider sweep
- **Hardware Twin View live KPIs** — wider sweep

لا تَنطَبِق على:
- DAL D pure UI (theming، sidebar، dashboard chrome)
- Inline charts بِلا KPI scalar (e.g. trajectory polyline only)
- Generated code + test fixtures

#### Enforcement (مُجَدوَل J-EXPERT-D2.RULE88.GATE)

- `docs/system/RULE_SCOPE_COVERAGE.yaml` — entry جَديد بِـ 1/7 founding coverage (Cinema HUD wired، 6 surfaces pending)
- `MOCK_DEBT.yaml::disclosure-proximity-wider-sweep-pending` — tracks الـ 6 surfaces المُتَبَقّيَة، `remove_by_session: J-EXPERT-D2.RULE88.WIDER`
- **CI gate (deferred)**: `tools/check_disclosure_proximity.py` يَفحَص أنّ كُلّ KPI display surface في `docs/system/KPI_DISPLAY_SURFACES.yaml` يَستَورِد + يَمونِت source-tag component. مُجَدوَل في J-EXPERT-D2.RULE88.GATE بَعد wider sweep يُغلِق الـ 6 instances

#### F88 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F88 | Disclosure separation by distance (KPI/value مَعروض في DAL ≥ B بِلا inline source-tag في نَفس الـ visual region — الـ disclosure مَوجودَة لَكِنّ في بَنر فَوق الصَفحَة بِأَكثَر مِن 200 px مِن الـ value. عَين المُشَغِّل تَهبِط على الرَقَم؛ الـ disclosure في peripheral vision أَو يَتَطَلَّب scroll؛ بَعد 3 جَلسات الـ operator يَتَعَلَّم تَجاوُز الـ banner كَإعلانات الويب. الـ KPI يَدخُل تَقرير certification بِدون شَكّ المُشَغِّل لِأنّه قَرَأ «Apogee: 15.2 km» وَلَم يَرى الـ disclaimer. F-EXPERT-D2 الـ founding instance: Cinema Live mode HUD يَعرِض default-factory numbers مَع 3D mesh لِلـ user's vehicle؛ الـ banner فَوق الصَفحَة يَقول «NOT your vehicle» لَكِنّ الـ HUD نَفسه صامِت. كُلّ Rules #13/#36/#34/#56/#85 خَضراء — لا واحِدَة تَفحَص spatial relationship بَين الـ disclosure وَالـ value) | Rule #88 `web/src/components/playground/SimHudSourceBadge.vue` (5 variants + amber pulse لِلـ catastrophic + accessible) + mount داخِل الـ KPI grid card في `SimHud.vue` + `hudSource` computed في Cinema يَحسُب الـ variant مِن (cinemaMode + visualPhysicsDecoupled + runResultIsStale + runVehicleProvenance) + 30 badge mount tests + 5 Cinema wiring source-text tests + cross-reference Rules #13/#34/#36/#56/#73/#75/#85 + `RULE_SCOPE_COVERAGE.yaml` entry (1/7 founding) + `MOCK_DEBT::disclosure-proximity-wider-sweep-pending` + future CI gate `tools/check_disclosure_proximity.py` |

#### السُؤال 79 في الـ checklist

**Disclosure Proximity (Rule #88)** — هَل كُلّ surface يَعرِض KPI/value في DAL ≥ B لَه inline source-tag في نَفس الـ visual region (chip / badge / label / icon داخِل نَفس الـ card)؟ هَل الـ source-tag يُغَطّي الـ 5 variants على الأَقَلّ (live-default، live-spec، replay-signed، replay-sandbox، replay-stale)؟ هَل الـ catastrophic variants (default-factory + stale) تَحمِل animated pulse + لَون amber + كَلِمَة «NOT» صَريحَة في الـ label؟ هَل الـ source-tag accessible (role + aria-label) لَيس tooltip-only؟ هَل المَسافَة بَين الـ disclosure وَ الـ value الَّذي تَصِفه < 200 px (نَفس الـ card)؟ هَل الـ banner فَوق الصَفحَة مُسَتَخدَم كَ supplement لِلـ wider context، لَيس كَالطَبَقَة الوَحيدَة لِلـ disclosure؟ السُؤال الحاسِم: «لَو المُشَغِّل يَنظُر إلى الرَقَم الآن، هَل التَحذير في مَدى رُؤيَته المُباشِر، أَم يَحتاج تَحريك العَين أَكثَر مِن 200 px لِيَراه؟ لَو الثاني — Rule #88 violation.»

---
