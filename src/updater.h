#pragma once
#include "core.h"
#include <optional>
#include <stop_token>

namespace of {
struct LauncherUpdate {
    std::wstring version, url, sha256;
    DWORD size;
};
std::optional<LauncherUpdate> CheckLauncherUpdate(std::stop_token stop = {});
void InstallLauncherUpdate(const LauncherUpdate& release, std::stop_token stop = {});
void ConfirmLauncherUpdate();
}
