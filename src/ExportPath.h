// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#pragma once

#include <filesystem>
#include <string>

namespace genpulse {

class ComfyNodeEffect;

// Full Natron project file path, or empty when the project is unsaved/unknown.
std::filesystem::path hostProjectFile(const ComfyNodeEffect& effect);

// Folder that contains the open Natron project (.ntp parent). Empty if unknown.
std::filesystem::path hostProjectDirectory(const ComfyNodeEffect& effect);

// Parent directory for GenPulse_Results (not including the subfolder name).
// Project folder, then Settings, then Documents.
std::filesystem::path resolveExportRoot(const ComfyNodeEffect& effect);

// Non-empty savedTo on the node wins; otherwise resolveExportRoot.
std::filesystem::path resolveSaveDestRoot(const ComfyNodeEffect& effect, const std::string& savedToField);

// True when Save to is empty or still the Settings / Documents location.
bool saveToIsFallback(const std::string& field);

} // namespace genpulse