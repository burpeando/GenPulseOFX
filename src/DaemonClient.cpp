// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "DaemonClient.h"
#include "StatusMessages.h"

#include "Constants.h"

#include <algorithm>
#include <chrono>
#include <cstdint>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#endif

namespace genpulse {

DaemonClient& DaemonClient::instance() {
    static DaemonClient client;
    return client;
}

#ifdef _WIN32

namespace {

using Clock = std::chrono::steady_clock;

struct Handle {
    HANDLE h = INVALID_HANDLE_VALUE;
    ~Handle() { if (h != INVALID_HANDLE_VALUE) CloseHandle(h); }
};

DWORD remainingMs(Clock::time_point deadline) {
    const auto now = Clock::now();
    if (now >= deadline) return 0;
    return static_cast<DWORD>(std::chrono::duration_cast<std::chrono::milliseconds>(deadline - now).count());
}

// Overlapped read/write of exactly `len` bytes before `deadline`.
// A synchronous completion must not wait on the event: named-pipe writes often
// finish before WriteFile returns, and the event is not a reliable signal then.
bool transfer(HANDLE pipe, bool write, void* buf, DWORD len, Clock::time_point deadline) {
    char* p = static_cast<char*>(buf);
    while (len > 0) {
        OVERLAPPED ov{};
        ov.hEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        if (!ov.hEvent) return false;

        BOOL ok = write ? WriteFile(pipe, p, len, nullptr, &ov)
                        : ReadFile(pipe, p, len, nullptr, &ov);
        DWORD done = 0;
        bool success = false;
        if (ok) {
            success = GetOverlappedResult(pipe, &ov, &done, TRUE) && done > 0;
        } else if (GetLastError() == ERROR_IO_PENDING) {
            if (WaitForSingleObject(ov.hEvent, remainingMs(deadline)) == WAIT_OBJECT_0) {
                success = GetOverlappedResult(pipe, &ov, &done, FALSE) && done > 0;
            } else {
                CancelIoEx(pipe, &ov);
                GetOverlappedResult(pipe, &ov, &done, TRUE);
            }
        }
        CloseHandle(ov.hEvent);
        if (!success) return false;
        p += done;
        len -= done;
    }
    return true;
}

} // namespace

bool DaemonClient::request(const std::string& requestJson,
                           std::string& replyJson,
                           std::string& error,
                           unsigned timeoutMs,
                           const wchar_t* pipeName,
                           DaemonRequestError* errorCode) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (errorCode) *errorCode = DaemonRequestError::Other;
    replyJson.clear();
    const wchar_t* const name = (pipeName && pipeName[0]) ? pipeName : kDaemonPipeName;
    const auto deadline = Clock::now() + std::chrono::milliseconds(timeoutMs);

    Handle pipe;
    // The daemon recreates its pipe between requests, so the name can be missing
    // for a moment even though the process is alive. A busy pipe is waited out
    // for the whole call. A missing pipe is only waited out briefly, counted from
    // the last time the pipe was seen (a long busy wait ends in exactly that gap).
    auto missingDeadline = std::min(
        deadline, Clock::now() + std::chrono::milliseconds(1000));
    while (Clock::now() < deadline) {
        pipe.h = CreateFileW(name, GENERIC_READ | GENERIC_WRITE, 0, nullptr,
                             OPEN_EXISTING, FILE_FLAG_OVERLAPPED, nullptr);
        if (pipe.h != INVALID_HANDLE_VALUE) break;
        const DWORD err = GetLastError();
        if (err == ERROR_PIPE_BUSY) {
            missingDeadline = std::min(
                deadline, Clock::now() + std::chrono::milliseconds(1000));
            WaitNamedPipeW(name, std::min<DWORD>(remainingMs(deadline), 200));
            continue;
        }
        if (err == ERROR_FILE_NOT_FOUND && Clock::now() < missingDeadline) {
            Sleep(20);
            continue;
        }
        error = status_text::daemonUnavailable.key;
        if (errorCode) *errorCode = DaemonRequestError::Unavailable;
        return false;
    }
    if (pipe.h == INVALID_HANDLE_VALUE) { error = status_text::daemonBusy.key; return false; }

    uint32_t len = static_cast<uint32_t>(requestJson.size());
    std::string out(reinterpret_cast<const char*>(&len), sizeof len); // little endian on Windows
    out += requestJson;
    if (!transfer(pipe.h, true, out.data(), static_cast<DWORD>(out.size()), deadline)) {
        error = status_text::daemonSendTimeout.key;
        return false;
    }

    uint32_t replyLen = 0;
    if (!transfer(pipe.h, false, &replyLen, sizeof replyLen, deadline)) {
        error = status_text::daemonReplyTimeout.key;
        return false;
    }
    if (replyLen > (1u << 20)) { error = status_text::daemonReplyTooLarge.key; return false; }

    replyJson.resize(replyLen);
    if (replyLen && !transfer(pipe.h, false, replyJson.data(), replyLen, deadline)) {
        replyJson.clear();
        error = status_text::daemonReplyIncomplete.key;
        return false;
    }
    if (errorCode) *errorCode = DaemonRequestError::None;
    return true;
}

#else // !_WIN32

bool DaemonClient::request(const std::string&, std::string& replyJson, std::string& error, unsigned, const wchar_t*,
                           DaemonRequestError* errorCode) {
    replyJson.clear();
    error = status_text::daemonTransportUnsupported.key;
    if (errorCode) *errorCode = DaemonRequestError::Other;
    return false;
}

#endif

} // namespace genpulse
