#include "core.h"
#include "stock_client.h"
#include <array>
#include "host.h"

#include <shlobj.h>
#include <shellapi.h>
#include <algorithm>
#include <cwctype>
#include <memory>
#include <optional>
#include <set>

namespace of {
Error::Error(const std::wstring& text) : std::runtime_error(winrt::to_string(text)), message(text) {}

std::wstring ExceptionMessage() {
    try { throw; }
    catch (const Error& error) { return error.message; }
    catch (const winrt::hresult_error& error) { return std::wstring(error.message()); }
    catch (const std::exception& error) {
        try { return std::wstring(winrt::to_hstring(error.what())); }
        catch (...) { return L"操作失败。"; }
    }
    catch (...) { return L"操作失败。"; }
}

std::wstring ErrorText(DWORD code) {
    wchar_t message[512]{};
    if (FormatMessageW(FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS, nullptr, code, 0,
                       message, ARRAYSIZE(message), nullptr)) {
        return Trim(message);
    }
    return L"Windows 错误 " + std::to_wstring(code);
}

std::wstring Trim(std::wstring text) {
    auto nonSpace = [](wchar_t c) { return !std::iswspace(c); };
    auto first = std::find_if(text.begin(), text.end(), nonSpace);
    auto last = std::find_if(text.rbegin(), text.rend(), nonSpace).base();
    return first < last ? std::wstring(first, last) : std::wstring();
}

bool CaseInsensitive::operator()(const std::wstring& left, const std::wstring& right) const {
    return CompareStringOrdinal(left.c_str(), -1, right.c_str(), -1, TRUE) == CSTR_LESS_THAN;
}

std::wstring Text(const JsonObject& object, std::wstring_view key) {
    return std::wstring(object.GetNamedString(key, L""));
}

void SetText(const JsonObject& object, std::wstring_view key, std::wstring_view value) {
    object.SetNamedValue(key, JsonValue::CreateStringValue(value));
}

fs::path StateFolder() {
    wchar_t* directory = nullptr;
    winrt::check_hresult(SHGetKnownFolderPath(FOLDERID_LocalAppData, 0, nullptr, &directory));
    std::unique_ptr<wchar_t, decltype(&CoTaskMemFree)> memory(directory, CoTaskMemFree);
    return fs::path(directory) / L"OverFieldLauncher";
}

fs::path ExecutablePath() {
    std::wstring path(32768, L'\0');
    auto length = GetModuleFileNameW(nullptr, path.data(), static_cast<DWORD>(path.size()));
    if (!length || length == path.size()) throw Error(L"无法定位启动器目录。");
    path.resize(length);
    return fs::path(path);
}

fs::path ExecutableFolder() { return ExecutablePath().parent_path(); }

std::vector<std::wstring> PowerShellCommand(std::wstring_view script) {
    return {L"-NoLogo", L"-NoProfile", L"-NonInteractive", L"-Command", std::wstring(script)};
}

fs::path SystemPowerShell() {
    wchar_t system[MAX_PATH]{};
    if (!GetSystemDirectoryW(system, ARRAYSIZE(system))) throw Error(L"无法定位 Windows PowerShell。");
    return fs::path(system) / L"WindowsPowerShell" / L"v1.0" / L"powershell.exe";
}

std::wstring EmbeddedText(int id) {
    auto module = GetModuleHandleW(nullptr);
    auto resource = FindResourceW(module, MAKEINTRESOURCEW(id), RT_RCDATA);
    auto bytes = resource ? static_cast<const char*>(LockResource(LoadResource(module, resource))) : nullptr;
    if (!bytes) throw Error(L"启动器缺少内嵌兼容组件。");
    return std::wstring(winrt::to_hstring(std::string_view(bytes, SizeofResource(module, resource))));
}

std::wstring NewId() {
    GUID id{};
    winrt::check_hresult(CoCreateGuid(&id));
    wchar_t buffer[40]{};
    if (!StringFromGUID2(id, buffer, ARRAYSIZE(buffer))) throw Error(L"无法生成实例编号。");
    return std::wstring(buffer + 1, 36);
}

static bool ValidId(const std::wstring& id) {
    if (id.size() != 36) return false;
    for (size_t index = 0; index < id.size(); ++index) {
        bool separator = index == 8 || index == 13 || index == 18 || index == 23;
        if (separator ? id[index] != L'-' : !std::iswxdigit(id[index])) return false;
    }
    return true;
}

JsonObject ReadObject(const fs::path& path, DWORD maximum) {
    winrt::file_handle file(CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE,
                                       nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!file) throw Error(L"无法读取 " + path.wstring() + L"。" + ErrorText(GetLastError()));
    LARGE_INTEGER size{};
    if (!GetFileSizeEx(file.get(), &size) || size.QuadPart <= 0 || size.QuadPart > maximum) {
        throw Error(L"配置为空或超出大小限制。");
    }
    std::string bytes(static_cast<size_t>(size.QuadPart), '\0');
    DWORD read = 0;
    if (!ReadFile(file.get(), bytes.data(), static_cast<DWORD>(bytes.size()), &read, nullptr) || read != bytes.size()) {
        throw Error(L"无法完整读取配置。");
    }
    std::string_view content(bytes);
    if (content.starts_with("\xEF\xBB\xBF")) content.remove_prefix(3);
    JsonObject result{nullptr};
    if (!JsonObject::TryParse(winrt::to_hstring(content), result)) throw Error(L"配置文件不是有效的 JSON 对象。");
    return result;
}

void WriteAtomically(const fs::path& path, std::string_view bytes) {
    fs::create_directories(path.parent_path());
    const auto pending = path.parent_path() / (NewId() + L".tmp");
    winrt::file_handle file(CreateFileW(pending.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW,
                                       FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!file) throw Error(L"无法写入启动器配置。" + ErrorText(GetLastError()));
    try {
        DWORD written = 0;
        if (!WriteFile(file.get(), bytes.data(), static_cast<DWORD>(bytes.size()), &written, nullptr) ||
            written != bytes.size() || !FlushFileBuffers(file.get())) {
            throw Error(L"无法完整写入配置。" + ErrorText(GetLastError()));
        }
        file.close();
        if (!MoveFileExW(pending.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
            throw Error(L"无法替换启动器配置。" + ErrorText(GetLastError()));
        }
    } catch (...) {
        file.close();
        DeleteFileW(pending.c_str());
        throw;
    }
}

static unsigned Port(const JsonObject& object, std::wstring_view name) {
    double port = object.GetNamedNumber(name, 0);
    if (port < 1 || port > 65535 || port != static_cast<unsigned>(port)) return 0;
    return static_cast<unsigned>(port);
}

static std::vector<std::wstring> ReadArguments(const JsonObject& object) {
    auto values = object.GetNamedArray(L"arguments", JsonArray());
    std::vector<std::wstring> result;
    for (const auto& value : values) result.emplace_back(value.GetString());
    return result;
}

static void Validate(const Instance& instance) {
    if (!ValidId(instance.id) || instance.name.empty() || instance.name.size() > 256) {
        throw Error(L"实例名称为空、过长或编号无效。");
    }
    for (const auto& path : {instance.exe, instance.cwd}) {
        if (!path.is_absolute() || path.native().find(L'\0') != std::wstring::npos) {
            throw Error(L"请为实例指定有效的绝对路径。");
        }
    }
    if (_wcsicmp(instance.exe.extension().c_str(), L".exe") != 0) throw Error(L"请选择一个 EXE 作为游戏入口。");
    if (instance.mode != L"exe" && instance.mode != L"ofsf") throw Error(L"启动方式无效。");
    for (const auto& path : {instance.ca, instance.kit, instance.runtime, instance.sourceExe}) {
        if (!path.empty() && (!path.is_absolute() || path.native().find(L'\0') != std::wstring::npos)) {
            throw Error(L"证书、兼容组件和运行时路径必须是绝对路径。");
        }
    }
}

Settings LoadSettings(const fs::path& path) {
    auto attributes = GetFileAttributesW(path.c_str());
    if (attributes == INVALID_FILE_ATTRIBUTES) {
        const auto error = GetLastError();
        if (error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND) return {};
    }
    auto object = ReadObject(path);
    if (object.GetNamedNumber(L"schemaVersion", 0) != 1) throw Error(L"此启动器无法读取该版本的实例配置。");
    Settings result;
    std::set<std::wstring, CaseInsensitive> ids;
    result.selected = Text(object, L"selected");
    result.hostKit = Text(object, L"hostKit");
    result.hostAddress = Text(object, L"hostAddress");
    if (auto port = Port(object, L"hostPort"); port >= 1024) result.hostPort = port;
    for (const auto& value : object.GetNamedArray(L"instances")) {
        auto row = value.GetObject();
        Instance instance;
        instance.id = Text(row, L"id");
        instance.name = Text(row, L"name");
        instance.exe = Text(row, L"entry");
        instance.cwd = Text(row, L"workingDirectory");
        instance.arguments = ReadArguments(row);
        instance.mode = Text(row, L"mode");
        instance.realm = Text(row, L"realm");
        instance.ca = Text(row, L"certificate");
        instance.kit = Text(row, L"compatibility");
        instance.runtime = Text(row, L"runtime");
        instance.dispatchPort = Port(row, L"dispatchPort");
        instance.gamePort = Port(row, L"gamePort");
        const auto ports = Text(row, L"portMode");
        if (ports == L"package") instance.portMode = PortMode::Package;
        if (ports == L"fixed") instance.portMode = PortMode::Fixed;
        instance.channel = Text(row, L"channel");
        instance.sourceExe = Text(row, L"sourceExe");
        instance.hideGuides = row.GetNamedBoolean(L"hideGuides", false);
        instance.managedMod = row.GetNamedBoolean(L"managedMod", false);
        Validate(instance);
        if (!ids.insert(instance.id).second) {
            throw Error(L"配置包含重复的实例编号。");
        }
        result.instances.push_back(std::move(instance));
    }
    return result;
}

void SaveSettings(const fs::path& path, const Settings& settings) {
    JsonObject object;
    object.SetNamedValue(L"schemaVersion", JsonValue::CreateNumberValue(1));
    SetText(object, L"selected", settings.selected);
    if (!settings.hostKit.empty()) SetText(object, L"hostKit", settings.hostKit.native());
    if (!settings.hostAddress.empty()) SetText(object, L"hostAddress", settings.hostAddress);
    if (settings.hostPort != 18443) object.SetNamedValue(L"hostPort", JsonValue::CreateNumberValue(settings.hostPort));
    JsonArray instances;
    for (const auto& instance : settings.instances) {
        Validate(instance);
        JsonObject row;
        SetText(row, L"id", instance.id);
        SetText(row, L"name", instance.name);
        SetText(row, L"entry", instance.exe.native());
        SetText(row, L"workingDirectory", instance.cwd.native());
        SetText(row, L"mode", instance.mode);
        SetText(row, L"realm", instance.realm);
        SetText(row, L"certificate", instance.ca.native());
        SetText(row, L"compatibility", instance.kit.native());
        SetText(row, L"runtime", instance.runtime.native());
        SetText(row, L"channel", instance.channel);
        if (!instance.sourceExe.empty()) SetText(row, L"sourceExe", instance.sourceExe.native());
        if (instance.hideGuides) row.SetNamedValue(L"hideGuides", JsonValue::CreateBooleanValue(true));
        if (instance.managedMod) row.SetNamedValue(L"managedMod", JsonValue::CreateBooleanValue(true));
        row.SetNamedValue(L"dispatchPort", JsonValue::CreateNumberValue(instance.dispatchPort));
        row.SetNamedValue(L"gamePort", JsonValue::CreateNumberValue(instance.gamePort));
        if (instance.portMode != PortMode::Unspecified)
            SetText(row, L"portMode", instance.portMode == PortMode::Package ? L"package" : L"fixed");
        JsonArray arguments;
        for (const auto& argument : instance.arguments) arguments.Append(JsonValue::CreateStringValue(argument));
        row.SetNamedValue(L"arguments", arguments);
        instances.Append(row);
    }
    object.SetNamedValue(L"instances", instances);
    auto bytes = winrt::to_string(object.Stringify());
    if (bytes.size() > 1024 * 1024) throw Error(L"实例配置超出大小限制。");
    WriteAtomically(path, bytes);
}

Instance AddExe(const fs::path& path) {
    Instance instance;
    instance.id = NewId();
    instance.exe = fs::absolute(path).lexically_normal();
    if (SameClientEntry(instance.exe, ExecutablePath()))
        throw Error(L"请选择游戏的 launcher.exe。OFLauncher.exe 是启动器。");
    instance.cwd = instance.exe.parent_path();
    instance.name = instance.exe.stem();
    Validate(instance);
    return instance;
}

static fs::path ManifestPath(const fs::path& folder, const fs::path& relative) {
    if (!folder.is_absolute() || relative.empty() || relative.has_root_path()) {
        throw Error(L"清单路径必须相对游戏目录。");
    }
    for (const auto& component : relative) {
        const auto& name = component.native();
        if (name.empty() || name == L"." || name == L"..") continue;
        if (name.back() == L'.' || name.back() == L' ' || name.find_first_of(L":<>\"|?*") != std::wstring::npos ||
            std::ranges::any_of(name, [](wchar_t character) { return character < 32; })) {
            throw Error(L"清单包含无效的 Windows 路径名称。");
        }
        auto base = name.substr(0, name.find(L'.'));
        while (!base.empty() && base.back() == L' ') base.pop_back();
        for (auto& character : base) {
            if (character >= L'a' && character <= L'z') character = static_cast<wchar_t>(character - L'a' + L'A');
        }
        const bool portDevice = base.size() == 4 && (base.starts_with(L"COM") || base.starts_with(L"LPT")) &&
                                std::wstring_view(L"123456789¹²³").find(base.back()) != std::wstring_view::npos;
        if (base == L"CON" || base == L"PRN" || base == L"AUX" || base == L"NUL" ||
            base == L"CONIN$" || base == L"CONOUT$" || portDevice) {
            throw Error(L"清单包含保留的 Windows 设备名称。");
        }
    }
    auto normalized = relative.lexically_normal();
    if (normalized.empty() || *normalized.begin() == L"..") {
        throw Error(L"清单路径超出游戏目录。可以手动选择游戏入口。");
    }
    return (folder / normalized).lexically_normal();
}

static Instance FromManifest(const fs::path& path, const JsonObject& doc) {
    if (doc.GetNamedNumber(L"schemaVersion", 0) != 1) throw Error(L"此清单版本尚未支持，可以手动选 EXE。");
    auto instance = AddExe(ManifestPath(path.parent_path(), Text(doc, L"entry")));
    auto cwd = doc.GetNamedString(L"workingDirectory", L".");
    instance.cwd = ManifestPath(path.parent_path(), std::wstring(cwd));
    instance.name = doc.GetNamedString(L"name", instance.name);
    instance.mode = doc.GetNamedString(L"mode", L"exe");
    instance.arguments = ReadArguments(doc);
    Validate(instance);
    return instance;
}

static bool ClientFile(const fs::path& path) {
    std::error_code error;
    return fs::is_regular_file(path, error);
}

static void ReadPlayerPorts(Instance& client, const fs::path& home) {
    if (client.portMode == PortMode::Fixed) return;
    const auto path = home / L"player-ports.json";
    if (!ClientFile(path)) return;
    const auto ports = ReadObject(path, 4096);
    const auto http = Port(ports, L"http"), game = Port(ports, L"game");
    if (!http || !game) return;
    const auto matches = [&](unsigned d, unsigned g) {
        return (!client.dispatchPort || client.dispatchPort == d) && (!client.gamePort || client.gamePort == g);
    };
    // Existing installs may still have the last pair in instances.json after a completed repair.
    auto previous = ports.GetNamedObject(L"launcherPrevious", nullptr);
    if (client.portMode == PortMode::Package || matches(http, game) ||
        (previous && matches(Port(previous, L"http"), Port(previous, L"game")))) {
        client.portMode = PortMode::Package;
        client.dispatchPort = http;
        client.gamePort = game;
    } else {
        if (!client.dispatchPort) client.dispatchPort = http;
        if (!client.gamePort) client.gamePort = game;
    }
}

Instance ImportClient(const fs::path& path) {
    if (_wcsicmp(path.extension().c_str(), L".exe") == 0) return AddExe(path);
    const bool manifest = _wcsicmp(path.filename().c_str(), L"of-launch.json") == 0;
    auto doc = ReadObject(path, manifest ? 64 * 1024 : 1024 * 1024);
    if (doc.HasKey(L"entry")) return FromManifest(path, doc);
    if (_wcsicmp(path.filename().c_str(), L"player-settings.json") != 0 &&
        !doc.HasKey(L"home") && !doc.HasKey(L"publicTls")) {
        throw Error(L"请选择游戏 EXE、of-launch.json 或旧版 player-settings.json。");
    }
    auto root = fs::path(Text(doc, L"home"));
    // The player package stores an absolute home. Prefer the adjacent client when the package was moved.
    if (root.empty() || ClientFile(path.parent_path() / L"Client" / L"launcher.exe")) root = path.parent_path();
    if (!root.is_absolute()) throw Error(L"旧设置没有有效的实例目录。可以手动选 EXE。");
    auto instance = AddExe(root / L"Client" / L"launcher.exe");
    instance.name = L"OF_SF · " + root.filename().wstring();
    instance.realm = Text(doc, L"publicTls");
    auto pin = Text(doc, L"inviteFingerprint");
    if (!pin.empty() && !instance.realm.empty() && instance.realm.find(L'#') == std::wstring::npos) {
        instance.realm += L"#ofsf=" + pin;
    }
    instance.ca = Text(doc, L"caFile");
    if (!instance.ca.empty() && !instance.ca.is_absolute()) instance.ca = path.parent_path() / instance.ca;
    instance.kit = root / L"OverField-Server";
    instance.mode = L"ofsf";
    ReadPlayerPorts(instance, root);
    return instance;
}

std::wstring ClientBuildStamp(const fs::path& directory) {
    winrt::file_handle file(CreateFileW((directory / L"version").c_str(), GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!file) return {};
    char bytes[64];
    DWORD count = 0;
    if (!ReadFile(file.get(), bytes, sizeof(bytes), &count, nullptr) || count == sizeof(bytes)) return {};
    std::string_view build(bytes, count);
    if (build.starts_with("\xEF\xBB\xBF")) build.remove_prefix(3);
    while (!build.empty() && (build.back() == '\r' || build.back() == '\n' || build.back() == ' ')) build.remove_suffix(1);
    if (std::ranges::any_of(build, [](unsigned char c) { return c < 32 || c >= 127; })) return {};
    return {build.begin(), build.end()};
}

static std::wstring PlayerChannel(const fs::path& directory) {
    const auto build = ClientBuildStamp(directory);
    if (build == L"2026-10-21-14-05-50") return L"taptap";
    if (build == L"2026-10-21-14-06-13") return L"bilibili";
    return {};
}

static bool IsPlayerPackage(const fs::path& entry) {
    if (_wcsicmp(entry.filename().c_str(), L"launcher.exe") != 0) return false;
    const auto directory = entry.parent_path();
    const auto root = directory.parent_path();
    return ClientFile(directory / L".of-private-client.json") ||
        (_wcsicmp(directory.filename().c_str(), L"Client") == 0 &&
         (ClientFile(root / L"player-settings.json") || ClientFile(root / L"client-config.json")));
}

static bool IsStockLayout(const fs::path& directory) {
    std::error_code error;
    return ClientFile(directory / L"launcher.exe") &&
        ClientFile(directory / L"GameAssembly.dll") &&
        ClientFile(directory / L"UnityPlayer.dll") &&
        fs::is_directory(directory / L"launcher_Data", error);
}

static ClientSetup PrepareClient(Instance& client, const fs::path& launcherFolder) {
    const auto directory = client.exe.parent_path();
    const bool launcher = _wcsicmp(client.exe.filename().c_str(), L"launcher.exe") == 0;
    const bool playerLayout = launcher && _wcsicmp(directory.filename().c_str(), L"Client") == 0;
    const auto home = playerLayout ? directory.parent_path() : directory;
    const bool playerPackage = IsPlayerPackage(client.exe);
    if (!ClientFile(client.exe)) return ClientSetup::NeedsPlayerClient;
    // An explicit native profile may use a modified client with the original filename and build stamp.
    if (client.mode == L"ofsf" && client.channel.empty() && client.kit.empty() && !playerPackage)
        return ClientSetup::Ready;
    const auto detected = launcher ? PlayerChannel(directory) : std::wstring{};
    if (!detected.empty() && !playerPackage && IsStockLayout(directory)) {
        client.channel = detected;
        client.mode = L"exe";
    } else if (client.channel.empty()) client.channel = detected;
    if ((client.channel == L"taptap" || client.channel == L"bilibili") && client.name == client.exe.stem().wstring()) {
        client.name = client.channel == L"taptap" ? L"开放空间 · TapTap" : L"开放空间 · 哔哩哔哩";
    }
    if (!playerPackage && client.mode != L"ofsf" && !client.channel.empty()) {
        return ClientSetup::NeedsPlayerClient;
    }
    if (!playerPackage && client.channel.empty() && client.kit.empty()) {
        client.mode = L"ofsf";
        return ClientSetup::Ready;
    }
    // A player package uses the gateway even when its Client directory looks like a stock layout.
    if (playerPackage) client.mode = L"ofsf";
    if (playerLayout) ReadPlayerPorts(client, home);
    if (!client.dispatchPort) client.dispatchPort = 18881;
    if (!client.gamePort) client.gamePort = 11033;
    if (client.runtime.empty() && playerLayout) {
        for (const auto& runtime : {home / L"dotnet" / L"6.0.36", home / L"dotnet"}) {
            if (ClientFile(runtime / L"dotnet.exe")) { client.runtime = runtime; break; }
        }
    }
    if (!client.kit.empty()) {
        const auto resolved = FindServerKit(client.kit);
        if (!resolved.empty()) client.kit = resolved;
        else if (client.kit != home / L"OverField-Server") return ClientSetup::NeedsKit;
        else client.kit.clear();  // A legacy import may only have inferred this path.
    }
    if (client.kit.empty()) client.kit = FindServerKit(home);
    if (client.kit.empty()) client.kit = FindServerKit(launcherFolder);
    if (client.kit.empty()) return ClientSetup::NeedsKit;
    if (client.channel != L"taptap" && client.channel != L"bilibili") return ClientSetup::NeedsChannel;
    if (client.dispatchPort == client.gamePort) return ClientSetup::NeedsPorts;
    client.mode = L"ofsf";
    return ClientSetup::Ready;
}

bool IsStockClient(const Instance& client) {
    return client.mode == L"exe" && (client.channel == L"taptap" || client.channel == L"bilibili");
}

bool NeedsPlayerLink(const Instance& client) {
    return IsStockClient(client) && client.kit.empty();
}

bool SameClientEntry(const fs::path& a, const fs::path& b) {
    if (!a.is_absolute() || !b.is_absolute() || a.native().find(L'\0') != std::wstring::npos ||
        b.native().find(L'\0') != std::wstring::npos || _wcsicmp(a.root_name().c_str(), b.root_name().c_str()) != 0)
        return false;
    if (_wcsicmp(a.lexically_normal().c_str(), b.lexically_normal().c_str()) == 0) return true;
    // Distinguish two copies with hard-linked executables but accept a short name for the same directory.
    std::error_code error;
    return _wcsicmp(a.filename().c_str(), b.filename().c_str()) == 0 &&
           fs::equivalent(a.parent_path(), b.parent_path(), error);
}

enum class Match { Unspecified, Confirmed, Conflict };

static auto PlayerRecords(const fs::path& entry) {
    const auto directory = entry.parent_path();
    const auto home = _wcsicmp(directory.filename().c_str(), L"Client") == 0 ? directory.parent_path() : directory;
    return std::array{directory / L".of-private-client.json", home / L"client-config.json", home / L"player-settings.json"};
}

static fs::path ReadPlayerSource(const fs::path& path) {
    if (!ClientFile(path)) return {};
    fs::path source = Text(ReadObject(path, 64 * 1024), L"source");
    if (!source.empty() && _wcsicmp(source.filename().c_str(), L"launcher.exe") != 0) source /= L"launcher.exe";
    return source;
}

static Match PlayerSource(const Instance& player, const fs::path& source) {
    bool confirmed = false;
    if (!player.sourceExe.empty()) {
        if (!SameClientEntry(source, player.sourceExe)) return Match::Conflict;
        confirmed = true;
    }
    for (const auto& path : PlayerRecords(player.exe)) {
        const auto recorded = ReadPlayerSource(path);
        if (recorded.empty()) continue;
        if (!SameClientEntry(source, recorded)) return Match::Conflict;
        confirmed = true;
    }
    return confirmed ? Match::Confirmed : Match::Unspecified;
}

static void BindPlayer(Instance& original, const Instance& player) {
    if (original.sourceExe.empty()) original.sourceExe = original.exe;
    original.exe = player.exe;
    original.cwd = player.exe.parent_path();
    original.mode = L"ofsf";
    original.kit = player.kit;
    original.runtime = player.runtime;
    original.dispatchPort = player.dispatchPort;
    original.gamePort = player.gamePort;
    original.portMode = player.portMode;
    original.channel = player.channel;
}

void LinkPlayerClient(Instance& original, const Instance& prepared) {
    const auto& source = original.sourceExe.empty() ? original.exe : original.sourceExe;
    if (prepared.mode != L"ofsf" || prepared.kit.empty() || !ClientFile(prepared.exe) ||
        SameClientEntry(source, prepared.exe))
        throw Error(L"请选择联机玩家包的 Client 游戏文件或 player-settings.json。");
    if (prepared.channel != original.channel || PlayerSource(prepared, source) == Match::Conflict)
        throw Error(L"所选玩家包的原游戏目录或渠道与当前游戏不匹配。");
    BindPlayer(original, prepared);
}

static fs::path InstalledSource(const Instance& player) {
    if (player.sourceExe.empty() && !IsPlayerPackage(player.exe)) return {};
    try {
        auto source = player.sourceExe;
        for (const auto& path : PlayerRecords(player.exe)) {
            const auto recorded = ReadPlayerSource(path);
            if (recorded.empty()) continue;
            if (!source.empty() && !SameClientEntry(source, recorded)) return {};
            source = recorded;
        }
        if (!source.is_absolute() || !ClientFile(source) || IsPlayerPackage(source) ||
            SameClientEntry(source, player.exe) || _wcsicmp(source.filename().c_str(), L"launcher.exe") != 0) return {};
        const auto channel = PlayerChannel(source.parent_path());
        if (channel.empty() || (!player.channel.empty() && player.channel != channel)) return {};
        return source;
    } catch (const winrt::hresult_error&) { return {}; }
      catch (const std::exception&) { return {}; }
}

static void UseInstalledSource(Instance& client, fs::path source, fs::path kit) {
    client.exe = std::move(source);
    client.sourceExe.clear();
    client.cwd = client.exe.parent_path();
    client.mode = L"exe";
    client.kit = std::move(kit);
    client.runtime.clear();
    if (client.portMode != PortMode::Fixed) {
        client.dispatchPort = client.gamePort = 0;
        client.portMode = PortMode::Unspecified;
    }
}

fs::path PlayerPackageHint(const fs::path& directory) {
    if (directory.empty()) return {};
    const auto path = directory / L"player-package.json";
    if (!ClientFile(path)) return {};
    try {
        fs::path home = Text(ReadObject(path, 16 * 1024), L"home");
        return home.is_absolute() ? home : fs::path{};
    } catch (const winrt::hresult_error&) { return {}; }
      catch (const std::exception&) { return {}; }
}

ClientSetup ApplyClientDefaults(Instance& client, const fs::path& launcherFolder, bool preferInstalled) {
    if (preferInstalled && (!client.sourceExe.empty() || IsPlayerPackage(client.exe))) {
        auto source = InstalledSource(client);
        if (!source.empty()) {
            auto kit = FindStockClientKit(launcherFolder);
            if (kit.empty()) kit = FindStockClientKit(client.kit);
            if (!kit.empty() || !ClientFile(client.exe))
                UseInstalledSource(client, std::move(source), std::move(kit));
            else if (client.sourceExe.empty())
                client.sourceExe = std::move(source);
        }
    }
    const auto setup = PrepareClient(client, launcherFolder);
    if (setup != ClientSetup::NeedsPlayerClient || !IsStockClient(client)) return setup;

    auto kit = FindStockClientKit(client.kit);
    if (kit.empty()) kit = FindStockClientKit(launcherFolder);
    client.kit = std::move(kit);
    if (client.kit.empty()) return setup;
    if (!client.dispatchPort) client.dispatchPort = 18881;
    if (!client.gamePort) client.gamePort = 11033;
    if (client.dispatchPort == client.gamePort) return ClientSetup::NeedsPorts;
    return ClientSetup::Ready;
}

static std::wstring Quote(std::wstring_view value) {
    if (value.find(L'\0') != std::wstring::npos) throw Error(L"启动参数包含无效字符。");
    std::wstring quoted(1, L'"');
    size_t slashes = 0;
    for (const auto character : value) {
        if (character == L'\\') {
            ++slashes;
            continue;
        }
        quoted.append(character == L'"' ? slashes * 2 + 1 : slashes, L'\\');
        quoted.push_back(character);
        slashes = 0;
    }
    quoted.append(slashes * 2, L'\\');
    quoted.push_back(L'"');
    return quoted;
}

std::wstring JoinArguments(const std::vector<std::wstring>& arguments) {
    std::wstring result;
    for (const auto& argument : arguments) {
        if (!result.empty()) result += L' ';
        result += Quote(argument);
    }
    return result;
}

std::vector<std::wstring> SplitArguments(const std::wstring& line) {
    int count = 0;
    auto parsed = CommandLineToArgvW((L"launcher " + line).c_str(), &count);
    if (!parsed) throw Error(L"无法读取启动参数。");
    std::unique_ptr<void, decltype(&LocalFree)> memory(parsed, LocalFree);
    return {parsed + 1, parsed + count};
}

Environment InheritedEnvironment(std::wstring_view excludePrefix) {
    auto block = GetEnvironmentStringsW();
    if (!block) throw Error(L"无法读取当前进程环境。");
    std::unique_ptr<wchar_t, decltype(&FreeEnvironmentStringsW)> environment(block, FreeEnvironmentStringsW);
    Environment result;
    for (auto current = block; *current; current += wcslen(current) + 1) {
        std::wstring_view row(current);
        size_t delimiter = row.find(L'=', 1);
        if (delimiter == std::wstring::npos) continue;
        if (!excludePrefix.empty() && row.size() >= excludePrefix.size() &&
            CompareStringOrdinal(row.data(), static_cast<int>(excludePrefix.size()), excludePrefix.data(),
                                 static_cast<int>(excludePrefix.size()), TRUE) == CSTR_EQUAL) continue;
        result.emplace(row.substr(0, delimiter), row.substr(delimiter + 1));
    }
    return result;
}

StartedProcess StartProcess(const fs::path& executable, const fs::path& directory,
                            const std::vector<std::wstring>& arguments, const Environment* environment, DWORD flags) {
    auto line = Quote(executable.native());
    if (!arguments.empty()) line += L" " + JoinArguments(arguments);
    if (line.size() >= 32767) throw Error(L"启动参数过长。");
    std::wstring block;
    if (environment) {
        for (const auto& [name, value] : *environment) {
            if (name.find(L'\0') != std::wstring::npos || value.find(L'\0') != std::wstring::npos) {
                throw Error(L"进程环境包含无效字符。");
            }
            block += name + L"=" + value;
            block.push_back(L'\0');
        }
        block.push_back(L'\0');
    }
    STARTUPINFOW startup{};
    startup.cb = sizeof(startup);
    PROCESS_INFORMATION process{};
    BOOL started = CreateProcessW(executable.c_str(), line.data(), nullptr, nullptr, FALSE,
                                 flags | (environment ? CREATE_UNICODE_ENVIRONMENT : 0),
                                 environment ? block.data() : nullptr, directory.c_str(), &startup, &process);
    DWORD error = started ? ERROR_SUCCESS : GetLastError();
    if (!block.empty()) SecureZeroMemory(block.data(), block.size() * sizeof(wchar_t));
    if (!started) {
        if (error == ERROR_VIRUS_INFECTED || error == ERROR_VIRUS_DELETED)
            throw Error(L"Windows 安全软件阻止启动 " + executable.filename().wstring() + L"。请查看保护历史中的检测名称和路径。");
        throw Error(L"无法启动 " + executable.filename().wstring() + L"。" + ErrorText(error));
    }
    CloseHandle(process.hThread);
    return {winrt::handle(process.hProcess), process.dwProcessId};
}

StartedProcess StartGame(const Instance& instance, const Environment* environment) {
    Validate(instance);
    return StartProcess(instance.exe, instance.cwd, instance.arguments, environment);
}
}
