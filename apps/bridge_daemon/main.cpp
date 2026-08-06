// SPDX-License-Identifier: Apache-2.0
// apps/bridge_daemon/main.cpp — Software-only bridge daemon entry
// point for J-R4.8.2.
//
// CATEGORY: design_only
// (host launcher; the daemon implementation in core_cpp/src/bridge/ is
//  flight_essential — this main() is the host entry point only)
//
// @req SR-BRIDGE-DAEMON-001
// @req SR-BRIDGE-DAEMON-002
// @req SR-BRIDGE-DAEMON-003
// @req SR-BRIDGE-DAEMON-004
//
// What this binary does today:
//   * Builds a `BridgeDaemon` with `MockServoHal` as the backend.
//   * Starts the tick thread at 1 kHz.
//   * In synthetic mode, produces a bounded number of command frames
//     (default 60_000) or runs until SIGINT/SIGTERM when --ticks 0.
//   * In WS mode, runs until SIGINT/SIGTERM unless --ticks was supplied,
//     in which case it bounds daemon ticks (0 still means unlimited).
//   * On exit, prints a summary of stats (cmds_received,
//     mean_tick_us, max_tick_us, etc.) for an operator to eyeball.
//
// Ground-side limitations:
//   * No POSIX shm wiring — there is no producer running in another
//     process. Synthetic mode pushes a deterministic test pattern into
//     cmd_ring(); WS mode accepts real bridge_v1 commands.
//   * No status HTTP endpoint — that's J-R4.8.5; today we just dump
//     a JSON line on stdout.
//
// Usage:
//   bridge_daemon [--ticks N]   (default 60000 = 60 s @ 1 kHz)
//                  [--silent]    (no per-second progress line)
//                  [--ws-relay | --ws-port N]

#include <atomic>
#include <cinttypes>
#include <chrono>
#include <cmath>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>

#include "../common/cli_parse.hpp"
#include "jihad/bridge/bridge_daemon.hpp"
#include "jihad/bridge/mock_servo_hal.hpp"
#include "jihad/bridge/ws_relay.hpp"

namespace bv1 = jihad::protocols::bridge::v1;

namespace {

static_assert(
    std::atomic<bool>::is_always_lock_free,
    "signal-handler stop flag requires a lock-free atomic<bool>");
std::atomic<bool> g_stop {false};

extern "C" void on_signal(int /* sig */) {
    g_stop.store(true, std::memory_order_relaxed);
}

bool stop_requested() noexcept {
    return g_stop.load(std::memory_order_acquire);
}

struct CliOptions {
    uint64_t max_ticks = 60'000;
    bool ticks_explicit = false;
    bool silent = false;
    uint16_t ws_port = 0;
    bool run_ws_relay = false;
};

constexpr uint64_t kTickPeriodUs = 1000;
constexpr uint64_t kMaxTicksWithoutTimestampOverflow =
    std::numeric_limits<uint64_t>::max() / kTickPeriodUs;

CliOptions parse_args(int argc, char** argv)
{
    CliOptions options;
    for (int i = 1; i < argc; ++i) {
        const std::string_view token(argv[i]);
        if (token == "--ticks") {
            if (++i >= argc) {
                throw std::invalid_argument("--ticks requires a value");
            }
            options.max_ticks =
                jihad::apps::cli::parse_unsigned<uint64_t>(
                    argv[i], "--ticks", uint64_t{0},
                    kMaxTicksWithoutTimestampOverflow);
            options.ticks_explicit = true;
        } else if (token == "--silent") {
            options.silent = true;
        } else if (token == "--ws-port") {
            if (++i >= argc) {
                throw std::invalid_argument("--ws-port requires a value");
            }
            options.ws_port =
                jihad::apps::cli::parse_unsigned<uint16_t>(
                    argv[i], "--ws-port", uint16_t{0},
                    std::numeric_limits<uint16_t>::max());
            options.run_ws_relay = true;
        } else if (token == "--ws-relay") {
            options.ws_port = 7400;
            options.run_ws_relay = true;
        } else {
            throw std::invalid_argument(
                "unknown argument '" + std::string(token) + "'");
        }
    }
    return options;
}

void print_usage(FILE* stream)
{
    std::fprintf(
        stream,
        "usage: bridge_daemon [--ticks N] [--silent] "
        "[--ws-relay | --ws-port N]\n"
        "       --ticks 0 means unlimited; --ws-port 0 requests an "
        "ephemeral port\n");
}

struct ProducerStats {
    std::atomic<bool> done {false};
    std::atomic<uint64_t> attempted {0};
    std::atomic<uint64_t> enqueued {0};
    std::atomic<uint64_t> dropped {0};
};

void advance_deadline_without_burst(
    std::chrono::steady_clock::time_point& next,
    std::chrono::microseconds tick_period)
{
    std::this_thread::sleep_until(next);
    next += tick_period;
    const auto now = std::chrono::steady_clock::now();
    if (next <= now) {
        next = now + tick_period;
    }
}

// Test-pattern producer — pushes a sinusoidal fin sweep into cmd_ring at
// 1 kHz so the daemon has something to chew on. Mirrors what the WS
// relay will do once J-R4.8.4 lands.
void producer_thread(jihad::bridge::BridgeDaemon& daemon,
                     std::chrono::microseconds   tick_period,
                     uint64_t                    max_ticks,
                     ProducerStats&              stats)
{
    using clock = std::chrono::steady_clock;
    auto next = clock::now() + tick_period;
    uint64_t i = 0;

    while (!stop_requested() &&
           (max_ticks == 0 || i < max_ticks)) {
        bv1::ServoCommandFrame cmd {};
        cmd.schema_version = bv1::kSchemaVersion;
        cmd.seq            = i;
        cmd.sim_time_us    = i * static_cast<uint64_t>(tick_period.count());
        cmd.wall_time_us   = cmd.sim_time_us;
        cmd.mode           = bv1::ControlMode::Auto;
        cmd.watchdog_ms    = 100;
        // Simple deterministic pattern: each fin gets a phase offset.
        const double t = static_cast<double>(i) * 0.001;
        for (std::size_t f = 0; f < bv1::kFinChannels; ++f) {
            const double phase = static_cast<double>(f) * 1.5707963267948966;  // π/2
            cmd.fin_rad[f] = 0.05 * std::sin(t + phase);
        }
        // Spin briefly if the ring is full — the daemon may be slow on
        // a busy host; do not busy-loop.
        bool enqueued = false;
        for (int retry = 0; retry < 4; ++retry) {
            if (daemon.cmd_ring().try_push(cmd)) {
                enqueued = true;
                break;
            }
            std::this_thread::sleep_for(std::chrono::microseconds(50));
        }
        stats.attempted.fetch_add(1, std::memory_order_relaxed);
        if (enqueued) {
            stats.enqueued.fetch_add(1, std::memory_order_relaxed);
        } else {
            stats.dropped.fetch_add(1, std::memory_order_relaxed);
        }
        ++i;
        advance_deadline_without_burst(next, tick_period);
    }
    stats.done.store(true, std::memory_order_release);
}

int run(const CliOptions& options)
{
    g_stop.store(false, std::memory_order_release);
    if (std::signal(SIGINT, on_signal) == SIG_ERR ||
        std::signal(SIGTERM, on_signal) == SIG_ERR) {
        throw std::runtime_error("failed to install SIGINT/SIGTERM handlers");
    }

    if (options.max_ticks >
        static_cast<uint64_t>(std::numeric_limits<std::size_t>::max())) {
        throw std::invalid_argument("--ticks exceeds this platform's size_t range");
    }

    jihad::bridge::BridgeDaemonConfig cfg;
    cfg.tick_period = std::chrono::microseconds(kTickPeriodUs);
    // Synthetic lifetime is governed by producer_done, then the daemon
    // drains the command ring before shutdown. WS mode can optionally
    // use --ticks as a daemon-side bound.
    cfg.max_ticks_for_test =
        options.run_ws_relay && options.ticks_explicit
            ? static_cast<std::size_t>(options.max_ticks)
            : 0u;

    auto hal = std::make_unique<jihad::bridge::MockServoHal>();
    jihad::bridge::BridgeDaemon daemon(cfg, std::move(hal));
    const std::string hal_platform = daemon.hal()->platform_name();

    // Bind before starting the daemon. A relay startup failure therefore
    // cannot leave an unbounded commandless daemon behind.
    std::unique_ptr<jihad::bridge::WsRelay> ws_relay;
    if (options.run_ws_relay) {
        jihad::bridge::WsRelayConfig rcfg;
        rcfg.listen_address = "127.0.0.1";
        rcfg.listen_port    = options.ws_port;
        ws_relay = std::make_unique<jihad::bridge::WsRelay>(rcfg, daemon);
        ws_relay->start();
        if (!options.silent) {
            std::fprintf(stderr,
                "[bridge_daemon] WS relay listening on 127.0.0.1:%u\n",
                static_cast<unsigned>(ws_relay->bound_port()));
        }
    }

    ProducerStats producer_stats;
    std::thread producer;
    std::atomic<uint64_t> fb_consumed {0};
    std::thread consumer;
    std::string stop_reason = "daemon_stopped";

    try {
        daemon.start();

        if (!options.run_ws_relay) {
            producer = std::thread(
                producer_thread, std::ref(daemon), cfg.tick_period,
                options.max_ticks, std::ref(producer_stats));
            consumer = std::thread([&] {
                bv1::ServoFeedbackFrame fb;
                while (!stop_requested() && daemon.running()) {
                    if (daemon.fb_ring().try_pop(fb)) {
                        fb_consumed.fetch_add(1, std::memory_order_relaxed);
                    } else {
                        std::this_thread::sleep_for(
                            std::chrono::microseconds(100));
                    }
                }
                while (daemon.fb_ring().try_pop(fb)) {
                    fb_consumed.fetch_add(1, std::memory_order_relaxed);
                }
            });
        }

        auto next_progress =
            std::chrono::steady_clock::now() + std::chrono::seconds(1);
        while (daemon.running() && !stop_requested()) {
            if (!options.run_ws_relay &&
                producer_stats.done.load(std::memory_order_acquire)) {
                stop_reason = "producer_complete";
                break;
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
            const auto now = std::chrono::steady_clock::now();
            if (!options.silent && now >= next_progress) {
                const auto s = daemon.stats();
                const uint64_t command_drops =
                    options.run_ws_relay
                        ? ws_relay->stats().frames_in_dropped
                        : producer_stats.dropped.load(std::memory_order_relaxed);
                std::fprintf(
                    stderr,
                    "[bridge_daemon] ticks=%" PRIu64 " cmds=%" PRIu64
                    " cmd_drop=%" PRIu64 " fb=%" PRIu64
                    " fb_drop=%" PRIu64 " last_us=%" PRIu64
                    " mean_us=%" PRIu64 " max_us=%" PRIu64
                    " wd_trips=%" PRIu64 " wd_tripped=%u\n",
                    s.tick_count, s.cmds_received, command_drops,
                    s.fb_published, s.cmds_dropped, s.last_tick_us,
                    s.mean_tick_us, s.max_tick_us, s.watchdog_trips,
                    static_cast<unsigned int>(s.watchdog_tripped));
                next_progress = now + std::chrono::seconds(1);
            }
        }

        if (stop_requested()) {
            stop_reason = "signal";
        } else if (options.run_ws_relay && !daemon.running() &&
                   cfg.max_ticks_for_test != 0) {
            stop_reason = "tick_limit";
        }

        if (producer.joinable()) {
            producer.join();
        }

        // With no producer left, empty_approx() is stable enough for an
        // orderly bounded drain. This prevents normal completion from
        // manufacturing command loss at the end of the run.
        if (!options.run_ws_relay &&
            producer_stats.done.load(std::memory_order_acquire)) {
            const auto drain_deadline =
                std::chrono::steady_clock::now() + std::chrono::seconds(1);
            while (!daemon.cmd_ring().empty_approx() && daemon.running() &&
                   std::chrono::steady_clock::now() < drain_deadline) {
                std::this_thread::sleep_for(std::chrono::microseconds(100));
            }
        }

        if (ws_relay) {
            ws_relay->request_stop();
            ws_relay->join();
        }
        daemon.request_stop();
        daemon.join();
        g_stop.store(true, std::memory_order_release);
        if (consumer.joinable()) {
            consumer.join();
        }
    } catch (...) {
        g_stop.store(true, std::memory_order_release);
        if (producer.joinable()) {
            producer.join();
        }
        if (ws_relay) {
            ws_relay->request_stop();
            ws_relay->join();
        }
        daemon.request_stop();
        daemon.join();
        if (consumer.joinable()) {
            consumer.join();
        }
        throw;
    }

    const auto s = daemon.stats();
    const auto relay_stats =
        ws_relay ? ws_relay->stats() : jihad::bridge::WsRelayStats {};
    const uint64_t command_drops =
        options.run_ws_relay
            ? relay_stats.frames_in_dropped
            : producer_stats.dropped.load(std::memory_order_acquire);

    std::fprintf(
        stdout,
        "{\"cmds_received\":%" PRIu64 ",\"cmds_dropped\":%" PRIu64
        ",\"fb_published\":%" PRIu64 ",\"fb_dropped\":%" PRIu64 ",",
        s.cmds_received, command_drops, s.fb_published, s.cmds_dropped);
    if (options.run_ws_relay) {
        std::fprintf(stdout, "\"fb_consumed\":null,");
    } else {
        std::fprintf(
            stdout, "\"fb_consumed\":%" PRIu64 ",",
            fb_consumed.load(std::memory_order_acquire));
    }
    std::fprintf(
        stdout,
        "\"tick_count\":%" PRIu64 ",\"last_tick_us\":%" PRIu64
        ",\"mean_tick_us\":%" PRIu64 ",\"max_tick_us\":%" PRIu64
        ",\"watchdog_trips\":%" PRIu64 ",\"watchdog_tripped\":%u,",
        s.tick_count, s.last_tick_us, s.mean_tick_us, s.max_tick_us,
        s.watchdog_trips, static_cast<unsigned int>(s.watchdog_tripped));
    if (options.run_ws_relay) {
        std::fprintf(
            stdout,
            "\"synthetic_cmds_attempted\":null,"
            "\"synthetic_cmds_enqueued\":null,");
    } else {
        std::fprintf(
            stdout,
            "\"synthetic_cmds_attempted\":%" PRIu64
            ",\"synthetic_cmds_enqueued\":%" PRIu64 ",",
            producer_stats.attempted.load(std::memory_order_acquire),
            producer_stats.enqueued.load(std::memory_order_acquire));
    }
    std::fprintf(
        stdout,
        "\"hal_platform\":\"%s\",\"stop_reason\":\"%s\"}\n",
        hal_platform.c_str(), stop_reason.c_str());

    return 0;
}

}  // namespace

int main(int argc, char** argv)
{
    try {
        return run(parse_args(argc, argv));
    } catch (const std::invalid_argument& e) {
        std::fprintf(stderr, "bridge_daemon: %s\n", e.what());
        print_usage(stderr);
        return 2;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "bridge_daemon: fatal: %s\n", e.what());
        return 1;
    } catch (...) {
        std::fprintf(stderr, "bridge_daemon: fatal: unknown exception\n");
        return 1;
    }
}
