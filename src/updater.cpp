#include "updater.h"
#include "resource.h"
#include "version.h"

#include <bcrypt.h>
#include <softpub.h>
#include <winhttp.h>
#include <wintrust.h>
#include <algorithm>
#include <array>
#include <bit>
#include <functional>
#include <memory>
#include <span>

namespace of {
namespace {
// Keep the original feed readable by releases that require a three-part version.
constexpr wchar_t channel[] = L"https://github.com/YCLiuge/OF_SF_Launcher/releases/download/launcher-cpp-stable/of-launcher-win-x64-v2.json";
constexpr DWORD manifestLimit = 16 * 1024;
constexpr DWORD binaryLimit = 32 * 1024 * 1024;
using Version = std::array<WORD, 4>;
using Internet = std::unique_ptr<void, decltype(&WinHttpCloseHandle)>;
using Sink = std::function<void(std::span<const BYTE>)>;

std::wstring Variable(const wchar_t* key) {
    DWORD length = GetEnvironmentVariableW(key, nullptr, 0);
    if (!length) return {};
    std::wstring value(length, L'\0');
    auto copied = GetEnvironmentVariableW(key, value.data(), length);
    if (copied >= length) throw Error(L"更新设置读取失败。");
    value.resize(copied);
    return value;
}

Version ParseVersion(std::wstring_view text) {
    Version version{};
    for (size_t i = 0; i < version.size(); ++i) {
        auto dot = text.find(L'.');
        auto part = text.substr(0, dot);
        if (part.empty() || part.size() > 5 || (part.size() > 1 && part[0] == L'0') ||
            (i < 2 && dot == text.npos) || (i == version.size() - 1 && dot != text.npos)) {
            throw Error(L"更新版本格式无效。");
        }
        unsigned number = 0;
        for (auto ch : part) {
            if (ch < L'0' || ch > L'9') throw Error(L"更新版本格式无效。");
            number = number * 10 + unsigned(ch - L'0');
        }
        if (number > 65535) throw Error(L"更新版本超出范围。");
        version[i] = static_cast<WORD>(number);
        if (dot == text.npos) break;
        text.remove_prefix(dot + 1);
    }
    return version;
}

bool LocalFeed(const std::wstring& value) {
    return value.size() > 3 && iswalpha(value[0]) && value[1] == L':' &&
           (value[2] == L'\\' || value[2] == L'/');
}

URL_COMPONENTS Https(const std::wstring& url) {
    URL_COMPONENTS parts{sizeof(parts)};
    parts.dwHostNameLength = parts.dwUrlPathLength = parts.dwExtraInfoLength = static_cast<DWORD>(-1);
    if (url.size() > 8192 || !url.starts_with(L"https://") || url.find_first_of(L"#\\") != url.npos ||
        std::ranges::any_of(url, [](wchar_t c) { return c <= 32 || c == 127; }) ||
        !WinHttpCrackUrl(url.c_str(), 0, ICU_REJECT_USERPWD, &parts) ||
        parts.nScheme != INTERNET_SCHEME_HTTPS || !parts.dwHostNameLength) throw Error(L"更新源必须是有效的 HTTPS 地址。");
    return parts;
}

void CheckStop(std::stop_token stop) {
    if (stop.stop_requested()) throw Error(L"更新已取消。");
}

void Receive(const std::wstring& source, DWORD limit, const Sink& consume, std::stop_token stop) {
    CheckStop(stop);
    std::array<BYTE, 64 * 1024> bytes;
    DWORD total = 0;
    auto accept = [&](DWORD count) {
        CheckStop(stop);
        if (count > limit - total) throw Error(L"更新数据超过大小限制。");
        total += count;
        consume({bytes.data(), count});
    };
    if (LocalFeed(source)) {
        winrt::file_handle file(CreateFileW(source.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                                            OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr));
        if (!file) throw Error(L"无法打开本地更新源。");
        for (;;) {
            DWORD count = 0;
            if (!ReadFile(file.get(), bytes.data(), static_cast<DWORD>(bytes.size()), &count, nullptr)) throw Error(L"无法读取更新文件。");
            if (!count) break;
            accept(count);
        }
        return;
    }

    auto url = Https(source);
    Internet session(WinHttpOpen(L"OFLauncher/" OF_VERSION_WTEXT, WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
                                 WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0), WinHttpCloseHandle);
    if (!session || !WinHttpSetTimeouts(session.get(), 4000, 5000, 5000, 8000)) throw Error(L"无法初始化更新连接。");
    std::wstring host(url.lpszHostName, url.dwHostNameLength);
    Internet connection(WinHttpConnect(session.get(), host.c_str(), url.nPort, 0), WinHttpCloseHandle);
    if (!connection) throw Error(L"无法连接更新源。");
    std::wstring path = url.dwUrlPathLength ? std::wstring(url.lpszUrlPath, url.dwUrlPathLength) : L"/";
    if (url.dwExtraInfoLength) path.append(url.lpszExtraInfo, url.dwExtraInfoLength);
    Internet request(WinHttpOpenRequest(connection.get(), L"GET", path.c_str(), nullptr, WINHTTP_NO_REFERER,
                                        WINHTTP_DEFAULT_ACCEPT_TYPES, WINHTTP_FLAG_SECURE | WINHTTP_FLAG_REFRESH), WinHttpCloseHandle);
    DWORD policy = WINHTTP_OPTION_REDIRECT_POLICY_DISALLOW_HTTPS_TO_HTTP;
    DWORD disabled = WINHTTP_DISABLE_COOKIES | WINHTTP_DISABLE_AUTHENTICATION;
    DWORD redirects = 5;
    if (!request || !WinHttpSetOption(request.get(), WINHTTP_OPTION_REDIRECT_POLICY, &policy, sizeof(policy)) ||
        !WinHttpSetOption(request.get(), WINHTTP_OPTION_MAX_HTTP_AUTOMATIC_REDIRECTS, &redirects, sizeof(redirects)) ||
        !WinHttpSetOption(request.get(), WINHTTP_OPTION_DISABLE_FEATURE, &disabled, sizeof(disabled))) throw Error(L"无法设置更新连接。");
    if (!WinHttpSendRequest(request.get(), WINHTTP_NO_ADDITIONAL_HEADERS, 0, WINHTTP_NO_REQUEST_DATA, 0, 0, 0) ||
        !WinHttpReceiveResponse(request.get(), nullptr)) throw Error(L"无法连接更新源。");
    DWORD status = 0, size = sizeof(status);
    if (!WinHttpQueryHeaders(request.get(), WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                             nullptr, &status, &size, nullptr) || status != 200) {
        throw Error(status == 404 ? L"此渠道暂未发布启动器更新清单或安装包。" : L"更新源没有返回可用的文件。");
    }
    const auto began = GetTickCount64();
    for (;;) {
        DWORD count = 0;
        if (GetTickCount64() - began > 180000 ||
            !WinHttpReadData(request.get(), bytes.data(), static_cast<DWORD>(bytes.size()), &count)) throw Error(L"更新传输中断。");
        if (!count) break;
        accept(count);
    }
}

LauncherUpdate DecodeManifest(const JsonObject& doc, const std::wstring& source) {
    if (doc.GetNamedNumber(L"schema", 0) != 1 || Text(doc, L"product") != L"OFLauncher-win-x64") throw Error(L"更新清单与当前启动器不匹配。");
    auto version = Text(doc, L"version");
    ParseVersion(version);
    auto size = doc.GetNamedNumber(L"size", 0);
    auto sha = Text(doc, L"sha256");
    if (!(size >= 1 && size <= binaryLimit) || size != static_cast<DWORD>(size) ||
        sha.size() != 64 || !std::ranges::all_of(sha, [](wchar_t c) {
            return (c >= L'0' && c <= L'9') || (c >= L'a' && c <= L'f') || (c >= L'A' && c <= L'F');
        })) throw Error(L"更新清单缺少有效的大小或 SHA-256。");
    auto url = Text(doc, L"url");
    if (url == L"OFLauncher.exe") {
        if (LocalFeed(source)) url = (fs::path(source).parent_path() / url).native();
        else {
            auto base = source.substr(0, source.find(L'?'));
            auto slash = base.find_last_of(L'/');
            url = (slash < 8 ? base + L"/" : base.substr(0, slash + 1)) + url;
            Https(url);
        }
    } else Https(url);
    return {version, url, sha, static_cast<DWORD>(size)};
}

class Digest {
    BCRYPT_HASH_HANDLE hash_ = nullptr;
public:
    Digest() {
        if (BCryptCreateHash(BCRYPT_SHA256_ALG_HANDLE, &hash_, nullptr, 0, nullptr, 0, 0) < 0) throw Error(L"无法初始化更新校验。");
    }
    Digest(const Digest&) = delete;
    ~Digest() { BCryptDestroyHash(hash_); }
    void Add(std::span<const BYTE> data) {
        if (BCryptHashData(hash_, const_cast<BYTE*>(data.data()), static_cast<ULONG>(data.size()), 0) < 0) throw Error(L"更新校验失败。");
    }
    std::wstring Finish() {
        std::array<BYTE, 32> data{};
        if (BCryptFinishHash(hash_, data.data(), static_cast<ULONG>(data.size()), 0) < 0) throw Error(L"更新校验失败。");
        constexpr wchar_t digits[] = L"0123456789abcdef";
        std::wstring out;
        for (BYTE byte : data) { out.push_back(digits[byte >> 4]); out.push_back(digits[byte & 15]); }
        return out;
    }
};

void CheckUpdateBytes(HANDLE file, const LauncherUpdate& release) {
    Digest digest;
    std::array<BYTE, 64 * 1024> bytes;
    DWORD size = 0;
    for (;;) {
        DWORD count{};
        if (!ReadFile(file, bytes.data(), static_cast<DWORD>(bytes.size()), &count, nullptr) ||
            count > release.size - size) throw Error(L"无法验证更新包内容。");
        if (!count) break;
        size += count;
        digest.Add({bytes.data(), count});
    }
    if (size != release.size || _wcsicmp(digest.Finish().c_str(), release.sha256.c_str()) != 0)
        throw Error(L"更新包校验失败，已保留当前版本。");
}

using SigningCertificate = std::unique_ptr<const CERT_CONTEXT, decltype(&CertFreeCertificateContext)>;

SigningCertificate TrustedSigner(const fs::path& path) {
    WINTRUST_FILE_INFO file{sizeof(file)};
    file.pcwszFilePath = path.c_str();
    WINTRUST_DATA trust{sizeof(trust)};
    GUID policy = WINTRUST_ACTION_GENERIC_VERIFY_V2;
    trust.dwUIChoice = WTD_UI_NONE;
    trust.fdwRevocationChecks = WTD_REVOKE_WHOLECHAIN;
    trust.dwUnionChoice = WTD_CHOICE_FILE;
    trust.pFile = &file;
    trust.dwStateAction = WTD_STATEACTION_VERIFY;
    trust.dwProvFlags = WTD_REVOCATION_CHECK_CHAIN_EXCLUDE_ROOT;
    const auto status = WinVerifyTrust(nullptr, &policy, &trust);
    SigningCertificate certificate(nullptr, CertFreeCertificateContext);
    if (status == ERROR_SUCCESS) {
        auto* data = WTHelperProvDataFromStateData(trust.hWVTStateData);
        auto* signer = data ? WTHelperGetProvSignerFromChain(data, 0, FALSE, 0) : nullptr;
        if (signer && signer->csCertChain && signer->pasCertChain && signer->pasCertChain[0].pCert)
            certificate.reset(CertDuplicateCertificateContext(signer->pasCertChain[0].pCert));
    }
    trust.dwStateAction = WTD_STATEACTION_CLOSE;
    WinVerifyTrust(nullptr, &policy, &trust);
    if (status != TRUST_E_NOSIGNATURE && !certificate) throw Error(L"无法验证启动器的 Windows 代码签名。");
    return certificate;
}

void CheckUpdatePublisher(const fs::path& installed, const fs::path& candidate) {
    const auto current = TrustedSigner(installed);
    const auto next = TrustedSigner(candidate);
    if (current && (!next || !CertComparePublicKeyInfo(X509_ASN_ENCODING,
            &current->pCertInfo->SubjectPublicKeyInfo, &next->pCertInfo->SubjectPublicKeyInfo))) {
        throw Error(L"更新文件的签名与当前启动器不一致。请使用发布者提供的完整发行包。");
    }
}

void CheckImage(const fs::path& file, const Version& version) {
    winrt::file_handle image(CreateFileW(file.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr));
    IMAGE_DOS_HEADER dos{};
    DWORD read = 0, signature = 0, unused = 0;
    IMAGE_FILE_HEADER header{};
    if (!image || !ReadFile(image.get(), &dos, sizeof(dos), &read, nullptr) || read != sizeof(dos) ||
        dos.e_magic != IMAGE_DOS_SIGNATURE || dos.e_lfanew < LONG(sizeof(dos)) ||
        SetFilePointer(image.get(), dos.e_lfanew, nullptr, FILE_BEGIN) == INVALID_SET_FILE_POINTER ||
        !ReadFile(image.get(), &signature, sizeof(signature), &read, nullptr) || read != sizeof(signature) ||
        signature != IMAGE_NT_SIGNATURE || !ReadFile(image.get(), &header, sizeof(header), &read, nullptr) ||
        read != sizeof(header) || header.Machine != IMAGE_FILE_MACHINE_AMD64 ||
        !(header.Characteristics & IMAGE_FILE_EXECUTABLE_IMAGE) || (header.Characteristics & IMAGE_FILE_DLL)) {
        throw Error(L"更新文件不是有效的 x64 启动器。");
    }
    // MelonLoader can supply its own version.dll beside the launcher in a game directory.
    const std::unique_ptr<std::remove_pointer_t<HMODULE>, decltype(&FreeLibrary)> versions(
        LoadLibraryExW(L"version.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32), FreeLibrary);
    if (!versions) throw Error(L"无法加载 Windows 版本检查组件。");
    const auto sizeOfInfo = std::bit_cast<decltype(&GetFileVersionInfoSizeW)>(
        GetProcAddress(versions.get(), "GetFileVersionInfoSizeW"));
    const auto getInfo = std::bit_cast<decltype(&GetFileVersionInfoW)>(
        GetProcAddress(versions.get(), "GetFileVersionInfoW"));
    const auto queryValue = std::bit_cast<decltype(&VerQueryValueW)>(
        GetProcAddress(versions.get(), "VerQueryValueW"));
    if (!sizeOfInfo || !getInfo || !queryValue) throw Error(L"无法读取 Windows 版本检查接口。");
    auto n = sizeOfInfo(file.c_str(), &unused);
    if (!n || n > 1024 * 1024) throw Error(L"更新文件缺少有效的启动器版本信息。");
    std::vector<BYTE> info(n);
    VS_FIXEDFILEINFO* fixed = nullptr;
    UINT length = 0;
    if (!getInfo(file.c_str(), 0, n, info.data()) ||
        !queryValue(info.data(), L"\\", reinterpret_cast<void**>(&fixed), &length) ||
        length < sizeof(*fixed) || fixed->dwSignature != VS_FFI_SIGNATURE || fixed->dwFileType != VFT_APP ||
        fixed->dwFileVersionMS != (DWORD(version[0]) << 16 | DWORD(version[1])) ||
        fixed->dwFileVersionLS != (DWORD(version[2]) << 16 | DWORD(version[3]))) throw Error(L"更新文件版本与清单不一致。");
    if (fixed->dwFileFlags & VS_FF_PRIVATEBUILD) throw Error(L"此文件是内部测试构建。");
    wchar_t* product = nullptr;
    if (!queryValue(info.data(), L"\\StringFileInfo\\080404b0\\ProductName", reinterpret_cast<void**>(&product), &length) ||
        !length || wcscmp(product, L"OF Launcher") != 0) throw Error(L"更新文件不是 OF Launcher。");
}

fs::path CurrentExecutable() {
    std::wstring path(32768, L'\0');
    DWORD length = GetModuleFileNameW(nullptr, path.data(), static_cast<DWORD>(path.size()));
    if (!length || length >= path.size()) throw Error(L"无法定位当前启动器。");
    path.resize(length);
    return path;
}
}

std::optional<LauncherUpdate> CheckLauncherUpdate(std::stop_token stop) {
    auto source = Variable(L"OF_LAUNCHER_UPDATE_FEED");
    if (source.empty()) source = channel;
    std::string bytes;
    Receive(source, manifestLimit, [&](auto chunk) { bytes.append(reinterpret_cast<const char*>(chunk.data()), chunk.size()); }, stop);
    std::string_view json(bytes);
    if (json.starts_with("\xEF\xBB\xBF")) json.remove_prefix(3);
    JsonObject doc{nullptr};
    if (!JsonObject::TryParse(winrt::to_hstring(json), doc)) throw Error(L"无法识别启动器更新清单。");
    auto release = DecodeManifest(doc, source);
    constexpr Version installed{OF_VERSION_MAJOR, OF_VERSION_MINOR, OF_VERSION_PATCH, OF_VERSION_REVISION};
    if (ParseVersion(release.version) <= installed) return {};
    return release;
}

void InstallLauncherUpdate(const LauncherUpdate& release, std::stop_token stop) {
    const auto target = CurrentExecutable();
    const auto id = NewId();
    const auto stage = target.parent_path() / (L".of-update-" + id + L".exe");
    bool created = false;
    try {
        winrt::file_handle file(CreateFileW(stage.c_str(), GENERIC_WRITE, FILE_SHARE_READ, nullptr, CREATE_NEW,
                                           FILE_ATTRIBUTE_NORMAL, nullptr));
        if (!file) throw Error(L"当前启动器目录不可写。请将启动器移到可写目录后再更新。");
        created = true;
        Receive(release.url, release.size, [&](auto chunk) {
            DWORD written = 0;
            const auto length = static_cast<DWORD>(chunk.size());
            if (!WriteFile(file.get(), chunk.data(), length, &written, nullptr) || written != length) throw Error(L"无法保存更新文件。");
        }, stop);
        if (!FlushFileBuffers(file.get())) throw Error(L"无法保存更新文件。");
        file.close();
        winrt::file_handle candidate(CreateFileW(stage.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                                                OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr));
        if (!candidate) throw Error(L"无法打开更新包进行校验。");
        CheckUpdateBytes(candidate.get(), release);
        CheckImage(stage, ParseVersion(release.version));
        CheckUpdatePublisher(target, stage);
        CheckStop(stop);

        const auto readyName = L"Local\\OFLauncher.Update." + id;
        winrt::handle ready(CreateEventW(nullptr, TRUE, FALSE, readyName.c_str()));
        if (!ready || GetLastError() == ERROR_ALREADY_EXISTS) throw Error(L"无法准备更新交接。");
        auto env = InheritedEnvironment(L"OF_UPDATE_");
        env[L"OF_UPDATE_READY"] = readyName;
        env[L"OF_UPDATE_TARGET"] = target.native();
        env[L"OF_UPDATE_STAGE"] = stage.native();
        env[L"OF_UPDATE_SHA256"] = release.sha256;
        env[L"OF_UPDATE_PARENT"] = std::to_wstring(GetCurrentProcessId());
        auto args = SplitArguments(GetCommandLineW());
        if (!args.empty()) args.erase(args.begin());
        env[L"OF_UPDATE_ARGS"] = JoinArguments(args);
        const auto process = StartProcess(SystemPowerShell(), fs::current_path(),
                                          PowerShellCommand(EmbeddedText(IDR_APPLY_UPDATE)), &env, CREATE_NO_WINDOW);
        HANDLE signals[]{ready.get(), process.handle.get()};
        const auto wait = WaitForMultipleObjects(2, signals, FALSE, 15000);
        if (wait != WAIT_OBJECT_0) throw Error(L"系统未能接管更新，当前版本仍可使用。");
    } catch (...) {
        if (created) DeleteFileW(stage.c_str());
        throw;
    }
}

void ConfirmLauncherUpdate() {
    auto name = Variable(L"OF_UPDATE_CONFIRM");
    SetEnvironmentVariableW(L"OF_UPDATE_CONFIRM", nullptr);
    if (name.starts_with(L"Local\\OFLauncher.Confirm.")) {
        winrt::handle event(OpenEventW(EVENT_MODIFY_STATE, FALSE, name.c_str()));
        if (event) SetEvent(event.get());
    }
    if (Variable(L"OF_UPDATE_ROLLED_BACK") == L"1") {
        SetEnvironmentVariableW(L"OF_UPDATE_ROLLED_BACK", nullptr);
        MessageBoxW(nullptr, L"未能启动更新版本，已保留原启动器。", L"OF Launcher", MB_OK | MB_ICONINFORMATION);
    }
}
}
