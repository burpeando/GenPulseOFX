// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "StatusMessages.h"
#include "EcgPulse.h"
#include "FusionHookCheck.h"

#ifdef NDEBUG
#undef NDEBUG
#endif
#include <array>
#include <cassert>
#include <chrono>
#include <cstdlib>
#include <regex>

namespace {
void testFusionHookCheck() {
    using namespace std::chrono_literals;
    using genpulse::FusionHookCheck;
    const auto now = FusionHookCheck::Clock::time_point{};
    FusionHookCheck check;
    check.start("first", now);
    assert(check.update("pong:old", now + 1999ms) == FusionHookCheck::Change::None);
    assert(check.update("pong:old", now + 2s) == FusionHookCheck::Change::Unresponsive);
    assert(check.unresponsive());
    assert(check.update("pong:first", now + 3s) == FusionHookCheck::Change::Responsive);
    assert(!check.unresponsive());
    check.start("second", now + 4s);
    assert(check.update("pong:first", now + 5s) == FusionHookCheck::Change::None);
    assert(check.update("pong:second", now + 5s) == FusionHookCheck::Change::None);
    assert(check.update("", now + 10s) == FusionHookCheck::Change::None);
    assert(!check.unresponsive());
}

void testPulse() {
    using namespace std::chrono_literals;
    using genpulse::EcgPulse;
    using genpulse::PulseEvent;
    using genpulse::completedJobPulse;
    assert(genpulse::completedJobSound("job.pulse_ready_no_inputs") == genpulse::SoundCue::PulseReady);
    assert(genpulse::completedJobSound("job.pulse_ready") == genpulse::SoundCue::PulseReady);
    assert(genpulse::completedJobSound("core.comfy_stopped") == genpulse::SoundCue::ComfyStopped);
    assert(!genpulse::completedJobSound("job.check_pulse"));
    assert(completedJobPulse("close", "core.comfy_stopped") == PulseEvent::Disconnected);
    assert(completedJobPulse("close", "core.comfy_stop_unconfirmed") == PulseEvent::Success);
    assert(completedJobPulse("close", "") == PulseEvent::Success);
    assert(completedJobPulse("close", "core.comfy_stopped", true) == PulseEvent::Disconnected);
    assert(completedJobPulse("close", "core.comfy_stop_unconfirmed", true) == PulseEvent::Disconnected);
    assert(completedJobPulse("close", "", true) == PulseEvent::Disconnected);
    assert(completedJobPulse("save_result", "job.saved_image", true) == PulseEvent::Success);
    assert(completedJobPulse("open", "job.pulse_ready") == PulseEvent::Connected);
    assert(completedJobPulse("update", "job.inputs_updated") == PulseEvent::Connected);
    assert(completedJobPulse("save_result", "job.saved_image") == PulseEvent::Success);
    const auto t = EcgPulse::Time{};
    const std::string blank(33, ' ');
    const std::string lowRow = "_/\\____  /\\______/\\____  /\\______";
    const std::string highRow = "_/\\/  \\  /\\______/\\/  \\  /\\______";
    const std::string bottom = "       \\/              \\/" + std::string(8, ' ');
    const std::string top = "    /\\              /\\" + std::string(11, ' ');
    const std::string flat = blank + "\n" + std::string(33, '_') + "\n" + blank;
    const std::string low = blank + "\n" + lowRow + "\n" + bottom;
    const std::string high = top + "\n" + highRow + "\n" + bottom;
    EcgPulse fusion(genpulse::EcgLayout::Fusion);
    const std::string fusionBlank(48, ' ');
    const std::string fusionFlat = fusionBlank + "\n" +
        std::string(36, '_') + std::string(12, ' ') + "\n" + fusionBlank;
    const std::string fusionLow = fusionBlank + "\n" +
        " ____/\\____   /\\ _______/\\____   /\\ ____" + std::string(8, ' ') + "\n" +
        "                  \\/                          \\/";
    const std::string fusionHigh =
        std::string("             /\\                          /\\") + std::string(5, ' ') + "\n" +
        " ____/\\/    \\   /\\ _______/\\/    \\   /\\ ____" + std::string(4, ' ') + "\n" +
        "                  \\/                          \\/";
    assert(fusion.frame(t) == fusionFlat);
    fusion.apply(PulseEvent::Opening, t);
    const auto fusionFrames = fusion.animation(t);
    assert(fusionFrames.size() > 1);
    assert(fusionFrames.front() == fusionFlat);
    assert(fusionFrames.back() == fusionLow);
    const std::regex baselineGap("_{2,} +_{2,}");
    const auto verifyNoGap = [&](const std::vector<std::string>& frames) {
        for (const auto& frame : frames) {
            const auto first = frame.find('\n');
            const auto second = frame.find('\n', first + 1);
            assert(!std::regex_search(frame.substr(first + 1, second - first - 1), baselineGap));
        }
    };
    verifyNoGap(fusionFrames);
    assert(fusion.frame(t + 1s) == fusionLow);
    fusion.apply(completedJobPulse("open", "job.pulse_ready"), t + 2s);
    verifyNoGap(fusion.animation(t + 2s));
    assert(fusion.frame(t + 3s) == fusionHigh);
    fusion.apply(PulseEvent::Error, t + 4s);
    verifyNoGap(fusion.animation(t + 4s));
    assert(fusion.frame(t + 5s) == fusionLow);
    assert(fusion.frame(t + 7s) == fusionHigh);
    fusion.apply(PulseEvent::Disconnected, t + 8s);
    verifyNoGap(fusion.animation(t + 8s));
    const auto markerPositions = [](const std::string& frame) {
        std::array<int, 3> positions{};
        size_t start = 0;
        for (size_t i = 0; i < positions.size(); ++i) {
            const size_t marker = frame.find(i == 2 ? '\\' : '/', start);
            assert(marker != std::string::npos);
            for (size_t j = start; j < marker; ++j) {
                positions[i] += frame[j] == ' ' ? 66 :
                    frame[j] == '/' ? 94 : frame[j] == '\\' ? 91 : 100;
            }
            start = frame.find('\n', start);
            if (i + 1 < positions.size()) {
                assert(start != std::string::npos);
                ++start;
            }
        }
        return positions;
    };
    const auto before = markerPositions(fusion.frame(t + 8s));
    const auto during = markerPositions(fusion.frame(t + 8100ms));
    for (size_t i = 0; i < before.size(); ++i) {
        const int movement = before[i] - during[i];
        assert(movement > 0);
        assert(std::abs(movement - (before[0] - during[0])) <= 100);
    }
    assert(fusion.frame(t + 9s) == fusionFlat);
    fusion.apply(PulseEvent::Opening, t + 10s);
    const auto fusionInterrupted = fusion.frame(t + 10500ms);
    fusion.apply(PulseEvent::Connected, t + 10500ms);
    assert(fusion.frame(t + 10500ms) == fusionInterrupted);
    assert(fusion.frame(t + 11500ms) == fusionHigh);
    EcgPulse rapid(genpulse::EcgLayout::Fusion);
    for (int i = 0; i < 150; ++i) {
        const auto now = t + std::chrono::milliseconds(i * 75);
        const auto beforeChange = rapid.frame(now);
        rapid.apply(i % 2 == 0 ? PulseEvent::Opening : PulseEvent::Connected, now);
        assert(rapid.frame(now) == beforeChange);
        assert(rapid.frame(now + 75ms).size() <= 240);
    }
    const std::string nukePrefix = "<span style=\"font-family:Consolas;font-size:6px\">";
    const std::string padding = [] {
        std::string text;
        for (int i = 0; i < 32; ++i) text += "&nbsp;";
        return text + "<br>";
    }();
    const auto spaces = [](int count) {
        std::string text;
        while (count-- > 0) text += "&nbsp;";
        return text;
    };
    assert(genpulse::nukePulseLabel(flat) ==
           nukePrefix + padding + spaces(33) + "<br>" +
           std::string(33, '_') + "<br>" + spaces(33) + "</span>");
    assert(genpulse::nukePulseLabel(high) ==
           nukePrefix + padding + spaces(4) + "/\\" + spaces(14) + "/\\" + spaces(11) +
           "<br>_/\\/" + spaces(2) + "\\" + spaces(2) + "/\\______/\\/" +
           spaces(2) + "\\" + spaces(2) + "/\\______<br>" +
           spaces(7) + "\\/" + spaces(14) + "\\/" + spaces(8) + "</span>");
    EcgPulse closed;
    closed.apply(completedJobPulse("close", "", true), t);
    for (auto elapsed = 0ms; elapsed <= 3s; elapsed += 250ms)
        assert(closed.frame(t + elapsed) == flat);
    closed.apply(PulseEvent::Connected, t + 4s);
    assert(closed.frame(t + 5s) == high);
    closed.apply(completedJobPulse("close", "", true), t + 5s);
    assert(closed.frame(t + 6s) == flat);
    assert(closed.frame(t + 8s) == flat);
    EcgPulse pulse;
    assert(pulse.frame(t) == flat);
    assert(!pulse.active());
    pulse.apply(PulseEvent::Opening, t);
    for (int count = 0; count <= 9; ++count) {
        const auto now = t + std::chrono::milliseconds((count * 1000 + 32) / 33);
        const std::string expectedRow = std::string(33 - count, '_') + lowRow.substr(0, count);
        assert(pulse.frame(now).substr(34, 33) == expectedRow);
    }
    assert(pulse.frame(t + 250ms) ==
           blank + "\n" + std::string(25, '_') + lowRow.substr(0, 8) + "\n" +
           std::string(25, ' ') + bottom.substr(0, 8));
    assert(pulse.frame(t + 500ms) ==
           blank + "\n" + std::string(17, '_') + lowRow.substr(0, 16) + "\n" +
           std::string(17, ' ') + bottom.substr(0, 16));
    assert(pulse.frame(t + 750ms) ==
           blank + "\n" + std::string(9, '_') + lowRow.substr(0, 24) + "\n" +
           std::string(9, ' ') + bottom.substr(0, 24));
    assert(pulse.frame(t + 1s) == low);
    assert(!pulse.active());
    pulse.apply(PulseEvent::Connected, t + 2s);
    assert(pulse.frame(t + 2500ms) ==
           blank.substr(16) + top.substr(0, 16) + "\n" +
           lowRow.substr(16) + highRow.substr(0, 16) + "\n" +
           bottom.substr(16) + bottom.substr(0, 16));
    assert(pulse.frame(t + 3s) == high);
    pulse.apply(PulseEvent::Error, t + 4s);
    assert(pulse.frame(t + 5s) == low);
    pulse.apply(PulseEvent::Error, t + 5500ms);
    assert(pulse.frame(t + 5999ms) == low);
    assert(pulse.active());
    assert(pulse.frame(t + 6s) != high);
    assert(pulse.frame(t + 7s) == high);
    assert(!pulse.active());
    pulse.apply(PulseEvent::Success, t + 8s);
    assert(pulse.frame(t + 9s) == high);
    assert(pulse.frame(t + 10s) == high);
    assert(!pulse.active());
    pulse.apply(PulseEvent::Error, t + 11s);
    const auto interrupted = pulse.frame(t + 11500ms);
    pulse.apply(PulseEvent::Disconnected, t + 11500ms);
    assert(pulse.frame(t + 11500ms) == interrupted);
    assert(pulse.frame(t + 12500ms) == flat);
    assert(!pulse.active());
    pulse.apply(PulseEvent::Opening, t + 13s);
    pulse.apply(PulseEvent::Cancel, t + 13500ms);
    assert(pulse.frame(t + 14500ms) == flat);
    pulse.apply(PulseEvent::Success, t + 15s);
    assert(pulse.frame(t + 16s) == high);
    assert(pulse.frame(t + 17s) != flat);
    assert(pulse.frame(t + 18s) == flat);

    EcgPulse planned;
    assert(planned.animation(t) == std::vector<std::string>{flat});
    planned.apply(PulseEvent::Error, t);
    const auto frames = planned.animation(t);
    assert(frames.size() == 61);
    assert(frames.front() == flat);
    assert(frames[20] == low);
    assert(frames[40] == low);
    assert(frames.back() == flat);
    assert(planned.frame(t) == flat);
    planned.apply(PulseEvent::Connected, t + 500ms);
    const auto replacement = planned.animation(t + 500ms);
    assert(replacement.size() == 21);
    assert(replacement.front() == frames[10]);
    assert(replacement.back() == high);
    EcgPulse delayed;
    delayed.apply(PulseEvent::Error, t);
    assert(delayed.frame(t + 10s) == flat);
    delayed.apply(PulseEvent::Connected, t + 10s);
    assert(delayed.animation(t + 10s).front() == flat);
}

void testNatronPulse() {
    using namespace std::chrono_literals;
    using genpulse::EcgPulse;
    using genpulse::PulseEvent;
    const auto t = EcgPulse::Time{};
#ifdef _WIN32
    const size_t width = 33;
    const size_t half = 16;
    const std::string blank(width, ' ');
    const std::string flatRow(33, '_');
    const std::string lowRow = "_/\\____  /\\______/\\____  /\\______";
    const std::string lowBottom = "       \\/              \\/" + std::string(8, ' ');
    const std::string highTop = "    /\\              /\\" + std::string(11, ' ');
    const std::string highRow = "_/\\/  \\  /\\______/\\/  \\  /\\______";
    const std::string highBottom = lowBottom;
#else
    const size_t width = 39;
    const size_t half = 19;
    const std::string blank(39, ' ');
    const std::string flatRow = std::string(34, '_') + std::string(5, ' ');
    const std::string lowRow = "_/\\____   /\\______/\\_____   /\\______" + std::string(3, ' ');
    const std::string lowBottom = "           \\/                      \\/" + std::string(2, ' ');
    const std::string highTop = "      /\\                      /\\" + std::string(7, ' ');
    const std::string highRow = "_/\\/   \\    /\\______/\\/   \\    /\\______";
    const std::string highBottom = "           \\/                       \\/" + std::string(1, ' ');
#endif
    const std::string flat = blank + "\n" + flatRow + "\n" + blank;
    const std::string low = blank + "\n" + lowRow + "\n" + lowBottom;
    const std::string high = highTop + "\n" + highRow + "\n" + highBottom;
    EcgPulse pulse(genpulse::EcgLayout::Natron);
    assert(pulse.frame(t) == flat);
    pulse.apply(PulseEvent::Opening, t);
    assert(pulse.frame(t + 500ms) ==
           blank + "\n" + flatRow.substr(half) + lowRow.substr(0, half) + "\n" +
           blank.substr(half) + lowBottom.substr(0, half));
    assert(pulse.frame(t + 1s) == low);
    pulse.apply(PulseEvent::Connected, t + 2s);
    assert(pulse.frame(t + 2500ms) ==
           blank.substr(half) + highTop.substr(0, half) + "\n" +
           lowRow.substr(half) + highRow.substr(0, half) + "\n" +
           lowBottom.substr(half) + highBottom.substr(0, half));
    assert(pulse.frame(t + 3s) == high);
    pulse.apply(PulseEvent::Error, t + 4s);
    assert(pulse.frame(t + 5s) == low);
    pulse.apply(PulseEvent::Disconnected, t + 5500ms);
    assert(pulse.frame(t + 6500ms) == flat);
    assert(genpulse::fixedWidthPulseLabel(" /\\\n_&<>") ==
           "<span style=\"font-family:'Consolas'\">&nbsp;/\\<br>_&amp;&lt;&gt;</span>");
    assert(genpulse::fixedWidthPulseLabel(" /\\\n_&<>", true) ==
           "<span style=\"font-family:'Consolas';font-size:6px\">&nbsp;/\\<br>_&amp;&lt;&gt;</span>");
#ifdef _WIN32
    EcgPulse adjacent(genpulse::EcgLayout::Natron);
    const auto verifySlide = [&](EcgPulse::Time start, const std::string& from, const std::string& to) {
        for (size_t count = 1; count < width; ++count) {
            const auto ms = std::chrono::milliseconds((count * 1000 + width - 1) / width);
            const auto row = adjacent.frame(start + ms).substr(width + 1, width);
            assert(row == from.substr(count) + to.substr(0, count));
            assert(row[width - count - 1] == '_' && row[width - count] == '_');
        }
    };
    adjacent.apply(PulseEvent::Opening, t);
    verifySlide(t, flatRow, lowRow);
    assert(adjacent.frame(t + 1s) == low);
    adjacent.apply(PulseEvent::Connected, t + 2s);
    verifySlide(t + 2s, lowRow, highRow);
    assert(adjacent.frame(t + 3s) == high);
    adjacent.apply(PulseEvent::Error, t + 4s);
    verifySlide(t + 4s, highRow, lowRow);
    assert(adjacent.frame(t + 5s) == low);
    adjacent.apply(PulseEvent::Disconnected, t + 5500ms);
    verifySlide(t + 5500ms, lowRow, flatRow);
    assert(adjacent.frame(t + 6500ms) == flat);
#endif
}
} // namespace

int main() {
    testFusionHookCheck();
    testPulse();
    testNatronPulse();
    using genpulse::localizedStatus;
    using namespace genpulse::status_text;
    assert(localizedStatus(checkingBridge.key, false) == checkingBridge.english);
    assert(localizedStatus(checkingBridge.key, true) == checkingBridge.spanish);
    assert(localizedStatus(std::string(healthUnavailable.key) + "timeout", true) ==
           std::string(healthUnavailable.spanish) + "timeout");
    assert(localizedStatus(std::string(fullResFrame.key) + "2/5...", true) ==
           std::string(fullResFrame.spanish) + "2/5...");
    assert(localizedStatus(std::string(errorPrefix.key) + daemonUnavailable.key, false) ==
           std::string(errorPrefix.english) + daemonUnavailable.english);
    assert(localizedStatus(std::string(savedSessionError.key) + daemonReplyTimeout.key, true) ==
           std::string(savedSessionError.spanish) + daemonReplyTimeout.spanish);
    assert(localizedStatus(std::string(errorPrefix.key) + jobFailedDetail.key, true) ==
           std::string(errorPrefix.spanish) + jobFailedDetail.spanish);
    const std::string path = "C:\\frame to genpulse.status.daemonBusy:\\test.exr";
    const std::string frame = std::string(errorPrefix.key) + writeFrameFailed.key +
        "Source1" + writeFrameDestination.key + path;
    assert(localizedStatus(frame, false) ==
           std::string(errorPrefix.english) + writeFrameFailed.english + "Source1" +
               writeFrameDestination.english + path);
    assert(localizedStatus(frame, true) ==
           std::string(errorPrefix.spanish) + writeFrameFailed.spanish + "Source1" +
               writeFrameDestination.spanish + path);
    const std::string input = std::string(writeInputFailed.key) + "Source2" +
        writeInputDestination.key + path;
    assert(localizedStatus(input, true) == std::string(writeInputFailed.spanish) +
           "Source2" + writeInputDestination.spanish + path);
    assert(localizedStatus(std::string(exportInputFailed.key) + "Source1", true) ==
           std::string(exportInputFailed.spanish) + "Source1");
    assert(localizedStatus(std::string(readPixelsFailed.key) + "Source1", true) ==
           std::string(readPixelsFailed.spanish) + "Source1");
    assert(localizedStatus(std::string(natronRenderError.key) + unknownHookError.key, true) ==
           std::string(natronRenderError.spanish) + unknownHookError.spanish);
    assert(localizedStatus(std::string(errorPrefix.key) + "Could not read Source1 pixels", true) ==
           "Error: Could not read Source1 pixels");
    assert(localizedStatus("Checking the bridge...", true) == "Checking the bridge...");
    assert(localizedStatus("External error: frame to unknown hook error", true) ==
           "External error: frame to unknown hook error");
    assert(genpulse::statusKindFromCode(std::string(fullResFrame.key) + "2/5...") ==
           genpulse::StatusKind::FullResolutionExport);
    assert(genpulse::statusKindFromCode("Saved completed image result to C:\\output") ==
           genpulse::StatusKind::Other);
}
