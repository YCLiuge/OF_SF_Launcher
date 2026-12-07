#include "forms.h"
#include "host.h"

#include <commctrl.h>

namespace of {
namespace {
int Ask(HWND owner, const wchar_t* title, const wchar_t* detail, const wchar_t* first, const wchar_t* second) {
    const TASKDIALOG_BUTTON actions[]{{IDYES, first}, {IDNO, second}};
    TASKDIALOGCONFIG dialog{sizeof(dialog)};
    dialog.hwndParent = owner;
    dialog.dwFlags = TDF_ALLOW_DIALOG_CANCELLATION | TDF_USE_COMMAND_LINKS | TDF_POSITION_RELATIVE_TO_WINDOW;
    dialog.dwCommonButtons = TDCBF_CANCEL_BUTTON;
    dialog.pszWindowTitle = L"选择游戏";
    dialog.pszMainInstruction = title;
    dialog.pszContent = detail;
    dialog.cButtons = ARRAYSIZE(actions);
    dialog.pButtons = actions;
    dialog.nDefaultButton = IDYES;
    int selected = IDCANCEL;
    winrt::check_hresult(TaskDialogIndirect(&dialog, &selected, nullptr, nullptr));
    return selected;
}

const Instance* PreviousSelection(const fs::path& path, const std::vector<Instance>& saved) {
    if (_wcsicmp(path.extension().c_str(), L".exe") != 0) return nullptr;
    const Instance* match = nullptr;
    for (const auto& entry : saved) {
        if (entry.sourceExe.empty() && !IsStockClient(entry)) continue;
        const auto& source = entry.sourceExe.empty() ? entry.exe : entry.sourceExe;
        if (!SameClientEntry(path, source)) continue;
        if (match) return nullptr;  // Multiple deliberately separate profiles may share a source.
        match = &entry;
    }
    return match;
}

std::optional<Instance> Prepare(HWND owner, Instance client, const std::vector<Instance>& saved, const fs::path& stateFolder) {
    const auto folder = ExecutableFolder();
    for (;;) {
        switch (ApplyClientDefaults(client, folder, saved, stateFolder)) {
        case ClientSetup::Ready:
            ValidateOnlineLaunch(client);
            return client;
        case ClientSetup::NeedsPlayerClient:
            if (NeedsPlayerLink(client)) return client;
            throw Error(L"所选配置中的游戏入口不存在，请选择玩家包里的游戏文件。");
        case ClientSetup::NeedsKit: {
            const auto path = Pick(owner, L"选择玩家包中的 OverField-Server 兼容组件");
            if (path.empty()) return {};
            client.kit = FindServerKit(path);
            if (client.kit.empty()) throw Error(L"该文件夹缺少玩家兼容组件。可使用完整便携包或选择 OverField-Server 目录。");
            break;
        }
        case ClientSetup::NeedsChannel: {
            const auto answer = Ask(owner, L"这个游戏来自哪个平台？", nullptr, L"TapTap", L"哔哩哔哩");
            if (answer == IDCANCEL) return {};
            client.channel = answer == IDYES ? L"taptap" : L"bilibili";
            break;
        }
        case ClientSetup::NeedsPorts:
            if (ConfigureClient(owner, client, true)) return client;
            return {};
        }
    }
}
}

std::optional<Instance> SelectOnlineClient(HWND owner, const std::vector<Instance>& saved,
                                          const fs::path& stateFolder, const Instance* existing) {
    if (existing) return Prepare(owner, *existing, saved, stateFolder);
    const auto path = Pick(owner, L"选择游戏 EXE 或启动配置", L"*.exe;*.json");
    if (path.empty()) return {};
    if (const auto prior = PreviousSelection(path, saved)) return Prepare(owner, *prior, saved, stateFolder);
    return Prepare(owner, ImportClient(path), saved, stateFolder);
}

std::optional<Instance> ChoosePlayerLink(HWND owner, const Instance& selected) {
    const auto path = Pick(owner, L"关联玩家包的 player-settings.json 或 Client 下的 launcher.exe", L"*.json;*.exe");
    if (path.empty()) return {};
    auto player = Prepare(owner, ImportClient(path), {}, {});
    if (!player) return {};
    if (player->mode != L"ofsf" || player->kit.empty())
        throw Error(L"请选择已配置联机的玩家包里的 player-settings.json 或 Client 下的 launcher.exe。");
    auto linked = selected;
    LinkPlayerClient(linked, *player);
    return linked;
}
}
