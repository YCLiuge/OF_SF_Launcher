#include "home.h"
#include "resource.h"
#include "forms.h"
#include "pictures.h"
#include "save.h"
#include "theme.h"

#include <algorithm>
#include <commctrl.h>

namespace of {
namespace { constexpr UINT stageChanged = WM_APP + 12; }
Home::Home(fs::path directory, Settings settings, bool writable, bool fixture)
    : directory_(std::move(directory)), settings_(std::move(settings)), fixture_(fixture), writable_(writable),
      launchLog_(directory_) {
    if (!ready_) throw Error(L"无法创建启动器事件。");
}

HWND Home::Create(HINSTANCE instance, std::wstring_view previewPage) {
    if (previewPage.starts_with(L"host")) {
        hostPage_ = true;
        hostKit_ = LR"(D:\Servers\OF_SF_Rebuild)";
        host_.address = L"192.168.1.24";
        host_.addresses = {host_.address, L"127.0.0.1"};
        host_.active = host_.running = previewPage == L"host-running";
        host_.adminPort = host_.running ? 18444 : 0;
        host_.hasAdminPassword = host_.running;
    }
    auto dialog = CreateDialogParamW(instance, MAKEINTRESOURCEW(IDD_HOME), nullptr, DialogProc,
                                     reinterpret_cast<LPARAM>(this));
    if (!dialog) throw Error(L"无法打开启动器。");
    if (previewPage == L"launching") BeginProgress(LaunchStage::RequestTicket);
    return dialog;
}

INT_PTR CALLBACK Home::DialogProc(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
    auto home = reinterpret_cast<Home*>(GetWindowLongPtrW(window, DWLP_USER));
    if (message == WM_INITDIALOG) {
        home = reinterpret_cast<Home*>(lparam);
        SetWindowLongPtrW(window, DWLP_USER, lparam);
        home->window_ = window;
    }
    return home ? home->OnMessage(message, wparam, lparam) : FALSE;
}

INT_PTR Home::OnMessage(UINT message, WPARAM wparam, LPARAM lparam) {
    try {
        if (message == WM_INITDIALOG) {
            const auto icon = LoadIconW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(IDI_LAUNCHER));
            SendMessageW(window_, WM_SETICON, ICON_SMALL, reinterpret_cast<LPARAM>(icon));
            SendDlgItemMessageW(window_, ID_ENDPOINT, EM_LIMITTEXT, MaxRealmInput, 0);
            SendDlgItemMessageW(window_, ID_ENDPOINT, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"粘贴区服邀请或输入局域网地址"));
            SendDlgItemMessageW(window_, ID_USERNAME, EM_LIMITTEXT, 40, 0);
            SendDlgItemMessageW(window_, ID_PASSWORD, EM_LIMITTEXT, 128, 0);
            try { cover_ = LoadCover(GetDlgItem(window_, ID_COVER)); } catch (...) {}
            theme::Attach(window_);
            LOGFONTW font{};
            if (GetObjectW(reinterpret_cast<HFONT>(SendMessageW(window_, WM_GETFONT, 0, 0)), sizeof(font), &font)) {
                font.lfHeight = MulDiv(font.lfHeight, 83, 100);
                smallFont_ = CreateFontIndirectW(&font);
                if (smallFont_) SendDlgItemMessageW(window_, ID_VERSION, WM_SETFONT, reinterpret_cast<WPARAM>(smallFont_), FALSE);
            }
            RefreshVersion();
            SetTimer(window_, ID_LAUNCH_LOG, 1000, nullptr);
            ShowWindow(GetDlgItem(window_, ID_LAUNCH_PROGRESS), SW_HIDE);
            FillClients();
            if (const auto entry = Selected()) Put(window_, ID_ENDPOINT, entry->realm);
            BindCredentials();
            Update();
            if (!writable_) Status(L"配置读取失败，已保留原文件。");
            SendMessageW(window_, DM_SETDEFID, IDOK, 0);
            SetFocus(GetDlgItem(window_, hostPage_ ? ID_TAB_HOST : ID_ENDPOINT));
            return FALSE;
        }
        if (message == WM_DRAWITEM) {
            const auto& item = *reinterpret_cast<DRAWITEMSTRUCT*>(lparam);
            if (item.CtlID == ID_COVER) PaintCover(item, cover_);
            else if (item.CtlID == ID_HOST_SUMMARY) theme::DrawHostCard(item, host_.running);
            else theme::DrawAction(item, hostPage_);
            return TRUE;
        }
        if (message >= WM_CTLCOLORMSGBOX && message <= WM_CTLCOLORSTATIC) {
            return theme::Colors(message, reinterpret_cast<HDC>(wparam), reinterpret_cast<HWND>(lparam));
        }
        if (message == stageChanged) {
            if (progressVisible_ && work_.joinable() && !closing_) PaintProgress(PBST_NORMAL);
            return TRUE;
        }
        if (message == WM_TIMER && wparam == ID_LAUNCH_LOG) {
            launchLog_.Refresh();
            ShowRepairProgress();
            return TRUE;
        }
        if (message == WM_HELP && !work_.joinable() && !hostPage_) {
            ShowConnectionHelp(window_, HelpTopic::Invite);
            return TRUE;
        }
        if (message == WM_ACTIVATE && LOWORD(wparam) != WA_INACTIVE && returningFromAdmin_ &&
            hostPage_ && !work_.joinable() && !closing_) {
            returningFromAdmin_ = false;
            HideProgress();
            RunHostAction(HostAction::Status);
        }
        if (message == WM_CLOSE || (message == WM_COMMAND && LOWORD(wparam) == IDCANCEL)) {
            if (work_.joinable()) {
                closing_ = true;
                repairStop_.request_stop();
                Status(L"当前操作完成后关闭。");
            } else DestroyWindow(window_);
            return TRUE;
        }
        if (message == WM_DESTROY) {
            KillTimer(window_, ID_LAUNCH_LOG);
            launchLog_.Refresh();
            if (checking_) checking_->cancel.request_stop();
            DeleteObject(cover_);
            DeleteObject(smallFont_);
            PostQuitMessage(0);
            return TRUE;
        }
        if (message == WM_COMMAND) {
            if (LOWORD(wparam) == ID_ENDPOINT && HIWORD(wparam) == EN_CHANGE && !credentialScope_.empty()) ResetCredentials();
            else if (LOWORD(wparam) == ID_ENDPOINT && HIWORD(wparam) == EN_KILLFOCUS) BindCredentials();
            else if (LOWORD(wparam) == ID_CLIENTS && HIWORD(wparam) == CBN_SELCHANGE) ClientChanged();
            else if (HIWORD(wparam) == BN_CLICKED) Command(LOWORD(wparam));
            return TRUE;
        }
    } catch (...) {
        const auto messageText = ExceptionMessage();
        if (!work_.joinable()) launchLog_.Finish(messageText);
        Status(messageText);
        return TRUE;
    }
    return FALSE;
}

void Home::Status(const std::wstring& text) const { Put(window_, ID_STATUS, text); }

ProgressSink Home::BeginProgress(LaunchStage first, LaunchPath path) {
    progressVisible_ = true;
    launchPath_ = path;
    stage_.store(first);
    launchLog_.Stage(first);
    ShowWindow(GetDlgItem(window_, ID_LAUNCH_PROGRESS), SW_SHOWNA);
    PaintProgress(PBST_NORMAL);
    return [this](LaunchStage stage) {
        stage_.store(stage);
        launchLog_.Stage(stage);
        PostMessageW(window_, stageChanged, 0, 0);
    };
}

void Home::PaintProgress(int state, const std::wstring& detail) const {
    const auto info = DescribeStage(stage_.load(), launchPath_);
    const auto bar = GetDlgItem(window_, ID_LAUNCH_PROGRESS);
    SendMessageW(bar, PBM_SETRANGE32, 0, info.total);
    SendMessageW(bar, PBM_SETSTATE, state, 0);
    SendMessageW(bar, PBM_SETPOS, info.complete ? info.total : info.step - 1, 0);
    std::wstring label = std::to_wstring(info.step) + L" / " + std::to_wstring(info.total) + L"　" + info.label;
    if (!detail.empty()) label += L"　" + detail;
    SetWindowTextW(bar, label.c_str());
    Status(label);
}

void Home::HideProgress() {
    if (progressVisible_) {
        progressVisible_ = false;
        ShowWindow(GetDlgItem(window_, ID_LAUNCH_PROGRESS), SW_HIDE);
        Status(L"");
    }
}

void Home::Update() const {
    const bool host = hostPage_;
    const bool busy = work_.joinable();
    const auto show = [&](int id, bool visible) { ShowWindow(GetDlgItem(window_, id), visible ? SW_SHOWNA : SW_HIDE); };
    const auto enable = [&](int id, bool enabled) { EnableWindow(GetDlgItem(window_, id), enabled); };
    for (int id : {ID_HELP_LINK, ID_LAUNCH_LOG, ID_GAME_REPAIR, ID_ENDPOINT_LABEL, ID_ENDPOINT, ID_CLIENT_LABEL, ID_CLIENTS, ID_CONFIGURE, ID_USER_LABEL, ID_USERNAME,
                   ID_PASS_LABEL, ID_PASSWORD, ID_REGISTER, ID_REMEMBER, ID_SAVE_IMPORT}) show(id, !host);
    for (int id : {ID_HELP_LINK, ID_TAB_CONNECT, ID_TAB_HOST, ID_CLIENTS, ID_ENDPOINT, ID_USERNAME, ID_PASSWORD,
                   ID_REGISTER, ID_REMEMBER, ID_SAVE_IMPORT, ID_VERSION}) enable(id, !busy);
    const bool repair = repairState_ != RepairState::Idle;
    enable(ID_GAME_REPAIR, !busy || repair);
    Put(window_, ID_GAME_REPAIR, repair ? L"取消操作" : L"更新与修复");
    enable(ID_CONFIGURE, !busy && writable_);
    UpdateHost(busy);
    Put(window_, ID_CONFIGURE, Selected() ? L"设置…" : L"选择…");
    for (int id : {ID_TAB_CONNECT, ID_TAB_HOST}) InvalidateRect(GetDlgItem(window_, id), nullptr, FALSE);
}

void Home::Store(Settings updated) {
    if (!writable_) throw Error(L"原配置无法读取，已保留。");
    SaveSettings(directory_ / L"instances.json", updated);
    settings_ = std::move(updated);
}

void Home::Submit(const wchar_t* message, std::function<Result()> job) {
    work_ = std::jthread([this, job = std::move(job)] {
        try {
            winrt::init_apartment();
            try { result_ = job(); }
            catch (...) { result_ = {ExceptionMessage()}; }
            winrt::uninit_apartment();
        } catch (...) { result_ = {ExceptionMessage()}; }
        SetEvent(ready_.get());
    });
    if (!progressVisible_) Status(message);
    Update();
}

void Home::Command(int id) {
    // A modeless log leaves the worker completion and gateway timers running.
    if (id == ID_LAUNCH_LOG) { launchLog_.Show(window_); return; }
    if (id == ID_GAME_REPAIR && repairState_ != RepairState::Idle) {
        repairStop_.request_stop();
        return;
    }
    if (work_.joinable()) return;
    if (id == ID_HELP_LINK) { ShowConnectionHelp(window_, HelpTopic::Invite); return; }
    HideProgress();
    switch (id) {
    case ID_TAB_CONNECT: ChangePage(false); break;
    case ID_TAB_HOST: ChangePage(true); break;
    case ID_CONFIGURE: EditGame(); break;
    case ID_GAME_REPAIR: StartRepair(); break;
    case ID_HOST_SETTINGS: ConfigureHost(); break;
    case ID_ADMIN:
        OpenHostManager(window_, directory_ / L"local-server", host_);
        returningFromAdmin_ = true;
        Status(host_.hasAdminPassword ? L"管理账号为 root，初始密码可在「更多操作」中复制。" : L"管理台已在浏览器打开。");
        break;
    case ID_ADMIN_PASSWORD:
        CopyHostAdminPassword(window_, directory_ / L"local-server", host_);
        Status(L"已复制初始密码，管理账号为 root。");
        break;
    case ID_VERSION: VersionAction(); break;
    case ID_REGISTER: Register(); break;
    case ID_SAVE_IMPORT: Join(LoginPurpose::Import); break;
    case ID_STOP: RunHostAction(HostAction::Stop); break;
    case ID_INVITE: if (host_.running) CopyInvitation(); break;
    case ID_FIREWALL: {
        const auto kit = hostKit_;
        const auto host = host_;
        const auto window = window_;
        Submit(L"正在申请放行…", [kit, host, window] {
            AllowLan(window, kit, host);
            return Result{L"已在专用网络放行。"};
        });
        break;
    }
    case IDOK:
        if (!hostPage_ && Selected() && NeedsPlayerLink(*Selected())) LinkPlayer();
        else if (!hostPage_) {
            launchLog_.Begin();
            Join(LoginPurpose::Launch);
            if (!work_.joinable()) launchLog_.Finish({}, false, true);
            else launchLog_.Refresh();
        }
        else if (host_.running) {
            ChangePage(false);
            Put(window_, ID_ENDPOINT, host_.invite);
            BindCredentials();
            SetFocus(GetDlgItem(window_, ID_USERNAME));
        }
        else if (host_.active) RunHostAction(HostAction::Stop);
        else if (!hostKit_.empty()) RunHostAction(HostAction::Start);
        else ConfigureHost();
        break;
    }
}

void Home::Finish() {
    work_.join();
    repairState_ = RepairState::Idle;
    auto result = std::move(result_);
    launchLog_.Finish(result.message, result.login.has_value());
    if (closing_ || result.restart) { DestroyWindow(window_); return; }
    if (result.discovered) { ShowDiscovered(std::move(*result.discovered)); return; }
    if (result.client) SaveGame(std::move(*result.client));
    if (result.host) host_ = std::move(*result.host);
    Update();
    if (progressVisible_) {
        const auto info = DescribeStage(stage_.load(), launchPath_);
        PaintProgress(result.login ? PBST_PAUSED : info.complete ? PBST_NORMAL : PBST_ERROR, result.message);
    } else Status(result.message);
    if (result.repair) OfferRepair(std::move(result.repair));
    if (result.login) Login(std::move(*result.login));
    if (result.save) ShowSaveDialog(window_, result.save->realm, result.save->auth, result.save->kit);
}

int Home::Run(bool includeInstalled) {
    std::error_code error;
    const auto client = Selected();
    if (writable_ && (!client || !fs::is_regular_file(client->exe, error))) DiscoverGame(includeInstalled);
    CheckUpdate(false);
    for (;;) {
        HANDLE signals[]{ready_.get(), checking_ ? checking_->done.get() : nullptr};
        const auto wait = MsgWaitForMultipleObjectsEx(checking_ ? 2 : 1, signals, INFINITE, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
        if (wait == WAIT_FAILED) throw Error(L"无法等待启动器事件。");
        if (wait == WAIT_OBJECT_0) {
            try { Finish(); }
            catch (...) {
                Status(ExceptionMessage());
                if (!work_.joinable() && !closing_) Update();
            }
        }
        if (wait == WAIT_OBJECT_0 + 1 && signals[1]) FinishUpdateCheck();
        MSG message{};
        while (PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE)) {
            if (message.message == WM_QUIT) return 0;
            if (!launchLog_.Dispatch(message) && !IsDialogMessageW(window_, &message)) {
                TranslateMessage(&message);
                DispatchMessageW(&message);
            }
        }
    }
}
}
