#include "home.h"
#include "resource.h"
#include <commctrl.h>

namespace of {
namespace {
std::wstring MiB(uint64_t bytes) {
    return std::to_wstring((bytes+1048575)/1048576) + L" MiB";
}
}

void Home::ShowRepairProgress() const {
    if (repairState_==RepairState::Idle || closing_) return;
    if (repairStop_.stop_requested()) { Status(L"正在结束本次操作…"); return; }
    auto done=repairDone_.load(), total=repairTotal_.load();
    if (!total) return;
    Status(repairState_==RepairState::Scan ?
        L"正在检查文件  " + std::to_wstring(done) + L" / " + std::to_wstring(total) :
        L"准备游戏文件  " + MiB(done) + L" / " + MiB(total));
}

void Home::StartRepair() {
    if (!Selected()) { Status(L"请先选择游戏目录。"); return; }
    for (auto& [_, bridge] : games_) {
        if (bridge.game && WaitForSingleObject(bridge.game.get(),0)==WAIT_TIMEOUT)
            throw Error(L"请先退出游戏再检查文件。");
    }
    const auto client=*Selected();
    const auto realm=ParseRealm(Trim(Field(window_, ID_ENDPOINT)),client.ca);
    const TASKDIALOG_BUTTON choices[]{
        {101,L"获取增量更新\n检查版本、运行文件和资源大小，只下载差异。"},
        {102,L"完整修复\n逐个核验文件内容。适合资源检查卡住或文件损坏。"}
    };
    TASKDIALOGCONFIG ui{sizeof(ui)};
    ui.hwndParent=window_;
    ui.dwFlags=TDF_USE_COMMAND_LINKS | TDF_ALLOW_DIALOG_CANCELLATION | TDF_POSITION_RELATIVE_TO_WINDOW;
    ui.dwCommonButtons=TDCBF_CANCEL_BUTTON;
    ui.pszWindowTitle=L"更新与修复";
    ui.pszMainInstruction=L"检查 TapTap 版游戏文件";
    ui.pszContent=L"检查原版游戏和匹配的联机缓存。修改前会列出文件数量和下载量。保留 Mod、配置和存档。";
    ui.pButtons=choices;
    ui.cButtons=ARRAYSIZE(choices);
    int choice{};
    if (FAILED(TaskDialogIndirect(&ui,&choice,nullptr,nullptr))) throw Error(L"无法打开修复窗口。");
    if (choice!=101 && choice!=102) return;
    repairState_=RepairState::Scan;
    repairDone_=repairTotal_=0;
    repairStop_=std::stop_source{};
    Submit(L"正在检查区服游戏清单…",[this,client,realm,choice] {
        const auto roots=delivery::Roots(client,directory_);
        auto scan=delivery::Scan(delivery::Open(realm),roots,choice==102,repairStop_.get_token(),
            [this](uint64_t done,uint64_t total) { repairTotal_=total; repairDone_=done; });
        Result result;
        if (scan.changes.empty()) result.message=choice==102 ? L"文件校验通过，无需修复。" : L"游戏资源已是最新版本。";
        else {
            result.message=L"游戏文件检查完成。";
            result.repair=std::make_shared<delivery::Plan>(std::move(scan));
        }
        return result;
    });
}

void Home::OfferRepair(std::shared_ptr<delivery::Plan> plan) {
    const auto prompt=L"目标版本  " + plan->patch + L"\n需要更新 " + std::to_wstring(plan->changes.size()) +
        L" 个文件，预计下载不超过 " + MiB(plan->download) +
        L"。\n\n将替换匹配的原版文件和联机缓存。原文件备份在对应目录的 .ofsf-repair 下。\n继续更新？";
    if (MessageBoxW(window_,prompt.c_str(),L"确认游戏更新",MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2)!=IDYES) {
        Status(L"已取消，游戏文件未修改。"); return;
    }
    repairState_=RepairState::Apply;
    repairDone_=repairTotal_=0;
    Submit(L"正在准备游戏文件…",[this,plan] {
        delivery::Repair(*plan,repairStop_.get_token(),
            [this](uint64_t done,uint64_t total) { repairTotal_=total; repairDone_=done; });
        return Result{L"游戏更新完成，已核验并修复 "+std::to_wstring(plan->changes.size())+L" 个文件。"};
    });
}
}
