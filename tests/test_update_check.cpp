// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#include "UpdateCheck.h"

#include <iostream>
#include <string>

int main() {
    using namespace genpulse;
    int failures = 0;
    auto check = [&](bool ok, const char* message) {
        if (!ok) {
            std::cerr << message << '\n';
            ++failures;
        }
    };
    check(evaluateReleaseTag("v0.7").state == UpdateState::Current, "equal version");
    check(evaluateReleaseTag("v0.6.99").state == UpdateState::Current, "older version");
    check(evaluateReleaseTag("v0.7.1").state == UpdateState::Available, "new patch");
    check(evaluateReleaseTag("v0.10.0").state == UpdateState::Available, "numeric version order");
    check(evaluateReleaseTag("1.0").state == UpdateState::Available, "optional prefix");
    const UpdateResult available{UpdateState::Available, "v1.0"};
    check(updateNoticeText(available, false, true) ==
          "<b><font color=\"#ff4040\">NEW VERSION AVAILABLE! v1.0</font></b>", "styled update notice");
    check(updateNoticeText(available, false, false) ==
          "NEW VERSION AVAILABLE! v1.0", "plain update notice");
    check(updateNoticeText(available, true, true).find(u8"NUEVA VERSIÓN") != std::string::npos,
          "Spanish update notice");
    for (const char* tag : {"", "v1", "v1.0.", "v1.0.0-rc1", "v1.0.0.1",
                             "v999999999999999999999.0"}) {
        check(evaluateReleaseTag(tag).state == UpdateState::Error, tag);
    }
    check(evaluateReleaseResponse(404, "").state == UpdateState::NoRelease, "404 release");
    check(evaluateReleaseResponse(403, "").state == UpdateState::Error, "rate limit");
    check(evaluateReleaseResponse(500, "").state == UpdateState::Error, "server failure");
    const std::string release =
        R"({"tag_name":"v0.10.0","draft": false,"prerelease": false,"extra":{"a":[1,true,null]}})";
    check(evaluateReleaseResponse(200, release).state == UpdateState::Available, "valid release");
    for (const char* invalid : {
        "", R"({"tag_name":"v1.0"})",
        R"({"tag_name":"v1.0","draft":false,"prerelease":true})",
        R"({"tag_name":"v1.0","draft":true,"prerelease":false})",
        R"({"tag_name":"v1.0","draft":false,"prerelease":false)",
        R"({"tag_name":"v1.0","draft":false,"prerelease":false,"other":[1,]})",
        R"({"tag_name":"v1.0","draft":false,"prerelease":false} trailing)",
        R"({"nested":{"tag_name":"v1.0"},"draft":false,"prerelease":false})",
    }) {
        check(evaluateReleaseResponse(200, invalid).state == UpdateState::Error, invalid);
    }
    return failures ? 1 : 0;
}
