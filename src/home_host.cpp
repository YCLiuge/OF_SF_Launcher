#include "home.h"
#include "resource.h"
#include "theme.h"

#include <commctrl.h>
#include <algorithm>

namespace of {
namespace {
struct HostOptions {
    fs::path kit;
    std::wstring address, database;
    unsigned port;
};

INT_PTR CALLBACK OptionsDialog(HWND window, UINT message, WPARAM wp, LPARAM lp) {
    if (auto drawn = theme::ModalMessage(window, message, wp, lp)) return drawn;
    auto options = reinterpret_cast<HostOptions*>(GetWindowLongPtrW(window, DWLP_USER));
    try {
        if (message == WM_INITDIALOG) {
            options = reinterpret_cast<HostOptions*>(lp);
            SetWindowLongPtrW(window, DWLP_USER, lp);
            Put(window, ID_KIT_PATH, options->kit.native());
            Put(window, ID_LAN_ADDRESS, options->address);
            Put(window, ID_DATABASE, options->database);
            SetDlgItemInt(window, ID_HOST_PORT, options->port, FALSE);
            for (const auto [id, cue] : {std::pair{ID_LAN_ADDRESS, L"自动选择局域网地址"},
                    {ID_KIT_PATH, L"选择服务端所在的文件夹"}, {ID_DATABASE, L"使用本机数据库或已有环境配置"}})
                SendDlgItemMessageW(window, id, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(cue));
            SendDlgItemMessageW(window, ID_HOST_PORT, EM_LIMITTEXT, 5, 0);
            SendDlgItemMessageW(window, ID_DATABASE, EM_LIMITTEXT, 4096, 0);
            return TRUE;
        }
        if (message != WM_COMMAND || !options) return FALSE;
        switch (LOWORD(wp)) {
        case ID_KIT_PICK: {
            auto folder = Pick(window, L"选择 Rust 服务端目录");
            if (!folder.empty()) {
                auto kit = FindHostKit(folder);
                if (kit.empty()) throw Error(L"当前目录中找不到服务端和配套资源。");
                Put(window, ID_KIT_PATH, kit.native());
            }
            return TRUE;
        }
        case IDOK: {
            const auto port = ReadPort(window, ID_HOST_PORT);
            if (port < 1024) throw Error(L"游戏端口必须在 1024 到 65535 之间。");
            *options = {Field(window, ID_KIT_PATH), Field(window, ID_LAN_ADDRESS), Field(window, ID_DATABASE), port};
            EndDialog(window, IDOK);
            return TRUE;
        }
        case IDCANCEL: EndDialog(window, IDCANCEL); return TRUE;
        }
    } catch (...) { MessageBoxW(window, ExceptionMessage().c_str(), L"开服设置", MB_OK | MB_ICONWARNING); }
    return FALSE;
}
}

void Home::ConfigureHost() {
    if (host_.running) {
        const auto menu = CreatePopupMenu();
        if (!menu) throw Error(L"无法打开管理选项。");
        if (host_.hasAdminPassword) AppendMenuW(menu, MF_STRING, ID_ADMIN_PASSWORD, L"复制 root 初始密码");
        if (host_.address != L"127.0.0.1") AppendMenuW(menu, MF_STRING, ID_FIREWALL, L"允许局域网通过防火墙…");
        RECT anchor{};
        GetWindowRect(GetDlgItem(window_, ID_HOST_SETTINGS), &anchor);
        const auto selected = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTALIGN,
                                             anchor.right, anchor.bottom, 0, window_, nullptr);
        DestroyMenu(menu);
        if (selected) Command(selected);
        return;
    }
    HostOptions options{hostKit_, settings_.hostAddress, database_, settings_.hostPort};
    if (DialogBoxParamW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(IDD_HOST_OPTIONS), window_, OptionsDialog,
                        reinterpret_cast<LPARAM>(&options)) != IDOK) return;
    auto updated = settings_;
    if (options.kit != hostKit_) updated.hostKit = options.kit;
    updated.hostPort = options.port;
    updated.hostAddress = options.address;
    Store(std::move(updated));
    hostKit_ = std::move(options.kit);
    database_ = std::move(options.database);
    Update();
}

void Home::ChangePage(bool host) {
    if (hostPage_ == host) return;
    hostPage_ = host;
    Status(L"");
    if (host) {
        hostKit_ = FindHostKit(settings_.hostKit);
        if (hostKit_.empty()) hostKit_ = FindHostKit(ExecutableFolder());
    }
    Update();
    std::error_code error;
    if (host && !hostKit_.empty() && (host_.active ||
        fs::is_regular_file(directory_ / L"local-server" / L"rust-host.json", error))) RunHostAction(HostAction::Status);
    if (!host) SetFocus(GetDlgItem(window_, ID_ENDPOINT));
}

void Home::UpdateHost(bool busy) const {
    const auto show = [&](int id, bool visible) {
        ShowWindow(GetDlgItem(window_, id), visible ? SW_SHOWNA : SW_HIDE);
        EnableWindow(GetDlgItem(window_, id), visible && !busy);
    };
    const bool running = hostPage_ && host_.running;
    const bool lan = running && host_.address != L"127.0.0.1";
    show(ID_HOST_SUMMARY, hostPage_);
    show(ID_HOST_SETTINGS, hostPage_ && ((!host_.active && writable_) ||
                                        (running && (lan || host_.hasAdminPassword))));
    Put(window_, ID_HOST_SETTINGS, running ? L"更多操作" : L"开服设置");
    show(ID_ADMIN, running && host_.adminPort);
    show(ID_INVITE, lan);
    show(ID_STOP, running);
    const bool missing = hostKit_.empty();
    std::wstring title, detail;
    if (running) {
        title = L"本地服运行中";
        detail = host_.address + L":" + std::to_wstring(host_.port);
    } else if (host_.active) {
        title = L"服务尚未就绪";
        detail = L"可先停止服务，再重新启动";
    } else {
        title = L"本地服务器";
        detail = missing ? L"请选择已解压的服务端目录" :
                 settings_.hostAddress.empty() ? L"待启动  ·  自动选择局域网地址" :
                 L"待启动  ·  " + settings_.hostAddress + L":" + std::to_wstring(settings_.hostPort);
    }
    Put(window_, ID_HOST_SUMMARY, title + L"\n" + detail);
    InvalidateRect(GetDlgItem(window_, ID_HOST_SUMMARY), nullptr, FALSE);
    RECT rect = !hostPage_ ? RECT{326, 188, 430, 210} : host_.active ?
                RECT{318, 169, 430, 191} : RECT{198, 138, 430, 163};
    MapDialogRect(window_, &rect);
    SetWindowPos(GetDlgItem(window_, IDOK), nullptr, rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top,
                 SWP_NOACTIVATE | SWP_NOZORDER);
    EnableWindow(GetDlgItem(window_, IDOK), !busy && (!hostPage_ || !missing || writable_));
    if (!hostPage_) {
        const auto client = Selected();
        Put(window_, IDOK, client && NeedsPlayerLink(*client) ? L"关联玩家包…" : L"登录并启动");
    } else {
        Put(window_, IDOK, running ? L"加入本机服" : host_.active ? L"停止本地服" :
                           missing ? L"选择服务端…" : L"启动本地服");
    }
}

void Home::RunHostAction(HostAction action) {
    const auto kit = hostKit_;
    const auto state = directory_ / L"local-server";
    const auto port = settings_.hostPort;
    const auto address = settings_.hostAddress;
    const auto database = action == HostAction::Start ? database_ : L"";
    if (port < 1024) throw Error(L"开服端口必须在 1024 到 65535 之间。");
    const auto progress = action == HostAction::Start ? BeginProgress(LaunchStage::PrepareHost) : ProgressSink{};
    Submit(action == HostAction::Start ? L"正在启动本地服…" :
                action == HostAction::Stop ? L"正在保存并停止本地服…" : L"正在读取本地服状态…",
           [kit, state, action, port, address, database, progress] {
        Result output;
        try {
            output.host = RunHost(kit, state, action, port, address, database, progress);
            if (output.host->running && output.host->address == L"127.0.0.1") output.message = L"当前仅本机可加入。";
            else if (action == HostAction::Stop) output.message = L"已停服，存档已保留。";
            else if (action == HostAction::Start && !output.host->running) output.message = L"服务未就绪，请停止后重启。";
        } catch (...) {
            output.message = ExceptionMessage();
            if (action != HostAction::Status) {
                try { output.host = RunHost(kit, state, HostAction::Status); }
                catch (...) {}
            }
        }
        return output;
    });
}

void Home::CopyInvitation() const {
    const auto& invite = host_.invite;
    auto memory = GlobalAlloc(GMEM_MOVEABLE, (invite.size() + 1) * sizeof(wchar_t));
    if (!memory) throw Error(L"无法复制联机邀请。");
    auto destination = static_cast<wchar_t*>(GlobalLock(memory));
    if (!destination) { GlobalFree(memory); throw Error(L"无法复制联机邀请。"); }
    std::copy_n(invite.c_str(), invite.size() + 1, destination);
    GlobalUnlock(memory);
    if (!OpenClipboard(window_)) { GlobalFree(memory); throw Error(L"剪贴板正被占用。"); }
    const auto copied = EmptyClipboard() && SetClipboardData(CF_UNICODETEXT, memory);
    CloseClipboard();
    if (!copied) { GlobalFree(memory); throw Error(L"无法复制联机邀请。"); }
    Status(L"邀请已复制。");
}

}
