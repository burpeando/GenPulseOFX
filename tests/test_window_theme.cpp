// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "SettingsDialog.h"
#include "WindowTheme.h"
#include "ofxsImageEffect.h"

#include <filesystem>
#include <iostream>
#include <string>

namespace genpulse {
void installNatronReadHook() {}
std::filesystem::path natronInitGuiSnippetPath() { return {}; }
}

namespace OFX {
ImageEffectHostDescription* getImageEffectHostDescription() { return nullptr; }
}

namespace {
int failures = 0;
HWND dialog = nullptr;
int timerTicks = 0;
int buttonDraws = 0;
DLGPROC originalDialogProc = nullptr;

void check(bool condition, const char* message) {
    if (!condition) {
        std::cerr << message << '\n';
        ++failures;
    }
}

BOOL CALLBACK findDialog(HWND window, LPARAM) {
    if (GetDlgItem(window, 1214) && GetDlgItem(window, IDCANCEL)) {
        dialog = window;
        return FALSE;
    }
    return TRUE;
}

void checkRoundedDrawing(HWND control, bool dark) {
    RECT bounds{};
    if (!control || !GetWindowRect(control, &bounds)) {
        check(false, "measure settings control");
        return;
    }
    const int width = bounds.right - bounds.left;
    const int height = bounds.bottom - bounds.top;
    HDC windowDc = GetWindowDC(control);
    HDC memoryDc = windowDc ? CreateCompatibleDC(windowDc) : nullptr;
    HBITMAP bitmap = memoryDc ? CreateCompatibleBitmap(windowDc, width, height) : nullptr;
    if (!bitmap) {
        check(false, "create settings drawing surface");
    } else {
        HGDIOBJ previous = SelectObject(memoryDc, bitmap);
        RECT area{0, 0, width, height};
        FillRect(memoryDc, &area, static_cast<HBRUSH>(GetStockObject(BLACK_BRUSH)));
        SendMessageW(control, WM_PRINT, reinterpret_cast<WPARAM>(memoryDc),
                     PRF_CLIENT | PRF_NONCLIENT | PRF_ERASEBKGND | PRF_CHILDREN);
        if (dark) {
            // The corner radius is 4 dialog units. A sample further in than that
            // lands on the control face, not on the painted corner.
            const COLORREF background = RGB(32, 32, 32);
            check(GetPixel(memoryDc, 0, 0) == background &&
                      GetPixel(memoryDc, width - 1, 0) == background,
                  "settings control paints rounded corners");
            check(GetPixel(memoryDc, width / 2, height / 2) != background,
                  "settings control keeps its face inside the rounded shape");
        }
        SelectObject(memoryDc, previous);
        DeleteObject(bitmap);
    }
    if (memoryDc) DeleteDC(memoryDc);
    if (windowDc) ReleaseDC(control, windowDc);
}

INT_PTR CALLBACK observeDialog(HWND window, UINT message, WPARAM wp, LPARAM lp) {
    if (message == WM_NOTIFY) {
        const auto* header = reinterpret_cast<const NMHDR*>(lp);
        if (header && header->code == NM_CUSTOMDRAW && header->idFrom == IDCANCEL)
            ++buttonDraws;
    }
    return originalDialogProc(window, message, wp, lp);
}

void CALLBACK exerciseDialog(HWND, UINT, UINT_PTR timer, DWORD) {
    EnumThreadWindows(GetCurrentThreadId(), findDialog, 0);
    if (!dialog) {
        if (++timerTicks >= 50) {
            KillTimer(nullptr, timer);
            PostQuitMessage(1);
        }
        return;
    }
    KillTimer(nullptr, timer);

    const int editIds[] = {1201, 1202, 1203, 1204, 1205, 1206, 1207,
                           1209, 1210, 1211, 1212, 1213};
    for (int id : editIds) {
        HWND edit = GetDlgItem(dialog, id);
        check(edit && !(GetWindowLongPtrW(edit, GWL_STYLE) & WS_BORDER),
              "settings text fields have no border");
    }
    genpulse::WindowTheme theme;
    theme.refresh(dialog);
    const int roundedIds[] = {1201, 1202, 1203, 1204, 1205, 1206, 1207, 1209,
                              1210, 1211, 1212, 1213, 1214, 1301, 1302, 1305,
                              1306, 1307, 1308, IDOK, IDCANCEL};
    RECT corner{0, 0, 10, 0};
    check(MapDialogRect(dialog, &corner) != 0, "measure scaled corner size");
    for (int id : roundedIds)
        checkRoundedDrawing(GetDlgItem(dialog, id), theme.dark());
    HWND address = GetDlgItem(dialog, 1203);
    check(SetWindowTextW(address, L"test-address") != 0, "settings field remains editable");
    wchar_t text[32]{};
    check(GetWindowTextW(address, text, 32) == 12 && std::wstring(text) == L"test-address",
          "settings field retains entered text");
    SendMessageW(address, EM_SETSEL, 12, 12);
    SendMessageW(address, WM_CHAR, L'!', 1);
    check(GetWindowTextW(address, text, 32) == 13 && std::wstring(text) == L"test-address!",
          "rounded text fields accept typing");
    RECT addressBounds{};
    GetWindowRect(address, &addressBounds);
    const int resizedWidth = addressBounds.right - addressBounds.left + 10;
    SetWindowPos(address, nullptr, 0, 0, resizedWidth, addressBounds.bottom - addressBounds.top,
                 SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE);
    checkRoundedDrawing(address, theme.dark());

    HWND language = GetDlgItem(dialog, 1214);
    check(SendMessageW(language, CB_GETCOUNT, 0, 0) == 2, "language choices are available");
    SendMessageW(language, CB_SHOWDROPDOWN, TRUE, 0);
    check(SendMessageW(language, CB_GETDROPPEDSTATE, 0, 0) != 0, "rounded dropdown opens");
    SendMessageW(language, CB_SHOWDROPDOWN, FALSE, 0);
    check(SendMessageW(language, CB_SETCURSEL, 1, 0) == 1, "language can be selected");
    SendMessageW(dialog, WM_SETTINGCHANGE, 0, 0);
    SendMessageW(dialog, WM_THEMECHANGED, 0, 0);
    check(SendMessageW(language, CB_GETCURSEL, 0, 0) == 1, "theme refresh retains selection");
    check(GetWindowTextW(address, text, 32) == 13 && std::wstring(text) == L"test-address!",
          "theme refresh retains entered text");

    std::cout << "System theme: " << (theme.dark() ? "dark" : "system colors") << '\n';
    if (theme.dark()) {
        HDC dc = GetDC(dialog);
        check(dc != nullptr, "obtain dialog DC");
        if (dc) {
            HBRUSH field = theme.controlColor(WM_CTLCOLOREDIT, dc, language);
            check(field != nullptr && GetTextColor(dc) == RGB(240, 240, 240),
                  "dark fields use a readable foreground");
            ReleaseDC(dialog, dc);
        }
        check(SendMessageW(dialog, WM_CTLCOLORDLG, 0, 0) != 0, "dialog uses dark background");
    } else {
        check(theme.background() == GetSysColorBrush(COLOR_BTNFACE),
              "light and high-contrast modes use system colors");
    }
    originalDialogProc = reinterpret_cast<DLGPROC>(SetWindowLongPtrW(
        dialog, DWLP_DLGPROC, reinterpret_cast<LONG_PTR>(&observeDialog)));
    check(originalDialogProc != nullptr, "observe settings button rendering");
    if (originalDialogProc) {
        HWND button = GetDlgItem(dialog, IDCANCEL);
        HDC dc = GetDC(button);
        if (dc) {
            SendMessageW(button, WM_PRINTCLIENT, reinterpret_cast<WPARAM>(dc), PRF_CLIENT);
            ReleaseDC(button, dc);
        }
        check(buttonDraws > 0, "button uses custom drawing without a host manifest");
        SetWindowLongPtrW(dialog, DWLP_DLGPROC, reinterpret_cast<LONG_PTR>(originalDialogProc));
    }
    RedrawWindow(dialog, nullptr, nullptr, RDW_INVALIDATE | RDW_ALLCHILDREN | RDW_UPDATENOW);
    SendMessageW(GetDlgItem(dialog, IDCANCEL), BM_CLICK, 0, 0);
}
}

int main() {
    using genpulse::useDarkWindowTheme;
    check(useDarkWindowTheme(false, 255, 255, 255), "light foreground selects dark mode");
    check(!useDarkWindowTheme(false, 0, 0, 0), "dark foreground selects light mode");
    check(!useDarkWindowTheme(true, 255, 255, 255), "high contrast always uses system colors");
    check(!useDarkWindowTheme(false, 128, 128, 128), "brightness boundary is not light");
    check(useDarkWindowTheme(false, 129, 129, 129), "brightness above boundary is light");

    HDESK originalDesktop = GetThreadDesktop(GetCurrentThreadId());
    const std::wstring name = L"GenPulseThemeTest-" + std::to_wstring(GetCurrentProcessId());
    HDESK desktop = CreateDesktopW(name.c_str(), nullptr, nullptr, 0,
                                    GENERIC_ALL, nullptr);
    if (!desktop || !SetThreadDesktop(desktop)) {
        std::cerr << "Could not create an isolated desktop for the settings test.\n";
        if (desktop) CloseDesktop(desktop);
        return 1;
    }
    SetEnvironmentVariableW(L"GENPULSE_CONFIG", L"?:\\GenPulseThemeTest\\config.json");
    const UINT_PTR timer = SetTimer(nullptr, 0, 100, exerciseDialog);
    check(timer != 0, "create settings test timer");
    if (timer) {
        std::string error;
        const bool saved = genpulse::editSettings(error);
        KillTimer(nullptr, timer);
        check(dialog != nullptr, "settings dialog opened");
        check(!saved && error.empty(), "cancel closes without saving");
    }
    check(SetThreadDesktop(originalDesktop) != 0, "restore test thread desktop");
    check(CloseDesktop(desktop) != 0, "close isolated desktop");
    return failures ? 1 : 0;
}
