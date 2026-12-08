#define SECURITY_WIN32
#define SCHANNEL_USE_BLACKLISTS
#include <winsock2.h>
#include <ws2tcpip.h>
#include "account_wire.h"

#include <security.h>
#include <winternl.h>
#include <schannel.h>
#include <algorithm>
#include <array>
#include <chrono>
#include <cstring>
#include <memory>

namespace of {
namespace {
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;

struct Winsock {
    Winsock() {
        WSADATA data{};
        if (WSAStartup(MAKEWORD(2, 2), &data)) throw Error(L"无法初始化区服网络。");
    }
    ~Winsock() { WSACleanup(); }
};

struct Channel {
    SOCKET socket = INVALID_SOCKET;
    CredHandle credentials{};
    CtxtHandle context{};
    SecPkgContext_StreamSizes sizes{};
    std::vector<char> input;
    const DWORD timeout;
    const Clock::time_point deadline;

    explicit Channel(DWORD timeoutMs)
        : timeout(timeoutMs), deadline(Clock::now() + std::chrono::milliseconds(std::max<DWORD>(20000, timeoutMs))) {
        SecInvalidateHandle(&credentials);
        SecInvalidateHandle(&context);
        input.reserve(32768);
    }
    ~Channel() {
        if (SecIsValidHandle(&context)) DeleteSecurityContext(&context);
        if (SecIsValidHandle(&credentials)) FreeCredentialsHandle(&credentials);
        if (socket != INVALID_SOCKET) closesocket(socket);
    }

    void Connect(const std::wstring& host, unsigned port) {
        ADDRINFOW hints{};
        hints.ai_family = AF_UNSPEC;
        hints.ai_socktype = SOCK_STREAM;
        hints.ai_protocol = IPPROTO_TCP;
        PADDRINFOW list = nullptr;
        if (GetAddrInfoW(host.c_str(), std::to_wstring(port).c_str(), &hints, &list)) {
            throw Error(L"无法解析区服地址。");
        }
        std::unique_ptr<ADDRINFOW, decltype(&FreeAddrInfoW)> retained(list, FreeAddrInfoW);
        const auto startDeadline = Clock::now() + 4s;
        for (auto address = list; address && Clock::now() < startDeadline; address = address->ai_next) {
            socket = WSASocketW(address->ai_family, SOCK_STREAM, IPPROTO_TCP, nullptr, 0, WSA_FLAG_NO_HANDLE_INHERIT);
            if (socket == INVALID_SOCKET) continue;
            u_long nonblocking = 1;
            auto ready = !ioctlsocket(socket, FIONBIO, &nonblocking) &&
                         connect(socket, address->ai_addr, static_cast<int>(address->ai_addrlen)) == 0;
            if (!ready && WSAGetLastError() == WSAEWOULDBLOCK) {
                fd_set writable{}, failed{};
                FD_SET(socket, &writable);
                FD_SET(socket, &failed);
                const auto us = std::max(0LL, std::chrono::duration_cast<std::chrono::microseconds>(startDeadline - Clock::now()).count());
                timeval wait{static_cast<long>(us / 1000000), static_cast<long>(us % 1000000)};
                int error = 0, length = sizeof(error);
                ready = select(0, nullptr, &writable, &failed, &wait) > 0 && FD_ISSET(socket, &writable) &&
                        !getsockopt(socket, SOL_SOCKET, SO_ERROR, reinterpret_cast<char*>(&error), &length) && !error;
            }
            nonblocking = 0;
            if (ready && !ioctlsocket(socket, FIONBIO, &nonblocking)) {
                const BOOL nodelay = TRUE;
                setsockopt(socket, SOL_SOCKET, SO_SNDTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout));
                setsockopt(socket, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout));
                setsockopt(socket, IPPROTO_TCP, TCP_NODELAY, reinterpret_cast<const char*>(&nodelay), sizeof(nodelay));
                return;
            }
            closesocket(socket);
            socket = INVALID_SOCKET;
        }
        throw Error(L"无法连接区服。请检查地址、端口或局域网防火墙。");
    }

    void Write(std::string_view bytes) {
        while (!bytes.empty()) {
            if (Clock::now() >= deadline) throw Error(L"区服连接超时。");
            const auto sent = send(socket, bytes.data(), static_cast<int>(bytes.size()), 0);
            if (sent <= 0) throw Error(L"无法发送区服请求。");
            bytes.remove_prefix(sent);
        }
    }

    bool Read() {
        if (Clock::now() >= deadline) throw Error(L"读取区服响应超时。");
        std::array<char, 16384> chunk;
        const auto length = recv(socket, chunk.data(), static_cast<int>(chunk.size()), 0);
        if (length == 0) return false;
        if (length < 0 && WSAGetLastError() == WSAETIMEDOUT) throw Error(L"读取区服响应超时。");
        if (length < 0 || input.size() + length > 256 * 1024) throw Error(L"读取区服 TLS 响应失败。");
        input.insert(input.end(), chunk.begin(), chunk.begin() + length);
        return true;
    }

    void Retain(size_t extra) {
        if (extra > input.size()) throw Error(L"区服 TLS 数据无效。");
        if (extra) std::memmove(input.data(), input.data() + input.size() - extra, extra);
        input.resize(extra);
    }

    void Handshake(const std::wstring& host, bool customTrust) {
        constexpr ULONG request = ISC_REQ_SEQUENCE_DETECT | ISC_REQ_REPLAY_DETECT | ISC_REQ_CONFIDENTIALITY |
                                  ISC_REQ_ALLOCATE_MEMORY | ISC_REQ_EXTENDED_ERROR | ISC_REQ_STREAM |
                                  ISC_REQ_USE_SUPPLIED_CREDS;
        for (;;) {
            const bool existing = SecIsValidHandle(&context);
            SecBuffer incoming[]{{static_cast<ULONG>(input.size()), SECBUFFER_TOKEN, input.data()}, {0, SECBUFFER_EMPTY, nullptr}};
            SecBufferDesc source{SECBUFFER_VERSION, ARRAYSIZE(incoming), incoming};
            SecBuffer outgoing{0, SECBUFFER_TOKEN, nullptr};
            SecBufferDesc result{SECBUFFER_VERSION, 1, &outgoing};
            ULONG attributes = 0;
            const auto status = InitializeSecurityContextW(&credentials, existing ? &context : nullptr,
                const_cast<wchar_t*>(host.c_str()), request | (customTrust ? ISC_REQ_MANUAL_CRED_VALIDATION : 0),
                0, SECURITY_NATIVE_DREP, existing && !input.empty() ? &source : nullptr, 0, &context, &result, &attributes, nullptr);
            std::unique_ptr<void, decltype(&FreeContextBuffer)> released(outgoing.pvBuffer, FreeContextBuffer);
            if (outgoing.cbBuffer && outgoing.pvBuffer) {
                Write({static_cast<const char*>(outgoing.pvBuffer), outgoing.cbBuffer});
            }
            if (status == SEC_E_INCOMPLETE_MESSAGE) {
                if (!Read()) throw Error(L"区服在 TLS 握手时关闭了连接。");
                continue;
            }
            if (status != SEC_E_OK && status != SEC_I_CONTINUE_NEEDED) {
                throw Error(L"区服 TLS 握手失败。请核对邀请或服主证书。");
            }
            Retain(incoming[1].BufferType == SECBUFFER_EXTRA ? incoming[1].cbBuffer : 0);
            if (status == SEC_E_OK) return;
            if (input.empty() && !Read()) throw Error(L"区服在 TLS 握手时关闭了连接。");
        }
    }

    void StartTls(const std::wstring& host, bool customTrust) {
        TLS_PARAMETERS protocol{};
        protocol.grbitDisabledProtocols = SP_PROT_SSL2_CLIENT | SP_PROT_SSL3_CLIENT | SP_PROT_TLS1_CLIENT | SP_PROT_TLS1_1_CLIENT;
        SCH_CREDENTIALS options{};
        options.dwVersion = SCH_CREDENTIALS_VERSION;
        options.dwFlags = SCH_CRED_NO_DEFAULT_CREDS | SCH_USE_STRONG_CRYPTO;
        options.cTlsParameters = 1;
        options.pTlsParameters = &protocol;
        if (AcquireCredentialsHandleW(nullptr, const_cast<wchar_t*>(UNISP_NAME_W), SECPKG_CRED_OUTBOUND, nullptr,
                                      &options, nullptr, nullptr, &credentials, nullptr) != SEC_E_OK) {
            throw Error(L"无法初始化系统 TLS。");
        }
        Handshake(host, customTrust);
        if (QueryContextAttributesW(&context, SECPKG_ATTR_STREAM_SIZES, &sizes) != SEC_E_OK || !sizes.cbMaximumMessage) {
            throw Error(L"无法获取区服 TLS 会话参数。");
        }
    }

    void Send(std::string_view message) {
        std::vector<char> buffer(sizes.cbHeader + sizes.cbMaximumMessage + sizes.cbTrailer);
        while (!message.empty()) {
            const auto length = static_cast<ULONG>(std::min<size_t>(sizes.cbMaximumMessage, message.size()));
            std::memcpy(buffer.data() + sizes.cbHeader, message.data(), length);
            SecBuffer parts[]{
                {sizes.cbHeader, SECBUFFER_STREAM_HEADER, buffer.data()},
                {length, SECBUFFER_DATA, buffer.data() + sizes.cbHeader},
                {sizes.cbTrailer, SECBUFFER_STREAM_TRAILER, buffer.data() + sizes.cbHeader + length},
                {0, SECBUFFER_EMPTY, nullptr}
            };
            SecBufferDesc description{SECBUFFER_VERSION, ARRAYSIZE(parts), parts};
            const auto status = EncryptMessage(&context, 0, &description, 0);
            if (status != SEC_E_OK) {
                SecureZeroMemory(buffer.data(), buffer.size());
                throw Error(L"无法加密区服请求。");
            }
            Write({buffer.data(), parts[0].cbBuffer + parts[1].cbBuffer + parts[2].cbBuffer});
            message.remove_prefix(length);
        }
    }

    std::string Receive(const std::wstring& host, const std::function<void(PCCERT_CONTEXT)>& verify) {
        std::string plaintext;
        while (!input.empty() || Read()) {
            SecBuffer parts[]{
                {static_cast<ULONG>(input.size()), SECBUFFER_DATA, input.data()},
                {0, SECBUFFER_EMPTY, nullptr}, {0, SECBUFFER_EMPTY, nullptr}, {0, SECBUFFER_EMPTY, nullptr}
            };
            SecBufferDesc description{SECBUFFER_VERSION, ARRAYSIZE(parts), parts};
            const auto status = DecryptMessage(&context, &description, 0, nullptr);
            if (status == SEC_E_INCOMPLETE_MESSAGE) {
                if (!Read()) throw Error(L"区服响应中断。");
                continue;
            }
            if (status == SEC_I_CONTEXT_EXPIRED) break;
            if (status != SEC_E_OK && status != SEC_I_RENEGOTIATE) throw Error(L"无法解密区服响应。");
            size_t extra = 0;
            for (const auto& part : parts) {
                if (part.BufferType == SECBUFFER_DATA && part.cbBuffer) {
                    if (plaintext.size() + part.cbBuffer > 264 * 1024) throw Error(L"区服响应过大。");
                    plaintext.append(static_cast<const char*>(part.pvBuffer), part.cbBuffer);
                }
                if (part.BufferType == SECBUFFER_EXTRA) extra = part.cbBuffer;
            }
            if (status == SEC_I_RENEGOTIATE) {
                if (extra) Retain(extra);
                if (input.empty() && !Read()) throw Error(L"区服 TLS 会话中断。");
                Handshake(host, bool(verify));
                Verify(verify);
            } else {
                Retain(extra);
            }
        }
        return plaintext;
    }

    void Verify(const std::function<void(PCCERT_CONTEXT)>& verify) {
        if (!verify) return;
        PCCERT_CONTEXT leaf = nullptr;
        if (QueryContextAttributesW(&context, SECPKG_ATTR_REMOTE_CERT_CONTEXT, &leaf) != SEC_E_OK || !leaf) {
            throw Error(L"无法取得区服 TLS 证书。");
        }
        std::unique_ptr<const CERT_CONTEXT, decltype(&CertFreeCertificateContext)> retained(leaf, CertFreeCertificateContext);
        verify(leaf);
    }
};
}

std::string ExchangeAccount(const std::wstring& host, unsigned port, std::string_view message,
                            const std::function<void(PCCERT_CONTEXT)>& verify, DWORD timeout) {
    static Winsock winsock;
    Channel channel(timeout);
    channel.Connect(host, port);
    channel.StartTls(host, bool(verify));
    channel.Verify(verify);
    channel.Send(message);
    return channel.Receive(host, verify);
}
}
