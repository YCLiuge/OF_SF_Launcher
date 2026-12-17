#nullable enable
using BilibiliScreenModule;
using Chat.Client;
using Ofsf.ManagedMod;
using UnityEngine;
using UnityEngine.Video;
using Asset = UnityEngine.Object;

internal static class WatchSurfaceCheck
{
    private static readonly ScreenPlacement Placement = new(1, 2, 3, 40, 4);
    private static readonly ScreenSnapshot Live = new(1, "", 1, 7, true, 1, Placement);
    private static readonly ScreenSnapshot Vod = new(1, "fixture", 1, 0, true, 1, Placement);
    private static IEnumerable<GameObject> Objects => Asset.All.OfType<GameObject>();
    private static GameObject Visible => Objects.Single(g => g.Active && g.transform.Parent == null &&
        g.GetComponent<MeshRenderer>().enabled);
    private static Texture? Image => Visible.GetComponent<MeshRenderer>().sharedMaterial.mainTexture;
    private static int cases;

    private static void Require(bool ok, string message)
    {
        if (!ok) throw new InvalidOperationException(message);
    }

    private static void Clean()
    {
        foreach (var obj in Objects)
        {
            // A queued segment can be a child of the retiring quad.
            var root = obj.transform.Parent == null ? obj : Objects.Single(g => g.transform == obj.transform.Parent);
            Require(!root.Active && root.Destroyed, "screen still active or not destroyed");
            var player = obj.GetComponent<VideoPlayer>();
            Require(player.targetTexture == null && player.errorReceived == null && player.seekCompleted == null &&
                player.prepareCompleted == null && player.loopPointReached == null && player.frameReady == null,
                "decoder holds a texture or callback");
            Require(!player.Playing || obj.GetComponent<AudioSource>().mute, "failed decoder still audible");
        }
        Require(Asset.All.OfType<RenderTexture>().All(t => t.Released) && RenderTexture.active == null,
            "render target still allocated");
        Require(Asset.All.Where(a => a is Texture or Material).All(a => a.Destroyed), "texture or material leak");
        Asset.All.Clear();
        ++cases;
    }

    private static GameObject OpenVod(RelayWatchVideo video)
    {
        Require(SpinWait.SpinUntil(() =>
        {
            video.Tick(Vod, 0, 0);
            return !video.Loading;
        }, 3000) && !video.Failed, "local video open");
        return Visible;
    }

    private static void VodExit(bool preparing, int failures)
    {
        using var video = new RelayWatchVideo();
        VideoPlayer.DelayPrepare = preparing;
        var quad = OpenVod(video);
        var decoder = quad.GetComponent<VideoPlayer>();
        Require(preparing ? Image is Texture2D && !decoder.isPrepared : Image is RenderTexture && decoder.Playing,
            "VOD poster or playback");
        decoder.FailStops = failures;
        video.Tick(null, 0, 1);
        Require(decoder.StopFailures == Math.Min(failures, 1), "VOD retirement not exercised");
        Clean();
        video.Dispose();
        VideoPlayer.DelayPrepare = false;
        Require(OpenVod(video) != quad && Image is RenderTexture, "VOD retry");
        video.Dispose();
        Clean();
    }

    private static LiveClip[] StartLive(RelayWatchVideo video, int swaps)
    {
        video.Tick(Live, 0, 0);
        var clips = Enumerable.Range(0, swaps + 2).Select(_ => new LiveClip()).ToArray();
        foreach (var clip in clips) WatchLive.Current.Queue.Enqueue(clip);
        for (int i = 0; i < swaps; ++i)
        {
            var old = Visible;
            video.Tick(Live, 0, 1 + i * 2);
            Require(!video.Failed && Visible != old && Image is RenderTexture && Objects.Count() == 2,
                "live handoff");
            Require(Visible.GetComponent<AudioSource>().volume > 0 && Visible.GetComponent<VideoPlayer>().Playing,
                "no sound on active slot");
            if (i > 0) Require(clips[i - 1].Releases == 1, "previous clip retained");
        }
        return clips;
    }

    private static void LiveExit(int swaps, bool preparing, int failures)
    {
        using var video = new RelayWatchVideo();
        var clips = StartLive(video, swaps);
        var front = Visible;
        VideoPlayer.DelayPrepare = preparing;
        VideoPlayer.DelayFrame = !preparing;
        video.Tick(Live, 0, 1 + swaps * 2);
        VideoPlayer.DelayPrepare = VideoPlayer.DelayFrame = false;
        var back = Objects.Single(g => g != front);
        var pending = back.GetComponent<VideoPlayer>();
        Require(front == Visible && pending.isPrepared != preparing && pending.Playing != preparing &&
            back.GetComponent<AudioSource>().volume == 0, "live preparation or first frame wait");
        var current = front.GetComponent<VideoPlayer>();
        current.FailStops = failures;
        if (failures == int.MaxValue) pending.FailStops = failures;
        video.Dispose();
        Require(current.StopFailures == Math.Min(failures, 1) && pending.StopFailures == (failures == int.MaxValue ? 1 : 0),
            "both live slots retired independently");
        Require(clips.All(c => c.Releases == 1), "playing, pending or queued clip retained");
        Clean();
        video.Dispose();
        var retry = StartLive(video, 1);
        video.Tick(null, 0, 4);
        Require(retry.All(c => c.Releases == 1), "retry clip retained");
        Clean();
    }

    private static void HandoffFailure()
    {
        using var video = new RelayWatchVideo();
        var clips = StartLive(video, 1);
        var decoder = Visible.GetComponent<VideoPlayer>();
        decoder.FailStops = int.MaxValue;
        video.Tick(Live, 0, 3);
        Require(video.Failed && Image is Texture2D && decoder.StopFailures == 2 &&
            Objects.Count(g => g.Active) == 1 && clips.All(c => c.Releases == 1), "handoff failure card");
        video.Dispose();
        Clean();
    }

    private static void NativeSlots(bool swap)
    {
        using var screen = new WorldScreen();
        screen.Place(1, 2, 3, 40, 4);
        screen.OpenMedia("first");
        screen.Sync(0, true);
        screen.QueueLiveSegment("second");
        if (swap) Require(screen.AdvanceLiveSegment(), "native slot handoff");
        var players = Objects.Select(g => g.GetComponent<VideoPlayer>()).ToArray();
        foreach (var decoder in players) decoder.FailStops = int.MaxValue;
        screen.Dispose();
        Require(!screen.Exists && !screen.LiveSegmentQueued && players.Length == 2 &&
            players.All(p => p.StopFailures == 1), "native slot release");
        Clean();
    }

    private static void ReusePrimary()
    {
        using var primary = new WorldScreen();
        primary.Place(1, 2, 3, 40, 4);
        var stream = new WatchLive(1, "");
        var clip = new LiveClip();
        stream.Queue.Enqueue(clip);
        var retiring = new RelayLivePlayer(primary, stream);
        retiring.Tick(Placement, 1, .7f, 1);
        Visible.GetComponent<VideoPlayer>().FailStops = 1;
        retiring.Dispose();
        Clean();
        primary.Place(1, 2, 3, 40, 4);
        primary.OpenMedia("replacement");
        primary.Sync(0, true);
        retiring.Dispose();
        Require(clip.Releases == 1 && Visible.GetComponent<VideoPlayer>().Playing,
            "repeated live disposal affected the replacement");
        primary.Dispose();
        Clean();
    }

    public static void Main()
    {
        Time.unscaledTime = 1;
        foreach (int failures in new[] { 0, 1, int.MaxValue })
        foreach (bool preparing in new[] { true, false })
        {
            VodExit(preparing, failures);
            foreach (int swaps in new[] { 0, 1, 2 }) LiveExit(swaps, preparing, failures);
        }
        HandoffFailure();
        NativeSlots(false);
        NativeSlots(true);
        ReusePrimary();
        Console.WriteLine($"PASS {cases} PC screen teardowns with Unity doubles (VOD, live, swaps, Stop failures, retry)");
    }
}
