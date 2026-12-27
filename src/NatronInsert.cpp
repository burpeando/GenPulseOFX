// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "NatronInsert.h"
#include "StatusMessages.h"

#include "ConfigFile.h"
#include "InstanceSession.h"
#include "Json.h"

#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <map>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <unistd.h>
#endif

namespace genpulse {

std::filesystem::path natronHostFile(const char* name) {
#ifdef _WIN32
    const auto pid = GetCurrentProcessId();
    FILETIME created{}, exited{}, kernel{}, user{};
    if (!GetProcessTimes(GetCurrentProcess(), &created, &exited, &kernel, &user))
        return {};
    const uint64_t started = (static_cast<uint64_t>(created.dwHighDateTime) << 32) |
                             created.dwLowDateTime;
    const std::string host = std::to_string(pid) + "_" + std::to_string(started);
#else
    const auto pid = getpid();
    const std::string host = std::to_string(pid);
#endif
    return bridgeConfigFile().parent_path() /
        (std::string(name) + "_" + host + ".json");
}

namespace {

constexpr const char* kHookMarker = "GenPulse hook";

std::filesystem::path pendingNodeFile(const char* type, const std::string& owner) {
    const auto base = natronHostFile(type);
    if (base.empty() || owner.empty() || owner.find_first_not_of("0123456789abcdefABCDEF-") != std::string::npos)
        return {};
    return base.parent_path() / (base.stem().string() + "_" + owner + ".json");
}

std::string hostId() {
    const auto path = natronHostFile("host_project");
    const std::string stem = path.stem().string();
    const std::string prefix = "host_project_";
    return stem.compare(0, prefix.size(), prefix) == 0 ? stem.substr(prefix.size()) : "";
}

bool validId(const std::string& id) {
    return !id.empty() && id.find_first_not_of("0123456789abcdefABCDEF-") == std::string::npos;
}

std::filesystem::path requestFile(const char* type, const std::string& owner, const std::string& id) {
    const auto base = pendingNodeFile(type, owner);
    if (base.empty() || !validId(id)) return {};
    return base.parent_path() / (base.stem().string() + "_" + id + ".json");
}

std::string envelope(const std::string& owner, const std::string& id) {
    return "\"host_id\":" + jsonEscape(hostId()) + ",\"owner\":" + jsonEscape(owner) +
           ",\"request_id\":" + jsonEscape(id);
}

bool writeTextAtomic(const std::filesystem::path& path, const std::string& text);

std::mutex requestsMutex;
std::map<std::string, std::string> fullResRequests;
std::map<std::string, std::string> sliceRequests;

// Set when initGui.py is appended in this Natron process (hook loads only on next startup).
bool hookWrittenThisProcess = false;

constexpr auto kHookAliveWindow = std::chrono::seconds(30);

bool writePendingFullResData(const std::string& owner, const std::string& id, const std::string& scriptName, double first, double last,
                             double cursor, double token, bool blocked = false) {
    const std::string json = "{" + envelope(owner, id) + ",\"active\":1,\"script_name\":" + jsonEscape(scriptName) +
        ",\"first\":" + jsonNumber(first) +
        ",\"last\":" + jsonNumber(last) +
        ",\"cursor\":" + jsonNumber(cursor) +
        ",\"token\":" + jsonNumber(token) +
        ",\"blocked\":" + (blocked ? "1" : "0") + "}";
    const auto path = requestFile("pending_fullres", owner, id);
    return !path.empty() && writeTextAtomic(path, json);
}

bool writeTextAtomic(const std::filesystem::path& path, const std::string& text) {
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    const std::filesystem::path tmp = path.native() + std::filesystem::path("." + newSessionId() + ".tmp").native();
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        if (!out) return false;
        out << text;
        if (!out) {
            out.close();
            std::filesystem::remove(tmp, ec);
            return false;
        }
    }
#ifdef _WIN32
    if (!MoveFileExW(tmp.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING))
        ec = std::error_code(static_cast<int>(GetLastError()), std::system_category());
#else
    std::filesystem::rename(tmp, path, ec);
#endif
    if (ec) {
        std::error_code ignored;
        std::filesystem::remove(tmp, ignored);
    }
    return !ec;
}

std::string readTextFile(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) return {};
    return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

std::filesystem::path configSnippetPath() {
    return bridgeConfigFile().parent_path() / "natron_initgui_snippet.py";
}

std::filesystem::path bundledSnippetPath() {
    return bundledBridgeRoot().parent_path() / "natron_initgui_snippet.py";
}

std::filesystem::path snippetSource() {
    std::error_code ec;
    const auto bundled = bundledSnippetPath();
    if (std::filesystem::is_regular_file(bundled, ec))
        return bundled;
    return configSnippetPath();
}

std::filesystem::path userInitGuiFile() {
    // Natron loads startup scripts from <home>/.Natron, including on Windows.
    // %APPDATA%\Natron is not on that search path.
    const char* home = std::getenv("USERPROFILE");
    if (!home || !*home)
        home = std::getenv("HOME");
    if (!home || !*home)
        return {};
    return std::filesystem::path(home) / ".Natron" / "initGui.py";
}

std::filesystem::path hookErrorFile() {
    return natronHostFile("hook_error");
}

bool fileContains(const std::filesystem::path& path, const char* needle) {
    std::ifstream in(path, std::ios::binary);
    if (!in)
        return false;
    const std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    return text.find(needle) != std::string::npos;
}

bool copySnippetToConfig(std::filesystem::path& dest, std::string& error) {
    const auto src = snippetSource();
    dest = configSnippetPath();
    std::error_code ec;
    if (!std::filesystem::is_regular_file(src, ec)) {
        error = status_text::natronSnippetMissing.key;
        return false;
    }
    std::filesystem::create_directories(dest.parent_path(), ec);
    if (src != dest)
        std::filesystem::copy_file(src, dest, std::filesystem::copy_options::overwrite_existing, ec);
    if (ec || !std::filesystem::is_regular_file(dest, ec)) {
        error = status_text::natronHookCopyFailed.key;
        return false;
    }
    return true;
}

bool isLegacyOrHookLine(const std::string& line) {
    return line.find("ComfyBridge hook") != std::string::npos ||
           line.find("GenPulse hook") != std::string::npos ||
           line.find("natron_initgui_snippet.py") != std::string::npos;
}

std::string hookLoaderText(const std::filesystem::path& snippet) {
    return std::string("# ") + kHookMarker +
           "\nexec(open(r\"" + snippet.generic_string() +
           "\", encoding=\"utf-8\").read())\n";
}

// Drop ComfyBridge and previous GenPulse loaders. Both exec() into initGui's globals, so the
// old hook sets _TIMER and the GenPulse snippet then skips starting its own heartbeat.
std::string initGuiWithoutHooks(const std::string& existing) {
    std::string kept;
    std::istringstream input(existing);
    std::string line;
    while (std::getline(input, line)) {
        if (!line.empty() && line.back() == '\r')
            line.pop_back();
        if (isLegacyOrHookLine(line))
            continue;
        kept += line;
        kept += '\n';
    }
    while (!kept.empty() && (kept.back() == '\n' || kept.back() == '\r'))
        kept.pop_back();
    if (!kept.empty())
        kept += "\n\n";
    return kept;
}

bool ensureHook(bool& justInstalled, std::string& error) {
    justInstalled = false;
    error.clear();
    std::filesystem::path snippet;
    if (!copySnippetToConfig(snippet, error))
        return false;
    const auto initGui = userInitGuiFile();
    if (initGui.empty()) {
        error = status_text::natronUserFolderMissing.key;
        return false;
    }
    std::error_code ec;
    std::filesystem::create_directories(initGui.parent_path(), ec);
    if (ec) {
        error = status_text::natronFolderCreateFailed.key;
        return false;
    }
    const std::string desired = initGuiWithoutHooks(readTextFile(initGui)) + hookLoaderText(snippet);
    std::string current = readTextFile(initGui);
    while (!current.empty() && (current.back() == '\n' || current.back() == '\r'))
        current.pop_back();
    std::string normalizedDesired = desired;
    while (!normalizedDesired.empty() &&
           (normalizedDesired.back() == '\n' || normalizedDesired.back() == '\r'))
        normalizedDesired.pop_back();
    if (current == normalizedDesired)
        return true;

    if (!writeTextAtomic(initGui, desired)) {
        error = status_text::natronInitWriteFailed.key;
        return false;
    }
    justInstalled = true;
    hookWrittenThisProcess = true;
    return true;
}

bool writeQueue(const std::filesystem::path& platePath, const std::string& readColorSpace,
                const std::string& owner, const std::string& id) {
    const auto path = requestFile("pending_read", owner, id);
    if (path.empty() || hostId().empty()) return false;
    std::string json = "{" + envelope(owner, id) + ",\"path\":" + jsonEscape(platePath.string());
    if (!readColorSpace.empty())
        json += ",\"read_color_space\":" + jsonEscape(readColorSpace);
    json += "}";
    return writeTextAtomic(path, json);
}

} // namespace

bool tryNatronInsertRead(const std::filesystem::path& platePath,
                         const std::string& readColorSpace,
                         std::string& error) {
    std::string requestId;
    return tryNatronInsertRead(platePath, readColorSpace, newSessionId(), requestId, error);
}

bool tryNatronInsertRead(const std::filesystem::path& platePath,
                         const std::string& readColorSpace,
                         const std::string& owner, std::string& requestId,
                         std::string& error) {
    error.clear();
    requestId.clear();
    if (!validId(owner)) {
        error = status_text::natronReadOwnerInvalid.key;
        return false;
    }
    if (platePath.empty()) {
        error = status_text::natronReadPathEmpty.key;
        return false;
    }
    bool justInstalled = false;
    if (!ensureHook(justInstalled, error))
        return false;
    if (justInstalled || hookWrittenThisProcess) {
        error = status_text::natronRestartRequired.key;
        return false;
    }
    if (!natronHookAlive()) {
        for (int attempt = 0; attempt < 25 && !natronHookAlive(); ++attempt)
            std::this_thread::sleep_for(std::chrono::milliseconds(200));
    }
    if (!natronHookAlive()) {
        const auto initGui = userInitGuiFile();
        std::error_code ec;
        const bool loaderPresent = !initGui.empty() &&
            std::filesystem::is_regular_file(initGui, ec) &&
            fileContains(initGui, kHookMarker);
        if (loaderPresent) {
            error = status_text::natronHookUnresponsive.key;
        } else {
            error = status_text::natronRestartRequired.key;
        }
        if (const std::string hookErr = recentNatronHookError(); !hookErr.empty())
            error += " (" + hookErr + ")";
        return false;
    }
    const auto id = newSessionId();
    if (!writeQueue(platePath, readColorSpace, owner, id)) {
        error = status_text::natronReadQueueFailed.key;
        return false;
    }
    requestId = id;
    return true;
}

bool natronRequestAcknowledgement(const std::string& kind, const std::string& owner,
                                  const std::string& requestId, std::string& status,
                                  std::string& message) {
    status.clear();
    message.clear();
    if ((kind != "read" && kind != "project" && kind != "fullres" && kind != "slice" && kind != "input_state") ||
        !validId(owner) || !validId(requestId)) return false;
    const std::string name = "ack_" + kind;
    const auto path = requestFile(name.c_str(), owner, requestId);
    const auto json = readTextFile(path);
    if (jsonGetString(json, "host_id") != hostId() ||
        jsonGetString(json, "owner") != owner ||
        jsonGetString(json, "request_id") != requestId) return false;
    status = jsonGetString(json, "status");
    message = jsonGetString(json, "message");
    return !status.empty();
}

void clearNatronRequestAcknowledgement(const std::string& kind, const std::string& owner,
                                       const std::string& requestId) {
    if ((kind != "read" && kind != "project" && kind != "fullres" && kind != "slice" && kind != "input_state") ||
        !validId(owner) || !validId(requestId)) return;
    std::error_code ec;
    std::filesystem::remove(requestFile(("ack_" + kind).c_str(), owner, requestId), ec);
}

void cancelNatronRequest(const std::string& kind, const std::string& owner,
                         const std::string& requestId) {
    if ((kind != "read" && kind != "project" && kind != "input_state") || !validId(owner) || !validId(requestId))
        return;
    std::error_code ec;
    std::filesystem::remove(requestFile(("pending_" + kind).c_str(), owner, requestId), ec);
    clearNatronRequestAcknowledgement(kind, owner, requestId);
}

std::string recentNatronHookError() {
    std::error_code ec;
    const auto path = hookErrorFile();
    if (!std::filesystem::is_regular_file(path, ec))
        return {};
    std::ifstream in(path, std::ios::binary);
    if (!in)
        return {};
    const std::string json((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
    const std::string message = jsonGetString(json, "message");
    return message.empty() ? "Invalid Natron hook error record" : message;
}

void installNatronReadHook() {
    bool justInstalled = false;
    std::string error;
    ensureHook(justInstalled, error);
}

bool writePendingFullRes(const std::string& owner, const std::string& scriptName, double first, double last, double cursor, double token) {
    std::string id;
    return writePendingFullRes(owner, scriptName, first, last, cursor, token, id);
}

bool writePendingFullRes(const std::string& owner, const std::string& scriptName, double first, double last, double cursor, double token, std::string& requestId) {
    std::lock_guard<std::mutex> lock(requestsMutex);
    requestId.clear();
    const auto id = newSessionId();
    if (!writePendingFullResData(owner, id, scriptName, first, last, cursor, token)) return false;
    auto& previous = fullResRequests[owner];
    if (!previous.empty()) {
        std::error_code ec;
        std::filesystem::remove(requestFile("pending_fullres", owner, previous), ec);
    }
    previous = id;
    requestId = id;
    return true;
}

std::filesystem::path pendingFullResPath(const std::string& owner, const std::string& requestId) {
    return requestFile("pending_fullres", owner, requestId);
}

static std::string ownedFullResData(const std::string& owner) {
    const auto it = fullResRequests.find(owner);
    if (it == fullResRequests.end()) return {};
    const auto json = readTextFile(requestFile("pending_fullres", owner, it->second));
    if (jsonGetString(json, "host_id") != hostId() || jsonGetString(json, "owner") != owner ||
        jsonGetString(json, "request_id") != it->second) return {};
    return json;
}

static std::string currentFullResId(const std::string& owner) {
    std::lock_guard<std::mutex> lock(requestsMutex);
    const auto it = fullResRequests.find(owner);
    return it == fullResRequests.end() ? std::string{} : it->second;
}

bool pendingFullResActive(const std::string& owner) {
    return pendingFullResActive(owner, currentFullResId(owner));
}

bool pendingFullResActive(const std::string& owner, const std::string& requestId) {
    std::lock_guard<std::mutex> lock(requestsMutex);
    const auto it = fullResRequests.find(owner);
    if (it == fullResRequests.end() || !validId(requestId) || it->second != requestId) return false;
    const std::string json = ownedFullResData(owner);
    return jsonGetInt(json, "active", 0) == 1;
}

bool updatePendingFullResCursor(const std::string& owner, double cursor) {
    return updatePendingFullResCursor(owner, currentFullResId(owner), cursor);
}

bool updatePendingFullResCursor(const std::string& owner, const std::string& requestId, double cursor) {
    std::lock_guard<std::mutex> lock(requestsMutex);
    const auto it = fullResRequests.find(owner);
    if (it == fullResRequests.end() || !validId(requestId) || it->second != requestId) return false;
    const std::string json = ownedFullResData(owner);
    if (jsonGetInt(json, "active", 0) != 1) return false;
    const std::string script = jsonGetString(json, "script_name");
    const double first = jsonGetDouble(json, "first", cursor);
    const double last = jsonGetDouble(json, "last", cursor);
    const double token = jsonGetDouble(json, "token", 0);
    const bool blocked = jsonGetInt(json, "blocked", 0) == 1;
    return writePendingFullResData(owner, fullResRequests[owner], script, first, last, cursor, token, blocked);
}

bool setPendingFullResBlocked(const std::string& owner, bool blocked) {
    return setPendingFullResBlocked(owner, currentFullResId(owner), blocked);
}

bool setPendingFullResBlocked(const std::string& owner, const std::string& requestId, bool blocked) {
    std::lock_guard<std::mutex> lock(requestsMutex);
    const auto it = fullResRequests.find(owner);
    if (it == fullResRequests.end() || !validId(requestId) || it->second != requestId) return false;
    const std::string json = ownedFullResData(owner);
    if (jsonGetInt(json, "active", 0) != 1) return false;
    if ((jsonGetInt(json, "blocked", 0) == 1) == blocked) return true;
    const std::string script = jsonGetString(json, "script_name");
    const double first = jsonGetDouble(json, "first", 0);
    const double last = jsonGetDouble(json, "last", first);
    const double cursor = jsonGetDouble(json, "cursor", first);
    const double token = jsonGetDouble(json, "token", 0);
    return writePendingFullResData(owner, fullResRequests[owner], script, first, last, cursor, token, blocked);
}

void clearPendingFullRes(const std::string& owner) {
    std::lock_guard<std::mutex> lock(requestsMutex);
    const auto it = fullResRequests.find(owner);
    if (it == fullResRequests.end()) return;
    std::error_code ec;
    std::filesystem::remove(requestFile("pending_fullres", owner, it->second), ec);
    fullResRequests.erase(it);
}

void clearPendingFullRes(const std::string& owner, const std::string& requestId) {
    std::lock_guard<std::mutex> lock(requestsMutex);
    const auto it = fullResRequests.find(owner);
    if (it == fullResRequests.end() || it->second != requestId) return;
    std::error_code ec;
    std::filesystem::remove(requestFile("pending_fullres", owner, requestId), ec);
    fullResRequests.erase(it);
}

bool writePendingSlice(const std::string& owner, const std::string& scriptName, double token) {
    std::string id;
    return writePendingSlice(owner, scriptName, token, id);
}

bool writePendingSlice(const std::string& owner, const std::string& scriptName, double token, std::string& requestId) {
    std::lock_guard<std::mutex> lock(requestsMutex);
    requestId.clear();
    const auto id = newSessionId();
    const std::string json = "{" + envelope(owner, id) + ",\"active\":1,\"script_name\":" + jsonEscape(scriptName) +
        ",\"token\":" + jsonNumber(token) + "}";
    const auto path = requestFile("pending_slice", owner, id);
    if (path.empty() || !writeTextAtomic(path, json)) return false;
    auto& previous = sliceRequests[owner];
    if (!previous.empty()) {
        std::error_code ec;
        std::filesystem::remove(requestFile("pending_slice", owner, previous), ec);
    }
    previous = id;
    requestId = id;
    return true;
}

void clearPendingSlice(const std::string& owner) {
    std::lock_guard<std::mutex> lock(requestsMutex);
    const auto it = sliceRequests.find(owner);
    if (it == sliceRequests.end()) return;
    std::error_code ec;
    std::filesystem::remove(requestFile("pending_slice", owner, it->second), ec);
    sliceRequests.erase(it);
}

void clearPendingSlice(const std::string& owner, const std::string& requestId) {
    std::lock_guard<std::mutex> lock(requestsMutex);
    const auto it = sliceRequests.find(owner);
    if (it == sliceRequests.end() || it->second != requestId) return;
    std::error_code ec;
    std::filesystem::remove(requestFile("pending_slice", owner, requestId), ec);
    sliceRequests.erase(it);
}

bool natronHookAlive() {
    const auto file = natronHostFile("host_project");
    std::error_code ec;
    const auto stamp = std::filesystem::last_write_time(file, ec);
    if (ec) return false;
    const auto age = std::filesystem::file_time_type::clock::now() - stamp;
    const auto json = readTextFile(file);
    return age >= std::chrono::seconds(0) && age < kHookAliveWindow &&
           jsonGetInt(json, "node_requests", 0) == 2 && jsonGetString(json, "host_id") == hostId();
}

std::string natronProjectPath() {
    if (!natronHookAlive()) return {};
    const auto json = readTextFile(natronHostFile("host_project"));
    if (jsonGetString(json, "host_id") != hostId()) return {};
    return jsonGetString(json, "path");
}

bool requestNatronProjectPath(const std::string& owner, std::string& requestId) {
    requestId.clear();
    if (!validId(owner) || !natronHookAlive()) return false;
    const auto id = newSessionId();
    const auto path = requestFile("pending_project", owner, id);
    if (path.empty() || !writeTextAtomic(path, "{" + envelope(owner, id) + "}")) return false;
    requestId = id;
    return true;
}

bool requestNatronInputState(const std::string& owner, const std::string& scriptName,
                            double first, double last, std::string& requestId) {
    requestId.clear();
    if (!validId(owner) || scriptName.empty() || !natronHookAlive()) return false;
    const auto id = newSessionId();
    const auto path = requestFile("pending_input_state", owner, id);
    const std::string json = "{" + envelope(owner, id) + ",\"script_name\":" +
        jsonEscape(scriptName) + ",\"first\":" + jsonNumber(first) +
        ",\"last\":" + jsonNumber(last) + "}";
    if (path.empty() || !writeTextAtomic(path, json)) return false;
    requestId = id;
    return true;
}

std::filesystem::path natronInitGuiSnippetPath() {
    return snippetSource();
}

} // namespace genpulse
