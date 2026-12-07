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

fs::path ShortAscii(const fs::path& path) {
    if (Ascii(path)) return path;
    std::array<wchar_t, MAX_PATH> name{};
    const auto length = GetShortPathNameW(path.c_str(), name.data(), static_cast<DWORD>(name.size()));
    if (!length || length >= name.size()) return {};
    fs::path shortened(name.data());
    return Ascii(shortened) ? shortened : fs::path{};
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

fs::path AsciiAlias(const fs::path& target, const fs::path& base, const std::wstring& id) {
    const auto parent = ShortAscii(base);
    if (parent.empty() || !SameVolume(target, parent)) return {};
    std::error_code error;
    const auto physical = fs::canonical(parent, error);
    if (error || _wcsicmp(physical.c_str(), target.c_str()) == 0) return {};
    const auto relative = physical.lexically_relative(target);
    if (!relative.empty() && *relative.begin() != L"..") return {};
    const auto alias = parent / (L".of-client-" + id);
    return CreateAlias(alias, target) ? alias : fs::path{};
}
}

Instance PrepareClientPath(Instance client, const fs::path& state) {
    if (Ascii(client.exe)) return client;
    const auto directory = client.exe.parent_path();
    std::error_code error;
    if (!fs::is_directory(directory / L"MelonLoader", error) ||
        !fs::is_regular_file(directory / L"version.dll", error)) return client;

    const auto target = fs::canonical(_wcsicmp(directory.filename().c_str(), L"Client") == 0 ?
                                      directory.parent_path() : directory, error);
    if (error || target.root_name().native().size() != 2)
        throw Error(L"此客户端的旧版运行组件需要本机磁盘上的游戏目录。");
    auto entry = fs::canonical(client.exe, error);
    if (error) throw Error(L"无法定位游戏入口。");
    const auto relative = entry.lexically_relative(target);
    if (relative.empty() || *relative.begin() == L"..") throw Error(L"游戏入口与启动目录不匹配。");

    auto alias = ShortAscii(target);
    if (alias.empty() && !state.empty()) alias = AsciiAlias(target, state, client.id);
    for (auto parent = target.parent_path(); alias.empty() && parent.has_relative_path(); parent = parent.parent_path())
        alias = AsciiAlias(target, parent, client.id);
    if (!alias.empty()) {
        auto exe = ShortAscii(alias / relative);
        if (!exe.empty() && fs::equivalent(exe, entry, error)) {
            if (fs::equivalent(client.cwd, directory, error)) client.cwd = exe.parent_path();
            client.exe = std::move(exe);
            return client;
        }
    }
    throw Error(L"无法建立旧版运行组件可读取的游戏路径。请将玩家包放在本机磁盘的英文路径下。");
}
}
