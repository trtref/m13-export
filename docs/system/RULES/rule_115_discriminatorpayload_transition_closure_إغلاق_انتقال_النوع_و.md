> Rule #115 — Discriminator–Payload Transition Closure (إغلاق انتقال النوع وحمولته)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #115 — Discriminator–Payload Transition Closure (إغلاق انتقال النوع وحمولته)

> أُسِّسَت **2026-07-22** بعد أن غيّر المشغّل `launcher_type` من `tube` إلى `free_body` بينما أبقت الواجهة `launcher_config={tube_length_m, tube_inner_diameter_m}` من النوع السابق. Rule #79 عملت كما ينبغي ورفضت الحالة المختلطة عند حدّ Pydantic بـHTTP 422، وRule #13 جعلت الفشل ظاهراً؛ لكن كل القواعد السابقة كانت تفحص **لقطة الحالة عند الحدّ**، ولا واحدة كانت تحرس **الانتقال الزمني A→B** أو إصلاح مسودة قديمة قبل أول PATCH.
>
>
> **إعادة فتح جذرية 2026-07-23**: عاد العطل نفسه عند فتح Scenario: `launcher_type=free_body` مع حمولة rail/TEL قديمة. الإصلاح الأول حرس `localStorage` و`SimulationScenarioRecord` فقط، بينما `useScenarioStore.open()` نفّذ `Object.assign(mission.draft, missionDraft)` خارج المصالح. بوابة v2 أثبتت صحة قائمة `hydration_entrypoints` المكتوبة يدوياً ولم تكتشف اكتمالها من المصدر، واختبار `stale_server_hydration` مثّل نوعاً واحداً من مداخل الخادم كأنه كل المداخل. هذا خرق #15/#58/#59/#61؛ لذلك v3 تجعل **حدود استبدال الحالة نفسها مكتشفة آلياً** وتفرض invariant seam داخل المتجر المالك، بلا إعفاء raw-write.
>
> **إعادة فتح ثانية 2026-07-23 (حدّ PATCH)**: أثبت التخزين المحلي الحي أن `switchLauncherArchetype` وhydration v3 أنتجا `free_body` **بلا** `launcher_config` فعلاً، لكن سجل الخادم بقي `tube` مع حمولة قديمة. السبب أن Rule #71 deep merge يفسّر غياب المفتاح داخل PATCH كـ«احتفظ بالقيمة المخزنة»؛ فجمع discriminator الجديد مع payload القديم ثم رفضه Rule #79. أي أن صحة snapshot في الواجهة لا تكفي: دلالة الحذف يجب أن تبقى صحيحة عبر persistence merge. لذلك v4 تجعل حدّ PATCH جزءاً إلزامياً من كل عقد mutable pair، وتفرض أن تغيّر discriminator يجعل payload استبدالاً ذرياً: الغياب يمحو القديم، والحضور يستبدله بدل مزج شكلين.
>

> **«كل state يملك discriminator (`type`/`kind`/`mode`/`backend`) وحمولة تابعة (`config`/`params`/`payload`) يُعامَل كوحدة ذرّية: تغيير discriminator يَحذف أو يحوّل الحمولة في العملية نفسها، ولا يجوز نشر الحالة قبل اتساق الزوج. إعادة اختيار النوع نفسه تحفظ القيم، أمّا hydration لحالة قديمة مختلطة فيُصلحها أو يرفضها قبل أول mutation شبكي. الفحص الخلفي يبقى authoritative، لكنه خط الدفاع الأخير لا آلية الانتقال.»**
>

#### الشروط الإلزامية

1. كل زوج discriminator↔︎payload في state قابل للتعديل يُسجَّل في `docs/system/DISCRIMINATOR_TRANSITION_CONTRACTS.yaml` مع type source، canonical variant map، helper الانتقال، حدود hydration، validator الخلفي، ونقاط الدخول والاختبارات. وفوق ذلك، كل candidate تكتشفه بوابة AST في Python (`type/kind/mode/backend` مع `payload/config/params`، أو `Field(discriminator=...)`) يجب أن يظهر في `audit_inventory`: إمّا مربوطاً بعقد mutable مفروض، أو مصنّفاً صراحةً تحت taxonomy مغلقة مع سبب قابل للفحص. سجل العقود وحده لا يجوز أن يقيس اكتماله بنفسه.
2. تغيير النوع يتم عبر shared transition helper واحد (Rule #23). النمط `{ ...oldState, type: nextType }` ممنوع إذا كانت `oldState` قد تحمل payload خاصاً بالنوع؛ helper يطبّق `drop_on_change` أو `map_on_change` صراحةً.
3. إعادة اختيار النوع نفسه no-op وتحفظ manual config. حذف القيم عند same-type transition هو فقد بيانات، وليس «تنظيفاً».
4. الـfrontend يمثّل الزوج بـTypeScript discriminated union مولّد أو متحقق من الـcanonical backend schema؛ `Record<string, unknown>` مستقل عن discriminator لا يَكفي.
5. localStorage/server-record hydration يُصلح أو يرفض stale/mixed payload **قبل أول PATCH**. إصلاحه فقط بعد فتح الصفحة المعنية متأخر، لأن صفحة أخرى قد تفعّل autosave أولاً.
6. الـbackend validator (`extra="forbid"` + discriminator dispatch) يبقى fail-closed ويذكر النوع والمفاتيح المخالفة؛ إصلاح الـfrontend لا يبرّر تخفيف Rule #79.
7. كل contract يثبت مصفوفة: A→B، B→A، A→A، stale local hydration، stale server hydration، وboundary rejection. نقص أي ضلع = contract غير مكتمل.
8. قائمة hydration اليدوية دليل wiring وليست دليل scope. البوابة يجب أن تمسح المصدر لاكتشاف كل استبدال whole-state أو كتابة مباشرة إلى الحقول المحمية خارج المتجر المالك، وتفشل بلا allow-list دائم. كل snapshot يدخل عبر method واحدة يملكها المتجر وتطبّق جميع عقود discriminator قبل جعل الحالة observable؛ و`update()` نفسه يرفض الزوج المختلط حتى لو نسي caller استعمال transition helper.
9. حدّ PATCH authoritative يطبّق discriminator-aware merge قبل الـdeep merge العام: إذا تغيّر discriminator، تُصفّر الحمولة القديمة أولاً؛ payload محذوف يبقى محذوفاً، وpayload جديد يُستبدل ذرياً. إذا لم يتغيّر النوع، يبقى deep merge الجزئي مشروعاً ويحفظ siblings. كل عقد يملك `backend_transition_guard_ref` واختبار wire-level `patch_transition`.

#### الممنوع

```tsx
// ❌ يغيّر discriminator ويحتفظ بحمولة النوع السابق صامتاً
next = { ...current, launcher_type: 'free_body' }

// ❌ شكل TS مسطّح يسمح بأي حمولة تحت أي نوع
interface VariantState {
  launcher_type?: LauncherArchetype
  launcher_config?: Record<string, unknown>
}

// ❌ إصلاح متأخر بعد أول autosave/PATCH
onPageMount(async () => repairAfterRegistryFetch())

// ❌ حدّ hydration غير مرئي للقائمة اليدوية
Object.assign(mission.draft, scenarioMissionDraft)
```

```tsx
// ✅ انتقال ذري عبر helper مشترك
next = switchLauncherArchetype(current, 'free_body')

// ✅ union يربط كل discriminator بحمولته القانونية
type LauncherSelection = {
  [K in LauncherArchetype]: {
    launcher_type: K
    launcher_config?: LauncherConfigByArchetype[K]
  }
}[LauncherArchetype]

// ✅ إصلاح synchronous على حدود التحميل قبل watcher/PATCH
draft.launchMode = reconcileLauncherSelection(draft.launchMode)

// ✅ كل snapshot يمرّ عبر المتجر المالك؛ المصالح داخله لا عند caller
mission.hydrateDraft(scenarioMissionDraft)
```

#### الإنفاذ

- **Registry v4**: `docs/system/DISCRIMINATOR_TRANSITION_CONTRACTS.yaml` يفرض `backend_transition_guard_ref` + `tests.patch_transition` فوق حراس hydration في v3. الترقية v3→v4 عبر `tools/migrate_discriminator_transition_contracts_v3_to_v4.py` fail-closed: لا تختلق helper دمج أو دليلاً شبكياً. ترقية v2→v3 تبقى عبر migration السابق، وv1→v2 للأرشيف.
- **CI gate**: `tools/check_discriminator_transition_closure.py --check` يتحقق من العقود والجرد الخلفي والـgenerated union، ثم يمسح جذر `web/src` كاملاً (لا قائمة مجلدات فرعية) ويكتشف bindings الفعلية للمتجر، والاستدعاء المباشر للـfactory، وstore aliases المتسلسلة، والـdestructuring، و`storeToRefs`. يرفض `Object.assign(store.draft, …)`، واستبدال `store.draft`، والكتابة المباشرة إلى protected fields. لا يعتمد scope على `hydration_entrypoints` ولا يسمح raw-write exemption.
- **Owner invariant seam**: `useSimulationScenarioStore::replaceDraftWithoutFlush` يمرّر كل snapshot عبر `reconcileMissionDraftSnapshot`، و`hydrateDraft` هو المدخل العام الوحيد للـTS-shaped snapshots؛ `update()` يرفض launcher pair مختلطاً fail-loud. وهكذا يبقى caller الجديد آمناً حتى قبل أن يضيف اختباراً خاصاً.
- **Authoritative merge seam**: `missions.py::_prepare_discriminator_transition_merge` يطبّق الاستبدال الذري لزوجي launcher وtarget قبل `_deep_merge`. نفس النوع يحتفظ بدلالة Rule #71 الجزئية؛ تغيّر النوع لا يستطيع الاحتفاظ أو مزج payload من النوع السابق.
- **Test-the-tester**: `tools/tests/test_check_discriminator_transition_closure.py` يغطي negative/positive/codegen/CLI/live smoke والجرد، ويحقن raw whole-state assign + protected-field assign + direct factory call + chained store alias + destructuring + `storeToRefs` alias + owner بلا reconciler + محاولة تضييق جذر المسح + migration fail-closed وفق Rule #59.
- **Typed mirror**: `tools/generate_launcher_config_types.py --check|--write` يولّد `web/src/types/launcherConfig.generated.ts` من `missions_launcher_inner_types.py::LAUNCHER_TYPE_TO_SCHEMA` بلا اعتماد على native ABI.
- **No permanent waiver**: أي استثناء raw-spread يحتاج exact path+fragment+rationale+`remove_by_session`. `transition_debt` يحتاج tracker وموعد إزالة؛ لا allow-list directory-wide.
- **Rule #61 coverage**: عقدا launcher وtarget = 2/2 enforced، والجرد الخلفي = 27/27 مصنّفاً بلا audit debt، وحدود SimulationScenarioDraft hydration تُستخرج من المصدر لا من عدّاد يدوي. القاعدة `structural_meta: false`؛ أي زوج أو raw hydration جديد يُسقط gate في الجلسة نفسها.

#### Pattern Reference + founding closure

- transition helper: `web/src/composers/launcherTypeTransition.ts::{switchLauncherArchetype,reconcileLauncherSelection}`.
- حدود hydration: `useSimulationScenarioStore.ts::{loadDraft,hydrateDraft,replaceDraftWithoutFlush}` + `missionRecordToDraft.ts::launchModeFromRecord`. `useScenarioStore.open()` يدخل عبر `mission.hydrateDraft`؛ لا يكتب إلى Pinia draft مباشرة.
- typed union المولّد: `web/src/types/launcherConfig.generated.ts::LauncherSelection` يغطي 10 archetypes ومفاتيحها من الـPydantic map نفسه.
- authority boundary: `missions.py::_prepare_discriminator_transition_merge` ثم `SimulationScenarioLaunchModeSpec._validate_launcher_config_inner` → `missions_launcher_inner_types.py::validate_launcher_config`؛ دلالة الانتقال محمية والرفض الخلفي لم يُخفّف.
- regression matrix: `launcherTypeTransition.spec.ts` + `launch_mode_wireup.spec.ts` + `missionRecordToDraft.integrationFrame.spec.ts` + `useScenarioStore.spec.ts` (stale launcher+target snapshot) + backend PATCH transition/replacement/same-type tests + rejection tests.
- **تصحيح سجل الإغلاق**: ادعاء “System-wide closure (2026-07-22)” كان خاطئاً لأن discovery لم يشمل frontend hydration؛ ثم ادعاء `J-RULE115.HYDRATION-DISCOVERY-V3` بالشمول بقي خاطئاً لأنه لم يختبر دلالة deletion عبر deep PATCH merge. الإغلاق الصادق يحتاج الإثبات الثلاثي: AST backend inventory + source-discovered frontend writes + authoritative wire-level transition semantics.

#### العلاقة مع القواعد الأخرى

- **#14/#79** تفحصان صحة الشكل الساكن عند الحدود؛ **#115** تفحص العملية التي تنقل الحالة من شكل صحيح إلى شكل صحيح آخر.
- **#70/#71/#77/#81** تحرس ترتيب mutations وتزامنها؛ **#115** تحرس الاتساق الداخلي للحقول المترابطة داخل mutation واحد.
- **#23** تفرض helper مشتركاً؛ **#115** تحدد semantics ذلك helper (drop/map + same-type preservation + hydration).
- **#13** يضمن ظهور 422؛ **#115** يمنع الواجهة من صناعة الـ422 المتوقع أصلاً، مع إبقاء الحد الخلفي fail-closed.
- **#15**: إصلاح handler واحد ترقية؛ registry + raw-pattern gate + كل entrypoints + hydration + type generation هو الإصلاح الجذري.

#### F115

| Fault | الوصف | الحارس |
| --- | --- | --- |
| F115 | Stale variant payload: discriminator ينتقل A→B بينما تبقى config/params/payload من A، أو snapshot قديم يدخل من localStorage/server/scenario/import، أو PATCH صحيح يحذف payload لكن deep merge يعيده من السجل؛ الحدود ترفض 422 أو — إن كانت loose — يستهلك runtime defaults خاطئة. | Rule #115 registry v4 + atomic transition helper + generated discriminated union + owner-store invariant seam + source-discovered hydration/raw-write scan + discriminator-aware PATCH merge + backend validator + transition/hydration/wire matrix |

#### السُؤال 115 في الـ checklist

**Discriminator–Payload Transition Closure (Rule #115)** — لكل `type/kind/mode/backend` يختار شكل `config/params/payload`: هل الزوج مسجّل؟ هل كل نقاط A→B تمرّ عبر helper ذري؟ هل A→A يحفظ القيم؟ هل كل snapshot source (localStorage/server/scenario/import/cross-tab) يدخل عبر owner-store invariant seam؟ هل gate تكتشف raw whole-state writes من المصدر أم تثق بقائمة يدوية؟ هل `update()` يرفض الزوج المختلط؟ هل حدّ PATCH يميّز تغيّر النوع ويحوّل payload إلى atomic replace بدل deep merge؟ هل اختبارات A→B وB→A وA→A وpatch-transition وstale-local وstale-server وstale-scenario وboundary-reject موجودة؟ السؤال الحاسم: «لو أرسلت الواجهة `{type: B}` بلا payload لأن B لا يحتاجها، هل يحذف الخادم payload القديم أم يعيده بصمت من السجل؟»

---
