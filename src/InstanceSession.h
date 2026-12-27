// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#pragma once

#include "ofxsImageEffect.h"

#include <string>

namespace genpulse {

std::string newSessionId();
std::string instanceLabel(const OFX::ImageEffect& effect);

} // namespace genpulse