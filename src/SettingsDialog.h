// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
// Modal settings form. Writes the machine config; nothing is stored on the node.
#pragma once

#include <string>

namespace genpulse {

// Opens the settings dialog. Returns true if the user saved.
// On failure `error` is a short message. Cancel leaves `error` empty and returns false.
bool editSettings(std::string& error);

} // namespace genpulse
