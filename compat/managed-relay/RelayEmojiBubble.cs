#nullable enable
using System;
using Il2Cpp;
using Il2CppInutan;
using Il2CppProtocol;

namespace Ofsf.ManagedMod;

internal sealed partial class RelayEmojiPanel
{
    private EmojiModule.NativeStickerBubble? bubbles;
    private bool bubbleUnavailable;

    private void PresentBubble(EmojiPost post)
    {
        // The chat row has already been delivered. Only the native title UI
        // decides visibility, scale, occlusion, follow behaviour and lifetime.
        if (!post.Public || bubbleUnavailable || !Current) return;
        try
        {
            var players = PlayerSystem.Instance;
            if (players == null) return;
            long self = players.MainPlayerID;
            long uid = post.BubbleRole(self, session!.Client.Nick ?? "");
            if (uid <= 0) return;
            var name = players.GetPlayerEntity(uid, false)?.PlayerModel?.NickName;
            if (!string.IsNullOrEmpty(name) && name != post.From) return;
            var unit = uid == self ? IPlayerSystem.GetPlayerUnit() :
                players.GetPlayerMainCharacterEntity(uid, false)?.Unit;
            if (unit == null) return;
            var target = UnitManager.Model.GetBone(unit, eBoneType.Top);
            if (target == null) return;
            var sprite = images.SpriteFor(post.Hash);
            if (sprite == null) return;
            if (bubbles == null)
            {
                try { bubbles = new EmojiModule.NativeStickerBubble(); }
                catch (Exception) { bubbleUnavailable = true; return; }
            }
            bubbles.Show(target, sprite);
        }
        catch (Exception) { /* The native unit may already be leaving the scene. */ }
    }

    private void ResetBubbles()
    {
        try { bubbles?.Dispose(); }
        catch (Exception) { /* The native title pool may already be gone. */ }
        bubbles = null;
        bubbleUnavailable = false;
    }
}
