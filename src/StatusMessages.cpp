// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "StatusMessages.h"

#include <string_view>

namespace genpulse {

namespace {
using namespace status_text;

const Message* const messages[] = {
    &errorPrefix, &done, &saved, &bridgeReachDetail, &jobFailedDetail, &stopFailedDetail,
    &idle,
    &zoomPrompt, &comfyFolderOpened, &checkingBridge, &sending, &startingExport,
    &checkingMetadata, &waitingCache, &verifyInputsFailed, &inputsChanged,
    &workflowUnavailable, &healthUnavailable, &workflowClosed, &workflowOpen, &bridgeStopped, &unknownReply,
    &bridgeCheckFailed, &bridgeStartFailed, &bridgeLostJob, &bridgeTimeout,
    &chooseWorkflowUnsupported, &connectImage, &stoppedExport, &stoppedJobs, &openSaveFailed,
    &settingsSaved, &closing, &fullResFrame, &viewerRenderSuffix, &viewerFallbackReason,
    &exportingFrame, &preparingExport, &preparingFramesSuffix, &waitingHost,
    &stopping, &savedSessionError, &inputCacheUnavailable, &inputIdentityUnavailable,
    &connectInput, &connectBeforeUpdating, &opened, &waitingNatronRead, &natronReadInserted, &natronReadTimeout,
    &natronReadUnacknowledged, &natronReadError, &natronRenderError, &unknownHookError,
    &fingerprintFailed, &readFailed, &hostRefusedRegion, &emptyRegion, &hostNoImage,
    &hostRefused, &invalidAspect, &notFullResolution, &natronFullResFailed,
    &comfyFolderRequired, &createInputFolderFailed, &prepareInputFolderFailed,
    &writeFrameFailed, &writeFrameDestination, &writeInputFailed, &writeInputDestination,
    &exportInputFailed, &readPixelsFailed, &exportFailed, &hostRefusedFrame,
    &invalidSequenceRange, &daemonUnavailable, &daemonBusy, &daemonSendTimeout,
    &daemonReplyTimeout, &daemonReplyTooLarge, &daemonReplyIncomplete,
    &daemonTransportUnsupported, &bridgeFilesMissing, &comfyFolderUnset,
    &daemonStartLockTimeout, &pythonPackagesMissing, &daemonLaunchUnsupported,
    &checkingPythonPackages, &startingBridge, &readFileFailed, &fileTooLarge, &openNullFailed,
    &daemonStartLockFailed,
    &openFileFailed, &daemonStartFailed, &writeFileFailed, &runPythonFailed, &pythonTimeout,
    &pythonPackagesUnavailable, &daemonCheckFailed, &daemonExited, &daemonPipeMissing,
    &installingPythonPackages, &waitingBridge, &natronSnippetMissing, &natronHookCopyFailed,
    &natronUserFolderMissing, &natronFolderCreateFailed, &natronInitWriteFailed,
    &natronReadOwnerInvalid, &natronReadPathEmpty, &natronRestartRequired, &natronHookUnresponsive,
    &natronSliceFailed, &natronReadQueueFailed
};

const char* display(const Message& message, bool spanish) {
    return spanish ? message.spanish : message.english;
}
} // namespace

StatusKind statusKindFromCode(const std::string& text) {
    if (text.rfind(fullResFrame.key, 0) == 0)
        return StatusKind::FullResolutionExport;
    return StatusKind::Other;
}

std::string localizedStatus(const std::string& text, bool spanish) {
    std::string result;
    size_t position = 0;
    while (position < text.size()) {
        const Message* match = nullptr;
        size_t keySize = 0;
        for (const Message* message : messages) {
            const std::string_view key(message->key);
            if (text.compare(position, key.size(), key.data(), key.size()) == 0) {
                match = message;
                keySize = key.size();
                break;
            }
        }
        if (!match) {
            result += text.substr(position);
            break;
        }
        position += keySize;
        result += display(*match, spanish);

        const Message* destination = nullptr;
        if (match == &writeFrameFailed) destination = &writeFrameDestination;
        else if (match == &writeInputFailed) destination = &writeInputDestination;
        if (destination) {
            const size_t marker = text.find(destination->key, position);
            if (marker != std::string::npos) {
                result += text.substr(position, marker - position);
                result += display(*destination, spanish);
                position = marker + std::string(destination->key).size();
                result += text.substr(position);
                return result;
            }
        }
    }
    return result;
}

} // namespace genpulse
