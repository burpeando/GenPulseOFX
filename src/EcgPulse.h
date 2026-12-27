// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#pragma once

#include <chrono>
#include <optional>
#include <string>
#include <vector>

namespace genpulse {

enum class PulseEvent { Opening, Connected, Disconnected, Success, Error, Cancel };
enum class SoundCue { PulseReady, ReadInserted, ComfyStopped };
enum class EcgLayout { Standard, Natron, Fusion };

PulseEvent completedJobPulse(const std::string& command, const std::string& messageCode,
                             bool nuke = false);
std::optional<SoundCue> completedJobSound(const std::string& messageCode);
std::string fixedWidthPulseLabel(const std::string& frame, bool compact = false);
std::string nukePulseLabel(const std::string& frame);

class EcgPulse {
public:
    using Clock = std::chrono::steady_clock;
    using Time = Clock::time_point;

    explicit EcgPulse(EcgLayout layout = EcgLayout::Standard) : layout_(layout) {}
    void apply(PulseEvent event, Time now);
    std::string frame(Time now);
    std::vector<std::string> animation(Time now) const;
    bool active() const;

private:
    enum class Shape { Flat, Low, High };

    void transition(Shape shape, Time now);
    std::string render(Time now) const;

    Shape connection_ = Shape::Flat;
    Shape target_ = Shape::Flat;
    EcgLayout layout_;
    std::string previous_;
    bool opening_ = false;
    bool animating_ = false;
    bool holding_ = false;
    Time started_{};
};

} // namespace genpulse
