#include "launch_log.h"
#include "resource.h"
#include "theme.h"
#include "version.h"

#include <algorithm>
#include <cmath>
#include <commdlg.h>
#include <ctime>
#include <sstream>

namespace of {
namespace {
constexpr const wchar_t* resourceCodes[]{L"", L"checking", L"ready", L"missing", L"corrupt", L"error", L"repaired", L"fallback", L"installed"};
constexpr const wchar_t* resourceLabels[]{L"", L"检查中", L"清单检查通过", L"缺少文件", L"文件损坏", L"检查失败", L"本次已恢复",
                                            L"还原资源不完整，已切回原版清单", L"使用本机清单，未加载随包还原资源"};
static_assert(std::size(resourceCodes) == std::size(resourceLabels));
constexpr const wchar_t* counters[]{L"checked", L"missing", L"corrupt", L"repaired"};
constexpr const wchar_t* countLabels[]{L"已检查随包资源", L"缺失", L"损坏", L"已恢复"};
constexpr size_t maxSteps = 48;

unsigned Number(double value, unsigned limit) {
    if (!(value >= 0 && value <= limit && value == std::floor(value))) throw std::invalid_argument("log value");
    return static_cast<unsigned>(value);
}

bool Copy(HWND owner, const std::wstring& report) {
    const auto bytes = (report.size() + 1) * sizeof(wchar_t);
    const auto block = GlobalAlloc(GMEM_MOVEABLE, bytes);
    if (!block) return false;
    bool copied = false;
    if (const auto data = GlobalLock(block)) {
        memcpy(data, report.c_str(), bytes);
        GlobalUnlock(block);
        if (OpenClipboard(owner)) {
            copied = EmptyClipboard() && SetClipboardData(CF_UNICODETEXT, block);
            CloseClipboard();
        }
    }
    if (!copied) GlobalFree(block);
    return copied;
}

void Save(HWND owner, const std::wstring& report) {
    wchar_t name[1024] = L"OFLauncher-启动日志.txt";
    OPENFILENAMEW dialog{sizeof(dialog)};
    dialog.hwndOwner = owner;
    dialog.lpstrFilter = L"文本文件 (*.txt)\0*.txt\0";
    dialog.lpstrFile = name;
    dialog.nMaxFile = static_cast<DWORD>(std::size(name));
    dialog.lpstrDefExt = L"txt";
    dialog.Flags = OFN_PATHMUSTEXIST | OFN_OVERWRITEPROMPT | OFN_NOCHANGEDIR | OFN_DONTADDTORECENT;
    if (!GetSaveFileNameW(&dialog)) return;
    if (_wcsicmp(fs::path(name).extension().c_str(), L".txt")) {
        SetDlgItemTextW(owner, ID_LOG_NOTE, L"请选择 .txt 文本文件。");
        return;
    }
    WriteAtomically(name, "\xEF\xBB\xBF" + winrt::to_string(report));
    SetDlgItemTextW(owner, ID_LOG_NOTE, L"已保存这份脱敏日志。");
}
}

LaunchLog::LaunchLog(const fs::path& directory) {
    if (directory.empty()) return;
    file_ = directory / L"latest-launch.json";
    try {
        record_ = Decode(ReadObject(file_, 8192));
        report_ = Describe(record_);
    } catch (...) {} // Diagnostics must never block startup or expose the parse error.
}

void LaunchLog::Begin() {
    std::lock_guard lock(mutex_);
    bridge_ = nullptr;
    resourceFile_.clear();
    resourceWrite_ = {};
    record_ = {};
    record_.version = OF_VERSION_WTEXT;
    record_.at = std::time(nullptr);
    record_.result = Result::Starting;
    start_ = GetTickCount64();
    active_ = dirty_ = true;
}

void LaunchLog::Client(Bridge& bridge, LaunchPath path) {
    std::lock_guard lock(mutex_);
    bridge_ = &bridge;
    previous_ = bridge.lease;
    record_.client = static_cast<unsigned>(path) + 1;
    record_.result = Result::Starting;
    dirty_ = true;
}

void LaunchLog::Mod(Mode mode, ManagedFailure reason) {
    std::lock_guard lock(mutex_);
    if (!active_) return;
    record_.mode = mode;
    record_.modFailure = reason;
    dirty_ = true;
}

// Called on the launch worker, or after it was joined. Never sample a
// previous gateway's diagnostics while the next attempt is authenticating.
void LaunchLog::ObserveLease() {
    if (bridge_ && !bridge_->lease.empty() && bridge_->lease != previous_)
        resourceFile_ = bridge_->lease.parent_path() / L"resource-check.json";
}

void LaunchLog::Switched() {
    std::lock_guard lock(mutex_);
    if (!active_) return;
    record_.switched = true;
    dirty_ = true;
}

void LaunchLog::Stage(LaunchStage stage) {
    std::lock_guard lock(mutex_);
    if (!active_ || stage > LaunchStage::GameStarted) return;
    ObserveLease();
    auto& steps = record_.steps;
    if (!steps.empty() && steps.back().stage == stage) return;
    if (steps.size() == maxSteps) steps.erase(steps.begin());
    steps.push_back({static_cast<unsigned>((GetTickCount64() - start_) / 1000), stage});
    dirty_ = true;
}

LaunchLog::Issue LaunchLog::Classify(std::wstring_view message) {
    const auto has = [&](std::wstring_view word) { return message.find(word) != std::wstring_view::npos; };
    if (has(L"正在维护")) return Issue::Maintenance;
    if (has(L"账号服务暂不可用")) return Issue::Unavailable;
    if (has(L"请求太频繁")) return Issue::RateLimited;
    if (has(L"此账号无法进入")) return Issue::AccountBlocked;
    if (has(L"证书") || has(L"指纹")) return Issue::Certificate;
    if (has(L"12029") || has(L"线路均无法连接") || has(L"无法连接区服")) return Issue::Connection;
    if (has(L"端口")) return Issue::Port;
    if (has(L"地址") || has(L"邀请")) return Issue::Address;
    if (has(L"密码") || has(L"验证码")) return Issue::Credentials;
    if (has(L"已在运行") || has(L"仍在运行")) return Issue::Running;
    if (has(L"超时") || has(L"90 秒")) return Issue::Timeout;
    if (has(L"资源") || has(L"清单")) return Issue::Resources;
    if (has(L"Mod") || has(L"模组")) return Issue::Mod;
    if (has(L"票据") || has(L"游戏票")) return Issue::Ticket;
    return Issue::General;
}

void LaunchLog::Finish(std::wstring_view message, bool waiting, bool cancelled) {
    {
        std::lock_guard lock(mutex_);
        if (!active_) return;
        ObserveLease();
        const bool started = !record_.steps.empty() && record_.steps.back().stage == LaunchStage::GameStarted;
        record_.result = waiting ? Result::Prompt : cancelled ? Result::Cancelled :
                         started ? Result::Started : Result::Failed;
        if (record_.result == Result::Failed) record_.issue = Classify(message);
        active_ = waiting;
        dirty_ = true;
    }
    Refresh();
}

LaunchLog::Resources LaunchLog::ReadResources(const JsonObject& object) {
    Resources resources;
    const auto status = Text(object, L"status");
    for (unsigned i = 1; i < std::size(resourceCodes); ++i)
        if (status == resourceCodes[i]) resources.status = i;
    if (!resources.status) return {};
    for (unsigned i = 0; i < std::size(counters); ++i)
        resources.counts[i] = Number(object.GetNamedNumber(counters[i], 0), 1'000'000);
    return resources;
}

std::string LaunchLog::Encode(const Record& r) {
    JsonObject data;
    const auto put = [&](const wchar_t* key, double n) { data.SetNamedValue(key, JsonValue::CreateNumberValue(n)); };
    SetText(data, L"version", r.version);
    put(L"at", static_cast<double>(r.at));
    put(L"result", static_cast<unsigned>(r.result));
    put(L"issue", static_cast<unsigned>(r.issue));
    put(L"client", r.client);
    put(L"switched", r.switched ? 1 : 0);
    put(L"managed", r.mode == Mode::Managed || r.mode == Mode::Cached ? 1 : 0);
    put(L"modMode", static_cast<unsigned>(r.mode));
    put(L"modFailure", static_cast<unsigned>(r.modFailure));
    put(L"exit", r.exit);
    JsonArray steps;
    for (const auto& step : r.steps) {
        steps.Append(JsonValue::CreateNumberValue(step.elapsed));
        steps.Append(JsonValue::CreateNumberValue(static_cast<unsigned>(step.stage)));
    }
    data.SetNamedValue(L"steps", steps);
    SetText(data, L"status", resourceCodes[r.resources.status]);
    for (unsigned i = 0; i < std::size(counters); ++i) put(counters[i], r.resources.counts[i]);
    return winrt::to_string(data.Stringify());
}

LaunchLog::Record LaunchLog::Decode(const JsonObject& data) {
    Record r;
    r.version = Text(data, L"version") == OF_VERSION_WTEXT ? OF_VERSION_WTEXT : L"先前版本";
    r.at = Number(data.GetNamedNumber(L"at"), UINT_MAX);
    r.result = static_cast<Result>(Number(data.GetNamedNumber(L"result"), static_cast<unsigned>(Result::Interrupted)));
    if (r.result == Result::Starting || r.result == Result::Prompt) r.result = Result::Interrupted;
    r.issue = static_cast<Issue>(Number(data.GetNamedNumber(L"issue"), static_cast<unsigned>(Issue::Connection)));
    r.client = Number(data.GetNamedNumber(L"client"), 3);
    r.switched = Number(data.GetNamedNumber(L"switched", 0), 1) != 0;
    // Old journals only recorded a preference. They cannot prove what actually ran.
    const auto legacy = Number(data.GetNamedNumber(L"managed"), 1) ? Mode::Legacy : Mode::Unset;
    r.mode = static_cast<Mode>(Number(data.GetNamedNumber(L"modMode", static_cast<unsigned>(legacy)),
                                     static_cast<unsigned>(Mode::Legacy)));
    r.modFailure = static_cast<ManagedFailure>(Number(data.GetNamedNumber(L"modFailure", 0),
                                                     static_cast<unsigned>(ManagedFailure::Client)));
    r.exit = Number(data.GetNamedNumber(L"exit"), 2);
    r.resources = ReadResources(data);
    const auto steps = data.GetNamedArray(L"steps");
    if (steps.Size() > 2 * maxSteps || steps.Size() % 2) throw std::invalid_argument("log steps");
    for (unsigned i = 0; i < steps.Size(); i += 2) {
        const auto stage = Number(steps.GetNumberAt(i + 1), static_cast<unsigned>(LaunchStage::GameStarted));
        r.steps.push_back({Number(steps.GetNumberAt(i), 86400), static_cast<LaunchStage>(stage)});
    }
    return r;
}

std::wstring LaunchLog::Describe(const Record& r) {
    constexpr const wchar_t* outcomes[]{L"", L"正在启动", L"等待验证码或角色资料", L"已取消", L"启动失败",
                                        L"已交接给游戏", L"上次启动记录中断"};
    constexpr const wchar_t* clients[]{L"尚未启动客户端", L"直连分支", L"兼容网关", L"原版客户端"};
    constexpr const wchar_t* modes[]{L"", L" · 普通模式", L" · 受管 Mod", L" · 受管 Mod（已验证缓存）",
                                     L" · 受管 Mod 未启用", L" · 曾选择受管 Mod，实际模式未记录"};
    constexpr const wchar_t* tips[]{
        L"请按最后一个阶段查看「连接帮助」中的排查步骤。",
        L"请完整复制房主的区服邀请，保留地址、端口和验证信息。",
        L"请核对当前区服的账号、密码或验证码。",
        L"请向房主核对证书及邀请，确认后再连接。",
        L"请关闭重复运行的网关，或在高级设置中检查端口。",
        L"此客户端仍在运行。请先退出游戏再试。",
        L"等待超时。请确认区服可用，并检查游戏是否正常打开。",
        L"请在游戏设置中重新选择完整的客户端和玩家包。",
        L"请检查受管 Mod 设置，并核对区服提供的版本。",
        L"游戏票据未能签发。请从启动器重新登录。",
        L"区服正在维护，请稍后再试。",
        L"区服账号服务暂不可用，请联系房主。",
        L"请求过于频繁，请稍后重试。",
        L"当前账号无法进入区服，请联系房主。",
        L"区服连接未建立。请检查网络和完整邀请，或换用房主提供的同服线路。"
    };
    if (r.result == Result::Empty) return {};
    std::tm tm{};
    const std::time_t stamp = r.at;
    localtime_s(&tm, &stamp);
    wchar_t time[32]{};
    std::wcsftime(time, std::size(time), L"%Y-%m-%d %H:%M:%S", &tm);
    std::wostringstream out;
    out << L"OF Launcher " << r.version << L"    " << time << L"\r\n"
        << clients[r.client] << modes[static_cast<unsigned>(r.mode)] << L"    "
        << (r.mode == Mode::Choice && r.result == Result::Prompt ? L"等待选择启动方式" :
            outcomes[static_cast<unsigned>(r.result)]) << L"\r\n";
    if (r.switched) out << L"已自动切换至同服备用线路。\r\n";
    if (r.modFailure != ManagedFailure::None) {
        out << ManagedFailureText(r.modFailure) << L"\r\n";
        if (r.mode == Mode::Ordinary) out << L"已确认仅本次使用普通模式，受管设置保持不变。\r\n";
    }
    if (r.exit) out << (r.exit == 2 ? L"游戏进程异常退出" : L"游戏进程已退出") << L"\r\n";
    if (r.result == Result::Failed) out << tips[static_cast<unsigned>(r.issue)] << L"\r\n";
    const auto& checks = r.resources;
    if (checks.status) {
        out << L"\r\n网关资源检查    " << resourceLabels[checks.status] << L"\r\n";
        if (std::ranges::any_of(checks.counts, [](unsigned n) { return n > 0; })) {
            for (unsigned i = 0; i < std::size(counters); ++i)
                if (checks.counts[i]) out << countLabels[i] << L" " << checks.counts[i] << L"    ";
            out << L"\r\n";
        }
        if (checks.status == 7)
            out << L"部分还原角色本次可能不显示。请将完整便携包解压到新目录，再选择原游戏本体。\r\n";
        if (checks.status == 8)
            out << L"请核对游戏渠道和资源版本。自定义资源清单会按原样使用。\r\n";
        if (checks.status >= 3 && checks.status <= 5)
            out << L"请退出游戏，使用原平台修复资源，或重新解压完整玩家包。\r\n";
    }
    out << L"\r\n启动过程\r\n";
    if (r.steps.empty()) out << L"检查登录信息和客户端设置\r\n";
    for (const auto& step : r.steps) {
        auto info = DescribeStage(step.stage, r.client ? static_cast<LaunchPath>(r.client - 1) : LaunchPath::Native);
        out << L"+" << step.elapsed << L" 秒    " << info.label << L"\r\n";
    }
    return out.str();
}

void LaunchLog::Refresh() noexcept {
    try {
        fs::path resource;
        {
            std::lock_guard lock(mutex_);
            resource = resourceFile_;
        }
        Resources checks;
        WIN32_FILE_ATTRIBUTE_DATA file{};
        if (!resource.empty() && GetFileAttributesExW(resource.c_str(), GetFileExInfoStandard, &file) &&
            CompareFileTime(&file.ftLastWriteTime, &resourceWrite_) != 0) {
            try {
                checks = ReadResources(ReadObject(resource, 1024));
                resourceWrite_ = file.ftLastWriteTime;
            } catch (...) {}
        }
        Record snapshot;
        {
            std::lock_guard lock(mutex_);
            if (checks.status && resource == resourceFile_ && checks != record_.resources) {
                record_.resources = checks;
                dirty_ = true;
            }
            if (record_.result == Result::Started && !record_.exit && bridge_ && bridge_->game &&
                WaitForSingleObject(bridge_->game.get(), 0) == WAIT_OBJECT_0) {
                DWORD code = 0;
                record_.exit = GetExitCodeProcess(bridge_->game.get(), &code) && code ? 2 : 1;
                dirty_ = true;
            }
            if (record_.exit || record_.result == Result::Failed || record_.result == Result::Cancelled)
                resourceFile_.clear();
            if (!dirty_) return;
            snapshot = record_;
            dirty_ = false;
        }
        report_ = Describe(snapshot);
        if (window_) Display();
        if (!file_.empty()) WriteAtomically(file_, Encode(snapshot));
    } catch (...) {
        if (window_) SetDlgItemTextW(window_, ID_LOG_NOTE, L"日志仅在本次打开启动器期间可用。");
    }
}

void LaunchLog::Display() {
    SetDlgItemTextW(window_, ID_LOG_TEXT, report_.empty() ?
        L"还没有启动记录。\r\n\r\n点击首页「登录并启动」后，这里会自动显示本次进度。" : report_.c_str());
    for (const int id : {ID_LOG_COPY, ID_LOG_SAVE}) EnableWindow(GetDlgItem(window_, id), !report_.empty());
    SetDlgItemTextW(window_, ID_LOG_NOTE, L"仅保留最近一次。复制或保存的内容与上方一致。");
}

INT_PTR CALLBACK LaunchLog::DialogProc(HWND window, UINT message, WPARAM wp, LPARAM lp) {
    if (auto drawn = theme::ModalMessage(window, message, wp, lp)) return drawn;
    auto log = reinterpret_cast<LaunchLog*>(GetWindowLongPtrW(window, DWLP_USER));
    if (message == WM_INITDIALOG) {
        SetWindowLongPtrW(window, DWLP_USER, lp);
        log = reinterpret_cast<LaunchLog*>(lp);
        log->window_ = window;
        log->Display();
        return TRUE;
    }
    if (!log) return FALSE;
    if (message == WM_NCDESTROY) log->window_ = nullptr;
    if (message == WM_CLOSE || (message == WM_COMMAND && (LOWORD(wp) == IDOK || LOWORD(wp) == IDCANCEL))) {
        DestroyWindow(window);
        return TRUE;
    }
    if (message != WM_COMMAND) return FALSE;
    try {
        if (LOWORD(wp) == ID_LOG_COPY) {
            SetDlgItemTextW(window, ID_LOG_NOTE, Copy(window, log->report_) ?
                L"已复制脱敏日志，可粘贴给维护者。" : L"剪贴板正忙，请重试。");
            return TRUE;
        }
        if (LOWORD(wp) == ID_LOG_SAVE) {
            const auto snapshot = log->report_;
            Save(window, snapshot);
            return TRUE;
        }
    } catch (...) { SetDlgItemTextW(window, ID_LOG_NOTE, L"未能保存日志，请换一个位置或使用复制。"); }
    return FALSE;
}

void LaunchLog::Show(HWND home) {
    Refresh();
    if (!window_ && !CreateDialogParamW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(IDD_LAUNCH_LOG), home,
                                        DialogProc, reinterpret_cast<LPARAM>(this)))
        throw Error(L"无法打开启动日志。");
    if (IsWindowVisible(home)) {
        ShowWindow(window_, SW_SHOWNORMAL);
        SetForegroundWindow(window_);
    }
}
}
