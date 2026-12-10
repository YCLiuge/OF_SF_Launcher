#include "theme.h"
#include "forms.h"
#include "host.h"
#include "resource.h"
#include "stock_client.h"

#include <commctrl.h>
#include <shobjidl.h>
#include "pictures.h"
#include <algorithm>
#include <memory>

namespace of {
std::wstring Field(HWND window, int id) {
    const auto control = GetDlgItem(window, id);
    const int count = GetWindowTextLengthW(control);
    std::wstring text(static_cast<size_t>(count) + 1, L'\0');
    text.resize(GetWindowTextW(control, text.data(), count + 1));
    return text;
}

void Put(HWND window, int id, const std::wstring& text) {
    SetDlgItemTextW(window, id, text.c_str());
}

unsigned ReadPort(HWND window, int id) {
    BOOL valid = FALSE;
    const auto port = GetDlgItemInt(window, id, &valid, FALSE);
    if (!valid || !port || port > 65535) throw Error(L"端口必须是 1 到 65535 的整数。");
    return port;
}

namespace {
winrt::com_ptr<IFileOpenDialog> ChoosePaths(HWND owner, const wchar_t* title, const wchar_t* pattern, bool multiple) {
    auto dialog = winrt::create_instance<IFileOpenDialog>(CLSID_FileOpenDialog);
    DWORD options = 0;
    winrt::check_hresult(dialog->GetOptions(&options));
    winrt::check_hresult(dialog->SetOptions(options | FOS_FORCEFILESYSTEM | FOS_NOCHANGEDIR |
                                          (pattern ? FOS_FILEMUSTEXIST : FOS_PICKFOLDERS) |
                                          (multiple ? FOS_ALLOWMULTISELECT : 0)));
    winrt::check_hresult(dialog->SetTitle(title));
    if (pattern) {
        const COMDLG_FILTERSPEC type{title, pattern};
        winrt::check_hresult(dialog->SetFileTypes(1, &type));
    }
    const auto shown = dialog->Show(owner);
    if (shown == HRESULT_FROM_WIN32(ERROR_CANCELLED)) return {};
    winrt::check_hresult(shown);
    return dialog;
}

fs::path ItemPath(IShellItem* item) {
    wchar_t* path = nullptr;
    winrt::check_hresult(item->GetDisplayName(SIGDN_FILESYSPATH, &path));
    std::unique_ptr<wchar_t, decltype(&CoTaskMemFree)> released(path, CoTaskMemFree);
    return fs::path(path);
}

std::vector<fs::path> PickModPaths(HWND owner) {
    const auto dialog = ChoosePaths(owner, L"选择 Mod DLL 或作者版 ZIP", L"*.dll;*.zip", true);
    if (!dialog) return {};
    winrt::com_ptr<IShellItemArray> items;
    winrt::check_hresult(dialog->GetResults(items.put()));
    DWORD count = 0;
    winrt::check_hresult(items->GetCount(&count));
    std::vector<fs::path> paths;
    for (DWORD index = 0; index < count; ++index) {
        winrt::com_ptr<IShellItem> item;
        winrt::check_hresult(items->GetItemAt(index, item.put()));
        paths.push_back(ItemPath(item.get()));
    }
    return paths;
}
}

fs::path Pick(HWND owner, const wchar_t* title, const wchar_t* pattern) {
    const auto dialog = ChoosePaths(owner, title, pattern, false);
    if (!dialog) return {};
    winrt::com_ptr<IShellItem> item;
    winrt::check_hresult(dialog->GetResult(item.put()));
    return ItemPath(item.get());
}

namespace {
void Warn(HWND window) {
    MessageBoxW(window, ExceptionMessage().c_str(), L"OF Launcher", MB_OK | MB_ICONWARNING);
}

void Place(HWND window, int control, int y) {
    const auto child = GetDlgItem(window, control);
    RECT position{}, top{0, y, 0, y};
    GetWindowRect(child, &position);
    MapWindowPoints(nullptr, window, reinterpret_cast<POINT*>(&position), 2);
    MapDialogRect(window, &top);
    SetWindowPos(child, nullptr, position.left, top.top, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
}

void FitHeight(HWND window, int height) {
    RECT frame{}, client{}, wanted{0, 0, 0, height};
    GetWindowRect(window, &frame);
    GetClientRect(window, &client);
    MapDialogRect(window, &wanted);
    const int pixels = frame.bottom - frame.top - client.bottom + wanted.bottom;
    MONITORINFO monitor{sizeof(monitor)};
    GetMonitorInfoW(MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST), &monitor);
    const int y = std::max(monitor.rcWork.top, std::min(frame.top, monitor.rcWork.bottom - pixels));
    SetWindowPos(window, nullptr, frame.left, y, frame.right - frame.left, pixels, SWP_NOZORDER | SWP_NOACTIVATE);
}

struct ClientForm {
    Instance& client;
    bool expanded = false;
    bool changed = false;
    std::optional<ModChange>* mod = nullptr;
    ModStatus modStatus;
    ModFiles files;
    bool canHideGuides = false;
};

void ClientLayout(HWND window, const ClientForm& form) {
    const bool expanded = form.expanded;
    const bool bridge = SendDlgItemMessageW(window, ID_CLIENT_CHANNEL, CB_GETCURSEL, 0, 0) > 0;
    const auto show = [&](int id, bool visible) { ShowWindow(GetDlgItem(window, id), visible ? SW_SHOWNA : SW_HIDE); };
    show(ID_OVERFIELD_MOD, form.mod != nullptr);
    show(ID_PRIVATE_SERVER_MOD, form.mod != nullptr);
    show(ID_MOD_NOTE, form.mod != nullptr);
    show(ID_MOD_FILES, form.mod && form.modStatus.core != ModState::NeedsLoader);
    show(ID_SYNC_MOD_CONTENT, form.mod != nullptr);
    show(ID_ENABLE_MANAGED_MOD, form.mod && IsStockClient(form.client));
    const int modOffset = form.mod ? 68 : 0;
    show(ID_HIDE_GUIDES, form.canHideGuides);
    Place(window, ID_HIDE_GUIDES, 68 + modOffset);
    const int offset = modOffset + (form.canHideGuides ? 24 : 0);
    for (int id : {ID_CHANNEL_LABEL, ID_CLIENT_CHANNEL, ID_CERT_CAPTION, ID_CLIENT_CERT, ID_PICK_CERT,
                   ID_RUNTIME_CAPTION, ID_CLIENT_RUNTIME, ID_PICK_RUNTIME}) show(id, expanded);
    for (int id : {ID_KIT_CAPTION, ID_CLIENT_KIT, ID_PICK_KIT, ID_PORTS_CAPTION, ID_CLIENT_GAME, ID_CLIENT_DISPATCH})
        show(id, expanded && bridge);
    Place(window, ID_CHANNEL_LABEL, 82 + offset);
    Place(window, ID_CLIENT_CHANNEL, 78 + offset);
    for (int id : {ID_CLIENT_KIT, ID_PICK_KIT}) Place(window, id, 104 + offset);
    Place(window, ID_KIT_CAPTION, 108 + offset);
    for (int id : {ID_CLIENT_GAME, ID_CLIENT_DISPATCH}) Place(window, id, 130 + offset);
    Place(window, ID_PORTS_CAPTION, 134 + offset);
    const int certY = (bridge ? 156 : 104) + offset;
    for (int id : {ID_CLIENT_CERT, ID_PICK_CERT}) Place(window, id, certY);
    for (int id : {ID_CLIENT_RUNTIME, ID_PICK_RUNTIME}) Place(window, id, certY + 26);
    Place(window, ID_CERT_CAPTION, certY + 4);
    Place(window, ID_RUNTIME_CAPTION, certY + 30);
    const int actionsY = expanded ? certY + 57 : 76 + offset;
    for (int id : {ID_CLIENT_MORE, ID_HELP_LINK, IDOK, IDCANCEL}) Place(window, id, actionsY);
    Put(window, ID_CLIENT_MORE, expanded ? L"收起高级设置" : L"高级设置");
    FitHeight(window, actionsY + 31);
}

bool ModInstalled(ModState state) { return state == ModState::Enabled || state == ModState::Disabled; }

void RefreshModControls(HWND window, const ClientForm& form) {
    const auto core = form.modStatus.core, redirect = form.modStatus.privateServer;
    const bool canEditCore = core != ModState::NeedsLoader && core != ModState::Conflict;
    const bool canEditPrivate = ModInstalled(redirect) ||
                                (redirect == ModState::Available && (form.modStatus.bundledPrivateServer || !form.files.privateServer.empty()));
    EnableWindow(GetDlgItem(window, ID_OVERFIELD_MOD), canEditCore);
    EnableWindow(GetDlgItem(window, ID_PRIVATE_SERVER_MOD), canEditPrivate);
    EnableWindow(GetDlgItem(window, ID_MOD_FILES), canEditCore || redirect == ModState::Available || ModInstalled(redirect));
    Put(window, ID_MOD_FILES, ModInstalled(core) || ModInstalled(redirect) ? L"替换文件…" : L"导入文件…");

    const bool incomingCore = form.files.UpdatesCore(), incomingPrivate = !form.files.privateServer.empty();
    if (incomingCore || incomingPrivate) {
        const auto& base = form.files.archive.empty() ? form.files.core : form.files.archive;
        auto note = incomingCore ? base.filename().wstring() : std::wstring{};
        if (incomingPrivate) {
            if (incomingCore) note += L"  ·  ";
            note += form.files.privateServer.filename().wstring();
        }
        Put(window, ID_MOD_NOTE, note);
    } else if (core == ModState::NeedsLoader) Put(window, ID_MOD_NOTE, L"需要已配置 MelonLoader 的客户端");
    else if (core == ModState::Conflict || redirect == ModState::Conflict) Put(window, ID_MOD_NOTE, L"Mods 目录存在无法接管的同名文件");
    else if (form.modStatus.bundledCore || form.modStatus.bundledPrivateServer) Put(window, ID_MOD_NOTE, L"可直接勾选便携包内的 Mod");
    else if (IsStockClient(form.client)) Put(window, ID_MOD_NOTE, L"首次安装会准备联机客户端");
    else if (!ModInstalled(core) && !ModInstalled(redirect)) Put(window, ID_MOD_NOTE, L"可选择本地 DLL 或勾选安装作者版");
    else Put(window, ID_MOD_NOTE, L"");
}

INT_PTR CALLBACK ClientDialog(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
    if (auto drawn = theme::ModalMessage(window, message, wparam, lparam)) return drawn;
    auto form = reinterpret_cast<ClientForm*>(GetWindowLongPtrW(window, DWLP_USER));
    try {
        if (message == WM_INITDIALOG) {
            form = reinterpret_cast<ClientForm*>(lparam);
            const auto* client = &form->client;
            Put(window, ID_CLIENT_ENTRY, client->exe.native());
            Put(window, ID_CLIENT_NAME, client->name);
            SendDlgItemMessageW(window, ID_CLIENT_NAME, EM_LIMITTEXT, 256, 0);
            Put(window, ID_CLIENT_KIT, client->kit.native());
            Put(window, ID_CLIENT_CERT, client->ca.native());
            SendDlgItemMessageW(window, ID_CLIENT_CERT, EM_SETCUEBANNER, FALSE,
                                reinterpret_cast<LPARAM>(L"房主提供的 CA 证书"));
            Put(window, ID_CLIENT_RUNTIME, client->runtime.native());
            SetDlgItemInt(window, ID_CLIENT_DISPATCH, client->dispatchPort ? client->dispatchPort : 18881, FALSE);
            SetDlgItemInt(window, ID_CLIENT_GAME, client->gamePort ? client->gamePort : 11033, FALSE);
            for (const auto* label : {L"原生联机分支", L"TapTap 版", L"哔哩哔哩版"}) {
                SendDlgItemMessageW(window, ID_CLIENT_CHANNEL, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(label));
            }
            SendDlgItemMessageW(window, ID_CLIENT_CHANNEL, CB_SETCURSEL,
                                client->channel == L"bilibili" ? 2 : !client->kit.empty() || client->channel == L"taptap" ? 1 : 0, 0);
            CheckDlgButton(window, ID_HIDE_GUIDES, client->hideGuides ? BST_CHECKED : BST_UNCHECKED);
            CheckDlgButton(window, ID_ENABLE_MANAGED_MOD, client->managedMod ? BST_CHECKED : BST_UNCHECKED);
            if (form->mod) {
                CheckDlgButton(window, ID_OVERFIELD_MOD, form->modStatus.core == ModState::Enabled ? BST_CHECKED : BST_UNCHECKED);
                CheckDlgButton(window, ID_PRIVATE_SERVER_MOD, form->modStatus.privateServer == ModState::Enabled ? BST_CHECKED : BST_UNCHECKED);
                RefreshModControls(window, *form);
            }
            ClientLayout(window, *form);
            SetWindowLongPtrW(window, DWLP_USER, lparam);
            if (form->expanded && client->gamePort && client->dispatchPort == client->gamePort) {
                SetWindowTextW(window, L"请选择两个不同的本机端口");
                SetFocus(GetDlgItem(window, ID_CLIENT_GAME));
                SendDlgItemMessageW(window, ID_CLIENT_GAME, EM_SETSEL, 0, -1);
                return FALSE;
            }
            return TRUE;
        }
        if (form && (message == WM_HELP || (message == WM_COMMAND && LOWORD(wparam) == ID_HELP_LINK))) {
            ShowConnectionHelp(window, form->expanded ? HelpTopic::Advanced : HelpTopic::Game);
            return TRUE;
        }
        if (message != WM_COMMAND || !form) return FALSE;
        if (HIWORD(wparam) == EN_CHANGE && LOWORD(wparam) != ID_CLIENT_NAME) form->changed = true;
        switch (LOWORD(wparam)) {
        case IDCANCEL: EndDialog(window, IDCANCEL); return TRUE;
        case ID_CLIENT_MORE:
            form->expanded = !form->expanded;
            ClientLayout(window, *form);
            return TRUE;
        case ID_SYNC_MOD_CONTENT:
            if (form->mod) {
                *form->mod = ModChange{{}, {}, {}, true};
                EndDialog(window, IDOK);
            }
            return TRUE;
        case ID_MOD_FILES: {
            const auto paths = PickModPaths(window);
            if (!paths.empty()) {
                auto files = SelectModFiles(paths);
                if ((files.UpdatesCore() && form->modStatus.core == ModState::Conflict) ||
                    (!files.privateServer.empty() && form->modStatus.privateServer == ModState::Conflict))
                    throw Error(L"所选 Mod 的目标位置已有无法接管的同名文件。");
                if (files.UpdatesCore()) {
                    if (form->modStatus.core == ModState::Available && !form->files.UpdatesCore())
                        CheckDlgButton(window, ID_OVERFIELD_MOD, BST_CHECKED);
                    form->files.core = std::move(files.core);
                    form->files.archive = std::move(files.archive);
                }
                if (!files.privateServer.empty()) {
                    if (form->modStatus.privateServer == ModState::Available && form->files.privateServer.empty())
                        CheckDlgButton(window, ID_PRIVATE_SERVER_MOD, BST_CHECKED);
                    form->files.privateServer = std::move(files.privateServer);
                }
                RefreshModControls(window, *form);
            }
            return TRUE;
        }
        case ID_CLIENT_CHANNEL:
            if (HIWORD(wparam) == CBN_SELCHANGE) {
                form->changed = true;
                if (Field(window, ID_CLIENT_KIT).empty())
                    Put(window, ID_CLIENT_KIT, FindServerKit(ExecutableFolder()).native());
                ClientLayout(window, *form);
            }
            return TRUE;
        case ID_PICK_KIT: case ID_PICK_CERT: case ID_PICK_RUNTIME: {
            const int choice = LOWORD(wparam);
            const auto path = choice == ID_PICK_CERT ? Pick(window, L"选择区服 CA 证书", L"*.pem;*.crt;*.cer") :
                              Pick(window, choice == ID_PICK_KIT ? L"选择原版玩家兼容组件 OverField-Server" : L"选择便携运行时目录");
            if (!path.empty()) {
                if (choice == ID_PICK_CERT) ValidateRealmCaFile(path);
                Put(window, choice == ID_PICK_KIT ? ID_CLIENT_KIT : choice == ID_PICK_CERT ? ID_CLIENT_CERT : ID_CLIENT_RUNTIME,
                    path.native());
            }
            return TRUE;
        }
        case IDOK: {
            auto updated = form->client;
            updated.name = Trim(Field(window, ID_CLIENT_NAME));
            if (updated.name.empty() || updated.name.size() > 256) throw Error(L"请输入 1 到 256 个字符的客户端名称。");
            if (form->canHideGuides) updated.hideGuides = IsDlgButtonChecked(window, ID_HIDE_GUIDES) == BST_CHECKED;
            if (form->mod && IsStockClient(updated))
                updated.managedMod = IsDlgButtonChecked(window, ID_ENABLE_MANAGED_MOD) == BST_CHECKED;
            if (form->changed) {
                const auto channel = SendDlgItemMessageW(window, ID_CLIENT_CHANNEL, CB_GETCURSEL, 0, 0);
                updated.channel = channel == 1 ? L"taptap" : channel == 2 ? L"bilibili" : L"";
                updated.kit.clear();
                updated.dispatchPort = updated.gamePort = 0;
                if (channel > 0) {
                    updated.kit = FindServerKit(Trim(Field(window, ID_CLIENT_KIT)));
                    if (updated.kit.empty()) throw Error(L"请选择玩家包内的 OverField-Server 兼容组件。");
                    updated.dispatchPort = ReadPort(window, ID_CLIENT_DISPATCH);
                    updated.gamePort = ReadPort(window, ID_CLIENT_GAME);
                    if (updated.dispatchPort != form->client.dispatchPort || updated.gamePort != form->client.gamePort)
                        updated.portMode = PortMode::Fixed;
                }
                else updated.portMode = PortMode::Unspecified;
                updated.ca = Trim(Field(window, ID_CLIENT_CERT));
                updated.runtime = Trim(Field(window, ID_CLIENT_RUNTIME));
                if ((!updated.ca.empty() && !updated.ca.is_absolute()) ||
                    (!updated.runtime.empty() && !updated.runtime.is_absolute())) {
                    throw Error(L"证书和便携运行时必须使用绝对路径。");
                }
                if (updated.ca != form->client.ca) ValidateRealmCaFile(updated.ca);
                // A stock source stays on the stock path even if its channel is corrected.
                updated.mode = IsStockClient(form->client) ? L"exe" : L"ofsf";
                ValidateOnlineLaunch(updated);
            }
            if (form->mod) {
                const auto desired = [&](int control, ModState current, bool incoming) -> std::optional<bool> {
                    if (!IsWindowEnabled(GetDlgItem(window, control))) return {};
                    const bool enabled = IsDlgButtonChecked(window, control) == BST_CHECKED;
                    if (incoming || enabled != (current == ModState::Enabled)) return enabled;
                    return {};
                };
                const auto core = desired(ID_OVERFIELD_MOD, form->modStatus.core, form->files.UpdatesCore());
                const auto redirect = desired(ID_PRIVATE_SERVER_MOD, form->modStatus.privateServer, !form->files.privateServer.empty());
                if (core || redirect) *form->mod = ModChange{core, redirect, std::move(form->files)};
            }
            form->client = std::move(updated);
            EndDialog(window, IDOK);
            return TRUE;
        }
        }
    } catch (...) { Warn(window); return TRUE; }
    return FALSE;
}

void LoginLayout(HWND window, const LoginState& state) {
    const bool profile = state.mode == LoginMode::Profile;
    const bool captcha = !state.captcha.empty();
    const auto show = [&](int id, bool visible) { ShowWindow(GetDlgItem(window, id), visible ? SW_SHOWNA : SW_HIDE); };
    show(ID_LOGIN_NICK_LABEL, profile);
    show(ID_NICKNAME, profile);
    show(ID_LOGIN_BIRTH_LABEL, profile);
    show(ID_BIRTHDAY, profile);
    int y = 34 + (profile ? 50 : 0);
    for (int id : {ID_CAPTCHA, ID_CAPTCHA_REFRESH, ID_ANSWER, ID_LOGIN_ANSWER_LABEL}) show(id, captcha);
    if (captcha) {
        Place(window, ID_LOGIN_ANSWER_LABEL, y);
        Place(window, ID_CAPTCHA, y + 13);
        Place(window, ID_ANSWER, y + 17);
        Place(window, ID_CAPTCHA_REFRESH, y + 17);
        y += 44;
    }
    Place(window, IDOK, y);
    Place(window, IDCANCEL, y);
    SetWindowTextW(window, profile ? L"首次角色资料" : L"区服验证码");
    FitHeight(window, y + 34);
}

INT_PTR CALLBACK LoginDialog(HWND window, UINT message, WPARAM wparam, LPARAM lparam) {
    if (auto drawn = theme::ModalMessage(window, message, wparam, lparam)) return drawn;
    auto form = reinterpret_cast<LoginState*>(GetWindowLongPtrW(window, DWLP_USER));
    try {
        if (message == WM_INITDIALOG) {
            form = reinterpret_cast<LoginState*>(lparam);
            SetWindowLongPtrW(window, DWLP_USER, lparam);
            Put(window, ID_LOGIN_REALM, form->feedback.empty() ?
                form->fields.username + L"  ·  " + form->realm.origin : form->feedback);
            Put(window, ID_NICKNAME, form->fields.nickname);
            Put(window, ID_BIRTHDAY, form->fields.birthday);
            for (const auto& [id, limit] : {std::pair{ID_NICKNAME, 40},
                                           {ID_BIRTHDAY, 10}, {ID_ANSWER, 32}}) {
                SendDlgItemMessageW(window, id, EM_LIMITTEXT, limit, 0);
            }
            SendDlgItemMessageW(window, ID_BIRTHDAY, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"YYYY-MM-DD"));
            LoginLayout(window, *form);
            if (!form->captcha.empty()) {
                RECT area{};
                GetClientRect(GetDlgItem(window, ID_CAPTCHA), &area);
                auto bitmap = DecodePicture(form->captcha, {area.right, area.bottom}, {1024, 256});
                SetPropW(window, L"OF.Captcha", bitmap);
                SendDlgItemMessageW(window, ID_CAPTCHA, STM_SETIMAGE, IMAGE_BITMAP, reinterpret_cast<LPARAM>(bitmap));
                SetFocus(GetDlgItem(window, ID_ANSWER));
                return FALSE;
            }
            if (form->mode == LoginMode::Profile) {
                SetFocus(GetDlgItem(window, ID_NICKNAME));
                return FALSE;
            }
            return TRUE;
        }
        if (message == WM_DESTROY) {
            auto original = reinterpret_cast<HBITMAP>(RemovePropW(window, L"OF.Captcha"));
            auto displayed = reinterpret_cast<HBITMAP>(SendDlgItemMessageW(window, ID_CAPTCHA, STM_SETIMAGE, IMAGE_BITMAP, 0));
            if (displayed && displayed != original) DeleteObject(displayed);
            if (original) DeleteObject(original);
            return FALSE;
        }
        if (message != WM_COMMAND || !form) return FALSE;
        const int id = LOWORD(wparam);
        if (id == IDCANCEL) { EndDialog(window, IDCANCEL); return TRUE; }
        if (id == IDOK || id == ID_CAPTCHA_REFRESH) {
            auto& fields = form->fields;
            fields.nickname = Trim(Field(window, ID_NICKNAME));
            fields.birthday = form->mode == LoginMode::Profile ? Trim(Field(window, ID_BIRTHDAY)) : L"";
            fields.answer = Trim(Field(window, ID_ANSWER));
            if (id == IDOK && !form->captcha.empty() && fields.answer.empty()) throw Error(L"请输入图片验证码。");
            if (id == IDOK && form->mode == LoginMode::Profile && (fields.nickname.empty() || fields.birthday.empty())) {
                throw Error(L"请填写角色昵称和生日。");
            }
            EndDialog(window, id);
            return TRUE;
        }
    } catch (...) { Warn(window); if (message == WM_INITDIALOG) EndDialog(window, IDCANCEL); return TRUE; }
    return FALSE;
}
}

bool ConfigureClient(HWND owner, Instance& client, bool editConnection, std::optional<ModChange>* mod,
                     const fs::path& stateFolder) {
    ClientForm form{client, editConnection, editConnection, mod};
    if (mod) form.modStatus = InspectOverFieldMod(client, stateFolder);
    form.canHideGuides = !client.kit.empty() && (IsStockClient(client) || IsPreparedStockClient(client));
    return DialogBoxParamW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(IDD_CLIENT), owner, ClientDialog,
                           reinterpret_cast<LPARAM>(&form)) == IDOK;
}

INT_PTR AskForLogin(HWND owner, LoginState& state) {
    return DialogBoxParamW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(IDD_LOGIN), owner, LoginDialog,
                           reinterpret_cast<LPARAM>(&state));
}
}
