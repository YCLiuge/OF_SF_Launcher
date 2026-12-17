#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using BilibiliScreenModule;
using Chat.Client;

namespace Ofsf.ManagedMod;

// All WorldScreen calls are on the game thread. Only the resolver runs in
// the background. Dropping a source also invalidates its pending result.
internal sealed class RelayWatchVideo : IDisposable
{
    private readonly WorldScreen screen = new();
    private readonly Func<BilibiliSource> create;
    private ScreenSnapshot? shown;
    private BilibiliSource? source;
    private CancellationTokenSource? lifetime;
    private Task<string?>? resolving;
    private double syncAt, lastPosition, lastAt;
    private double? waitingForFrameSince;
    private bool force;
    private RelayLivePlayer? live;
    private double sampleAt;
    private int quality = 64;
    private float volume = .7f, brightness = 1;
    internal int Quality => quality;
    internal int ActualQuality => resolving == null ? source?.ActualQuality ?? 0 : 0;
    internal int Volume => (int)Math.Round(volume * 100);
    internal bool DistanceAudio { get; private set; }
    internal bool Loading => resolving != null;
    internal int Brightness => (int)Math.Round(brightness * 100);
    internal double Duration { get; private set; }
    internal IReadOnlyList<PlaylistEntry> Entries => source?.Playlist ?? Array.Empty<PlaylistEntry>();

    internal void ToggleDistanceAudio()
    {
        DistanceAudio = !DistanceAudio;
        screen.SetNoDistanceAttenuation(!DistanceAudio);
        live?.DistanceAudio(DistanceAudio);
        Adjust(Volume, Brightness);
    }

    internal void Adjust(int sound, int light)
    {
        volume = Math.Clamp(sound, 0, DistanceAudio ? 200 : 100) / 100f;
        brightness = Math.Clamp(light, 25, 200) / 100f;
        if (shown?.Placement == null) return;
        if (live != null) live.Layout(shown.Placement, volume, brightness);
        else { screen.SetVolume(volume); screen.SetBrightness(brightness); }
    }

    internal void CycleQuality()
    {
        quality = quality switch { 16 => 32, 32 => 64, 64 => 80, _ => 16 };
        if (shown?.Bvid.Length > 0) Dispose();
    }

    internal void CheckEnd(RelayWatch watch, double now)
    {
        if (now < sampleAt || !watch.Owner || shown?.IsPlaying != true || source == null ||
            shown != watch.State || resolving != null || Failed) return;
        sampleAt = now + .12;
        var ended = screen.Completed;
        watch.CheckEnd(now, Entries, ended || screen.HasFrame, ended, Duration,
            ended ? Duration : screen.Position);
    }
    internal string Status { get; private set; } = "";
    internal bool Failed { get; private set; }

    internal RelayWatchVideo(Func<BilibiliSource>? create = null) =>
        this.create = create ?? (() => new BilibiliSource());

    private static async Task<string?> Resolve(BilibiliSource resolver, string id, int page, int quality, CancellationToken token)
    {
        try { return await resolver.ResolveAsync(id, page, token, quality).ConfigureAwait(false); }
        catch (Exception) { return null; } // Never send media URLs or API responses to the console.
    }

    private bool SameSource(ScreenSnapshot state) => shown != null && shown.OwnerId == state.OwnerId &&
        shown.Bvid == state.Bvid && shown.Page == state.Page && shown.LiveRoomId == state.LiveRoomId;

    private void Place(ScreenSnapshot state)
    {
        var p = state.Placement!;
        screen.Place((float)p.X, (float)p.Y, (float)p.Z, (float)p.Yaw, (float)p.Width);
    }

    private void Present(ScreenSnapshot state)
    {
        bool replace = !screen.Exists || !SameSource(state) ||
            state.LiveRoomId != 0 && state.IsPlaying != shown!.IsPlaying;
        if (replace) Stop();
        if (!replace && live != null)
        {
            live.Layout(state.Placement!, volume, brightness);
            return;
        }
        Place(state);
        screen.SetNoDistanceAttenuation(!DistanceAudio);
        screen.SetVolume(volume);
        screen.SetBrightness(brightness);
        if (!replace) return;
        screen.ShowPoster(true);
        if (state.Bvid.Length == 0)
        {
            Status = state.LiveRoomId == 0 ? "等待房主选视频" : "直播已暂停，播放时重新连接";
            if (state.LiveRoomId > 0 && state.IsPlaying)
                live = new RelayLivePlayer(screen, new WatchLive(state.LiveRoomId, Path.GetTempPath()));
            live?.DistanceAudio(DistanceAudio);
            return;
        }
        Status = "正在从 B 站获取视频…";
        var resolver = source = create();
        lifetime = new CancellationTokenSource(TimeSpan.FromMinutes(10));
        var token = lifetime.Token;
        int selected = quality;
        resolving = Task.Run(() => Resolve(resolver, state.Bvid, state.Page, selected, token));
    }

    internal void Tick(ScreenSnapshot? state, double position, double now)
    {
        if (state?.Exists != true)
        {
            if (shown != null) Dispose();
            return;
        }
        // A seek, pause or resize increments the version but cannot fix a
        // failed source. Only a retry, different owner or new media may reload it.
        if (Failed && SameSource(state) && (state.LiveRoomId == 0 || state.IsPlaying == shown!.IsPlaying))
        {
            if (state != shown) ShowError(state);
            return;
        }
        try
        {
            if (!screen.Exists || state != shown)
            {
                if (shown != null && shown.Version != state.Version)
                {
                    double expected = lastPosition + (shown.IsPlaying ? now - lastAt : 0);
                    force |= Math.Abs(expected - position) > .75;
                    syncAt = 0;
                }
                Present(state);
                shown = state;
                lastPosition = position;
                lastAt = now;
            }
            if (live != null)
            {
                try { Status = live.Tick(state.Placement!, now, volume, brightness); }
                catch (EndOfStreamException end) { Fail(state, end.Message); }
                catch (Exception) { Fail(state, "直播加载失败，请重连或换台。"); }
                return;
            }
            if (source == null) return;
            if (resolving != null)
            {
                if (!resolving.IsCompleted)
                {
                    if (source.Status != "空闲") Status = source.Status;
                    return;
                }
                var url = resolving.GetAwaiter().GetResult();
                resolving = null;
                if (url == null)
                {
                    Fail(state, "无法获取兼容的公开视频，请重试或换一个视频。");
                    return;
                }
                Duration = TimelineInteraction.ValidDuration(source.DurationSeconds);
                screen.OpenMedia(url);
                force = true;
                syncAt = 0;
                Status = "正在准备视频…";
            }
            if (screen.Completed && screen.Error == null)
            {
                // Keep the last texture up while the owner confirms the pause.
                if (Duration > 0 && position >= Duration - .1) return;
                if (!force && !state.IsPlaying) return;
                screen.ResumeAfterEnd();
                force = true;
                syncAt = 0;
            }
            if (screen.Error != null || !screen.Prepared && !screen.Preparing)
                Fail(state, "视频解码失败或准备超时，请重试。");
            else if (screen.Prepared && now >= syncAt)
            {
                if (screen.Duration is > 0 and <= 86400) Duration = screen.Duration;
                screen.Sync(position, state.IsPlaying, force);
                screen.ShowPoster(!screen.HasFrame);
                force = false;
                syncAt = now + .75;
                if (!state.IsPlaying || screen.HasFrame)
                {
                    waitingForFrameSince = null;
                    Status = screen.HasFrame ? "" : "视频已就绪，等待播放。";
                }
                else
                {
                    waitingForFrameSince ??= now;
                    if (now - waitingForFrameSince.Value >= 30)
                        Fail(state, "视频已准备好，但未能显示画面，请重试。");
                    else Status = "正在等待第一帧…";
                }
            }
        }
        catch (Exception) { Fail(state, "本机屏幕加载失败，请重试。"); }
    }

    private void Fail(ScreenSnapshot state, string reason)
    {
        Stop();
        Status = reason;
        Failed = true;
        ShowError(state);
    }

    private void ShowError(ScreenSnapshot state)
    {
        shown = state;
        try
        {
            Place(state);
            screen.ShowPoster(true, true);
        }
        catch (Exception) { Status = "本机无法显示屏幕，请重试。"; }
    }

    private void Stop()
    {
        resolving = null;
        waitingForFrameSince = null;
        lifetime?.Cancel();
        lifetime?.Dispose();
        lifetime = null;
        Duration = sampleAt = 0;
        try
        {
            if (live != null) live.Dispose(); // Owns both surfaces until the stream ends.
            else screen.Dispose();
        }
        catch (Exception) { /* Unity can retire the native surface during scene changes. */ }
        live = null;
        source?.Dispose();
        source = null;
        Status = "";
        Failed = force = false;
    }

    public void Dispose() { Stop(); shown = null; }
}
