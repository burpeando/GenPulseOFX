// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "ExrFile.h"
#include "FrameFile.h"

#include <cstdint>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

namespace genpulse {
namespace {

constexpr uint32_t kExrMagic = 20000630u;

bool readU32(std::istream& in, uint32_t& value) {
    unsigned char bytes[4];
    if (!in.read(reinterpret_cast<char*>(bytes), sizeof bytes)) return false;
    value = uint32_t(bytes[0]) | (uint32_t(bytes[1]) << 8) |
            (uint32_t(bytes[2]) << 16) | (uint32_t(bytes[3]) << 24);
    return true;
}

bool readZ(std::istream& in, std::string& value) {
    value.clear();
    char ch = 0;
    while (in.get(ch)) {
        if (ch == '\0') return true;
        value.push_back(ch);
        if (value.size() > 1024) return false;
    }
    return false;
}

bool readI32(const unsigned char* bytes, int32_t& value) {
    const uint32_t bits = uint32_t(bytes[0]) | (uint32_t(bytes[1]) << 8) |
                          (uint32_t(bytes[2]) << 16) | (uint32_t(bytes[3]) << 24);
    std::memcpy(&value, &bits, sizeof value);
    return true;
}

void putU32(std::vector<unsigned char>& b, uint32_t v) {
    b.push_back(static_cast<unsigned char>(v));
    b.push_back(static_cast<unsigned char>(v >> 8));
    b.push_back(static_cast<unsigned char>(v >> 16));
    b.push_back(static_cast<unsigned char>(v >> 24));
}

void putI32(std::vector<unsigned char>& b, int32_t v) {
    putU32(b, static_cast<uint32_t>(v));
}

void putF32(std::vector<unsigned char>& b, float v) {
    uint32_t bits = 0;
    std::memcpy(&bits, &v, 4);
    putU32(b, bits);
}

void putZ(std::vector<unsigned char>& b, const char* s) {
    while (*s) b.push_back(static_cast<unsigned char>(*s++));
    b.push_back(0);
}

void attr(std::vector<unsigned char>& b, const char* name, const char* type, const std::vector<unsigned char>& data) {
    putZ(b, name);
    putZ(b, type);
    putI32(b, static_cast<int32_t>(data.size()));
    b.insert(b.end(), data.begin(), data.end());
}

} // namespace

bool exrFrameMatches(const std::filesystem::path& path, const Frame& frame) {
    if (!frame.valid()) return false;
    const uint32_t width = frame.width, height = frame.height;
    std::ifstream in(path, std::ios::binary);
    uint32_t magic = 0, version = 0;
    if (!in || !readU32(in, magic) || !readU32(in, version) ||
        magic != kExrMagic || version != 2)
        return false;

    bool hasDataWindow = false;
    for (;;) {
        std::string name, type;
        if (!readZ(in, name)) return false;
        if (name.empty()) break;
        uint32_t size = 0;
        if (!readZ(in, type) || !readU32(in, size) || size > 1024 * 1024)
            return false;
        std::vector<unsigned char> data(size);
        if (!in.read(reinterpret_cast<char*>(data.data()), static_cast<std::streamsize>(size)))
            return false;
        if (name == "dataWindow" && type == "box2i" && size == 16) {
            int32_t x1 = 0, y1 = 0, x2 = 0, y2 = 0;
            readI32(data.data(), x1);
            readI32(data.data() + 4, y1);
            readI32(data.data() + 8, x2);
            readI32(data.data() + 12, y2);
            hasDataWindow = x1 == 0 && y1 == 0 &&
                x2 == static_cast<int32_t>(width) - 1 &&
                y2 == static_cast<int32_t>(height) - 1;
        }
    }
    if (!hasDataWindow) return false;

    const std::streamoff headerEnd = in.tellg();
    const uint64_t rowBytes = uint64_t(width) * 4 * sizeof(float);
    const uint64_t scanStride = 8 + rowBytes;
    const uint64_t firstScan = static_cast<uint64_t>(headerEnd) + uint64_t(height) * 8;
    std::error_code ec;
    const uint64_t expectedSize = firstScan + uint64_t(height) * scanStride;
    if (std::filesystem::file_size(path, ec) != expectedSize || ec)
        return false;

    for (uint32_t y = 0; y < height; ++y) {
        unsigned char offsetBytes[8];
        if (!in.read(reinterpret_cast<char*>(offsetBytes), sizeof offsetBytes))
            return false;
        uint64_t offset = 0;
        for (int i = 0; i < 8; ++i)
            offset |= uint64_t(offsetBytes[i]) << (8 * i);
        if (offset != firstScan + uint64_t(y) * scanStride)
            return false;
    }

    constexpr int sourceChannels[] = {3, 2, 1, 0};
    std::vector<float> channel(width);
    for (uint32_t y = 0; y < height; ++y) {
        uint32_t scanY = 0, scanSize = 0;
        if (!readU32(in, scanY) || !readU32(in, scanSize) ||
            scanY != y || scanSize != rowBytes)
            return false;
        const float* row = frame.rgba.data() + size_t(y) * width * 4;
        for (int channelIndex = 0; channelIndex < 4; ++channelIndex) {
            if (!in.read(reinterpret_cast<char*>(channel.data()),
                         static_cast<std::streamsize>(rowBytes)))
                return false;
            for (uint32_t x = 0; x < width; ++x) {
                if (std::memcmp(&channel[x], &row[size_t(x) * 4 + sourceChannels[channelIndex]],
                                sizeof(float)) != 0)
                    return false;
            }
        }
    }
    return true;
}

bool writeExrAtomic(const std::filesystem::path& path, const Frame& frame) {
    if (!frame.valid()) return false;
    const int w = static_cast<int>(frame.width);
    const int h = static_cast<int>(frame.height);
    const int32_t rowBytes = w * 4; // one channel plane
    const int32_t scanPayload = rowBytes * 4;

    std::vector<unsigned char> header;
    putU32(header, kExrMagic);
    putU32(header, 2);

    std::vector<unsigned char> chlist;
    const char* names[] = {"A", "B", "G", "R"};
    for (const char* name : names) {
        putZ(chlist, name);
        putI32(chlist, 2); // FLOAT
        putU32(chlist, 0); // pLinear
        putI32(chlist, 1);
        putI32(chlist, 1);
    }
    chlist.push_back(0);
    attr(header, "channels", "chlist", chlist);

    std::vector<unsigned char> one{0};
    attr(header, "compression", "compression", one);

    std::vector<unsigned char> box;
    putI32(box, 0);
    putI32(box, 0);
    putI32(box, w - 1);
    putI32(box, h - 1);
    attr(header, "dataWindow", "box2i", box);
    attr(header, "displayWindow", "box2i", box);

    std::vector<unsigned char> lineOrder{0};
    attr(header, "lineOrder", "lineOrder", lineOrder);

    std::vector<unsigned char> par;
    putF32(par, 1.0f);
    attr(header, "pixelAspectRatio", "float", par);

    std::vector<unsigned char> swc;
    putF32(swc, 0.0f);
    putF32(swc, 0.0f);
    attr(header, "screenWindowCenter", "v2f", swc);

    std::vector<unsigned char> sww;
    putF32(sww, 1.0f);
    attr(header, "screenWindowWidth", "float", sww);

    header.push_back(0);

    const uint64_t tablePos = header.size();
    const uint64_t firstScan = tablePos + uint64_t(h) * 8;
    const uint64_t scanStride = 8 + uint64_t(scanPayload);

    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    removeOrphanedTemporaries(path);
    const auto tmp = temporarySibling(path);
    auto discardTemporary = [&]() {
        std::string ignored;
        removeFileWithRetry(tmp, ignored);
    };
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        if (!out) return false;
        out.write(reinterpret_cast<const char*>(header.data()), static_cast<std::streamsize>(header.size()));
        for (int y = 0; y < h; ++y) {
            const uint64_t off = firstScan + uint64_t(y) * scanStride;
            unsigned char o[8];
            const uint32_t lo = static_cast<uint32_t>(off);
            const uint32_t hi = static_cast<uint32_t>(off >> 32);
            o[0] = static_cast<unsigned char>(lo);
            o[1] = static_cast<unsigned char>(lo >> 8);
            o[2] = static_cast<unsigned char>(lo >> 16);
            o[3] = static_cast<unsigned char>(lo >> 24);
            o[4] = static_cast<unsigned char>(hi);
            o[5] = static_cast<unsigned char>(hi >> 8);
            o[6] = static_cast<unsigned char>(hi >> 16);
            o[7] = static_cast<unsigned char>(hi >> 24);
            out.write(reinterpret_cast<const char*>(o), 8);
        }
        std::vector<float> plane(static_cast<size_t>(w));
        for (int y = 0; y < h; ++y) {
            unsigned char rec[8];
            const uint32_t yy = static_cast<uint32_t>(y);
            const uint32_t sz = static_cast<uint32_t>(scanPayload);
            rec[0] = static_cast<unsigned char>(yy);
            rec[1] = static_cast<unsigned char>(yy >> 8);
            rec[2] = static_cast<unsigned char>(yy >> 16);
            rec[3] = static_cast<unsigned char>(yy >> 24);
            rec[4] = static_cast<unsigned char>(sz);
            rec[5] = static_cast<unsigned char>(sz >> 8);
            rec[6] = static_cast<unsigned char>(sz >> 16);
            rec[7] = static_cast<unsigned char>(sz >> 24);
            out.write(reinterpret_cast<const char*>(rec), 8);
            const float* row = frame.rgba.data() + size_t(y) * size_t(w) * 4;
            const int srcCh[4] = {3, 2, 1, 0}; // A B G R
            for (int c = 0; c < 4; ++c) {
                for (int x = 0; x < w; ++x)
                    plane[static_cast<size_t>(x)] = row[size_t(x) * 4 + size_t(srcCh[c])];
                out.write(reinterpret_cast<const char*>(plane.data()), rowBytes);
            }
        }
        if (!out) {
            out.close();
            discardTemporary();
            return false;
        }
    }
    std::string replaceError;
    if (!replaceFileWithRetry(tmp, path, replaceError)) {
        discardTemporary();
        return false;
    }
    return true;
}

} // namespace genpulse
