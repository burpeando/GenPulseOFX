// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
// Minimal JSON helpers. The protocol is small, so we avoid a dependency.
#pragma once

#include <cmath>
#include <cctype>
#include <cstdio>
#include <string>

namespace genpulse {

inline std::string jsonEscape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 2);
    out.push_back('"');
    for (unsigned char c : s) {
        switch (c) {
            case '"':  out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n";  break;
            case '\r': out += "\\r";  break;
            case '\t': out += "\\t";  break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof buf, "\\u%04x", c);
                    out += buf;
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    out.push_back('"');
    return out;
}

inline std::string jsonNumber(double v) {
    if (!std::isfinite(v)) return "0";
    char buf[40];
    std::snprintf(buf, sizeof buf, "%.17g", v);
    return buf;
}

// Naive extraction of a top-level string value: "key":"value".
// Enough for the daemon's short replies; returns "" if not found.
inline std::string jsonGetString(const std::string& json, const std::string& key) {
    const std::string needle = "\"" + key + "\"";
    size_t p = json.find(needle);
    if (p == std::string::npos) return {};
    p = json.find(':', p + needle.size());
    if (p == std::string::npos) return {};
    p = json.find('"', p);
    if (p == std::string::npos) return {};
    std::string out;
    for (++p; p < json.size() && json[p] != '"'; ++p) {
        if (json[p] == '\\' && p + 1 < json.size()) {
            ++p;
            switch (json[p]) {
                case 'n': out.push_back('\n'); break;
                case 'r': out.push_back('\r'); break;
                case 't': out.push_back('\t'); break;
                default:  out.push_back(json[p]);
            }
        } else {
            out.push_back(json[p]);
        }
    }
    return out;
}

// Top-level JSON number: "key":123 or "key": 123. Returns fallback if missing/invalid.
inline double jsonGetDouble(const std::string& json, const std::string& key, double fallback = 0.0) {
    const std::string needle = "\"" + key + "\"";
    size_t p = json.find(needle);
    if (p == std::string::npos) return fallback;
    p = json.find(':', p + needle.size());
    if (p == std::string::npos) return fallback;
    ++p;
    while (p < json.size() && std::isspace(static_cast<unsigned char>(json[p]))) ++p;
    if (p >= json.size()) return fallback;
    if (json[p] == '"') {
        const std::string s = jsonGetString(json, key);
        if (s.empty()) return fallback;
        try { return std::stod(s); } catch (...) { return fallback; }
    }
    size_t end = p;
    while (end < json.size() && (std::isdigit(static_cast<unsigned char>(json[end])) || json[end] == '-' || json[end] == '.' || json[end] == 'e' || json[end] == 'E' || json[end] == '+'))
        ++end;
    if (end == p) return fallback;
    try {
        return std::stod(json.substr(p, end - p));
    } catch (...) {
        return fallback;
    }
}

inline int jsonGetInt(const std::string& json, const std::string& key, int fallback = 0) {
    const std::string needle = "\"" + key + "\"";
    size_t p = json.find(needle);
    if (p == std::string::npos) return fallback;
    p = json.find(':', p + needle.size());
    if (p == std::string::npos) return fallback;
    ++p;
    while (p < json.size() && std::isspace(static_cast<unsigned char>(json[p]))) ++p;
    if (p >= json.size() || json[p] == '"') return fallback;
    size_t end = p;
    while (end < json.size() && (std::isdigit(static_cast<unsigned char>(json[end])) || json[end] == '-'))
        ++end;
    if (end == p) return fallback;
    try {
        return std::stoi(json.substr(p, end - p));
    } catch (...) {
        return fallback;
    }
}

} // namespace genpulse
