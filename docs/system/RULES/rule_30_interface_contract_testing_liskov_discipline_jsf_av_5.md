> Rule #30 — Interface Contract Testing (Liskov Discipline، JSF-AV §5)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #30 — Interface Contract Testing (Liskov Discipline، JSF-AV §5)

> أُسِّسَت **2026-05-22** بَعد قِراءَة JSF-AV §5 (Joint Strike Fighter C++ Coding Standards، AV Rules 219 + 220 + 221) + audit عَلى الـ inheritance hierarchies في JIHAD. الـ Rules السابِقَة تَفرِض tests لِكُلّ algorithm فَردياً (#5 e2e، #12 adversarial، #17 acceptance، #19 baseline). لَكِنّ **لا rule يَفرِض أَنّ كُلّ derived class مِن `IFoo` يَجتاز نَفس contract**. النَتيجَة: 42 derived class عَبر 5 base interfaces، **22 منها بِلا dedicated test** (~30% غَير مُغَطّى). أَيّ Liskov violation (NaN propagation، missing saturation، broken reset، wrong virtual call) يَختَبِئ حَتّى الـ field.

#### القاعِدَة في سَطر واحِد

> **«كُلّ class تَرِث مِن base interface في `core_cpp/include/jihad/` يَجِب أن تُسَجَّل في `TYPED_TEST_SUITE` لِـ contract الـ interface (`core_cpp/tests/interfaces/test_<interface>_contract.cpp`)، أَو في `INTERFACE_TEST_EXEMPTIONS.yaml` مَع `remove_by_session` صَريح. الـ derived بِلا registration = blocker. الـ contract يَفرِض الـ invariants (output finite، bounds، reset، determinism، adversarial input، naming) عَلى الـ N derived classes تَلقائياً عَبر template specialization.»**

#### الـ 5 Contracts المَوجودَة (J-R7.18.1-5)

| Contract | Base | Derived | Invariants | Tests |
|---|---|---|---|---|
| Navigation | `NavigationBackend` | 6 | 10 (quat norm، position bound، self-heal، determinism) | 64 pass + 2 skip |
| Autopilot | `AutopilotBackend` | 10 | 12 (output bound، saturation، standby zero، monotonicity) | 89 pass + 1 skip |
| Guidance | `GuidanceLaw` | 13 | 12 (accel bound، mode valid، missing target safe، determinism) | 126 pass |
| Allocator | `ActuatorAllocator` | 6 | 8 (fin bound، tvc bound، NaN gate، determinism) | 52 pass + 2 skip |
| ActuatorModel | `ActuatorModel` | 2 | 8 (size، saturation، rate limit، feedback، determinism) | 18 pass |
| **المَجموع** | **5 interfaces** | **37** | **50** | **349 + 5 skip** |

#### الـ 3 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Derived جَديد مِن `IFoo` يُضاف إلى `core_cpp/include/jihad/` | يَجِب إضافَة `MakeBackend<MyNew>` specialization + `MyNew` في الـ `using <Foo>Impls = ::testing::Types<...>` list في `test_<interface>_contract.cpp`. CI gate `tools/check_interface_test_coverage.py` يَرفُض الـ PR إذا لَم يَتِمّ |
| Derived لا يَستَطيع satisfy الـ contract (e.g. composite بِـ runtime injection غَير قابِل لِلـ stub) | يَجِب entry في `docs/system/INTERFACE_TEST_EXEMPTIONS.yaml` مَع `class`، `base`، `reason` (1-3 sentences)، `tracker` (MOCK_DEBT id أَو session)، `remove_by_session: J-RX.Y.Z` |
| Base interface جَديدَة تُضاف إلى الـ codebase | يَجِب إنشاء contract header في `core_cpp/include/jihad/<area>/contracts/<base>_contract.hpp` بِـ ≥ 5 invariants + `test_<base>_contract.cpp` بِـ TYPED_TEST + إضافَة tuple إلى `CONTRACTS` في `check_interface_test_coverage.py` |

#### الـ 4 أَنماط مَحظورَة

```cpp
// ❌ النَمَط 1: derived جَديد بِدون TYPED_TEST registration
class MyNewController : public AutopilotBackend {
    ControlCmd compute(...) override { /* ... */ }
};
// ← CI gate يَفشَل: missing from AutopilotBackendImpls

// ❌ النَمَط 2: derived مُسَجَّل لَكِنّ بِدون factory specialization
// using AutopilotBackendImpls = ::testing::Types<..., MyNew>;
// ← compile fails: MakeAutopilot<MyNew> not specialized

// ❌ النَمَط 3: contract test مَع plain TEST() بَدَل TYPED_TEST
TEST(MyNewControllerTest, OutputIsFinite) { /* duplicates contract test */ }
// ← Rule #23 reusability violation — write the invariant once, run on N derived

// ❌ النَمَط 4: exemption بِدون remove_by_session
exemptions:
  - class: PhaseDrivenAutopilot
    base: AutopilotBackend
    reason: "needs schedule + fallback"
// ← missing remove_by_session — exemption becomes silent debt
```

#### الـ 4 أَنماط مَسموحَة

```cpp
// ✅ النَمَط 1: derived + factory specialization + types list registration
class MyNewController : public AutopilotBackend { /* ... */ };
// In test_autopilot_backend_contract.cpp:
template <>
struct MakeAutopilot<MyNewController> {
    static std::unique_ptr<AutopilotBackend> make() {
        return std::make_unique<MyNewController>(MyNewControllerParams{});
    }
};
using AutopilotBackendImpls = ::testing::Types<..., MyNewController>;

// ✅ النَمَط 2: documented exemption مَع remove_by_session
exemptions:
  - class: ExperimentalQuantumController
    base: AutopilotBackend
    reason: "needs quantum oracle stub; deferred to J-R8.5 with QPU sim"
    tracker: "MOCK_DEBT::quantum-oracle-stub-pending"
    remove_by_session: J-R8.5.2

// ✅ النَمَط 3: TYPED_TEST adds new invariant for the whole hierarchy
TYPED_TEST(AutopilotBackendContract, NewInvariantOutputBoundedBy500) {
    /* applies to all 10 derived automatically */
}

// ✅ النَمَط 4: skip on derived-specific edge case with GTEST_SKIP + reason
TYPED_TEST(AutopilotBackendContract, NonZeroErrorProducesNonZeroResponse) {
    if (std::string(this->backend->name()) == "passthrough") {
        GTEST_SKIP() << "PassthroughAutopilot is zero-by-design";
    }
    /* rest of test */
}
```

#### Pattern Reference (لِلتَقليد)

- **Contract flagship**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/gnc/contracts/navigation_backend_contract.hpp:1-130` — 10 invariants + 7 helpers + 2 fixture makers، header-only، DAL D
- **TYPED_TEST suite**: `@/home/yoga/FULL/m13/core_cpp/tests/interfaces/test_navigation_backend_contract.cpp:50-110` — `MakeBackend<T>` traits + `TYPED_TEST_SUITE(NavigationBackendContract, NavigationBackendImpls)`
- **CI gate**: `@/home/yoga/FULL/m13/tools/check_interface_test_coverage.py` — regex AST grep + YAML exemption loader + clear error message + integrated في `tools/ci_summary.py::probe_rule30`
- **Findings closure**: Rule #30 audit (J-R7.18.1-5) discovered 4 real Rule #12 bugs (Kalman self-heal × 4 + Allocator NaN propagation × 4) + 1 σ=0 R-floor gap + 6 data drift cases — all closed via `MOCK_DEBT.yaml::{kalman-self-heal-pending, allocator-nan-propagation-debt, kalman-inner-zero-sigma-rfloor-gap, ...}`

#### Scope

تَنطَبِق على:
- كُلّ base interface في `core_cpp/include/jihad/gnc/` (NavigationBackend، AutopilotBackend، GuidanceLaw، ActuatorAllocator)
- كُلّ base interface في `core_cpp/include/jihad/dynamics/` (ActuatorModel، + future bases)
- HAL interfaces في `embedded/hal/I*.hpp` (planned extension via J-R7.18.6+ — contracts لِـ IIMU، IGPS، IBaro، إلخ)

لا تَنطَبِق على:
- **Single-implementation interfaces** (e.g. `IClockProbe` لَه implementation واحِد، `MockClock`) — no Liskov risk
- **DAL D modules** (UI، theming، dashboard) — contracts لا تَنطَبِق على code غَير flight-critical
- **Design-only modules** (`covariance_homing.cpp`، `stability_analyzer.cpp` — `CATEGORY: design_only`) — لا inheritance hierarchy في flight binary

#### Enforcement

- **CI gate** `tools/check_interface_test_coverage.py` (J-R7.18.6) — يُشَغَّل في pre-commit + CI، يَرفُض PRs بِـ derived classes جَديدَة بِلا registration
- **CI summary probe** `tools/ci_summary.py::probe_rule30` — يَظهَر كَ row في الـ markdown report
- **Exemption registry** `docs/system/INTERFACE_TEST_EXEMPTIONS.yaml` — 0 entries حالياً، schema مُوَثَّقَة
- **F25 fault class** (إذا أُضيف لاحِقاً): Hidden Liskov violation — derived class يَجتاز own tests لَكِنّه يَكسِر interface contract → silent runtime divergence

#### العَلاقَة بِالـ rules الأُخرى

| Rule | المُهِمَّة | المَرحَلَة |
|---|---|---|
| **#30** Interface Contract | كُلّ derived يَجتاز نَفس contract | structural |
| **#12** Adversarial | NaN/Inf survival | numerical |
| **#13** Fail-Loud | failure visible | behavioral |
| **#5** Vertical Slice | e2e journey works | integration |
| **#19** Industry Benchmark | output matches industry | external |

الـ 5 مَعاً = «كُلّ derived يَتبَع contract الـ family + يَنجو مِن adversarial + يَفشَل بِصَوت عالٍ + يَعمَل في e2e + يُطابِق industry baseline».
