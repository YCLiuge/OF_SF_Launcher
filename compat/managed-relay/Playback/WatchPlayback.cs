#nullable enable
using System;
using System.Collections.Generic;
using System.Globalization;
using BilibiliScreenModule;
using Chat.Client;

namespace Ofsf.ManagedMod;

internal enum WatchAction { Next, Replay, Finish }

// A two-command operation waits for the first authoritative snapshot. Superseding
// pushes or a replaced channel must never play or seek a different selection.
internal sealed record WatchContinuation(WatchAction Action, ScreenSnapshot Start,
    PlaylistEntry? Next = null, long EndMs = 0)
{
    internal bool Confirmed(ScreenSnapshot? reply, ScreenSnapshot? latest)
    {
        if (latest?.Exists != true || reply?.Exists != true || Start?.Exists != true ||
            reply.Version <= Start.Version || reply.Version != latest.Version ||
            reply.Channel != Start.Channel || latest.Channel != Start.Channel ||
            reply.OwnerId != Start.OwnerId || latest.OwnerId != Start.OwnerId ||
            reply.IsPlaying || latest.IsPlaying || reply.LiveRoomId != 0 || !WatchPlayback.SameMedia(reply, latest))
            return false;
        if (Action == WatchAction.Next)
            return Next != null && reply.Bvid == Next.Bvid && reply.Page == Next.Page && reply.PositionMs == 0;
        return WatchPlayback.SameMedia(Start, reply) && (Action == WatchAction.Replay ? reply.PositionMs == 0 : EndMs > 0);
    }
}

internal sealed class WatchPlayback
{
    private readonly PlaylistPlayback end = new();
    private bool finished;
    internal bool Automatic { get; set; }

    internal void Reset() { finished = false; end.Reset(); }

    internal static bool SameMedia(ScreenSnapshot? before, ScreenSnapshot? after) =>
        before?.Exists == true && after?.Exists == true && before.Channel == after.Channel &&
        before.OwnerId == after.OwnerId && before.Bvid == after.Bvid &&
        before.Page == after.Page && before.LiveRoomId == after.LiveRoomId;

    internal static int Index(ScreenSnapshot? state, IReadOnlyList<PlaylistEntry>? entries)
    {
        if (state?.Exists != true || state.LiveRoomId != 0 || entries == null) return -1;
        for (int i = 0; i < entries.Count; i++)
            if (entries[i].Bvid == state.Bvid && entries[i].Page == state.Page) return i;
        return -1;
    }

    internal static PlaylistEntry? Next(ScreenSnapshot? state, IReadOnlyList<PlaylistEntry>? entries)
    {
        if (entries == null) return null;
        int index = Index(state, entries);
        return index >= 0 && index + 1 < entries.Count ? entries[index + 1] : null;
    }

    internal WatchContinuation? AtEnd(ScreenSnapshot? state, IReadOnlyList<PlaylistEntry>? entries, bool owner,
        bool busy, bool hasFrame, bool completed, long durationMs, long localMs, long channelMs)
    {
        if (finished || !owner || busy || state?.Exists != true || state.LiveRoomId != 0 ||
            !state.IsPlaying || !hasFrame || state.Bvid.Length == 0 || durationMs <= 0 ||
            channelMs < durationMs || localMs < durationMs - Math.Min(durationMs / 10, completed ? 1500 : 100)) return null;
        finished = true; // Also latch a failed request until a seek, restart or actual selection change.
        var next = Automatic ? Next(state, entries) : null;
        if (next != null && end.TryAdvance(state.Bvid + "/" + state.Page, owner, state.IsPlaying, busy,
                false, hasFrame, durationMs / 1000d, channelMs / 1000d, localMs / 1000d, true))
            return new(WatchAction.Next, state, next);
        return new(WatchAction.Finish, state, EndMs: durationMs);
    }

    internal static string Time(double seconds)
    {
        long t = double.IsFinite(seconds) ? (long)Math.Clamp(seconds, 0, int.MaxValue) : 0;
        return string.Create(CultureInfo.InvariantCulture, $"{t / 3600:00}:{t / 60 % 60:00}:{t % 60:00}");
    }
}
