#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Chat.Client;
using Chat.Protocol;

namespace Ofsf.ManagedMod;

internal enum EmojiTab { Nearby, World, Private }
internal sealed record EmojiPost(EmojiTab Tab, string From, string Hash, string To = "", uint FromUid = 0, long PeerId = 0)
{
    internal bool Public => Tab is EmojiTab.Nearby or EmojiTab.World && To.Length == 0;

    internal bool InTab(EmojiTab tab, string self, string peer)
    {
        if (Tab != tab) return false;
        if (tab != EmojiTab.Private) return Public;
        if (self.Length == 0 || To.Length == 0) return false;
        bool sent = string.Equals(From, self, StringComparison.OrdinalIgnoreCase);
        if (!sent && !string.Equals(To, self, StringComparison.OrdinalIgnoreCase)) return false;
        return peer.Length == 0 || string.Equals(sent ? To : From, peer, StringComparison.OrdinalIgnoreCase);
    }

    // A legacy message can identify the local role by the authenticated
    // connection's own name. Never guess another player's identity by name.
    internal long BubbleRole(long selfId, string self)
    {
        if (!Public || selfId <= 0 || self.Length == 0) return 0;
        if (From == self) return FromUid == 0 || FromUid == selfId ? selfId : 0;
        return FromUid != selfId ? FromUid : 0;
    }
}

internal readonly record struct EmojiDestination(EmojiTab Tab, long Id, string Recipient)
{
    internal static EmojiDestination? Resolve(bool chat, int channel, long id, string name) =>
        (chat ? channel : 0) switch
        {
            0 => new(EmojiTab.Nearby, 0, ""),
            1 => new(EmojiTab.World, 0, ""),
            2 when id > 0 && !string.IsNullOrWhiteSpace(name) => new(EmojiTab.Private, id, name),
            _ => null
        };
}

// Scoped to one compatibility client. Both callbacks and polling run on Unity's
// main thread. Network continuations only produce a result for this instance.
internal sealed class RelayEmoji : IDisposable
{
    private const string Nearby = "[mod-emoji:v2:n:]";
    private const string World = "[mod-emoji:v2:w:]";
    private const string Legacy = "[mod-emoji:v1:]";
    private readonly string channel, nick;
    private readonly HashSet<string> images;
    private readonly CancellationTokenSource lifetime = new();
    private readonly Queue<EmojiPost> inbox = new();
    internal readonly ChatClient Client;
    internal bool TextOnly { get; private set; }

    internal static bool IsImage(string relative, ReleaseItem item) =>
        item.Kind == "media" && item.Size is > 0 and <= EmojiValidation.MaxBytes &&
        (relative.StartsWith("Resources/emoji/", StringComparison.OrdinalIgnoreCase) ||
         relative.StartsWith("Resources/emojis/", StringComparison.OrdinalIgnoreCase)) &&
        Path.GetFileNameWithoutExtension(relative).Length is > 0 and <= 64 &&
        Path.GetExtension(relative).ToLowerInvariant() is ".png" or ".jpg" or ".jpeg";

    internal RelayEmoji(ChatClient client, string channel, IEnumerable<string> hashes)
    {
        Client = client;
        this.channel = channel;
        nick = client.Nick ?? "";
        images = new(hashes, StringComparer.Ordinal);
        client.JsonNotification += Receive;
    }

    private static bool ValidNick(string name) => name.Length is > 0 and <= 32 &&
        !name.Any(c => char.IsWhiteSpace(c) || char.IsControl(c));

    internal async Task<string> Send(EmojiTab tab, string hash, string recipient)
    {
        if (!images.Contains(hash)) return "表情不在本次发布中";
        if (!Client.IsConnected || lifetime.IsCancellationRequested) return "正在重连";
        try
        {
            if (tab == EmojiTab.Private)
            {
                if (!ValidNick(recipient)) return "请填写对方角色名";
                if (string.Equals(recipient, nick, StringComparison.OrdinalIgnoreCase)) return "不能私聊自己";
                var request = JsonValue.Object(("to", recipient), ("hash", hash));
                await Client.RequestJsonAsync("EMOJIPRIVATE", request.ToJson(), lifetime.Token).ConfigureAwait(false);
            }
            else
            {
                if (tab is not (EmojiTab.Nearby or EmojiTab.World)) return "请选择发送范围";
                string marker = tab == EmojiTab.World ? World : Nearby;
                var token = lifetime.Token;
                if (!TextOnly)
                {
                    try
                    {
                        await Client.SendEmojiAsync(channel, hash, marker, token).ConfigureAwait(false);
                        return ""; // The modern protocol echoes to the sender.
                    }
                    catch (ChatException e) when (e.Code == "unknown_command") { TextOnly = true; }
                }
                token.ThrowIfCancellationRequested();
                await Client.SendAsync(channel, marker + hash, token).ConfigureAwait(false);
            }
            return "";
        }
        catch (ChatException ex) when (ex.Code == "target_offline") { return "对方未连接或当前不可投递"; }
        catch (OperationCanceledException) { return "连接已切换或发送超时"; }
        catch (Exception) { return "发送失败，请稍后重试"; }
    }

    private void Receive(string command, string json)
    {
        if (command is not ("EMOJIMSG" or "EMOJIPRIVATEMSG" or "MSG") ||
            json.Length > 2048 || lifetime.IsCancellationRequested) return;
        var fields = JsonValue.Parse(json);
        var from = fields.GetString("from") ?? "";
        var hash = fields.GetString("hash") ?? "";
        var room = fields.GetString("channel");
        if (!ValidNick(from) || room != null && room != channel) return;
        EmojiPost post;
        if (command == "EMOJIPRIVATEMSG")
        {
            if (!ValidNick(nick) || !string.Equals(fields.GetString("to"), nick, StringComparison.OrdinalIgnoreCase))
                return;
            post = new(EmojiTab.Private, from, hash, nick);
        }
        else
        {
            if (room != channel) return;
            string marker = fields.GetString("name") ?? "";
            if (command == "MSG")
            {
                var text = fields.GetString("text") ?? "";
                if (text.Length <= 64) return;
                hash = text[^64..];
                marker = text[..^64];
                if (marker is not (Nearby or World or Legacy)) return;
            }
            if (marker.StartsWith("[mod-emoji:", StringComparison.OrdinalIgnoreCase) &&
                marker is not (Nearby or World or Legacy)) return;
            long uid = command == "EMOJIMSG" ? fields.GetInt64("fromUid") ?? 0 : 0;
            post = new(marker == World ? EmojiTab.World : EmojiTab.Nearby, from, hash,
                FromUid: uid is > 0 and <= uint.MaxValue ? (uint)uid : 0);
        }
        // A peer cannot select a URL, a file or even an unsigned local hash.
        if (!images.Contains(hash)) return;
        if (inbox.Count == 64) inbox.Dequeue();
        inbox.Enqueue(post);
    }

    internal EmojiPost? Next() => inbox.TryDequeue(out var message) ? message : null;

    public void Dispose()
    {
        Client.JsonNotification -= Receive;
        lifetime.Cancel();
        lifetime.Dispose();
        inbox.Clear();
    }
}
