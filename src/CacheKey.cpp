// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "CacheKey.h"
#include "ConfigFile.h"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <system_error>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace genpulse {

void Hasher::bytes(const void* data, size_t n) {
    const unsigned char* p = static_cast<const unsigned char*>(data);
    for (size_t i = 0; i < n; ++i) {
        h_ ^= p[i];
        h_ *= 1099511628211ULL;
    }
}

void Hasher::f64(double v) {
    if (v == 0.0) v = 0.0; // fold -0.0 into +0.0
    uint64_t bits;
    std::memcpy(&bits, &v, sizeof bits);
    u64(bits);
}

std::string toHex(uint64_t v) {
    char buf[17];
    std::snprintf(buf, sizeof buf, "%016llx", static_cast<unsigned long long>(v));
    return buf;
}

std::filesystem::path comfyRoot() {
#ifdef _WIN32
    DWORD size = GetEnvironmentVariableW(L"GENPULSE_COMFY_DIR", nullptr, 0);
    if (size > 1) {
        std::wstring value(size, L'\0');
        DWORD got = GetEnvironmentVariableW(L"GENPULSE_COMFY_DIR", value.data(), size);
        if (got > 0 && got < size) {
            value.resize(got);
            return std::filesystem::path(value);
        }
    }
#else
    if (const char* env = std::getenv("GENPULSE_COMFY_DIR"); env && *env)
        return std::filesystem::path(env);
#endif
    const std::string configured = readConfigString("comfy_dir");
    if (configured.empty()) return {};
    return std::filesystem::u8path(configured);
}

std::filesystem::path comfyInputRoot() {
    const auto root = comfyRoot();
    return root.empty() ? std::filesystem::path{} : root / "input";
}

std::filesystem::path comfyInputPath(const std::string& key, const std::string& slot) {
    return comfyInputRoot() / ("genpulse_" + key + "_" + slot + ".cbf");
}

std::filesystem::path comfyInputSequenceDir(const std::string& key, const std::string& slot) {
    return comfyInputRoot() / ("genpulse_" + key + "_" + slot);
}

std::filesystem::path comfyInputSequenceFramePath(const std::string& key, const std::string& slot, long host) {
    const auto dir = comfyInputSequenceDir(key, slot);
    std::error_code ec;
    const auto exr = dir / (std::to_string(host) + ".exr");
    if (std::filesystem::is_regular_file(exr, ec)) return exr;
    return dir / (std::to_string(host) + ".cbf");
}

} // namespace genpulse
