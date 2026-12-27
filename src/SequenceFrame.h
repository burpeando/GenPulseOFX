// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#pragma once

#include <cmath>

namespace genpulse {

inline double sequenceFrameValue(double value, bool fusion) {
    return fusion ? std::round(value) : value;
}

} // namespace genpulse
