#pragma once

#include "online.h"
#include "overfield_mod.h"
#include <optional>

namespace of {
std::wstring Field(HWND window, int id);
void Put(HWND window, int id, const std::wstring& text);
unsigned ReadPort(HWND window, int id);
fs::path Pick(HWND owner, const wchar_t* title, const wchar_t* pattern = nullptr);
bool ConfigureClient(HWND owner, Instance& client, bool editConnection = false,
                     std::optional<ModChange>* mod = nullptr, const fs::path& stateFolder = {});
std::optional<Instance> SelectOnlineClient(HWND owner, const std::vector<Instance>& saved,
                                          const Instance* existing = nullptr);
std::optional<Instance> ChoosePlayerLink(HWND owner, const Instance& selected);
enum class HelpTopic { Invite, Game, Advanced };
void ShowConnectionHelp(HWND owner, HelpTopic topic);

enum class LoginMode { SignIn, Profile };
enum class LoginPurpose { Launch, Import };
struct LoginState {
    Instance client;
    Realm realm;
    Credentials fields;
    LoginMode mode = LoginMode::SignIn;
    LoginPurpose purpose = LoginPurpose::Launch;
    std::vector<BYTE> captcha;
    std::wstring feedback;
    ManagedFailure managedFailure = ManagedFailure::None;
};

INT_PTR AskForLogin(HWND owner, LoginState& state);
}
