// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
// Branding icon for GenPulse popup windows.
#pragma once

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>

namespace genpulse {

// Loads Resources/studio.burp.genpulse.GenPulseNode.png and sets the window icons.
void applyWindowIcon(HWND window);

// MessageBox that uses the GenPulse icon on its title bar.
int showMessageBox(HWND owner, const wchar_t* text, const wchar_t* caption, UINT type);

} // namespace genpulse
#endif
