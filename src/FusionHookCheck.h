// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#pragma once

#include <chrono>
#include <string>

namespace genpulse {

class FusionHookCheck {
public:
    using Clock = std::chrono::steady_clock;
    enum class Change { None, Unresponsive, Responsive };

    void start(const std::string& id, Clock::time_point now) {
        expected_ = "pong:" + id;
        started_ = now;
        unresponsive_ = false;
    }

    Change update(const std::string& response, Clock::time_point now) {
        if (expected_.empty()) return Change::None;
        if (response == expected_) {
            const bool wasUnresponsive = unresponsive_;
            responsive();
            return wasUnresponsive ? Change::Responsive : Change::None;
        }
        if (!unresponsive_ && now - started_ >= std::chrono::seconds(2)) {
            unresponsive_ = true;
            return Change::Unresponsive;
        }
        return Change::None;
    }

    void responsive() {
        expected_.clear();
        unresponsive_ = false;
    }

    bool unresponsive() const { return unresponsive_; }

private:
    std::string expected_;
    Clock::time_point started_{};
    bool unresponsive_ = false;
};

} // namespace genpulse
