#include "home.h"
#include "resource.h"
#include "version.h"

namespace of {
void Home::RefreshVersion() const {
    std::wstring label = L"v" OF_VERSION_WTEXT;
    if (available_) label += L"  ·  有更新";
    Put(window_, ID_VERSION, label);
    InvalidateRect(GetDlgItem(window_, ID_VERSION), nullptr, FALSE);
}

void Home::CheckUpdate(bool manual) {
    manualCheck_ = manualCheck_ || manual;
    if (manual) Status(L"正在检查启动器版本…");
    if (checking_) return;
    // The WinHTTP task owns its event. Closing the home window never waits on the network.
    auto check = std::make_shared<UpdateCheck>();
    try {
        if (!check->done) throw Error(L"无法创建更新检查事件。");
        std::thread([check] {
            try {
                winrt::init_apartment();
                try { check->latest = CheckLauncherUpdate(check->cancel.get_token()); }
                catch (...) { check->error = ExceptionMessage(); }
                winrt::uninit_apartment();
            } catch (...) { check->error = ExceptionMessage(); }
            SetEvent(check->done.get());
        }).detach();
        checking_ = std::move(check);
    } catch (...) {
        if (manualCheck_) Status(ExceptionMessage());
        manualCheck_ = false;
    }
}

void Home::FinishUpdateCheck() {
    auto check = std::move(checking_);
    if (check->error.empty()) available_ = std::move(check->latest);
    RefreshVersion();
    if (manualCheck_ && !work_.joinable() && !closing_) {
        Status(!check->error.empty() ? check->error : available_ ?
               L"发现 v" + available_->version + L"，点右下角更新。" : L"已是最新版本。");
    }
    manualCheck_ = false;
}

void Home::VersionAction() {
    if (!available_) { CheckUpdate(true); return; }
    auto update = *available_;
    const auto question = L"发现启动器 v" + update.version + L"，现在下载并重新打开启动器吗？";
    if (MessageBoxW(window_, question.c_str(), L"启动器更新", MB_YESNO | MB_ICONINFORMATION) != IDYES) return;
    Submit(L"正在下载并验证启动器更新…", [update] {
        InstallLauncherUpdate(update);
        Result result;
        result.restart = true;
        return result;
    });
}
}
