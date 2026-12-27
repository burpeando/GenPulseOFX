// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
// Client for bridge-daemon. Every call has a hard timeout so a missing or
// stuck daemon can never freeze the host.
//
// Framing: <uint32 LE length><UTF-8 JSON>, request then reply, one
// connection per request.
#pragma once

#include <mutex>
#include <string>

namespace genpulse {

enum class DaemonRequestError {
    None,
    Unavailable,
    Other
};

class DaemonClient {
public:
    static DaemonClient& instance();

    // Sends `requestJson`, fills `replyJson`. Returns false on any failure
    // (daemon not running, timeout, bad frame) and puts a human-readable
    // reason in `error`.
    // pipeName nullptr uses the production daemon pipe. Tests pass a private name.
    bool request(const std::string& requestJson,
                 std::string& replyJson,
                 std::string& error,
                 unsigned timeoutMs = 1500,
                 const wchar_t* pipeName = nullptr,
                 DaemonRequestError* errorCode = nullptr);

private:
    DaemonClient() = default;
    std::mutex mutex_;
};

} // namespace genpulse
