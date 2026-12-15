#pragma once

#include "online.h"
#include <array>
#include <mutex>

namespace of {
// Only bounded numeric codes cross the persistence and sharing boundary.
// Keep paths, process handles and raw account failures out of the record.
class LaunchLog {
public:
    explicit LaunchLog(const fs::path& directory);
    void Begin();
    enum class Mode { Unset, Ordinary, Managed, Cached, Choice, Legacy };
    void Client(Bridge& bridge, LaunchPath path);
    void Mod(Mode mode, ManagedFailure reason = ManagedFailure::None);
    void Switched();
    void Stage(LaunchStage stage);
    void Finish(std::wstring_view message, bool waiting = false, bool cancelled = false);
    void Refresh() noexcept;
    void Show(HWND home);
    bool Dispatch(MSG& message) const { return window_ && IsDialogMessageW(window_, &message); }

private:
    enum class Result { Empty, Starting, Prompt, Cancelled, Failed, Started, Interrupted };
    enum class Issue {
        General, Address, Credentials, Certificate, Port, Running, Timeout, Resources, Mod, Ticket,
        Maintenance, Unavailable, RateLimited, AccountBlocked, Connection
    };
    struct Step { unsigned elapsed; LaunchStage stage; };
    struct Resources {
        unsigned status = 0;
        std::array<unsigned, 4> counts{};
        bool operator==(const Resources&) const = default;
    };
    struct Record {
        long long at = 0;
        Result result = Result::Empty;
        Issue issue = Issue::General;
        unsigned client = 0, exit = 0;
        bool switched = false;
        Mode mode = Mode::Unset;
        ManagedFailure modFailure = ManagedFailure::None;
        std::vector<Step> steps;
        Resources resources;
        std::wstring version;
    };

    static Issue Classify(std::wstring_view message);
    static std::wstring Describe(const Record& record);
    static Resources ReadResources(const JsonObject& object);
    static Record Decode(const JsonObject& object);
    static std::string Encode(const Record& record);
    static INT_PTR CALLBACK DialogProc(HWND, UINT, WPARAM, LPARAM);
    void Display();
    void ObserveLease();

    fs::path file_, previous_, resourceFile_;
    Bridge* bridge_ = nullptr;
    ULONGLONG start_ = 0;
    FILETIME resourceWrite_{};
    Record record_;
    std::mutex mutex_;
    bool active_ = false, dirty_ = false;
    HWND window_ = nullptr;
    std::wstring report_;
};
}
