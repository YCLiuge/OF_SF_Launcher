#include "home.h"
#include "realm_session.h"
#include "stock_client.h"
#include "registration.h"
#include "resource.h"

#include <algorithm>
#include <commctrl.h>

namespace of {
static LRESULT Choice(HWND window, int id) { return SendDlgItemMessageW(window, id, CB_GETCURSEL, 0, 0); }
static std::wstring Invite(const Realm& realm) {
    return realm.origin + (realm.pin.empty() ? L"" : L"#ofsf=" + realm.pin);
}

const Instance* Home::Selected() const {
    const auto index = Choice(window_, ID_CLIENTS);
    return index >= 0 && static_cast<size_t>(index) < settings_.instances.size() ? &settings_.instances[index] : nullptr;
}

void Home::ResetCredentials() {
    Put(window_, ID_USERNAME, L"");
    Put(window_, ID_PASSWORD, L"");
    CheckDlgButton(window_, ID_REMEMBER, BST_UNCHECKED);
    credentialScope_.clear();
}

void Home::BindCredentials() {
    const auto client = Selected();
    Realm realm{};
    const auto input = Field(window_, ID_ENDPOINT);
    try { realm = ParseRealm(input, client ? client->ca : fs::path{}); }
    catch (const Error&) { return; }
    const auto scope = realm.origin + L"|" + realm.pin + L"|" + realm.ca.native();
    if (scope == credentialScope_) return;
    if (!credentialScope_.empty()) ResetCredentials();
    const auto invite = Invite(realm);
    if (input != invite) Put(window_, ID_ENDPOINT, invite);
    credentialScope_ = scope;
    if (fixture_) return;
    auto fields = ReadRemembered(realm);
    if (fields.remember) {
        Put(window_, ID_USERNAME, fields.username);
        Put(window_, ID_PASSWORD, fields.password);
        CheckDlgButton(window_, ID_REMEMBER, BST_CHECKED);
        SecureZeroMemory(fields.password.data(), fields.password.size() * sizeof(wchar_t));
    }
}

void Home::SelectSaved() const {
    const auto match = std::ranges::find(settings_.instances, settings_.selected, &Instance::id);
    const auto index = match == settings_.instances.end() ? 0 : match - settings_.instances.begin();
    SendDlgItemMessageW(window_, ID_CLIENTS, CB_SETCURSEL, index, 0);
}

void Home::FillClients() const {
    SendDlgItemMessageW(window_, ID_CLIENTS, CB_RESETCONTENT, 0, 0);
    const auto add = [&](const wchar_t* label) {
        SendDlgItemMessageW(window_, ID_CLIENTS, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(label));
    };
    if (settings_.instances.empty()) add(discovered_.empty() ? L"尚未选择客户端" : L"选择已发现的客户端");
    for (const auto& entry : settings_.instances) {
        add(entry.name.c_str());
    }
    for (const auto& entry : discovered_) {
        auto label = entry.name + L" · " + entry.exe.parent_path().native();
        add(label.c_str());
    }
    if (!settings_.instances.empty() || !discovered_.empty()) add(L"添加客户端…");
    SelectSaved();
}

void Home::DiscoverGame(bool includeInstalled) {
    const auto state = directory_;
    if (!includeInstalled) {
        ShowDiscovered(DiscoverClients(ExecutableFolder(), state, false));
        return;
    }
    Submit(L"正在查找游戏…", [state] {
        Result result;
        result.discovered = DiscoverClients(ExecutableFolder(), state);
        return result;
    });
}

void Home::ShowDiscovered(std::vector<Instance> candidates) {
    std::erase_if(candidates, [&](const auto& found) {
        return std::ranges::any_of(settings_.instances, [&](const auto& saved) {
            return SameClientEntry(found.exe, saved.exe);
        });
    });
    if (settings_.instances.empty() && (candidates.size() == 1 ||
        std::ranges::count_if(candidates, IsStockClient) == 1)) {
        const auto pending = NeedsPlayerLink(candidates.front());
        SaveGame(std::move(candidates.front()));
        Status(pending ? L"已找到游戏。首次联机，请关联已有玩家包。" : L"已找到游戏，可以登录。");
        return;
    }
    discovered_ = std::move(candidates);
    FillClients();
    Update();
    Status(discovered_.empty() ? L"" : L"请从下拉列表选择已发现的客户端。");
}

bool Home::SelectGame(const Instance* existing) {
    auto client = SelectOnlineClient(window_, settings_.instances, existing);
    if (!client) return false;
    const bool pending = NeedsPlayerLink(*client);
    const bool matched = !existing && !client->sourceExe.empty();
    if (!existing || *client != *existing) SaveGame(std::move(*client));
    if (pending) Status(L"游戏已选好。首次联机，请关联已有玩家包。");
    else if (matched) Status(L"已关联现有玩家包，可以登录。");
    return !pending;
}

void Home::LinkPlayer() {
    const auto selected = Selected();
    if (!selected) return;
    auto linked = SelectOnlineClient(window_, settings_.instances, selected);
    if (linked && NeedsPlayerLink(*linked)) linked = ChoosePlayerLink(window_, *selected);
    if (linked) {
        SaveGame(std::move(*linked));
        Status(L"玩家包已关联，可以登录。");
    }
}

void Home::EditGame() {
    const auto selection = Selected();
    if (!selection) {
        if (discovered_.empty()) SelectGame();
        else SendDlgItemMessageW(window_, ID_CLIENTS, CB_SHOWDROPDOWN, TRUE, 0);
        return;
    }
    auto client = *selection;
    // A launch may have moved the package's managed ports since this window loaded the profile.
    ApplyClientDefaults(client, ExecutableFolder());
    std::optional<ModChange> mod;
    if (!ConfigureClient(window_, client, false, &mod, directory_)) return;
    if (!mod) {
        SaveGame(std::move(client));
        return;
    }
    const auto state = directory_;
    if (mod->syncRealmContent) {
        auto endpoint = Trim(Field(window_, ID_ENDPOINT));
        if (endpoint.empty()) endpoint = client.realm;
        if (endpoint.empty()) throw Error(L"请先在首页填写区服地址或邀请。");
        const auto realm = ParseRealm(endpoint, client.ca);
        Submit(L"正在同步区服 Mod 文件…", [client = std::move(client), realm, state] {
            return Result{SyncRealmModContent(realm, client, state)};
        });
        return;
    }
    const auto status = IsStockClient(client) ? L"正在准备联机客户端和 Mod…" : L"正在应用 Mod 设置…";
    Submit(status, [client = std::move(client), change = std::move(*mod), state]() mutable {
        const auto runtime = IsStockClient(client) ? PrepareStockClient(client, state, {}) : client;
        ApplyOverFieldMod(runtime, change);
        const bool imported = change.files.UpdatesCore() || !change.files.privateServer.empty();
        Result result{imported ? L"Mod 文件已保存。" : L"Mod 开关已保存。"};
        result.client = std::move(client);
        return result;
    });
}

void Home::SaveGame(Instance client) {
    auto candidate = settings_;
    const auto endpoint = Field(window_, ID_ENDPOINT);
    candidate.selected = client.id;
    auto found = std::ranges::find(candidate.instances, client.id, &Instance::id);
    if (found == candidate.instances.end()) candidate.instances.push_back(std::move(client));
    else *found = std::move(client);
    Store(std::move(candidate));
    const auto entry = std::ranges::find(settings_.instances, settings_.selected, &Instance::id);
    std::erase_if(discovered_, [&](const auto& found) { return SameClientEntry(entry->exe, found.exe); });
    FillClients();
    if (endpoint.empty()) Put(window_, ID_ENDPOINT, Selected()->realm);
    BindCredentials();
    Update();
}

static int AskManagedMode(HWND owner, ManagedFailure failure) {
    const TASKDIALOG_BUTTON choices[]{
        {IDRETRY, L"重试启用受管 Mod"},
        {IDCONTINUE, L"仅本次使用普通模式\n本次不加载区服提供的受管 Mod，下次启动仍会尝试启用。"}
    };
    TASKDIALOGCONFIG dialog{sizeof(dialog)};
    dialog.hwndParent = owner;
    dialog.dwFlags = TDF_ALLOW_DIALOG_CANCELLATION | TDF_USE_COMMAND_LINKS | TDF_POSITION_RELATIVE_TO_WINDOW;
    dialog.dwCommonButtons = TDCBF_CANCEL_BUTTON;
    dialog.pszWindowTitle = L"选择启动方式";
    dialog.pszMainInstruction = L"未能启用受管 Mod";
    dialog.pszContent = ManagedFailureText(failure);
    dialog.cButtons = ARRAYSIZE(choices);
    dialog.pButtons = choices;
    dialog.nDefaultButton = IDRETRY;
    int selected = IDCANCEL;
    return SUCCEEDED(TaskDialogIndirect(&dialog, &selected, nullptr, nullptr)) ? selected : IDCANCEL;
}

void Home::Login(LoginState login) {
    INT_PTR action = IDOK;
    if (login.client.managedMod && login.managedFailure != ManagedFailure::None) {
        // The previous attempt stopped before authentication. Reuse any completed
        // challenge or profile input and change only this in-flight login.
        const auto choice = AskManagedMode(window_, login.managedFailure);
        if (choice == IDRETRY) login.managedFailure = ManagedFailure::None;
        else if (choice == IDCONTINUE) login.client.managedMod = false;
        else action = IDCANCEL;
        login.feedback.clear();
    } else if (login.mode == LoginMode::Profile || !login.captcha.empty()) {
        action = AskForLogin(window_, login);
    }
    if (action != IDOK && action != ID_CAPTCHA_REFRESH) {
        SecureZeroMemory(login.fields.password.data(), login.fields.password.size() * sizeof(wchar_t));
        launchLog_.Finish({}, false, true);
        if (progressVisible_) PaintProgress(PBST_PAUSED, L"已取消启动。");
        else Status(L"已取消登录。");
        return;
    }
    auto game = login.purpose == LoginPurpose::Launch ? &games_[login.client.exe.native()] : nullptr;
    const auto home = directory_;
    const auto path = ClientLaunchPath(login.client);
    if (game) launchLog_.Client(*game, path);
    const auto first = path == LaunchPath::Stock ? LaunchStage::PrepareClient : LaunchStage::Connect;
    const auto progress = game ? BeginProgress(first, path) : ProgressSink{};
    Submit(action == IDOK ? L"正在连接区服…" : L"正在获取验证码…",
           [login = std::move(login), game, home, action, progress, path, log = &launchLog_]() mutable {
        Result output;
        const auto retry = [&](std::wstring status) {
            login.feedback = status;
            output.message = std::move(status);
            output.login = std::move(login);
        };
        const auto challenge = [&] {
            auto image = RequestChallenge(login.realm, login.fields.username, L"login");
            login.captcha = std::move(image.image);
            login.fields.challenge = std::move(image.id);
            login.fields.answer.clear();
            retry(L"请输入区服验证码。");
        };
        if (action == ID_CAPTCHA_REFRESH) {
            challenge();
            return output;
        }
        RealmAccount account(login.realm);
        std::optional<Instance> prepared;
        std::wstring modNotice;
        if (game && path == LaunchPath::Stock) {
            using Mode = LaunchLog::Mode;
            const auto plain = !login.client.managedMod;
            log->Mod(plain ? Mode::Ordinary : Mode::Unset, login.managedFailure);
            bool cached = false;
            try {
                prepared = PrepareOnlineStock(account, login.client, home, progress, modNotice, &cached);
            } catch (const ManagedPreparationError& error) {
                login.managedFailure = error.failure;
                log->Mod(Mode::Choice, error.failure);
                retry(L"未能启用受管 Mod，请选择启动方式。");
                return output;
            }
            const auto managed = !prepared->managedModEnvironment.empty();
            log->Mod(managed ? (cached ? Mode::Cached : Mode::Managed) : Mode::Ordinary, login.managedFailure);
            if (!managed && login.managedFailure != ManagedFailure::None)
                modNotice = L"已按本次选择使用普通模式。";
        }
        auto auth = Authenticate(account, login.fields, false, progress);
        if (game && account.Switched()) log->Switched();
        if (auth.code == L"captcha_required" || auth.code == L"captcha_invalid") {
            challenge();
            return output;
        }
        if (login.mode == LoginMode::Profile &&
            (auth.code == L"invalid_nickname" || auth.code == L"nickname_taken" || auth.code == L"invalid_birthday")) {
            login.fields.challenge.clear();
            login.fields.answer.clear();
            login.captcha.clear();
            retry(AccountErrorMessage(auth.code));
            return output;
        }
        if (!auth.code.empty()) throw Error(AccountErrorMessage(auth.code));
        if (auth.firstProfile && login.purpose == LoginPurpose::Launch) {
            login.mode = LoginMode::Profile;
            login.fields.nickname = auth.nickname;
            login.fields.challenge.clear();
            login.fields.answer.clear();
            login.captcha.clear();
            retry(L"首次进图需要确认角色资料。");
            return output;
        }
        StoreRemembered(login.realm, login.fields);
        SecureZeroMemory(login.fields.password.data(), login.fields.password.size() * sizeof(wchar_t));
        switch (login.purpose) {
        case LoginPurpose::Import:
            output.save.emplace(SaveSession{account.Endpoint(), std::move(auth), std::move(login.client.kit)});
            break;
        case LoginPurpose::Launch:
            output.message = L"PID " + std::to_wstring(LaunchOnline(prepared ? *prepared : login.client,
                                                                    account.Endpoint(), auth, home, *game, progress));
            if (account.Switched()) output.message += L"。已自动切换到同服备用线路";
            if (!modNotice.empty()) output.message += L"。" + modNotice;
            break;
        }
        return output;
    });
}

void Home::Join(LoginPurpose purpose) {
    if (purpose == LoginPurpose::Launch && !Selected() && !discovered_.empty()) {
        SendDlgItemMessageW(window_, ID_CLIENTS, CB_SHOWDROPDOWN, TRUE, 0);
        return;
    }
    auto endpoint = Trim(Field(window_, ID_ENDPOINT));
    if (endpoint.empty()) {
        SetFocus(GetDlgItem(window_, ID_ENDPOINT));
        throw Error(L"请填写区服地址或邀请。");
    }
    BindCredentials();
    Credentials fields;
    fields.username = Trim(Field(window_, ID_USERNAME));
    fields.password = Field(window_, ID_PASSWORD);
    fields.remember = IsDlgButtonChecked(window_, ID_REMEMBER) == BST_CHECKED;
    if (fields.username.empty() || fields.password.empty()) {
        SetFocus(GetDlgItem(window_, fields.username.empty() ? ID_USERNAME : ID_PASSWORD));
        throw Error(L"请输入区服账号和密码。");
    }
    auto client = Selected();
    if (purpose == LoginPurpose::Launch) {
        if (!SelectGame(client)) return;
        client = Selected();
        if (!client) return;
        if (fields.password != Field(window_, ID_PASSWORD) || fields.username != Trim(Field(window_, ID_USERNAME))) {
            Status(L"请核对当前区服的账号和密码后再登录。");
            return;
        }
        for (const auto& entry : {client->exe, client->sourceExe}) {
            const auto old = games_.find(entry.native());
            if (old != games_.end() && old->second.game && WaitForSingleObject(old->second.game.get(), 0) == WAIT_TIMEOUT) {
                launchLog_.Finish(L"客户端已在运行");
                Status(L"此客户端已在运行。");
                return;
            }
        }
    }
    auto realm = ParseRealm(endpoint, client ? client->ca : fs::path{});
    const auto invite = Invite(realm);
    LoginState login{client ? *client : Instance{}, std::move(realm), std::move(fields)};
    login.purpose = purpose;
    if (client && writable_ && client->realm != invite) {
        auto updated = settings_;
        updated.instances[Choice(window_, ID_CLIENTS)].realm = invite;
        Store(std::move(updated));
    }
    Login(std::move(login));
}

void Home::ClientChanged() {
    if (work_.joinable()) return;
    if (const auto client = Selected()) {
        const auto previous = std::ranges::find(settings_.instances, settings_.selected, &Instance::id);
        const auto input = Trim(Field(window_, ID_ENDPOINT));
        bool useSavedRealm = input.empty();
        if (!useSavedRealm && previous != settings_.instances.end() && !previous->realm.empty()) {
            try { useSavedRealm = Invite(ParseRealm(input)) == Invite(ParseRealm(previous->realm)); }
            catch (const Error&) { useSavedRealm = input == previous->realm; }
        }
        if (useSavedRealm) {
            Put(window_, ID_ENDPOINT, client->realm);
        }
        settings_.selected = client->id;
        BindCredentials();
        if (writable_) SaveSettings(directory_ / L"instances.json", settings_);
        Update();
    } else {
        const auto index = Choice(window_, ID_CLIENTS);
        const auto first = static_cast<LRESULT>(std::max<size_t>(1, settings_.instances.size()));
        if (index >= first && static_cast<size_t>(index - first) < discovered_.size()) {
            auto discovered = discovered_[static_cast<size_t>(index - first)];
            SaveGame(std::move(discovered));
            Status(NeedsPlayerLink(*Selected()) ? L"游戏已选好。首次联机，请关联已有玩家包。" : L"游戏已选好。");
            return;
        }
        if (index == 0 && settings_.instances.empty()) return;
        SelectSaved();
        SelectGame();
    }
}
void Home::Register() {
    const auto endpoint = Trim(Field(window_, ID_ENDPOINT));
    if (endpoint.empty()) {
        SetFocus(GetDlgItem(window_, ID_ENDPOINT));
        throw Error(L"请填写要注册的区服地址或邀请。");
    }
    BindCredentials();
    const auto* client = Selected();
    const auto realm = ParseRealm(endpoint, client ? client->ca : fs::path{});
    Credentials fields;
    fields.username = Trim(Field(window_, ID_USERNAME));
    fields.password = Field(window_, ID_PASSWORD);
    fields.remember = IsDlgButtonChecked(window_, ID_REMEMBER) == BST_CHECKED;
    if (ShowRegistration(window_, realm, fields)) {
        Put(window_, ID_USERNAME, fields.username);
        Put(window_, ID_PASSWORD, fields.password);
        StoreRemembered(realm, fields);
        Status(L"账号已注册，可以登录或导入存档。");
    }
    SecureZeroMemory(fields.password.data(), fields.password.size() * sizeof(wchar_t));
}
}
