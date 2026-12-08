#include "core.h"

#include <algorithm>
#include <array>
#include <memory>
#include <type_traits>

namespace of {
namespace {
bool File(const fs::path& path) {
    std::error_code error;
    return fs::is_regular_file(path, error);
}

bool GameDirectory(const fs::path& folder) {
    std::error_code error;
    return File(folder / L"launcher.exe") && File(folder / L"GameAssembly.dll") &&
           fs::is_directory(folder / L"launcher_Data", error);
}

bool SameGame(const Instance& first, const Instance& second) {
    return SameClientEntry(first.exe, second.exe) ||
           SameClientEntry(first.sourceExe, second.exe) || SameClientEntry(first.exe, second.sourceExe) ||
           SameClientEntry(first.sourceExe, second.sourceExe);
}

void AddCandidate(std::vector<Instance>& found, const fs::path& path,
                  const fs::path& launcherFolder) {
    try {
        auto client = ImportClient(path);
        std::error_code error;
        if (!File(client.exe) || fs::equivalent(ExecutablePath(), client.exe, error)) return;
        const auto setup = ApplyClientDefaults(client, launcherFolder);
        if (setup != ClientSetup::Ready && (setup != ClientSetup::NeedsPlayerClient || !NeedsPlayerLink(client))) return;
        const auto duplicate = std::ranges::find_if(found, [&](const auto& other) { return SameGame(client, other); });
        if (duplicate == found.end())
            found.push_back(std::move(client));
        else if (!IsStockClient(*duplicate) && IsStockClient(client))
            *duplicate = std::move(client);
    } catch (const winrt::hresult_error&) {
        // Optional discovery entries can be stale.
    } catch (const std::exception&) {
    }
}

void Nearby(std::vector<Instance>& found, const fs::path& folder,
            const fs::path& launcherFolder) {
    if (!folder.is_absolute()) return;
    if (File(folder / L"of-launch.json"))
        AddCandidate(found, folder / L"of-launch.json", launcherFolder);
    else if (GameDirectory(folder) || File(folder / L".of-private-client.json"))
        AddCandidate(found, folder / L"launcher.exe", launcherFolder);
    const auto client = folder / L"Client";
    if (File(client / L"of-launch.json"))
        AddCandidate(found, client / L"of-launch.json", launcherFolder);
    else if (GameDirectory(client) || File(client / L".of-private-client.json") ||
             File(folder / L"player-settings.json"))
        AddCandidate(found, client / L"launcher.exe", launcherFolder);
}

std::wstring RegistryText(HKEY key, const wchar_t* subkey, const wchar_t* value) {
    std::array<wchar_t, 1024> buffer{};
    DWORD bytes = static_cast<DWORD>(sizeof(buffer));
    if (RegGetValueW(key, subkey, value, RRF_RT_REG_SZ | RRF_RT_REG_EXPAND_SZ, nullptr, buffer.data(), &bytes) != ERROR_SUCCESS)
        return {};
    return buffer.data();
}

void RegistryGames(std::vector<Instance>& found, const fs::path& launcherFolder) {
    constexpr wchar_t uninstall[] = L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall";
    for (auto hive : {HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE}) {
        for (auto view : {KEY_WOW64_64KEY, KEY_WOW64_32KEY}) {
            HKEY entries{};
            if (RegOpenKeyExW(hive, uninstall, 0, KEY_READ | view, &entries) != ERROR_SUCCESS) continue;
            std::unique_ptr<std::remove_pointer_t<HKEY>, decltype(&RegCloseKey)> close(entries, RegCloseKey);
            for (DWORD index = 0;; ++index) {
                std::array<wchar_t, 256> name{};
                DWORD length = static_cast<DWORD>(name.size());
                const auto status = RegEnumKeyExW(entries, index, name.data(), &length, nullptr, nullptr, nullptr, nullptr);
                if (status == ERROR_MORE_DATA) continue;
                if (status != ERROR_SUCCESS) break;
                const auto title = RegistryText(entries, name.data(), L"DisplayName");
                const bool taptap = _wcsicmp(title.c_str(), L"TapTap") == 0;
                if (!taptap && !title.starts_with(L"开放空间") && _wcsicmp(title.c_str(), L"OverField") != 0) continue;
                const fs::path folder = Trim(RegistryText(entries, name.data(), L"InstallLocation"));
                if (!folder.is_absolute() || GetDriveTypeW(folder.root_path().c_str()) != DRIVE_FIXED) continue;
                Nearby(found, taptap ? folder / L"PC Games" / L"176228" : folder, launcherFolder);
            }
        }
    }
}
}

std::vector<Instance> DiscoverClients(const fs::path& launcherFolder, const fs::path& stateFolder,
                                      bool includeInstalled) {
    std::vector<Instance> found;
    Nearby(found, launcherFolder, launcherFolder);
    Nearby(found, launcherFolder.parent_path(), launcherFolder);
    if (includeInstalled && std::ranges::none_of(found, IsStockClient)) {
        RegistryGames(found, launcherFolder);
        const auto drives = GetLogicalDrives();
        for (unsigned i = 0; i < 26; ++i) {
            if (!(drives & (1u << i))) continue;
            const wchar_t letter[]{static_cast<wchar_t>(L'A' + i), L':', L'\\', L'\0'};
            if (GetDriveTypeW(letter) != DRIVE_FIXED) continue;
            const auto folder = fs::path(letter) / L"TapTap" / L"PC Games" / L"176228";
            if (GameDirectory(folder))
                AddCandidate(found, folder / L"launcher.exe", launcherFolder);
        }
    }
    if (std::ranges::none_of(found, IsStockClient)) {
        for (const auto& folder : {stateFolder, launcherFolder}) {
            const auto home = PlayerPackageHint(folder);
            if (!home.empty()) AddCandidate(found, home / L"Client" / L"launcher.exe", launcherFolder);
        }
    }
    std::ranges::stable_partition(found, IsStockClient);
    return found;
}
}
