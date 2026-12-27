// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "WindowIcon.h"

#ifdef _WIN32
#include <objbase.h>
#include <wincodec.h>

#include <cstring>
#include <filesystem>
#include <mutex>
#include <string>
#include <vector>

#pragma comment(lib, "windowscodecs.lib")
#pragma comment(lib, "ole32.lib")

namespace genpulse {
namespace {

std::once_flag gIconOnce;
HICON gIconBig = nullptr;
HICON gIconSmall = nullptr;
thread_local HHOOK gMessageHook = nullptr;

std::filesystem::path windowIconPath() {
    HMODULE module = nullptr;
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                            reinterpret_cast<LPCWSTR>(&windowIconPath), &module))
        return {};
    std::wstring path(32768, L'\0');
    const DWORD n = GetModuleFileNameW(module, path.data(), static_cast<DWORD>(path.size()));
    if (n == 0 || n >= path.size()) return {};
    path.resize(n);
    // .../Contents/Win64/GenPulseOFX.ofx -> .../Contents/Resources/<plugin-id>.png
    return std::filesystem::path(path).parent_path().parent_path() / L"Resources" /
           L"studio.burp.genpulse.GenPulseNode.png";
}

HICON iconFromPixels(const std::vector<BYTE>& pixels, int size) {
    BITMAPINFO info{};
    info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    info.bmiHeader.biWidth = size;
    info.bmiHeader.biHeight = -size;
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    info.bmiHeader.biCompression = BI_RGB;
    void* bits = nullptr;
    HBITMAP color = CreateDIBSection(nullptr, &info, DIB_RGB_COLORS, &bits, nullptr, 0);
    if (!color || !bits) {
        if (color) DeleteObject(color);
        return nullptr;
    }
    memcpy(bits, pixels.data(), pixels.size());
    HBITMAP mask = CreateBitmap(size, size, 1, 1, nullptr);
    if (!mask) {
        DeleteObject(color);
        return nullptr;
    }
    ICONINFO icon{};
    icon.fIcon = TRUE;
    icon.hbmColor = color;
    icon.hbmMask = mask;
    HICON handle = CreateIconIndirect(&icon);
    DeleteObject(color);
    DeleteObject(mask);
    return handle;
}

HICON loadPngIcon(IWICImagingFactory* factory, const std::filesystem::path& path, int size) {
    IWICBitmapDecoder* decoder = nullptr;
    IWICBitmapFrameDecode* frame = nullptr;
    IWICBitmapScaler* scaler = nullptr;
    IWICFormatConverter* converter = nullptr;
    HICON icon = nullptr;
    HRESULT hr = factory->CreateDecoderFromFilename(path.c_str(), nullptr, GENERIC_READ,
                                                    WICDecodeMetadataCacheOnLoad, &decoder);
    if (SUCCEEDED(hr)) hr = decoder->GetFrame(0, &frame);
    if (SUCCEEDED(hr)) hr = factory->CreateBitmapScaler(&scaler);
    if (SUCCEEDED(hr))
        hr = scaler->Initialize(frame, static_cast<UINT>(size), static_cast<UINT>(size),
                                WICBitmapInterpolationModeFant);
    if (SUCCEEDED(hr)) hr = factory->CreateFormatConverter(&converter);
    if (SUCCEEDED(hr))
        hr = converter->Initialize(scaler, GUID_WICPixelFormat32bppBGRA, WICBitmapDitherTypeNone,
                                   nullptr, 0.0, WICBitmapPaletteTypeCustom);
    if (SUCCEEDED(hr)) {
        std::vector<BYTE> pixels(static_cast<size_t>(size) * static_cast<size_t>(size) * 4);
        hr = converter->CopyPixels(nullptr, static_cast<UINT>(size) * 4,
                                   static_cast<UINT>(pixels.size()), pixels.data());
        if (SUCCEEDED(hr)) icon = iconFromPixels(pixels, size);
    }
    if (converter) converter->Release();
    if (scaler) scaler->Release();
    if (frame) frame->Release();
    if (decoder) decoder->Release();
    return icon;
}

void loadWindowIcons() {
    const auto path = windowIconPath();
    std::error_code ec;
    if (path.empty() || !std::filesystem::is_regular_file(path, ec)) {
        OutputDebugStringW(L"GenPulse: window icon studio.burp.genpulse.GenPulseNode.png was not found.\n");
        return;
    }

    const HRESULT initialized = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    const bool uninitialize = initialized == S_OK || initialized == S_FALSE;
    if (FAILED(initialized) && initialized != RPC_E_CHANGED_MODE) {
        OutputDebugStringW(L"GenPulse: could not initialize COM to load the window icon.\n");
        return;
    }

    IWICImagingFactory* factory = nullptr;
    HRESULT hr = CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER,
                                  IID_PPV_ARGS(&factory));
    if (SUCCEEDED(hr) && factory) {
        const int iconBigPx = GetSystemMetrics(SM_CXICON);
        const int iconSmallPx = GetSystemMetrics(SM_CXSMICON);
        gIconBig = loadPngIcon(factory, path, iconBigPx > 0 ? iconBigPx : 32);
        gIconSmall = loadPngIcon(factory, path, iconSmallPx > 0 ? iconSmallPx : 16);
        factory->Release();
    }
    if (!gIconBig || !gIconSmall)
        OutputDebugStringW(L"GenPulse: could not load the window icon from studio.burp.genpulse.GenPulseNode.png.\n");
    if (uninitialize) CoUninitialize();
}

LRESULT CALLBACK messageBoxHook(int code, WPARAM wp, LPARAM lp) {
    if (code == HCBT_ACTIVATE)
        applyWindowIcon(reinterpret_cast<HWND>(wp));
    return CallNextHookEx(gMessageHook, code, wp, lp);
}

} // namespace

void applyWindowIcon(HWND window) {
    if (!window) return;
    std::call_once(gIconOnce, loadWindowIcons);
    if (gIconBig)
        SendMessageW(window, WM_SETICON, ICON_BIG, reinterpret_cast<LPARAM>(gIconBig));
    if (gIconSmall)
        SendMessageW(window, WM_SETICON, ICON_SMALL, reinterpret_cast<LPARAM>(gIconSmall));
}

int showMessageBox(HWND owner, const wchar_t* text, const wchar_t* caption, UINT type) {
    gMessageHook = SetWindowsHookExW(WH_CBT, messageBoxHook, nullptr, GetCurrentThreadId());
    const int result = MessageBoxW(owner, text, caption, type);
    if (gMessageHook) {
        UnhookWindowsHookEx(gMessageHook);
        gMessageHook = nullptr;
    }
    return result;
}

} // namespace genpulse
#endif
