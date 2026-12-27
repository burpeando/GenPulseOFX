// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
// GenPulse OFX - shared constants.
//
// The plugin identifier is stored by hosts inside saved projects.
// NEVER change kPluginId once a project has used it.
#pragma once

#include "ofxImageEffect.h"

#include <string>

namespace genpulse {

constexpr const char* kPluginId        = "studio.burp.genpulse.GenPulseNode";
// Node icon: resources/<kPluginId>.png → bundle Contents/Resources/ (OFX packaging).
constexpr const char* kPluginLabel     = "GenPulse";
constexpr const char* kPluginShortLabel = "GenPulse";
constexpr const char* kPluginGrouping  = "Burp/Generative AI";
constexpr unsigned int kVersionMajor  = 0;
constexpr unsigned int kVersionMinor  = 7;
constexpr unsigned int kVersionPatch  = 0;

// Wire protocol version spoken with bridge-daemon.
constexpr int kProtocolVersion = 2;

// Named pipe served by bridge-daemon (Windows). The daemon must create it
// in byte mode; messages are framed as <uint32 LE length><UTF-8 JSON>.
constexpr const wchar_t* kDaemonPipeName = L"\\\\.\\pipe\\genpulse-daemon";

// Held for the life of bridge-daemon. The plugin treats this as "the daemon
// process is up" and will not start a second one. Must match pipe_server.py.
constexpr const wchar_t* kDaemonMutexName = L"Local\\GenPulseDaemonAlive";

// Optional clips named from the host's standard main input, plus an index.
// Natron folds a row that shares that basename once the trailing digits are
// stripped, and shows the next empty input when the visible ones are connected.
constexpr int kMaxImageInputs = 64;
constexpr int kResolveImageInputs = 5;

inline bool isResolveHost(const std::string& hostName) {
    return hostName == "DaVinciResolve" || hostName == "DaVinciResolveLite";
}

inline int imageInputLimitForHost(const std::string& hostName) {
    return isResolveHost(hostName) ? kResolveImageInputs : kMaxImageInputs;
}

inline std::string inputClipStem() {
    const char* standard = kOfxImageEffectSimpleSourceClipName;
    if (standard != nullptr && standard[0] != '\0') return standard;
    return "Input";
}

inline std::string imageClipName(int index) {
    return inputClipStem() + std::to_string(index);
}

// Parameter names.
constexpr const char* kParamSettings    = "settings";
constexpr const char* kParamUpdateNotice = "pluginUpdateNotice";
constexpr const char* kParamGithubLink = "githubLink";
constexpr const char* kParamWebsiteLink = "websiteLink";
constexpr const char* kParamTutorialLink = "tutorialLink";
constexpr const char* kParamReleasesLink = "releasesLink";
constexpr const char* kParamComfyInputs = "comfyInputsFolder";
constexpr const char* kParamComfyOutputs = "comfyOutputsFolder";
constexpr const char* kParamDisplayInputNames = "displayInputNames";
constexpr const char* kParamInputModesGroup = "inputModesGroup";
constexpr const char* kParamSend        = "send";
constexpr const char* kParamUpdate      = "updateInputs";
constexpr const char* kParamStop        = "stopProcesses";
constexpr const char* kParamRefresh     = "refresh";
constexpr const char* kParamSaveResult  = "saveResult";
constexpr const char* kParamClose       = "closeComfy";
constexpr const char* kParamStatus      = "status";
constexpr const char* kParamPulse       = "pulse";
constexpr const char* kParamPulseTick   = "genPulseEcgTick";
constexpr const char* kParamPulseFrame  = "genPulseEcgFrame";
constexpr const char* kParamPulseBusy   = "genPulseEcgBusy";
constexpr const char* kParamNukeReadRequest = "genPulseNukeReadRequest";
constexpr const char* kParamNukeReadAck = "genPulseNukeReadAck";
constexpr const char* kParamFusionReadRequest = "genPulseFusionReadRequest";
constexpr const char* kParamFusionReadAck = "genPulseFusionReadAck";
constexpr const char* kParamFusionHookCheck = "genPulseFusionHookCheck";
constexpr const char* kParamFusionCaptureRequest = "genPulseFusionCaptureRequest";
constexpr const char* kParamFusionCaptureAck = "genPulseFusionCaptureAck";
constexpr const char* kParamNukeSliceReady = "genPulseNukeSliceReady";
constexpr const char* kParamNukeSliceRequest = "genPulseNukeSliceRequest";
constexpr const char* kParamNukeSliceAck = "genPulseNukeSliceAck";
constexpr const char* kParamRefreshCtr  = "refreshCounter";
constexpr const char* kParamSavedTo     = "savedTo";
constexpr const char* kParamPlateName   = "plateName";
constexpr const char* kParamOpenSavedFolder = "openSavedFolder";
constexpr const char* kParamNodeScriptName = "nodeScriptName";
constexpr const char* kParamSessionId   = "comfySessionId";
constexpr const char* kParamSepActions  = "actionsSeparator";
constexpr const char* kParamSepClose    = "closeSeparator";
constexpr const char* kParamSepStatus   = "statusSeparator";
constexpr const char* kParamSepSequence = "sequenceSeparator";

constexpr const char* kParamSeqFirst        = "sequenceFirst";
constexpr const char* kParamSeqLast           = "sequenceLast";
constexpr const char* kParamSeqStartNumber    = "sequenceStartNumber";
constexpr const char* kParamSeqPadding        = "sequencePadding";
constexpr const char* kParamOutputMode        = "outputMode";
constexpr const char* kParamUseProjectRange   = "useProjectSequenceRange";
// Hidden button the Natron hook triggers to export the next slice of a sequence.
constexpr const char* kParamCaptureSlice      = "captureSlice";

inline std::string inputModeParamName(int index) {
    return std::string("inputMode") + std::to_string(index);
}

inline std::string inputUpdateParamName(int index) {
    return std::string("updateInput") + std::to_string(index);
}

constexpr int kInputModeImage = 0;
constexpr int kInputModeSequence = 1;
constexpr int kOutputModeImage = 0;
constexpr int kOutputModeSequence = 1;

constexpr const char* kDefaultSessionId = "default";

// Shown while a sequence capture waits for the viewer to render at full scale.
// The Natron hook shows the same words on the node.

// First send/open after daemon start may wait on pipe contention or cold start.
constexpr unsigned kDaemonJobStartTimeoutMs = 12000;

} // namespace genpulse
