// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#pragma once

#include "FrameFile.h"

#include <filesystem>

namespace genpulse {

bool writeExrAtomic(const std::filesystem::path& path, const Frame& frame);
bool exrFrameMatches(const std::filesystem::path& path, const Frame& frame);

} // namespace genpulse
