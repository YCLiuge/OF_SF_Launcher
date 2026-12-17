#nullable enable
using System;
using System.Globalization;
using System.Threading;
using System.Threading.Tasks;
using System.Collections.Generic;
using BilibiliScreenModule;
using Chat.Client;
using Chat.Protocol;

namespace Ofsf.ManagedMod;

// One explicit watch subscription per joined proxy. The proxy and its WSS
// connection are shared with emoji and are never closed by the screen.
internal sealed class RelayWatch : IDisposable
{
    internal const double DefaultWidth = 4, MinWidth = .1, MaxWidth = 100;
    private readonly CancellationTokenSource lifetime = new();
    private readonly object gate = new();
    private readonly WatchPlayback playback = new();
    // Capture the chosen order when the owner selects a playlist row. Editing
    // the local library cannot alter an in-flight selection or another host.
    private ArraySegment<PlaylistEntry> order = ArraySegment<PlaylistEntry>.Empty;
    private ArraySegment<PlaylistEntry>? pendingOrder;
    internal IReadOnlyList<PlaylistEntry> Entries(IReadOnlyList<PlaylistEntry> season) =>
        order.Count > 0 && WatchPlayback.Index(State, order) == 0 ? order : season;
    private WatchContinuation? followup;
    private long endAttempt = -1, retried = -1;
    private double retryAfter;
    private bool throttled;
    internal bool Automatic { get => playback.Automatic; set => playback.Automatic = value; }
    private ScreenSnapshot? queued;
    private Task<ScreenSnapshot>? command, refresh;
    private double pollAt, receivedAt, position;
    private bool unsupported, disposed, creating;
    internal readonly ChatClient Client;
    internal readonly string Channel;
    internal ScreenSnapshot? State { get; private set; }
    internal bool Busy => command != null;
    internal bool Owner => State?.Exists == true && State.OwnerId == Client.SessionId && Ready;
    internal string Notice { get; private set; } = "";
    private bool Ready => !disposed && !unsupported && Client.IsConnected && Client.Channels.Count == 1 &&
        Client.Channels[0] == Channel && Client.SessionId.Length > 0;

    internal RelayWatch(ChatClient client, string channel)
    {
        Client = client;
        Channel = channel;
        Client.ScreenChanged += Queue;
    }

    internal double Position(double now) =>
        State?.LiveRoomId > 0 ? 0 : Math.Clamp(position + (State?.IsPlaying == true ? now - receivedAt : 0), 0, 86_400);

    private static bool ValidId(string id)
    {
        if (id.Length != 12 || !id.StartsWith("BV", StringComparison.Ordinal)) return false;
        foreach (char c in id)
            if (!(c is >= '0' and <= '9' or >= 'A' and <= 'Z' or >= 'a' and <= 'z')) return false;
        return true;
    }

    private static bool Part(string text, out int part) =>
        int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out part) && part is >= 1 and <= 1000;

    // Same input policy as MobileWatchParty. A pasted URL is parsed locally.
    // Only the BV identifier and part number ever go out in a SCREEN request.
    internal static bool TryVideo(string input, string page, out string video, out int part)
    {
        video = input.Trim();
        part = 0;
        if (ValidId(video)) return Part(page.Trim(), out part);
        if (video.Length > 1024 || !Uri.TryCreate(video, UriKind.Absolute, out var uri) ||
            uri.Scheme != Uri.UriSchemeHttps || !uri.IsDefaultPort || uri.UserInfo.Length != 0 ||
            uri.Fragment.Length != 0 || uri.IdnHost != "www.bilibili.com" ||
            !uri.AbsolutePath.StartsWith("/video/", StringComparison.Ordinal)) return false;
        video = uri.AbsolutePath["/video/".Length..];
        if (video.EndsWith('/')) video = video[..^1];
        if (!ValidId(video)) return false;
        part = 1;
        bool specified = false;
        foreach (var field in uri.Query.TrimStart('?').Split('&'))
        {
            if (field == "p") return false;
            if (!field.StartsWith("p=", StringComparison.Ordinal)) continue;
            if (specified || !Part(field[2..], out part)) return false;
            specified = true;
        }
        return true;
    }

    private static bool Valid(ScreenPlacement? p) => p != null && Math.Abs(p.X) <= 100_000 &&
        Math.Abs(p.Y) <= 100_000 && Math.Abs(p.Z) <= 100_000 && Math.Abs(p.Yaw) <= 360 &&
        p.Width is >= MinWidth and <= MaxWidth;

    private static bool Newer(ScreenSnapshot next, ScreenSnapshot? last) => last == null ||
        next.Version > last.Version || next.Version == last.Version && next.ServerTimeMs > last.ServerTimeMs;

    private void Queue(ScreenSnapshot next)
    {
        if (next.Channel != Channel || next.Version < 0 || next.ServerTimeMs <= 0 ||
            next.PositionMs is < 0 or > 86_400_000 || next.Page is < 1 or > 1000 || next.LiveRoomId is < 0 or > 999_999_999_999 ||
            next.Exists && (!Valid(next.Placement) || next.OwnerId.Length == 0) ||
            next.Bvid.Length > 0 && (!ValidId(next.Bvid) || next.LiveRoomId != 0)) return;
        lock (gate) if (!disposed && Newer(next, queued)) queued = next;
    }

    private ScreenSnapshot? Receive(ref Task<ScreenSnapshot>? task, bool report)
    {
        if (task?.IsCompleted != true) return null;
        var completed = task;
        task = null;
        try
        {
            var reply = completed.GetAwaiter().GetResult();
            Queue(reply);
            if (report) Notice = "";
            return reply;
        }
        catch (Exception error)
        {
            var code = (error as ChatException)?.Code;
            if (code == "unknown_command") unsupported = true;
            if (report && code == "rate_limited") throttled = true;
            if (code is "screen_missing" or "screen_exists" or "not_screen_owner") pollAt = 0;
            if (report || unsupported) Notice = code switch
            {
                "unknown_command" => "当前区服未启用共看。",
                "screen_exists" => "频道已有屏幕，正在刷新。",
                "not_screen_owner" => "仅创建屏幕的房主能控制播放。",
                "screen_missing" => "屏幕已收起。",
                "rate_limited" => "操作太快，请稍后重试。",
                _ => "共看请求失败，请检查当前频道或重试。"
            };
            return null;
        }
    }

    internal void Tick(double now)
    {
        if (!Ready) return;
        throttled = false;
        var ack = Receive(ref command, true);
        if (throttled && endAttempt >= 0 && endAttempt != retried)
        {
            retried = endAttempt;
            retryAfter = now + 1.25;
            pollAt = retryAfter;
        }
        if (!Busy) endAttempt = -1;
        if (!Busy) creating = false;
        var fresh = Receive(ref refresh, State == null);
        ScreenSnapshot? next;
        lock (gate) { next = queued; queued = null; }
        if (next != null && Newer(next, State))
        {
            if (next.Version != State?.Version && !unsupported) Notice = "";
            var transit = Math.Clamp((DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() - (double)next.ServerTimeMs) / 1000, 0, 2);
            position = next.PositionMs / 1000d + (next.IsPlaying ? transit : 0);
            receivedAt = now;
            if (!next.Exists || next.LiveRoomId != 0 || State?.OwnerId != next.OwnerId) Automatic = false;
            if (!WatchPlayback.SameMedia(State, next) || State!.IsPlaying != next.IsPlaying)
                playback.Reset();
            State = next;
        }
        if (!Busy && pendingOrder is { } selected)
        {
            pendingOrder = null;
            if (Owner && ack?.Version == State!.Version && WatchPlayback.SameMedia(ack, State) &&
                (selected.Count == 0 || WatchPlayback.Index(State, selected) == 0))
                order = selected;
        }
        if (!Busy && (!Owner || order.Count != 0 && WatchPlayback.Index(State, order) != 0))
            order = ArraySegment<PlaylistEntry>.Empty;
        // Rearm a rejected command only after one fresh and unchanged
        // snapshot. Never replay a request whose commit status is unknown.
        if (retryAfter > 0 && now >= retryAfter && fresh != null)
        {
            retryAfter = 0;
            if (CanControl && fresh.Version == retried && State?.Version == retried && State.IsPlaying)
                playback.Reset();
        }
        // Only the confirmed selection may start or reposition playback. An
        // intervening snapshot, disconnect or failed request cancels this step.
        if (!Busy && followup is { } pending)
        {
            followup = null;
            if (Owner && pending.Confirmed(ack, State))
                command = pending.Action == WatchAction.Finish
                    ? Client.SeekScreenAsync(Channel, pending.EndMs, lifetime.Token)
                    : Client.PlayScreenAsync(Channel, lifetime.Token);
        }
        if (Ready && !Busy && refresh == null && now >= pollAt)
        {
            pollAt = now + 5;
            refresh = Client.RequestScreenSnapshotAsync(Channel, lifetime.Token);
        }
    }

    private bool CanControl => Owner && !Busy;
    private bool HasVideo => CanControl && State!.Bvid.Length > 0;

    internal void Resize(double width)
    {
        if (!CanControl) return;
        if (width is not (>= MinWidth and <= MaxWidth))
        {
            Notice = "屏幕宽度应在 0.1 到 100 米之间。";
            return;
        }
        Notice = "";
        if (width != State!.Placement!.Width)
            command = Client.ResizeScreenAsync(Channel, width, lifetime.Token);
    }

    internal void Resize(string text) => Resize(double.TryParse(text.Trim(), NumberStyles.AllowDecimalPoint,
        CultureInfo.InvariantCulture, out double width) ? width : double.NaN);

    internal void StepWidth(int step)
    {
        if (CanControl) Resize(Math.Clamp(State!.Placement!.Width + step, MinWidth, MaxWidth));
    }

    internal void Create(ScreenPlacement placement)
    {
        if (Ready && !Busy && State?.Exists == false && Valid(placement))
        {
            creating = true;
            command = Client.CreateScreenAsync(Channel, placement, lifetime.Token);
        }
    }

    internal (string Bvid, int Page)? Select(string input, string page)
    {
        if (!CanControl) return null;
        if (TryVideo(input, page, out var id, out var part))
        {
            pendingOrder = ArraySegment<PlaylistEntry>.Empty;
            command = Client.SetScreenVideoAsync(Channel, id, part, lifetime.Token);
            return (id, part);
        }
        Notice = "请输入 BV 号、直播间号或完整的 B 站链接。";
        return null;
    }

    internal bool PickLive(string input)
    {
        if (!CanControl || !WatchLive.TryRoom(input, out long room)) return false;
        command = Client.SetScreenLiveAsync(Channel, room, lifetime.Token);
        return true;
    }

    internal void TogglePlayback(double duration = 0)
    {
        if (!CanControl || (!HasVideo && State!.LiveRoomId == 0)) return;
        if (State!.IsPlaying)
            command = Client.PauseScreenAsync(Channel, lifetime.Token);
        else if (HasVideo && duration > 0 && State.PositionMs >= TimelineInteraction.Milliseconds(duration))
        {
            playback.Reset();
            followup = new(WatchAction.Replay, State);
            command = Client.SeekScreenAsync(Channel, 0, lifetime.Token);
        }
        else command = Client.PlayScreenAsync(Channel, lifetime.Token);
    }

    internal bool SelectOrder(IReadOnlyList<PlaylistEntry> entries, int start)
    {
        if (!CanControl || start < 0 || start >= entries.Count || entries.Count > PlaylistLibrary.MaxEntries)
            return false;
        var items = new PlaylistEntry[entries.Count - start];
        for (var i = 0; i < items.Length; ++i) items[i] = entries[start + i];
        if (Select(items[0].Bvid, items[0].Page.ToString(CultureInfo.InvariantCulture)) == null) return false;
        pendingOrder = new ArraySegment<PlaylistEntry>(items);
        return true;
    }

    internal void Advance(IReadOnlyList<PlaylistEntry> entries)
    {
        if (!HasVideo || WatchPlayback.Next(State, Entries(entries)) is not { } next) return;
        ChangeEpisode(new(WatchAction.Next, State!, next));
    }

    private void ChangeEpisode(WatchContinuation change)
    {
        followup = change;
        var next = change.Next!;
        if (order.Count > 1 && ReferenceEquals(next, order[1]))
            pendingOrder = order.Slice(1);
        command = Client.SetScreenVideoAsync(Channel, next.Bvid, next.Page, lifetime.Token);
    }

    internal void CheckEnd(double now, IReadOnlyList<PlaylistEntry> entries,
        bool hasFrame, bool completed, double duration, double local)
    {
        if (!HasVideo || !State!.IsPlaying || !double.IsFinite(local) || duration is not (> 0 and <= 86400)) return;
        var action = playback.AtEnd(State, Entries(entries), Owner, Busy, hasFrame, completed,
            TimelineInteraction.Milliseconds(duration), TimelineInteraction.Milliseconds(local),
            TimelineInteraction.Milliseconds(Position(now)));
        if (action == null) return;
        endAttempt = State.Version;
        if (action.Action == WatchAction.Next) ChangeEpisode(action);
        else
        {
            followup = action;
            command = Client.PauseScreenAsync(Channel, lifetime.Token);
        }
    }

    internal void SeekTo(long ms)
    {
        if (!HasVideo || ms is < 0 or > 86_400_000) return;
        playback.Reset();
        command = Client.SeekScreenAsync(Channel, ms, lifetime.Token);
    }

    internal void Seek(string text)
    {
        if (!HasVideo) return;
        if (double.TryParse(text.Trim(), NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out double sec)
            && sec is >= 0 and <= 86_400)
            SeekTo(TimelineInteraction.Milliseconds(sec));
        else Notice = "请输入 0 至 86400 秒。";
    }

    internal void Remove()
    {
        if (CanControl) command = Client.RemoveScreenAsync(Channel, lifetime.Token);
    }

    // A failed panel must not leave an ownerless screen on the shared emoji
    // connection. The server checks the creating session even if its reply
    // has not reached us yet. Use the proxy's timeout, not the retiring UI's.
    internal async Task ReleaseAfterPanelFailureAsync()
    {
        if (!Ready || (!Owner && !creating)) return;
        try { await Client.RemoveScreenAsync(Channel).ConfigureAwait(false); }
        catch (Exception) { /* On reconnect the server removes the old session's screen. */ }
    }

    public void Dispose()
    {
        lock (gate)
        {
            if (disposed) return;
            disposed = true;
            queued = State = null;
        }
        Client.ScreenChanged -= Queue;
        lifetime.Cancel();
        lifetime.Dispose();
    }
}
