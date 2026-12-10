#pragma once

#include "online.h"

namespace of {
struct ModContentReply {
    DWORD status;
    std::wstring signature;
};

using ModContentReader = std::function<ModContentReply(const wchar_t*, size_t,
                                                       const std::function<void(std::string_view)>&)>;

struct ManagedModFile {
    fs::path path;
    std::wstring digest;
    size_t bytes;
};

struct ManagedModRelease {
    std::wstring instanceId;
    std::map<std::wstring, std::wstring> environment;
    fs::path objects;
    std::string manifest;
    std::string signature;
    std::vector<ManagedModFile> files;
};

std::wstring CacheModContent(const Realm& realm, const Instance& instance, const fs::path& state,
                             const JsonObject& subscription, const ModContentReader& receive);
ManagedModRelease LoadManagedMod(const Realm& realm, const Instance& instance, const fs::path& state,
                                  const JsonObject& subscription, const JsonObject& directory,
                                  std::wstring_view sessionPin);
void StageManagedMod(const ManagedModRelease& release, const fs::path& client);
void CheckManagedMod(const ManagedModRelease& release, const fs::path& client);
}
