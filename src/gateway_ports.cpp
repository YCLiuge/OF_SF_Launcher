#include <winsock2.h>
#include "online.h"
#include "stock_client.h"
#include "resource.h"

namespace of {
namespace {
struct Sockets {
    WSADATA data{};
    int error = WSAStartup(MAKEWORD(2, 2), &data);
    ~Sockets() { if (!error) WSACleanup(); }
};

// Keep both ports reserved while the package publishes its new route.
struct LocalPort {
    SOCKET socket_ = INVALID_SOCKET;
    unsigned number = 0;
    ~LocalPort() { if (socket_ != INVALID_SOCKET) closesocket(socket_); }

    int Reserve(unsigned port) {
        static Sockets network;
        if (network.error) return network.error;
        if (socket_ != INVALID_SOCKET) closesocket(socket_);
        socket_ = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        if (socket_ == INVALID_SOCKET) return WSAGetLastError();
        BOOL exclusive = TRUE;
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        address.sin_port = htons(static_cast<u_short>(port));
        int length = sizeof(address);
        if (setsockopt(socket_, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, reinterpret_cast<const char*>(&exclusive),
                       sizeof(exclusive)) == SOCKET_ERROR ||
            bind(socket_, reinterpret_cast<sockaddr*>(&address), sizeof(address)) == SOCKET_ERROR ||
            getsockname(socket_, reinterpret_cast<sockaddr*>(&address), &length) == SOCKET_ERROR)
            return WSAGetLastError();
        number = ntohs(address.sin_port);
        return 0;
    }
};

void PublishPorts(const Instance& client, const fs::path& home, unsigned dispatch, unsigned game) {
    auto environment = PlayerEnvironment(L"OF_");
    const auto python = client.kit / L"runtime-win64" / L"python.exe";
    auto helper = StartProcess(python, client.kit,
        {L"-I", L"-B", L"-c", EmbeddedText(IDR_MANAGED_PORTS), home.native(),
         std::to_wstring(client.dispatchPort), std::to_wstring(client.gamePort),
         std::to_wstring(dispatch), std::to_wstring(game)}, &environment, CREATE_NO_WINDOW);
    DWORD code{};
    const auto wait = WaitForSingleObject(helper.handle.get(), 120000);
    if (wait == WAIT_TIMEOUT) {
        // Its journal permits the next launch to complete an interrupted publication.
        TerminateProcess(helper.handle.get(), 4);
        WaitForSingleObject(helper.handle.get(), 3000);
        throw Error(L"玩家包更新连接配置超时。请检查磁盘后重新启动游戏。");
    }
    if (wait != WAIT_OBJECT_0 || !GetExitCodeProcess(helper.handle.get(), &code))
        throw Error(L"无法读取玩家包的端口调整结果。");
    if (code == 2) throw Error(L"玩家包的连接配置已自定义，或不支持自动换端口。请用该分支的工具设置可用端口。");
    if (code == 3) throw Error(L"玩家包正在使用。请退出该游戏和使用它的其他启动器后重试。");
    if (code) throw Error(L"无法更新玩家包的连接配置。请检查目录写入权限和剩余磁盘空间后重试。");
}

bool Unavailable(int error) { return error == WSAEACCES || error == WSAEADDRINUSE; }
}

int LoopbackBindError(unsigned port) { LocalPort probe; return probe.Reserve(port); }

std::wstring PortIssue(const wchar_t* role, unsigned port, int error) {
    const auto name = std::wstring(role) + L"端口 " + std::to_wstring(port);
    if (error == WSAEADDRINUSE) return name + L" 已被占用。请关闭占用端口的程序后重试。";
    return L"Windows 拒绝绑定" + name + L"（" + std::to_wstring(error) + L"）。请在玩家包和启动器中选择相同的可用端口。";
}

void ResolveGatewayPorts(Instance& client) {
    const auto folder = client.exe.parent_path();
    const auto home = folder.parent_path();
    const bool stock = HasStockRoute(client);
    const bool managed = client.portMode == PortMode::Package &&
        !_wcsicmp(folder.filename().c_str(), L"Client") && !_wcsicmp(client.exe.filename().c_str(), L"launcher.exe");
    if (managed && !stock && fs::exists(home / L".of-launcher-ports.pending.json")) {
        PublishPorts(client, home, client.dispatchPort, client.gamePort);
        const auto ports = ReadObject(home / L"player-ports.json", 4096);
        const auto http = ports.GetNamedNumber(L"http"), game = ports.GetNamedNumber(L"game");
        if (http < 1 || http > 65535 || game < 1 || game > 65535 ||
            http != static_cast<unsigned>(http) || game != static_cast<unsigned>(game) || http == game)
            throw Error(L"恢复后的玩家包端口配置无效。");
        client.dispatchPort = static_cast<unsigned>(http);
        client.gamePort = static_cast<unsigned>(game);
    }
    LocalPort dispatch, game;
    const int dispatchError = dispatch.Reserve(client.dispatchPort);
    const int gameError = game.Reserve(client.gamePort);
    if (!dispatchError && !gameError) return;
    const auto issue = dispatchError ? PortIssue(L"派发", client.dispatchPort, dispatchError)
                                     : PortIssue(L"游戏", client.gamePort, gameError);
    if (!managed || (dispatchError && !Unavailable(dispatchError)) || (gameError && !Unavailable(gameError)))
        throw Error(issue);
    if ((dispatchError && dispatch.Reserve(0)) || (gameError && game.Reserve(0)))
        throw Error(L"Windows 未能分配新的本机网关端口。");
    const auto nextDispatch = dispatchError ? dispatch.number : client.dispatchPort;
    const auto nextGame = gameError ? game.number : client.gamePort;
    try { if (!stock) PublishPorts(client, home, nextDispatch, nextGame); }
    catch (const Error& failure) {
        throw Error(L"本机" + std::wstring(dispatchError ? L"派发" : L"游戏") + L"端口 " +
                    std::to_wstring(dispatchError ? client.dispatchPort : client.gamePort) + L" 不可用。" + failure.message);
    }
    client.dispatchPort = nextDispatch;
    client.gamePort = nextGame;
}
}
