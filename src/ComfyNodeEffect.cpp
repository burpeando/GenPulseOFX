// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "ComfyNodeEffect.h"

#include "CacheKey.h"
#include "ConfigFile.h"
#include "ExrFile.h"
#include "ExportProgress.h"
#include "DaemonClient.h"
#include "DaemonLauncher.h"
#include "FrameFile.h"
#include "Json.h"
#include "ExportPath.h"
#include "InstanceSession.h"
#include "NatronInsert.h"
#include "SequenceFrame.h"
#include "SettingsDialog.h"
#include "StatusMessages.h"
#include "UpdateCheck.h"
#include "WindowIcon.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <exception>
#include <filesystem>
#include <future>
#include <limits>
#include <unordered_map>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <shellapi.h>
#include <mmsystem.h>
#endif

namespace genpulse {

namespace {

std::mutex gSessionOwnersMutex;
std::unordered_map<std::string, const ComfyNodeEffect*> gSessionOwners;
std::mutex gReleaseMutex;
std::vector<std::shared_future<void>> gPendingReleases;

const unsigned char* inputLabelGlyph(char c) {
    static const unsigned char glyphs[][7] = {
        {14,17,19,21,25,17,14}, {4,12,4,4,4,4,14}, {14,17,1,2,4,8,31},
        {30,1,1,14,1,1,30}, {2,6,10,18,31,2,2}, {31,16,16,30,1,1,30},
        {14,16,16,30,17,17,14}, {31,1,2,4,8,8,8}, {14,17,17,14,17,17,14},
        {14,17,17,15,1,1,14}, {15,16,16,14,1,1,30}, {0,0,14,17,17,17,14},
        {0,0,17,17,17,19,13}, {0,0,22,25,16,16,16}, {0,0,15,16,16,16,15},
        {0,0,14,17,31,16,14}
    };
    if (c >= '0' && c <= '9') return glyphs[c - '0'];
    switch (c) {
    case 'S': return glyphs[10];
    case 'o': return glyphs[11];
    case 'u': return glyphs[12];
    case 'r': return glyphs[13];
    case 'c': return glyphs[14];
    case 'e': return glyphs[15];
    default: return nullptr;
    }
}

void paintInputLabel(OFX::Image& dst, const OfxRectI& window, const std::string& text,
                     double left, double bottom, double width, double height) {
    if (text.empty() || width < 8 || height < 9) return;
    const int scale = std::max(1, std::min(4, static_cast<int>(
        std::min(height / 20.0, width / (text.size() * 6.0 + 4.0)))));
    const int x0 = static_cast<int>(std::ceil(left)) + scale;
    const int y0 = static_cast<int>(std::ceil(bottom)) + scale;
    const int xEnd = std::min(static_cast<int>(std::floor(left + width)),
                              x0 + static_cast<int>(text.size()) * 6 * scale + scale);
    const int yEnd = std::min(static_cast<int>(std::floor(bottom + height)), y0 + 9 * scale);
    for (int y = std::max(window.y1, y0); y < std::min(window.y2, yEnd); ++y) {
        for (int x = std::max(window.x1, x0); x < std::min(window.x2, xEnd); ++x) {
            float* pixel = static_cast<float*>(dst.getPixelAddress(x, y));
            if (!pixel) continue;
            const int gx = (x - x0 - scale) / scale;
            const int gy = (y - y0 - scale) / scale;
            bool ink = false;
            if (x >= x0 + scale && y >= y0 + scale && gy < 7 && gx >= 0) {
                const size_t index = static_cast<size_t>(gx / 6);
                const int column = gx % 6;
                if (index < text.size() && column < 5) {
                    if (const unsigned char* glyph = inputLabelGlyph(text[index]))
                        ink = (glyph[6 - gy] & (1 << (4 - column))) != 0;
                }
            }
            pixel[0] = pixel[1] = pixel[2] = ink ? 1.0f : 0.0f;
            pixel[3] = 1.0f;
        }
    }
}

#ifdef _WIN32
constexpr wchar_t kStatusWindowClass[] = L"GenPulseStatusWatch";

LRESULT CALLBACK statusWndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_TIMER) {
        auto* effect = reinterpret_cast<ComfyNodeEffect*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
        if (effect && wp == 1) effect->flushStatus();
        if (effect && wp == 2) effect->flushPulse();
        return 0;
    }
    (void)wp;
    (void)lp;
    return DefWindowProcW(hwnd, msg, wp, lp);
}

HMODULE pluginModule() {
    HMODULE module = nullptr;
    GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                       reinterpret_cast<LPCWSTR>(&statusWndProc), &module);
    return module;
}
#endif

void playSound(SoundCue cue) {
#ifdef _WIN32
    const wchar_t* filename = nullptr;
    switch (cue) {
    case SoundCue::PulseReady: filename = L"pulse_ready.wav"; break;
    case SoundCue::ReadInserted: filename = L"read_inserted.wav"; break;
    case SoundCue::ComfyStopped: filename = L"comfy_stopped.wav"; break;
    }

    std::wstring modulePath(32768, L'\0');
    const DWORD length = GetModuleFileNameW(pluginModule(), modulePath.data(),
                                             static_cast<DWORD>(modulePath.size()));
    if (length == 0 || length >= modulePath.size()) {
        OutputDebugStringW(L"GenPulse could not locate its module to play a sound.\n");
        return;
    }
    modulePath.resize(length);
    const std::filesystem::path soundPath =
        std::filesystem::path(modulePath).parent_path().parent_path() /
        L"Resources" / L"sounds" / filename;
    std::error_code error;
    if (!std::filesystem::is_regular_file(soundPath, error)) {
        OutputDebugStringW((L"GenPulse sound file is unavailable: " + soundPath.wstring() + L"\n").c_str());
        return;
    }
    if (!PlaySoundW(soundPath.c_str(), nullptr, SND_FILENAME | SND_ASYNC | SND_NODEFAULT))
        OutputDebugStringW((L"GenPulse could not play sound: " + soundPath.wstring() + L"\n").c_str());
#else
    (void)cue;
#endif
}

void warmComfy(std::string sessionId) {
    std::thread([sessionId = std::move(sessionId)] {
        std::string error;
        bool running = false;
        if (!daemonIsRunning(running, error)) return;
        if (!running && !startDaemon(error)) return;
        const std::string sid = sessionId.empty() ? kDefaultSessionId : sessionId;
        const std::string json = "{\"v\":" + std::to_string(kProtocolVersion) +
            ",\"cmd\":\"warm\",\"session_id\":" + jsonEscape(sid) + "}";
        std::string reply;
        DaemonClient::instance().request(json, reply, error, kDaemonJobStartTimeoutMs);
    }).detach();
}

const char* commandName(ComfyNodeEffect::Pending which) {
    switch (which) {
        case ComfyNodeEffect::Pending::Open:   return "open";
        case ComfyNodeEffect::Pending::Update: return "update";
        case ComfyNodeEffect::Pending::Restore: return "restore";
        case ComfyNodeEffect::Pending::Send:   return "send";
        case ComfyNodeEffect::Pending::None:   return "send";
    }
    return "send";
}

void publish(const std::shared_ptr<StatusSlot>& slot, int generation,
             std::string text, bool refresh, bool buttons,
             std::optional<PulseEvent> pulse = std::nullopt) {
    if (!slot || slot->generation.load() != generation) return;
    if (text.size() > 800) text.resize(800);
    std::lock_guard<std::mutex> lock(slot->mu);
    slot->text = std::move(text);
    slot->kind = StatusKind::Other;
    if (refresh) slot->refresh = true;
    if (buttons) slot->buttons = true;
    if (pulse) slot->pulseEvents.push_back(*pulse);
}

void publishRead(const std::shared_ptr<StatusSlot>& slot, int generation, std::string plate) {
    if (!slot || slot->generation.load() != generation) return;
    std::lock_guard<std::mutex> lock(slot->mu);
    slot->platePath = std::move(plate);
    slot->insertRead = true;
}

void publishRefresh(const std::shared_ptr<StatusSlot>& slot, int generation) {
    if (!slot || slot->generation.load() != generation) return;
    std::lock_guard<std::mutex> lock(slot->mu);
    slot->refresh = true;
}

void publishSaveDone(const std::shared_ptr<StatusSlot>& slot, int generation,
                     std::string text, std::string savedDir, std::string plate,
                     std::string readColorSpace) {
    if (!slot || slot->generation.load() != generation) return;
    if (text.size() > 800) text.resize(800);
    std::lock_guard<std::mutex> lock(slot->mu);
    slot->text = std::move(text);
    slot->kind = StatusKind::SavedResult;
    slot->savedDir = std::move(savedDir);
    slot->platePath = std::move(plate);
    slot->readColorSpace = std::move(readColorSpace);
    slot->applySaved = true;
    slot->insertRead = !slot->platePath.empty();
    slot->buttons = true;
    slot->pulseEvents.push_back(PulseEvent::Success);
}

enum class ComfyHealth { Reachable, Unreachable, Unknown };

ComfyHealth queryComfyHealth(std::string& error) {
    std::string reply;
    const std::string request = "{\"v\":" + std::to_string(kProtocolVersion) +
                                ",\"cmd\":\"health\"}";
    if (!DaemonClient::instance().request(request, reply, error))
        return ComfyHealth::Unknown;
    if (jsonGetString(reply, "status") != "done") {
        error = jsonGetString(reply, "message");
        if (error.empty()) error = status_text::unknownReply.key;
        return ComfyHealth::Unknown;
    }
    const std::string health = jsonGetString(reply, "message");
    if (health == "reachable") return ComfyHealth::Reachable;
    if (health == "unreachable") return ComfyHealth::Unreachable;
    error = status_text::unknownReply.key;
    return ComfyHealth::Unknown;
}

void publishFailure(const std::shared_ptr<StatusSlot>& slot, int generation,
                    const std::string& text) {
    publish(slot, generation, text, false, true, PulseEvent::Error);
    if (slot->generation.load() != generation) return;
    std::string healthError;
    const auto health = queryComfyHealth(healthError);
    if (health == ComfyHealth::Unreachable)
        publish(slot, generation, text, false, false, PulseEvent::Disconnected);
    else if (health == ComfyHealth::Unknown)
        publish(slot, generation, text + ". " + status_text::healthUnavailable.key + healthError,
                false, false);
}

void followJob(std::shared_ptr<StatusSlot> slot, int generation, std::string json, std::string key,
               bool nuke) {
    auto say = [&](const std::string& text, bool refresh = false, bool buttons = false,
                   std::optional<PulseEvent> pulse = std::nullopt) {
        if (pulse == PulseEvent::Error) publishFailure(slot, generation, text);
        else publish(slot, generation, text, refresh, buttons, pulse);
    };
    std::string error;
    say(status_text::checkingBridge.key);
    bool running = false;
    if (!daemonIsRunning(running, error)) {
        say(error.empty() ? status_text::bridgeCheckFailed.key : std::string(status_text::errorPrefix.key) + error, false, true, PulseEvent::Error);
        return;
    }
    if (!running && !startDaemon(error, [&](const std::string& message) { say(message); })) {
        say(error.empty() ? status_text::bridgeStartFailed.key : std::string(status_text::errorPrefix.key) + error, false, true, PulseEvent::Error);
        return;
    }
    if (slot->generation.load() != generation) return;

    say(status_text::sending.key);
    std::string reply;
    DaemonRequestError requestError = DaemonRequestError::None;
    if (!DaemonClient::instance().request(json, reply, error, kDaemonJobStartTimeoutMs, nullptr, &requestError)) {
        // The first connection can land while the daemon is still opening its
        // pipe, or just after a client disconnect. That request never arrived.
        const bool down = requestError == DaemonRequestError::Unavailable;
        std::string startError;
        if (!down || slot->generation.load() != generation ||
            !startDaemon(startError, [&](const std::string& message) { say(message); }) ||
            slot->generation.load() != generation ||
            !DaemonClient::instance().request(json, reply, error, kDaemonJobStartTimeoutMs)) {
            if (slot->generation.load() != generation) return;
            if (!startError.empty() && down) error = startError;
            say(std::string(status_text::errorPrefix.key) + (error.empty() ? status_text::bridgeReachDetail.key : error), false, true, PulseEvent::Error);
            return;
        }
    }
    const std::string accepted = jsonGetString(reply, "status");
    std::string message = jsonGetString(reply, "message");
    if (accepted == "error") {
        say(std::string(status_text::errorPrefix.key) + (message.empty() ? accepted : message), false, true, PulseEvent::Error);
        return;
    }
    if (!message.empty()) say(message);

    const std::string statusJson = "{\"v\":" + std::to_string(kProtocolVersion) +
        ",\"cmd\":\"status\",\"key\":" + jsonEscape(key) + "}";
    // A phase can run for a while (large conversions, starting GenPulse). Showing how
    // long the current line has been up tells the user the bridge is still working.
    std::string lastLine = message;
    auto lineSince = std::chrono::steady_clock::now();
    auto sayProgress = [&](const std::string& line) {
        if (line != lastLine) {
            lastLine = line;
            lineSince = std::chrono::steady_clock::now();
            say(line);
            return;
        }
        const auto waited = std::chrono::duration_cast<std::chrono::seconds>(
            std::chrono::steady_clock::now() - lineSince).count();
        if (waited >= 3 && !line.empty())
            say(line + " [" + std::to_string(waited) + " s]");
    };
    int missedPolls = 0;
    for (int i = 0; i < 3600; ++i) {
        if (slot->generation.load() != generation) return;
#ifdef _WIN32
        Sleep(500);
#else
        std::this_thread::sleep_for(std::chrono::milliseconds(500));
#endif
        if (slot->generation.load() != generation) return;
        if (!DaemonClient::instance().request(statusJson, reply, error)) {
            // The bridge can be busy (opening GenPulse, loading the workflow) and miss a
            // poll. That is not a failure while its process is still alive; ask again.
            bool alive = false;
            std::string aliveError;
            if (daemonIsRunning(alive, aliveError) && alive && ++missedPolls <= 40) continue;
            say(std::string(status_text::errorPrefix.key) + error, false, true, PulseEvent::Error);
            return;
        }
        missedPolls = 0;
        const std::string state = jsonGetString(reply, "status");
        message = jsonGetString(reply, "message");
        if (state == "error") {
            say(std::string(status_text::errorPrefix.key) + (message.empty() ? status_text::jobFailedDetail.key : message), false, true, PulseEvent::Error);
            return;
        }
        if (state == "done") {
            const bool saving = jsonGetString(json, "cmd") == "save_result";
            if (saving) {
                publishSaveDone(slot, generation,
                                message.empty() ? status_text::saved.key : message,
                                jsonGetString(reply, "saved_dir"),
                                jsonGetString(reply, "plate_path"),
                                jsonGetString(reply, "read_color_space"));
                return;
            }
            const std::string command = jsonGetString(json, "cmd");
            const std::string code = jsonGetString(reply, "message_code");
            if (const auto cue = completedJobSound(code)) playSound(*cue);
            const PulseEvent pulse = completedJobPulse(command, code, nuke);
            say(message.empty() ? status_text::done.key : message, true, true, pulse);
            return;
        }
        if (state == "unknown" && i > 20) {
            say(message.empty() ? status_text::bridgeLostJob.key : std::string(status_text::errorPrefix.key) + message, false, true, PulseEvent::Error);
            return;
        }
        if (!message.empty()) sayProgress(message);
    }
    say(status_text::bridgeTimeout.key, false, true, PulseEvent::Error);
}

std::string getString(OFX::StringParam* p) {
    std::string v;
    p->getValue(v);
    return v;
}


bool hostIsNatron() {
    const auto* host = OFX::getImageEffectHostDescription();
    return host && host->hostLabel == "Natron";
}

bool pulseUsesFixedWidthFont() {
#ifdef _WIN32
    return hostIsNatron();
#else
    return false;
#endif
}

bool hostIsNuke() {
    const OFX::ImageEffectHostDescription* host = OFX::getImageEffectHostDescription();
    if (!host) return false;
    auto containsNuke = [](std::string value) {
        for (char& c : value) {
            if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
        }
        return value.find("nuke") != std::string::npos;
    };
    return containsNuke(host->hostName) || containsNuke(host->hostLabel);
}

bool hostIsFusion() {
    const OFX::ImageEffectHostDescription* host = OFX::getImageEffectHostDescription();
    return host && (isResolveHost(host->hostName) || isResolveHost(host->hostLabel));
}

std::string pulseLabelForHost(const std::string& frame) {
    if (hostIsNuke()) return nukePulseLabel(frame);
    if (pulseUsesFixedWidthFont()) return fixedWidthPulseLabel(frame);
    return frame;
}

EcgLayout pulseLayoutForHost() {
    if (hostIsFusion()) return EcgLayout::Fusion;
    if (hostIsNatron()) return EcgLayout::Natron;
    return EcgLayout::Standard;
}

int hostImageInputLimit() {
    const auto* host = OFX::getImageEffectHostDescription();
    return imageInputLimitForHost(host ? host->hostName : std::string{});
}

} // namespace

int ComfyNodeEffect::slotInputMode(int slotIndex) const {
    if (slotIndex < 1 || slotIndex > kMaxImageInputs) return kInputModeImage;
    OFX::ChoiceParam* param = inputModeParams_[static_cast<size_t>(slotIndex - 1)];
    if (!param) return kInputModeImage;
    int value = kInputModeImage;
    param->getValue(value);
    return value == kInputModeSequence ? kInputModeSequence : kInputModeImage;
}

bool ComfyNodeEffect::isConnectedSlot(int slotIndex) const {
    if (slotIndex < 1 || slotIndex > kMaxImageInputs) return false;
    OFX::Clip* clip = srcClips_[static_cast<size_t>(slotIndex - 1)];
    return clip && clip->isConnected();
}

bool ComfyNodeEffect::anySequenceInputConnected(int onlySlot) const {
    if (onlySlot > 0)
        return isConnectedSlot(onlySlot) && slotInputMode(onlySlot) == kInputModeSequence;
    for (int i = 1; i <= kMaxImageInputs; ++i) {
        if (isConnectedSlot(i) && slotInputMode(i) == kInputModeSequence) return true;
    }
    return false;
}

int ComfyNodeEffect::effectiveOutputMode() const {
    if (!outputMode_) return kOutputModeImage;
    int mode = kOutputModeImage;
    outputMode_->getValue(mode);
    if (mode == kOutputModeSequence) return kOutputModeSequence;
    if (anySequenceInputConnected()) return kOutputModeSequence;
    return kOutputModeImage;
}

ComfyNodeEffect::SequenceRange ComfyNodeEffect::sequenceRange() const {
    SequenceRange range;
    if (seqFirst_) seqFirst_->getValue(range.first);
    else if (seqFirstInt_) range.first = seqFirstInt_->getValue();
    if (seqLast_) seqLast_->getValue(range.last);
    else if (seqLastInt_) range.last = seqLastInt_->getValue();
    const bool fusion = hostIsFusion();
    range.first = sequenceFrameValue(range.first, fusion);
    range.last = sequenceFrameValue(range.last, fusion);
    if (seqStartNumber_) range.startNumber = seqStartNumber_->getValue();
    if (seqPadding_) range.padding = std::max(1, std::min(8, seqPadding_->getValue()));
    return range;
}

void ComfyNodeEffect::applyProjectSequenceRange() {
    if (!(seqFirst_ || seqFirstInt_) || !(seqLast_ || seqLastInt_)) return;
    if (hostIsNuke()) {
        setStatus(readConfigString("language") == "es"
            ? u8"Instala el hook de Nuke para usar el rango del proyecto."
            : "Install the Nuke hook to use the project range.");
        return;
    }
    auto writeFrame = [](OFX::DoubleParam* asDouble, OFX::IntParam* asInt, double value) {
        if (asDouble) asDouble->setValue(sequenceFrameValue(value, hostIsFusion()));
        else if (asInt) asInt->setValue(static_cast<int>(std::lround(value)));
    };
    double t1 = 0, t2 = 0;
    timeLineGetBounds(t1, t2);
    if (t2 >= t1) {
        writeFrame(seqFirst_, seqFirstInt_, t1);
        writeFrame(seqLast_, seqLastInt_, t2);
        bumpRefreshCounter();
        return;
    }
    OfxRangeD domain{};
    bool anyConnected = false;
    for (OFX::Clip* clip : srcClips_) {
        if (!clip || !clip->isConnected()) continue;
        const OfxRangeD r = clip->getFrameRange();
        if (!anyConnected) {
            domain = r;
            anyConnected = true;
        } else {
            if (r.min < domain.min) domain.min = r.min;
            if (r.max > domain.max) domain.max = r.max;
        }
    }
    if (!anyConnected && dstClip_) domain = dstClip_->getFrameRange();
    writeFrame(seqFirst_, seqFirstInt_, domain.min);
    writeFrame(seqLast_, seqLastInt_, domain.max);
    bumpRefreshCounter();
}

void ComfyNodeEffect::syncInputModeVisibility() {
    const bool nuke = hostIsNuke();
    bool anyConnected = false;
    for (int i = 1; i <= kMaxImageInputs; ++i) {
        OFX::ChoiceParam* param = inputModeParams_[static_cast<size_t>(i - 1)];
        const bool connected = isConnectedSlot(i);
        anyConnected = anyConnected || connected;
        if (nuke && inputRows_[static_cast<size_t>(i - 1)]) {
            inputRows_[static_cast<size_t>(i - 1)]->setIsSecret(!connected);
            inputRows_[static_cast<size_t>(i - 1)]->setIsHidden(!connected);
        }
        if (param) {
            param->setIsSecret(!connected);
            if (nuke) param->setIsHidden(!connected);
            param->setEnabled(connected);
        }
        OFX::PushButtonParam* update = inputUpdateButtons_[static_cast<size_t>(i - 1)];
        if (update) {
            update->setIsSecret(!connected);
            if (nuke) update->setIsHidden(!connected);
            update->setEnabled(connected && browserOpenCached_);
        }
    }
    if (inputModesGroup_) inputModesGroup_->setIsSecret(!anyConnected);
}

void ComfyNodeEffect::syncOutputModeUi() {
    if (!outputMode_) return;
    if (anySequenceInputConnected()) {
        outputMode_->setValue(kOutputModeSequence);
        outputModeAuto_ = true;
    } else if (outputModeAuto_) {
        outputMode_->setValue(kOutputModeImage);
        outputModeAuto_ = false;
    }
}

bool ComfyNodeEffect::exportWouldBeHeavy(int onlySlot) const {
    if (hostIsFusion()) return selectedSequenceInputConnected(onlySlot);
    if (exportMask_.load() != UINT64_MAX) return selectedSequenceInputConnected(onlySlot);
    const SequenceRange range = sequenceRange();
    if (onlySlot > 0) return anySequenceInputConnected(onlySlot);
    for (int i = 1; i <= kMaxImageInputs; ++i) {
        if (!isConnectedSlot(i)) continue;
        if (slotInputMode(i) == kInputModeSequence) return true;
    }
    if (effectiveOutputMode() == kOutputModeSequence && range.last > range.first) return true;
    return false;
}

ComfyNodeEffect::ComfyNodeEffect(OfxImageEffectHandle handle)
    : OFX::ImageEffect(handle), liveSessionNonce_(newSessionId()), pulseState_(pulseLayoutForHost()) {
    dstClip_ = fetchClip(kOfxImageEffectOutputClipName);
    for (int i = 0; i < hostImageInputLimit(); ++i)
        srcClips_[static_cast<size_t>(i)] = fetchClip(imageClipName(i + 1));
    displayInputNames_ = fetchBooleanParam(kParamDisplayInputNames);
    openSendButton_ = fetchPushButtonParam(kParamSend);
    updateButton_ = fetchPushButtonParam(kParamUpdate);
    stopProcessesButton_ = fetchPushButtonParam(kParamStop);
    status_ = fetchStringParam(kParamStatus);
    pulse_ = fetchStringParam(kParamPulse);
    if (hostIsNuke()) {
        pulseFrame_ = fetchStringParam(kParamPulseFrame);
        pulseBusy_ = fetchBooleanParam(kParamPulseBusy);
        nukeReadRequest_ = fetchStringParam(kParamNukeReadRequest);
        nukeReadAck_ = fetchStringParam(kParamNukeReadAck);
        nukeSliceReady_ = fetchBooleanParam(kParamNukeSliceReady);
        nukeSliceRequest_ = fetchStringParam(kParamNukeSliceRequest);
        nukeSliceAck_ = fetchStringParam(kParamNukeSliceAck);
    }
    if (hostIsFusion()) {
        fusionReadRequest_ = fetchStringParam(kParamFusionReadRequest);
        fusionReadAck_ = fetchStringParam(kParamFusionReadAck);
        fusionHookCheckParam_ = fetchStringParam(kParamFusionHookCheck);
        fusionCaptureRequest_ = fetchStringParam(kParamFusionCaptureRequest);
        fusionCaptureAck_ = fetchStringParam(kParamFusionCaptureAck);
    }
    updateNotice_ = fetchStringParam(kParamUpdateNotice);
    updateSpanish_ = readConfigString("language") == "es";
    refreshCounter_ = fetchIntParam(kParamRefreshCtr);
    savedTo_ = fetchStringParam(kParamSavedTo);
    plateName_ = fetchStringParam(kParamPlateName);
    nodeScriptName_ = fetchStringParam(kParamNodeScriptName);
    openSavedFolderButton_ = fetchPushButtonParam(kParamOpenSavedFolder);
    saveResultButton_ = fetchPushButtonParam(kParamSaveResult);
    if (hostIsNuke()) {
        try {
            seqFirstInt_ = fetchIntParam(kParamSeqFirst);
            seqLastInt_ = fetchIntParam(kParamSeqLast);
        } catch (const std::exception&) {
            seqFirstInt_ = nullptr;
            seqLastInt_ = nullptr;
            seqFirst_ = fetchDoubleParam(kParamSeqFirst);
            seqLast_ = fetchDoubleParam(kParamSeqLast);
        }
    } else {
        seqFirst_ = fetchDoubleParam(kParamSeqFirst);
        seqLast_ = fetchDoubleParam(kParamSeqLast);
    }
    seqStartNumber_ = fetchIntParam(kParamSeqStartNumber);
    seqPadding_ = fetchIntParam(kParamSeqPadding);
    outputMode_ = fetchChoiceParam(kParamOutputMode);
    useProjectRange_ = fetchPushButtonParam(kParamUseProjectRange);
    inputModesGroup_ = fetchGroupParam(kParamInputModesGroup);
    for (int i = 0; i < hostImageInputLimit(); ++i) {
        if (hostIsNuke()) {
            inputRows_[static_cast<size_t>(i)] = fetchGroupParam("inputRow" + std::to_string(i + 1));
        }
        inputModeParams_[static_cast<size_t>(i)] = fetchChoiceParam(inputModeParamName(i + 1));
        inputUpdateButtons_[static_cast<size_t>(i)] =
            fetchPushButtonParam(inputUpdateParamName(i + 1));
    }
    sessionId_ = fetchStringParam(kParamSessionId);
    instanceLabel_ = instanceLabel(*this);
    slot_ = std::make_shared<StatusSlot>();
    shownPulse_ = pulseState_.frame(EcgPulse::Clock::now());
    if (!hostIsNuke())
        pulse_->setValue(pulseLabelForHost(shownPulse_));
    try {
        syncInputModeVisibility();
        syncOutputModeUi();
    } catch (const std::exception&) {
    }
    startUpdateCheck();
    ensureStatusTimer();
    if (!timerWindow_ && updateNotice_) {
        updateNotice_->setValue(updateSpanish_
            ? u8"No se puede mostrar el estado de actualización; visita la página de versiones."
            : "Update status is unavailable; visit the releases page.");
    }
    if (!timerWindow_ && !hostIsNuke()) {
        sendMessage(OFX::Message::eMessageWarning, "genpulsePulseTimer",
                    updateSpanish_ ? u8"El indicador de pulso no se puede actualizar en este anfitrión."
                                   : "The pulse indicator cannot update in this host.");
    }
}

ComfyNodeEffect::~ComfyNodeEffect() {
    std::lock_guard<std::recursive_mutex> stateLock(inputStateMutex_);
    const std::string closingSession = sessionMayBeOpen_ ? liveSessionId() : std::string();
    if (!inputStateRequest_.empty())
        cancelNatronRequest("input_state", liveSessionNonce_, inputStateRequest_);
    {
        std::lock_guard<std::mutex> lock(gSessionOwnersMutex);
        for (auto it = gSessionOwners.begin(); it != gSessionOwners.end();) {
            if (it->second == this) it = gSessionOwners.erase(it);
            else ++it;
        }
    }
    if (slot_) {
        std::lock_guard<std::mutex> lock(slot_->mu);
        slot_->generation.fetch_add(1);
    }
    if (slice_.active) {
        clearPendingSlice(liveSessionNonce_, slice_.requestId);
        clearNatronRequestAcknowledgement("slice", liveSessionNonce_, slice_.requestId);
    }
    if (!fullResRequestId_.empty()) {
        clearPendingFullRes(liveSessionNonce_, fullResRequestId_);
        clearNatronRequestAcknowledgement("fullres", liveSessionNonce_, fullResRequestId_);
    }
    if (!pendingReadRequestId_.empty())
        cancelNatronRequest("read", liveSessionNonce_, pendingReadRequestId_);
    if (!closingSession.empty()) {
        std::promise<void> queued;
        {
            std::lock_guard<std::mutex> lock(gReleaseMutex);
            gPendingReleases.erase(std::remove_if(gPendingReleases.begin(), gPendingReleases.end(),
                [](const auto& pending) {
                    return pending.wait_for(std::chrono::seconds(0)) == std::future_status::ready;
                }), gPendingReleases.end());
            gPendingReleases.push_back(queued.get_future().share());
        }
        std::thread([sid = closingSession, worker = std::move(worker_),
                     queued = std::move(queued)]() mutable {
            struct ReleaseComplete {
                std::promise<void>& queued;
                ~ReleaseComplete() { queued.set_value(); }
            } complete{queued};
            if (worker.joinable()) worker.join();
            bool running = false;
            std::string error, reply;
            if (!daemonIsRunning(running, error)) {
#ifdef _WIN32
                OutputDebugStringA(("GenPulse session cleanup failed: " + error + "\n").c_str());
#endif
                return;
            }
            if (!running) return;
            const std::string json = "{\"v\":" + std::to_string(kProtocolVersion) +
                ",\"cmd\":\"close\",\"release\":true,\"key\":" + jsonEscape(newSessionId()) +
                ",\"session_id\":" + jsonEscape(sid) + "}";
            if (!DaemonClient::instance().request(json, reply, error, kDaemonJobStartTimeoutMs) ||
                jsonGetString(reply, "status") != "queued") {
#ifdef _WIN32
                OutputDebugStringA(("GenPulse session cleanup failed: " +
                    (error.empty() ? reply : error) + "\n").c_str());
#endif
            }
        }).detach();
    } else if (worker_.joinable()) worker_.detach();
#ifdef _WIN32
    std::lock_guard<std::mutex> lock(statusTimerMutex_);
    if (timerWindow_) {
        HWND hwnd = static_cast<HWND>(timerWindow_);
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, 0);
        KillTimer(hwnd, 1);
        DestroyWindow(hwnd);
        timerWindow_ = nullptr;
    }
#endif
}

void ComfyNodeEffect::getClipPreferences(OFX::ClipPreferencesSetter& prefs) {
    prefs.setClipComponents(*dstClip_, OFX::ePixelComponentRGBA);
    prefs.setClipBitDepth(*dstClip_, OFX::eBitDepthFloat);
    if (OFX::getImageEffectHostDescription()->supportsMultipleClipPARs)
        prefs.setPixelAspectRatio(*dstClip_, getProjectPixelAspectRatio());
    if (OFX::getImageEffectHostDescription()->hostLabel == "Natron") {
        const OfxPointD extent = getProjectExtent();
        const double par = getProjectPixelAspectRatio();
        const double width = extent.x / par;
        if (!std::isfinite(width) || !std::isfinite(extent.y) || par <= 0 ||
            width < 0.5 || extent.y < 0.5 ||
            width > std::numeric_limits<int>::max() || extent.y > std::numeric_limits<int>::max())
            OFX::throwSuiteStatusException(kOfxStatErrValue);
        const OfxRectI format = {0, 0, static_cast<int>(std::lround(width)),
                                 static_cast<int>(std::lround(extent.y))};
        prefs.setNatronOutputFormat(format);
    }
    prefs.setOutputFrameVarying(true);
}

bool ComfyNodeEffect::getRegionOfDefinition(const OFX::RegionOfDefinitionArguments&, OfxRectD& rod) {
    const OfxPointD extent = getProjectExtent();
    if (!std::isfinite(extent.x) || !std::isfinite(extent.y) || extent.x <= 0 || extent.y <= 0)
        return false;
    rod = {0, 0, extent.x, extent.y};
    return true;
}

void ComfyNodeEffect::getRegionsOfInterest(const OFX::RegionsOfInterestArguments& args,
                                           OFX::RegionOfInterestSetter& rois) {
    for (OFX::Clip* clip : srcClips_)
        if (clip && clip->isConnected())
            rois.setRegionOfInterest(*clip, clip->getRegionOfDefinition(args.time));
}

// Cache key = hash(protocol, node session, every connected frame). Each node
// keeps its own result even when another node has identical inputs.
bool ComfyNodeEffect::computeKey(GatheredInputs& gathered, std::string& key,
                                 std::string& error) const {
    Hasher h;
    h.i64(kProtocolVersion);
    h.i64(5);
    h.str(liveSessionId());
    h.str(hostProjectFile(*this).u8string());
    const SequenceRange range = sequenceRange();
    h.f64(range.first);
    h.f64(range.last);
    h.i64(range.startNumber);
    h.i64(range.padding);
    h.i64(effectiveOutputMode());
    h.i64(static_cast<int64_t>(gathered.frames.size()));
    for (InputFrame& frame : gathered.frames) {
        Hasher inputHasher;
        inputHasher.i64(kProtocolVersion);
        inputHasher.i64(5);
        inputHasher.str(liveSessionId());
        inputHasher.str(hostProjectFile(*this).u8string());
        inputHasher.str(frame.slot);
        inputHasher.i64(frame.mode);
        if (frame.mode == kInputModeImage && frame.image) {
            h.f64(captureTime_.load());
            inputHasher.f64(captureTime_.load());
            uint64_t imageHash = 0;
            if (!imageContentHash(*frame.image, imageHash)) {
                error = status_text::fingerprintFailed.key + frame.slot;
                return false;
            }
            h.u64(imageHash);
            inputHasher.u64(imageHash);
        } else if (frame.mode == kInputModeSequence) {
            h.u64(frame.sequenceHash);
            inputHasher.f64(range.first);
            inputHasher.f64(range.last);
            inputHasher.i64(range.startNumber);
            inputHasher.i64(range.padding);
            inputHasher.u64(frame.sequenceHash);
        } else {
            h.i64(0);
            inputHasher.i64(0);
        }
        frame.cacheKey = toHex(inputHasher.value());
        h.str(frame.slot);
        h.i64(frame.mode);
        h.str(frame.cacheKey);
    }
    key = toHex(h.value());
    return true;
}

bool ComfyNodeEffect::exportSlotSelected(int slot, int onlySlot) const {
    return (onlySlot == 0 || slot == onlySlot) &&
        (exportMask_.load() & (uint64_t{1} << (slot - 1)));
}

bool ComfyNodeEffect::selectedSequenceInputConnected(int onlySlot) const {
    for (int i = 1; i <= kMaxImageInputs; ++i)
        if (exportSlotSelected(i, onlySlot) && isConnectedSlot(i) && slotInputMode(i) == kInputModeSequence)
            return true;
    return false;
}

ComfyNodeEffect::GatheredInputs ComfyNodeEffect::gatherInputs(double time, int onlySlot, bool forExport) {
    GatheredInputs gathered;
    for (int i = 0; i < kMaxImageInputs; ++i) {
        if (onlySlot > 0 && i + 1 != onlySlot) continue;
        if (forExport && !exportSlotSelected(i + 1, onlySlot)) continue;
        OFX::Clip* clip = srcClips_[static_cast<size_t>(i)];
        if (!clip || !clip->isConnected()) continue;
        gathered.anyConnected = true;
        try {
            ImagePtr img(clip->fetchImage(time, clip->getRegionOfDefinition(time)));
            if (!img) {
                gathered.hostRefused = true;
                continue;
            }
            const int mode = slotInputMode(i + 1);
            gathered.frames.push_back(InputFrame{imageClipName(i + 1), i + 1, mode, {}, 0, std::move(img)});
        } catch (...) {
            gathered.hostRefused = true;
        }
    }
    return gathered;
}

void ComfyNodeEffect::render(const OFX::RenderArguments& args) {
    ImagePtr dst(dstClip_->fetchImage(args.time));
    if (!dst) OFX::throwSuiteStatusException(kOfxStatFailed);
    if (dst->getPixelDepth() != OFX::eBitDepthFloat ||
        dst->getPixelComponents() != OFX::ePixelComponentRGBA)
        OFX::throwSuiteStatusException(kOfxStatErrImageFormat);

    const int pending = pending_.load();
    const int onlySlot = pending == static_cast<int>(Pending::None)
        ? 0
        : pendingSlotIndex_.load();
    GatheredInputs gathered = gatherInputs(args.time, onlySlot, pending != static_cast<int>(Pending::None));
    fillDefaultSaveTo();

    if (pending != static_cast<int>(Pending::None) && selectedSequenceInputConnected(onlySlot)) {
        std::string error;
        if (!ensureFullResRequest(error)) {
            pending_.store(static_cast<int>(Pending::None));
            pendingSlotIndex_.store(0);
            sequenceCapture_ = {};
            setStatus(std::string(status_text::errorPrefix.key) + error, PulseEvent::Error);
        } else if (!captureFullResStep(static_cast<Pending>(pending), args.time,
                                       args.renderScale.x, args.renderScale.y, error)) {
            setStatus(std::string(status_text::errorPrefix.key) + error, PulseEvent::Error);
        }
        if (pending_.load() != static_cast<int>(Pending::None) && !zoomBlocked_) {
            const SequenceRange range = sequenceRange();
            const long frames = std::max(0L, static_cast<long>(std::lround(range.last)) -
                                              static_cast<long>(std::lround(range.first)) + 1);
            const long done = sequenceCapture_.started
                ? countCompleteSequenceFrames(sequenceCapture_.key, onlySlot)
                : 0;
            setStatus(status_text::fullResFrame.key + std::to_string(done) + "/" +
                      std::to_string(frames) + "...");
        }
    } else if (pending != static_cast<int>(Pending::None)) {
        const Pending which = static_cast<Pending>(pending);
        if ((which == Pending::Open || which == Pending::Send || which == Pending::Restore) && !gathered.anyConnected)
            gathered.hostRefused = false;
        if (!gathered.hostRefused) {
            pending_.store(static_cast<int>(Pending::None));
            setStatus(status_text::startingExport.key);
            std::string json, key, error;
            const bool exported = exportFrames(commandName(which), captureTime_.load(),
                                               gathered, json, key, error, onlySlot);
            if (hostIsFusion() && !fullResRequestId_.empty()) endFullResCapture();
            if (!exported)
                setStatus(std::string(status_text::errorPrefix.key) + error, PulseEvent::Error);
            else
                beginJob(json, key);
            pendingSlotIndex_.store(0);
        }
    }

    if (onlySlot > 0 || exportMask_.load() != UINT64_MAX) {
        GatheredInputs preview = gatherInputs(args.time);
        paintContactSheet(*dst, args.renderWindow, preview);
    } else {
        paintContactSheet(*dst, args.renderWindow, gathered);
    }
}

void ComfyNodeEffect::paintContactSheet(OFX::Image& dst, const OfxRectI& window,
                                        const GatheredInputs& gathered) {
    std::vector<const InputFrame*> images;
    for (int slot = 1; slot <= kMaxImageInputs; ++slot) {
        if (!isConnectedSlot(slot)) continue;
        const InputFrame* preview = nullptr;
        for (const InputFrame& input : gathered.frames) {
            if (input.slotIndex == slot && input.image &&
                input.image->getPixelDepth() == OFX::eBitDepthFloat &&
                input.image->getPixelComponents() == OFX::ePixelComponentRGBA) {
                preview = &input;
                break;
            }
        }
        images.push_back(preview);
    }
    if (images.empty()) {
        paintPlaceholder(dst, window);
        return;
    }

    const OfxRectI bounds = dst.getRegionOfDefinition();
    const int width = bounds.x2 - bounds.x1;
    const int height = bounds.y2 - bounds.y1;
    if (width <= 0 || height <= 0) return;
    const int columns = static_cast<int>(std::ceil(std::sqrt(static_cast<double>(images.size()))));
    const int rows = static_cast<int>((images.size() + static_cast<size_t>(columns) - 1) /
                                      static_cast<size_t>(columns));
    const float background[4] = {0.0f, 0.0f, 0.0f, 0.0f};
    for (int y = window.y1; y < window.y2; ++y) {
        for (int x = window.x1; x < window.x2; ++x) {
            float* pixel = static_cast<float*>(dst.getPixelAddress(x, y));
            if (pixel) std::copy(background, background + 4, pixel);
        }
    }

    const double cellWidth = static_cast<double>(width) / columns;
    const double cellHeight = static_cast<double>(height) / rows;
    const double marginX = cellWidth * 0.04;
    const double marginY = cellHeight * 0.04;
    for (size_t index = 0; index < images.size(); ++index) {
        if (!images[index]) continue;
        const OFX::Image& source = *images[index]->image;
        const OfxRectI sourceBounds = source.getRegionOfDefinition();
        const int sourceWidth = sourceBounds.x2 - sourceBounds.x1;
        const int sourceHeight = sourceBounds.y2 - sourceBounds.y1;
        if (sourceWidth <= 0 || sourceHeight <= 0) continue;
        const int column = static_cast<int>(index % static_cast<size_t>(columns));
        const int row = static_cast<int>(index / static_cast<size_t>(columns));
        const double availableWidth = std::max(1.0, cellWidth - 2.0 * marginX);
        const double availableHeight = std::max(1.0, cellHeight - 2.0 * marginY);
        const double displayWidth = sourceWidth * source.getPixelAspectRatio() / dst.getPixelAspectRatio();
        const double scale = std::min(availableWidth / displayWidth, availableHeight / sourceHeight);
        const double drawWidth = displayWidth * scale;
        const double drawHeight = sourceHeight * scale;
        const double left = bounds.x1 + column * cellWidth + (cellWidth - drawWidth) * 0.5;
        const double bottom = bounds.y1 + row * cellHeight + (cellHeight - drawHeight) * 0.5;
        const int x1 = std::max(window.x1, static_cast<int>(std::ceil(left)));
        const int x2 = std::min(window.x2, static_cast<int>(std::ceil(left + drawWidth)));
        const int y1 = std::max(window.y1, static_cast<int>(std::ceil(bottom)));
        const int y2 = std::min(window.y2, static_cast<int>(std::ceil(bottom + drawHeight)));
        for (int y = y1; y < y2; ++y) {
            const int sourceY = sourceBounds.y1 + std::min(
                sourceHeight - 1, static_cast<int>((y - bottom) * sourceHeight / drawHeight));
            for (int x = x1; x < x2; ++x) {
                const int sourceX = sourceBounds.x1 + std::min(
                    sourceWidth - 1, static_cast<int>((x - left) * sourceWidth / drawWidth));
                const float* sourcePixel = static_cast<const float*>(source.getPixelAddress(sourceX, sourceY));
                float* destinationPixel = static_cast<float*>(dst.getPixelAddress(x, y));
                if (sourcePixel && destinationPixel)
                    std::copy(sourcePixel, sourcePixel + 4, destinationPixel);
            }
        }
        if (displayInputNames_ && displayInputNames_->getValue())
            paintInputLabel(dst, window, images[index]->slot, left, bottom, drawWidth, drawHeight);
    }
}

bool ComfyNodeEffect::fetchFullPlate(OFX::Clip& clip, double time, double scaleX, double scaleY,
                                    Frame& out, std::string& error, const char* label) {
    (void)scaleX;
    (void)scaleY;
    ImagePtr image;
    if (!fetchFullResolutionImage(clip, time, image, error, label))
        return false;
    if (!frameFromImage(*image, out)) {
        error = std::string(status_text::readFailed.key) + label;
        return false;
    }
    return true;
}

bool ComfyNodeEffect::fetchFullResolutionImage(
    OFX::Clip& clip, double time, ImagePtr& image, std::string& error, const char* label) {
    OfxRectD rod;
    try {
        rod = clip.getRegionOfDefinition(time);
    } catch (...) {
        error = std::string(status_text::hostRefusedRegion.key) + label;
        return false;
    }
    const double rodW = rod.x2 - rod.x1;
    const double rodH = rod.y2 - rod.y1;
    if (!(rodW > 0.0) || !(rodH > 0.0)) {
        error = std::string(status_text::emptyRegion.key) + label;
        return false;
    }
    try {
        image.reset(clip.fetchImage(time, rod));
        if (!image) {
            error = std::string(status_text::hostNoImage.key) + label;
            return false;
        }
        if (image->getPixelDepth() != OFX::eBitDepthFloat ||
            image->getPixelComponents() != OFX::ePixelComponentRGBA) {
            error = std::string(status_text::readFailed.key) + label;
            return false;
        }
    } catch (...) {
        error = std::string(status_text::hostRefused.key) + label;
        return false;
    }
    const OfxRectI bounds = image->getBounds();
    const int actualW = bounds.x2 - bounds.x1;
    const int actualH = bounds.y2 - bounds.y1;
    const double pixelAspect = clip.getPixelAspectRatio();
    if (!(pixelAspect > 0.0)) {
        error = std::string(status_text::invalidAspect.key) + label;
        return false;
    }
    const int expectW = static_cast<int>(std::lround(rodW / pixelAspect));
    const int expectH = static_cast<int>(std::lround(rodH));
    if (actualW != expectW || actualH != expectH) {
        error = std::string(status_text::notFullResolution.key) + label + ": got " +
                std::to_string(actualW) + "x" + std::to_string(actualH) + ", expected " +
                std::to_string(expectW) + "x" + std::to_string(expectH);
        return false;
    }
    return true;
}

bool ComfyNodeEffect::queueFullResExport(std::string& error, bool fusionStill) {
    error.clear();
    SequenceRange range = sequenceRange();
    if (fusionStill) range.first = range.last = captureTime_.load();
    if (range.last < range.first) {
        error = status_text::invalidSequenceRange.key;
        return false;
    }
    if (!fullResRequestId_.empty()) {
        clearPendingFullRes(liveSessionNonce_, fullResRequestId_);
        clearNatronRequestAcknowledgement("fullres", liveSessionNonce_, fullResRequestId_);
        fullResRequestId_.clear();
    }
    sequenceCapture_ = {};
    const double token = static_cast<double>(std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count());
    if (!writePendingFullRes(liveSessionNonce_, currentLabel(), range.first, range.last, range.first,
                             token, fullResRequestId_)) {
        fullResRequestId_.clear();
        error = status_text::natronFullResFailed.key;
        return false;
    }
    if (!hostIsFusion()) installNatronReadHook();
    return true;
}

bool ComfyNodeEffect::ensureFullResRequest(std::string& error) {
    error.clear();
    if (!fullResRequestId_.empty() && pendingFullResActive(liveSessionNonce_, fullResRequestId_))
        return true;
    if (!fullResRequestId_.empty()) {
        clearPendingFullRes(liveSessionNonce_, fullResRequestId_);
        clearNatronRequestAcknowledgement("fullres", liveSessionNonce_, fullResRequestId_);
        fullResRequestId_.clear();
    }
    const SequenceRange range = sequenceRange();
    if (range.last < range.first) {
        error = status_text::invalidSequenceRange.key;
        return false;
    }
    const double token = static_cast<double>(std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count());
    if (!writePendingFullRes(liveSessionNonce_, currentLabel(), range.first, range.last, range.first,
                             token, fullResRequestId_)) {
        error = status_text::natronFullResFailed.key;
        return false;
    }
    return true;
}

long ComfyNodeEffect::countCompleteSequenceFrames(const std::string& key, int onlySlot) const {
    const SequenceRange range = sequenceRange();
    const long first = static_cast<long>(std::lround(range.first));
    const long last = static_cast<long>(std::lround(range.last));
    long count = 0;
    for (long host = first; host <= last; ++host) {
        bool complete = true;
        for (int i = 1; i <= kMaxImageInputs; ++i) {
            if (!exportSlotSelected(i, onlySlot)) continue;
            if (!isConnectedSlot(i) || slotInputMode(i) != kInputModeSequence) continue;
            const auto path = comfyInputSequenceFramePath(key, imageClipName(i), host);
            std::error_code ec;
            if (!std::filesystem::is_regular_file(path, ec)) {
                complete = false;
                break;
            }
        }
        if (complete) ++count;
    }
    return count;
}

long ComfyNodeEffect::nextMissingSequenceFrame(const std::string& key, int onlySlot) const {
    const SequenceRange range = sequenceRange();
    const long first = static_cast<long>(std::lround(range.first));
    const long last = static_cast<long>(std::lround(range.last));
    for (long host = first; host <= last; ++host) {
        for (int i = 1; i <= kMaxImageInputs; ++i) {
            if (!exportSlotSelected(i, onlySlot)) continue;
            if (!isConnectedSlot(i) || slotInputMode(i) != kInputModeSequence) continue;
            const auto path = comfyInputSequenceFramePath(key, imageClipName(i), host);
            std::error_code ec;
            if (!std::filesystem::is_regular_file(path, ec)) return host;
        }
    }
    return last + 1;
}

bool ComfyNodeEffect::beginSequenceCapture(Pending which, double scaleX, double scaleY,
                                          double renderTime, std::string& error, int onlySlot) {
    const SequenceRange range = sequenceRange();
    if (range.last < range.first) {
        error = status_text::invalidSequenceRange.key;
        return false;
    }
    GatheredInputs gathered;
    for (int i = 0; i < kMaxImageInputs; ++i) {
        if (!exportSlotSelected(i + 1, onlySlot)) continue;
        OFX::Clip* clip = srcClips_[static_cast<size_t>(i)];
        if (!clip || !clip->isConnected()) continue;
        const int slotIndex = i + 1;
        const std::string slot = imageClipName(slotIndex);
        const int mode = slotInputMode(slotIndex);
        const double sampleTime = hostIsFusion() ? renderTime
            : (mode == kInputModeImage ? captureTime_.load() : range.first);
        ImagePtr img;
        try {
            img.reset(clip->fetchImage(sampleTime));
        } catch (...) {
            // This image is only a cache-key sample; frame export below validates resolution.
        }
        gathered.frames.push_back(InputFrame{slot, slotIndex, mode, {}, 0, std::move(img)});
    }
    std::string ignoredError;
    if (!computeKey(gathered, sequenceCapture_.key, ignoredError)) {
        error = ignoredError;
        return false;
    }
    sequenceCapture_.started = true;
    sequenceCapture_.finished = false;
    {
        std::lock_guard<std::mutex> lock(keyMutex_);
        lastKey_ = sequenceCapture_.key;
    }
    const auto inputRoot = comfyInputRoot();
    if (inputRoot.empty()) {
        error = status_text::comfyFolderRequired.key;
        return false;
    }
    std::error_code rootError;
    std::filesystem::create_directories(inputRoot, rootError);
    if (rootError) {
        error = status_text::createInputFolderFailed.key + rootError.message();
        return false;
    }
    for (int i = 1; i <= kMaxImageInputs; ++i) {
        if (!exportSlotSelected(i, onlySlot)) continue;
        if (!isConnectedSlot(i)) continue;
        const std::string slot = imageClipName(i);
        if (slotInputMode(i) == kInputModeSequence) {
            const auto dir = comfyInputSequenceDir(sequenceCapture_.key, slot);
            std::error_code ec;
            std::filesystem::remove_all(dir, ec);
            if (ec) {
                error = status_text::prepareInputFolderFailed.key + ec.message();
                return false;
            }
            std::filesystem::create_directories(dir, ec);
            if (ec) {
                error = status_text::createInputFolderFailed.key + ec.message();
                return false;
            }
            continue;
        }
        OFX::Clip* clip = srcClips_[static_cast<size_t>(i - 1)];
        Frame frame;
        if (!fetchFullPlate(*clip, captureTime_.load(), scaleX, scaleY, frame, error, slot.c_str()))
            return false;
        std::string writeError;
        const auto path = comfyInputPath(sequenceCapture_.key, slot);
        if (!writeFrameAtomic(path, frame, writeError)) {
            error = status_text::writeInputFailed.key + slot + status_text::writeInputDestination.key +
                    path.string();
            if (!writeError.empty()) error += ": " + writeError;
            return false;
        }
    }
    (void)which;
    return true;
}

bool ComfyNodeEffect::assembleExportJson(const char* cmd, const std::string& key,
                                         std::string& json, std::string& error,
                                         int onlySlot) {
    const SequenceRange range = sequenceRange();
    std::string inputs = "{";
    std::string inputSpec = "{";
    bool firstInput = true;
    bool firstSpec = true;
    for (int i = 1; i <= kMaxImageInputs; ++i) {
        if (!exportSlotSelected(i, onlySlot)) continue;
        if (!isConnectedSlot(i)) continue;
        const std::string slot = imageClipName(i);
        if (slotInputMode(i) == kInputModeSequence) {
            const auto dir = comfyInputSequenceDir(key, slot);
            if (!firstInput) inputs += ",";
            firstInput = false;
            inputs += jsonEscape(slot) + ":" + jsonEscape(dir.u8string());
            if (!firstSpec) inputSpec += ",";
            firstSpec = false;
            inputSpec += jsonEscape(slot) + ":{\"kind\":\"sequence\",\"first\":" + jsonNumber(range.first) +
                ",\"last\":" + jsonNumber(range.last) +
                ",\"start_number\":" + jsonNumber(range.first) +
                ",\"padding\":" + std::to_string(range.padding) + "}";
            continue;
        }
        const auto path = comfyInputPath(key, slot);
        std::error_code ec;
        if (!std::filesystem::is_regular_file(path, ec)) {
            error = status_text::exportInputFailed.key + slot;
            return false;
        }
        if (!firstInput) inputs += ",";
        firstInput = false;
        inputs += jsonEscape(slot) + ":" + jsonEscape(path.u8string());
        if (!firstSpec) inputSpec += ",";
        firstSpec = false;
        inputSpec += jsonEscape(slot) + ":{\"kind\":\"image\",\"frame\":" + jsonNumber(captureTime_.load()) + "}";
    }
    inputs += "}";
    inputSpec += "}";
    std::string outputSpec = "{}";
    if (onlySlot == 0) {
        const int outMode = effectiveOutputMode();
        outputSpec = "{\"kind\":\"" +
            std::string(outMode == kOutputModeSequence ? "sequence" : "image") + "\"";
        if (outMode == kOutputModeSequence) {
            outputSpec += ",\"first\":" + jsonNumber(range.first) +
                ",\"last\":" + jsonNumber(range.last) +
                ",\"start_number\":" + jsonNumber(range.first) +
                ",\"padding\":" + std::to_string(range.padding);
        }
        outputSpec += "}";
    }
    const std::string sid = liveSessionId();
    json = "{\"v\":" + std::to_string(kProtocolVersion) +
        ",\"cmd\":" + jsonEscape(cmd) +
        ",\"key\":" + jsonEscape(key) +
        ",\"session_id\":" + jsonEscape(sid.empty() ? kDefaultSessionId : sid) +
        ",\"instance_label\":" + jsonEscape(currentLabel()) +
        sessionRecordFields() +
        ",\"inputs\":" + inputs + ",\"input_spec\":" + inputSpec +
        ",\"output_spec\":" + outputSpec + ",\"fps\":" + jsonNumber(getFrameRate()) +
        ",\"io_format\":\"aces_exr\"}";
    return true;
}

bool ComfyNodeEffect::captureFullResStep(Pending which, double time, double scaleX, double scaleY,
                                         std::string& error) {
    if (pending_.load() == static_cast<int>(Pending::None)) return true;
    if (sequenceCapture_.finished) return true;
    const SequenceRange range = sequenceRange();
    const long host = static_cast<long>(std::lround(time));
    const long first = static_cast<long>(std::lround(range.first));
    const long last = static_cast<long>(std::lround(range.last));
    if (!hostIsFusion() && (host < first || host > last)) return true;
    if (hostIsFusion() && !sequenceCapture_.started &&
        host != static_cast<long>(std::lround(captureTime_.load()))) return true;
    const int onlySlot = pendingSlotIndex_.load();
    // Below 100% zoom Natron renders a reduced image; wait instead of exporting it.
    if (scaleX < 0.999 || scaleY < 0.999) {
        if (!zoomBlocked_) {
            zoomBlocked_ = true;
            setPendingFullResBlocked(liveSessionNonce_, fullResRequestId_, true);
        }
        setStatus(status_text::zoomPrompt.key);
        return true;
    }
    if (zoomBlocked_) {
        zoomBlocked_ = false;
        setPendingFullResBlocked(liveSessionNonce_, fullResRequestId_, false);
    }
    if (!sequenceCapture_.started) {
        if (!beginSequenceCapture(which, scaleX, scaleY, time, error, onlySlot)) {
            endFullResCapture();
            sequenceCapture_ = {};
            return false;
        }
        if (host < first || host > last) {
            if (!updatePendingFullResCursor(liveSessionNonce_, fullResRequestId_, range.first)) {
                error = readConfigString("language") == "es"
                    ? u8"No se pudo avanzar la captura de la secuencia de Fusion."
                    : "Could not advance the Fusion sequence capture.";
                endFullResCapture();
                return false;
            }
            return true;
        }
    }
    if (host < first || host > last) return true;
    const std::string& key = sequenceCapture_.key;
    for (int i = 1; i <= kMaxImageInputs; ++i) {
        if (!exportSlotSelected(i, onlySlot)) continue;
        if (!isConnectedSlot(i) || slotInputMode(i) != kInputModeSequence) continue;
        OFX::Clip* clip = srcClips_[static_cast<size_t>(i - 1)];
        const std::string slot = imageClipName(i);
        const auto path = comfyInputSequenceDir(key, slot) / (std::to_string(host) + ".exr");
        std::error_code ec;
        if (std::filesystem::is_regular_file(path, ec)) continue;
        Frame frame;
        const std::string label = slot + " at frame " + std::to_string(host);
        if (!fetchFullPlate(*clip, time, scaleX, scaleY, frame, error, label.c_str())) {
            endFullResCapture();
            sequenceCapture_ = {};
            return false;
        }
        if (pending_.load() == static_cast<int>(Pending::None)) {
            pendingSlotIndex_.store(0);
            return true;
        }
        if (!writeExrAtomic(path, frame)) {
            error = status_text::writeFrameFailed.key + slot + status_text::writeFrameDestination.key + path.string();
            endFullResCapture();
            sequenceCapture_ = {};
            return false;
        }
    }
    const long total = std::max(1L, last - first + 1);
    const long done = countCompleteSequenceFrames(key, onlySlot);
    setStatus(status_text::fullResFrame.key + std::to_string(done) + "/" + std::to_string(total) + "...");
    const long next = nextMissingSequenceFrame(key, onlySlot);
    if (next <= last &&
        !updatePendingFullResCursor(liveSessionNonce_, fullResRequestId_, static_cast<double>(next)) &&
        hostIsFusion()) {
        error = readConfigString("language") == "es"
            ? u8"No se pudo avanzar la captura de la secuencia de Fusion."
            : "Could not advance the Fusion sequence capture.";
        endFullResCapture();
        return false;
    }
    if (done < total) return true;

    sequenceCapture_.finished = true;
    endFullResCapture();
    std::string json;
    if (!assembleExportJson(commandName(which), key, json, error, onlySlot)) return false;
    beginJob(json, key);
    return true;
}

void ComfyNodeEffect::endFullResCapture() {
    pending_.store(static_cast<int>(Pending::None));
    pendingSlotIndex_.store(0);
    zoomBlocked_ = false;
    clearPendingFullRes(liveSessionNonce_, fullResRequestId_);
    clearNatronRequestAcknowledgement("fullres", liveSessionNonce_, fullResRequestId_);
    fullResRequestId_.clear();
}

// Capture every frame while Natron runs our button callback, which hands out
// full-resolution images the same way it does for a still. Returns false when the
// host will not cooperate here; the caller then waits for render-driven capture.
bool ComfyNodeEffect::captureSequenceFromButton(Pending which, int onlySlot,
                                                std::string& fallbackReason) {
    const SequenceRange range = sequenceRange();
    if (range.last < range.first) return false;
    sequenceCapture_ = {};
    const long first = static_cast<long>(std::lround(range.first));
    const long last = static_cast<long>(std::lround(range.last));
    const long total = std::max(1L, last - first + 1);
    // The host cannot repaint while this callback runs; this window can.
    ExportProgress progress("Exporting frames to GenPulse");
    progress.update(0, total, "Preparing...");
    std::string error;
    if (!beginSequenceCapture(which, 1.0, 1.0, captureTime_.load(), error, onlySlot)) {
        sequenceCapture_ = {};
        fallbackReason = error;
        return false;
    }
    const std::string key = sequenceCapture_.key;
    for (long host = first; host <= last; ++host) {
        progress.update(host - first, total, "Frame " + std::to_string(host));
        for (int i = 1; i <= kMaxImageInputs; ++i) {
            if (!exportSlotSelected(i, onlySlot)) continue;
            if (!isConnectedSlot(i) || slotInputMode(i) != kInputModeSequence) continue;
            const std::string slot = imageClipName(i);
            const std::string label = slot + " at frame " + std::to_string(host);
            Frame frame;
            bool captured = false;
            try {
                captured = fetchFullPlate(*srcClips_[static_cast<size_t>(i - 1)],
                                          static_cast<double>(host), 1.0, 1.0, frame, error,
                                          label.c_str());
            } catch (...) {
            }
            if (!captured ||
                !writeExrAtomic(comfyInputSequenceDir(key, slot) / (std::to_string(host) + ".exr"),
                                frame)) {
                fallbackReason = captured ? "could not write " + label : error;
                sequenceCapture_ = {};
                return false;
            }
        }
        const long done = host - first + 1;
        if (done == 1 || done == total || done % 10 == 0)
            setStatus(status_text::fullResFrame.key + std::to_string(done) + "/" +
                      std::to_string(total) + "...");
    }
    sequenceCapture_.finished = true;
    std::string json;
    if (!assembleExportJson(commandName(which), key, json, error, onlySlot)) {
        pendingSlotIndex_.store(0);
        setStatus(std::string(status_text::errorPrefix.key) + error, PulseEvent::Error);
        return true;
    }
    pendingSlotIndex_.store(0);
    beginJob(json, key);
    return true;
}

namespace {
// How long one triggered click may keep the host busy before it must repaint.
constexpr int kSliceBudgetMs = 150;
constexpr int kSliceFirstBudgetMs = 100;
constexpr auto kSliceStallLimit = std::chrono::seconds(5);
} // namespace

// Exports the frames of a sequence a few at a time. The first slice runs inside the
// user's click; the host hook then triggers the hidden slice button for the rest, so
// the host repaints between slices. Returns false when the caller should fall back.
bool ComfyNodeEffect::beginSlicedCapture(Pending which, int onlySlot, std::string& fallbackReason) {
    const SequenceRange range = sequenceRange();
    if (range.last < range.first) return false;
    sequenceCapture_ = {};
    std::string error;
    if (!beginSequenceCapture(which, 1.0, 1.0, captureTime_.load(), error, onlySlot)) {
        sequenceCapture_ = {};
        fallbackReason = error;
        return false;
    }
    slice_ = SliceJob{};
    slice_.active = true;
    slice_.which = which;
    slice_.onlySlot = onlySlot;
    slice_.key = sequenceCapture_.key;
    slice_.first = static_cast<long>(std::lround(range.first));
    slice_.last = static_cast<long>(std::lround(range.last));
    slice_.next = slice_.first;
    slice_.lastSlice = std::chrono::steady_clock::now();
    if (hostIsNuke()) {
        slice_.requestId = newSessionId();
    } else {
        const double token = static_cast<double>(std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count());
        if (!writePendingSlice(liveSessionNonce_, currentLabel(), token, slice_.requestId)) {
            slice_ = SliceJob{};
            sequenceCapture_ = {};
            fallbackReason = "could not ask Natron to continue the export";
            return false;
        }
    }
    std::string reason;
    const SliceResult result = runCaptureSlice(kSliceFirstBudgetMs, reason);
    if (result == SliceResult::Failed) {
        clearSliceRequest();
        slice_ = SliceJob{};
        sequenceCapture_ = {};
        fallbackReason = reason;
        return false;
    }
    if (hostIsNuke() && result == SliceResult::More) {
        nukeSliceAck_->setValue("");
        nukeSliceRequest_->setValue(slice_.requestId);
    }
    return true;
}

ComfyNodeEffect::SliceResult ComfyNodeEffect::runCaptureSlice(int budgetMs, std::string& reason) {
    struct RunningGuard {
        bool& running;
        explicit RunningGuard(bool& value) : running(value) { running = true; }
        ~RunningGuard() { running = false; }
    } guard(sliceRunning_);
    const auto started = std::chrono::steady_clock::now();
    const std::string key = slice_.key;
    const long total = std::max(1L, slice_.last - slice_.first + 1);
    std::string error;
    while (slice_.next <= slice_.last) {
        const long host = slice_.next;
        for (int i = 1; i <= kMaxImageInputs; ++i) {
            if (!exportSlotSelected(i, slice_.onlySlot)) continue;
            if (!isConnectedSlot(i) || slotInputMode(i) != kInputModeSequence) continue;
            const std::string slot = imageClipName(i);
            const std::string label = slot + " at frame " + std::to_string(host);
            Frame frame;
            bool captured = false;
            try {
                captured = fetchFullPlate(*srcClips_[static_cast<size_t>(i - 1)],
                                          static_cast<double>(host), 1.0, 1.0, frame, error,
                                          label.c_str());
            } catch (...) {
            }
            if (!captured ||
                !writeExrAtomic(comfyInputSequenceDir(key, slot) / (std::to_string(host) + ".exr"),
                                frame)) {
                reason = captured ? "could not write " + label : error;
                return SliceResult::Failed;
            }
        }
        ++slice_.next;
        const auto spent = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - started).count();
        if (spent >= budgetMs) break;
    }
    slice_.lastSlice = std::chrono::steady_clock::now();
    const long done = std::min(total, slice_.next - slice_.first);
    if (slice_.next <= slice_.last) {
        setStatus(status_text::fullResFrame.key + std::to_string(done) + "/" +
                  std::to_string(total) + "...");
        return SliceResult::More;
    }

    const Pending which = slice_.which;
    const int onlySlot = slice_.onlySlot;
    clearSliceRequest();
    slice_ = SliceJob{};
    sequenceCapture_.finished = true;
    std::string json;
    if (!assembleExportJson(commandName(which), key, json, error, onlySlot)) {
        pendingSlotIndex_.store(0);
        pending_.store(static_cast<int>(Pending::None));
        setStatus(std::string(status_text::errorPrefix.key) + error, PulseEvent::Error);
        return SliceResult::Done;
    }
    pendingSlotIndex_.store(0);
    pending_.store(static_cast<int>(Pending::None));
    beginJob(json, key);
    return SliceResult::Done;
}

// Runs inside the click the host hook triggers on the hidden slice button.
void ComfyNodeEffect::doCaptureSlice() {
    // A stray click (another node's job, or one left from an older session) is ignored.
    if (!slice_.active || sliceRunning_) return;
    std::string reason;
    if (runCaptureSlice(kSliceBudgetMs, reason) == SliceResult::Failed)
        abandonSlicedCapture(reason);
}

void ComfyNodeEffect::clearSliceRequest() {
    if (hostIsNuke()) {
        if (nukeSliceRequest_) nukeSliceRequest_->setValue("");
    } else {
        clearPendingSlice(liveSessionNonce_, slice_.requestId);
        clearNatronRequestAcknowledgement("slice", liveSessionNonce_, slice_.requestId);
    }
}

void ComfyNodeEffect::abandonSlicedCapture(const std::string& reason) {
    const Pending which = slice_.which;
    const int onlySlot = slice_.onlySlot;
    clearSliceRequest();
    slice_ = SliceJob{};
    sequenceCapture_ = {};
    if (hostIsNuke()) {
        pending_.store(static_cast<int>(Pending::None));
        pendingSlotIndex_.store(0);
        const bool spanish = readConfigString("language") == "es";
        setStatus((spanish ? u8"Error en la exportación por fragmentos de Nuke: "
                           : "Nuke sliced export failed: ") +
                  (reason.empty() ? "unknown error" : reason), PulseEvent::Error);
        return;
    }
    fallBackToRenderCapture(which, onlySlot, reason);
}

// Waits for the viewer to render each frame at full scale (needs 100% zoom).
void ComfyNodeEffect::fallBackToRenderCapture(Pending which, int onlySlot, const std::string& reason) {
    const SequenceRange range = sequenceRange();
    const long frames = std::max(1L, static_cast<long>(std::lround(range.last - range.first + 1.0)));
    pending_.store(static_cast<int>(which));
    pendingSlotIndex_.store(onlySlot);
    std::string error;
    if (!queueFullResExport(error)) {
        pending_.store(static_cast<int>(Pending::None));
        pendingSlotIndex_.store(0);
        setStatus(std::string(status_text::errorPrefix.key) + error, PulseEvent::Error);
        return;
    }
    const bool spanish = readConfigString("language") == "es";
    setStatus(status_text::fullResFrame.key + std::string("0/") + std::to_string(frames) +
              localizedStatus(status_text::viewerRenderSuffix.key, spanish) +
              (reason.empty() ? "" : localizedStatus(status_text::viewerFallbackReason.key, spanish) +
                  localizedStatus(reason, spanish) + ")") +
              "...");
    bumpRefreshCounter();
}

bool ComfyNodeEffect::exportFrames(const char* cmd, double exportTime, GatheredInputs& gathered,
                                   std::string& json, std::string& key, std::string& error,
                                   int onlySlot) {
    const SequenceRange range = sequenceRange();
    if (range.last < range.first) {
        error = status_text::invalidSequenceRange.key;
        return false;
    }
    // Include every full-resolution sequence frame in the key; sparse samples can miss changes.
    for (InputFrame& held : gathered.frames) {
        if (onlySlot > 0 && held.slotIndex != onlySlot) continue;
        if (held.mode != kInputModeSequence) continue;
        OFX::Clip* clip = held.slotIndex > 0
            ? srcClips_[static_cast<size_t>(held.slotIndex - 1)]
            : nullptr;
        if (!clip || !clip->isConnected()) continue;
        Hasher sequenceHasher;
        sequenceHasher.f64(range.first);
        sequenceHasher.f64(range.last);
        sequenceHasher.i64(range.startNumber);
        sequenceHasher.i64(range.padding);
        try {
            for (double t = range.first; t <= range.last + 1e-6; t += 1.0) {
                ImagePtr image;
                const std::string label = held.slot + " at frame " +
                    std::to_string(static_cast<long>(std::lround(t)));
                if (!fetchFullResolutionImage(*clip, t, image, error, label.c_str()))
                    return false;
                uint64_t frameHash = 0;
                if (!imageContentHash(*image, frameHash)) {
                    error = status_text::fingerprintFailed.key + label;
                    return false;
                }
                sequenceHasher.f64(t);
                sequenceHasher.u64(frameHash);
            }
        } catch (const std::exception& e) {
            error = status_text::fingerprintFailed.key + held.slot + " sequence: " + e.what();
            return false;
        } catch (...) {
            error = status_text::fingerprintFailed.key + held.slot + " sequence";
            return false;
        }
        held.sequenceHash = sequenceHasher.value();
    }
    for (InputFrame& held : gathered.frames) {
        if (onlySlot > 0 && held.slotIndex != onlySlot) continue;
        if (held.mode != kInputModeImage || held.slotIndex < 1) continue;
        OFX::Clip* clip = srcClips_[static_cast<size_t>(held.slotIndex - 1)];
        if (!clip || !clip->isConnected()) continue;
        ImagePtr image;
        if (!fetchFullResolutionImage(*clip, exportTime, image, error, held.slot.c_str()))
            return false;
        held.image = std::move(image);
    }
    if (!computeKey(gathered, key, error))
        return false;
    const auto inputRoot = comfyInputRoot();
    if (inputRoot.empty()) {
        error = status_text::comfyFolderRequired.key;
        return false;
    }
    std::error_code rootError;
    std::filesystem::create_directories(inputRoot, rootError);
    if (rootError) {
        error = status_text::createInputFolderFailed.key + rootError.message();
        return false;
    }

    std::string inputs = "{";
    std::string inputSpec = "{";
    bool firstInput = true;
    bool firstSpec = true;
    for (size_t i = 0; i < srcClips_.size(); ++i) {
        if (!exportSlotSelected(static_cast<int>(i) + 1, onlySlot)) continue;
        OFX::Clip* clip = srcClips_[i];
        if (!clip || !clip->isConnected()) continue;
        const int slotIndex = static_cast<int>(i) + 1;
        const std::string slot = imageClipName(slotIndex);
        const int mode = slotInputMode(slotIndex);
        const InputFrame* held = nullptr;
        for (const InputFrame& frame : gathered.frames) {
            if (frame.slot == slot) {
                held = &frame;
                break;
            }
        }
        const std::string inputKey = held && !held->cacheKey.empty() ? held->cacheKey : key;
        if (mode == kInputModeSequence) {
            const auto dir = comfyInputSequenceDir(inputKey, slot);
            std::error_code ec;
            std::filesystem::create_directories(dir, ec);
            if (ec) {
                error = status_text::createInputFolderFailed.key + ec.message();
                return false;
            }
            const long totalFrames =
                std::max(1L, static_cast<long>(std::lround(range.last - range.first + 1.0)));
            long frameIndex = 0;
            ExportProgress progress("Exporting " + slot + " to GenPulse");
            for (double t = range.first; t <= range.last + 1e-6; t += 1.0) {
                progress.update(frameIndex, totalFrames,
                                "Frame " + std::to_string(static_cast<long>(std::lround(t))));
                ++frameIndex;
                if (frameIndex == 1 || frameIndex == totalFrames || frameIndex % 10 == 0)
                    setStatus(status_text::exportingFrame.key + std::to_string(frameIndex) + "/" +
                              std::to_string(totalFrames) + "...");
                try {
                    Frame frame;
                    const std::string label = slot + " at frame " +
                                              std::to_string(static_cast<long>(std::lround(t)));
                    if (!fetchFullPlate(*clip, t, 1.0, 1.0, frame, error, label.c_str()))
                        return false;
                    const auto path = dir / (std::to_string(static_cast<long>(std::lround(t))) + ".exr");
                    if (!exrFrameMatches(path, frame) && !writeExrAtomic(path, frame)) {
                        error = status_text::writeFrameFailed.key + slot + status_text::writeFrameDestination.key + path.string();
                        return false;
                    }
                } catch (...) {
                    error = status_text::hostRefusedFrame.key + slot;
                    return false;
                }
            }
            if (!firstInput) inputs += ",";
            firstInput = false;
            inputs += jsonEscape(slot) + ":" + jsonEscape(dir.u8string());
            if (!firstSpec) inputSpec += ",";
            firstSpec = false;
            inputSpec += jsonEscape(slot) + ":{\"kind\":\"sequence\",\"cache_key\":" + jsonEscape(inputKey) +
                ",\"first\":" + jsonNumber(range.first) +
                ",\"last\":" + jsonNumber(range.last) +
                ",\"start_number\":" + jsonNumber(range.first) +
                ",\"padding\":" + std::to_string(range.padding) + "}";
            continue;
        }
        if (!held || !held->image) {
            try {
                Frame frame;
                const auto path = comfyInputPath(inputKey, slot);
                if (!fetchFullPlate(*clip, exportTime, 1.0, 1.0, frame, error, slot.c_str()))
                    return false;
                std::string writeError;
                if (!frameFileMatches(path, frame) && !writeFrameAtomic(path, frame, writeError)) {
                    error = status_text::writeInputFailed.key + slot + status_text::writeInputDestination.key + path.string();
                    if (!writeError.empty()) error += ": " + writeError;
                    return false;
                }
                if (!firstInput) inputs += ",";
                firstInput = false;
                inputs += jsonEscape(slot) + ":" + jsonEscape(path.u8string());
                if (!firstSpec) inputSpec += ",";
                firstSpec = false;
                inputSpec += jsonEscape(slot) + ":{\"kind\":\"image\",\"cache_key\":" + jsonEscape(inputKey) +
                    ",\"frame\":" + jsonNumber(exportTime) + "}";
            } catch (...) {
                error = status_text::exportFailed.key + slot;
                return false;
            }
            continue;
        }
        Frame frame;
        const auto path = comfyInputPath(inputKey, slot);
        if (!frameFromImage(*held->image, frame)) {
            error = status_text::readPixelsFailed.key + held->slot;
            return false;
        }
        std::string writeError;
        if (!frameFileMatches(path, frame) && !writeFrameAtomic(path, frame, writeError)) {
            error = status_text::writeInputFailed.key + held->slot + status_text::writeInputDestination.key + path.string();
            if (!writeError.empty()) error += ": " + writeError;
            return false;
        }
        if (!firstInput) inputs += ",";
        firstInput = false;
        inputs += jsonEscape(slot) + ":" + jsonEscape(path.u8string());
        if (!firstSpec) inputSpec += ",";
        firstSpec = false;
        inputSpec += jsonEscape(slot) + ":{\"kind\":\"image\",\"cache_key\":" + jsonEscape(inputKey) +
            ",\"frame\":" + jsonNumber(exportTime) + "}";
    }
    inputs += "}";
    inputSpec += "}";
    std::string outputSpec = "{}";
    if (onlySlot == 0) {
        const int outMode = effectiveOutputMode();
        outputSpec = "{\"kind\":\"" +
            std::string(outMode == kOutputModeSequence ? "sequence" : "image") + "\"";
        if (outMode == kOutputModeSequence) {
            outputSpec += ",\"first\":" + jsonNumber(range.first) +
                ",\"last\":" + jsonNumber(range.last) +
                ",\"start_number\":" + jsonNumber(range.first) +
                ",\"padding\":" + std::to_string(range.padding);
        }
        outputSpec += "}";
    }
    const std::string sid = liveSessionId();
    json = "{\"v\":" + std::to_string(kProtocolVersion) +
        ",\"cmd\":" + jsonEscape(cmd) +
        ",\"key\":" + jsonEscape(key) +
        ",\"session_id\":" + jsonEscape(sid.empty() ? kDefaultSessionId : sid) +
        ",\"instance_label\":" + jsonEscape(currentLabel()) +
        sessionRecordFields() +
        ",\"inputs\":" + inputs + ",\"input_spec\":" + inputSpec +
        ",\"output_spec\":" + outputSpec + ",\"fps\":" + jsonNumber(getFrameRate()) +
        ",\"io_format\":\"aces_exr\"}";
    std::lock_guard<std::mutex> lock(keyMutex_);
    lastKey_ = key;
    return true;
}

void ComfyNodeEffect::ensureStatusTimer() {
#ifdef _WIN32
    std::lock_guard<std::mutex> lock(statusTimerMutex_);
    if (timerWindow_) return;
    HMODULE instance = pluginModule();
    WNDCLASSW windowClass{};
    windowClass.lpfnWndProc = statusWndProc;
    windowClass.hInstance = instance;
    windowClass.lpszClassName = kStatusWindowClass;
    RegisterClassW(&windowClass);
    HWND hwnd = CreateWindowExW(0, windowClass.lpszClassName, L"", 0, 0, 0, 0, 0,
                                HWND_MESSAGE, nullptr, instance, nullptr);
    if (!hwnd) return;
    SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(this));
    if (!SetTimer(hwnd, 1, 400, nullptr)) {
        DestroyWindow(hwnd);
        return;
    }
    timerWindow_ = hwnd;
#else
    (void)0;
#endif
}

void ComfyNodeEffect::beginJob(const std::string& json, const std::string& key) {
    std::lock_guard<std::recursive_mutex> stateLock(inputStateMutex_);
    if (!inputState_.empty()) {
        std::string scriptName;
        if (nodeScriptName_) nodeScriptName_->getValue(scriptName);
        if (!requestNatronInputState(liveSessionNonce_, scriptName, captureTime_.load(),
                                     captureTime_.load(), inputStateRequest_)) {
            inputState_.clear();
            exportMask_.store(UINT64_MAX);
            setStatus(status_text::verifyInputsFailed.key, PulseEvent::Error);
            return;
        }
        deferredJson_ = json;
        deferredKey_ = key;
        inputStateStarted_ = std::chrono::steady_clock::now();
        return;
    }
    exportMask_.store(UINT64_MAX);
    submitJob(json, key);
}

void ComfyNodeEffect::submitJob(const std::string& json, const std::string& key) {
    const std::string command = jsonGetString(json, "cmd");
    if (command == "open" || command == "send" || command == "restore")
        sessionMayBeOpen_ = true;
    std::vector<std::shared_future<void>> releases;
    if (command == "close") {
        std::lock_guard<std::mutex> lock(gReleaseMutex);
        releases = gPendingReleases;
    }
    {
        std::lock_guard<std::mutex> lock(keyMutex_);
        lastKey_ = key;
    }
    ensureStatusTimer();
    const int generation = slot_->generation.fetch_add(1) + 1;
    {
        std::lock_guard<std::mutex> lock(slot_->mu);
        slot_->text = status_text::checkingBridge.key;
        slot_->kind = StatusKind::Other;
        slot_->refresh = false;
    }
    shownStatus_ = status_text::checkingBridge.key;
    shownStatusKind_ = StatusKind::Other;
    setStatus(shownStatus_);
    if (openSendButton_) openSendButton_->setEnabled(false);
    if (updateButton_) updateButton_->setEnabled(false);
    jobInFlight_.store(true);
    if (worker_.joinable()) worker_.detach();
    auto slot = slot_;
    const bool nuke = hostIsNuke();
    worker_ = std::thread([slot, generation, json, key, nuke, effect = this,
                           releases = std::move(releases)] {
        for (const auto& release : releases) release.wait();
        followJob(slot, generation, json, key, nuke);
        std::lock_guard<std::mutex> lock(slot->mu);
        if (slot->generation.load() == generation)
            effect->jobInFlight_.store(false);
    });
}

void ComfyNodeEffect::flushStatus() {
    if (!slot_) return;
    flushPulse();
    refreshUpdateNotice();
    finishInputState();
    if (slice_.active && !sliceRunning_ && !hostIsNuke() &&
        std::chrono::steady_clock::now() - slice_.lastSlice > kSliceStallLimit) {
        abandonSlicedCapture("Natron stopped continuing the export");
    }
    std::string text;
    StatusKind kind = StatusKind::Other;
    bool refresh = false;
    bool buttons = false;
    bool insertRead = false;
    bool applySaved = false;
    std::string plate;
    std::string readColorSpace;
    std::string savedDir;
    {
        std::lock_guard<std::mutex> lock(slot_->mu);
        text = slot_->text;
        kind = slot_->kind;
        refresh = slot_->refresh;
        buttons = slot_->buttons;
        insertRead = slot_->insertRead;
        plate = slot_->platePath;
        readColorSpace = slot_->readColorSpace;
        savedDir = slot_->savedDir;
        applySaved = slot_->applySaved;
        slot_->refresh = false;
        slot_->buttons = false;
        slot_->insertRead = false;
        slot_->applySaved = false;
        slot_->platePath.clear();
        slot_->readColorSpace.clear();
        slot_->savedDir.clear();
    }
    if (!text.empty() && text != shownStatus_) {
        shownStatus_ = text;
        setStatus(text);
    }
    if (!text.empty())
        shownStatusKind_ = kind == StatusKind::Other ? statusKindFromCode(text) : kind;
    if (buttons) syncButtons();
    if (refresh)
        bumpRefreshCounter();
    if (applySaved && savedTo_ && !savedDir.empty())
        savedTo_->setValue(savedDir);
    if (insertRead && hostIsNuke()) {
        setStatus(readConfigString("language") == "es"
            ? u8"Resultado guardado. Para insertar un Read, instala el hook de Nuke."
            : "Result saved. Install the Nuke hook to insert a Read node.");
        pendingNukeReadRequestId_ = newSessionId();
        if (nukeReadAck_) nukeReadAck_->setValue("");
        nukeReadRequest_->setValue("{\"id\":" + jsonEscape(pendingNukeReadRequestId_) +
                                   ",\"path\":" + jsonEscape(plate) +
                                   ",\"read_color_space\":" + jsonEscape(readColorSpace) + "}");
    } else if (insertRead && hostIsFusion()) {
        if (!fusionReadRequest_ || !fusionReadAck_) {
            setStatus("Result saved, but Fusion MediaIn hook parameters are unavailable.", PulseEvent::Error);
        } else {
            pendingFusionReadRequestId_ = newSessionId();
            pendingFusionReadStarted_ = std::chrono::steady_clock::now();
            fusionReadAck_->setValue("");
            fusionReadRequest_->setValue("{\"id\":" + jsonEscape(pendingFusionReadRequestId_) +
                                         ",\"path\":" + jsonEscape(plate) + "}");
            setStatus("Result saved. Waiting for the Fusion hook to insert a MediaIn node.");
        }
    } else if (insertRead) {
        std::string readError;
        if (!pendingReadRequestId_.empty())
            cancelNatronRequest("read", liveSessionNonce_, pendingReadRequestId_);
        if (genpulse::tryNatronInsertRead(std::filesystem::path(plate), readColorSpace,
                                             liveSessionNonce_, pendingReadRequestId_, readError)) {
            pendingReadStarted_ = std::chrono::steady_clock::now();
            setStatus(status_text::waitingNatronRead.key);
        } else {
            setStatus(readError, PulseEvent::Error);
        }
    }
    if (!pendingReadRequestId_.empty()) {
        std::string requestStatus;
        std::string requestMessage;
        const bool acknowledged = natronRequestAcknowledgement(
            "read", liveSessionNonce_, pendingReadRequestId_, requestStatus, requestMessage);
        if (acknowledged && requestStatus != "processing") {
            clearNatronRequestAcknowledgement("read", liveSessionNonce_, pendingReadRequestId_);
            pendingReadRequestId_.clear();
            if (requestStatus == "ok") {
                playSound(SoundCue::ReadInserted);
                setStatus(requestMessage.empty() ? status_text::natronReadInserted.key : requestMessage,
                          PulseEvent::Success);
            } else {
                setStatus(status_text::natronReadError.key +
                          (requestMessage.empty() ? requestStatus : requestMessage), PulseEvent::Error);
            }
        } else if (std::chrono::steady_clock::now() - pendingReadStarted_ >
                   std::chrono::seconds(30)) {
            cancelNatronRequest("read", liveSessionNonce_, pendingReadRequestId_);
            pendingReadRequestId_.clear();
            setStatus(acknowledged
                          ? status_text::natronReadTimeout.key
                          : status_text::natronReadUnacknowledged.key, PulseEvent::Error);
        }
    }
    if (hostIsNuke() && nukeReadAck_ && !pendingNukeReadRequestId_.empty()) {
        std::string acknowledgement;
        nukeReadAck_->getValue(acknowledgement);
        if (jsonGetString(acknowledgement, "id") == pendingNukeReadRequestId_) {
            pendingNukeReadRequestId_.clear();
            const std::string result = jsonGetString(acknowledgement, "status");
            if (result == "ok") {
                playSound(SoundCue::ReadInserted);
                const std::string message = jsonGetString(acknowledgement, "message");
                setStatus(message.empty() ? "Nuke Read inserted" : message, PulseEvent::Success);
            } else if (result == "error") {
                const std::string message = jsonGetString(acknowledgement, "message");
                setStatus("Nuke Read insertion failed: " +
                          (message.empty() ? "unknown error" : message), PulseEvent::Error);
            }
        }
    }
    if (hostIsFusion() && fusionReadAck_ && !pendingFusionReadRequestId_.empty()) {
        std::string acknowledgement;
        fusionReadAck_->getValue(acknowledgement);
        if (jsonGetString(acknowledgement, "id") == pendingFusionReadRequestId_) {
            const std::string result = jsonGetString(acknowledgement, "status");
            if (result == "ok" || result == "error") {
                pendingFusionReadRequestId_.clear();
                fusionHookCheck_.responsive();
                const std::string message = jsonGetString(acknowledgement, "message");
                if (result == "ok") {
                    playSound(SoundCue::ReadInserted);
                    setStatus(message.empty() ? "Fusion MediaIn inserted." : message, PulseEvent::Success);
                } else {
                    setStatus("Fusion MediaIn insertion failed: " +
                              (message.empty() ? "unknown error" : message), PulseEvent::Error);
                }
            }
        }
        if (!pendingFusionReadRequestId_.empty() &&
            std::chrono::steady_clock::now() - pendingFusionReadStarted_ >
                std::chrono::seconds(30)) {
            pendingFusionReadRequestId_.clear();
            setStatus("Fusion hook did not acknowledge MediaIn insertion. Check the hook is running.",
                      PulseEvent::Error);
        }
    }
    if (hostIsFusion() && fusionHookCheckParam_) {
        std::string response;
        fusionHookCheckParam_->getValue(response);
        if (fusionHookCheck_.update(response, FusionHookCheck::Clock::now()) !=
            FusionHookCheck::Change::None)
            setStatus(lastStatusText_);
    }
    if (hostIsFusion() && fusionCaptureAck_ && !pendingFusionCaptureId_.empty()) {
        std::string acknowledgement;
        fusionCaptureAck_->getValue(acknowledgement);
        if (jsonGetString(acknowledgement, "id") == pendingFusionCaptureId_) {
            const std::string result = jsonGetString(acknowledgement, "status");
            if (result == "error") {
                pendingFusionCaptureId_.clear();
                if (!fullResRequestId_.empty()) endFullResCapture();
                else {
                    pending_.store(static_cast<int>(Pending::None));
                    pendingSlotIndex_.store(0);
                }
                setStatus((readConfigString("language") == "es"
                              ? u8"Error en la solicitud al visor de Fusion: "
                              : "Fusion viewer request failed: ") +
                          jsonGetString(acknowledgement, "message"), PulseEvent::Error);
            } else if (result == "ok" || result == "fallback") {
                fusionHookCheck_.responsive();
                if (result == "fallback" && !fusionCaptureFallbackReported_) {
                    fusionCaptureFallbackReported_ = true;
                    setStatus((readConfigString("language") == "es"
                                  ? u8"Render de Fusion no disponible; usando el visor: "
                                  : "Fusion targeted render unavailable; using viewer: ") +
                              jsonGetString(acknowledgement, "message"));
                }
                if (pending_.load() == static_cast<int>(Pending::None))
                    pendingFusionCaptureId_.clear();
            }
        }
    }
    if (!fullResRequestId_.empty()) {
        std::string requestStatus;
        std::string requestMessage;
        if (natronRequestAcknowledgement("fullres", liveSessionNonce_, fullResRequestId_,
                                         requestStatus, requestMessage) &&
            requestStatus == "error") {
            endFullResCapture();
            sequenceCapture_ = {};
            setStatus(status_text::natronRenderError.key +
                      (requestMessage.empty() ? status_text::unknownHookError.key : requestMessage),
                      PulseEvent::Error);
        }
    }
    if (slice_.active && !sliceRunning_ && hostIsNuke() && nukeSliceAck_) {
        std::string acknowledgement;
        nukeSliceAck_->getValue(acknowledgement);
        const bool current = jsonGetString(acknowledgement, "id") == slice_.requestId;
        const std::string state = current ? jsonGetString(acknowledgement, "status") : "";
        if (state == "error")
            abandonSlicedCapture(jsonGetString(acknowledgement, "message"));
        else if (state != "paused" &&
                 std::chrono::steady_clock::now() - slice_.lastSlice > kSliceStallLimit)
            abandonSlicedCapture("Nuke stopped continuing the export");
    } else if (slice_.active && !sliceRunning_ && !hostIsNuke()) {
        std::string requestStatus;
        std::string requestMessage;
        if (natronRequestAcknowledgement("slice", liveSessionNonce_, slice_.requestId,
                                         requestStatus, requestMessage) &&
            requestStatus == "error") {
            abandonSlicedCapture(requestMessage.empty() ? status_text::natronSliceFailed.key
                                                        : requestMessage);
        }
    }
    if (const std::string hook = recentNatronHookError(); !hook.empty()) {
        const bool exportWait = shownStatusKind_ == StatusKind::FullResolutionExport;
        const bool saved = shownStatusKind_ == StatusKind::SavedResult;
        if (shownStatus_.find(hook) == std::string::npos && (exportWait || saved))
            setStatus(shownStatus_ + ". " + hook);
    }
}

void ComfyNodeEffect::flushPulse() {
    if (!slot_ || !pulse_) return;
    if (hostIsNuke() && pulseCallbackDepth_ != 0) return;
    std::vector<PulseEvent> events;
    {
        std::lock_guard<std::mutex> lock(slot_->mu);
        events.swap(slot_->pulseEvents);
    }
    if (hostIsNuke()) {
        if (events.empty()) return;
        const auto now = EcgPulse::Clock::now();
        pulseState_.frame(now);
        for (const auto event : events) pulseState_.apply(event, now);
        std::string animation = "{\"generation\":" + std::to_string(++pulseGeneration_) +
            ",\"frames\":[";
        bool first = true;
        for (const auto& frame : pulseState_.animation(now)) {
            if (!first) animation += ",";
            animation += jsonEscape(frame);
            first = false;
        }
        pulseFrame_->setValue(animation + "]}");
        return;
    }
    if (events.empty() && !pulseState_.active()) return;
    const auto now = EcgPulse::Clock::now();
    for (const auto event : events) pulseState_.apply(event, now);
    const std::string frame = pulseState_.frame(now);
    if (frame != shownPulse_) {
        pulse_->setValue(pulseLabelForHost(frame));
        shownPulse_ = frame;
    }
#ifdef _WIN32
    if (timerWindow_ && !hostIsNuke()) {
        const HWND hwnd = static_cast<HWND>(timerWindow_);
        if (pulseState_.active() && !pulseTimerActive_) {
            pulseTimerActive_ = SetTimer(hwnd, 2, 50, nullptr) != 0;
            if (!pulseTimerActive_ && !pulseTimerWarning_) {
                pulseTimerWarning_ = true;
                sendMessage(OFX::Message::eMessageWarning, "genpulsePulseTimer",
                            updateSpanish_
                                ? u8"El temporizador del pulso no está disponible; la animación puede ser más lenta."
                                : "Pulse animation timer unavailable; updates may be slower.");
            }
        } else if (!pulseState_.active() && pulseTimerActive_) {
            KillTimer(hwnd, 2);
            pulseTimerActive_ = false;
        }
    }
#endif
}

void ComfyNodeEffect::doCommand(Pending which, double time, int onlySlot) {
    std::lock_guard<std::recursive_mutex> stateLock(inputStateMutex_);
    if (hostIsNuke() && sliceRunning_) {
        setStatus(readConfigString("language") == "es"
            ? u8"Espera a que termine el fotograma actual."
            : "Wait for the current frame to finish.");
        return;
    }
    if (!inputStateRequest_.empty() || !deferredJson_.empty()) {
        setStatus(status_text::waitingCache.key);
        return;
    }
    inputState_.clear();
    exportMask_.store(UINT64_MAX);
    if (hostIsFusion()) {
        if (!fullResRequestId_.empty()) endFullResCapture();
        pending_.store(static_cast<int>(Pending::None));
        pendingFusionCaptureId_.clear();
        if (fusionCaptureRequest_) fusionCaptureRequest_->setValue("");
    }
    captureTime_ = time;
    if (slice_.active) {
        clearSliceRequest();
        slice_ = SliceJob{};
    }
    ensureSessionId();
    if (which == Pending::Send) {
        const std::string fields = sessionRecordFields();
        if (!fields.empty()) {
            std::string error, reply;
            bool running = false;
            if (!daemonIsRunning(running, error) ||
                (!running && !startDaemon(error)) ||
                !DaemonClient::instance().request(
                    "{\"v\":" + std::to_string(kProtocolVersion) +
                    ",\"cmd\":\"session_record\"" + fields + "}", reply, error,
                    kDaemonJobStartTimeoutMs)) {
                setStatus(status_text::savedSessionError.key + error, PulseEvent::Error);
                return;
            }
            if (jsonGetString(reply, "status") != "done") {
                setStatus(status_text::savedSessionError.key + jsonGetString(reply, "message"), PulseEvent::Error);
                return;
            }
            if (jsonGetString(reply, "message") == "unreadable")
                which = Pending::Restore;
            if (jsonGetString(reply, "message") == "available") {
#ifdef _WIN32
                const bool spanish = readConfigString("language") == "es";
                const int choice = showMessageBox(
                    GetForegroundWindow(),
                    spanish
                    ? L"Hay un flujo guardado para este nodo.\n\n"
                      L"S\u00ed: Restaurar el flujo guardado.\n"
                      L"No: Empezar de cero.\n"
                      L"Cancelar: No abrir GenPulse."
                    : L"A saved workflow exists for this node.\n\n"
                    L"Yes: Restore the saved workflow.\n"
                    L"No: Start fresh.\n"
                    L"Cancel: Do not open GenPulse.",
                    L"GenPulse session", MB_YESNOCANCEL | MB_ICONQUESTION);
                if (choice == IDCANCEL || choice == 0) {
                    queuePulse(PulseEvent::Cancel);
                    return;
                }
                if (choice == IDYES) which = Pending::Restore;
#else
                setStatus(status_text::chooseWorkflowUnsupported.key, PulseEvent::Error);
                return;
#endif
            }
        }
    }
    std::string scriptName;
    if (nodeScriptName_) nodeScriptName_->getValue(scriptName);
    if (!hostIsFusion()) installNatronReadHook();
    if (!hostIsFusion() && requestNatronInputState(liveSessionNonce_, scriptName, time, time, inputStateRequest_)) {
        inputStateCommand_ = which;
        inputStateOnlySlot_ = onlySlot;
        inputStateStarted_ = std::chrono::steady_clock::now();
        ensureStatusTimer();
        setStatus(status_text::checkingMetadata.key);
        return;
    }
    continueCommand(which, time, onlySlot);
}

void ComfyNodeEffect::finishInputState() {
    std::lock_guard<std::recursive_mutex> stateLock(inputStateMutex_);
    if (inputStateRequest_.empty()) return;
    std::string state, message;
    const bool ready = natronRequestAcknowledgement(
        "input_state", liveSessionNonce_, inputStateRequest_, state, message);
    if (!ready && std::chrono::steady_clock::now() - inputStateStarted_ < std::chrono::seconds(5))
        return;
    cancelNatronRequest("input_state", liveSessionNonce_, inputStateRequest_);
    inputStateRequest_.clear();
    if (!deferredJson_.empty()) {
        const auto json = std::move(deferredJson_);
        const auto key = std::move(deferredKey_);
        deferredJson_.clear();
        deferredKey_.clear();
        const bool unchanged = ready && state == "ok" && message == inputState_;
        const auto identity = inputState_;
        inputState_.clear();
        exportMask_.store(UINT64_MAX);
        if (!unchanged) {
            setStatus(status_text::inputsChanged.key, PulseEvent::Error);
            return;
        }
        submitJob(json.substr(0, json.size() - 1) + ",\"input_identity\":" + identity +
                  ",\"only_slot\":" + std::to_string(inputStateOnlySlot_) + "}", key);
        return;
    }
    const auto which = inputStateCommand_;
    inputStateCommand_ = Pending::None;
    if (ready && state == "ok" && message.size() >= 2 && message.front() == '{') {
        inputState_ = message;
        std::string reply, error;
        bool running = false;
        if (!daemonIsRunning(running, error) || (!running && !startDaemon(error)) ||
            !DaemonClient::instance().request(
                "{\"v\":2,\"cmd\":\"input_cache\",\"input_identity\":" + inputState_ +
                ",\"only_slot\":" + std::to_string(inputStateOnlySlot_) +
                sessionRecordFields() + "}", reply, error, kDaemonJobStartTimeoutMs)) {
            inputState_.clear();
            setStatus(status_text::inputCacheUnavailable.key + error, PulseEvent::Error);
        } else if (jsonGetString(reply, "status") == "done" &&
                   reply.find("\"missing_slots\"") != std::string::npos) {
            const auto missing = jsonGetString(reply, "missing_slots");
            uint64_t mask = 0;
            for (int i = 1; i <= kMaxImageInputs; ++i)
                if (missing.find("|Source" + std::to_string(i) + "|") != std::string::npos)
                    mask |= uint64_t{1} << (i - 1);
            exportMask_.store(mask);
        } else {
            setStatus(status_text::inputCacheUnavailable.key + jsonGetString(reply, "message"), PulseEvent::Error);
        }
    } else {
        setStatus(status_text::inputIdentityUnavailable.key + message, PulseEvent::Error);
    }
    if (exportMask_.load() == 0) {
        std::string json, error;
        Hasher hasher;
        hasher.str(newSessionId());
        const std::string key = toHex(hasher.value());
        if (!assembleExportJson(commandName(which), key, json, error, inputStateOnlySlot_)) {
            setStatus(std::string(status_text::errorPrefix.key) + error, PulseEvent::Error);
            return;
        }
        beginJob(json, key);
        return;
    }
    continueCommand(which, captureTime_.load(), inputStateOnlySlot_);
}

void ComfyNodeEffect::continueCommand(Pending which, double time, int onlySlot) {
    pendingSlotIndex_.store(onlySlot);
    if (onlySlot > 0 && !isConnectedSlot(onlySlot)) {
        pendingSlotIndex_.store(0);
        setStatus(status_text::connectInput.key + imageClipName(onlySlot) +
                  localizedStatus(status_text::connectBeforeUpdating.key, readConfigString("language") == "es"),
                  PulseEvent::Error);
        return;
    }
    // Resolve can deadlock when clipGetImage is called from a button callback.
    if (hostIsFusion()) {
        bool connected = false;
        for (int i = 1; i <= hostImageInputLimit(); ++i)
            connected = connected || (exportSlotSelected(i, onlySlot) && isConnectedSlot(i));
        if (which == Pending::Update && !connected) {
            pendingSlotIndex_.store(0);
            setStatus(status_text::connectImage.key, PulseEvent::Error);
            return;
        }
        if (connected) {
            if (!fusionCaptureRequest_ || !fusionCaptureAck_) {
                pendingSlotIndex_.store(0);
                setStatus(readConfigString("language") == "es"
                    ? u8"Los parámetros del hook del visor de Fusion no están disponibles."
                    : "Fusion viewer hook parameters are unavailable.", PulseEvent::Error);
                return;
            }
            const bool sequence = selectedSequenceInputConnected(onlySlot);
            std::string error;
            if (!queueFullResExport(error, !sequence)) {
                pendingSlotIndex_.store(0);
                setStatus(std::string(status_text::errorPrefix.key) + error, PulseEvent::Error);
                return;
            }
            if (sequence && !updatePendingFullResCursor(liveSessionNonce_, fullResRequestId_, time)) {
                endFullResCapture();
                setStatus(readConfigString("language") == "es"
                    ? u8"No se pudo iniciar la captura de la secuencia de Fusion."
                    : "Could not start the Fusion sequence capture.", PulseEvent::Error);
                return;
            }
            pending_.store(static_cast<int>(which));
            pendingFusionCaptureId_ = newSessionId();
            fusionCaptureFallbackReported_ = false;
            const std::string path =
                pendingFullResPath(liveSessionNonce_, fullResRequestId_).u8string();
            fusionCaptureRequest_->setValue("{\"id\":" + jsonEscape(pendingFusionCaptureId_) +
                                            ",\"path\":" + jsonEscape(path) + "}");
            const auto now = FusionHookCheck::Clock::now();
            const std::string check = newSessionId();
            fusionHookCheck_.start(check, now);
            if (fusionHookCheckParam_ && timerWindow_)
                fusionHookCheckParam_->setValue("ping:" + check);
            else
                fusionHookCheck_.update("", now + std::chrono::seconds(2));
            warmComfy(liveSessionId());
            ensureStatusTimer();
            setStatus(status_text::waitingHost.key);
            bumpRefreshCounter();
            return;
        }
    }
    if (selectedSequenceInputConnected(onlySlot)) {
        warmComfy(liveSessionId());
        ensureStatusTimer();
        const SequenceRange sequence = sequenceRange();
        const long sequenceFrames = std::max(
            1L, static_cast<long>(std::lround(sequence.last - sequence.first + 1.0)));
        setStatus(status_text::fullResFrame.key + std::string("0/") + std::to_string(sequenceFrames) + "...");
        std::string fallbackReason;
        installNatronReadHook();
        const bool sliced = hostIsNuke()
            ? nukeSliceReady_ && nukeSliceReady_->getValue()
            : natronHookAlive();
        if (sliced ? beginSlicedCapture(which, onlySlot, fallbackReason)
                   : captureSequenceFromButton(which, onlySlot, fallbackReason))
            return;
        if (sliced && hostIsNuke() && captureSequenceFromButton(which, onlySlot, fallbackReason))
            return;
        fallBackToRenderCapture(which, onlySlot, fallbackReason);
        return;
    }
    GatheredInputs gathered = gatherInputs(time, onlySlot, true);
    if (which == Pending::Send && !gathered.anyConnected)
        which = Pending::Open;
    const bool needsImages = which == Pending::Update;
    if ((which == Pending::Open || which == Pending::Send || which == Pending::Restore) && !gathered.anyConnected)
        gathered.hostRefused = false;
    if (needsImages && !gathered.anyConnected && !gathered.hostRefused) {
        setStatus(status_text::connectImage.key, PulseEvent::Error);
        return;
    }
    warmComfy(liveSessionId());
    ensureStatusTimer();
    if (gathered.hostRefused || exportWouldBeHeavy(onlySlot)) {
        pending_.store(static_cast<int>(which));
        if (gathered.hostRefused)
            setStatus(status_text::waitingHost.key);
        else {
            const SequenceRange range = sequenceRange();
            const long frames =
                std::max(1L, static_cast<long>(std::lround(range.last - range.first + 1.0)));
            setStatus(status_text::preparingExport.key + std::to_string(frames) +
                      localizedStatus(status_text::preparingFramesSuffix.key, readConfigString("language") == "es"));
        }
        bumpRefreshCounter();
        return;
    }

    std::string json, key, error;
    if (!exportFrames(commandName(which), time, gathered, json, key, error, onlySlot)) {
        pendingSlotIndex_.store(0);
        setStatus(std::string(status_text::errorPrefix.key) + error, PulseEvent::Error);
        return;
    }
    pendingSlotIndex_.store(0);
    beginJob(json, key);
}

bool ComfyNodeEffect::queryBrowserOpen(bool* answered, bool refresh) {
    if (answered) *answered = false;
    bool running = false;
    std::string error;
    if (!daemonIsRunning(running, error)) return false;
    if (!running) {
        if (answered) *answered = true;
        return false;
    }
    std::string reply;
    std::string sid = liveSessionId();
    if (sid.empty()) sid = kDefaultSessionId;
    const std::string json = "{\"v\":" + std::to_string(kProtocolVersion) +
        ",\"cmd\":\"session\",\"session_id\":" + jsonEscape(sid) +
        (refresh ? ",\"refresh\":true" : "") + "}";
    if (!DaemonClient::instance().request(json, reply, error)) return false;
    if (jsonGetString(reply, "status") != "done") return false;
    const std::string warning = jsonGetString(reply, "warning");
    if (!warning.empty() && warning != recordingWarning_) setStatus(warning);
    recordingWarning_ = warning;
    if (answered) *answered = true;
    return jsonGetString(reply, "message") == "open";
}

void ComfyNodeEffect::syncButtons(bool refresh) {
    if (!openSendButton_ || !updateButton_) return;
    bool any = false;
    for (OFX::Clip* clip : srcClips_) {
        if (clip && clip->isConnected()) {
            any = true;
            break;
        }
    }
    bool open = browserOpenCached_;
    if (!jobInFlight_.load()) {
        bool answered = false;
        const bool isOpen = queryBrowserOpen(&answered, refresh);
        // A busy bridge that misses the question must not turn the buttons off.
        if (answered) open = isOpen;
    }
    openSendButton_->setEnabled(!open);
    updateButton_->setEnabled(open && any);
    browserOpenCached_ = open;
    syncInputModeVisibility();
}

void ComfyNodeEffect::doRefresh(bool updatePulse) {
    flushStatus();
    std::string rawStatus;
    StatusKind rawKind = StatusKind::Other;
    const auto setRefreshStatus = [this, &rawStatus](const std::string& text) {
        rawStatus = text;
        setStatus(text);
    };
    std::string healthError;
    const auto health = queryComfyHealth(healthError);
    std::optional<PulseEvent> outcome;
    bool answered = false;
    const bool open = queryBrowserOpen(&answered, true);
    if (answered) browserOpenCached_ = open;
    std::string key;
    { std::lock_guard<std::mutex> lock(keyMutex_); key = lastKey_; }

    if (!answered) {
        setRefreshStatus(status_text::workflowUnavailable.key);
        outcome = PulseEvent::Error;
    } else if (!open) {
        setRefreshStatus(status_text::workflowClosed.key);
    } else if (key.empty()) {
        setRefreshStatus(status_text::workflowOpen.key);
    } else {
        bool running = false;
        std::string error;
        if (!daemonIsRunning(running, error)) {
            setRefreshStatus(std::string(status_text::errorPrefix.key) + error);
            outcome = PulseEvent::Error;
        } else if (!running) {
            setRefreshStatus(status_text::bridgeStopped.key);
        } else {
            std::string reply;
            const std::string json = "{\"v\":" + std::to_string(kProtocolVersion) +
                                     ",\"cmd\":\"status\",\"key\":" + jsonEscape(key) + "}";
            if (DaemonClient::instance().request(json, reply, error)) {
                const std::string state = jsonGetString(reply, "status");
                const std::string msg = jsonGetString(reply, "message");
                if (state == "done" && (!jsonGetString(reply, "saved_dir").empty() ||
                                        jsonGetString(reply, "message_code") == "job.result_exists"))
                    rawKind = StatusKind::SavedResult;
                if (state == "error") {
                    setRefreshStatus(std::string(status_text::errorPrefix.key) + (msg.empty() ? status_text::jobFailedDetail.key : msg));
                    outcome = PulseEvent::Error;
                }
                else if (!msg.empty()) setRefreshStatus(msg);
                else setRefreshStatus(state.empty() ? status_text::unknownReply.key : state);
            } else {
                setRefreshStatus(std::string(status_text::errorPrefix.key) + error);
                outcome = PulseEvent::Error;
            }
        }
    }
    if (answered && open && !recordingWarning_.empty() &&
        getString(status_).find(recordingWarning_) == std::string::npos)
        setRefreshStatus(rawStatus + ". " + recordingWarning_);
    if (health == ComfyHealth::Unknown) {
        setRefreshStatus(rawStatus + ". " + status_text::healthUnavailable.key + healthError);
        outcome = PulseEvent::Error;
    }
    if (updatePulse) {
        if (health == ComfyHealth::Reachable) queuePulse(PulseEvent::Connected);
        if (outcome) queuePulse(*outcome);
        else if (answered && health == ComfyHealth::Reachable) queuePulse(PulseEvent::Success);
        if (health == ComfyHealth::Unreachable) queuePulse(PulseEvent::Disconnected);
    }
    shownStatus_ = rawStatus;
    shownStatusKind_ = rawKind == StatusKind::Other ? statusKindFromCode(rawStatus) : rawKind;
    {
        std::lock_guard<std::mutex> lock(slot_->mu);
        slot_->text = shownStatus_;
        slot_->kind = shownStatusKind_;
    }
    setStatus(shownStatus_);
    bumpRefreshCounter();
    syncButtons();
}

void ComfyNodeEffect::doStopProcesses() {
    std::lock_guard<std::recursive_mutex> stateLock(inputStateMutex_);
    if (hostIsNuke() && sliceRunning_) {
        setStatus(readConfigString("language") == "es"
            ? u8"Espera a que termine el fotograma actual."
            : "Wait for the current frame to finish.");
        return;
    }
    if (!inputStateRequest_.empty())
        cancelNatronRequest("input_state", liveSessionNonce_, inputStateRequest_);
    inputStateRequest_.clear();
    inputState_.clear();
    deferredJson_.clear();
    deferredKey_.clear();
    inputStateCommand_ = Pending::None;
    exportMask_.store(UINT64_MAX);
    if (slice_.active) {
        clearSliceRequest();
        slice_ = SliceJob{};
        sequenceCapture_ = {};
    }
    pending_.store(static_cast<int>(Pending::None));
    pendingSlotIndex_.store(0);
    pendingFusionCaptureId_.clear();
    if (hostIsFusion() && fusionCaptureRequest_) fusionCaptureRequest_->setValue("");
    zoomBlocked_ = false;
    if (!fullResRequestId_.empty()) {
        clearPendingFullRes(liveSessionNonce_, fullResRequestId_);
        clearNatronRequestAcknowledgement("fullres", liveSessionNonce_, fullResRequestId_);
        fullResRequestId_.clear();
    }
    if (!pendingReadRequestId_.empty()) {
        cancelNatronRequest("read", liveSessionNonce_, pendingReadRequestId_);
        pendingReadRequestId_.clear();
    }
    jobInFlight_.store(false);

    ensureStatusTimer();
    const int generation = slot_->generation.fetch_add(1) + 1;
    setStatus(status_text::stopping.key);
    if (worker_.joinable()) worker_.detach();
    auto slot = slot_;
    worker_ = std::thread([slot, generation] {
        std::string error;
        bool running = false;
        if (!daemonIsRunning(running, error)) {
            publishFailure(slot, generation, std::string(status_text::errorPrefix.key) + error);
            return;
        }
        if (!running) {
            publish(slot, generation, status_text::stoppedExport.key, true, true, PulseEvent::Success);
            return;
        }
        const std::string request = "{\"v\":" + std::to_string(kProtocolVersion) +
            ",\"cmd\":\"stop\"}";
        std::string reply;
        if (!DaemonClient::instance().request(request, reply, error, kDaemonJobStartTimeoutMs)) {
            publishFailure(slot, generation, std::string(status_text::errorPrefix.key) + error);
            return;
        }
        const std::string state = jsonGetString(reply, "status");
        const std::string message = jsonGetString(reply, "message");
        if (state != "done") {
            publishFailure(slot, generation,
                           std::string(status_text::errorPrefix.key) +
                           (message.empty() ? status_text::stopFailedDetail.key : message));
            return;
        }
        publish(slot, generation, message.empty() ? status_text::stoppedJobs.key : message,
                true, true, PulseEvent::Success);
    });
}

void ComfyNodeEffect::queuePulse(PulseEvent event) {
    if (!slot_) return;
    std::lock_guard<std::mutex> lock(slot_->mu);
    slot_->pulseEvents.push_back(event);
}

void ComfyNodeEffect::setStatus(const std::string& text, std::optional<PulseEvent> event) {
    const bool spanish = readConfigString("language") == "es";
    std::string display = localizedStatus(text, spanish);
    if (hostIsFusion()) {
        lastStatusText_ = text;
        if (fusionHookCheck_.unresponsive()) {
            display += spanish
                ? u8" | Hook de Fusion sin respuesta: ejecuta Workspace > Scripts > GenPulse > genpulse_fusion."
                : " | Fusion hook not responding: run Workspace > Scripts > GenPulse > genpulse_fusion.";
        }
    }
    status_->setValue(display);
    if (event) queuePulse(*event);
}

void ComfyNodeEffect::bumpRefreshCounter() {
    refreshCounter_->setValue(refreshCounter_->getValue() + 1);
}

std::string ComfyNodeEffect::currentLabel() const {
    std::string scriptName;
    if (nodeScriptName_) nodeScriptName_->getValue(scriptName);
    if (!scriptName.empty()) return scriptName;
    return instanceLabel_.empty() ? "GenPulse" : instanceLabel_;
}

std::string ComfyNodeEffect::liveSessionId() const {
    const std::string sid = getString(sessionId_);
    return sid.empty() ? liveSessionNonce_ : sid + "-" + liveSessionNonce_;
}

std::string ComfyNodeEffect::sessionRecordFields() const {
    const auto project = hostProjectFile(*this);
    if (project.empty()) return {};
    return ",\"project_path\":" + jsonEscape(project.u8string()) +
        ",\"node_id\":" + jsonEscape(getString(sessionId_));
}

void ComfyNodeEffect::ensureSessionId() {
    if (!sessionId_) return;
    std::lock_guard<std::mutex> lock(gSessionOwnersMutex);
    std::string sid = getString(sessionId_);
    const auto owner = gSessionOwners.find(sid);
    if (!sid.empty() && (owner == gSessionOwners.end() || owner->second == this)) {
        gSessionOwners[sid] = this;
        return;
    }
    do {
        sid = newSessionId();
    } while (gSessionOwners.find(sid) != gSessionOwners.end());
    sessionId_->setValue(sid);
    gSessionOwners[sid] = this;
    {
        std::lock_guard<std::mutex> keyLock(keyMutex_);
        lastKey_.clear();
    }
}

void ComfyNodeEffect::fillDefaultSaveTo() {
    if (!savedTo_) return;
    const auto dir = hostProjectDirectory(*this);
    if (dir.empty()) return;
    const std::string current = getString(savedTo_);
    if (!saveToIsFallback(current)) return;
    if (current == dir.u8string()) return;
    savedTo_->setValue(dir.u8string());
}

void ComfyNodeEffect::doSaveResult(double time) {
    if (hostIsFusion()) {
        const auto now = FusionHookCheck::Clock::now();
        const std::string id = newSessionId();
        fusionHookCheck_.start(id, now);
        if (fusionHookCheckParam_ && timerWindow_) {
            fusionHookCheckParam_->setValue("ping:" + id);
        } else {
            fusionHookCheck_.update("", now + std::chrono::seconds(2));
        }
    }
    ensureSessionId();
    fillDefaultSaveTo();
    std::string savedToField;
    savedTo_->getValueAtTime(time, savedToField);
    const auto dest = resolveSaveDestRoot(*this, savedToField);
    std::string plateName;
    if (plateName_) plateName_->getValueAtTime(time, plateName);
    if (plateName.empty()) plateName = currentLabel();
    const SequenceRange range = sequenceRange();
    const bool outputIsSequence = effectiveOutputMode() == kOutputModeSequence;
    const std::string outputSpec = outputIsSequence
        ? "{\"kind\":\"sequence\",\"first\":" + jsonNumber(range.first) +
            ",\"last\":" + jsonNumber(range.last) +
            ",\"start_number\":" + std::to_string(range.startNumber) +
            ",\"padding\":" + std::to_string(range.padding) + "}"
        : "{\"kind\":\"image\"}";
    std::string sessionId = liveSessionId();
    if (sessionId.empty()) sessionId = kDefaultSessionId;
    const std::string key = newSessionId();
    const std::string json = "{\"v\":" + std::to_string(kProtocolVersion) +
        ",\"cmd\":\"save_result\",\"key\":" + jsonEscape(key) +
        ",\"dest_root\":" + jsonEscape(dest.u8string()) +
        ",\"plate_name\":" + jsonEscape(plateName) +
        ",\"session_id\":" + jsonEscape(sessionId) +
        ",\"instance_label\":" + jsonEscape(currentLabel()) +
        sessionRecordFields() +
        ",\"output_spec\":" + outputSpec + "}";
    beginJob(json, key);
}

void ComfyNodeEffect::doOpenSaveFolder(double time) {
    fillDefaultSaveTo();
    std::string field;
    if (savedTo_) savedTo_->getValueAtTime(time, field);
    std::error_code ec;
    std::filesystem::path dir = std::filesystem::u8path(field);
    if (field.empty() || dir.parent_path().filename() != "GenPulse_Results" ||
        !std::filesystem::is_directory(dir, ec)) {
        dir = resolveSaveDestRoot(*this, field) / "GenPulse_Results";
        std::string plateName;
        if (plateName_) plateName_->getValueAtTime(time, plateName);
        if (plateName.empty()) plateName = currentLabel();
        if (!plateName.empty())
            dir /= std::filesystem::u8path(plateName);
        std::filesystem::create_directories(dir, ec);
    }
    if (dir.empty() || !std::filesystem::exists(dir, ec)) {
        setStatus(status_text::openSaveFailed.key, PulseEvent::Error);
        return;
    }
#ifdef _WIN32
    if (reinterpret_cast<INT_PTR>(ShellExecuteW(nullptr, L"explore", dir.wstring().c_str(),
                                                nullptr, nullptr, SW_SHOWNORMAL)) <= 32) {
        setStatus(status_text::openSaveFailed.key, PulseEvent::Error);
        return;
    }
#endif
    setStatus(status_text::opened.key + dir.u8string(), PulseEvent::Success);
}

void ComfyNodeEffect::reportUiError(const std::string& message) {
    setStatus(message, PulseEvent::Error);
    sendMessage(OFX::Message::eMessageError, "genpulseUiError", message);
}

void ComfyNodeEffect::doOpenComfyFolder(bool output) {
    const bool spanish = readConfigString("language") == "es";
    const auto root = comfyRoot();
    const auto dir = root.empty() ? std::filesystem::path{} : root / (output ? "output" : "input");
    std::error_code ec;
    if (dir.empty() || !std::filesystem::is_directory(dir, ec)) {
        reportUiError(spanish ? u8"Error: la carpeta de GenPulse no existe o no está disponible"
                              : "Error: the GenPulse folder does not exist or is unavailable");
        return;
    }
#ifdef _WIN32
    if (reinterpret_cast<INT_PTR>(ShellExecuteW(nullptr, L"open", dir.wstring().c_str(),
                                                nullptr, nullptr, SW_SHOWNORMAL)) <= 32) {
        reportUiError(spanish ? u8"Error: no se pudo abrir la carpeta de GenPulse"
                              : "Error: could not open the GenPulse folder");
        return;
    }
    setStatus(status_text::comfyFolderOpened.key, PulseEvent::Success);
#else
    reportUiError(spanish ? u8"Error: abrir carpetas no está disponible en esta plataforma"
                          : "Error: opening folders is unavailable on this platform");
#endif
}

void ComfyNodeEffect::doOpenLink(const wchar_t* url) {
#ifdef _WIN32
    if (reinterpret_cast<INT_PTR>(ShellExecuteW(nullptr, L"open", url, nullptr, nullptr,
                                                SW_SHOWNORMAL)) > 32) {
        queuePulse(PulseEvent::Success);
        return;
    }
#else
    (void)url;
#endif
    reportUiError(readConfigString("language") == "es" ? u8"Error: no se pudo abrir el enlace"
                                                      : "Error: could not open the link");
}

void ComfyNodeEffect::refreshUpdateNotice() {
    if (!updateNotice_) return;
    const UpdateResult result = updateCheckResult();
    // Natron renders label values as Qt rich text; other hosts get plain text.
    const bool richText = OFX::getImageEffectHostDescription()->hostLabel == "Natron";
    const std::string text = updateNoticeText(result, updateSpanish_, richText);
    if (text != shownUpdateNotice_) {
        updateNotice_->setValue(text);
        shownUpdateNotice_ = text;
    }
}

void ComfyNodeEffect::doClose() {
    ensureSessionId();
    bool running = false;
    std::string error;
    if (!daemonIsRunning(running, error)) {
        setStatus(std::string(status_text::errorPrefix.key) + error, PulseEvent::Error);
        return;
    }
    if (!running && !startDaemon(error)) {
        setStatus(std::string(status_text::errorPrefix.key) + error, PulseEvent::Error);
        return;
    }
    const bool nuke = hostIsNuke();
    doRefresh(!nuke);
    if (nuke) queuePulse(PulseEvent::Disconnected);
    setStatus(status_text::closing.key);
    std::string sid = liveSessionId();
    if (sid.empty()) sid = kDefaultSessionId;
    Hasher hasher;
    hasher.str(newSessionId());
    const std::string key = toHex(hasher.value());
    const std::string json = "{\"v\":" + std::to_string(kProtocolVersion) +
        ",\"cmd\":\"close\",\"key\":" + jsonEscape(key) +
        ",\"session_id\":" + jsonEscape(sid) + "}";
    submitJob(json, key);
}

void ComfyNodeEffect::doSettings() {
    std::string error;
    if (!editSettings(error)) {
        if (!error.empty()) setStatus(std::string(status_text::errorPrefix.key) + error, PulseEvent::Error);
        return;
    }
    setStatus(status_text::settingsSaved.key, PulseEvent::Success);
}

void ComfyNodeEffect::changedParam(const OFX::InstanceChangedArgs& args, const std::string& name) {
    if (hostIsNuke() && (name == kParamNukeReadRequest || name == kParamNukeReadAck ||
                         name == kParamNukeSliceReady || name == kParamNukeSliceRequest ||
                         name == kParamNukeSliceAck ||
                         name == kParamPulseBusy || name == kParamPulseTick ||
                         name == kParamPulseFrame || name == kParamPulse)) return;
    // Triggered from Python, so the change reason is not necessarily a user edit.
    if (name == kParamCaptureSlice) {
        doCaptureSlice();
        return;
    }
    if (args.reason != OFX::eChangeUserEdit) return;
    if (hostIsFusion() && (name == kParamSeqFirst || name == kParamSeqLast)) {
        OFX::DoubleParam* param = name == kParamSeqFirst ? seqFirst_ : seqLast_;
        if (param) {
            double value = 0;
            param->getValue(value);
            const double wholeFrame = sequenceFrameValue(value, true);
            if (std::isfinite(value) && value != wholeFrame) param->setValue(wholeFrame);
        }
        return;
    }
    struct PulseBusyGuard {
        OFX::BooleanParam* param;
        unsigned& depth;
        PulseBusyGuard(OFX::BooleanParam* p, unsigned& d) : param(p), depth(d) {
            if (depth++ == 0 && param) param->setValue(true);
        }
        ~PulseBusyGuard() {
            if (depth == 1 && param) param->setValue(false);
            --depth;
        }
    } busyGuard(pulseBusy_, pulseCallbackDepth_);
    if (name == kParamSettings)     doSettings();
    else if (name == kParamGithubLink) doOpenLink(L"https://github.com/burpeando/GenPulseOFX");
    else if (name == kParamWebsiteLink) doOpenLink(L"https://www.burp.studio");
    else if (name == kParamTutorialLink) doOpenLink(L"https://www.youtube.com/playlist?list=PLa67I2yVh8bw");
    else if (name == kParamReleasesLink) doOpenLink(L"https://github.com/burpeando/GenPulseOFX/releases");
    else if (name == kParamComfyInputs) doOpenComfyFolder(false);
    else if (name == kParamComfyOutputs) doOpenComfyFolder(true);
    else if (name == kParamSend) {
        queuePulse(PulseEvent::Opening);
        flushPulse();
        doCommand(Pending::Send, args.time);
    }
    else if (name == kParamUpdate)  doCommand(Pending::Update, args.time);
    else if (name.rfind("updateInput", 0) == 0) {
        for (int i = 1; i <= kMaxImageInputs; ++i) {
            if (name == inputUpdateParamName(i)) {
                doCommand(Pending::Update, args.time, i);
                return;
            }
        }
    } else if (name == kParamStop) doStopProcesses();
    else if (name == kParamRefresh) doRefresh();
    else if (name == kParamClose)   doClose();
    else if (name == kParamSaveResult) doSaveResult(args.time);
    else if (name == kParamOpenSavedFolder) doOpenSaveFolder(args.time);
    else if (name == kParamUseProjectRange) applyProjectSequenceRange();
    else if (name == kParamOutputMode) {
        outputModeAuto_ = false;
        bumpRefreshCounter();
    } else if (name.rfind("inputMode", 0) == 0) {
        syncOutputModeUi();
        syncInputModeVisibility();
        bumpRefreshCounter();
    }
}

void ComfyNodeEffect::changedClip(const OFX::InstanceChangedArgs& args, const std::string& /*clipName*/) {
    syncInputModeVisibility();
    if (args.reason != OFX::eChangeUserEdit) return;
    syncOutputModeUi();
    syncButtons();
}

ComfyNodeFactory::ComfyNodeFactory()
    : OFX::PluginFactoryHelper<ComfyNodeFactory>(kPluginId, kVersionMajor, kVersionMinor) {}

void ComfyNodeFactory::unload() {
    finishUpdateCheck();
#ifdef _WIN32
    if (HMODULE module = pluginModule())
        UnregisterClassW(kStatusWindowClass, module);
#endif
}

void ComfyNodeFactory::describe(OFX::ImageEffectDescriptor& desc) {
    desc.setLabels(kPluginLabel, kPluginShortLabel, kPluginLabel);
    desc.setPluginGrouping(kPluginGrouping);
    const bool spanish = readConfigString("language") == "es";
    desc.setPluginDescription(hostIsFusion()
        ? (spanish
            ? u8"Abre GenPulse y, si hay imágenes conectadas, las carga allí. Después, «Guardar resultado» copia el resultado y el flujo de trabajo completados e inserta un nodo MediaIn de Fusion mediante el hook de DaVinci Resolve."
            : "Opens GenPulse with connected images. Save result copies the completed output and workflow, then inserts a Fusion MediaIn node through the DaVinci Resolve hook.")
        : (spanish
        ? u8"Abre GenPulse y, si hay imágenes conectadas, las carga allí. Crea y ejecuta el flujo de trabajo en esa ventana; después, «Guardar resultado» copia el resultado y el flujo completados e inserta un nodo Read de Natron. Abrir en Comfy inicia GenPulse si es necesario; guardar un resultado no lo inicia."
        : "Opens GenPulse and, when images are connected, loads each one there. "
          "Build and run the workflow in that window, then Save result copies the "
          "completed output and workflow and inserts a Natron Read node. Open in Comfy "
          "starts GenPulse if needed; Save result never starts GenPulse."));

    desc.addSupportedContext(OFX::eContextGeneral);
    desc.addSupportedBitDepth(OFX::eBitDepthFloat);

    desc.setSingleInstance(false);
    desc.setHostFrameThreading(false);
    desc.setSupportsMultiResolution(true);
    desc.setSupportsTiles(false);
    desc.setTemporalClipAccess(true);
    desc.setRenderTwiceAlways(false);
    desc.setSupportsMultipleClipPARs(true);
    desc.setRenderThreadSafety(OFX::eRenderInstanceSafe);
}

namespace {

OFX::StringParamDescriptor* definePulse(OFX::ImageEffectDescriptor& desc, bool spanish) {
    auto* pulse = desc.defineStringParam(kParamPulse);
    pulse->setLabel(spanish ? "Pulso" : "Pulse");
    pulse->setHint(hostIsNuke()
        ? (spanish ? u8"Estado de GenPulse. Para animarlo, instala el hook de Nuke indicado en el README."
                   : "GenPulse status. Animation requires the Nuke hook described in the README.")
        : (spanish ? u8"Estado de conexión y operaciones de GenPulse."
                   : "GenPulse connection and operation status."));
    pulse->setStringType(hostIsFusion() ? OFX::eStringTypeMultiLine : OFX::eStringTypeLabel);
    if (hostIsFusion()) pulse->setEnabled(false);
    EcgPulse initial(pulseLayoutForHost());
    const std::string frame = initial.frame(EcgPulse::Time{});
    pulse->setDefault(pulseLabelForHost(frame));
    pulse->setAnimates(false);
    pulse->setEvaluateOnChange(false);
    pulse->setIsPersistant(false);
    pulse->setCanUndo(false);
    return pulse;
}

void describeNatronParameters(OFX::ImageEffectDescriptor& desc) {
    const bool spanish = readConfigString("language") == "es";
    const auto tr = [spanish](const char* en, const char* es) { return spanish ? es : en; };
    const auto* host = OFX::getImageEffectHostDescription();
    const bool resolve = host && isResolveHost(host->hostName);

    OFX::PageParamDescriptor* page = desc.definePageParam("Controls");
    page->setLabel(tr("Controls", "Controles"));
    OFX::PageParamDescriptor* settingsPage = desc.definePageParam("comfyBridgeSettingsPage");
    settingsPage->setLabel(tr("Settings", u8"Configuración"));
    OFX::PageParamDescriptor* debugPage = desc.definePageParam("comfyBridgeDebugPage");
    debugPage->setLabel(tr("Debug", u8"Depuración"));
    desc.setPageParamOrder(*page);
    desc.setPageParamOrder(*settingsPage);
    desc.setPageParamOrder(*debugPage);

    OFX::GroupParamDescriptor* controlsGroup = nullptr;
    OFX::GroupParamDescriptor* settingsGroup = nullptr;
    OFX::GroupParamDescriptor* debugGroup = nullptr;
    if (resolve) {
        controlsGroup = desc.defineGroupParam("fusionControlsGroup");
        controlsGroup->setLabel(tr("Controls", "Controles"));
        controlsGroup->setOpen(true);
        settingsGroup = desc.defineGroupParam("fusionSettingsGroup");
        settingsGroup->setLabel(tr("Settings", u8"Configuración"));
        settingsGroup->setOpen(false);
        debugGroup = desc.defineGroupParam("fusionDebugGroup");
        debugGroup->setLabel(tr("Debug", u8"Depuración"));
        debugGroup->setOpen(false);
    }

    auto put = [&](OFX::PageParamDescriptor* target, OFX::ParamDescriptor* param) {
        if (resolve) {
            OFX::GroupParamDescriptor* parent = target == page ? controlsGroup :
                target == settingsPage ? settingsGroup : debugGroup;
            param->setParent(*parent);
        }
        target->addChild(*param);
    };
    auto add = [&](OFX::ParamDescriptor* param) { put(page, param); };
    auto continueOnSameLine = [](OFX::ParamDescriptor* param) {
        param->getPropertySet().propSetInt("OfxParamPropLayoutHint", 2, false);
    };
    auto label = [&](OFX::PageParamDescriptor* target, const char* name, const std::string& value,
                     const char* fusionCaption = "") {
        auto* p = desc.defineStringParam(name);
        p->setLabel(resolve && fusionCaption[0] ? fusionCaption : " ");
        p->setStringType(resolve && fusionCaption[0]
            ? OFX::eStringTypeSingleLine : OFX::eStringTypeLabel);
        if (resolve && fusionCaption[0]) p->setEnabled(false);
        p->setDefault(value);
        p->setAnimates(false);
        p->setEvaluateOnChange(false);
        p->getPropertySet().propSetInt(kOfxParamPropPersistant, 0, 0);
        put(target, p);
        return p;
    };

    OFX::PushButtonParamDescriptor* settings = desc.definePushButtonParam(kParamSettings);
    settings->setLabel(tr("Settings", u8"Configuraci\u00f3n"));
    settings->setHint(tr("Choose the GenPulse folder. Python and the bridge location are filled in. Saved once on this computer.",
                         u8"Elige la carpeta de GenPulse. Las ubicaciones de Python y del puente se completan automáticamente. La configuración se guarda en este equipo."));
    put(settingsPage, settings);

    label(settingsPage, "controlsSpaceBeforeNames", " ");
    OFX::BooleanParamDescriptor* displayInputNames = desc.defineBooleanParam(kParamDisplayInputNames);
    displayInputNames->setLabel(tr("Display input names", u8"Mostrar nombres de inputs"));
    displayInputNames->setHint(tr("Show each input slot name on the contact sheet preview.",
                                  u8"Mostrar el nombre de cada entrada en la vista previa."));
    displayInputNames->setDefault(true);
    displayInputNames->setAnimates(false);
    put(settingsPage, displayInputNames);

    label(settingsPage, "settingsSpaceBeforeTutorialsOne", " ");
    label(settingsPage, "settingsSpaceBeforeTutorialsTwo", " ");
    auto link = [&](const char* name, const char* label, const char* hint) {
        auto* button = desc.definePushButtonParam(name);
        button->setLabel(label);
        button->setHint(hint);
        put(settingsPage, button);
        return button;
    };
    auto* tutorials = link(kParamTutorialLink, tr("Tutorials", "Tutoriales"),
                           tr("Open the GenPulse tutorial playlist.", "Abrir la lista de tutoriales de GenPulse."));
    continueOnSameLine(tutorials);
    link(kParamReleasesLink, tr("Download update", u8"Descargar actualización"),
         tr("Open the releases page to download an update manually.",
            u8"Abrir la página de versiones para descargar una actualización manualmente."));
    auto* notice = label(settingsPage, kParamUpdateNotice,
                         tr("Checking for updates...", u8"Buscando actualizaciones..."),
                         tr("Update status", u8"Estado de actualización"));
    notice->setHint(tr("Availability of a newer published plugin version.",
                       u8"Disponibilidad de una versión más reciente del plugin."));
    label(settingsPage, "settingsSpaceBeforeCredits", " ");

    label(settingsPage, "pluginVersion", std::string(tr("GenPulse ", u8"Versión: ")) + installedVersion(),
          tr("Version", u8"Versión"));
    label(settingsPage, "pluginCredit", tr("Created by Mildred", "Creado por Mildred"),
          tr("Credits", u8"Créditos"));

    auto folder = [&](const char* name, const char* label, const char* hint) {
        auto* button = desc.definePushButtonParam(name);
        button->setLabel(label);
        button->setHint(hint);
        put(debugPage, button);
        return button;
    };
    auto* inputsFolder = folder(kParamComfyInputs, tr("ComfyUI Inputs", u8"Entradas de ComfyUI"),
                                tr("Open the configured ComfyUI input folder.", u8"Abrir la carpeta de entradas de ComfyUI configurada."));
    continueOnSameLine(inputsFolder);
    folder(kParamComfyOutputs, tr("ComfyUI Outputs", u8"Salidas de ComfyUI"),
           tr("Open the configured ComfyUI output folder.", u8"Abrir la carpeta de salidas de ComfyUI configurada."));

    label(page, "controlsSpaceBeforeOutputMode", " ");
    OFX::ChoiceParamDescriptor* outMode = desc.defineChoiceParam(kParamOutputMode);
    outMode->setLabel(tr("Output", "Output"));
    outMode->setHint(tr("Choose whether the workflow output is an image or a sequence.", u8"Elige si el resultado del flujo es una imagen o una secuencia."));
    outMode->appendOption("Image", tr("Single EXR image (ACES IO)", u8"Imagen EXR individual (ACES IO)"));
    outMode->appendOption("Sequence", tr("EXR sequence", u8"Secuencia EXR"));
    outMode->setDefault(kOutputModeImage);
    add(outMode);
    label(page, "controlsSpaceAfterOutputMode", " ")->setIsSecret(resolve);

    OFX::GroupParamDescriptor* inputModes = desc.defineGroupParam(kParamInputModesGroup);
    inputModes->setLabel(tr("Per-input mode", u8"Modo por input"));
    inputModes->setOpen(true);
    add(inputModes);

    for (int i = 1; i <= hostImageInputLimit(); ++i) {
        OFX::ChoiceParamDescriptor* mode = desc.defineChoiceParam(inputModeParamName(i));
        mode->setLabel(imageClipName(i));
        mode->setHint(tr("Choose a single frame or a sequence for this input.", u8"Elige un fotograma o una secuencia para esta entrada."));
        mode->appendOption("Image", tr("Single frame at current time", u8"Fotograma actual"));
        mode->appendOption("Sequence", tr("EXR frame range", u8"Rango de fotogramas EXR"));
        mode->setDefault(kInputModeImage);
        mode->setParent(*inputModes);
        continueOnSameLine(mode);
        page->addChild(*mode);

        OFX::PushButtonParamDescriptor* updateInput =
            desc.definePushButtonParam(inputUpdateParamName(i));
        updateInput->setLabel(tr("Update input", u8"Actualizar entrada"));
        updateInput->setHint(spanish ? u8"Actualizar solo " + imageClipName(i) + u8" en la ventana abierta de GenPulse."
                                     : "Upload only " + imageClipName(i) + " into the GenPulse window that is already open.");
        updateInput->setEnabled(false);
        updateInput->setParent(*inputModes);
        page->addChild(*updateInput);
    }

    label(page, "controlsSpaceBeforeSequence", " ")->setIsSecret(resolve);
    label(page, "sequenceCharacteristics", tr("Sequence characteristics:", u8"Características de secuencia:"));

    const char* firstHintEn = "First frame of the range that we will use to send inputs to GenPulse.";
    const char* firstHintEs = u8"Primer fotograma del rango que usaremos para enviar los inputs a GenPulse.";
    const char* lastHintEn = "Last frame of the range that we will use to send inputs to GenPulse.";
    const char* lastHintEs = u8"Último fotograma del rango que usaremos para enviar los inputs a GenPulse.";
    OFX::DoubleParamDescriptor* seqFirst = desc.defineDoubleParam(kParamSeqFirst);
    seqFirst->setLabel(tr("First frame", u8"Primer fotograma"));
    seqFirst->setHint(tr(firstHintEn, firstHintEs));
    seqFirst->setDefault(1);
    if (resolve) {
        seqFirst->setAnimates(false);
        seqFirst->setEvaluateOnChange(false);
        seqFirst->setRange(-1000000000.0, 1000000000.0);
        seqFirst->setDisplayRange(0.0, 100.0);
        seqFirst->setIncrement(1.0);
    }
    continueOnSameLine(seqFirst);
    add(seqFirst);

    OFX::DoubleParamDescriptor* seqLast = desc.defineDoubleParam(kParamSeqLast);
    seqLast->setLabel(tr("Last frame", u8"Último fotograma"));
    seqLast->setHint(tr(lastHintEn, lastHintEs));
    seqLast->setDefault(1);
    if (resolve) {
        seqLast->setAnimates(false);
        seqLast->setEvaluateOnChange(false);
        seqLast->setRange(-1000000000.0, 1000000000.0);
        seqLast->setDisplayRange(0.0, 100.0);
        seqLast->setIncrement(1.0);
    }
    continueOnSameLine(seqLast);
    add(seqLast);
    OFX::PushButtonParamDescriptor* useProject = desc.definePushButtonParam(kParamUseProjectRange);
    useProject->setLabel(tr("Use project range", u8"Usar rango del proyecto"));
    useProject->setHint(tr(
        "Fill sequence first/last from the host project timeline. "
        "If the timeline is unavailable, uses connected input media range.",
        u8"Completa el primer y el último fotograma con la línea de tiempo del proyecto. Si no está disponible, usa el rango del medio de entrada conectado."));
    add(useProject);

    OFX::IntParamDescriptor* seqStart = desc.defineIntParam(kParamSeqStartNumber);
    seqStart->setLabel(tr("EXR start number", u8"N\u00famero inicial EXR"));
    seqStart->setHint(tr("Starting number for exported EXR frames.", u8"Número inicial de los fotogramas EXR exportados."));
    seqStart->setDefault(1001);
    seqStart->setRange(0, 999999);
    seqStart->setIsSecret(true);
    add(seqStart);

    OFX::IntParamDescriptor* seqPad = desc.defineIntParam(kParamSeqPadding);
    seqPad->setLabel(tr("EXR digits", u8"D\u00edgitos EXR"));
    seqPad->setHint(tr("Number of digits in exported EXR frame numbers.", u8"Número de dígitos de los fotogramas EXR exportados."));
    seqPad->setDefault(4);
    seqPad->setRange(1, 8);
    add(seqPad);

    label(page, "controlsSpaceBeforeActions", " ");

    OFX::PushButtonParamDescriptor* captureSlice = desc.definePushButtonParam(kParamCaptureSlice);
    captureSlice->setLabel(tr("Capture slice", u8"Capturar fragmento"));
    captureSlice->setHint(tr("Internal. The Natron hook clicks this to export a sequence a few frames at a time.",
                             u8"Interno. El hook de Natron lo pulsa para exportar la secuencia en fragmentos de unos pocos fotogramas."));
    captureSlice->setIsSecret(true);
    add(captureSlice);

    OFX::PushButtonParamDescriptor* openSend = desc.definePushButtonParam(kParamSend);
    openSend->setLabel(tr("Open in Comfy", u8"Abrir en Comfy"));
    openSend->setHint(tr("Open GenPulse with connected images, or open a starter workflow when no inputs are connected. "
                         "Starts the bridge and GenPulse when they are not already running.",
                         u8"Abre GenPulse con las imágenes conectadas o abre un flujo de trabajo inicial si no hay entradas conectadas. Inicia el puente y GenPulse si aún no están en ejecución."));
    continueOnSameLine(openSend);
    add(openSend);

    OFX::PushButtonParamDescriptor* update = desc.definePushButtonParam(kParamUpdate);
    update->setLabel(tr("Update inputs", u8"Actualizar entradas"));
    update->setHint(tr("Upload the connected images again into the GenPulse window that is already open.",
                       u8"Actualiza las im\u00e1genes conectadas en la ventana abierta de GenPulse."));
    update->setEnabled(false);
    continueOnSameLine(update);
    add(update);

    OFX::PushButtonParamDescriptor* stop = desc.definePushButtonParam(kParamStop);
    stop->setLabel(tr("Stop processes", u8"Detener procesos"));
    stop->setHint(tr("Stop the current host export and interrupt/clear GenPulse jobs without closing GenPulse.",
                     u8"Detiene la exportación actual del anfitrión e interrumpe o borra los trabajos de GenPulse sin cerrar GenPulse."));
    continueOnSameLine(stop);
    add(stop);

    OFX::PushButtonParamDescriptor* saveResult = desc.definePushButtonParam(kParamSaveResult);
    saveResult->setLabel(tr("Save result", u8"Guardar resultado"));
    saveResult->setHint(hostIsFusion()
        ? tr("Copy a completed GenPulse output and workflow into GenPulse_Results, then insert a Fusion MediaIn node using the Fusion hook.",
             u8"Copia el resultado y el flujo de trabajo completados en GenPulse_Results y, después, inserta un nodo MediaIn de Fusion mediante el hook de Fusion.")
        : tr("Copy a completed GenPulse output and workflow into GenPulse_Results, then insert a Natron Read node. Never starts GenPulse; when closed, uses the saved project's recorded latest result.",
             u8"Copia el resultado y el flujo de trabajo completados en GenPulse_Results y, después, inserta un nodo Read de Natron. Nunca inicia GenPulse; si está cerrado, usa el último resultado registrado del proyecto guardado."));
    add(saveResult);

    label(page, "controlsSpaceAfterActions", " ");

    OFX::StringParamDescriptor* savedTo = desc.defineStringParam(kParamSavedTo);
    savedTo->setLabel(tr("Save path", u8"Ruta de guardado"));
    savedTo->setStringType(OFX::eStringTypeSingleLine);
    savedTo->setDefault("");
    savedTo->setEvaluateOnChange(true);
    savedTo->setAnimates(true);
    savedTo->setHint(tr("Folder for GenPulse_Results. Defaults to the folder that contains "
                        "the current Natron project. A path you type here is kept.",
                        u8"Carpeta de GenPulse_Results. De forma predeterminada, es la carpeta que contiene el proyecto actual de Natron. La ruta que escribas aquí se conserva."));
    add(savedTo);

    OFX::StringParamDescriptor* plateName = desc.defineStringParam(kParamPlateName);
    plateName->setLabel(tr("Result name", u8"Nombre del resultado"));
    plateName->setStringType(OFX::eStringTypeSingleLine);
    plateName->setDefault("");
    plateName->setEvaluateOnChange(false);
    plateName->setAnimates(false);
    plateName->setHint(tr("Folder and file stem inside GenPulse_Results. Empty uses the node name.",
                          u8"Nombre de la carpeta y prefijo de los archivos dentro de GenPulse_Results. Si está vacío, se usa el nombre del nodo."));
    add(plateName);

    OFX::PushButtonParamDescriptor* openSaved = desc.definePushButtonParam(kParamOpenSavedFolder);
    openSaved->setLabel(tr("Open results folder", u8"Abrir carpeta de resultados"));
    openSaved->setHint(tr("Open the GenPulse_Results folder used by Save result.",
                          u8"Abre la carpeta GenPulse_Results que utiliza «Guardar resultado»."));
    add(openSaved);

    OFX::StringParamDescriptor* nodeScriptName = desc.defineStringParam(kParamNodeScriptName);
    nodeScriptName->setLabel(tr("Node script name", u8"Nombre del script del nodo"));
    nodeScriptName->setStringType(OFX::eStringTypeSingleLine);
    nodeScriptName->setDefault("");
    nodeScriptName->setIsSecret(true);
    nodeScriptName->setEvaluateOnChange(false);
    nodeScriptName->setAnimates(false);
    if (hostIsFusion()) {
        nodeScriptName->setIsPersistant(false);
        nodeScriptName->setCanUndo(false);
    }
    nodeScriptName->setHint(tr("Node name filled by the Natron or Fusion hook for the Comfy workflow tab.",
                               u8"Nombre del nodo completado por el hook de Natron o Fusion para la pestaña del flujo de Comfy."));
    add(nodeScriptName);

    label(page, "controlsSpaceBeforeClose", " ");

    OFX::PushButtonParamDescriptor* closeComfy = desc.definePushButtonParam(kParamClose);
    closeComfy->setLabel(tr("Close ComfyUI", u8"Cerrar ComfyUI"));
    closeComfy->setHint(tr("Close the GenPulse console and the single ComfyUI window opened by Open in Comfy.",
                           u8"Cierra la consola de GenPulse y la única ventana de ComfyUI abierta con «Abrir en Comfy»."));
    add(closeComfy);

    label(page, "controlsSpaceBeforeStatus", " ");

    OFX::PushButtonParamDescriptor* refresh = desc.definePushButtonParam(kParamRefresh);
    refresh->setLabel(tr("Check Status", u8"Comprobar estado"));
    refresh->setHint(tr("Ask the daemon about the last command and refresh Send / Update / Open buttons.",
                        u8"Consultar el estado del puente y actualizar los botones."));
    continueOnSameLine(refresh);
    add(refresh);

    OFX::StringParamDescriptor* status = desc.defineStringParam(kParamStatus);
    status->setLabel(tr("Status", u8"Estado"));
    status->setHint(tr("Shows the status of the latest GenPulse operation.", u8"Muestra el estado de la última operación de GenPulse."));
    status->setStringType(OFX::eStringTypeSingleLine);
    status->setDefault(tr(status_text::idle.english, status_text::idle.spanish));
    status->setEvaluateOnChange(false);
    status->setAnimates(false);
    add(status);
    label(page, "controlsSpaceAfterStatus", " ");

    add(definePulse(desc, spanish));

    OFX::StringParamDescriptor* sessionId = desc.defineStringParam(kParamSessionId);
    sessionId->setLabel(tr("Session", u8"Sesi\u00f3n"));
    sessionId->setDefault("");
    sessionId->setIsSecret(true);
    sessionId->setAnimates(false);
    sessionId->setEvaluateOnChange(false);
    add(sessionId);

    OFX::IntParamDescriptor* counter = desc.defineIntParam(kParamRefreshCtr);
    counter->setLabel(tr("Refresh Counter", u8"Contador de actualizaciones"));
    counter->setDefault(0);
    counter->setIsSecret(true);
    counter->setAnimates(false);
    counter->setEvaluateOnChange(true);
    add(counter);

    if (hostIsFusion()) {
        for (const char* name : {kParamFusionReadRequest, kParamFusionReadAck,
                                 kParamFusionHookCheck, kParamFusionCaptureRequest,
                                 kParamFusionCaptureAck}) {
            OFX::StringParamDescriptor* param = desc.defineStringParam(name);
            param->setStringType(OFX::eStringTypeSingleLine);
            param->setDefault("");
            param->setIsSecret(true);
            param->setAnimates(false);
            param->setEvaluateOnChange(false);
            param->setIsPersistant(false);
            param->setCanUndo(false);
            add(param);
        }
    }
}

void describeNukeParameters(OFX::ImageEffectDescriptor& desc) {
    const bool spanish = readConfigString("language") == "es";
    const auto tr = [spanish](const char* en, const char* es) { return spanish ? es : en; };

    OFX::GroupParamDescriptor* page = desc.defineGroupParam("comfyBridgeControlsTab");
    page->setLabel(tr("Controls", "Controles"));
    page->getPropertySet().propSetInt("FnOfxParamPropGroupIsTab", 1);
    OFX::GroupParamDescriptor* settingsPage = desc.defineGroupParam("comfyBridgeSettingsTab");
    settingsPage->setLabel(tr("Settings", u8"Configuración"));
    settingsPage->getPropertySet().propSetInt("FnOfxParamPropGroupIsTab", 1);
    OFX::GroupParamDescriptor* debugPage = desc.defineGroupParam("comfyBridgeDebugTab");
    debugPage->setLabel(tr("Debug", u8"Depuración"));
    debugPage->getPropertySet().propSetInt("FnOfxParamPropGroupIsTab", 1);

    auto put = [](OFX::GroupParamDescriptor* target, OFX::ParamDescriptor* param) {
        param->setParent(*target);
    };
    auto add = [&](OFX::ParamDescriptor* param) { put(page, param); };
    auto continueOnSameLine = [](OFX::ParamDescriptor* param) {
        param->getPropertySet().propSetInt("OfxParamPropLayoutHint", 2, false);
        param->getPropertySet().propSetInt("OfxParamPropLayoutPadWidth", 1, false);
    };
    auto label = [&](OFX::GroupParamDescriptor* target, const char* name, const std::string& value) {
        auto* p = desc.defineStringParam(name);
        p->setLabel(" ");
        p->setStringType(OFX::eStringTypeLabel);
        p->setDefault(value);
        p->setAnimates(false);
        p->setEvaluateOnChange(false);
        p->getPropertySet().propSetInt(kOfxParamPropPersistant, 0, 0);
        put(target, p);
        return p;
    };

    OFX::PushButtonParamDescriptor* settings = desc.definePushButtonParam(kParamSettings);
    settings->setLabel(tr("Settings", u8"Configuraci\u00f3n"));
    settings->setHint(tr("Choose the GenPulse folder. Python and the bridge location are filled in. Saved once on this computer.",
                         u8"Elige la carpeta de GenPulse. Las ubicaciones de Python y del puente se completan automáticamente. La configuración se guarda en este equipo."));
    put(settingsPage, settings);

    label(settingsPage, "controlsSpaceBeforeNames", " ");
    OFX::BooleanParamDescriptor* displayInputNames = desc.defineBooleanParam(kParamDisplayInputNames);
    displayInputNames->setLabel(tr("Display input names", u8"Mostrar nombres de inputs"));
    displayInputNames->setHint(tr("Show each input slot name on the contact sheet preview.",
                                  u8"Mostrar el nombre de cada entrada en la vista previa."));
    displayInputNames->setDefault(true);
    displayInputNames->setAnimates(false);
    put(settingsPage, displayInputNames);

    label(settingsPage, "settingsSpaceBeforeTutorialsOne", " ");
    label(settingsPage, "settingsSpaceBeforeTutorialsTwo", " ");
    auto link = [&](const char* name, const char* label, const char* hint) {
        auto* button = desc.definePushButtonParam(name);
        button->setLabel(label);
        button->setHint(hint);
        put(settingsPage, button);
        return button;
    };
    auto* tutorials = link(kParamTutorialLink, tr("Tutorials", "Tutoriales"),
                           tr("Open the GenPulse tutorial playlist.", "Abrir la lista de tutoriales de GenPulse."));
    continueOnSameLine(tutorials);
    link(kParamReleasesLink, tr("Update GenPulse", u8"Actualizar GenPulse"),
         tr("Open the releases page to download an update manually.",
            u8"Abrir la página de versiones para descargar una actualización manualmente."));
    auto* notice = label(settingsPage, kParamUpdateNotice, tr("Checking for updates...", u8"Buscando actualizaciones..."));
    notice->setStringType(OFX::eStringTypeSingleLine);
    notice->setEnabled(false);
    notice->setHint(tr("Availability of a newer published plugin version.",
                       u8"Disponibilidad de una versión más reciente del plugin."));
    label(settingsPage, "settingsSpaceBeforeCredits", " ");

    label(settingsPage, "pluginVersion", std::string(tr("GenPulse ", u8"Versión: ")) + installedVersion());
    label(settingsPage, "pluginCredit", tr("Created by Mildred", "Creado por Mildred"));

    auto folder = [&](const char* name, const char* label, const char* hint) {
        auto* button = desc.definePushButtonParam(name);
        button->setLabel(label);
        button->setHint(hint);
        put(debugPage, button);
        return button;
    };
    auto* inputsFolder = folder(kParamComfyInputs, tr("ComfyUI Inputs", u8"Entradas de ComfyUI"),
                                tr("Open the configured ComfyUI input folder.", u8"Abrir la carpeta de entradas de ComfyUI configurada."));
    continueOnSameLine(inputsFolder);
    folder(kParamComfyOutputs, tr("ComfyUI Outputs", u8"Salidas de ComfyUI"),
           tr("Open the configured ComfyUI output folder.", u8"Abrir la carpeta de salidas de ComfyUI configurada."));

    label(page, "controlsSpaceBeforeOutputMode", " ");
    OFX::ChoiceParamDescriptor* outMode = desc.defineChoiceParam(kParamOutputMode);
    outMode->setLabel(tr("Output", "Output"));
    outMode->setHint(tr("Choose whether the workflow output is an image or a sequence.", u8"Elige si el resultado del flujo es una imagen o una secuencia."));
    outMode->appendOption("Image", tr("Single EXR image (ACES IO)", u8"Imagen EXR individual (ACES IO)"));
    outMode->appendOption("Sequence", tr("EXR sequence", u8"Secuencia EXR"));
    outMode->setDefault(kOutputModeImage);
    add(outMode);
    label(page, "controlsSpaceAfterOutputMode", " ");

    OFX::GroupParamDescriptor* inputModes = desc.defineGroupParam(kParamInputModesGroup);
    inputModes->setLabel(tr("Per-input mode", u8"Modo por input"));
    inputModes->setOpen(true);
    add(inputModes);

    for (int i = 1; i <= kMaxImageInputs; ++i) {
        auto* row = desc.defineGroupParam("inputRow" + std::to_string(i));
        row->setLabel(imageClipName(i));
        row->setParent(*inputModes);
        row->setOpen(true);
        OFX::ChoiceParamDescriptor* mode = desc.defineChoiceParam(inputModeParamName(i));
        mode->setLabel(tr("Type", u8"Tipo"));
        mode->setHint(tr("Choose a single frame or a sequence for this input.", u8"Elige un fotograma o una secuencia para esta entrada."));
        mode->appendOption("Image", tr("Single frame at current time", u8"Fotograma actual"));
        mode->appendOption("Sequence", tr("EXR frame range", u8"Rango de fotogramas EXR"));
        mode->setDefault(kInputModeImage);
        mode->setParent(*row);
        continueOnSameLine(mode);

        OFX::PushButtonParamDescriptor* updateInput =
            desc.definePushButtonParam(inputUpdateParamName(i));
        updateInput->setLabel(tr("Update input", u8"Actualizar entrada"));
        updateInput->setHint(spanish ? u8"Actualizar solo " + imageClipName(i) + u8" en la ventana abierta de GenPulse."
                                     : "Upload only " + imageClipName(i) + " into the GenPulse window that is already open.");
        updateInput->setEnabled(false);
        updateInput->setParent(*row);
    }

    label(page, "controlsSpaceBeforeSequence", " ");
    label(page, "sequenceCharacteristics", tr("Sequence characteristics:", u8"Características de secuencia:"));

    const char* firstHintEn = "First frame of the range that we will use to send inputs to GenPulse.";
    const char* firstHintEs = u8"Primer fotograma del rango que usaremos para enviar los inputs a GenPulse.";
    const char* lastHintEn = "Last frame of the range that we will use to send inputs to GenPulse.";
    const char* lastHintEs = u8"Último fotograma del rango que usaremos para enviar los inputs a GenPulse.";
    OFX::PushButtonParamDescriptor* useProject = desc.definePushButtonParam(kParamUseProjectRange);
    useProject->setLabel(tr("Use project range", u8"Usar rango del proyecto"));
    useProject->setHint(tr(
        "Fill sequence first/last from the host project timeline. "
        "If the timeline is unavailable, uses connected input media range.",
        u8"Completa el primer y el último fotograma con la línea de tiempo del proyecto. Si no está disponible, usa el rango del medio de entrada conectado."));
    add(useProject);

    OFX::IntParamDescriptor* seqFirst = desc.defineIntParam(kParamSeqFirst);
    seqFirst->setLabel(tr("First frame", u8"Primer fotograma"));
    seqFirst->setHint(tr(firstHintEn, firstHintEs));
    seqFirst->setDefault(1);
    add(seqFirst);

    OFX::IntParamDescriptor* seqLast = desc.defineIntParam(kParamSeqLast);
    seqLast->setLabel(tr("Last frame", u8"Último fotograma"));
    seqLast->setHint(tr(lastHintEn, lastHintEs));
    seqLast->setDefault(1);
    add(seqLast);

    OFX::IntParamDescriptor* seqStart = desc.defineIntParam(kParamSeqStartNumber);
    seqStart->setLabel(tr("EXR start number", u8"N\u00famero inicial EXR"));
    seqStart->setHint(tr("Starting number for exported EXR frames.", u8"Número inicial de los fotogramas EXR exportados."));
    seqStart->setDefault(1001);
    seqStart->setRange(0, 999999);
    seqStart->setIsSecret(true);
    add(seqStart);

    OFX::IntParamDescriptor* seqPad = desc.defineIntParam(kParamSeqPadding);
    seqPad->setLabel(tr("EXR digits", u8"D\u00edgitos EXR"));
    seqPad->setHint(tr("Number of digits in exported EXR frame numbers.", u8"Número de dígitos de los fotogramas EXR exportados."));
    seqPad->setDefault(4);
    add(seqPad);

    label(page, "controlsSpaceBeforeActions", " ");

    OFX::PushButtonParamDescriptor* captureSlice = desc.definePushButtonParam(kParamCaptureSlice);
    captureSlice->setLabel(tr("Capture slice", u8"Capturar fragmento"));
    captureSlice->setHint(tr("Internal. The Natron hook clicks this to export a sequence a few frames at a time.",
                             u8"Interno. El hook de Natron lo pulsa para exportar la secuencia en fragmentos de unos pocos fotogramas."));
    captureSlice->setIsSecret(true);
    add(captureSlice);

    OFX::PushButtonParamDescriptor* openSend = desc.definePushButtonParam(kParamSend);
    openSend->setLabel(tr("Open in Comfy", u8"Abrir en Comfy"));
    openSend->setHint(tr("Open GenPulse with connected images, or open a starter workflow when no inputs are connected. "
                         "Starts the bridge and GenPulse when they are not already running.",
                         u8"Abre GenPulse con las imágenes conectadas o abre un flujo de trabajo inicial si no hay entradas conectadas. Inicia el puente y GenPulse si aún no están en ejecución."));
    continueOnSameLine(openSend);
    add(openSend);

    OFX::PushButtonParamDescriptor* update = desc.definePushButtonParam(kParamUpdate);
    update->setLabel(tr("Update inputs", u8"Actualizar entradas"));
    update->setHint(tr("Upload the connected images again into the GenPulse window that is already open.",
                       u8"Actualiza las im\u00e1genes conectadas en la ventana abierta de GenPulse."));
    update->setEnabled(false);
    continueOnSameLine(update);
    add(update);

    OFX::PushButtonParamDescriptor* stop = desc.definePushButtonParam(kParamStop);
    stop->setLabel(tr("Stop processes", u8"Detener procesos"));
    stop->setHint(tr("Stop the current host export and interrupt/clear GenPulse jobs without closing GenPulse.",
                     u8"Detiene la exportación actual del anfitrión e interrumpe o borra los trabajos de GenPulse sin cerrar GenPulse."));
    continueOnSameLine(stop);
    add(stop);

    OFX::PushButtonParamDescriptor* saveResult = desc.definePushButtonParam(kParamSaveResult);
    saveResult->setLabel(tr("Save result", u8"Guardar resultado"));
    saveResult->setHint(hostIsNuke()
        ? tr("Copy the completed output and workflow into GenPulse_Results and insert a Read node using the Nuke hook.",
             u8"Copia el resultado y el flujo de trabajo en GenPulse_Results e inserta un nodo Read mediante el hook de Nuke.")
        : tr("Copy a completed GenPulse output and workflow into GenPulse_Results. Does not insert a Read node.",
             u8"Copia el resultado y el flujo de trabajo completados en GenPulse_Results. No inserta un nodo Read."));
    add(saveResult);

    label(page, "controlsSpaceAfterActions", " ");

    OFX::StringParamDescriptor* savedTo = desc.defineStringParam(kParamSavedTo);
    savedTo->setLabel(tr("Save path", u8"Ruta de guardado"));
    savedTo->setStringType(OFX::eStringTypeDirectoryPath);
    savedTo->setDefault("");
    savedTo->setEvaluateOnChange(true);
    savedTo->setAnimates(true);
    savedTo->setHint(tr("Parent folder for GenPulse_Results. Defaults to the configured results folder or Documents. On Windows, install the Nuke hook to use backslashes.",
                        u8"Carpeta principal de GenPulse_Results. Por defecto, usa la carpeta configurada o Documentos. En Windows, instala el hook de Nuke para usar barras invertidas."));
    add(savedTo);

    OFX::StringParamDescriptor* plateName = desc.defineStringParam(kParamPlateName);
    plateName->setLabel(tr("Result name", u8"Nombre del resultado"));
    plateName->setStringType(OFX::eStringTypeSingleLine);
    plateName->setDefault("");
    plateName->setEvaluateOnChange(false);
    plateName->setAnimates(false);
    plateName->setHint(tr("Folder and file stem inside GenPulse_Results. Empty uses the node name.",
                          u8"Nombre de la carpeta y prefijo de los archivos dentro de GenPulse_Results. Si está vacío, se usa el nombre del nodo."));
    add(plateName);

    OFX::PushButtonParamDescriptor* openSaved = desc.definePushButtonParam(kParamOpenSavedFolder);
    openSaved->setLabel(tr("Open results folder", u8"Abrir carpeta de resultados"));
    openSaved->setHint(tr("Open the GenPulse_Results folder used by Save result.",
                          u8"Abre la carpeta GenPulse_Results que utiliza «Guardar resultado»."));
    add(openSaved);

    OFX::StringParamDescriptor* nodeScriptName = desc.defineStringParam(kParamNodeScriptName);
    nodeScriptName->setLabel(tr("Node script name", u8"Nombre del script del nodo"));
    nodeScriptName->setStringType(OFX::eStringTypeSingleLine);
    nodeScriptName->setDefault("");
    nodeScriptName->setIsSecret(true);
    nodeScriptName->setEvaluateOnChange(false);
    nodeScriptName->setAnimates(false);
    nodeScriptName->setHint(tr("Natron script name, filled by the initGui hook for the Comfy workflow tab.",
                               u8"Nombre del script de Natron, completado por el hook initGui para la pestaña del flujo de Comfy."));
    add(nodeScriptName);

    label(page, "controlsSpaceBeforeClose", " ");

    OFX::PushButtonParamDescriptor* closeComfy = desc.definePushButtonParam(kParamClose);
    closeComfy->setLabel(tr("Close ComfyUI", u8"Cerrar ComfyUI"));
    closeComfy->setHint(tr("Close the GenPulse console and the single ComfyUI window opened by Open in Comfy.",
                           u8"Cierra la consola de GenPulse y la única ventana de ComfyUI abierta con «Abrir en Comfy»."));
    add(closeComfy);

    label(page, "controlsSpaceBeforeStatus", " ");

    OFX::PushButtonParamDescriptor* refresh = desc.definePushButtonParam(kParamRefresh);
    refresh->setLabel(tr("Check Status", u8"Comprobar estado"));
    refresh->setHint(tr("Ask the daemon about the last command and refresh Send / Update / Open buttons.",
                        u8"Consultar el estado del puente y actualizar los botones."));
    continueOnSameLine(refresh);
    add(refresh);

    OFX::StringParamDescriptor* status = desc.defineStringParam(kParamStatus);
    status->setLabel(tr("Status", u8"Estado"));
    status->setHint(tr("Shows the status of the latest GenPulse operation.", u8"Muestra el estado de la última operación de GenPulse."));
    status->setStringType(OFX::eStringTypeSingleLine);
    status->setDefault(tr(status_text::idle.english, status_text::idle.spanish));
    status->setEvaluateOnChange(false);
    status->setAnimates(false);
    add(status);

    add(definePulse(desc, spanish));

    OFX::StringParamDescriptor* pulseFrame = desc.defineStringParam(kParamPulseFrame);
    pulseFrame->setStringType(OFX::eStringTypeSingleLine);
    pulseFrame->setDefault("{\"generation\":0,\"frames\":[" +
        jsonEscape(EcgPulse().frame(EcgPulse::Time{})) + "]}");
    pulseFrame->setIsSecret(true);
    pulseFrame->setAnimates(false);
    pulseFrame->setEvaluateOnChange(false);
    pulseFrame->setIsPersistant(false);
    pulseFrame->setCanUndo(false);
    add(pulseFrame);

    OFX::BooleanParamDescriptor* pulseBusy = desc.defineBooleanParam(kParamPulseBusy);
    pulseBusy->setDefault(false);
    pulseBusy->setIsSecret(true);
    pulseBusy->setAnimates(false);
    pulseBusy->setEvaluateOnChange(false);
    pulseBusy->setIsPersistant(false);
    pulseBusy->setCanUndo(false);
    add(pulseBusy);

    OFX::StringParamDescriptor* nukeReadRequest = desc.defineStringParam(kParamNukeReadRequest);
    nukeReadRequest->setStringType(OFX::eStringTypeSingleLine);
    nukeReadRequest->setDefault("");
    nukeReadRequest->setIsSecret(true);
    nukeReadRequest->setAnimates(false);
    nukeReadRequest->setEvaluateOnChange(false);
    nukeReadRequest->setIsPersistant(false);
    nukeReadRequest->setCanUndo(false);
    add(nukeReadRequest);

    OFX::StringParamDescriptor* nukeReadAck = desc.defineStringParam(kParamNukeReadAck);
    nukeReadAck->setStringType(OFX::eStringTypeSingleLine);
    nukeReadAck->setDefault("");
    nukeReadAck->setIsSecret(true);
    nukeReadAck->setAnimates(false);
    nukeReadAck->setEvaluateOnChange(false);
    nukeReadAck->setIsPersistant(false);
    nukeReadAck->setCanUndo(false);
    add(nukeReadAck);

    OFX::BooleanParamDescriptor* nukeSliceReady = desc.defineBooleanParam(kParamNukeSliceReady);
    nukeSliceReady->setDefault(false);
    nukeSliceReady->setIsSecret(true);
    nukeSliceReady->setAnimates(false);
    nukeSliceReady->setEvaluateOnChange(false);
    nukeSliceReady->setIsPersistant(false);
    nukeSliceReady->setCanUndo(false);
    add(nukeSliceReady);

    for (const char* name : {kParamNukeSliceRequest, kParamNukeSliceAck}) {
        OFX::StringParamDescriptor* param = desc.defineStringParam(name);
        param->setStringType(OFX::eStringTypeSingleLine);
        param->setDefault("");
        param->setIsSecret(true);
        param->setAnimates(false);
        param->setEvaluateOnChange(false);
        param->setIsPersistant(false);
        param->setCanUndo(false);
        add(param);
    }

    OFX::PushButtonParamDescriptor* pulseTick = desc.definePushButtonParam(kParamPulseTick);
    pulseTick->setIsSecret(true);
    add(pulseTick);

    OFX::StringParamDescriptor* sessionId = desc.defineStringParam(kParamSessionId);
    sessionId->setLabel(tr("Session", u8"Sesi\u00f3n"));
    sessionId->setDefault("");
    sessionId->setIsSecret(true);
    sessionId->setAnimates(false);
    sessionId->setEvaluateOnChange(false);
    add(sessionId);

    OFX::IntParamDescriptor* counter = desc.defineIntParam(kParamRefreshCtr);
    counter->setLabel(tr("Refresh Counter", u8"Contador de actualizaciones"));
    counter->setDefault(0);
    counter->setIsSecret(true);
    counter->setAnimates(false);
    counter->setEvaluateOnChange(true);
    add(counter);
}

} // namespace

void ComfyNodeFactory::describeInContext(OFX::ImageEffectDescriptor& desc, OFX::ContextEnum /*context*/) {
    OFX::ClipDescriptor* dst = desc.defineClip(kOfxImageEffectOutputClipName);
    dst->addSupportedComponent(OFX::ePixelComponentRGBA);
    dst->setSupportsTiles(false);

    for (int i = 1; i <= hostImageInputLimit(); ++i) {
        OFX::ClipDescriptor* src = desc.defineClip(imageClipName(i));
        src->addSupportedComponent(OFX::ePixelComponentRGBA);
        src->setTemporalClipAccess(true);
        src->setSupportsTiles(false);
        src->setOptional(true);
    }

    if (hostIsNuke())
        describeNukeParameters(desc);
    else
        describeNatronParameters(desc);

}

OFX::ImageEffect* ComfyNodeFactory::createInstance(OfxImageEffectHandle handle, OFX::ContextEnum /*context*/) {
    return new ComfyNodeEffect(handle);
}

} // namespace genpulse
