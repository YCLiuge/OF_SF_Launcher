// The actual C++ launcher runs this child with its in-package .NET runtime.
// Load unmodified candidate assemblies. Do not run Unity or use any account.
using System;
using System.IO;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System.Runtime.Loader;
using System.Threading;
using System.Threading.Tasks;

const BindingFlags InstanceFlags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
const BindingFlags StaticFlags = BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
string Setting(string name) => Environment.GetEnvironmentVariable("OFSF_MANAGED_" + name)
    ?? throw new InvalidDataException("Missing " + name);
void Check(bool value) { if (!value) throw new InvalidDataException("Invalid launch fixture"); }
string step = "host";
try
{
    using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(15));
    var token = deadline.Token;
    string root = args[0];
    var stock = args[1];
    var roots = new[] { Path.Combine(stock, "loader/MelonLoader/net6"),
                        Directory.GetDirectories(Path.Combine(stock, "interop-v1")).Single() };
    AssemblyLoadContext.Default.Resolving += (context, name) =>
    {
        string? path = roots.Select(p => Path.Combine(p, name.Name + ".dll")).FirstOrDefault(File.Exists);
        return path == null ? null : context.LoadFromAssemblyPath(path);
    };
    var host = AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.Combine(root, "Mods/mod.dll"));
    var alc = new AssemblyLoadContext("logic_main", isCollectible: true);
    using var file = File.OpenRead(Path.Combine(root, "ManagedModules/Logic.dll"));
    var logic = alc.LoadFromStream(file);
    Type Host(string type) => host.GetType("Ofsf.ManagedMod." + type, throwOnError: true)!;
    // Resolve the actual referenced UI and character APIs against the portable
    // release metadata, without invoking any native Unity code.
    step = "unity-api";
    var seen = new HashSet<string>();
    var optional = new[] { "ChineseChessModule", "DrawGuessModule", "GameOptimizerModule",
                           "ChatGuardModule", "HomeEditorModule", "LocalHomeModule", "OfContractsModule",
                           "MapHotUpdateModule", "MemorialPlacementModule", "ArcadeModule" };
    string ModulePath(string name) => Path.Combine(root, "ManagedModules", name + ".dll");
    var modules = new List<(Assembly Loaded, string Path)> { (host, host.Location), (logic, file.Name) };
    step = "sdk-capability";
    var feature = Host("ManagedHost").GetMethod("TryOpenFeature", BindingFlags.Public | BindingFlags.Static);
    Check(feature?.ReturnType == typeof(bool) && feature.GetParameters().Single().ParameterType == typeof(string));
    step = "pre-skill-ui";
    // Exercise the real loader in a private instance. Substituting only ILogic
    // avoids Melon registration, any player connection and any Unity calls.
    var loaderType = host.GetType("ModLoader.LogicLoader", true)!;
    var loader = Activator.CreateInstance(loaderType)!;
    var moduleType = host.GetType("ModLoader.LogicModule", true)!;
    var makeProxy = typeof(DispatchProxy).GetMethods().Single(m => m.Name == "Create" && m.IsGenericMethod)
        .MakeGenericMethod(host.GetType("ModLoader.ILogic", true)!, typeof(TickCounter));
    var registry = (System.Collections.IDictionary)loaderType.GetField("_modules", InstanceFlags)!.GetValue(loader)!;
    var ids = new[] { "logic_main", "custom", "chinese_chess", "arcade", "ofsf_sdk_pack" };
    var instances = Array.CreateInstance(moduleType, ids.Length);
    var ticks = new List<TickCounter>();
    for (int i = 0; i < ids.Length; ++i)
    {
        var testModule = Activator.CreateInstance(moduleType)!;
        var logicEntry = (TickCounter)makeProxy.Invoke(null, null)!;
        ticks.Add(logicEntry);
        moduleType.GetProperty("Id")!.SetValue(testModule, ids[i]);
        moduleType.GetProperty("Logic")!.SetValue(testModule, logicEntry);
        instances.SetValue(testModule, i);
        registry.Add(ids[i], testModule);
    }
    loaderType.GetField("_orderedModules", InstanceFlags)!.SetValue(loader, instances);
    var early = loaderType.GetMethod("Tick", InstanceFlags, null, new[] { typeof(bool) }, null)!;
    early.Invoke(loader, new object[] { true });
    Check(ticks.Select(x => x.Calls).SequenceEqual(new[] { 0, 0, 1, 1, 1 }));
    registry.Remove("arcade");
    loaderType.GetMethod("Tick", Type.EmptyTypes)!.Invoke(loader, null);
    Check(ticks.Select(x => x.Calls).SequenceEqual(new[] { 1, 1, 2, 1, 2 }));
    Console.WriteLine("PASS early SDK and optional ticks, original skill UI gate and stale module exclusion");
    if (File.Exists(ModulePath("OfSdkPack")))
    {
        var sdkContext = new AssemblyLoadContext("ofsf_sdk_pack", isCollectible: true);
        using var sdkImage = File.OpenRead(ModulePath("OfSdkPack"));
        var sdk = sdkContext.LoadFromStream(sdkImage);
        var entry = sdk.GetType("OverField.Adapters.Entry", true)!;
        Check(host.GetType("ModLoader.ILogic", true)!.IsAssignableFrom(entry));
        Check(typeof(IServiceProvider).IsAssignableFrom(entry) && !sdk.GetReferencedAssemblies().Any(a => a.Name == "Chat.Client"));
        modules.Add((sdk, sdkImage.Name));
        Console.WriteLine("PASS SDK pack is a collectible ILogic + IServiceProvider using mod.dll");
    }
    foreach (var (name, method) in new[] { ("UI_Chat_ViewCtrl", "OnEmotionCellRender"),
                                          ("UI_Emotion_ViewCtrl", "OnEmotionItemRenderer") })
    {
        step = "native-stock-list-" + name;
        var game = AssemblyLoadContext.Default.LoadFromAssemblyName(new AssemblyName("Assembly-CSharp"));
        var view = game.GetType("Il2CppInutan." + name, true)!;
        var transform = AssemblyLoadContext.Default.LoadFromAssemblyName(new AssemblyName("UnityEngine.CoreModule"))
            .GetType("UnityEngine.Transform", true)!;
        Check(view.GetMethod(method, InstanceFlags, null, new[] { transform, typeof(int) }, null) != null);
    }
    foreach (var (name, method) in new[]
    {
        ("UIChatSystem", "OnPanelReady"), ("UIChatSystem", "ShowExpressPage"),
        ("UIChatSystem", "OnChangeChatChannel"), ("ChatSystem", "GetPrivateChatMsgRecordRsp"),
        ("UI_Chat_ViewCtrl", "SetEmotionListData"), ("UI_Chat_ViewCtrl", "OnEmotionCellRender"),
        ("UI_Chat_ViewCtrl", "OnCellRender")
    })
    {
        step = "author-native-" + method;
        var game = AssemblyLoadContext.Default.LoadFromAssemblyName(new AssemblyName("Assembly-CSharp"));
        var view = game.GetType("Il2CppInutan." + name, true)!;
        Check(view.GetMethod(method, InstanceFlags) != null);
    }
    Console.WriteLine("PASS all seven author native emoji hooks and both shared strip targets");
    {
        step = "native-title-bubble";
        var adapter = host.GetType("EmojiModule.NativeStickerBubble", true)!;
        var bubble = adapter.GetMethod("Prepare", StaticFlags)!.GetParameters()[0].ParameterType;
        Check(bubble.Name == "UI_Title_ViewSub_Bubble");
        foreach (var method in new[] { "SetExpresstion", "SetMessage", "SetItem", "OnClose", "OnTargetLost", "OnDestroy" })
        {
            step = "native-title-" + method;
            var entry = bubble.GetMethod(method, InstanceFlags);
            Check(entry != null);
            if (method == "SetExpresstion")
                Check(entry!.GetParameters()[3].ParameterType.FullName == "UnityEngine.Transform");
        }
        Console.WriteLine("PASS all six native title bubble hooks and expression target on " + bubble.FullName);
    }
    if (optional.Any(name => File.Exists(ModulePath(name))))
    {
        foreach (string name in optional)
        {
            step = "optional-" + name;
            var context = new AssemblyLoadContext(name, isCollectible: true);
            using var moduleImage = File.OpenRead(ModulePath(name));
            var loaded = context.LoadFromStream(moduleImage);
            Check(loaded.GetName().Name == name);
            Check(host.GetType("ModLoader.ILogic", true)!.IsAssignableFrom(loaded.GetType(name + ".Entry", true)!));
            Check(!loaded.GetReferencedAssemblies().Any(a => a.Name is "System.Net.Http" or "System.Diagnostics.Process" or "Chat.Client"));
            modules.Add((loaded, moduleImage.Name));
        }
    }
    foreach (var (assembly, path) in modules)
    {
        using var image = new PEReader(File.OpenRead(path));
        var metadata = image.GetMetadataReader();
        foreach (var handle in metadata.MemberReferences)
        {
            var item = metadata.GetMemberReference(handle);
            if (item.Parent.Kind != HandleKind.TypeReference) continue;
            var type = metadata.GetTypeReference((TypeReferenceHandle)item.Parent);
            var ns = metadata.GetString(type.Namespace);
            bool optionalApi = assembly != host && assembly != logic &&
                (ns == "Chat.Client" || ns == "ModLoader" || ns == "mod" || ns.StartsWith("mod.", StringComparison.Ordinal));
            if (!optionalApi && ns != "Il2CppInutan" && !ns.StartsWith("UnityEngine", StringComparison.Ordinal)) continue;
            var key = metadata.GetString(type.Name) + "." + metadata.GetString(item.Name);
            step = "unity-" + key;
            Check(assembly.ManifestModule.ResolveMember(MetadataTokens.GetToken(handle)) != null);
            if (!optionalApi) seen.Add(key);
        }
        if (assembly != host && assembly != logic) AssemblyLoadContext.GetLoadContext(assembly)!.Unload();
    }
    foreach (string method in new[] { "PlayerSystem.get_MainPlayerEntity", "PlayerEntity.get_PlayerModel",
        "PlayerModel.get_NickName", "IHomeSystem.get_sys", "HomeSystem.get__channelId_k__BackingField",
        "ImageConversion.LoadImage", "InputField.set_textComponent", "RawImage.set_texture", "Button.get_onClick",
        "PlayerSystem.get_MainCharacterEntity", "PlayerSystem.GetPlayerEntity", "PlayerSystem.GetPlayerMainCharacterEntity",
        "UIChatSystem.get__LastChatChannel", "UIChatSystem.get__PrivatePlayerID", "UIChatSystem.get__PrivatePlayerNickName",
        "PlayerPrefs.SetFloat", "Screen.get_safeArea", "VideoPlayer.Prepare", "VideoPlayer.Play", "VideoPlayer.Pause",
        "VideoPlayer.set_time", "VideoPlayer.set_targetTexture", "VideoPlayer.SetTargetAudioSource" })
    {
        step = "missing-" + method;
        Check(seen.Contains(method));
    }
    if (args.Length == 3 && args[2] == "media")
    {
        step = "watch-media";
        await WatchMedia.Verify(host);
        return 0;
    }
    if (args.Length == 2)
    {
        Console.WriteLine("PASS " + seen.Count + " Unity and Il2CppInutan API names resolved against " + new DirectoryInfo(stock).Parent!.Name);
        // Check the actual signed-host input, not an independent copy of
        // the origin policy. No client or network socket is created here.
        var authorities = (string[])Host("RelayLink").GetField("PublicAuthorities", StaticFlags)!.GetValue(null)!;
        string authority = authorities.First();
        foreach (string key in new[] { "OF_SF_CA", "OF_SF_CERT_SHA256", "OF_SF_REALM", "OFSF_MANAGED_WSS_CERT_SHA256" })
            Environment.SetEnvironmentVariable(key, null);
        Environment.SetEnvironmentVariable("OF_SF_REALM_URL", "https://" + authority);
        Environment.SetEnvironmentVariable("OFSF_MANAGED_REALM", "ofsf");
        Environment.SetEnvironmentVariable("OFSF_MANAGED_CHANNEL", "stable");
        step = "published-origin";
        var allowed = Host("RelayLink").GetMethod("SystemOrigin", StaticFlags)!;
        bool Allows(string target) => (bool)allowed.Invoke(null, new object[] {
            new Uri("wss://" + target + "/mod/v1/session") })!;
        Check(Allows(authority) && !Allows("other.invalid:18443"));
        foreach (var route in authorities)
        {
            Environment.SetEnvironmentVariable("OF_SF_REALM_URL", "https://" + route);
            Check(Allows(route));
        }
        Environment.SetEnvironmentVariable("OF_SF_REALM_URL", "https://other.invalid:18443");
        Check(!Allows(authority) && !Allows("other.invalid:18443"));
        Console.WriteLine("PASS candidate host selects system trust only for the reviewed matching origin");
        return 0;
    }
    step = "control";
    var control = Host("LauncherRoleControl");
    var broker = control.GetMethod("FromEnvironment", StaticFlags)!.Invoke(null, null)!;
    var generation = (Func<long>)control.GetProperty("Generation", InstanceFlags)!.GetMethod!
        .CreateDelegate(typeof(Func<long>), broker);
    var uri = new Uri(Setting("WSS"));
    Check(uri.IsLoopback && uri.Scheme == "wss" && Setting("WSS_CERT_SHA256") == args[2]);
    var module = Setting("MODULE");
    var relay = Host("RelayLink");
    var ctor = relay.GetConstructors(InstanceFlags)[0];
    var link = ctor.Invoke(new object[] { uri, module, args[2], broker, generation });
    for (long epoch = 1; epoch <= 2; epoch++)
    {
        step = "broker-tls-upgrade-" + epoch;
        string channel = (127 + epoch).ToString();
        using var stream = await (Task<Stream>)relay.GetMethod("OpenAsync", InstanceFlags)!
            .Invoke(link, new object[] { channel, token })!;
        Check(generation() == epoch);
        step = "hello-" + epoch;
        var transport = logic.GetType("Logic.Network.Transport.ChatClient", throwOnError: true)!;
        using var client = (IDisposable)Activator.CreateInstance(transport)!;
        await (Task)transport.GetMethod("ConnectRelayAsync", InstanceFlags)!
            .Invoke(client, new object[] { stream, "测试角色", token, 10 })!;
        Check((string)transport.GetProperty("Nick")!.GetValue(client)! == "测试角色");
        step = "emoji-" + epoch;
        await (Task)transport.GetMethod("SendEmojiAsync")!
            .Invoke(client, new object[] { channel, args[3], "[mod-emoji:v2:n:]", token })!;
        step = "watch-" + epoch;
        var snapshot = (Task)transport.GetMethod("RequestScreenSnapshotAsync")!
            .Invoke(client, new object[] { channel, token })!;
        await snapshot;
        var screen = snapshot.GetType().GetProperty("Result")!.GetValue(snapshot)!;
        object Value(string key) => screen.GetType().GetProperty(key)!.GetValue(screen)!;
        Check((string)Value("Channel") == channel && (string)Value("OwnerId") == "android" &&
            (string)Value("Bvid") == "BV1ab23cd45E" && (int)Value("Page") == 2 && (long)Value("PositionMs") == 5125);
    }
    step = "revoke";
    await (Task)control.GetMethod("RevokeAsync")!.Invoke(broker, new object[] { module, token })!;
    File.WriteAllText(args[4], "PASS");
    return 0;
}
catch (Exception error)
{
    string message = "FAIL " + step + " " + error.GetBaseException().GetType().Name;
    if (args.Length <= 3) Console.Error.WriteLine(message);
    else File.WriteAllText(args[4], message);
    return 1;
}

public class TickCounter : DispatchProxy
{
    public int Calls;
    protected override object? Invoke(MethodInfo? method, object?[]? args)
    {
        if (method?.Name == "OnUpdate") ++Calls;
        return null;
    }
}
