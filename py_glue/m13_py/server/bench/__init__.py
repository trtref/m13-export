"""JIHAD — R5 bench infrastructure (Python side).

Per PENDING_PLAN.md §R5.0 this package owns:

  * `bench_common`  — Ed25519 artifact signing, storage layout,
                      metadata schema (R5.0).
  * `direct`        — `/api/bench/direct/*` endpoints (R5.1).
  * `sensor`        — `/api/bench/sensor/*` endpoints (R5.2).
  * ... per phase ...
  * `preflight_gate` — 10-gate aggregator + Flight Authority (R5.11).
  * `twin`          — `/api/bench/twin/state` for the 3D Hardware
                      Digital Twin (R5.0.10).

Only `bench_common` and `twin` ship with R5.0; the rest open as their
phases reach their acceptance gate.
"""

from . import bench_common  # noqa: F401  (re-exported)
