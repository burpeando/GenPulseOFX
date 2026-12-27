// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "WindowTheme.h"

#ifdef _WIN32
#include <dwmapi.h>
#include <roapi.h>
#include <winrt/Windows.UI.ViewManagement.h>

#include <string>

namespace genpulse {
namespace {
constexpr COLORREF kBackground = RGB(32, 32, 32);
constexpr COLORREF kField = RGB(45, 45, 45);
constexpr COLORREF kText = RGB(240, 240, 240);
constexpr COLORREF kDisabledText = RGB(150, 150, 150);
constexpr COLORREF kButton = RGB(55, 55, 55);
constexpr COLORREF kButtonHot = RGB(75, 75, 75);
constexpr COLORREF kButtonPressed = RGB(90, 90, 90);

bool systemUsesDarkTheme() {
    HIGHCONTRASTW highContrast{sizeof(highContrast)};
    if (!SystemParametersInfoW(SPI_GETHIGHCONTRAST, sizeof(highContrast), &highContrast, 0)) {
        OutputDebugStringW(L"GenPulse: could not read high-contrast settings; using system colors.\n");
        return false;
    }
    if ((highContrast.dwFlags & HCF_HIGHCONTRASTON) != 0) return false;

    HRESULT initialized = RoInitialize(RO_INIT_MULTITHREADED);
    if (initialized == RPC_E_CHANGED_MODE) initialized = RoInitialize(RO_INIT_SINGLETHREADED);
    if (FAILED(initialized)) {
        OutputDebugStringW(L"GenPulse: could not initialize Windows theme detection; using system colors.\n");
        return false;
    }

    bool dark = false;
    try {
        using namespace winrt::Windows::UI::ViewManagement;
        const auto foreground = UISettings().GetColorValue(UIColorType::Foreground);
        dark = useDarkWindowTheme(false, foreground.R, foreground.G, foreground.B);
    } catch (const winrt::hresult_error&) {
        OutputDebugStringW(L"GenPulse: could not read Windows theme colors; using system colors.\n");
    }
    RoUninitialize();
    return dark;
}
} // namespace

bool useDarkWindowTheme(bool highContrast, BYTE red, BYTE green, BYTE blue) {
    return !highContrast && (2 * red + 5 * green + blue > 8 * 128);
}

int settingsCornerDiameter(HWND dialog) {
    RECT radius{0, 0, 4, 0};
    if (!MapDialogRect(dialog, &radius)) {
        OutputDebugStringW(L"GenPulse: could not scale settings control corners.\n");
        return 0;
    }
    return radius.right;
}

WindowTheme::WindowTheme()
    : background_(CreateSolidBrush(kBackground)), field_(CreateSolidBrush(kField)) {
    if (!background_ || !field_)
        OutputDebugStringW(L"GenPulse: could not create theme brushes; using system colors.\n");
}

WindowTheme::~WindowTheme() {
    if (background_) DeleteObject(background_);
    if (field_) DeleteObject(field_);
}

void WindowTheme::refresh(HWND window) {
    dark_ = background_ && field_ && systemUsesDarkTheme();
    const BOOL useDarkTitle = dark_ ? TRUE : FALSE;
    // Older Windows versions may not support this optional title-bar attribute.
    if (FAILED(DwmSetWindowAttribute(window, DWMWA_USE_IMMERSIVE_DARK_MODE,
                                     &useDarkTitle, sizeof(useDarkTitle))) && dark_)
        OutputDebugStringW(L"GenPulse: dark window title bars are not available.\n");
    RedrawWindow(window, nullptr, nullptr, RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN);
}

HBRUSH WindowTheme::background() const {
    return dark_ ? background_ : GetSysColorBrush(COLOR_BTNFACE);
}

COLORREF WindowTheme::text() const {
    return dark_ ? kText : GetSysColor(COLOR_BTNTEXT);
}

HBRUSH WindowTheme::controlColor(UINT message, HDC dc, HWND control) const {
    if (!dark_) return nullptr;
    const bool field = message == WM_CTLCOLOREDIT || message == WM_CTLCOLORLISTBOX;
    const COLORREF background = field ? kField : kBackground;
    SetBkColor(dc, background);
    SetTextColor(dc, IsWindowEnabled(control) ? kText : kDisabledText);
    return field ? field_ : background_;
}

LRESULT WindowTheme::drawButton(const NMCUSTOMDRAW& draw) const {
    if (!dark_ || draw.dwDrawStage != CDDS_PREPAINT) return CDRF_DODEFAULT;
    const bool disabled = (draw.uItemState & CDIS_DISABLED) != 0;
    const COLORREF fill = disabled ? kBackground :
        (draw.uItemState & CDIS_SELECTED) ? kButtonPressed :
        (draw.uItemState & CDIS_HOT) ? kButtonHot : kButton;
    HBRUSH brush = CreateSolidBrush(fill);
    HPEN pen = CreatePen(PS_SOLID, 1, GetSysColor(COLOR_3DSHADOW));
    const int diameter = settingsCornerDiameter(GetParent(draw.hdr.hwndFrom));
    if (!brush || !pen || !diameter) {
        if (brush) DeleteObject(brush);
        if (pen) DeleteObject(pen);
        OutputDebugStringW(L"GenPulse: could not draw a themed button.\n");
        return CDRF_DODEFAULT;
    }
    HGDIOBJ oldBrush = SelectObject(draw.hdc, brush);
    HGDIOBJ oldPen = SelectObject(draw.hdc, pen);
    RoundRect(draw.hdc, draw.rc.left, draw.rc.top, draw.rc.right, draw.rc.bottom,
              diameter, diameter);
    SelectObject(draw.hdc, oldBrush);
    SelectObject(draw.hdc, oldPen);
    DeleteObject(brush);
    DeleteObject(pen);
    if (draw.uItemState & CDIS_DEFAULT) {
        RECT inner = draw.rc;
        InflateRect(&inner, -1, -1);
        HPEN highlight = CreatePen(PS_SOLID, 1, GetSysColor(COLOR_HIGHLIGHT));
        if (highlight) {
            HGDIOBJ previousPen = SelectObject(draw.hdc, highlight);
            HGDIOBJ previousBrush = SelectObject(draw.hdc, GetStockObject(HOLLOW_BRUSH));
            RoundRect(draw.hdc, inner.left, inner.top, inner.right, inner.bottom,
                      diameter, diameter);
            SelectObject(draw.hdc, previousBrush);
            SelectObject(draw.hdc, previousPen);
            DeleteObject(highlight);
        } else {
            OutputDebugStringW(L"GenPulse: could not draw the default button outline.\n");
        }
    }
    wchar_t caption[256]{};
    GetWindowTextW(draw.hdr.hwndFrom, caption, static_cast<int>(sizeof(caption) / sizeof(caption[0])));
    SetBkMode(draw.hdc, TRANSPARENT);
    SetTextColor(draw.hdc, disabled ? kDisabledText : kText);
    RECT rect = draw.rc;
    DrawTextW(draw.hdc, caption, -1, &rect, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    if (draw.uItemState & CDIS_FOCUS) {
        InflateRect(&rect, -3, -3);
        DrawFocusRect(draw.hdc, &rect);
    }
    return CDRF_SKIPDEFAULT;
}

void WindowTheme::drawComboItem(const DRAWITEMSTRUCT& item) const {
    const bool selected = (item.itemState & ODS_SELECTED) != 0;
    const bool disabled = (item.itemState & (ODS_DISABLED | ODS_GRAYED)) != 0;
    const COLORREF background = selected ? GetSysColor(COLOR_HIGHLIGHT) :
        dark_ ? kField : GetSysColor(COLOR_WINDOW);
    const COLORREF foreground = selected ? GetSysColor(COLOR_HIGHLIGHTTEXT) :
        dark_ ? (disabled ? kDisabledText : kText) :
        GetSysColor(disabled ? COLOR_GRAYTEXT : COLOR_WINDOWTEXT);
    SetBkColor(item.hDC, background);
    SetTextColor(item.hDC, foreground);
    ExtTextOutW(item.hDC, 0, 0, ETO_OPAQUE, &item.rcItem, nullptr, 0, nullptr);
    if (item.itemID != static_cast<UINT>(-1)) {
        const LRESULT length = SendMessageW(item.hwndItem, CB_GETLBTEXTLEN, item.itemID, 0);
        if (length != CB_ERR) {
            std::wstring value(static_cast<size_t>(length) + 1, L'\0');
            if (SendMessageW(item.hwndItem, CB_GETLBTEXT, item.itemID,
                             reinterpret_cast<LPARAM>(value.data())) != CB_ERR) {
                RECT rect = item.rcItem;
                rect.left += 3;
                DrawTextW(item.hDC, value.c_str(), static_cast<int>(length), &rect,
                          DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX);
            }
        }
    }
    if (item.itemState & ODS_FOCUS) DrawFocusRect(item.hDC, &item.rcItem);
}

} // namespace genpulse
#endif
