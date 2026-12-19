using System;
using System.Globalization;
using System.Reflection;
using HarmonyLib;
using MelonLoader;
using OverField.Plaza;

namespace OverField;

// The launcher passes only an optional range, never an object name or asset path.
internal static class StockPlaza
{
    private static PropertyInfo data, scene, channel;
    private static PlazaScenery view;
    internal static void Install(HarmonyLib.Harmony patcher)
    {
        var range = Environment.GetEnvironmentVariable("OF_SF_DAILY_PLAZA")?.Split(',');
        if (range?.Length != 2 ||
            !uint.TryParse(range[0], NumberStyles.None, CultureInfo.InvariantCulture, out uint first) ||
            !uint.TryParse(range[1], NumberStyles.None, CultureInfo.InvariantCulture, out uint last) ||
            first == 0 || first > last) return;
        try
        {
            var players = AccessTools.TypeByName("Il2CppInutan.PlayerSystem");
            var notice = AccessTools.TypeByName("Il2CppPb.SceneDataNotice");
            if (players == null || notice == null) return;
            var method = AccessTools.Method(players, "OnSceneDataUpdate", new[] { notice, typeof(bool) });
            data = AccessTools.Property(notice, "Data");
            if (method == null || data == null) return;
            scene = AccessTools.Property(data.PropertyType, "SceneId");
            channel = AccessTools.Property(data.PropertyType, "ChannelId");
            if (scene == null || channel == null) return;
            patcher.Patch(method, postfix: new HarmonyMethod(typeof(StockPlaza), nameof(Observe)));
            view = new PlazaScenery(s => MelonLogger.Msg(s));
            view.Configure(first, last);
        }
        catch (Exception error) { MelonLogger.Warning("Plaza adapter skipped: " + error.GetType().Name); }
    }

    private static void Observe(object __0)
    {
        if (view == null) return;
        try
        {
            var current = data.GetValue(__0);
            if (current != null && scene.GetValue(current) is uint map && channel.GetValue(current) is uint room)
                view.Snapshot(map, room);
        }
        catch (Exception error) { MelonLogger.Warning("Plaza observation skipped: " + error.GetType().Name); }
    }

    internal static void Loaded(string name) => view?.Loaded(name);
    internal static void Tick() => view?.Tick();
    internal static void Reset() { view?.Reset(); view = null; }
}
