#pragma once
#include "online.h"
#include <memory>

namespace of {
struct Reply {
    DWORD status;
    JsonObject body;
    std::vector<BYTE> peer;
};

class Http;

// One verified region and its negotiated transport for an account operation.
class RealmAccount {
public:
    explicit RealmAccount(const Realm& address);
    ~RealmAccount();
    const JsonObject& Connect();
    Reply Send(const wchar_t* path, const JsonObject& body);
    bool IsFramed() const { return !direct; }
    const Realm& Invitation() const { return entries.front(); }
    const Realm& Endpoint() const { return entries[selected]; }
    bool Switched() const { return selected != 0; }
    const std::vector<BYTE>& Peer() const { return verifiedPeer; }
#ifdef OF_LAUNCHER_TEST_HOOKS
    void AddLoopbackEntry(const Realm& backup);
#endif
private:
    Reply Probe(const Realm& entry);
    std::vector<Realm> entries;
    size_t selected = 0;
    JsonObject region{nullptr};
    std::vector<BYTE> verifiedPeer;
    std::unique_ptr<Http> direct;
};

AuthReply Authenticate(RealmAccount& client, const Credentials& credentials, bool registration,
                       const ProgressSink& progress = {});
bool IsToken(std::wstring_view token, std::wstring_view prefix, size_t suffix);
bool IsHex(std::wstring_view value);
}
