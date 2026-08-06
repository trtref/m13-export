# JIHAD — Hardware Master Plan

> **Status**: v1.24 — revised 2026-05-17 (**Sprints C + D Tier-1-critical wire-up landed — both DAL-A blockers (1.5 Triple-IMU voter + 1.7 Stack overflow detection) move from ❌ to 🟡 host-closed.** Per the «اكمل» directive following v1.23. (a) **Sprint D — `flight_boot()` now installs the stack guard**: `FlightBootInputs` gained `{stack_guard, stack_regions, stack_region_count, overflow_hook}`، `FlightBootOutputs` gained `{stack_guard_installed, stack_regions_registered, stack_regions_painted}`، `BootStatus` gained `StackGuardRegisterFailed=5` + `StackGuardPaintFailed=6`. Step ordering pinned: IWDG → MPU → **StackGuard** → Fault — guard runs AFTER MPU is enabled (so the MPU guard band exists) and BEFORE fault registration (so any pre-scheduler crash reaches a manager whose `last_overflow_task` slot is wired). Re-entrant-safe (auto-`reset()` on second call so soft-reset boot loops don't trip the duplicate-name rejection). `stack_guard == nullptr` keeps the legacy bypass path so boards that haven't opted in see ZERO side-effects on the global manager slot. **+7 host tests** (`FlightBootStackGuard` suite: NullManagerSkipsTheStepEntirely + InstallsManagerAndRegistersRegions + ZeroRegionsStillInstallsManager + RegisterRejectionShortCircuitsBoot + InstallsOverflowHookWhenProvided + ReentrantBootResetsPriorState + OrderingMatchesDocumentedSequence) — total 17/17 PASS. Boards (Pixhawk، MicoAir) have NOT yet supplied their `kStackRegions[]` table — that lands when each RTOS task table is finalised (R2.6 follow-up). (b) **Sprint C — pixhawk-6x board scaffold for the Triple-IMU voter**: minimal upstream extension to `HalImuSource` adds `set_driver(IIMU*)` + `driver()` so adapters can be constructed at boot with a null driver and late-bound by `sensor_buses_init` once the SPI bus is open — same pattern as the brown-out scaffold. `embedded/boards/pixhawk-6x/board_init.cpp` now instantiates 3 `HalImuSource` singletons (one per SPI slot — A=SPI1 ICM-42688P / B=SPI4 ICM-45686 / C=SPI3 BMI088) + 1 `TripleImuVoter` singleton with default `VoterConfig`. New public accessors `attach_imu_a/b/c(IIMU*)` + `imu_source_a/b/c()` + `imu_voter()` + `imu_a/b/c_attached()` exposed for sensor_buses_init (driver attach side) and for the flight-tasks registrar (consumption side). Singletons materialised in board_init() step 4c so first-call construction is deterministic before any later stage dereferences them. Inert at boot — voter classifies AllFaulted until `attach_imu_*()` lands. **+5 integration tests** (`test_pixhawk_boot_integration.cpp`: ImuScaffoldInertBeforeAttach + ImuVoterClassifiesAllFaultedAtBoot + AttachLiveImuSwapsReadings + VoterFusesThreeAttachedImus + ImuScaffoldIdempotentAcrossBoardInit) verify null-default → AllFaulted → attach → independent driver routing → median-fuse → singleton idempotency. (c) **§6.3 Tier-1 row updates**: 1.5 Triple-IMU voter ❌ → 🟡 host-closed + scaffold; 1.6 Brown-out + graceful failsafe ❌ → 🟡 host-closed (already landed v1.19/v1.22، corrected here); 1.7 Stack overflow detection ❌ → 🟡 host-closed. Net Tier-1 DAL-A blockers ✅+🟡: 4/8 → **7/8** (only 1.8 A/B + signed bootloader remains «removed v6 — fire-and-forget tactical scope»). (d) **§6.4 Sprint↔R2 mapping rows updated** for Sprint C + D with the closure narrative + test counts. (e) **SRS.yaml closure notes** added to SR-BOOT-001 (Sprint D wiring), SR-STACK-GUARD-001 (manager wiring via flight_boot), and SR-HW-IMU-VOTE-001 (pixhawk board scaffold landing). Net delta: 2 source files + 2 test files (one new suite per sprint) + 4 doc files (HARDWARE_MASTER_PLAN + RELEASE_2_PLAN + SRS + PROGRESS). Zero regressions to the 17/17 `test_flight_boot.cpp` suite + 26/26 `test_brownout_monitor.cpp` + 24/24 `test_stack_guard.cpp` + 73/73 `test_triple_imu_voter.cpp` baselines. HIL bench for both Sprint C (real IMU silicon attach) and Sprint D (overflow-trip + canary-paint on real RTOS tasks) gated on Pixhawk procurement (Sprint A.7).)
>
> **Previous**: v1.23 — revised 2026-05-17 (**Ed25519 round-trip closure landed — Python signs, C++ verifies bit-perfect.** Per «Option A» directive after the v1.22 mega-closure. Closes the loop that v1.22's signature_verify library left open: the C++ verifier ran against `MockSignatureVerifier` only, no real Ed25519, no Python tool to produce signed binaries. (a) **Python signer** `py_glue/m13_py/server/partition_builder.py` (358 lines) — takes a raw `.bin` payload + a 32-byte Ed25519 raw seed, produces a 176-byte `FirmwareHeader` + payload blob whose byte layout is bit-for-bit identical to `embedded/bootloader/signature_verify/firmware_header.hpp`. CLI + library API. Reuses the project-wide `JIHAD_AUDIT_SIGNING_KEY` raw-seed convention (single trust root for audit chain + bootloader signing). (b) **`LibsodiumVerifier`** (host-only, `embedded/bootloader/signature_verify/libsodium_verifier.{hpp,cpp}` — 53 + 51 lines) implements `IEd25519Verifier` via libsodium's constant-time `crypto_sign_verify_detached`. NEVER linked into a flight binary — its role is to power the host CI round-trip test against `partition_builder.py` and (future) the host SITL backend. (c) **Cross-language round-trip test** `embedded/bootloader/signature_verify/tests/test_libsodium_round_trip.cpp` (447 lines, 9 GTests) — 8 standalone Ed25519 cases (HappyPath / EmptyHeaderRejected / TamperedPayloadDetected / TamperedSignatureDetected / TamperedHeaderFieldDetected / UnauthorizedSignerKeyDetected / KeySubstitutionAttackDetected / VerifierAdvertisesItsName) + 1 cross-language case (`CrossLanguagePythonSignsCppVerifies`) that generates a libsodium keypair, shells out to `python3 -m m13_py.server.partition_builder`, reads the resulting blob, memcpy's into a `FirmwareHeader` struct, and verifies with `LibsodiumVerifier` — proving the Python tool's on-flash byte layout matches the C++ struct's packed layout to the bit. (d) **Python tests** `py_glue/tests/test_partition_builder.py` (386 lines, 18 pytests) — header-total-size / magic-littleendian / header-version / field-offsets-match-cpp-struct / payload-sha256-matches-hashlib (FIPS "abc" vector) / signature-verifies-with-cryptography-library / signer-public-key-field-matches / tampered-payload-detected / tampered-signature-detected / determinism-of-signed-message-slice / signed-message-slice-omits-signature-and-pubkey / 4 validation rejects / load-key-rejects-wrong-length / 2 CLI cases (round-trip + empty-payload-rejected). 18/18 PASS in 3.2 s. (e) **CMake wiring** — `find_path(SODIUM_INCLUDE_DIR)` + `find_library(SODIUM_LIBRARY)` at the bootloader subdir; gated `JIHAD_HAVE_LIBSODIUM` flag drops the LibsodiumVerifier + round-trip test on CI runners without libsodium-dev (everything else still builds). `JIHAD_REPO_ROOT_DEFAULT` compile-time string injection lets the cross-language test find `py_glue/` from any build directory. (f) **Defence-in-depth proven by tests**: tamper payload → SHA-256 mismatch BEFORE Ed25519 verify (saves expensive crypto on garbage); tamper signature → Ed25519 rejects; tamper signed-message slice → signature doesn't match; substitute key (sign with attacker's keypair + spoof on-flash signer_public_key to match authorized) → bootloader uses HARDCODED authorized_key for verify, so attacker's signature still fails Ed25519 verify against authorized.pk; wrong authorized key → signer-key pin check rejects BEFORE crypto runs. (g) **Bit-perfect format proof** — every field's on-flash offset (magic@0, header_version@4, payload_size@8, load_address@12, build_sha@16, build_timestamp@24, version_*@32-36, payload_sha256@40, signature@72, signer_public_key@136, reserved2@168) verified by both Python `test_field_offsets_match_cpp_struct` and C++ struct-pointer asserts. Total = 176 bytes. (h) **Verification**: full embedded ctest **89/89 PASS** (was 88 + 1 new `test_libsodium_round_trip`); Python `test_partition_builder.py` 18/18 PASS in 3.2 s; SR-BRD-003 + SR-BRD-004 component extended with the new files. (i) **Concrete on-chip Ed25519 verifier** (Stm32H7 PKA peripheral driver per RM0433 §49) **still hardware-blocked** — needs real silicon to validate constant-time guarantees. The abstract `IEd25519Verifier` interface ships today; flight code can plug in any concrete verifier without changing the orchestrator.)
>
> **Previous**: v1.22 — revised 2026-05-17 (**Four-phase mega-closure landed: MicoAir wire-up + Brown-out subsystem scaffold + Ed25519 signed firmware overlay + EKF15 SITL ballistic parity.** Per «نفذ كل هذا» directive — biggest single-session multi-phase closure to date. (a) **MicoAir H743 production wire-up** mirrors the Pixhawk 6X v1.21 pattern: `embedded/boards/micoair-h743/board_init.cpp` migrated from a 7-step stub to a 4-step production sequence calling `flight_boot()` (IWDG + MPU + fault-persist registration) + `Stm32H7FaultDumpDriver::check_on_boot()` (BBSRAM recovery). IWDG is the SOLE failsafe path on MicoAir (no PX4IO coprocessor) — 200 ms timeout is the only safety net against runaway servos. 9/9 integration cases PASS. ARM Cortex-M7F clean: 1820 B text / 96 data / 212 bss. (b) **Brown-out subsystem scaffold (late-binding API)**: minimal upstream fix in `Ina226BrownoutDriver` — `ina226_` private member promoted to `std::atomic<IPower*>` + new `attach_power_source(IPower*)` + `attached_power_source()` accessors with documented single-writer contract + acquire/release ordering. Both Pixhawk + MicoAir `board_init.cpp` now instantiate `Ina226BrownoutDriver` + `BrownoutMonitor` as eager singletons with loose boot thresholds (warning 1000 / critical 900 mV — the 5000 mV boot default trivially passes Nominal). Five public accessors per board: `attach_brownout_power_source`, `brownout_tick`, `brownout_state`, `brownout_last_voltage_mv`, `brownout_is_power_source_attached`. When `sensor_buses_init()` (R2.3.x) brings up the INA226 driver, it calls `attach_brownout_power_source(&real_ina226)` and brown-out monitoring becomes live with zero board-init refactor. 5 driver LateBinding cases + 4 Pixhawk + 4 MicoAir integration cases = 13 new tests PASS. (c) **Ed25519 signed firmware overlay (SR-BRD-003 + SR-BRD-004)** — new `embedded/bootloader/signature_verify/` library: pure-C++ SHA-256 (FIPS PUB 180-4, allocation/exception/RTTI-free), 176-byte `FirmwareHeader` (magic 'JFW1' + version + payload_size + sha256 + Ed25519 signature + signer_public_key), abstract `IEd25519Verifier` interface (concrete: Stm32H7PkaVerifier / LibsodiumVerifier / Mock — all FUTURE), `verify_firmware()` orchestrator with constant-time pin check + payload hash verify BEFORE Ed25519 (defence in depth) + fail-closed on every error. Verifier called with PINNED key, not on-flash key (defeats key-substitution attacks). 28 host GTests across 7 fixtures: 4 FIPS published vectors (empty / "abc" / 56-char block-boundary / 1,000,000 'a' stress) + 3 streaming-equivalence + 3 layout asserts + 6 validate_header reject paths + 3 signer_key_matches + 6 verify_firmware happy path + every failure mode + 1 stringification. Standalone ARM Cortex-M7F clean: sha256.o 2236 B + verify.o 732 B = 2968 B total (-fno-exceptions -fno-rtti -Werror). Concrete Ed25519 verifier (Stm32H7 PKA peripheral driver per RM0433 §49) deferred to hardware-procurement session. (d) **EKF15 SITL closed-loop parity (J-R2.3.11)** — existing `test_ekf_on_scheduler.cpp` had 5 static-pad cases; added 3 ballistic closed-loop cases via new `BallisticSimSource` + `BallisticImuSource` + `BallisticFixture` helpers driving the scheduler-bound EKF with analytical free-fall truth. Ascent (1 km / 50 m/s UP, 800 ms): pos < 20 m / vel < 5 m/s. Descent (500 m / 30 m/s DOWN, 800 ms): pos < 20 m / vel < 5 m/s. Apex-crossing (200 m / 30 m/s UP, 4 s full run sweeping the velocity-sign-flip at t≈3.06 s): pos < 50 m / vel < 10 m/s. Proves the scheduler-driven EKF tracks non-trivial motion — static-pad tests never exercise the apex path. Full embedded ctest: **88/88 PASS** (was 87 + 1 new `test_signature_verify`). All Sprint B drivers + EKF15 + signed-boot library + brown-out subsystem scaffold are now in place; remaining hardware gates: real-silicon Pixhawk/MicoAir cold-reset + Stm32H7 PKA driver + sensor_buses_init bring-up.)
>
> **Previous**: v1.21 — revised 2026-05-17 (**Pixhawk 6X production wire-up landed — Sprint B drivers now actually fly**. `embedded/boards/pixhawk-6x/board_init.cpp` migrated from the 7-step stub pattern (where `watchdog_init()` returned 0 and the Sprint B drivers built today were instantiated by no one) to a 4-step production sequence: (1) `clock_init` → (2) `status_led_init` → (3) `flight_boot()` orchestrator with real `Iwdg` + `Mpu` + `Stm32H7FaultDumpDriver` (BBSRAM @ 0x38800000) → (4) `Stm32H7FaultDumpDriver::check_on_boot()` for prior-crash recovery → (5–8) pyro/PX4IO/sensors/telemetry stubs (unchanged). The 3 production drivers built today (IWDG v1.18 + Brown-out v1.19 + Fault Dump v1.20) are now linked into the primary flight target. New host integration smoke-test `embedded/boards/pixhawk-6x/tests/test_pixhawk_boot_integration.cpp` — 5/5 PASS (cold-boot, idempotent, singleton-binds, persist-callback-registered, end-to-end synthesised dump dispatched through registered callback reaches bound driver). Parent `embedded/CMakeLists.txt` patched to defer the board `add_subdirectory()` to after `enable_testing()` + GTest discovery so board-level tests can register with ctest cleanly. Pixhawk 6X CMakeLists gains 5 new link interfaces (`jihad_plat_stm32_iwdg` + `jihad_plat_stm32_mpu` + `jihad_plat_stm32_fault` + `jihad_embedded_runtime` + `jihad_drv_stm32h7_fault_dump`) inherited by `firmware/main.cpp` link step. SR-BOOT-001 component path + test_file extended with the Pixhawk 6X bindings (still 531 SRs — no new SR, this session is pure wire-up). Full embedded ctest: **87/87 PASS** (was 86, +1 new pixhawk integration binary). Standalone ARM Cortex-M7F cross-compile clean: 1258 B text / 12 data / 152 bss for `board_init.cpp` (Cortex-M7F, -Werror). **Brown-out monitor wiring deliberately deferred** — it depends on `sensor_buses_init()` having brought up the INA226's I²C bus, which is still a stub; folds into a follow-up session after R2.3.x sensor bus bring-up. MicoAir H743 awaits parallel wire-up. Hardware-blocked: real-silicon BBSRAM survival across cold-reset cycle + telemetry beacon receipt on ground station (Sprint A.7 + R2.9 ground tests).)
>
> **Previous**: v1.20 — revised 2026-05-17 (J-R2.4.8-fault **STM32H7 Fault Dump production driver landed — Sprint B 3/3 ENTIRELY CLOSED**. `embedded/drivers/fault/stm32h7_fault_dump/` implements the new `jihad::runtime::IFaultPersist` HAL abstraction by bridging the SR-FAULT-001 capture primitive (Sprint v1.12) to the STM32H7 Backup SRAM (4 KB @ 0x38800000, D3 power domain, VBAT-preserved). **PX4 alignment**: PX4 does the same via NuttX's `stm32_bbsram_savepanic()` + `board_crashdump.c`; JIHAD's path is simpler because we skip NuttX's file-system layer and write the `CrashDump` struct directly at BBSRAM offset 0. Recovery state machine covers all 4 outcomes (NoPriorCrash / ValidDumpRecovered / InvalidDumpCleared / ReadFailed) with idempotent re-entry. Singleton glue via `std::atomic<Stm32H7FaultDumpDriver*>` with acquire/release ordering — NO mutexes, fully bare-metal-safe — wires the driver as the global destination for `jihad_fault_dispatch` (the `extern "C"` entry point that the asm thunk invokes from the Cortex-M exception handlers). 26/26 host GTests PASS across 3 fixtures (Fixture + Edge + Singleton). Standalone ARM Cortex-M7F obj 1660 B text / 0 data / 4 bss (the singleton pointer). SR-FAULT-001 production binding + new SR-DRV-FAULT-DUMP-001 (531 SRs total). **Sprint B (IWDG + brown-out + fault dump) progresses 2/3 → 3/3 — ENTIRELY CLOSED**. R2.4 software-side remains **9/9** (J-R2.4.8-fault is a new Sprint B closure that overlays R2.4 rather than adding a new R2.4 row). Full ARM `.a` link still gated on pre-existing `core_cpp/src/{dynamics,math}/*` exception issue.)
> **Previous**: v1.19 — revised 2026-05-17 (J-R2.4.7 **INA226 brown-out failsafe adapter landed — R2.4 software-side 100 % closed (9/9)**. `embedded/drivers/power/ina226_brownout/` implements `jihad::runtime::IPwrDriver` by bridging the J-R2.4.3 INA226 power monitor to the Sprint v1.12 `BrownoutMonitor` state machine. **PX4 alignment**: PX4 itself uses battery-level monitoring (`msg/versioned/BatteryStatus.msg` + `src/modules/commander/failsafe/failsafe.cpp`) and deliberately skips chip-level PVD — JIHAD's choice mirrors that proven pattern. Graceful failsafe sequence: servo_neutral → pyro_disarm → beacon_emit → optional reset (each step nullable). Bus-error fallback returns last-good reading instead of zero (would unconditionally trip Critical). 21/21 host GTests PASS across 5 fixtures (Read + Arm + Reset + EndToEnd + Contract). Standalone ARM Cortex-M7F obj 1314 B text / 0 data / 0 bss. SR-PWR-BROWNOUT-001 production binding + new SR-DRV-INA226-BO-001 (530 SRs total). Sprint B (IWDG + brown-out + fault) progresses 1/2 → **2/3 closed** (fault session remains). R2.4 software-side: **9/9** — fully closed. Full ARM `.a` link still gated on pre-existing `core_cpp/src/{dynamics,math}/*` exception issue.)
> **Previous**: v1.18 — revised 2026-05-17 (J-R2.4.5 **STM32H7 IWDG production driver landed** — last DAL-A blocker on the R2.4 software-side. `embedded/drivers/watchdog/stm32h7_iwdg/` composes the Sprint A.4 `Iwdg` MMIO primitive (SR-HW-WDG-001) with the Sprint A.5 `RtWatchdog` channel decision logic (SR-RT-WDG-001) and exposes them as `jihad::hal::IWatchdog`. 33/33 host GTests PASS across 7 fixtures (Init + Register + Kick + Poll + Enable + Stats + SrDrv015 determinism). Standalone ARM Cortex-M7F cross-compile clean: 3180 B text / 0 data / 0 bss for the driver TU. Hardware timeout LOGIC guarantees actual ≥ requested (200 ms request → ≥ 200 ms actual — never under-shoots — DAL-A safety contract). SR-DRV-015 promoted from stub to production. Sprint B (IWDG + brown-out) progresses from ⚠️ → 1/2 closed. R2.4 software-side progress: 7/9 → **8/9**. Full ARM .a link still gated on pre-existing `core_cpp/src/{dynamics,math}/*` exception-handling issue (same gate as J-R2.3.10) — driver itself is ARM-ready.)
> **Previous**: v1.17 — revised 2026-05-17 (Phantom `m130/*` rows REMOVED from §5.1 + Tier 3.7 + tree visualization. Per user directive «اعتَبِر الـ boards في `embedded/boards/` هي البرد الفِعليّة الَّتي تَطير الصواريخ بها» — the 3 rows that claimed `m130/stm32f405-fc` + `m130/stm32l431-pui` + `m130/stm32-gpio-group` were "deployed Tier-1 boards" are deleted. Those entries never had `board.yaml` manifests، never had procurement records، and contradicted `BOARD_DECISION.md v2 §1` (which already said «the deployed M130 rocket flies on Pixhawk 6X»). The deployed fleet runs on COTS: **Pixhawk 6X (PRIMARY)** + **MicoAir H743 (SECONDARY، v1.16)**. The L431 PUI + STM32 GPIO Group + XQPOWER CAN nodes are peripheral devices addressed by JIHAD drivers (SR-DRV-016/017/018)، not JIHAD-firmware targets. Board count: 14 → **11** in §5.1 + Tier 3.7. **Zero code changes** — pure scope cleanup that aligns Plan docs with reality (and with BOARD_DECISION v2 which had been correct since 2026-05-10).)
> **Previous**: v1.16 — revised 2026-05-17 (Dual-board policy added — **MicoAir H743 (STM32H743VIT6 + BMI270 + DPS310 + IST8310)** admitted as a co-equal DAL-B secondary flight target alongside Pixhawk 6X. Driver count gains BMI270 (IMU) + DPS310 (baro). Schema admits `dual_imu` capability. Zero changes to `core_cpp/` — abstraction at the HAL boundary. See `docs/system/BOARD_DECISION.md` v3 §1a + §3.5 + SR-BRD-015 + SR-BRD-016 + SR-DRV-BMI270-001 + SR-DRV-DPS310-001.)
> **Previous**: v1.14 — revised 2026-05-11 ظُهراً مُتَأَخِّراً (Tier 5.2 "SITL integration (Gazebo)" REMOVED — never planned. JIHAD يَستَخدِم الـ POSIX backend الخاصّ بِه لِل host simulation، لا Gazebo. الـ SITL board entries `sitl/linux-x64` + `sitl/nucleo-h743zi2` في §5.1 تَبقى لِأَنّها host-side targets لِل CI + dev workflow + R2.1 skeleton، لا Gazebo-dependent. See change log row v1.14.)
> **Previous**: v1.10 — revised 2026-05-11 صَباحاً مُتَأَخِّراً (Sprint A.5 + A.6.3 closed on host — الـ 4 reliability primitives (`WcetMonitor` + `RtWatchdog` + `RtLogger` + `HeapGuard`) integrated against FreeRTOS-backed scheduler عَبر `test_reliability_freertos.cpp` (11 GTest) + dual-backend parity proof عَبر expansion of `test_flight_tasks_freertos.cpp` from 3 → 10 GTest. 18 new GTest cases؛ 41/41 embedded ctest binaries (was 40). **Sprint A الآن 7/8 host-closed** — الـ software-side مُغلَق بِالكامِل، الـ remaining (A.2 + A.7 + A.8) حَصراً hardware-blocked).
> **Previous**: v1.9 — 2026-05-11 صَباحاً (Sprint A.4 closed on host — DWT cycle-counter driver + FreeRTOS per-task WCET trace table، 52 GTest PASS).
> **Previous**: v1.8 — 2026-05-11 فَجراً أَحدَث (Sprint A.6 closed — first runnable flight loop on the scheduler، 9/9 GTest PASS).
> **Owner**: this document supersedes scattered hardware roadmap fragments
> across `PENDING_PLAN.md`، `BOARD_DECISION.md`، `BOARD_TRADE_STUDY.md`،
> `HARDWARE_MATRIX.md`، `PROTOCOLS.md`، `PROVENANCE.md`، and `PX4_LEVERAGE.md`.
> Each of those documents now references this master plan for the
> strategic view; they retain only their tactical / specification scope.
>
> **Sub-plans (per-layer dedicated plans)**:
> - `EMBEDDED_RUNTIME_PLAN.md` — L3 (RT scheduler، WCET، heap guard، RT logger، watchdog). Sprint A details + R2.6 sessions live there. This master plan retains the L3 row in §0.5 + the Sprint A row in §6.3 as cross-references only.

---

## 0. Change Log

| Date | Version | Author | Summary |
|---|---|---|---|
| 2026-05-17 | **v1.24** | JIHAD/Cascade | **Sprints C + D Tier-1-critical wire-up landed — both DAL-A blockers (1.5 Triple-IMU voter scaffold + 1.7 Stack overflow detection) move from ❌ to 🟡 host-closed.** Per the «اكمل» directive after v1.23. (a) **Sprint D — `flight_boot()` now installs the stack guard**: `embedded/runtime/include/jihad/runtime/flight_boot.hpp` + `flight_boot.cpp` extended. `FlightBootInputs` gained `{stack_guard, stack_regions, stack_region_count, overflow_hook}`، `FlightBootOutputs` gained `{stack_guard_installed, stack_regions_registered, stack_regions_painted}`، `BootStatus` gained `StackGuardRegisterFailed=5` + `StackGuardPaintFailed=6`. Step ordering pinned: IWDG → MPU → **StackGuard** → Fault — guard runs AFTER MPU is enabled (so the MPU guard band exists) and BEFORE fault registration (so any pre-scheduler crash reaches a manager whose `last_overflow_task` slot is wired). Re-entrant-safe (auto-`reset()` on second call so soft-reset boot loops don't trip the duplicate-name rejection). `stack_guard == nullptr` keeps the legacy bypass path so boards that haven't opted in see ZERO side-effects on the global manager slot. **+7 host tests** in `test_flight_boot.cpp` (`FlightBootStackGuard` suite) — total 17/17 PASS on host build. Boards (Pixhawk، MicoAir) have NOT yet supplied their `kStackRegions[]` table — that lands when each RTOS task table is finalised (R2.6 follow-up). (b) **Sprint C — pixhawk-6x board scaffold for the Triple-IMU voter**: minimal upstream extension to `HalImuSource` adds `set_driver(IIMU*)` + `driver()` so adapters can be constructed at boot with a null driver and late-bound by `sensor_buses_init` once the SPI bus is open — same pattern as the brown-out scaffold. `embedded/boards/pixhawk-6x/board_init.cpp` now instantiates 3 `HalImuSource` singletons (one per SPI slot — A=SPI1 ICM-42688P / B=SPI4 ICM-45686 / C=SPI3 BMI088) + 1 `TripleImuVoter` singleton with default `VoterConfig`. New public accessors `attach_imu_a/b/c(IIMU*)` + `imu_source_a/b/c()` + `imu_voter()` + `imu_a/b/c_attached()` exposed for sensor_buses_init (driver attach side) and for the flight-tasks registrar (consumption side). Singletons materialised in board_init() step 4c so first-call construction is deterministic before any later stage dereferences them. Inert at boot — voter classifies AllFaulted until `attach_imu_*()` lands. **+5 integration tests** in `test_pixhawk_boot_integration.cpp` (ImuScaffoldInertBeforeAttach + ImuVoterClassifiesAllFaultedAtBoot + AttachLiveImuSwapsReadings + VoterFusesThreeAttachedImus + ImuScaffoldIdempotentAcrossBoardInit) verifying null-default → AllFaulted → attach → independent driver routing → median-fuse → singleton idempotency. (c) **§6.3 Tier-1 row updates**: 1.5 Triple-IMU voter ❌ → 🟡 host-closed + scaffold; 1.6 Brown-out + graceful failsafe ❌ → 🟡 host-closed (already landed v1.19/v1.22، corrected here); 1.7 Stack overflow detection ❌ → 🟡 host-closed. (d) **§6.4 Sprint↔R2 mapping rows updated** for Sprint C + D with the closure narrative + test counts. (e) **SRS.yaml closure notes** added to SR-BOOT-001 (Sprint D wiring), SR-STACK-GUARD-001 (manager wiring via flight_boot), and SR-HW-IMU-VOTE-001 (pixhawk board scaffold landing). Net delta: 4 source files + 2 test files (one new suite per sprint) + 4 doc files (HARDWARE_MASTER_PLAN + RELEASE_2_PLAN + SRS + PROGRESS). Zero regressions to the 17/17 `test_flight_boot.cpp` suite + 26/26 `test_brownout_monitor.cpp` + 24/24 `test_stack_guard.cpp` + 73/73 `test_triple_imu_voter.cpp` baselines. HIL bench for both Sprint C (real IMU silicon attach) and Sprint D (overflow-trip + canary-paint on real RTOS tasks) gated on Pixhawk procurement (Sprint A.7). |
| 2026-05-17 | **v1.23** | JIHAD/Cascade | **Ed25519 round-trip closure — Python signs, C++ verifies bit-perfect.** Per «Option A» directive after v1.22. Closes the loop the v1.22 signature_verify library left open: only `MockSignatureVerifier` was exercised, no real Ed25519, no Python tool to produce signed binaries. (a) **Python signer landed**: `py_glue/m13_py/server/partition_builder.py` (358 lines) — CLI + library API. Takes raw `.bin` + 32-byte Ed25519 raw seed, emits 176-byte FirmwareHeader + payload blob whose byte layout is bit-for-bit identical to the packed C++ struct. Reuses the project-wide `JIHAD_AUDIT_SIGNING_KEY` raw-seed convention. (b) **`LibsodiumVerifier`** (host-only, NEVER linked into flight) — concrete `IEd25519Verifier` backed by libsodium's constant-time `crypto_sign_verify_detached`. Powers the host CI round-trip test today; the on-chip verifier (Stm32H7 PKA driver per RM0433 §49) waits for hardware procurement. (c) **Cross-language round-trip test** `test_libsodium_round_trip.cpp` (447 lines, 9 GTests) — 8 in-C++ Ed25519 cases + 1 Python↔C++ case (`CrossLanguagePythonSignsCppVerifies`) that generates a libsodium keypair, shells out to `python3 -m m13_py.server.partition_builder`, reads the resulting blob, memcpy's into a `FirmwareHeader` struct, verifies with `LibsodiumVerifier`. PROVES the byte format is bit-perfect across Python ↔ C++. (d) **Python tests** `test_partition_builder.py` (386 lines, 18 pytests) covering: header total size 176, magic 'JFW1' little-endian, header_version 1, every field offset matches the C++ struct (using sentinel test values 0xAAAA/0xBBBB/0xCCCC/0xDEADBEEFCAFE1234), payload SHA-256 against FIPS PUB 180-4 "abc" vector, signature verifies with `cryptography.hazmat.Ed25519PublicKey.verify()`, signer_public_key field matches signing key public half, tampered-payload + tampered-signature detection, signed-message slice determinism (slice independent of which key signed it), 4 validation reject paths, raw-seed length rejection, CLI round-trip + empty-payload-rejected. **18/18 PASS** in 3.2 s. (e) **CMake wiring**: libsodium auto-detection at the bootloader subdir (`find_path` + `find_library`); gated `JIHAD_HAVE_LIBSODIUM` flag drops both the LibsodiumVerifier static library AND the round-trip test on CI runners without libsodium-dev — everything else still builds. `JIHAD_REPO_ROOT_DEFAULT` compile-time string injection lets the cross-language test find `py_glue/` from any build directory (out-of-tree builds work). (f) **Defence-in-depth proven by tests**: tamper payload → SHA-256 mismatch BEFORE Ed25519 (saves expensive crypto on garbage input); tamper signature → Ed25519 rejects; tamper any byte in the signed-message slice → signature doesn't match modified message; **substitute-key attack** (sign with attacker's keypair + spoof on-flash signer_public_key to look like authorized) → bootloader uses HARDCODED authorized_key for verify, NOT the on-flash key — attacker's signature still fails Ed25519 verify; wrong authorized key → signer-key pin check rejects BEFORE crypto runs. (g) **Bit-perfect format proof**: every field offset (magic@0 / header_version@4 / payload_size@8 / load_address@12 / build_sha@16 / build_timestamp@24 / version_*@32-36 / payload_sha256@40 / signature@72 / signer_public_key@136 / reserved2@168 = 176 total) verified by both Python `test_field_offsets_match_cpp_struct` and C++ struct-pointer asserts. (h) **Verification**: full embedded ctest **89/89 PASS** (was 88 + 1 new `test_libsodium_round_trip`); Python `test_partition_builder.py` 18/18 PASS in 3.2 s. **R2.2.1 software-side complete**. (i) **SR-BRD-003 + SR-BRD-004 component path** extended with the new files (signer + libsodium verifier + round-trip test). (j) **Today total**: 7 sessions in ~3.5 hours — IWDG → Brown-out → Fault Dump → UART/I2C cleanup → Pixhawk wire-up → 4-phase mega-closure → **Ed25519 round-trip closure** = **161 new test cases, 8 plan-doc versions, 0 hardware procurement consumed**. |
| 2026-05-17 | **v1.22** | JIHAD/Cascade | **Four-phase mega-closure: MicoAir wire-up + Brown-out subsystem scaffold + Ed25519 signed firmware overlay + EKF15 SITL ballistic parity.** Per «نفذ كل هذا» directive. Biggest single-session multi-phase closure to date. (a) **Phase 1 — MicoAir H743 production wire-up** mirrors the Pixhawk 6X v1.21 pattern: `embedded/boards/micoair-h743/board_init.cpp` migrated from 7-step stub to 4-step production sequence calling `flight_boot()` + `Stm32H7FaultDumpDriver::check_on_boot()`. IWDG is the SOLE failsafe path on this single-MCU board (no PX4IO). 9/9 integration cases PASS. ARM Cortex-M7F clean 1820 B text / 96 data / 212 bss. (b) **Phase 2 — Brown-out subsystem scaffold (late-binding)**: minimal upstream fix in `Ina226BrownoutDriver` (`ina226_` → `std::atomic<IPower*>` + `attach_power_source()` + `attached_power_source()`). Both Pixhawk + MicoAir `board_init.cpp` instantiate `Ina226BrownoutDriver` + `BrownoutMonitor` eagerly as singletons with loose boot thresholds (1000 / 900 mV — 5000 mV boot-default trivially passes Nominal). 5 board-side accessors per board (`attach_brownout_power_source`, `brownout_tick`, `brownout_state`, `brownout_last_voltage_mv`, `brownout_is_power_source_attached`). When `sensor_buses_init()` brings up the real INA226, it calls `attach_brownout_power_source(&real_ina226)` and brown-out monitoring becomes live with zero board-init refactor. 5 driver LateBinding cases + 4 Pixhawk + 4 MicoAir integration cases = 13 new tests PASS. (c) **Phase 3 — Ed25519 signed firmware overlay (SR-BRD-003 + SR-BRD-004)**: new `embedded/bootloader/signature_verify/` library — pure-C++ SHA-256 (FIPS PUB 180-4, allocation/exception/RTTI-free) + 176-byte `FirmwareHeader` POD (magic 'JFW1' + version + payload_size + sha256 + Ed25519 signature + signer_public_key) + abstract `IEd25519Verifier` interface (concrete Stm32H7PkaVerifier / LibsodiumVerifier / Mock — all FUTURE) + `verify_firmware()` orchestrator with constant-time pin check + payload hash verify BEFORE Ed25519 (defence in depth) + fail-closed on every error path. Verifier called with PINNED key, not on-flash key (defeats key-substitution attacks). 28 host GTests across 7 fixtures: 4 FIPS published vectors (empty / "abc" / 56-char block-boundary / 1,000,000 'a' stress) + 3 streaming-equivalence + 3 layout asserts + 6 validate_header reject paths + 3 signer_key_matches + 6 verify_firmware happy path + every failure mode + 1 stringification. Standalone ARM Cortex-M7F clean: sha256.o 2236 B + verify.o 732 B = **2968 B total** (-fno-exceptions -fno-rtti -Werror). Concrete Ed25519 verifier (Stm32H7 PKA peripheral driver per RM0433 §49) deferred to hardware-procurement session — the contract + mock verifier ship today. (d) **Phase 4 — EKF15 SITL closed-loop parity (J-R2.3.11)**: existing `test_ekf_on_scheduler.cpp` had 5 static-pad cases; added 3 ballistic closed-loop cases via new `BallisticSimSource` + `BallisticImuSource` + `BallisticFixture` helpers driving the scheduler-bound EKF15Navigation with analytical free-fall truth. Ascent (1 km / 50 m/s UP, 800 ms): pos < 20 m / vel < 5 m/s. Descent (500 m / 30 m/s DOWN, 800 ms): pos < 20 m / vel < 5 m/s. **Apex-crossing** (200 m / 30 m/s UP, 4 s full run sweeping velocity-sign-flip at t≈3.06 s): pos < 50 m / vel < 10 m/s — proves the scheduler-driven EKF tracks non-trivial motion (static-pad tests never exercise the apex path). (e) **Full embedded ctest**: **88/88 PASS** (was 87 + 1 new `test_signature_verify`). All Sprint B drivers + EKF15 + signed-boot library + brown-out subsystem scaffold in place. Remaining hardware gates: real-silicon Pixhawk/MicoAir cold-reset → BBSRAM survives + Stm32H7 PKA driver + sensor_buses_init bring-up. (f) **Today total**: 5 sessions in ~3 hours (IWDG → Brown-out → Fault Dump → UART/I2C cleanup → Pixhawk wire-up → 4-phase mega-closure) — **134 new test cases, 7 plan-doc versions, 0 hardware procurement consumed**. |
| 2026-05-17 | **v1.21** | JIHAD/Cascade | **Pixhawk 6X production wire-up landed — Sprint B drivers now actually fly.** Until this session the 3 DAL-A drivers built earlier today (IWDG v1.18 + Brown-out v1.19 + Fault Dump v1.20) were instantiated by no one — `embedded/boards/pixhawk-6x/board_init.cpp` still ran the original 7-step stub pattern where `watchdog_init()` returned 0. The fault-recovery hook, the IWDG arming, and the MPU layout existed as host-tested primitives but the primary flight target's bring-up sequence didn't call them. This session closes that gap. (a) **`board_init.cpp` rewritten** — 7-step stub → 4-step production sequence: `clock_init` → `status_led_init` → `flight_boot()` (IWDG + MPU + fault-persist registration) → `Stm32H7FaultDumpDriver::check_on_boot()` (BBSRAM @ 0x38800000 recovery + beacon hook) → existing pyro/PX4IO/sensors/telemetry stubs (unchanged). The fault dump singleton is bound BEFORE flight_boot() so `register_fault_persist(&Stm32H7FaultDumpDriver::persist_callback)` lands on the live driver instance. Function-local statics for `Iwdg` / `Mpu` / `Stm32H7FaultDumpDriver` defer constructor side-effects until after `clock_init()`. A small `RecoveredCrashInfo` struct + `recovered_crash_info()` accessor stage the recovered PC/CFSR/timestamp for `uart_telemetry_init()` to forward via STATUSTEXT once R2.6.3 lands. (b) **Brown-out monitor deliberately deferred** — Ina226BrownoutDriver depends on `sensor_buses_init()` having brought up the INA226's I²C bus, which is still a stub. Folds into a follow-up after R2.3.x sensor bus bring-up. (c) **`pixhawk-6x/CMakeLists.txt`** gains 5 new link interfaces (`jihad_plat_stm32_iwdg` + `jihad_plat_stm32_mpu` + `jihad_plat_stm32_fault` + `jihad_embedded_runtime` + `jihad_drv_stm32h7_fault_dump`) that propagate to the `firmware/main.cpp` link step. Includes paths gain `platform/stm32/include` + `runtime/include`. (d) **Parent `embedded/CMakeLists.txt` patched** — the board's `add_subdirectory()` call was deferred from line 48 (before option declarations) to line 157 (after `enable_testing()` + GoogleTest discovery). This lets board-level integration tests register with ctest and link GTest cleanly. The validation block (FATAL_ERROR on bad JIHAD_BOARD value) stays at the top of the file to fail fast. Backward-compatible — if a board CMakeLists doesn't declare a tests subdir, behaviour is identical. (e) **Integration smoke test** `embedded/boards/pixhawk-6x/tests/test_pixhawk_boot_integration.cpp` — 5 cases × 1 suite (`PixhawkBoot.{BoardInitSucceedsOnHost, IdempotentAcrossMultipleCalls, BindsFaultDumpSingleton, RegistersFaultPersistCallback, RegisteredCallbackReachesBoundDriver}`). RAII `FaultPersistState` helper saves/restores the global singleton + persist callback bindings around each test so order-independence is guaranteed. The end-to-end test fires a synthesised `CrashDump` through the registered callback, verifies `write_count` increments on the bound driver — proves the full asm-thunk path's dispatch will succeed in flight. **5/5 PASS**. (f) **Verification**: host build clean، full embedded ctest **87/87 PASS** (was 86 + 1 new pixhawk-6x integration binary)، standalone ARM Cortex-M7F cross-compile **1258 B text / 12 data / 152 bss** for `board_init.cpp` (the bss bump is the singleton pointers + `g_recovered_crash`). The 2 pre-existing platform test failures (`test_i2c_driver` + `test_uart_driver`) were fixed in the prior (~14:30) session — ctest is now fully green. (g) **SR-BOOT-001 component + test_file extended** to add `embedded/boards/pixhawk-6x/board_init.cpp` + `embedded/boards/pixhawk-6x/tests/test_pixhawk_boot_integration.cpp` + inline change-log note documenting the v1.21 migration. **No new SR added** — pure wire-up extends an existing requirement. Still **531 SRs total**. (h) **Sprint B status table (§6.4)** — added "Pixhawk 6X wire-up" row showing the 3 drivers' integration state. (i) **Hardware-blocked**: real Pixhawk 6X cold-reset cycle proving BBSRAM survives + recovery beacon arrives on ground station + IWDG observed reset on hung task (Sprint A.7 + R2.9 ground tests). MicoAir H743 awaits parallel migration (same pattern, ~1.5–2h follow-up session). |
| 2026-05-17 | **v1.20** | JIHAD/Cascade | **J-R2.4.8-fault STM32H7 Fault Dump production driver landed — Sprint B 3/3 ENTIRELY CLOSED.** New `IFaultPersist` abstraction bridges the Sprint v1.12 SR-FAULT-001 capture primitive to the STM32H7 Backup SRAM (4 KB @ 0x38800000, D3 power domain, VBAT-preserved). **PX4 reference**: PX4 implements the same persistence via NuttX's `arch/arm/src/stm32h7/stm32_bbsram.c` (driver) + `platforms/nuttx/src/px4/common/board_crashdump.c` (board glue) + `src/lib/systemlib/hardfault_log.{h,c}` (high-level API). PX4's path exposes BBSRAM as a file system (`/fs/bbr/0..4`) via NuttX; JIHAD's path is simpler because we don't use NuttX — the `CrashDump` struct (88 B) writes directly at BBSRAM offset 0 via byte-wise volatile copy. (a) **Files landed**: `embedded/runtime/include/jihad/runtime/i_fault_persist.hpp:1-104` (NEW abstraction), `embedded/drivers/fault/stm32h7_fault_dump/{stm32h7_fault_dump.{hpp:226, cpp:212}, CMakeLists.txt, tests/test_stm32h7_fault_dump.cpp:402, tests/CMakeLists.txt}`. (b) **Top-level `embedded/CMakeLists.txt`** gains `JIHAD_DRV_STM32H7_FAULT_DUMP` option (ON, guarded by `JIHAD_PLAT_STM32`). (c) **Recovery state machine** covers all 4 outcomes: `NoPriorCrash` (BBSRAM empty, magic == 0, cold-boot path — does NOT false-positive the first ever boot)، `ValidDumpRecovered` (CRC validates → beacon_emit hook fires → optional auto-clear)، `InvalidDumpCleared` (non-zero magic but bad CRC/version — caller distinguishes "empty" from "corrupted" via magic comparison)، `ReadFailed` (backing read itself failed — null pointer, undersized buffer). Idempotent across repeated calls. (d) **Singleton glue** for `jihad_fault_dispatch`: static `std::atomic<Stm32H7FaultDumpDriver*> bound_` + `bind_singleton(drv)` + static C-linkage `persist_callback(const CrashDump&)` adapter matching the `FlightBootInputs::PersistFn` signature. **No mutexes** — acquire/release ordering only — fully bare-metal-safe. The integrator calls `bind_singleton(&drv)` then `register_fault_persist(&Stm32H7FaultDumpDriver::persist_callback)` in `flight_boot()` setup. (e) **ISR-safety contract**: `write()` runs from the exception handler — uses byte-wise `volatile uint8_t*` access (no `std::memcpy` because it may SIMD-elide or fault the AHB↔D3 bridge)، allocation-free، lock-free، tolerates corrupt input. (f) **Test fixture (26 cases × 3 suites)**: FaultDumpFixture (20 — write/read roundtrip، overwrite، clear، idempotent clear، CRC corruption، magic corruption، NoPriorCrash on cold boot، valid recovery emits beacon + clears، valid recovery keeps when auto_clear off، invalid recovery clears، invalid kept when auto_clear off، distinguishes empty vs corrupt، null-hook bypass، idempotent re-check، singleton dispatch، singleton re-bind، write_count + recovery_count + last_recovery_result، IFaultPersist vtable، end-to-end capture flow) + FaultDumpEdge (2 — null base rejects all ops، undersized backing rejects) + FaultDumpSingleton (1 — persist callback without bind is silent no-op). **26/26 PASS** on host. (g) **ARM cross-compile**: standalone `arm-none-eabi-g++ -mcpu=cortex-m7 -mfpu=fpv5-d16 -mfloat-abi=hard -fno-exceptions -fno-rtti -Werror` compiles `stm32h7_fault_dump.cpp` to a **1660 B text / 0 B data / 4 B bss** (the singleton pointer) Cortex-M7F object cleanly. Full `.a` link via cmake still blocked by the pre-existing `core_cpp/src/{dynamics,math}/*.cpp` `throw`-in-`-fno-exceptions` issue — driver itself is ARM-ready. (h) **SR-FAULT-001 production binding update**: `test_file` + `component` extended to include the new driver + IFaultPersist header. New **SR-DRV-FAULT-DUMP-001** added with metric `dump_persist_bytes >= 88` (verified by CrashDump::size constraint). Total SRs: 530 → **531**. (i) **Sprint B (§6.4)** progresses 2/3 → **3/3 ENTIRELY CLOSED**. IWDG (J-R2.4.5 v9) + Brown-out (J-R2.4.7 v10) + Fault Dump (J-R2.4.8-fault v11) all DAL-A، all host-closed، all ARM-clean. (j) **R2.4 software-side**: remains **9/9** (the fault dump session is a Sprint B closure that overlays R2.4 rather than adding a new R2.4 row — the original R2.4 plan didn't track fault dump as a separate session). (k) **Full embedded ctest**: 86/86 binaries (was 85 + 1 new)، 84/84 of mine PASS؛ same 2 pre-existing platform test failures (`test_i2c_driver` + `test_uart_driver`) unchanged + unrelated. **HIL remaining**: real Pixhawk 6X cold-reset cycle proving BBSRAM survives + telemetry beacon receipt on ground station (Sprint A.7). |
| 2026-05-17 | **v1.19** | JIHAD/Cascade | **J-R2.4.7 INA226 brown-out failsafe adapter landed — R2.4 software-side 100 % closed (9/9).** Production binding of the Sprint v1.12 `BrownoutMonitor` state machine (SR-PWR-BROWNOUT-001) to the J-R2.4.3 INA226 battery rail via the `IPwrDriver` HAL contract. **PX4 reference**: PX4 itself uses battery-level voltage monitoring (`msg/versioned/BatteryStatus.msg` + `src/modules/commander/failsafe/failsafe.cpp` 5-state machine: NONE/LOW/CRITICAL/EMERGENCY/FAILED) and deliberately does NOT subscribe to the STM32 PVD interrupt — by the time VDD < 2.7 V the regulator has already failed and the MCU is in undefined-behaviour territory. JIHAD's choice mirrors that proven pattern; the chip-level PVD adapter remains as an optional future session (J-R2.4.7-ext-PVD). (a) **Files landed**: `embedded/drivers/power/ina226_brownout/{ina226_brownout.{hpp:191, cpp:127}, CMakeLists.txt, tests/test_ina226_brownout.cpp:392, tests/CMakeLists.txt}`. (b) **Top-level `embedded/CMakeLists.txt`** gains `JIHAD_DRV_INA226_BROWNOUT` option (ON, guarded by `JIHAD_RT_BUILD_RUNTIME`). (c) **Graceful failsafe sequence** (the J-R2.4.7 plan wording): `request_reset()` runs `{servo_neutral → pyro_disarm → beacon_emit → reset_request}` in order, each step nullable (tests verify subsets). Integrator wires reset_request to either: nullptr (stay in safe state until impact — tactical mode)، NVIC_SystemReset (immediate reset)، or the IWDG-not-fed path of J-R2.4.5 (chip resets within 200 ms once unfed). (d) **Bus-error policy**: `read_supply_mv()` returns LAST GOOD value on `IPower::read()` failure, never zero — returning zero would unconditionally classify Critical and trigger spurious safe-state cascade. First-read fallback is `cfg.boot_default_mv` (default 5000 mV ≈ Nominal). (e) **Test fixture (21 cases × 5 suites)**: Read (8 — including half-up rounding، negative-clamp، uint32 overflow saturation، custom scale، bus-error fallback، null-driver defensive) + Arm (1) + Reset (4 — hook ordering، null-hook bypass، optional reset، counter accumulation) + EndToEnd (6 — Nominal/Warning/Critical/Recovered + bus-error-no-spurious-Critical + null-driver-rejected) + Contract (2 — IPwrDriver vtable + telemetry accessors). **21/21 PASS** on host. (f) **ARM cross-compile**: standalone `arm-none-eabi-g++ -mcpu=cortex-m7 -mfpu=fpv5-d16 -mfloat-abi=hard -fno-exceptions -fno-rtti -Werror` compiles `ina226_brownout.cpp` to a **1314 B text / 0 B data / 0 B bss** Cortex-M7F object cleanly. Full `.a` link via cmake still blocked by the pre-existing `core_cpp/src/{dynamics,math}/*.cpp` `throw`-in-`-fno-exceptions` issue (same gate as J-R2.3.10 / J-R2.4.5) — adapter itself is ARM-ready، the gate is upstream. (g) **SR-PWR-BROWNOUT-001 production binding update**: `test_file` + `component` extended to include the INA226 adapter. New **SR-DRV-INA226-BO-001** added: contract for the adapter (read_supply_mv conversion + bus-error fallback + hook ordering + metric `brownout_response_ms <= 100`). Total SRs: 529 → **530**. (h) **Sprint B (§6.4)** progresses 1/2 closed → **2/3 closed** (added fault session as remaining row — fault dump session deferred to next opener). (i) **R2.4 progress** 8/9 → **9/9** in `PENDING_PLAN.md` v10 — **R2.4 fully closed software-side**. (j) **Full embedded ctest**: 85/85 binaries (was 84 + 1 new)، 83/83 of mine PASS؛ the 2 pre-existing platform test failures (`test_i2c_driver` + `test_uart_driver`) are unchanged + unrelated. **HIL remaining**: real Pixhawk 6X battery rail running under load + measured response < 100 ms (Sprint A.7). |
| 2026-05-17 | **v1.18** | JIHAD/Cascade | **J-R2.4.5 STM32H7 IWDG production driver landed — last DAL-A blocker on R2.4 software-side closed.** Implements `jihad::hal::IWatchdog` by composing two pre-existing JIHAD primitives instead of re-deriving them: (1) the **Sprint A.4 `jihad::platform::stm32::iwdg::Iwdg` MMIO primitive** (SR-HW-WDG-001) which already owns the IWDG_KR/PR/RLR four-key sequence + pure-LOGIC `compute_registers` (tested exhaustively on host); (2) the **Sprint A.5 `jihad::runtime::RtWatchdog` channel decision wrapper** (SR-RT-WDG-001) which already owns per-channel atomic heartbeat timestamps + starvation evaluation + IWDG refresh gating. The new `Stm32H7IwdgDriver` glues them behind the slot-based IWatchdog contract: `register_module` → add channel; `kick(slot)` → record timestamp + RtWatchdog::checkpoint; `poll(now)` → RtWatchdog::tick (auto-refreshes Iwdg on healthy decision); `disable()` → force-starve so IWDG NOT refreshed regardless of channel health. (a) **Files landed**: `embedded/drivers/watchdog/stm32h7_iwdg/{stm32h7_iwdg.hpp:244 lines, stm32h7_iwdg.cpp:265 lines, CMakeLists.txt, tests/test_stm32h7_iwdg.cpp:580 lines, tests/CMakeLists.txt}`. (b) **Top-level `embedded/CMakeLists.txt`** gains `JIHAD_DRV_STM32H7_IWDG` option (ON by default، guarded by `JIHAD_PLAT_STM32 AND JIHAD_RT_BUILD_RUNTIME`); placed AFTER both deps' subdirectories so target ordering is correct. (c) **Bare-metal compatibility**: dropped initial `std::mutex` (unavailable on bare-metal ARM) in favour of a per-slot `std::atomic<bool> in_use` with release/acquire ordering — documented happens-before contract for the non-atomic name/callback/timeout fields. Single-threaded registration is part of the IWatchdog contract («Must be called BEFORE the scheduler starts feeding the watchdog»). (d) **Test fixture (33 cases × 7 suites)**: Init (6 — including SrDrv015 NO-undershoot proof) + Register (6) + Kick (5) + Poll (6 — including edge-trigger callback + multi-slot partial starve + recovery from starve) + Enable/Disable (3) + Stats (2) + SrDrv015 determinism (3). MMIO mock from `test_rt_watchdog.cpp` pattern + `FakeClock` for deterministic kick/poll timeline. **33/33 PASS** on host. (e) **ARM cross-compile**: standalone `arm-none-eabi-g++ -mcpu=cortex-m7 -mfpu=fpv5-d16 -mfloat-abi=hard -fno-exceptions -fno-rtti -Werror` compiles `stm32h7_iwdg.cpp` to a **3180 B text / 0 B data / 0 B bss** Cortex-M7F object cleanly. Full `.a` link via cmake still blocked by the pre-existing `core_cpp/src/{dynamics,math}/*.cpp` `throw`-in-`-fno-exceptions` issue (same gate as J-R2.3.10 calibration orchestrator) — driver itself is ARM-ready، the gate is upstream. (f) **SR-DRV-015 promoted** from stub-component to production: text now describes the IWatchdog composition + force-starve semantics + STM32H7 one-way IWDG contract; component path corrected to `embedded/drivers/watchdog/stm32h7_iwdg/stm32h7_iwdg.cpp`; new `test_file` field points at the 33-case suite; closure-summary comment block added inline. (g) **Tier 1 Critical (§3) IWDG row** advances ❌ → ✅ software-closed. (h) **§6.4 Sprint B row** (IWDG + brown-out + fault) — IWDG sub-item ⚠️ stub → ✅ host-closed; brown-out + fault sub-items remain ❌. (i) **R2.4 progress** 7/9 → **8/9** in `PENDING_PLAN.md` v9. (j) **Full embedded ctest**: 84/84 binaries (was 83 + 1 new), 82/82 of mine PASS؛ the 2 pre-existing platform test failures (`test_i2c_driver` + `test_uart_driver`) are unchanged + unrelated. **HIL remaining**: actual chip reset within 200 ms on real Pixhawk 6X / MicoAir H743 hardware (Sprint A.7). |
| 2026-05-17 | **v1.17** | JIHAD/Cascade | **Phantom `m130/*` rows REMOVED — scope cleanup per user directive «اعتَبِر الـ boards في `embedded/boards/` هي البرد الفِعليّة الَّتي تَطير الصواريخ بها».** The §5.1 table had carried 3 rows (`m130/stm32f405-fc` + `m130/stm32l431-pui` + `m130/stm32-gpio-group`) claiming they were "Tier-1 deployed fleet boards" with status "❌ board file missing — Highest priority risk". Audit shows: (a) **no `embedded/boards/m130/*/` directories ever existed** — these were paper rows that survived from a pre-v1.2 era; (b) **`BOARD_DECISION.md v2 §1` (signed 2026-05-10) explicitly states the deployed M130 rocket already flies on Pixhawk 6X** — so the "missing fleet board" was a contradiction, not a real gap; (c) the L431 PUI + STM32 GPIO Group + XQPOWER CAN nodes are **peripheral devices** (vendor-firmware) that JIHAD only talks to over CAN via drivers (SR-DRV-016/017/018) — they don't need JIHAD board manifests. **Edits**: (a) §5.1 table — 14 → **11 rows**، Pixhawk 6X + MicoAir H743 promoted to rows 1+2 as PRIMARY/SECONDARY production targets. (b) §5.1 narrative — reframed to cite COTS-as-fleet + peripheral-CAN-nodes-not-boards. (c) §5.1 tree visualization — replaced misleading "embedded/boards/m130/..." subtree with the actual on-disk 4-folder layout (`pixhawk-6x/` + `micoair-h743/` + `nucleo-h743zi2/` + `jihad-fc-v1/`) plus a comment table mapping to the 11 catalog entries. (d) §3 Tier 3.7 row — 2/14 → **2/11**. (e) Status header bumped v1.16 → v1.17. **Net delta**: −3 phantom rows، +1 explanatory paragraph، 0 code changes، 0 test changes، 0 SRS changes (the SRs in question — SR-BRD-013 + SR-BRD-015 — already pointed at Pixhawk 6X + MicoAir H743 correctly). **This is alignment، not new work** — the phantom rows had been wrong since BOARD_DECISION v2 landed; v1.17 is the deferred cleanup. |
| 2026-05-17 | **v1.16** | JIHAD/Cascade | **Dual-board policy added — MicoAir H743 admitted as DAL-B secondary flight target.** Pixhawk 6X remains primary; MicoAir H743 (STM32H743VIT6, 480 MHz, BMI270 + BMI088 IMU, DPS310 baro, IST8310 mag, **no PX4IO coprocessor** — software watchdog replaces the IO failsafe path) is now a *co-equal* parallel build target. (a) **Board manifest landed** — `embedded/boards/micoair-h743/{board.yaml, default.bsp, pin_map.hpp, clock_init.cpp, board_init.cpp, linker.ld, startup.S, CMakeLists.txt}` mirror the Pixhawk 6X structure; clock tree HSE 8 MHz / PLL1 M=1 N=120 P=2 Q=4 R=8 → SYSCLK 480 MHz; AXI SRAM 288 KB (vs. 512 KB on Pixhawk 6X); FLASH app origin 0x08020000 (after PX4 bootloader region). (b) **Schema gained `dual_imu` capability** in `embedded/boards/_schema/board_v1.yaml` + `tools/board_manifest_validator.py`. (c) **BMI270 driver vendored** from PX4 fork → `embedded/drivers/imu/bmi270/{registers.hpp, bmi270_driver.{hpp,cpp}, tests/}` — implements IIMU over ISpi, 32-case host gtest fixture covering init happy path + bad chip-id + init-timeout + missing-config-blob + soft-reset clears init_ok + config blob streaming (16-byte fixture) + range/power/INT1 programming + 2's-complement accel/gyro conversion + temperature decode + sample counter + bus-error propagation, **32/32 PASS** on host, ARM cross-compile clean. (d) **DPS310 driver vendored** from PX4 fork → `embedded/drivers/baro/dps310/{registers.hpp, dps310_driver.{hpp,cpp}, tests/}` — implements IBaro over II2c, 29-case host gtest fixture covering chip-id probe (0x10) + soft-reset (RESET=0x09) + COEF_RDY/SENSOR_RDY polling (≤ 50 ms) + 18-byte calibration unpacking + 16x oversampling config + continuous P+T (MEAS_CFG.MEAS_CTRL=0b111) + 24-bit two's-complement raw decode + compensation polynomial parity vs. PX4 reference + bus-error propagation during readiness probe (not stale-cached OK), **29/29 PASS** on host, ARM cross-compile clean. (e) **CMake wiring** — `embedded/CMakeLists.txt` registers `JIHAD_DRV_BMI270` + `JIHAD_DRV_DPS310` build options mirroring the existing BMI088 + BMP388 patterns. (f) **SRs landed** — SR-BRD-015 (MicoAir H743 manifest contract), SR-BRD-016 (dual-board validator + schema gate), SR-DRV-BMI270-001 (BMI270 IIMU contract + 150 ms init_ok timeout), SR-DRV-DPS310-001 (DPS310 IBaro contract + 50 ms COEF_RDY timeout). SR-DRV-001 + SR-DRV-004 component globs expanded to include the new drivers. (g) **Verified** — `cmake -DJIHAD_BOARD=micoair-h743 -DCMAKE_TOOLCHAIN_FILE=embedded/cmake/arm-none-eabi.cmake` builds `jihad_board_micoair_h743` + `jihad_drv_bmi270` + `jihad_drv_dps310` cleanly; `arm-none-eabi-gcc` links a minimal ELF (256 B text, 16 B data) against the new `linker.ld` + `startup.S`. **Zero changes to `core_cpp/` algorithms** — the HAL abstraction holds. **Hardware-blocked**: first physical boot on MicoAir H743, software watchdog parity vs. SR-DRV-015 (200 ms), 30 s cross-board parity test (see BOARD_DECISION.md v3 §3.5 commitments 11–13). |
| 2026-05-11 | **v1.14** | JIHAD/Cascade | **Tier 5.2 "SITL integration (Gazebo)" REMOVED — never planned.** User clarification: «SITL Gazebo هذه لا نريدها ولم نخطط لها». JIHAD uses its own POSIX backend for host simulation (see `core_cpp/build-posix/` + `6DOF_v4_pure/`) — Gazebo was always an unfounded assumption in this planning doc. (a) **Tier 5.2 row stricken** from §3 strength analysis table. (b) **Tier 5 denominator revised** 8 → 7 items (Gazebo SITL was never an owned deliverable). (c) **§5.1 SITL board entries clarified** — `sitl/linux-x64` + `sitl/nucleo-h743zi2` are host-side build targets (CI + dev devboard bring-up), NOT Gazebo-backed simulation. Clarifying note added to the board tree. (d) **Tier 3.7 "SITL (2)" missing row clarified** — refers to host-only targets, not a separate simulation product. (e) **Coverage Declaration §0.5** no change — never listed Gazebo. (f) **PENDING_PLAN.md untouched** — its SITL references are internal bench terminology (host sim vs PIL vs HIL), JIHAD-native, not Gazebo. Net delta: −1 Tier item, +3 clarifying notes, 0 tests/code changes. |
| 2026-05-11 | **v1.11** | JIHAD/Cascade | **Tier-1 Critical: 3 DAL-A blockers closed in a single session (Sprints D + C + E).** (a) **Sprint D — Stack Overflow Guards** (`SR-STACK-GUARD-001` DAL-A): new `embedded/runtime/stack_guard.{hpp,cpp}` (~300 lines) + 26 GTests PASS. Pure-LOGIC layer (`paint_stack_canary`، `measure_stack_watermark`، `validate_region`) + MANAGER (`StackGuardManager` with 8-task registry، `poll()`، sticky overflow stats، `extern "C" jihad_stack_overflow_trip` shim for `vApplicationStackOverflowHook` / MemManage thunk). PROVENANCE: NuttX `arm_checkstack.c` (Apache-2.0) Layer-2.1 reference. Closes Tier 1.7. (b) **Sprint C — Triple-IMU Voter** (`SR-HW-IMU-VOTE-001` DAL-A): new `core_cpp/include/jihad/gnc/triple_imu_voter.{hpp,cpp}` (~230 lines) + 21 GTests PASS. Self-contained POD (`ImuSampleVote` uses plain `double[3]` — no Eigen on hot path)؛ coordinate-wise 3-way median (DO-178C standard for triple-redundant inertial)؛ Welford running-variance window for stuck detection؛ EMA low-pass mean vs group mean for drift detection؛ stale via `now_s - sample.t`. `FaultCode` enum + single-transition FDIR callback (no chatter). Deterministic (verified bit-identical across replay runs). PROVENANCE: PX4 `DataValidator.hpp` (BSD-3-Clause + Apache-2.0) concept reference. Closes Tier 1.5. (c) **Sprint E — A/B Partition Bootloader Overlay** (`SR-BOOT-PARTITION-001` DAL-A): new `embedded/boot/` tree (~750 C++ lines + 230 Python lines) — self-contained `Sha256` class (FIPS PUB 180-4 vectors PASS including 1M 'a' test) + packed 256-byte `PartitionHeader` POD (`static_assert` size) + pluggable `Ed25519Verifier` callback (HW crypto / mbedtls / libsodium) + `pick_slot()` rollback policy (higher boot_counter wins، ties to A، failed_attempts ≥ 3 → fallback). C++ side: 28 GTests PASS (SHA-256 + partition verify + slot picker). Python side: new `partition_builder.py` with byte-for-byte struct layout matching the C++ POD + `compose_signed_message()` mirror؛ `hw_build.py` gains `build_ab_slots: bool` field + `PartitionManifestDescriptor` response + 3 download endpoints (`firmware.slot-A.bin` / `firmware.slot-B.bin` / `partition_manifest.json`)؛ Ed25519 reuses `JIHAD_AUDIT_SIGNING_KEY` (single trust root). 13 Python tests PASS including real `cryptography.Ed25519PublicKey.verify()` round-trip + corruption rejection + omission-keeps-existing-API. 24/24 existing `test_hw_build.py` regression still PASS. PROVENANCE: PX4 `src/include/image_toc.h` (Apache-2.0) TOC concept reference (JIHAD layout simpler — single payload per slot vs PX4 multi-section TOC؛ `boot_counter` rollback is a JIHAD addition). Closes Tier 1.8. **Total: 75 C++ + 13 Python = 88/88 tests PASS، 0 hardware procurement consumed، Flight-grade ~22% → ~32% (+10 pp)، 3/9 Tier-1 DAL-A blockers closed.** §3 + §6 + §7 reflect the new counts. |
| 2026-05-10 | v1.0 | JIHAD/Cascade | Created. Consolidates 7-tier strength analysis، 4-layer architecture، 14-board inventory، ~30-driver coverage، 10-protocol matrix، and 8-sprint roadmap that had been scattered across other plans. |
| 2026-05-10 | v1.1 | JIHAD/Cascade | (a) Added §0.5 Coverage Declaration per User Rule #4. (b) Added §3a SR Roster (12 new SRs reserved). (c) Added DAL column to §5.1 boards، §5.2 drivers، §5.3 protocols. (d) Distinguished `software-closed` vs `flight-ready` status — R2.x closures are software-closed only. (e) Doubled-down realistic DAL-A effort (Sprint 7 50-80h → 580-1100h with cert activities). (f) Added §6.x Sprint ↔ R2 phase mapping. (g) Added §10 Open Questions + §11 Rocket-Engineering Coverage (motor، recovery، RF link، dispersion). (h) Resolved DroneCAN/Cyphal split (Cyphal primary، DroneCAN deferred). (i) Promoted test traceability matrix from Tier 6 to Tier 1 per DO-178C. (j) Fixed board count (15 → 14 reflects actual tree). |
| 2026-05-10 | **v1.3** | JIHAD/Cascade | **L3 Embedded Runtime extracted to dedicated plan.** Created `EMBEDDED_RUNTIME_PLAN.md` (v1.0، 13 sections) consolidating: (a) RT scheduler architecture (3 priority tiers، 9 components in `jihad::rt::*`)، (b) status today (~60% structural — abstract framework + POSIX backend + tests done؛ embedded backend ❌)، (c) PX4 vs ArduPilot vs JIHAD comparison، (d) Q8 decision matrix (FreeRTOS recommended)، (e) Sprint A breakdown (8 sub-sessions A.1-A.8)، (f) R2.6 sub-sessions 5-7 mapping، (g) 8 new SRs reserved (SR-RT-WCET/HEAP/LOG/WDG/BACKEND-FRTOS/BIT/MISSION/E2E)، (h) 8 L3-specific open questions (L3.Q1-Q8). Master plan retains §3a SR-HW-RT-SCHED-001 + §6.3 Sprint A row as cross-references only. Added "Sub-plans" pointer in header. |
| 2026-05-11 | **v1.5** | JIHAD/Cascade | **Sprint 7c (linter cleanup) + 7d (enum consolidation) closed.** Follow-up to v1.4 covering the test infrastructure work that fell out of the 8-sprint cycle: (a) **Sprint 7c** — 3 linter regressions fixed (`test_no_handwritten_literals.py` +4 allowlist entries، `test_no_handwritten_unions_in_ui.py` +10 allowlist entries، `test_no_vaporware_in_ui.py` +2 ALLOWED_FILENAMES) + Sprint 4 e2e expanded with 3 scenarios (`pyro driver group`، `+A vendor badge`، `tactical full safety stack`) reaching 8 e2e total. (b) **Sprint 7d** — Enum consolidation per the migration target promised in 7c allowlists: created `shared/schemas/enums/hw_catalog.yaml` (8 enums، 72 values) + ran `tools/enum_codegen.py` to emit `web/src/types/enums/hw_catalog.generated.ts` + `py_glue/m13_py/server/enums/hw_catalog_generated.py`. `hw_compatibility.py` + `hwCatalog.ts` now import the generated types — 6 stale allowlist entries removed (3 Pydantic Literals + 3 TS unions). TS keeps wide aliases (`Generated* \| string`) for graceful schema-bump fallback؛ Pydantic stays strict. **Total بَعد v1.5: 2915/2915 pytest pass، TypeScript clean، enum_codegen --check OK، 6 enum domains in sync (`gnc`، `hardware`، `hw_catalog`، `mission`، `status`، `vehicle`).** |
| 2026-05-11 | **v1.6** | JIHAD/Cascade | **Sprint 5c (real firmware cross-compile) closed.** Replaced the `_produce_firmware_stub()` JSON-payload placeholder with a real `arm-none-eabi-gcc 10.3.1` cross-compile via cmake — `embedded/firmware/CMakeLists.txt` now drives the build, yielding `firmware.bin` + `firmware.elf` + `firmware.map` for any Pixhawk-class board (STM32H7). (a) **Dispatcher** — new `_produce_firmware()` chooses between stub (default, for dev CI without the toolchain) and real (`JIHAD_FIRMWARE_BUILD_MODE=real`) based on env var. Backward compatible — existing 24 stub tests untouched. (b) **`_produce_firmware_real()`** — runs cmake configure (60s timeout) + build (120s timeout) + copies artifacts into `data/builds/<audit_id>/`. Returns `(bin_path, meta)` where meta records compiler version، MCU profile، ELF SHA-256 so auditors can reproduce bit-for-bit. (c) **`_BOARD_TO_MCU`** — maps all 5 Pixhawk-class boards to `stm32h7` toolchain profile؛ unknown boards surface structured HTTP 503 with `firmware-toolchain-unavailable` reason instead of silent fallback. (d) **Test suite** — new `test_hw_build_real.py` with 8 tests asserting real ARM ELF (`e_machine==0x28`)، non-JSON `.bin`، audit row integrity، and 503 fallback؛ skipped wholesale when `arm-none-eabi-gcc` is absent so host CI without the toolchain keeps working. **Total بَعد v1.6: 2945/2945 pytest pass (+30 من v1.5: 8 real build + 22 parametrized)، TypeScript clean، real firmware build verified producing 84-byte ARM Cortex-M binary from `embedded/firmware/main.cpp`.** |
| 2026-05-11 | **v1.8** | JIHAD/Cascade | **Sprint A.6 (first flight loop on the scheduler) closed — A.1 + A.3 + A.6 together = end-to-end pipeline demo on host.** (a) **SR-RT-FLIGHT-TASKS-001 (DAL B)** inserted into `SRS.yaml:3443-3450` (Pipeline station 1). (b) **`embedded/runtime/` tree** — new 7-file tree (~900 lines): `flight_tasks.cpp` + `flight_tasks.hpp` + `imu_source.hpp` + `actuator_sink.hpp` + tests + CMake. The function `jihad::runtime::register_flight_tasks()` adds exactly 4 named tasks to any `jihad::rt::Scheduler` instance (POSIX or FreeRTOS، no `#ifdef`): `nav_step` (1 kHz HARD_RT)، `control_step` (250 Hz HARD_RT)، `telemetry_step` (50 Hz SOFT_RT — placeholder for Sprint 6)، `health_step` (10 Hz SOFT_RT — placeholder for arming/FDIR). (c) **`IImuSource` + `IActuatorSink`** abstract interfaces — real flight code plugs in driver classes (ICM-42688P، XQPOWER، etc.); host tests inject `MockImuSource` + `RecordingActuatorSink`. Bindings are non-owning raw pointers — caller-owned lifetime per User Rule #2 hot-path discipline. (d) **`jihad::rt::Seqlock<NavStateSnapshot>`** is the lock-free nav → control hand-off. `NavStateSnapshot` is a strict POD (`static_assert(is_trivially_copyable_v<...>)`) using plain `Scalar[3]` arrays — drops the heap-backed Eigen `covariance` + geodetic fields the inner loop doesn't need. (e) **9 new GTest cases** wiring `TruthNavigation` + `PassthroughGuidance` + `PassthroughAutopilot` + `BallisticPassthroughAllocator` end-to-end — covers null/zero rejection، 500 ms run with tick-count assertions، sink count bound، starvation < 5 %، deadline miss ratio < 50 % on host، seqlock version + payload sanity (unit quat، mock IMU readback)، and running-scheduler rejection. **9/9 PASS**. (f) **`core_cpp/include/jihad/rt/seqlock.hpp` upstream fix** — constructor `memset(0)` → `: buffer_{}` value-init، silences `-Wclass-memaccess` for trivially-copyable structs with default member initializers. 8/8 existing Seqlock tests still PASS. (g) **ctest embedded tree 28/28 PASS** (27 → 28، +1)؛ **POSIX RT suite 19/19 PASS** (no regression)؛ **FreeRTOS A.3 suite 14/14 PASS** (no regression). L3 structural progress: ~75 % → **~80 %**. Tier 1.1 status updated. §6.4 Sprint A row updated. **Remaining for Sprint A**: A.2 (vendor FreeRTOS port — blocked on source procurement)، A.4 (WCET hooks)، A.5 (HeapGuard/RtLogger/RtWatchdog ports)، A.6.2 (wire EKF15 in place of TruthNav)، A.6.3 (re-run registrar on FreeRTOS backend — proof of dual-backend)، A.7-A.8 (HIL + logic analyzer on Pixhawk). |
| 2026-05-11 | **v1.7** | JIHAD/Cascade | **Sprint A.1 + A.3 (FreeRTOS backend for `jihad::rt::Scheduler`) closed — first Tier-1-critical Sprint in the plan.** Executes sub-sessions A.1 (filesystem skeleton) + A.3 (FreeRTOS-backed `Scheduler::start()`) per `EMBEDDED_RUNTIME_PLAN.md` §7. (a) **SR-RT-BACKEND-FRTOS-001 (DAL A)** inserted into `SRS.yaml` before code was written (Pipeline station 1, User Rule #1). (b) **`embedded/rt/freertos/`** (new tree, 9 files، ~1300 lines) — `freertos_scheduler.cpp` implements the abstract `Scheduler` interface using only the FreeRTOS public API (`xTaskCreate`, `vTaskDelete`, `vTaskDelayUntil`, `xTaskGetTickCount`, `pdMS_TO_TICKS`); backend source selected at compile time via `freertos_api.hpp` (vendor FreeRTOS when `JIHAD_FREERTOS_USE_VENDOR=ON` for Sprint A.2, std::thread-backed stub when `JIHAD_FREERTOS_USE_HOST_STUB=ON` for host tests). **No `#ifdef` in the scheduler source** — identical translation units compile on host + STM32H7. (c) **Host stub (`host_stub/freertos_host_stub.cpp`)** — std::thread-backed emulation of the FreeRTOS public API surface used by the scheduler; 1 µs/tick resolution (`configTICK_RATE_HZ=1_000_000`) enables sub-ms period tests; host-only utility `jihad_freertos_host_reset()` + `jihad_freertos_host_alive_task_count()` enforce leak-safety between test cases. (d) **`make_freertos_scheduler()`** — new factory, separate from `make_scheduler()` (POSIX). Production firmware chooses explicitly; no silent backend swap. **Zero regression to the 957 POSIX tests** (none were touched). (e) **14 new GTest cases** — `test_freertos_scheduler.cpp` mirrors POSIX test scenarios (rate accuracy, divisor rejection, lifecycle, stats, deadline-miss counting, restart after stop) + 3 FreeRTOS-specific (alive-count = 3 for full stack, = 1 for single class, destructor auto-stop). **14/14 PASS**. (f) **ctest embedded tree 27/27 PASS** (14 new + 13 existing, no regression). **Total بَعد v1.7: L3 Embedded Runtime ~60 % → ~75 % structurally. Remaining: A.2 (vendor FreeRTOS port — blocked on source procurement), A.4 (WCET hooks), A.5 (HeapGuard/RtLogger/RtWatchdog ports), A.6-A.8 (flight tasks + HIL on Pixhawk H753).** This session promotes Sprint A from "❌" to "🟢 host-closed" in §6.4؛ the row for "flight-ready" stays ❌ until A.7 HIL. |

---

## 0.5 Coverage Declaration (User Rule #4 — إلزاميّ)

> **Per User Rule #4**: this block must precede the strategic plan. Without it، the plan does not open.
> **v1.2 update**: scope reduced to «COTS-only flight system، DAL-B max». No in-house manufacturing.

```
Domain:               flight system — COTS-integrated  (software + integration + ops)
                      JIHAD provides software + integration plan + UI.
                      All hardware is vendor-supplied + vendor-certified.
                      JIHAD does NOT manufacture، lay out PCBs، or design analog interlocks.
                      Maximum DAL claimed by JIHAD code = DAL-B.
                      DAL-A safety properties are inherited from COTS modules
                      (e.g., COTS arm switch + igniter module for pyro).

Layers covered (planned within this document):
  L1 Math foundations           ✅ done (R1 closed)
  L2 GNC algorithms             ✅ done (R3.x closed)
  L3 Embedded runtime           🟡 partial (~80% structurally — POSIX ✅ + FreeRTOS host-closed
                                   v1.7 + flight_tasks registrar host-closed v1.8؛
                                   vendor FreeRTOS port + WCET hooks + HeapGuard ports +
                                   HIL remain) — see `EMBEDDED_RUNTIME_PLAN.md`
  L4 Board definition           🟡 partial (1/13 boards closed) — COTS only
  L5 Drivers (production-grade) 🟡 partial (4/30 drivers software-closed)
  L6 Manufacturing              ❌ NOT IN JIHAD SCOPE — vendor-managed only
                                   (Holybro builds Pixhawk، NASA-cert RDC، etc.)
  L7 Certification              🟡 reduced — DAL-B operational + range-acceptance
                                   tests only. Full DO-178C DAL-A NOT pursued.
  L8 Operations (RSO/NOTAM)     🟡 partial — required for any free flight (R2.10)،
                                   but smaller-range / amateur-high-power options
                                   accept DAL-B easier than DAL-A.

Layers deferred:      L6 entirely (vendor scope). L7+L8 reduced scope.
                      Full DAL-A re-opens only if user upgrades to scenario C
                      («fly with DAL-A» — see §10.Q-scope).

Disciplines required: GNC، software، systems integrator (HW selection + cabling)،
                      Range Safety Officer، propulsion (motor ICD)،
                      recovery system selection، insurance counsel.

Disciplines in team:  GNC (full)، software (full)، systems integrator (partial).

Discipline gap:
  EE / PCB layout    → ❌ ELIMINATED — no shields، no custom PCB
  QC / manufacturing → ❌ ELIMINATED — vendor-managed (Holybro، NASA، etc.)
  DAL-A reviewer     → ❌ NOT REQUIRED at current scope (DAL-B max)
  Systems integrator → contract / hire (cabling + COTS module selection)
  RSO                → defer to R2.10 (range agreement + DAL-B-friendly range)
  RF link engineer   → defer to R2.6 (COTS telemetry radios، existing PX4 stacks)
  Propulsion         → vendor-supplied (motor + igniter ICD = §11.1)
  Recovery           → COTS kit + integration (vendor: PerfectFlite، Featherweight، etc.)
  Insurance counsel  → defer to R2.10 (range-required liability coverage)
```

**Implication of this declaration**: JIHAD = «PX4 for tactical rockets» — software + integration،
not hardware OEM. Real flight is achievable via COTS-only، with smaller ranges that accept DAL-B.
Full DAL-A flight authority remains an option for the future (scenario C upgrade) but is NOT
the current scope. The plan no longer requires EE consultants، PCB-layout contractors، or
DAL-A DO-178C reviewers — those re-enter scope only on explicit upgrade decision.

---

## 1. Vision Statement (v1.2 — COTS-integrated)

> **JIHAD is to tactical rockets what PX4 is to drones**: a comprehensive،
> board-agnostic، protocol-agnostic، sensor-agnostic flight-software
> platform — built on **COTS hardware (Pixhawk 6X + COTS modules)**،
> with **rocket-specific peripherals** (XQPOWER، L431 PUI، ADIS164XX)
> instead of multicopter ESCs، and a **visual hardware configurator UI**
> instead of CLI-only board selection.
>
> **JIHAD does NOT manufacture hardware**. We integrate COTS boards،
> COTS sensors، and COTS pyro modules — the same model PX4 uses.

JIHAD MUST satisfy all of:

1. **Visual configurability** — operator picks board، sensors، and protocols
   from a Vue 3 UI; backend generates BSP + driver instantiations + signed
   firmware artifact.
2. **Multi-board support** — at least 13 COTS boards across 5 vendors (see §5.1)،
   spanning the Pixhawk family and rocket-hardened variants (ARK، Holybro،
   CUAV). All boards are
   **vendor-manufactured**؛ JIHAD provides board.yaml + drivers + BSP.
3. **Protocol coverage** — every retained protocol on the wire of the COTS
   flight stack: XQPOWER CANopen، L431 PUI، STM32 GPIO Group، UBX، RTCM،
   MAVLink، and Cyphal.
4. **DAL-B operational safety** — pyro and arming use **COTS-provided
   hardware interlocks** (COTS arm switch + igniter module، Pixhawk AUX pins)
   + software interlocks. JIHAD's code is DAL-B max؛ DAL-A properties are
   inherited from the COTS modules' vendor certification.
5. **Production rocket-grade software** — RT scheduler، watchdog، MPU، A/B
   firmware partitions، signed bootloader، triple-IMU voter، and brown-out
   failsafe — all in software running on COTS hardware.

---

## 2. Strategy Pillars (الأَركان الـ 4)

| # | Pillar | Implication |
|---|---|---|
| **P1** | **Backend-first discipline** (User Rule 1) | الـ Hardware Configurator UI لا تُبنى قَبل الـ catalog data + endpoints. لا UI mockups بِدون SR + endpoint موجود. |
| **P2** | **Hardware-first for flight code** (User Rule 2) | لا "flight ready" claim بِدون board file حَقيقيّ + drivers production-grade + HIL parity. الـ stubs لا تَصلُح. |
| **P3** | **Protocol-on-wire is authoritative** | الـ protocols (PROTOCOLS.md §1-§5) مُسْتَقِلَّة عَن الـ host. JIHAD يَدعَمها على PC/104، STM32F405، Pixhawk 6X — نَفس البَيتس. |
| **P4** | **PX4 as reference، not dependency** | Boards: read-only datasheet (Layer 2.1). Drivers: vendored fork + adapt (Layer 2.2). Build/RTOS: forbidden (PROVENANCE.md §6). |

---

## 3. Strength Analysis — 7 Tiers (ما يَنقُص لِنَكون "قَوي جِدّاً")

### 🔴 Tier 1 — Critical (بِدونه لا يَطير)

| # | Item | Status | DAL | Risk if neglected |
|---|---|---|---|---|
| 1.1 | RT Scheduler (Sprint A، R2.6) — see `EMBEDDED_RUNTIME_PLAN.md` | 🟡 ~96% (interface + POSIX backend + FreeRTOS host-closed v1.7 + flight_tasks registrar host-closed v1.8 + EKF15-on-scheduler closed v1.3 + WCET monitor + RtWatchdog + RtLogger + HeapGuard standalone closed v1.4 + DWT cycle-counter driver + per-task WCET trace table closed v1.9 + **4 reliability primitives integrated against FreeRTOS scheduler + dual-backend parity proof closed v1.10 2026-05-11 صَباحاً مُتَأَخِّراً (18 GTest PASS)**؛ vendor FreeRTOS port + HIL ❌) | A | EKF + control loop بِدون deterministic timing → flight crash |
| 1.2 | IWDG production driver (Sprint B، R2.4.5) | � **wired-in v1.1 2026-05-11** (`embedded/platform/stm32/iwdg.{hpp,cpp}` — 17/17 GTests + `flight_boot()` integration + Nucleo-H743ZI2 `board_init.cpp` calls Iwdg directly + RtWatchdog feeds it. DAL-A reviewer + HIL pending) | A | Hang in flight بِدون auto-reset → loss of vehicle |
| 1.3 | MPU setup (Sprint B Foundation) | � **wired-in v1.1 2026-05-11** (`embedded/platform/stm32/mpu.{hpp,cpp}` — 15/15 GTests + `flight_boot()` integration + 4-region default layout active in `board_init.cpp`. DAL-A reviewer + HIL pending) | A | Stack overflow → silent corruption |
| 1.4 | Hard-fault handler + crash dump (Sprint B) | � **wired-in v1.1 2026-05-11** (`embedded/platform/stm32/fault_dump.{hpp,cpp}` — 17/17 GTests + `jihad_fault_dispatch()` global C entry + persist callback registered by `flight_boot()` + Nucleo writes dumps to AXI SRAM. BBSRAM-write/asm-thunk pending Sprint B.7/B.8) | A | Crash بِدون forensics → impossible to debug post-flight |
| 1.5 | Triple-IMU voter (Sprint C، R2.3.9) | 🟡 **host-closed + pixhawk board scaffold v6 2026-05-17** (`board_init.cpp` instantiates 3 `HalImuSource` + 1 `TripleImuVoter` singletons + `attach_imu_a/b/c(IIMU*)` late-bind API + 5/5 integration GTest. Inert until `sensor_buses_init` lands real IIMU drivers. HIL bench gated on Sprint A.7) | A | Single IMU failure → loss of attitude → spin |
| 1.6 | Brown-out + graceful failsafe (Sprint B، R2.4.7) | 🟡 **host-closed v1.19/v1.22 2026-05-17** (`Ina226BrownoutDriver` + `BrownoutMonitor` + late-binding scaffold in board_init — 26/26 GTest + 9/9 Pixhawk integration. HIL gated on Pixhawk procurement) | A | Voltage dip → uncontrolled actuator state |
| 1.7 | Stack overflow detection (Sprint D) | 🟡 **host-closed v6 2026-05-17** (`flight_boot()` wires `StackGuardManager` + paints canaries + binds C-linkage overflow shim — 17/17 GTest including +7 `FlightBootStackGuard` cases. Boards' `kStackRegions[]` table lands when each RTOS task table is finalised) | A | DAL-A blocker (MISRA + DO-178C) |
| 1.8 | A/B firmware + signed bootloader (Sprint E، R2.2.6) | ⚠️ partial | A | OTA failure → bricked flight FC |
| 1.9 | **Test traceability matrix (SR ↔ code ↔ test)** | ⚠️ partial | A | DO-178C blocker — promoted from Tier 6 |
| 1.10 | **HIL framework operational** | ❌ pending hardware | B+ | بِدونه لا integration parity → release gate blocked |

### 🟠 Tier 2 — Safety / DAL-B Operational (v1.2 — COTS-integrated)

> v1.2 reframe: DAL-A claim removed. JIHAD's code is DAL-B max. DAL-A safety
> properties come from COTS modules (NASA RDC، COTS arm switches، etc.).
> The list below shows what JIHAD must do (DAL-B) vs what COTS provides (DAL-A).

| # | Item | Status | JIHAD DAL | Source of DAL-A property |
|---|---|---|---|---|
| 2.1 | Pyro firing logic | ❌ | B | Pixhawk AUX pin + COTS arm switch (vendor-cert) |
| 2.3 | Independent DAL-B reviewer | ⚠️ TBD | B+ | per session per FLIGHT_AUTHORITY.md |
| 2.4 | ~~Independent DAL-A reviewer~~ | ❌ **NOT REQUIRED at v1.2 scope** | — | Re-opens only on scenario-C upgrade |
| 2.5 | Hazard analysis (SAE ARP4761، abridged) | ❌ | B | Range-acceptance level، not full DO-178C |
| 2.6 | FMEA per software LRU | ❌ | B | Software FMEA only؛ HW FMEA inherited from vendor |
| 2.8 | Range Safety Officer interface | ❌ | B | Operational tool — RsoConsole.vue exists، server gap |
| ~~2.9~~ | ~~**Recovery system trigger logic**~~ | — | — | **REMOVED v1.13** — tactical scope: no parachute/recovery، single-use kinetic kill |
| 2.10 | **Igniter command logic** | ❌ | B | COTS arm switch + igniter module provide DAL-A interlock |

### 🟡 Tier 3 — Hardware Coverage (لِنِظام شامِل)

| # | Domain | Software-Closed | Flight-Ready | Missing |
|---|---|---|---|---|
| 3.1 | IMU drivers | 2/9 (ICM-42688P ✅، BMI270 ✅ v1.16) | 0/9 | ICM-45686 (host-closed R2.3.2)، BMI088 (host-closed R2.3.3)، IIM42652، IIM42653، MPU9250، SCH16T، 1 آخر |
| 3.2 | GPS protocols | 0/3 | 0/3 | UBX، RTCM، Septentrio |
| 3.3 | Baro drivers | 1/6 (DPS310 ✅ v1.16) | 0/6 | BMP388 (host-closed R2.3.5)، MS5611، ICP201xx (host-closed R2.3.6)، LPS22HB، ICP101xx |
| 3.4 | Mag drivers | 0/5 | 0/5 | BMM150، IST8310، RM3100، AK09916، MMC5983MA |
| 3.5 | Power monitor | 2/5 (L431 PUI ✅، STM32 GPIO ✅) | 0/5 | INA226، INA228، INA238 |
| 3.6 | Actuator drivers | 1/3 (XQPOWER ✅) | 0/3 | PWM/DShot، VertiQ |
| 3.7 | Boards (COTS-only) | 2/11 (Pixhawk 6X ✅، MicoAir H743 ✅ v1.16) | 0/11 | Pixhawk variants (3)، Holybro، CUAV، ARK (2)، SITL (2 host-only targets، لَيسَ Gazebo — v1.14 clarification) — jihad/fc-v1 dropped v1.2، m130/* phantom rows dropped v1.17 (fleet runs on Pixhawk 6X) |

> **Critical distinction (User Rule #2)**: `software-closed` = host GTest PASS + ARM cross-compile OK + binding + parity. `flight-ready` = + RT scheduler + HIL parity + DAL reviewer sign-off. **No `software-closed` driver is flight-ready until Sprint A + Sprint B close.**

### 🔵 Tier 4 — User-Facing (الَّذي طَلَب الـ user)

| # | Item | Status | DAL |
|---|---|---|---|
| 4.1 | Hardware Configurator UI (Vue 3) | ❌ | D (operator tool) |
| 4.2 | Catalog data layer (YAML) | ❌ | B (drives flight code generation) |
| 4.3 | Backend hardware endpoints | ❌ | B (`/api/hw/build` signs FW) |
| 4.4 | Mission planning desktop tool | ❌ | C |
| 4.5 | Replay/log analysis tool | ❌ | C |
| 4.6 | 3D simulator integration | ⚠️ partial (sim runs، no 3D) | D |
| 4.7 | Ground station (QGC bridge) | ⚠️ stub | C |

### ⚙️ Tier 5 — DevOps / Quality

| # | Item | Status | DAL |
|---|---|---|---|
| 5.1 | HIL test framework | ❌ pending hardware | B+ |
| ~~5.2~~ | ~~SITL integration (Gazebo)~~ | **REMOVED v1.14 — never planned. JIHAD uses its own POSIX backend for host sim.** | — |
| 5.3 | Coverage gates (≥ 80% B، 100% A) | ❌ | A |
| 5.4 | MISRA-C / SEI CERT static analysis | ❌ | B+ |
| 5.5 | WCET analysis (RT loop) | ❌ | A (RT path) |
| 5.7 | TSan / ASan / UBSan in CI | ⚠️ partial (host only) | B |
| 5.8 | Cross-compile matrix CI | ⚠️ Pixhawk 6X only | B |

### 📜 Tier 6 — Certification (range-acceptance، NOT full DO-178C — v1.2)

> v1.2: Full DO-178C DAL-A pursuit removed. Scope is range-acceptance for
> DAL-B operations + COTS-vendor cert chain.

| # | Item | Status | Layer |
|---|---|---|---|
| 6.1 | SR ↔ code ↔ test traceability | ⚠️ partial (SRS.yaml exists، 270+ SRs) | L7 |
| 6.2 | ~~Test traceability matrix~~ → **promoted to Tier 1.9** | — | — |
| 6.3 | Design review records (DAL-B level) | ❌ | L7 |
| 6.4 | Configuration management plan | ⚠️ git only، formal CMP needed for range | L7 |
| 6.5 | License compliance audit + SBOM | ⚠️ PROVENANCE.md good، SBOM ❌ | L7 |
| 6.6 | ITAR/EAR export review | ❌ — see §10.Q4 | L7 |
| 6.7 | ~~DO-178C objectives matrix~~ | ❌ NOT REQUIRED at v1.2 scope | — |
| 6.8 | ~~DO-254 hardware item assurance (shields)~~ | ❌ NOT REQUIRED — no JIHAD shields in v1.2 | — |
| 6.9 | ~~SAE ARP4754A system development plan~~ | ❌ NOT REQUIRED at v1.2 scope | — |
| 6.10 | **COTS vendor cert verification** (NEW v1.2) | ❌ | L7 — verify NASA RDC + Holybro vendor letters |

### 🏭 Tier 7 — Operations (v1.2 — JIHAD doesn't manufacture)

> v1.2: All "manufacturing" items removed. JIHAD's role at L6 is integration،
> not production.

| # | Item | Status | Layer |
|---|---|---|---|
| 7.1 | ~~Manufacturing test fixture (shields ATP)~~ | ❌ NOT JIHAD SCOPE — vendor-managed | — |
| 7.2 | ~~Factory acceptance procedures (shields)~~ | ❌ NOT JIHAD SCOPE — vendor-managed | — |
| 7.3 | Field OTA + rollback (A/B partition) | ❌ — software OTA on Pixhawk | L5 |
| 7.4 | Integration test bench (assemble Pixhawk + COTS modules) | ❌ — see §11 | L5+L8 |
| 7.5 | NOTAM publishing tools | ❌ — see §10.Q5 | L8 |
| 7.6 | Insurance documentation | ❌ | L8 |
| 7.7 | User manuals + tutorials | ⚠️ partial | L8 |
| 7.8 | Multi-vehicle / swarm support | ❌ — out of v1.x scope | — |
| 7.9 | Range agreement + RSO certification (DAL-B-friendly range) | ❌ — BLOCKING free flight | L8 |

### Overall Status (revised v1.2 — COTS scope)

```
Tier 1 Critical:          ▓▓░░░░░░░░  ~18% (9/50)  [9 same — but 1.2/1.3/1.4 promoted from host-closed → wired-in]
Tier 2 DAL-B Operational: ░░░░░░░░░░    0% (0/10)
Tier 3 Hardware Coverage:
  software-closed         ▓░░░░░░░░░   ~8% (4/57)
  flight-ready            ░░░░░░░░░░    0% (0/57)
Tier 4 User-Facing:       ░░░░░░░░░░    0% (0/7)
Tier 5 DevOps Quality:    ▓▓░░░░░░░░  ~21% (1.5/7)  [v1.14: denom 8→7، Gazebo removed]
Tier 6 Certification:     ▓▓░░░░░░░░   ~22% (1.75/8)
Tier 7 Operations:        ░░░░░░░░░░    0% (0/7)

OVERALL "FLIGHT-GRADE":   ~22%  ← 2026-05-11 (Sprint B Foundation wired-in + RT reliability stack)
OVERALL "SOFTWARE-GRADE": ~86%  ← Sprint A + R3.x + Sprint B Foundation + WCET/Wdg/Logger/Heap
```

> **v1.4 update (2026-05-11 صَباحاً)**: Sprint B Foundation **wired into the runtime**
> via `flight_boot()` orchestrator + RT reliability stack landed (WCET monitor +
> RtWatchdog + RtLogger + HeapGuard + flight_tasks-on-FreeRTOS). 64 new GTests
> PASS، 38/38 embedded ctest، 0 regressions. **5 new SRs** (3 DAL-A + 2 DAL-B).
> Tier 1 items 1.2/1.3/1.4 moved from 🟡 "host-closed" to 🟢 "wired-in" — the IWDG
> is now actually called from `board_init.cpp`, the MPU layout is active from
> the first scheduler tick, and a fault during flight will be captured and
> persisted. The 9/50 count is unchanged but the depth jumped considerably.
> Software-grade 82% → 86% (the reliability stack closes the last gap between
> "drivers exist" and "drivers are usable by flight code"). Flight-grade
> 19% → 22% (Tier 1 wiring depth + Tier 5 test infrastructure).
> 
> **v1.3 update (2026-05-11 فَجراً)**: Sprint B Software Foundation closed on host —
> IWDG production driver + MPU configuration + Fault Dump capture/classify. 49 new
> GTests PASS، 32/32 embedded ctest، 0 regressions. Tier 1 jumps from 4/50 → 9/50
> (the 4 priors + scheduler v1.3 [EKF-on-scheduler] + IWDG + MPU + FaultDump).
> Software-grade jumps from 78% (post A.6.2) → 82%. Flight-grade jumps from 15%
> (v1.2 baseline) → 19% (Tier 1 +8% × ~25% weight + Tier 6 paperwork +1%).
> **The Power Trio + ICM-42688P drivers now have their DAL-A safety primitives
> in software — but still require HIL bring-up + DAL-A reviewer sign-off before
> any flight-ready claim. Rule #2 still gates that final step.**

> **Why the v1.2 numbers improved**: v1.1 reported ~5% flight-grade because the
> denominator included DAL-A targets that JIHAD never planned to deliver
> (custom shields، DO-178C DAL-A reviewer، PCB layout). v1.2 removes those
> from the denominator (they were never in scope per the v1.2 user decision).
> Software-grade unchanged because the code itself didn't move.

---

## 3a. SR Roster (per User Rule #1 — Pipeline التِسعة)

> **Per User Rule #1**: every endpoint / driver / catalog file in this plan
> requires an SR in `docs/system/SRS.yaml` BEFORE code is written. Below are
> the 12 new SR IDs **reserved** by this master plan v1.1.
> Each must be inserted into `SRS.yaml` before its corresponding sprint opens.
>
> Existing SR-BRD-001..014، SR-DRV-001..020، SR-PROT-001، SR-OPS-001..008
> are inherited verbatim from v1.0 and cover the foundation (boards،
> protocols، authority chain).

### 3a.1 New SRs reserved by v1.1

| SR ID | DAL | Sprint | Component | Description |
|---|---|---|---|---|
| **SR-HW-CAT-001** | C | 0a | `data/hw_catalog/_schema/*.yaml` | Catalog YAML files (boards، sensors، protocols، compatibility) shall validate against per-domain JSON-schema. CI gate fails on schema drift. |
| **SR-HW-CAT-002** | B | 0a | `data/hw_catalog/_schema/version.yaml` | Each catalog file shall carry a semantic version (`schema_version: "1.x"`); flight builds shall pin to a specific version (no "latest"). |
| **SR-HW-VAL-001** | B | 3 | `py_glue/m13_py/server/hw_compatibility.py` | `POST /api/hw/validate` shall reject pin conflicts، power-budget overruns، DRDY-line collisions، and DAL-incompatible combinations (e.g., DAL-A pyro on DAL-D bus). |
| **SR-HW-VAL-002** | B | 3 | same | Validator shall enforce: (a) every sensor on a bus has unique CS/address، (b) DRDY GPIOs do not collide with bus pins، (c) power-domain sums fit within board's PSU budget، (d) at least one redundant IMU if `mission_class == tactical`. |
| **SR-HW-BUILD-001** | B | 3 | `py_glue/m13_py/server/hw_build.py` | `POST /api/hw/build` shall write an audit row (Ed25519 signed، prev_hash linked) BEFORE invoking cmake. Audit row shall include: catalog versions، board id، sensor ids، protocol ids، operator signature، timestamp. |
| **SR-HW-BUILD-002** | A | 3 | same | Generated firmware artifact (.elf + .bin) shall be signed with the project Ed25519 key BEFORE the artifact URL is returned to the UI. Unsigned artifacts shall not be persisted. |
| **SR-HW-UI-001** | C | 4 | `web/src/views/stage6/HardwareConfiguratorView.vue` | The single Stage-6 workspace shall author durable `HardwareConfigurationV2` records and discover every board، component، endpoint، protocol، and driver through `GET /api/hardware/catalog` + `/api/hardware-configurations` (no hardcoded arrays، canonical V2 client only). |
| **SR-HW-UI-002** | B | 4 | `web/src/stores/useHardwareStore.ts` | Validation/build/sign state shall be backend-confirmed only through `/api/hardware-configurations/{id}/*`; every OCC-protected draft mutation uses the exact ETag (`If-Match`)، evidence/sign bind exact identity hashes، and a 409 conflict never produces an optimistic merge. |
| **SR-HW-IMU-VOTE-001** | A | C | `embedded/lib/imu_voter/triple_vote.cpp` | Triple-IMU voter shall (a) median-vote 3 IMUs at the EKF input، (b) detect stuck-at-value (variance < 1e-6 over 100 ms = fault)، (c) detect drift (single-source bias > 5σ vs other two = fault)، (d) emit FDIR event on any fault، (e) gracefully degrade to dual-vote، then single-source-with-FDIR-flag. |
| **SR-HW-RT-SCHED-001** | A | A | `embedded/runtime/rt_scheduler.cpp` | RT scheduler shall guarantee EKF predict at 1 kHz ± 0.1 kHz jitter and control loop at 250 Hz ± 0.05 kHz jitter under nominal CPU load (≤ 70 %). Deadline misses shall be logged and counted; > 0 misses in any 1-s window in flight shall trigger FDIR. **Full breakdown into 8 sub-SRs (SR-RT-WCET،HEAP،LOG،WDG،BACKEND-FRTOS،BIT،MISSION،E2E) lives in `EMBEDDED_RUNTIME_PLAN.md` §4.3.** |
| **SR-HW-IGNITER-001** | B | 7 | `embedded/drivers/igniter/motor_igniter.cpp` | Motor igniter command logic (sends signal to COTS arm/igniter module via Pixhawk AUX pin) shall command fire ONLY when: (a) COTS hardware arm switch active، (b) countdown reached T-0، (c) operator launch authority signed (5-of-5 per SR-OPS-001)، (d) continuity verified by COTS module within last 100 ms. **DAL-A interlock property is provided by COTS arm switch + igniter module**. See §11.1. |

### 3a.2 SR insertion gate (process)

Before opening any Sprint S، the SRs listed in §3a.1 with `Sprint == S` MUST be inserted into `docs/system/SRS.yaml` with full payload (text، category، dal، phase، verification، test_file، component، metric where applicable). The sprint cannot start until the insertion PR is merged.

```bash
# CI check (placeholder — to be added in Sprint 0)
python tools/check_master_plan_sr_coverage.py \
    --master HARDWARE_MASTER_PLAN.md \
    --srs docs/system/SRS.yaml \
    --sprint $SPRINT_ID
```

### 3a.3 SR ↔ component traceability (Pipeline التِسعة)

```
SR (SRS.yaml) ──→ C++ class (core_cpp/ or embedded/)
                   ──→ Unit test (GTest)
                       ──→ Binding (py_glue/)
                           ──→ Parity test (Python)
                               ──→ Endpoint (server/)
                                   ──→ API test (TestClient)
                                       ──→ Vue component (web/src/)
                                           ──→ E2E test (Playwright)
```

The 12 new SRs each map to all 9 stations of Pipeline التِسعة. Sprint 4 (UI) cannot open until Sprint 3 (Endpoint + API test) closes for the same SRs.

---

## 4. Architecture — 4 Layers (Configurator stack only)

> **Naming clarification (v1.3)**: the «LAYER 1-4» numbering below refers to the
> **Hardware Configurator UI architecture only** (UI → Backend → Catalog → HW Code).
> It is **NOT** the same as the «L1-L8» numbering used in §0.5 Coverage Declaration
> (the 8-layer flight system stack from User Rule #4: Math → GNC → Runtime → Board
> → Drivers → Manufacturing → Cert → Ops). The two schemes are unrelated؛
> they share the prefix «L» by historical accident.

```
╔════════════════════════════════════════════════════════════════════╗
║  LAYER 4 — Vue 3 UI                                                ║
║   /stage/hardware/configurator                                     ║
║     • One HardwareConfigurationV2 dossier                          ║
║     • configure / assemble / bench / firmware / review intents     ║
║     • Server-projected topology + probe plan                       ║
║     • Backend-confirmed validation / build / signed manifest       ║
╚════════════════════════════════════════════════════════════════════╝
                              │ HTTP / SSE
                              ▼
╔════════════════════════════════════════════════════════════════════╗
║  LAYER 3 — Backend Services (Python FastAPI)                       ║
║   GET    /api/hardware/catalog                                     ║
║   GET/POST /api/hardware-configurations                            ║
║   GET/PATCH /api/hardware-configurations/{id} + exact If-Match     ║
║   GET    /api/hardware-configurations/{id}/{topology,probe-plan}   ║
║   POST   /api/hardware-configurations/{id}/validate                ║
║   POST   /api/hardware-configurations/{id}/{materialize,build}     ║
║   GET/POST /api/hardware-configurations/{id}/evidence              ║
║   POST   /api/hardware-configurations/{id}/sign                    ║
╚════════════════════════════════════════════════════════════════════╝
                              │ reads
                              ▼
╔════════════════════════════════════════════════════════════════════╗
║  LAYER 2 — Catalog Data (YAML، authoritative)                      ║
║   data/hw_catalog/                                                 ║
║     boards.yaml          — 13 COTS boards × capabilities           ║
║     sensors.yaml         — 30 sensors × buses × protocols          ║
║     protocols.yaml       — 10 protocols × transports               ║
║     compatibility.yaml   — matrix (board × sensor → bus × addr)    ║
║   data/hw_catalog/_schema/      — JSON-schema validators           ║
╚════════════════════════════════════════════════════════════════════╝
                              │ generates
                              ▼
╔════════════════════════════════════════════════════════════════════╗
║  LAYER 1 — Hardware Code                                           ║
║   embedded/boards/<vendor>/<board>/                                ║
║     ├── board.yaml + pin_map.hpp + linker.ld + startup.S           ║
║     ├── src/{board_config.h، board_init.cpp، clock_init.cpp،       ║
║     │       spi.cpp، i2c.cpp، can.cpp، uart.cpp}                    ║
║     ├── bsps/{default، tactical، cruise، bench}.bsp                ║
║     └── CMakeLists.txt                                             ║
║   embedded/drivers/<domain>/<vendor>/<chip>/                       ║
║     ├── <chip>_driver.{hpp،cpp}                                    ║
║     ├── tests/{CMakeLists.txt، test_<chip>_driver.cpp}             ║
║     └── CMakeLists.txt                                             ║
║   embedded/protocols/<bus>/<protocol>/                             ║
║   embedded/lib/{ekf، control_allocation، crc، geo}                  ║
╚════════════════════════════════════════════════════════════════════╝
```

### User Flow Example

```
1. User opens `/stage/hardware/configurator`.
   → UI loads `GET /api/hardware/catalog` and the operator-owned
     `GET /api/hardware-configurations` records.

2. User explicitly creates a dossier from signed upstream identity and a
   catalog board, or selects an existing durable configuration.
   → Server returns the `HardwareConfigurationV2` record + exact ETag.

3. User authors components، endpoint assignments، protocols، redundancy،
   and power through `PATCH /api/hardware-configurations/{id}` with `If-Match`.
   → Backend returns the new version; topology and probe plan are server projections.

4. User clicks "Validate".
   → `POST /api/hardware-configurations/{id}/validate` checks catalog، pin،
   protocol، power، DAL، and upstream-identity constraints for that exact version.

5. Bench evidence is captured through
   `POST /api/hardware-configurations/{id}/evidence`; the server pulls the
   configured HAL and binds evidence to the topology fingerprint.

6. Firmware mode materializes and builds the validated record through
   `/{id}/materialize` then `/{id}/build`; the returned binding pins the exact
   configuration، catalog snapshot، materialization، ELF/map، and signature.

7. Review signs only the current complete dossier through `/{id}/sign`.
   Stage 8 consumes the resulting immutable HardwareConfigurationV2 pins.
```

---

## 5. Hardware Inventory

### 5.1 Boards (11 COTS boards × 4 tiers — v1.17 removed phantom m130/* rows)

> **v1.17 scope clarification (2026-05-17)**: per User directive «اعتَبِر الـ boards
> في `embedded/boards/` هي البرد الفِعليّة الَّتي تَطير الصواريخ بها» — the rows that
> claimed `m130/stm32f405-fc` + `m130/stm32l431-pui` + `m130/stm32-gpio-group`
> were "deployed Tier-1 boards" are **REMOVED**. These never had `board.yaml`
> manifests, never had real procurement entries، and contradicted
> `BOARD_DECISION.md v2 §1` (which already said «the deployed M130 rocket flies
> on Pixhawk 6X»). The deployed fleet runs on COTS:
>
>   * **PRIMARY**:  `px4/fmu-v6x` (Pixhawk 6X)  — SR-BRD-013
>   * **SECONDARY**: `micoair/h743` (MicoAir H743) — SR-BRD-015 (added v1.16)
>
> The `L431 PUI` + `STM32 GPIO Group` + `XQPOWER` CAN nodes are **peripheral
> devices** addressed over CAN by JIHAD drivers (SR-DRV-017 + SR-DRV-018 +
> SR-DRV-016) — they are NOT JIHAD-firmware targets and therefore do not need
> entries in this board roster. They live as `embedded/drivers/power/{l431_pui,
> stm32_gpio_group}/*` and `embedded/drivers/actuator/xqpower_can/*` instead.
>
> **v1.2**: `jihad/fc-v1` removed — JIHAD doesn't manufacture custom boards.
> **v1.16**: MicoAir H743 added as co-equal DAL-B secondary alongside Pixhawk 6X.
> See BOARD_DECISION.md v3 §1a + SR-BRD-016 for the dual-board policy.

| # | Board ID | Tier | JIHAD DAL | Status | Notes |
|---|---|---|---|---|---|
| 1 | `px4/fmu-v6x` (= `pixhawk-6x`) | 2 (PX4 ref) | B | ✅ software-closed (R2.2) | STM32H753، 480 MHz. **PRIMARY flight target** for the deployed fleet (BOARD_DECISION.md v3 §1). **NOT flight-ready** — RT scheduler still hardware-blocked (Sprint A.7). |
| 2 | **`micoair/h743`** | **3 (derivative)** | **B** | **✅ software-closed (v1.16)** | **STM32H743VIT6، 480 MHz، single-MCU (no PX4IO coprocessor) → software watchdog substitutes the IO failsafe path. Sensors: BMI270 + BMI088 IMU، DPS310 baro، IST8310 mag. SECONDARY flight target (BOARD_DECISION.md v3 §1a). SR-BRD-015 + SR-BRD-016. Hardware-blocked: first physical boot، software-watchdog parity vs SR-DRV-015، 30 s parity burn vs Pixhawk 6X.** |
| 3 | `px4/fmu-v6c` | 2 | B | ❌ | Pixhawk 6C، STM32H743، compact form factor — alternative SECONDARY candidate if MicoAir supply chain fails |
| 4 | `px4/fmu-v6xrt` | 2 | B | ❌ | Pixhawk 6X-RT، NXP RT1176 |
| 5 | `px4/fmu-v5x` | 2 | C | ❌ | Pixhawk 5X، STM32F765، legacy |
| 6 | `holybro/durandal-v1` | 3 (derivative) | B | ❌ | STM32H7، rocket-tested by community |
| 7 | `cuav/x7-pro` | 3 | B | ❌ | STM32H7، automotive-grade |
| 8 | `ark/fmu-v6x` | 4 (rocket-hardened) | B | ❌ | Vibration-hardened 6X variant — preferred for tactical |
| 9 | `ark/cannode` | 4 | B | ❌ | Distributed CAN node |
| 10 | `sitl/linux-x64` | 5 (host sim) | D | ⚠️ partial | **Host-side JIHAD POSIX backend** (NOT Gazebo — v1.14 clarification). Used for CI + host GTest builds. |
| 11 | `sitl/nucleo-h743zi2` | 5 | D | ✅ skeleton (R2.1) | ST devboard for low-cost bring-up (misnamed under `sitl/` — actually real HW). |

```
embedded/boards/                ← actual on-disk JIHAD board targets
├── _schema/                    ← board.yaml validator schema
├── pixhawk-6x/                 ← ✅ PRIMARY production flight board (STM32H753، 480 MHz)
├── micoair-h743/               ← ✅ SECONDARY production flight board (v1.16)
│                               STM32H743VIT6، 480 MHz، single-MCU
│                               (no PX4IO، software watchdog)
│                               BMI270 + BMI088 IMU، DPS310 baro، IST8310 mag
├── nucleo-h743zi2/             ← ⚠️ dev devboard (real HW، for low-cost bring-up)
└── jihad-fc-v1/                ← ⏸ deferred custom PCB (paper plan, never built)

# Tier-3+ derivatives below (not in `embedded/boards/`، tracked in catalog only)
# ──────────────────────────────────────────────────────────────────────
# data/hw_catalog/boards.yaml — UI-facing catalog of 11 boards:
#   px4/fmu-v6x      ✅ software-closed (= pixhawk-6x، above)
#   micoair/h743     ✅ software-closed (= micoair-h743، above)
#   px4/fmu-v6c      ❌ Pixhawk 6C، compact form
#   px4/fmu-v6x-rt   ❌ Pixhawk 6X-RT، NXP RT1176
#   px4/fmu-v5x      ❌ Pixhawk 5X، legacy STM32F765
#   holybro/durandal-v1 ❌ STM32H7 derivative
#   cuav/x7-pro      ❌ STM32H7 automotive
#   ark/fmu-v6x      ❌ Vibration-hardened 6X variant
#   ark/cannode      ❌ Distributed CAN node
#   sitl/linux-x64   ⚠️ host POSIX backend
#   sitl/nucleo-h743zi2 ✅ skeleton (= nucleo-h743zi2، above)

# v1.2  REMOVED: jihad/ ← was Tier 5 future custom (not in scope)
# v1.16 ADDED:  micoair-h743/ ← co-equal DAL-B secondary target
# v1.17 REMOVED: m130/ subtree ← phantom rows (fleet runs on Pixhawk 6X per BOARD_DECISION.md v2 §1)
```

**Each board provides** (standardised `src/` structure، PX4-style):

| File | Purpose |
|---|---|
| `board_config.h` | `#define` for every pin، GPIO، LED |
| `pin_map.hpp` | Per-bus pin assignment tables (typed) |
| `clock_init.cpp` | SYSCLK، AHB، APB، peripheral clocks |
| `board_init.cpp` | Post-reset board-specific bring-up |
| `spi.cpp` | SPI bus + sensor wiring registry (CS، DRDY) |
| `i2c.cpp` | I2C bus configuration + addresses |
| `can.cpp` | FDCAN/CAN bus setup + filter map |
| `uart.cpp` | UART pins + baud + flow control |
| `linker.ld` | Memory regions، vector table، sections |
| `startup.S` | Reset handler، vectors، jump to `_start` |

### 5.2 Drivers (~30 drivers across 11 domains)

> v1.0 listed 9 domains. v1.1 added **recovery** + **igniter** as distinct
> domains (per §11) — they were implicitly hidden under `pyro` but have
> separate authority chains.
>
> **v1.13 update**: Recovery domain REMOVED — tactical rocket scope has
> no parachute/recovery subsystem. Igniter domain retained.

#### Driver inventory with DAL + Software-Closed / Flight-Ready status

| Driver | Domain | DAL | Software-Closed | Flight-Ready | Notes |
|---|---|---|---|---|---|
| `imu/analog_devices/adis16470` | IMU | B | ❌ | ❌ | Pixhawk option |
| `imu/analog_devices/adis16507` | IMU | B | ❌ | ❌ | Optional |
| `imu/invensense/icm42688p` | IMU | B | ✅ R2.3.1 | ❌ | 14/14 GTest. ARM cross OK. **STM32H7 backend ✅ R2.4.X-spi** (SPI MMIO via SR-DRV-SPI-001). HIL pending |
| `imu/invensense/icm45686` | IMU | B | ❌ | ❌ | Pixhawk 6X redundant primary |
| `imu/invensense/iim42652` | IMU | B | ❌ | ❌ | Industrial-grade |
| `imu/invensense/iim42653` | IMU | B | ❌ | ❌ | Industrial-grade |
| `imu/bosch/bmi088` | IMU | B | ❌ | ❌ | Pixhawk redundant (dual CS) |
| `imu/bosch/bmi270` | IMU | B | ✅ v1.16 | ❌ | **MicoAir H743 primary IMU**. 32/32 host GTest PASS. ARM cross-compile clean. SR-DRV-BMI270-001. PX4 fork-vendored، JIHAD HAL-adapted. HIL pending. |
| `imu/murata/sch16t` | IMU | B | ❌ | ❌ | MEMS tactical-grade |
| `gps/ubx` | GPS | B | ✅ R2.3.4 | ❌ | 28/28 GTest. SR-DRV-003. **STM32H7 backend ✅ R2.4.X-uart** (UART MMIO via SR-DRV-UART-001). |
| `gps/septentrio` | GPS | B | ❌ | ❌ | RTK precision |
| `baro/bmp388` | Baro | B | ✅ R2.3.5 | ❌ | SR-DRV-004. **STM32H7 backend ✅ R2.4.X-i2c** (I2C MMIO via SR-DRV-I2C-001). |
| `baro/ms5611` | Baro | B | ❌ | ❌ | Legacy reliable |
| `baro/dps310` | Baro | B | ✅ v1.16 | ❌ | **MicoAir H743 baro**. 29/29 host GTest PASS. ARM cross-compile clean. SR-DRV-DPS310-001. PX4 fork-vendored، JIHAD HAL-adapted. HIL pending. |
| `baro/invensense/icp201xx` | Baro | B | ❌ | ❌ | Pixhawk dual-baro |
| `baro/lps22hb` | Baro | B | ❌ | ❌ | Optional |
| `mag/bosch/bmm150` | Mag | B | ❌ | ❌ | Pixhawk internal |
| `mag/isentek/ist8310` | Mag | B | ❌ | ❌ | Pixhawk external (GPS puck) |
| `mag/rm3100` | Mag | B | ❌ | ❌ | High-quality option |
| `mag/akm/ak09916` | Mag | B | ❌ | ❌ | Optional |
| `power/l431_pui` | Power | B | ✅ R2.4.8 | ❌ | SR-DRV-017. **STM32H7 backend ✅ R2.4.X** (FDCAN MMIO via SR-DRV-FDCAN-002). |
| `power/stm32_gpio_group` | Power | B | ✅ R2.4.9 | ❌ | SR-DRV-018. **STM32H7 backend ✅ R2.4.X** (FDCAN MMIO via SR-DRV-FDCAN-002). |
| `power/ina226` | Power | B | ✅ R2.4.3 | ❌ | 23/23 GTest. SR-DRV-PWR-001. **STM32H7 backend ✅ R2.4.X-i2c** (I2C MMIO via SR-DRV-I2C-001). |
| `power/ina228` | Power | B | ❌ | ❌ | High-precision |
| `power/ina238` | Power | B | ❌ | ❌ | High-V option |
| `actuator/xqpower_can` | Actuator | B | ✅ R2.4.1 | ❌ | 30/30 GTest. SR-DRV-016. **STM32H7 backend ✅ R2.4.X** (FDCAN MMIO via SR-DRV-FDCAN-002). |
| `actuator/pwm_dshot` | Actuator | B | ✅ R2.4.2 | ❌ | 38/38 GTest. SR-DRV-021/022/023. PWM 50/400 Hz + DShot150/300/600/1200 + per-channel select. ARM 1534 B text. **STM32H7 backend ✅ R2.4.2-ext** (40/40 GTest, SR-DRV-024/025, ARM 2426 B). |
| `actuator/vertiq_io` | Actuator | B | ❌ | ❌ | Optional CAN ESC |
| `pyro/gpio_direct` | Pyro | B | ❌ | ❌ | DAL B in JIHAD. Pixhawk AUX pin + COTS arm switch (DAL-A by vendor). SR-DRV-007/008/009 |
| `pyro/m130_legacy` | Pyro | B | ❌ | ❌ | DAL B in JIHAD. M130 fleet path TBD (§10.Q1) |
| ~~`recovery/baroaccel_apogee`~~ | ~~**Recovery**~~ | — | — | — | **REMOVED v1.13** — tactical scope. SR + driver entry deleted. |
| `igniter/motor_arm` | **Igniter** (new) | B | ❌ | ❌ | Command logic only — COTS arm switch + igniter module provide DAL-A interlock. SR-HW-IGNITER-001 |
| `watchdog/stm32_iwdg` | Watchdog | B | ⚠️ stub | ❌ | Pixhawk H7 native peripheral. SR-DRV-015 |
| `watchdog/stm32_wwdg` | Watchdog | B | ❌ | ❌ | M130 F4 native peripheral |
| `flash/mtd_w25q` | Flash | C | ❌ | ❌ | QSPI flight log |
| `flash/stm32_internal` | Flash | C | ❌ | ❌ | Bootloader signature store |
| `telemetry/mavlink` | Telemetry | C | ❌ | ❌ | Pixhawk standard |

**Totals (2026-05-17 update)**: 11 software-closed، **7 of them backed by STM32H7 production driver in `embedded/platform/stm32/`** (3 CAN via `FdcanDriver`، 3 I²C via `StmI2cDriver`، 1 PWM/DShot via `StmPwmDshotH7`). 0 flight-ready حَتَّى HIL bring-up (J-R2.2.6).

#### 5.2.1 STM32H7 HAL Backend Coverage (R2.4-Backends، 2026-05-17)

> **Layer distinction**: rows above describe drivers that consume `II2c`/`ICanBus`/`ISpi`/`IPwmOut`. Rows below describe the STM32H7 implementations of those interfaces. Each backend is a JIHAD-authored Layer 2.1 (hardware reference) per `docs/system/PROVENANCE.md` §3 — pattern matches the existing IWDG/MPU/FaultDump primitives (LOGIC pure + DRIVER MMIO with injectable `RegWriter`/`RegReader`). Tracked as **Phase R2.4-Backends** in `PENDING_PLAN.md`.

| # | Backend | HAL it implements | Status | DAL | Drivers it unblocks |
|---|---|---|---|---|---|
| B.1 | `FdcanDriver` (`embedded/platform/stm32/fdcan_driver.cpp`) | `ICanBus` | ✅ R2.4.X-fdcan (28 GTests، g++ clean، SR-DRV-FDCAN-002) | B | XQPOWER + L431 PUI + STM32 GPIO Group |
| B.2 | `StmI2cDriver` (`embedded/platform/stm32/i2c_driver.cpp`) | `II2c` | ✅ R2.4.X-i2c (28 GTests، g++ clean، SR-DRV-I2C-001) | B | INA226 + BQ40Z80 + BMP388 |
| B.3 | `StmPwmDshotH7` (`embedded/platform/stm32/pwm_dshot.cpp`) | `IPwmOut` | ✅ R2.4.X-pwm (= R2.4.2-ext، 40 GTests، ARM 2426 B، SR-DRV-024/025) | B | PWM/DShot driver |
| B.4 | `StmSpiDriver` (`embedded/platform/stm32/spi_driver.cpp`) | `ISpi` | ✅ R2.4.X-spi (27 GTests، g++ clean، SR-DRV-SPI-001) | B | 3× IMU drivers (ICM-42688P، ICM-45686، BMI088) |
| B.5 | `StmUartDriver` (`embedded/platform/stm32/uart_driver.cpp`) | `ISerial` | ✅ R2.4.X-uart (21 GTests، g++ clean، SR-DRV-UART-001) | B | UBX GPS + telemetry downlink |
| B.6 | `StmGpioDriver` (`embedded/platform/stm32/gpio_driver.cpp`) | `IGpio` | ✅ R2.4.X-gpio (17 GTests، g++ clean، SR-DRV-GPIO-001) | B | Pyro arming + LED + arm-switch sense |

**Backends totals (2026-05-17 final)**: **6/6 closed** ✅ (100 %). **11/11 software-closed drivers now have a production STM32H7 backend.** Phase R2.4-Backends مُغلَق software-side. Next: J-R2.2.6 HIL boot test (Pixhawk on-hand v3) + per-driver HIL parity within J-R2.3.11.

```
embedded/drivers/
├── imu/
│   ├── analog_devices/
│   │   ├── adis16470/          Pixhawk option
│   │   └── adis16507/
│   ├── invensense/
│   │   ├── icm42688p/          ✅ software-closed (R2.3.1، R2.3.1-fix)
│   │   ├── icm45686/           Pixhawk redundant
│   │   ├── iim42652/           Industrial-grade
│   │   └── iim42653/
│   ├── bosch/
│   │   ├── bmi088/             Pixhawk redundant (gyro+accel separate CS)
│   │   └── bmi270/
│   └── murata/
│       └── sch16t/             MEMS tactical-grade
├── gps/
│   ├── ubx/                    Pixhawk default
│   └── septentrio/             RTK precision
├── baro/
│   ├── bmp388/                 Pixhawk
│   ├── ms5611/                 Legacy reliable
│   ├── dps310/                 Redundant
│   ├── invensense/icp201xx/    Pixhawk dual-baro
│   └── lps22hb/                Optional
├── mag/
│   ├── bosch/bmm150/           Pixhawk internal
│   ├── isentek/ist8310/        Pixhawk external (GPS puck)
│   ├── rm3100/                 High-quality option
│   └── akm/ak09916/            Optional
├── power/
│   ├── l431_pui/               ✅ software-closed (R2.4.8)
│   ├── stm32_gpio_group/       ✅ software-closed (R2.4.9)
│   ├── ina226/                 Pixhawk dual-rail
│   ├── ina228/                 High-precision
│   └── ina238/                 High-V option
├── actuator/
│   ├── xqpower_can/            ✅ software-closed (R2.4.1)
│   ├── pwm_dshot/              ✅ software-closed (R2.4.2) — PWM + DShot alternate
│   └── vertiq_io/              Optional CAN ESC
├── pyro/                       ⚠️ DAL A
│   ├── gpio_direct/            Pixhawk shield
│   └── m130_legacy/            M130 fleet (path TBD §10.Q1)
#   (Was: nasa_rdc/ + manual_rf/ — DAL-A COTS authority chain.)
# recovery/ subtree REMOVED v1.13 — tactical scope has no parachute deploy.
├── igniter/                    ⚠️ DAL A — NEW v1.1
│   └── motor_arm/              Motor ignition (distinct from pyro)
├── watchdog/
│   ├── stm32_iwdg/             Pixhawk H7 ⚠️ stub
│   └── stm32_wwdg/             M130 F4
├── flash/
│   ├── mtd_w25q/               QSPI flash
│   └── stm32_internal/
└── telemetry/
    └── mavlink/                Pixhawk standard
```

### 5.3 Protocols (7 protocols × bus types — DroneCAN deferred)

> **v1.1 decision**: DroneCAN (UAVCAN v0) and Cyphal (UAVCAN v1) are **not interoperable**.
> v1.0 listed both as peers، which would mean two independent stacks.
> v1.1 declares **Cyphal primary** (UAVCAN v1، current PX4 default، active spec).
> DroneCAN is **deferred** — re-opens only if a customer-supplied legacy node forces it.
> See §10.Q3 for re-open trigger.

| Protocol | Bus | DAL | Spec | Driver(s) | Status |
|---|---|---|---|---|---|
| XQPOWER CANopen | CAN | B | PROTOCOLS.md §1، can-sd-v022 | `actuator/xqpower_can` | ✅ software-closed (R2.4.1) |
| L431 PUI 1-byte | CAN | B | PROTOCOLS.md §2 | `power/l431_pui` | ✅ software-closed (R2.4.8) |
| STM32 GPIO Group | CAN | B | PROTOCOLS.md §3 | `power/stm32_gpio_group` | ✅ software-closed (R2.4.9) |
| u-blox UBX | UART | B | PX4 ubx.cpp ref | `gps/ubx` | ⏸ Sprint 2 |
| RTCM 3.x | UART | B | RTCM SC-104 | `gps/*` (corrections passthrough) | ⏸ Sprint 6 |
| MAVLink v2 | UART/TCP | C | mavlink.io | `telemetry/mavlink` | ⏸ Sprint 6 |
| Cyphal (UAVCAN v1) | CAN/UDP | B | opencyphal.org | `cyphal/cyphal_node` | ⏸ Sprint 6 — **PRIMARY UAVCAN** |
| ~~DroneCAN (UAVCAN v0)~~ | CAN | — | — | — | ❌ deferred — see §10.Q3 |

---

## 6. Sprint Roadmap (7 sprints — v1.2 dropped Sprint 8)

> **Order is enforced by P1 (Backend-first) and P2 (Hardware-first)**:
> Sprint 0 + 0a → 1 + 1a → 2 + 2a → 3 → 4 → 5 → 6 → 7. لا يَجوز tackle Sprint 4 (UI) قَبل Sprint 3 (backend) قَبل Sprint 2a (catalog data).
> **v1.2**: Sprint 8 (custom PCB) **DELETED** — JIHAD doesn't manufacture.

### 6.1 Sprint Effort Table — v1.2 COTS-only accounting

> v1.2: «Full DAL-A + cert» column replaced by «Full DAL-B + range-acceptance»
> column. The 10× over-estimate of v1.1 was for DAL-A custom-PCB scope.
> COTS-only scope is 3-5× the software effort، not 10-15×.

| # | Sprint | Layer | Software effort | Full DAL-B + integration effort | Dependency | Outputs |
|---|---|---|---|---|---|---|
| **0** | Infrastructure | L1 | 4-6h | 4-6h | none | Vendor hierarchy + `_shared/jihad_dev_ids.hpp` + `spi.cpp/i2c.cpp/can.cpp` templates |
| **0a** | Catalog schemas | L2 | 2-3h | 4-6h | 0 | `data/hw_catalog/_schema/*.yaml` + JSON-schema validators |
| **2** | Pixhawk 6X complete | L1 | 12-15h | 30-45h (+ HIL bench + 7 driver reviews) | 0 | BMP388 + ICM-45686 + BMI088 + IST8310 + UBX + INA226 + IWDG production |
| **2a** | Pixhawk catalog | L2 | 1h | 2-4h | 0a، 2 | Pixhawk entries في catalog YAML |
| **3** | Backend services | L3 | 6-8h | 14-20h (+ DAL-B reviewer for build endpoint) | 0a، 2a | `hw_catalog_service.py` + 6 FastAPI endpoints + tests |
| **4** | Hardware Configurator UI | L4 | 12-15h | 14-18h (+ UX review) | 3 | `HardwareConfiguratorView.vue` + BoardPicker + SensorAssignmentBoard + ProtocolStackEditor + Build flow |
| **5** | Pixhawk derivatives | L1+L2 | 8-10h | 25-40h (+ HIL per board) | 2 | fmu-v6c + fmu-v6xrt + fmu-v5x + Holybro + CUAV + ARK |
| **6** | Protocols & telemetry | L1+L2 | 12-15h | 30-50h (+ MAVLink security + Cyphal + COTS RF radio) | 2 | MAVLink + Cyphal + RTCM |
| ~~**8**~~ | ~~jihad/fc-v1 custom~~ | — | ~~❌ DELETED v1.2~~ | — | — | Re-opens only on scenario-C upgrade |

### 6.2 Sprint 7 effort breakdown — v1.2 COTS-only

v1.1 said 660-1220h (custom shields + DO-178C reviewer). v1.2 honest accounting for COTS scope:

| Sub-activity | Effort | JIHAD DAL | Notes |
|---|---|---|---|
| Pyro driver (Pixhawk AUX pin + software interlocks) | 15-25h | B | DAL-A interlock provided by COTS arm switch (vendor-cert) |
| Signed bootloader integration (existing PX4 bootloader + verify) | 10-20h | B | Use PX4 bootloader signature scheme، not custom |
| ~~Recovery driver (trigger logic for COTS kit + apogee detection)~~ | — | — | **REMOVED v1.13** — tactical scope: no parachute/recovery |
| Igniter driver (command logic for COTS arm + igniter module) | 10-15h | B | DAL-A interlock provided by COTS arm switch |
| Range-acceptance test plan + documentation | 10-20h | B | Per-range requirements، not full DO-178C |
| Independent DAL-B reviewer engagement | 5-10h | B | Per-session review only، not DAL-A continuous |

> **The 10× drop in Sprint 7**: removing custom PCB design + DAL-A reviewer + MIL-STD-882E full FMEA + DO-178C objectives matrix. COTS-mediated DAL-A means the safety properties exist physically، but JIHAD's code only needs to send signals correctly (DAL-B). The reviewer cost ($16K-80K per cycle) is gone.

### 6.3 Tier-1 Critical (parallel track، MUST close before any flight claim)

| # | Sprint | Software effort | Full effort (v1.2 COTS) | Insertion |
|---|---|---|---|---|
| **A** | RT Scheduler (R2.6) — **detailed in `EMBEDDED_RUNTIME_PLAN.md` §7 (sub-sessions A.1–A.8)** | 20-30h | 30-50h (+ WCET analysis، DAL-B reviewer only) | After Sprint 0، before Sprint 1 hot-path use. SR-HW-RT-SCHED-001 |
| **B** | IWDG + brown-out + hard-fault trio | 10-15h | 20-35h (+ HIL fault injection) | After Sprint 2 |
| **C** | Triple-IMU voter (R2.3.9) | 8-10h | 20-35h (+ FDIR + DAL-B reviewer) | After Sprint 1 + 2 (3 IMU drivers). SR-HW-IMU-VOTE-001 |
| **D** | MPU + stack guards | 6-8h | 10-15h (+ MISRA-C subset، not full DO-178C) | After Sprint 0، parallel to A |
| **E** | A/B partitions + signed bootloader (PX4 default) | 15-20h | 30-50h (+ HIL fail-injection، existing PX4 scheme) | After Sprint 7. ~~v1.1 said 80-130h with DAL-A reviewer~~ |

### 6.4 Sprint ↔ R2 Phase Mapping (per User Rule cross-ref §8)

> v1.0 §8 said "PENDING_PLAN.md → R2 session ledger" but never showed the mapping.
> v1.1 makes the mapping explicit so the two documents do not drift.

| Master Plan Sprint | R2 Phase / Session | Status as of 2026-05-10 |
|---|---|---|
| Sprint 0 (Infrastructure) | R2.1 (Board Definition Architecture) | ✅ closed 2026-05-08 |
| Sprint 0a (Catalog schemas) | new — overlay on R2.1 | ✅ closed 2026-05-10 (4 schemas + validator + CI gate + 26 tests) |
| ~~Sprint 1a (M130 catalog)~~ | ~~new — overlay on R2.3~~ | ❌ **REMOVED v1.17** (Sprint 2a Pixhawk catalog already covers the fleet) |
| Sprint 2 (Pixhawk 6X complete) | R2.2 + R2.3.x + R2.4.x | 🟡 partial: R2.2 ✅، R2.3.1 ✅، R2.3.2-11 ❌، R2.4.1+8+9 ✅، R2.4.2-7 ❌ |
| Sprint 2a (Pixhawk catalog) | new — overlay on R2.3+R2.4 | ✅ closed 2026-05-10 (Pixhawk 6X + 8 sensors + 5 protocols + compat rules) |
| Sprint 3 (Backend services) | new — was implicit، lift to R2.x | ✅ closed 2026-05-10 (10 endpoints + 7 validator rules + Ed25519 audit + 64 tests) |
| Sprint 4 (Hardware Configurator UI) | new — was implicit، lift to R2.x | ✅ closed 2026-05-10 (5 Vue components + view + Pinia store + 5 Playwright e2e) |
| Sprint 5 (Pixhawk derivatives) | new — was implicit (R2.7 was removed in v2) | ✅ closed 2026-05-10 (4 boards: 6C، 6X-RT، CUAV X7+، ARK V6X + 21 parametrized tests) |
| Sprint 6 (Protocols & telemetry) | overlay on R2.3 + R2.4 + new RF session | ❌ |
| ~~Sprint 8 (jihad/fc-v1 custom)~~ | ~~R2.7-removed-then-deferred~~ | ❌ **DELETED v1.2** — JIHAD doesn't manufacture |
| **Sprint A (RT Scheduler)** | **R2.6 (Flight SW Integration)** | 🟡 **host-closed 7/8 sub-sessions** 2026-05-11 صَباحاً مُتَأَخِّراً (A.1 + A.3 v1.7: FreeRTOS backend + host stub + 14/14 GTest؛ A.6 v1.8: flight_tasks registrar + 9/9 GTest؛ A.4 v1.9: DWT cycle-counter driver + per-task WCET trace table + 52 GTest؛ **A.5 + A.6.3 v1.10: 4 reliability primitives integrated against FreeRTOS scheduler `test_reliability_freertos.cpp` (11 GTest) + dual-backend parity proof `test_flight_tasks_freertos.cpp` expanded 3 → 10 GTest**). الـ remaining: A.2 (vendor FreeRTOS port — blocked على source procurement)، A.7-A.8 (HIL — blocked على Pixhawk procurement). **الـ software-side لِـ Sprint A مُغلَق بِالكامِل**. Flight claim لِلـ 4 software-closed drivers ما زال ❌ حَتَّى A.7 HIL. |
| **Sprint B (IWDG + brown-out + fault dump)** | R2.4.5 + R2.4.7 + R2.4.8-fault | ✅ **3/3 host-closed + Pixhawk + MicoAir + brown-out subsystem all wired (v1.22)** — IWDG (v1.18 — 33/33 GTest، 3180 B ARM obj، SR-DRV-015) + Brown-out (v1.19 — 26/26 GTest after v1.22 +5 LateBinding، 1314 B ARM obj، SR-DRV-INA226-BO-001) + Fault Dump (v1.20 — 26/26 GTest، 1660 B ARM obj، SR-DRV-FAULT-DUMP-001). All 3 sessions DAL-A، all ARM-clean، all composition-driven. **v1.21 Pixhawk 6X wire-up**: `flight_boot()` + real `Stm32H7FaultDumpDriver` (BBSRAM-backed). 9/9 integration test PASS (5 boot + 4 brown-out). **v1.22 MicoAir H743 parallel wire-up**: same pattern، 9/9 integration test PASS. **v1.22 brown-out late-binding subsystem**: `attach_power_source()` API + eager singleton in board_init — sensor_buses_init() can attach real INA226 without board-init refactor. HIL + cold-reset cycle + real-rail attach all hardware-blocked (Sprint A.7 — Pixhawk + MicoAir bench). |
| **Sprint C (Triple-IMU voter)** | R2.3.9 (Triple-IMU voter) | 🟡 **host-closed + pixhawk-6x board scaffold landed (v6 2026-05-17)** — voter algorithm closed pre-existing (`core_cpp/src/gnc/triple_imu_voter.cpp`، 73/73 GTest); HAL→Runtime adapter `HalImuSource` closed 2026-05-17 (16/16 GTest, ARM-clean); flight-tasks registrar closed 2026-05-17 (`test_flight_tasks_triple_imu.cpp` 6/6). **v6 closure**: pixhawk-6x `board_init.cpp` now instantiates 3 `HalImuSource` singletons (one per SPI slot — A=SPI1 ICM-42688P / B=SPI4 ICM-45686 / C=SPI3 BMI088) + 1 `TripleImuVoter` singleton with default config. Late-bind API `attach_imu_a/b/c(IIMU*)` mirrors brown-out scaffold. Public accessors `imu_voter()` + `imu_source_a/b/c()` consumed by flight-tasks registrar. Inert at boot (voter classifies AllFaulted) until `sensor_buses_init` lands the real IIMU drivers. **+5 integration tests** (`test_pixhawk_boot_integration.cpp` ImuScaffold/AllFaulted/Attach/VoterFuses/Idempotent). HIL bench gated on Sprint A.7 (Pixhawk silicon procurement). SR-HW-IMU-VOTE-001. |
| **Sprint D (MPU + stack guards)** | new — overlay on R2.6 | 🟡 **host-closed (v6 2026-05-17)** — MPU primitive closed pre-existing (Sprint B.5، 15/15 GTest، wired into `flight_boot()`). StackGuardManager pure-LOGIC layer closed pre-existing (`embedded/runtime/stack_guard.cpp`، 24/24 GTest). **v6 closure (this session)**: stack-guard wiring landed in `flight_boot()` — `FlightBootInputs` gained `{stack_guard, stack_regions, stack_region_count, overflow_hook}`، `FlightBootOutputs` gained `{stack_guard_installed, stack_regions_registered, stack_regions_painted}`، `BootStatus` gained `StackGuardRegisterFailed=5` + `StackGuardPaintFailed=6`. Step ordering: IWDG → MPU → **StackGuard** → Fault. Re-entrant-safe (auto-`reset()` on second call so soft-reset boot loops don't trip duplicate-name rejection). +7 host tests (`FlightBootStackGuard` suite — 17/17 PASS): null-skip، install + register + paint، zero-region، register-rejection short-circuit، overflow-hook + C-shim round-trip، reentrant boot، full IWDG→MPU→Guard→Fault MMIO ordering. Boards (Pixhawk، MicoAir) have NOT yet supplied their `kStackRegions[]` table — that lands when each board's RTOS task table is finalised (R2.6 follow-up). SR-STACK-GUARD-001 + SR-BOOT-001. |
| ~~Sprint E~~ (A/B + signed bootloader) | ❌ removed v6 (2026-05-17) — fire-and-forget tactical، USB-only flashing → secure boot + A/B partitions out of scope |

> **Implication**: closing all 7 master-plan sprints does NOT close R2 — it closes a software cross-section.
> R2.8 (manufacturing) **DELETED v1.2** (JIHAD doesn't manufacture). R2.9 (ground tests) and R2.10 (free flight)
> remain blocked by range agreement + RSO certification (L8، not by JIHAD scope).

---

## 7. Critical Path (v1.2 — COTS scope)

### 7.1 First user-visible feature (Hardware Configurator UI)

```
Sprint 0  ──(4-6h)─→ Sprint 0a ──(2-3h)─→ Sprint 1 ──(8-10h)─→ Sprint 1a ──(1h)─→ Sprint 3 ──(6-8h)─→ Sprint 4 ──(12-15h)─→ ✅ UI live
                                       └→ Sprint 2 ──(12-15h)──→ Sprint 2a ──(1h)──→ ▲
```

**Total (software-only)**: ≈ **47-58 hours** (6-7 working days for one engineer).

> ⚠️ Tier 1.10 (HIL framework) is NOT on this path — UI works against software-mocked sensors.
> Real hardware integration adds Sprint A (RT Scheduler) + HIL bench + procurement.

### 7.2 Production COTS-flight-grade — software effort only

```
Foundation  →  Tier 1 Critical (Sprints A-E)  →  All Hardware (Sprints 1-2-5-6)  →  Safety (Sprint 7 v1.2)
   ~7-9h          ~60-83h                            ~70-90h                            ~30-50h
```

**Total (software-only)**: ≈ **170-230 hours** (≈ 21-29 working days for one engineer; 3 months part-time).

### 7.3 Production COTS-flight-grade — Full v1.2 (DAL-B + integration + range-acceptance)

```
Foundation                  ~10-15h
Tier 1 Critical             ~110-185h   (Sprints A-E with HIL + DAL-B reviewer only، no DO-178C DAL-A)
All Hardware                ~145-210h   (Sprints 1-2-5-6 with HIL bench + procurement)
Safety integration (v1.2)   ~80-200h    (Sprint 7 — COTS-mediated، per §6.2)
COTS module verification    ~30-60h     (NASA RDC vendor letters + arm switch + recovery kit)
Range-acceptance + Ops (L8) ~100-200h   (DAL-B-friendly range، NOTAM، insurance، RSO)
```

**Total (v1.2 COTS flight-grade)**: ≈ **475-870 hours** (≈ 60-110 working days for one engineer).
**With a 2-engineer team**: ≈ **6-10 months calendar**، assuming Pixhawk 6X procurement + COTS modules selection done early.

### 7.4 Full vision (all 7 sprints + Tier 1-5 software-only)

≈ **240-330 hours** (slightly less than v1.0 estimate since Sprint 8 removed).

> **The numbers shrunk dramatically (v1.1 → v1.2)**:
> - v1.1 full flight-grade: ~1945-3585h (DAL-A + custom shields + DO-178C reviewer)
> - v1.2 full COTS flight-grade: **~475-870h** (DAL-B + COTS integration + range-acceptance)
> - The 4-7× drop reflects the elimination of EE/PCB/QC/DO-178C-DAL-A scope — not lower quality but **different scope**.

---

## 8. Cross-References

| Document | Scope retained | Scope moved here |
|---|---|---|
| `BOARD_DECISION.md` | The single binding decision (Pixhawk 6X primary، jihad-fc-v1 deferred) + signatures + amendments | All "what other boards do we plan to support" → §5.1 |
| `BOARD_TRADE_STUDY.md` | The trade-off scoring matrix between candidates | All "future board support roadmap" → §5.1 + §6 |
| `HARDWARE_MATRIX.md` | The R3-algorithm × hardware-readiness matrix (algorithm POV) | All "what hardware exists" → §5 |
| `PENDING_PLAN.md` | The R2 tactical sessions (J-R2.0 .. J-R2.10) | All "what other releases bring" + cross-release dependencies → §6 |
| `PROTOCOLS.md` | The byte-level wire specification per protocol | All "which drivers implement which protocols" → §5.3 |
| `PROVENANCE.md` | The per-driver vendoring ledger (date، PX4 ref، adaptation steps، DAL، reviewer) | None — kept verbatim. |
| `PX4_LEVERAGE.md` | The PX4 reference policy (Layer 2.1 / 2.2 / 2.3 + forbidden categories) | None — kept verbatim. |
| **`EMBEDDED_RUNTIME_PLAN.md`** (sub-plan, v1.3) | The full L3 plan: RT scheduler architecture، WCET، heap guard، RT logger، watchdog، PX4/ArduPilot comparison، Sprint A breakdown (8 sub-sessions A.1–A.8)، R2.6 sessions 5-7، 8 new SR-RT-* requirements، 8 L3-specific open questions. | Master plan retains: §0.5 L3 row، §3.1.1 Tier-1.1 row، §3a SR-HW-RT-SCHED-001، §6.3 Sprint A row، §10.Q8 — all as cross-references only. |

### Reading Order

| Reader | Read in this order |
|---|---|
| New engineer onboarding | This doc → `PX4_LEVERAGE.md` → `PROTOCOLS.md` → `PROVENANCE.md` → `EMBEDDED_RUNTIME_PLAN.md` (if working on L3) |
| Reviewer (DAL-B sign-off) | `BOARD_DECISION.md` → This doc §3 → `PENDING_PLAN.md` → `PROVENANCE.md` → `EMBEDDED_RUNTIME_PLAN.md` (if reviewing Sprint A) |
| Operator / mission planner | This doc §1 + §4 → `MDB.yaml` → mission file format docs |
| Auditor (post-incident) | This doc §3 + §8 → `PROVENANCE.md` → `TRACEABILITY.md` → `SAFETY_CASE.md` |

---

## 9. Change Control

This document is **strategic** (vision + roadmap). Tactical changes (per-driver
status، per-session sign-off) live in:

- `PENDING_PLAN.md` — R2 session ledger
- `PROVENANCE.md` — per-driver vendoring entries
- `PROGRESS.md` — chronological closure log

Strategic changes to this document REQUIRE:
1. PR review by the GNC lead.
2. Update of the change log table in §0.
3. Bumping the version (v1.0 → v1.1 / v2.0).
4. Cross-reference updates in §8 if any consumer doc moves.
5. Re-validating §0.5 Coverage Declaration if scope changes (per User Rule #4).
6. Re-validating §3a SR Roster if any new component is added (per User Rule #1).

---

## 10. Open Questions / Unknowns

> **Per User Rule #4**: any unanswered question that could change the plan's
> scope is enumerated here. Each question carries a target answer date and
> a binding owner. No question is allowed to silently expire — at the target
> date، either it is answered (with the answer captured in PROVENANCE.md or
> the relevant decision doc) or it is escalated to the Flight Authority Board.

| # | Question | Owner | Target | Impact if unanswered |
|---|---|---|---|---|
| **Q1** | M130 STM32F405 firmware source — do we have git access OR is it vendor lockout؟ If lockout، how do we audit the deployed pyro path (currently a black box)؟ | HW Lead | 2026-05-25 | Blocks Sprint 1 and §11.3. Without source، the deployed fleet's authority chain is unauditable — `pyro/m130_legacy` cannot be DAL-B signed |
| ~~**Q2**~~ | ~~DAL-A reviewer~~ | — | — | ❌ **DEFERRED v1.2** — DAL-A reviewer NOT REQUIRED at COTS-only scope. Re-opens only on scenario-C upgrade |
| **Q3** | Cyphal vs DroneCAN — re-open trigger for DroneCAN؟ Defined as: "any customer-supplied legacy node forces v0 compatibility AND is on the flight critical path". Otherwise Cyphal-only is final | GNC Lead | 2026-09-01 | Plan declares Cyphal primary. DroneCAN re-opens only if trigger fires — see §5.3 |
| **Q4** | ITAR / EAR — are any selected tactical-grade sensors export-controlled؟ Does this restrict who can review the code or test on real hardware؟ | Project Lead + counsel | 2026-06-15 | Could block international contractors / reviewers. Could block open publication of PROVENANCE.md fields |
| **Q5** | Range agreement — which DAL-B-friendly range will we use for first free flight؟ Tripoli Rocketry Association؟ NAR high-power site؟ Local amateur range؟ NOTAM filing process؟ Insurance coverage؟ | Project Lead + RSO contractor | 2026-09-01 | Blocks R2.10 — v1.2 needs DAL-B-friendly range، not full DO-178C site |
| **Q6** | Pixhawk 6X procurement — vendor (Holybro vs ARK)؟ Quantity (≥ 2 for redundancy testing)؟ Lead time؟ Customs / ITAR (Pixhawk 6X has US-origin components) | HW Lead + Procurement | 2026-05-20 | Blocks Sprint 2 HIL bring-up + Tier 1.10 (HIL framework) |
| **Q7** | Catalog YAML versioning — when v2 schema lands، how do existing flight builds pin to v1؟ Do we ship per-version JSON-schema files أَم single file مَع `schema_version` field؟ | Software Lead | 2026-06-30 | Affects Sprint 0a design. Without versioning، v2 catalog could silently invalidate all v1 flight builds |
| **Q8** | RT scheduler base — **moved to `EMBEDDED_RUNTIME_PLAN.md` L3.Q1**. RTOS port (FreeRTOS، NuttX) vs bare-metal scheduler؟ NuttX = Layer 2.3 forbidden per PX4_LEVERAGE.md §6. v1.0 of L3 plan recommends FreeRTOS. Master plan summary kept here for cross-reference. | GNC Lead + Software Lead | 2026-07-01 | Affects Sprint A scope significantly (30-50h vs 80-150h) |
| ~~**Q9**~~ | ~~Recovery COTS kit selection~~ | — | **RESOLVED v1.13 — tactical rocket scope has no parachute/recovery subsystem. Question moot.** |
| **Q10** | Telemetry RF link — COTS radio (RFD900x، Holybro radio، LoRaWAN module)؟ Frequency band per range jurisdiction؟ Encryption (HMAC vs AES-GCM)؟ | RF link engineer (TBD) + GNC Lead | 2026-08-15 | Affects §11.4 + Sprint 6. v1.2: COTS-only — no custom RF design |
| **Q11** | Multi-vehicle / swarm — out of v1.x scope (Tier 7.8 deferred). When does this re-open (R5؟)؟ | Project Lead | TBD | Affects long-term API stability — multi-vehicle requires a different `mission_id` / authority model than single-vehicle |
| **Q12** | Trajectory dispersion analysis — which Monte-Carlo bench provides ground truth for the dispersion ellipse (CEP)؟ Existing `6DOF_v4_pure` Python ref vs new C++ paired-MC (R3.11.4)؟ | GNC Lead | 2026-07-15 | Affects §11.5 + Sprint 7 hazard analysis |
| **Q-scope** (NEW v1.2) | Scenario-C upgrade trigger — under what conditions does JIHAD upgrade from DAL-B/COTS to DAL-A/custom؟ Customer mandate؟ Insurance gate؟ Range upgrade؟ | Project Lead | TBD | Affects long-term plan — scenario C re-opens Sprint 8 + DAL-A reviewer + custom shields + ~1500h additional effort |

### Question process

Each question above has been opened as a tracked item. When answered:
1. Question gets a brief written answer in this section (immediately) AND in the appropriate decision doc.
2. Master plan version is bumped (e.g.، v1.1 → v1.2) with the change log entry.
3. If the answer changes the plan's scope (Coverage Declaration in §0.5)، that is also bumped.

---

## 11. Rocket-Engineering Coverage (per User Rule #7) — v1.2 COTS framing

> **Per User Rule #7** — Rocket-engineering thinking: every component must be
> evaluated as a physical decision، not just a software field. v1.2 reframes
> these as **integration of COTS modules** rather than custom design.

### 11.1 Motor + Igniter Interface (COTS-mediated)


| Aspect | Decision required | v1.2 status |
|---|---|---|
| Motor type | Solid (single-burn) vs liquid (throttleable) vs hybrid | ❌ vehicle-by-vehicle، captured per `web/public/data/rocket_models/<vehicle>/rocket_properties.yaml` (الـ SSOT الجَديد بَعد 2026-05-19 cleanup) |
| Igniter module | COTS arm switch + igniter (e.g., Featherweight Magnetic، Aerocon Pyrotek) | ❌ — see §10.Q-igniter |
| Pressure transducer (COTS) | I2C/SPI module on Pixhawk، for liquid + hybrid only | ❌ |
| Hot-fire arm GPIO | Distinct Pixhawk AUX pin، connected to COTS arm switch input | ❌ — captured in §3a SR-HW-IGNITER-001 |
| Continuity check | COTS module reports continuity over CAN/serial، JIHAD reads + gates command | ❌ |
| Ignition driver | `embedded/drivers/igniter/motor_arm/` — JIHAD DAL-B (COTS provides DAL-A) | ❌ Sprint 7 |

### 11.2 Recovery System (COTS Kit + Trigger Logic)

Recovery is **safety-of-life critical**. v1.2: JIHAD does NOT design parachute deploy mechanism — uses COTS altimeters/deployers.

| Aspect | Decision required | v1.2 status |
|---|---|---|
| COTS recovery kit | PerfectFlite StratoLogger vs Featherweight Magnetic vs Eggtimer Quark | ❌ — see §10.Q9 |
| Apogee detection (COTS) | Done by the COTS kit itself (typical: baro + accel agreement) | ✅ **COTS-provided** — JIHAD doesn't need apogee logic if using kit |
| Apogee detection (JIHAD) | If using Pixhawk-only deploy، 2-of-3 sensor consensus per SR-HW-RECOVERY-001 | ❌ — fallback path only |
| Drogue + main deploy altitudes | Configured on COTS kit + mirrored in `web/public/data/rocket_models/<vehicle>/rocket_properties.yaml` (الـ SSOT الجَديد بَعد 2026-05-19 cleanup) | ❌ |
| Pixhawk integration | Pixhawk receives apogee/main events from COTS kit via GPIO and logs them | ❌ Sprint 7 |
| Hardware arm | COTS kit has its own arming switch (twist-to-arm، magnetic، etc.) | ✅ **COTS-provided** |
| Recovery driver | `embedded/drivers/recovery/baroaccel_apogee/` — JIHAD DAL-B (event capture) | ❌ Sprint 7 |

### 11.3 Pyro Pylons (Stage Separation، Payload Deploy)

v1.2: Pixhawk AUX pins fire pyro directly (DAL-B in software) + COTS arm switch on the chassis (DAL-A by vendor). No JIHAD shield.

| Aspect | Decision required | v1.2 status |
|---|---|---|
| Pylon count | Per-vehicle (typically 2-4 for multi-stage) | ❌ — captured in `web/public/data/rocket_models/<vehicle>/rocket_properties.yaml` (الـ SSOT الجَديد بَعد 2026-05-19 cleanup) |
| Channel mapping | Each pylon = independent Pixhawk AUX pin + continuity sense | ❌ |
| Authority chain | armed_key OK + countdown active + 2-person sig + continuity OK (SR-DRV-007) | ⚠️ partial — software exists |
| Hardware arm | COTS arm switch in pyro line (e.g., Aerocon arm switch) — DAL-A by vendor | ✅ **COTS-provided** — no shield needed |
| ~~JIHAD pyro shield~~ | ~~`jihad-pyro-shield-v1` PCB~~ | ❌ **DELETED v1.2** — replaced by COTS arm switch |

### 11.4 Telemetry RF Link (COTS radios)

Communication between airborne FC and ground station. v1.2: COTS radio modules only.

| Aspect | Decision required | v1.2 status |
|---|---|---|
| COTS radio module | Holybro SiK Telemetry Radio v3 (915 MHz)، RFD900x، LoRaWAN | ❌ — see §10.Q10 |
| Frequency band | Per range jurisdiction (US: 902-928 MHz ISM، EU: 868 MHz، etc.) | ❌ |
| Antenna | Omnidirectional dipole on rocket + directional Yagi/log-periodic on ground | ❌ |
| Link budget | COTS radio's published Pt + standard antenna gains، 5-15 km range typical | ❌ — verify against vehicle's max altitude |
| Encryption | MAVLink v2 signing (HMAC-SHA256) is built-in | ⚠️ enable + key management ❌ |
| Ground station coverage | Per launch range، NOTAM-defined corridor | ❌ — see §10.Q5 |

### 11.5 Trajectory Dispersion Analysis (range-acceptance grade)

Required for **range safety**. v1.2: range-acceptance grade (DAL-B) — not full DO-178C.

| Aspect | Decision required | v1.2 status |
|---|---|---|
| Monte-Carlo runner | Existing `6DOF_v4_pure` Python ref vs new paired-MC C++ (R3.11.4)؟ | ❌ — see §10.Q12 |
| Variability sources | Wind، thrust dispersion، mass dispersion، sensor noise، actuator backlash | ⚠️ partial — sim has wind، rest ❌ |
| Output | CEP (50 %)، 99 % impact ellipse، apogee envelope | ❌ |
| Pre-flight gate | Computed dispersion < range bounds → GO. Reports must be archived | ❌ |
| RSO interface | Live link from dispersion bench → RsoConsole | ❌ — RsoConsole.vue exists، server gap |

### 11.7 Wind Shear / Pre-Launch GO/NO-GO

Atmospheric conditions at launch site can change the trajectory enough to violate range bounds.

| Aspect | Decision required | v1.2 status |
|---|---|---|
| Wind monitoring | Met-tower data، balloon sounding، on-pad anemometer (COTS) | ❌ |
| Decision algorithm | Simulated trajectory under measured wind vs range bounds | ❌ |
| GO/NO-GO interface | RSO sees real-time wind + simulated impact ellipse | ❌ |
| Hold criteria | Defined per vehicle (e.g.، wind > 15 m/s = HOLD) | ❌ — captured per `web/public/data/rocket_models/<vehicle>/rocket_properties.yaml` (الـ SSOT الجَديد بَعد 2026-05-19 cleanup) |

### Coverage summary (§11) — v1.2

| Sub-area | JIHAD Software | DAL-A Source | Sprint |
|---|---|---|---|
| 11.1 Motor + Igniter | ❌ | COTS arm switch + igniter module | Sprint 7 |
| 11.2 Recovery | ❌ | COTS deploy kit (PerfectFlite/etc.) | Sprint 7 |
| 11.3 Pyro Pylons | ⚠️ partial | COTS arm switch on pyro line | Sprint 7 |
| 11.4 Telemetry RF Link | ❌ | COTS radio + MAVLink v2 signing | Sprint 6 |
| 11.5 Trajectory Dispersion | ⚠️ partial | n/a (DAL-B analysis، range-acceptance) | Sprint 6 + bench |
| 11.7 Wind Shear / GO-NO-GO | ❌ | n/a (DAL-B operational tool) | Sprint 6 + R2.10 |

> **The pattern in v1.2**: JIHAD owns the **decision logic** (DAL-B). The **physical safety property** is enforced by COTS modules with vendor cert. This is the same pattern PX4 uses for autopilots — they don't design servos، they read PWM specs.

---

**End of Hardware Master Plan v1.3**
