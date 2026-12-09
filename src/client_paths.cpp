#include "core.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <winioctl.h>

namespace of {
bool SameVolume(const fs::path& left, const fs::path& right) {
    std::array<wchar_t, MAX_PATH> first{}, second{};
    return GetVolumePathNameW(left.c_str(), first.data(), static_cast<DWORD>(first.size())) &&
           GetVolumePathNameW(right.c_str(), second.data(), static_cast<DWORD>(second.size())) &&
           _wcsicmp(first.data(), second.data()) == 0;
}

namespace {
bool Ascii(const fs::path& path) {
    return std::ranges::all_of(path.native(), [](wchar_t c) { return c < 128; });
}

fs::path ShortAscii(const fs::path& path, bool shorten = false) {
    if (!shorten && Ascii(path)) return path;
    std::array<wchar_t, MAX_PATH> name{};
    const auto length = GetShortPathNameW(path.c_str(), name.data(), static_cast<DWORD>(name.size()));
    if (!length || length >= name.size()) return {};
    fs::path shortened(name.data());
    return Ascii(shortened) ? shortened : fs::path{};
}

bool RetailPathFits(const fs::path& directory) {
    // Unity's legacy resource reader still has a MAX_PATH limit even when the launcher can open the file.
    constexpr std::wstring_view resource =
        L"\\launcher_Data\\yoo\\DefaultPackage\\ManifestFiles\\PackageManifest_DefaultPackage_0000-00-00-00-00-00.bytes";
    return directory.native().size() + resource.size() < MAX_PATH;
}

bool ExistingAlias(const fs::path& alias, const fs::path& target) {
    WIN32_FIND_DATAW data{};
    const auto found = FindFirstFileW(alias.c_str(), &data);
    if (found == INVALID_HANDLE_VALUE) return false;
    FindClose(found);
    std::error_code error;
    return (data.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) &&
           data.dwReserved0 == IO_REPARSE_TAG_MOUNT_POINT && fs::equivalent(alias, target, error);
}

bool CreateAlias(const fs::path& alias, const fs::path& target) {
    // A junction gives the native runtime a second spelling of the existing directory.
    struct MountPoint {
        DWORD tag = IO_REPARSE_TAG_MOUNT_POINT;
        WORD length{}, reserved{};
        WORD targetOffset{}, targetLength{}, displayOffset{}, displayLength{};
        wchar_t names[MAXIMUM_REPARSE_DATA_BUFFER_SIZE / sizeof(wchar_t) - 8]{};
    } record;
    static_assert(offsetof(MountPoint, names) == 16);
    const auto native = L"\\??\\" + target.native();
    if (native.size() + target.native().size() + 2 > std::size(record.names)) return false;
    record.targetLength = static_cast<WORD>(native.size() * sizeof(wchar_t));
    record.displayOffset = static_cast<WORD>(record.targetLength + sizeof(wchar_t));
    record.displayLength = static_cast<WORD>(target.native().size() * sizeof(wchar_t));
    std::ranges::copy(native, record.names);
    std::ranges::copy(target.native(), record.names + native.size() + 1);
    record.length = static_cast<WORD>(record.displayOffset + record.displayLength + sizeof(wchar_t) + 8);
    if (!CreateDirectoryW(alias.c_str(), nullptr)) return ExistingAlias(alias, target);
    winrt::file_handle directory(CreateFileW(alias.c_str(), GENERIC_WRITE, 0, nullptr, OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
    DWORD unused{};
    const bool applied = directory && DeviceIoControl(directory.get(), FSCTL_SET_REPARSE_POINT, &record,
        record.length + 8u, nullptr, 0, &unused, nullptr);
    directory.close();
    if (!applied) RemoveDirectoryW(alias.c_str());
    return applied;
}

fs::path AsciiAlias(const fs::path& target, const fs::path& base, const fs::path& relative,
                   const std::wstring& id, bool retail) {
    const auto parent = ShortAscii(base);
    if (parent.empty() || !SameVolume(target, parent)) return {};
    const auto alias = parent / (L".of-client-" + id);
    if (retail && !RetailPathFits((alias / relative).parent_path())) return {};
    std::error_code error;
    const auto physical = fs::canonical(parent, error);
    if (error || _wcsicmp(physical.c_str(), target.c_str()) == 0) return {};
    const auto fromTarget = physical.lexically_relative(target);
    if (!fromTarget.empty() && *fromTarget.begin() != L"..") return {};
    return CreateAlias(alias, target) ? alias : fs::path{};
}
}

Instance PrepareClientPath(Instance client, const fs::path& state, bool retail) {
    const auto directory = client.exe.parent_path();
    if (Ascii(client.exe) && (!retail || RetailPathFits(directory))) return client;
    std::error_code error;
    if (!retail && (!fs::is_directory(directory / L"MelonLoader", error) ||
                   !fs::is_regular_file(directory / L"version.dll", error))) return client;

    const auto target = fs::canonical(_wcsicmp(directory.filename().c_str(), L"Client") == 0 ?
                                      directory.parent_path() : directory, error);
    if (error || target.root_name().native().size() != 2)
        throw Error(L"此客户端的旧版运行组件需要本机磁盘上的游戏目录。");
    auto entry = fs::canonical(client.exe, error);
    if (error) throw Error(L"无法定位游戏入口。");
    const auto relative = entry.lexically_relative(target);
    if (relative.empty() || *relative.begin() == L"..") throw Error(L"游戏入口与启动目录不匹配。");

    const auto use = [&](fs::path exe) {
        if (exe.empty() || (retail && !RetailPathFits(exe.parent_path())) || !fs::equivalent(exe, entry, error))
            return false;
        if (fs::equivalent(client.cwd, directory, error)) client.cwd = exe.parent_path();
        client.exe = std::move(exe);
        return true;
    };
    if (use(ShortAscii(entry, true))) return client;
    const auto useAlias = [&](const fs::path& base) {
        const auto alias = AsciiAlias(target, base, relative, client.id, retail);
        return !alias.empty() && use(ShortAscii(alias / relative));
    };
    if (!state.empty() && useAlias(state)) return client;
    for (auto parent = target.parent_path(); parent.has_relative_path(); parent = parent.parent_path()) {
        if (useAlias(parent)) return client;
    }
    throw Error(L"无法为游戏建立短路径。请把启动器或玩家包移到本机磁盘中较短的英文目录。");
}
}
