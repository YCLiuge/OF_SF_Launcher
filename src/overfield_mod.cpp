#include "overfield_mod.h"
#include "stock_client.h"
#include "resource.h"

#include <initguid.h>
#include <cor.h>
#include <array>
#include <bcrypt.h>

namespace of {
namespace {
struct ModSlot {
    const wchar_t* file;
    const wchar_t* entryType;
};

constexpr ModSlot coreMod{L"mod.dll", L"mod.Core"};
constexpr ModSlot redirectMod{L"OverField.PrivateServer.dll", L"OverField.PrivateServer.PrivateServerMod"};
constexpr auto chatLibrary = L"UserLibs/Chat.Client.dll";
constexpr auto bundleFolder = L"stock-client/overfield-mod";

bool File(const fs::path& path) {
    std::error_code error;
    return fs::is_regular_file(path, error);
}

fs::path BundledMod(const Instance& client, const wchar_t* filename) {
    auto path = ExecutableFolder() / bundleFolder / filename;
    if (File(path)) return path;
    if (!client.kit.empty()) {
        path = client.kit.parent_path() / bundleFolder / filename;
        if (File(path)) return path;
    }
    return {};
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

bool LoaderAvailable(const Instance& client) {
    const auto game = client.exe.parent_path();
    return File(client.exe) && File(game / L"version.dll") && File(game / L"MelonLoader/net6/MelonLoader.dll");
}

bool MatchesSlot(const fs::path& path, const ModSlot& slot) {
    // The Windows metadata reader opens a read-only scope. It never loads the Mod assembly.
    winrt::com_ptr<IMetaDataDispenser> dispenser;
    if (FAILED(CoCreateInstance(CLSID_CorMetaDataDispenser, nullptr, CLSCTX_INPROC_SERVER,
                                IID_IMetaDataDispenser, dispenser.put_void())))
        throw Error(L"无法打开 Windows 的 .NET 元数据读取组件。");
    winrt::com_ptr<IMetaDataImport2> metadata;
    if (FAILED(dispenser->OpenScope(path.c_str(), ofRead, IID_IMetaDataImport2,
                                    reinterpret_cast<IUnknown**>(metadata.put())))) return false;
    mdTypeDef entry{};
    DWORD kind{}, machine{};
    const void* attribute = nullptr;
    ULONG length{};
    return SUCCEEDED(metadata->GetPEKind(&kind, &machine)) &&
           (machine == IMAGE_FILE_MACHINE_AMD64 || machine == IMAGE_FILE_MACHINE_I386) &&
           (kind & peILonly) && !(kind & pe32BitRequired) &&
           metadata->FindTypeDefByName(slot.entryType, mdTokenNil, &entry) == S_OK &&
           metadata->GetCustomAttributeByName(TokenFromRid(1, mdtAssembly), L"MelonLoader.MelonInfoAttribute",
                                              &attribute, &length) == S_OK && length;
}

fs::path ModPath(const fs::path& game, const ModSlot& slot, bool enabled) {
    auto path = game / L"Mods" / slot.file;
    if (!enabled) path += L".oflauncher-disabled";
    return path;
}

ModState InspectSlot(const fs::path& game, const ModSlot& slot) {
    const auto active = ModPath(game, slot, true);
    const auto disabled = ModPath(game, slot, false);
    if (!PlainPath(game / L"Mods", true) || !PlainPath(active, false) || !PlainPath(disabled, false))
        return ModState::Conflict;
    if (File(active)) return !File(disabled) && MatchesSlot(active, slot) ? ModState::Enabled : ModState::Conflict;
    if (File(disabled)) return MatchesSlot(disabled, slot) ? ModState::Disabled : ModState::Conflict;
    return ModState::Available;
}

struct Staging {
    const fs::path& game;
    fs::path folder;
    std::vector<fs::path> files;
    bool keep = false;

    fs::path Own(std::wstring_view name) {
        if (folder.empty()) {
            auto directory = game / (L".of-mod-" + NewId());
            if (!CreateDirectoryW(directory.c_str(), nullptr))
                throw Error(L"无法在游戏目录准备 Mod。" + ErrorText(GetLastError()));
            folder = std::move(directory);
        }
        return files.emplace_back(folder / name);
    }

    ~Staging() {
        if (keep || folder.empty()) return;
        for (const auto& file : files) {
            const auto attributes = GetFileAttributesW(file.c_str());
            if (attributes != INVALID_FILE_ATTRIBUTES && (attributes & FILE_ATTRIBUTE_READONLY))
                SetFileAttributesW(file.c_str(), attributes & ~FILE_ATTRIBUTE_READONLY);
            DeleteFileW(file.c_str());
        }
        RemoveDirectoryW(folder.c_str());
    }
};

void CopyMod(const fs::path& from, const fs::path& to) {
    if (!CopyFileW(from.c_str(), to.c_str(), TRUE))
        throw Error(L"无法复制 " + from.filename().wstring() + L"。" + ErrorText(GetLastError()));
}

void CheckModFile(const fs::path& path, const ModSlot& slot) {
    if (!MatchesSlot(path, slot)) throw Error(L"所选文件不是此客户端支持的 " + std::wstring(slot.file) + L"。");
}

fs::path StageModFile(Staging& stage, const fs::path& source, const ModSlot& slot) {
    if (source.empty()) return {};
    const auto target = stage.Own(slot.file);
    CopyMod(source, target);
    CheckModFile(target, slot);
    return target;
}

void FetchLegacyPackage(const Staging& stage, const fs::path& archive) {
    auto environment = InheritedEnvironment(L"OF_MOD_");
    environment[L"OF_MOD_STAGE"] = stage.folder.native();
    if (!archive.empty()) environment[L"OF_MOD_ARCHIVE"] = archive.native();
    auto helper = StartProcess(SystemPowerShell(), stage.folder, PowerShellCommand(EmbeddedText(IDR_MOD_PACKAGE)),
                               &environment, CREATE_NO_WINDOW);
    const auto wait = WaitForSingleObject(helper.handle.get(), 90000);
    if (wait == WAIT_TIMEOUT) {
        TerminateProcess(helper.handle.get(), 1);
        WaitForSingleObject(helper.handle.get(), 3000);
        throw Error(L"获取 Mod 超时。可以选择本地 DLL 或作者版 ZIP。");
    }
    DWORD code{};
    if (wait != WAIT_OBJECT_0 || !GetExitCodeProcess(helper.handle.get(), &code))
        throw Error(L"无法读取 Mod 安装结果。");
    if (code == 10) throw Error(L"无法下载作者版 Mod。可以选择本地 DLL 或作者版 ZIP。");
    if (code == 11) throw Error(L"请选择受支持的旧版作者 ZIP，或直接导入新版 DLL。");
    if (code) throw Error(L"无法解包 OverField Mod。请检查游戏目录权限。");
}

bool NeedsLegacyLibrary(const fs::path& game, ModState state) {
    if ((state != ModState::Enabled && state != ModState::Disabled) || File(game / chatLibrary)) return false;
    // Only the pinned release formerly installed by the launcher requests the old ZIP for repair.
    constexpr std::array<BYTE, 32> expected{0xa9, 0xa9, 0xe4, 0x45, 0xbd, 0x5f, 0x61, 0x08,
        0xed, 0xeb, 0xda, 0x96, 0x9b, 0x0b, 0xa7, 0x99, 0xfb, 0x60, 0xb8, 0x74, 0x2c, 0x97, 0x6b, 0xca,
        0xad, 0x28, 0x41, 0x14, 0x7e, 0xe3, 0x4e, 0x9a};
    constexpr DWORD length = 233472;
    winrt::file_handle file(CreateFileW(ModPath(game, coreMod, state == ModState::Enabled).c_str(),
        GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr));
    LARGE_INTEGER size{};
    if (!file || !GetFileSizeEx(file.get(), &size) || size.QuadPart != length) return false;
    std::vector<BYTE> data(length);
    DWORD read{};
    std::array<BYTE, 32> digest{};
    return ReadFile(file.get(), data.data(), length, &read, nullptr) && read == length &&
           BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0, data.data(), length, digest.data(),
                      static_cast<ULONG>(digest.size())) == 0 && digest == expected;
}

struct Move {
    fs::path from, to, backup;
};

void PlanSlot(Staging& stage, std::vector<Move>& moves, const ModSlot& slot, ModState state,
              std::optional<bool> enabled, const fs::path& replacement) {
    if (!enabled && replacement.empty()) return;
    const bool active = state == ModState::Enabled;
    const auto next = ModPath(stage.game, slot, enabled.value_or(active || state == ModState::Available));
    if (state == ModState::Available) {
        if (!replacement.empty()) moves.push_back({replacement, next, {}});
        else if (enabled.value_or(false)) throw Error(L"请先导入 " + std::wstring(slot.file) + L"。");
        return;
    }

    const auto current = ModPath(stage.game, slot, active);
    if (!replacement.empty()) {
        const auto backup = stage.Own(std::wstring(slot.file) + L".previous");
        CopyMod(current, backup);
        // Replace the complete DLL at its current path before moving it to the other switch state.
        moves.push_back({replacement, current, backup});
    }
    if (current != next) moves.push_back({current, next, {}});
}

void CommitModFiles(Staging& stage, const std::vector<Move>& moves) {
    size_t applied = 0;
    for (const auto& move : moves) {
        const auto flags = MOVEFILE_WRITE_THROUGH | (move.backup.empty() ? 0 : MOVEFILE_REPLACE_EXISTING);
        if (MoveFileExW(move.from.c_str(), move.to.c_str(), flags)) {
            ++applied;
            continue;
        }
        const auto error = GetLastError();
        bool restored = true;
        while (applied) {
            const auto& done = moves[--applied];
            if (done.backup.empty()) {
                if (!MoveFileExW(done.to.c_str(), done.from.c_str(), MOVEFILE_WRITE_THROUGH)) restored = false;
            } else if (!MoveFileExW(done.backup.c_str(), done.to.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
                restored = false;
            }
        }
        if (!restored) {
            stage.keep = true;
            const auto location = stage.folder.empty() ? stage.game / L"Mods" : stage.folder;
            throw Error(L"Mod 替换未完成。请检查 " + location.native() + L"。" + ErrorText(error));
        }
        throw Error(L"无法替换 " + move.to.filename().wstring() + L"。" + ErrorText(error));
    }
}
}

ModFiles SelectModFiles(const std::vector<fs::path>& paths) {
    ModFiles files;
    for (const auto& path : paths) {
        const auto name = path.filename().native();
        const auto extension = path.extension().native();
        auto* target = _wcsicmp(name.c_str(), coreMod.file) == 0 ? &files.core :
                       _wcsicmp(name.c_str(), redirectMod.file) == 0 ? &files.privateServer :
                       _wcsicmp(extension.c_str(), L".zip") == 0 ? &files.archive : nullptr;
        if (!target) throw Error(L"请选择 mod.dll、OverField.PrivateServer.dll 或作者版 mod.zip。");
        if (!target->empty()) throw Error(L"每种 Mod 文件请选择一份。");
        *target = path;
    }
    if (!files.core.empty() && !files.archive.empty()) throw Error(L"mod.dll 和作者版 ZIP 请选择其中一份。");
    return files;
}

ModStatus InspectOverFieldMod(const Instance& client, const fs::path& state) {
    auto game = client.exe.parent_path();
    if (IsStockClient(client)) {
        if (client.kit.empty()) return {};
        game = PreparedStockDirectory(client, state);
    } else if (!LoaderAvailable(client)) return {};
    const auto core = game.empty() ? ModState::Available : InspectSlot(game, coreMod);
    const auto redirect = game.empty() ? ModState::Available : InspectSlot(game, redirectMod);
    return {core, redirect, core == ModState::Available && !BundledMod(client, coreMod.file).empty(),
            redirect == ModState::Available && !BundledMod(client, redirectMod.file).empty()};
}

void ApplyOverFieldMod(const Instance& client, const ModChange& change) {
    if (IsStockClient(client) || !LoaderAvailable(client)) throw Error(L"此客户端需要已配置的 MelonLoader。");
    // Hold the executable open for writing with no sharing so a game cannot start mid-update.
    winrt::file_handle exclusive(CreateFileW(client.exe.c_str(), GENERIC_READ | FILE_WRITE_DATA, 0, nullptr,
                                            OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!exclusive) {
        const auto error = GetLastError();
        if (error == ERROR_SHARING_VIOLATION || error == ERROR_LOCK_VIOLATION || error == ERROR_USER_MAPPED_FILE)
            throw Error(L"请退出游戏后再修改 Mod。");
        throw Error(L"无法独占游戏入口。" + ErrorText(error));
    }

    const auto game = client.exe.parent_path();
    const auto state = InspectOverFieldMod(client);
    if (((change.core || change.files.UpdatesCore()) && state.core == ModState::Conflict) ||
        ((change.privateServer || !change.files.privateServer.empty()) && state.privateServer == ModState::Conflict)) {
        throw Error(L"Mod 目录或同名文件发生冲突，请检查游戏的 Mods 目录。");
    }
    Staging stage{game};
    std::vector<Move> moves;
    fs::path core, chat;

    const bool defaultCore = change.core.value_or(false) && !change.files.UpdatesCore() && state.core == ModState::Available;
    const auto bundledCore = defaultCore ? BundledMod(client, coreMod.file) : fs::path{};
    const bool repairChat = change.core.value_or(false) && !change.files.UpdatesCore() && NeedsLegacyLibrary(game, state.core);
    if (!change.files.archive.empty() || (defaultCore && bundledCore.empty()) || repairChat) {
        const auto legacyCore = stage.Own(coreMod.file);
        chat = stage.Own(L"Chat.Client.dll");
        stage.Own(L"package.zip");
        FetchLegacyPackage(stage, change.files.archive);
        CheckModFile(legacyCore, coreMod);
        if (!repairChat) core = legacyCore;
    } else if (!bundledCore.empty() && !File(game / chatLibrary)) {
        const auto library = bundledCore.parent_path() / L"Chat.Client.dll";
        if (File(library)) {
            chat = stage.Own(L"Chat.Client.dll");
            CopyMod(library, chat);
        }
    }
    if (!chat.empty() && !File(game / chatLibrary)) {
        if (!PlainPath(game / L"UserLibs", true) || !PlainPath(game / chatLibrary, false) || !File(chat))
            throw Error(L"无法安装 Mod 的 Chat.Client.dll。");
        fs::create_directories(game / L"UserLibs");
        moves.push_back({chat, game / chatLibrary, {}});
    }
    if (core.empty()) core = StageModFile(stage, change.files.core.empty() ? bundledCore : change.files.core, coreMod);
    auto privateSource = change.files.privateServer;
    if (privateSource.empty() && change.privateServer.value_or(false) && state.privateServer == ModState::Available)
        privateSource = BundledMod(client, redirectMod.file);
    const auto redirect = StageModFile(stage, privateSource, redirectMod);

    PlanSlot(stage, moves, coreMod, state.core, change.core, core);
    PlanSlot(stage, moves, redirectMod, state.privateServer, change.privateServer, redirect);
    if (moves.empty()) return;
    fs::create_directories(game / L"Mods");
    CommitModFiles(stage, moves);
}
}
