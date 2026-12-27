// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "CacheKey.h"
#include "Constants.h"
#include "DaemonClient.h"
#include "FrameFile.h"
#include "Json.h"
#include "SequenceFrame.h"
#include "StatusMessages.h"

#include "ofxsImageEffect.h"

namespace OFX {
namespace Plugin {
void getPluginIDs(OFX::PluginFactoryArray&) {}
}
}

#include <chrono>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <functional>
#include <limits>
#include <filesystem>
#include <iostream>
#include <string>
#include <thread>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#endif

namespace {
int failures = 0;

void check(bool ok, const char* message) {
    if (!ok) {
        std::cerr << message << '\n';
        ++failures;
    }
}

void checkJson() {
    using namespace genpulse;
    check(jsonEscape("a\"b\\c\n") == "\"a\\\"b\\\\c\\n\"", "json escape");
    check(jsonGetString("{\"message\":\"pong\"}", "message") == "pong", "json string");
    check(jsonGetString("{\"message\":\"a\\nb\"}", "message") == "a\nb", "json newline");
    check(jsonGetString("{\"message_code\":\"natron.timer_unavailable\",\"message\":\"a\\r\\nb\"}", "message") ==
          "a\r\nb", "hook error message");
    check(jsonGetDouble("{\"n\": 1.5}", "n", 0.0) == 1.5, "json double");
    check(jsonGetInt("{\"n\":12}", "n", 0) == 12, "json int");
    check(jsonGetInt("{\"n\":\"no\"}", "n", 7) == 7, "json int fallback");
    check(jsonNumber(1.5) == "1.5", "json number");
    check(jsonNumber(std::numeric_limits<double>::infinity()) == "0", "json non-finite number");
}

void checkInputLimits() {
    using genpulse::imageInputLimitForHost;
    check(imageInputLimitForHost("DaVinciResolve") == 5, "Resolve has five image inputs");
    check(imageInputLimitForHost("DaVinciResolveLite") == 5, "Resolve Lite has five image inputs");
    check(imageInputLimitForHost("Nuke") == 64, "Nuke retains 64 image inputs");
    check(imageInputLimitForHost("Natron") == 64, "Natron retains 64 image inputs");
    check(imageInputLimitForHost("") == 64, "unknown host retains 64 image inputs");
}

void checkSequenceFrames() {
    using genpulse::sequenceFrameValue;
    check(sequenceFrameValue(17.3, true) == 17, "Fusion fractional frame rounds down");
    check(sequenceFrameValue(17.6, true) == 18, "Fusion fractional frame rounds up");
    check(sequenceFrameValue(-1.5, true) == -2, "Fusion negative half frame rounds away from zero");
    check(sequenceFrameValue(1001, true) == 1001, "Fusion whole frame is unchanged");
    check(sequenceFrameValue(17.3, false) == 17.3, "other hosts retain fractional frames");
}

void checkHash() {
    using namespace genpulse;
    Hasher positive;
    Hasher negative;
    positive.f64(0.0);
    negative.f64(-0.0);
    check(positive.value() == negative.value(), "negative zero hashes as zero");
    Hasher text;
    text.str("LoadImage");
    check(toHex(text.value()).size() == 16, "hash hex width");
    check(toHex(0) == "0000000000000000", "zero hash hex");
}

void checkFrames() {
    using namespace genpulse;
    const auto dir = std::filesystem::temp_directory_path() /
                     ("genpulse-frame-" + std::to_string(
                          std::chrono::steady_clock::now().time_since_epoch().count()));
    std::filesystem::create_directories(dir);
    const auto path = dir / "plate.cbf";

    Frame frame;
    frame.width = 2;
    frame.height = 1;
    frame.rgba = {1.0f, 0.0f, 0.0f, 1.0f, 0.0f, 1.0f, 0.0f, 1.0f};
    std::string error;
    check(writeFrameAtomic(path, frame, error), error.empty() ? "write frame" : error.c_str());
    Frame loaded;
    check(readFrame(path, loaded), "read frame");
    check(loaded.width == 2 && loaded.height == 1, "frame size");
    check(frameFileMatches(path, frame), "frame matches file");
    frame.rgba[0] = 0.25f;
    check(!frameFileMatches(path, frame), "changed frame does not match");

    Frame invalid;
    check(!writeFrameAtomic(dir / "bad.cbf", invalid, error), "reject empty frame");
    {
        std::ofstream junk(dir / "junk.cbf", std::ios::binary);
        junk << "XXXX";
    }
    check(!readFrame(dir / "junk.cbf", loaded), "reject bad magic");

    std::error_code ec;
    std::filesystem::remove_all(dir, ec);
}

#ifdef _WIN32
bool readExact(HANDLE pipe, void* data, DWORD size) {
    auto* bytes = static_cast<char*>(data);
    while (size > 0) {
        DWORD got = 0;
        if (!ReadFile(pipe, bytes, size, &got, nullptr) || got == 0) return false;
        bytes += got;
        size -= got;
    }
    return true;
}

bool writeExact(HANDLE pipe, const void* data, DWORD size) {
    const auto* bytes = static_cast<const char*>(data);
    while (size > 0) {
        DWORD wrote = 0;
        if (!WriteFile(pipe, bytes, size, &wrote, nullptr) || wrote == 0) return false;
        bytes += wrote;
        size -= wrote;
    }
    return true;
}

void serve(HANDLE pipe, const std::string& reply, bool lengthOnly, std::string& received, bool& served) {
    BOOL connected = ConnectNamedPipe(pipe, nullptr);
    if (!connected && GetLastError() != ERROR_PIPE_CONNECTED) return;
    uint32_t length = 0;
    if (!readExact(pipe, &length, sizeof length)) return;
    received.assign(length, '\0');
    if (length && !readExact(pipe, received.data(), length)) {
        received.clear();
        return;
    }
    const uint32_t replyLength = lengthOnly ? (1u << 20) + 1 : static_cast<uint32_t>(reply.size());
    if (!writeExact(pipe, &replyLength, sizeof replyLength)) return;
    if (!lengthOnly && !writeExact(pipe, reply.data(), replyLength)) return;
    FlushFileBuffers(pipe);
    char extra = 0;
    DWORD ignored = 0;
    ReadFile(pipe, &extra, 1, &ignored, nullptr);
    served = true;
}

void checkDaemonPipe() {
    using namespace genpulse;
    const std::wstring missing = L"\\\\.\\pipe\\genpulse-test-missing-" +
                                 std::to_wstring(GetCurrentProcessId());
    std::string reply;
    std::string error;
    DaemonRequestError requestError = DaemonRequestError::None;
    const bool missingPipe = !DaemonClient::instance().request(
        "{\"v\":1}", reply, error, 1500, missing.c_str(), &requestError);
    if (!missingPipe || error != status_text::daemonUnavailable.key)
        std::cerr << "missing pipe replied: " << error << '\n';
    check(missingPipe && error == status_text::daemonUnavailable.key,
          "missing private pipe does not touch the daemon");
    check(requestError == DaemonRequestError::Unavailable, "missing pipe error code");

    const std::wstring name = L"\\\\.\\pipe\\genpulse-test-" + std::to_wstring(GetCurrentProcessId());
    HANDLE pipe = CreateNamedPipeW(name.c_str(), PIPE_ACCESS_DUPLEX,
                                   PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
                                   1, 65536, 65536, 0, nullptr);
    check(pipe != INVALID_HANDLE_VALUE, "create private pipe");
    if (pipe == INVALID_HANDLE_VALUE) return;

    const std::string request = "{\"v\":1,\"cmd\":\"status\",\"key\":\"abc\"}";
    const std::string response = "{\"status\":\"done\",\"message\":\"pong\"}";
    std::string received;
    bool served = false;
    std::thread server(serve, pipe, response, false, std::ref(received), std::ref(served));
    const bool ok = DaemonClient::instance().request(request, reply, error, 2000, name.c_str(), &requestError);
    HANDLE poke = CreateFileW(name.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr,
                              OPEN_EXISTING, 0, nullptr);
    if (poke != INVALID_HANDLE_VALUE) CloseHandle(poke);
    server.join();
    CloseHandle(pipe);
    check(ok, error.empty() ? "daemon roundtrip" : error.c_str());
    check(requestError == DaemonRequestError::None, "successful request clears error code");
    check(served && received == request, "daemon received the framed request");
    check(jsonGetString(reply, "message") == "pong", "daemon reply");

    const std::wstring limitedName = name + L"-limit";
    HANDLE limited = CreateNamedPipeW(limitedName.c_str(), PIPE_ACCESS_DUPLEX,
                                      PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
                                      1, 64, 64, 0, nullptr);
    check(limited != INVALID_HANDLE_VALUE, "create limited pipe");
    if (limited == INVALID_HANDLE_VALUE) return;
    received.clear();
    served = false;
    std::thread limitedServer(serve, limited, std::string(), true, std::ref(received), std::ref(served));
    reply.clear();
    error.clear();
    const bool rejected = !DaemonClient::instance().request(
        request, reply, error, 2000, limitedName.c_str(), &requestError);
    poke = CreateFileW(limitedName.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr,
                       OPEN_EXISTING, 0, nullptr);
    if (poke != INVALID_HANDLE_VALUE) CloseHandle(poke);
    limitedServer.join();
    CloseHandle(limited);
    check(rejected && error == status_text::daemonReplyTooLarge.key, "oversized reply is rejected");
    check(requestError == DaemonRequestError::Other, "oversized reply error code");
    check(received == request, "oversized reply still consumed the request");
}
#endif
}

int main() {
    checkInputLimits();
    checkSequenceFrames();
    checkJson();
    checkHash();
    checkFrames();
#ifdef _WIN32
    checkDaemonPipe();
#endif
    return failures ? 1 : 0;
}
