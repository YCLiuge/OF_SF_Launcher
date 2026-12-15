#include "game_delivery.h"
#include "stock_client.h"
#include "host.h"
#include "online.h"
#include "mod_content.h"

#include <array>
#include <algorithm>
#include <bcrypt.h>
#include <fstream>
#include <memory>

namespace of {
namespace {
constexpr auto routeModule = L"Mods/OFRetailRoute.dll";
constexpr auto loginModule = L"Mods/OFChannelLogin.dll";
constexpr auto generatorFolder = L"MelonLoader/Dependencies/Il2CppAssemblyGenerator";
constexpr auto assembliesFolder = L"MelonLoader/Il2CppAssemblies";
constexpr auto metadataFile = L"launcher_Data/il2cpp_data/Metadata/global-metadata.dat";
constexpr auto interopRuntime = L"MelonLoader/net6/Il2CppInterop.Runtime.dll";
constexpr const wchar_t* managedLoaderFiles[]{
    L"version.dll", L"MelonLoader/net6/MelonLoader.dll", L"MelonLoader/net6/0Harmony.dll",
    interopRuntime, L"MelonLoader/net6/MelonLoader.runtimeconfig.json",
    L"UserData/Loader.cfg"
};

fs::path StockFiles(const fs::path& kit) { return kit.parent_path() / L"stock-client"; }

bool HasStockFile(const fs::path& file) {
    std::error_code error;
    const auto size = fs::file_size(file, error);
    return !error && size != 0;
}

void RequireComponent(const fs::path& file) {
    if (!HasStockFile(file))
        throw Error(L"联机组件缺失或无法读取 " + file.filename().wstring() + L"。请核对发行包和 Windows 保护历史。");
}

void CheckStockLoader(const fs::path& root) {
    for (const auto* name : {L"version.dll", L"MelonLoader/net6/MelonLoader.dll", routeModule, loginModule})
        RequireComponent(root / name);
}

std::string ReadStockFile(const fs::path& file) {
    std::error_code error;
    const auto size = fs::file_size(file, error);
    if (error || !size || size > 256ull * 1024 * 1024)
        throw Error(L"无法读取 " + file.filename().wstring() + L"。");
    std::string data(static_cast<size_t>(size), '\0');
    std::ifstream input(file, std::ios::binary);
    if (!input.read(data.data(), static_cast<std::streamsize>(data.size())))
        throw Error(L"无法读取 " + file.filename().wstring() + L"。");
    return data;
}

void RestoreStockFile(const fs::path& installed, const fs::path& source) {
    if (HasStockFile(installed)) return;
    RequireComponent(source);
    const auto data = ReadStockFile(source);
    std::error_code error;
    fs::create_directories(installed.parent_path(), error);
    if (error) throw Error(L"无法创建联机组件目录。");
    WriteAtomically(installed, data);
}

void RestoreStockBuild(const fs::path& client, const fs::path& source) {
    const auto installed = client / L"version";
    if (HasStockFile(installed)) return;
    const auto original = source / L"version";
    if (!HasStockFile(original)) throw Error(L"原版客户端缺少版本标记，无法恢复联机缓存。");
    WriteAtomically(installed, ReadStockFile(original));
}

void RestoreStockTree(const fs::path& target, const fs::path& source) {
    std::error_code error;
    for (fs::recursive_directory_iterator entry(source, error), end;
         !error && entry != end; entry.increment(error)) {
        const auto status = fs::status(entry->path(), error);
        if (error) break;
        const auto destination = target / entry->path().lexically_relative(source);
        if (fs::is_directory(status)) {
            fs::create_directories(destination, error);
            if (error) break;
        } else if (fs::is_regular_file(status) && HasStockFile(entry->path())) {
            RestoreStockFile(destination, entry->path());
        }
    }
    if (error) throw Error(L"无法恢复联机组件。");
}

bool HasStockAssemblies(const fs::path& folder) {
    return HasStockFile(folder / L"Assembly-CSharp.dll") && HasStockFile(folder / L"Il2Cppmscorlib.dll") &&
           HasStockFile(folder / L"UnityEngine.CoreModule.dll");
}

bool HasStockInteropData(const fs::path& client) {
    const auto assemblies = client / assembliesFolder;
    return HasStockAssemblies(assemblies) &&
        HasStockFile(assemblies / L"MethodAddressToToken.db") &&
        HasStockFile(assemblies / L"MethodXrefScanCache.db");
}

bool HasStockInterop(const fs::path& client) {
    return HasStockInteropData(client) && HasStockFile(client / generatorFolder / L"Config.cfg");
}

void RefreshStockModule(const fs::path& source, const fs::path& installed) {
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
    RequireReplaceable(installed);
    WriteAtomically(installed, latest);
}

void RepairStockComponents(const fs::path& client, const fs::path& loader) {
    CacheDirectories dirs;
    for (const auto* name : managedLoaderFiles) {
        dirs.CheckFile(client, name);
        RestoreStockFile(client / name, loader / name);
    }
    // Only the two launcher-owned bridge DLLs track package updates. Leave
    // user mods, configuration and generated interop assemblies intact.
    const auto bundled = ExecutableFolder() / L"stock-client/loader";
    for (const auto* name : {loginModule, routeModule}) {
        const auto& source = HasStockFile(bundled / name) ? bundled : loader;
        dirs.CheckFile(client, name);
        dirs.Hold(source.parent_path());
        dirs.Hold(source);
        dirs.Hold(source / L"Mods");
        dirs.CheckFile(source, name);
        RefreshStockModule(source / name, client / name);
    }
}

fs::path CacheRoot(const fs::path& game, const fs::path& state) {
    if (SameVolume(game, state)) return state / L"stock-clients";
    const auto launcher = ExecutableFolder();
    if (SameVolume(game, launcher)) return launcher / L".of-launcher-clients";
    return game.parent_path().parent_path() / L".of-launcher-clients";
}

bool CacheBelongsTo(const fs::path& home, const Instance& stock) {
    try {
        if (SameClientEntry(stock.exe, home / L"Client/launcher.exe")) return false;
        const auto owner = ReadObject(home / L"client-config.json", 16 * 1024);
        if (Text(owner, L"instance") != stock.id || !SameClientEntry(Text(owner, L"source"), stock.exe))
            return false;
        const auto recordedChannel = Text(owner, L"channel");
        if (!recordedChannel.empty() && recordedChannel != stock.channel) return false;
        const auto sourceBuild = ClientBuildStamp(stock.exe.parent_path());
        const auto recordedBuild = Text(owner, L"build");
        const auto cachedBuild = ClientBuildStamp(home / L"Client");
        if (!sourceBuild.empty() && !cachedBuild.empty() && cachedBuild != sourceBuild) return false;
        if (!recordedBuild.empty() && !sourceBuild.empty() && recordedBuild != sourceBuild) return false;
        // Older caches have no build field. A missing version stamp is rebuilt below only
        // when the cache itself was already recorded against this source build.
        if (recordedBuild.empty() && !sourceBuild.empty() && cachedBuild.empty()) return false;
        return true;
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

void StageFiles(const fs::path& source, const fs::path& cache, const fs::path& loader, const std::wstring& id,
                const std::wstring& channel, const ManagedModRelease* release) {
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
    if (release) InstallManagedMod(*release, client);
    JsonObject owner;
    SetText(owner, L"instance", id);
    SetText(owner, L"source", source.native());
    SetText(owner, L"channel", channel);
    SetText(owner, L"build", ClientBuildStamp(source.parent_path()));
    WriteAtomically(stage.path / L"client-config.json", winrt::to_string(owner.Stringify()));
    fs::rename(stage.path, cache);
}

std::string HashInteropInput(const fs::path& path, const wchar_t* algorithmName = BCRYPT_SHA512_ALGORITHM,
                             ULONG digestSize = 64) {
    winrt::file_handle file(CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                                       FILE_FLAG_SEQUENTIAL_SCAN, nullptr));
    LARGE_INTEGER size{};
    if (!file || !GetFileSizeEx(file.get(), &size) || size.QuadPart <= 0 || size.QuadPart > MAXDWORD)
        throw Error(L"无法读取互操作组件的版本输入 " + path.filename().wstring() + L"。");
    winrt::handle mapping(CreateFileMappingW(file.get(), nullptr, PAGE_READONLY, 0, 0, nullptr));
    const std::unique_ptr<void, decltype(&UnmapViewOfFile)> bytes(
        mapping ? MapViewOfFile(mapping.get(), FILE_MAP_READ, 0, 0, 0) : nullptr, UnmapViewOfFile);
    std::array<UCHAR, 64> digest{};
    BCRYPT_ALG_HANDLE algorithm{};
    if (!bytes || BCryptOpenAlgorithmProvider(&algorithm, algorithmName, nullptr, 0) < 0)
        throw Error(L"无法计算互操作组件的版本缓存键。");
    const auto status = BCryptHash(algorithm, nullptr, 0, static_cast<PUCHAR>(bytes.get()),
                                   static_cast<ULONG>(size.QuadPart), digest.data(), digestSize);
    BCryptCloseAlgorithmProvider(algorithm, 0);
    if (status < 0) throw Error(L"无法计算互操作组件的版本缓存键。");
    std::string key;
    key.reserve(2 * digestSize);
    for (ULONG i = 0; i < digestSize; ++i) {
        const auto value = digest[i];
        constexpr auto hex = "0123456789ABCDEF";
        key += hex[value >> 4];
        key += hex[value & 0x0f];
    }
    return key;
}

void WriteStockInteropConfig(const fs::path& generator, const std::string& key) {
    WriteAtomically(generator / L"Config.cfg", "[Il2CppAssemblyGenerator]\nGameAssemblyHash = \"" + key +
        "\"\nUnityVersion = \"2021.3.45\"\nDumperVersion = \"2022.1.0-pre-release.21\"\n"
        "DumperSCRSVersion = \"2022.1.0-pre-release.21\"\nOldFiles = []\n");
}

struct InteropInputs {
    std::string assembly, metadata;

    void Read(const fs::path& client) {
        if (assembly.empty()) assembly = HashInteropInput(client / L"GameAssembly.dll");
        if (metadata.empty()) metadata = HashInteropInput(client / metadataFile, BCRYPT_SHA256_ALGORITHM, 32);
    }
};

// Seeds are optional kit files. A different executable or metadata uses local generation.
bool StagePackagedInterop(const fs::path& seeds, const fs::path& client, const fs::path& staged,
                          InteropInputs& inputs, const ProgressSink& progress) {
    try {
        inputs.Read(client);
        const auto seedKey = winrt::to_hstring(inputs.assembly.substr(0, 16) + "-" + inputs.metadata.substr(0, 16));
        const auto seed = seeds / seedKey.c_str();
        const auto index = seed / L"manifest.json";
        if (!HasStockFile(index)) return false;
        const auto manifest = ReadObject(index, 64 * 1024);
        if (manifest.GetNamedNumber(L"format", 0) != 1 || winrt::to_string(Text(manifest, L"gameAssembly")) != inputs.assembly ||
            winrt::to_string(Text(manifest, L"metadata")) != inputs.metadata ||
            winrt::to_string(Text(manifest, L"interopRuntime")) != HashInteropInput(client / interopRuntime, BCRYPT_SHA256_ALGORITHM, 32))
            return false;

        const auto files = manifest.GetNamedObject(L"files");
        if (!files.HasKey(L"MethodAddressToToken.db") || !files.HasKey(L"MethodXrefScanCache.db")) return false;
        ReportStage(progress, LaunchStage::InstallInterop);
        fs::create_directory(staged);
        for (const auto& file : files) {
            const auto encodedName = file.Key();
            const std::wstring_view name(encodedName);
            if (name.find_first_not_of(L"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-") != name.npos ||
                (!name.ends_with(L".dll") && name != L"MethodAddressToToken.db" && name != L"MethodXrefScanCache.db"))
                return false;
            const fs::path filename(name);
            const auto input = seed / filename;
            const auto attributes = GetFileAttributesW(input.c_str());
            if (attributes == INVALID_FILE_ATTRIBUTES || attributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT))
                return false;
            const auto size = fs::file_size(input);
            if (!size || file.Value().GetNumber() != static_cast<double>(size)) return false;
            fs::copy_file(input, staged / filename);
        }
        return HasStockAssemblies(staged);
    } catch (const fs::filesystem_error&) {
        return false;
    } catch (const winrt::hresult_error&) {
        return false;
    } catch (const Error&) {
        return false;
    }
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

void CommitStockInterop(const fs::path& staged, const fs::path& output,
                        const fs::path& generator, const std::string& assemblyKey) {
    std::error_code error;
    fs::create_directories(output.parent_path(), error);
    if (error) throw Error(L"无法创建客户端互操作目录。");
    const auto previous = output.parent_path() / (L".Il2CppAssemblies.old-" + NewId());
    const bool existed = fs::exists(output, error);
    if (error) throw Error(L"无法检查旧的客户端互操作组件。");
    if (existed) {
        fs::rename(output, previous, error);
        if (error) throw Error(L"无法保留旧的客户端互操作组件。");
    }
    bool installed = false;
    try {
        fs::rename(staged, output, error);
        if (error) throw Error(L"无法保存新的客户端互操作组件。");
        installed = true;
        WriteStockInteropConfig(generator, assemblyKey);
    } catch (...) {
        std::error_code ignored;
        if (installed) fs::rename(output, staged, ignored);
        if (existed) fs::rename(previous, output, ignored);
        throw;
    }
    if (existed) {
        std::error_code ignore;
        fs::remove_all(previous, ignore);
    }
}

InteropInputs PrepareInterop(const Instance& client, const fs::path& state, const fs::path& loader,
                             const ProgressSink& progress) {
    const auto installed = client.exe.parent_path();
    InteropInputs inputs;
    std::error_code error;
    const auto bundled = ExecutableFolder() / L"stock-client/interop-v1";
    const auto configured = StockFiles(client.kit) / L"interop-v1";
    for (const auto& seeds : {bundled, configured == bundled ? fs::path{} : configured}) {
        if (seeds.empty() || !fs::is_directory(seeds, error)) continue;
        TemporaryDirectory seedStage(installed.parent_path());
        const auto staged = seedStage.path / L"Il2CppAssemblies";
        if (StagePackagedInterop(seeds, installed, staged, inputs, progress)) {
            CommitStockInterop(staged, installed / assembliesFolder, installed / generatorFolder, inputs.assembly);
            return inputs;
        }
    }

    const auto launch = PrepareClientPath(client, state);
    TemporaryDirectory stage(launch.exe.parent_path().parent_path());
    const auto source = launch.exe.parent_path();
    const auto generator = source / generatorFolder;
    RestoreStockTree(generator, loader / generatorFolder);
    RequireComponent(generator / L"Cpp2IL/Cpp2IL.exe");
    RequireComponent(generator / L"OFInteropGen/OFInteropGen.dll");
    const auto assembly = source / L"GameAssembly.dll";
    const auto dump = stage.path / L"dump";
    const auto staged = stage.path / L"Il2CppAssemblies";
    const auto output = source / assembliesFolder;
    auto environment = PlayerEnvironment(L"OF_");
    environment[L"DOTNET_ROOT"] = environment[L"DOTNET_ROOT_X64"] = client.runtime.native();
    environment[L"TEMP"] = environment[L"TMP"] = stage.path.native();
    environment[L"DOTNET_BUNDLE_EXTRACT_BASE_DIR"] = (stage.path / L"dotnet-bundle").native();
    ReportStage(progress, LaunchStage::ReadClientMetadata);
    inputs.Read(source);
    RunTool(generator / L"Cpp2IL/Cpp2IL.exe", {L"--game-path", source.native(), L"--exe-name", L"launcher",
        L"--output-as", L"dummydll", L"--use-processor", L"attributeanalyzer", L"attributeinjector",
        L"--output-to", dump.native()}, environment);
    ReportStage(progress, LaunchStage::BuildInterop);
    RunTool(client.runtime / L"dotnet.exe", {L"exec", (generator / L"OFInteropGen/OFInteropGen.dll").native(),
        (source / L"MelonLoader/net6").native(), assembly.native(), dump.native(),
        (generator / L"UnityDependencies").native(), staged.native()}, environment);
    if (!HasStockAssemblies(staged)) throw Error(L"客户端互操作程序集未生成。");

    CommitStockInterop(staged, output, generator, inputs.assembly);
    return inputs;
}
}

bool EnsureBilibiliProxy(const Instance& client) {
    if (client.channel != L"bilibili") return false;
    const auto directory = client.exe.parent_path();
    const auto installed = directory / L"winmm.dll";
    const auto source = directory / L"version.dll";
    if (HasStockFile(installed) || !HasStockFile(source) ||
        !HasStockFile(directory / L"MelonLoader/net6/MelonLoader.dll")) return false;
    try {
        RestoreStockFile(installed, source);
    } catch (...) {
        throw Error(L"无法为哔哩哔哩客户端准备 winmm.dll 联机代理。请退出游戏并检查目录权限。\n" +
                    ExceptionMessage());
    }
    return true;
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

bool IsPreparedStockClient(const Instance& client) {
    const auto directory = client.exe.parent_path();
    return _wcsicmp(directory.filename().c_str(), L"Client") == 0 && HasStockFile(directory.parent_path() / L".stock-ready");
}

bool HasStockRoute(const Instance& client) {
    return HasStockFile(client.exe.parent_path() / routeModule) || IsPreparedStockClient(client);
}

void CheckStockRuntime(const Instance& client) {
    CheckStockLoader(client.exe.parent_path());
    if (client.channel == L"bilibili") RequireComponent(client.exe.parent_path() / L"winmm.dll");
    RequireComponent(client.runtime / L"dotnet.exe");
}

void RepairStockRuntime(const Instance& client) {
    if (client.kit.empty() || client.sourceExe.empty()) return;
    const auto loader = StockFiles(client.kit) / L"loader";
    std::error_code error;
    if (!fs::is_directory(loader, error)) return;
    const auto directory = client.exe.parent_path();
    const auto home = directory.parent_path();
    CacheDirectories dirs;
    dirs.Hold(home.parent_path());
    dirs.Hold(home);
    dirs.Hold(directory);
    auto source = client;
    source.exe = client.sourceExe;
    source.id = home.filename().wstring();
    if (!CacheBelongsTo(home, source)) throw Error(L"联机缓存来源与当前游戏不匹配。");
    RepairStockComponents(directory, loader);
}

std::vector<fs::path> delivery::Roots(const Instance& selected, const fs::path& state) {
    if (!selected.channel.empty() && selected.channel != L"taptap")
        throw Error(L"目前仅提供 TapTap 版修复，已保留其他渠道的文件。");
    auto stock = selected;
    if (!stock.sourceExe.empty()) stock.exe = stock.sourceExe;
    if (!stock.exe.is_absolute() || _wcsicmp(stock.exe.filename().c_str(), L"launcher.exe"))
        throw Error(L"请先选择开放空间 TapTap 版游戏。");
    std::vector<fs::path> result{stock.exe.parent_path()};
    if (selected.exe != stock.exe && ClientBuildStamp(selected.exe.parent_path()) == L"2026-10-21-14-05-50")
        result.push_back(selected.exe.parent_path());
    const auto cache = CacheRoot(stock.exe, state);
    if (!state.empty() && fs::is_directory(cache)) {
        CacheDirectories dirs;
        dirs.Hold(cache);
        for (const auto& entry : fs::directory_iterator(cache)) {
            if (!entry.is_directory() || !HasStockFile(entry.path() / L"client-config.json")) continue;
            stock.id = entry.path().filename().native();
            const auto path = entry.path() / L"Client";
            if (CacheBelongsTo(entry.path(), stock) && std::ranges::find(result, path) == result.end()) {
                dirs.Hold(entry.path());
                result.push_back(path);
            }
        }
    }
    return result;
}

fs::path PreparedStockDirectory(const Instance& stock, const fs::path& state) {
    if (state.empty() || stock.kit.empty()) return {};
    const auto home = CacheRoot(stock.exe, state) / stock.id;
    const auto client = home / L"Client";
    if (!HasStockFile(home / L".stock-ready") || !HasStockFile(client / L"launcher.exe") ||
        !HasStockInterop(client) || !CacheBelongsTo(home, stock)) return {};
    return client;
}

Instance PrepareStockClient(const Instance& source, const fs::path& state, const ProgressSink& progress,
                            const ManagedModRelease* release) {
    auto stock = source;
    if (release) {
        stock.id = release->instanceId;
        stock.managedModEnvironment = release->environment;
    }
    ReportStage(progress, LaunchStage::PrepareClient);
    const auto root = CacheRoot(stock.exe, state);
    std::error_code error;
    fs::create_directories(root, error);
    if (error) throw Error(L"无法创建联机缓存。请把启动器放到游戏同一磁盘中的可写目录。");
    CacheDirectories dirs;
    dirs.Hold(root);
    const auto lockPath = root / (stock.id + L".lock");
    winrt::file_handle lock(CreateFileW(lockPath.c_str(), GENERIC_WRITE, 0, nullptr, OPEN_ALWAYS,
                                       FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
    if (!lock) {
        if (GetLastError() == ERROR_SHARING_VIOLATION) throw Error(L"另一个启动器正在准备该客户端。");
        throw Error(L"无法写入联机缓存。请检查该目录的写入权限。");
    }

    const auto home = root / stock.id;
    const auto client = home / L"Client";
    const auto files = StockFiles(stock.kit);
    const auto loader = files / L"loader";
    if (fs::exists(home)) {
        dirs.Hold(home);
        dirs.Hold(client);
        if (!CacheBelongsTo(home, stock))
            throw Error(L"联机缓存的来源、渠道或游戏版本与当前游戏不匹配，请重新添加原版游戏。");
        if (release) InstallManagedMod(*release, client);
        RestoreStockBuild(client, stock.exe.parent_path());
    } else {
        CheckStockLoader(loader);
        StageFiles(stock.exe, home, loader, stock.id, stock.channel, release);
        dirs.Hold(home);
        dirs.Hold(client);
    }
    RepairStockComponents(client, loader);
    auto player = AddExe(client / L"launcher.exe");
    player.channel = stock.channel;
    player.kit = stock.kit;
    player.runtime = stock.runtime.empty() ? StockClientRuntime(stock.kit) : stock.runtime;
    if (ApplyClientDefaults(player, stock.kit, false) != ClientSetup::Ready)
        throw Error(L"准备完成的客户端缺少联机配置。");
    player.portMode = stock.portMode == PortMode::Fixed ? PortMode::Fixed : PortMode::Package;
    player.dispatchPort = stock.dispatchPort;
    player.gamePort = stock.gamePort;
    auto linked = stock;
    // The release key names only the cache. Keep the saved instance identity for launching and relay state.
    linked.id = source.id;
    LinkPlayerClient(linked, player);
    if (linked.channel == L"bilibili") EnsureBilibiliProxy(linked);
    const auto ready = home / L".stock-ready";
    const bool wasReady = HasStockFile(ready);
    const bool interopReady = HasStockInterop(client);
    std::string readyRecord = "1\n";
    if (!interopReady) {
        fs::remove(ready);
        CheckStockRuntime(linked);
        const auto generator = client / generatorFolder;
        if (!wasReady || !HasStockInteropData(client)) {
            const auto inputs = PrepareInterop(linked, state, loader, progress);
            JsonObject identity;
            SetText(identity, L"gameAssembly", winrt::to_hstring(inputs.assembly));
            SetText(identity, L"metadata", winrt::to_hstring(inputs.metadata));
            readyRecord = winrt::to_string(identity.Stringify());
        } else {
            fs::create_directories(generator);
            WriteStockInteropConfig(generator, HashInteropInput(client / L"GameAssembly.dll"));
        }
    }
    if (!wasReady || !interopReady) WriteAtomically(ready, readyRecord);
    return linked;
}
}
