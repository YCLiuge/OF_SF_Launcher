#include "stock_client.h"
#include "host.h"
#include "online.h"

#include <array>
#include <bcrypt.h>
#include <fstream>
#include <memory>

namespace of {
namespace {
constexpr auto routeModule = L"Mods/OFRetailRoute.dll";
constexpr auto generatorFolder = L"MelonLoader/Dependencies/Il2CppAssemblyGenerator";

fs::path StockFiles(const fs::path& kit) { return kit.parent_path() / L"stock-client"; }

void RequireComponent(const fs::path& file) {
    std::error_code error;
    if (!fs::is_regular_file(file, error))
        throw Error(L"联机组件缺失或无法读取 " + file.filename().wstring() + L"。请核对发行包和 Windows 保护历史。");
}

void CheckStockLoader(const fs::path& root) {
    for (const auto* name : {L"version.dll", L"MelonLoader/net6/MelonLoader.dll", routeModule, L"Mods/OFChannelLogin.dll"})
        RequireComponent(root / name);
}

void RefreshRouteModule(const fs::path& source, const fs::path& installed) {
    RequireComponent(source);
    const auto size = fs::file_size(source);
    if (!size || size > 128 * 1024) throw Error(L"发行包内的区服组件大小无效。");
    std::string latest(static_cast<size_t>(size), '\0');
    std::ifstream module(source, std::ios::binary);
    if (!module.read(latest.data(), latest.size())) throw Error(L"无法读取区服组件。");
    std::error_code error;
    if (fs::file_size(installed, error) == size) {
        std::string current(latest.size(), '\0');
        std::ifstream cached(installed, std::ios::binary);
        if (cached.read(current.data(), current.size()) && current == latest) return;
    }
    WriteAtomically(installed, latest);
}

fs::path CacheRoot(const fs::path& game, const fs::path& state) {
    if (SameVolume(game, state)) return state / L"stock-clients";
    const auto launcher = ExecutableFolder();
    if (SameVolume(game, launcher)) return launcher / L".of-launcher-clients";
    return game.parent_path().parent_path() / L".of-launcher-clients";
}

bool CacheBelongsTo(const fs::path& home, const Instance& stock) {
    try {
        const auto owner = ReadObject(home / L"client-config.json", 16 * 1024);
        return Text(owner, L"instance") == stock.id && SameClientEntry(Text(owner, L"source"), stock.exe);
    } catch (const winrt::hresult_error&) { return false; }
      catch (const std::exception&) { return false; }
}

struct TemporaryDirectory {
    explicit TemporaryDirectory(const fs::path& parent) : path(parent / (L".preparing-" + NewId())) {
        if (!fs::create_directory(path)) throw Error(L"无法创建客户端暂存目录。");
    }
    ~TemporaryDirectory() { std::error_code ignore; fs::remove_all(path, ignore); }
    fs::path path;
};

void StageFiles(const fs::path& source, const fs::path& cache, const fs::path& loader, const std::wstring& id) {
    TemporaryDirectory stage(cache.parent_path());
    const auto client = stage.path / L"Client";
    fs::create_directory(client);
    for (const auto* name : {L"launcher.exe", L"GameAssembly.dll", L"UnityPlayer.dll", L"baselib.dll", L"version"})
        fs::copy_file(source.parent_path() / name, client / name);
    const auto crashHandler = source.parent_path() / L"UnityCrashHandler64.exe";
    if (fs::is_regular_file(crashHandler)) fs::copy_file(crashHandler, client / crashHandler.filename());

    const auto sourceData = source.parent_path() / L"launcher_Data";
    const auto data = client / L"launcher_Data";
    constexpr auto shared = L"StreamingAssets/yoo/DefaultPackage";
    fs::create_directory(data);
    for (auto item = fs::recursive_directory_iterator(sourceData); item != fs::recursive_directory_iterator(); ++item) {
        const auto relative = item->path().lexically_relative(sourceData);
        const auto target = data / relative;
        const auto attributes = GetFileAttributesW(item->path().c_str());
        if (attributes == INVALID_FILE_ATTRIBUTES) throw Error(L"无法读取原版游戏资源。");
        if (attributes & FILE_ATTRIBUTE_REPARSE_POINT)
            throw Error(L"原版游戏资源包含重定向路径。请选择实际的安装目录。");
        if (attributes & FILE_ATTRIBUTE_DIRECTORY) {
            const auto name = relative.filename().wstring();
            if (_wcsicmp(name.c_str(), L"cache") == 0 || _wcsicmp(name.c_str(), L"logs") == 0) {
                item.disable_recursion_pending();
                continue;
            }
            fs::create_directory(target);
        } else if (_wcsicmp(relative.parent_path().generic_wstring().c_str(), shared) == 0 &&
                   _wcsicmp(relative.extension().c_str(), L".bundle") == 0) {
            if (!CreateHardLinkW(target.c_str(), item->path().c_str(), nullptr))
                throw Error(L"无法复用原版资源。缓存目录需位于游戏所在的支持硬链接的磁盘卷。" + ErrorText(GetLastError()));
        } else {
            const auto type = relative.extension();
            if (type != L".log" && type != L".dmp" && type != L".tmp")
                fs::copy_file(item->path(), target);
        }
    }
    fs::copy(loader, client, fs::copy_options::recursive);
    JsonObject owner;
    SetText(owner, L"instance", id);
    SetText(owner, L"source", source.native());
    WriteAtomically(stage.path / L"client-config.json", winrt::to_string(owner.Stringify()));
    fs::rename(stage.path, cache);
}

std::string GameAssemblyCacheKey(const fs::path& path) {
    winrt::file_handle file(CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                                       FILE_FLAG_SEQUENTIAL_SCAN, nullptr));
    LARGE_INTEGER size{};
    if (!file || !GetFileSizeEx(file.get(), &size) || size.QuadPart <= 0 || size.QuadPart > MAXDWORD)
        throw Error(L"无法读取互操作组件的游戏版本缓存键。");
    winrt::handle mapping(CreateFileMappingW(file.get(), nullptr, PAGE_READONLY, 0, 0, nullptr));
    const std::unique_ptr<void, decltype(&UnmapViewOfFile)> bytes(
        mapping ? MapViewOfFile(mapping.get(), FILE_MAP_READ, 0, 0, 0) : nullptr, UnmapViewOfFile);
    std::array<UCHAR, 64> digest{};
    BCRYPT_ALG_HANDLE algorithm{};
    if (!bytes || BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA512_ALGORITHM, nullptr, 0) < 0)
        throw Error(L"无法计算互操作组件的版本缓存键。");
    const auto status = BCryptHash(algorithm, nullptr, 0, static_cast<PUCHAR>(bytes.get()),
                                   static_cast<ULONG>(size.QuadPart), digest.data(), static_cast<ULONG>(digest.size()));
    BCryptCloseAlgorithmProvider(algorithm, 0);
    if (status < 0) throw Error(L"无法计算互操作组件的版本缓存键。");
    std::string key;
    for (const auto value : digest) {
        constexpr auto hex = "0123456789ABCDEF";
        key += hex[value >> 4];
        key += hex[value & 0x0f];
    }
    return key;
}

void RunTool(const fs::path& exe, const std::vector<std::wstring>& arguments, const Environment& environment) {
    auto tool = StartProcess(exe, exe.parent_path(), arguments, &environment, CREATE_NO_WINDOW);
    const auto wait = WaitForSingleObject(tool.handle.get(), 300000);
    if (wait == WAIT_TIMEOUT) {
        TerminateProcess(tool.handle.get(), 1);
        WaitForSingleObject(tool.handle.get(), 3000);
        throw Error(exe.filename().wstring() + L" 准备超时，请重试。");
    }
    DWORD code{};
    if (wait != WAIT_OBJECT_0 || !GetExitCodeProcess(tool.handle.get(), &code) || code)
        throw Error(exe.filename().wstring() + L" 无法生成客户端组件，退出码 " + std::to_wstring(code) + L"。");
}

void GenerateInterop(const Instance& client, const fs::path& state) {
    const auto launch = PrepareClientPath(client, state);
    TemporaryDirectory stage(launch.exe.parent_path().parent_path());
    const auto source = launch.exe.parent_path();
    const auto generator = source / generatorFolder;
    const auto assembly = source / L"GameAssembly.dll";
    const auto dump = stage.path / L"dump";
    const auto output = source / L"MelonLoader/Il2CppAssemblies";
    auto environment = PlayerEnvironment(L"OF_");
    environment[L"DOTNET_ROOT"] = environment[L"DOTNET_ROOT_X64"] = client.runtime.native();
    environment[L"TEMP"] = environment[L"TMP"] = stage.path.native();
    environment[L"DOTNET_BUNDLE_EXTRACT_BASE_DIR"] = (stage.path / L"dotnet-bundle").native();
    RunTool(generator / L"Cpp2IL/Cpp2IL.exe", {L"--game-path", source.native(), L"--exe-name", L"launcher",
        L"--output-as", L"dummydll", L"--use-processor", L"attributeanalyzer", L"attributeinjector",
        L"--output-to", dump.native()}, environment);
    RunTool(client.runtime / L"dotnet.exe", {L"exec", (generator / L"OFInteropGen/OFInteropGen.dll").native(),
        (source / L"MelonLoader/net6").native(), assembly.native(), dump.native(),
        (generator / L"UnityDependencies").native(), output.native()}, environment);
    if (!fs::is_regular_file(output / L"Assembly-CSharp.dll")) throw Error(L"客户端互操作程序集未生成。");

    const auto key = GameAssemblyCacheKey(assembly);
    WriteAtomically(generator / L"Config.cfg", "[Il2CppAssemblyGenerator]\nGameAssemblyHash = \"" + key +
        "\"\nUnityVersion = \"2021.3.45\"\nDumperVersion = \"2022.1.0-pre-release.21\"\n"
        "DumperSCRSVersion = \"2022.1.0-pre-release.21\"\nOldFiles = []\n");
}
}

fs::path StockClientRuntime(const fs::path& kit) { return StockFiles(kit) / L"dotnet"; }

fs::path FindStockClientKit(const fs::path& directory) {
    const auto kit = FindServerKit(directory);
    std::error_code error;
    if (!kit.empty() && (fs::is_regular_file(StockFiles(kit) / L"SOURCES.txt", error) ||
        (fs::is_regular_file(StockFiles(kit) / L"loader" / routeModule, error) &&
         fs::is_regular_file(StockClientRuntime(kit) / L"dotnet.exe", error)))) return kit;
    return {};
}

bool HasStockRoute(const Instance& client) {
    std::error_code error;
    const auto directory = client.exe.parent_path();
    return fs::is_regular_file(directory / routeModule, error) ||
           (_wcsicmp(directory.filename().c_str(), L"Client") == 0 &&
            fs::is_regular_file(directory.parent_path() / L".stock-ready", error));
}

void CheckStockRuntime(const Instance& client) {
    CheckStockLoader(client.exe.parent_path());
    RequireComponent(client.runtime / L"dotnet.exe");
}

fs::path PreparedStockDirectory(const Instance& stock, const fs::path& state) {
    if (state.empty() || stock.kit.empty()) return {};
    const auto home = CacheRoot(stock.exe, state) / stock.id;
    std::error_code error;
    if (!fs::is_regular_file(home / L".stock-ready", error) ||
        !fs::is_regular_file(home / L"Client/launcher.exe", error) || !CacheBelongsTo(home, stock)) return {};
    return home / L"Client";
}

Instance PrepareStockClient(const Instance& stock, const fs::path& state, const ProgressSink& progress) {
    ReportStage(progress, LaunchStage::PrepareClient);
    const auto root = CacheRoot(stock.exe, state);
    std::error_code error;
    fs::create_directories(root, error);
    if (error) throw Error(L"无法创建联机缓存。请把启动器放到游戏同一磁盘中的可写目录。");
    const auto lockPath = root / (stock.id + L".lock");
    winrt::file_handle lock(CreateFileW(lockPath.c_str(), GENERIC_WRITE, 0, nullptr, OPEN_ALWAYS,
                                       FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
    if (!lock) {
        if (GetLastError() == ERROR_SHARING_VIOLATION) throw Error(L"另一个启动器正在准备该客户端。");
        throw Error(L"无法写入联机缓存。请检查该目录的写入权限。");
    }

    const auto home = root / stock.id;
    const auto files = StockFiles(stock.kit);
    if (fs::exists(home)) {
        if (!CacheBelongsTo(home, stock)) throw Error(L"联机缓存的来源与当前游戏不匹配，请重新添加原版游戏。");
    } else {
        CheckStockLoader(files / L"loader");
        RequireComponent(files / L"loader" / generatorFolder / L"Cpp2IL/Cpp2IL.exe");
        StageFiles(stock.exe, home, files / L"loader", stock.id);
    }
    auto route = ExecutableFolder() / L"stock-client/loader" / routeModule;
    if (!fs::is_regular_file(route, error)) route = files / L"loader" / routeModule;
    RefreshRouteModule(route, home / L"Client" / routeModule);
    auto player = AddExe(home / L"Client/launcher.exe");
    player.kit = stock.kit;
    player.runtime = stock.runtime.empty() ? StockClientRuntime(stock.kit) : stock.runtime;
    if (ApplyClientDefaults(player, stock.kit, false) != ClientSetup::Ready)
        throw Error(L"准备完成的客户端缺少联机配置。");
    player.portMode = stock.portMode == PortMode::Fixed ? PortMode::Fixed : PortMode::Package;
    player.dispatchPort = stock.dispatchPort;
    player.gamePort = stock.gamePort;
    auto linked = stock;
    LinkPlayerClient(linked, player);
    if (!fs::is_regular_file(home / L".stock-ready")) {
        CheckStockRuntime(linked);
        const auto generator = linked.exe.parent_path() / generatorFolder;
        RequireComponent(generator / L"Cpp2IL/Cpp2IL.exe");
        RequireComponent(generator / L"OFInteropGen/OFInteropGen.dll");
        GenerateInterop(linked, state);
        WriteAtomically(home / L".stock-ready", "1\n");
    }
    return linked;
}
}
