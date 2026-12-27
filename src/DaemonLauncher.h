// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
// Starts bridge-daemon when the user clicks Send / Save result and it is down.
// ComfyUI itself is started by the daemon from the same config file.
#pragma once

#include <functional>
#include <string>

namespace genpulse {

// True when this Windows session already has a bridge-daemon process.
// Returns false and fills `error` only when the check itself fails.
bool daemonIsRunning(bool& running, std::string& error);

// Spawn bridge-daemon from config.json and wait until its pipe is listening.
// If it is already running, returns true without starting another one.
// `progress` is called on the calling thread as each step starts, and about
// once a second during a wait, so the node can show that work is still moving.
bool startDaemon(std::string& error,
                 const std::function<void(const std::string&)>& progress = {});

} // namespace genpulse
