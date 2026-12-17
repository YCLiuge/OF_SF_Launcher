// The host uses the staged LogicLoader, ReleaseItem and RelayModules. Compile
// the other branch into three independent copies of the PC SDK entry and runtime.
#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using ModLoader;
using Ofsf.ManagedMod;

#if SDK_CANDIDATE
using OverField.ModSdk;
using System.Threading;
using System.Threading.Tasks;

namespace OverField
{
    public static class Project
    {
#if SDK_UPDATED
        public const string Version = "updated";
#else
        public const string Version = "test";
#endif
        [System.Runtime.CompilerServices.ModuleInitializer]
        internal static void MarkLoaded() =>
            MsgUI.i.Initializers.Add(typeof(Project).Assembly.GetName().Name + "/" + Version);
        public static IModule[] Create() => new IModule[] { new Clock() };
    }

    internal sealed class Clock : IModule
    {
        public ModuleInfo Info { get; } = new("clock", "时钟", "1");
        public void OnLoad(IModuleContext api) => api.UI.AddAction("read", "读数", () => api.UI.Notify("tick"));
        public void OnUnload() { }
    }
}

namespace OverField.Adapters
{
    internal sealed class ChatRelay : IRelay, IDisposable, IServiceProvider
    {
        public IPlayer Player { get; }
        public ChatRelay(Chat.Client.ChatClient client, string realm, string channel,
            string? id, string? scene, Func<string, bool>? open)
            => Player = new Player(realm, id, channel, client.SessionId, "test", scene);
        public object? GetService(Type type) => null;
        public bool Connected => true;
        public event Action<Packet>? Received { add { } remove { } }
        public event Action<RoomChange>? RoomChanged { add { } remove { } }
        public Task BroadcastAsync(string text, CancellationToken token) => throw new NotSupportedException();
        public Task<RoomInfo> EnterAsync(string name, bool create, CancellationToken token) => throw new NotSupportedException();
        public Task LeaveAsync(RoomInfo room, CancellationToken token) => throw new NotSupportedException();
        public Task<int> SendAsync(RoomInfo room, string text, string? recipient, CancellationToken token)
            => throw new NotSupportedException();
        public void Dispose() { }
    }
}
#else
namespace MelonLoader
{
    internal static class MelonLogger
    {
        internal static void Msg(string text) { }
        internal static void Warning(string text) => Console.Error.WriteLine(text);
        internal static void Error(string text) => Console.Error.WriteLine(text);
    }
}

namespace Chat.Client
{
    public sealed class ChatClient
    {
        public bool IsConnected => true;
        public string SessionId => "fixture";
    }
}

namespace mod.st
{
    public sealed class NetChater
    {
        public static readonly NetChater Instance = new();
        public Chat.Client.ChatClient Client { get; } = new();
        public string DesiredChannel => "7";
        public bool ChannelReady { get; set; } = true;
        public int ChannelRevision { get; set; }
    }
}

public sealed class MsgUI
{
    public static readonly MsgUI i = new();
    internal readonly Dictionary<string, Action<string[]>> Commands = new();
    internal readonly List<string> Lines = new();
    public readonly List<string> Initializers = new();
    public void RegisterCommand(string key, Action<string[]> action) => Commands[key] = action;
    public void Log(string text) => Lines.Add(text);
}

namespace Ofsf.ManagedMod
{
    internal static class RelayEmoji { public static bool IsImage(string path, ReleaseItem item) => false; }
    internal static class RelayLink { public static bool Channel(string key, out int value) => int.TryParse(key, out value); }

    public static partial class ManagedHost
    {
        private static ManagedRelease? release;
        public static bool Requested => true;
        private static bool follow => false;
        private static string room => "";
        private static void Message(string text) => MsgUI.i.Log(text);

        public static void Main()
        {
            int checks = 0;
            void Check(bool ok, string reason)
            {
                if (!ok) throw new InvalidOperationException(reason);
                checks++;
            }
            ReleaseItem Pack(string name, string id, string folder = "")
            {
                string path = Path.Combine(AppContext.BaseDirectory, folder, "ManagedModules", name + ".dll");
                var bytes = File.ReadAllBytes(path);
                return new(path, "module", Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant(),
                    bytes.Length, id, 210);
            }
            void Generation(params ReleaseItem[] items) => release = (ManagedRelease)Activator.CreateInstance(
                typeof(ManagedRelease), System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance,
                null, new object[] { "fixture", items, Array.Empty<ReleaseItem>() }, null)!;
            MenuEntry Row(string id, string command = "") =>
                SdkMenu().Single(row => row.Module == id && row.Command == command);

            const string one = "ofsdk_clock", two = "ofsdk_clock_2";
            var loader = LogicLoader.Instance;
            var legacy = Pack("OfSdkPack", SdkPack);
            var a = Pack("OfSdk_clock", one);
            var b = Pack("OfSdk_clock_2", two);
            var ui = MsgUI.i;
            Check(!Optional(SdkPack) && !Optional("logic_main") && !Optional("my_mod") &&
                Optional(one) && Optional(two), "only named SDK packs are deferred");
            Check(AutoLoad(legacy) && !AutoLoad(a with { Module = "other" }) &&
                !AutoLoad(legacy with { Module = "OFSdk_invalid" }), "reserved filename and module ID");
            Check(!loader.LoadModuleFromBytes(one, a.VerifyAndRead()) &&
                !loader.LoadModuleFromBytes("unrelated", a.VerifyAndRead()) && !ui.Commands.ContainsKey(one) &&
                ui.Initializers.Count == 0, "no assembly initializer under a reserved or substituted name");
            loader.UnloadAll();

            Generation(a with { Module = "ofsdk_A" }, b with { Module = "ofsdk_z" });
            Check(SdkMenu().Count == 0, "reject malformed IDs and mismatched filenames");
            Generation(a with { Sha256 = new string('0', 64) });
            Check(!RunMenu(Row(one)) && !loader.HasModule(one), "changed digest");
            Generation(Pack("OfSdk_wrong", "ofsdk_wrong"));
            Check(!RunMenu(Row("ofsdk_wrong")) && loader.ModuleCount == 0 && ui.Initializers.Count == 0,
                "renamed assembly rejected before execution");
            Generation(b with { });  // A fresh manifest produces fresh ReleaseItem objects.
            var early = Row(two);
            Generation(legacy, a, b);
            Check(!RunMenu(early), "retired generation");
            foreach (var item in release!.Modules.Where(AutoLoad))
                Check(loader.LoadModuleFromBytes(item.Module!, item.VerifyAndRead()), "legacy autoload");
            Check(loader.ModuleCount == 1 && loader.HasModule(SdkPack), "no independent autoload");
            var start = Row(one);
            Check(RunMenu(start) && !RunMenu(start) && RunMenu(Row(two)), "independent activation");
            Check(!IsSdkPackEnabled(one) && !IsSdkPackEnabled(two), "handshake is scoped to OnLoad");
            loader.Tick(true);
            Check(ui.Commands.Keys.ToHashSet().SetEquals(new[] { "ofsdk", one, two }),
                "three disjoint console commands");
            var oldAction = Row(one, "clock.read");
            var oldToggle = Row(one, "open");
            Check(oldAction.Label.StartsWith("clock  ·  读数") && RunMenu(oldAction) &&
                ui.Lines.Last().Contains("tick"), "pack-labelled local action");
            Check(!RunMenu(oldAction with { Pack = null }), "named action requires a signed pack");
            var net = mod.st.NetChater.Instance;
            net.ChannelReady = false;
            Check(!RunMenu(oldAction), "unavailable channel");
            net.ChannelReady = true;
            var provider = (IServiceProvider)loader.GetModule(one);
            var actions = (IDictionary<string, Action>)provider.GetService(typeof(IReadOnlyDictionary<string, Action>))!;
            bool replaced = false;
            actions["clock.read"] = () => replaced = true;
            Check(!RunMenu(oldAction) && !replaced && RunMenu(Row(one, "clock.read")) && replaced,
                "an old button cannot run a replacement action in the same channel");
            var oldCommand = ui.Commands[one];
            Check(RunMenu(oldToggle, true) && !loader.HasModule(one), "deactivate");
            int lines = ui.Lines.Count;
            oldCommand(new[] { "clock.read" });
            ui.Commands[one](new[] { "clock.read" });
            Check(ui.Lines.Count == lines && ui.Commands[one].Target == null, "console callback detached");
            Check(!RunMenu(oldAction) && RunMenu(Row(two, "clock.read")) && RunMenu(Row(SdkPack, "clock.read")),
                "other packs stay active");
            Check(RunMenu(Row(one)), "reactivate");
            loader.Tick(true);
            Check(!RunMenu(oldToggle, true) && !RunMenu(oldAction) && RunMenu(Row(one, "clock.read")),
                "old buttons cannot affect a later instance");
            var priorChannel = Row(two, "clock.read");
            net.ChannelRevision++;
            Check(!RunMenu(priorChannel), "old channel");
            loader.UnloadAll();
            Generation(legacy, b);
            Check(!SdkMenu().Any(row => row.Module == one) && RunMenu(Row(two)), "removed pack absent on restart");

            // Use fresh manifests and settings on each simulated launch. All
            // files are restricted to this run's isolated compiler output.
            string profile = Path.Combine(AppContext.BaseDirectory, "profile");
            string key = "04" + new string('a', 128);
            var newer = Pack("OfSdk_clock", one, "updated");
            void Boot(ReleaseItem? first, string realm = "main", string channel = "stable", string? signer = null)
            {
                loader.UnloadAll();
                ui.Initializers.Clear();
                ui.Commands.Clear();
                var items = new List<ReleaseItem> { legacy with { }, b with { } };
                if (first != null) items.Add(first with { });
                Generation(items.ToArray());
                sdkChoices = new SdkChoices(profile, realm, channel, signer ?? key, release!.Modules.Where(Independent));
                foreach (var item in release.Modules.Where(AutoLoad))
                    if (!loader.LoadModuleFromBytes(item.Module!, item.VerifyAndRead())) throw new Exception("fixture");
                RestoreSdkPacks();
                loader.Tick(true);
            }
            Boot(a);
            Check(ChoicesAvailable && ui.Initializers.SequenceEqual(new[] { "OfSdkPack/test" }) &&
                RunMenu(Row(one)) && RunMenu(Row(two)), "fresh profile starts legacy only");
            string settings = Directory.GetFiles(Path.Combine(profile, "OverField", "ModChoices"), "*.json").Single();
            Boot(a);
            Check(loader.ModuleCount == 3 && RunMenu(Row(one, "clock.read")) &&
                RunMenu(Row(two, "clock.read")), "restore two approved packs alongside the legacy pack");
            Check(RunMenu(Row(two, "open"), true), "remember explicit disable");
            Boot(a);
            Check(loader.HasModule(one) && !loader.HasModule(two), "disabled pack stays disabled after restart");
            Boot(a, realm: "other");
            Check(loader.ModuleCount == 1 && RunMenu(Row(two)), "separate realm approvals");
            Boot(a, channel: "preview");
            Check(loader.ModuleCount == 1, "separate signed distribution channels");
            Boot(a, signer: "04" + new string('b', 128));
            Check(loader.ModuleCount == 1, "separate publishing keys");
            Boot(a);
            Check(loader.HasModule(one) && !loader.HasModule(two) && RunMenu(Row(two)), "return to original realm");
            Boot(a with { Path = newer.Path });
            Check(!loader.HasModule(one) && loader.HasModule(two) && !ui.Initializers.Contains("OfSdk_clock/updated"),
                "restore verifies the exact approved image again and isolates failures");
            Boot(newer);
            Check(!loader.HasModule(one) && loader.HasModule(two) && Row(one).Label.Contains("确认启用") &&
                !ui.Initializers.Contains("OfSdk_clock/updated"), "updated code held before module initialization");
            Boot(a);
            Check(!loader.HasModule(one) && Row(one).SecondaryLabel == "不启用", "rollback cannot revive an old approval");
            Boot(newer);
            Check(RunMenu(Row(one)) && ui.Initializers.Contains("OfSdk_clock/updated"), "confirm new bytes");
            Boot(newer);
            Check(loader.ModuleCount == 3, "restore confirmed update");
            Boot(a);
            Check(!loader.HasModule(one) && RunMenu(Row(one), true), "decline a changed package");
            Boot(a);
            Check(Row(one).Secondary == "" && RunMenu(Row(one)), "decline persists, user may enable later");
            Boot(null);
            Boot(a);
            Check(!loader.HasModule(one) && loader.HasModule(two), "removed pack loses approval");
            using (File.Open(settings, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
            {
                Check(SdkMenu().Any(row => row.Module == two) && ChoicesAvailable, "menu refresh needs no disk I/O");
                Boot(a);
                ui.Lines.Clear();
                Check(!ChoicesAvailable && loader.ModuleCount == 1 && RunMenu(Row(one)) &&
                    ui.Lines.Any(text => text.Contains("保存失败")), "locked store allows session only");
            }
            Boot(a);
            Check(!loader.HasModule(one) && loader.HasModule(two), "failed save cannot opt a new pack in");
            Check(RunMenu(Row(one)), "restore after transient settings failure");
            using (File.Open(settings, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
                Check(RunMenu(Row(one, "open"), true) && !loader.HasModule(one) && !ChoicesAvailable,
                    "stop immediately, even when the settings cannot be replaced");
            Boot(a);
            Check(!loader.HasModule(one) && loader.HasModule(two) && ChoicesAvailable,
                "a deferred revocation survives restart without disabling other packs");
            File.WriteAllText(settings, "{");
            Boot(a);
            Check(!ChoicesAvailable && loader.ModuleCount == 1, "unreadable settings fail closed");
            File.WriteAllText(settings, new string(' ', 65537));
            Boot(a);
            Check(!ChoicesAvailable && loader.ModuleCount == 1, "bounded settings input");
            loader.UnloadAll();
            Console.WriteLine($"PASS {checks} SDK checks with real .NET 6 loader, console entry and module lifecycle");
        }
    }
}
#endif
