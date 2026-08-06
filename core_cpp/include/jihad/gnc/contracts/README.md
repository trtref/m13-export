# GNC Interface Contracts (Rule #30 — Liskov Discipline)

> Header-only Liskov contracts for the 4 GNC base interfaces. Each derived
> class MUST satisfy every invariant defined here, verified via `TYPED_TEST`
> in `core_cpp/tests/interfaces/`.

## Files

| Contract Header | Base Interface | Derived Classes Bound by This Contract |
|---|---|---|
| `navigation_backend_contract.hpp` | `jihad::gnc::NavigationBackend` | TruthNavigation, NoisyTruthNavigation, EKF15Navigation, UKF15Navigation, CKF15Navigation, EKF22Navigation (6 derived) |
| `autopilot_backend_contract.hpp` | `jihad::gnc::AutopilotBackend` | PassthroughAutopilot, PIDCascadeAutopilot, PhaseDrivenAutopilot, LqrController, NonlinearMpcController, LinearMpcController, HInfController, SlidingModeController, IndiAutopilot, ThreeLoopAutopilot (10 derived) |
| `guidance_law_contract.hpp` | `jihad::gnc::GuidanceLaw` | PassthroughGuidance, BallisticGuidance, PitchProgramGuidance, Waypoint3DGuidance, ProportionalNavigationGuidance, AugmentedPnGuidance, PhaseDrivenGuidance, IgcGuidance, ClosGuidance, ImpactAngleGuidance, SlidingModeGuidance, BangBangGuidance, PurePursuitGuidance, OptimalPnGuidance (14 derived) |
| `allocator_contract.hpp` | `jihad::gnc::ActuatorAllocator` | BallisticPassthroughAllocator, FinAllocator, TVCAllocator, RCSAllocator, BlendedAllocator, PhaseDrivenAllocator (6 derived) |

The 5th contract (`ActuatorModel`) lives in `jihad/dynamics/contracts/` (different namespace).

## Usage

```cpp
#include "jihad/gnc/contracts/navigation_backend_contract.hpp"

namespace ctr = jihad::gnc::contracts;

template <typename NavT>
class NavBackendContract : public ::testing::Test { ... };

using NavTypes = ::testing::Types<TruthNavigation, EKF15Navigation, /* ... */>;
TYPED_TEST_SUITE(NavBackendContract, NavTypes);

TYPED_TEST(NavBackendContract, AllInvariantsHoldAfterUpdate) {
    auto backend = TypeParam(/* default ctor or factory */);
    auto snap = ctr::make_canonical_sim_snapshot();
    auto state = backend.update(/*t=*/1.0, snap);
    auto v = ctr::check_nav_invariants(state);
    ASSERT_FALSE(v.any_failed) << v.first_failure;
}
```

## Why This Pattern (JSF-AV §5 + Rule #30)

- **AV Rule 219** — derived inherits base tests: `TYPED_TEST_SUITE` ensures every
  invariant runs against every derived class automatically.
- **AV Rule 220** — flattened testing: the contract covers the full base interface,
  not just the override.
- **AV Rule 221** — every virtual resolution: the integration sweep
  (`test_closed_loop_all_backends.cpp`, J-R7.18.7) exercises every derived
  at its actual call site.

## Adding a New Derived Class

1. Implement `class MyNewController : public AutopilotBackend { ... };`
2. Add `MyNewController` to the `AutopilotBackendImpls` types list in
   `core_cpp/tests/interfaces/test_autopilot_backend_contract.cpp`.
3. CI gate `tools/check_interface_test_coverage.py` (J-R7.18.6) fails if you
   skip step 2.

## Contract Categories

| Category | Methods/Fields | Scope |
|---|---|---|
| **Output validity** | `nav_state_all_finite`, `control_cmd_all_finite`, etc. | I1-I6 always required |
| **Bound checks** | `position_within_earth_bound`, `fins_within_sanity_bound` | I2-I5 sanity bounds |
| **Behavioral** | Determinism, reset, adversarial input survival | I7-I12 |
| **Naming** | `has_valid_name` | I11/I12 |

## Cross-References

- AGENTS.md Rule #30 — Interface Contract Testing
- AGENTS.md Rule #12 — Adversarial Input Hardening (invariants on NaN input)
- AGENTS.md Rule #20 — Determinism Discipline (bit-identical output)
- AGENTS.md Rule #25 — Self-Documenting Code (named tolerance constants)
- `docs/system/MOCK_DEBT.yaml::interface_test_coverage_debt` — legacy debt
- `core_cpp/tests/interfaces/` — TYPED_TEST fixtures (J-R7.18.1-5)
- `tools/check_interface_test_coverage.py` — CI gate (J-R7.18.6)
