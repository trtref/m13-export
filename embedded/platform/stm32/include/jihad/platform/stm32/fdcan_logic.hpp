// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/include/jihad/platform/stm32/fdcan_logic.hpp
//
// @req SR-DRV-FDCAN-001
//
// STM32H7 FDCAN — JIHAD-authored LOGIC layer, Layer 2.1 (hardware
// reference) per `docs/system/PX4_LEVERAGE.md` v2 §2.1 and
// `docs/system/PROVENANCE.md` §3 (no source code copied; PX4 read as
// silicon datasheet only).
//
// PROVENANCE — PX4 / NuttX reference files consulted:
//   * `/home/yoga/PX4-Autopilot/platforms/nuttx/NuttX/nuttx/arch/arm/
//      src/stm32h7/hardware/stm32_fdcan.h`
//       — Register offsets (DBTP, NBTP, CCCR, GFC, SIDFC, RXF0C,
//         RXF0S, RXF0A, TXBC, TXFQS, TXBAR, ...) and bit-field
//         shifts/masks (RM0433 §56.4).
//   * `/home/yoga/PX4-Autopilot/platforms/nuttx/NuttX/nuttx/arch/arm/
//      src/stm32h7/stm32_fdcan_sock.c`
//       — Bit-timing computation outline (function `fdcan_bittiming`
//         which itself ports the CANopen 1995 reference algorithm by
//         U. Koppe, "Automatic Baudrate Detection in CANopen Networks",
//         CAN in Automation, 2003). The math is public; the PX4 file
//         was consulted only to verify register-encoding conventions
//         (TSEG1 / TSEG2 / NBRP / NSJW are stored as `actual − 1`).
//         JIHAD's `compute_bit_timing()` is hand-authored.
//   * STM32H7 Reference Manual RM0433 §56.4 — register map.
//
// Why JIHAD owns this layer: per User Rule #4, we must close the
// 8-layer stack, and Layer 5 (Drivers) needs FDCAN MMIO when running
// on bare-metal STM32H7 (no NuttX). The XQPower driver
// (`embedded/drivers/actuator/xqpower_can/`) sits on top of `ICanBus`;
// today the only MMIO backend that satisfies `ICanBus` is
// `LinuxCanBus` (SocketCAN). This file closes the LOGIC half of the
// bare-metal STM32H7 backend; the MMIO driver class is the next
// deliverable.
//
// ──────────────────────────────────────────────────────────────────────
// Design contract
// ──────────────────────────────────────────────────────────────────────
//
// Two layers, matching the existing IWDG/MPU/FaultDump pattern:
//
//   1. Pure LOGIC — `compute_bit_timing()`, `nbtp_register_value()`,
//      `encode_std_filter()`, `encode_tx_header()`, `decode_rx_header()`.
//      No MMIO. Pure functions. Exhaustively GTest-covered on host.
//
//   2. (Next session) MMIO DRIVER — `class FdcanDriver` wrapping the
//      LOGIC plus init sequence, RX FIFO drain, TX FIFO push, behind
//      an injectable `RegWriter`/`RegReader`. Implements `ICanBus`.
//
// ──────────────────────────────────────────────────────────────────────
// FDCAN hardware facts (STM32H7 RM0433 §56.4)
// ──────────────────────────────────────────────────────────────────────
//
// FDCAN1 base = 0x4000A000   (APB1)
// FDCAN2 base = 0x4000A400
// Message RAM base = 0x4000AC00 (10 kiB shared between FDCAN1 + FDCAN2)
//
// Clock source: FDCAN kernel clock — typically derived from PLL1Q on
// Pixhawk 6X (PLL1Q = 100 MHz on the standard config). Caller supplies
// the actual clock frequency to `compute_bit_timing()` so the same
// LOGIC works on NUCLEO-H743ZI2 (HSI 64 MHz) and any other board.
//
// Bit timing is split between Nominal phase (arbitration, classic CAN
// + CAN-FD arbitration) and Data phase (CAN-FD only). JIHAD targets
// classic CAN 2.0A 500 kbps for the XQPower bus, so only the Nominal
// register (NBTP) is computed here. Data phase (DBTP) returns the same
// value to keep the silicon happy.
//
// ──────────────────────────────────────────────────────────────────────
// NBTP register layout (RM0433 §56.4.7)
// ──────────────────────────────────────────────────────────────────────
//
//   bits [6:0]   TSEG2  (7-bit, register-encoded as actual − 1)
//   bits [15:8]  NTSEG1 (8-bit, register-encoded as actual − 1)
//   bits [24:16] NBRP   (9-bit, register-encoded as actual − 1)
//   bits [31:25] NSJW   (7-bit, register-encoded as actual − 1)
//
// ──────────────────────────────────────────────────────────────────────
// Standard ID filter element layout (RM0433 §56.4.21, S0_x)
// ──────────────────────────────────────────────────────────────────────
//
//   bits [10:0]  SFID2  — secondary ID / mask
//   bits [15:11] reserved
//   bits [26:16] SFID1  — primary ID
//   bits [29:27] SFEC   — filter element configuration
//                          (0=disabled, 1=Rx FIFO0, 2=Rx FIFO1,
//                           3=reject, 4=set priority,
//                           5=priority+FIFO0, 6=priority+FIFO1, 7=Rx buffer)
//   bits [31:30] SFT    — filter type
//                          (0=range, 1=dual, 2=mask, 3=range no XIDAM)
//
// ──────────────────────────────────────────────────────────────────────
// TX buffer element header (RM0433 §56.4.43, T0/T1 words)
// ──────────────────────────────────────────────────────────────────────
//
// T0 (word 0):
//   bits [28:0]  ID  (29-bit extended) or [28:18] for 11-bit standard
//   bit  [29]    RTR (remote transmission request)
//   bit  [30]    XTD (1 = extended 29-bit ID, 0 = standard 11-bit)
//   bit  [31]    ESI (error state indicator — TX FD only; 0 for classic)
//
// T1 (word 1):
//   bit  [15:0]  reserved
//   bits [19:16] DLC (data length code 0..8 for classic; 0..15 for FD)
//   bit  [20]    BRS (bit rate switch — FD only)
//   bit  [21]    FDF (FD format — 0 for classic CAN)
//   bits [22]    reserved
//   bit  [23]    EFC (event FIFO control — 1 to log TX events)
//   bits [31:24] MM  (message marker — caller's 8-bit cookie)
//
// Words 2..3: data bytes 0..7 (little-endian per RM0433).

#pragma once

#include <array>
#include <cstdint>

namespace jihad::platform::stm32::fdcan {

// ──────────────────────────────────────────────────────────────────────
// Register-level constants (cross-checked against RM0433 §56.4 and
// PX4's `arch/arm/src/stm32h7/hardware/stm32_fdcan.h`).
// ──────────────────────────────────────────────────────────────────────

// Peripheral base addresses on STM32H7.
constexpr uint32_t kFdcan1BaseH7 = 0x4000A000u;
constexpr uint32_t kFdcan2BaseH7 = 0x4000A400u;

// Shared Message RAM base (10 kiB, partitioned between the two FDCAN
// instances at runtime).
constexpr uint32_t kCanRamBaseH7 = 0x4000AC00u;
constexpr uint32_t kCanRamSize   = 10240u;  // bytes

// Register offsets relative to the FDCAN instance base.
constexpr uint32_t kCrelOffset    = 0x0000u;  // Core release (read-only)
constexpr uint32_t kEndnOffset    = 0x0004u;  // Endian (read-only, must read 0x87654321)
constexpr uint32_t kDbtpOffset    = 0x000Cu;  // Data bit timing
constexpr uint32_t kCccrOffset    = 0x0018u;  // CC control
constexpr uint32_t kNbtpOffset    = 0x001Cu;  // Nominal bit timing
constexpr uint32_t kEcrOffset     = 0x0040u;  // Error counter (read-only)
constexpr uint32_t kPsrOffset     = 0x0044u;  // Protocol status (read-only)
constexpr uint32_t kIeOffset      = 0x0054u;  // Interrupt enable
constexpr uint32_t kIrOffset      = 0x0050u;  // Interrupt register
constexpr uint32_t kGfcOffset     = 0x0080u;  // Global filter configuration
constexpr uint32_t kSidfcOffset   = 0x0084u;  // Std-ID filter configuration
constexpr uint32_t kXidfcOffset   = 0x0088u;  // Ext-ID filter configuration
constexpr uint32_t kRxf0cOffset   = 0x00A0u;  // Rx FIFO 0 configuration
constexpr uint32_t kRxf0sOffset   = 0x00A4u;  // Rx FIFO 0 status
constexpr uint32_t kRxf0aOffset   = 0x00A8u;  // Rx FIFO 0 acknowledge
constexpr uint32_t kRxescOffset   = 0x00BCu;  // Rx buffer/FIFO element size
constexpr uint32_t kTxbcOffset    = 0x00C0u;  // Tx buffer configuration
constexpr uint32_t kTxfqsOffset   = 0x00C4u;  // Tx FIFO/queue status
constexpr uint32_t kTxescOffset   = 0x00C8u;  // Tx buffer element size
constexpr uint32_t kTxbarOffset   = 0x00D0u;  // Tx buffer add request

// CCCR (CC Control register) bits we actually program.
constexpr uint32_t kCccrInit  = (1u << 0);   // Initialization mode
constexpr uint32_t kCccrCce   = (1u << 1);   // Configuration change enable
constexpr uint32_t kCccrAsm   = (1u << 2);   // Restricted operation
constexpr uint32_t kCccrCsa   = (1u << 3);   // Clock stop acknowledge (RO)
constexpr uint32_t kCccrCsr   = (1u << 4);   // Clock stop request
constexpr uint32_t kCccrMon   = (1u << 5);   // Bus monitoring
constexpr uint32_t kCccrDar   = (1u << 6);   // Disable automatic retransmission
constexpr uint32_t kCccrTest  = (1u << 7);   // Test mode enable
constexpr uint32_t kCccrFdoe  = (1u << 8);   // FD operation enable
constexpr uint32_t kCccrBrse  = (1u << 9);   // Bit-rate switching enable

// NBTP field shifts / masks (register-encoded, all values stored as
// `actual − 1`).
constexpr unsigned kNbtpTseg2Shift  = 0;
constexpr uint32_t kNbtpTseg2Mask   = 0x7Fu << kNbtpTseg2Shift;
constexpr unsigned kNbtpNtseg1Shift = 8;
constexpr uint32_t kNbtpNtseg1Mask  = 0xFFu << kNbtpNtseg1Shift;
constexpr unsigned kNbtpNbrpShift   = 16;
constexpr uint32_t kNbtpNbrpMask    = 0x1FFu << kNbtpNbrpShift;
constexpr unsigned kNbtpNsjwShift   = 25;
constexpr uint32_t kNbtpNsjwMask    = 0x7Fu << kNbtpNsjwShift;

// Hardware ranges for the pre-decrement encoding (i.e. the actual
// segment lengths the hardware can represent).
constexpr unsigned kBs1Min        = 1;
constexpr unsigned kBs1Max        = 256;       // NTSEG1: 8-bit register +1
constexpr unsigned kBs2Min        = 1;
constexpr unsigned kBs2Max        = 128;       // TSEG2: 7-bit register +1
constexpr unsigned kPrescalerMin  = 1;
constexpr unsigned kPrescalerMax  = 512;       // NBRP: 9-bit register +1
constexpr unsigned kSjwMin        = 1;
constexpr unsigned kSjwMax        = 128;       // NSJW: 7-bit register +1

// Standard ID filter element word (S0_x) — RM0433 §56.4.21.
constexpr unsigned kSidfSfid2Shift = 0;
constexpr uint32_t kSidfSfid2Mask  = 0x7FFu << kSidfSfid2Shift;
constexpr unsigned kSidfSfid1Shift = 16;
constexpr uint32_t kSidfSfid1Mask  = 0x7FFu << kSidfSfid1Shift;
constexpr unsigned kSidfSfecShift  = 27;
constexpr uint32_t kSidfSfecMask   = 0x7u << kSidfSfecShift;
constexpr unsigned kSidfSftShift   = 30;
constexpr uint32_t kSidfSftMask    = 0x3u << kSidfSftShift;

// TX header word T0 / T1 layouts — RM0433 §56.4.43.
constexpr unsigned kTxT0IdStdShift = 18;       // 11-bit ID lives in [28:18]
constexpr unsigned kTxT0IdExtShift = 0;        // 29-bit ID lives in [28:0]
constexpr uint32_t kTxT0IdStdMask  = 0x7FFu << kTxT0IdStdShift;
constexpr uint32_t kTxT0IdExtMask  = 0x1FFFFFFFu;
constexpr uint32_t kTxT0Rtr        = (1u << 29);
constexpr uint32_t kTxT0Xtd        = (1u << 30);
constexpr uint32_t kTxT0Esi        = (1u << 31);

constexpr unsigned kTxT1DlcShift = 16;
constexpr uint32_t kTxT1DlcMask  = 0xFu << kTxT1DlcShift;
constexpr uint32_t kTxT1Brs      = (1u << 20);
constexpr uint32_t kTxT1Fdf      = (1u << 21);
constexpr uint32_t kTxT1Efc      = (1u << 23);
constexpr unsigned kTxT1MmShift  = 24;
constexpr uint32_t kTxT1MmMask   = 0xFFu << kTxT1MmShift;

// RX header word R0 / R1 layouts — RM0433 §56.4.40, identical to TX
// at the ID/XTD/RTR positions (the chip puts received frames in the
// same wire format). RX adds an 8-bit timestamp + 7-bit filter-index
// in R1 that TX has none of.
constexpr unsigned kRxR1RxtsShift = 0;         // RX timestamp (16-bit)
constexpr uint32_t kRxR1RxtsMask  = 0xFFFFu;
constexpr unsigned kRxR1DlcShift  = 16;
constexpr uint32_t kRxR1DlcMask   = 0xFu << kRxR1DlcShift;
constexpr uint32_t kRxR1Brs       = (1u << 20);
constexpr uint32_t kRxR1Fdf       = (1u << 21);
constexpr unsigned kRxR1FidxShift = 24;        // matched filter index
constexpr uint32_t kRxR1FidxMask  = 0x7Fu << kRxR1FidxShift;
constexpr uint32_t kRxR1Anmf      = (1u << 31); // accepted non-matching frame

// ──────────────────────────────────────────────────────────────────────
// Pure LOGIC — bit timing
// ──────────────────────────────────────────────────────────────────────

// Caller-side request: target bus bitrate + FDCAN kernel clock.
struct BitTimingConfig {
    uint32_t bitrate_bps     = 500000;   // bus bitrate (1M / 500k / 250k / 125k)
    uint32_t clk_hz          = 100000000;// FDCAN kernel clock
    uint32_t sjw_quanta      = 1;        // synchronization jump width in TQ
    // Sample-point target in per-mille (e.g. 875 = 87.5 %). The chosen
    // bs1/bs2 split aims at this; effective sample point is reported in
    // `BitTiming.actual_sample_point_permil`.
    uint16_t sample_point_permil = 875;
};

enum class BitTimingError : uint8_t {
    Ok                     = 0,
    InvalidConfig          = 1,    // null output, zero clk, zero bitrate, etc.
    BitrateTooHighForClock = 2,    // prescaler underflows (clk/bitrate < required quanta)
    BitrateNotRepresentable = 3,   // no integer (prescaler, BS) split satisfies
    PrescalerOutOfRange    = 4,    // prescaler > 512
    SegmentOutOfRange      = 5,    // bs1 > 256 or bs2 > 128
};

// Output of `compute_bit_timing()`. All fields are the actual segment
// lengths in time quanta (TQ); convert to register values via
// `nbtp_register_value()` which subtracts 1 internally.
struct BitTiming {
    uint16_t prescaler = 1;            // 1..512 (NBRP register = prescaler − 1)
    uint16_t bs1       = 1;            // 1..256 (NTSEG1 register = bs1 − 1)
    uint8_t  bs2       = 1;            // 1..128 (TSEG2 register = bs2 − 1)
    uint8_t  sjw       = 1;            // 1..128 (NSJW register = sjw − 1)
    uint16_t actual_sample_point_permil = 0;
    uint32_t actual_bitrate_bps         = 0;
};

// Compute (prescaler, bs1, bs2, sjw) for the requested bitrate and
// kernel clock. The algorithm is well-known (Koppe 2003, ISO 11898);
// JIHAD's implementation:
//   1. quanta_total = clk_hz / bitrate_bps              (must be exact)
//   2. Try max_quanta_per_bit (≥ 1 MHz: 10; else 17) downward to find
//      a divisor of quanta_total. This gives `quanta_per_bit`.
//   3. prescaler = quanta_total / quanta_per_bit
//   4. bs1 + bs2 = quanta_per_bit − 1 (one TQ for the sync segment)
//   5. Split (bs1, bs2) so the sample-point ratio (1 + bs1) /
//      quanta_per_bit best approximates `cfg.sample_point_permil`.
//
// Returns `BitTimingError::Ok` on success and writes through `out`.
// On failure, `*out` is left untouched.
BitTimingError compute_bit_timing(const BitTimingConfig& cfg,
                                  BitTiming* out) noexcept;

// Encode a `BitTiming` into the NBTP register word. All four fields
// are stored as `actual − 1` per RM0433 §56.4.7.
constexpr uint32_t nbtp_register_value(const BitTiming& t) noexcept {
    return ((static_cast<uint32_t>(t.bs2 - 1u))   << kNbtpTseg2Shift)
         | ((static_cast<uint32_t>(t.bs1 - 1u))   << kNbtpNtseg1Shift)
         | ((static_cast<uint32_t>(t.prescaler - 1u)) << kNbtpNbrpShift)
         | ((static_cast<uint32_t>(t.sjw - 1u))   << kNbtpNsjwShift);
}

// Inverse of `nbtp_register_value()` — useful for tests + debugging.
constexpr BitTiming decode_nbtp_register(uint32_t nbtp) noexcept {
    BitTiming t{};
    t.bs2       = static_cast<uint8_t>(((nbtp & kNbtpTseg2Mask)  >> kNbtpTseg2Shift)  + 1u);
    t.bs1       = static_cast<uint16_t>(((nbtp & kNbtpNtseg1Mask) >> kNbtpNtseg1Shift) + 1u);
    t.prescaler = static_cast<uint16_t>(((nbtp & kNbtpNbrpMask)   >> kNbtpNbrpShift)   + 1u);
    t.sjw       = static_cast<uint8_t>(((nbtp & kNbtpNsjwMask)   >> kNbtpNsjwShift)   + 1u);
    return t;
}

// ──────────────────────────────────────────────────────────────────────
// Pure LOGIC — standard ID filter element (S0_x word, RM0433 §56.4.21)
// ──────────────────────────────────────────────────────────────────────

enum class StdFilterAction : uint8_t {
    Disabled       = 0,
    StoreInFifo0   = 1,
    StoreInFifo1   = 2,
    Reject         = 3,
    SetPriority    = 4,
    PriorityFifo0  = 5,
    PriorityFifo1  = 6,
    StoreInRxBuf   = 7,
};

enum class StdFilterType : uint8_t {
    Range          = 0,   // [SFID1 .. SFID2]
    Dual           = 1,   // {SFID1} ∪ {SFID2}
    ClassicMask    = 2,   // (RxId & SFID2) == SFID1     ← acceptance filter
    RangeNoXidam   = 3,   // identical to Range; XIDAM not applied
};

// Builder for one standard-ID acceptance filter.  Caller owns range
// validation: `id1 / id2` must each fit in 11 bits.  Returns the
// pre-encoded 32-bit S0 word ready to write into Message RAM.
constexpr uint32_t encode_std_filter(uint16_t id1, uint16_t id2,
                                     StdFilterAction action,
                                     StdFilterType   type) noexcept {
    return ((static_cast<uint32_t>(id2) & 0x7FFu) << kSidfSfid2Shift)
         | ((static_cast<uint32_t>(id1) & 0x7FFu) << kSidfSfid1Shift)
         | ((static_cast<uint32_t>(action) & 0x7u) << kSidfSfecShift)
         | ((static_cast<uint32_t>(type)   & 0x3u) << kSidfSftShift);
}

// ──────────────────────────────────────────────────────────────────────
// Pure LOGIC — TX/RX frame element headers (T0/T1 and R0/R1 words)
// ──────────────────────────────────────────────────────────────────────

struct TxHeaderWords {
    uint32_t t0 = 0;
    uint32_t t1 = 0;
};

// Build T0/T1 for a classic CAN 2.0A/B frame.  `dlc` is the on-wire
// data length code (0..8 for classic CAN); the caller supplies the
// 11-bit standard ID or 29-bit extended ID via `id`.  `mm` is an
// 8-bit message marker stored in T1 [31:24] — JIHAD uses it as a
// per-frame cookie that round-trips back through the TX event FIFO.
constexpr TxHeaderWords encode_tx_header(uint32_t id,
                                         bool extended,
                                         bool remote,
                                         uint8_t dlc,
                                         uint8_t mm = 0) noexcept {
    TxHeaderWords w{};
    if (extended) {
        w.t0 = (id & kTxT0IdExtMask) | kTxT0Xtd;
    } else {
        w.t0 = ((id & 0x7FFu) << kTxT0IdStdShift);
    }
    if (remote) w.t0 |= kTxT0Rtr;
    // FDF=0 (classic CAN), BRS=0, ESI=0 always for our use case.
    w.t1 = (static_cast<uint32_t>(dlc & 0xFu) << kTxT1DlcShift)
         | (static_cast<uint32_t>(mm)         << kTxT1MmShift);
    return w;
}

struct RxHeaderFields {
    uint32_t id            = 0;     // 11-bit (standard) or 29-bit (extended)
    bool     extended      = false;
    bool     remote        = false;
    bool     fd_format     = false;
    bool     bit_rate_switch = false;
    bool     accepted_non_matching = false;
    uint8_t  dlc           = 0;     // 0..15 raw DLC
    uint8_t  filter_index  = 0;
    uint16_t timestamp     = 0;
};

// Decode R0/R1 words into a structured frame header.  Pure function;
// caller is responsible for reading the data bytes from words 2..3
// of the same FIFO element.
constexpr RxHeaderFields decode_rx_header(uint32_t r0, uint32_t r1) noexcept {
    RxHeaderFields f{};
    f.extended = (r0 & kTxT0Xtd) != 0;
    f.remote   = (r0 & kTxT0Rtr) != 0;
    f.id = f.extended ? (r0 & kTxT0IdExtMask)
                      : ((r0 & kTxT0IdStdMask) >> kTxT0IdStdShift);
    f.fd_format            = (r1 & kRxR1Fdf)  != 0;
    f.bit_rate_switch      = (r1 & kRxR1Brs)  != 0;
    f.accepted_non_matching = (r1 & kRxR1Anmf) != 0;
    f.dlc          = static_cast<uint8_t>((r1 & kRxR1DlcMask)  >> kRxR1DlcShift);
    f.filter_index = static_cast<uint8_t>((r1 & kRxR1FidxMask) >> kRxR1FidxShift);
    f.timestamp    = static_cast<uint16_t>(r1 & kRxR1RxtsMask);
    return f;
}

// Convert raw classic-CAN DLC (0..8) ↔ payload length in bytes.
// (FD-only DLC values 9..15 map to 12/16/20/24/32/48/64; outside the
//  scope of this LOGIC layer because JIHAD targets classic CAN.)
constexpr uint8_t dlc_to_bytes_classic(uint8_t dlc) noexcept {
    return (dlc <= 8u) ? dlc : 8u;
}

// ──────────────────────────────────────────────────────────────────────
// Pure LOGIC — Message RAM partition planner
// ──────────────────────────────────────────────────────────────────────
//
// FDCAN1 + FDCAN2 share a single 10 kiB Message RAM. The partition
// must be programmed at init time (offsets are word-relative — i.e.
// the value written to SIDFC.FLSSA is the offset in *words* from
// `kCanRamBaseH7`). This planner returns a fixed JIHAD layout:
//
//   Per FDCAN instance (5 kiB each):
//     128 std-ID filters    (128 words = 512 B)
//     128 ext-ID filters    (256 words = 1 kiB)
//     Rx FIFO0: 64 elements × 4 words (16 B header + 16 B data hdr →
//               actually 4 words for classic CAN: header 8 B + data 8 B)
//               = 256 words = 1 kiB
//     Tx FIFO:  32 elements × 4 words = 128 words = 512 B
//
//   Total per instance = 768 words = 3 kiB (well under half of 10 kiB).
//
// All offsets returned are word-relative to `kCanRamBaseH7`. To get
// the absolute byte address: `kCanRamBaseH7 + word_offset * 4`.

struct MessageRamLayout {
    uint16_t std_filter_word_offset = 0;
    uint16_t std_filter_count       = 0;     // number of 1-word std filters
    uint16_t ext_filter_word_offset = 0;
    uint16_t ext_filter_count       = 0;     // each ext filter = 2 words
    uint16_t rxfifo0_word_offset    = 0;
    uint16_t rxfifo0_count          = 0;     // each element = 4 words
    uint16_t txfifo_word_offset     = 0;
    uint16_t txfifo_count           = 0;     // each element = 4 words
    uint16_t total_words            = 0;     // bytes used = total_words * 4
};

constexpr unsigned kRamWordsPerInstance = 1280;  // 5 kiB / 4 = 1280 words

// `instance_index` 0 → FDCAN1, 1 → FDCAN2. Returns the fixed JIHAD
// layout with conservative element counts. Never overflows the per-
// instance budget; if the caller wants a custom layout, they can
// call `encode_*_register` themselves.
MessageRamLayout default_message_ram_layout(unsigned instance_index) noexcept;

// ──────────────────────────────────────────────────────────────────────
// Round-trip metric helpers (host-only, used by tests)
// ──────────────────────────────────────────────────────────────────────

// Effective sample-point ratio for a given (bs1, bs2) split, in
// per-mille (1000 = 100.0 %).  sync segment (1 TQ) + bs1 TQ before
// the sample point, bs2 TQ after.
constexpr uint16_t sample_point_permil(uint16_t bs1, uint8_t bs2) noexcept {
    const uint32_t total = 1u + bs1 + bs2;
    return static_cast<uint16_t>(((1u + bs1) * 1000u) / total);
}

// Effective bitrate (bits/s) for a given timing.  Used by
// `compute_bit_timing()` to verify the algorithm's output reproduces
// the requested bitrate exactly (any drift = error 3).
constexpr uint32_t effective_bitrate(uint16_t prescaler, uint16_t bs1,
                                     uint8_t bs2, uint32_t clk_hz) noexcept {
    const uint32_t denom = static_cast<uint32_t>(prescaler) *
                           (1u + bs1 + bs2);
    return (denom == 0u) ? 0u : (clk_hz / denom);
}

}  // namespace jihad::platform::stm32::fdcan
