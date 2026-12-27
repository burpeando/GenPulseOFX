// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
// OFX entry point: registers the plugin factories exposed by this bundle.
#include "ComfyNodeEffect.h"

#include "ofxsImageEffect.h"

namespace OFX {
namespace Plugin {

void getPluginIDs(OFX::PluginFactoryArray& ids) {
    static genpulse::ComfyNodeFactory universalNode;
    ids.push_back(&universalNode);
}

} // namespace Plugin
} // namespace OFX
