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
                                  std::wstring_view sessionPin, const Realm& endpoint);
// Pin each cache directory against renames while publishing verified files.
class CacheDirectories {
    std::map<fs::path, winrt::file_handle> folders;
public:
    void Hold(const fs::path& path, bool create = false);
    void CheckFile(const fs::path& base, const fs::path& relative);
};
void RequireReplaceable(const fs::path& path);
void InstallManagedMod(const ManagedModRelease& release, const fs::path& client);
}
