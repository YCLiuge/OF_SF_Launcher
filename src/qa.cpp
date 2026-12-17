#include "game_delivery.h"
#include "content_digest.h"
#include <fstream>
#include "qa.h"
#include "realm_session.h"
#include "player_entries.h"
#include "stock_client.h"
#include "forms.h"
#include "host.h"
#include "save.h"

#include <wincodec.h>

namespace qa {
using namespace of;
using namespace std::chrono;

namespace {
long long Elapsed(steady_clock::time_point start) { return duration_cast<microseconds>(steady_clock::now() - start).count(); }

void DiagnosticOutput(const fs::path& path, const JsonObject& doc) {
    WriteAtomically(fs::absolute(path), winrt::to_string(doc.Stringify()));
}

ProgressSink TraceProgress(JsonObject& result, LaunchPath path = LaunchPath::Native) {
    JsonArray trace;
    result.SetNamedValue(L"progress", trace);
    return [trace, path](LaunchStage stage) {
        const auto info = DescribeStage(stage, path);
        JsonObject item;
        item.SetNamedValue(L"step", JsonValue::CreateNumberValue(info.step));
        item.SetNamedValue(L"total", JsonValue::CreateNumberValue(info.total));
        item.SetNamedValue(L"complete", JsonValue::CreateBooleanValue(info.complete));
        trace.Append(item);
    };
}
}

void Benchmark(const fs::path& path, steady_clock::time_point start) {
    JsonObject report;
    report.SetNamedValue(L"microseconds", JsonValue::CreateNumberValue(static_cast<double>(Elapsed(start))));
    DiagnosticOutput(path, report);
}

void Preview(HWND window, const fs::path& destination) {
    RECT rect{};
    GetClientRect(window, &rect);
    struct Surface {
        HDC dc = CreateCompatibleDC(nullptr);
        HBITMAP bitmap = nullptr;
        ~Surface() { if (bitmap) DeleteObject(bitmap); if (dc) DeleteDC(dc); }
    } surface;
    BITMAPINFO info{};
    info.bmiHeader.biSize = sizeof(info.bmiHeader);
    info.bmiHeader.biWidth = rect.right;
    info.bmiHeader.biHeight = -rect.bottom;
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    void* pixels = nullptr;
    surface.bitmap = CreateDIBSection(nullptr, &info, DIB_RGB_COLORS, &pixels, nullptr, 0);
    if (!surface.dc || !surface.bitmap) throw Error(L"无法为界面预览分配图像。");
    auto original = SelectObject(surface.dc, surface.bitmap);
    const auto brush = SendMessageW(window, WM_CTLCOLORDLG, reinterpret_cast<WPARAM>(surface.dc), reinterpret_cast<LPARAM>(window));
    FillRect(surface.dc, &rect, reinterpret_cast<HBRUSH>(brush));
    for (auto child = GetWindow(window, GW_CHILD); child; child = GetWindow(child, GW_HWNDNEXT)) {
        if (!(GetWindowLongPtrW(child, GWL_STYLE) & WS_VISIBLE)) continue;
        RECT bounds{};
        GetWindowRect(child, &bounds);
        MapWindowPoints(nullptr, window, reinterpret_cast<POINT*>(&bounds), 2);
        const auto retained = SaveDC(surface.dc);
        IntersectClipRect(surface.dc, bounds.left, bounds.top, bounds.right, bounds.bottom);
        SetViewportOrgEx(surface.dc, bounds.left, bounds.top, nullptr);
        SendMessageW(child, WM_PRINT, reinterpret_cast<WPARAM>(surface.dc), PRF_CLIENT | PRF_NONCLIENT | PRF_CHILDREN | PRF_ERASEBKGND);
        RestoreDC(surface.dc, retained);
    }
    SelectObject(surface.dc, original);

    auto factory = winrt::create_instance<IWICImagingFactory>(CLSID_WICImagingFactory);
    winrt::com_ptr<IWICBitmap> image;
    winrt::check_hresult(factory->CreateBitmapFromHBITMAP(surface.bitmap, nullptr, WICBitmapIgnoreAlpha, image.put()));
    winrt::com_ptr<IWICStream> stream;
    winrt::check_hresult(factory->CreateStream(stream.put()));
    winrt::check_hresult(stream->InitializeFromFilename(fs::absolute(destination).c_str(), GENERIC_WRITE));
    winrt::com_ptr<IWICBitmapEncoder> encoder;
    winrt::check_hresult(factory->CreateEncoder(GUID_ContainerFormatPng, nullptr, encoder.put()));
    winrt::check_hresult(encoder->Initialize(stream.get(), WICBitmapEncoderNoCache));
    winrt::com_ptr<IWICBitmapFrameEncode> frame;
    winrt::check_hresult(encoder->CreateNewFrame(frame.put(), nullptr));
    winrt::check_hresult(frame->Initialize(nullptr));
    winrt::check_hresult(frame->SetSize(rect.right, rect.bottom));
    auto format = GUID_WICPixelFormat24bppBGR;
    winrt::check_hresult(frame->SetPixelFormat(&format));
    winrt::check_hresult(frame->WriteSource(image.get(), nullptr));
    winrt::check_hresult(frame->Commit());
    winrt::check_hresult(encoder->Commit());
}

int Run(const std::vector<std::wstring>& options) {
    if (options.size() < 3) return 2;
    JsonObject result;
    try {
        if (options[0] == L"--test-game-delivery" && options.size()==6) {
            const fs::path dir=fs::absolute(options[1]);
            const fs::path manifest=options[2], pack=options[3];
            const auto action=options[4];
            auto read=[&](const std::wstring& key,uint64_t offset,size_t length,uint64_t total) {
                if (key.empty()) {
                    std::ifstream stream(manifest,std::ios::binary);
                    return std::string(std::istreambuf_iterator<char>(stream), {});
                }
                bool index=total<=8*1024*1024;
                std::ifstream stream(pack/(index?L"pc.index":L"pc.pack"),std::ios::binary);
                stream.seekg(offset);
                std::string bytes(length,0);
                if (!stream.read(bytes.data(),length)) throw Error(L"short fixture");
                if (!index && action==L"corrupt") bytes[0]^=1;
                return bytes;
            };
            auto progress=[](uint64_t,uint64_t){};
            std::stop_source stop;
            if (action==L"cancel") stop.request_stop();
            auto plan=delivery::Scan(read,{dir},action!=L"quick",stop.get_token(),progress);
            result.SetNamedValue(L"changes", JsonValue::CreateNumberValue(static_cast<double>(plan.changes.size())));
            result.SetNamedValue(L"bytes", JsonValue::CreateNumberValue(static_cast<double>(plan.download)));
            if (action==L"repair" || action==L"corrupt") {
                if (!fs::is_regular_file(dir/L"qa-fixture-only") || dir.filename()!=L"repair-fixture")
                    throw Error(L"fixture required");
                std::erase_if(plan.changes,[](const auto& c){
                    auto n=c.file.path.filename();
                    return n!=L"launcher.exe" && n!=L"baselib.dll" && n!=L"PackageManifest_DefaultPackage.version";
                });
                delivery::Repair(plan,stop.get_token(),progress);
            }
        } else if (options[0] == L"--test-game-read" && options.size()==3) {
            const auto read=delivery::Open(ParseRealm(options[1]));
            const auto index=delivery::Load(read);
            for (const auto* file : {&index.files.front(),&index.files.back()}) {
                auto bytes=read(index.key,file->offset,static_cast<size_t>(file->length),index.size);
                if (winrt::to_string(content::Encode(content::Sha(bytes)))!=file->digest)
                    throw Error(L"更新文件内容不匹配。");
            }
            result.SetNamedValue(L"files",JsonValue::CreateNumberValue(static_cast<double>(index.files.size())));
            SetText(result,L"patch",index.patch);
        } else if (options[0] == L"--test-launch" && options.size() == 3) {
            auto start = steady_clock::now();
            auto instance = ImportClient(fs::absolute(options[1]));
            if (instance.mode != L"exe") throw Error(L"本地启动测试只接受通用实例。");
            auto process = StartGame(instance);
            result.SetNamedValue(L"pid", JsonValue::CreateNumberValue(process.pid));
            result.SetNamedValue(L"microseconds", JsonValue::CreateNumberValue(static_cast<double>(Elapsed(start))));
        } else if (options[0] == L"--test-record") {
            SetText(result, L"cwd", fs::current_path().native());
            std::wstring entry(32768, L'\0');
            const auto size = GetModuleFileNameW(nullptr, entry.data(), static_cast<DWORD>(entry.size()));
            if (!size || size >= entry.size()) throw Error(L"无法记录测试进程入口。");
            entry.resize(size);
            SetText(result, L"entry", entry);
            JsonArray arguments;
            for (auto value = options.begin() + 1; value != options.end() - 1; ++value) {
                arguments.Append(JsonValue::CreateStringValue(*value));
            }
            result.SetNamedValue(L"arguments", arguments);
            result.SetNamedValue(L"gameTicketPresent", JsonValue::CreateBooleanValue(
                GetEnvironmentVariableW(L"OF_SF_TICKET", nullptr, 0) > 1));
            wchar_t port[6]{};
            const auto length = GetEnvironmentVariableW(L"OF_LOCAL_GAME_PORT", port, ARRAYSIZE(port));
            if (length && length < ARRAYSIZE(port) && GetEnvironmentVariableW(L"OF_SF_REALM_URL", nullptr, 0) > 1)
                SetText(result, L"launcherGamePort", port);
        } else if (options[0] == L"--test-parse-realm" && options.size() == 3) {
            const auto realm = ParseRealm(options[1]);
            SetText(result, L"origin", realm.origin);
            SetText(result, L"pin", realm.pin);
        } else if (options[0] == L"--test-probe" && options.size() == 4) {
            RealmAccount account(ParseRealm(options[1], options[2] == L"-" ? fs::path() : fs::path(options[2])));
            SetText(result, L"region", Text(account.Connect(), L"region_name"));
            SetText(result, L"via", account.Endpoint().origin);
            result.SetNamedValue(L"framed", JsonValue::CreateBooleanValue(account.IsFramed()));
        } else if (options[0] == L"--test-route-count" && options.size() == 4) {
            const auto selected = ParseRealm(options[1], options[2] == L"-" ? fs::path() : fs::path(options[2]));
            result.SetNamedValue(L"count", JsonValue::CreateNumberValue(static_cast<double>(PlayerEntries(selected).size())));
        } else if (options[0] == L"--test-sync-mod-content" && options.size() == 6) {
            Instance instance;
            instance.id = options[3];
            const auto realm = ParseRealm(options[1], options[2] == L"-" ? fs::path() : fs::path(options[2]));
            SetText(result, L"release", SyncRealmModContent(realm, instance, fs::absolute(options[4])));
        } else if (options[0] == L"--test-prepare-managed-stock" && options.size() == 3) {
            const auto input = fs::absolute(options[1]);
            const auto config = ReadObject(input);
            auto client = AddExe(Text(config, L"entry"));
            client.id = L"00000000-0000-0000-0000-000000000001";
            client.kit = Text(config, L"kit");
            client.managedMod = true;
            ApplyClientDefaults(client, client.kit);
            if (!IsStockClient(client) || client.kit.empty()) throw Error(L"原版客户端或联机组件未找到。");
            const auto realm = ParseRealm(Text(config, L"realm"), fs::path(Text(config, L"certificate")));
            std::wstring notice;
            RealmAccount account(realm);
            if (config.HasKey(L"backup")) account.AddLoopbackEntry(ParseRealm(Text(config, L"backup")));
            const auto prepared = PrepareOnlineStock(account, client, input.parent_path(), {}, notice);
            SetText(result, L"managedStatus", notice);
            SetText(result, L"entry", prepared.exe.native());
            SetText(result, L"digest", prepared.managedModEnvironment.contains(L"OFSF_MANAGED_MANIFEST_SHA256") ?
                    prepared.managedModEnvironment.at(L"OFSF_MANAGED_MANIFEST_SHA256") : L"");
            for (const auto& [field, key] : {std::pair{L"sessionUrl", L"OFSF_MANAGED_WSS"},
                                            std::pair{L"sessionPin", L"OFSF_MANAGED_WSS_CERT_SHA256"}}) {
                const auto item = prepared.managedModEnvironment.find(key);
                if (item != prepared.managedModEnvironment.end()) SetText(result, field, item->second);
            }
        } else if (options[0] == L"--test-mod-control" && options.size() == 3) {
            const auto config = ReadObject(fs::absolute(options[1]));
            const auto realm = ParseRealm(Text(config, L"realm"), fs::path(Text(config, L"certificate")));
            auto child = AddExe(Text(config, L"entry"));
            for (const auto& argument : config.GetNamedArray(L"arguments")) child.arguments.emplace_back(argument.GetString());
            TestModRoleControl(realm, child, config);
        } else if (options[0] == L"--test-challenge" && options.size() == 3) {
            const auto challenge = RequestChallenge(ParseRealm(options[1]), L"launcher_guest_fixture", L"register");
            result.SetNamedValue(L"imageBytes", JsonValue::CreateNumberValue(static_cast<double>(challenge.image.size())));
        } else if ((options[0] == L"--test-import-client" && options.size() == 3) ||
                   (options[0] == L"--test-client-defaults" && options.size() == 4)) {
            auto client = ImportClient(fs::absolute(options[1]));
            if (options[0] == L"--test-client-defaults") {
                const auto setup = ApplyClientDefaults(client, fs::absolute(options[2]));
                switch (setup) {
                case ClientSetup::Ready: SetText(result, L"setup", L"ready"); break;
                case ClientSetup::NeedsPlayerClient: SetText(result, L"setup", L"player"); break;
                case ClientSetup::NeedsKit: SetText(result, L"setup", L"kit"); break;
                case ClientSetup::NeedsChannel: SetText(result, L"setup", L"channel"); break;
                case ClientSetup::NeedsPorts: SetText(result, L"setup", L"ports"); break;
                }
            }
            SetText(result, L"entry", client.exe.native());
            SetText(result, L"workingDirectory", client.cwd.native());
            SetText(result, L"realm", client.realm);
            SetText(result, L"mode", client.mode);
            SetText(result, L"kit", client.kit.native());
            result.SetNamedValue(L"dispatchPort", JsonValue::CreateNumberValue(client.dispatchPort));
            result.SetNamedValue(L"gamePort", JsonValue::CreateNumberValue(client.gamePort));
            SetText(result, L"channel", client.channel);
            SetText(result, L"name", client.name);
        } else if (options[0] == L"--test-discover-clients" && options.size() == 5) {
            JsonArray entries;
            auto clients = DiscoverClients(fs::absolute(options[1]), fs::absolute(options[2]), options[3] == L"installed");
            for (const auto& client : clients) {
                JsonObject item;
                SetText(item, L"entry", client.exe.native());
                SetText(item, L"realm", client.realm);
                SetText(item, L"name", client.name);
                item.SetNamedValue(L"needsPlayer", JsonValue::CreateBooleanValue(NeedsPlayerLink(client)));
                entries.Append(item);
            }
            result.SetNamedValue(L"clients", entries);
        } else if (options[0] == L"--test-overfield-mod" && options.size() >= 5) {
            const auto client = AddExe(fs::absolute(options[1]));
            const auto& action = options[2];
            if (action != L"status") {
                ModChange change;
                std::vector<fs::path> paths;
                for (auto argument = options.begin() + 3; argument != options.end() - 1; ++argument)
                    if (*argument != L"-") paths.push_back(fs::absolute(*argument));
                change.files = SelectModFiles(paths);
                if (action == L"enable" || action == L"disable") change.core = action == L"enable";
                else if (action == L"enable-private" || action == L"disable-private") change.privateServer = action == L"enable-private";
                else if (action != L"import") return 2;
                ApplyOverFieldMod(client, change);
            }
            const auto status = InspectOverFieldMod(client);
            result.SetNamedValue(L"status", JsonValue::CreateNumberValue(static_cast<unsigned>(status.core)));
            result.SetNamedValue(L"private", JsonValue::CreateNumberValue(static_cast<unsigned>(status.privateServer)));
        } else if (options[0] == L"--test-bilibili-proxy" && options.size() == 4) {
            auto client = AddExe(fs::absolute(options[1]));
            client.channel = options[2];
            result.SetNamedValue(L"created", JsonValue::CreateBooleanValue(EnsureBilibiliProxy(client)));
            const auto proxy = client.exe.parent_path() / L"winmm.dll";
            result.SetNamedValue(L"winmm", JsonValue::CreateBooleanValue(fs::is_regular_file(proxy)));
        } else if (options[0] == L"--test-client-path" && options.size() >= 4 && options.size() <= 6) {
            const bool stock = options.size() >= 5 && options[3] == L"stock";
            if (options.size() >= 5 && !stock) return 2;
            auto instance = ImportClient(fs::absolute(options[1]));
            if (options.size() == 6) {
                GUID id{};
                if (options[4].size() != 36 || FAILED(CLSIDFromString((L"{" + options[4] + L"}").c_str(), &id)))
                    return 2;
                instance.id = options[4];
            }
            const auto client = PrepareClientPath(std::move(instance), fs::absolute(options[2]), stock);
            SetText(result, L"entry", client.exe.native());
            SetText(result, L"workingDirectory", client.cwd.native());
        } else if (options[0] == L"--test-gateway-ports" && options.size() == 4) {
            auto client = AddExe(fs::absolute(options[1]));
            client.kit = fs::absolute(options[2]);
            if (ApplyClientDefaults(client, client.kit) != ClientSetup::Ready)
                throw Error(L"玩家包未配置完成。");
            ResolveGatewayPorts(client);
            result.SetNamedValue(L"dispatchPort", JsonValue::CreateNumberValue(client.dispatchPort));
            result.SetNamedValue(L"gamePort", JsonValue::CreateNumberValue(client.gamePort));
        } else if (options[0] == L"--test-account" && options.size() == 4) {
            auto realm = ParseRealm(options[1], options[2] == L"-" ? fs::path() : fs::path(options[2]));
            Credentials fixture;
            fixture.username = L"launcher_fixture";
            fixture.password = L"a synthetic test credential";
            auto login = Authenticate(realm, fixture, false);
            if (!login.code.empty()) throw Error(login.code);
            result.SetNamedValue(L"authenticated", JsonValue::CreateBooleanValue(!login.ticket.empty()));
        } else if (options[0] == L"--test-save" && options.size() == 3) {
            auto config = ReadObject(fs::absolute(options[1]));
            Credentials fixture;
            fixture.username = L"save_fixture";
            fixture.password = L"synthetic save fixture password";
            result = VerifySaveImport(ParseRealm(Text(config, L"realm")), fixture,
                                      Text(config, L"kit"), Text(config, L"source"));
        } else if (options[0] == L"--test-host" && options.size() == 3) {
            const auto config = ReadObject(fs::absolute(options[1]));
            const auto name = Text(config, L"action");
            if (name != L"start" && name != L"stop" && name != L"status") throw Error(L"测试中的开服操作无效。");
            const auto action = name == L"start" ? HostAction::Start : name == L"stop" ? HostAction::Stop : HostAction::Status;
            const auto port = config.GetNamedNumber(L"port", 18443);
            if (port < 1024 || port > 65535 || port != static_cast<unsigned>(port)) throw Error(L"测试端口无效。");
            const auto host = RunHost(Text(config, L"kit"), Text(config, L"world"), action, static_cast<unsigned>(port),
                                      Text(config, L"listen"), {}, TraceProgress(result));
            result.SetNamedValue(L"running", JsonValue::CreateBooleanValue(host.running));
            result.SetNamedValue(L"active", JsonValue::CreateBooleanValue(host.active));
            result.SetNamedValue(L"port", JsonValue::CreateNumberValue(host.port));
            JsonArray known;
            for (const auto& address : host.addresses) known.Append(JsonValue::CreateStringValue(address));
            result.SetNamedValue(L"addresses", known);
            SetText(result, L"listen", host.address);
            SetText(result, L"invite", host.invite);
        } else if (options[0] == L"--test-online" && options.size() == 3) {
            const auto config = ReadObject(fs::absolute(options[1]));
            auto target = AddExe(Text(config, L"entry"));
            target.id = L"00000000-0000-0000-0000-000000000001";
            target.hideGuides = config.GetNamedBoolean(L"hideGuides", false);
            target.managedMod = config.GetNamedBoolean(L"managedMod", false);
            const bool stock = config.GetNamedBoolean(L"stock", false);
            target.mode = stock ? L"exe" : L"ofsf";
            target.kit = Text(config, L"kit");
            if (!stock) target.channel = L"taptap";
            auto port = [&](std::wstring_view name) {
                double value = config.GetNamedNumber(name);
                if (value < 1 || value > 65535 || value != static_cast<unsigned>(value)) throw Error(L"测试端口无效。");
                return static_cast<unsigned>(value);
            };
            target.dispatchPort = port(L"dispatch");
            target.gamePort = port(L"game");
            if (!target.kit.empty()) ApplyClientDefaults(target, target.kit);
            for (const auto& argument : config.GetNamedArray(L"arguments")) target.arguments.emplace_back(argument.GetString());
            auto realm = ParseRealm(Text(config, L"realm"), fs::path(Text(config, L"certificate")));
            // A two-device test needs the launcher's Mod broker until the game exits.
            // Keep the existing short timeout for all ordinary automation.
            const double waitMs = config.GetNamedNumber(L"waitGameMs", 30000);
            if (waitMs < 1 || waitMs > 7200000 || waitMs != static_cast<DWORD>(waitMs) ||
                (waitMs > 30000 && (realm.host != L"127.0.0.1" || config.HasKey(L"backup"))))
                throw Error(L"双端联调只接受本机回环地址和最长两小时的等待时间。");
            Credentials fixture;
            fixture.username = L"launcher_fixture";
            fixture.password = L"a synthetic test credential";
            fixture.nickname = Text(config, L"nickname");
            fixture.birthday = Text(config, L"birthday");
            RealmAccount account(realm);
            if (config.HasKey(L"backup")) account.AddLoopbackEntry(ParseRealm(Text(config, L"backup")));
            const auto progress = TraceProgress(result, ClientLaunchPath(target));
            const auto state = fs::absolute(options[1]).parent_path();
            if (stock) {
                if (!IsStockClient(target) || target.kit.empty()) throw Error(L"原版客户端或联机组件未找到。");
                std::wstring notice;
                target = PrepareOnlineStock(account, target, state, progress, notice);
                if (!notice.empty()) SetText(result, L"managedStatus", notice);
                result.SetNamedValue(L"managedMod", JsonValue::CreateBooleanValue(!target.managedModEnvironment.empty()));
            }
            auto login = Authenticate(account, fixture, false, progress);
            SetText(result, L"via", account.Endpoint().origin);
            if (!login.code.empty()) throw Error(login.code);
            Bridge bridge;
            const auto pid = LaunchOnline(target, account.Endpoint(), login, state, bridge, progress);
            SetText(result, L"entry", target.exe.native());
            if (config.GetNamedBoolean(L"waitGame", false) &&
                WaitForSingleObject(bridge.game.get(), static_cast<DWORD>(waitMs)) != WAIT_OBJECT_0)
                throw Error(L"测试游戏未正常退出。");
            if (config.GetNamedBoolean(L"waitGatewayExit", false) &&
                (!bridge.process || WaitForSingleObject(bridge.process.get(), 8000) != WAIT_OBJECT_0)) {
                throw Error(L"游戏退出后网关未关闭。");
            }
            result.SetNamedValue(L"pid", JsonValue::CreateNumberValue(pid));
        } else return 2;
        result.SetNamedValue(L"ok", JsonValue::CreateBooleanValue(true));
    } catch (...) {
        result.SetNamedValue(L"ok", JsonValue::CreateBooleanValue(false));
        SetText(result, L"error", ExceptionMessage());
    }
    DiagnosticOutput(options.back(), result);
    return result.GetNamedBoolean(L"ok") ? 0 : 1;
}
}
