#include "content_digest.h"
#include "realm_session.h"
#include "game_delivery.h"
#include <wincrypt.h>
#include <charconv>
#include <set>
#include <cmath>

namespace of::delivery {
namespace {
constexpr auto signingKey = L"MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA1mKNVF/85OXxjot7NJrHZVjmc1fqnmwdcbc6B2jL5XF2kAFfSlXodFSdXhlO6Q3TeqyPvhP3Ih+YURwXEWnPyIkoSk/AGeltQvUM0NibqwnJimbDRp24vOhP7cdYpLk9kvO1BUfYhIeRWx8f2XSxkQ/QIMOCU9/oYR3PrvgBOE2AZwIW6ETvaqCf5l6dK8Qh9sdOxueS3DTpxjptWOWE3VgYPSdUZ2ne0sxagwDDS9rlZe9idehqjhUeX+Q5N8oTBF7aIDKx8xwuQqduC0GeTklt+ydG5RAg4jUjxf+zNWriyJ8UeR3SncVm8ZKZWySk3EUQGTUtzERlgvp97imkHQIDAQAB";
constexpr uint64_t block = 8ull << 20;
constexpr auto tap = L"2026-10-21-14-05-50";

void Require(bool ok) {
    if (!ok) throw Error(L"区服游戏清单不完整或签名无效，已保留原文件。");
}

std::vector<BYTE> Decode(const std::wstring& encoded) {
    DWORD size = static_cast<DWORD>(encoded.size());
    std::vector<BYTE> result(size);
    Require(size && CryptStringToBinaryW(encoded.c_str(),size,CRYPT_STRING_BASE64 | CRYPT_STRING_STRICT,
                                         result.data(),&size,nullptr,nullptr));
    result.resize(size);
    return result;
}

JsonObject Verify(const std::string& envelope) {
    const auto wrapper = JsonObject::Parse(winrt::to_hstring(envelope));
    auto body = Decode(Text(wrapper, L"payload"));
    auto signature = Decode(Text(wrapper, L"signature"));
    auto key = Decode(signingKey);
    CERT_PUBLIC_KEY_INFO* info = nullptr;
    DWORD infoSize = 0;
    Require(CryptDecodeObjectEx(X509_ASN_ENCODING, X509_PUBLIC_KEY_INFO, key.data(),
        static_cast<DWORD>(key.size()), CRYPT_DECODE_ALLOC_FLAG, nullptr, &info, &infoSize) != FALSE);
    std::unique_ptr<void, decltype(&LocalFree)> decoded(info, LocalFree);
    BCRYPT_KEY_HANDLE handle = nullptr;
    Require(CryptImportPublicKeyInfoEx2(X509_ASN_ENCODING, info, 0, nullptr, &handle) != FALSE);
    std::unique_ptr<void, decltype(&BCryptDestroyKey)> imported(handle, BCryptDestroyKey);
    BCRYPT_PKCS1_PADDING_INFO padding{BCRYPT_SHA256_ALGORITHM};
    std::string_view raw(reinterpret_cast<const char*>(body.data()), body.size());
    auto hash = content::Sha(raw);
    Require(BCryptVerifySignature(handle, &padding, hash.data(), static_cast<ULONG>(hash.size()),
            signature.data(), static_cast<ULONG>(signature.size()), BCRYPT_PAD_PKCS1) >= 0);
    return JsonObject::Parse(winrt::to_hstring(raw));
}

uint64_t Number(const JsonObject& obj, const wchar_t* name, uint64_t limit) {
    const double n = obj.GetNamedNumber(name);
    Require(n > 0 && n <= static_cast<double>(limit) && std::floor(n) == n);
    return static_cast<uint64_t>(n);
}

uint64_t Integer(std::string_view val) {
    uint64_t number{};
    const char* end = val.data()+val.size();
    auto parsed = std::from_chars(val.data(),end,number);
    Require(parsed.ec == std::errc{} && parsed.ptr == end);
    return number;
}

bool Hex(std::string_view field, size_t length) {
    return field.size() == length && field.find_first_not_of("0123456789abcdef") == field.npos;
}

bool Allowed(std::string_view path, const Index& index) {
    if (path == "launcher.exe" || path == "UnityPlayer.dll" || path == "GameAssembly.dll" ||
        path == "baselib.dll" || path == "UnityCrashHandler64.exe") return true;
    constexpr std::string_view stock = "launcher_Data/StreamingAssets/yoo/DefaultPackage/";
    constexpr std::string_view patch = "launcher_Data/yoo/DefaultPackage/ManifestFiles/";
    constexpr std::string_view cache = "launcher_Data/yoo/DefaultPackage/CacheFiles/";
    if (path.starts_with(cache)) {
        const auto name = path.substr(cache.size());
        return name.size()==42 && name.substr(0,2)==name.substr(3,2) && name[2]=='/' &&
            Hex(name.substr(3,32),32) && (name.substr(35)=="/__data" || name.substr(35)=="/__info");
    }
    bool base = path.starts_with(stock);
    if (!base && !path.starts_with(patch)) return false;
    auto name = path.substr(base ? stock.size() : patch.size());
    if (base && name.size()==39 && name.ends_with(".bundle")) return Hex(name.substr(0,32),32);
    auto stem = "PackageManifest_DefaultPackage_" + winrt::to_string(base ? index.build : index.patch);
    return name == "PackageManifest_DefaultPackage.version" || name == stem+".bytes" || name == stem+".hash";
}

std::string_view Pop(std::string_view& text, char delimiter) {
    const auto end = text.find(delimiter);
    Require(end != text.npos);
    auto part = text.substr(0,end);
    text.remove_prefix(end+1);
    return part;
}
}

Index Load(const Read& read) {
    auto doc = Verify(read({},0,0,0));
    Require(doc.GetNamedNumber(L"schema")==1 && Text(doc,L"channel")==L"ofsf.windows.taptap.v1"
        && doc.GetNamedNumber(L"block")==block);
    auto list = doc.GetNamedObject(L"index"), pack = doc.GetNamedObject(L"pack");
    Index index{Text(doc,L"build"),Text(doc,L"patch"),Text(pack,L"sha256"),
        Number(doc,L"sequence",(1ull<<53)-1),Number(pack,L"size",32ull<<30),{}};
    Require(index.sequence>=30 && index.build==tap && index.patch.size()==19 &&
            index.patch.find_first_not_of(L"-0123456789")==std::wstring::npos &&
            index.key.size()==64 && IsHex(index.key));
    auto size = Number(list,L"size",block);
    auto key = Text(list,L"sha256");
    Require(key.size()==64 && IsHex(key));
    auto data = read(key,0,static_cast<size_t>(size),size);
    Require(data.size()==size && content::Encode(content::Sha(data))==key);
    std::string_view rows(data);
    uint64_t next = 0;
    std::set<std::string_view> seen;
    while (!rows.empty()) {
        auto row = Pop(rows,'\n');
        const auto sha = Pop(row,'\t');
        auto offset = Integer(Pop(row,'\t')), length = Integer(Pop(row,'\t'));
        Require(Hex(sha,64) && offset==next && length && length<=index.size-next &&
                Allowed(row,index) && seen.insert(row).second);
        index.files.push_back({fs::path(row),std::string(sha),offset,length});
        next += length;
    }
    Require(next==index.size && index.files.back().path.filename()==L"PackageManifest_DefaultPackage.version");
    return index;
}
}
