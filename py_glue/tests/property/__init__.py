"""JIHAD R5.10 — Property-based test suite (Hypothesis).

Each test file in this package proves an algebraic property of the
production code by sampling thousands of random inputs. The suite is
gated under the `bench_property` pytest marker so CI can opt in/out.

Hypothesis profiles (see `conftest.py`):
  * `quick`    — 100 examples per test (default for local dev)
  * `ci`       — 1000 examples (every PR)
  * `thorough` — 10000 examples (nightly)

@req SR-BEN-060, SR-BEN-061, SR-BEN-062
"""
