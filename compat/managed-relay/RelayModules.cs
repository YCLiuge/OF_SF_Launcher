#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using ModLoader;

namespace Ofsf.ManagedMod;

public static partial class ManagedHost
{
    static partial void TickModulePanel();
    static partial void CloseModulePanel();

    // Optional author modules and independent SDK packs are deferred. Loading them
    // on demand keeps Harmony patches, render settings and scene UI opt-in.
    private static readonly (string Key, string Name, string Id)[] Features =
    {
        /* author_modules.REGISTRY */
    };
    private static readonly Dictionary<string, string> OptionalModules =
        Features.ToDictionary(item => item.Key, item => item.Id, StringComparer.Ordinal);

    private const string SdkPrefix = "ofsdk_";
    [ThreadStatic] private static (ReleaseItem Item, byte[] Image)? startingSdkPack;
    private static SdkChoices? sdkChoices;
    private static bool ChoicesAvailable => sdkChoices?.Available == true;

    // The whole prefix is reserved. Even a malformed SDK entry must not fall
    // through to the startup loop and execute as a regular author module.
    internal static bool Optional(string? id) => id != null &&
        (OptionalModules.ContainsValue(id) || id.StartsWith(SdkPrefix, StringComparison.OrdinalIgnoreCase));

    internal static bool AutoLoad(ReleaseItem item) => !Optional(item.Module) &&
        !Path.GetFileName(item.Path).StartsWith("OfSdk_", StringComparison.OrdinalIgnoreCase);

    // Called synchronously from the independent SDK entry's OnLoad. Older
    // hosts do not expose this handshake, so those entries remain dormant.
    public static bool IsSdkPackEnabled(string moduleId) =>
        startingSdkPack is { } request && request.Item.Module == moduleId;

    // Called by the staged LogicLoader BEFORE LoadFromStream. Reading PE
    // metadata cannot run a module initializer. A renamed SDK DLL must not
    // bypass the opt-in path by claiming to be a regular startup module.
    internal static bool AllowAssembly(string id, byte[] image)
    {
        using var pe = new PEReader(new MemoryStream(image, writable: false));
        var metadata = pe.GetMetadataReader();
        string name = metadata.GetString(metadata.GetAssemblyDefinition().Name);
        if (!id.StartsWith(SdkPrefix, StringComparison.OrdinalIgnoreCase) &&
            !name.StartsWith("OfSdk_", StringComparison.OrdinalIgnoreCase)) return true;
        return startingSdkPack is { } request && id == request.Item.Module &&
            ReferenceEquals(request.Image, image) && name == Path.GetFileNameWithoutExtension(request.Item.Path);
    }

    private static void ReadSdkChoices(ManagedRelease verified, string realm, string channel, string key)
    {
        try
        {
            sdkChoices = new SdkChoices(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                realm, channel, key, verified.Modules.Where(Independent));
        }
        catch (Exception) { sdkChoices = null; }
    }

    private static void RestoreSdkPacks()
    {
        if (release == null || !ChoicesAvailable) return;
        foreach (var item in release.Modules)
        {
            if (!Independent(item) || !sdkChoices!.Approved(item)) continue;
            try { if (StartPack(item)) continue; }
            catch (Exception) { /* A failed pack must not take down the other modules. */ }
            Message("未能恢复 " + item.Module + "，可在扩展页重试。");
        }
    }

    private static bool Independent(ReleaseItem item)
    {
        if (item.Module is not string id || !id.StartsWith(SdkPrefix, StringComparison.Ordinal)) return false;
        var key = id[SdkPrefix.Length..];
        return key.Length is >= 2 and <= 16 && key[0] is >= 'a' and <= 'z' &&
            key.All(c => c is >= 'a' and <= 'z' or >= '0' and <= '9' or '_') &&
            Path.GetFileName(item.Path) == "OfSdk_" + key + ".dll" &&
            Path.GetFileName(Path.GetDirectoryName(item.Path)) == "ManagedModules";
    }

    internal const string SdkPack = "ofsf_sdk_pack";
    internal readonly record struct MenuEntry(string Label, string Module, string Command,
        string Secondary = "", string SecondaryLabel = "", ReleaseItem? Pack = null,
        WeakReference<object>? Owner = null, int Revision = 0);

    internal static List<MenuEntry> SdkMenu()
    {
        var rows = new List<MenuEntry>();
        AppendActions(rows, SdkPack, null);
        if (release == null) return rows;
        foreach (var item in release.Modules)
        {
            if (!Independent(item)) continue;
            string id = item.Module!;
            var instance = LogicLoader.Instance.GetModule(id);
            if (instance == null && sdkChoices?.Pending(id) == true)
                rows.Add(new("已变更，确认启用 · " + id[SdkPrefix.Length..], id, "", "off", "不启用", item));
            else if (instance == null)
                rows.Add(new("启用  ·  " + id, id, "", Pack: item));
            else
            {
                rows.Add(new("指令  ·  " + id, id, "open", "off", "停用", item, new(instance)));
                AppendActions(rows, id, item);
            }
        }
        return rows;
    }

    // Store only text and weak identity in the UI. A bad optional provider
    // must not take the other packs' controls (including its own Off) down.
    private static void AppendActions(List<MenuEntry> rows, string id, ReleaseItem? pack)
    {
        try
        {
            if (LogicLoader.Instance.GetModule(id) is not IServiceProvider provider ||
                provider.GetService(typeof(IReadOnlyDictionary<string, Action>)) is not
                    IReadOnlyDictionary<string, Action> actions) return;
            var titles = provider.GetService(typeof(IReadOnlyDictionary<string, string>)) as
                IReadOnlyDictionary<string, string>;
            int revision = pack == null ? 0 : mod.st.NetChater.Instance.ChannelRevision;
            foreach (var command in actions.Keys)
            {
                if (command == "open" || string.IsNullOrWhiteSpace(command)) continue;
                string label = command;
                if (titles != null && titles.TryGetValue(command, out var title) && !string.IsNullOrWhiteSpace(title))
                    label = title + "  ·  " + command;
                if (pack != null) label = id[SdkPrefix.Length..] + "  ·  " + label;
                rows.Add(new(label, id, command, Pack: pack, Revision: revision,
                    Owner: pack == null ? null : new WeakReference<object>(actions[command])));
            }
            if (pack == null && actions.ContainsKey("open"))
                rows.Add(new("查看扩展指令  ·  Alt+9", id, "open"));
        }
        catch (Exception) { /* Keep the unload control available. */ }
    }

    private static bool StartPack(ReleaseItem item)
    {
        var loader = LogicLoader.Instance;
        string id = item.Module!;
        if (loader.HasModule(id) || startingSdkPack != null) return false;
        byte[] image = item.VerifyAndRead();
        startingSdkPack = (item, image);
        try
        {
            if (!loader.LoadModuleFromBytes(id, image, item.Priority, item.Path)) return false;
        }
        finally { startingSdkPack = null; }
        // A dormant or incompatible entry must not appear enabled.
        try
        {
            if (loader.GetModule(id) is not IServiceProvider provider ||
                provider.GetService(typeof(IReadOnlyDictionary<string, Action>)) is not
                    IReadOnlyDictionary<string, Action> actions || !actions.ContainsKey("open"))
                throw new InvalidDataException("SDK entry did not activate.");
        }
        catch { loader.UnloadModule(id); throw; }
        return true;
    }

    private static void RememberPack(ReleaseItem item, bool enabled)
    {
        sdkChoices?.Remember(item, enabled);
        if (!ChoicesAvailable) Message("扩展选择保存失败，下次启动可能仍按旧记录加载。");
    }

    private static bool RunPack(MenuEntry row, bool secondary)
    {
        var item = row.Pack!;
        if (release == null || !release.Modules.Any(current => ReferenceEquals(current, item)) ||
            !Independent(item) || item.Module != row.Module) return false;
        var loader = LogicLoader.Instance;
        var id = row.Module;
        if (row.Owner == null)
        {
            if (row.Command != "" || loader.HasModule(id)) return false;
            if (secondary)
            {
                if (row.Secondary != "off" || sdkChoices?.Pending(id) != true) return false;
                RememberPack(item, false);
                return true;
            }
            if (!StartPack(item)) return false;
            RememberPack(item, true);
            Message("已启用 " + id + "。在 Alt+9 输入 " + id + " 查看指令。");
            return true;
        }
        if (!row.Owner.TryGetTarget(out var owner)) return false;
        if (row.Command != "open")
        {
            var net = mod.st.NetChater.Instance;
            return !secondary && net.ChannelReady && row.Revision == net.ChannelRevision &&
                ModuleAction(id, row.Command, owner);
        }
        if (!ReferenceEquals(owner, loader.GetModule(id))) return false;
        if (secondary)
        {
            if (row.Secondary != "off" || !loader.UnloadModule(id)) return false;
            RememberPack(item, false);
            Message("已停用 " + id + "。");
            return true;
        }
        return ModuleAction(id, row.Command);
    }

    internal static bool RunMenu(MenuEntry entry, bool secondary = false)
    {
        string command = secondary ? entry.Secondary : entry.Command;
        try
        {
            if (entry.Pack != null)
            {
                if (RunPack(entry, secondary)) return true;
            }
            else if (!entry.Module.StartsWith(SdkPrefix, StringComparison.OrdinalIgnoreCase) &&
                command.Length > 0 && ModuleAction(entry.Module, command)) return true;
            Message("此操作已失效，请检查当前频道或已加载模块。");
        }
        catch (Exception e) { Message("模块操作失败（" + e.GetType().Name + "）。"); }
        return false;
    }

    // SDK platform capability. The caller must be a local UI action on
    // Unity's main thread. An invitation alone never starts a feature.
    public static bool TryOpenFeature(string key)
    {
        if (!Requested || release == null) return false;
        if (key is "watch" or "emoji")
        {
            if (!follow || !RelayLink.Channel(room, out _) || !mod.st.NetChater.Instance.ChannelReady) return false;
            bool opened = false;
            OpenPanel(key, ref opened);
            return opened;
        }
        if (key is not ("chess" or "draw" or "home" or "perf" or "arcade")) return false;
        return SelectModule(key, false);
    }

    static partial void OpenPanel(string key, ref bool opened);
    static partial void CloseMenuOnLaunch();

    internal static bool ModuleCommand(string action, string[] parts)
    {
        if (!OptionalModules.ContainsKey(action)) return false;
        if (action == "map" && parts.Length == 3 && parts[2] is "load" or "rollback" or "status")
        {
            SelectModule(action, false, "map-" + parts[2]);
            return true;
        }
        bool stop = parts.Length == 3 && parts[2] == "off";
        if (!stop && parts.Length != 2)
        {
            Message("用法为 ofsf " + action + " 或 ofsf " + action + " off。");
            return true;
        }
        SelectModule(action, stop);
        return true;
    }

    public static byte[] ReadMemorialConfig()
    {
        if (release == null || !release.Memorial.TryGetValue("Resources/memorial/placement.json", out var item) ||
            item.Size is <= 0 or > 65536) throw new InvalidDataException("本代未提供有效纪念物配置。");
        return item.VerifyAndRead();
    }

    public static string MemorialBundle(string relative, string digest)
    {
        if (!relative.EndsWith(".bundle", StringComparison.OrdinalIgnoreCase) ||
            release == null || !release.Memorial.TryGetValue(relative, out var item) || item.Size <= 0 || item.Sha256 != digest)
            throw new InvalidDataException("纪念物资源与配置不匹配。");
        item.Verify();
        return item.Path;
    }

    private static bool SelectModule(string key, bool stop, string? operation = null)
    {
        string id = OptionalModules[key];
        var item = release?.Modules.SingleOrDefault(candidate => candidate.Module == id);
        if (item == null)
        {
            Message("当前受管发布代未包含 " + id + "。");
            return false;
        }
        bool loadedNow = false;
        var loader = LogicLoader.Instance;
        try
        {
            if (stop)
            {
                if (loader.HasModule(id) && !loader.UnloadModule(id))
                    throw new InvalidOperationException();
                Message("已停用 " + id + "。");
                return true;
            }
            if (key == "memorial" && release?.Memorial.ContainsKey("Resources/memorial/placement.json") != true)
            {
                Message("发布代中没有纪念物配置和模型。请在受管发布中提供 Resources/memorial/placement.json 及匹配的资源。");
                return false;
            }
            // Recheck the signed digest inside the same read that supplies
            // the collectible context. Never search local DLLs by name.
            if (!loader.HasModule(id))
            {
                loadedNow = loader.LoadModuleFromBytes(id, item.VerifyAndRead(), item.Priority, item.Path);
                if (!loadedNow) throw new InvalidOperationException();
            }
            if (id is not ("chat_guard" or "memorial_placement"))
            {
                if (key is "chess" or "draw" or "arcade")
                    foreach (string other in new[] { "chess", "draw", "arcade" })
                        if (other != key) ModuleAction(OptionalModules[other], "close");
                if (!ModuleAction(id, operation ?? (key == "map" ? "map-status" : "open")))
                    throw new InvalidOperationException();
                if (key == "map" && operation == null)
                    Message("本地地图需先放入 UserData/MapHotUpdate。使用 ofsf map load 加载，ofsf map rollback 还原。");
            }
            if (key is not ("guard" or "modules" or "map")) CloseMenuOnLaunch();
            Message("已启用 " + id + "。输入 ofsf " + key + " off 可卸载。");
        }
        catch (Exception error)
        {
            if (loadedNow) loader.UnloadModule(id);
            Message(id + " 操作失败（" + error.GetType().Name + "）。请确认游戏场景及发布代。");
            return false;
        }
        return true;
    }

    private static bool ModuleAction(string id, string action, object? expected = null)
    {
        var provider = LogicLoader.Instance.GetModule(id) as IServiceProvider;
        if (provider?.GetService(typeof(IReadOnlyDictionary<string, Action>)) is not
            IReadOnlyDictionary<string, Action> actions || !actions.TryGetValue(action, out var run) ||
            expected != null && !ReferenceEquals(run, expected)) return false;
        run();
        return true;
    }
}
