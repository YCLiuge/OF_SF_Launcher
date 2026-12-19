#pragma once

#include "core.h"
#include "launch_progress.h"
#include <memory>

namespace of {
class ModBroker;
class RealmAccount;
struct Realm {
    std::wstring host;
    unsigned port;
    std::wstring origin;
    std::wstring pin;
    fs::path ca;
    bool plainLan = false;
};

struct Credentials {
    std::wstring username;
    std::wstring password;
    std::wstring nickname;
    std::wstring birthday;
    std::wstring challenge;
    std::wstring answer;
    bool remember = false;
    std::wstring accountProof;
};

struct AuthReply {
    std::wstring slot;
    std::wstring ticket;
    std::wstring importTicket;
    std::wstring nickname;
    std::wstring code;
    std::vector<BYTE> peer;
    bool firstProfile = false;
    bool framed = true;
    unsigned lanGamePort = 0;
    std::wstring dailyPlazaChannels;
};

struct Challenge {
    std::wstring id;
    std::vector<BYTE> image;
};

struct UsernameLookup {
    enum class Verdict { Available, Taken, Unsupported, Rejected };
    Verdict verdict = Verdict::Rejected;
    std::wstring proof;
    unsigned validSeconds = 0;
    std::wstring error;
};

std::wstring AccountErrorMessage(const std::wstring& code);
UsernameLookup LookupUsername(const Realm& realm, std::wstring_view username,
                              std::wstring_view challenge = {}, std::wstring_view answer = {});

struct Bridge {
    winrt::handle process;
    DWORD pid = 0;
    fs::path state;
    fs::path lease;
    winrt::handle game;
    std::shared_ptr<ModBroker> modControl;
};

inline constexpr size_t MaxRealmInput = 2048;  // A chat link can contain the full invitation twice.
inline constexpr DWORD MaxSavePreview = 8 * 1024 * 1024;
Realm ParseRealm(std::wstring address, const fs::path& certificate = {});
void ValidateRealmCaFile(const fs::path& certificate);
std::wstring SyncRealmModContent(const Realm& realm, const Instance& instance, const fs::path& state);
enum class ManagedFailure { None, Subscription, Release, Client };
const wchar_t* ManagedFailureText(ManagedFailure failure);
struct ManagedPreparationError : Error {
    explicit ManagedPreparationError(ManagedFailure cause) : Error(ManagedFailureText(cause)), failure(cause) {}
    ManagedFailure failure;
};
Instance PrepareOnlineStock(RealmAccount& account, const Instance& client, const fs::path& state,
                            const ProgressSink& progress, std::wstring& notice, bool* reusedCache = nullptr);
AuthReply Authenticate(const Realm& realm, const Credentials& credentials, bool registration,
                       const ProgressSink& progress = {});
JsonObject SaveRequest(const Realm& realm, const wchar_t* path, const JsonObject& body = nullptr);
Environment PlayerEnvironment(std::wstring_view excluded = L"OF_");
Challenge RequestChallenge(const Realm& realm, std::wstring_view username, std::wstring_view purpose);
Credentials ReadRemembered(const Realm& realm);
void StoreRemembered(const Realm& realm, const Credentials& credentials);
int LoopbackBindError(unsigned port);
std::wstring PortIssue(const wchar_t* role, unsigned port, int error);
void ResolveGatewayPorts(Instance& client);
void ValidateOnlineLaunch(const Instance& instance);
LaunchPath ClientLaunchPath(const Instance& instance);
DWORD LaunchOnline(Instance instance, const Realm& realm, const AuthReply& auth,
                   const fs::path& state, Bridge& bridge, const ProgressSink& progress = {});
#ifdef OF_LAUNCHER_TEST_HOOKS
void TestModRoleControl(const Realm& realm, const Instance& child, const JsonObject& config);
#endif
}
