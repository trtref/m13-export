> Rule #95 — Physical Validation Provenance Discipline (Reality Gap — Sim ↔ Hardware Validation Ladder)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #95 — Physical Validation Provenance Discipline (Reality Gap — Sim ↔ Hardware Validation Ladder)

> أُسِّسَت **2026-06-07** بَعد سُؤال المُستَخدِم الجَوهَريّ: «ما هو اكبر خطأ في النظام خطأ لن نكتشفه الى بعد عام كامل». الـ deep-inspection answer اكتَشَفَ أَنّ الـ 94 قاعِدَة السابِقَة كُلُّها تَحرُس **الـ digital envelope** (الـ code مَع نَفسه، الـ schemas مَع بَعضها، الـ chains مَع كَمالها، الـ operators مَع الـ surfaces). **صِفر قاعِدَة تَحرُس الـ digital envelope مَع الـ physical reality**. الـ نِظام بَنى cathedral رَقميَّة كامِلَة (38 صاروخاً، 957 C++ tests، 1141 Python tests، 91 MCAP regression، Ed25519 chains، DO-178C-style evidence) — وَلَكِنّها تَطفو عَلى افتِراضات لَم تُلامِس wind tunnel أَو fabricated PCB أَو HIL bench أَو air.
>
> الـ founding cascade لِـ Rule #58 (#66 → #67 → #68 → #70 → #71 → #72 → #73 → #82 → #83 → #84 → #85 → #86 → #87 → #88 → #89 → #90 → #91 → #92 → #93 → #94) جَميعها كَشَفَت **internal blind spots**: قَدر اتِّساق الكود مَع نَفسه، الـ provenance، الـ atomicity، الـ usability. **لا واحِدَة سَأَلَت: هَل الـ model يَصِف الواقِع؟** Rule #19 (Industry Baseline) هي الأَقرَب لَكِنّها تَستَخدِم paper figures + published simulations — لَيس wind tunnel runs أَو fabricated boards أَو flown rockets. Rule #5 ladder (rung 1=sim / rung 2=instrumented-host / rung 3=HIL bench / rung 4=field) يَعتَرِف بِالـ ladder لَكِنّ rung 1 مَقبول كَ default وَ لا alarm يَحسُب «كَم mission signed عَلى rung 1 قَبل ما الـ ladder يَتَقَدَّم؟».
>
> النَتيجَة بَعد 12 شَهراً: 200 signed mission + 200 cert_pack released + 0 hardware hour — ثُمّ الـ trigger الخارِجيّ (DO-178C external audit، insurance review، first range slot، first procurement reviewer asking «أَرني صاروخ يَطير») يَكشِف أَنّ الـ entire certification chain مَبنيَّة عَلى synthetic aero + paper boards + sim-only physics. كُلّ signed mission يَفقُد قيمَتها لِأنّ الـ underlying model لَم يُختَبَر فيزيائياً. الـ recovery = 6 أَشهُر مِن CFD + wind tunnel + PCB fab + HIL re-validation + re-signing.

#### القاعِدَة في سَطر واحِد

> **«كُلّ Vehicle Record + Board Record + كُلّ aero CSV / sensor model / actuator model في DAL ≥ B يَجِب أن يَحمِل `physical_validation_level: enum` صَريح (7 درجات: catalog_only → cfd_validated → wind_tunnel_validated → pcb_fabricated → hil_bench_tested → sub_scale_flown → full_scale_flown). **توقيع مسودة المركبة `vehicles.sign` استثناء صريح غير حاجب**: يُسجّل فرق المستوى كتحذير لأن التوقيع يختم بايتات التصميم ولا يمنح flight authority. SimulationScenario sign/lock تصميمي كذلك ولا يعاد تقديمه كبوابة إصدار. أي release/upload/deployment authority بديلة مستقبلية يجب أن تفرض الحد الفيزيائي المناسب؛ أما burn/cert-pack الحالية فهي archive/tombstone ولا تملك authority producer. الـrelease CI يرفض الادعاء المؤهل عندما تتجاوز artifacts غير المؤهلة الحد. القاعدة لا تمنع التطوير الرقمي؛ تمنع تقديمه كدليل فيزيائي.»**

> **فصل v2 بين حقيقة المصدر ودرجة التحقق:** `source_evidence` سجل غير
> ترويجي يربط تقرير أصل البيانات وملفاتها ببصمات SHA-256، ويجوز وجوده مع
> `catalog_only`. أما `validation_evidence` فهو وحده الذي يدعم الانتقال على
> السلم أعلاه. وجود بيانات قطعة حقيقية أو قياسات جزئية لا يتحول تلقائياً
> إلى ادعاء CFD أو نفق أو HIL، وفي المقابل لا يجوز وصف artifact ذي
> `source_evidence` مقاس بأنه «وهمي» أو «ورقي بالكامل».

#### الـ 7 Validation Levels

| # | Level | المَعنى الفِعليّ | Evidence required |
|---|---|---|---|
| 1 | `catalog_only` | لا توجد حملة ترقية مكتملة؛ قد تكون القيم catalog/reference أو بيانات قطعة حقيقية وقياسات جزئية موثقة بـ`source_evidence` | YAML/JSON spec، ومع v2 تقرير مصدر وبصمات اختيارية لا تُرقّي المستوى |
| 2 | `cfd_validated` | aero مِن CFD run مُؤَكَّد (OpenFOAM/STAR-CCM+/إلخ) + mesh independence | CFD report + meshes + boundary conditions |
| 3 | `wind_tunnel_validated` | aero مَقيس في wind tunnel فِعليّ (subsonic/transonic/supersonic) + reference vehicle | tunnel run data + sting balance calibration + reference correlation |
| 4 | `pcb_fabricated` | board مَفصول + electrically verified + firmware boots | gerber files + ICT report + boot log + power tree measurement |
| 5 | `hil_bench_tested` | flight binary runs on real board with sensor stubs/replay + actuator loop closed | HIL test report + actuator command/response traces + WCET measurement |
| 6 | `sub_scale_flown` | sub-scale test article طار (typically 1/4 - 1/8 scale) | flight log + telemetry + recovery state + post-flight inspection |
| 7 | `full_scale_flown` | full-scale prototype طار successfully (apogee reached، recovery، telemetry intact) | full mission log + range safety record + post-flight analysis report |

#### الـ 6 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Vehicle/Board/Aero/Sensor/Actuator artifact في DAL ≥ B | يَحمِل `physical_validation_level: <enum>` field صَريح (default: `catalog_only` — لا silent assumption أَنّ الـ artifact مُختَبَر) + `validation_evidence: {report_path, performed_at, performed_by, environment}` block لِأَيّ level ≥ 2 |
| Vehicle draft sign (`vehicles.sign`) | يَفحَص الـ minimum level، لكن فرق المستوى **لـartifact مسجّل** تحذير غير حاجب يُكتب في server log وفي approval audit notes بصيغة `physicalValidationAdvisory=[current<required]`. الـartifact غير المسجّل يبقى حاجبًا؛ ولا يغيّر التحذير مستوى السجل أو يحوّل المحاكاة إلى دليل فيزيائي |
| Downstream flight authority البديلة | عند وجودها فعلياً تفحص الحد الأدنى: DAL-C ≥ cfd_validated، DAL-B ≥ wind_tunnel_validated، DAL-A sign ≥ pcb_fabricated، DAL-A release ≥ hil_bench_tested. لا يوجد هذا producer في Phase 0B؛ tombstones لا تُعد إنفاذاً. |
| Field deployment (flash إلى real board لِـ field test) | يَتَطَلَّب `physical_validation_level == full_scale_flown` (level 7) لِكُلّ artifact في الـ chain (vehicle + board + active aero + active sensors + active actuators). الـ Rule #87 chain integrity يَنسَّق مَع Rule #95 لِيَفحَص الـ 6-link chain + 5-artifact validation matrix مَعاً |
| Release-gate (J-RX.Y.0 tag) | يَرفُض الـ release لَو > 50% مِن الـ signed artifacts عَلى `catalog_only` — هذا alarm يَجبُر الـ ladder progression بَدَل ما يَبقى schedule كَلام |
| ادّعاء «artifact X مُختَبَر» في أَيّ session closure note | يَتَطَلَّب citation صَريح لِـ `validation_evidence.report_path` + تَحديث الـ enum مِن الـ level السابِق إلى الجَديد + entry في `MOCK_DEBT.yaml::physical_validation_pending` يَنسَخ بَعدها (الـ migration to higher level) |

#### الـ 4 أَنماط مَحظورَة

```yaml
# ❌ النَمَط 1: artifact بِدون physical_validation_level field (founding pattern لِكُلّ 38 rocket + 4 board)
# rocket_properties.yaml
schema_version: {major: 2, minor: 0}
meta:
 id: aim9_lite
 family: tactical
geometry: {...}
# ← لا physical_validation_level field — silent assumption «مَوجود فيزيائياً»

# ❌ النَمَط 2 (مثال تاريخي، producer محذوف): DAL-A sign لِـ artifact عَلى catalog_only
# burn.py::sign_burn
def sign_burn(req):
 burn = _store.get(req.burn_id)
 # ← لا فَحص لِـ physical_validation_level
 burn.signed_hash = compute_manifest_hash(...) # ← يُوَقِّع DAL-A عَلى vehicle بلا campaign evidence مؤهّل

# ❌ النَمَط 3: level promotion بِدون evidence
# rocket_properties.yaml
physical_validation_level: wind_tunnel_validated # ← غُيِّر يَدَوياً
# لَكِنّ لا validation_evidence block + لا entry في PHYSICAL_VALIDATION_LEVELS.yaml history
# → claim بِدون proof = false promotion = Rule #95 violation أَخطَر مِن catalog_only الصَريح

# ❌ النَمَط 4: synthetic aero يَتَنَكَّر كَ wind_tunnel
# aero_coeffs.csv (generated by tools/synthesize_aero.py)
physical_validation_level: cfd_validated # ← الـ CSV synthetic، الـ tool name يَكذِب
# الـ true level = catalog_only (synthetic = paper spec + heuristic، لَيس CFD run)
```

#### الـ 4 أَنماط مَسموحَة

```yaml
# ✅ النَمَط 1: explicit catalog_only مَع acknowledgment
# rocket_properties.yaml (الحالَة الحاليَّة لِكُلّ 38 rocket — مُؤَقَّتاً)
schema_version: {major: 2, minor: 0}
meta:
 id: aim9_lite
 family: tactical
physical_validation_level: catalog_only # ← صَريح
validation_evidence: null
mock_debt_entry: physical-validation-aim9-pending # ← tracked في MOCK_DEBT
# الـ DAL-D sign يُسمَح، DAL-A sign يُرفَض

# ✅ النَمَط 2: promoted level مَع evidence chain
physical_validation_level: wind_tunnel_validated
validation_evidence:
 report_path: docs/validation/aim9_lite/wind_tunnel_2026_q3.pdf
 performed_at: 2026-09-15
 performed_by: "team-aero@jihad"
 environment:
 tunnel: "NASA Glenn 8x6"
 mach_range: [0.3, 2.5]
 reynolds: 1.2e7
 reference_vehicle: "aim9_lite_subscale_v3"
 calibration: "sting balance #SB-4421 calibrated 2026-09-10"
# الـ DAL-B sign يُسمَح، DAL-A sign يُرفَض (مازال يَحتاج pcb_fabricated)

# ✅ النَمَط 3: full ladder progression لِـ DAL-A release-ready vehicle
physical_validation_level: hil_bench_tested
validation_history:
 - level: cfd_validated
 promoted_at: 2026-08-12
 report: docs/validation/qabthah1/cfd_2026_q3.pdf
 - level: wind_tunnel_validated
 promoted_at: 2026-09-15
 report: docs/validation/qabthah1/wind_tunnel_2026_q3.pdf
 - level: pcb_fabricated
 promoted_at: 2026-10-22
 report: docs/validation/qabthah1/pcb_rev_a_ict.pdf
 - level: hil_bench_tested
 promoted_at: 2026-11-04
 report: docs/validation/qabthah1/hil_bench_run_47.pdf
# الـ DAL-A sign + release يُسمَح، field deployment يَحتاج full_scale_flown

# ✅ النَمَط 4: synthetic aero مُعَلَّم صَراحَةً (cross-reference Rule #34)
# aero_coeffs.csv metadata sidecar
physical_validation_level: catalog_only
aero_source: synthetic
generator: tools/synthesize_aero.py
generator_inputs:
 reference_vehicle: aim9_lite
 reference_data: docs/references/AIM-9X-aero-public.pdf
 heuristic_basis: "Barrowman + DATCOM rule-of-thumb"
declared_error_budget_pct: 35 # honest about the gap
approximation_registry_entry: aero_synthetic_aim9_lite # Rule #34 cross-reference
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| Sign DAL-A burn لِـ vehicle بِـ `physical_validation_level: catalog_only` | يَرفَع HTTP 422 + يُسَمّي الـ required level (pcb_fabricated) + remediation | الـ certification chain تَختِم عَلى catalog state غير مؤهّل كَأنَّه release-qualified |
| `physical_validation_level: wind_tunnel_validated` بِدون `validation_evidence` block | الـ enum + الـ evidence atomic — كِلاهُما أَو لا واحِد منهما | promotion بِدون evidence = lying المُفَتِّش |
| `aero_coeffs.csv` synthetic مُعَلَّم كَ wind_tunnel_validated | اِبقَ عَلى catalog_only + علّم `aero_source: synthetic` صَراحَةً | الـ source-of-truth يَكذِب → كُلّ controller tuned عَلى الـ aero مَبنيّ على lie |
| Board `status: production` لَكِنّ `physical_validation_level: catalog_only` | الـ `status` field (workflow) ≠ `physical_validation_level` (reality) — كِلاهُما يُحرَس مَع cross-check | الـ status حالياً يَخلِط الاثنَيْن — Pixhawk-6X status: production لَكِنّ JIHAD لَم يَفصل واحِد |
| Release-gate يَمُرّ بِينَما 80% مِن الـ catalog عَلى catalog_only | الـ release-gate يَفشَل + يَطلُب الـ wider promotion sweep | الـ alarm يَجبُر الـ ladder progression بَدَل ما يَبقى deferred |
| Migration session تَدَّعي «promoted to wind_tunnel_validated» بِدون citation | يَتَطَلَّب `report_path` + `performed_at` + `performed_by` + `environment` فَيلز في الـ closure note | session closure note بِدون citation = unverifiable claim |

#### Pattern Reference (لِلتَقليد)

> الـ instance الحَيّ السلطوي هو `docs/system/PHYSICAL_VALIDATION_LEVELS.yaml`، ويَستهلكه نفس العقد في أدوات CI ومسارات السلطة وقت التشغيل.

- **Sibling pattern (Rule #67 provenance)**: `@/home/yoga/FULL/m13/py_glue/m13_py/server/vehicles.py::sign_vehicle` — يُمَرَّر `SignManifest` يَحمِل `catalog_snapshot` + `build_environment`. Rule #95 يُضيف parallel block `validation_snapshot` يَحمِل `physical_validation_level` + `validation_evidence` مِن الـ vehicle record وقت التَوقيع
- **Sibling pattern (Rule #18 derive-don't-declare)**: `@/home/yoga/FULL/m13/web/public/data/rocket_models/Qabthah1/rocket_properties.yaml::stability` — `derived: true` + `derived_at` + `derived_from` block. Rule #95 يَتبَع نَفس الـ pattern لَكِنّ مَع `validation_evidence` بَدَل `derived_from` (الـ validation external، لَيست derived)
- **الحارس الحَيّ**: `tools/check_physical_validation_level.py --check` يَفرِض اكتمال vehicle/board registry، صحة الدليل والتاريخ، واستدعاء `vehicles.sign` للعقد بوضع `advisory`. لا يسجّل missions.lock أو burn/cert-pack كسلطة طيران؛ blocking enforcement ينتقل إلى release/hardware producer البديل عند بنائه. وأيّ تقرير يحوي `Immutable source snapshot` يُربَط بمسارات وبصمات `GOZ_ASSET_DISPOSITION.yaml`، مع فحص بايتات donor نفسها عندما تكون موجودة محلياً، ومطابقة مستوى الدليل لمستوى السجل. الوضع `--release` يَرفُض نسبة `catalog_only` الأكبر من 50%.

#### Scope

تَنطَبِق على كُلّ artifact في DAL ≥ B يُمَثِّل assumption عَن الواقِع المادّيّ:
- **Vehicles**: كُلّ `web/public/data/rocket_models/<id>/rocket_properties.yaml` (37 instance حالياً، كُلُّها catalog_only)
- **Boards**: كُلّ `embedded/boards/<id>/board.yaml` (4 instances: badr3-h753 + micoair-h743 + mpilot-h753 + pixhawk-6x؛ mpilot-h753 على `pcb_fabricated` والبقية `catalog_only`)
- **Aero data**: كُلّ `<rocket>/aero_coeffs.csv` + `damping_coeffs.csv` + `fin_deflection_coeffs.csv` + `roll_aero_coeffs.csv` + `ca_3d_coeffs_motor_{on,off}.csv` (~190 CSV حالياً، الغالِبيَّة synthetic)
- **Propulsion data**: كُلّ `<rocket>/thrust_curve.csv` (37 instance، الغالِبيَّة synthetic)
- **Sensor models**: `core_cpp/src/sim/sensor_models/{imu,gps,mag,baro,pitot}_model.cpp` (الـ Gaussian noise assumptions — Allan-variance غَير مُقاس)
- **Actuator models**: `core_cpp/src/dynamics/actuator.cpp` (الـ 2nd-order model — لَيس مُقاس عَلى servo حَقيقيّ)
- **Drivers**: كُلّ `embedded/drivers/<type>/<chip>/<chip>_driver.cpp` (الـ register maps مَن datasheet — لَيست electrically verified عَلى الـ JIHAD board)

لا تَنطَبِق على:
- **Design-only modules** (`covariance_homing.cpp`، `stability_analyzer.cpp`، `eigenstructure_assignment.cpp` — لا تَطير)
- **DAL D pure UI** (theming، sidebar، dashboard chrome — لا physics)
- **Test fixtures** (intentional adversarial values)
- **Generated code** (`*_generated.{py,hpp,ts,cpp}` — derivatives)
- **Vendor 3rd-party deps** (`_deps/` — خارِج JIHAD scope)

#### Enforcement (مُعدّل 2026-09-01)

> التفعيل البنيوي وبوابة release-tag حاجبان الآن. `vehicles.sign` تحذيري غير حاجب ومعلن لأنه authoring، ولا توجد في Phase 0B سلطة release/upload أمامية يمكن الادعاء بأنها تنفذ HTTP 422. عند بناء authority بديلة تُسجّل في `ENDPOINT_CONTRACTS` وتصبح blocking بلا environment bypass. تبقى release-tag gate محجوبة عند تجاوز نسبة `catalog_only` المسموحة.

- **J-R7.RULE95.1** (founding، هذا الـ session ✅): Rule #95 founded في AGENTS.md + F95 fault class + checklist question #86 + `docs/system/PHYSICAL_VALIDATION_LEVELS.yaml` registry skeleton + 38 MOCK_DEBT entries (one per rocket مَع `physical_validation_level: catalog_only` + `remove_by_session: TBD`)
- **J-R7.RULE95.2** (~6h): إضافَة `physical_validation_level` field إلى الـ Pydantic + TS schemas لِـ `VehicleRecord` + `BoardRecord` + Rule #14 schema parity check. الـ default = `catalog_only`، الـ field optional لِـ Rule #14 backward compat. الـ wire round-trip tested
- **J-R7.RULE95.3** (مُغلق 2026-07-31): `tools/check_physical_validation_level.py` حاجب في CI، و`tools/promote_validation_level.py` يَفرض تقريراً موجوداً وهوية المختبِر والبيئة والتاريخ التصاعدي والكتابة الذرية. تغطيهما 24 حالة Rule #59، ومنها source-lock path/hash/level وحالة المستودع الحي. التاريخ السلطوي الوحيد لبدء حجب API هو `2026-08-30` في السجل.
- **J-R7.RULE95.4** (جزئي): `vehicles.sign` موصول بوضع advisory. Mission lock تصميمي، وburn/cert-pack forward paths محتواة. الإكمال ينتظر release/hardware authority البديلة وربطها كـblocking مع `validation_snapshot`؛ لذلك لا تُدّعى أربعة حراس فعّالة.

#### العَلاقَة بِالـ rules الأُخرى

| Rule | كَيف يَتَكامَل مَع #95 |
|---|---|
| **#5** Vertical Slice (ladder rungs) | #5 يَعرِف الـ rungs بِنيَوياً (sim → instrumented-host → HIL → field). #95 يَفرِض الـ physical_validation_level عَلى كُلّ artifact داخِل الـ rung — رَبط الـ ladder بِـ per-artifact accountability |
| **#19** Industry Baseline | #19 يَستَخدِم paper figures (published simulations + textbook plots). #95 يَستَخدِم physical tests (wind tunnel + fab + HIL + flight). الاثنان مَعاً = «الـ implementation يُطابِق الـ industry math + الـ physics measurement» |
| **#34** Approximation Fidelity | #34 يَحرُس الـ approximations بِـ `truth_source` + `declared_error_budget`. الـ synthetic aero في catalog يَتبَع Rule #34. #95 يَفرِض أَنّ الـ Rule #34 entries مَع `aero_source: synthetic` تَبقى عَلى `physical_validation_level: catalog_only` — لا promotion claims false |
| **#67** Artifact Provenance | #67 يَحرُس الـ `signed_hash` يُغَطّي الـ catalog snapshot + build environment. Rule #95 يُضيف parallel `validation_snapshot` يَحمِل الـ physical_validation_level وقت التَوقيع — re-validate الـ chain يَكشِف لَو الـ artifact promoted بَعد التَوقيع |
| **#68** Source-of-Truth Integrity | #68 يَحرُس الـ catalog files مِن tampering. #95 يَحرُس أَنّ الـ catalog يَصِف artifact validated — الاثنان مَعاً = «الـ catalog صَحيح + يَصِف شَيئاً حَقيقياً» |
| **#87** Pipeline E2E Chain Integrity | في Phase 0B لا توجد release chain فعالة؛ #87 يحرس الاحتواء. عند بناء السلسلة البديلة، #95 يضيف 5-artifact validation matrix (vehicle + board + aero + sensors + actuators) عند authority boundary الحقيقية. |
| **#7** Mock Debt | الـ `MOCK_DEBT.yaml::physical_validation_pending` يَتتبّع ترقية 37 rockets + 4 boards — الـ debt مُسَجَّل صَراحَةً، والـ Rule #60 advisory sunset يَحرُس الموعد |
| **#11** Session Closure | session promotes artifact يَتَطَلَّب closure note يَحوي `validation_evidence.report_path` citation — لا silent promotion |
| **#58** Rule-system Self-Audit | **Rule #95 هو founding instance خامِس-عَشَر لِـ Rule #58** بَعد cascade #66-#94. الـ pattern: كُلّ rule جَديدَة تَكشِف بُعد جَديد كانَت الـ rules السابِقَة تَفتَرِضه silently. Rule #95 يَفتَرِض «الـ catalog يَصِف artifact حَقيقيّ» — هذا الافتِراض نَفسه يَحتاج حِراسَة. **الـ unique meta-quality**: هذه أَوَّل rule تَأتي مِن سُؤال «ما الَّذي لَن نَكتَشِفه بَعد عام؟» بَدَل «ما الَّذي اكتَشَفناه اليَوم» — proactive بَدَل reactive، الـ rule تَسبِق الـ defect |
| **#60** Advisory Sunset | `blocking_from: 2026-08-30` هو التاريخ السلطوي للسياقات الحاجبة؛ الحارس runtime يَقارنه مباشرةً ولا يَقبل environment bypass. `vehicles.sign` استثناء authoring صريح تحذيري، وليس waiver خفيًا أو environment bypass. بوابة release debt حاجبة قبل ذلك التاريخ أيضاً. |
| **#94** Operator Decision-Support | #94 يَحرُس الـ operator يَستَطيع إنجاز مَهمَّته في الـ UI. #95 يَحرُس الـ artifact الَّذي الـ operator يَختاره يَصِف شَيئاً حَقيقياً. الاثنان مَعاً = «الـ operator يَختار consciously + الـ choice مَربوطَة بِواقِع» |

#### F95 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F95 | Reality Gap — sim-only certification chain (الـ 94 قاعِدَة كُلُّها تَحرُس الـ digital envelope: code ↔ schema ↔ runtime ↔ chain ↔ operator ↔ UX. صِفر قاعِدَة تَحرُس الـ digital envelope ↔ physical reality. الـ catalog يَحوي 38 rocket + 4 board، كُلُّها بِدون physical_validation_level field، تُعتَبَر «ready لِلـ sign» في كُلّ الـ DAL paths. الـ aero CSVs غالِبيَّتها synthetic لَكِنّ مُعَلَّمَة كَ valid catalog data. الـ Pixhawk-6X status: production في الـ catalog لَكِنّ JIHAD لَم يَفصل واحِد. الـ Rule #5 ladder rung 1 (sim only) مَقبول كَ default، لا alarm يَحسُب «كَم signed artifact عَلى rung 1». بَعد 12 شَهراً مِن العَمَل: 200 signed mission + 200 cert_pack + 0 hardware hour. الـ trigger الخارِجيّ (DO-178C audit، insurance، first range slot، procurement reviewer) يَكشِف أَنّ كُلّ الـ chain مَبنيَّة عَلى assumptions غَير مُؤَكَّدَة فيزيائياً. wind tunnel run يُؤَكِّد aero خاطئ بِـ 35%، PCB fab يَكشِف pin errors في badr3-h753، first HIL bench يَكشِف controller يُشبِع عَلى q_dyn 30% أَعلى مِن sim، first field flight يَكشِف EKF يَتَباعَد بَعد 4s. كُلّ 200 signed cert يَفقُد قيمَتها لِأنّ الـ underlying model proven wrong. recovery = 6 أَشهُر مِن CFD + tunnel + fab + HIL + re-sign كُلّ الـ chain. الـ Rule #19 (industry baseline) لا يَكشِفه — يَستَخدِم paper figures لا physical tests. الـ Rule #34 (approximation fidelity) لا يَكشِفه — الـ "truth source" هو sim آخَر. الـ Rule #67/#68/#92 (catalog integrity + provenance) لا تَكشِفه — تَحرُس الـ content، لا validity. كُلّ الـ 94 قاعِدَة structural/behavioral/temporal/semantic — لا physical. فِئَة كامِلَة (sim-reality validation) خارِجَة عَن الـ rule system رَغم 94 قاعِدَة) | Rule #95 `physical_validation_level: enum` field (7 levels) عَلى كُلّ Vehicle/Board/Aero/Sensor/Actuator artifact في DAL ≥ B + `validation_evidence: {report_path, performed_at, performed_by, environment}` block لِأَيّ level ≥ 2 + `docs/system/PHYSICAL_VALIDATION_LEVELS.yaml` registry (canonical catalog + history per artifact) + sign endpoints يَفحَصون الـ minimum level لِلـ DAL (DAL-C ≥ cfd، DAL-B ≥ wind_tunnel، DAL-A sign ≥ pcb_fabricated، DAL-A release ≥ hil_bench، field ≥ full_scale_flown) — rejection = HTTP 422 مَع Rule #95 envelope + release-gate يَرفُض الـ release لَو > 50% مِن الـ signed artifacts عَلى catalog_only + `tools/check_physical_validation_level.py` structural CI gate + hard API activation في 2026-08-30 + `tools/promote_validation_level.py` helper لِلـ migration (يَفرِض evidence block + يَكتُب history) + `MOCK_DEBT.yaml::physical_validation_pending` لِـ 37 rockets + 4 boards + cross-reference Rules #5 ladder rungs + #19 industry baseline + #34 approximation fidelity + #67 artifact provenance + #87 chain integrity + #94 operator decision-support + 7-level taxonomy (catalog_only → cfd_validated → wind_tunnel_validated → pcb_fabricated → hil_bench_tested → sub_scale_flown → full_scale_flown) |

> **تعديل حاكم 2026-09-01:** وصف الـF95 أعلاه يحفظ سياق التأسيس التاريخي. في العقد الحالي، `vehicles.sign` يقيّم المستوى ويسجل advisory دائمًا ولا يرفض التوقيع؛ أما بوابات السلطة اللاحقة فتحتفظ بالرفض HTTP 422. لا يُفهم توقيع المركبة على أنه شهادة تحقق فيزيائي.

#### السُؤال 86 في الـ checklist

> السؤال أدناه محفوظ بصيغته التاريخية. الأسماء `missions.lock` / `burn.sign` /
> `cert_pack.release` ليست surfaces حاجبة حالية ولا يجوز للبوابة طلبها؛ الموجود
> فعلياً هو `vehicles.sign` بوضع `failure_mode="advisory"`. أي سياق حاجب لاحق
> يدخل القائمة فقط مع producer فعلي واختبار endpoint.

**Physical Validation Provenance (Rule #95)** — هَل كُلّ Vehicle/Board/Aero/Sensor/Actuator artifact في DAL ≥ B يَحمِل `physical_validation_level: <enum>` field صَريح (لَيس missing field يَعني ضِمنياً catalog_only)؟ هَل أَيّ artifact على `physical_validation_level >= cfd_validated` بِدون `validation_evidence: {report_path, performed_at, performed_by, environment}` block (false promotion = lying to المُفَتِّش)؟ هَل أَيّ aero CSV synthetic (مُوَلَّد بِـ `tools/synthesize_aero.py` أَو heuristic) مُعَلَّم كَ level > catalog_only (الـ source-of-truth يَكذِب → كُلّ controller tuned عَلى lie)؟ هَل الـ sign endpoints (vehicles.sign + missions.lock + burn.sign + cert_pack.release) تَفحَص الـ minimum level لِلـ DAL: DAL-C ≥ cfd_validated، DAL-B ≥ wind_tunnel_validated، DAL-A sign ≥ pcb_fabricated، DAL-A release ≥ hil_bench_tested، field deployment ≥ full_scale_flown؟ هَل الـ rejection HTTP 422 يَحوي Rule #95 envelope (`artifact_id`، `current_level`، `required_level`، `dal`، `remediation`)؟ هَل الـ release-gate يَفشَل لَو > 50% مِن الـ signed artifacts عَلى catalog_only؟ هَل أَيّ session تَدَّعي «promoted artifact X to level Y» بِدون citation لِـ `validation_evidence.report_path` في الـ closure note (silent promotion = Rule #11 + Rule #95 violation)؟ هَل الـ board status field (`production`/`draft`) مَفصول عَن `physical_validation_level` (الـ status workflow، الـ level reality — Pixhawk-6X status: production لَكِنّ JIHAD physical_validation_level: catalog_only لِأنّ JIHAD لَم يَفصل واحِد)؟ هَل `tools/check_physical_validation_level.py` يَجتاز؟ هَل `docs/system/PHYSICAL_VALIDATION_LEVELS.yaml` registry up-to-date مَع 37 rocket + 4 boards؟ السُؤال الحاسِم: «لَو سَأَلَ المُفَتِّش الخارِجيّ غَداً «أَرني الـ artifact الَّذي يَدَّعي هذا الـ signed cert pack أَنّه validated فيزيائياً»، هَل أَستَطيع أن أُحضِر wind tunnel report أَو PCB fab record أَو HIL log أَو flight log، أَم سَأَقول «الـ artifact في الـ catalog وَ مَر مِن CI»؟»

#### السياق التاريخيّ

> اُنظُر `docs/system/RULES_HISTORY.md#rule-95` لِسياق التَأسيس + الـ founding instance + الـ timeline التاريخيّ.

---
