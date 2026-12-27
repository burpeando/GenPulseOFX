// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
// GenPulse node. Open/Send to ComfyUI opens a workflow with connected images,
// or a starter workflow when no inputs are connected. Once that window is open,
// "Update inputs" refreshes those images without opening another window.
// "Save result" reads a completed ComfyUI output, saves the output and workflow,
// and inserts the host's read node through its supported integration.
//
// render() never waits on ComfyUI. It captures inputs when the host can provide
// them and otherwise paints a placeholder; Save result inserts the saved result.
#pragma once

#include "Constants.h"
#include "FrameFile.h"
#include "EcgPulse.h"
#include "FusionHookCheck.h"

#include "ofxsImageEffect.h"
#include "StatusMessages.h"

#include <array>
#include <atomic>
#include <chrono>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

namespace genpulse {

// Latest line the background job wants the Status parameter to show.
// The GUI thread is the only one that writes the parameter.
struct StatusSlot {
    std::mutex mu;
    std::string text;
    StatusKind kind = StatusKind::Other;
    bool refresh = false;
    bool buttons = false;
    std::string platePath;
    std::string readColorSpace;
    bool insertRead = false;
    std::string savedDir;
    bool applySaved = false;
    std::vector<PulseEvent> pulseEvents;
    std::atomic<int> generation{0};
};

class ComfyNodeEffect : public OFX::ImageEffect {
public:
    enum class Pending : int { None = 0, Send = 1, Open = 3, Update = 4, Restore = 5 };

    explicit ComfyNodeEffect(OfxImageEffectHandle handle);
    ~ComfyNodeEffect() override;

    void render(const OFX::RenderArguments& args) override;
    bool getRegionOfDefinition(const OFX::RegionOfDefinitionArguments& args, OfxRectD& rod) override;
    void getRegionsOfInterest(const OFX::RegionsOfInterestArguments& args,
                              OFX::RegionOfInterestSetter& rois) override;
    void changedParam(const OFX::InstanceChangedArgs& args, const std::string& paramName) override;
    void changedClip(const OFX::InstanceChangedArgs& args, const std::string& clipName) override;
    void getClipPreferences(OFX::ClipPreferencesSetter& prefs) override;

    // Copies the background job's latest line onto the Status parameter.
    void flushStatus();
    void flushPulse();

private:
    using ImagePtr = std::unique_ptr<OFX::Image>;

    struct InputFrame {
        std::string slot;
        int slotIndex = 0;
        int mode = kInputModeImage;
        std::string cacheKey;
        uint64_t sequenceHash = 0;
        ImagePtr image;
    };
    struct GatheredInputs {
        std::vector<InputFrame> frames;
        bool anyConnected = false;
        bool hostRefused = false;
    };

    bool computeKey(GatheredInputs& gathered, std::string& key, std::string& error) const;
    GatheredInputs gatherInputs(double time, int onlySlot = 0, bool forExport = false);
    bool exportFrames(const char* cmd, double exportTime, GatheredInputs& gathered,
                      std::string& json, std::string& key, std::string& error,
                      int onlySlot = 0);
    void beginJob(const std::string& json, const std::string& key);
    void submitJob(const std::string& json, const std::string& key);
    void continueCommand(Pending which, double time, int onlySlot);
    bool exportSlotSelected(int slot, int onlySlot) const;
    bool selectedSequenceInputConnected(int onlySlot) const;
    void finishInputState();
    void ensureStatusTimer();
    void doCommand(Pending which, double time, int onlySlot = 0);
    void doStopProcesses();
    void doRefresh(bool updatePulse = true);
    void doClose();
    void doSaveResult(double time);
    void doOpenSaveFolder(double time);
    void doOpenComfyFolder(bool output);
    void doOpenLink(const wchar_t* url);
    void reportUiError(const std::string& message);
    void refreshUpdateNotice();
    std::string currentLabel() const;
    std::string liveSessionId() const;
    std::string sessionRecordFields() const;
    void fillDefaultSaveTo();
    void ensureSessionId();
    void doSettings();
    void syncButtons(bool refresh = false);
    void syncInputModeVisibility();
    void syncOutputModeUi();
    bool exportWouldBeHeavy(int onlySlot = 0) const;
    void paintContactSheet(OFX::Image& dst, const OfxRectI& window,
                           const GatheredInputs& gathered);
    bool queueFullResExport(std::string& error, bool fusionStill = false);
    bool ensureFullResRequest(std::string& error);
    bool captureFullResStep(Pending which, double time, double scaleX, double scaleY, std::string& error);
    bool captureSequenceFromButton(Pending which, int onlySlot, std::string& fallbackReason);
    // Sliced capture: a few frames per real button click so the host repaints between.
    enum class SliceResult { More, Done, Failed };
    bool beginSlicedCapture(Pending which, int onlySlot, std::string& fallbackReason);
    SliceResult runCaptureSlice(int budgetMs, std::string& reason);
    void doCaptureSlice();
    void clearSliceRequest();
    void abandonSlicedCapture(const std::string& reason);
    void fallBackToRenderCapture(Pending which, int onlySlot, const std::string& reason);
    void endFullResCapture();
    bool beginSequenceCapture(Pending which, double scaleX, double scaleY,
                              double renderTime,
                              std::string& error, int onlySlot = 0);
    bool fetchFullResolutionImage(OFX::Clip& clip, double time, ImagePtr& image,
                                 std::string& error, const char* label);
    bool fetchFullPlate(OFX::Clip& clip, double time, double scaleX, double scaleY,
                        Frame& out, std::string& error, const char* label);
    long nextMissingSequenceFrame(const std::string& key, int onlySlot = 0) const;
    long countCompleteSequenceFrames(const std::string& key, int onlySlot = 0) const;
    bool assembleExportJson(const char* cmd, const std::string& key, std::string& json,
                            std::string& error, int onlySlot = 0);
    bool queryBrowserOpen(bool* answered = nullptr, bool refresh = false);
    void setStatus(const std::string& text, std::optional<PulseEvent> event = std::nullopt);
    void queuePulse(PulseEvent event);
    void bumpRefreshCounter();

    int slotInputMode(int slotIndex) const;
    int effectiveOutputMode() const;
    bool anySequenceInputConnected(int onlySlot = 0) const;
    void applyProjectSequenceRange();
    struct SequenceRange {
        double first = 0;
        double last = 0;
        int startNumber = 1001;
        int padding = 4;
    };
    SequenceRange sequenceRange() const;
    bool isConnectedSlot(int slotIndex) const;

    OFX::Clip* dstClip_ = nullptr;
    std::array<OFX::Clip*, kMaxImageInputs> srcClips_{};

    OFX::BooleanParam* displayInputNames_ = nullptr;
    OFX::PushButtonParam* openSendButton_ = nullptr;
    OFX::PushButtonParam* updateButton_ = nullptr;
    std::array<OFX::PushButtonParam*, kMaxImageInputs> inputUpdateButtons_{};
    OFX::PushButtonParam* stopProcessesButton_ = nullptr;
    OFX::StringParam* status_ = nullptr;
    OFX::StringParam* pulse_ = nullptr;
    OFX::StringParam* pulseFrame_ = nullptr;
    OFX::BooleanParam* pulseBusy_ = nullptr;
    OFX::StringParam* nukeReadRequest_ = nullptr;
    OFX::StringParam* nukeReadAck_ = nullptr;
    OFX::StringParam* fusionReadRequest_ = nullptr;
    OFX::StringParam* fusionReadAck_ = nullptr;
    OFX::StringParam* fusionHookCheckParam_ = nullptr;
    OFX::StringParam* fusionCaptureRequest_ = nullptr;
    OFX::StringParam* fusionCaptureAck_ = nullptr;
    std::string pendingFusionCaptureId_;
    bool fusionCaptureFallbackReported_ = false;
    OFX::BooleanParam* nukeSliceReady_ = nullptr;
    OFX::StringParam* nukeSliceRequest_ = nullptr;
    OFX::StringParam* nukeSliceAck_ = nullptr;
    OFX::StringParam* updateNotice_ = nullptr;
    std::string shownUpdateNotice_;
    bool updateSpanish_ = false;
    OFX::IntParam*    refreshCounter_ = nullptr;
    OFX::StringParam* savedTo_ = nullptr;
    OFX::StringParam* plateName_ = nullptr;
    OFX::StringParam* nodeScriptName_ = nullptr;
    OFX::StringParam* sessionId_ = nullptr;
    std::string liveSessionNonce_;
    std::string fullResRequestId_;
    std::string pendingReadRequestId_;
    std::string pendingNukeReadRequestId_;
    std::string pendingFusionReadRequestId_;
    std::chrono::steady_clock::time_point pendingReadStarted_;
    std::chrono::steady_clock::time_point pendingFusionReadStarted_;
    FusionHookCheck fusionHookCheck_;
    OFX::PushButtonParam* openSavedFolderButton_ = nullptr;
    std::string instanceLabel_;
    OFX::PushButtonParam* saveResultButton_ = nullptr;
    OFX::DoubleParam* seqFirst_ = nullptr;
    OFX::DoubleParam* seqLast_ = nullptr;
    // Nuke stores these as integers so the properties panel is a number field.
    OFX::IntParam* seqFirstInt_ = nullptr;
    OFX::IntParam* seqLastInt_ = nullptr;
    OFX::IntParam* seqStartNumber_ = nullptr;
    OFX::IntParam* seqPadding_ = nullptr;
    OFX::ChoiceParam* outputMode_ = nullptr;
    OFX::PushButtonParam* useProjectRange_ = nullptr;
    OFX::GroupParam* inputModesGroup_ = nullptr;
    std::array<OFX::GroupParam*, kMaxImageInputs> inputRows_{};
    std::array<OFX::ChoiceParam*, kMaxImageInputs> inputModeParams_{};

    // Set when the host would not hand us the input inside a button callback.
    // The next render() (where the image is available) performs the command.
    std::atomic<int> pending_{static_cast<int>(Pending::None)};
    std::atomic<int> pendingSlotIndex_{0};
    std::atomic<double> captureTime_{0};
    // True while a render-driven capture waits for the viewer to render at full scale.
    bool zoomBlocked_ = false;

    mutable std::mutex keyMutex_;
    std::string lastKey_;
    std::atomic<uint64_t> exportMask_{UINT64_MAX};
    std::recursive_mutex inputStateMutex_;
    std::string inputState_;
    std::string inputStateRequest_;
    Pending inputStateCommand_ = Pending::None;
    int inputStateOnlySlot_ = 0;
    std::chrono::steady_clock::time_point inputStateStarted_;
    std::string deferredJson_;
    std::string deferredKey_;
    std::string recordingWarning_;

    std::shared_ptr<StatusSlot> slot_;
    bool sessionMayBeOpen_ = false;
    std::thread worker_;
    std::mutex statusTimerMutex_;
    void* timerWindow_ = nullptr;
    bool pulseTimerActive_ = false;
    bool pulseTimerWarning_ = false;
    std::string shownStatus_;
    std::string lastStatusText_;
    std::string shownPulse_;
    EcgPulse pulseState_;
    uint64_t pulseGeneration_ = 0;
    unsigned pulseCallbackDepth_ = 0;
    StatusKind shownStatusKind_ = StatusKind::Other;
    std::atomic<bool> jobInFlight_{false};
    bool browserOpenCached_ = false;
    bool outputModeAuto_ = false;

    struct SequenceCapture {
        bool started = false;
        bool finished = false;
        std::string key;
    };
    SequenceCapture sequenceCapture_;

    struct SliceJob {
        bool active = false;
        Pending which = Pending::None;
        int onlySlot = 0;
        std::string requestId;
        std::string key;
        long first = 0;
        long last = 0;
        long next = 0;
        std::chrono::steady_clock::time_point lastSlice;
    };
    SliceJob slice_;
    bool sliceRunning_ = false;
};

class ComfyNodeFactory : public OFX::PluginFactoryHelper<ComfyNodeFactory> {
public:
    ComfyNodeFactory();
    void load() override {}
    void unload() override;
    void describe(OFX::ImageEffectDescriptor& desc) override;
    void describeInContext(OFX::ImageEffectDescriptor& desc, OFX::ContextEnum context) override;
    OFX::ImageEffect* createInstance(OfxImageEffectHandle handle, OFX::ContextEnum context) override;
};

} // namespace genpulse
