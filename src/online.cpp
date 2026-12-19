#include <winsock2.h>
#include <ws2tcpip.h>
#include "account_wire.h"
#include "mod_content.h"
#include "mod_broker.h"
#include "online.h"
#include "game_delivery.h"
#include "player_entries.h"
#include "stock_client.h"
#include "resource.h"

#include <bcrypt.h>
#include <iphlpapi.h>
#include "realm_session.h"
#include <wincrypt.h>
#include <winhttp.h>
#include <algorithm>
#include <array>
#include <chrono>
#include <charconv>
#include <memory>
#include <thread>

namespace of {
bool IsHex(std::wstring_view value) {
    return std::ranges::all_of(value, [](wchar_t c) {
        return (c >= L'0' && c <= L'9') || (c >= L'a' && c <= L'f');
    });
}

namespace {
using InternetHandle = std::unique_ptr<void, decltype(&WinHttpCloseHandle)>;
using Certificate = std::unique_ptr<const CERT_CONTEXT, decltype(&CertFreeCertificateContext)>;
using namespace std::chrono_literals;

std::wstring Hex(const BYTE* data, size_t size) {
    std::wstring result;
    constexpr wchar_t digits[] = L"0123456789abcdef";
    result.reserve(size * 2);
    for (size_t i = 0; i < size; ++i) {
        result.push_back(digits[data[i] >> 4]);
        result.push_back(digits[data[i] & 15]);
    }
    return result;
}

std::wstring Sha256(const BYTE* bytes, DWORD length) {
    std::array<BYTE, 32> hash{};
    DWORD size = static_cast<DWORD>(hash.size());
    if (!CryptHashCertificate2(BCRYPT_SHA256_ALGORITHM, 0, nullptr, bytes, length, hash.data(), &size)) {
        throw Error(L"无法计算证书指纹。");
    }
    return Hex(hash.data(), hash.size());
}

std::wstring Lower(std::wstring value) {
    std::ranges::transform(value, value.begin(), [](wchar_t c) {
        return c >= L'A' && c <= L'Z' ? static_cast<wchar_t>(c + L'a' - L'A') : c;
    });
    return value;
}

struct CertificateError : Error { using Error::Error; };

[[noreturn]] void HttpError(std::wstring_view action) {
    const DWORD code = GetLastError();
    if (code == ERROR_WINHTTP_SECURE_FAILURE) throw Error(L"区服 TLS 证书校验失败。请核对邀请或服主证书。");
    if (code == ERROR_WINHTTP_TIMEOUT) throw TransportUnavailable(std::wstring(action) + L"超时。");
    if (code == ERROR_WINHTTP_CANNOT_CONNECT)
        throw TransportUnavailable(std::wstring(action) + L"失败（12029）。请检查网络或更换区服线路。");
    if (code == ERROR_WINHTTP_CONNECTION_ERROR)
        throw TransportUnavailable(std::wstring(action) + L"失败。 " + ErrorText(code));
    throw Error(std::wstring(action) + L"失败。 " + ErrorText(code));
}

Certificate ReadDerCertificate(const BYTE* bytes, DWORD size) {
    Certificate certificate(CertCreateCertificateContext(X509_ASN_ENCODING, bytes, size), CertFreeCertificateContext);
    if (!certificate) throw CertificateError(L"CA 文件无法识别。请选择房主提供的 .pem、.crt 或 .cer 文件。");
    return certificate;
}

bool IsCertificateRoot(PCCERT_CONTEXT certificate) {
    return CertCompareCertificateName(X509_ASN_ENCODING, &certificate->pCertInfo->Subject, &certificate->pCertInfo->Issuer);
}

std::vector<Certificate> LoadCaCertificates(const fs::path& path) {
    winrt::file_handle file(CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ,
                                      nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
    LARGE_INTEGER size{};
    if (!file || !GetFileSizeEx(file.get(), &size) || size.QuadPart <= 0 || size.QuadPart > 1024 * 1024) {
        throw CertificateError(L"无法读取区服 CA 证书。请重新选择文件。");
    }
    std::vector<BYTE> bytes(static_cast<size_t>(size.QuadPart));
    DWORD got = 0;
    if (!ReadFile(file.get(), bytes.data(), static_cast<DWORD>(bytes.size()), &got, nullptr) || got != bytes.size()) {
        throw CertificateError(L"无法读取区服 CA 证书。请重新选择文件。");
    }
    std::vector<Certificate> certificates;
    constexpr std::string_view begin = "-----BEGIN CERTIFICATE-----";
    constexpr std::string_view end = "-----END CERTIFICATE-----";
    const auto trimStart = [](std::string_view value) {
        const auto start = value.find_first_not_of(" \t\r\n");
        return start == value.npos ? std::string_view{} : value.substr(start);
    };
    std::string_view pem(reinterpret_cast<const char*>(bytes.data()), bytes.size());
    if (pem.starts_with("\xef\xbb\xbf")) pem.remove_prefix(3);
    pem = trimStart(pem);
    if (pem.starts_with(begin)) {
        while (!pem.empty()) {
            const auto footer = pem.find(end, begin.size());
            if (!pem.starts_with(begin) || footer == pem.npos) throw CertificateError(L"区服 CA 的 PEM 内容不完整。");
            const auto length = static_cast<DWORD>(footer + end.size());
            DWORD decoded = 0;
            if (!CryptStringToBinaryA(pem.data(), length, CRYPT_STRING_BASE64HEADER, nullptr, &decoded, nullptr, nullptr))
                throw CertificateError(L"区服 CA 的 PEM 内容无效。");
            std::vector<BYTE> der(decoded);
            if (!CryptStringToBinaryA(pem.data(), length, CRYPT_STRING_BASE64HEADER, der.data(), &decoded, nullptr, nullptr))
                throw CertificateError(L"区服 CA 的 PEM 内容无效。");
            certificates.push_back(ReadDerCertificate(der.data(), decoded));
            pem = trimStart(pem.substr(length));
        }
    } else {
        certificates.push_back(ReadDerCertificate(bytes.data(), got));
    }
    if (std::ranges::none_of(certificates, [](const auto& cert) { return IsCertificateRoot(cert.get()); }))
        throw CertificateError(L"证书文件缺少根证书。请向房主索取 CA 根证书或包含根证书的证书链。");
    return certificates;
}

void CheckCertificateChain(const Realm& realm, PCCERT_CONTEXT peer, HCERTCHAINENGINE engine, bool pinned) {
    const char* usage[] = {szOID_PKIX_KP_SERVER_AUTH};
    CERT_CHAIN_PARA parameters{};
    parameters.cbSize = sizeof(parameters);
    parameters.RequestedUsage.Usage.cUsageIdentifier = 1;
    parameters.RequestedUsage.Usage.rgpszUsageIdentifier = const_cast<char**>(usage);
    PCCERT_CHAIN_CONTEXT chain = nullptr;
    if (!CertGetCertificateChain(engine, peer, nullptr, peer->hCertStore, &parameters,
                                 CERT_CHAIN_CACHE_ONLY_URL_RETRIEVAL, nullptr, &chain)) {
        throw CertificateError(L"无法验证区服证书链。");
    }
    std::unique_ptr<const CERT_CHAIN_CONTEXT, decltype(&CertFreeCertificateChain)> verified(chain, CertFreeCertificateChain);
    SSL_EXTRA_CERT_CHAIN_POLICY_PARA ssl{};
    ssl.cbSize = sizeof(ssl);
    ssl.dwAuthType = AUTHTYPE_SERVER;
    ssl.fdwChecks = pinned ? SECURITY_FLAG_IGNORE_UNKNOWN_CA : 0;
    ssl.pwszServerName = const_cast<wchar_t*>(realm.host.c_str());
    CERT_CHAIN_POLICY_PARA policy{};
    policy.cbSize = sizeof(policy);
    policy.pvExtraPolicyPara = &ssl;
    CERT_CHAIN_POLICY_STATUS status{};
    status.cbSize = sizeof(status);
    if (!CertVerifyCertificateChainPolicy(CERT_CHAIN_POLICY_SSL, chain, &policy, &status) || status.dwError) {
        throw CertificateError(L"区服证书与地址、有效期或选用的 CA 不匹配。请向房主核对。");
    }
}

void CheckPrivateRoot(const Realm& realm, PCCERT_CONTEXT peer) {
    const auto certificates = LoadCaCertificates(realm.ca);
    auto closeStore = [](void* store) { CertCloseStore(store, 0); };
    std::unique_ptr<void, decltype(closeStore)> roots(
        CertOpenStore(CERT_STORE_PROV_MEMORY, 0, 0, CERT_STORE_CREATE_NEW_FLAG, nullptr), closeStore);
    std::unique_ptr<void, decltype(closeStore)> intermediates(
        CertOpenStore(CERT_STORE_PROV_MEMORY, 0, 0, CERT_STORE_CREATE_NEW_FLAG, nullptr), closeStore);
    if (!roots || !intermediates) throw CertificateError(L"无法载入区服 CA 证书链。");
    for (const auto& cert : certificates) {
        const auto store = IsCertificateRoot(cert.get()) ? roots.get() : intermediates.get();
        if (!CertAddCertificateContextToStore(store, cert.get(), CERT_STORE_ADD_ALWAYS, nullptr))
            throw CertificateError(L"无法载入区服 CA 证书链。");
    }
    CERT_CHAIN_ENGINE_CONFIG config{};
    config.cbSize = sizeof(config);
    config.hExclusiveRoot = roots.get();
    HCERTSTORE supplied = intermediates.get();
    config.cAdditionalStore = 1;
    config.rghAdditionalStore = &supplied;
    HCERTCHAINENGINE raw = nullptr;
    if (!CertCreateCertificateChainEngine(&config, &raw)) throw CertificateError(L"无法创建区服证书链。");
    std::unique_ptr<void, decltype(&CertFreeCertificateChainEngine)> engine(raw, CertFreeCertificateChainEngine);
    CheckCertificateChain(realm, peer, raw, false);
}

void ValidatePeer(const Realm& realm, PCCERT_CONTEXT peer) {
    if (!realm.pin.empty() && Sha256(peer->pbCertEncoded, peer->cbCertEncoded) != realm.pin) {
        throw CertificateError(L"区服证书指纹不匹配。请向房主索取最新邀请。");
    }
    if (!realm.ca.empty()) CheckPrivateRoot(realm, peer);
    else if (!realm.pin.empty()) CheckCertificateChain(realm, peer, nullptr, true);
}

std::vector<BYTE> VerifyPeer(HINTERNET request, const Realm& realm) {
    PCCERT_CONTEXT context = nullptr;
    DWORD size = sizeof(context);
    if (!WinHttpQueryOption(request, WINHTTP_OPTION_SERVER_CERT_CONTEXT, &context, &size) || !context) {
        throw CertificateError(L"无法在发送账号数据前检查当前连接的证书。");
    }
    Certificate peer(context, CertFreeCertificateContext);
    ValidatePeer(realm, peer.get());
    return {peer->pbCertEncoded, peer->pbCertEncoded + peer->cbCertEncoded};
}

Reply DecodeReply(DWORD status, std::string_view bytes, std::vector<BYTE> peer) {
    JsonObject document;
    if (!bytes.empty() && !JsonObject::TryParse(winrt::to_hstring(bytes), document)) {
        if (status >= 200 && status < 300) throw Error(L"区服返回了无法识别的响应。");
        document = JsonObject();
    }
    if (status == 429 && !document.HasKey(L"error") && !document.HasKey(L"code"))
        SetText(document, L"error", L"rate_limited");
    return {status, document, std::move(peer)};
}

struct WipeText {
    std::string& value;
    ~WipeText() { if (!value.empty()) SecureZeroMemory(value.data(), value.size()); }
};

bool IsSaveRoute(std::wstring_view path) {
    return path.starts_with(L"/local/v1/accounts/import-");
}

bool IsModRoleRoute(std::wstring_view path) {
    return path == L"/local/v1/accounts/mod-bind" || path == L"/local/v1/accounts/mod-revoke";
}

constexpr DWORD AccountResponseMs = 25000;

void CheckSaveSize(std::wstring_view path, size_t bytes) {
    if (path == L"/local/v1/accounts/import-preview" && bytes > MaxSavePreview)
        throw Error(L"可迁移进度超过区服的 8 MiB 上限。");
}

}

void ValidateRealmCaFile(const fs::path& certificate) {
    if (!certificate.empty()) LoadCaCertificates(certificate);
}

class Http {
public:
    struct RawReply {
        DWORD status = 0;
        DWORD length = 0;
        std::wstring signature;
        std::vector<BYTE> peer;
    };

    explicit Http(const Realm& address, bool local = false, int receiveMs = 10000)
        : realm(address), secure(!local && !address.plainLan), session(WinHttpOpen(L"OFLauncher", WINHTTP_ACCESS_TYPE_NO_PROXY,
                   WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0), WinHttpCloseHandle),
          connection(nullptr, WinHttpCloseHandle) {
        if (!session) HttpError(L"初始化网络");
        if (!WinHttpSetTimeouts(session.get(), 4000, 4000, 5000, receiveMs)) HttpError(L"设置连接时限");
        if (secure) {
            DWORD protocols = WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2 | WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_3;
            if (!WinHttpSetOption(session.get(), WINHTTP_OPTION_SECURE_PROTOCOLS, &protocols, sizeof(protocols))) {
                protocols = WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2;
                if (!WinHttpSetOption(session.get(), WINHTTP_OPTION_SECURE_PROTOCOLS, &protocols, sizeof(protocols))) {
                    HttpError(L"启用 TLS");
                }
            }
        }
        connection.reset(WinHttpConnect(session.get(), realm.host.c_str(), static_cast<INTERNET_PORT>(realm.port), 0));
        if (!connection) HttpError(L"配置连接");
    }

    Reply Send(const wchar_t* path, const JsonObject& body = nullptr) const {
        std::string bytes;
        auto reply = Receive(path, body, false, 256 * 1024, 20s,
                             [&](std::string_view chunk) { bytes.append(chunk); });
        return DecodeReply(reply.status, bytes, std::move(reply.peer));
    }

    RawReply Receive(const wchar_t* path, const JsonObject& body, bool head, size_t limit,
                     std::chrono::seconds timeout, const std::function<void(std::string_view)>& consume,
                     const std::wstring& range = {}, uint64_t objectSize = 0) const {
        const bool post = bool(body);
        InternetHandle request(WinHttpOpenRequest(connection.get(), head ? L"HEAD" : post ? L"POST" : L"GET", path, nullptr,
            WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES, secure ? WINHTTP_FLAG_SECURE : 0), WinHttpCloseHandle);
        if (!request) HttpError(L"建立请求");
        if (IsSaveRoute(path) && !WinHttpSetTimeouts(request.get(), 4000, 4000, 30000, 45000))
            HttpError(L"设置存档传输时限");
        if ((secure || realm.plainLan) && post && !IsSaveRoute(path) && std::wstring_view(path).starts_with(L"/local/v1/accounts/") &&
            !WinHttpSetTimeouts(request.get(), 4000, 4000, 5000, IsModRoleRoute(path) ? 5000 : AccountResponseMs))
            HttpError(L"设置账号请求时限");
        DWORD disabled = WINHTTP_DISABLE_REDIRECTS | WINHTTP_DISABLE_COOKIES | WINHTTP_DISABLE_AUTHENTICATION;
        if (!WinHttpSetOption(request.get(), WINHTTP_OPTION_DISABLE_FEATURE, &disabled, sizeof(disabled))) {
            HttpError(L"配置请求");
        }
        const bool customTrust = secure && (!realm.pin.empty() || !realm.ca.empty());
        if (customTrust) {
            // A user-supplied pin or root replaces only the system chain anchor.
            // Verify the certificate on this request before writing any JSON body.
            DWORD flags = SECURITY_FLAG_IGNORE_UNKNOWN_CA;
            if (!WinHttpSetOption(request.get(), WINHTTP_OPTION_SECURITY_FLAGS, &flags, sizeof(flags))) {
                HttpError(L"设置区服证书验证");
            }
        }
        auto payload = post ? winrt::to_string(body.Stringify()) : std::string();
        WipeText wipe{payload};
        CheckSaveSize(path, payload.size());
        const wchar_t* headers = post ? L"Content-Type: application/json\r\n" : WINHTTP_NO_ADDITIONAL_HEADERS;
        if (!range.empty()) {
            auto value = L"Range: bytes=" + range;
            if (!WinHttpAddRequestHeaders(request.get(), value.c_str(), DWORD(-1), WINHTTP_ADDREQ_FLAG_ADD))
                HttpError(L"指定下载范围");
        }
        if (!WinHttpSendRequest(request.get(), headers, post ? static_cast<DWORD>(-1) : 0,
                               WINHTTP_NO_REQUEST_DATA, 0, static_cast<DWORD>(payload.size()), 0)) {
            HttpError(L"连接区服");
        }
        RawReply reply;
        if (customTrust) reply.peer = VerifyPeer(request.get(), realm);
        if (post) {
            size_t offset = 0;
            while (offset < payload.size()) {
                DWORD sent = 0;
                const auto remaining = static_cast<DWORD>(payload.size() - offset);
                if (!WinHttpWriteData(request.get(), payload.data() + offset, remaining, &sent) || !sent) {
                    HttpError(L"发送请求");
                }
                offset += sent;
            }
        }
        if (!WinHttpReceiveResponse(request.get(), nullptr)) HttpError(L"读取区服响应");
        DWORD size = sizeof(reply.status);
        if (!WinHttpQueryHeaders(request.get(), WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                                nullptr, &reply.status, &size, WINHTTP_NO_HEADER_INDEX)) HttpError(L"读取 HTTP 状态");
        size = sizeof(reply.length);
        WinHttpQueryHeaders(request.get(), WINHTTP_QUERY_CONTENT_LENGTH | WINHTTP_QUERY_FLAG_NUMBER,
                            nullptr, &reply.length, &size, WINHTTP_NO_HEADER_INDEX);
        std::array<wchar_t, 129> signature{};
        size = sizeof(signature);
        if (WinHttpQueryHeaders(request.get(), WINHTTP_QUERY_CUSTOM, L"X-OF-Signature", signature.data(),
                                &size, WINHTTP_NO_HEADER_INDEX)) reply.signature.assign(signature.data(), size / sizeof(wchar_t));
        if (head) return reply;
        if (!range.empty() && reply.status == 206) {
            std::array<wchar_t, 128> value{};
            size = sizeof(value);
            if (!WinHttpQueryHeaders(request.get(), WINHTTP_QUERY_CUSTOM, L"Content-Range", value.data(), &size, WINHTTP_NO_HEADER_INDEX)
                || value.data() != L"bytes " + range + L"/" + std::to_wstring(objectSize))
                throw Error(L"区服返回的游戏数据范围不匹配。");
        }
        std::array<char, 64 * 1024> chunk;
        size_t total = 0;
        const auto deadline = std::chrono::steady_clock::now() + timeout;
        for (;;) {
            DWORD got = 0;
            if (std::chrono::steady_clock::now() > deadline) throw Error(L"读取区服响应超时。");
            if (!WinHttpReadData(request.get(), chunk.data(), static_cast<DWORD>(chunk.size()), &got)) HttpError(L"读取区服响应");
            if (!got) break;
            total += got;
            if (total > limit) throw Error(L"区服响应过大。");
            consume(std::string_view(chunk.data(), got));
        }
        return reply;
    }

private:
    const Realm& realm;
    bool secure;
    InternetHandle session;
    InternetHandle connection;
};

delivery::Read delivery::Open(const Realm& source) {
    if (source.plainLan) throw Error(L"游戏更新需要支持 HTTPS 的区服地址。");
    struct Mirror {
        Realm realm;
        Http http;
        explicit Mirror(const Realm& target) : realm(target), http(realm,false,30000) {}
    };
    std::vector<std::shared_ptr<Mirror>> clients;
    for (const auto& realm : PlayerEntries(source)) clients.push_back(std::make_shared<Mirror>(realm));
    return [clients=std::move(clients), selected=size_t{}](const std::wstring& key, uint64_t offset, size_t length, uint64_t total) mutable {
        const bool index = key.empty();
        if (!index && (key.size() != 64 || !IsHex(key) || !length || length > 8 * 1024 * 1024 ||
                       length > total || offset > total - length)) throw Error(L"下载范围无效。");
        const auto path = index ? L"/mod/v1/realms/ofsf/channels/windows-taptap/current" : L"/mod/v1/objects/" + key;
        const auto range = index ? L"" : std::to_wstring(offset) + L"-" + std::to_wstring(offset + length - 1);
        std::string body;
        if (!index) body.reserve(length);
        size_t failed=0;
        int busy=0;
        for (;;) {
            body.clear();
            Http::RawReply reply;
            try {
                reply = clients[selected]->http.Receive(path.c_str(), nullptr, false, index ? 512 * 1024 : length,
                    std::chrono::seconds(90), [&](std::string_view chunk) { body.append(chunk); }, range, total);
            } catch (const TransportUnavailable&) {
                if (++failed>=clients.size()) throw;
                selected=(selected+1)%clients.size();
                continue;
            }
            if (reply.status == 429 && busy++ < 2) {
                std::this_thread::sleep_for(std::chrono::seconds(4));
                continue;
            }
            if (reply.status == 429) throw Error(L"下载人数较多，请稍后继续，已核验的文件会保留。");
            if (index && reply.status != 200) throw Error(L"该区服未提供 TapTap 版修复，请检查区服地址。");
            if (!index && (reply.status != 206 || body.size() != length)) throw Error(L"下载中断或版本已更新，请重新检查。");
            return body;
        }
    };
}

namespace {
Reply FramedAccount(const Realm& realm, const wchar_t* path, const JsonObject& body, DWORD probeBudget = 0) {
    auto payload = body ? winrt::to_string(body.Stringify()) : std::string();
    WipeText erasePayload{payload};
    CheckSaveSize(path, payload.size());
    std::string request = body ? "OF-SF/1 ACCOUNT\nPOST " : "OF-SF/1 ACCOUNT\nGET ";
    request += winrt::to_string(path);
    request += " HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\n";
    if (body) request += "Content-Type: application/json\r\nContent-Length: " + std::to_string(payload.size()) + "\r\n";
    request += "\r\n";
    request += payload;
    WipeText eraseRequest{request};
    std::vector<BYTE> peer;
    std::function<void(PCCERT_CONTEXT)> verify;
    if (!realm.pin.empty() || !realm.ca.empty()) {
        verify = [&](PCCERT_CONTEXT leaf) {
            ValidatePeer(realm, leaf);
            peer.assign(leaf->pbCertEncoded, leaf->pbCertEncoded + leaf->cbCertEncoded);
        };
    }
    const DWORD responseMs = IsModRoleRoute(path) ? 5000 : IsSaveRoute(path) ? 45000 : body ? AccountResponseMs : 5500;
    const auto response = ExchangeAccount(realm.host, realm.port, request, verify, responseMs, probeBudget);
    if (response.empty()) throw TransportUnavailable(L"区服连接已关闭。");
    const auto headerEnd = response.find("\r\n\r\n");
    if (headerEnd == std::string::npos || headerEnd > 8192 || headerEnd < 12 ||
        (!response.starts_with("HTTP/1.0 ") && !response.starts_with("HTTP/1.1 "))) {
        throw Error(L"区服返回了无效的账号响应。");
    }
    DWORD status = 0;
    auto parsed = std::from_chars(response.data() + 9, response.data() + 12, status);
    if (parsed.ec != std::errc() || parsed.ptr != response.data() + 12 || status < 100 || status > 599) {
        throw Error(L"区服返回了无效的 HTTP 状态。");
    }
    return DecodeReply(status, std::string_view(response).substr(headerEnd + 4), std::move(peer));
}

}

static bool IsRegion(const Reply& probe) {
    return probe.status == 200 && Text(probe.body, L"realm") == L"overfield-local-v1";
}

RealmAccount::RealmAccount(const Realm& address) : entries(PlayerEntries(address)) {}

Reply RealmAccount::Probe(const Realm& entry) {
    constexpr auto path = L"/local/v1/region";
    if (entries.size() > 1) {
        // These pinned gateways all support OF-SF/1. Do not retry a failed
        // connection on the same port via WinHTTP or mask a service rejection.
        auto probe = FramedAccount(entry, path, nullptr, 3000);
        if (!IsRegion(probe)) {
            if (probe.status == 429) throw Error(AccountErrorMessage(L"rate_limited"));
            if (Text(probe.body, L"code") == L"realm_maintenance")
                throw Error(AccountErrorMessage(L"realm_maintenance"));
            throw Error(L"区服未返回有效的区服信息，请稍后重试。");
        }
        return probe;
    }
    if (!entry.plainLan) {
        try {
            auto probe = FramedAccount(entry, path, nullptr);
            if (IsRegion(probe)) return probe;
        } catch (const CertificateError&) {
            throw;
        } catch (const Error&) {
            // Legacy HTTPS-only hosts may not recognize the framed greeting.
        }
    }
    auto http = std::make_unique<Http>(entry);
    auto probe = http->Send(path);
    if (!IsRegion(probe)) throw Error(L"此地址未提供兼容的 OF_SF 账号服务。");
    direct = std::move(http);
    return probe;
}

const JsonObject& RealmAccount::Connect() {
    if (region) return region;
    for (;;) {
        try {
            auto probe = Probe(Endpoint());
            region = std::move(probe.body);
            verifiedPeer = std::move(probe.peer);
            return region;
        } catch (const TransportUnavailable&) {
            if (entries.size() == 1) throw;
            if (selected + 1 == entries.size())
                throw TransportUnavailable(L"区服线路均无法连接。请检查网络，稍后再试。");
            ++selected;
        }
    }
}

Reply RealmAccount::Send(const wchar_t* path, const JsonObject& body) {
    Connect();
    // Authentication and other writes are never replayed on another entry.
    return direct ? direct->Send(path, body) : FramedAccount(Endpoint(), path, body);
}

#ifdef OF_LAUNCHER_TEST_HOOKS
void RealmAccount::AddLoopbackEntry(const Realm& backup) {
    const auto& first = Invitation();
    if (region || first.host != L"127.0.0.1" || backup.host != first.host ||
        first.pin.empty() || first.pin != backup.pin || !first.ca.empty() || !backup.ca.empty())
        throw Error(L"需要同证书的本机测试线路。");
    entries.push_back(backup);
}
#endif

RealmAccount::~RealmAccount() = default;

static ModRoleReply RequestModRole(const Realm& realm, bool framed, std::wstring_view slot,
                                   std::wstring_view module, std::wstring_view resume, bool revoke) {
    JsonObject request;
    SetText(request, L"slot", slot);
    SetText(request, L"module_id", module);
    SetText(request, L"resume", resume);
    const auto route = revoke ? L"/local/v1/accounts/mod-revoke" : L"/local/v1/accounts/mod-bind";
    const auto response = framed ? FramedAccount(realm, route, request) : Http(realm, false, 5000).Send(route, request);
    if (response.status != 200)
        return {static_cast<BYTE>(response.status == 400 || response.status == 401 || response.status == 403 ? 1 : 2)};
    if (revoke) return {static_cast<BYTE>(response.body.GetNamedBoolean(L"revoked", false) ? 0 : 2)};
    const auto token = Text(response.body, L"ticket");
    const auto epoch = winrt::to_string(Text(response.body, L"session_generation"));
    ModRoleReply result;
    const auto end = epoch.data() + epoch.size();
    const auto parsed = std::from_chars(epoch.data(), end, result.generation);
    if (token.size() != 64 || !IsHex(token) || parsed.ec != std::errc{} || parsed.ptr != end || !result.generation)
        return {};
    const auto nibble = [](wchar_t digit) { return digit <= L'9' ? digit - L'0' : digit - L'a' + 10; };
    for (size_t i = 0; i < result.ticket.size(); ++i)
        result.ticket[i] = static_cast<BYTE>((nibble(token[2 * i]) << 4) | nibble(token[2 * i + 1]));
    result.status = 0;
    return result;
}

#ifdef OF_LAUNCHER_TEST_HOOKS
void TestModRoleControl(const Realm& realm, const Instance& child, const JsonObject& config) {
    RealmAccount account(realm);
    account.Connect();
    auto slot = Text(config, L"slot"), module = Text(config, L"module");
    ModBroker broker([&](std::wstring_view resume, bool revoke) {
        return RequestModRole(account.Endpoint(), account.IsFramed(), slot, module, resume, revoke);
    });
    broker.SetTestResume(Text(config, L"resume"));
    auto environment = PlayerEnvironment(L"OFSF_MANAGED_");
    environment[L"OFSF_MANAGED_MODULE"] = module;
    environment[L"OFSF_MANAGED_WSS"] = Text(config, L"wss");
    if (!account.Peer().empty()) {
        environment[L"OFSF_MANAGED_WSS_CERT_SHA256"] =
            Sha256(account.Peer().data(), static_cast<DWORD>(account.Peer().size()));
    }
    broker.ConfigureGame(environment);
    const auto launched = StartProcess(child.exe, child.cwd, child.arguments, &environment, CREATE_NO_WINDOW);
    broker.SetGame(launched.handle.get());
    if (WaitForSingleObject(launched.handle.get(), 45000) != WAIT_OBJECT_0) {
        TerminateProcess(launched.handle.get(), 1);
        throw Error(L"测试 Mod 角色联动超时。");
    }
    DWORD code = 1;
    if (!GetExitCodeProcess(launched.handle.get(), &code) || code)
        throw Error(L"测试 Mod 客户端退出码 " + std::to_wstring(code));
}
#endif

static JsonObject ModSubscription(const Realm& realm, const JsonObject& directory) {
    if (realm.plainLan) throw Error(L"区服 Mod 发布需要 HTTPS 区服地址。");
    const auto advertised = directory.TryLookup(L"modContent");
    if (!advertised || advertised.ValueType() != JsonValueType::Object)
        throw Error(L"该区服尚未提供 Mod 发布目录。");
    return advertised.GetObject();
}

static std::wstring SyncModSubscription(const RealmAccount& account, const Instance& instance, const fs::path& state,
                                        const JsonObject& subscription) {
    const auto& realm = account.Invitation();
    auto content = account.Endpoint();
    if (!subscription.GetNamedBoolean(L"sameOrigin", false)) {
        const auto endpoint = Text(subscription, L"origin");
        auto configured = ParseRealm(endpoint);
        if (configured.plainLan || !configured.pin.empty() ||
            (endpoint != configured.origin && endpoint != configured.origin + L"/"))
            throw Error(L"区服 Mod 发布地址须为 HTTPS 源站。");
        if (configured.origin != realm.origin) content = std::move(configured);
    }
    Http client(content);
    return CacheModContent(realm, instance, state, subscription,
        [&](const wchar_t* path, size_t limit, const auto& consume) {
            auto reply = client.Receive(path, nullptr, false, limit, 180s, consume);
            return ModContentReply{reply.status, std::move(reply.signature)};
        });
}

std::wstring SyncRealmModContent(const Realm& realm, const Instance& instance, const fs::path& state) {
    RealmAccount account(realm);
    const auto& directory = account.Connect();
    return SyncModSubscription(account, instance, state, ModSubscription(realm, directory));
}

const wchar_t* ManagedFailureText(ManagedFailure failure) {
    switch (failure) {
    case ManagedFailure::Subscription: return L"无法读取区服的受管 Mod 目录。请检查连接，或向房主确认是否提供 Mod。";
    case ManagedFailure::Release: return L"受管 Mod 同步或校验失败，未找到可用的已验证版本。";
    case ManagedFailure::Client: return L"受管 Mod 客户端准备失败。请检查可用空间、写入权限和客户端文件。";
    default: return L"";
    }
}

Instance PrepareOnlineStock(RealmAccount& account, const Instance& client, const fs::path& state,
                            const ProgressSink& progress, std::wstring& notice, bool* reusedCache) {
    notice.clear();
    if (reusedCache) *reusedCache = false;
    if (!client.managedMod) return PrepareStockClient(client, state, progress);
    ReportStage(progress, LaunchStage::PrepareClient);
    const auto& realm = account.Invitation();
    // Both modes need a reachable realm. Report connection failures as such
    // instead of asking the player to disable a perfectly usable Mod.
    const auto& directory = account.Connect();
    auto failure = ManagedFailure::Subscription;
    try {
        const auto subscription = ModSubscription(realm, directory);
        failure = ManagedFailure::Release;
        bool cached = false;
        try { SyncModSubscription(account, client, state, subscription); }
        catch (...) { cached = true; }
        auto sessionPin = realm.pin;
        if (sessionPin.empty() && !account.Peer().empty())
            sessionPin = Sha256(account.Peer().data(), static_cast<DWORD>(account.Peer().size()));
        const auto release = LoadManagedMod(realm, client, state, subscription, directory, sessionPin, account.Endpoint());
        failure = ManagedFailure::Client;
        auto prepared = PrepareStockClient(client, state, progress, &release);
        if (!prepared.managedModEnvironment.contains(L"OFSF_MANAGED_MANIFEST_SHA256"))
            throw Error(L"缺少已验证的受管 Mod 清单。");
        notice = cached ? L"已选择上次完整缓存的受管 Mod 发布。" : L"已选择受管 Mod 发布。";
        if (reusedCache) *reusedCache = cached;
        return prepared;
    } catch (...) {
        // An ordinary launch requires a separate, explicit choice on the UI thread.
        throw ManagedPreparationError(failure);
    }
}

bool IsToken(std::wstring_view token, std::wstring_view prefix, size_t suffix) {
    return token.starts_with(prefix) && token.size() == prefix.size() + suffix &&
        std::ranges::all_of(token.substr(prefix.size()), [](wchar_t c) {
            return (c >= L'0' && c <= L'9') || (c >= L'a' && c <= L'z') ||
                   (c >= L'A' && c <= L'Z') || c == L'-' || c == L'_';
        });
}

namespace {
std::string Pem(const BYTE* data, DWORD length) {
    DWORD needed = 0;
    if (!CryptBinaryToStringA(data, length, CRYPT_STRING_BASE64HEADER, nullptr, &needed)) {
        throw Error(L"无法编码区服证书。");
    }
    std::string result(needed, '\0');
    if (!CryptBinaryToStringA(data, length, CRYPT_STRING_BASE64HEADER, result.data(), &needed)) {
        throw Error(L"无法编码区服证书。");
    }
    result.resize(strlen(result.c_str()));
    return result;
}

bool Alive(HANDLE process) {
    return process && WaitForSingleObject(process, 0) == WAIT_TIMEOUT;
}

DWORD Listener(unsigned port) {
    DWORD size = 0;
    GetExtendedTcpTable(nullptr, &size, FALSE, AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0);
    if (!size) throw Error(L"无法读取本机网关端口状态。");
    std::vector<BYTE> buffer(size);
    DWORD result = GetExtendedTcpTable(buffer.data(), &size, FALSE, AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0);
    if (result == ERROR_INSUFFICIENT_BUFFER) {
        buffer.resize(size);
        result = GetExtendedTcpTable(buffer.data(), &size, FALSE, AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0);
    }
    if (result != NO_ERROR) throw Error(L"无法读取本机网关端口状态。");
    const auto table = reinterpret_cast<const MIB_TCPTABLE_OWNER_PID*>(buffer.data());
    for (DWORD i = 0; i < table->dwNumEntries; ++i) {
        const auto& row = table->table[i];
        if ((row.dwLocalAddr == htonl(INADDR_LOOPBACK) || row.dwLocalAddr == INADDR_ANY) &&
            ntohs(static_cast<u_short>(row.dwLocalPort)) == port) return row.dwOwningPid;
    }
    return 0;
}

struct BridgeStateBusy : Error {
    BridgeStateBusy() : Error(L"上次网关尚未退出。请关闭游戏后重试。") {}
};

std::wstring ProcessCreationTime(HANDLE process) {
    FILETIME created{}, exited{}, kernel{}, user{};
    if (!GetProcessTimes(process, &created, &exited, &kernel, &user)) return {};
    return std::to_wstring((static_cast<unsigned long long>(created.dwHighDateTime) << 32) | created.dwLowDateTime);
}

bool BridgeStateAvailable(const fs::path& state) {
    // Match the existing OF_SF server's lock on the first byte of this file.
    const auto path = state.parent_path() / (L"." + state.filename().native() + L".server.lock");
    winrt::file_handle file(CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                       nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!file) {
        const auto error = GetLastError();
        if (error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND) return true;
        if (error == ERROR_SHARING_VIOLATION) return false;
        throw Error(L"无法读取本机网关状态。" + ErrorText(error));
    }
    OVERLAPPED first{};
    if (!LockFileEx(file.get(), LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, &first)) {
        const auto error = GetLastError();
        if (error == ERROR_LOCK_VIOLATION || error == ERROR_IO_PENDING) return false;
        throw Error(L"无法检查本机网关状态。" + ErrorText(error));
    }
    UnlockFileEx(file.get(), 0, 1, 0, &first);
    return true;
}

bool LiveGameLease(const fs::path& lease) {
    const auto attributes = GetFileAttributesW(lease.c_str());
    if (attributes == INVALID_FILE_ATTRIBUTES) {
        const auto error = GetLastError();
        return error != ERROR_FILE_NOT_FOUND && error != ERROR_PATH_NOT_FOUND;
    }
    try {
        const auto doc = ReadObject(lease, 4096);
        const auto storedPid = doc.GetNamedNumber(L"pid", 0);
        const auto time = Text(doc, L"created");
        if (storedPid < 1 || storedPid > MAXDWORD || storedPid != static_cast<DWORD>(storedPid) || time.empty()) return true;
        winrt::handle game(OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, FALSE,
                                       static_cast<DWORD>(storedPid)));
        if (!game) return GetLastError() != ERROR_INVALID_PARAMETER;
        if (!Alive(game.get())) return false;
        const auto current = ProcessCreationTime(game.get());
        return current.empty() || current == time;
    } catch (...) {
        return true;
    }
}

bool PreviousGameActive(const fs::path& sessions) {
    std::error_code error;
    for (fs::directory_iterator entry(sessions, error), end; !error && entry != end; entry.increment(error)) {
        const auto name = entry->path().filename().native();
        if (name.size() == 32 && IsHex(name) && LiveGameLease(entry->path() / L"game.json")) return true;
    }
    return error && error != std::errc::no_such_file_or_directory;
}

bool RequestBridgeStop(const fs::path& state) {
    const auto marker = state.parent_path() / (L"." + state.filename().native() + L".active");
    winrt::file_handle active(CreateFileW(marker.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                         nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
    std::array<char, 33> id{};
    DWORD size{};
    if (!active || !ReadFile(active.get(), id.data(), static_cast<DWORD>(id.size()), &size, nullptr) || size != 32)
        return false;
    const std::wstring run(id.begin(), id.begin() + size);
    if (!IsHex(run)) return false;
    auto stop = marker;
    stop += L"." + run + L".stop";
    // Request a normal stop through the private gateway's existing, run-specific control file.
    winrt::file_handle request(CreateFileW(stop.c_str(), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                          nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr));
    return bool(request);
}

struct LaunchBridge {
    Bridge* pending = nullptr;
    ~LaunchBridge() {
        if (!pending || !Alive(pending->process.get())) return;
        try {
            if (RequestBridgeStop(pending->state) &&
                WaitForSingleObject(pending->process.get(), 2000) == WAIT_OBJECT_0) return;
        } catch (...) {
        }
        TerminateProcess(pending->process.get(), 1);
        WaitForSingleObject(pending->process.get(), 2000);
    }
};

winrt::file_handle LockGatewayLaunch(const fs::path& state, const std::wstring& instance) {
    const auto directory = state / L"gateways" / instance;
    fs::create_directories(directory);
    winrt::file_handle lock(CreateFileW((directory / L"launch.lock").c_str(), GENERIC_WRITE, 0, nullptr,
                                       OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
    if (!lock) {
        const auto code = GetLastError();
        if (code == ERROR_SHARING_VIOLATION) throw Error(L"另一个启动器正在启动该联机实例。");
        throw Error(L"无法锁定该联机实例的启动。" + ErrorText(code));
    }
    return lock;
}

struct StockBootstrap {
    explicit StockBootstrap(const std::wstring& tag) : name(L"Local\\OFLauncher-Bootstrap-" + tag) {
        armed.attach(CreateEventW(nullptr, TRUE, FALSE, (name + L"-armed").c_str()));
        received.attach(CreateEventW(nullptr, TRUE, FALSE, (name + L"-received").c_str()));
        if (!armed || !received) throw Error(L"无法建立游戏配置启动信号。");
    }

    std::wstring name;
    winrt::handle armed, received;
};

void WaitForStockBootstrap(const StockBootstrap& bootstrap, const StartedProcess& game, const Bridge& bridge) {
    const HANDLE events[]{game.handle.get(), bridge.process.get(), bootstrap.received.get()};
    switch (WaitForMultipleObjects(static_cast<DWORD>(std::size(events)), events, FALSE, 90000)) {
    case WAIT_OBJECT_0: {
        DWORD code{};
        GetExitCodeProcess(game.handle.get(), &code);
        throw Error(L"游戏在读取联机配置前退出（退出码 " + std::to_wstring(code) + L"）。请查看 MelonLoader/Latest.log。");
    }
    case WAIT_OBJECT_0 + 1:
        throw Error(L"本机兼容网关在游戏读取配置前退出。");
    case WAIT_OBJECT_0 + 2:
        return;
    case WAIT_TIMEOUT:
        throw Error(L"游戏在 90 秒内未请求完整联机配置，启动器将结束本次启动。请查看游戏日志。");
    default:
        throw Error(L"无法确认游戏已取得联机配置。" + ErrorText(GetLastError()));
    }
}

void WaitForBridgeState(const fs::path& state, const fs::path& sessions,
                        std::chrono::steady_clock::time_point deadline) {
    bool requested = false;
    // Give a gateway already closing a chance to finish before asking it to stop.
    const auto requestAfter = std::chrono::steady_clock::now() + 500ms;
    while (!BridgeStateAvailable(state)) {
        const auto now = std::chrono::steady_clock::now();
        if (now >= deadline) throw BridgeStateBusy();
        if (!requested && now >= requestAfter && !PreviousGameActive(sessions)) requested = RequestBridgeStop(state);
        std::this_thread::sleep_for(100ms);
    }
}

void RetirePreviousBridges(const fs::path& states, const fs::path& sessions,
                           std::chrono::steady_clock::time_point deadline) {
    constexpr std::wstring_view suffix = L".server.lock";
    std::error_code error;
    for (fs::directory_iterator entry(states, error), end; !error && entry != end; entry.increment(error)) {
        const auto name = entry->path().filename().native();
        if (name.size() != 65 + suffix.size() || name.front() != L'.' || !name.ends_with(suffix)) continue;
        const auto key = name.substr(1, 64);
        if (IsHex(key)) WaitForBridgeState(states / key, sessions, deadline);
    }
    if (error && error != std::errc::no_such_file_or_directory)
        throw Error(L"无法读取本机网关运行目录。");
}

std::wstring BridgeExitMessage(HANDLE process, const Instance& instance) {
    DWORD code = 0;
    const bool haveExitCode = GetExitCodeProcess(process, &code) != 0;
    // The embedded helper maps import failures to 78. Keep third-party stderr out of the UI.
    if (haveExitCode && code == 78) return L"玩家包的兼容组件缺少所需模块。请重新选择完整的 OverField-Server 目录。";
    for (auto port : {instance.dispatchPort, instance.gamePort}) {
        const auto error = LoopbackBindError(port);
        if (error == WSAEACCES || error == WSAEADDRINUSE)
            return PortIssue(port == instance.dispatchPort ? L"派发" : L"游戏", port, error);
    }
    auto codeText = haveExitCode ? L"（退出码 " + std::to_wstring(code) + L"）" : L"";
    return L"兼容网关启动失败" + codeText + L"。请确认玩家包的兼容组件完整，并关闭该游戏的其他启动器。";
}

static std::wstring BridgeTag() {
    std::array<BYTE, 16> nonce{};
    if (BCryptGenRandom(nullptr, nonce.data(), static_cast<ULONG>(nonce.size()), BCRYPT_USE_SYSTEM_PREFERRED_RNG) < 0) {
        throw Error(L"无法生成本机网关会话编号。");
    }
    return Hex(nonce.data(), nonce.size());
}

// Keep the growing embedded script off the 32,767-character Windows command
// line. The isolated interpreter verifies the exact bytes it will execute.
struct GatewayScript {
    fs::path path;
    winrt::file_handle reader;
    std::wstring digest;

    void Prepare(const fs::path& run) {
        const auto data = winrt::to_string(EmbeddedText(IDR_LEGACY_GATEWAY));
        digest = Sha256(reinterpret_cast<const BYTE*>(data.data()), static_cast<DWORD>(data.size()));
        const auto file = run / L"gateway.py";
        WriteAtomically(file, data);
        path = file;
        reader.attach(CreateFileW(file.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                                  FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
        if (!reader) throw Error(L"无法打开本次启动的兼容网关脚本。" + ErrorText(GetLastError()));
    }

    ~GatewayScript() {
        reader.close();
        if (!path.empty()) DeleteFileW(path.c_str());
    }
};

void StartBridge(const Instance& instance, const Realm& realm, const AuthReply& auth,
                 const fs::path& state, const fs::path& relayState, Bridge& bridge, const Http& loopback,
                 const fs::path& assetEntry, const StockBootstrap* bootstrap, ModBroker* modControl) {
    auto listening = Listener(instance.dispatchPort);
    if (listening) throw Error(PortIssue(L"派发", instance.dispatchPort, WSAEADDRINUSE));
    if (Listener(instance.gamePort)) throw Error(PortIssue(L"游戏", instance.gamePort, WSAEADDRINUSE));
    auto python = instance.kit / L"runtime-win64" / L"python.exe";
    if (GetFileAttributesW(python.c_str()) == INVALID_FILE_ATTRIBUTES) {
        throw Error(L"请选择带便携运行时的 OverField-Server 目录。");
    }
    auto tag = BridgeTag();
    auto run = state / L"gateways" / instance.id / tag;
    fs::create_directories(run);
    fs::path certificate;
    if (!realm.pin.empty() || !realm.ca.empty()) {
        if (auth.peer.empty()) throw CertificateError(L"未获得已验证的区服证书。");
        // Reuse the authenticated leaf for the game session, including CA-only realms.
        const auto fingerprint = Sha256(auth.peer.data(), static_cast<DWORD>(auth.peer.size()));
        certificate = run / (L"of-leaf-" + fingerprint + L".pem");
        WriteAtomically(certificate, Pem(auth.peer.data(), static_cast<DWORD>(auth.peer.size())));
    }
    auto environment = PlayerEnvironment(L"OF_");
    const auto host = L"127.0.0.1:" + std::to_wstring(instance.dispatchPort);
    environment[L"OF_BIND"] = L"127.0.0.1";
    environment[L"OF_GAME_HOST"] = L"127.0.0.1";
    environment[L"OF_HTTP_HOSTS"] = L"localhost,127.0.0.1";
    environment[L"OF_HTTP_PORT"] = std::to_wstring(instance.dispatchPort);
    environment[L"OF_GAME_PORT"] = std::to_wstring(instance.gamePort);
    environment[L"OF_DISPATCH_URL"] = L"http://" + host;
    environment[L"OF_LAUNCHER_ASSET_DIR"] = assetEntry.parent_path().native();
    environment[L"OF_PRIVATE_CLIENT_EXE"] = assetEntry.native();
    if (bootstrap && !instance.sourceExe.empty())
        environment[L"OF_LAUNCHER_SOURCE_ASSET_DIR"] = instance.sourceExe.parent_path().native();
    environment[L"OF_NATIVE_SESSION"] = tag;
    environment[L"OF_LAUNCHER_CHANNEL"] = instance.channel;
    if (bootstrap) environment[L"OF_LAUNCHER_BOOTSTRAP"] = bootstrap->name;
    environment[L"OF_ACCOUNT_NATIVE"] = L"1";
    environment[L"OF_REMOTE_ACCOUNT_NATIVE"] = L"1";
    if (realm.plainLan) {
        environment[L"OF_LAUNCHER_LAN_HOST"] = realm.host;
        environment[L"OF_REMOTE_HTTP_PORT"] = std::to_wstring(realm.port);
        environment[L"OF_REMOTE_GAME_PORT"] = std::to_wstring(auth.lanGamePort);
    } else {
        environment[L"OF_PLAYER_REALM_TLS"] = realm.origin;
    }
    if (!certificate.empty()) environment[L"OF_PLAYER_REALM_CA"] = certificate.native();
    if (modControl) modControl->ConfigureBridge(environment);
    auto lease = run / L"game.json";
    auto overlays = ExecutableFolder() / L"stock-client/resources";
    std::error_code error;
    if (!fs::is_regular_file(overlays / L"index.json", error))
        overlays = instance.kit.parent_path() / L"stock-client/resources";
    fs::create_directories(relayState.parent_path());
    GatewayScript script;
    script.Prepare(run);
    constexpr auto loadScript =
        L"import hashlib,sys\n"
        L"with open(sys.argv.pop(1),'rb') as f: source=f.read(1048576)\n"
        L"if hashlib.sha256(source).hexdigest()!=sys.argv.pop(1): sys.exit(78)\n"
        L"exec(compile(source,'legacy_gateway.py','exec'))";
    auto started = StartProcess(python, instance.kit,
        {L"-I", L"-B", L"-c", loadScript, script.path.native(), script.digest, instance.kit.native(), relayState.native(),
         std::to_wstring(GetCurrentProcessId()), lease.native(), overlays.native()}, &environment, CREATE_NO_WINDOW);
    if (modControl) modControl->SetBridge(started.handle.get());
    try {
        auto deadline = std::chrono::steady_clock::now() + 12s;
        while (std::chrono::steady_clock::now() < deadline) {
            if (!Alive(started.handle.get())) {
                if (!BridgeStateAvailable(relayState)) throw BridgeStateBusy();
                throw Error(BridgeExitMessage(started.handle.get(), instance));
            }
            listening = Listener(instance.dispatchPort);
            if (listening && listening != started.pid) throw Error(PortIssue(L"派发", instance.dispatchPort, WSAEADDRINUSE));
            if (listening) {
                try {
                    auto health = loopback.Send(L"/healthz");
                    if (health.status == 200 && Text(health.body, L"nativeSession") == tag) {
                        bridge.process = std::move(started.handle);
                        bridge.pid = started.pid;
                        bridge.state = relayState;
                        bridge.lease = std::move(lease);
                        return;
                    }
                } catch (const TransportUnavailable&) {
                    // The socket can be listening before the HTTP handler is ready.
                }
            }
            std::this_thread::sleep_for(35ms);
        }
        throw Error(L"等待 OF_SF 兼容网关就绪超时。");
    } catch (...) {
        TerminateProcess(started.handle.get(), 1);
        WaitForSingleObject(started.handle.get(), 3000);
        throw;
    }
}

bool IsLanIp(const std::wstring& host) {
    IN_ADDR v4{};
    if (InetPtonW(AF_INET, host.c_str(), &v4) == 1) {
        const auto& bytes = v4.S_un.S_un_b;
        return bytes.s_b1 == 127 || bytes.s_b1 == 10 ||
               (bytes.s_b1 == 172 && bytes.s_b2 >= 16 && bytes.s_b2 <= 31) ||
               (bytes.s_b1 == 192 && bytes.s_b2 == 168) || (bytes.s_b1 == 169 && bytes.s_b2 == 254);
    }
    IN6_ADDR v6{};
    return InetPtonW(AF_INET6, host.c_str(), &v6) == 1 &&
           (IN6_IS_ADDR_LOOPBACK(&v6) || (v6.u.Byte[0] & 0xfe) == 0xfc);
}

bool ClipboardSpace(wchar_t c) {
    return iswspace(c) || c == L'\u00a0' || c == L'\u202f' || c == L'\u3000';
}

std::wstring_view TrimLink(std::wstring_view text) {
    while (!text.empty() && ClipboardSpace(text.front())) text.remove_prefix(1);
    while (!text.empty() && ClipboardSpace(text.back())) text.remove_suffix(1);
    return text;
}

std::wstring_view StripEnvelope(std::wstring_view text) {
    constexpr std::wstring_view pairs[]{L"\"\"", L"''", L"“”", L"‘’", L"「」", L"『』", L"``", L"<>"};
    constexpr std::wstring_view punctuation = L"。，；";
    text = TrimLink(text);
    while (!text.empty()) {
        if (punctuation.find(text.back()) != punctuation.npos) {
            text.remove_suffix(1);
            text = TrimLink(text);
            continue;
        }
        if (text.size() < 2 || std::ranges::none_of(pairs, [&](auto pair) {
                return text.front() == pair.front() && text.back() == pair.back();
            })) break;
        text = TrimLink(text.substr(1, text.size() - 2));
    }
    return text;
}

Realm ParseAddress(std::wstring address, const fs::path& certificate) {
    auto fragment = address.find(L'#');
    std::wstring pin;
    if (fragment != std::wstring::npos) {
        if (!std::wstring_view(address).substr(fragment).starts_with(L"#ofsf=")) throw Error(L"区服邀请格式无效。");
        pin = Lower(address.substr(fragment + 6));
        if (pin.size() != 64 || !IsHex(pin)) throw Error(L"区服邀请指纹无效。");
        address.resize(fragment);
    }
    if (address.empty() || address.size() > 640 || address.find_first_of(L"\\@?%<>\"'`()") != std::wstring::npos ||
        std::ranges::any_of(address, [](wchar_t c) { return c < 32 || ClipboardSpace(c); }))
        throw Error(L"请只粘贴房主给的区服地址或完整邀请。");
    if (address.find(L"://") == std::wstring::npos) address = L"https://" + address;
    URL_COMPONENTS parts{};
    parts.dwStructSize = sizeof(parts);
    parts.dwHostNameLength = static_cast<DWORD>(-1);
    parts.dwUrlPathLength = static_cast<DWORD>(-1);
    if (!WinHttpCrackUrl(address.c_str(), static_cast<DWORD>(address.size()), ICU_REJECT_USERPWD, &parts) ||
        (parts.nScheme != INTERNET_SCHEME_HTTPS && parts.nScheme != INTERNET_SCHEME_HTTP) || !parts.dwHostNameLength || !parts.nPort ||
        (parts.dwUrlPathLength && std::wstring_view(parts.lpszUrlPath, parts.dwUrlPathLength) != L"/")) {
        throw Error(L"区服地址格式有误。请复制完整邀请，或填写 https://主机:端口。");
    }
    const bool plainLan = parts.nScheme == INTERNET_SCHEME_HTTP;
    const size_t start = plainLan ? 7 : 8;
    const auto authority = std::wstring_view(address).substr(start, address.find(L'/', start) - start);
    const auto separator = authority.find(L':', authority.starts_with(L'[') ? authority.find(L']') : 0);
    const bool explicitPort = separator != authority.npos;
    if (explicitPort) {
        const auto digits = authority.substr(separator + 1);
        if (digits.empty() || digits.size() > 5 || !std::ranges::all_of(digits, [](wchar_t c) { return c >= L'0' && c <= L'9'; }) ||
            (digits.size() == 5 && digits > L"65535"))
            throw Error(L"区服端口无效。请使用房主给出的数字端口。");
    }
    unsigned port = explicitPort ? parts.nPort : plainLan ? 18881 : 18443;
    auto host = Lower(std::wstring(parts.lpszHostName, parts.dwHostNameLength));
    if (host.starts_with(L'[') && host.ends_with(L']')) host = host.substr(1, host.size() - 2);
    if (plainLan) {
        if (host == L"localhost") host = L"127.0.0.1";
        if (!IsLanIp(host)) throw Error(L"HTTP 仅支持局域网 IP 或本机地址。公网区服请使用 HTTPS 邀请。");
        if (!pin.empty() || !certificate.empty()) throw Error(L"证书和邀请指纹需要 HTTPS。请使用房主的 HTTPS 邀请。");
    }
    auto origin = (plainLan ? L"http://" : L"https://") +
        (host.find(L':') != std::wstring::npos ? L"[" + host + L"]" : host) + L":" + std::to_wstring(port);
    return {host, port, origin, pin, certificate, plainLan};
}

}

Realm ParseRealm(std::wstring address, const fs::path& certificate) {
    if (address.size() > MaxRealmInput) throw Error(L"区服邀请过长。");
    // Chat clients can insert these formatting marks into URLs when copying a link.
    std::erase_if(address, [](wchar_t c) { return c == L'\u200b' || c == L'\u2060' || c == L'\ufeff'; });
    const auto text = StripEnvelope(address);
    if (text.starts_with(L'[')) {
        for (auto close = text.find(L']'); close != text.npos; close = text.find(L']', close + 1)) {
            auto target = TrimLink(text.substr(close + 1));
            if (!target.starts_with(L'(')) continue;
            if (!target.ends_with(L')')) throw Error(L"区服邀请链接不完整。请复制完整链接。");
            target = StripEnvelope(target.substr(1, target.size() - 2));
            const auto scheme = Lower(std::wstring(target));
            if (!scheme.starts_with(L"https://") && !scheme.starts_with(L"http://"))
                throw Error(L"区服邀请链接需要 HTTPS 或局域网 HTTP 地址。");
            auto realm = ParseAddress(std::wstring(target), certificate);
            const auto label = StripEnvelope(text.substr(1, close - 1));
            // A visible address must describe the same endpoint and trust as the click target.
            if (label.find_first_of(L".:/#@?%\\[]") != label.npos) {
                const auto shown = ParseAddress(std::wstring(label), certificate);
                if (shown.origin != realm.origin || shown.pin != realm.pin)
                    throw Error(L"邀请显示的地址或指纹与链接目标不一致，请向房主索取原邀请。");
            }
            return realm;
        }
    }
    return ParseAddress(std::wstring(text), certificate);
}

Environment PlayerEnvironment(std::wstring_view excluded) {
    auto env = InheritedEnvironment(excluded);
    for (auto it = env.begin(); it != env.end();) {
        const auto name = Lower(it->first);
        if (name.starts_with(L"ofsf_") || name.starts_with(L"of_admin_") ||
            name == L"pgpassword" || name == L"pgpassfile") it = env.erase(it);
        else ++it;
    }
    return env;
}

LaunchPath ClientLaunchPath(const Instance& instance) {
    if (IsStockClient(instance)) return LaunchPath::Stock;
    return instance.kit.empty() ? LaunchPath::Native : LaunchPath::Gateway;
}

void ValidateOnlineLaunch(const Instance& instance) {
    if (NeedsPlayerLink(instance)) throw Error(L"请先在首页关联这个游戏的联机玩家包。");
    if (instance.kit.empty()) return;
    if (!instance.dispatchPort || !instance.gamePort || instance.dispatchPort == instance.gamePort ||
        instance.dispatchPort > 65535 || instance.gamePort > 65535 ||
        (instance.channel != L"taptap" && instance.channel != L"bilibili")) {
        throw Error(L"请在客户端配置中选择兼容组件、游戏接入方式和两个不同端口。");
    }
}

static std::wstring PrepareBridge(Instance& instance, const Realm& realm, const AuthReply& auth,
                                  const fs::path& state, Bridge& bridge, LaunchBridge& launchBridge,
                                  const fs::path& assetEntry, const StockBootstrap* bootstrap, const ProgressSink& progress,
                                  ModBroker* modControl) {
    const auto origin = winrt::to_string(realm.origin);
    const auto realmKey = Sha256(reinterpret_cast<const BYTE*>(origin.data()), static_cast<DWORD>(origin.size()));
    const auto relayState = state / L"realm-state" / instance.id / realmKey;
    const auto sessions = state / L"gateways" / instance.id;
    const auto restartDeadline = std::chrono::steady_clock::now() + 8s;
    if (Alive(bridge.process.get()))
        WaitForBridgeState(bridge.state, bridge.lease.parent_path().parent_path(), restartDeadline);
    // Retire this client's earlier gateways before testing ports or updating the route.
    RetirePreviousBridges(relayState.parent_path(), sessions, restartDeadline);
    Realm local{L"127.0.0.1", instance.dispatchPort, L"", L"", {}};
    auto loopback = [&] {
        for (unsigned attempt = 0;; ++attempt) {
            WaitForBridgeState(relayState, sessions, restartDeadline);
            ResolveGatewayPorts(instance);
            local.port = instance.dispatchPort;
            try {
                StartBridge(instance, realm, auth, state, relayState, bridge, Http(local, true, 1000), assetEntry, bootstrap,
                            modControl);
                launchBridge.pending = &bridge;
                return Http(local, true, 30000);
            } catch (const BridgeStateBusy&) {
                if (attempt >= 2 || std::chrono::steady_clock::now() >= restartDeadline) throw;
            } catch (const Error&) {
                // A competing process can bind between releasing our reservations and the Python bind.
                // Only retry a port collision, before sending any account ticket.
                const auto collision = [](unsigned port) {
                    const auto e = LoopbackBindError(port);
                    return e == WSAEACCES || e == WSAEADDRINUSE;
                };
                if (attempt >= 2 || instance.portMode != PortMode::Package ||
                    (!collision(instance.dispatchPort) && !collision(instance.gamePort))) throw;
            }
        }
    }();
    auto resources = loopback.Send(L"/dispatch/region_info", JsonObject());
    if (Text(resources.body, L"error") == L"client_manifest_unavailable") {
        throw Error(L"找不到游戏可用的资源清单。请在设置中选择完整的原版安装或联机分支。");
    }
    if (resources.status != 200 || !resources.body.GetNamedBoolean(L"is_server_open", false) ||
        Text(resources.body, L"gate_tcp_ip") != L"127.0.0.1" ||
        resources.body.GetNamedNumber(L"gate_tcp_port", 0) != instance.gamePort) {
        throw Error(L"兼容网关未返回可用的游戏派发信息。");
    }
    auto update = loopback.Send(L"/dispatch/client_hot_update", JsonObject());
    const auto version = Text(resources.body, L"currentVersion");
    const auto localOrigin = L"http://127.0.0.1:" + std::to_wstring(instance.dispatchPort);
    const auto resourceOrigin = localOrigin + L"/Resources";
    const auto resourceUrl = Text(update.body, L"hotOssUrl");
    if (update.status != 200 || !update.body.GetNamedBoolean(L"status", false) || version.empty() ||
        Text(update.body, L"currentVersion") != version ||
        (resourceUrl != resourceOrigin && !resourceUrl.starts_with(resourceOrigin + L"/pinned/"))) {
        throw Error(L"兼容网关的更新配置与游戏派发信息不一致。请重新启动游戏。");
    }
    constexpr auto prefix = L"PackageManifest_DefaultPackage";
    const auto safeLabel = [](std::wstring_view label) {
        return !label.empty() && label.size() <= 96 && label != L"." && label != L".." &&
            std::ranges::all_of(label, [](wchar_t c) {
                return (c >= L'a' && c <= L'z') || (c >= L'A' && c <= L'Z') || (c >= L'0' && c <= L'9') ||
                       c == L'-' || c == L'_' || c == L'.';
            });
    };
    // Native build stamps and community build names can themselves contain underscores.
    // The gateway pins the exact build and resource label after testing both files.
    const auto build = Text(update.body, L"ofLauncherBuild");
    const auto patch = Text(update.body, L"ofLauncherPatch");
    const auto mount = resourceUrl.substr(localOrigin.size());
    if (!safeLabel(build) || !safeLabel(patch) || version != build + L"_" + patch ||
        (mount != L"/Resources" && !safeLabel(mount.substr(std::wstring_view(L"/Resources/pinned/").size()))))
        throw Error(L"兼容网关返回的游戏资源版本或目录无效。");
    const auto path = mount + L"/" + build + L"/" + prefix;
    std::string advertised;
    const auto labelReply = loopback.Receive((path + L".version").c_str(), nullptr, false, 96, 10s,
                                             [&](std::string_view chunk) { advertised.append(chunk); });
    if (labelReply.status != 200 || advertised != winrt::to_string(patch))
        throw Error(L"本机资源地址未返回派发所选的版本。请检查游戏安装目录。");
    for (auto suffix : {L".hash", L".bytes"}) {
        const auto file = loopback.Receive((path + L"_" + patch + suffix).c_str(), nullptr, true, 0, 10s, {});
        if (file.status != 200 || !file.length)
            throw Error(L"本机资源地址无法读取游戏资源清单 " + std::wstring(suffix) + L"。请检查游戏安装目录。");
    }
    if (!Alive(bridge.process.get()) || Listener(instance.dispatchPort) != bridge.pid) {
        throw Error(L"本机网关在登录交接前退出。");
    }
    JsonObject request;
    SetText(request, L"slot", auth.slot);
    SetText(request, L"ticket", auth.ticket);
    ReportStage(progress, LaunchStage::RequestTicket);
    // The bundled relay gives its upstream capability lookup and ticket exchange 55 seconds.
    auto response = Http(local, true, 65000).Send(L"/local/v1/accounts/prepare", request);
    auto pending = Text(response.body, L"pending");
    if (response.status != 200 || !response.body.GetNamedBoolean(L"ok", false) ||
        (response.body.HasKey(L"slot") && Text(response.body, L"slot") != auth.slot) ||
        (!IsToken(pending, L"ofh_", 43) && !IsToken(pending, L"oft_", 43))) {
        throw Error(L"区服未签发游戏启动票据，请重新登录。");
    }
    return pending;
}

DWORD LaunchOnline(Instance instance, const Realm& realm, const AuthReply& auth,
                   const fs::path& state, Bridge& bridge, const ProgressSink& progress) {
    ValidateOnlineLaunch(instance);
    if (IsStockClient(instance)) throw Error(L"请先准备原版客户端。");
    if (auth.ticket.empty() || auth.firstProfile) throw Error(L"请完成区服登录后再启动。");
    if (realm.plainLan && !auth.lanGamePort) throw Error(L"该局域网区服未提供游戏端口。请核对地址或使用房主的 HTTPS 邀请。");
    if (Alive(bridge.game.get())) throw Error(L"该联机实例仍在运行。");
    const bool direct = instance.kit.empty();
    if (!direct) ReportStage(progress, LaunchStage::PrepareBridge);
    const bool prepared = !direct && IsPreparedStockClient(instance);
    const bool stock = prepared || (!direct && HasStockRoute(instance));
    if (prepared) RepairStockRuntime(instance);
    if (!direct) EnsureBilibiliProxy(instance);
    if (stock) {
        if (instance.runtime.empty()) instance.runtime = StockClientRuntime(instance.kit);
        CheckStockRuntime(instance);
    }
    const auto launch = PrepareClientPath(instance, state, stock);
    auto environment = PlayerEnvironment(L"OF_SF_");
    environment.erase(L"OF_LOCAL_GAME_PORT");
    const auto launchLock = direct ? winrt::file_handle{} : LockGatewayLaunch(state, instance.id);
    LaunchBridge launchBridge;
    std::optional<StockBootstrap> bootstrap;
    if (prepared) bootstrap.emplace(BridgeTag());
    std::shared_ptr<ModBroker> modControl;
    const auto mod = instance.managedModEnvironment.find(L"OFSF_MANAGED_MODULE");
    if (!direct && mod != instance.managedModEnvironment.end()) {
        try {
            modControl = std::make_shared<ModBroker>([realm, framed = auth.framed, slot = auth.slot, module = mod->second]
                                                   (std::wstring_view resume, bool revoke) {
                return RequestModRole(realm, framed, slot, module, resume, revoke);
            });
        } catch (...) {
            // Managed files still load when the optional local role interface cannot start.
        }
    }
    if (direct) {
        JsonObject request;
        SetText(request, L"slot", auth.slot);
        SetText(request, L"ticket", auth.ticket);
        constexpr auto launchPath = L"/local/v1/accounts/launch";
        ReportStage(progress, LaunchStage::RequestTicket);
        const auto reply = auth.framed ? FramedAccount(realm, launchPath, request) : Http(realm).Send(launchPath, request);
        auto ticket = Text(reply.body, L"ticket");
        auto resume = Text(reply.body, L"resume");
        if (reply.status != 200 || Text(reply.body, L"realm") != L"overfield-local-v1" ||
            Text(reply.body, L"slot") != auth.slot || !IsToken(ticket, L"oft_", 43) ||
            (!resume.empty() && !IsToken(resume, L"ofr_", 43))) {
            throw Error(L"区服未签发有效的游戏票，请重新登录。");
        }
        environment[L"OF_SF_REALM"] = realm.origin;
        environment[L"OF_SF_TICKET"] = std::move(ticket);
        if (realm.plainLan) {
            environment[L"OF_SF_GAME_HOST"] = realm.host;
            environment[L"OF_SF_GAME_PORT"] = std::to_wstring(auth.lanGamePort);
        }
        if (!resume.empty()) environment[L"OF_SF_RESUME"] = std::move(resume);
        if (!realm.pin.empty()) environment[L"OF_SF_CERT_SHA256"] = realm.pin;
        if (!realm.ca.empty()) environment[L"OF_SF_CA"] = realm.ca.native();
    } else {
        environment[L"OF_SF_TICKET"] = PrepareBridge(instance, realm, auth, state, bridge, launchBridge,
                                                     launch.exe, bootstrap ? &*bootstrap : nullptr, progress, modControl.get());
        // The optional PrivateServer mod uses this pair to defer login and routing to the launcher.
        environment[L"OF_LOCAL_GAME_PORT"] = std::to_wstring(instance.gamePort);
        environment[L"OF_SF_REALM_URL"] = realm.origin;
        if (stock) {
            environment[L"OF_SF_DISPATCH_URL"] = L"http://127.0.0.1:" + std::to_wstring(instance.dispatchPort);
            if (!auth.dailyPlazaChannels.empty())
                environment[L"OF_SF_DAILY_PLAZA"] = auth.dailyPlazaChannels;
            if (prepared && instance.hideGuides) environment[L"OF_SF_HIDE_GUIDES"] = L"1";
        }
        environment[L"NO_PROXY"] = L"127.0.0.1,localhost,::1";
    }
    environment[L"OF_SF_SLOT"] = auth.slot;
    environment[L"OF_SF_NICKNAME"] = auth.nickname;
    environment[L"OF_SF_CHANNEL"] = instance.channel;
    if (!instance.managedModEnvironment.empty()) {
        environment[L"OFSF_MANAGED_RELEASE_ROOT"] = launch.exe.parent_path().native();
        for (const auto& [name, value] : instance.managedModEnvironment) environment[name] = value;
    }
    if (modControl) modControl->ConfigureGame(environment);
    if (!instance.runtime.empty()) {
        environment[L"DOTNET_ROOT"] = instance.runtime.native();
        environment[L"DOTNET_ROOT_X64"] = instance.runtime.native();
        environment[L"PATH"] = instance.runtime.native() + L";" + environment[L"PATH"];
    }
    ReportStage(progress, LaunchStage::StartGame);
    // Arm only after the launcher's own configuration checks and ticket request finished.
    if (bootstrap && !SetEvent(bootstrap->armed.get())) throw Error(L"无法开始等待游戏读取联机配置。");
    auto started = StartGame(launch, &environment);
    if (modControl) modControl->SetGame(started.handle.get());
    try {
        if (!direct) {
            const auto created = ProcessCreationTime(started.handle.get());
            if (created.empty()) throw Error(L"无法记录本次游戏进程，兼容网关无法跟随游戏退出。");
            JsonObject lease;
            lease.SetNamedValue(L"pid", JsonValue::CreateNumberValue(started.pid));
            SetText(lease, L"created", created);
            WriteAtomically(bridge.lease, winrt::to_string(lease.Stringify()));
        }
        if (bootstrap) {
            ReportStage(progress, LaunchStage::WaitForConfig);
            WaitForStockBootstrap(*bootstrap, started, bridge);
        }
    } catch (...) {
        if (Alive(started.handle.get())) {
            TerminateProcess(started.handle.get(), 1);
            WaitForSingleObject(started.handle.get(), 2000);
        }
        if (!direct && !Alive(started.handle.get())) {
            std::error_code ignored;
            fs::remove(bridge.lease, ignored);
        }
        throw;
    }
    launchBridge.pending = nullptr;
    bridge.game = std::move(started.handle);
    bridge.modControl = std::move(modControl);
    ReportStage(progress, LaunchStage::GameStarted);
    return started.pid;
}
}
