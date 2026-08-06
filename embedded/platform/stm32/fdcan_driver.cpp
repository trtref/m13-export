// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/fdcan_driver.cpp
// @req SR-DRV-FDCAN-001, SR-DRV-FDCAN-002
//
// STM32H7 FDCAN MMIO driver implementation — wraps the LOGIC in
// `fdcan_logic.hpp` with the actual peripheral + Message RAM access
// sequence so the three closed CAN drivers (XQPOWER, L431 PUI, STM32
// GPIO Group) can run on real STM32H7 silicon, not just SocketCAN.
// See fdcan_driver.hpp for the contract + provenance trail.

#include "jihad/platform/stm32/fdcan_driver.hpp"

namespace jihad::platform::stm32::fdcan {

using jihad::hal::CanFrame;
using jihad::hal::HalStatus;

namespace {

// Default MMIO accessors — only compiled in on a real STM32 cross
// build.  Host tests MUST inject a mock; calling these on host is a
// no-op so the missing-mock condition surfaces as a counter mismatch
// rather than a SIGSEGV.
#if defined(JIHAD_HAL_STM32) && defined(__ARM_ARCH)
void default_writer(uint32_t addr, uint32_t value, void* /*user*/) noexcept {
    *reinterpret_cast<volatile uint32_t*>(addr) = value;
}
uint32_t default_reader(uint32_t addr, void* /*user*/) noexcept {
    return *reinterpret_cast<volatile uint32_t*>(addr);
}
#else
void default_writer(uint32_t, uint32_t, void*) noexcept { /* host no-op */ }
uint32_t default_reader(uint32_t, void*) noexcept { return 0u; }
#endif

// Pack 4 data bytes little-endian into one 32-bit word.
inline uint32_t pack_le32(const uint8_t* p, std::size_t n) noexcept {
    uint32_t w = 0;
    for (std::size_t i = 0; i < n && i < 4u; ++i) {
        w |= static_cast<uint32_t>(p[i]) << (i * 8);
    }
    return w;
}

// Inverse of pack_le32 — unpack a 32-bit word into up to 4 bytes.
inline void unpack_le32(uint32_t w, uint8_t* p, std::size_t n) noexcept {
    for (std::size_t i = 0; i < n && i < 4u; ++i) {
        p[i] = static_cast<uint8_t>((w >> (i * 8)) & 0xFFu);
    }
}

}  // namespace

// ──────────────────────────────────────────────────────────────────────
// ctor + accessors
// ──────────────────────────────────────────────────────────────────────

FdcanDriver::FdcanDriver(const DriverConfig& cfg,
                         RegWriter writer,
                         RegReader reader,
                         void* user) noexcept
    : cfg_{cfg},
      writer_{writer != nullptr ? writer : &default_writer},
      reader_{reader != nullptr ? reader : &default_reader},
      user_{user}
{
    if (cfg_.kernel_clock_hz == 0u) {
        cfg_.kernel_clock_hz = 100'000'000u;   // Pixhawk 6X default
    }
    if (cfg_.sample_point_permil == 0u) {
        cfg_.sample_point_permil = 875u;
    }
}

void FdcanDriver::write_reg(uint32_t addr, uint32_t value) noexcept
{
    writer_(addr, value, user_);
}

uint32_t FdcanDriver::read_reg(uint32_t addr) noexcept
{
    return reader_(addr, user_);
}

uint32_t FdcanDriver::ram_word_addr(uint16_t word_offset) const noexcept
{
    return ram_base_ + static_cast<uint32_t>(word_offset) * 4u;
}

uint32_t FdcanDriver::txfifo_element_addr(uint8_t put_index) const noexcept
{
    // TX FIFO element = 4 words; element 0 starts at txfifo_word_offset.
    const uint32_t base_words = ram_.txfifo_word_offset;
    const uint32_t off_words  = base_words +
                                static_cast<uint32_t>(put_index) * kFifoElemWords;
    return ram_word_addr(static_cast<uint16_t>(off_words));
}

uint32_t FdcanDriver::rxfifo0_element_addr(uint8_t get_index) const noexcept
{
    const uint32_t base_words = ram_.rxfifo0_word_offset;
    const uint32_t off_words  = base_words +
                                static_cast<uint32_t>(get_index) * kFifoElemWords;
    return ram_word_addr(static_cast<uint16_t>(off_words));
}

uint32_t FdcanDriver::std_filter_element_addr(unsigned filter_index) const noexcept
{
    // Each standard-ID filter element = 1 word.
    const uint32_t base_words = ram_.std_filter_word_offset;
    const uint32_t off_words  = base_words + filter_index;
    return ram_word_addr(static_cast<uint16_t>(off_words));
}

// ──────────────────────────────────────────────────────────────────────
// init helpers
// ──────────────────────────────────────────────────────────────────────

HalStatus FdcanDriver::enter_init_mode() noexcept
{
    // Set CCCR.INIT.  In real silicon the bit takes a couple of CAN
    // clock cycles to assert; the host mock accepts the value immediately.
    uint32_t cccr = read_reg(cfg_.instance_base + kCccrOffset);
    cccr |= kCccrInit;
    write_reg(cfg_.instance_base + kCccrOffset, cccr);

    // Then enable Configuration Change (CCE) so NBTP/DBTP and the
    // Message RAM pointers become writable.
    cccr |= kCccrCce;
    write_reg(cfg_.instance_base + kCccrOffset, cccr);
    return HalStatus::OK;
}

HalStatus FdcanDriver::exit_init_mode() noexcept
{
    // Clear CCE then INIT — the order matters: INIT must be the last
    // bit cleared so the registers latch atomically.
    uint32_t cccr = read_reg(cfg_.instance_base + kCccrOffset);
    cccr &= ~kCccrCce;
    write_reg(cfg_.instance_base + kCccrOffset, cccr);
    cccr &= ~kCccrInit;
    write_reg(cfg_.instance_base + kCccrOffset, cccr);
    return HalStatus::OK;
}

void FdcanDriver::apply_message_ram_partition() noexcept
{
    // SIDFC: FLSSA = byte-aligned start offset of std-ID filter list,
    // LSS = number of 1-word std filters.
    // (kSidfcFlssaShift = 2 → the 14-bit FLSSA field lives in bits
    // [15:2], so shifting word_offset by 2 is the natural placement.)
    const uint32_t sidfc =
        (static_cast<uint32_t>(ram_.std_filter_word_offset)
            << kSidfcFlssaShift) |
        (static_cast<uint32_t>(ram_.std_filter_count) << kSidfcLssShift);
    write_reg(cfg_.instance_base + kSidfcOffset, sidfc);

    // RXF0C: F0SA = start offset, F0S = size, watermark left at 0.
    const uint32_t rxf0c =
        (static_cast<uint32_t>(ram_.rxfifo0_word_offset)
            << kRxf0cF0saShift) |
        (static_cast<uint32_t>(ram_.rxfifo0_count) << kRxf0cF0sShift);
    write_reg(cfg_.instance_base + kRxf0cOffset, rxf0c);

    // RXESC: 0 = 8-byte data for FIFO0/FIFO1/dedicated buffers
    // (classic CAN payload max).
    write_reg(cfg_.instance_base + kRxescOffset, 0u);

    // TXBC: TBSA = start offset, TFQS = FIFO size, NDTB (dedicated
    // buffers) = 0, TFQM bit 30 left at 0 → FIFO mode.
    const uint32_t txbc =
        (static_cast<uint32_t>(ram_.txfifo_word_offset)
            << kTxbcTbsaShift) |
        (static_cast<uint32_t>(ram_.txfifo_count) << kTxbcTfqsShift);
    write_reg(cfg_.instance_base + kTxbcOffset, txbc);

    // TXESC: 0 = 8-byte data.
    write_reg(cfg_.instance_base + kTxescOffset, 0u);
}

void FdcanDriver::apply_global_filter_config() noexcept
{
    // GFC.ANFS/ANFE control non-matching standard/extended frames.
    // ACCEPT_F0 mirrors Linux SocketCAN's default ("no filter = receive
    // all"). REJECT closes both ID formats; leaving ANFE at reset zero
    // would silently continue accepting DroneCAN-style extended frames.
    const uint32_t gfc = cfg_.accept_unmatched_into_fifo0
        ? (kGfcAnfsAcceptF0 | kGfcAnfeAcceptF0)
        : (kGfcAnfsReject | kGfcAnfeReject);
    write_reg(cfg_.instance_base + kGfcOffset, gfc);
}

// ──────────────────────────────────────────────────────────────────────
// ICanBus contract
// ──────────────────────────────────────────────────────────────────────

HalStatus FdcanDriver::init(uint32_t bitrate_bps)
{
    counters_.init_calls++;
    if (bitrate_bps == 0u) {
        counters_.init_failures++;
        return HalStatus::INVALID_PARAM;
    }

    // 1. Compute bit timing first so init() fails fast on a bad clock /
    //    bitrate combination before touching any silicon state.
    BitTimingConfig btc{};
    btc.bitrate_bps        = bitrate_bps;
    btc.clk_hz             = cfg_.kernel_clock_hz;
    btc.sjw_quanta         = 1;
    btc.sample_point_permil = cfg_.sample_point_permil;
    BitTiming timing{};
    if (compute_bit_timing(btc, &timing) != BitTimingError::Ok) {
        counters_.init_failures++;
        return HalStatus::INVALID_PARAM;
    }
    bit_timing_ = timing;

    // 2. Capture Message RAM partition for this instance up-front so
    //    the txfifo_element_addr / rxfifo0_element_addr helpers have
    //    valid offsets the moment init() returns.
    ram_ = default_message_ram_layout(cfg_.instance_index);

    // 3. Enter INIT mode (CCCR.INIT + CCCR.CCE).
    enter_init_mode();

    // 4. Program NBTP + DBTP.  DBTP gets the same value as NBTP for
    //    classic CAN — the silicon requires a valid DBTP even when
    //    CCCR.FDOE is left clear.
    const uint32_t nbtp = nbtp_register_value(timing);
    write_reg(cfg_.instance_base + kNbtpOffset, nbtp);
    write_reg(cfg_.instance_base + kDbtpOffset, nbtp);

    // 5. Message RAM partition + global filter behaviour.
    apply_message_ram_partition();
    apply_global_filter_config();

    // 6. Leave INIT mode → bus enters normal operation.
    exit_init_mode();

    filter_count_ = 0;
    initialised_  = true;
    return HalStatus::OK;
}

HalStatus FdcanDriver::send_frame(const CanFrame& frame)
{
    if (!initialised_) return HalStatus::NOT_INITIALIZED;
    if (frame.dlc > 8u) return HalStatus::INVALID_PARAM;

    // 1. Check TX FIFO availability.
    const uint32_t txfqs = read_reg(cfg_.instance_base + kTxfqsOffset);
    if (txfqs & kTxfqsTfqf) {
        counters_.tx_busy++;
        return HalStatus::BUSY;
    }
    const uint8_t put_index = static_cast<uint8_t>(
        (txfqs & kTxfqsTfqpiMask) >> kTxfqsTfqpiShift);
    if (put_index >= ram_.txfifo_count) {
        // Silicon reported a put index beyond our configured FIFO size
        // — defensive failsafe; should never happen if init() ran.
        counters_.tx_busy++;
        return HalStatus::BUS_ERROR;
    }

    // 2. Build T0/T1 header words via the LOGIC encoder.
    const TxHeaderWords hdr = encode_tx_header(frame.id,
                                               frame.extended,
                                               frame.remote,
                                               frame.dlc);

    const uint32_t elem_addr = txfifo_element_addr(put_index);
    write_reg(elem_addr + 0u, hdr.t0);
    write_reg(elem_addr + 4u, hdr.t1);

    // 3. Data words — 8 bytes max for classic CAN.  Always pack the
    //    full 8 bytes; padding above DLC is harmless because the
    //    receiver honours DLC.
    const uint32_t data0 = pack_le32(frame.data.data(), 4);
    const uint32_t data1 = pack_le32(frame.data.data() + 4, 4);
    write_reg(elem_addr + 8u,  data0);
    write_reg(elem_addr + 12u, data1);

    // 4. Request transmission by setting the corresponding bit in TXBAR.
    write_reg(cfg_.instance_base + kTxbarOffset,
              static_cast<uint32_t>(1u) << put_index);

    counters_.tx_frames++;
    return HalStatus::OK;
}

HalStatus FdcanDriver::recv_frame(CanFrame* out_frame)
{
    if (out_frame == nullptr) return HalStatus::INVALID_PARAM;
    if (!initialised_)        return HalStatus::NOT_INITIALIZED;

    if (test_force_rx_empty_) {
        counters_.rx_empty++;
        return HalStatus::TIMEOUT;
    }

    // 1. Check FIFO0 fill level.
    const uint32_t rxf0s = read_reg(cfg_.instance_base + kRxf0sOffset);
    const uint32_t fill  = rxf0s & kRxf0sF0flMask;
    if (fill == 0u) {
        counters_.rx_empty++;
        return HalStatus::TIMEOUT;
    }
    const uint8_t get_index = static_cast<uint8_t>(
        (rxf0s & kRxf0sF0giMask) >> kRxf0sF0giShift);

    // 2. Read the 4-word element (R0, R1, data0, data1).
    const uint32_t elem_addr = rxfifo0_element_addr(get_index);
    const uint32_t r0    = read_reg(elem_addr + 0u);
    const uint32_t r1    = read_reg(elem_addr + 4u);
    const uint32_t data0 = read_reg(elem_addr + 8u);
    const uint32_t data1 = read_reg(elem_addr + 12u);

    // 3. Decode header + payload into the caller's CanFrame.
    const RxHeaderFields rx = decode_rx_header(r0, r1);
    *out_frame = CanFrame{};
    out_frame->id        = rx.id;
    out_frame->extended  = rx.extended;
    out_frame->remote    = rx.remote;
    const uint8_t dlc_bytes = dlc_to_bytes_classic(rx.dlc);
    out_frame->dlc       = dlc_bytes;
    unpack_le32(data0, out_frame->data.data(),     4);
    unpack_le32(data1, out_frame->data.data() + 4, 4);
    out_frame->timestamp_us = static_cast<jihad::hal::Timestamp>(rx.timestamp);

    // 4. Acknowledge — writing the get_index back to RXF0A pops the
    //    consumed slot from the FIFO and advances the hardware get
    //    pointer.
    write_reg(cfg_.instance_base + kRxf0aOffset,
              static_cast<uint32_t>(get_index));

    counters_.rx_frames++;
    return HalStatus::OK;
}

HalStatus FdcanDriver::set_filter(uint32_t filter, uint32_t mask,
                                  bool extended)
{
    if (!initialised_)        return HalStatus::NOT_INITIALIZED;
    // Phase-1 scope: standard 11-bit IDs only.  Extended-ID filters
    // need to live in the XIDFC region and are deferred to R2.4.X-ext.
    if (extended)             return HalStatus::NOT_SUPPORTED;
    if (filter_count_ >= kMaxStdFilters ||
        filter_count_ >= ram_.std_filter_count) {
        counters_.filter_overflow++;
        return HalStatus::OVERFLOW_ERR;
    }
    if ((filter & ~0x7FFu) != 0u || (mask & ~0x7FFu) != 0u) {
        return HalStatus::INVALID_PARAM;
    }

    // ClassicMask layout: SFID1 = filter, SFID2 = mask, action =
    // StoreInFifo0 so matching frames land in the same place as the
    // non-matching ones (uniform FIFO0).  Higher layers that need
    // routing-by-filter can extend this in R2.4.X-ext.
    const uint32_t s0 = encode_std_filter(
        static_cast<uint16_t>(filter),
        static_cast<uint16_t>(mask),
        StdFilterAction::StoreInFifo0,
        StdFilterType::ClassicMask);

    const uint32_t addr = std_filter_element_addr(filter_count_);
    write_reg(addr, s0);
    counters_.filter_writes++;
    ++filter_count_;
    return HalStatus::OK;
}

}  // namespace jihad::platform::stm32::fdcan
