#nullable enable
using System.Reflection;
using HarmonyLib;
using Il2Cpp;
using Il2CppInutan;
using Il2CppProtocol;
using UnityEngine;
using UnityEngine.UI;

// Exercise the actual PC routing and the staged author's pool hooks. The scene
// intentionally provides no Camera, Collider, screen overlay or network API.
namespace Ofsf.ManagedMod
{
    internal sealed partial class RelayEmojiPanel
    {
        private sealed class Session
        {
            internal Session Client => this;
            internal string Nick => "Self";
        }
        private readonly Session session = new();
        private readonly RelayEmojiImages images;
        private bool Current = true;
        private RelayEmojiPanel(RelayEmojiImages cache) => images = cache;

        internal static void CheckBubbles(RelayEmojiImages cache, string drink, string cash)
        {
            int count = 0;
            void Check(bool ok)
            {
                if (!ok) throw new InvalidDataException("native bubble case " + count);
                ++count;
            }
            var panel = new RelayEmojiPanel(cache);
            var bubble = UITitleManager.Slot;
            var image = bubble.field_Public_UGUI_Variables_0.Image;
            var peer = new EmojiPost(EmojiTab.Nearby, "Peer", drink, FromUid: 205);
            var own = new EmojiPost(EmojiTab.World, "Self", cash);
            panel.PresentBubble(new EmojiPost(EmojiTab.Private, "Peer", drink, "Self", 205));
            panel.PresentBubble(peer with { FromUid = 0 });
            panel.PresentBubble(peer with { FromUid = 101 });
            panel.PresentBubble(peer with { From = "Other" });
            panel.PresentBubble(peer with { FromUid = 666 });
            panel.PresentBubble(own with { FromUid = 205 });
            panel.Current = false;
            panel.PresentBubble(peer);
            Check(UITitleManager.Calls == 0 && Harmony.Hooks.Count == 0);
            panel.Current = true;
            panel.PresentBubble(peer);
            Check(Harmony.Hooks.Count == 6);
            Check(UITitleManager.Calls == 1 && UITitleManager.Target == 205 && image.sprite?.texture.Hash == drink);
            Harmony.Hooks["OnTargetLost"].Before.Invoke(bubble);
            Check(image.sprite == null);
            panel.PresentBubble(own);
            Check(UITitleManager.Calls == 2 && UITitleManager.Target == 101 && image.sprite?.texture.Hash == cash);
            // Reusing the same native slot restores the previous sprite first.
            panel.PresentBubble(peer);
            Check(UITitleManager.Calls == 3 && image.sprite?.texture.Hash == drink);
            Harmony.Hooks["SetMessage"].Before.Invoke(bubble);
            Check(image.sprite == null);
            // An unrelated native operation must not pick up the pending sprite.
            UITitleManager.WrongTarget = true;
            panel.PresentBubble(own);
            Check(UITitleManager.Calls == 4 && image.sprite == null);
            UITitleManager.WrongTarget = false;
            panel.PresentBubble(own);
            image.sprite = cache.SpriteFor(drink);
            Harmony.Hooks["OnClose"].Before.Invoke(bubble);
            Check(image.sprite?.texture.Hash == drink);
            image.sprite = null;
            panel.PresentBubble(peer);
            panel.ResetBubbles();
            Check(image.sprite == null && bubble.Closes == 1 && Harmony.Hooks.Count == 0);
            panel.PresentBubble(own);
            Check(image.sprite?.texture.Hash == cash);
            panel.ResetBubbles();
            Check(bubble.Closes == 2 && Harmony.Hooks.Count == 0 && MelonLoader.MelonLogger.Warnings == 0);
            Console.WriteLine($"PASS {count} native bubble routing, scope, target, pool restore and reset checks");
        }
    }
}

namespace UnityEngine
{
    internal sealed record Transform(IntPtr Pointer);
}
namespace UnityEngine.UI
{
    internal sealed class Image { internal Sprite? sprite; }
}
namespace Il2CppProtocol
{
    internal enum eBoneType { Top }
}
namespace Il2CppInutan
{
    internal sealed record Player(string NickName)
    {
        internal Player PlayerModel => this;
    }
    internal sealed record Actor(Transform Unit);
    internal sealed class PlayerSystem
    {
        internal static readonly PlayerSystem Instance = new();
        internal long MainPlayerID => 101;
        internal Player? GetPlayerEntity(long uid, bool ignore) => uid switch
        {
            101 => new("Self"), 205 => new("Peer"), _ => null
        };
        internal Actor? GetPlayerMainCharacterEntity(long uid, bool ignore) =>
            uid == 205 ? new(new((IntPtr)205)) : null;
    }
    internal static class IPlayerSystem
    {
        internal static Transform GetPlayerUnit() => new((IntPtr)101);
    }
    internal static class UnitManager
    {
        internal static class Model
        {
            internal static Transform GetBone(Transform unit, eBoneType bone) => unit;
        }
    }
}
namespace Il2Cpp
{
    internal enum eEmotionType { Default, Other }
    internal sealed record Config(int ID, eEmotionType EmotionType);
    internal static class ChatConfigureManager
    {
        internal static readonly Config[] ChatEmotion = { new(1, eEmotionType.Other), new(5, eEmotionType.Default) };
    }
    internal sealed class Variables
    {
        internal readonly Image Image = new();
        internal Image? GetImage(string name) => name == "表情图片" ? Image : null;
    }
    internal sealed class UI_Title_ViewSub_Bubble
    {
        internal readonly Variables field_Public_UGUI_Variables_0 = new();
        internal IntPtr Pointer => (IntPtr)1;
        internal int Closes;
        internal void Close() => ++Closes;
        internal void SetExpresstion() { }
        internal void SetMessage() { }
        internal void SetItem() { }
        internal void OnClose() { }
        internal void OnTargetLost() { }
        internal void OnDestroy() { }
    }
    internal static class UITitleManager
    {
        internal static readonly UI_Title_ViewSub_Bubble Slot = new();
        internal static int Calls, Target;
        internal static bool WrongTarget;
        internal static void Set_BubbleExpression(Transform target, int template, bool flag)
        {
            if (template != 5 || flag) throw new InvalidDataException("template");
            Target = target.Pointer.ToInt32();
            ++Calls;
            var hooks = Harmony.Hooks["SetExpresstion"];
            hooks.Before.Invoke(Slot);
            hooks.After!.Invoke(Slot, WrongTarget ? new Transform((IntPtr)999) : target);
        }
    }
}
namespace HarmonyLib
{
    internal static class AccessTools
    {
        internal static string? Method(Type owner, string method) => owner.GetMethod(method,
            BindingFlags.NonPublic | BindingFlags.Instance)?.Name;
    }
    internal sealed class HarmonyMethod
    {
        private readonly MethodInfo method;
        internal HarmonyMethod(Type owner, string name) =>
            method = owner.GetMethod(name, BindingFlags.NonPublic | BindingFlags.Static)!;
        internal void Invoke(params object[] args) => method.Invoke(null, args);
    }
    internal sealed class Harmony
    {
        internal static readonly Dictionary<string, (HarmonyMethod Before, HarmonyMethod? After)> Hooks = new();
        internal Harmony(string name) { }
        internal void Patch(string name, HarmonyMethod before, HarmonyMethod? after) => Hooks.Add(name, (before, after));
        internal void UnpatchSelf() => Hooks.Clear();
    }
}
namespace MelonLoader
{
    internal static class MelonLogger
    {
        internal static int Warnings;
        internal static void Warning(string text) => ++Warnings;
    }
}
