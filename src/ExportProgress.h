// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
// Small always-on-top progress window shown while the plugin exports frames from
// inside a host callback. The host's own UI cannot repaint during that time, so
// the window runs on its own thread and keeps showing that work is still going.
#pragma once

#include <atomic>
#include <memory>
#include <mutex>
#include <string>
#include <thread>

namespace genpulse {

class ExportProgress {
public:
    // The window only appears if the work lasts longer than a moment.
    explicit ExportProgress(std::string heading);
    ~ExportProgress();

    ExportProgress(const ExportProgress&) = delete;
    ExportProgress& operator=(const ExportProgress&) = delete;

    void update(long done, long total, const std::string& detail);

    struct State {
        std::mutex mu;
        std::string heading;
        std::string detail;
        std::atomic<long> done{0};
        std::atomic<long> total{0};
        std::atomic<bool> stop{false};
    };

private:
    std::shared_ptr<State> state_;
    std::thread thread_;
};

} // namespace genpulse
