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
    Reply Send(const wchar_t* path, const JsonObject& body) const;
    bool IsFramed() const { return !direct; }
    JsonObject region;
    std::vector<BYTE> verifiedPeer;
private:
    const Realm& realm;
    std::unique_ptr<Http> direct;
};

bool IsToken(std::wstring_view token, std::wstring_view prefix, size_t suffix);
bool IsHex(std::wstring_view value);
}
