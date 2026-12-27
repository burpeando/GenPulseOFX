// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#pragma once

#include <string>

namespace genpulse {

enum class UpdateState { Checking, Current, Available, NoRelease, Error };
struct UpdateResult {
    UpdateState state = UpdateState::Checking;
    std::string version;
};

std::string installedVersion();
UpdateResult evaluateReleaseTag(const std::string& tag);
UpdateResult evaluateReleaseResponse(unsigned status, const std::string& body);
std::string updateNoticeText(const UpdateResult& result, bool spanish, bool richText);
void startUpdateCheck();
UpdateResult updateCheckResult();
void finishUpdateCheck();

} // namespace genpulse
