#include "mod_content.h"
#include "realm_session.h"

#include <algorithm>
#include <array>
#include <bcrypt.h>
#include <chrono>
#include <set>

namespace of {
namespace {
constexpr size_t manifestLimit = 256 * 1024;
constexpr size_t objectLimit = 512 * 1024 * 1024;
using Digest = std::array<BYTE, 32>;

void CheckCrypto(NTSTATUS status) {
    if (status < 0) throw Error(L"无法验证区服 Mod 发布的完整性。");
}

struct Algorithm {
    BCRYPT_ALG_HANDLE handle = nullptr;
    explicit Algorithm(LPCWSTR type) { CheckCrypto(BCryptOpenAlgorithmProvider(&handle, type, nullptr, 0)); }
    ~Algorithm() { BCryptCloseAlgorithmProvider(handle, 0); }
    Algorithm(const Algorithm&) = delete;
    Algorithm& operator=(const Algorithm&) = delete;
};

struct Hash {
    Algorithm algorithm{BCRYPT_SHA256_ALGORITHM};
    BCRYPT_HASH_HANDLE handle = nullptr;
    Hash() { CheckCrypto(BCryptCreateHash(algorithm.handle, &handle, nullptr, 0, nullptr, 0, 0)); }
    ~Hash() { BCryptDestroyHash(handle); }
    Hash(const Hash&) = delete;
    Hash& operator=(const Hash&) = delete;

    void Add(std::string_view bytes) {
        CheckCrypto(BCryptHashData(handle, reinterpret_cast<BYTE*>(const_cast<char*>(bytes.data())),
                                  static_cast<ULONG>(bytes.size()), 0));
    }
    Digest Finish() {
        Digest bytes{};
        CheckCrypto(BCryptFinishHash(handle, bytes.data(), static_cast<ULONG>(bytes.size()), 0));
        return bytes;
    }
};

Digest Sha(std::string_view bytes) {
    Hash hash;
    hash.Add(bytes);
    return hash.Finish();
}

std::wstring Encode(const Digest& value) {
    constexpr auto digits = L"0123456789abcdef";
    std::wstring result;
    result.reserve(value.size() * 2);
    for (const auto byte : value) {
        result.push_back(digits[byte >> 4]);
        result.push_back(digits[byte & 15]);
    }
    return result;
}

std::array<BYTE, 64> Decode64(std::wstring_view value) {
    if (value.size() != 128 || !IsHex(value)) throw Error(L"区服 Mod 公钥或签名格式无效。");
    const auto nibble = [](wchar_t digit) { return digit <= L'9' ? digit - L'0' : digit - L'a' + 10; };
    std::array<BYTE, 64> result{};
    for (size_t i = 0; i < result.size(); ++i)
        result[i] = static_cast<BYTE>((nibble(value[2 * i]) << 4) | nibble(value[2 * i + 1]));
    return result;
}

void Verify(Digest digest, std::wstring_view key, std::wstring_view signature) {
    if (!key.starts_with(L"04")) throw Error(L"区服 Mod 签名公钥格式无效。");
    struct PublicKey {
        BCRYPT_ECCKEY_BLOB header{BCRYPT_ECDSA_PUBLIC_P256_MAGIC, 32};
        std::array<BYTE, 64> coordinates;
    } blob{{BCRYPT_ECDSA_PUBLIC_P256_MAGIC, 32}, Decode64(key.substr(2))};
    auto bytes = Decode64(signature);
    Algorithm algorithm(BCRYPT_ECDSA_P256_ALGORITHM);
    BCRYPT_KEY_HANDLE raw = nullptr;
    CheckCrypto(BCryptImportKeyPair(algorithm.handle, nullptr, BCRYPT_ECCPUBLIC_BLOB, &raw,
                                  reinterpret_cast<BYTE*>(&blob), sizeof(blob), 0));
    std::unique_ptr<void, decltype(&BCryptDestroyKey)> imported(raw, BCryptDestroyKey);
    if (BCryptVerifySignature(raw, nullptr, digest.data(), static_cast<ULONG>(digest.size()), bytes.data(),
                             static_cast<ULONG>(bytes.size()), 0) < 0)
        throw Error(L"区服 Mod 发布签名无效。");
}

bool SafeLabel(std::wstring_view value) {
    return !value.empty() && value.size() <= 96 && value != L"." && value != L".." &&
        std::ranges::all_of(value, [](wchar_t c) {
            return (c >= L'a' && c <= L'z') || (c >= L'A' && c <= L'Z') || (c >= L'0' && c <= L'9') ||
                   c == L'-' || c == L'_' || c == L'.';
        });
}

bool SafePath(std::wstring_view path) {
    if (path.size() > 250) return false;
    for (;;) {
        const auto slash = path.find(L'/');
        if (!SafeLabel(path.substr(0, slash))) return false;
        if (slash == path.npos) return true;
        path.remove_prefix(slash + 1);
    }
}

uint64_t Integer(const JsonObject& object, const wchar_t* name) {
    constexpr double maxExact = 9007199254740991.;
    const auto value = object.TryLookup(name);
    if (value && value.ValueType() == JsonValueType::Number) {
        const auto number = value.GetNumber();
        if (number >= 0 && number <= maxExact && number == static_cast<uint64_t>(number))
            return static_cast<uint64_t>(number);
    }
    throw Error(L"区服 Mod 发布字段无效。" + std::wstring(name));
}

void CheckLifetime(const JsonObject& document) {
    const auto issued = Integer(document, L"issued_at"), expires = Integer(document, L"expires_at");
    const auto now = static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::seconds>(
        std::chrono::system_clock::now().time_since_epoch()).count());
    if (!issued || issued > now + 300 || expires <= issued || expires <= now)
        throw Error(L"区服 Mod 发布的有效期无效。");
}

struct Object {
    std::wstring digest;
    size_t bytes;
};

std::map<std::wstring, size_t> Objects(const JsonObject& document) {
    const auto objects = document.TryLookup(L"objects");
    if (!objects || objects.ValueType() != JsonValueType::Array || objects.GetArray().Size() > 512)
        throw Error(L"区服 Mod 发布文件表无效。");
    std::set<std::wstring, CaseInsensitive> paths;
    std::map<std::wstring, size_t> result;
    uint64_t bytes = 0;
    for (const auto& value : objects.GetArray()) {
        if (value.ValueType() != JsonValueType::Object) throw Error(L"区服 Mod 发布文件表无效。");
        const auto object = value.GetObject();
        const auto digest = Text(object, L"sha256");
        const auto size = Integer(object, L"size");
        const auto path = Text(object, L"path");
        const auto type = Text(object, L"type");
        if (digest.size() != 64 || !IsHex(digest) || size > objectLimit || !SafePath(path) ||
            !paths.insert(path).second || (type != L"host" && type != L"module" && type != L"media" && type != L"data"))
            throw Error(L"区服 Mod 发布文件记录无效。");
        const auto [entry, inserted] = result.emplace(digest, static_cast<size_t>(size));
        if (!inserted && entry->second != size) throw Error(L"区服 Mod 发布记录的文件大小不一致。");
        if (inserted) bytes += size;
        if (bytes > 2ull * 1024 * 1024 * 1024) throw Error(L"区服 Mod 发布文件总大小超过上限。");
    }
    return result;
}

bool CachedObject(const fs::path& path, const Object& object, HANDLE copy = nullptr) {
    winrt::file_handle file(CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE,
                                      nullptr, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
    BY_HANDLE_FILE_INFORMATION info{};
    LARGE_INTEGER size{};
    if (!file || !GetFileInformationByHandle(file.get(), &info) || info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT ||
        !GetFileSizeEx(file.get(), &size) || size.QuadPart != static_cast<LONGLONG>(object.bytes)) return false;
    Hash hash;
    std::array<char, 64 * 1024> chunk;
    DWORD count = 0;
    do {
        if (!ReadFile(file.get(), chunk.data(), static_cast<DWORD>(chunk.size()), &count, nullptr)) return false;
        if (count) {
            hash.Add(std::string_view(chunk.data(), count));
            DWORD written = 0;
            if (copy && (!WriteFile(copy, chunk.data(), count, &written, nullptr) || written != count))
                throw Error(L"无法完整写入受管 Mod 文件，请检查磁盘空间和目录权限。");
        }
    } while (count);
    return Encode(hash.Finish()) == object.digest;
}

void CacheObject(const fs::path& store, const Object& object, const ModContentReader& receive) {
    const auto path = store / object.digest;
    if (CachedObject(path, object)) return;
    RequireReplaceable(path);
    const auto temporary = store / (NewId() + L".tmp");
    winrt::file_handle file(CreateFileW(temporary.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW,
                                      FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!file) throw Error(L"无法写入 Mod 下载缓存。" + ErrorText(GetLastError()));
    try {
        Hash hash;
        size_t received = 0;
        const auto reply = receive((L"/mod/v1/objects/" + object.digest).c_str(), object.bytes,
            [&](std::string_view chunk) {
                DWORD written = 0;
                if (!WriteFile(file.get(), chunk.data(), static_cast<DWORD>(chunk.size()), &written, nullptr) ||
                    written != chunk.size()) throw Error(L"无法完整写入 Mod 下载缓存。" + ErrorText(GetLastError()));
                hash.Add(chunk);
                received += written;
            });
        if (reply.status != 200 || received != object.bytes || Encode(hash.Finish()) != object.digest)
            throw Error(L"区服 Mod 文件未通过下载或摘要校验。");
        if (!FlushFileBuffers(file.get())) throw Error(L"无法保存 Mod 下载缓存。" + ErrorText(GetLastError()));
        file.close();
        if (!MoveFileExW(temporary.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH))
            throw Error(L"无法保存已验证的 Mod 文件。" + ErrorText(GetLastError()));
    } catch (...) {
        file.close();
        DeleteFileW(temporary.c_str());
        throw;
    }
}

std::wstring SubscriptionKey(const Realm& realm, const Instance& instance,
                             std::wstring_view realmId, std::wstring_view channel) {
    if (!SafeLabel(realmId) || !SafeLabel(channel)) throw Error(L"区服 Mod 发布频道无效。");
    return Encode(Sha(winrt::to_string(realm.origin + L"\n" + std::wstring(realmId) + L"\n" +
                                      std::wstring(channel) + L"\n" + instance.id)));
}

bool SafeWindowsLabel(std::wstring_view leaf) {
    if (!SafeLabel(leaf) || leaf.ends_with(L'.')) return false;
    auto stem = std::wstring(leaf.substr(0, leaf.find(L'.')));
    for (auto& c : stem) if (c >= L'a' && c <= L'z') c -= L'a' - L'A';
    return stem != L"AUX" && stem != L"NUL" && stem != L"PRN" && stem != L"CON" &&
        !(stem.size() == 4 && (stem.starts_with(L"COM") || stem.starts_with(L"LPT")) &&
          stem.back() >= L'0' && stem.back() <= L'9');
}

bool ManagedModulePath(std::wstring_view path) {
    constexpr std::wstring_view modules = L"ManagedModules/";
    if (!path.starts_with(modules)) return false;
    const auto leaf = path.substr(modules.size());
    return SafeWindowsLabel(leaf) && leaf.ends_with(L".dll");
}

bool ManagedResourcePath(std::wstring_view path) {
    constexpr std::wstring_view prefix = L"Resources/";
    if (!path.starts_with(prefix)) return false;
    path.remove_prefix(prefix.size());
    for (;;) {
        const auto slash = path.find(L'/');
        const auto name = path.substr(0, slash);
        if (!SafeWindowsLabel(name)) return false;
        if (slash == path.npos) break;
        path.remove_prefix(slash + 1);
    }
    auto leaf = std::wstring(path);
    for (auto& c : leaf) if (c >= L'A' && c <= L'Z') c += L'a' - L'A';
    for (const std::wstring_view forbidden : {L".exe.", L".dll.", L".bat.", L".cmd.", L".ps1.", L".com."}) {
        if (leaf.find(forbidden) != leaf.npos) return false;
    }
    if (leaf == L"config.json" || leaf == L"appsettings.json" || leaf == L"manifest.json") return false;
    constexpr std::wstring_view allowed[]{L".png", L".jpg", L".jpeg", L".gif", L".webp", L".ogg", L".mp3",
                                           L".wav", L".json", L".txt", L".bundle", L".bytes", L".dat", L".bin"};
    return std::ranges::any_of(allowed, [&](auto suffix) { return leaf.ends_with(suffix); });
}
}

void CacheDirectories::Hold(const fs::path& path, bool create) {
    if (folders.contains(path)) return;
    if (create && !CreateDirectoryW(path.c_str(), nullptr) && GetLastError() != ERROR_ALREADY_EXISTS)
        throw Error(L"无法创建联机缓存目录。" + ErrorText(GetLastError()));
    winrt::file_handle handle(CreateFileW(path.c_str(), FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE,
        nullptr, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
    BY_HANDLE_FILE_INFORMATION info{};
    if (!handle || !GetFileInformationByHandle(handle.get(), &info) ||
        (info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) != FILE_ATTRIBUTE_DIRECTORY)
        throw Error(L"联机缓存目录缺失、被占用或包含重定向路径。");
    folders.emplace(path, std::move(handle));
}

void CacheDirectories::CheckFile(const fs::path& base, const fs::path& relative) {
    Hold(base);
    auto parent = base;
    for (const auto& part : relative.parent_path()) {
        if (!SafeWindowsLabel(part.native())) throw Error(L"联机缓存目录名称无效。");
        parent /= part;
        Hold(parent, true);
    }
    const auto attributes = GetFileAttributesW((base / relative).c_str());
    if (attributes == INVALID_FILE_ATTRIBUTES && GetLastError() == ERROR_FILE_NOT_FOUND) return;
    if (attributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT))
        throw Error(L"联机缓存包含无效文件或重定向路径。");
}

void RequireReplaceable(const fs::path& path) {
    winrt::file_handle file(CreateFileW(path.c_str(), GENERIC_READ | DELETE, FILE_SHARE_READ | FILE_SHARE_DELETE,
        nullptr, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
    if (!file && GetLastError() == ERROR_FILE_NOT_FOUND) return;
    BY_HANDLE_FILE_INFORMATION info{};
    if (!file || !GetFileInformationByHandle(file.get(), &info) || info.nNumberOfLinks != 1 ||
        info.dwFileAttributes & (FILE_ATTRIBUTE_READONLY | FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY))
        throw Error(L"联机缓存文件被占用、只读或包含链接，请退出游戏并检查缓存目录。");
}

std::wstring CacheModContent(const Realm& realm, const Instance& instance, const fs::path& state,
                             const JsonObject& subscription, const ModContentReader& receive) {
    const auto realmId = Text(subscription, L"realm"), channel = Text(subscription, L"channel");
    const auto publicKey = Text(subscription, L"publicKey");
    const auto key = SubscriptionKey(realm, instance, realmId, channel);
    const auto root = state / L"mod-content";
    const auto selected = root / L"subscriptions" / key;
    const auto store = root / L"objects";
    CacheDirectories dirs;
    fs::create_directories(state);
    for (const auto& folder : {root, selected.parent_path(), selected, selected / L"releases", store})
        dirs.Hold(folder, true);
    winrt::file_handle lock(CreateFileW((selected / L"sync.lock").c_str(), GENERIC_WRITE, 0, nullptr, OPEN_ALWAYS,
                                      FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
    if (!lock) throw Error(L"区服 Mod 发布正在同步或缓存无法写入。" + ErrorText(GetLastError()));
    std::string manifest;
    const auto path = L"/mod/v1/realms/" + realmId + L"/channels/" + channel + L"/current";
    const auto reply = receive(path.c_str(), manifestLimit, [&](std::string_view chunk) { manifest.append(chunk); });
    if (reply.status == 404) throw Error(L"此区服频道暂无可下载的 Mod 发布。");
    if (reply.status != 200) throw Error(L"区服 Mod 发布不可用。HTTP " + std::to_wstring(reply.status));
    const auto digest = Sha(manifest);
    Verify(digest, publicKey, reply.signature);
    const auto text = winrt::to_hstring(manifest);
    JsonObject document;
    if (!JsonObject::TryParse(text, document) || Integer(document, L"schema") != 1 ||
        Text(document, L"realm") != realmId || Text(document, L"channel") != channel)
        throw Error(L"区服 Mod 发布的版本格式或频道无效。");
    const auto release = Text(document, L"release_id");
    const auto sequence = Integer(document, L"sequence");
    if (!sequence || !SafeLabel(release) || !SafeLabel(Text(document, L"host_abi")))
        throw Error(L"区服 Mod 发布的版本无效。");
    CheckLifetime(document);
    const auto objects = Objects(document);
    const auto identifier = Encode(digest);
    const auto current = selected / L"current.json";
    std::wstring previous;
    if (fs::exists(current)) {
        const auto prior = ReadObject(current, 4096);
        const auto stored = Integer(prior, L"sequence");
        const auto last = Text(prior, L"digest");
        if (last.size() != 64 || !IsHex(last)) throw Error(L"区服 Mod 发布缓存记录损坏。");
        if (sequence < stored || (sequence == stored && identifier != last))
            throw Error(L"区服 Mod 发布顺序异常，已保留上次完整下载的版本。");
        previous = sequence == stored ? Text(prior, L"previous") : last;
    }
    for (const auto& [sha, bytes] : objects) CacheObject(store, {sha, bytes}, receive);
    JsonObject verified;
    SetText(verified, L"manifest", text);
    SetText(verified, L"signature", reply.signature);
    SetText(verified, L"publicKey", publicKey);
    WriteAtomically(selected / L"releases" / (identifier + L".json"), winrt::to_string(verified.Stringify()));
    JsonObject pointer;
    pointer.SetNamedValue(L"sequence", JsonValue::CreateNumberValue(static_cast<double>(sequence)));
    SetText(pointer, L"digest", identifier);
    if (!previous.empty()) SetText(pointer, L"previous", previous);
    WriteAtomically(current, winrt::to_string(pointer.Stringify()));
    return L"区服 Mod " + release + L" 已验签缓存。游戏载入需区服提供兼容宿主。";
}

ManagedModRelease LoadManagedMod(const Realm& realm, const Instance& instance, const fs::path& state,
                                  const JsonObject& subscription, const JsonObject& directory,
                                  std::wstring_view sessionPin) {
    const auto realmId = Text(subscription, L"realm"), channel = Text(subscription, L"channel");
    const auto key = SubscriptionKey(realm, instance, realmId, channel);
    const auto root = state / L"mod-content";
    const auto selected = root / L"subscriptions" / key;
    CacheDirectories dirs;
    for (const auto& folder : {root, selected.parent_path(), selected, selected / L"releases"})
        dirs.Hold(folder);
    const auto current = ReadObject(selected / L"current.json", 4096);
    const auto identifier = Text(current, L"digest");
    if (identifier.size() != 64 || !IsHex(identifier)) throw Error(L"受管 Mod 发布缓存记录损坏。");
    const auto encoded = ReadObject(selected / L"releases" / (identifier + L".json"), 2 * manifestLimit);
    const auto publicKey = Text(subscription, L"publicKey"), signature = Text(encoded, L"signature");
    const auto raw = Text(encoded, L"manifest");
    const auto manifest = winrt::to_string(raw);
    const auto digest = Sha(manifest);
    if (Encode(digest) != identifier) throw Error(L"受管 Mod 发布缓存摘要不匹配。");
    Verify(digest, publicKey, signature);

    JsonObject document;
    if (!JsonObject::TryParse(raw, document) || Integer(document, L"schema") != 1 ||
        Text(document, L"realm") != realmId || Text(document, L"channel") != channel ||
        Integer(current, L"sequence") != Integer(document, L"sequence") ||
        Text(document, L"host_abi") != L"overfield-melon-net6-1ff9d52-ofsf-v1")
        throw Error(L"该区服发布没有适用的受管 Mod 宿主。");
    CheckLifetime(document);
    Objects(document);
    ManagedModRelease release;
    release.instanceId = L"managed-" + Encode(Sha(winrt::to_string(key + identifier))).substr(0, 32);
    release.objects = root / L"objects";
    release.manifest = manifest;
    release.signature = winrt::to_string(signature);
    release.environment = {
        {L"OFSF_MANAGED_REALM", realmId}, {L"OFSF_MANAGED_CHANNEL", channel},
        {L"OFSF_MANAGED_MANIFEST_SHA256", identifier}, {L"OFSF_MANAGED_PUBLIC_KEY", publicKey},
    };
    constexpr std::wstring_view route = L"/mod/v1/session";
    auto module = Text(subscription, L"module");
    if (module.empty()) module = Text(directory, L"modModule");
    auto ws = Text(subscription, L"sessionUrl");
    if (ws.empty()) ws = Text(directory, L"modSessionUrl");
    if (subscription.GetNamedBoolean(L"sessionSameOrigin", false))
        ws = L"wss" + realm.origin.substr(5) + std::wstring(route);
    if (SafeLabel(module) && ws.starts_with(L"wss://") && ws.ends_with(route)) {
        try {
            const auto target = L"https:" + ws.substr(4, ws.size() - 4 - route.size());
            const auto origin = ParseRealm(target);
            const bool sameOrigin = origin.origin == realm.origin;
            if (!origin.plainLan && origin.origin == target &&
                (!sameOrigin || realm.ca.empty() || !sessionPin.empty())) {
                release.environment[L"OFSF_MANAGED_WSS"] = ws;
                release.environment[L"OFSF_MANAGED_MODULE"] = module;
                if (sameOrigin && !sessionPin.empty()) release.environment[L"OFSF_MANAGED_WSS_CERT_SHA256"] = sessionPin;
            }
        } catch (const Error&) {
            // The local host and logic can still load when the optional session URL is invalid.
        }
    }
    bool host = false, logic = false;
    std::set<std::wstring, CaseInsensitive> moduleIds;
    for (const auto& value : document.GetNamedArray(L"objects")) {
        const auto item = value.GetObject();
        const auto path = Text(item, L"path"), kind = Text(item, L"type");
        if (path == L"Mods/mod.dll" && kind == L"host") host = true;
        else if (ManagedModulePath(path) && kind == L"module") {
            const auto name = Text(item, L"module_id");
            if (!SafeLabel(name) || !moduleIds.insert(name).second) throw Error(L"受管 Mod 模块标识无效。");
            if (name == L"logic_main") logic = true;
        } else if (!(path == L"UserLibs/Chat.Client.dll" && kind == L"data") &&
                   !((kind == L"media" || kind == L"data") && ManagedResourcePath(path))) {
            throw Error(L"受管 Mod 发布包含无法安装的位置。");
        }
        release.files.push_back({path, Text(item, L"sha256"), static_cast<size_t>(Integer(item, L"size"))});
    }
    if (!host || !logic) throw Error(L"受管 Mod 发布缺少宿主或主逻辑。");
    return release;
}

void InstallManagedMod(const ManagedModRelease& release, const fs::path& client) {
    // Only the exact paths owned by this signed release are eligible. Never
    // mirror/delete a whole directory: user plug-ins can live alongside it.
    CacheDirectories dirs;
    const auto missing = [&](const fs::path& relative, const Object& expected) {
        dirs.CheckFile(client, relative);
        const auto target = client / relative;
        if (CachedObject(target, expected)) return false;
        RequireReplaceable(target);
        return true;
    };
    std::set<fs::path> repairs;
    for (const auto& file : release.files) {
        if (missing(file.path, {file.digest, file.bytes})) repairs.insert(file.path);
    }
    const bool manifest = missing(L"manifest.json", {Encode(Sha(release.manifest)), release.manifest.size()});
    const bool signature = missing(L"manifest.sig", {Encode(Sha(release.signature)), release.signature.size()});
    if (repairs.empty() && !manifest && !signature) return;

    // Verify the entire store before committing any repair. Hash exactly the
    // bytes copied to a new file, never open the destination for truncation.
    dirs.Hold(release.objects.parent_path());
    dirs.Hold(release.objects);
    struct Pending {
        std::map<fs::path, fs::path> files;
        ~Pending() {
            for (const auto& item : files) if (!item.second.empty()) DeleteFileW(item.second.c_str());
        }
    } pending;
    for (const auto& file : release.files) {
        winrt::file_handle output;
        if (repairs.contains(file.path)) {
            const auto target = client / file.path;
            const auto temporary = target.parent_path() / (NewId() + L".tmp");
            output.attach(CreateFileW(temporary.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
            if (!output) throw Error(L"无法创建受管 Mod 暂存文件。" + ErrorText(GetLastError()));
            pending.files.emplace(target, temporary);
        }
        if (!CachedObject(release.objects / file.digest, {file.digest, file.bytes}, output ? output.get() : nullptr))
            throw Error(L"受管 Mod 下载缓存不完整或未通过摘要校验，请重新同步。");
        if (output && !FlushFileBuffers(output.get())) throw Error(L"无法保存受管 Mod 暂存文件。");
    }
    for (auto& [target, temporary] : pending.files) {
        if (!MoveFileExW(temporary.c_str(), target.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH))
            throw Error(L"无法更新受管 Mod 文件，请退出游戏并检查缓存目录。" + ErrorText(GetLastError()));
        temporary.clear();
    }
    if (manifest) WriteAtomically(client / L"manifest.json", release.manifest);
    if (signature) WriteAtomically(client / L"manifest.sig", release.signature);
    for (const auto& file : release.files) {
        if (repairs.contains(file.path) && !CachedObject(client / file.path, {file.digest, file.bytes}))
            throw Error(L"受管 Mod 已安装的文件未通过摘要校验。");
    }
}
}
