"""System-owned numerical integration policy.

The numerical integrator is a run/operator policy, not a rocket-catalog
property.  Keep the default in one backend location so every request builder
that omits an explicit operator choice resolves to the same method.
"""
from __future__ import annotations

from typing import Final


DEFAULT_SIM_INTEGRATOR: Final[str] = "rk4"

# Mirror of jihad::simulation_policy::kDefaultDtS. This value belongs to the
# run policy; vehicle catalogs must not author or override it implicitly.
DEFAULT_SIM_DT_S: Final[float] = 0.01
