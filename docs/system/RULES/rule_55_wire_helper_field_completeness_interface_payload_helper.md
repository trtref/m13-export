> Rule #55 — Wire-Helper Field Completeness (Interface → Payload Helper)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #55 — Wire-Helper Field Completeness (Interface → Payload Helper)

> أُسِّسَت **2026-06-04** بَعد Stage 4 deep inspection كَشَفَ silent wire-drop لِـ `autothrottle`: TS interface declares، `useSimStore` populates، Pydantic accepts، C++ consumes — لَكِنّ `buildRunRequestPayload` لا يَنسَخ الـ field. POST body بِدون `autothrottle` ⇒ Pydantic default `None` ⇒ autothrottle لا يَعمَل أَبَداً. الـ Rule #14 يَفحَص interface ↔ Pydantic، لا الـ helper الَّذي يَنسَخ.

> **تَوسيع 2026-06-04 (J-R7.RULE55.2، D3 closure)**: نَفس الـ pattern عاد بَعد يَوم واحِد لَكِنّ في scope مُختَلِف — `lift_drag_ratio` (نِسبَة الرَفع إلى السَحب لِـ glide guidance) دَخَلَ الـ TS interface + الـ Pydantic + الـ factory + الـ C++، لَكِنّ الـ **inline `(() => {...})()` IIFE** داخِل `useSimStore.runSim` لَم يَنسَخه. الـ founding gate كانَ يَفحَص الـ `export function`-style helpers فَقَط (`buildRunRequestPayload`)، فَالـ inline params builders داخِل store methods كانوا blind spot كامِل. النَتيجَة: كُلّ glide run يَستَخدِم الـ C++ MVP default (`GlideConfig::lift_drag_ratio = 3.0`) بِغَضّ النَظَر عَن نَوع المَركَبَة — sounding rocket (~2)، dart projectile (~5)، spike/swarm glider (~10). الـ rule يَتَوَسَّع لِيَدعَم **second helper kind** + الـ 4 inline params builders مُسَجَّلون في الـ registry (founding sub-instance: `guidanceParams`؛ 3 sibling builders pending).

#### القاعِدَة في سَطر واحِد (مُوَسَّعَة)

> **«كُلّ helper تُحَوِّل من typed interface إلى wire payload يَجِب أن تُغَطّي **كُلّ** field في الـ source interface. يَشمَل: (أ) `export function`-style helpers في `web/src/api/*.ts` (الـ founding kind، `helper_kind: function`)، وَ(ب) inline `const NAME: T = (() => {...})()` IIFEs داخِل Vue store methods (الـ J-R7.RULE55.2 expansion، `helper_kind: inline_iife`)، وَ(ج) `const NAME: T = A ?? B ?? C;` compositions حَيث كُلّ operand sub-builder مِن نَفس الـ interface (الـ J-R7.RULE55.6 expansion / XZ-206 closure، `helper_kind: composition` — mutually exclusive at runtime، الـ gate يَتَحَقَّق أنّ الـ union عَبر كُلّ sub-builders يُغَطّي الـ interface). الـ CI gate يَستَخرِج الـ source interface + يُقارِن مَع الـ forwarded keys (الـ return literal لِلـ `function` kind، الـ `<accumulator>.<key> = ...` assignments + الـ spread-shorthand `...(cond ? {key: x} : {})` لِلـ `inline_iife` kind، الـ union لِلـ `composition` kind). أَيّ field مَفقود = blocker إلّا entry في `WIRE_HELPER_REGISTRY::missing_fields` مَع rationale + `remove_by_session`.»**

#### الـ 3 helper_kind enum

| `helper_kind` | الـ pattern | مَوقِع نَموذَجيّ | الـ extractor |
|---|---|---|---|
| `function` (default) | `export function NAME(req: T): T { return { ... }; }` | `web/src/api/*.ts` | `extract_helper_keys` — return-object literal keys |
| `inline_iife` (J-R7.RULE55.2) | `const NAME: T \| null = (() => { const acc: T = {}; if (...) acc.x = src.x; return acc; })()` | `web/src/stores/*.ts::<method>` | `extract_inline_iife_keys` — Pattern A (`acc.<key> =`) + Pattern B (spread-shorthand) |
| `composition` (J-R7.RULE55.6) | `const NAME: T \| null = A ?? B ?? C ?? D ?? E ?? F;` حَيث كُلّ operand = sub-builder مِن نَفس الـ interface | `web/src/stores/*.ts::<method>` | `extract_composition_sub_builders` يَستَخرِج الـ identifiers + `extract_composition_keys` يُمَرِّر كُلّ sub-builder عَبر الـ IIFE أَو الـ conditional extractor + union الـ keys |

#### Optional registry fields (J-R7.RULE55.2 additions)

| Field | المَعنى |
|---|---|
| `helper_kind` | `function` (default) أَو `inline_iife` |
| `interface_source_file` | ملَفّ الـ interface (لَو مُختَلِف عَن ملَفّ الـ helper — typical لِـ inline IIFEs حَيث الـ store يَستَورِد الـ interface مِن sibling api/* module) |

#### Anti-patterns + Patterns

```typescript
// ❌ Anti-pattern 1: silent drop في inline IIFE (D3 founding instance)
const guidanceParams: simApi.GuidanceParamsRequest | null = (() => {
  const gp: simApi.GuidanceParamsRequest = {};
  if (guidanceSpec.pnGain != null) gp.pn_gain = guidanceSpec.pnGain;
  if (guidanceSpec.cruiseAltitudeM != null) gp.cruise_altitude_m = guidanceSpec.cruiseAltitudeM;
  // ❌ liftDragRatio in interface but never copied — wire silent-drops it
  return Object.keys(gp).length ? gp : null;
})();

// ✅ Pattern: every interface field copied + gate enforces machine-checked
const guidanceParams: simApi.GuidanceParamsRequest | null = (() => {
  const gp: simApi.GuidanceParamsRequest = {};
  if (guidanceSpec.pnGain != null) gp.pn_gain = guidanceSpec.pnGain;
  if (guidanceSpec.cruiseAltitudeM != null) gp.cruise_altitude_m = guidanceSpec.cruiseAltitudeM;
  if (guidanceSpec.liftDragRatio != null) gp.lift_drag_ratio = guidanceSpec.liftDragRatio;
  return Object.keys(gp).length ? gp : null;
})();
// + Registry entry:
//   - helper_path: web/src/stores/useSimStore.ts::guidanceParams
//     helper_kind: inline_iife
//     source_interface: GuidanceParamsRequest
//     interface_source_file: web/src/api/sim.ts
```

#### Pattern Reference (لِلتَقليد)

- **Founding `function` kind**: `@/home/yoga/FULL/m13/web/src/api/sim.ts::buildRunRequestPayload` (autothrottle closure J-R7.RULE55.1)
- **Founding `inline_iife` kind**: `@/home/yoga/FULL/m13/web/src/stores/useSimStore.ts::guidanceParams` (lift_drag_ratio closure J-R7.RULE55.2)
- **Founding `composition` kind**: `@/home/yoga/FULL/m13/web/src/stores/useSimStore.ts::controlParams` (XZ-206 closure J-R7.RULE55.6 — `threeLoopParams ?? pidParams ?? lqrParams ?? indiParams ?? smcParams ?? lmpcParams` chain over 6 mutually-exclusive sub-builders covering 61 of 65 `ControlParamsRequest` fields; the 4 remaining are PERMANENT Rule #47 `audience: expert` exclusions for LMPC ADMM QP numerics — `lmpc_qp_max_iters`, `lmpc_qp_eps_pri`, `lmpc_qp_eps_dual`, `lmpc_qp_rho` — declared in `WIRE_HELPER_REGISTRY::missing_fields` with `remove_by_session: permanent`)
- **Anti-pattern reference (الحَيّ الَّذي أَسَّسَ الـ inline_iife expansion)**: `useSimStore.ts::guidanceParams` pre-J-R7.RULE55.2 — كَتَبَ 22 `if (guidanceSpec.X != null) gp.X = guidanceSpec.X;` بَيت لَكِنّ نَسِيَ `liftDragRatio` رَغم وُجوده في الـ TS interface + الـ Pydantic + الـ factory + الـ C++
- **Anti-pattern reference (الحَيّ الَّذي أَسَّسَ الـ composition expansion / XZ-206)**: `useSimStore.ts::controlParams` pre-J-R7.RULE55.6 — الـ 6-way `??` chain over 6 sub-builders كانَ structurally invisible لِلـ `function` extractor (لا `export function` wrapping) ولـ `inline_iife` extractor (لا `(() => {...})()` immediately after `=`). نَفس النَمَط البِنيَويّ كَ `liftDragRatio`/`autothrottle` (يَكتُب الـ wizard، الـ schemas تَتَّفِق، الـ factory + C++ يَستَهلِكان) لَكِنّ على scope مُختَلِف. الـ founding session أيضاً أصلَحَ false-positive قَديم في Pattern A regex حَيث `const out: simApi.X = {};` كانَ يُسَجَّل `X` كَ forwarded key وَهمياً.
- **CI gate** `@/home/yoga/FULL/m13/tools/check_wire_helper_completeness.py` — يَدعَم الـ 3 helper_kind + `interface_source_file` override + 3 extractor families (function return-literal + IIFE Pattern A/B + composition sub-builder discovery + per-sub-builder routing)
- **16 unit tests** `@/home/yoga/FULL/m13/tools/tests/test_check_wire_helper_completeness.py` (Rule #59 compliance — 3 function + 4 inline_iife + 6 composition + 2 edge + 1 live-repo smoke)
- **Mount + wire tests**:
 - `@/home/yoga/FULL/m13/web/src/views/stage3/__tests__/page33_glide_ld.spec.ts` (J-R7.RULE55.2 — 10 tests، 7 mount + 3 wire-up)
 - `@/home/yoga/FULL/m13/web/src/stores/__tests__/sim_control_params_composition.spec.ts` (J-R7.RULE55.6 — 11 tests، per-backend wire-up + mutual-exclusivity invariant + IIFE-shape edge cases)

#### Scope

تَنطَبِق على:
- **`function` kind**: كُلّ exported helper في `web/src/api/*.ts` يُحَوِّل interface إلى payload
- **`inline_iife` kind**: كُلّ `const NAME: T = (() => {...})()` داخِل Vue store methods يُنشِئ wire payload
- **`composition` kind**: كُلّ `const NAME: T = A ?? B ?? C ?? ...;` chain حَيث كُلّ operand sub-builder مِن نَفس الـ interface (mutually exclusive at runtime)

لا تَنطَبِق على:
- Read-only formatters (no field-by-field copy)
- Test fixtures + generated code

#### Enforcement (الحالَة 2026-06-05 — XZ-206 closure)

| Surface | Helper kind | Status | Session |
|---|---|---|---|
| `buildRunRequestPayload` (autothrottle) | function | ✅ closed | J-R7.RULE55.1 |
| `useSimStore::guidanceParams` (lift_drag_ratio) | inline_iife | ✅ closed | J-R7.RULE55.2 |
| `useSimStore::navigationParams` | inline_iife (Pattern B) | ✅ closed | J-R7.RULE55.4 |
| `useSimStore::allocationParams` | inline_iife | ✅ closed | J-R7.RULE55.5 |
| `useSimStore::controlParams` | **composition (NEW kind, founding instance)** | ✅ closed | **J-R7.RULE55.6 (XZ-206)** |

الـ 4 sibling wire helpers في `useSimStore.runSim` كُلُّها الآن مُسَجَّلَة + machine-checked. الـ `pending_inline_builders` block في `WIRE_HELPER_REGISTRY.yaml` أَصبَحَ فارِغاً. الـ wider sweep (مُجَدوَل في `RULE_ADVISORY_DEADLINES.yaml::tracking_session: J-R7.RULE55.EXPAND`) يُسَجِّل mission/gnc/burn/verify helpers AS each new wire helper lands — الـ gate يَبقى blocking + green لِأنّ كُلّ helper مُسَجَّل يَجتاز.

#### F-class

- **F55** Wire-helper silent drop — يُغَطّي الآن كِلا الـ scopes (outer `function` + inner `inline_iife`)
- **السُؤال 48** في الـ checklist (لا يَتَغَيَّر — الـ rule نَفسها تَتَوَسَّع، الـ checklist question يَبقى نَفسه scope-wise)

---
