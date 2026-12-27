// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "UpdateCheck.h"
#include "Constants.h"

#include <array>
#include <cctype>
#include <chrono>
#include <limits>
#include <mutex>
#include <system_error>
#include <thread>
#include <utility>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <winhttp.h>
#endif

namespace genpulse {
namespace {
std::mutex updateMutex;
std::thread updateThread;
UpdateResult result;
bool started = false;

class ReleaseJson {
public:
    explicit ReleaseJson(const std::string& text) : text_(text) {}

    bool parse(std::string& tag) {
        skipSpace();
        if (!take('{')) return false;
        bool haveTag = false, haveDraft = false, havePrerelease = false;
        skipSpace();
        if (take('}')) return false;
        do {
            std::string key;
            if (!string(key) || !take(':')) return false;
            if (key == "tag_name") {
                if (haveTag || !string(tag)) return false;
                haveTag = true;
            } else if (key == "draft" || key == "prerelease") {
                bool& seen = key == "draft" ? haveDraft : havePrerelease;
                skipSpace();
                if (seen || text_.compare(pos_, 5, "false") != 0) return false;
                seen = true;
                pos_ += 5;
            } else if (!value(0)) return false;
            skipSpace();
            if (take('}')) {
                skipSpace();
                return pos_ == text_.size() && haveTag && haveDraft && havePrerelease;
            }
        } while (take(','));
        return false;
    }

private:
    void skipSpace() {
        while (pos_ < text_.size() && (text_[pos_] == ' ' || text_[pos_] == '\t' ||
               text_[pos_] == '\n' || text_[pos_] == '\r')) ++pos_;
    }
    bool take(char c) {
        skipSpace();
        if (pos_ == text_.size() || text_[pos_] != c) return false;
        ++pos_;
        return true;
    }
    bool string(std::string& out) {
        if (!take('"')) return false;
        out.clear();
        while (pos_ < text_.size()) {
            unsigned char c = static_cast<unsigned char>(text_[pos_++]);
            if (c == '"') return true;
            if (c < 0x20) return false;
            if (c == '\\') {
                if (pos_ == text_.size()) return false;
                const char escape = text_[pos_++];
                if (escape == 'u') {
                    for (int i = 0; i < 4; ++i) {
                        if (pos_ == text_.size() ||
                            !std::isxdigit(static_cast<unsigned char>(text_[pos_++]))) return false;
                    }
                    out.push_back('?');
                } else {
                    if (std::string("\"\\/bfnrt").find(escape) == std::string::npos) return false;
                    out.push_back(escape);
                }
            } else out.push_back(static_cast<char>(c));
        }
        return false;
    }
    bool value(unsigned depth) {
        if (depth > 64) return false;
        skipSpace();
        if (pos_ == text_.size()) return false;
        if (text_[pos_] == '"') {
            std::string ignored;
            return string(ignored);
        }
        if (take('{')) {
            if (take('}')) return true;
            do {
                std::string key;
                if (!string(key) || !take(':') || !value(depth + 1)) return false;
                if (take('}')) return true;
            } while (take(','));
            return false;
        }
        if (take('[')) {
            if (take(']')) return true;
            do {
                if (!value(depth + 1)) return false;
                if (take(']')) return true;
            } while (take(','));
            return false;
        }
        for (const char* word : {"true", "false", "null"}) {
            const size_t length = std::char_traits<char>::length(word);
            if (text_.compare(pos_, length, word) == 0) {
                pos_ += length;
                return true;
            }
        }
        const size_t start = pos_;
        if (text_[pos_] == '-') ++pos_;
        if (pos_ == text_.size()) return false;
        if (text_[pos_] == '0') ++pos_;
        else {
            if (text_[pos_] < '1' || text_[pos_] > '9') return false;
            while (pos_ < text_.size() && std::isdigit(static_cast<unsigned char>(text_[pos_]))) ++pos_;
        }
        if (pos_ < text_.size() && text_[pos_] == '.') {
            ++pos_;
            const size_t digits = pos_;
            while (pos_ < text_.size() && std::isdigit(static_cast<unsigned char>(text_[pos_]))) ++pos_;
            if (digits == pos_) return false;
        }
        if (pos_ < text_.size() && (text_[pos_] == 'e' || text_[pos_] == 'E')) {
            ++pos_;
            if (pos_ < text_.size() && (text_[pos_] == '+' || text_[pos_] == '-')) ++pos_;
            const size_t digits = pos_;
            while (pos_ < text_.size() && std::isdigit(static_cast<unsigned char>(text_[pos_]))) ++pos_;
            if (digits == pos_) return false;
        }
        return pos_ > start;
    }
    const std::string& text_;
    size_t pos_ = 0;
};

bool parseVersion(const std::string& tag, std::array<unsigned, 3>& version) {
    size_t pos = (!tag.empty() && tag[0] == 'v') ? 1 : 0;
    for (size_t part = 0; part < 3; ++part) {
        if (pos == tag.size()) return part == 2;
        if (tag[pos] < '0' || tag[pos] > '9') return false;
        unsigned value = 0;
        do {
            unsigned digit = static_cast<unsigned>(tag[pos] - '0');
            if (value > (std::numeric_limits<unsigned>::max() - digit) / 10) return false;
            value = value * 10 + digit;
            ++pos;
        } while (pos < tag.size() && tag[pos] >= '0' && tag[pos] <= '9');
        version[part] = value;
        if (pos == tag.size()) return part >= 1;
        if (part == 2 || tag[pos++] != '.' || pos == tag.size()) return false;
    }
    return false;
}

#ifdef _WIN32
struct HttpHandle {
    HINTERNET value = nullptr;
    ~HttpHandle() { if (value) WinHttpCloseHandle(value); }
};

UpdateResult fetchRelease() {
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(15);
    HttpHandle session{WinHttpOpen(L"GenPulse-UpdateCheck", WINHTTP_ACCESS_TYPE_DEFAULT_PROXY,
                                   WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0)};
    if (!session.value || !WinHttpSetTimeouts(session.value, 3000, 3000, 3000, 3000))
        return {UpdateState::Error, {}};
    HttpHandle connection{WinHttpConnect(session.value, L"api.github.com", INTERNET_DEFAULT_HTTPS_PORT, 0)};
    if (!connection.value) return {UpdateState::Error, {}};
    HttpHandle request{WinHttpOpenRequest(connection.value, L"GET",
        L"/repos/burpeando/GenPulseOFX/releases/latest", nullptr, WINHTTP_NO_REFERER,
        WINHTTP_DEFAULT_ACCEPT_TYPES, WINHTTP_FLAG_SECURE)};
    if (!request.value) return {UpdateState::Error, {}};
    DWORD disable = WINHTTP_DISABLE_REDIRECTS;
    if (!WinHttpSetOption(request.value, WINHTTP_OPTION_DISABLE_FEATURE, &disable, sizeof(disable)) ||
        !WinHttpSendRequest(request.value, L"Accept: application/vnd.github+json\r\n",
                            -1, WINHTTP_NO_REQUEST_DATA, 0, 0, 0) ||
        !WinHttpReceiveResponse(request.value, nullptr))
        return {UpdateState::Error, {}};
    DWORD status = 0, size = sizeof(status);
    if (!WinHttpQueryHeaders(request.value, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                             WINHTTP_HEADER_NAME_BY_INDEX, &status, &size, WINHTTP_NO_HEADER_INDEX))
        return {UpdateState::Error, {}};
    if (status != 200) return evaluateReleaseResponse(status, {});
    std::string body;
    for (;;) {
        if (std::chrono::steady_clock::now() >= deadline) return {UpdateState::Error, {}};
        DWORD available = 0;
        if (!WinHttpQueryDataAvailable(request.value, &available)) return {UpdateState::Error, {}};
        if (!available) break;
        if (available > 1024 * 1024 || body.size() + available > 1024 * 1024)
            return {UpdateState::Error, {}};
        const size_t offset = body.size();
        body.resize(offset + available);
        DWORD read = 0;
        if (!WinHttpReadData(request.value, &body[offset], available, &read) || !read)
            return {UpdateState::Error, {}};
        body.resize(offset + read);
    }
    return evaluateReleaseResponse(status, body);
}
#else
UpdateResult fetchRelease() { return {UpdateState::Error, {}}; }
#endif
}

std::string installedVersion() {
    return std::to_string(kVersionMajor) + "." + std::to_string(kVersionMinor) +
           "." + std::to_string(kVersionPatch);
}

UpdateResult evaluateReleaseTag(const std::string& tag) {
    std::array<unsigned, 3> version{};
    if (!parseVersion(tag, version)) return {UpdateState::Error, {}};
    const std::array<unsigned, 3> installed{kVersionMajor, kVersionMinor, kVersionPatch};
    return {version > installed ? UpdateState::Available : UpdateState::Current, tag};
}

UpdateResult evaluateReleaseResponse(unsigned status, const std::string& body) {
    if (status == 404) return {UpdateState::NoRelease, {}};
    if (status != 200) return {UpdateState::Error, {}};
    std::string tag;
    if (!ReleaseJson(body).parse(tag)) return {UpdateState::Error, {}};
    return evaluateReleaseTag(tag);
}

std::string updateNoticeText(const UpdateResult& checked, bool spanish, bool richText) {
    switch (checked.state) {
    case UpdateState::Checking:
        return spanish ? u8"Buscando actualizaciones..." : "Checking for updates...";
    case UpdateState::Current:
        return spanish ? u8"No hay una versión más reciente." : "No newer version available.";
    case UpdateState::Available: {
        std::string text = spanish ? u8"¡HAY UNA NUEVA VERSIÓN! " : "NEW VERSION AVAILABLE! ";
        text += checked.version;
        return richText ? "<b><font color=\"#ff4040\">" + text + "</font></b>" : text;
    }
    case UpdateState::NoRelease:
        return spanish ? u8"No se encontró una versión pública; comprueba el repositorio."
                       : "No public release found; check the repository.";
    case UpdateState::Error:
        return spanish ? u8"No se pudo comprobar la versión; visita la página de versiones."
                       : "Could not check for updates; visit the releases page.";
    }
    return spanish ? u8"No se pudo comprobar la versión." : "Could not check for updates.";
}

void startUpdateCheck() {
    std::lock_guard<std::mutex> lock(updateMutex);
    if (started) return;
    started = true;
    try {
        updateThread = std::thread([] {
            UpdateResult checked = fetchRelease();
            std::lock_guard<std::mutex> guard(updateMutex);
            result = std::move(checked);
        });
    } catch (const std::system_error&) {
        result = {UpdateState::Error, {}};
    }
}

UpdateResult updateCheckResult() {
    std::lock_guard<std::mutex> lock(updateMutex);
    return result;
}

void finishUpdateCheck() {
    if (updateThread.joinable()) updateThread.join();
}

} // namespace genpulse
