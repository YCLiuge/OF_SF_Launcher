#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using ModLoader;

namespace Ofsf.ManagedMod;

public static partial class ManagedHost
{
    static partial void TickModulePanel();
    static partial void CloseModulePanel();

    // Only the reviewed, optional author modules are deferred. Loading them
    // on demand keeps Harmony patches, render settings and scene UI opt-in.
    private static readonly (string Key, string Name, string Id)[] Features =
    {
        /* author_modules.REGISTRY */
    };
    private static readonly Dictionary<string, string> OptionalModules =
        Features.ToDictionary(item => item.Key, item => item.Id, StringComparer.Ordinal);

    internal static bool Optional(string? id) => id != null && OptionalModules.ContainsValue(id);

    internal const string SdkPack = "ofsf_sdk_pack";
    internal readonly record struct MenuEntry(string Label, string Module, string Command,
        string Secondary = "", string SecondaryLabel = "");

    // Use the author's service contract, including for API 0.1.0 packs which
    // expose only command names. Retaining a delegate would pin an unloaded
    // module and could send an action to the previous character's session.
    internal static List<MenuEntry> SdkMenu()
    {
        var rows = new List<MenuEntry>();
        if (LogicLoader.Instance.GetModule(SdkPack) is not IServiceProvider provider ||
            provider.GetService(typeof(IReadOnlyDictionary<string, Action>)) is not
                IReadOnlyDictionary<string, Action> actions) return rows;
        var titles = provider.GetService(typeof(IReadOnlyDictionary<string, string>)) as
            IReadOnlyDictionary<string, string>;
        foreach (var command in actions.Keys)
        {
            if (command == "open" || string.IsNullOrWhiteSpace(command)) continue;
            string label = command;
            if (titles != null && titles.TryGetValue(command, out var title) && !string.IsNullOrWhiteSpace(title))
                label = title + "  ·  " + command;
            rows.Add(new(label, SdkPack, command));
        }
        if (actions.ContainsKey("open")) rows.Add(new("查看扩展指令  ·  Alt+9", SdkPack, "open"));
        return rows;
    }

    internal static bool RunMenu(MenuEntry entry, bool secondary = false)
    {
        string command = secondary ? entry.Secondary : entry.Command;
        try
        {
            if (command.Length > 0 && ModuleAction(entry.Module, command)) return true;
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

    private static bool ModuleAction(string id, string action)
    {
        var provider = LogicLoader.Instance.GetModule(id) as IServiceProvider;
        if (provider?.GetService(typeof(IReadOnlyDictionary<string, Action>)) is not
            IReadOnlyDictionary<string, Action> actions || !actions.TryGetValue(action, out var run)) return false;
        run();
        return true;
    }
}
