using System;
using System.Collections.Generic;
using System.Reflection;
using HarmonyLib;
using MelonLoader;

namespace OverField
{
    internal static class StockGuides
    {
        private static readonly (string Type, string Method, int Arity, int Count)[] Overlays =
        {
            ("Il2CppInutan.BeginnerGuideSystem", "OnUpdateItem", 1, 1),
            ("Il2CppInutan.BeginnerGuideSystem", "UpdateQuestState", 1, 1),
            ("Il2CppInutan.UIBeginnerGuideManager", "Open", 0, 1),
            ("Il2CppInutan.UIBeginnerGuideSystem", "Open", 0, 1),
            ("Il2Cpp.UIGuideSystem", "CreateGuideModule", 5, 1),
            ("Il2CppInutan.UIGuideCreater", "CreateGuide", 0, 1),
            ("Il2CppInutan.UIGuideCreater", "CreateGuide", 3, 1),
            ("Il2Cpp.ChallengeController", "OpenChallengeTutorial", 0, 1),
            ("Il2Cpp.RiddleController", "OpenRiddleTutorial", 0, 1),
            ("Il2CppInutan.ChallengeSystem", "TryOpenChallengeTutorialWhenFirstPlay", 1, 1),
            ("Il2CppInutan.ChallengeSystem", "OpenChallengeTutorial", 1, 1),
            ("Il2CppInutan.RiddleSystem", "TryOpenRiddleTutorialWhenFirstPlay", 1, 1),
            ("Il2CppInutan.RiddleSystem", "OpenRiddleTutorial", 1, 2),
            ("Il2CppInutan.QuestGameplayController", "ShowTutorial", 2, 1),
            ("Il2CppInutan.UICharacterSystem", "CheckArmorGuide", 0, 1),
            ("Il2Cpp.Buff_40", "CheckGuide", 0, 1),
            ("Il2Cpp.Buff_41", "CheckGuide", 0, 1),
            ("Il2CppInutan.QuestEventManager", "DoQuestGuideVoice", 1, 1),
        };

        internal static void Install()
        {
            var harmony = new HarmonyLib.Harmony("OFLauncher.StockGuides");
            try
            {
                var overlays = new List<MethodInfo>();
                foreach (var target in Overlays)
                {
                    var type = AccessTools.TypeByName(target.Type) ?? throw new TypeLoadException(target.Type);
                    int start = overlays.Count;
                    foreach (var method in AccessTools.GetDeclaredMethods(type))
                    {
                        if (method.Name == target.Method && method.ReturnType == typeof(void) &&
                            method.GetParameters().Length == target.Arity)
                            overlays.Add(method);
                    }
                    if (overlays.Count - start != target.Count)
                        throw new MissingMethodException(target.Type, target.Method);
                }

                var questType = AccessTools.TypeByName("Il2CppInutan.QuestSystem");
                var questData = AccessTools.TypeByName("Il2CppInutan.QuestData");
                var callback = AccessTools.TypeByName("Il2Cpp.Callback");
                var quest = questType == null || questData == null || callback == null ? null :
                    AccessTools.DeclaredMethod(questType, "QuestFinishGuide", new[] { questData, callback });
                if (quest == null || !quest.IsStatic || quest.ReturnType != callback)
                    throw new MissingMethodException("Il2CppInutan.QuestSystem", "QuestFinishGuide");

                var skip = new HarmonyMethod(typeof(StockGuides), nameof(SkipOverlay));
                foreach (var method in overlays) harmony.Patch(method, prefix: skip);
                harmony.Patch(quest, prefix: new HarmonyMethod(typeof(StockGuides), nameof(KeepQuestContinuation)));
                MelonLogger.Msg("New player guidance is disabled for this launch.");
            }
            catch (Exception error)
            {
                harmony.UnpatchSelf();
                MelonLogger.Warning("Could not disable new player guidance: " + error.Message);
            }
        }

        private static bool SkipOverlay() => false;

        // The quest caller invokes this callback when gameplay can continue.
        private static bool KeepQuestContinuation(object __1, ref object __result)
        {
            __result = __1;
            return false;
        }
    }
}
