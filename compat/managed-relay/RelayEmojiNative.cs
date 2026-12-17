#nullable enable
using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInutan;
using UnityEngine;
using mod.st;

namespace Ofsf.ManagedMod;

public static partial class ManagedHost
{
    private static HarmonyLib.Harmony? emojiHooks;

    private static void InstallEmojiHooks()
    {
        if (emojiHooks != null) return;
        emojiHooks = new HarmonyLib.Harmony("ofsf.managed.native-emoji");
        void After(Type view, string render, string handler)
        {
            try
            {
                var method = AccessTools.Method(view, render, new[] { typeof(Transform), typeof(int) });
                if (method == null) throw new MissingMethodException();
                emojiHooks.Patch(method, postfix: new HarmonyMethod(typeof(ManagedHost), handler));
            }
            catch (Exception error)
            {
                Message("原生表情列表暂不可用（" + error.GetType().Name + "），左 Alt+8 可继续使用。");
            }
        }

        After(typeof(UI_Chat_ViewCtrl), "OnEmotionCellRender", nameof(ChatCell));
        After(typeof(UI_Emotion_ViewCtrl), "OnEmotionItemRenderer", nameof(QuickCell));
    }

    static partial void RemoveEmojiHooks()
    {
        try { emojiHooks?.UnpatchSelf(); }
        catch (Exception) { /* The game may already be shutting down. */ }
        emojiHooks = null;
    }

    private static void ChatCell(Transform __0) => emoji?.Attach(__0, true);
    private static void QuickCell(Transform __0) => emoji?.Attach(__0, false);
}

internal sealed partial class RelayEmojiPanel
{
    private NativeEmojiBar? native;
    private readonly List<EmojiModule.EmojiStore.Item> stickerItems = new();
    private EmojiModule.NativeChatIntegration? stock;
    private bool stockUnavailable;
    private bool nativeUnavailable;
    private EmojiDestination? shown;
    private long feedbackUntil;

    internal void Attach(Transform cell, bool chat)
    {
        if (nativeUnavailable || (chat && stock != null) || images.Count == 0 || canvas == null || font == null) return;
        try
        {
            native ??= new NativeEmojiBar(font, true, () => images.Count,
                index => ImageAt(index)!, SendNative, Caption) { Latest = Latest };
            native.Attach(cell, chat);
        }
        catch (Exception) { DetachNative(); }
    }

    private void TickNative()
    {
        try { native?.Tick(); }
        catch (Exception) { DetachNative(); }
    }

    private void DetachNative()
    {
        nativeUnavailable = true;
        try { native?.Dispose(); } catch (Exception) { }
        native = null;
        shown = null;
    }

    private static EmojiDestination? Destination(bool chat)
    {
        if (!chat) return EmojiDestination.Resolve(false, 0, 0, "");
        var current = UIChatSystem.Instance;
        if (current == null) return null;
        var channel = (int)current._LastChatChannel;
        return channel == 2
            ? EmojiDestination.Resolve(true, channel, current._PrivatePlayerID, current._PrivatePlayerNickName)
            : EmojiDestination.Resolve(true, channel, 0, "");
    }

    private string Caption(bool chat)
    {
        var target = Destination(chat);
        if (shown != target) feedbackUntil = 0;
        shown = target;
        if (target is not { } route) return "请选择附近、世界或私聊对象";
        if (!Current) return "等待频道连接…";
        if (sending != null || Environment.TickCount64 < feedbackUntil) return feedback;
        return route.Tab == EmojiTab.Private ? "私聊 · " + route.Recipient : "发送到" + labels[(int)route.Tab];
    }

    private (Texture2D Picture, string Label) Latest(bool chat)
    {
        if (!Current || Destination(chat) is not { } route) return (null!, "");
        string self = session!.Client.Nick ?? "";
        for (int index = history.Count - 1; index >= 0; --index)
        {
            var post = history[index];
            if (post.InTab(route.Tab, self, route.Recipient))
                return (images.TextureFor(post.Hash)!, post.From == self ? "我" : post.From);
        }
        return (null!, "暂无表情");
    }

    private void SendNative(int index, bool chat)
    {
        try
        {
            // Never deliver to a new contact between mouse-down and click.
            if (shown is not { } destination || destination != Destination(chat)) return;
            Send(index, destination.Tab, destination.Recipient, destination.Id);
        }
        catch (Exception) { DetachNative(); }
    }

    private void StartStock()
    {
        if (stockUnavailable || stock != null) return;
        try
        {
            // Hand the chat scroll list to the author's own renderer.
            // The shared strip still handles the separate quick-emote bar.
            native?.Dispose();
            native = null;
            shown = null;
            stock = new(() => stickerItems, SendStock, images.SpriteFor);
            stock.Start();
        }
        catch (Exception) { DisableStock(); }
    }

    private void SendStock(string hash)
    {
        if (!Current || Destination(true) is not { } destination) return;
        int index = stickerItems.FindIndex(item => item.Hash == hash);
        if (index < 0 || destination != Destination(true)) return;
        Send(index, destination.Tab, destination.Recipient, destination.Id);
    }

    private void AppendStock(EmojiPost post)
    {
        if (stock == null || !Current || (post.Tab == EmojiTab.Private &&
            post.From == session!.Client.Nick && post.PeerId <= 0)) return;
        var item = stickerItems.Find(entry => entry.Hash == post.Hash);
        if (item == null) return;
        try
        {
            var scope = post.Tab switch
            {
                EmojiTab.World => EmojiModule.EmojiScope.World,
                EmojiTab.Private => EmojiModule.EmojiScope.Private,
                _ => EmojiModule.EmojiScope.Nearby
            };
            stock.Append(new(NetChater.Instance.DesiredChannel, post.From, post.Hash, item.Name,
                scope, post.PeerId, post.FromUid));
        }
        catch (Exception) { DisableStock(); }
    }

    private void ResetStock()
    {
        try { stock?.Reset(); }
        catch (Exception) { DisableStock(); }
    }

    private void DisableStock()
    {
        stockUnavailable = true;
        try { stock?.Dispose(); }
        catch (Exception) { /* Unity may have retired the current chat cells. */ }
        stock = null;
    }

    private bool Current => session != null && session.Client.IsConnected &&
        NetChater.Instance.ChannelReady && ReferenceEquals(session.Client, NetChater.Instance.Client);
}
