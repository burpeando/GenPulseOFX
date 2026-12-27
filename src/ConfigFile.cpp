// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "ConfigFile.h"

#include "Json.h"

#include <fstream>
#include <string>

#ifndef _WIN32
#include <cstdlib>
#ifdef _MSC_VER
#pragma warning(disable : 4996)
#endif
#else
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#endif

namespace genpulse {

namespace {

std::string readConfigFileText() {
    std::ifstream in(bridgeConfigFile());
    if (!in)
        return {};
    return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

} // namespace

std::string readConfigString(const char* key) {
    const std::string json = readConfigFileText();
    if (json.empty() || !key || !*key)
        return {};
    return jsonGetString(json, key);
}

#ifdef _WIN32

namespace {
std::wstring envVar(const wchar_t* name) {
    DWORD n = GetEnvironmentVariableW(name, nullptr, 0);
    if (n == 0) return {};
    std::wstring value(n, L'\0');
    DWORD got = GetEnvironmentVariableW(name, value.data(), n);
    if (got == 0 || got >= n) return {};
    value.resize(got);
    return value;
}
} // namespace

std::filesystem::path bridgeConfigFile() {
    if (std::wstring overridePath = envVar(L"GENPULSE_CONFIG"); !overridePath.empty())
        return std::filesystem::path(overridePath);
    std::wstring root = envVar(L"LOCALAPPDATA");
    if (root.empty()) root = envVar(L"TEMP");
    if (root.empty()) return std::filesystem::path(L".") / L"GenPulse" / L"config.json";
    return std::filesystem::path(root) / L"GenPulse" / L"config.json";
}

std::filesystem::path bundledBridgeRoot() {
    HMODULE module = nullptr;
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                            reinterpret_cast<LPCWSTR>(&bundledBridgeRoot), &module))
        return {};
    std::wstring path(32768, L'\0');
    const DWORD n = GetModuleFileNameW(module, path.data(), static_cast<DWORD>(path.size()));
    if (n == 0 || n >= path.size()) return {};
    path.resize(n);
    // .../Contents/Win64/GenPulseOFX.ofx -> .../Contents/Resources/bridge
    const auto root = std::filesystem::path(path).parent_path().parent_path() / L"Resources" / L"bridge";
    std::error_code ec;
    if (!std::filesystem::is_regular_file(root / L"daemon" / L"__main__.py", ec)) return {};
    return root;
}

std::wstring detectComfyPython(const std::filesystem::path& comfyDir) {
    if (comfyDir.empty()) return {};
    const std::filesystem::path candidates[] = {
        comfyDir / L"venv" / L"Scripts" / L"python.exe",
        comfyDir / L".venv" / L"Scripts" / L"python.exe",
        comfyDir / L"python_embeded" / L"python.exe",
        comfyDir.parent_path() / L"python_embeded" / L"python.exe",
    };
    std::error_code ec;
    for (const auto& candidate : candidates) {
        if (std::filesystem::is_regular_file(candidate, ec)) return candidate.wstring();
    }
    return {};
}

#else

std::filesystem::path bridgeConfigFile() {
    if (const char* overridePath = std::getenv("GENPULSE_CONFIG"); overridePath && *overridePath)
        return std::filesystem::path(overridePath);
    std::filesystem::path root = ".";
    if (const char* local = std::getenv("LOCALAPPDATA"); local && *local)
        root = local;
    else if (const char* temp = std::getenv("TEMP"); temp && *temp)
        root = temp;
    return root / "GenPulse" / "config.json";
}

std::filesystem::path bundledBridgeRoot() { return {}; }

std::wstring detectComfyPython(const std::filesystem::path&) { return {}; }

#endif

} // namespace genpulse
