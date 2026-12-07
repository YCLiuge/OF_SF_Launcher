#include "theme.h"
#include "save.h"
#include "forms.h"
#include "save_ids.h"

#include <memory>
#include <thread>

namespace of {
namespace {
constexpr DWORD bodyLimit = 2 * 1024 * 1024;
constexpr UINT saveReady = WM_APP + 83;

fs::path ProjectionKit(const fs::path& directory) {
    if (directory.empty()) return {};
    for (const auto& candidate : {directory, directory / L"OverField-Server", directory / L"OF_SF" / L"OverField-Server"}) {
        std::error_code error;
        if (fs::is_regular_file(candidate / L"runtime-win64" / L"python.exe", error) &&
            fs::is_regular_file(candidate / L"app" / L"save_import_data.py", error)) return candidate;
    }
    return {};
}

JsonObject ProjectSave(const fs::path& kit, const fs::path& source) {
    // The projection leaves no temporary save on disk. The account ticket stays in this process.
    const auto name = L"Local\\OFLauncher-Save-" + NewId();
    const DWORD capacity = bodyLimit + sizeof(DWORD);
    winrt::handle mapping(CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0, capacity, name.c_str()));
    if (!mapping) throw Error(L"无法分配备份读取缓冲区。");
    std::unique_ptr<void, decltype(&UnmapViewOfFile)> memory(
        MapViewOfFile(mapping.get(), FILE_MAP_READ, 0, 0, capacity), UnmapViewOfFile);
    if (!memory) throw Error(L"无法映射备份读取缓冲区。");
    const auto environment = PlayerEnvironment();
    auto process = StartProcess(kit / L"runtime-win64" / L"python.exe", kit,
        {L"-I", L"-B", L"-c", EmbeddedText(IDR_PROJECT_SAVE), kit.native(), source.native(),
         name, std::to_wstring(capacity)}, &environment, CREATE_NO_WINDOW);
    const auto wait = WaitForSingleObject(process.handle.get(), 60000);
    if (wait != WAIT_OBJECT_0) {
        TerminateProcess(process.handle.get(), 1);
        throw Error(L"读取备份超时。");
    }
    DWORD code = 1;
    const auto bytes = static_cast<const char*>(memory.get());
    DWORD size = 0;
    memcpy(&size, bytes, sizeof(size));
    if (!GetExitCodeProcess(process.handle.get(), &code) || code || !size || size > bodyLimit) {
        throw Error(L"个人备份读取失败，请检查备份文件和客户端兼容工具。");
    }
    auto result = JsonObject::Parse(winrt::to_hstring(std::string_view(bytes + sizeof(size), size)));
    if (result.HasKey(L"error")) throw Error(Text(result, L"error"));
    return result;
}

std::wstring ImportError(const std::wstring& code) {
    if (code == L"import_login_required") return L"导入会话已过期，请关闭窗口并重新登录。";
    if (code == L"import_player_online") return L"请先退出游戏，再操作这个角色的存档。";
    if (code == L"import_preview_expired" || code == L"invalid_preview_id") return L"预览已过期，请再次预览这个备份。";
    if (code == L"no_import_to_undo" || code == L"import_no_undo" || code == L"nothing_to_undo") return L"此账号没有可撤销的导入。";
    if (code == L"import_progress_changed") return L"角色已进场或进度已变更，区服已关闭撤销。";
    if (code == L"import_character_has_progress") return L"此角色已有进度，无法完整继承此备份。";
    if (code == L"import_uid_unavailable" || code == L"import_nickname_unavailable") return L"备份中的身份已被占用，请重新预览并选择本服身份。";
    if (code == L"invalid_nickname") return L"请换一个符合区服规则的昵称。";
    if (code == L"invalid_import_data") return L"区服无法识别这份进度，请检查备份的格式与版本。";
    return L"区服未完成存档操作（" + code.substr(0, 80) + L"）。";
}

JsonObject SendSave(const Realm& realm, const std::wstring& ticket, int action, const JsonObject& body) {
    SetText(body, L"import_ticket", ticket);
    if (action == IDS_PREVIEW && winrt::to_string(body.Stringify()).size() > bodyLimit) {
        throw Error(L"可迁移进度超过区服的 2 MiB 上限。");
    }
    const auto path = action == IDS_PREVIEW ? L"/local/v1/accounts/import-preview" :
                      action == IDS_APPLY ? L"/local/v1/accounts/import-apply" : L"/local/v1/accounts/import-undo";
    auto reply = SaveRequest(realm, path, body);
    if (!reply.GetNamedBoolean(L"ok", false)) {
        auto code = Text(reply, L"error");
        throw Error(ImportError(code.empty() ? Text(reply, L"code") : code));
    }
    return reply;
}

struct ImportSession {
    const Realm& realm;
    const AuthReply& auth;
    fs::path kit;
    std::wstring preview, response, error;
    bool identity = false;
    std::jthread job;
};

LRESULT Mode(HWND window, int control) {
    const auto index = SendDlgItemMessageW(window, control, CB_GETCURSEL, 0, 0);
    return SendDlgItemMessageW(window, control, CB_GETITEMDATA, index, 0);
}

void AddChoice(HWND window, int id, const std::wstring& title, LPARAM mode) {
    const auto index = SendDlgItemMessageW(window, id, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(title.c_str()));
    SendDlgItemMessageW(window, id, CB_SETITEMDATA, index, mode);
}

void Controls(HWND window, const ImportSession& state) {
    const bool idle = !state.job.joinable();
    for (int id : {IDS_SOURCE, IDS_FILE, IDS_FOLDER, IDS_PREVIEW, IDS_UNDO, IDS_NAME, IDS_UID, IDCANCEL}) {
        EnableWindow(GetDlgItem(window, id), idle);
    }
    const bool custom = state.identity && Mode(window, IDS_NAME) == 2;
    for (int id : {IDS_UID, IDS_NAME, IDS_UID_LABEL, IDS_NAME_LABEL}) {
        ShowWindow(GetDlgItem(window, id), state.identity ? SW_SHOWNA : SW_HIDE);
    }
    ShowWindow(GetDlgItem(window, IDS_CUSTOM), custom ? SW_SHOWNA : SW_HIDE);
    EnableWindow(GetDlgItem(window, IDS_CUSTOM), idle);
    EnableWindow(GetDlgItem(window, IDS_APPLY), idle && !state.preview.empty() &&
                 (!custom || !Trim(Field(window, IDS_CUSTOM)).empty()));
}

std::wstring Uid(const JsonObject& identity) {
    const auto value = identity.TryLookup(L"uid");
    return value && value.ValueType() == JsonValueType::Number ? std::wstring(value.Stringify()) : L"";
}

void IdentityOptions(HWND window, const JsonObject& identity) {
    for (int id : {IDS_UID, IDS_NAME}) SendDlgItemMessageW(window, id, CB_RESETCONTENT, 0, 0);
    if (Text(identity, L"uid_status") == L"available") AddChoice(window, IDS_UID, L"使用原 UID　" + Uid(identity), 0);
    AddChoice(window, IDS_UID, L"使用本服分配的 UID", 1);
    if (Text(identity, L"nickname_status") == L"available") {
        AddChoice(window, IDS_NAME, L"使用原角色名　" + Text(identity, L"nickname"), 0);
    }
    AddChoice(window, IDS_NAME, L"保留本服昵称", 1);
    AddChoice(window, IDS_NAME, L"使用新昵称", 2);
    for (int id : {IDS_UID, IDS_NAME}) SendDlgItemMessageW(window, id, CB_SETCURSEL, 0, 0);
    Put(window, IDS_CUSTOM, L"");
}

void DisplayReply(HWND window, ImportSession& state, int action, const JsonObject& reply) {
    const bool eligible = reply.GetNamedBoolean(L"eligible", false);
    const bool repair = reply.GetNamedBoolean(L"history_repair", false);
    auto identity = reply.GetNamedObject(L"identity", nullptr);
    state.preview = action == IDS_PREVIEW && eligible ? Text(reply, L"preview_id") : L"";
    state.identity = !state.preview.empty() && identity;
    if (state.identity) IdentityOptions(window, identity);
    std::wstring summary = action == IDS_PREVIEW ? (!eligible ? L"此角色暂时不能导入。" :
        repair ? L"可补录成就和探索记录。" : L"可导入。请核对以下预览，再确认写入账号。") :
        action == IDS_UNDO ? L"已恢复上次导入前的存档。" :
        repair ? L"成就和探索记录已补录。" : L"存档已导入。首次进场前可撤销。";
    if (identity) {
        summary += L"\r\n角色 UID　" + Uid(identity) + L"　　昵称　" + Text(identity, L"nickname");
        if (Text(identity, L"uid_status") == L"taken" || Text(identity, L"nickname_status") == L"taken") {
            summary += L"\r\n备份中的身份已被占用，请核对下方的本服身份选项。";
        }
    }
    if (auto warnings = reply.GetNamedArray(L"warnings", nullptr)) {
        for (const auto& item : warnings) summary += L"\r\n" + std::wstring(item.GetString());
    }
    if (auto counts = reply.GetNamedObject(L"counts", nullptr)) {
        for (const auto& item : counts) summary += L"\r\n" + std::wstring(item.Key()) + L"　" + std::wstring(item.Value().Stringify());
    }
    Put(window, IDS_DETAILS, summary);
}

void Begin(HWND window, ImportSession& state, int action) {
    const auto source = fs::path(Trim(Field(window, IDS_SOURCE)));
    JsonObject form;
    if (action == IDS_PREVIEW) {
        if (source.empty()) throw Error(L"请先选择个人备份。");
        if (state.kit.empty()) {
            const auto directory = Pick(window, L"选择含个人存档读取组件的客户端兼容工具包");
            if (directory.empty()) return;
            state.kit = ProjectionKit(directory);
            if (state.kit.empty()) throw Error(L"请选择兼容包中含 app\\save_import_data.py 和 runtime-win64 的 OverField-Server 目录。");
        }
    } else if (action == IDS_APPLY) {
        if (state.preview.empty()) return;
        SetText(form, L"preview_id", state.preview);
        if (state.identity) {
            JsonObject selection;
            const auto mode = Mode(window, IDS_NAME);
            SetText(selection, L"uid_mode", Mode(window, IDS_UID) == 0 ? L"original" : L"new");
            SetText(selection, L"nickname_mode", mode == 2 ? L"custom" : mode == 1 ? L"local" : L"original");
            if (mode == 2) SetText(selection, L"nickname", Trim(Field(window, IDS_CUSTOM)));
            form.SetNamedValue(L"identity", selection);
        }
    } else if (MessageBoxW(window, L"将这个账号恢复到上次导入前的状态？", L"撤销存档导入",
                           MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2) != IDYES) return;
    state.preview.clear();
    state.identity = false;
    state.response.clear();
    state.error.clear();
    state.job = std::jthread([&, window, action, source, form] {
        try {
            winrt::init_apartment();
            try {
                const auto body = action == IDS_PREVIEW ? ProjectSave(state.kit, source) : form;
                state.response = SendSave(state.realm, state.auth.importTicket, action, body).Stringify();
            } catch (...) { state.error = ExceptionMessage(); }
            winrt::uninit_apartment();
        } catch (...) { state.error = ExceptionMessage(); }
        PostMessageW(window, saveReady, action, 0);
    });
    Put(window, IDS_DETAILS, action == IDS_PREVIEW ? L"正在读取并预览备份…" :
                             action == IDS_APPLY ? L"正在写入目标账号…" : L"正在撤销导入…");
    Controls(window, state);
}

INT_PTR CALLBACK SaveDialog(HWND window, UINT message, WPARAM wp, LPARAM lp) {
    if (auto drawn = theme::ModalMessage(window, message, wp, lp)) return drawn;
    auto state = reinterpret_cast<ImportSession*>(GetWindowLongPtrW(window, DWLP_USER));
    try {
        if (message == WM_INITDIALOG) {
            state = reinterpret_cast<ImportSession*>(lp);
            SetWindowLongPtrW(window, DWLP_USER, lp);
            Put(window, IDS_TARGET, L"目标区服　" + state->realm.origin + L"　　角色　" + state->auth.nickname);
            SendDlgItemMessageW(window, IDS_CUSTOM, EM_SETLIMITTEXT, 32, 0);
            Controls(window, *state);
            return TRUE;
        }
        if (!state) return FALSE;
        if (message == saveReady) {
            state->job.join();
            if (state->error.empty()) DisplayReply(window, *state, static_cast<int>(wp), JsonObject::Parse(state->response));
            else Put(window, IDS_DETAILS, state->error);
            Controls(window, *state);
            return TRUE;
        }
        if (message == WM_CLOSE || (message == WM_COMMAND && LOWORD(wp) == IDCANCEL)) {
            if (!state->job.joinable()) EndDialog(window, IDCANCEL);
            return TRUE;
        }
        if (message != WM_COMMAND || state->job.joinable()) return FALSE;
        const auto id = LOWORD(wp);
        if (id == IDS_FILE || id == IDS_FOLDER) {
            const auto source = id == IDS_FILE ? Pick(window, L"个人备份 ZIP 或 snapshot.json", L"*.zip;*.json") :
                                                 Pick(window, L"选择个人备份结果目录");
            if (!source.empty()) Put(window, IDS_SOURCE, source.native());
        } else if (id == IDS_PREVIEW || id == IDS_APPLY || id == IDS_UNDO) Begin(window, *state, id);
        else if (id == IDS_SOURCE && HIWORD(wp) == EN_CHANGE) {
            state->preview.clear();
            state->identity = false;
            Put(window, IDS_DETAILS, L"");
            Controls(window, *state);
        } else if ((id == IDS_NAME && HIWORD(wp) == CBN_SELCHANGE) || (id == IDS_CUSTOM && HIWORD(wp) == EN_CHANGE)) {
            Controls(window, *state);
        } else return FALSE;
        return TRUE;
    } catch (...) {
        Put(window, IDS_DETAILS, ExceptionMessage());
        if (state) Controls(window, *state);
        return TRUE;
    }
}
}

void ShowSaveDialog(HWND owner, const Realm& realm, const AuthReply& auth, const fs::path& clientKit) {
    if (auth.importTicket.empty()) throw Error(L"这个区服没有签发个人存档导入票，请重新登录或联系服主。");
    static fs::path lastKit;
    auto kit = ProjectionKit(clientKit);
    if (kit.empty()) kit = ProjectionKit(lastKit);
    if (kit.empty()) kit = ProjectionKit(ExecutableFolder());
    ImportSession session{realm, auth, std::move(kit)};
    if (DialogBoxParamW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(IDD_SAVE), owner,
                        SaveDialog, reinterpret_cast<LPARAM>(&session)) == -1) throw Error(L"无法打开存档导入窗口。");
    lastKit = std::move(session.kit);
}

JsonObject VerifySaveImport(const Realm& realm, const Credentials& fixture, const fs::path& clientKit, const fs::path& source) {
    const auto login = Authenticate(realm, fixture, false);
    if (login.importTicket.empty()) throw Error(L"测试账号未取得存档操作票。" + login.code);
    auto backup = ProjectSave(ProjectionKit(clientKit), source);
    const auto preview = SendSave(realm, login.importTicket, IDS_PREVIEW, backup);
    if (!preview.GetNamedBoolean(L"eligible", false)) throw Error(L"测试账号不满足导入条件。");
    JsonObject apply;
    SetText(apply, L"preview_id", Text(preview, L"preview_id"));
    auto other = fixture;
    other.username += L"_other";
    const auto foreign = Authenticate(realm, other, false);
    if (foreign.importTicket.empty()) throw Error(L"对照账号未取得导入票。");
    SetText(apply, L"import_ticket", foreign.importTicket);
    const auto refusal = SaveRequest(realm, L"/local/v1/accounts/import-apply", apply);
    if (Text(refusal, L"error") != L"import_preview_expired") throw Error(L"跨账号预览未被按预期拒绝。");
    const auto applied = SendSave(realm, login.importTicket, IDS_APPLY, apply);
    auto undone = SendSave(realm, login.importTicket, IDS_UNDO, JsonObject());
    JsonObject result;
    result.SetNamedValue(L"applied", applied.GetNamedObject(L"identity"));
    result.SetNamedValue(L"restored", undone.GetNamedObject(L"identity"));
    result.SetNamedValue(L"counts", applied.GetNamedObject(L"counts"));
    return result;
}
}
