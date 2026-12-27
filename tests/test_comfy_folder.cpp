// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "CacheKey.h"
#include "Json.h"

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>

#ifdef _WIN32
#include <windows.h>
#endif

namespace {
bool setEnvironment(const wchar_t* name, const std::filesystem::path& value) {
#ifdef _WIN32
    return SetEnvironmentVariableW(name, value.empty() ? nullptr : value.c_str()) != 0;
#else
    (void)name;
    (void)value;
    return false;
#endif
}
}

int main() {
#ifdef _WIN32
    using namespace genpulse;
    const auto temp = std::filesystem::temp_directory_path();
    const auto config = temp / (L"genpulse-test-" +
        std::to_wstring(std::chrono::steady_clock::now().time_since_epoch().count()) + L".json");
    const auto configured = temp / L"GenPulse configured folder";
    const auto overrideRoot = temp / L"GenPulse override folder";
    int failures = 0;
    auto check = [&](bool ok, const char* message) {
        if (!ok) {
            std::cerr << message << '\n';
            ++failures;
        }
    };
    check(setEnvironment(L"GENPULSE_CONFIG", config), "set test config");
    check(setEnvironment(L"GENPULSE_COMFY_DIR", {}), "clear root override");
    check(comfyRoot().empty() && comfyInputRoot().empty(), "missing configuration");
    {
        std::ofstream file(config, std::ios::binary);
        file << "{\"comfy_dir\":" << jsonEscape(configured.u8string()) << "}";
        check(file.good(), "write test configuration");
    }
    check(comfyRoot() == configured, "configured root");
    check(comfyInputRoot() == configured / "input", "configured input root");
    check(setEnvironment(L"GENPULSE_COMFY_DIR", overrideRoot), "set root override");
    check(comfyRoot() == overrideRoot, "environment overrides configuration");
    check(comfyInputRoot() == overrideRoot / "input", "input root uses environment override");
    std::error_code ec;
    check(std::filesystem::remove(config, ec) && !ec, "remove test configuration");
    return failures ? 1 : 0;
#else
    std::cerr << "Folder tests require Windows environment handling.\n";
    return 1;
#endif
}
