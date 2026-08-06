# Legacy MEX trajectory trace harness

This compatibility harness compiles the original single-translation-unit
`mex_sim.h` sources on Linux without MATLAB.  It does not replace or edit the
legacy source tree; callers compile a copied legacy directory and run it from
that copy so generated `.dat` files cannot overwrite the archived evidence.

The harness exists only for diagnostic inspection.  It is not a historical
oracle, parity lane, or Milestone-A acceptance path.  G0 is currently
`BLOCKED_INDEFINITE`: the generating driver, ordered invocation transcript,
and exact MATLAB/MEX toolchain are unrecovered.  The available
`R2000_SimMex_v03.m` is positively disqualified as the BL5T1 generator.

Use `tools/run_frg_portable_diagnostic.py`; it records compiler/source hashes,
creates declared case-compatibility aliases only inside a temporary copy, and
refuses `main1()` when required historical runtime inputs are absent.  A
successful portable run would still remain `diagnostic_only`.
