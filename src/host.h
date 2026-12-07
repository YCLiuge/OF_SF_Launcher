#pragma once

#include "core.h"
#include "launch_progress.h"

namespace of {
enum class HostAction { Status, Start, Stop };

struct HostStatus {
    bool running = false;
    bool active = false;
    bool hasAdminPassword = false;
    unsigned adminPort = 0;
    unsigned port = 18443;
    std::wstring address;
    std::wstring invite;
    std::vector<std::wstring> addresses;
};

fs::path FindServerKit(const fs::path& directory);
fs::path FindHostKit(const fs::path& directory);
HostStatus RunHost(const fs::path& kit, const fs::path& world, HostAction action,
                   unsigned port = 18443, std::wstring_view address = {}, std::wstring_view database = {},
                   const ProgressSink& progress = {});
void AllowLan(HWND owner, const fs::path& kit, const HostStatus& server);
void OpenHostManager(HWND owner, const fs::path& world, const HostStatus& server);
void CopyHostAdminPassword(HWND owner, const fs::path& world, const HostStatus& server);
}
