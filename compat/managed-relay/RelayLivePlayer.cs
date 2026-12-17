#nullable enable
using System;
using System.IO;
using BilibiliScreenModule;
using Chat.Client;

namespace Ofsf.ManagedMod;

// Prime the next independent GOP on a hidden, muted player. Only one of the
// two quads is ever visible. The relay never transports audio or video.
internal sealed class RelayLivePlayer : IDisposable
{
    private readonly WatchLive source;
    private WorldScreen front, back = new();
    private LiveClip? playing, pending;
    private double pollAt, began, staged;
    private bool switching, disposed;

    internal RelayLivePlayer(WorldScreen primary, WatchLive stream)
    {
        front = primary;
        source = stream;
        source.Start();
    }

    internal void Layout(ScreenPlacement p, float volume, float brightness)
    {
        foreach (var surface in new[] {front,back})
        {
            if (!surface.Exists) continue;
            surface.Place((float)p.X, (float)p.Y, (float)p.Z, (float)p.Yaw, (float)p.Width);
            surface.SetBrightness(brightness);
            surface.SetVolume(surface == front ? volume : 0);
        }
    }

    internal void DistanceAudio(bool enabled)
    {
        front.SetNoDistanceAttenuation(!enabled);
        back.SetNoDistanceAttenuation(!enabled);
    }

    internal string Tick(ScreenPlacement p, double now, float volume, float brightness)
    {
        if (now < pollAt) return Message;
        pollAt = now + .035;
        if (pending == null && source.TryTake(out pending) && pending != null)
        {
            back.Place((float)p.X, (float)p.Y, (float)p.Z, (float)p.Yaw, (float)p.Width);
            back.SetVisible(false);
            back.SetVolume(0);
            back.SetBrightness(brightness);
            back.OpenMedia(new Uri(pending.Path).AbsoluteUri, true);
            staged = now;
        }
        if (front.Error != null || back.Error != null ||
            pending != null && now - staged > 15 && (!back.Prepared || switching))
            throw new InvalidDataException("Live decoder did not start");
        if (playing != null && !front.Completed && now - began < playing.Seconds + .25 &&
            (!front.Prepared || front.Position < playing.Seconds - .045))
            return Message = "";
        if (pending == null)
        {
            if (source.Finished) throw new EndOfStreamException(source.Status);
            pollAt = now + .12;
            return Message = source.Status;
        }
        if (!back.Prepared) return Message = "正在准备直播…";
        if (!switching)
        {
            switching = true;
            staged = now;
            back.Sync(0, true, false);
        }
        if (!back.HasFrame) return Message;
        front.SetVisible(false);
        front.Stop();
        playing?.Dispose();
        back.ShowPoster(false);
        back.SetVisible(true);
        back.SetVolume(volume);
        (front, back) = (back, front);
        playing = pending;
        pending = null;
        switching = false;
        began = now;
        return Message = "";
    }

    private string Message { get; set; } = "正在连接直播…";

    private static void Release(WorldScreen surface)
    {
        try { surface.Dispose(); }
        catch (Exception) { /* A scene change can retire either surface independently. */ }
    }

    public void Dispose()
    {
        if (disposed) return;
        disposed = true;
        try { source.Dispose(); }
        finally
        {
            // Either slot may now hold the original screen. Retire both before
            // handing the files back, without a separate fallible Stop pass.
            Release(front);
            Release(back);
            pending?.Dispose();
            playing?.Dispose();
        }
    }
}
