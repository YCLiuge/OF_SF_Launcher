#include "realm_session.h"
#include <wincred.h>
#include <wincrypt.h>

namespace of {
namespace {
std::wstring CredentialTarget(const Realm& realm) {
    return L"OverFieldLauncher/" + realm.origin + (realm.pin.empty() ? L"" : L"#" + realm.pin) +
           (realm.ca.empty() ? L"" : L"/" + realm.ca.native());
}

}

std::wstring AccountErrorMessage(const std::wstring& code) {
    if (code == L"invalid_credentials" || code == L"bad_credentials") return L"区服拒绝了账号或密码。";
    if (code == L"invalid_username") return L"账号需 3 至 40 位，可使用汉字、字母、数字、点、下划线和短横线。";
    if (code == L"invalid_password") return L"区服要求密码为 8 至 128 个字符。";
    if (code == L"registration_closed") return L"此区服暂未开放注册。";
    if (code == L"invalid_nickname") return L"角色昵称不符合区服规则，请修改。";
    if (code == L"invalid_birthday") return L"请输入有效生日，格式为 YYYY-MM-DD。";
    if (code == L"first_profile_closed") return L"角色资料已提交，请重新登录。";
    if (code == L"account_banned") return L"此账号无法进入区服，请联系服主。";
    if (code == L"realm_maintenance") return L"区服正在维护，请稍后再试。";
    if (code == L"database_unavailable" || code == L"hash_unavailable") return L"区服账号服务暂不可用，请稍后再试。";
    if (code == L"rate_limited") return L"请求太频繁，请稍后再试。";
    if (code == L"nickname_taken") return L"角色昵称已被使用。";
    if (code == L"account_exists" || code == L"username_taken") return L"账号已注册，请登录。";
    return L"区服未完成账号操作（" + code.substr(0, 80) + L"）。";
}

UsernameLookup LookupUsername(const Realm& realm, std::wstring_view username,
                              std::wstring_view challenge, std::wstring_view answer) {
    RealmAccount client(realm);
    JsonObject body;
    SetText(body, L"username", username);
    if (!challenge.empty() && !answer.empty()) {
        SetText(body, L"challenge_id", challenge);
        SetText(body, L"answer", answer);
    }
    const auto reply = client.Send(L"/local/v1/accounts/lookup", body);
    using Verdict = UsernameLookup::Verdict;
    if (reply.status == 404 || reply.status == 405 || reply.status == 501) return {Verdict::Unsupported};
    if (reply.status != 200) {
        auto reason = Text(reply.body, L"code");
        if (reason.empty()) reason = Text(reply.body, L"error");
        if (reason.empty()) reason = L"HTTP " + std::to_wstring(reply.status);
        return {Verdict::Rejected, {}, 0, std::move(reason)};
    }
    auto exists = reply.body.TryLookup(L"exists");
    if (!exists || exists.ValueType() != JsonValueType::Boolean) throw Error(L"区服返回的账号查重结果无效。");
    if (exists.GetBoolean()) return {Verdict::Taken};
    auto proof = Text(reply.body, L"account_proof");
    // The proof is opaque to the launcher. Forks may offer a plain availability check.
    const auto ttl = reply.body.GetNamedNumber(L"expires_in", 120);
    if (proof.size() > 1024 || !(ttl >= 1 && ttl <= 86400)) throw Error(L"区服返回的账号查重凭据无效。");
    return {Verdict::Available, std::move(proof), static_cast<unsigned>(ttl)};
}

// The optional scenery policy is local to this authenticated launch. A realm
// without a compatible public channel range retains the original scene.
static std::wstring DailyPlazaChannels(const JsonObject& launch) {
    const auto policy = launch.TryLookup(L"plaza_scenery");
    if (!policy || policy.ValueType() != JsonValueType::Object) return {};
    const auto value = policy.GetObject();
    const auto halloween = value.TryLookup(L"halloween");
    if (!halloween || halloween.ValueType() != JsonValueType::Boolean || halloween.GetBoolean()) return {};
    const auto channel = [&](const wchar_t* field) -> unsigned {
        const auto number = value.TryLookup(field);
        if (!number || number.ValueType() != JsonValueType::Number) return 0;
        const double n = number.GetNumber();
        if (!(n >= 1 && n <= 4294967295.0)) return 0;
        return n == static_cast<unsigned>(n) ? static_cast<unsigned>(n) : 0;
    };
    const auto first = channel(L"public_min"), last = channel(L"public_max");
    if (!first || first > last) return {};
    return std::to_wstring(first) + L"," + std::to_wstring(last);
}

AuthReply Authenticate(const Realm& realm, const Credentials& credentials, bool registration,
                       const ProgressSink& progress) {
    RealmAccount client(realm);
    return Authenticate(client, credentials, registration, progress);
}

AuthReply Authenticate(RealmAccount& client, const Credentials& credentials, bool registration,
                       const ProgressSink& progress) {
    ReportStage(progress, LaunchStage::Connect);
    const auto& region = client.Connect();
    JsonObject data;
    SetText(data, L"username", credentials.username);
    SetText(data, L"password", credentials.password);
    if (registration) SetText(data, L"nickname", credentials.nickname);
    if (registration && !credentials.accountProof.empty()) SetText(data, L"account_proof", credentials.accountProof);
    if (!credentials.challenge.empty() && !credentials.answer.empty()) {
        SetText(data, L"challenge_id", credentials.challenge);
        SetText(data, L"answer", credentials.answer);
    }
    if (!registration && !credentials.nickname.empty() && !credentials.birthday.empty()) {
        JsonObject profile;
        SetText(profile, L"nickname", credentials.nickname);
        SetText(profile, L"birthday", credentials.birthday);
        data.SetNamedValue(L"first_profile", profile);
    }
    ReportStage(progress, LaunchStage::Authenticate);
    auto response = client.Send(registration ? L"/local/v1/accounts/register" : L"/local/v1/accounts/login", data);
    AuthReply result{};
    if (response.status != 200 && response.status != 201) {
        result.code = Text(response.body, L"code");
        if (result.code.empty()) result.code = Text(response.body, L"error");
        if (result.code.empty()) result.code = L"HTTP " + std::to_wstring(response.status);
        return result;
    }
    if (Text(response.body, L"realm") != L"overfield-local-v1") throw Error(L"区服账号回执无效。");
    if (registration && !response.body.GetNamedBoolean(L"created", response.status == 201)) {
        throw Error(L"区服未确认创建账号，请登录核对。");
    }
    result.slot = Text(response.body, L"slot");
    result.ticket = Text(response.body, L"ticket");
    auto importTicket = Text(response.body, L"import_ticket");
    if (IsToken(importTicket, L"ofi_", 43)) result.importTicket = std::move(importTicket);
    result.nickname = Text(response.body, L"nickname");
    result.firstProfile = response.body.GetNamedBoolean(L"first_profile_required", false);
    result.framed = client.IsFramed();
    result.dailyPlazaChannels = DailyPlazaChannels(response.body);
    if (client.Endpoint().plainLan) {
        const auto value = region.TryLookup(L"game_port");
        if (value && value.ValueType() == JsonValueType::Number) {
            const auto port = value.GetNumber();
            if (port >= 1 && port <= 65535 && port == static_cast<unsigned>(port))
                result.lanGamePort = static_cast<unsigned>(port);
        }
    }
    if (!result.slot.starts_with(L"ofp_") || result.slot.size() != 36 || !IsHex(result.slot.substr(4)) ||
        !IsToken(result.ticket, L"oft_", 43)) throw Error(L"区服账号会话无效。");
    result.peer = std::move(response.peer);
    return result;
}

JsonObject SaveRequest(const Realm& realm, const wchar_t* path, const JsonObject& body) {
    RealmAccount client(realm);
    if (!body && std::wstring_view(path) == L"/local/v1/region") return client.Connect();
    auto reply = client.Send(path, body);
    if (reply.status == 413) SetText(reply.body, L"error", L"body_too_large");
    if ((reply.status < 200 || reply.status >= 300) &&
        Text(reply.body, L"error").empty() && Text(reply.body, L"code").empty()) {
        throw Error(L"区服存档接口返回 HTTP " + std::to_wstring(reply.status) + L"。");
    }
    return reply.body;
}

Challenge RequestChallenge(const Realm& realm, std::wstring_view username, std::wstring_view purpose) {
    JsonObject data;
    SetText(data, L"username", username);
    SetText(data, L"purpose", purpose);
    auto response = RealmAccount(realm).Send(L"/local/v1/accounts/challenge", data);
    if (response.status != 200) throw Error(L"区服暂时无法提供验证码。");
    auto id = Text(response.body, L"challenge_id");
    auto png = Text(response.body, L"image_png");
    DWORD bytes = 0;
    if (id.empty() || id.size() > 256 || png.empty() || png.size() > 120000 ||
        !CryptStringToBinaryW(png.c_str(), static_cast<DWORD>(png.size()), CRYPT_STRING_BASE64, nullptr, &bytes, nullptr, nullptr)) {
        throw Error(L"区服验证码格式无效。");
    }
    std::vector<BYTE> image(bytes);
    if (!CryptStringToBinaryW(png.c_str(), static_cast<DWORD>(png.size()), CRYPT_STRING_BASE64, image.data(), &bytes, nullptr, nullptr) ||
        bytes < 33 || memcmp(image.data(), "\x89PNG\r\n\x1a\n", 8) != 0) throw Error(L"区服验证码图片无效。");
    return {std::move(id), std::move(image)};
}

Credentials ReadRemembered(const Realm& realm) {
    PCREDENTIALW raw = nullptr;
    Credentials result;
    if (!CredReadW(CredentialTarget(realm).c_str(), CRED_TYPE_GENERIC, 0, &raw)) return result;
    std::unique_ptr<CREDENTIALW, decltype(&CredFree)> credential(raw, CredFree);
    if (raw->UserName && raw->CredentialBlobSize % sizeof(wchar_t) == 0 && raw->CredentialBlobSize <= 512) {
        result.username = raw->UserName;
        if (raw->CredentialBlobSize) {
            result.password.assign(reinterpret_cast<const wchar_t*>(raw->CredentialBlob), raw->CredentialBlobSize / sizeof(wchar_t));
            SecureZeroMemory(raw->CredentialBlob, raw->CredentialBlobSize);
        }
        result.remember = true;
    }
    return result;
}

void StoreRemembered(const Realm& realm, const Credentials& credentials) {
    auto key = CredentialTarget(realm);
    if (!credentials.remember) {
        CredDeleteW(key.c_str(), CRED_TYPE_GENERIC, 0);
        return;
    }
    CREDENTIALW credential{};
    credential.Type = CRED_TYPE_GENERIC;
    credential.TargetName = key.data();
    credential.CredentialBlobSize = static_cast<DWORD>(credentials.password.size() * sizeof(wchar_t));
    credential.CredentialBlob = reinterpret_cast<BYTE*>(const_cast<wchar_t*>(credentials.password.data()));
    credential.Persist = CRED_PERSIST_LOCAL_MACHINE;
    credential.UserName = const_cast<wchar_t*>(credentials.username.c_str());
    CredWriteW(&credential, 0);
}

}
