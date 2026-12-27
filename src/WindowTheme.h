// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#pragma once

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <commctrl.h>

namespace genpulse {

bool useDarkWindowTheme(bool highContrast, BYTE red, BYTE green, BYTE blue);
int settingsCornerDiameter(HWND dialog);

class WindowTheme {
public:
    WindowTheme();
    ~WindowTheme();
    WindowTheme(const WindowTheme&) = delete;
    WindowTheme& operator=(const WindowTheme&) = delete;

    void refresh(HWND window);
    bool dark() const { return dark_; }
    HBRUSH background() const;
    COLORREF text() const;
    HBRUSH controlColor(UINT message, HDC dc, HWND control) const;
    LRESULT drawButton(const NMCUSTOMDRAW& draw) const;
    void drawComboItem(const DRAWITEMSTRUCT& item) const;

private:
    HBRUSH background_ = nullptr;
    HBRUSH field_ = nullptr;
    bool dark_ = false;
};

} // namespace genpulse
#endif
