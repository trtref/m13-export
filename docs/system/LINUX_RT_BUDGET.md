# Linux RT Latency Budget — R8.0.x (J-R8.0.1 / J-R8.0.2)

> Companion to `embedded/cmake/aarch64-linux.cmake` (the cross-compile
> toolchain) and `tools/check_linux_rt.py` (the runtime pre-flight
> checker). Defines what "real-time enough for flight" means on the
> `linux` profile (RPi 5 + Jetson Nano + future ARM64 SBCs).
> Verified at deploy time by `tools/check_linux_rt.py`; J-R8.0.2 will
> upgrade that stub to drive `cyclictest` and parse its output.

This doc is the source of truth for the numbers below. It is referenced
by `<algo>.deps.yaml` manifests (per-algorithm tick budgets) and the
J-R8.6 hardware bring-up plan (real-hardware calibration).

## 0. Scope

| Item | In scope (R8.0.x) | Deferred |
|---|---|---|
| Kernel requirements (preempt model, governor, IRQ) | ✅ §1 | per-host audit ⇒ J-R8.0.2 |
| Per-algorithm tick budgets | ✅ §2 | RPi5 / Jetson real-bench calibration ⇒ J-R8.5.1 |
| End-to-end latency budget | ✅ §3 | full-bench measurement ⇒ J-R8.5.1 |
| `cyclictest` targets | ✅ §4 | actual runs on hardware ⇒ J-R8.0.2 + J-R8.6 |
| Cgroups / IRQ affinity enforcement | doc only §1 | enforcement script ⇒ J-R8.0.2 |

## 1. Kernel Requirements

| Item | Value | Verification | Source |
|---|---|---|---|
| Kernel base | Linux 5.15+ | `uname -r` | OSADL [RT-Preempt mainline status][rt-mainline] (5.15 LTS carries the merged PREEMPT_RT bits relevant to ARM64) |
| RT preemption | `CONFIG_PREEMPT_RT=y` (preferred) OR `CONFIG_PREEMPT=y` (acceptable) | `uname -v \| grep -i preempt` OR `zcat /proc/config.gz \| grep PREEMPT` | OSADL test farm criteria [^osadl] |
| Frequency scaling | governor=`performance` | `cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor` | OSADL "How to optimize the OS for RT" [^osadl] |
| CPU isolation | flight cores carved out via `isolcpus=` or cgroups | `cat /sys/devices/system/cpu/isolated` | Kernel admin guide — `kernel-parameters.txt` |
| IRQ affinity | Pinned to non-flight cores | `cat /proc/irq/*/smp_affinity` | RT wiki — IRQ Threading [^rtwiki] |
| Cgroups | `cpu.cfs_period_us=100000`, `cpu.cfs_quota_us=-1` for flight processes | `systemd-cgls` | systemd-cgtop / [systemd resource control][cgroups] |
| `RLIMIT_RTPRIO` | ≥ 99 for the flight process user | `ulimit -r` | `prlimit(2)` |
| THP (transparent huge pages) | `madvise` (not `always`) | `cat /sys/kernel/mm/transparent_hugepage/enabled` | RT wiki — reduces page-walk jitter [^rtwiki] |

[rt-mainline]: https://wiki.linuxfoundation.org/realtime/start
[cgroups]: https://www.freedesktop.org/software/systemd/man/systemd.resource-control.html
[^osadl]: OSADL — Open Source Automation Development Lab; publishes the canonical PREEMPT_RT kernel test farm + RT-tuning checklist at `osadl.org/Realtime-Linux.projects-realtime-linux.0.html`.
[^rtwiki]: `wiki.linuxfoundation.org/realtime/documentation/howto` — Linux Foundation RT Working Group.

## 2. Per-Algorithm Tick Budgets (Linux profile)

Numbers in this table are the **target** budget the algorithm must
honour on the flight hardware. The MCU profile uses a tighter budget
because the Cortex-M7 has predictable cache behaviour; the Linux
profile uses a looser budget because cache misses + page faults
contribute. The `manifest` column points at the algorithm's
`<algo>.deps.yaml` (the per-algorithm authoritative spec).

| Algorithm | Tick budget (linux) | Tick budget (mcu, for reference) | Source / manifest |
|---|---|---|---|
| LQR controller (R3.3.1) | 50 µs | 5 µs | scaled by ~10× to absorb scheduler noise; per-tick LQR is ~30 mul-add of a 4-state model |
| LMPC controller (R3.3.2) | 15 ms | not supported | per `core_cpp/control/lmpc.deps.yaml` ⇒ aarch64 only |
| Three-loop autopilot | 100 µs | 20 µs | trivial closed-form; budget dominated by serial sensor reads |
| UKF15 (R3.5.1) | 5 ms | not supported | per `core_cpp/estimation/ukf15.deps.yaml` ⇒ aarch64 only |
| EKF15 (R3.5.0) | 1 ms | 500 µs | mature optimisation; both profiles supported |
| Factor-graph smoother (R3.5.2) | 50 ms (batch) | not supported | post-flight batch; NOT in the flight tick loop |
| Optimal-PN guidance (R3.4.1) | 50 µs | 10 µs | closed-form 4-mul / 2-add |
| SMC controller (R3.4.2) | 100 µs | 30 µs | scalar saturations + sliding-surface sign |
| H∞ controller (R3.4.3) | 1 ms | 200 µs | matrix-multiply heavy on a 6×6 |
| INDI autopilot (R3.4.4) | 200 µs | 80 µs | per Smeur 2016; pseudo-inverse of control-effectiveness matrix |
| NMPC (deferred R3.3.3) | 50–300 ms | not supported | NOT supported on linux; reserved for `accelerated` profile (CUDA / Hexagon) |

> If the algorithm appears in the linux column with **`not supported`**
> in mcu, then the only path to fly it is through the `linux` profile;
> if `not supported` in linux too then `accelerated` (CUDA / SIMD)
> is the only path. The wizard's Stage 3 disables algorithms whose
> `applicable_profiles` does not include the active board's profile
> (Rule #8).

## 3. End-to-End Latency Budget

The tick deadline below is the *worst-case* time from a sensor sample
hitting the bus to the actuator command leaving the SoC. The control
loop must close inside it.

| Stage | Budget | Notes / source |
|---|---|---|
| Sensor sample → Nav | 2 000 µs | I²C / SPI / GPS UART round-trip; dominated by I²C 400 kHz bus on RPi5 + tail of GPS UBX-NAV-PVT frame |
| Nav → Guidance | 100 µs | guidance runs every 10 ms; budget is for the slot, not the run |
| Guidance → Control | 50 µs | runs every 1 ms; same |
| Control compute | 100 µs (LQR) / 1 000 µs (H∞) / 15 000 µs (LMPC) | per §2 |
| Allocation | 30 µs | always; 4-channel mixer |
| Allocation → Actuator | 1 000 µs | PWM/DMA writeback to ESC; OneShot125 worst case |
| Kernel scheduling jitter | 200 µs | budget for PREEMPT_RT (see §4); 2 000 µs on CONFIG_PREEMPT |
| **Total deadline (LQR loop)** | **3.48 ms** | conservative; real budget allows 5 ms before missing the 200 Hz tick |
| **Total deadline (LMPC loop)** | **18.4 ms** | 50 Hz LMPC ⇒ 20 ms budget; meets with 1.6 ms headroom |

LMPC runs at 50 Hz (20 ms tick) while the inner-loop LQR runs at
200 Hz (5 ms tick); the LMPC tick budget is the loose constraint.
The cascade-rate decision is owned by `core_cpp/control/lmpc.deps.yaml`.

## 4. Cyclictest Targets

`cyclictest` (from `rt-tests`) is the standard tool for measuring
the kernel's wake-up latency. The numbers below are the pass/fail
criteria the J-R8.0.2 checker will enforce; J-R8.0.1 only lays them
out.

| Test | Target | Pass criterion | Source |
|---|---|---|---|
| `cyclictest -p 99 -t 4 -i 1000 -D 60` | Max latency | < 200 µs on PREEMPT_RT | OSADL test farm: 99th percentile on a quiet RT kernel ≈ 30–100 µs; 200 µs is a 2× safety margin [^osadl] |
| Same, CONFIG_PREEMPT only | Max latency | < 2 000 µs | RT wiki: vanilla `CONFIG_PREEMPT` typically 1–2 ms worst case under no load [^rtwiki] |
| Long-run, 1 hr | p99 | < 500 µs (PREEMPT_RT) | covers transient jitter from filesystem activity, timer reprogramming |
| Long-run, 1 hr | Max | < 1 000 µs (PREEMPT_RT) | covers single-shot jitter spikes; we trip the watchdog at 2 ms in flight code |
| RPi 5 specific | Max | < 300 µs target (TBD per J-R8.6 bring-up) | RPi 5 is a BCM2712 (Cortex-A76); has been bench-measured by community at ~100 µs on PREEMPT_RT [BCM2712 RT][bcm2712-rt] |
| Jetson Nano specific | Max | < 400 µs target (TBD per J-R8.6 bring-up) | Tegra X1 (Cortex-A57) is older silicon; community reports ~200 µs on PREEMPT_RT [Tegra RT][tegra-rt] |

[bcm2712-rt]: https://forums.raspberrypi.com/viewtopic.php?t=358721 (community RT-Preempt benchmark on RPi 5; not vendor-certified)
[tegra-rt]: https://forums.developer.nvidia.com/t/jetson-nano-rt-preempt-patch/ (NVIDIA dev forum; community-maintained)

> Community-published numbers are intentionally tagged "TBD per J-R8.6"
> — the binding budget is whatever our bench measures during the
> hardware bring-up. The numbers above set the upper bound for
> "would-be acceptable"; we tighten them after measurement.

## 5. Verification Workflow

| Stage | Step | Owner | Tool |
|---|---|---|---|
| 0 — Build-time | Toolchain present | `aarch64-linux-gnu-gcc` on PATH | `tools/firmware_build.py --target linux-aarch64 --check-toolchain` |
| 1 — Deploy-time (stub) | Kernel preempt model | OS reports `PREEMPT[_RT]` in `uname -v` | `tools/check_linux_rt.py --check` (J-R8.0.1) |
| 2 — Deploy-time (full, J-R8.0.2) | `cyclictest -p 99 -t 4 -i 1000 -D 60` < 200 µs | DAL-B reviewer | `tools/check_linux_rt.py --cyclictest` (planned) |
| 3 — Bench (J-R8.5.1) | LMPC / UKF15 tick fits budget | Bench operator | profiler-instrumented binary |
| 4 — Flight (J-R8.6) | Real hardware logs show no missed ticks | RSO | MCAP timestamp delta + telemetry |

## 6. Deferred to J-R8.0.2 (and beyond)

- `tools/check_linux_rt.py` upgrade to call `cyclictest` and parse its output (this session's stub only inspects `uname -v`).
- Per-board calibration (RPi 5 vs Jetson Nano differ by ~3×).
- Cgroups-based flight process isolation enforcement script.
- IRQ priority audit script (`/proc/interrupts` scrub for unhandled "fasteoi" lines).
- Real-time signal masking audit (`SIGRTMIN..SIGRTMAX` carve-outs).
- THP `madvise()` enforcement at flight process startup.
- `rcu_nocb_poll` + `nohz_full=` boot parameter validation.
- Per-CPU governor lock (some flight loops are happier on `userspace` governor with a pinned frequency).

## 7. References (consolidated)

| Reference | Why cited |
|---|---|
| OSADL — Open Source Automation Development Lab | RT kernel test farm + tuning checklist (kernel + governor) |
| Linux Foundation RT Working Group wiki | IRQ threading + THP guidance |
| `rt-tests` package — `cyclictest(8)` | the standard wake-up latency probe |
| `systemd.resource-control(5)` | cgroups syntax for flight processes |
| Kernel `Documentation/admin-guide/kernel-parameters.txt` | `isolcpus` / `nohz_full` / `rcu_nocb_poll` |
| Smeur, E. et al. 2016, "Adaptive Incremental Nonlinear Dynamic Inversion" | INDI tick budget rationale |
| RPi forums + NVIDIA dev forums (community-maintained) | bench numbers for BCM2712 / Tegra X1 PREEMPT_RT; treated as upper-bound estimates pending J-R8.6 measurement |
| `core_cpp/control/<algo>.deps.yaml` (per algorithm) | the authoritative tick budget per algorithm; this doc summarises |

## 8. Change Log

| Date | Session | Change |
|---|---|---|
| 2026-05-19 | J-R8.0.1 | Initial authorship: kernel requirements §1, per-algorithm budgets §2, end-to-end deadline §3, cyclictest targets §4. Stub-level verification only (§5 stage 1). |
| (planned) | J-R8.0.2 | Replace stub with cyclictest-driven gate; populate §5 stage 2 PASS criteria from a real PREEMPT_RT kernel. |
| (planned) | J-R8.5.1 | Replace community numbers in §4 with bench-measured RPi 5 + Jetson Nano values. |
| (planned) | J-R8.6 | Promote §5 stage 4 to mandatory pre-flight check. |
