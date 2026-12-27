// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
// CBF1: a temporary host-frame format read by bridge-daemon from ComfyUI input.
//
//   offset 0   char[4]  "CBF1"
//   offset 4   uint32   width       (little endian)
//   offset 8   uint32   height
//   offset 12  uint32   channels    (always 4: RGBA)
//   offset 16  float32  pixels      width*height*4, interleaved RGBA,
//                                   rows stored TOP-TO-BOTTOM (ComfyUI order)
//
// Float32 matches ComfyUI's IMAGE tensors, so nothing is lost in transport.
// OFX images are bottom-up; the flip happens here, not in the daemon.
// Writers must be atomic (write temp file, then rename).
#pragma once

#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

namespace OFX { class Image; }
struct OfxRectI;

namespace genpulse {

struct Frame {
    uint32_t width  = 0;
    uint32_t height = 0;
    std::vector<float> rgba; // top-to-bottom, interleaved RGBA
    bool valid() const { return width && height && rgba.size() == size_t(width) * height * 4; }
};

bool readFrame(const std::filesystem::path& path, Frame& out);
bool writeFrameAtomic(const std::filesystem::path& path, const Frame& frame, std::string& error);
std::filesystem::path temporarySibling(const std::filesystem::path& path);

// Move tmp over dest. Retries for several seconds while a scanner or another
// process holds either file (common right after a large write), then copies.
bool replaceFileWithRetry(const std::filesystem::path& tmp, const std::filesystem::path& dest,
                          std::string& error);

// Delete a temporary file, retrying while it is locked. False if it is still there.
bool removeFileWithRetry(const std::filesystem::path& path, std::string& error);

// Remove leftover "<name>.tmp.*" files next to dest from earlier failed writes.
void removeOrphanedTemporaries(const std::filesystem::path& dest);

// Copy a float RGBA OFX image into a top-to-bottom Frame.
bool frameFromImage(OFX::Image& image, Frame& out);
bool frameFileMatches(const std::filesystem::path& path, const Frame& frame);

// Fingerprint every pixel and image bound. False means the image could not be read fully.
bool imageContentHash(OFX::Image& image, uint64_t& hash);

// Paint the visible "not computed yet" marker (diagonal stripes).
void paintPlaceholder(OFX::Image& dst, const OfxRectI& window);

} // namespace genpulse
