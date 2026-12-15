#pragma once

#include "forms.h"
#include "game_delivery.h"
#include "host.h"
#include "launch_progress.h"
#include "launch_log.h"
#include "updater.h"

#include <atomic>
#include <functional>
#include <optional>
#include <thread>

namespace of {
class Home {
public:
    Home(fs::path directory, Settings settings, bool writable, bool fixture);
    HWND Create(HINSTANCE instance, std::wstring_view previewPage);
    int Run(bool includeInstalled = true);

private:
    struct SaveSession {
        Realm realm;
        AuthReply auth;
        fs::path kit;
    };
    struct Result {
        std::wstring message;
        std::optional<LoginState> login;
        std::optional<HostStatus> host;
        std::optional<SaveSession> save;
        bool restart = false;
        std::optional<std::vector<Instance>> discovered;
        std::optional<Instance> client;
        std::shared_ptr<delivery::Plan> repair;
    };

    static INT_PTR CALLBACK DialogProc(HWND, UINT, WPARAM, LPARAM);
    INT_PTR OnMessage(UINT message, WPARAM wparam, LPARAM lparam);
    void Update() const;
    void Status(const std::wstring& text) const;
    void Submit(const wchar_t* message, std::function<Result()> job);
    void Finish();
    void Command(int id);
    void ChangePage(bool host);
    void Store(Settings updated);

    ProgressSink BeginProgress(LaunchStage first, LaunchPath path = LaunchPath::Native);
    void PaintProgress(int state, const std::wstring& detail = {}) const;
    void HideProgress();

    const Instance* Selected() const;
    void SelectSaved() const;
    void FillClients() const;
    void DiscoverGame(bool includeInstalled);
    void ShowDiscovered(std::vector<Instance> candidates);
    bool SelectGame(const Instance* existing = nullptr);
    void LinkPlayer();
    void EditGame();
    void SaveGame(Instance client);
    void ClientChanged();
    void BindCredentials();
    void ResetCredentials();
    void Login(LoginState login);
    void Join(LoginPurpose purpose);
    void Register();

    void UpdateHost(bool busy) const;
    void ConfigureHost();
    void RunHostAction(HostAction action);
    void CopyInvitation() const;
    void CheckUpdate(bool manual);
    void StartRepair();
    void OfferRepair(std::shared_ptr<delivery::Plan> plan);
    void ShowRepairProgress() const;
    std::stop_source repairStop_;
    std::atomic<uint64_t> repairDone_{0}, repairTotal_{0};
    enum class RepairState { Idle, Scan, Apply };
    RepairState repairState_{RepairState::Idle};
    void FinishUpdateCheck();
    void VersionAction();
    void RefreshVersion() const;

    HWND window_ = nullptr;
    fs::path directory_;
    Settings settings_;
    HostStatus host_;
    fs::path hostKit_;
    std::wstring database_;
    bool hostPage_ = false;
    bool returningFromAdmin_ = false;
    bool fixture_;
    bool writable_;
    bool closing_ = false;
    HBITMAP cover_ = nullptr;
    HFONT smallFont_ = nullptr;
    std::wstring credentialScope_;
    std::vector<Instance> discovered_;
    std::map<std::wstring, Bridge, CaseInsensitive> games_;
    LaunchLog launchLog_;

    bool progressVisible_ = false;
    LaunchPath launchPath_ = LaunchPath::Native;
    std::atomic<LaunchStage> stage_{LaunchStage::Connect};
    winrt::handle ready_{CreateEventW(nullptr, FALSE, FALSE, nullptr)};
    struct UpdateCheck {
        winrt::handle done{CreateEventW(nullptr, FALSE, FALSE, nullptr)};
        std::stop_source cancel;
        std::optional<LauncherUpdate> latest;
        std::wstring error;
    };
    std::shared_ptr<UpdateCheck> checking_;
    std::optional<LauncherUpdate> available_;
    bool manualCheck_ = false;
    Result result_;
    // Last member so the worker finishes before any state that it references is destroyed.
    std::jthread work_;
};
}
