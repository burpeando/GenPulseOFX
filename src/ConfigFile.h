// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
// Where config.json lives. The plugin and the launcher must agree.
#pragma once

#include <filesystem>
#include <string>

namespace genpulse {

// $GENPULSE_CONFIG, else %LOCALAPPDATA%\GenPulse\config.json.
std::filesystem::path bridgeConfigFile();

// core/ and daemon/ shipped inside the OFX bundle. Empty if this build has none.
std::filesystem::path bundledBridgeRoot();

// venv\Scripts\python.exe, python_embeded\python.exe, or the portable folder beside ComfyUI.
std::wstring detectComfyPython(const std::filesystem::path& comfyDir);

// Read a string field from config.json (empty if missing).
std::string readConfigString(const char* key);

} // namespace genpulse
