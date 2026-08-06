// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/hal_driver_registry.cpp — DAL-A Driver Dispatch implementation.
// @req SR-HAL-DISP-001
// @req SR-HAL-DISP-002
// @req SR-HAL-DISP-003
// @req SR-HAL-DISP-004
// @req SR-HAL-DISP-005

#include "hal_driver_registry.hpp"

#include "jihad/common/no_exceptions.hpp"  // JIHAD_THROW_OR_TRAP (Rule #8 freestanding)

#include <algorithm>
#include <array>
#include <atomic>
#include <cassert>
#include <cstring>
#include <utility>

namespace jihad::hal {

namespace {

// ─────────────────────────────────────────────────────────────────────
// Per-kind storage — sorted vector by (driver_id, platform). O(log N)
// lookup, O(N) insertion. N is small (≤ a few dozen drivers per kind)
// so this is fine. Sorting up-front keeps dispatch deterministic across
// build/launch cycles, a DAL-A reviewer requirement.
// ─────────────────────────────────────────────────────────────────────

template <typename Factory>
struct Entry {
    std::string driver_id;   // owned copy — lifetime equals registry
    PlatformId  platform;
    Factory     factory;

    bool key_less(std::string_view other_id, PlatformId other_plat) const noexcept {
        if (driver_id != other_id) return driver_id < other_id;
        return static_cast<uint8_t>(platform) < static_cast<uint8_t>(other_plat);
    }
    bool key_equal(std::string_view other_id, PlatformId other_plat) const noexcept {
        return driver_id == other_id && platform == other_plat;
    }
};

template <typename Factory>
class KindTable {
public:
    bool insert(std::string_view driver_id, PlatformId platform, Factory f) {
        if (f == nullptr) return false;          // SR-HAL-DISP-004
        Entry<Factory> e{std::string(driver_id), platform, f};
        auto it = std::lower_bound(
            entries_.begin(), entries_.end(), e,
            [](Entry<Factory> const& a, Entry<Factory> const& b) {
                return a.key_less(b.driver_id, b.platform);
            });
        if (it != entries_.end() && it->key_equal(driver_id, platform)) {
            return false;                         // duplicate — caller must abort
        }
        entries_.insert(it, std::move(e));
        return true;
    }

    Factory find(std::string_view driver_id, PlatformId platform) const noexcept {
        auto it = std::lower_bound(
            entries_.begin(), entries_.end(),
            std::make_pair(driver_id, platform),
            [](Entry<Factory> const& a,
               std::pair<std::string_view, PlatformId> const& key) {
                return a.key_less(key.first, key.second);
            });
        if (it != entries_.end() && it->key_equal(driver_id, platform)) {
            return it->factory;
        }
        return nullptr;
    }

    std::size_t size() const noexcept { return entries_.size(); }
    void clear() noexcept { entries_.clear(); }

    std::vector<std::string> driver_ids() const {
        std::vector<std::string> out;
        out.reserve(entries_.size());
        for (auto const& e : entries_) out.push_back(e.driver_id);
        return out;
    }

private:
    std::vector<Entry<Factory>> entries_;
};

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Pimpl
// ─────────────────────────────────────────────────────────────────────

struct HalDriverRegistry::Impl {
    KindTable<ImuFactory>       imu;
    KindTable<GpsFactory>       gps;
    KindTable<BaroFactory>      baro;
    KindTable<MagFactory>       mag;
    KindTable<PitotFactory>     pitot;
    KindTable<SeekerFactory>    seeker;
    KindTable<ServoFactory>     servo;
    KindTable<MotorEscFactory>  motor_esc;
    KindTable<PyroFactory>      pyro;
    KindTable<CommFactory>      telemetry;
    KindTable<CanBusFactory>    can_bus;
    KindTable<SerialFactory>    serial;
    KindTable<SpiFactory>       spi;
    KindTable<GpioFactory>      gpio;
    KindTable<AdcFactory>       adc;
    KindTable<TimerFactory>     timer;
    KindTable<WatchdogFactory>  watchdog;

    // Audit ring buffer.
    std::array<HalDispatchAuditEntry, kAuditCapacity> audit_buf{};
    std::size_t    audit_head   = 0;   // index of next write
    std::size_t    audit_count  = 0;   // entries currently in buffer
    std::atomic<uint64_t> audit_seq{0};

    void push_audit(HalDispatchAuditEntry e) {
        e.monotonic_seq = audit_seq.fetch_add(1, std::memory_order_relaxed);
        audit_buf[audit_head] = std::move(e);
        audit_head = (audit_head + 1) % kAuditCapacity;
        if (audit_count < kAuditCapacity) ++audit_count;
    }

    std::vector<HalDispatchAuditEntry> audit_snapshot() const {
        std::vector<HalDispatchAuditEntry> out;
        out.reserve(audit_count);
        std::size_t start = (audit_count < kAuditCapacity)
                            ? 0
                            : audit_head;
        for (std::size_t i = 0; i < audit_count; ++i) {
            out.push_back(audit_buf[(start + i) % kAuditCapacity]);
        }
        return out;
    }
};

HalDriverRegistry::HalDriverRegistry() noexcept
    : p_(std::make_unique<Impl>()) {}

HalDriverRegistry& HalDriverRegistry::instance() noexcept {
    // Singleton — Meyers, thread-safe under C++11+.
    static HalDriverRegistry inst;
    return inst;
}

// ─────────────────────────────────────────────────────────────────────
// Registration helpers — one per kind. All trivial bridges to KindTable.
// Audit-log a "Registered" entry on success.
// ─────────────────────────────────────────────────────────────────────

#define JIHAD_REGISTER_IMPL(KIND_TAG, MEMBER)                                    \
    auto& tbl = p_->MEMBER;                                                       \
    bool ok = tbl.insert(driver_id, platform, f);                                 \
    if (ok) {                                                                     \
        HalDispatchAuditEntry e;                                                  \
        e.action      = HalDispatchAuditEntry::Kind::Registered;                  \
        e.slot_kind   = SlotKind::KIND_TAG;                                       \
        e.platform    = platform;                                                 \
        e.driver_id   = std::string(driver_id);                                   \
        p_->push_audit(std::move(e));                                             \
    }                                                                             \
    return ok

bool HalDriverRegistry::register_imu      (std::string_view driver_id, PlatformId platform, ImuFactory       f) noexcept { JIHAD_REGISTER_IMPL(Imu,       imu); }
bool HalDriverRegistry::register_gps      (std::string_view driver_id, PlatformId platform, GpsFactory       f) noexcept { JIHAD_REGISTER_IMPL(Gps,       gps); }
bool HalDriverRegistry::register_baro     (std::string_view driver_id, PlatformId platform, BaroFactory      f) noexcept { JIHAD_REGISTER_IMPL(Baro,      baro); }
bool HalDriverRegistry::register_mag      (std::string_view driver_id, PlatformId platform, MagFactory       f) noexcept { JIHAD_REGISTER_IMPL(Mag,       mag); }
bool HalDriverRegistry::register_pitot    (std::string_view driver_id, PlatformId platform, PitotFactory     f) noexcept { JIHAD_REGISTER_IMPL(Pitot,     pitot); }
bool HalDriverRegistry::register_seeker   (std::string_view driver_id, PlatformId platform, SeekerFactory    f) noexcept { JIHAD_REGISTER_IMPL(Seeker,    seeker); }
bool HalDriverRegistry::register_servo    (std::string_view driver_id, PlatformId platform, ServoFactory     f) noexcept { JIHAD_REGISTER_IMPL(Servo,     servo); }
bool HalDriverRegistry::register_motor_esc(std::string_view driver_id, PlatformId platform, MotorEscFactory  f) noexcept { JIHAD_REGISTER_IMPL(MotorEsc,  motor_esc); }
bool HalDriverRegistry::register_pyro     (std::string_view driver_id, PlatformId platform, PyroFactory      f) noexcept { JIHAD_REGISTER_IMPL(Pyro,      pyro); }
bool HalDriverRegistry::register_telemetry(std::string_view driver_id, PlatformId platform, CommFactory      f) noexcept { JIHAD_REGISTER_IMPL(Telemetry, telemetry); }
bool HalDriverRegistry::register_can_bus  (std::string_view driver_id, PlatformId platform, CanBusFactory    f) noexcept { JIHAD_REGISTER_IMPL(CanBus,    can_bus); }
bool HalDriverRegistry::register_serial   (std::string_view driver_id, PlatformId platform, SerialFactory    f) noexcept { JIHAD_REGISTER_IMPL(Serial,    serial); }
bool HalDriverRegistry::register_spi      (std::string_view driver_id, PlatformId platform, SpiFactory       f) noexcept { JIHAD_REGISTER_IMPL(Spi,       spi); }
bool HalDriverRegistry::register_gpio     (std::string_view driver_id, PlatformId platform, GpioFactory      f) noexcept { JIHAD_REGISTER_IMPL(Gpio,      gpio); }
bool HalDriverRegistry::register_adc      (std::string_view driver_id, PlatformId platform, AdcFactory       f) noexcept { JIHAD_REGISTER_IMPL(Adc,       adc); }
bool HalDriverRegistry::register_timer    (std::string_view driver_id, PlatformId platform, TimerFactory     f) noexcept { JIHAD_REGISTER_IMPL(Timer,     timer); }
bool HalDriverRegistry::register_watchdog (std::string_view driver_id, PlatformId platform, WatchdogFactory  f) noexcept { JIHAD_REGISTER_IMPL(Watchdog,  watchdog); }

#undef JIHAD_REGISTER_IMPL

// ─────────────────────────────────────────────────────────────────────
// Create helpers — perform lookup + audit-log + invoke factory.
// ─────────────────────────────────────────────────────────────────────

#define JIHAD_CREATE_IMPL(KIND_TAG, MEMBER, FACTORY_TYPE)                       \
    FACTORY_TYPE f = p_->MEMBER.find(driver_id, platform);                       \
    HalDispatchAuditEntry e;                                                     \
    e.slot_kind   = SlotKind::KIND_TAG;                                          \
    e.platform    = platform;                                                    \
    e.driver_id   = std::string(driver_id);                                      \
    if (f == nullptr) {                                                          \
        e.action = HalDispatchAuditEntry::Kind::Missing;                         \
        p_->push_audit(std::move(e));                                            \
        return nullptr;                                                          \
    }                                                                            \
    e.action = HalDispatchAuditEntry::Kind::Created;                             \
    p_->push_audit(std::move(e));                                                \
    return f()

std::unique_ptr<IIMU>      HalDriverRegistry::create_imu      (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Imu,       imu,       ImuFactory); }
std::unique_ptr<IGPS>      HalDriverRegistry::create_gps      (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Gps,       gps,       GpsFactory); }
std::unique_ptr<IBaro>     HalDriverRegistry::create_baro     (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Baro,      baro,      BaroFactory); }
std::unique_ptr<IMag>      HalDriverRegistry::create_mag      (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Mag,       mag,       MagFactory); }
std::unique_ptr<IPitot>    HalDriverRegistry::create_pitot    (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Pitot,     pitot,     PitotFactory); }
std::unique_ptr<ISeeker>   HalDriverRegistry::create_seeker   (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Seeker,    seeker,    SeekerFactory); }
std::unique_ptr<IServo>    HalDriverRegistry::create_servo    (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Servo,     servo,     ServoFactory); }
std::unique_ptr<IMotorESC> HalDriverRegistry::create_motor_esc(std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(MotorEsc,  motor_esc, MotorEscFactory); }
std::unique_ptr<IPyro>     HalDriverRegistry::create_pyro     (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Pyro,      pyro,      PyroFactory); }
std::unique_ptr<IComm>     HalDriverRegistry::create_telemetry(std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Telemetry, telemetry, CommFactory); }
std::unique_ptr<ICanBus>   HalDriverRegistry::create_can_bus  (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(CanBus,    can_bus,   CanBusFactory); }
std::unique_ptr<ISerial>   HalDriverRegistry::create_serial   (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Serial,    serial,    SerialFactory); }
std::unique_ptr<ISpi>      HalDriverRegistry::create_spi      (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Spi,       spi,       SpiFactory); }
std::unique_ptr<IGpio>     HalDriverRegistry::create_gpio     (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Gpio,      gpio,      GpioFactory); }
std::unique_ptr<IAdc>      HalDriverRegistry::create_adc      (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Adc,       adc,       AdcFactory); }
std::unique_ptr<ITimer>    HalDriverRegistry::create_timer    (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Timer,     timer,     TimerFactory); }
std::unique_ptr<IWatchdog> HalDriverRegistry::create_watchdog (std::string_view driver_id, PlatformId platform) { JIHAD_CREATE_IMPL(Watchdog,  watchdog,  WatchdogFactory); }

#undef JIHAD_CREATE_IMPL

// ─────────────────────────────────────────────────────────────────────
// Membership check (no audit log entry — read-only probe).
// ─────────────────────────────────────────────────────────────────────

bool HalDriverRegistry::has(std::string_view driver_id, SlotKind kind, PlatformId platform) const noexcept {
    switch (kind) {
        case SlotKind::Imu:       return p_->imu.find(driver_id, platform) != nullptr;
        case SlotKind::Gps:       return p_->gps.find(driver_id, platform) != nullptr;
        case SlotKind::Baro:      return p_->baro.find(driver_id, platform) != nullptr;
        case SlotKind::Mag:       return p_->mag.find(driver_id, platform) != nullptr;
        case SlotKind::Pitot:     return p_->pitot.find(driver_id, platform) != nullptr;
        case SlotKind::Seeker:    return p_->seeker.find(driver_id, platform) != nullptr;
        case SlotKind::Servo:     return p_->servo.find(driver_id, platform) != nullptr;
        case SlotKind::MotorEsc:  return p_->motor_esc.find(driver_id, platform) != nullptr;
        case SlotKind::Pyro:      return p_->pyro.find(driver_id, platform) != nullptr;
        case SlotKind::Telemetry: return p_->telemetry.find(driver_id, platform) != nullptr;
        case SlotKind::CanBus:    return p_->can_bus.find(driver_id, platform) != nullptr;
        case SlotKind::Serial:    return p_->serial.find(driver_id, platform) != nullptr;
        case SlotKind::Spi:       return p_->spi.find(driver_id, platform) != nullptr;
        case SlotKind::Gpio:      return p_->gpio.find(driver_id, platform) != nullptr;
        case SlotKind::Adc:       return p_->adc.find(driver_id, platform) != nullptr;
        case SlotKind::Timer:     return p_->timer.find(driver_id, platform) != nullptr;
        case SlotKind::Watchdog:  return p_->watchdog.find(driver_id, platform) != nullptr;
    }
    return false;
}

// ─────────────────────────────────────────────────────────────────────
// Diagnostics
// ─────────────────────────────────────────────────────────────────────

std::size_t HalDriverRegistry::size() const noexcept {
    return p_->imu.size() + p_->gps.size() + p_->baro.size() + p_->mag.size()
         + p_->pitot.size() + p_->seeker.size() + p_->servo.size()
         + p_->motor_esc.size() + p_->pyro.size() + p_->telemetry.size()
         + p_->can_bus.size() + p_->serial.size() + p_->spi.size()
         + p_->gpio.size() + p_->adc.size() + p_->timer.size()
         + p_->watchdog.size();
}

std::size_t HalDriverRegistry::size_for_kind(SlotKind kind) const noexcept {
    switch (kind) {
        case SlotKind::Imu:       return p_->imu.size();
        case SlotKind::Gps:       return p_->gps.size();
        case SlotKind::Baro:      return p_->baro.size();
        case SlotKind::Mag:       return p_->mag.size();
        case SlotKind::Pitot:     return p_->pitot.size();
        case SlotKind::Seeker:    return p_->seeker.size();
        case SlotKind::Servo:     return p_->servo.size();
        case SlotKind::MotorEsc:  return p_->motor_esc.size();
        case SlotKind::Pyro:      return p_->pyro.size();
        case SlotKind::Telemetry: return p_->telemetry.size();
        case SlotKind::CanBus:    return p_->can_bus.size();
        case SlotKind::Serial:    return p_->serial.size();
        case SlotKind::Spi:       return p_->spi.size();
        case SlotKind::Gpio:      return p_->gpio.size();
        case SlotKind::Adc:       return p_->adc.size();
        case SlotKind::Timer:     return p_->timer.size();
        case SlotKind::Watchdog:  return p_->watchdog.size();
    }
    return 0;
}

std::vector<std::string> HalDriverRegistry::driver_ids() const {
    std::vector<std::string> out;
    auto append = [&](std::vector<std::string> v) {
        for (auto& s : v) out.push_back(std::move(s));
    };
    append(p_->imu.driver_ids());       append(p_->gps.driver_ids());
    append(p_->baro.driver_ids());      append(p_->mag.driver_ids());
    append(p_->pitot.driver_ids());     append(p_->seeker.driver_ids());
    append(p_->servo.driver_ids());     append(p_->motor_esc.driver_ids());
    append(p_->pyro.driver_ids());      append(p_->telemetry.driver_ids());
    append(p_->can_bus.driver_ids());   append(p_->serial.driver_ids());
    append(p_->spi.driver_ids());       append(p_->gpio.driver_ids());
    append(p_->adc.driver_ids());       append(p_->timer.driver_ids());
    append(p_->watchdog.driver_ids());
    std::sort(out.begin(), out.end());
    out.erase(std::unique(out.begin(), out.end()), out.end());
    return out;
}

std::vector<std::string> HalDriverRegistry::driver_ids_for_kind(SlotKind kind) const {
    switch (kind) {
        case SlotKind::Imu:       return p_->imu.driver_ids();
        case SlotKind::Gps:       return p_->gps.driver_ids();
        case SlotKind::Baro:      return p_->baro.driver_ids();
        case SlotKind::Mag:       return p_->mag.driver_ids();
        case SlotKind::Pitot:     return p_->pitot.driver_ids();
        case SlotKind::Seeker:    return p_->seeker.driver_ids();
        case SlotKind::Servo:     return p_->servo.driver_ids();
        case SlotKind::MotorEsc:  return p_->motor_esc.driver_ids();
        case SlotKind::Pyro:      return p_->pyro.driver_ids();
        case SlotKind::Telemetry: return p_->telemetry.driver_ids();
        case SlotKind::CanBus:    return p_->can_bus.driver_ids();
        case SlotKind::Serial:    return p_->serial.driver_ids();
        case SlotKind::Spi:       return p_->spi.driver_ids();
        case SlotKind::Gpio:      return p_->gpio.driver_ids();
        case SlotKind::Adc:       return p_->adc.driver_ids();
        case SlotKind::Timer:     return p_->timer.driver_ids();
        case SlotKind::Watchdog:  return p_->watchdog.driver_ids();
    }
    return {};
}

std::vector<HalDispatchAuditEntry> HalDriverRegistry::audit_log() const {
    return p_->audit_snapshot();
}

std::size_t HalDriverRegistry::audit_log_size() const noexcept {
    return p_->audit_count;
}

void HalDriverRegistry::reset_for_tests() noexcept {
    p_->imu.clear();        p_->gps.clear();        p_->baro.clear();
    p_->mag.clear();        p_->pitot.clear();      p_->seeker.clear();
    p_->servo.clear();      p_->motor_esc.clear();  p_->pyro.clear();
    p_->telemetry.clear();  p_->can_bus.clear();    p_->serial.clear();
    p_->spi.clear();        p_->gpio.clear();       p_->adc.clear();
    p_->timer.clear();      p_->watchdog.clear();
    p_->audit_head  = 0;
    p_->audit_count = 0;
    p_->audit_seq.store(0, std::memory_order_relaxed);
}

// ─────────────────────────────────────────────────────────────────────
// slot_id ↔ SlotKind mapping. Sorted-vector lookup keeps O(log N) and
// avoids dependency on std::unordered_map for embedded-friendly builds.
// ─────────────────────────────────────────────────────────────────────

namespace {

struct SlotMapping {
    std::string_view slot_id;
    SlotKind         kind;
};

// Note: must be sorted by `slot_id` for binary search below.
constexpr std::array<SlotMapping, 19> kSlotMappings = {{
    SlotMapping{"adc",             SlotKind::Adc},
    SlotMapping{"baro",            SlotKind::Baro},
    SlotMapping{"can_bus",         SlotKind::CanBus},
    SlotMapping{"gpio",            SlotKind::Gpio},
    SlotMapping{"gps",             SlotKind::Gps},
    SlotMapping{"imu_primary",     SlotKind::Imu},
    SlotMapping{"imu_redundant_0", SlotKind::Imu},
    SlotMapping{"imu_redundant_1", SlotKind::Imu},
    SlotMapping{"mag",             SlotKind::Mag},
    SlotMapping{"motor_esc",       SlotKind::MotorEsc},
    SlotMapping{"pitot",           SlotKind::Pitot},
    SlotMapping{"pyro",            SlotKind::Pyro},
    SlotMapping{"seeker",          SlotKind::Seeker},
    SlotMapping{"serial",          SlotKind::Serial},
    SlotMapping{"servo",           SlotKind::Servo},
    SlotMapping{"spi",             SlotKind::Spi},
    SlotMapping{"telemetry",       SlotKind::Telemetry},
    SlotMapping{"timer",           SlotKind::Timer},
    SlotMapping{"watchdog",        SlotKind::Watchdog},
}};

}  // namespace

bool slot_kind_for(std::string_view slot_id, SlotKind* out) noexcept {
    auto it = std::lower_bound(
        kSlotMappings.begin(), kSlotMappings.end(), slot_id,
        [](SlotMapping const& a, std::string_view b) {
            return a.slot_id < b;
        });
    if (it == kSlotMappings.end() || it->slot_id != slot_id) {
        return false;
    }
    if (out) *out = it->kind;
    return true;
}

std::vector<std::string_view> canonical_slot_ids_for(SlotKind kind) {
    std::vector<std::string_view> out;
    for (auto const& m : kSlotMappings) {
        if (m.kind == kind) out.push_back(m.slot_id);
    }
    return out;
}

// ─────────────────────────────────────────────────────────────────────
// build_hal_from_bsp — DAL-A entry point.
//
// Resolves every entry in `component_slots` + `peripheral_slots` against
// the registry. The caller's `platform` is used as the secondary lookup
// key; this prevents accidentally pulling a Linux IMU driver into an
// STM32 build (different driver_id namespaces).
// ─────────────────────────────────────────────────────────────────────

namespace {

void install_imu_slot(HalBundle& b, std::string_view slot_id,
                      std::unique_ptr<IIMU> p) {
    if (slot_id == "imu_primary") {
        b.imu = std::move(p);
    } else if (slot_id == "imu_redundant_0") {
        b.imu_redundant[0] = std::move(p);
    } else if (slot_id == "imu_redundant_1") {
        b.imu_redundant[1] = std::move(p);
    }
}

void install_one(HalBundle& b,
                 std::string_view slot_id,
                 std::string_view driver_id,
                 PlatformId platform,
                 HalDriverRegistry& reg) {
    SlotKind kind;
    if (!slot_kind_for(slot_id, &kind)) {
        // JIHAD_THROW_OR_TRAP (Rule #8): throws on the host (exceptions
        // enabled), traps on the -fno-exceptions flight build so this TU is
        // freestanding-linkable. J-PIPELINE.E2E.23.4.LINK-DEBT-CLOSE.
        JIHAD_THROW_OR_TRAP(HalDispatchError(
            "Unknown BSP slot id: '" + std::string(slot_id) + "'"));
    }
    if (!reg.has(driver_id, kind, platform)) {
        JIHAD_THROW_OR_TRAP(HalDispatchError(
            "No driver registered for slot='" + std::string(slot_id) +
            "' driver='" + std::string(driver_id) +
            "' platform=" + std::to_string(static_cast<int>(platform))));
    }
    switch (kind) {
        case SlotKind::Imu:
            install_imu_slot(b, slot_id, reg.create_imu(driver_id, platform));
            break;
        case SlotKind::Gps:       b.gps       = reg.create_gps(driver_id, platform);       break;
        case SlotKind::Baro:      b.baro      = reg.create_baro(driver_id, platform);      break;
        case SlotKind::Mag:       b.mag       = reg.create_mag(driver_id, platform);       break;
        case SlotKind::Pitot:     b.pitot     = reg.create_pitot(driver_id, platform);     break;
        case SlotKind::Seeker:    b.seeker    = reg.create_seeker(driver_id, platform);    break;
        case SlotKind::Servo:     b.servo     = reg.create_servo(driver_id, platform);     break;
        case SlotKind::MotorEsc:  b.motor     = reg.create_motor_esc(driver_id, platform); break;
        case SlotKind::Pyro:      b.pyro      = reg.create_pyro(driver_id, platform);      break;
        case SlotKind::Telemetry: b.telemetry = reg.create_telemetry(driver_id, platform); break;
        case SlotKind::CanBus:    b.can_bus   = reg.create_can_bus(driver_id, platform);   break;
        case SlotKind::Serial:    b.serial    = reg.create_serial(driver_id, platform);    break;
        case SlotKind::Spi:       b.spi       = reg.create_spi(driver_id, platform);       break;
        case SlotKind::Gpio:      b.gpio      = reg.create_gpio(driver_id, platform);      break;
        case SlotKind::Adc:       b.adc       = reg.create_adc(driver_id, platform);       break;
        case SlotKind::Timer:     b.timer     = reg.create_timer(driver_id, platform);     break;
        case SlotKind::Watchdog:  b.watchdog  = reg.create_watchdog(driver_id, platform);  break;
    }
}

}  // namespace

HalBundle build_hal_from_bsp(
    PlatformId                          platform,
    const std::vector<BspSlotEntry>&    component_slots,
    const std::vector<BspSlotEntry>&    peripheral_slots) {

    HalBundle b;
    b.platform = platform;
    auto& reg = HalDriverRegistry::instance();

    // Components are mandatory — every flight slot must resolve to a
    // registered driver. Failure throws.
    for (auto const& s : component_slots) {
        install_one(b, s.slot_id, s.driver, platform, reg);
    }

    // Peripherals — only install those that haven't been covered above
    // (component_slots is a subset of peripheral_slots; peripheral_slots
    // additionally contains spi/gpio/timer/etc.).
    for (auto const& s : peripheral_slots) {
        bool already_handled = false;
        for (auto const& c : component_slots) {
            if (c.slot_id == s.slot_id) { already_handled = true; break; }
        }
        if (already_handled) continue;

        SlotKind kind;
        if (!slot_kind_for(s.slot_id, &kind)) {
            // Unknown peripheral slot — skip silently (forward-compat).
            continue;
        }
        // Peripherals: missing registration is non-fatal — board's
        // platform factory typically supplies these natively.
        if (!reg.has(s.driver, kind, platform)) {
            continue;
        }
        install_one(b, s.slot_id, s.driver, platform, reg);
    }

    return b;
}

}  // namespace jihad::hal
