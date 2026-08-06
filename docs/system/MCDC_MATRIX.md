# JIHAD — Structural Coverage / MC/DC Evidence Matrix

> **Document ID**: JIHAD-MCDC-001
> **Version**: 2.0
> **Date**: 2026-07-31
> **Current claim**: DAL-B pyro safety-chain structural coverage; no claim of
> tool-qualified literal MC/DC.

## Authoritative status

The executable safety scope presently covered by the dedicated gate is:

| Source | DAL | Automated evidence | Threshold |
|---|---|---|---|
| `core_cpp/src/safety/pyro_controller.cpp` | B | gcov/gcovr line + branch | 100% / 100% |
| `core_cpp/src/safety/pyro_arming.cpp` | B | gcov/gcovr line + branch | 100% / 100% |

The gate is `coverage_pyro_mcdc` plus `tools/check_pyro_mcdc.py`; its manifest
is `docs/system/standards/mcdc_pyro.yaml`. Branch coverage is useful structural
evidence for these predicates, but it is **not represented as literal MC/DC**.
A future DAL-A claim requires a tool that emits condition-independence pairs,
qualification evidence for that tool, and a machine-readable mapping from each
pair to its test case.

## Source binding

`docs/system/standards/mcdc_source_bindings.yaml` stores a SHA-256 of each
covered translation unit. `tools/check_mcdc_source_bindings.py --check` is
blocking in CI: any source edit invalidates the evidence until the coverage run
and engineering review are repeated and the binding is deliberately refreshed.

| Binding | Covered predicate families | Tests |
|---|---|---|
| `pyro-controller-structural-coverage` | configuration validity, continuity classification, arm/fire interlocks, launch-authority freshness, one-shot firing | `core_cpp/tests/test_pyro_controller.cpp` |
| `pyro-arming-structural-coverage` | configuration validity, countdown state, two distinct identities, signature freshness, authorization refusal precedence | `core_cpp/tests/test_pyro_arming.cpp` |

## Correction of the v1 document

Version 1 listed twelve FDIR truth tables under paths such as
`core_cpp/src/fdir/fault_tree.cpp` and `core_cpp/src/fdir/geofence.cpp`. Those
translation units do not exist in the current repository, so the tables were
not evidence for running code. They are removed rather than preserved as a
certification claim. Simulator envelope/fault-injection tests remain valuable,
but they are not relabelled as onboard FDIR MC/DC.

## Reproduction

```bash
cmake -S core_cpp -B core_cpp/build-cov -GNinja \
  -DCMAKE_BUILD_TYPE=Debug -DJIHAD_PYRO_COVERAGE=ON
cmake --build core_cpp/build-cov \
  --target test_pyro_arming test_pyro_controller
cmake --build core_cpp/build-cov --target coverage_pyro_mcdc
python3 tools/check_mcdc_source_bindings.py --check
```

The coverage report proves only what the instrumentation records. Hardware
independence, reviewer independence, and literal DAL-A MC/DC remain external
evidence and must never be inferred from this matrix.
