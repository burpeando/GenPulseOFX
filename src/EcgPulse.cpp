// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "EcgPulse.h"

#include <algorithm>
#include <array>

namespace genpulse {
namespace {

constexpr size_t kWidth = 33;
constexpr size_t kNatronWidth = 39;
constexpr size_t kFusionWidth = 48;
constexpr auto kEntrance = std::chrono::milliseconds(1000);
constexpr auto kHold = std::chrono::milliseconds(1000);

using Rows = std::array<std::string, 3>;
const Rows kFlat{"", "_________________________________", ""};
const Rows kLow{"", "_/\\____  /\\______/\\____  /\\______",
                "       \\/              \\/"};
const Rows kHigh{"    /\\              /\\", "_/\\/  \\  /\\______/\\/  \\  /\\______",
                 "       \\/              \\/"};
const Rows kNatronFlat{"", "__________________________________", ""};
const Rows kNatronLow{"", "_/\\____   /\\______/\\_____   /\\______",
                      "           \\/                      \\/"};
const Rows kNatronHigh{"      /\\                      /\\",
                       "_/\\/   \\    /\\______/\\/   \\    /\\______",
                       "           \\/                       \\/"};
const Rows kFusionFlat{"", "____________________________________", ""};
const Rows kFusionLow{"",
                      " ____/\\____   /\\ _______/\\____   /\\ ____",
                      "                  \\/                          \\/"};
const Rows kFusionHigh{"             /\\                          /\\",
                       " ____/\\/    \\   /\\ _______/\\/    \\   /\\ ____",
                       "                  \\/                          \\/"};
#ifdef _WIN32
constexpr bool kNatronProportionalSpacing = false;
#else
constexpr bool kNatronProportionalSpacing = true;
#endif

std::string slide(const std::string& previous, const Rows& rows, size_t width, size_t visible) {
    std::string result;
    for (size_t i = 0; i < rows.size(); ++i) {
        std::string row = rows[i];
        row.resize(width, ' ');
        if (visible < width)
            result += previous.substr(i * (width + 1) + visible, width - visible);
        result += row.substr(0, visible);
        if (i != rows.size() - 1) result += '\n';
    }
    return result;
}

// Approximate proportional glyph advances; the host controls the actual font.
int fusionAdvance(char c) {
    switch (c) {
    case ' ': return 66;
    case '/': return 94;
    case '\\': return 91;
    default: return 100;
    }
}

int fusionWidth(const std::string& row) {
    int width = 0;
    for (char c : row) width += fusionAdvance(c);
    return width;
}

std::string fusionSlide(const std::string& previous, const Rows& rows, int elapsedMs) {
    if (elapsedMs <= 0) return previous;
    Rows from;
    Rows to = rows;
    size_t start = 0;
    for (size_t i = 0; i < from.size(); ++i) {
        const size_t end = previous.find('\n', start);
        from[i] = previous.substr(start, end == std::string::npos ? end : end - start);
        start = end == std::string::npos ? previous.size() : end + 1;
    }
    int width = 0;
    for (size_t i = 0; i < from.size(); ++i) {
        for (auto* row : {&from[i], &to[i]}) {
            const size_t last = row->find_last_not_of(' ');
            row->resize(last == std::string::npos ? 0 : last + 1);
            if (i == 1) {
                const size_t first = row->find_first_not_of(' ');
                if (first != std::string::npos)
                    std::fill(row->begin(), row->begin() + first, '_');
            }
            width = std::max(width, fusionWidth(*row));
        }
    }
    const int distance = width * elapsedMs / static_cast<int>(kEntrance.count());
    std::string result;
    for (size_t i = 0; i < from.size(); ++i) {
        const char padding = i == 1 ? '_' : ' ';
        for (auto* row : {&from[i], &to[i]}) {
            int rowWidth = fusionWidth(*row);
            while (rowWidth < width) {
                row->push_back(padding);
                rowWidth += fusionAdvance(padding);
            }
        }
        size_t first = 0;
        int removed = 0;
        while (first < from[i].size() &&
               removed + fusionAdvance(from[i][first]) / 2 <= distance) {
            removed += fusionAdvance(from[i][first++]);
        }
        size_t last = 0;
        int added = 0;
        while (last < to[i].size() &&
               added + fusionAdvance(to[i][last]) / 2 <= distance) {
            added += fusionAdvance(to[i][last++]);
        }
        result += from[i].substr(first);
        result += to[i].substr(0, last);
        if (i + 1 < from.size()) result += '\n';
    }
    return result;
}

} // namespace

namespace {
std::string appendHtmlFrame(std::string result, const std::string& frame) {
    for (char c : frame) {
        switch (c) {
        case ' ': result += "&nbsp;"; break;
        case '\n': result += "<br>"; break;
        case '&': result += "&amp;"; break;
        case '<': result += "&lt;"; break;
        case '>': result += "&gt;"; break;
        default: result += c; break;
        }
    }
    return result + "</span>";
}
} // namespace

std::string fixedWidthPulseLabel(const std::string& frame, bool compact) {
    std::string prefix = "<span style=\"font-family:'Consolas'";
    if (compact) prefix += ";font-size:6px";
    return appendHtmlFrame(prefix + "\">", frame);
}

std::string nukePulseLabel(const std::string& frame) {
    return appendHtmlFrame("<span style=\"font-family:Consolas;font-size:6px\">",
                           std::string(32, ' ') + "\n" + frame);
}

PulseEvent completedJobPulse(const std::string& command, const std::string& messageCode, bool nuke) {
    if (nuke && command == "close") return PulseEvent::Disconnected;
    if (messageCode == "core.comfy_stopped") return PulseEvent::Disconnected;
    if (command == "open" || command == "send" || command == "restore" || command == "update")
        return PulseEvent::Connected;
    return PulseEvent::Success;
}

std::optional<SoundCue> completedJobSound(const std::string& messageCode) {
    if (messageCode == "job.pulse_ready" || messageCode == "job.pulse_ready_no_inputs")
        return SoundCue::PulseReady;
    if (messageCode == "core.comfy_stopped") return SoundCue::ComfyStopped;
    return std::nullopt;
}

void EcgPulse::transition(Shape shape, Time now) {
    if (target_ == shape) return;
    previous_ = render(now);
    target_ = shape;
    started_ = now;
    animating_ = true;
}

void EcgPulse::apply(PulseEvent event, Time now) {
    switch (event) {
    case PulseEvent::Opening:
        opening_ = true;
        holding_ = false;
        transition(Shape::Low, now);
        break;
    case PulseEvent::Connected:
        opening_ = false;
        connection_ = Shape::High;
        holding_ = false;
        transition(connection_, now);
        break;
    case PulseEvent::Disconnected:
        opening_ = false;
        connection_ = Shape::Flat;
        holding_ = false;
        transition(connection_, now);
        break;
    case PulseEvent::Cancel:
        opening_ = false;
        holding_ = false;
        transition(connection_, now);
        break;
    case PulseEvent::Success:
    case PulseEvent::Error:
        opening_ = false;
        if (holding_ && target_ == (event == PulseEvent::Success ? Shape::High : Shape::Low))
            break;
        if (target_ != (event == PulseEvent::Success ? Shape::High : Shape::Low)) {
            transition(event == PulseEvent::Success ? Shape::High : Shape::Low, now);
        } else if (!animating_) {
            started_ = now - kEntrance;
        }
        holding_ = true;
        break;
    }
}

std::string EcgPulse::frame(Time now) {
    if (holding_ && now - started_ >= kEntrance + kHold) {
        holding_ = false;
        transition(opening_ ? Shape::Low : connection_, started_ + kEntrance + kHold);
    }
    const std::string result = render(now);
    if (animating_ && now - started_ >= kEntrance) animating_ = false;
    return result;
}

std::string EcgPulse::render(Time now) const {
    const bool natronSpacing = layout_ == EcgLayout::Natron && kNatronProportionalSpacing;
    const bool fusionSpacing = layout_ == EcgLayout::Fusion;
    const size_t width = fusionSpacing ? kFusionWidth : natronSpacing ? kNatronWidth : kWidth;
    const auto elapsed = std::max(Clock::duration::zero(), now - started_);
    size_t visible = width;
    if (animating_ && elapsed < kEntrance) {
        const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(elapsed).count();
        visible = static_cast<size_t>(ms * width / kEntrance.count());
    }
    const Rows& rows = fusionSpacing
        ? (target_ == Shape::Low ? kFusionLow : target_ == Shape::High ? kFusionHigh : kFusionFlat)
        : natronSpacing
        ? (target_ == Shape::Low ? kNatronLow : target_ == Shape::High ? kNatronHigh : kNatronFlat)
        : (target_ == Shape::Low ? kLow : target_ == Shape::High ? kHigh : kFlat);
    if (fusionSpacing && animating_ && elapsed < kEntrance)
        return fusionSlide(previous_, rows,
            static_cast<int>(std::chrono::duration_cast<std::chrono::milliseconds>(elapsed).count()));
    return slide(previous_, rows, width, visible);
}

bool EcgPulse::active() const {
    return animating_ || holding_;
}

std::vector<std::string> EcgPulse::animation(Time now) const {
    EcgPulse preview = *this;
    std::vector<std::string> frames;
    do {
        frames.push_back(preview.frame(now));
        now += std::chrono::milliseconds(50);
    } while (preview.active());
    return frames;
}

} // namespace genpulse
