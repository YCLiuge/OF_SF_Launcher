#include <winsock2.h>
#include <iphlpapi.h>
#include "host.h"
#include "resource.h"
#include <shellapi.h>
#include <wincrypt.h>

namespace of {
namespace {
std::wstring PowerShellString(std::wstring_view value) {
    std::wstring literal(1, L'\'');
    for (const auto character : value) {
        // PowerShell also parses typographic single quotes as string delimiters.
        if (std::wstring_view(L"'\u2018\u2019\u201a\u201b").find(character) != std::wstring_view::npos)
            literal += character;
        literal += character;
    }
    return literal + L"'";
}

struct ServerFiles { fs::path executable, resources; };

// Windows PowerShell can exit with 0xffffffff before running the ~19K-character
// inline command. Keep the command line short, and let -File enforce system policy.
// Only embedded text goes into this request's file. Settings stay in the environment.
struct HostScript {
    fs::path path;
    winrt::file_handle reader;

    void Prepare(const fs::path& target) {
        // Windows PowerShell 5.1 needs a BOM to preserve Chinese diagnostics.
        const auto source = std::string("\xef\xbb\xbf") + winrt::to_string(
            EmbeddedText(IDR_PRIVATE_DATABASE) + L"\n" + EmbeddedText(IDR_LOCAL_SERVER));
        winrt::file_handle writer(CreateFileW(target.c_str(), GENERIC_WRITE, 0, nullptr,
                                             CREATE_NEW, FILE_ATTRIBUTE_TEMPORARY, nullptr));
        if (!writer) throw Error(L"无法在区服目录创建开服脚本。" + ErrorText(GetLastError()));
        path = target;
        DWORD written = 0;
        if (!WriteFile(writer.get(), source.data(), static_cast<DWORD>(source.size()), &written, nullptr) ||
            written != source.size()) throw Error(L"无法完整写入本地开服脚本。");
        writer.close();

        // Verify the reopened file and deny writes and renames until the helper exits.
        reader.attach(CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                                  OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
        LARGE_INTEGER size{};
        std::string bytes(source.size(), '\0');
        DWORD read = 0;
        if (!reader || !GetFileSizeEx(reader.get(), &size) || size.QuadPart != static_cast<LONGLONG>(source.size()) ||
            !ReadFile(reader.get(), bytes.data(), written, &read, nullptr) || read != written || bytes != source)
            throw Error(L"无法核验本地开服脚本，已取消操作。请检查目录权限和系统安全提示。");
    }

    ~HostScript() {
        reader.close();
        if (!path.empty()) DeleteFileW(path.c_str());
    }
};

ServerFiles ResolveServer(const fs::path& folder) {
    if (!folder.is_absolute()) return {};
    std::error_code ec;
    for (const ServerFiles& files : {ServerFiles{folder / L"of-game-server.exe", folder / L"resources"},
            ServerFiles{folder / L"target" / L"release" / L"of-game-server.exe",
                        folder.parent_path() / L"OF_SF" / L"OverField-Server" / L"resources"}}) {
        if (fs::is_regular_file(files.executable, ec) && fs::is_directory(files.resources / L"data", ec)) return files;
    }
    return {};
}

fs::path PostgresBin(const fs::path& kit) {
    std::error_code error;
    for (const auto& bin : {kit / L"postgres" / L"bin", ExecutableFolder() / L"host" / L"postgres" / L"bin",
                            kit / L".local" / L"pg" / L"bin"}) {
        if (bin.is_absolute() && fs::is_regular_file(bin / L"psql.exe", error) &&
            fs::is_regular_file(bin / L"pg_ctl.exe", error) && fs::is_regular_file(bin / L"initdb.exe", error)) return bin;
    }
    return {};
}

bool OwnsAdminListener(const fs::path& world, const HostStatus& server) {
    if (!server.running || !server.adminPort) return false;
    const auto record = ReadObject(world / L"rust-host.json");
    if (record.GetNamedNumber(L"adminPort", 0) != server.adminPort) return false;
    const auto pid = static_cast<DWORD>(record.GetNamedNumber(L"pid", 0));
    winrt::handle process(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, pid));
    FILETIME created{}, exited{}, kernel{}, user{};
    if (!process || !GetProcessTimes(process.get(), &created, &exited, &kernel, &user)) return false;
    const auto ticks = (static_cast<ULONGLONG>(created.dwHighDateTime) << 32) | created.dwLowDateTime;
    if (Text(record, L"created") != std::to_wstring(ticks)) return false;
    DWORD size = 0;
    if (GetExtendedTcpTable(nullptr, &size, FALSE, AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0) != ERROR_INSUFFICIENT_BUFFER) return false;
    std::vector<BYTE> buffer(size);
    if (GetExtendedTcpTable(buffer.data(), &size, FALSE, AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0) != NO_ERROR) return false;
    const auto table = reinterpret_cast<const MIB_TCPTABLE_OWNER_PID*>(buffer.data());
    for (DWORD index = 0; index < table->dwNumEntries; ++index) {
        const auto& row = table->table[index];
        if (row.dwOwningPid == pid && row.dwLocalAddr == htonl(INADDR_LOOPBACK) &&
            ntohs(static_cast<u_short>(row.dwLocalPort)) == server.adminPort &&
            WaitForSingleObject(process.get(), 0) == WAIT_TIMEOUT) return true;
    }
    return false;
}
}

fs::path FindServerKit(const fs::path& directory) {
    if (!directory.is_absolute()) return {};
    for (const auto& kit : {directory / L"OverField-Server", directory}) {
        std::error_code error;
        if (fs::is_regular_file(kit / L"of.py", error) &&
            fs::is_regular_file(kit / L"runtime-win64" / L"python.exe", error)) return kit;
    }
    return {};
}

fs::path FindHostKit(const fs::path& directory) {
    if (!directory.is_absolute()) return {};
    for (const auto& kit : {directory / L"host", directory}) {
        if (!ResolveServer(kit).executable.empty()) return kit;
    }
    if (directory.parent_path().filename() == L"artifacts" &&
        directory.parent_path().parent_path().filename() == L"OF_Launcher_Cpp") {
        auto workspace = directory.parent_path().parent_path().parent_path() / L"OF_SF_Rebuild";
        if (!ResolveServer(workspace).executable.empty()) return workspace;
    }
    return {};
}

HostStatus RunHost(const fs::path& kit, const fs::path& world, HostAction action,
                   unsigned port, std::wstring_view address, std::wstring_view database,
                   const ProgressSink& progress) {
    if (action == HostAction::Start) ReportStage(progress, LaunchStage::PrepareHost);
    const auto files = ResolveServer(kit);
    if (action == HostAction::Start && files.executable.empty()) throw Error(L"未找到本地服务端。请解压完整启动器包，或在本地服设置中选择服务端目录。");
    fs::create_directories(world);
    const auto requestId = NewId();
    const auto response = world / (requestId + L".json");
    auto environment = InheritedEnvironment(L"OF_LAUNCH_");
    winrt::handle spawned;
    if (action == HostAction::Start && progress) {
        const auto name = L"Local\\OFLauncher-HostSpawn-" + requestId;
        spawned.attach(CreateEventW(nullptr, TRUE, FALSE, name.c_str()));
        if (spawned) environment[L"OF_LAUNCH_SPAWN_EVENT"] = name;
    }
    if (action == HostAction::Start && !database.empty()) environment[L"OFSF_DATABASE_URL"] = database;
    environment[L"OF_LAUNCH_ACTION"] = action == HostAction::Start ? L"start" : action == HostAction::Stop ? L"stop" : L"status";
    environment[L"OF_LAUNCH_BINARY"] = files.executable.native();
    environment[L"OF_LAUNCH_RESOURCES"] = files.resources.native();
    environment[L"OF_LAUNCH_WORLD"] = world.native();
    environment[L"OF_LAUNCH_RESULT"] = response.native();
    environment[L"OF_LAUNCH_PORT"] = std::to_wstring(port);
    environment[L"OF_LAUNCH_ADDRESS"] = address;
    environment[L"OF_LAUNCH_PG_BIN"] = PostgresBin(kit).native();
    HostScript script;
    script.Prepare(world / (requestId + L".ps1"));
    auto process = StartProcess(SystemPowerShell(), world,
        {L"-NoLogo", L"-NoProfile", L"-NonInteractive", L"-File", script.path.native()}, &environment, CREATE_NO_WINDOW);
    const DWORD timeout = action == HostAction::Status ? 15000 : 215000;
    DWORD remaining = timeout;
    if (spawned) {
        const auto began = GetTickCount64();
        HANDLE events[] = {spawned.get(), process.handle.get()};
        const auto signaled = WaitForMultipleObjects(2, events, FALSE, timeout);
        if (signaled == WAIT_OBJECT_0) ReportStage(progress, LaunchStage::WaitForHost);
        const auto elapsed = GetTickCount64() - began;
        remaining = elapsed < timeout ? timeout - static_cast<DWORD>(elapsed) : 0;
    }
    const auto wait = WaitForSingleObject(process.handle.get(), remaining);
    if (wait != WAIT_OBJECT_0) {
        TerminateProcess(process.handle.get(), 1);
        WaitForSingleObject(process.handle.get(), 3000);
        throw Error(L"本地开服操作超时，已结束本次开服进程。请刷新状态后重试。");
    }
    DWORD exit = 0;
    if (!GetExitCodeProcess(process.handle.get(), &exit)) throw Error(L"读取开服助手退出码失败。" + ErrorText(GetLastError()));
    if (exit) {
        wchar_t code[12]{};
        swprintf_s(code, L"0x%08lX", exit);
        throw Error(std::wstring(L"本地开服助手退出（") + code + L"）。请检查 PowerShell 脚本执行策略、系统安全提示和存档目录权限。");
    }
    auto data = ReadObject(response, 64 * 1024);
    std::error_code removeError;
    fs::remove(response, removeError);
    if (!data.GetNamedBoolean(L"ok", false)) throw Error(Text(data, L"message"));
    HostStatus result;
    result.running = data.GetNamedBoolean(L"running", false);
    result.active = data.GetNamedBoolean(L"active", false);
    const auto returnedPort = data.GetNamedNumber(L"port", 0);
    if (returnedPort < 1024 || returnedPort > 65535 || returnedPort != static_cast<unsigned>(returnedPort)) {
        throw Error(L"本地开服组件返回了无效端口。");
    }
    result.port = static_cast<unsigned>(returnedPort);
    const auto adminPort = data.GetNamedNumber(L"adminPort", 0);
    if (adminPort >= 1024 && adminPort <= 65535 && adminPort == static_cast<unsigned>(adminPort)) {
        result.adminPort = static_cast<unsigned>(adminPort);
        result.hasAdminPassword = data.GetNamedBoolean(L"hasAdminPassword", false);
    }
    result.address = Text(data, L"listen");
    result.invite = Text(data, L"invite");
    for (const auto& item : data.GetNamedArray(L"addresses", JsonArray())) result.addresses.emplace_back(item.GetString());
    if (result.running && result.invite.empty()) throw Error(L"本机区服尚未生成联机地址。");
    if (action == HostAction::Start && result.running) ReportStage(progress, LaunchStage::HostReady);
    return result;
}

void OpenHostManager(HWND owner, const fs::path& world, const HostStatus& server) {
    if (!OwnsAdminListener(world, server)) throw Error(L"管理端当前尚未就绪，请刷新本地服状态。");
    const auto url = L"http://127.0.0.1:" + std::to_wstring(server.adminPort) + L"/admin/";
    if (reinterpret_cast<INT_PTR>(ShellExecuteW(owner, L"open", url.c_str(), nullptr, nullptr, SW_SHOWNORMAL)) <= 32) {
        throw Error(L"无法打开默认浏览器。");
    }
}

void CopyHostAdminPassword(HWND owner, const fs::path& world, const HostStatus& server) {
    if (!server.hasAdminPassword || !OwnsAdminListener(world, server)) throw Error(L"当前管理端尚未就绪。");
    const auto encrypted = Text(ReadObject(world / L"private-postgres" / L"profile.json"), L"rootPassword");
    DWORD size = 0;
    if (!CryptStringToBinaryW(encrypted.c_str(), 0, CRYPT_STRING_HEXRAW, nullptr, &size, nullptr, nullptr) || !size) {
        throw Error(L"无法读取管理密码。");
    }
    std::vector<BYTE> bytes(size);
    DATA_BLOB cipher{size, bytes.data()}, plain{};
    if (!CryptStringToBinaryW(encrypted.c_str(), 0, CRYPT_STRING_HEXRAW, bytes.data(), &size, nullptr, nullptr) ||
        !CryptUnprotectData(&cipher, nullptr, nullptr, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &plain)) {
        throw Error(L"请使用创建本地服的 Windows 账户复制管理密码。");
    }
    HGLOBAL block = GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, plain.cbData + sizeof(wchar_t));
    void* chars = block ? GlobalLock(block) : nullptr;
    if (chars) { memcpy(chars, plain.pbData, plain.cbData); GlobalUnlock(block); }
    SecureZeroMemory(plain.pbData, plain.cbData);
    LocalFree(plain.pbData);
    if (!chars || !OpenClipboard(owner)) {
        if (block) GlobalFree(block);
        throw Error(L"剪贴板正忙，请重试。");
    }
    bool copied = EmptyClipboard() != FALSE;
    if (copied) {
        const auto exclude = RegisterClipboardFormatW(L"ExcludeClipboardContentFromMonitorProcessing");
        HGLOBAL marker = GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, sizeof(DWORD));
        if (!marker || !exclude || !SetClipboardData(exclude, marker)) {
            if (marker) GlobalFree(marker);
            copied = false;
        } else {
            copied = SetClipboardData(CF_UNICODETEXT, block) != nullptr;
        }
    }
    CloseClipboard();
    if (!copied) { GlobalFree(block); throw Error(L"复制管理密码失败。"); }
}

void AllowLan(HWND owner, const fs::path& kit, const HostStatus& server) {
    if (!server.running || server.address == L"127.0.0.1") throw Error(L"请先在局域网地址上启动服务。");
    const auto shell = SystemPowerShell();
    const auto port = std::to_wstring(server.port);
    const auto name = L"OFLauncher-LAN-" + server.address + L"-" + port;
    const std::wstring script = L"$ErrorActionPreference='Stop'\n$argsForRule=@{Name=" + PowerShellString(name) +
        L"; Program=" + PowerShellString(ResolveServer(kit).executable.native()) +
        L"; LocalAddress=" + PowerShellString(server.address) + L"; LocalPort=" + port +
        L"; RemoteAddress='LocalSubnet'; Protocol='TCP'; Direction='Inbound'; Profile='Private'; Action='Allow'; Enabled='True'}\n"
        L"if (Get-NetFirewallRule -Name $argsForRule.Name -ErrorAction SilentlyContinue) {"
        L" Set-NetFirewallRule @argsForRule | Out-Null }"
        L" else { New-NetFirewallRule @argsForRule -DisplayName 'OF Launcher LAN' | Out-Null }";
    const auto args = JoinArguments(PowerShellCommand(script));
    SHELLEXECUTEINFOW call{};
    call.cbSize = sizeof(call);
    call.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC;
    call.hwnd = owner;
    call.lpVerb = L"runas";
    call.lpFile = shell.c_str();
    call.lpParameters = args.c_str();
    call.nShow = SW_HIDE;
    if (!ShellExecuteExW(&call)) throw Error(L"防火墙放行未完成。" + ErrorText(GetLastError()));
    winrt::handle process(call.hProcess);
    if (!process || WaitForSingleObject(process.get(), 10000) != WAIT_OBJECT_0) {
        throw Error(L"未能确认防火墙规则是否已应用。");
    }
    DWORD exit = 0;
    if (!GetExitCodeProcess(process.get(), &exit) || exit) throw Error(L"Windows 防火墙未接受该局域网规则。");
}
}
