#include "mod_broker.h"
#include "realm_session.h"

#include <algorithm>
#include <mutex>
#include <sddl.h>
#include <span>
#include <thread>

namespace of {
namespace {
using LocalMemory = std::unique_ptr<void, decltype(&LocalFree)>;

LocalMemory CurrentUserSecurity() {
    HANDLE raw{};
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &raw)) throw Error(L"无法读取 Mod 启动身份。");
    winrt::handle token(raw);
    DWORD size = 0;
    GetTokenInformation(token.get(), TokenUser, nullptr, 0, &size);
    std::vector<BYTE> user(size);
    if (!size || !GetTokenInformation(token.get(), TokenUser, user.data(), size, &size))
        throw Error(L"无法读取 Mod 启动身份。");
    LPWSTR sid = nullptr;
    if (!ConvertSidToStringSidW(reinterpret_cast<TOKEN_USER*>(user.data())->User.Sid, &sid))
        throw Error(L"无法读取 Mod 启动身份。");
    const LocalMemory identity(sid, LocalFree);
    const auto rights = L"D:P(A;;GA;;;" + std::wstring(sid) + L")";
    PSECURITY_DESCRIPTOR descriptor = nullptr;
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(rights.c_str(), SDDL_REVISION_1, &descriptor, nullptr))
        throw Error(L"无法限制本机 Mod 接口。");
    return LocalMemory(descriptor, LocalFree);
}

winrt::handle PrivatePipe(const std::wstring& name) {
    const auto security = CurrentUserSecurity();
    SECURITY_ATTRIBUTES attributes{sizeof(SECURITY_ATTRIBUTES), security.get(), FALSE};
    winrt::handle pipe(CreateNamedPipeW(name.c_str(), PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED | FILE_FLAG_FIRST_PIPE_INSTANCE,
                                      PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                                      1, 256, 256, 2000, &attributes));
    if (!pipe) throw Error(L"无法打开本机 Mod 控制接口。" + ErrorText(GetLastError()));
    return pipe;
}

std::wstring CreationTime(HANDLE process) {
    FILETIME created{}, exited{}, kernel{}, user{};
    if (!GetProcessTimes(process, &created, &exited, &kernel, &user)) throw Error(L"无法确认启动器进程代际。");
    return std::to_wstring((static_cast<uint64_t>(created.dwHighDateTime) << 32) | created.dwLowDateTime);
}

struct Peer {
    winrt::handle process;
    mutable std::mutex guard;
    DWORD pid = 0;

    void Assign(HANDLE target) {
        HANDLE duplicate{};
        if (DuplicateHandle(GetCurrentProcess(), target, GetCurrentProcess(), &duplicate, 0, FALSE, DUPLICATE_SAME_ACCESS)) {
            std::scoped_lock lock(guard);
            process.attach(duplicate);
            pid = GetProcessId(process.get());
        }
    }

    bool Owns(HANDLE pipe) const {
        std::scoped_lock lock(guard);
        ULONG peer = 0;
        return pid && GetNamedPipeClientProcessId(pipe, &peer) && peer == pid &&
            WaitForSingleObject(process.get(), 0) == WAIT_TIMEOUT;
    }
};

struct Operation {
    winrt::handle ready{CreateEventW(nullptr, TRUE, FALSE, nullptr)};
    OVERLAPPED state{};

    Operation() { state.hEvent = ready.get(); }

    bool Wait(HANDLE pipe, HANDLE stopped, DWORD millis, DWORD& transferred) {
        if (!ready) return false;
        HANDLE events[]{stopped, ready.get()};
        if (WaitForMultipleObjects(2, events, FALSE, millis) == WAIT_OBJECT_0 + 1)
            return !!GetOverlappedResult(pipe, &state, &transferred, FALSE);
        CancelIoEx(pipe, &state);
        GetOverlappedResult(pipe, &state, &transferred, TRUE);
        return false;
    }
};

bool Connected(HANDLE pipe, HANDLE stopped) {
    Operation operation;
    if (!operation.ready) return false;
    if (ConnectNamedPipe(pipe, &operation.state)) return true;
    const auto error = GetLastError();
    DWORD transferred = 0;
    return error == ERROR_PIPE_CONNECTED ||
        (error == ERROR_IO_PENDING && operation.Wait(pipe, stopped, INFINITE, transferred));
}

bool ReadExactly(HANDLE pipe, HANDLE stopped, std::span<BYTE> data, DWORD duration = 2000) {
    const auto deadline = GetTickCount64() + duration;
    while (!data.empty()) {
        Operation operation;
        if (!operation.ready) return false;
        DWORD got = 0;
        if (!ReadFile(pipe, data.data(), static_cast<DWORD>(data.size()), &got, &operation.state)) {
            if (GetLastError() != ERROR_IO_PENDING) return false;
            const auto now = GetTickCount64();
            if (!operation.Wait(pipe, stopped, now < deadline ? static_cast<DWORD>(deadline - now) : 0, got))
                return false;
        }
        if (!got) return false;
        data = data.subspan(got);
    }
    return true;
}

void WriteReply(HANDLE pipe, HANDLE stopped, std::span<const BYTE> bytes) {
    Operation operation;
    if (!operation.ready) return;
    DWORD wrote = 0;
    if (!WriteFile(pipe, bytes.data(), static_cast<DWORD>(bytes.size()), &wrote, &operation.state) &&
        (GetLastError() != ERROR_IO_PENDING || !operation.Wait(pipe, stopped, 2000, wrote))) return;
    if (wrote != bytes.size()) return;
    std::array<BYTE, 1> finished{};
    ReadExactly(pipe, stopped, finished);
}

template<typename Serve>
void ServePipe(HANDLE pipe, HANDLE stopped, const Peer& peer, Serve serve) {
    while (WaitForSingleObject(stopped, 0) == WAIT_TIMEOUT && Connected(pipe, stopped)) {
        if (peer.Owns(pipe)) {
            try { serve(); }
            catch (...) {}
        }
        DisconnectNamedPipe(pipe);
    }
}
}

struct ModBroker::State {
    std::wstring gameName = L"\\\\.\\pipe\\ofsf-mod-control-" + NewId();
    std::wstring bridgeName = L"\\\\.\\pipe\\ofsf-mod-resume-" + NewId();
    std::wstring created = CreationTime(GetCurrentProcess());
    winrt::handle stopped{CreateEventW(nullptr, TRUE, FALSE, nullptr)};
    winrt::handle gamePipe = PrivatePipe(gameName);
    winrt::handle bridgePipe = PrivatePipe(bridgeName);
    Peer game, bridge;
    Request request;
    std::mutex mutex;
    std::wstring resume;
    std::jthread gameWorker, bridgeWorker;

    explicit State(Request callback) : request(std::move(callback)) {
        if (!stopped) throw Error(L"无法初始化本机 Mod 控制接口。");
        try {
            gameWorker = std::jthread([this] {
                ServePipe(gamePipe.get(), stopped.get(), game, [this] { Control(); });
            });
            bridgeWorker = std::jthread([this] {
                ServePipe(bridgePipe.get(), stopped.get(), bridge, [this] { ReceiveResume(); });
            });
        } catch (...) {
            SetEvent(stopped.get());
            throw;
        }
    }

    ~State() {
        SetEvent(stopped.get());
        if (bridgeWorker.joinable()) bridgeWorker.join();
        if (gameWorker.joinable()) gameWorker.join();
        SecureZeroMemory(resume.data(), resume.size() * sizeof(wchar_t));
    }

    void ReceiveResume() {
        std::array<BYTE, 51> frame{};
        if (!ReadExactly(bridgePipe.get(), stopped.get(), frame) ||
            frame[0] || frame[1] || frame[2] || frame[3] != 47) return;
        std::wstring value(frame.begin() + 4, frame.end());
        SecureZeroMemory(frame.data(), frame.size());
        if (!IsToken(value, L"ofr_", 43)) return;
        {
            std::scoped_lock lock(mutex);
            SecureZeroMemory(resume.data(), resume.size() * sizeof(wchar_t));
            resume = std::move(value);
        }
        const std::array<BYTE, 1> accepted{1};
        WriteReply(bridgePipe.get(), stopped.get(), accepted);
    }

    void Control() {
        std::array<BYTE, 6> frame{};
        if (!ReadExactly(gamePipe.get(), stopped.get(), frame) || frame[0] || frame[1] || frame[2] ||
            frame[3] != 2 || frame[4] != 1 || (frame[5] != 1 && frame[5] != 2)) return;
        const bool revoke = frame[5] == 2;
        ModRoleReply result;
        std::wstring credential;
        {
            std::scoped_lock lock(mutex);
            credential = resume;
        }
        try {
            if (!credential.empty()) result = request(credential, revoke);
        } catch (...) {}
        SecureZeroMemory(credential.data(), credential.size() * sizeof(wchar_t));
        const BYTE length = !revoke && result.status == 0 ? 42 : 10;
        std::array<BYTE, 46> reply{};
        reply[3] = length;
        reply[4] = 1;
        reply[5] = result.status;
        for (size_t i = 0; i < 8; ++i) reply[6 + i] = static_cast<BYTE>(result.generation >> (56 - 8 * i));
        if (length == 42) std::copy(result.ticket.begin(), result.ticket.end(), reply.begin() + 14);
        WriteReply(gamePipe.get(), stopped.get(), std::span<const BYTE>(reply).first(length + 4));
        SecureZeroMemory(result.ticket.data(), result.ticket.size());
        SecureZeroMemory(reply.data(), reply.size());
    }
};

ModBroker::ModBroker(Request request) : state_(std::make_unique<State>(std::move(request))) {}
ModBroker::~ModBroker() = default;
void ModBroker::SetGame(HANDLE process) { state_->game.Assign(process); }
void ModBroker::SetBridge(HANDLE process) { state_->bridge.Assign(process); }
#ifdef OF_LAUNCHER_TEST_HOOKS
void ModBroker::SetTestResume(std::wstring token) {
    if (!IsToken(token, L"ofr_", 43)) throw Error(L"测试续连凭据无效。");
    std::scoped_lock lock(state_->mutex);
    state_->resume = std::move(token);
}
#endif

void ModBroker::ConfigureGame(Environment& environment) const {
    environment[L"OFSF_MANAGED_CONTROL_PIPE"] = state_->gameName;
    environment[L"OFSF_MANAGED_CONTROL_PID"] = std::to_wstring(GetCurrentProcessId());
    environment[L"OFSF_MANAGED_CONTROL_CREATED"] = state_->created;
}

void ModBroker::ConfigureBridge(Environment& environment) const {
    environment[L"OF_LAUNCHER_MOD_RESUME_PIPE"] = state_->bridgeName;
    environment[L"OF_LAUNCHER_MOD_CONTROL_PID"] = std::to_wstring(GetCurrentProcessId());
    environment[L"OF_LAUNCHER_MOD_CONTROL_CREATED"] = state_->created;
}
}
