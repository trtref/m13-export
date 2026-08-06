> Rule #46 — Scheduled Gains Discipline
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #46 — Scheduled Gains Discipline

> أُسِّسَت كَ **proposal** في **J-GS.6.5 (2026-06-02)** بَعد إغلاق المرحلة الوَثائِقيَّة مِن خطّة جَدوَلَة المكاسِب (السِجلّ التاريخيّ في `docs/GAIN_SCHEDULING_CLOSURE_REPORT.md`؛ ملَفّ الخطّة الأصليّ `GAIN_SCHEDULING_PLAN.md` أُزيلَ بَعد الإغلاق).
>
> **رُسمياً اعتُمِدَت في J-R-CTRL-1 (2026-06-02)** — جَلسَة F-CTRL-1 closure أَضافَت الواجِهَة الموحَّدَة `set_schedule(IGainScheduler const&)` لِـ 7 مِن الـ 10 controllers الَّتي تَنقُصها (3 فَقَط — `lqr`، `three-loop`، `h-infinity` — كانَت قَد وَصَلَت إلى الواجِهَة عَبر J-GS.1.6)؛ مِنها 5 `declared_but_scalar` (تَستَلِم الجَدوَل + warn-once بَدون تَوصيل التِك بَعد) و 2 `supports_scheduling=false` (تَرفُض بِصَوت مَسموع). الـ 5 follow-ups (`J-R-CTRL-1-WIRE-{pid-cascade,indi,smc,linear-mpc,adaptive-l1}`) مُسَجَّلَة في `MOCK_DEBT.yaml::controller-scheduling-*-wire-pending` لِربط الـ scheduler بِجَدوَل الـ tick. الـ CI gate `tools/check_scheduling_support.py` advisory حَتّى تَهبِط الـ 5 sessions، ثُمّ blocking.
>
> القَواعِد السابِقَة (#1 backend-first، #16 runtime-reach، #36 output-provenance) تَحرُس **هَل الواجِهَة مَوصولَة**؛ Rule #46 تَفرِض **هَل الـ controller يَملِك واجِهَة الجَدوَلَة أصلاً**. controller بِدون `set_schedule` يَترُك `gain_table.bin` المُولَّد بَواسطة `tools/build_gain_schedule.py` يَتيماً بِالكامِل (F12) — الـ wizard's "Gain Schedule" tab يُعَطَّل بِصَمت (F30 fabricated UI state).

#### القاعِدَة في سَطر واحِد

> **«كُلّ controller DAL ≥ B (LQR، three-loop، H∞، LinearMPC، SMC، PID-cascade، INDI، Adaptive-L1، NMPC، Autothrottle) يَجِب أن يُعلِن `set_schedule(IGainScheduler const&)` interface صَريحَة + `supports_scheduling: {true \| declared_but_scalar \| false \| classical_and_q_normalised}` في `MDB.yaml::algorithms.<id>`. الـ silent drop (لا واجِهَة + لا تَصريح) = blocker. الـ `declared_but_scalar` يَستَلِم الجَدوَل + يُصدِر warn-once بِدون تَوصيل التِك (الـ wire-through follow-up مُسَجَّل في `MOCK_DEBT.yaml`). الـ `false` يَرفُض غَير الفارِغ بِصَوت مَسموع (لا exception — الـ catalog قَد يَستَدعي عِندَ الـ boot، crash = أَسوَأ مِن audit log).»**

#### الـ 5 شُروط الإلزاميَّة

| الحالة | السُلوك |
|---|---|
| Controller جَديد يُضاف إلى `core_cpp/include/jihad/gnc/` | يُعلِن `set_schedule(IGainScheduler const&)` method (في الـ public surface — الواجِهَة الموحَّدَة الَّتي يَفحَصها `check_scheduling_support.py`) + entry في `MDB.yaml::algorithms.<id>.supports_scheduling` بأحد الـ 4 قِيَم المَسموحَة |
| Controller existing يَدعَم scheduling (J-GS.1.6 closure: LQR + three-loop + H∞) | gain table في `recommended_gnc.control.gain_table` تَعمَل عَبر الـ per-family `set_schedule(<Concrete>)` overload — لا scalar override يَتَجاوَزها بِصَمت (Rule #16 runtime-reach + Rule #36 output-provenance). `supports_scheduling: true` (أَو `classical_and_q_normalised` لِـ three-loop الَّذي يَدعَم كِلا الـ flavours) |
| Controller يَستَلِم الواجِهَة الموحَّدَة لَكِنّ التَوصيل لِلتِك مُؤَجَّل (J-R-CTRL-1 closure: 5 controllers) | `supports_scheduling: declared_but_scalar` + الـ `set_schedule()` يَخزِن `(kind, anchor_count)` + يَستَدعي `scheduler_stash::emit_stash_warning()` مَرَّة واحِدَة + الـ `compute()` يَستَخدِم scalar baseline بَلا تَغيير (Rule #20 bit-exact) + entry في `MOCK_DEBT.yaml::controller-scheduling-<id>-wire-pending` مَع `remove_by_session: J-R-CTRL-1-WIRE-<id>` |
| Controller بِنية الـ algorithm لا تَدعَم scheduling (NMPC يَحُلّ الـ trajectory كاملَة كُلّ tick، Autothrottle plant-IS-Mach) | `supports_scheduling: false` + الـ `set_schedule()` يَستَدعي `scheduler_stash::emit_reject_warning()` على غَير الفارِغ + يَرجِع بِدون throw (لِأنّ الـ catalog قَد يَستَدعي عِندَ الـ boot — crash = أَسوَأ مِن audit log) + الفارِغ (`NoOpScheduler`) يُقبَل كَ no-op لِتَوحيد الـ test path |
| ادّعاء «session complete» يَلمِس controller header في `core_cpp/include/jihad/gnc/` | الـ closure note يُؤَكِّد: «الـ controller الجَديد/المُعَدَّل يَدعَم `set_schedule(IGainScheduler const&)` + `MDB.yaml::supports_scheduling` مُحَدَّث + `check_scheduling_support.py` يَجتاز» |

#### الـ 4 أَنماط مَحظورَة

```cpp
// ❌ النَمَط 1: hardcoded scalar gain بِدون واجِهَة جَدوَلَة
class FooController : public AutopilotBackend {
public:
  ControlCmd compute(const NavState& nav, ...) override {
    return apply_gain(0.5, error);  // ← scalar hardcoded، لا scheduler
  }
};
// ↑ لا `set_schedule()` ⇒ user's gain_table.bin orphaned (F12)
// ↑ wizard's "Gain Schedule" tab disabled silently (F30)

// ❌ النَمَط 2: واجِهَة set_schedule مَوجودَة لَكِنّ بِدون MDB declaration
class BarController {
public:
  void set_schedule(const SomeScheduler&) { /* stash */ }  // ← interface OK
};
// MDB.yaml::algorithms.bar:
//   (no supports_scheduling field)  ← ⇒ tooling can't tell wire-status
//                                       (the 5 declared_but_scalar
//                                        controllers must be tracked
//                                        in MOCK_DEBT for the
//                                        J-R-CTRL-1-WIRE-* follow-ups)

// ❌ النَمَط 3: throwing reject على `supports_scheduling=false`
void NmpcController::set_schedule(const IGainScheduler& s) noexcept {
  if (s.anchor_count() > 0) {
    throw std::runtime_error("nmpc does not support scheduling");
  }
}
// ↑ catalog wiring قد يَستَدعي set_schedule عِندَ الـ boot على
//   صاروخ مُهَيّأ خَطَأً لِـ gain table + nmpc controller —
//   throwing = crash الـ run pipeline على config bug. الصَحيح:
//   audit log (stderr) + return بِدون throw.

// ❌ النَمَط 4: declared_but_scalar بِدون warn-once
void PidController::set_schedule(const IGainScheduler&) noexcept {
  // (no stash_warning_emitted_ guard)
  // (no emit_stash_warning call)
  // (no MOCK_DEBT entry)
}
// ↑ silent stash drop = نَفس الـ F12 الَّذي Rule #46 يُحاوِل إغلاقَه.
//   الـ stash-and-warn هو نُسخَة Rule #13 fail-loud مِن "scheduling
//   accepted but not yet wired".
```

#### الـ 4 أَنماط مَسموحَة

```cpp
// ✅ النَمَط 1: supports_scheduling=true — per-family concrete scheduler
class LqrController : public AutopilotBackend {
public:
  void set_schedule(LqrScheduler2D s) noexcept {
    scheduler_ = std::move(s);
    scheduling_active_ = !s.anchors().empty();
  }
  ControlCmd compute(const NavState& nav, ...) override {
    const auto K = scheduling_active_
      ? scheduler_.gain_at(nav.air_data.mach, nav.air_data.altitude_m)
      : K_static_;
    return apply_gain_matrix(K, build_state_error(nav));
  }
private:
  LqrScheduler2D scheduler_;
  bool scheduling_active_ = false;
};
// MDB.yaml::algorithms.lqr.supports_scheduling: true

// ✅ النَمَط 2: declared_but_scalar — uniform interface + stash + warn-once
class PIDCascadeAutopilot : public AutopilotBackend {
public:
  void set_schedule(const IGainScheduler& s) noexcept {
    if (s.anchor_count() > 0) {
      if (!stash_warning_emitted_) {
        scheduler_stash::emit_stash_warning(name(), s);
        stash_warning_emitted_ = true;
      }
      stash_kind_ = s.kind();
      stash_anchor_count_ = s.anchor_count();
    } else {
      stash_kind_ = "";
      stash_anchor_count_ = 0;
    }
  }
  ControlCmd compute(const NavState& nav, ...) override {
    // declared_but_scalar contract: compute() ignores the stash slot
    // until J-R-CTRL-1-WIRE-pid-cascade lands. Bit-exact backward
    // compat (Rule #20).
    return cascade_pid_apply(p_, nav);
  }
private:
  const char* stash_kind_ = "";
  int stash_anchor_count_ = 0;
  bool stash_warning_emitted_ = false;
};
// MDB.yaml::algorithms.pid-cascade.supports_scheduling: declared_but_scalar
// MOCK_DEBT.yaml::controller-scheduling-pid-cascade-wire-pending
//   remove_by_session: J-R-CTRL-1-WIRE-pid-cascade

// ✅ النَمَط 3: supports_scheduling=false — reject loudly, never throw
class NonlinearMpcController : public AutopilotBackend {
public:
  void set_schedule(const IGainScheduler& s) noexcept {
    if (s.anchor_count() > 0) {
      scheduler_stash::emit_reject_warning(name(), s);
    }
    // Empty schedule (NoOpScheduler) is a silent no-op — keeps the
    // test path uniform with the 5 declared_but_scalar controllers.
  }
  // compute() unchanged — bit-exact backward compat (Rule #20).
};
// MDB.yaml::algorithms.nonlinear-mpc.supports_scheduling: false
// (rationale: NMPC re-solves the full QP each tick; a hand-rolled
//  K(M, h) would be discarded every SCP iteration.)

// ✅ النَمَط 4: NoOpScheduler — the disable idiom
class NoOpScheduler final : public IGainScheduler {
public:
  const char* kind() const noexcept override { return "noop"; }
  int anchor_count() const noexcept override { return 0; }
};
// Used by tests + the "disable" idiom on declared_but_scalar
// controllers: set_schedule(NoOpScheduler{}) clears the stash without
// emitting (mirrors LqrController::set_schedule(LqrScheduler2D{})
// semantics from J-GS.1.6).
```

#### Anti-patterns الَّتي تَكشِفُها

| ❌ خَطَأ | ✅ صَحيح | السَبَب |
|---|---|---|
| Controller header بِلا `set_schedule()` | يُضاف `set_schedule(const IGainScheduler&)` + MDB declaration | بِدون الواجِهَة، `gain_table.bin` orphan (F12) + wizard tab disabled (F30) |
| MDB entry بِلا `supports_scheduling` | يُضاف بأحد الـ 4 قِيَم | الـ tool لا يَستَطيع التَفريق بَين «wire pending» و «not applicable» |
| `declared_but_scalar` بِلا MOCK_DEBT entry | يُسَجَّل `controller-scheduling-<id>-wire-pending` مَع `remove_by_session: J-R-CTRL-1-WIRE-<id>` | بَدون tracking، الـ partial-wire يَصير silent debt (Rule #11 violation) |
| `false` يَرمي exception على install | `emit_reject_warning()` + return | الـ catalog قَد يَستَدعي عِندَ boot؛ throw = crash run pipeline |
| `declared_but_scalar` بِلا warn-once | `scheduler_stash::emit_stash_warning` + flag للحَفاظ على once | silent stash = F12 الَّذي Rule #46 يَمنَع |

#### Pattern Reference (لِلتَقليد)

- **Per-family concrete scheduler** (`supports_scheduling: true`): `@/home/yoga/FULL/m13/core_cpp/include/jihad/gnc/lqr_controller.hpp:226` — `LqrController::set_schedule(LqrScheduler2D)` (J-GS.1.6 closure). نَفس النَمَط لِـ `ThreeLoopAutopilot::set_schedule(ThreeLoopScheduler)` + `HInfController::set_schedule(HinfScheduler)` ([[nodiscard]] bool variant)
- **Uniform interface + stash-and-warn** (`declared_but_scalar`): `@/home/yoga/FULL/m13/core_cpp/src/gnc/control.cpp::PIDCascadeAutopilot::set_schedule` (J-R-CTRL-1 closure). نَفس النَمَط حَرفياً لِـ INDI + SMC + LinearMPC + L1Adaptive
- **Reject loudly** (`supports_scheduling: false`): `@/home/yoga/FULL/m13/core_cpp/src/gnc/nonlinear_mpc_controller.cpp::NonlinearMpcController::set_schedule` + `@/home/yoga/FULL/m13/core_cpp/src/gnc/autothrottle.cpp::Autothrottle::set_schedule`
- **`IGainScheduler` abstract interface + NoOpScheduler**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/gnc/gain_scheduler.hpp`
- **Stash-and-warn helper**: `@/home/yoga/FULL/m13/core_cpp/src/gnc/scheduler_stash.cpp` (mirrors `scheduler_deprecation.cpp` from J-GS.QNORM.F — same `std::fputs(stderr)` sink until J-R7.33.2 structured_logger lands)
- **CI gate**: `@/home/yoga/FULL/m13/tools/check_scheduling_support.py`
- **MDB declarations**: `@/home/yoga/FULL/m13/docs/system/MDB.yaml` (8 `algorithms` rows under `kind: control` + comment block listing the 2 outliers nonlinear-mpc + autothrottle)
- **MOCK_DEBT follow-ups**: `@/home/yoga/FULL/m13/docs/system/MOCK_DEBT.yaml::controller-scheduling-*-wire-pending` (5 entries، one per `declared_but_scalar` controller)
- **Test suite**: `@/home/yoga/FULL/m13/core_cpp/tests/test_controllers_set_schedule.cpp` (42 tests total: 3 per controller × 7 + LQR/three-loop/H∞ legacy J-GS.1.6 + adversarial fixtures)

#### Scope

تَنطَبِق على:
- كُلّ controller header في `core_cpp/include/jihad/gnc/` المُسَجَّل في `CONTROLLER_HEADERS` في `tools/check_scheduling_support.py` (حالياً: lqr_controller.hpp، three_loop_autopilot.hpp، h_infinity_controller.hpp، control.hpp [PIDCascadeAutopilot]، indi_autopilot.hpp، sliding_mode_controller.hpp، linear_mpc_controller.hpp، l1_adaptive_controller.hpp، nonlinear_mpc_controller.hpp، autothrottle.hpp)
- كُلّ MDB entry تَحت `algorithms.<id>::kind: control` (8 rows حالياً) + الـ 2 outliers (nonlinear-mpc + autothrottle) المُوَثَّقَيْن في comment block في MDB.yaml

لا تَنطَبِق على:
- `PassthroughAutopilot` (no gains by design)
- `PhaseDrivenAutopilot` (composite — schedules its sub-backends via `AutopilotPhaseRange`، not a gain schedule)
- `AccelToAttitudeAutopilot` (translator، not a controller)
- design_only modules (Rule #6)
- DAL D / tools / tests

#### Enforcement (مُجَدوَل + هابِط)

- **`tools/check_scheduling_support.py`** ✅ **مَبنيّ J-R-CTRL-1 (2026-06-02)**:
  - يَفحَص كُلّ controller header في `CONTROLLER_HEADERS` لِوُجود `set_schedule()` declaration
  - يَفحَص كُلّ MDB entry يَحوي `kind: control` لِـ `supports_scheduling` field بأحد الـ 4 قِيَم
  - يَفحَص كُلّ `declared_but_scalar` لَه MOCK_DEBT entry بِـ `remove_by_session: J-R-CTRL-1-WIRE-*`
  - **ADVISORY** حَتّى الـ 5 wire-through sessions تَهبِط (`J-R-CTRL-1-WIRE-{pid-cascade, indi, smc, linear-mpc, adaptive-l1}`)؛ بَعد ذَلِك **BLOCKING**
  - wired في `.github/workflows/test.yml` بِـ `continue-on-error: true` + `--report` mode
- **`MDB.yaml::supports_scheduling`** — declarative field على كُلّ controller row
- **`MOCK_DEBT.yaml::controller-scheduling-*-wire-pending`** — 5 entries، one per `declared_but_scalar`، مَع `remove_by_session: J-R-CTRL-1-WIRE-<id>`
- **session closure note** يُؤَكِّد: «الـ controller الجَديد/المُعَدَّل يَدعَم `set_schedule(IGainScheduler const&)` + MDB.yaml تَحديث + check_scheduling_support.py يَجتاز»

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | العَلاقَة بِـ #46 |
|---|---|---|
| **#16** Runtime reachability | UI option → runtime consumer | #46 يَسُدّ السَبَب الجَذريّ: لا واجِهَة scheduler ⇒ orphaned gain_table.bin = F12 |
| **#36** Output provenance | KPI/badge مَربوط بِمَصدَر حَقيقيّ | #46 يَمنَع الـ wizard "Gain Schedule" tab مِن العَرض المُلفّق = F30 |
| **#20** Determinism | bit-exact backward compat | declared_but_scalar contract: compute() لا يَتَغَيَّر، الـ stash لِلـ diagnostic فَقَط |
| **#23** Reusability | shared helper بَدَل copy-paste | `scheduler_stash::emit_stash_warning` + `emit_reject_warning` يُستَخدَمان مِن 7 controllers |
| **#13** Fail-loud | الفَشَل يَخرُج بِصَوت | warn-once on stash، loud reject on supports_scheduling=false |
| **#26** Real-time bounded | لا I/O في tick body | الـ warning يَخرُج على install boundary فَقَط، لَيس داخِل compute() |

#### F46 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F46 | Controller-scheduling silent drop (controller DAL ≥ B بِدون واجِهَة `set_schedule(IGainScheduler const&)` صَريحَة ⇒ user's `gain_table.bin` المُولَّد بَواسطة `tools/build_gain_schedule.py` orphan بِالكامِل (Rule #16 F12 instance)، الـ wizard's "Gain Schedule" tab disabled silently (Rule #36 F30 instance)؛ OR — declared_but_scalar بِدون warn-once + MOCK_DEBT entry ⇒ نَفس النَمَط مَع indirection إضافي؛ OR — supports_scheduling=false يَرمي بَدَل reject ⇒ catalog wiring يَكسِر run pipeline على config bug؛ كُلّها silent failure modes الَّتي Rule #46 يَكشِفها machine-checked) | Rule #46 `tools/check_scheduling_support.py` (يَفحَص header set_schedule + MDB supports_scheduling + MOCK_DEBT tracking) + `MDB.yaml::algorithms.<id>.supports_scheduling` (declarative field بأحد الـ 4 قِيَم: true/declared_but_scalar/false/classical_and_q_normalised) + `MOCK_DEBT.yaml::controller-scheduling-<id>-wire-pending` (5 entries، one per declared_but_scalar) + `scheduler_stash::emit_stash_warning` + `emit_reject_warning` helpers (shared via Rule #23) + Section 6.1 HAL-style convention على controller family + session closure note |
