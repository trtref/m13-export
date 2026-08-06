// SPDX-License-Identifier: Apache-2.0
// @req SR-GNC-007
// jihad/gnc/registry.cpp — Global registry singletons (R3.2).
//
// CATEGORY: flight_optional

#include "jihad/gnc/registry.hpp"

namespace jihad::gnc {

AlgorithmRegistry<GuidanceLaw>& guidance_registry() {
    static AlgorithmRegistry<GuidanceLaw> instance;
    return instance;
}

AlgorithmRegistry<AutopilotBackend>& control_registry() {
    static AlgorithmRegistry<AutopilotBackend> instance;
    return instance;
}

AlgorithmRegistry<NavigationBackend>& navigation_registry() {
    static AlgorithmRegistry<NavigationBackend> instance;
    return instance;
}

AlgorithmRegistry<ActuatorAllocator>& allocation_registry() {
    static AlgorithmRegistry<ActuatorAllocator> instance;
    return instance;
}

}  // namespace jihad::gnc
