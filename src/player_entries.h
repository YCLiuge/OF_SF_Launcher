#pragma once
#include "online.h"
#include <array>
#include <algorithm>

namespace of {
// This group shares one player gateway and leaf certificate. Never discover peers
// from redirects or a server response. Custom invitations stay single-origin.
inline std::vector<Realm> PlayerEntries(const Realm& source) {
    static constexpr std::array<std::wstring_view, 4> mirrors{
        L"https://43.226.61.3:58941",
        L"https://110.42.8.128:47422",
        L"https://103.45.137.51:41578",
        L"https://103.91.208.146:30050"
    };
    std::vector<Realm> result{source};
    constexpr std::wstring_view pin = L"7ffe4631eefc89a9252f1173d1b7e6b36ae0994da5c9eb9d18a64ca198a3ec36";
    if (source.plainLan || !source.ca.empty() || source.pin != pin ||
        std::ranges::find(mirrors, source.origin) == mirrors.end()) return result;
    for (auto url : mirrors)
        if (url != source.origin) result.push_back(ParseRealm(std::wstring(url) + L"#ofsf=" + source.pin));
    return result;
}
}
