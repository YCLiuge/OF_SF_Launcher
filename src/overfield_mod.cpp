#include "overfield_mod.h"
#include "resource.h"

#include <array>
#include <bcrypt.h>

namespace of {
namespace {
constexpr auto entry = L"Mods/mod.dll";
constexpr auto inactive = L"Mods/mod.dll.oflauncher-disabled";
constexpr auto dependency = L"UserLibs/Chat.Client.dll";

bool File(const fs::path& path) {
    std::error_code error;
    return fs::is_regular_file(path, error);
}

bool PlainPath(const fs::path& path, bool directory) {
    const auto attributes = GetFileAttributesW(path.c_str());
    if (attributes == INVALID_FILE_ATTRIBUTES) {
        const auto error = GetLastError();
        return error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND;
    }
    return !(attributes & FILE_ATTRIBUTE_REPARSE_POINT) &&
           bool(attributes & FILE_ATTRIBUTE_DIRECTORY) == directory;
}

bool IsOverFieldMod(const fs::path& path) {
    // The current author ZIP and the old player's pinned ZIP ship the same DLL.
    constexpr std::array<BYTE, 32> expected{0xa9, 0xa9, 0xe4, 0x45, 0xbd, 0x5f, 0x61, 0x08,
        0xed, 0xeb, 0xda, 0x96, 0x9b, 0x0b, 0xa7, 0x99, 0xfb, 0x60, 0xb8, 0x74, 0x2c, 0x97, 0x6b, 0xca,
        0xad, 0x28, 0x41, 0x14, 0x7e, 0xe3, 0x4e, 0x9a};
    constexpr DWORD length = 233472;
    winrt::file_handle file(CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE,
                                       nullptr, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr));
    LARGE_INTEGER size{};
    if (!file || !GetFileSizeEx(file.get(), &size) || size.QuadPart != length) return false;
    std::vector<BYTE> data(length);
    DWORD read{};
    std::array<BYTE, 32> digest{};
    return ReadFile(file.get(), data.data(), length, &read, nullptr) && read == length &&
           BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0, data.data(), length, digest.data(),
                      static_cast<ULONG>(digest.size())) == 0 && digest == expected;
}

struct Staging {
    fs::path folder;
    ~Staging() {
        if (folder.empty()) return;
        for (auto name : {L"mod.dll", L"Chat.Client.dll", L"package.zip"}) DeleteFileW((folder / name).c_str());
        RemoveDirectoryW(folder.c_str());
    }
};

void FetchPackage(Staging& stage, const fs::path& game, const fs::path& archive) {
    auto folder = game / (L".of-mod-" + NewId());
    if (!CreateDirectoryW(folder.c_str(), nullptr))
        throw Error(L"无法在游戏目录准备 Mod。" + ErrorText(GetLastError()));
    stage.folder = std::move(folder);
    auto environment = InheritedEnvironment(L"OF_MOD_");
    environment[L"OF_MOD_STAGE"] = stage.folder.native();
    if (!archive.empty()) environment[L"OF_MOD_ARCHIVE"] = archive.native();
    auto helper = StartProcess(SystemPowerShell(), stage.folder, PowerShellCommand(EmbeddedText(IDR_MOD_PACKAGE)),
                               &environment, CREATE_NO_WINDOW);
    const auto wait = WaitForSingleObject(helper.handle.get(), 90000);
    if (wait == WAIT_TIMEOUT) {
        TerminateProcess(helper.handle.get(), 1);
        WaitForSingleObject(helper.handle.get(), 3000);
        throw Error(L"获取 Mod 超时。可从设置选择作者的 mod.zip。");
    }
    DWORD code{};
    if (wait != WAIT_OBJECT_0 || !GetExitCodeProcess(helper.handle.get(), &code))
        throw Error(L"无法读取 Mod 安装结果。");
    if (code == 10) throw Error(L"无法从 GitHub 下载 Mod。可从设置选择作者的 mod.zip。");
    if (code == 11) throw Error(L"请选择当前支持的作者版 mod.zip。");
    if (code || !IsOverFieldMod(stage.folder / L"mod.dll") || !File(stage.folder / L"Chat.Client.dll"))
        throw Error(L"无法解包 OverField Mod。请检查游戏目录权限。");
}

void MoveMod(const fs::path& from, const fs::path& to) {
    if (!MoveFileExW(from.c_str(), to.c_str(), MOVEFILE_WRITE_THROUGH))
        throw Error(L"无法切换 OverField Mod。" + ErrorText(GetLastError()));
}

void RequireModSlot(ModStatus status) {
    if (status == ModStatus::NeedsLoader) throw Error(L"此客户端需要已配置的 MelonLoader。");
    if (status == ModStatus::Conflict) throw Error(L"Mod 目录或同名文件无法接管。");
}
}

ModStatus InspectOverFieldMod(const Instance& client) {
    const auto game = client.exe.parent_path();
    if (!File(client.exe) || !File(game / L"version.dll") ||
        !File(game / L"MelonLoader/net6/MelonLoader.dll")) return ModStatus::NeedsLoader;
    if (!PlainPath(game / L"Mods", true) || !PlainPath(game / L"UserLibs", true) ||
        !PlainPath(game / entry, false) || !PlainPath(game / inactive, false) ||
        !PlainPath(game / dependency, false)) return ModStatus::Conflict;
    const bool active = File(game / entry), disabled = File(game / inactive);
    if (active && disabled) return ModStatus::Conflict;
    if (active) return IsOverFieldMod(game / entry) ? ModStatus::Enabled : ModStatus::Conflict;
    if (disabled) return IsOverFieldMod(game / inactive) ? ModStatus::Disabled : ModStatus::Conflict;
    return ModStatus::Available;
}

void ApplyOverFieldMod(const Instance& client, const ModChange& change) {
    const auto game = client.exe.parent_path();
    auto state = InspectOverFieldMod(client);
    RequireModSlot(state);
    if ((state == ModStatus::Enabled) == change.enabled) return;

    Staging stage;
    if (change.enabled && (state == ModStatus::Available || !File(game / dependency)))
        FetchPackage(stage, game, change.archive);

    // An exclusive handle prevents the executable from starting during the switch.
    winrt::file_handle exclusive(CreateFileW(client.exe.c_str(), GENERIC_READ | FILE_WRITE_DATA, 0, nullptr,
                                            OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!exclusive) {
        const auto error = GetLastError();
        if (error == ERROR_SHARING_VIOLATION || error == ERROR_LOCK_VIOLATION)
            throw Error(L"请退出游戏后再切换 Mod。");
        throw Error(L"无法独占游戏入口。" + ErrorText(error));
    }
    state = InspectOverFieldMod(client);
    RequireModSlot(state);
    if ((state == ModStatus::Enabled) == change.enabled) return;
    if (!change.enabled) {
        MoveMod(game / entry, game / inactive);
        return;
    }
    if (stage.folder.empty() && (state == ModStatus::Available || !File(game / dependency)))
        throw Error(L"Mod 文件已变化，请重新打开设置。");
    if (!File(game / dependency)) {
        fs::create_directories(game / L"UserLibs");
        MoveMod(stage.folder / L"Chat.Client.dll", game / dependency);
    }
    if (state == ModStatus::Disabled) MoveMod(game / inactive, game / entry);
    else {
        fs::create_directories(game / L"Mods");
        MoveMod(stage.folder / L"mod.dll", game / entry);
    }
}
}
