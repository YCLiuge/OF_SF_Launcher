#pragma once
#include "core.h"
#include <array>
#include <bcrypt.h>

namespace of::content {
using Digest = std::array<BYTE, 32>;

inline void CheckCrypto(NTSTATUS status) {
    if (status < 0) throw Error(L"无法验证下载文件的完整性。");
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

inline Digest Sha(std::string_view bytes) {
    Hash hash;
    hash.Add(bytes);
    return hash.Finish();
}

inline std::wstring Encode(const Digest& value) {
    constexpr auto digits = L"0123456789abcdef";
    std::wstring result;
    result.reserve(value.size() * 2);
    for (const auto byte : value) {
        result.push_back(digits[byte >> 4]);
        result.push_back(digits[byte & 15]);
    }
    return result;
}

}
