// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/bus/message_bus.hpp — Lightweight pub/sub for cold-path traffic.
// @req SR-HAL-005
//
// This is *not* a real-time messaging system. It is a host-side helper for
// telemetry, logging, and UI-side dispatch.  The sensor hot path (IMU →
// EKF → control → servo) uses direct function calls (see
// `sensor_pipeline.hpp`), not this bus.

#pragma once

#include <functional>
#include <mutex>
#include <typeindex>
#include <unordered_map>
#include <vector>

namespace jihad::bus {

class MessageBus {
public:
    using SubscriberId = uint32_t;

    template <typename Msg>
    SubscriberId subscribe(std::function<void(const Msg&)> handler)
    {
        std::lock_guard<std::mutex> lk(mtx_);
        SubscriberId id = ++next_id_;
        auto& list = handlers_[std::type_index(typeid(Msg))];
        list.push_back(Entry{id, [h = std::move(handler)](const void* p) {
            h(*static_cast<const Msg*>(p));
        }});
        return id;
    }

    template <typename Msg>
    void unsubscribe(SubscriberId id)
    {
        std::lock_guard<std::mutex> lk(mtx_);
        auto it = handlers_.find(std::type_index(typeid(Msg)));
        if (it == handlers_.end()) return;
        auto& list = it->second;
        list.erase(std::remove_if(list.begin(), list.end(),
                                  [id](const Entry& e) { return e.id == id; }),
                   list.end());
    }

    template <typename Msg>
    void publish(const Msg& m)
    {
        std::vector<std::function<void(const void*)>> snapshot;
        {
            std::lock_guard<std::mutex> lk(mtx_);
            auto it = handlers_.find(std::type_index(typeid(Msg)));
            if (it == handlers_.end()) return;
            snapshot.reserve(it->second.size());
            for (const auto& e : it->second) snapshot.push_back(e.fn);
        }
        for (auto& fn : snapshot) fn(&m);
    }

    void clear()
    {
        std::lock_guard<std::mutex> lk(mtx_);
        handlers_.clear();
    }

private:
    struct Entry {
        SubscriberId id;
        std::function<void(const void*)> fn;
    };

    std::mutex mtx_;
    SubscriberId next_id_ {0};
    std::unordered_map<std::type_index, std::vector<Entry>> handlers_;
};

}  // namespace jihad::bus
