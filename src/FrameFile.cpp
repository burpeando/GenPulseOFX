// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "FrameFile.h"

#include "CacheKey.h"

#include "ofxsImageEffect.h"

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <memory>
#include <system_error>
#include <thread>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <unistd.h>
#endif

namespace genpulse {

namespace {
constexpr char kMagic[4] = {'C', 'B', 'F', '1'};
std::atomic<uint64_t> gTemporaryFileId{0};

struct Header {
    char     magic[4];
    uint32_t width;
    uint32_t height;
    uint32_t channels;
};
static_assert(sizeof(Header) == 16, "unexpected header padding");

struct FileCloser { void operator()(FILE* f) const { if (f) std::fclose(f); } };
using FilePtr = std::unique_ptr<FILE, FileCloser>;

FilePtr openFile(const std::filesystem::path& path, const char* mode) {
#ifdef _WIN32
    const wchar_t* wideMode = mode[0] == 'r' ? L"rb" : L"wb";
    return FilePtr(_wfopen(path.c_str(), wideMode));
#else
    return FilePtr(std::fopen(path.c_str(), mode));
#endif
}
} // namespace

std::filesystem::path temporarySibling(const std::filesystem::path& path) {
    auto temporary = path;
    const uint64_t processId =
#ifdef _WIN32
        static_cast<uint64_t>(GetCurrentProcessId());
#else
        static_cast<uint64_t>(getpid());
#endif
    temporary += ".tmp." + std::to_string(processId) + "." +
                 std::to_string(gTemporaryFileId.fetch_add(1));
    return temporary;
}

bool readFrame(const std::filesystem::path& path, Frame& out) {
    FilePtr f = openFile(path, "rb");
    if (!f) return false;

    Header h{};
    if (std::fread(&h, sizeof h, 1, f.get()) != 1) return false;
    if (std::memcmp(h.magic, kMagic, 4) != 0 || h.channels != 4) return false;
    if (h.width == 0 || h.height == 0 || h.width > 65536 || h.height > 65536) return false;

    const size_t count = size_t(h.width) * h.height * 4;
    out.rgba.resize(count);
    if (std::fread(out.rgba.data(), sizeof(float), count, f.get()) != count) return false;

    out.width  = h.width;
    out.height = h.height;
    return true;
}

namespace {
constexpr int kReplaceAttempts = 60;
constexpr auto kReplaceBackoff = std::chrono::milliseconds(250);

#ifdef _WIN32
bool isTransientLock(DWORD code) {
    return code == ERROR_SHARING_VIOLATION || code == ERROR_LOCK_VIOLATION ||
           code == ERROR_ACCESS_DENIED;
}

std::string windowsMessage(DWORD code) {
    return std::error_code(static_cast<int>(code), std::system_category()).message();
}
#endif
} // namespace

bool removeFileWithRetry(const std::filesystem::path& path, std::string& error) {
    for (int attempt = 0; attempt < kReplaceAttempts; ++attempt) {
        std::error_code ec;
        std::filesystem::remove(path, ec);
        if (!ec) return true;
        error = "could not remove temporary file: " + ec.message();
        if (!std::filesystem::exists(path, ec)) return true;
        std::this_thread::sleep_for(kReplaceBackoff);
    }
    return false;
}

bool replaceFileWithRetry(const std::filesystem::path& tmp, const std::filesystem::path& dest,
                          std::string& error) {
#ifdef _WIN32
    DWORD lastError = 0;
    for (int attempt = 0; attempt < kReplaceAttempts; ++attempt) {
        if (MoveFileExW(tmp.c_str(), dest.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH))
            return true;
        lastError = GetLastError();
        if (!isTransientLock(lastError)) break;
        std::this_thread::sleep_for(kReplaceBackoff);
    }
    // A scanner can hold the fresh temp file open without blocking reads.
    if (CopyFileW(tmp.c_str(), dest.c_str(), FALSE)) {
        std::string ignored;
        removeFileWithRetry(tmp, ignored);
        return true;
    }
    error = "could not replace destination: " + windowsMessage(lastError ? lastError : GetLastError());
    return false;
#else
    std::error_code ec;
    std::filesystem::rename(tmp, dest, ec);
    if (ec) {
        error = "could not replace destination: " + ec.message();
        return false;
    }
    return true;
#endif
}

void removeOrphanedTemporaries(const std::filesystem::path& dest) {
    std::error_code ec;
    const std::string prefix = dest.filename().string() + ".tmp.";
    for (std::filesystem::directory_iterator it(dest.parent_path(), ec), end; !ec && it != end;
         it.increment(ec)) {
        const std::string name = it->path().filename().string();
        if (name.compare(0, prefix.size(), prefix) != 0) continue;
        std::error_code removeError;
        std::filesystem::remove(it->path(), removeError);
    }
}

bool writeFrameAtomic(const std::filesystem::path& path, const Frame& frame, std::string& error) {
    error.clear();
    if (!frame.valid()) {
        error = "invalid frame dimensions or pixel buffer";
        return false;
    }

    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    if (ec) {
        error = "could not create input directory: " + ec.message();
        return false;
    }
    removeOrphanedTemporaries(path);

    const auto tmp = temporarySibling(path);
    auto removeTemporary = [&]() {
        std::string cleanupError;
        if (!removeFileWithRetry(tmp, cleanupError)) error += "; " + cleanupError;
    };

    FilePtr f = openFile(tmp, "wb");
    if (!f) {
        error = "could not open temporary file: " +
                std::string(errno ? std::strerror(errno) : "I/O error");
        removeTemporary();
        return false;
    }

    Header h{};
    std::memcpy(h.magic, kMagic, 4);
    h.width = frame.width;
    h.height = frame.height;
    h.channels = 4;
    if (std::fwrite(&h, sizeof h, 1, f.get()) != 1) {
        error = "could not write frame header: " +
                std::string(errno ? std::strerror(errno) : "I/O error");
        f.reset();
        removeTemporary();
        return false;
    }
    if (std::fwrite(frame.rgba.data(), sizeof(float), frame.rgba.size(), f.get()) != frame.rgba.size()) {
        error = "could not write frame pixels: " +
                std::string(errno ? std::strerror(errno) : "I/O error");
        f.reset();
        removeTemporary();
        return false;
    }
    if (std::fflush(f.get()) != 0) {
        error = "could not flush frame data: " +
                std::string(errno ? std::strerror(errno) : "I/O error");
        f.reset();
        removeTemporary();
        return false;
    }
    FILE* raw = f.release();
    if (std::fclose(raw) != 0) {
        error = "could not close temporary file: " +
                std::string(errno ? std::strerror(errno) : "I/O error");
        removeTemporary();
        return false;
    }

    if (!replaceFileWithRetry(tmp, path, error)) {
        std::string cleanupError;
        if (!removeFileWithRetry(tmp, cleanupError)) error += "; " + cleanupError;
        return false;
    }
    return true;
}

bool frameFromImage(OFX::Image& image, Frame& out) {
    if (image.getPixelDepth() != OFX::eBitDepthFloat ||
        image.getPixelComponents() != OFX::ePixelComponentRGBA)
        return false;

    const OfxRectI b = image.getBounds();
    const int w = b.x2 - b.x1, h = b.y2 - b.y1;
    if (w <= 0 || h <= 0) return false;

    out.width  = uint32_t(w);
    out.height = uint32_t(h);
    out.rgba.resize(size_t(w) * h * 4);

    for (int row = 0; row < h; ++row) {
        const int y = b.y2 - 1 - row; // top row first
        const float* src = static_cast<const float*>(image.getPixelAddress(b.x1, y));
        if (!src) return false;
        std::memcpy(&out.rgba[size_t(row) * w * 4], src, size_t(w) * 4 * sizeof(float));
    }
    return true;
}

bool frameFileMatches(const std::filesystem::path& path, const Frame& frame) {
    Frame existing;
    if (!frame.valid() || !readFrame(path, existing) ||
        existing.width != frame.width || existing.height != frame.height ||
        existing.rgba.size() != frame.rgba.size())
        return false;
    return std::memcmp(existing.rgba.data(), frame.rgba.data(),
                       frame.rgba.size() * sizeof(float)) == 0;
}

bool imageContentHash(OFX::Image& image, uint64_t& hash) {
    Hasher hasher;
    const OfxRectI b = image.getBounds();
    const int w = b.x2 - b.x1, h = b.y2 - b.y1;
    hasher.i64(b.x1);
    hasher.i64(b.y1);
    hasher.i64(b.x2);
    hasher.i64(b.y2);
    hasher.i64(w);
    hasher.i64(h);
    if (w <= 0 || h <= 0 ||
        image.getPixelDepth() != OFX::eBitDepthFloat ||
        image.getPixelComponents() != OFX::ePixelComponentRGBA)
        return false;

    for (int y = b.y1; y < b.y2; ++y) {
        for (int x = b.x1; x < b.x2; ++x) {
            const float* pixel = static_cast<const float*>(image.getPixelAddress(x, y));
            if (!pixel) return false;
            hasher.bytes(pixel, 4 * sizeof(float));
        }
    }
    hash = hasher.value();
    return true;
}

void paintPlaceholder(OFX::Image& dst, const OfxRectI& window) {
    for (int y = window.y1; y < window.y2; ++y) {
        float* d = static_cast<float*>(dst.getPixelAddress(window.x1, y));
        if (!d) continue;
        for (int x = window.x1; x < window.x2; ++x, d += 4) {
            const bool stripe = (((x + y) / 24) & 1) != 0;
            d[0] = stripe ? 0.42f : 0.10f;
            d[1] = stripe ? 0.10f : 0.10f;
            d[2] = stripe ? 0.42f : 0.12f;
            d[3] = 1.0f;
        }
    }
}

} // namespace genpulse
