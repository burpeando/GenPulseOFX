// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
// Content-addressed cache: key = hash(class_type, params, frame, inputs).
// The plugin only ever READS results; the daemon writes them.
#pragma once

#include <cstdint>
#include <filesystem>
#include <string>

namespace genpulse {

// 64-bit FNV-1a. Not cryptographic; collisions are acceptable for a cache key.
class Hasher {
public:
    void bytes(const void* data, size_t n);
    void u64(uint64_t v)           { bytes(&v, sizeof v); }
    void i64(int64_t v)            { bytes(&v, sizeof v); }
    void f64(double v);
    void str(const std::string& s) { u64(s.size()); bytes(s.data(), s.size()); }
    uint64_t value() const         { return h_; }
private:
    uint64_t h_ = 1469598103934665603ULL;
};

std::string toHex(uint64_t v);

// Configured ComfyUI input folder, taken from GENPULSE_COMFY_DIR or config.json.
std::filesystem::path comfyRoot();
std::filesystem::path comfyInputRoot();

// <ComfyUI>/input/genpulse_<key>_<slot>.cbf (temporary host capture).
std::filesystem::path comfyInputPath(const std::string& key, const std::string& slot);

// <ComfyUI>/input/genpulse_<key>_<slot>/ sequence frames.
std::filesystem::path comfyInputSequenceDir(const std::string& key, const std::string& slot);
std::filesystem::path comfyInputSequenceFramePath(const std::string& key, const std::string& slot, long host);

} // namespace genpulse
