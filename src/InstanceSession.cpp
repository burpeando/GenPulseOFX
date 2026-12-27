// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "InstanceSession.h"

#include "Json.h"

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <rpc.h>
#pragma comment(lib, "rpcrt4.lib")
#endif

#include <random>
#include <sstream>

namespace genpulse {

namespace {

std::string readProp(const OFX::PropertySet& ps, const char* name) {
    try {
        return ps.propGetString(name, false);
    } catch (...) {
        return {};
    }
}

} // namespace

std::string newSessionId() {
#ifdef _WIN32
    GUID guid{};
    if (SUCCEEDED(CoCreateGuid(&guid))) {
        char* str = nullptr;
        if (UuidToStringA(&guid, (RPC_CSTR*)&str) == RPC_S_OK && str) {
            std::string out(str);
            RpcStringFreeA((RPC_CSTR*)&str);
            return out;
        }
    }
#endif
    std::random_device rd;
    std::mt19937 gen(rd());
    std::uniform_int_distribution<int> hex(0, 15);
    std::ostringstream oss;
    for (int i = 0; i < 32; ++i)
        oss << std::hex << hex(gen);
    return oss.str();
}

std::string instanceLabel(const OFX::ImageEffect& effect) {
    static const char* kProps[] = {
        "OfxPropLabel",
        "fr.inria.openfx.natron:nodeLabel",
        "NatronNodeLabel",
    };
    try {
        const OFX::PropertySet& ps = effect.getPropertySet();
        for (const char* name : kProps) {
            const std::string v = readProp(ps, name);
            if (!v.empty())
                return v;
        }
    } catch (...) {
    }
    return "GenPulse";
}

} // namespace genpulse