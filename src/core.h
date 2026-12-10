#pragma once

#include <windows.h>
#include <winrt/Windows.Foundation.Collections.h>
#include <winrt/Windows.Data.Json.h>
#include <filesystem>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

namespace of {
namespace fs = std::filesystem;
using namespace winrt::Windows::Data::Json;

struct Error : std::runtime_error {
    explicit Error(const std::wstring& message);
    std::wstring message;
};

enum class PortMode { Unspecified, Package, Fixed };

struct Instance {
    bool operator==(const Instance&) const = default;
    std::wstring id;
    std::wstring name;
    fs::path exe;
    fs::path cwd;
    std::vector<std::wstring> arguments;
    std::wstring mode = L"exe";
    std::wstring realm;
    fs::path ca;
    fs::path kit;
    fs::path runtime;
    unsigned dispatchPort = 0;
    unsigned gamePort = 0;
    PortMode portMode = PortMode::Unspecified;
    std::wstring channel;
    fs::path sourceExe;
    bool hideGuides = false;
    bool managedMod = false;
    std::map<std::wstring, std::wstring> managedModEnvironment;
};

struct Settings {
    std::vector<Instance> instances;
    std::wstring selected;
    fs::path hostKit;
    std::wstring hostAddress;
    unsigned hostPort = 18443;
};

struct CaseInsensitive {
    bool operator()(const std::wstring& left, const std::wstring& right) const;
};

using Environment = std::map<std::wstring, std::wstring, CaseInsensitive>;

struct StartedProcess {
    winrt::handle handle;
    DWORD pid;
};

std::wstring Text(const JsonObject& object, std::wstring_view key);
void SetText(const JsonObject& object, std::wstring_view key, std::wstring_view value);
std::wstring ErrorText(DWORD code);
std::wstring ExceptionMessage();
std::wstring Trim(std::wstring value);
fs::path StateFolder();
fs::path ExecutablePath();
fs::path ExecutableFolder();
std::vector<std::wstring> PowerShellCommand(std::wstring_view script);
fs::path SystemPowerShell();
std::wstring EmbeddedText(int resource);
std::wstring NewId();
JsonObject ReadObject(const fs::path& path, DWORD maximum = 1024 * 1024);
void WriteAtomically(const fs::path& path, std::string_view bytes);
Settings LoadSettings(const fs::path& path);
void SaveSettings(const fs::path& path, const Settings& settings);
Instance AddExe(const fs::path& path);
Instance ImportClient(const fs::path& path);
std::wstring ClientBuildStamp(const fs::path& directory);
enum class ClientSetup { Ready, NeedsPlayerClient, NeedsKit, NeedsChannel, NeedsPorts };
bool IsStockClient(const Instance& client);
bool NeedsPlayerLink(const Instance& client);
bool SameClientEntry(const fs::path& a, const fs::path& b);
fs::path PlayerPackageHint(const fs::path& directory);
std::vector<Instance> DiscoverClients(const fs::path& launcherFolder, const fs::path& stateFolder,
                                      bool includeInstalled = true);
void LinkPlayerClient(Instance& original, const Instance& prepared);
ClientSetup ApplyClientDefaults(Instance& client, const fs::path& launcherFolder, bool preferInstalled = true);
std::vector<std::wstring> SplitArguments(const std::wstring& line);
std::wstring JoinArguments(const std::vector<std::wstring>& arguments);
Environment InheritedEnvironment(std::wstring_view excludePrefix);
StartedProcess StartGame(const Instance& instance, const Environment* environment = nullptr);
Instance PrepareClientPath(Instance client, const fs::path& state, bool retail = false);
bool SameVolume(const fs::path& left, const fs::path& right);
StartedProcess StartProcess(const fs::path& executable, const fs::path& directory,
                            const std::vector<std::wstring>& arguments, const Environment* environment,
                            DWORD flags = 0);
}
