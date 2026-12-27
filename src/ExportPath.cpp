// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "ExportPath.h"

#include "ComfyNodeEffect.h"
#include "ConfigFile.h"
#include "Json.h"
#include "NatronInsert.h"

#include "ofxsImageEffect.h"

#include <algorithm>
#include <cctype>
#include <fstream>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <shlobj.h>
#pragma comment(lib, "shell32.lib")
#endif

namespace genpulse {

namespace {

std::string projectFileFromHook() {
    return natronProjectPath();
}

std::string pathKey(const std::filesystem::path& path) {
    std::string key = path.lexically_normal().generic_u8string();
    for (char& c : key)
        c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    while (!key.empty() && key.back() == '/')
        key.pop_back();
    return key;
}

bool samePath(const std::filesystem::path& a, const std::filesystem::path& b) {
    if (a.empty() || b.empty())
        return false;
    std::error_code ec;
    if (std::filesystem::exists(a, ec) && std::filesystem::exists(b, ec)) {
        if (std::filesystem::equivalent(a, b, ec))
            return true;
    }
    return pathKey(a) == pathKey(b);
}

std::filesystem::path directoryForProjectPath(const std::string& projectPath) {
    if (projectPath.empty())
        return {};
    std::error_code ec;
    const std::filesystem::path path = std::filesystem::u8path(projectPath);
    if (std::filesystem::is_directory(path, ec))
        return path;
    const auto parent = path.parent_path();
    if (parent.empty() || !std::filesystem::exists(parent, ec))
        return {};
    return parent;
}

std::string tryHostProjectFile(const ComfyNodeEffect& effect) {
    static const char* kProps[] = {
        "NatronOfxImageEffectPropProjectPath",
        "fr.inria.openfx.natron:projectFile",
        "NatronProjectPath",
        "OfxImageEffectPropProjectFile",
    };
    try {
        const OFX::PropertySet& ps = effect.getPropertySet();
        for (const char* name : kProps) {
            const std::string value = ps.propGetString(name, false);
            if (!value.empty())
                return value;
        }
    } catch (...) {
    }
    return {};
}

#ifdef _WIN32
std::filesystem::path documentsFolder() {
    wchar_t path[MAX_PATH]{};
    if (SUCCEEDED(SHGetFolderPathW(nullptr, CSIDL_MYDOCUMENTS, nullptr, SHGFP_TYPE_CURRENT, path)) &&
        path[0] != L'\0') {
        return std::filesystem::path(path);
    }
    if (const char* home = std::getenv("USERPROFILE"); home && *home)
        return std::filesystem::path(home) / "Documents";
    return std::filesystem::path(".");
}
#else
std::filesystem::path documentsFolder() {
    if (const char* home = std::getenv("HOME"); home && *home)
        return std::filesystem::path(home) / "Documents";
    return std::filesystem::path(".");
}
#endif

constexpr const char* kResultsSubfolder = "GenPulse_Results";

std::filesystem::path parentOfResultsFolder(std::filesystem::path path) {
    if (path.empty())
        return path;
    if (path.parent_path().filename() == kResultsSubfolder)
        return path.parent_path().parent_path();
    if (path.filename() == kResultsSubfolder)
        return path.parent_path();
    return path;
}

} // namespace

std::filesystem::path hostProjectFile(const ComfyNodeEffect& effect) {
    for (const std::string& path : {tryHostProjectFile(effect), projectFileFromHook()}) {
        if (path.empty()) continue;
        const auto project = std::filesystem::u8path(path);
        std::string extension = project.extension().string();
        std::transform(extension.begin(), extension.end(), extension.begin(),
                       [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
        if (extension == ".ntp") return project.lexically_normal();
    }
    return {};
}

std::filesystem::path hostProjectDirectory(const ComfyNodeEffect& effect) {
    if (const auto dir = directoryForProjectPath(tryHostProjectFile(effect)); !dir.empty())
        return dir;
    return directoryForProjectPath(projectFileFromHook());
}

bool saveToIsFallback(const std::string& field) {
    if (field.empty())
        return true;
    const auto given = std::filesystem::u8path(field);
    const auto root = parentOfResultsFolder(given);
    if (samePath(root, documentsFolder()) || samePath(given, documentsFolder()))
        return true;
    if (const std::string configured = readConfigString("results_export_dir"); !configured.empty()) {
        const auto settings = std::filesystem::u8path(configured);
        if (samePath(root, settings) || samePath(given, settings))
            return true;
        if (samePath(root, parentOfResultsFolder(settings)))
            return true;
    }
    return false;
}

std::filesystem::path resolveSaveDestRoot(const ComfyNodeEffect& effect, const std::string& savedToField) {
    if (!savedToField.empty() && !saveToIsFallback(savedToField))
        return parentOfResultsFolder(std::filesystem::u8path(savedToField));
    return resolveExportRoot(effect);
}

std::filesystem::path resolveExportRoot(const ComfyNodeEffect& effect) {
    if (const auto parent = hostProjectDirectory(effect); !parent.empty())
        return parent;

    if (const std::string configured = readConfigString("results_export_dir"); !configured.empty())
        return std::filesystem::u8path(configured);

    return documentsFolder();
}

} // namespace genpulse