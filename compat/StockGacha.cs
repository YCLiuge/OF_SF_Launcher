using System;
using System.Collections.Generic;
using System.Reflection;
using HarmonyLib;
using MelonLoader;

namespace OverField
{
    internal static class StockGacha
    {
        private const string PermanentStart = "2020-01-01 00:00:00";
        private const string PermanentEnd = "2099-12-31 23:59:59";
        private const string Atlas = "Assets/Development/Arts/UI/Atlas/CN/ResBundle/";
        private const string MissingCover = "Texture/Background/kachi/design_kachi_zixuan_03";
        private const string OutfitCover = "Texture/Background/kachi/btn_chouka_zixuan_03";
        private static Type listType;
        private static PropertyInfo count, config, state, id, draws, method, kind, opening, closing, configId, order;
        private static MethodInfo item, add, clone, sameConfig;
        private static object open;
        private static bool reported;
        private static PropertyInfo iconPaths, iconPath;
        private static MethodInfo cloneIcon, hasAsset;

        private sealed class Edition
        {
            internal object Signature;
            internal readonly List<int> Positions = new List<int>();
            internal bool HasPermanentWindow;
        }

        internal static void Install()
        {
            var harmony = new HarmonyLib.Harmony("OFLauncher.StockGacha");
            try
            {
                var system = AccessTools.TypeByName("Il2CppInutan.GachaSystem");
                var getPools = system == null ? null : AccessTools.Method(system, "GetGachaDatas", Type.EmptyTypes);
                if (getPools == null || !getPools.ReturnType.IsConstructedGenericType)
                    return;

                listType = getPools.ReturnType;
                var data = listType.GetGenericArguments()[0];
                count = AccessTools.Property(listType, "Count");
                item = AccessTools.Method(listType, "get_Item", new[] { typeof(int) });
                add = AccessTools.Method(listType, "Add", new[] { data });
                config = AccessTools.Property(data, "Config");
                state = AccessTools.Property(data, "GachaState");
                id = AccessTools.Property(data, "GachaID");
                draws = AccessTools.Property(data, "GachaTimes");
                open = Enum.Parse(state.PropertyType, "Open");
                var definition = config.PropertyType;
                method = AccessTools.Property(definition, "Method1ID");
                kind = AccessTools.Property(definition, "NewUIGachaType");
                opening = AccessTools.Property(definition, "OpeningTime");
                closing = AccessTools.Property(definition, "ClosingTime");
                configId = AccessTools.Property(definition, "ID");
                order = AccessTools.Property(definition, "Index");
                clone = AccessTools.Method(definition, "Clone", Type.EmptyTypes);
                sameConfig = AccessTools.Method(definition, "Equals", new[] { definition });

                var patch = new HarmonyMethod(typeof(StockGacha), nameof(KeepDistinct));
                harmony.Patch(getPools, postfix: patch);
            }
            catch (Exception error)
            {
                Report(error);
            }
            InstallCoverFallback(harmony);
        }

        private static void InstallCoverFallback(HarmonyLib.Harmony harmony)
        {
            try
            {
                var icons = AccessTools.TypeByName("Il2CppProtocol.UIConfigureManager");
                var assets = AccessTools.TypeByName("Il2CppYooAsset.YooAssets");
                if (icons == null || assets == null) return;
                var findIcon = AccessTools.Method(icons, "FindUIGachaIcon", new[] { typeof(int), typeof(bool) });
                hasAsset = AccessTools.Method(assets, "CheckLocationValid", new[] { typeof(string) });
                if (findIcon == null || hasAsset == null) return;
                iconPaths = AccessTools.Property(findIcon.ReturnType, "AssetFullName");
                iconPath = AccessTools.Property(iconPaths.PropertyType, "Item");
                cloneIcon = AccessTools.Method(findIcon.ReturnType, "Clone", Type.EmptyTypes);
                harmony.Patch(findIcon, postfix: new HarmonyMethod(typeof(StockGacha), nameof(ApplyCoverFallback)));
            }
            catch (Exception error)
            {
                Report(error);
            }
        }

        private static void ApplyCoverFallback(int __0, ref object __result)
        {
            if (__result == null || __0 < 5000 || __0 > 5023) return;
            try
            {
                // The stock tables reference an unpublished cover for these outfit pools.
                var slot = new object[] { 2 };
                if (!string.Equals(iconPath.GetValue(iconPaths.GetValue(__result), slot), MissingCover) ||
                    (bool)hasAsset.Invoke(null, new object[] { Atlas + MissingCover + ".png" }) ||
                    !(bool)hasAsset.Invoke(null, new object[] { Atlas + OutfitCover + ".png" })) return;
                var copy = cloneIcon.Invoke(__result, null);
                iconPath.SetValue(iconPaths.GetValue(copy), OutfitCover, slot);
                __result = copy;
            }
            catch (Exception error)
            {
                Report(error);
            }
        }

        private static void KeepDistinct(ref object __result)
        {
            if (__result == null) return;
            try
            {
                var entries = new object[(int)count.GetValue(__result)];
                if (entries.Length < 2) return;
                var byMethod = new Dictionary<int, List<(int Position, object Config, bool Permanent)>>();
                for (int i = 0; i < entries.Length; ++i)
                {
                    var entry = entries[i] = item.Invoke(__result, new object[] { i });
                    if (entry == null || !open.Equals(state.GetValue(entry))) continue;
                    var definition = config.GetValue(entry);
                    if (definition == null) continue;
                    // Types 3 and 4 are featured character and outfit/poster pools.
                    int poolType = (int)kind.GetValue(definition);
                    if (poolType != 3 && poolType != 4) continue;
                    var start = (string)opening.GetValue(definition);
                    var end = (string)closing.GetValue(definition);
                    bool permanent = start == PermanentStart && end == PermanentEnd;
                    if (!permanent && (!string.IsNullOrEmpty(start) || !string.IsNullOrEmpty(end))) continue;
                    int drawMethod = (int)method.GetValue(definition);
                    if (drawMethod == 0) continue;
                    if (!byMethod.TryGetValue(drawMethod, out var candidates))
                        byMethod.Add(drawMethod, candidates = new List<(int, object, bool)>());
                    candidates.Add((i, definition, permanent));
                }

                var hidden = new bool[entries.Length];
                bool changed = false;
                foreach (var candidates in byMethod.Values)
                {
                    if (candidates.Count < 2) continue;
                    var editions = new List<Edition>();
                    foreach (var candidate in candidates)
                    {
                        var signature = clone.Invoke(candidate.Config, null);
                        configId.SetValue(signature, 0);
                        order.SetValue(signature, 0);
                        opening.SetValue(signature, "");
                        closing.SetValue(signature, "");
                        var edition = editions.Find(value => (bool)sameConfig.Invoke(value.Signature, new[] { signature }));
                        if (edition == null)
                        {
                            edition = new Edition { Signature = signature };
                            editions.Add(edition);
                        }
                        edition.Positions.Add(candidate.Position);
                        edition.HasPermanentWindow |= candidate.Permanent;
                    }

                    foreach (var edition in editions)
                    {
                        if (edition.Positions.Count < 2 || !edition.HasPermanentWindow) continue;
                        int first = edition.Positions[0];
                        object winner = entries[first];
                        int mostDraws = (int)draws.GetValue(winner);
                        int winningId = (int)id.GetValue(winner);
                        for (int i = 1; i < edition.Positions.Count; ++i)
                        {
                            int position = edition.Positions[i];
                            var entry = entries[position];
                            int drawCount = (int)draws.GetValue(entry);
                            int poolId = (int)id.GetValue(entry);
                            if (drawCount > mostDraws || (drawCount == mostDraws && poolId < winningId))
                            {
                                winner = entry;
                                mostDraws = drawCount;
                                winningId = poolId;
                            }
                            hidden[position] = true;
                        }
                        entries[first] = winner;
                        changed = true;
                    }
                }
                if (!changed) return;

                // Publish a filtered view without changing the game's model or any pool IDs.
                var visible = Activator.CreateInstance(listType);
                for (int i = 0; i < entries.Length; ++i)
                    if (!hidden[i]) add.Invoke(visible, new[] { entries[i] });
                __result = visible;
            }
            catch (Exception error)
            {
                Report(error);
            }
        }

        private static void Report(Exception error)
        {
            if (reported) return;
            reported = true;
            MelonLogger.Warning("Could not update gacha presentation: " + (error.InnerException ?? error).Message);
        }
    }
}
