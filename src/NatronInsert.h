// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#pragma once

#include <filesystem>
#include <string>

namespace genpulse {

// Files shared with the Natron hook are scoped to this host process.
std::filesystem::path natronHostFile(const char* name);

// Queue a Read for the live Natron GUI (initGui hook).
// Returns false with a short message when the host hook is unavailable or queuing fails.
bool tryNatronInsertRead(const std::filesystem::path& platePath,
                         const std::string& readColorSpace,
                         std::string& error);
// The caller retains requestId to read only its own acknowledgement.
bool tryNatronInsertRead(const std::filesystem::path& platePath,
                         const std::string& readColorSpace,
                         const std::string& owner, std::string& requestId,
                         std::string& error);

// Copy the snippet and append the initGui.py loader when it is not there yet.
void installNatronReadHook();

std::filesystem::path natronInitGuiSnippetPath();

// Last createReader / project-path failure written by the Natron hook. Empty if none.
std::string recentNatronHookError();
// Returns false until the matching acknowledgement exists. status and message
// come from the hook; kind is "read", "project", "fullres", or "slice".
bool natronRequestAcknowledgement(const std::string& kind, const std::string& owner,
                                  const std::string& requestId, std::string& status,
                                  std::string& message);
void clearNatronRequestAcknowledgement(const std::string& kind, const std::string& owner,
                                       const std::string& requestId);
void cancelNatronRequest(const std::string& kind, const std::string& owner,
                         const std::string& requestId);

// Returns the live, identity-validated project path; empty if unavailable.
std::string natronProjectPath();
bool requestNatronProjectPath(const std::string& owner, std::string& requestId);
bool requestNatronInputState(const std::string& owner, const std::string& scriptName,
                            double first, double last, std::string& requestId);

// Ask the Natron hook to call app.render on this node, one frame at a time, at full resolution.
bool writePendingFullRes(const std::string& owner, const std::string& scriptName, double first, double last, double cursor, double token);
bool writePendingFullRes(const std::string& owner, const std::string& scriptName, double first, double last, double cursor, double token, std::string& requestId);
std::filesystem::path pendingFullResPath(const std::string& owner, const std::string& requestId);
bool pendingFullResActive(const std::string& owner);
bool pendingFullResActive(const std::string& owner, const std::string& requestId);
bool updatePendingFullResCursor(const std::string& owner, double cursor);
bool updatePendingFullResCursor(const std::string& owner, const std::string& requestId, double cursor);
// Tell the hook capture is waiting for the viewer to render at full resolution.
bool setPendingFullResBlocked(const std::string& owner, bool blocked);
bool setPendingFullResBlocked(const std::string& owner, const std::string& requestId, bool blocked);
void clearPendingFullRes(const std::string& owner);
void clearPendingFullRes(const std::string& owner, const std::string& requestId);

// Ask the Natron hook to keep triggering the node's hidden slice button until the
// plugin clears the request. Each trigger is a real button click on the GUI thread.
bool writePendingSlice(const std::string& owner, const std::string& scriptName, double token);
bool writePendingSlice(const std::string& owner, const std::string& scriptName, double token, std::string& requestId);
void clearPendingSlice(const std::string& owner);
void clearPendingSlice(const std::string& owner, const std::string& requestId);
// True while this host's hook timer is publishing its project state.
bool natronHookAlive();

} // namespace genpulse