// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "ExportProgress.h"
#include "WindowIcon.h"
#include "WindowTheme.h"

#include <algorithm>
#include <chrono>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#endif

namespace genpulse {

#ifdef _WIN32

namespace {

constexpr wchar_t kProgressWindowClass[] = L"GenPulseExportProgress";
constexpr UINT_PTR kTimerId = 1;
constexpr UINT kTimerMs = 80;
constexpr std::chrono::milliseconds kShowAfter(600);
constexpr int kWidth = 440;
constexpr int kHeight = 104;

struct WindowData {
    ExportProgress::State* state = nullptr;
    std::chrono::steady_clock::time_point started;
    bool shown = false;
    WindowTheme theme;
};

std::wstring widen(const std::string& text) {
    if (text.empty()) return {};
    const int n = MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
    if (n <= 0) return {};
    std::wstring wide(static_cast<size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), wide.data(), n);
    return wide;
}

void paint(HWND hwnd, const WindowData& data) {
    PAINTSTRUCT ps;
    HDC dc = BeginPaint(hwnd, &ps);
    RECT client{};
    GetClientRect(hwnd, &client);
    FillRect(dc, &client, data.theme.background());

    std::string heading, detail;
    {
        std::lock_guard<std::mutex> lock(data.state->mu);
        heading = data.state->heading;
        detail = data.state->detail;
    }
    const long done = data.state->done.load();
    const long total = data.state->total.load();
    const auto seconds = std::chrono::duration_cast<std::chrono::seconds>(
        std::chrono::steady_clock::now() - data.started).count();

    SelectObject(dc, GetStockObject(DEFAULT_GUI_FONT));
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, data.theme.text());

    std::wstring line1 = widen(heading);
    if (total > 0) line1 += L"  " + std::to_wstring(std::min(done, total)) + L"/" + std::to_wstring(total);
    line1 += L"  (" + std::to_wstring(seconds) + L" s)";
    RECT r1{12, 10, client.right - 12, 28};
    DrawTextW(dc, line1.c_str(), -1, &r1, DT_LEFT | DT_SINGLELINE | DT_END_ELLIPSIS);

    const std::wstring line2 = widen(detail);
    RECT r2{12, 30, client.right - 12, 48};
    DrawTextW(dc, line2.c_str(), -1, &r2, DT_LEFT | DT_SINGLELINE | DT_PATH_ELLIPSIS);

    RECT bar{12, 54, client.right - 12, 70};
    FrameRect(dc, &bar, data.theme.dark() ? static_cast<HBRUSH>(GetStockObject(GRAY_BRUSH))
                                          : GetSysColorBrush(COLOR_BTNTEXT));
    if (total > 0) {
        RECT fill = bar;
        InflateRect(&fill, -1, -1);
        const long width = fill.right - fill.left;
        fill.right = fill.left + static_cast<LONG>(width * std::min(done, total) / total);
        FillRect(dc, &fill, GetSysColorBrush(COLOR_HIGHLIGHT));
    } else {
        // Unknown length: a sweeping block shows the window is alive.
        RECT fill = bar;
        InflateRect(&fill, -1, -1);
        const long width = fill.right - fill.left;
        const long block = width / 5;
        const long offset = static_cast<long>((GetTickCount() / 10) % (width - block));
        fill.left += offset;
        fill.right = fill.left + block;
        FillRect(dc, &fill, GetSysColorBrush(COLOR_HIGHLIGHT));
    }

    RECT r3{12, 76, client.right - 12, 94};
    DrawTextW(dc, L"The host window may not respond until the export finishes.", -1, &r3,
              DT_LEFT | DT_SINGLELINE | DT_END_ELLIPSIS);
    EndPaint(hwnd, &ps);
}

LRESULT CALLBACK progressWndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    auto* data = reinterpret_cast<WindowData*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
    switch (msg) {
    case WM_SETTINGCHANGE:
    case WM_SYSCOLORCHANGE:
    case WM_THEMECHANGED:
        if (data) data->theme.refresh(hwnd);
        break;
    case WM_TIMER:
        if (!data) return 0;
        if (data->state->stop.load()) {
            DestroyWindow(hwnd);
            return 0;
        }
        if (!data->shown && std::chrono::steady_clock::now() - data->started >= kShowAfter) {
            data->shown = true;
            ShowWindow(hwnd, SW_SHOWNOACTIVATE);
        }
        if (data->shown) InvalidateRect(hwnd, nullptr, FALSE);
        return 0;
    case WM_ERASEBKGND:
        return 1;
    case WM_PAINT:
        if (data) paint(hwnd, *data);
        else ValidateRect(hwnd, nullptr);
        return 0;
    case WM_MOUSEACTIVATE:
        return MA_NOACTIVATE;
    case WM_GETMINMAXINFO: {
        auto* info = reinterpret_cast<MINMAXINFO*>(lp);
        RECT frame{0, 0, kWidth, kHeight};
        AdjustWindowRectEx(&frame, WS_POPUP | WS_CAPTION | WS_THICKFRAME, FALSE,
                           WS_EX_TOPMOST | WS_EX_TOOLWINDOW);
        info->ptMinTrackSize.x = frame.right - frame.left;
        info->ptMinTrackSize.y = frame.bottom - frame.top;
        return 0;
    }
    case WM_DESTROY:
        PostQuitMessage(0);
        return 0;
    default:
        break;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

void runWindow(std::shared_ptr<ExportProgress::State> state) {
    HMODULE module = nullptr;
    GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                       reinterpret_cast<LPCWSTR>(&progressWndProc), &module);

    WNDCLASSW windowClass{};
    windowClass.lpfnWndProc = progressWndProc;
    windowClass.hInstance = module;
    windowClass.lpszClassName = kProgressWindowClass;
    windowClass.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512)); // IDC_ARROW
    RegisterClassW(&windowClass);

    RECT work{};
    SystemParametersInfoW(SPI_GETWORKAREA, 0, &work, 0);
    const int x = work.left + ((work.right - work.left) - kWidth) / 2;
    const int y = work.top + ((work.bottom - work.top) - kHeight) / 2;

    WindowData data;
    data.state = state.get();
    data.started = std::chrono::steady_clock::now();

    HWND hwnd = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                                kProgressWindowClass, L"GenPulse",
                                WS_POPUP | WS_CAPTION | WS_THICKFRAME, x, y, kWidth, kHeight,
                                nullptr, nullptr, module, nullptr);
    if (hwnd) {
        // The size above is the outer frame; make the client area match the layout.
        RECT frame{0, 0, kWidth, kHeight};
        AdjustWindowRectEx(&frame, WS_POPUP | WS_CAPTION | WS_THICKFRAME, FALSE,
                           WS_EX_TOPMOST | WS_EX_TOOLWINDOW);
        SetWindowPos(hwnd, nullptr, x, y, frame.right - frame.left, frame.bottom - frame.top,
                     SWP_NOZORDER | SWP_NOACTIVATE);
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(&data));
        applyWindowIcon(hwnd);
        data.theme.refresh(hwnd);
        SetTimer(hwnd, kTimerId, kTimerMs, nullptr);
        MSG msg;
        while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    }
    UnregisterClassW(kProgressWindowClass, module);
}

} // namespace

ExportProgress::ExportProgress(std::string heading) : state_(std::make_shared<State>()) {
    state_->heading = std::move(heading);
    auto state = state_;
    try {
        thread_ = std::thread([state] { runWindow(state); });
    } catch (...) {
    }
}

ExportProgress::~ExportProgress() {
    state_->stop.store(true);
    if (thread_.joinable()) thread_.join();
}

#else

ExportProgress::ExportProgress(std::string heading) : state_(std::make_shared<State>()) {
    state_->heading = std::move(heading);
}

ExportProgress::~ExportProgress() = default;

#endif

void ExportProgress::update(long done, long total, const std::string& detail) {
    state_->done.store(done);
    state_->total.store(total);
    std::lock_guard<std::mutex> lock(state_->mu);
    state_->detail = detail;
}

} // namespace genpulse
